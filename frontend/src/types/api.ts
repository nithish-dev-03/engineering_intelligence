export type ProcessingStatus = 'pending' | 'processing' | 'completed' | 'failed' | 'skipped';
export type EvidenceStatus = 'extracted' | 'ai_interpreted' | 'inferred' | 'conflicting' | 'missing' | 'reviewed' | 'approved' | 'superseded';
export interface Project { id: string; name: string; description: string | null; created_at: string; updated_at: string; document_count: number; }
export interface Document { id: string; original_filename: string; extension: string; size_bytes: number; status: ProcessingStatus; current_revision: number; content_hash: string; error_message: string | null; created_at: string; }
export interface ProcessingJob { id: string; status: ProcessingStatus; progress: number; }
export interface DocumentStatus { document_id: string; status: ProcessingStatus; job: ProcessingJob | null; }
export interface Member { id: string; member_id: string; member_type: string; attributes: Record<string, unknown>; status: string; }
export interface Evidence { id: string; document_id: string; revision_id: string; source_type: string; location: Record<string, unknown>; original_text: string; extraction_method: string; status: EvidenceStatus; }
export interface AssistantSource { evidence_id: string; source_type: string; location: Record<string, unknown>; original_text: string; status: EvidenceStatus; }
export interface AssistantResponse { answer: string; verified: boolean; sources: AssistantSource[]; }
export interface OutputSchema { id: string; project_id: string; name: string; description: string | null; schema_definition: Record<string, unknown>; version: number; is_active: boolean; created_at: string; updated_at: string; }
export interface FieldProvenance {
  value: unknown;
  unit?: string | null;
  origin: 'extracted' | 'derived' | 'identifier';
  status: string;
  evidence_ids?: string[];
  formula?: string;
  dependencies?: string[];
  dependency_values?: Record<string, unknown>;
  dependency_units?: Record<string, string | null>;
  missing_dependencies?: string[];
  conflicting_dependencies?: string[];
  error?: string | null;
}
export interface MemberProvenance {
  member: string | null;
  fields: Record<string, FieldProvenance>;
}
export interface StructuralQueryResponse {
  query_id: string;
  schema_version: number | null;
  status: string;
  data: unknown;
  missing_fields: Array<Record<string, unknown>>;
  evidence: Array<Record<string, unknown>>;
  conflicts: Array<Record<string, unknown>>;
  provenance?: MemberProvenance[];
}
export interface ApiError { detail?: string; message?: string; }

