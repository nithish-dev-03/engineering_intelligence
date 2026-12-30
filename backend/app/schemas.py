from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from typing import Any
class ProjectCreate(BaseModel): name: str = Field(min_length=1, max_length=200); description: str | None = None
class ProjectUpdate(BaseModel): name: str | None = Field(default=None, min_length=1, max_length=200); description: str | None = None
class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; name: str; description: str | None; created_at: datetime; updated_at: datetime; document_count: int = 0
class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; original_filename: str; extension: str; size_bytes: int; status: str; current_revision: int; content_hash: str; error_message: str | None; created_at: datetime
class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; document_id: UUID; revision_id: UUID; source_type: str; location: dict; original_text: str; extraction_method: str; status: str
class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; member_id: str; member_type: str; attributes: dict; status: str

class OutputSchemaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    schema_definition: dict[str, Any]

class OutputSchemaUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    schema_definition: dict[str, Any] | None = None
    is_active: bool | None = None

class OutputSchemaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID; project_id: UUID; name: str; description: str | None
    schema_definition: dict[str, Any]; version: int; is_active: bool
    created_at: datetime; updated_at: datetime

class StructuralQueryRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    schema_id: UUID | None = None
    schema_definition: dict[str, Any] | None = None

class StructuralQueryOut(BaseModel):
    query_id: UUID
    schema_version: int | None
    status: str
    data: Any
    missing_fields: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    provenance: list[dict[str, Any]] = Field(default_factory=list)

class StructuralQueryHistoryOut(BaseModel):
    query_id: UUID
    user_message: str
    schema_id: UUID | None
    schema_version: int | None
    status: str
    created_at: datetime

