from sqlalchemy.orm import Session

from ..ai.model_factory import ModelConfigurationError, configured_embedding_model
from ..models import DocumentChunk, DocumentRevision, EvidenceRecord

CHUNK_SIZE = 3500

def _split_text(text: str) -> list[str]:
    clean = " ".join(text.split())
    return [clean[start:start + CHUNK_SIZE] for start in range(0, len(clean), CHUNK_SIZE)] or [""]

def index_revision(db: Session, revision: DocumentRevision, project_id) -> int:
    """Create idempotent, source-aware chunks and batch embeddings when configured."""
    db.query(DocumentChunk).filter_by(revision_id=revision.id).delete(synchronize_session=False)
    evidence = db.query(EvidenceRecord).filter_by(revision_id=revision.id).order_by(EvidenceRecord.created_at, EvidenceRecord.id).all()
    pending: list[tuple[str, dict]] = []
    for record in evidence:
        for part_index, content in enumerate(_split_text(record.original_text or "")):
            pending.append((content, {"evidence_id": str(record.id), "source_type": record.source_type, "location": record.location, "part": part_index}))
    if not pending:
        return 0
    embeddings: list[list[float] | None] = [None] * len(pending)
    model_name = None
    try:
        model = configured_embedding_model()
        model_name = getattr(model, "model", None)
        values = model.embed_documents([item[0] for item in pending])
        if len(values) != len(pending):
            raise RuntimeError("Embedding service returned an unexpected batch size")
        embeddings = values
    except ModelConfigurationError:
        # Keyword and structured retrieval remain available without an AI key.
        pass
    for index, ((content, metadata), embedding) in enumerate(zip(pending, embeddings)):
        db.add(DocumentChunk(project_id=project_id, document_id=revision.document_id, revision_id=revision.id, page_number=metadata.get("location", {}).get("page_number"), chunk_index=index, content=content, chunk_metadata=metadata, embedding=embedding, embedding_model=model_name if embedding else None))
    db.flush()
    return len(pending)
