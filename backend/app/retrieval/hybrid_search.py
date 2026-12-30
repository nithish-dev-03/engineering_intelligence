import logging
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..ai.model_factory import ModelConfigurationError, configured_embedding_model
from ..models import DocumentChunk, EvidenceRecord

logger = logging.getLogger(__name__)

def retrieve_chunks(db: Session, project_id, query: str, top_k: int = 10) -> list[DocumentChunk]:
    terms = [term for term in query.split() if len(term) > 1][:12]
    keyword_filter = or_(*[DocumentChunk.content.ilike(f"%{term}%") for term in terms]) if terms else True
    keyword = db.query(DocumentChunk).filter(DocumentChunk.project_id == project_id, keyword_filter).limit(top_k).all()
    results = {str(item.id): item for item in keyword}
    try:
        model = configured_embedding_model()
        vector = model.embed_query(query)
        semantic = db.query(DocumentChunk).filter(DocumentChunk.project_id == project_id, DocumentChunk.embedding.is_not(None)).order_by(DocumentChunk.embedding.cosine_distance(vector)).limit(top_k).all()
        results.update({str(item.id): item for item in semantic})
    except ModelConfigurationError:
        pass
    except Exception:
        logger.exception("Semantic retrieval failed; returning keyword results")
        # A failed semantic query aborts the current PostgreSQL transaction.
        # Reset it so the structured/member lookup can continue using the
        # keyword results gathered above.
        db.rollback()
    return list(results.values())[:top_k]

def retrieve_evidence(db: Session, project_id, query: str, top_k: int = 10) -> list[EvidenceRecord]:
    chunks = retrieve_chunks(db, project_id, query, top_k)
    evidence_ids = [chunk.chunk_metadata.get("evidence_id") for chunk in chunks if chunk.chunk_metadata.get("evidence_id")]
    if not evidence_ids:
        return []
    records = db.query(EvidenceRecord).filter(EvidenceRecord.project_id == project_id, EvidenceRecord.id.in_(evidence_ids)).all()
    by_id = {str(record.id): record for record in records}
    return [by_id[evidence_id] for evidence_id in evidence_ids if evidence_id in by_id]
