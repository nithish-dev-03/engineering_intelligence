import re
import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from ..models import EvidenceRecord, ProjectOutputSchema, StructuralMember, StructuralQuery
from ..ai.model_factory import ModelConfigurationError, configured_chat_model
from .dynamic_schema import output_item_schema, validate_schema
from ..retrieval.hybrid_search import retrieve_evidence

MEMBER_ID_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{1,5})\s*-?\s*(\d+[A-Z]?)(?![A-Z0-9])", re.IGNORECASE)

def requested_member_ids(message: str) -> list[str]:
    found: list[str] = []
    for match in MEMBER_ID_RE.finditer(message.upper()):
        value = f"{match.group(1)}-{match.group(2)}"
        if value not in found:
            found.append(value)
    return found

def _field_value(value: Any) -> Any:
    return value.get("value") if isinstance(value, dict) and "value" in value else value

def _field_evidence(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(item) for item in value.get("source_evidence_ids", [])]
    return []

def _normalize_field_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")

def _structured_field(attributes: dict[str, Any], field_name: str, aliases: list[str] | None = None) -> Any:
    """Find a dynamic field, including safe engineering-name aliases."""
    wanted_names = {_normalize_field_name(field_name)}
    wanted_names.update(_normalize_field_name(alias) for alias in (aliases or []))
    aliases: list[tuple[int, Any]] = []
    preferred_prefixes = ("rc_", "reinforced_concrete_", "concrete_", "overall_")

    def walk(value: Any) -> Any:
        if not isinstance(value, dict):
            return None
        for key, candidate in value.items():
            normalized_key = _normalize_field_name(str(key))
            if normalized_key in wanted_names:
                return candidate
            if any(normalized_key.endswith(f"_{wanted}") for wanted in wanted_names):
                priority = next((index for index, prefix in enumerate(preferred_prefixes) if normalized_key.startswith(prefix)), len(preferred_prefixes))
                aliases.append((priority, candidate))
        for candidate in value.values():
            found = walk(candidate)
            if found is not None:
                return found
        return None

    exact = walk(attributes)
    if exact is not None:
        return exact
    return min(aliases, key=lambda item: item[0])[1] if aliases else None

def _member_context(member: StructuralMember | None, member_id: str) -> dict[str, Any]:
    return {"member": member_id, "member_type": member.member_type if member else None, "status": member.status if member else None, "structured_data": member.attributes if member else {}}

def _member_lookup(db: Session, project_id: UUID, member_id: str) -> StructuralMember | None:
    normalized = member_id.replace("-", "")
    return db.query(StructuralMember).filter(
        StructuralMember.project_id == project_id,
        StructuralMember.member_id.in_([member_id, normalized]),
    ).one_or_none()

def _evidence_for_member(db: Session, project_id: UUID, member: StructuralMember | None, member_id: str) -> list[EvidenceRecord]:
    ids = set()
    if member:
        ids.update((member.attributes.get("_provenance", {}) or {}).get("source_evidence_ids", []))
        for value in member.attributes.values():
            ids.update(_field_evidence(value))
    records = []
    if ids:
        records = db.query(EvidenceRecord).filter(EvidenceRecord.project_id == project_id, EvidenceRecord.id.in_(list(ids))).all()
    if not records:
        normalized = member_id.replace("-", "")
        records = db.query(EvidenceRecord).filter(
            EvidenceRecord.project_id == project_id,
            EvidenceRecord.original_text.ilike(f"%{member_id}%") | EvidenceRecord.original_text.ilike(f"%{normalized}%"),
        ).limit(20).all()
    return records

def _ai_extract_missing(message: str, schema: dict[str, Any], rows: list[dict[str, Any]], records: list[EvidenceRecord], members: list[dict[str, Any]]) -> dict[str, Any] | None:
    try:
        model = configured_chat_model("structural_extraction")
    except ModelConfigurationError:
        return None
    if not records:
        return None
    structured_context = "\n\n".join(f"STRUCTURED_MEMBER_JSON={json.dumps(member, default=str)}" for member in members)
    context = "\n\n".join(f"EVIDENCE_ID={record.id}\nLOCATION={record.location}\n{record.original_text[:5000]}" for record in records[:12])
    prompt = f"""Extract only values supported by the supplied evidence.
Question: {message}
Output schema: {json.dumps(schema)}
Current rows, where null means unresolved: {json.dumps(rows)}

Return only JSON with this shape: {{"data": [{{...rows with only schema properties...}}], "evidence": [{{"member": "F1", "field": "width", "evidence_ids": ["exact evidence UUID"]}}]}}.
Do not invent, calculate, rename, or omit schema properties. Keep unresolved values null. Prefer exact values from the complete structured member JSON. Do not infer a dimension's meaning from an unlabeled value. Every non-null value must cite at least one exact EVIDENCE_ID.

COMPLETE STRUCTURED MEMBER DATA:
{structured_context}

SOURCE EVIDENCE:
{context}"""
    try:
        response = model.invoke(prompt)
        content = response.content if hasattr(response, "content") else str(response)
        if isinstance(content, list): content = "".join(str(item) for item in content)
        match = re.search(r"\{.*\}", str(content), re.DOTALL)
        parsed = json.loads(match.group(0)) if match else None
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None

def execute_structural_query(db: Session, project_id: UUID, message: str, schema: dict[str, Any], schema_id: UUID | None = None, schema_version: int | None = None) -> dict[str, Any]:
    validate_schema(schema)
    item_schema = output_item_schema(schema)
    member_ids = requested_member_ids(message)
    if not member_ids:
        member_ids = [member.member_id for member in db.query(StructuralMember).filter_by(project_id=project_id).order_by(StructuralMember.member_id).limit(100).all()]

    properties = item_schema.get("properties", {})
    member_key = next((key for key in properties if key.lower() in {"member", "member_id", "identifier", "id"}), None)
    rows = []
    missing: list[dict[str, Any]] = []
    evidence_payload: dict[str, dict[str, Any]] = {}
    member_context: list[dict[str, Any]] = []
    for member_id in member_ids:
        member = _member_lookup(db, project_id, member_id)
        member_context.append(_member_context(member, member_id))
        records = _evidence_for_member(db, project_id, member, member_id)
        for retrieved in retrieve_evidence(db, project_id, f"{member_id} {message}", top_k=10):
            if retrieved.id not in {record.id for record in records}:
                records.append(retrieved)
        row: dict[str, Any] = {}
        for field_name in properties:
            if field_name == member_key:
                row[field_name] = member_id
                continue
            if field_name.lower() in {"attributes", "structured_data", "complete_data"}:
                candidate = member.attributes if member else None
            else:
                field_schema = properties.get(field_name, {})
                aliases = field_schema.get("aliases", []) if isinstance(field_schema, dict) else []
                candidate = _structured_field(member.attributes, field_name, aliases) if member else None
            value = _field_value(candidate)
            ids = _field_evidence(candidate)
            if value is None:
                row[field_name] = None
                missing.append({"member": member_id, "field": field_name, "reason": "no_supporting_evidence"})
            else:
                row[field_name] = value
                for evidence_id in ids:
                    evidence_payload[evidence_id] = {"evidence_id": evidence_id, "member": member_id, "field": field_name}
        rows.append(row)

        for record in records:
            evidence_payload.setdefault(str(record.id), {"evidence_id": str(record.id), "member": member_id})

    evidence = []
    if evidence_payload:
        source_records = db.query(EvidenceRecord).filter(EvidenceRecord.id.in_(list(evidence_payload))).all()
        for record in source_records:
            item = dict(evidence_payload[str(record.id)])
            item.update({"document_id": str(record.document_id), "revision_id": str(record.revision_id), "source_type": record.source_type, "location": record.location, "source_text": record.original_text, "status": record.status})
            evidence.append(item)
    ai_records = [record for member_id in member_ids for record in _evidence_for_member(db, project_id, _member_lookup(db, project_id, member_id), member_id)]
    ai_result = _ai_extract_missing(message, schema, rows, ai_records, member_context)
    if ai_result and isinstance(ai_result.get("data"), list):
        valid_ids = {str(item["evidence_id"]) for item in evidence}
        ai_evidence = ai_result.get("evidence", [])
        for index, candidate in enumerate(ai_result["data"][:len(rows)]):
            if not isinstance(candidate, dict): continue
            citations = next((item.get("evidence_ids", []) for item in ai_evidence if item.get("member") == member_ids[index]), [])
            if not citations or not set(map(str, citations)).issubset(valid_ids): continue
            for field_name in properties:
                if field_name != member_key and rows[index].get(field_name) is None and candidate.get(field_name) is not None:
                    rows[index][field_name] = candidate[field_name]
                    missing[:] = [item for item in missing if not (item["member"] == member_ids[index] and item["field"] == field_name)]
    status = "completed" if not missing else ("partially_supported" if evidence else "unsupported")
    query = StructuralQuery(project_id=project_id, user_message=message, schema_id=schema_id, schema_version=schema_version, schema_definition=schema, retrieval_evidence_ids=[item["evidence_id"] for item in evidence], extracted_output=rows, missing_fields=missing, conflicts=[], model_configuration={"method": "structured_evidence"}, validation_status=status, completed_at=datetime.now(timezone.utc))
    db.add(query); db.flush()
    return {"query_id": query.id, "schema_version": schema_version, "status": status, "data": rows, "missing_fields": missing, "evidence": evidence, "conflicts": []}
