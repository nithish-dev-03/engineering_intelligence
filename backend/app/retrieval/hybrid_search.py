import logging
from collections.abc import Collection
from typing import Any
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..ai.model_factory import (
    EmbeddingDimensionError,
    ModelConfigurationError,
    configured_embedding_model,
    ensure_embedding_dimension_compatibility,
    validate_embedding_vector,
)
from ..core.config import get_settings
from ..models import Document, DocumentChunk, DocumentRevision, EvidenceRecord

logger = logging.getLogger(__name__)


def _scope_to_valid_revisions(query, model, project_id, revision_ids: Collection[UUID] | None = None):
    scoped = (
        query.join(DocumentRevision, model.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .filter(
            model.project_id == project_id,
            model.document_id == Document.id,
            Document.project_id == project_id,
        )
    )
    if revision_ids is not None:
        ids = list(revision_ids)
        if not ids:
            return scoped.filter(False)
        return scoped.filter(DocumentRevision.id.in_(ids))
    return scoped.filter(DocumentRevision.is_current.is_(True))


def retrieve_chunks(
    db: Session,
    project_id,
    query: str,
    top_k: int = 10,
    *,
    revision_ids: Collection[UUID] | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> list[DocumentChunk]:
    """Retrieve keyword + semantic chunks scoped to project and valid revisions.

    Semantic retrieval runs inside a SAVEPOINT (`db.begin_nested()`) so failures
    never roll back unrelated pending changes on the caller's session.
    """
    terms = [term for term in query.split() if len(term) > 1][:12]
    keyword_filter = or_(*[DocumentChunk.content.ilike(f"%{term}%") for term in terms]) if terms else True
    keyword_query = _scope_to_valid_revisions(
        db.query(DocumentChunk), DocumentChunk, project_id, revision_ids
    ).filter(keyword_filter)
    keyword = keyword_query.limit(top_k).all()
    results = {str(item.id): item for item in keyword}

    semantic_info: dict[str, Any] = {
        "keyword_count": len(keyword),
        "semantic_attempted": False,
        "semantic_count": 0,
        "semantic_error": None,
        "embedding_model": None,
        "embedding_dimensions": None,
    }

    try:
        settings = get_settings()
        model = configured_embedding_model()
        expected_dim = ensure_embedding_dimension_compatibility(db, settings)
        model_name = getattr(model, "model", None) or settings.embedding_model
        if not model_name:
            raise ModelConfigurationError("Embedding model name must be configured for semantic retrieval")
        semantic_info["semantic_attempted"] = True
        semantic_info["embedding_model"] = model_name
        semantic_info["embedding_dimensions"] = expected_dim

        raw_vector = model.embed_query(query)
        vector = validate_embedding_vector(raw_vector, expected_dimensions=expected_dim)

        with db.begin_nested():
            semantic = (
                _scope_to_valid_revisions(
                    db.query(DocumentChunk), DocumentChunk, project_id, revision_ids
                )
                .filter(
                    DocumentChunk.embedding.is_not(None),
                    DocumentChunk.embedding_model == model_name,
                    DocumentChunk.embedding_dimensions == expected_dim,
                )
                .order_by(DocumentChunk.embedding.cosine_distance(vector))
                .limit(top_k)
                .all()
            )
        semantic_info["semantic_count"] = len(semantic)
        results.update({str(item.id): item for item in semantic})
    except ModelConfigurationError as exc:
        semantic_info["semantic_error"] = f"model_not_configured: {exc}"
    except EmbeddingDimensionError as exc:
        logger.warning("Semantic retrieval skipped due to embedding dimension mismatch: %s", exc)
        semantic_info["semantic_error"] = f"embedding_dimension_mismatch: {exc}"
    except Exception as exc:
        logger.exception("Semantic retrieval failed; returning keyword results without rolling back outer transaction")
        semantic_info["semantic_error"] = f"{type(exc).__name__}: {exc}"

    if diagnostics is not None:
        diagnostics.update(semantic_info)
    return list(results.values())[:top_k]


def retrieve_evidence(
    db: Session,
    project_id,
    query: str,
    top_k: int = 10,
    *,
    revision_ids: Collection[UUID] | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> list[EvidenceRecord]:
    """Retrieve EvidenceRecord rows scoped strictly to the project and valid revisions."""
    chunks = retrieve_chunks(
        db,
        project_id,
        query,
        top_k,
        revision_ids=revision_ids,
        diagnostics=diagnostics,
    )
    chunk_pairs: list[tuple[str, UUID]] = []
    for chunk in chunks:
        ev_id = chunk.chunk_metadata.get("evidence_id") if isinstance(chunk.chunk_metadata, dict) else None
        if ev_id:
            chunk_pairs.append((str(ev_id), chunk.revision_id))
    if not chunk_pairs:
        return []

    evidence_uuids: list[UUID] = []
    for ev_id, _ in chunk_pairs:
        try:
            evidence_uuids.append(UUID(ev_id))
        except (ValueError, TypeError):
            continue
    if not evidence_uuids:
        return []

    records = (
        _scope_to_valid_revisions(
            db.query(EvidenceRecord), EvidenceRecord, project_id, revision_ids
        )
        .filter(EvidenceRecord.id.in_(evidence_uuids))
        .all()
    )
    by_id = {str(record.id): record for record in records}
    ordered: list[EvidenceRecord] = []
    seen: set[str] = set()
    for ev_id, expected_revision_id in chunk_pairs:
        record = by_id.get(ev_id)
        if record is None or ev_id in seen:
            continue
        # Ensure chunk metadata cannot point at an evidence record from another revision.
        if record.revision_id != expected_revision_id:
            continue
        seen.add(ev_id)
        ordered.append(record)
    return ordered
