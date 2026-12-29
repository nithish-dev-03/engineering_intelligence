from pathlib import Path
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session
from .core.config import get_settings
from .database import get_db
from .models import Document, DocumentRevision, EvidenceRecord, ProcessingJob, Project, StructuralMember
from .schemas import DocumentOut, EvidenceOut, MemberOut, ProjectCreate, ProjectOut, ProjectUpdate
from .services.file_validation import validate_and_hash
from .services.assistant import evidence_answer
from .workers.celery_app import process_document_task

router = APIRouter(prefix="/api/v1")
settings = get_settings()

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
async def upload_document(project_id: UUID, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not db.get(Project, project_id): raise HTTPException(404, "Project not found")
    digest, size, suffix = await validate_and_hash(file, settings.max_upload_size_mb * 1024 * 1024)
    if db.query(Document).filter_by(project_id=project_id, content_hash=digest).first(): raise HTTPException(409, "Identical document content already exists in this project")
    document_id = uuid4(); safe_name = f"{document_id}{suffix}"; destination = settings.upload_dir / str(project_id) / safe_name; destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as output:
        while chunk := await file.read(1024 * 1024): output.write(chunk)
    document = Document(id=document_id, project_id=project_id, original_filename=Path(file.filename or safe_name).name, storage_key=str(destination), extension=suffix, content_hash=digest, size_bytes=size)
    db.add(document); db.flush(); db.add(DocumentRevision(document_id=document.id, revision_number=1, storage_key=str(destination), content_hash=digest)); job = ProcessingJob(document_id=document.id, queue=f"{suffix[1:]}_processing"); db.add(job); db.commit(); db.refresh(document)
    try: process_document_task.delay(str(document.id), str(job.id))
    except Exception: pass
    return document

@router.post("/documents/{document_id}/retry", response_model=DocumentOut)
def retry_document(document_id: UUID, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document: raise HTTPException(404, "Document not found")
    job = ProcessingJob(document_id=document.id, queue="document_processing"); db.add(job); document.status = "pending"; document.error_message = None; db.commit()
    try: process_document_task.delay(str(document.id), str(job.id))
    except Exception: pass
    return document

@router.get("/documents/{document_id}/status")
def document_status(document_id: UUID, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if not document: raise HTTPException(404, "Document not found")
    job = db.query(ProcessingJob).filter_by(document_id=document_id).order_by(ProcessingJob.created_at.desc()).first()
    return {"document_id": document_id, "status": document.status, "job": {"id": str(job.id), "status": job.status, "progress": job.progress} if job else None}

@router.get("/projects/{project_id}/members", response_model=list[MemberOut])
def list_members(project_id: UUID, db: Session = Depends(get_db)): return db.query(StructuralMember).filter_by(project_id=project_id).order_by(StructuralMember.member_id).all()

@router.get("/projects/{project_id}/members/{member_id}/evidence", response_model=list[EvidenceOut])
def member_evidence(project_id: UUID, member_id: str, db: Session = Depends(get_db)): return db.query(EvidenceRecord).filter(EvidenceRecord.project_id == project_id, EvidenceRecord.original_text.ilike(f"%{member_id}%")).order_by(EvidenceRecord.created_at.desc()).all()

@router.post("/projects/{project_id}/assistant/chat")
def assistant_chat(project_id: UUID, payload: dict, db: Session = Depends(get_db)):
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip(): raise HTTPException(422, "message is required")
    return evidence_answer(db, project_id, message)

@router.get("/health")
def health(): return {"status": "ok", "service": settings.app_name}

@router.get("/health/ready")
def ready(db: Session = Depends(get_db)): db.execute(func.now()); return {"status": "ready"}

