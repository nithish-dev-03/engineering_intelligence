import math
import re
from typing import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..core.config import Settings, get_settings

VECTOR_DIM_RE = re.compile(r"^vector\((\d+)\)$", re.IGNORECASE)


class ModelConfigurationError(RuntimeError):
    pass


class EmbeddingDimensionError(ValueError):
    pass


class EmbeddingModelMismatchError(ValueError):
    pass


def configured_chat_model(purpose: str = "chat"):
    settings = get_settings()
    if not settings.google_api_key or not settings.chat_model:
        raise ModelConfigurationError("GOOGLE_API_KEY and CHAT_MODEL must be configured for conversational AI")
    from langchain_google_genai import ChatGoogleGenerativeAI

    model_name = (
        settings.structural_extraction_model
        if purpose == "structural_extraction" and settings.structural_extraction_model
        else settings.chat_model
    )
    return ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=settings.google_api_key,
        temperature=settings.ai_temperature,
        max_retries=settings.ai_max_retries,
        timeout=settings.ai_timeout,
    )


def configured_embedding_model():
    settings = get_settings()
    if not settings.google_api_key or not settings.embedding_model:
        raise ModelConfigurationError("GOOGLE_API_KEY and EMBEDDING_MODEL must be configured for embeddings")
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(
        model=settings.embedding_model,
        google_api_key=settings.google_api_key,
        dimensions=settings.embedding_dimensions,
    )


def get_database_embedding_dimension(db: Session) -> int | None:
    """Return the declared pgvector dimension of document_chunks.embedding on PostgreSQL."""
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return None
    row = db.execute(
        text(
            """
            SELECT format_type(a.atttypid, a.atttypmod) AS col_type
            FROM pg_attribute a
            JOIN pg_class c ON a.attrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            WHERE n.nspname = current_schema()
              AND c.relname = 'document_chunks'
              AND a.attname = 'embedding'
              AND NOT a.attisdropped
            """
        )
    ).scalar_one_or_none()
    if not isinstance(row, str):
        return None
    match = VECTOR_DIM_RE.match(row.strip())
    return int(match.group(1)) if match else None


def get_model_column_embedding_dimension() -> int | None:
    """Return the SQLAlchemy model's configured pgvector dimension."""
    from ..models import DocumentChunk

    dim = getattr(DocumentChunk.__table__.c.embedding.type, "dim", None)
    return int(dim) if isinstance(dim, int) else None


def ensure_embedding_dimension_compatibility(
    db: Session,
    settings: Settings | None = None,
) -> int:
    """Validate that configured embedding_dimensions match the model and DB vector column."""
    cfg = settings or get_settings()
    configured_dim = int(cfg.embedding_dimensions)

    db_dim = get_database_embedding_dimension(db)
    if db_dim is not None and db_dim != configured_dim:
        raise EmbeddingDimensionError(
            f"Configured EMBEDDING_DIMENSIONS ({configured_dim}) does not match database "
            f"column document_chunks.embedding vector({db_dim}). Migrate the vector column "
            "and reindex all current document revisions before persisting or querying embeddings."
        )

    model_dim = get_model_column_embedding_dimension()
    if model_dim is not None and model_dim != configured_dim:
        raise EmbeddingDimensionError(
            f"Configured EMBEDDING_DIMENSIONS ({configured_dim}) does not match ORM column "
            f"DocumentChunk.embedding vector({model_dim}). Restart with consistent settings "
            "or run a vector-column migration and full reindex."
        )
    return configured_dim


def validate_embedding_vector(
    vector: Sequence[float] | object,
    *,
    expected_dimensions: int | None = None,
    db_dimensions: int | None = None,
) -> list[float]:
    """Validate that an embedding vector has the exact expected dimension and finite numeric values."""
    if not isinstance(vector, (list, tuple)):
        raise EmbeddingDimensionError("Embedding vector must be a sequence of numbers")
    target_dim = int(expected_dimensions) if expected_dimensions is not None else int(get_settings().embedding_dimensions)
    if db_dimensions is not None and db_dimensions != target_dim:
        raise EmbeddingDimensionError(
            f"Embedding dimension configuration ({target_dim}) does not match database "
            f"vector({db_dimensions}) column. Migrate and reindex before continuing."
        )
    if len(vector) != target_dim:
        raise EmbeddingDimensionError(
            f"Embedding vector length ({len(vector)}) does not match expected dimension ({target_dim})."
        )
    normalized: list[float] = []
    for idx, value in enumerate(vector):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EmbeddingDimensionError(f"Embedding value at index {idx} is not a real number: {value!r}")
        float_val = float(value)
        if not math.isfinite(float_val):
            raise EmbeddingDimensionError(f"Embedding value at index {idx} is not finite: {value!r}")
        normalized.append(float_val)
    return normalized
