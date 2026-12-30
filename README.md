# Engineering Intelligence Platform

Evidence-first extraction and retrieval for PDF and Excel engineering documents.

## Run

Copy `.env.example` to `.env`, then configure `DATABASE_URL` for your PostgreSQL instance. Install backend dependencies with `cd backend && uv sync`; run the API with `uv run uvicorn app.main:app --reload --port 8000`. Run the UI with `cd frontend && npm install && npm run dev`.

For local development without Redis, keep `CELERY_ENABLED=false`; document processing runs inline. Set it to `true` only when Redis and a Celery worker are available.

PDF and Excel extraction work without an AI key. Gemini interpretation is optional and only invoked when its model and key are configured.

This is decision support, not an engineering approval system. Authentication and CAD generation are not included.

## Dynamic structural queries

Projects now support versioned JSON output schemas through the schema endpoints under `/api/v1/projects/{project_id}/schemas`. A structural query accepts either a saved `schema_id` or a temporary `schema_definition` together with a natural-language member question. Requested properties that have no supporting evidence are returned as `null`; query history retains the schema version, output, missing fields and evidence identifiers.

The ingestion pipeline preserves PDF page and Excel sheet evidence, creates idempotent source-aware chunks, and stores optional Gemini embeddings in PostgreSQL with pgvector. Retrieval uses exact project-scoped evidence and keyword chunks, with semantic pgvector retrieval when `GOOGLE_API_KEY` and `EMBEDDING_MODEL` are configured.

After pulling these changes, apply the database migration from the backend directory:

```bash
uv run alembic upgrade head
```

The frontend assistant includes a temporary JSON Schema editor, saved-schema selection, schema persistence, structural query submission, tabular results, null/missing-field indicators and source evidence details.

