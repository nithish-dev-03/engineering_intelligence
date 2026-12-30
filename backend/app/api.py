from pathlib import Path
from uuid import UUID, uuid4
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from .core.config import get_settings
from .database import SessionLocal, get_db
from .models import Document, DocumentRevision, EvidenceRecord, ProcessingJob, Project, ProjectOutputSchema, StructuralMember, StructuralQuery
from .schemas import DocumentOut, EvidenceOut, MemberOut, OutputSchemaCreate, OutputSchemaOut, OutputSchemaUpdate, ProjectCreate, ProjectOut, ProjectUpdate, StructuralQueryHistoryOut, StructuralQueryOut, StructuralQueryRequest
from .services.file_validation import stream_upload
from .services.assistant import evidence_answer
from .services.processing import process_document
from .services.member_extraction import normalize_members
from .services.dynamic_schema import SchemaValidationError, validate_schema
from .services.structural_query import execute_structural_query
from .workers.celery_app import process_document_task

router = APIRouter(prefix="/api/v1")
settings = get_settings()

def process_document_background(document_id: str, job_id: str) -> None:
    """Run extraction after the upload response using a fresh DB session."""
    db = SessionLocal()
    try:
        document = db.get(Document, UUID(document_id))
        job = db.get(ProcessingJob, UUID(job_id))
        if document and job: process_document(db, document, job)
    finally:
        db.close()

def project_payload(project): return {**project.__dict__, "document_count": len(project.documents)}

@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectCreate, db: Session = Depends(get_db)):
    project = Project(name=data.name, description=data.description); db.add(project); db.commit(); db.refresh(project); return project_payload(project)

@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)): return [project_payload(p) for p in db.query(Project).order_by(Project.updated_at.desc()).all()]

@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: UUID, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Project not found")
    return project_payload(project)

@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: UUID, data: ProjectUpdate, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Project not found")
    for key, value in data.model_dump(exclude_unset=True).items(): setattr(project, key, value)
    db.commit(); db.refresh(project); return project_payload(project)

@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: UUID, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Project not found")
    db.delete(project); db.commit()

@router.get("/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(project_id: UUID, db: Session = Depends(get_db)): return db.query(Document).filter_by(project_id=project_id).order_by(Document.created_at.desc()).all()

@router.post("/projects/{project_id}/documents", response_model=DocumentOut, status_code=201)
async def upload_document(project_id: UUID, background_tasks: BackgroundTasks, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    document_id = uuid4(); safe_name = f"{document_id}{Path(file.filename or '').suffix.lower()}"; destination = settings.upload_dir / str(project_id) / safe_name; destination.parent.mkdir(parents=True, exist_ok=True)
    digest, size, suffix = await stream_upload(file, settings.max_upload_size_mb * 1024 * 1024, destination)
    if db.query(Document).filter_by(project_id=project_id, content_hash=digest).first():
        destination.unlink(missing_ok=True)
        raise HTTPException(409, "Identical document content already exists in this project")
    document = Document(id=document_id, project_id=project_id, original_filename=Path(file.filename or safe_name).name, storage_key=str(destination), extension=suffix, content_hash=digest, size_bytes=size)
    db.add(document); db.flush(); db.add(DocumentRevision(document_id=document.id, revision_number=1, storage_key=str(destination), content_hash=digest)); job = ProcessingJob(document_id=document.id, queue=f"{suffix[1:]}_processing"); db.add(job); db.commit(); db.refresh(document)
    if settings.celery_enabled: process_document_task.delay(str(document.id), str(job.id))
    else: background_tasks.add_task(process_document_background, str(document.id), str(job.id))
    return document

@router.post("/documents/{document_id}/retry", response_model=DocumentOut)
def retry_document(document_id: UUID, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document: raise HTTPException(404, "Document not found")
    job = ProcessingJob(document_id=document.id, queue="document_processing"); db.add(job); document.status = "pending"; document.error_message = None; db.commit()
    if settings.celery_enabled: process_document_task.delay(str(document.id), str(job.id))
    else: background_tasks.add_task(process_document_background, str(document.id), str(job.id))
    return document

@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: UUID, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document:
        raise HTTPException(404, "Document not found")

    stored_path = Path(document.storage_key).resolve()
    upload_root = settings.upload_dir.resolve()
    if upload_root not in stored_path.parents:
        raise HTTPException(500, "Stored document path is outside the configured upload directory")

    db.query(EvidenceRecord).filter(EvidenceRecord.document_id == document.id).delete(synchronize_session=False)
    db.query(ProcessingJob).filter(ProcessingJob.document_id == document.id).delete(synchronize_session=False)
    db.query(DocumentRevision).filter(DocumentRevision.document_id == document.id).delete(synchronize_session=False)
    db.delete(document)
    db.commit()

    # The database row and its cascaded revisions/jobs/evidence are removed first.
    # File cleanup is best-effort so a stale file cannot make a successful delete
    # appear to fail after the database transaction has already completed.
    try:
        stored_path.unlink(missing_ok=True)
        project_dir = stored_path.parent
        if project_dir != upload_root and project_dir.exists() and not any(project_dir.iterdir()):
            project_dir.rmdir()
    except OSError:
        pass

@router.get("/documents/{document_id}/status")
def document_status(document_id: UUID, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document: raise HTTPException(404, "Document not found")
    job = db.query(ProcessingJob).filter_by(document_id=document_id).order_by(ProcessingJob.created_at.desc()).first()
    return {"document_id": document_id, "status": document.status, "job": {"id": str(job.id), "status": job.status, "progress": job.progress} if job else None}

@router.get("/projects/{project_id}/members", response_model=list[MemberOut])
def list_members(project_id: UUID, db: Session = Depends(get_db)): return db.query(StructuralMember).filter_by(project_id=project_id).order_by(StructuralMember.member_id).all()

@router.post("/projects/{project_id}/members/rebuild")
def rebuild_members(project_id: UUID, db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    count = normalize_members(db, project_id); db.commit()
    return {"project_id": project_id, "member_count": count}

@router.get("/projects/{project_id}/members/{member_id}/evidence", response_model=list[EvidenceOut])
def member_evidence(project_id: UUID, member_id: str, db: Session = Depends(get_db)):
    normalized = member_id.replace("-", "")
    return (
        db.query(EvidenceRecord)
        .join(DocumentRevision, EvidenceRecord.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .filter(
            EvidenceRecord.project_id == project_id,
            EvidenceRecord.document_id == Document.id,
            Document.project_id == project_id,
            DocumentRevision.is_current.is_(True),
            or_(EvidenceRecord.original_text.ilike(f"%{member_id}%"), EvidenceRecord.original_text.ilike(f"%{normalized}%")),
        )
        .order_by(EvidenceRecord.created_at.desc())
        .limit(30)
        .all()
    )

@router.post("/projects/{project_id}/schemas", response_model=OutputSchemaOut, status_code=201)
def create_output_schema(project_id: UUID, payload: OutputSchemaCreate, db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    try: validate_schema(payload.schema_definition)
    except SchemaValidationError as exc: raise HTTPException(422, str(exc)) from exc
    latest = db.query(ProjectOutputSchema).filter_by(project_id=project_id, name=payload.name).order_by(ProjectOutputSchema.version.desc()).first()
    schema = ProjectOutputSchema(project_id=project_id, name=payload.name, description=payload.description, schema_definition=payload.schema_definition, version=(latest.version + 1 if latest else 1))
    db.add(schema); db.commit(); db.refresh(schema); return schema

@router.get("/projects/{project_id}/schemas", response_model=list[OutputSchemaOut])
def list_output_schemas(project_id: UUID, db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    return db.query(ProjectOutputSchema).filter_by(project_id=project_id, is_active=True).order_by(ProjectOutputSchema.name, ProjectOutputSchema.version.desc()).all()

@router.get("/projects/{project_id}/schemas/{schema_id}", response_model=OutputSchemaOut)
def get_output_schema(project_id: UUID, schema_id: UUID, db: Session = Depends(get_db)):
    schema = db.query(ProjectOutputSchema).filter_by(id=schema_id, project_id=project_id).one_or_none()
    if not schema: raise HTTPException(404, "Schema not found")
    return schema

@router.patch("/projects/{project_id}/schemas/{schema_id}", response_model=OutputSchemaOut)
def update_output_schema(project_id: UUID, schema_id: UUID, payload: OutputSchemaUpdate, db: Session = Depends(get_db)):
    current = db.query(ProjectOutputSchema).filter_by(id=schema_id, project_id=project_id).one_or_none()
    if not current: raise HTTPException(404, "Schema not found")
    definition = payload.schema_definition or current.schema_definition
    try: validate_schema(definition)
    except SchemaValidationError as exc: raise HTTPException(422, str(exc)) from exc
    name = payload.name or current.name
    latest = db.query(ProjectOutputSchema).filter_by(project_id=project_id, name=name).order_by(ProjectOutputSchema.version.desc()).first()
    current.is_active = False
    replacement = ProjectOutputSchema(project_id=project_id, name=name, description=payload.description if payload.description is not None else current.description, schema_definition=definition, version=(latest.version + 1 if latest else current.version + 1), is_active=payload.is_active if payload.is_active is not None else True)
    db.add(replacement); db.commit(); db.refresh(replacement); return replacement

@router.delete("/projects/{project_id}/schemas/{schema_id}", status_code=204)
def delete_output_schema(project_id: UUID, schema_id: UUID, db: Session = Depends(get_db)):
    schema = db.query(ProjectOutputSchema).filter_by(id=schema_id, project_id=project_id).one_or_none()
    if not schema: raise HTTPException(404, "Schema not found")
    schema.is_active = False; db.commit()

@router.post("/projects/{project_id}/assistant/chat")
def assistant_chat(project_id: UUID, payload: dict, db: Session = Depends(get_db)):
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip(): raise HTTPException(422, "message is required")
    return evidence_answer(db, project_id, message)

@router.post("/projects/{project_id}/assistant/query", response_model=StructuralQueryOut)
def structural_query(project_id: UUID, payload: StructuralQueryRequest, db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    if (payload.schema_id is None) == (payload.schema_definition is None):
        raise HTTPException(422, "Provide exactly one of schema_id or schema_definition")
    schema_id = payload.schema_id
    schema_version = None
    if schema_id:
        saved = db.query(ProjectOutputSchema).filter_by(id=schema_id, project_id=project_id, is_active=True).one_or_none()
        if not saved: raise HTTPException(404, "Schema not found in this project")
        definition = saved.schema_definition; schema_version = saved.version
    else:
        definition = payload.schema_definition
    try:
        result = execute_structural_query(db, project_id, payload.message, definition, schema_id, schema_version)
        db.commit()
        return result
    except SchemaValidationError as exc:
        raise HTTPException(422, str(exc)) from exc

@router.get("/projects/{project_id}/assistant/queries/{query_id}")
def get_structural_query(project_id: UUID, query_id: UUID, db: Session = Depends(get_db)):
    query = db.query(StructuralQuery).filter_by(id=query_id, project_id=project_id).one_or_none()
    if not query: raise HTTPException(404, "Query not found")
    model_cfg = query.model_configuration if isinstance(query.model_configuration, dict) else {}
    return {
        "query_id": query.id,
        "schema_version": query.schema_version,
        "status": query.validation_status,
        "data": query.extracted_output,
        "missing_fields": query.missing_fields,
        "evidence": query.retrieval_evidence_ids,
        "conflicts": query.conflicts,
        "provenance": model_cfg.get("provenance", []),
    }

@router.get("/projects/{project_id}/assistant/queries", response_model=list[StructuralQueryHistoryOut])
def list_structural_queries(project_id: UUID, db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    return [{"query_id": query.id, "user_message": query.user_message, "schema_id": query.schema_id, "schema_version": query.schema_version, "status": query.validation_status, "created_at": query.created_at} for query in db.query(StructuralQuery).filter_by(project_id=project_id).order_by(StructuralQuery.created_at.desc()).limit(100).all()]

@router.get("/health")
def health(): return {"status": "ok", "service": settings.app_name}

@router.get("/health/ready")
def ready(db: Session = Depends(get_db)): db.execute(func.now()); return {"status": "ready"}

