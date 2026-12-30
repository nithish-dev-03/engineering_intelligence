"""Track embedding_dimensions on document_chunks and guard against dimension drift."""

import os

from alembic import op
import sqlalchemy as sa


revision = "20261230_03"
down_revision = "20261230_02"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    return any(
        col["name"] == column_name
        for col in sa.inspect(op.get_bind()).get_columns(table_name)
    )


def _index_exists(table_name: str, index_name: str) -> bool:
    return any(
        index["name"] == index_name
        for index in sa.inspect(op.get_bind()).get_indexes(table_name)
    )


def upgrade() -> None:
    if not _column_exists("document_chunks", "embedding_dimensions"):
        op.add_column(
            "document_chunks",
            sa.Column("embedding_dimensions", sa.Integer(), nullable=True),
        )

    # Backfill embedding_dimensions from the actual PostgreSQL vector(N) column
    # definition and fail loudly if EMBEDDING_DIMENSIONS env var disagrees.
    configured_raw = os.getenv("EMBEDDING_DIMENSIONS")
    configured_dim = int(configured_raw) if configured_raw and configured_raw.isdigit() else 768
    op.execute(
        f"""
        DO $$
        DECLARE
            col_type text;
            actual_dim integer;
        BEGIN
            SELECT format_type(a.atttypid, a.atttypmod)
            INTO col_type
            FROM pg_attribute a
            JOIN pg_class c ON a.attrelid = c.oid
            JOIN pg_namespace n ON c.relnamespace = n.oid
            WHERE n.nspname = current_schema()
              AND c.relname = 'document_chunks'
              AND a.attname = 'embedding'
              AND NOT a.attisdropped;

            IF col_type ~ '^vector\\([0-9]+\\)$' THEN
                actual_dim := substring(col_type FROM '^vector\\(([0-9]+)\\)$')::integer;
                IF actual_dim <> {configured_dim} THEN
                    RAISE EXCEPTION
                        'EMBEDDING_DIMENSIONS (%) does not match document_chunks.embedding (%). '
                        'Write a dedicated migration to alter the vector column and reindex all current revisions.',
                        {configured_dim}, col_type;
                END IF;
                UPDATE document_chunks
                SET embedding_dimensions = actual_dim
                WHERE embedding IS NOT NULL
                  AND embedding_dimensions IS NULL;
            END IF;
        END $$;
        """
    )

    if not _index_exists("document_chunks", "ix_document_chunks_project_model_dim"):
        op.create_index(
            "ix_document_chunks_project_model_dim",
            "document_chunks",
            ["project_id", "embedding_model", "embedding_dimensions"],
        )


def downgrade() -> None:
    if _index_exists("document_chunks", "ix_document_chunks_project_model_dim"):
        op.drop_index("ix_document_chunks_project_model_dim", table_name="document_chunks")
    if _column_exists("document_chunks", "embedding_dimensions"):
        op.drop_column("document_chunks", "embedding_dimensions")
