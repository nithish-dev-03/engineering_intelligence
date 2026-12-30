from functools import lru_cache
from pathlib import Path
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # Support both `uvicorn` from the repository root and from `backend/`.
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore", case_sensitive=False)
    app_name: str = "Engineering Intelligence Platform"
    app_env: str = "development"
    debug: bool = True
    log_level: str = "INFO"
    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    frontend_url: str = "http://localhost:5173"
    database_url: str = "postgresql+psycopg://engineering_user:change_me@localhost:5432/engineering_intelligence"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    celery_enabled: bool = False
    google_api_key: str | None = None
    chat_model: str | None = None
    embedding_model: str | None = None
    pdf_read_model: str | None = None
    structural_extraction_model: str | None = None
    embedding_dimensions: int = 768
    ai_temperature: float = 0
    ai_max_retries: int = 2
    ai_timeout: int = 120
    storage_root: Path = Path("storage")
    upload_dir: Path = Path("storage/uploads")
    processed_dir: Path = Path("storage/processed")
    preview_dir: Path = Path("storage/previews")
    temp_dir: Path = Path("storage/temp")
    artifact_dir: Path = Path("storage/artifacts")
    max_upload_size_mb: int = 500
    max_documents_per_project: int = 100
    pdf_render_dpi: int = 180
    retrieval_top_k: int = 10
    semantic_retrieval_weight: float = 0.5
    keyword_retrieval_weight: float = 0.5
    max_evidence_context_chars: int = 24000
    cors_origins: str = "http://localhost:5173"

    @field_validator("embedding_dimensions")
    @classmethod
    def positive_dimensions(cls, value: int) -> int:
        if value <= 0: raise ValueError("EMBEDDING_DIMENSIONS must be positive")
        return value

    def ensure_storage(self) -> None:
        for directory in (self.storage_root, self.upload_dir, self.processed_dir, self.preview_dir, self.temp_dir, self.artifact_dir): directory.mkdir(parents=True, exist_ok=True)

    @property
    def cors_origin_list(self) -> list[str]: return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

@lru_cache
def get_settings() -> Settings:
    settings = Settings(); settings.ensure_storage(); return settings

