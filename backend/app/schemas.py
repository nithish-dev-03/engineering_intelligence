from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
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

