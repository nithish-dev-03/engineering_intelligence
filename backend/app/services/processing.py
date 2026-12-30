from pathlib import Path
from sqlalchemy.orm import Session
from ..models import Document, DocumentRevision, ProcessingJob, ProcessingStatus
from .extractors import extract_document
from .member_extraction import normalize_members
from .indexing import index_revision

def process_document(db: Session, document: Document, job: ProcessingJob) -> None:
    job.status = ProcessingStatus.processing.value
    document.status = ProcessingStatus.processing.value
    db.commit()
    try:
        revision = db.query(DocumentRevision).filter_by(document_id=document.id, is_current=True).one()
        extract_document(Path(revision.storage_key), db, document, revision)
        db.flush()
        index_revision(db, revision, document.project_id)
        db.flush()
        # Make the document available as soon as exact PDF/Excel evidence has
        # been extracted. AI enrichment is deliberately a second phase so a
        # slow model response cannot keep the upload in "processing".
        normalize_members(db, document.project_id, use_ai=False)
        job.status = ProcessingStatus.completed.value; job.progress = 100; document.status = ProcessingStatus.completed.value
        db.commit()
        try:
            normalize_members(db, document.project_id, use_ai=True)
            db.commit()
        except Exception:
            # Deterministic extraction has already completed successfully.
            # AI enrichment is optional and can be retried through rebuild.
            db.rollback()
    except Exception as exc:
        job.status = ProcessingStatus.failed.value; job.error_message = str(exc)[:2000]; document.status = ProcessingStatus.failed.value; document.error_message = str(exc)[:2000]
    db.commit()

