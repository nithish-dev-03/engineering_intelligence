from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .api import router
from .core.config import get_settings
from .database import Base, engine
from . import models  # noqa: F401

settings = get_settings(); app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(router)

@app.get("/health")
def root_health():
    return {"status": "ok", "service": settings.app_name}

@app.get("/")
def root():
    return {"name": settings.app_name, "docs": "/docs", "api": "/api/v1"}

@app.on_event("startup")
def startup():
    if settings.app_env == "development": Base.metadata.create_all(bind=engine)

