"""Add dynamic output schemas, document chunks and structural query history."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector

revision = "20261230_01"
down_revision = None
branch_labels = None
depends_on = None


def _table_exists(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _index_exists(table_name: str, index_name: str) -> bool:
    return any(
        index["name"] == index_name
        for index in sa.inspect(op.get_bind()).get_indexes(table_name)
    )

def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    if not _table_exists("project_output_schemas"):
        op.create_table(
            "project_output_schemas",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("description", sa.Text()),
            sa.Column("schema_definition", postgresql.JSONB(), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("project_id", "name", "version", name="uq_project_schema_version"),
        )
    if not _index_exists("project_output_schemas", "ix_project_output_schemas_project_id"):
        op.create_index("ix_project_output_schemas_project_id", "project_output_schemas", ["project_id"])
    if not _table_exists("document_chunks"):
        op.create_table(
            "document_chunks",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
            sa.Column("revision_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("document_revisions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("page_number", sa.Integer()),
            sa.Column("chunk_index", sa.Integer(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("embedding", Vector(768)),
            sa.Column("embedding_model", sa.String(200)),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.UniqueConstraint("revision_id", "chunk_index", name="uq_revision_chunk"),
        )
    for name in ("project_id", "document_id", "revision_id"):
        index_name = f"ix_document_chunks_{name}"
        if not _index_exists("document_chunks", index_name):
            op.create_index(index_name, "document_chunks", [name])
    if not _table_exists("structural_queries"):
        op.create_table(
            "structural_queries",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_message", sa.Text(), nullable=False),
            sa.Column("schema_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("project_output_schemas.id", ondelete="SET NULL")),
            sa.Column("schema_version", sa.Integer()),
            sa.Column("schema_definition", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("retrieval_evidence_ids", postgresql.JSONB(), nullable=False, server_default="[]"),
            sa.Column("extracted_output", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("missing_fields", postgresql.JSONB(), nullable=False, server_default="[]"),
            sa.Column("conflicts", postgresql.JSONB(), nullable=False, server_default="[]"),
            sa.Column("model_configuration", postgresql.JSONB(), nullable=False, server_default="{}"),
            sa.Column("validation_status", sa.String(40), nullable=False, server_default="completed"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("completed_at", sa.DateTime(timezone=True)),
        )
    for table_name, index_name, column_name in (
        ("structural_queries", "ix_structural_queries_project_id", "project_id"),
        ("structural_queries", "ix_structural_queries_schema_id", "schema_id"),
    ):
        if not _index_exists(table_name, index_name):
            op.create_index(index_name, table_name, [column_name])

def downgrade() -> None:
    op.drop_table("structural_queries")
    op.drop_table("document_chunks")
    op.drop_table("project_output_schemas")
