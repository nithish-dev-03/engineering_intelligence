import re
from sqlalchemy.orm import Session
from ..models import EvidenceRecord
def evidence_answer(db: Session, project_id, question: str) -> dict:
    member_ids = re.findall(r"\b[A-Z]{1,4}\d+\b", question.upper()); query = db.query(EvidenceRecord).filter(EvidenceRecord.project_id == project_id)
    if member_ids: query = query.filter(*[EvidenceRecord.original_text.ilike(f"%{member}%") for member in member_ids])
    records = query.order_by(EvidenceRecord.created_at.desc()).limit(10).all()
    if not records: return {"answer": "I could not verify that from the uploaded project evidence.", "verified": False, "sources": []}
    return {"answer": "Relevant uploaded evidence was found. Review the quoted source records before relying on any engineering value.", "verified": True, "sources": [{"evidence_id": str(r.id), "source_type": r.source_type, "location": r.location, "original_text": r.original_text, "status": r.status} for r in records]}

