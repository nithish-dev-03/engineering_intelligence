from sqlalchemy.orm import Session

from ..ai.model_factory import (
    ModelConfigurationError,
    configured_embedding_model,
    ensure_embedding_dimension_compatibility,
    validate_embedding_vector,
)
from ..core.config import get_settings
from ..models import Document, DocumentChunk, DocumentRevision, EvidenceRecord

CHUNK_SIZE = 3500


def _split_text(text: str) -> list[str]:
    clean = " ".join(text.split())
    return [clean[start:start + CHUNK_SIZE] for start in range(0, len(clean), CHUNK_SIZE)] or [""]


def index_revision(db: Session, revision: DocumentRevision, project_id) -> int:
    """Create idempotent, source-aware chunks and validated batch embeddings when configured."""
    db.query(DocumentChunk).filter_by(revision_id=revision.id).delete(synchronize_session=False)
    evidence = (
        db.query(EvidenceRecord)
        .filter_by(revision_id=revision.id, project_id=project_id, document_id=revision.document_id)
        .order_by(EvidenceRecord.created_at, EvidenceRecord.id)
        .all()
    )
    pending: list[tuple[str, dict]] = []
    for record in evidence:
        for part_index, content in enumerate(_split_text(record.original_text or "")):
            pending.append(
                (
                    content,
                    {
                        "evidence_id": str(record.id),
                        "source_type": record.source_type,
                        "location": record.location,
                        "part": part_index,
                    },
                )
            )
    if not pending:
        return 0

    embeddings: list[list[float] | None] = [None] * len(pending)
    model_name: str | None = None
    embedding_dims: int | None = None
    try:
        settings = get_settings()
        model = configured_embedding_model()
        expected_dim = ensure_embedding_dimension_compatibility(db, settings)
        model_name = getattr(model, "model", None) or settings.embedding_model
        if not model_name:
            raise ModelConfigurationError("Embedding model name must be configured before indexing embeddings")
        raw_values = model.embed_documents([item[0] for item in pending])
        if len(raw_values) != len(pending):
            raise RuntimeError("Embedding service returned an unexpected batch size")
        embeddings = [
            validate_embedding_vector(value, expected_dimensions=expected_dim)
            for value in raw_values
        ]
        embedding_dims = expected_dim
    except ModelConfigurationError:
        # Keyword and structured retrieval remain available without an AI key.
        pass

    for index, ((content, metadata), embedding) in enumerate(zip(pending, embeddings)):
        chunk_meta = dict(metadata)
        if embedding is not None:
            chunk_meta["embedding_model"] = model_name
            chunk_meta["embedding_dimensions"] = embedding_dims
        db.add(
            DocumentChunk(
                project_id=project_id,
                document_id=revision.document_id,
                revision_id=revision.id,
                page_number=metadata.get("location", {}).get("page_number"),
                chunk_index=index,
                content=content,
                chunk_metadata=chunk_meta,
                embedding=embedding,
                embedding_model=model_name if embedding is not None else None,
                embedding_dimensions=embedding_dims if embedding is not None else None,
            )
        )
    db.flush()
    return len(pending)


def reindex_project_embeddings(db: Session, project_id) -> dict[str, int | str | None]:
    """Safely reindex all current document revisions for a project using the active embedding model.

    Reindexing strategy when changing embedding model or dimensions:
    1. If changing dimensions, apply an Alembic migration altering `document_chunks.embedding`
       to `vector(<new_dim>)` and clearing incompatible legacy vectors (never casting silently).
    2. Update `EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS` together in configuration.
    3. Call `reindex_project_embeddings` to regenerate all chunks for current revisions cleanly
       so incompatible embedding models are never mixed in similarity queries.
    """
    settings = get_settings()
    expected_dim = ensure_embedding_dimension_compatibility(db, settings)
    revisions = (
        db.query(DocumentRevision)
        .join(Document, DocumentRevision.document_id == Document.id)
        .filter(Document.project_id == project_id, DocumentRevision.is_current.is_(True))
        .order_by(DocumentRevision.created_at, DocumentRevision.id)
        .all()
    )
    chunk_count = 0
    for revision in revisions:
        chunk_count += index_revision(db, revision, project_id)
    return {
        "revisions_reindexed": len(revisions),
        "chunks_indexed": chunk_count,
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": expected_dim,
    }
