# Engineering Intelligence Platform

Evidence-first extraction for engineering documents. Every extracted field must retain its source and status; never invent engineering values. Authentication and CAD generation are intentionally out of scope for the local version.

FastAPI routes delegate to services. Deterministic extractors parse documents; AI is optional and never replaces exact CAD measurements. Revisions are immutable from the evidence perspective. Use `uv` for backend dependencies and Docker Compose for PostgreSQL/pgvector and Redis.

