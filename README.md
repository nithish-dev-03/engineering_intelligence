# Engineering Intelligence Platform

Evidence-first extraction and retrieval for PDF, Excel, DWG, and DXF engineering documents.

## Run

Copy `.env.example` to `.env`, then configure `DATABASE_URL` for your PostgreSQL instance. Install backend dependencies with `cd backend && uv sync`; run the API with `uv run uvicorn app.main:app --reload --port 8000`. Run the UI with `cd frontend && npm install && npm run dev`.

For local development without Redis, keep `CELERY_ENABLED=false`; document processing runs inline. Set it to `true` only when Redis and a Celery worker are available.

PDF and Excel extraction work without an AI key. DXF extraction requires `ezdxf`. DWG conversion requires the separately installed ODA File Converter and `ODA_FILE_CONVERTER_PATH`. Gemini visual interpretation is only invoked when its model and key are configured.

This is decision support, not an engineering approval system. Authentication and CAD generation are not included.

