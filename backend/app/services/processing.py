from pathlib import Path
from sqlalchemy.orm import Session
from ..models import Document, DocumentRevision, ProcessingJob, ProcessingStatus
from .extractors import extract_document

def process_document(db: Session, document: Document, job: ProcessingJob) -> None:
    job.status = ProcessingStatus.processing.value
    document.status = ProcessingStatus.processing.value
    db.commit()
    try:
        revision = db.query(DocumentRevision).filter_by(document_id=document.id, is_current=True).one()
        extract_document(Path(revision.storage_key), db, document, revision)
        job.status = ProcessingStatus.completed.value; job.progress = 100; document.status = ProcessingStatus.completed.value
    except Exception as exc:
        job.status = ProcessingStatus.failed.value; job.error_message = str(exc)[:2000]; document.status = ProcessingStatus.failed.value; document.error_message = str(exc)[:2000]
    db.commit()

