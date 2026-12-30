"""Convert legacy JSON embeddings to the pgvector column type."""

from alembic import op


revision = "20261230_02"
down_revision = "20261230_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older development databases may have been created before DocumentChunk
    # used pgvector. Preserve valid JSON arrays and discard only malformed
    # legacy values; the next indexing run will recreate missing embeddings.
    op.execute(
        """
        DO $$
        DECLARE column_type text;
        BEGIN
            SELECT data_type
            INTO column_type
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'document_chunks'
              AND column_name = 'embedding';

            IF column_type = 'json' OR column_type = 'jsonb' THEN
                ALTER TABLE document_chunks
                ALTER COLUMN embedding TYPE vector(768)
                USING CASE
                    WHEN embedding IS NULL THEN NULL
                    WHEN jsonb_typeof(embedding::jsonb) = 'array'
                        THEN embedding::text::vector
                    ELSE NULL
                END;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE document_chunks
        ALTER COLUMN embedding TYPE jsonb
        USING to_jsonb(embedding::text)
        """
    )
