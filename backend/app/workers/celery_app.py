from celery import Celery
from ..core.config import get_settings
from ..database import SessionLocal
from ..models import Document, ProcessingJob
from ..services.processing import process_document

settings = get_settings()
celery_app = Celery("engineering_intelligence", broker=settings.celery_broker_url, backend=settings.celery_result_backend)

@celery_app.task(name="process_document")
def process_document_task(document_id: str, job_id: str):
    db = SessionLocal()
    try: process_document(db, db.get(Document, document_id), db.get(ProcessingJob, job_id))
    finally: db.close()

