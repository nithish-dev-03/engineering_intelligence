import copy
import json
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from ..ai.model_factory import ModelConfigurationError, configured_chat_model
from ..core.config import get_settings
from ..formulas import (
    canonical_unit_symbol,
    evaluate_member_formulas,
    validate_object_formulas,
)
from ..models import Document, DocumentRevision, EvidenceRecord, StructuralMember, StructuralQuery
from ..retrieval.hybrid_search import retrieve_evidence
from .dynamic_schema import (
    SchemaValidationError,
    effective_nullable_schema,
    output_item_schema,
    root_output_kind,
    validate_output_against_schema,
    validate_schema,
    value_matches_field_schema,
)
from .member_extraction import BEAM_ROW_RE, CALLOUT_RE, FOUNDATION_ROW_RE

MEMBER_ID_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{1,5})\s*-?\s*(\d+[A-Z]?)(?![A-Z0-9])", re.IGNORECASE)

# Longest units first so e.g. "mm" matches before "m" and "kn/m" before "kn".
UNIT_PATTERN = r"(?:kN/m|N/mm2|N/mm²|MPa|deg|mm|cm|in|ft|kN|kg|m|t|%)"
UNIT_RE = re.compile(rf"({UNIT_PATTERN})(?![A-Za-z0-9_])", re.IGNORECASE)
NUMBER_WITH_UNIT_RE = re.compile(
    rf"^\s*([+-]?\d+(?:\.\d+)?)\s*({UNIT_PATTERN})?\s*$",
    re.IGNORECASE,
)

SAFE_FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "thickness": ("rc_thickness", "reinforced_concrete_thickness", "concrete_thickness", "thk"),
    "width": ("overall_width", "member_width", "footing_width", "beam_width", "rc_width"),
    "length": ("overall_length", "member_length", "footing_length", "span_length", "rc_length"),
    "depth": ("overall_depth", "member_depth", "beam_depth", "rc_depth"),
    "height": ("overall_height", "member_height", "rc_height"),
    "top_level": ("t_l", "top_lvl", "level"),
    "concrete_grade": ("grade", "concrete"),
}

UNIT_CANONICAL: dict[str, str] = {
    "mm": "mm",
    "cm": "cm",
    "m": "m",
    "in": "in",
    "ft": "ft",
    "kn": "kN",
    "kn/m": "kN/m",
    "mpa": "MPa",
    "n/mm2": "N/mm2",
    "n/mm²": "N/mm²",
    "kg": "kg",
    "t": "t",
    "deg": "deg",
    "%": "%",
}


@dataclass
class FieldObservation:
    value: Any
    unit: str | None
    evidence_id: str
    source: str


@dataclass
class FieldValidationResult:
    accepted: bool
    valid_evidence_ids: list[str] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)
    units_by_evidence: dict[str, str | None] = field(default_factory=dict)


def _normalize_member_id(raw: str) -> str:
    match = MEMBER_ID_RE.search(raw.upper())
    if match:
        return f"{match.group(1)}-{match.group(2)}"
    return re.sub(r"\s+", "", raw.upper())


def _member_regex(member_id: str) -> re.Pattern[str]:
    canonical = _normalize_member_id(member_id)
    if "-" in canonical:
        prefix, number = canonical.split("-", 1)
        return re.compile(rf"(?<![A-Z0-9]){re.escape(prefix)}\s*[-_]?\s*{re.escape(number)}(?![A-Z0-9])", re.IGNORECASE)
    return re.compile(rf"(?<![A-Z0-9]){re.escape(canonical)}(?![A-Z0-9])", re.IGNORECASE)


def _normalize_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    cleaned = unit.strip()
    if not cleaned:
        return None
    return UNIT_CANONICAL.get(cleaned.lower(), cleaned)


def _canonical_value(value: Any) -> Any:
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return ("num", float(value))
    if isinstance(value, str):
        return ("str", " ".join(value.split()).lower())
    if isinstance(value, (list, dict)):
        return ("json", json.dumps(value, sort_keys=True, default=str))
    return ("other", value)


def _observation_key(value: Any, unit: str | None) -> tuple[Any, str | None]:
    # For unit-bearing string candidates like "1500 mm", avoid double-counting unit.
    if isinstance(value, str):
        match = NUMBER_WITH_UNIT_RE.match(value)
        if match:
            parsed_num = float(match.group(1))
            parsed_unit = _normalize_unit(match.group(2) or unit)
            return (("num", parsed_num), parsed_unit)
    if isinstance(value, dict) and "value" in value:
        inner_val = value.get("value")
        inner_unit = _normalize_unit(value.get("unit") if isinstance(value.get("unit"), str) else unit)
        return (_canonical_value(inner_val), inner_unit)
    return (_canonical_value(value), _normalize_unit(unit))


def requested_member_ids(message: str) -> list[str]:
    found: list[str] = []
    for match in MEMBER_ID_RE.finditer(message.upper()):
        value = f"{match.group(1)}-{match.group(2)}"
        if value not in found:
            found.append(value)
    return found


def _field_value(value: Any) -> Any:
    return value.get("value") if isinstance(value, dict) and "value" in value else value


def _field_unit(value: Any) -> str | None:
    if isinstance(value, dict):
        unit = value.get("unit")
        return _normalize_unit(unit) if isinstance(unit, str) else None
    return None


def _field_evidence(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(item) for item in value.get("source_evidence_ids", [])]
    return []


def _normalize_field_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _field_alias_names(field_name: str, aliases: list[str] | None = None) -> set[str]:
    normalized = _normalize_field_name(field_name)
    names = {normalized}
    names.update(_normalize_field_name(alias) for alias in (aliases or []) if alias.strip())
    if normalized in SAFE_FIELD_SYNONYMS:
        names.update(SAFE_FIELD_SYNONYMS[normalized])
    # Also accept suffixes like "rc_thickness" when asking for "thickness" via exact alias rules.
    for canonical, syns in SAFE_FIELD_SYNONYMS.items():
        if normalized in syns:
            names.add(canonical)
            names.update(syns)
    return names


def _field_label_pattern(field_name: str, aliases: list[str] | None = None) -> re.Pattern[str]:
    label_variants: set[str] = set()
    for name in _field_alias_names(field_name, aliases):
        parts = [re.escape(part) for part in name.split("_") if part]
        if parts:
            label_variants.add(r"[\s_\-]+".join(parts))
    ordered = sorted(label_variants, key=len, reverse=True)
    joined = "|".join(ordered) if ordered else re.escape(field_name)
    return re.compile(rf"(?<![A-Za-z0-9_])(?:{joined})(?![A-Za-z0-9_])", re.IGNORECASE)


def _structured_field(attributes: dict[str, Any], field_name: str, aliases: list[str] | None = None) -> Any:
    """Find a dynamic field, including safe engineering-name aliases."""
    wanted_names = {_normalize_field_name(field_name)}
    wanted_names.update(_normalize_field_name(alias) for alias in (aliases or []))
    alias_hits: list[tuple[int, Any]] = []
    preferred_prefixes = ("rc_", "reinforced_concrete_", "concrete_", "overall_")

    def walk(value: Any) -> Any:
        if not isinstance(value, dict):
            return None
        for key, candidate in value.items():
            normalized_key = _normalize_field_name(str(key))
            if normalized_key in wanted_names:
                return candidate
            if any(normalized_key.endswith(f"_{wanted}") for wanted in wanted_names):
                priority = next(
                    (index for index, prefix in enumerate(preferred_prefixes) if normalized_key.startswith(prefix)),
                    len(preferred_prefixes),
                )
                alias_hits.append((priority, candidate))
        for candidate in value.values():
            found = walk(candidate)
            if found is not None:
                return found
        return None

    exact = walk(attributes)
    if exact is not None:
        return exact
    return min(alias_hits, key=lambda item: item[0])[1] if alias_hits else None


def _valid_evidence_query(db: Session, project_id: UUID, revision_ids: Collection[UUID] | None = None):
    query = (
        db.query(EvidenceRecord)
        .join(DocumentRevision, EvidenceRecord.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .filter(
            EvidenceRecord.project_id == project_id,
            EvidenceRecord.document_id == Document.id,
            Document.project_id == project_id,
        )
    )
    if revision_ids is not None:
        ids = list(revision_ids)
        if not ids:
            return query.filter(False)
        return query.filter(DocumentRevision.id.in_(ids))
    return query.filter(DocumentRevision.is_current.is_(True))


def _load_evidence_status(
    db: Session,
    evidence_id_str: str,
    project_id: UUID,
    revision_ids: Collection[UUID] | None = None,
) -> tuple[EvidenceRecord | None, str | None]:
    try:
        ev_uuid = UUID(str(evidence_id_str))
    except (ValueError, TypeError):
        return None, "invalid_evidence_id"

    record = db.get(EvidenceRecord, ev_uuid)
    if record is None:
        return None, "evidence_not_found"
    if record.project_id != project_id:
        return None, "wrong_project"

    revision = db.get(DocumentRevision, record.revision_id)
    if revision is None or revision.document_id != record.document_id:
        return None, "invalid_revision"

    document = db.get(Document, record.document_id)
    if document is None or document.project_id != project_id:
        return None, "wrong_project"

    if revision_ids is not None:
        if revision.id not in set(revision_ids):
            return None, "invalid_revision"
    elif not revision.is_current:
        return None, "superseded_revision"

    return record, None


def _member_scoped_segments(text: str, member_id: str) -> list[str]:
    """Return lines/clauses belonging specifically to `member_id`."""
    target_re = _member_regex(member_id)
    raw_lines = re.split(r"[\r\n;]+", text or "")
    segments: list[str] = []
    in_target_block = False
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        if target_re.search(stripped):
            segments.append(stripped)
            in_target_block = True
            continue
        other_members = {_normalize_member_id(m.group(0)) for m in MEMBER_ID_RE.finditer(stripped)}
        canonical_target = _normalize_member_id(member_id)
        if other_members and canonical_target not in other_members:
            in_target_block = False
            continue
        if in_target_block:
            segments.append(stripped)
    return segments


def _evidence_mentions_member(record: EvidenceRecord, member_id: str) -> bool:
    canonical = _normalize_member_id(member_id)
    location = record.location if isinstance(record.location, dict) else {}
    for key in ("member", "member_id"):
        if key in location and isinstance(location[key], str):
            if _normalize_member_id(location[key]) == canonical:
                return True
    return bool(_member_regex(member_id).search(record.original_text or ""))


def _extract_from_structured_parsers(
    record: EvidenceRecord,
    member_id: str,
    field_name: str,
    aliases: list[str] | None = None,
) -> list[FieldObservation]:
    """Extract deterministic field observations from structured schedule/callout parsers."""
    compact_id = _normalize_member_id(member_id).replace("-", "").upper()
    text = " ".join((record.original_text or "").split())
    wanted = _field_alias_names(field_name, aliases)
    observations: list[FieldObservation] = []
    ev_id = str(record.id)

    def maybe_add(parsed_map: dict[str, tuple[Any, str | None]], source: str) -> None:
        for key, (val, unit) in parsed_map.items():
            if val is None:
                continue
            if _normalize_field_name(key) in wanted:
                observations.append(FieldObservation(value=val, unit=_normalize_unit(unit), evidence_id=ev_id, source=source))

    for match in FOUNDATION_ROW_RE.finditer(text):
        if match.group("mark").upper() != compact_id:
            continue
        maybe_add(
            {
                "width": (float(match.group("width")), "mm"),
                "length": (float(match.group("length")), "mm"),
                "rc_thickness": (float(match.group("rc_thickness")), "mm"),
                "thickness": (float(match.group("rc_thickness")), "mm"),
                "bottom_reinforcement_long": (match.group("bottom_rft_long"), None),
                "bottom_reinforcement_short": (match.group("bottom_rft_short"), None),
                "top_reinforcement_long": (None if match.group("top_rft_long") == "-" else match.group("top_rft_long"), None),
                "top_reinforcement_short": (None if match.group("top_rft_short") == "-" else match.group("top_rft_short"), None),
            },
            "foundation_row",
        )

    for match in BEAM_ROW_RE.finditer(text):
        if match.group("mark").upper() != compact_id:
            continue
        maybe_add(
            {
                "beam_width": (float(match.group("width")), "mm"),
                "width": (float(match.group("width")), "mm"),
                "beam_depth": (float(match.group("depth")), "mm"),
                "depth": (float(match.group("depth")), "mm"),
                "bottom_steel_straight": (match.group("bottom_straight"), None),
                "bottom_steel_extra_midspan": (None if match.group("bottom_midspan") in {"-", "--", "---"} else match.group("bottom_midspan"), None),
                "top_steel_straight": (match.group("top_straight"), None),
                "top_steel_extra_continuous_support": (None if match.group("top_cont_support") in {"-", "--", "---"} else match.group("top_cont_support"), None),
                "top_steel_extra_end_support": (None if match.group("top_end_support") in {"-", "--", "---"} else match.group("top_end_support"), None),
                "side_bars": (None if match.group("side_bars") in {"-", "--", "---"} else match.group("side_bars"), None),
                "links_left": (match.group("links_left"), None),
                "links_span": (match.group("links_span"), None),
                "links_right": (match.group("links_right"), None),
            },
            "beam_row",
        )

    for match in CALLOUT_RE.finditer(text):
        if match.group("mark").upper() != compact_id:
            continue
        maybe_add(
            {
                "member_width": (float(match.group("width")), "mm"),
                "width": (float(match.group("width")), "mm"),
                "member_depth": (float(match.group("depth")), "mm"),
                "depth": (float(match.group("depth")), "mm"),
                "top_level": (match.group("level"), "m"),
            },
            "callout",
        )

    return observations


def _extract_from_location_attributes(
    record: EvidenceRecord,
    member_id: str,
    field_name: str,
    aliases: list[str] | None = None,
) -> list[FieldObservation]:
    location = record.location if isinstance(record.location, dict) else {}
    attrs = location.get("attributes")
    if not isinstance(attrs, dict):
        return []
    loc_member = location.get("member") or location.get("member_id")
    if isinstance(loc_member, str):
        if _normalize_member_id(loc_member) != _normalize_member_id(member_id):
            return []
    elif not _member_regex(member_id).search(record.original_text or ""):
        return []

    found = _structured_field(attrs, field_name, aliases)
    if found is None:
        return []
    val = _field_value(found)
    if val is None:
        return []
    return [FieldObservation(value=val, unit=_field_unit(found), evidence_id=str(record.id), source="location_attributes")]


def _extract_from_labeled_clauses(
    record: EvidenceRecord,
    member_id: str,
    field_name: str,
    aliases: list[str] | None = None,
) -> list[FieldObservation]:
    """Extract explicitly labeled field=value pairs inside member-scoped clauses."""
    segments = _member_scoped_segments(record.original_text or "", member_id)
    if not segments:
        return []

    label_re = _field_label_pattern(field_name, aliases)
    # Match numeric value (with optional unit) immediately following a label + separator.
    numeric_tail_re = re.compile(
        rf"^(?:\s*[:=]\s*|\s+is\s+|\s*-\s+|\s+)([+-]?\d+(?:\.\d+)?)(?!\d|\.\d)(?:\s*({UNIT_PATTERN})(?![A-Za-z0-9_]))?",
        re.IGNORECASE,
    )
    # Match scalar token value (e.g. grade: M25, active: true) immediately following a label + explicit separator.
    token_tail_re = re.compile(
        r"^(?:\s*[:=]\s*|\s+is\s+)([A-Za-z0-9][A-Za-z0-9_./@\-]*)",
        re.IGNORECASE,
    )

    observations: list[FieldObservation] = []
    ev_id = str(record.id)
    for segment in segments:
        for label_match in label_re.finditer(segment):
            tail = segment[label_match.end():]
            num_match = numeric_tail_re.match(tail)
            if num_match:
                num_str = num_match.group(1)
                num_val: int | float = float(num_str) if "." in num_str else int(num_str)
                unit = _normalize_unit(num_match.group(2))
                observations.append(
                    FieldObservation(value=num_val, unit=unit, evidence_id=ev_id, source="labeled_clause")
                )
                continue
            tok_match = token_tail_re.match(tail)
            if tok_match:
                raw_token = tok_match.group(1).strip()
                lower = raw_token.lower()
                if lower in {"true", "yes"}:
                    observations.append(FieldObservation(value=True, unit=None, evidence_id=ev_id, source="labeled_clause"))
                elif lower in {"false", "no"}:
                    observations.append(FieldObservation(value=False, unit=None, evidence_id=ev_id, source="labeled_clause"))
                else:
                    observations.append(FieldObservation(value=raw_token, unit=None, evidence_id=ev_id, source="labeled_clause"))
    return observations


def _collect_field_observations(
    record: EvidenceRecord,
    member_id: str,
    field_name: str,
    aliases: list[str] | None = None,
) -> list[FieldObservation]:
    """Collect all deterministic field-level observations from a single EvidenceRecord."""
    observations = _extract_from_structured_parsers(record, member_id, field_name, aliases)
    observations.extend(_extract_from_location_attributes(record, member_id, field_name, aliases))
    observations.extend(_extract_from_labeled_clauses(record, member_id, field_name, aliases))
    # Deduplicate identical observations produced by multiple extractors on the same evidence record.
    unique: dict[tuple[Any, str | None, str], FieldObservation] = {}
    for obs in observations:
        key = (*_observation_key(obs.value, obs.unit), obs.evidence_id)
        unique.setdefault(key, obs)
    return list(unique.values())


def _candidate_matches_observation(
    candidate_value: Any,
    obs: FieldObservation,
    field_schema: dict[str, Any],
) -> tuple[bool, str]:
    """Check value equality AND unit preservation between a candidate and an evidence observation."""
    # Case 1: Candidate is a dict carrying {"value": ..., "unit": ...}.
    if isinstance(candidate_value, dict) and "value" in candidate_value:
        cand_inner = candidate_value.get("value")
        cand_unit = _normalize_unit(candidate_value.get("unit") if isinstance(candidate_value.get("unit"), str) else None)
        if _canonical_value(cand_inner) != _canonical_value(obs.value):
            return False, "value_mismatch"
        if obs.unit is not None and cand_unit is None:
            return False, "unit_dropped"
        if obs.unit is not None and cand_unit != obs.unit:
            return False, "unit_mismatch"
        if obs.unit is None and cand_unit is not None:
            return False, "unit_mismatch"
        return True, "ok"

    # Case 2: Candidate is a number/int.
    if isinstance(candidate_value, (int, float)) and not isinstance(candidate_value, bool):
        if _canonical_value(candidate_value) != _canonical_value(obs.value):
            return False, "value_mismatch"
        # Preserve source unit in metadata/evidence when schema forces a numeric type.
        return True, "ok"

    # Case 3: Candidate is a boolean.
    if isinstance(candidate_value, bool):
        if isinstance(obs.value, bool) and candidate_value is obs.value:
            return True, "ok"
        return False, "value_mismatch"

    # Case 4: Candidate is a string.
    if isinstance(candidate_value, str):
        cand_num_match = NUMBER_WITH_UNIT_RE.match(candidate_value)
        obs_is_num = isinstance(obs.value, (int, float)) and not isinstance(obs.value, bool)
        if cand_num_match and obs_is_num:
            cand_num = float(cand_num_match.group(1))
            cand_unit = _normalize_unit(cand_num_match.group(2))
            if cand_num != float(obs.value):
                return False, "value_mismatch"
            if obs.unit is not None and cand_unit is None:
                return False, "unit_dropped"
            if obs.unit is not None and cand_unit != obs.unit:
                return False, "unit_mismatch"
            if obs.unit is None and cand_unit is not None:
                return False, "unit_mismatch"
            return True, "ok"
        # Exact normalized string match.
        cand_clean = " ".join(candidate_value.split()).lower()
        obs_clean = " ".join(str(obs.value).split()).lower()
        if obs.unit and obs_is_num:
            # Source has a unit; candidate must match "{val} {unit}" rather than dropping unit.
            return False, "unit_dropped" if cand_clean == obs_clean else "value_mismatch"
        if cand_clean == obs_clean:
            return True, "ok"
        return False, "value_mismatch"

    if _canonical_value(candidate_value) == _canonical_value(obs.value):
        return True, "ok"
    return False, "value_mismatch"


def _string_field_evidence_match(
    record: EvidenceRecord,
    member_id: str,
    field_name: str,
    candidate_value: str,
    aliases: list[str] | None = None,
) -> tuple[bool, str | None]:
    """Verify multi-word string candidates appear directly after the requested field label."""
    segments = _member_scoped_segments(record.original_text or "", member_id)
    if not segments:
        return False, "member_mismatch"
    label_re = _field_label_pattern(field_name, aliases)
    clean_candidate = " ".join(candidate_value.split())
    if not clean_candidate:
        return False, "value_mismatch"
    cand_pattern = re.compile(
        rf"^(?:\s*[:=]\s*|\s+is\s+|\s*-\s+|\s+){re.escape(clean_candidate)}(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )
    saw_label = False
    for segment in segments:
        for label_match in label_re.finditer(segment):
            saw_label = True
            tail = segment[label_match.end():]
            if cand_pattern.match(tail):
                return True, None
    return False, "value_mismatch" if saw_label else "field_not_supported"


def validate_field_evidence(
    db: Session,
    *,
    project_id: UUID,
    member_id: str,
    field_name: str,
    candidate_value: Any,
    cited_evidence_ids: list[str],
    field_schema: dict[str, Any],
    revision_ids: Collection[UUID] | None = None,
) -> FieldValidationResult:
    """Independently validate a candidate (member, field, value) against cited evidence IDs."""
    result = FieldValidationResult(accepted=False)
    if candidate_value is None:
        return result
    if not value_matches_field_schema(candidate_value, field_schema):
        result.rejected.append({"evidence_id": "", "reason": "schema_type_mismatch"})
        return result
    if not cited_evidence_ids:
        result.rejected.append({"evidence_id": "", "reason": "missing_citation"})
        return result

    aliases = field_schema.get("aliases", []) if isinstance(field_schema, dict) else []
    for raw_ev_id in cited_evidence_ids:
        ev_id = str(raw_ev_id)
        record, load_error = _load_evidence_status(db, ev_id, project_id, revision_ids=revision_ids)
        if load_error or record is None:
            result.rejected.append({"evidence_id": ev_id, "reason": load_error or "evidence_not_found"})
            continue

        if not _evidence_mentions_member(record, member_id):
            result.rejected.append({"evidence_id": ev_id, "reason": "member_mismatch"})
            continue

        observations = _collect_field_observations(record, member_id, field_name, aliases)
        if observations:
            matched_obs: FieldObservation | None = None
            last_reason = "value_mismatch"
            for obs in observations:
                ok, reason = _candidate_matches_observation(candidate_value, obs, field_schema)
                if ok:
                    matched_obs = obs
                    break
                last_reason = reason
            if matched_obs is not None:
                result.valid_evidence_ids.append(ev_id)
                result.units_by_evidence[ev_id] = matched_obs.unit
                continue
            result.rejected.append({"evidence_id": ev_id, "reason": last_reason})
            continue

        # Multi-word string values (e.g. reinforcement descriptions) require direct label->value match.
        if isinstance(candidate_value, str):
            ok, reason = _string_field_evidence_match(record, member_id, field_name, candidate_value, aliases)
            if ok:
                result.valid_evidence_ids.append(ev_id)
                result.units_by_evidence[ev_id] = None
                continue
            result.rejected.append({"evidence_id": ev_id, "reason": reason or "field_not_supported"})
            continue

        result.rejected.append({"evidence_id": ev_id, "reason": "field_not_supported"})

    result.accepted = len(result.valid_evidence_ids) > 0
    return result


def _member_context(member: StructuralMember | None, member_id: str) -> dict[str, Any]:
    return {
        "member": member_id,
        "member_type": member.member_type if member else None,
        "status": member.status if member else None,
        "structured_data": member.attributes if member else {},
    }


def _member_lookup(db: Session, project_id: UUID, member_id: str) -> StructuralMember | None:
    normalized = member_id.replace("-", "")
    return (
        db.query(StructuralMember)
        .filter(
            StructuralMember.project_id == project_id,
            StructuralMember.member_id.in_([member_id, normalized]),
        )
        .one_or_none()
    )


def _evidence_for_member(
    db: Session,
    project_id: UUID,
    member: StructuralMember | None,
    member_id: str,
    revision_ids: Collection[UUID] | None = None,
) -> list[EvidenceRecord]:
    ids: list[UUID] = []
    if member:
        raw_ids = set((member.attributes.get("_provenance", {}) or {}).get("source_evidence_ids", []))
        for value in member.attributes.values():
            raw_ids.update(_field_evidence(value))
        for raw_id in raw_ids:
            try:
                ids.append(UUID(str(raw_id)))
            except (ValueError, TypeError):
                continue

    records: list[EvidenceRecord] = []
    if ids:
        records = _valid_evidence_query(db, project_id, revision_ids).filter(EvidenceRecord.id.in_(ids)).all()
    if not records:
        normalized = member_id.replace("-", "")
        records = (
            _valid_evidence_query(db, project_id, revision_ids)
            .filter(
                EvidenceRecord.original_text.ilike(f"%{member_id}%")
                | EvidenceRecord.original_text.ilike(f"%{normalized}%")
            )
            .limit(20)
            .all()
        )
    return records


def _ai_extract_missing(
    message: str,
    effective_schema: dict[str, Any],
    rows: list[dict[str, Any]],
    records: list[EvidenceRecord],
    members: list[dict[str, Any]],
) -> dict[str, Any] | None:
    try:
        model = configured_chat_model("structural_extraction")
    except ModelConfigurationError:
        return None
    if not records:
        return None
    structured_context = "\n\n".join(
        f"STRUCTURED_MEMBER_JSON={json.dumps(member, default=str)}" for member in members
    )
    context = "\n\n".join(
        f"EVIDENCE_ID={record.id}\nLOCATION={record.location}\n{record.original_text[:5000]}"
        for record in records[:12]
    )
    prompt = f"""Extract only values supported by the supplied evidence.
Question: {message}
Output schema: {json.dumps(effective_schema)}
Current rows, where null means unresolved: {json.dumps(rows)}

Return only JSON with this shape: {{"data": [{{...rows with only schema properties...}}], "evidence": [{{"member": "F-1", "field": "width", "evidence_ids": ["exact evidence UUID"]}}]}}.
Every non-null value MUST have its own field-specific entry in "evidence" citing exact EVIDENCE_ID values that directly state that member's field and value. A citation for one field does not authorize any other field.
Do not invent, calculate, convert units, rename, or omit schema properties. Keep unresolved values null.

COMPLETE STRUCTURED MEMBER DATA:
{structured_context}

SOURCE EVIDENCE:
{context}"""
    try:
        response = model.invoke(prompt)
        content = response.content if hasattr(response, "content") else str(response)
        if isinstance(content, list):
            content = "".join(str(item) for item in content)
        match = re.search(r"\{.*\}", str(content), re.DOTALL)
        parsed = json.loads(match.group(0)) if match else None
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _build_conflict_record(
    member_id: str,
    field_name: str,
    grouped: dict[tuple[Any, str | None], dict[str, Any]],
) -> dict[str, Any]:
    values = [
        {
            "value": entry["value"],
            "unit": entry["unit"],
            "evidence_ids": sorted(entry["evidence_ids"]),
        }
        for entry in grouped.values()
    ]
    all_evidence_ids = sorted({ev_id for entry in grouped.values() for ev_id in entry["evidence_ids"]})
    return {
        "member": member_id,
        "field": field_name,
        "reason": "conflicting_evidence",
        "values": values,
        "evidence_ids": all_evidence_ids,
    }


def _find_field_ai_citations(ai_evidence: Any, member_id: str, field_name: str) -> list[str]:
    """Return ONLY citations explicitly matching BOTH member AND field."""
    if not isinstance(ai_evidence, list):
        return []
    target_member = _normalize_member_id(member_id)
    target_field = _normalize_field_name(field_name)
    citations: list[str] = []
    for item in ai_evidence:
        if not isinstance(item, dict):
            continue
        raw_member = item.get("member")
        raw_field = item.get("field")
        if not isinstance(raw_member, str) or not isinstance(raw_field, str):
            continue
        if _normalize_member_id(raw_member) != target_member:
            continue
        if _normalize_field_name(raw_field) != target_field:
            continue
        ev_ids = item.get("evidence_ids", [])
        if isinstance(ev_ids, list):
            citations.extend(str(ev_id) for ev_id in ev_ids)
    # Preserve order while deduplicating.
    return list(dict.fromkeys(citations))


def _strip_formula_fields_for_ai(effective_schema: dict[str, Any], formula_fields: set[str]) -> dict[str, Any]:
    """Exclude formula-derived fields from the AI prompt so the AI never calculates them."""
    if not formula_fields:
        return effective_schema
    cleaned = copy.deepcopy(effective_schema)
    target = cleaned.get("items") if cleaned.get("type") == "array" else cleaned
    if isinstance(target, dict) and isinstance(target.get("properties"), dict):
        target["properties"] = {
            key: value for key, value in target["properties"].items() if key not in formula_fields
        }
        if isinstance(target.get("required"), list):
            target["required"] = [key for key in target["required"] if key not in formula_fields]
    return cleaned


def _declared_field_unit(field_schema: Any) -> str | None:
    if not isinstance(field_schema, dict) or field_schema.get("unit") is None:
        return None
    try:
        return canonical_unit_symbol(field_schema["unit"])
    except Exception:
        return None


def _attach_blocked_formula(
    conflicts: list[dict[str, Any]],
    member_id: str,
    formula_field: str,
    conflicting_deps: list[str],
    formula_deps_map: dict[str, list[str]],
) -> None:
    """Annotate root upstream conflict record(s) with the dependent blocked formula field."""
    # Walk upstream through formula dependencies to find the source field conflict(s).
    roots: set[str] = set()
    stack = list(conflicting_deps)
    visited: set[str] = set()
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        if current in formula_deps_map:
            stack.extend(formula_deps_map[current])
        else:
            roots.add(current)

    for conflict in conflicts:
        if conflict.get("member") == member_id and conflict.get("field") in roots:
            blocked = conflict.setdefault("blocked_formulas", [])
            if formula_field not in blocked:
                blocked.append(formula_field)


def execute_structural_query(
    db: Session,
    project_id: UUID,
    message: str,
    schema: dict[str, Any],
    schema_id: UUID | None = None,
    schema_version: int | None = None,
    *,
    revision_ids: Collection[UUID] | None = None,
) -> dict[str, Any]:
    original_schema = copy.deepcopy(validate_schema(schema))
    effective_schema = effective_nullable_schema(original_schema)
    root_kind = root_output_kind(original_schema)
    item_schema = output_item_schema(original_schema)
    effective_item_schema = output_item_schema(effective_schema)

    member_ids = requested_member_ids(message)
    if not member_ids:
        member_ids = [
            member.member_id
            for member in db.query(StructuralMember)
            .filter_by(project_id=project_id)
            .order_by(StructuralMember.member_id)
            .limit(100)
            .all()
        ]

    if root_kind == "object" and len(member_ids) > 1:
        raise SchemaValidationError(
            "Root object schema cannot represent multiple members; use an array schema or request a single member."
        )

    properties = item_schema.get("properties", {})
    effective_properties = effective_item_schema.get("properties", {})
    compiled_formulas, formula_order = validate_object_formulas(properties)
    formula_field_set = set(compiled_formulas.keys())
    formula_deps_map = {name: cf.dependencies for name, cf in compiled_formulas.items()}
    member_key = next((key for key in properties if key.lower() in {"member", "member_id", "identifier", "id"}), None)

    rows: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    conflicted_keys: set[tuple[str, str]] = set()
    evidence_payload: dict[str, dict[str, Any]] = {}
    ai_records_by_id: dict[str, EvidenceRecord] = {}
    member_context: list[dict[str, Any]] = []
    retrieval_diagnostics: list[dict[str, Any]] = []

    target_member_ids = member_ids if member_ids else ([""] if root_kind == "object" else [])
    member_extracted_values: list[dict[str, Any]] = []
    member_extracted_units: list[dict[str, str | None]] = []
    member_conflicted_fields: list[set[str]] = []
    member_missing_fields: list[set[str]] = []
    member_field_provenance: list[dict[str, dict[str, Any]]] = []

    for member_id in target_member_ids:
        member = _member_lookup(db, project_id, member_id) if member_id else None
        if member_id:
            member_context.append(_member_context(member, member_id))

        records = _evidence_for_member(db, project_id, member, member_id, revision_ids) if member_id else []
        if member_id:
            diag: dict[str, Any] = {}
            retrieved = retrieve_evidence(
                db,
                project_id,
                f"{member_id} {message}",
                top_k=10,
                revision_ids=revision_ids,
                diagnostics=diag,
            )
            retrieval_diagnostics.append({"member": member_id, **diag})
            seen_rec_ids = {record.id for record in records}
            for item in retrieved:
                if item.id not in seen_rec_ids:
                    records.append(item)
                    seen_rec_ids.add(item.id)

        for record in records:
            ai_records_by_id[str(record.id)] = record

        row: dict[str, Any] = {}
        extracted_vals: dict[str, Any] = {}
        extracted_units: dict[str, str | None] = {}
        conflicted_fields: set[str] = set()
        missing_fields_set: set[str] = set()
        field_prov: dict[str, dict[str, Any]] = {}

        for field_name in properties:
            # Formula-derived fields are calculated deterministically AFTER extraction & validation.
            if field_name in formula_field_set:
                row[field_name] = None
                continue

            if field_name == member_key:
                row[field_name] = member_id if member_id else None
                field_prov[field_name] = {
                    "value": row[field_name],
                    "unit": None,
                    "origin": "identifier",
                    "evidence_ids": [],
                    "status": "resolved" if member_id else "missing",
                }
                if not member_id:
                    missing_fields_set.add(field_name)
                    missing.append({"member": None, "field": field_name, "reason": "no_matching_member"})
                continue

            field_schema = properties.get(field_name, {})
            effective_field_schema = effective_properties.get(field_name, {})
            declared_unit = _declared_field_unit(field_schema)
            aliases = field_schema.get("aliases", []) if isinstance(field_schema, dict) else []

            if not member_id:
                row[field_name] = None
                missing_fields_set.add(field_name)
                missing.append({"member": None, "field": field_name, "reason": "no_supporting_evidence"})
                field_prov[field_name] = {
                    "value": None,
                    "unit": declared_unit,
                    "origin": "extracted",
                    "evidence_ids": [],
                    "status": "missing",
                }
                continue

            if field_name.lower() in {"attributes", "structured_data", "complete_data"}:
                if member and member.attributes:
                    provenance_ids = list((member.attributes.get("_provenance", {}) or {}).get("source_evidence_ids", []))
                    valid_prov = [
                        ev_id
                        for ev_id in provenance_ids
                        if _load_evidence_status(db, ev_id, project_id, revision_ids)[0] is not None
                    ]
                    if valid_prov:
                        row[field_name] = member.attributes
                        for ev_id in valid_prov:
                            evidence_payload[ev_id] = {"evidence_id": ev_id, "member": member_id, "field": field_name}
                        field_prov[field_name] = {
                            "value": member.attributes,
                            "unit": None,
                            "origin": "extracted",
                            "evidence_ids": sorted(valid_prov),
                            "status": "extracted",
                        }
                    else:
                        row[field_name] = None
                        missing_fields_set.add(field_name)
                        missing.append({"member": member_id, "field": field_name, "reason": "no_valid_current_evidence"})
                        field_prov[field_name] = {
                            "value": None,
                            "unit": None,
                            "origin": "extracted",
                            "evidence_ids": [],
                            "status": "missing",
                        }
                else:
                    row[field_name] = None
                    missing_fields_set.add(field_name)
                    missing.append({"member": member_id, "field": field_name, "reason": "no_supporting_evidence"})
                    field_prov[field_name] = {
                        "value": None,
                        "unit": None,
                        "origin": "extracted",
                        "evidence_ids": [],
                        "status": "missing",
                    }
                continue

            # Collect deterministic observations across ALL valid current-revision evidence records.
            grouped: dict[tuple[Any, str | None], dict[str, Any]] = {}
            for record in records:
                for obs in _collect_field_observations(record, member_id, field_name, aliases):
                    key = _observation_key(obs.value, obs.unit)
                    entry = grouped.setdefault(
                        key,
                        {"value": obs.value, "unit": obs.unit, "evidence_ids": set()},
                    )
                    entry["evidence_ids"].add(obs.evidence_id)

            # Fallback to StructuralMember.attributes ONLY if its cited evidence is valid & current.
            if not grouped and member:
                candidate = _structured_field(member.attributes, field_name, aliases)
                cand_val = _field_value(candidate)
                cand_unit = _field_unit(candidate)
                cand_ids = _field_evidence(candidate)
                if cand_val is not None and cand_ids:
                    valid_check = validate_field_evidence(
                        db,
                        project_id=project_id,
                        member_id=member_id,
                        field_name=field_name,
                        candidate_value=cand_val,
                        cited_evidence_ids=cand_ids,
                        field_schema=effective_field_schema,
                        revision_ids=revision_ids,
                    )
                    if valid_check.accepted:
                        resolved_unit = cand_unit
                        if resolved_unit is None:
                            units = [u for u in valid_check.units_by_evidence.values() if u is not None]
                            resolved_unit = units[0] if units else None
                        key = _observation_key(cand_val, resolved_unit)
                        entry = grouped.setdefault(
                            key,
                            {"value": cand_val, "unit": resolved_unit, "evidence_ids": set()},
                        )
                        entry["evidence_ids"].update(valid_check.valid_evidence_ids)

            if len(grouped) > 1:
                # Unresolved conflict: never silently pick one value.
                row[field_name] = None
                conflicted_keys.add((member_id, field_name))
                conflicted_fields.add(field_name)
                conflict_record = _build_conflict_record(member_id, field_name, grouped)
                conflicts.append(conflict_record)
                for ev_id in conflict_record["evidence_ids"]:
                    evidence_payload[ev_id] = {
                        "evidence_id": ev_id,
                        "member": member_id,
                        "field": field_name,
                        "status_override": "conflicting",
                    }
                field_prov[field_name] = {
                    "value": None,
                    "unit": declared_unit,
                    "origin": "extracted",
                    "evidence_ids": list(conflict_record["evidence_ids"]),
                    "status": "conflicting",
                }
            elif len(grouped) == 1:
                only = next(iter(grouped.values()))
                val = only["value"]
                resolved_unit = only["unit"] if only["unit"] is not None else declared_unit
                if value_matches_field_schema(val, effective_field_schema):
                    row[field_name] = val
                    extracted_vals[field_name] = val
                    extracted_units[field_name] = resolved_unit
                    sorted_ev_ids = sorted(only["evidence_ids"])
                    for ev_id in sorted_ev_ids:
                        existing = evidence_payload.get(ev_id, {})
                        if existing.get("status_override") == "conflicting":
                            continue
                        evidence_payload[ev_id] = {
                            "evidence_id": ev_id,
                            "member": member_id,
                            "field": field_name,
                            **({"unit": resolved_unit} if resolved_unit is not None else {}),
                        }
                    field_prov[field_name] = {
                        "value": val,
                        "unit": resolved_unit,
                        "origin": "extracted",
                        "evidence_ids": sorted_ev_ids,
                        "status": "extracted",
                    }
                else:
                    row[field_name] = None
                    missing_fields_set.add(field_name)
                    missing.append({"member": member_id, "field": field_name, "reason": "schema_type_mismatch"})
                    field_prov[field_name] = {
                        "value": None,
                        "unit": declared_unit,
                        "origin": "extracted",
                        "evidence_ids": [],
                        "status": "missing",
                    }
            else:
                row[field_name] = None
                missing_fields_set.add(field_name)
                missing.append({"member": member_id, "field": field_name, "reason": "no_supporting_evidence"})
                field_prov[field_name] = {
                    "value": None,
                    "unit": declared_unit,
                    "origin": "extracted",
                    "evidence_ids": [],
                    "status": "missing",
                }

        rows.append(row)
        member_extracted_values.append(extracted_vals)
        member_extracted_units.append(extracted_units)
        member_conflicted_fields.append(conflicted_fields)
        member_missing_fields.append(missing_fields_set)
        member_field_provenance.append(field_prov)
        for record in records:
            evidence_payload.setdefault(str(record.id), {"evidence_id": str(record.id), "member": member_id})

    # Optional AI extraction ONLY for missing document-backed (non-conflicted, non-formula) fields.
    has_unresolved_missing = any(
        item["field"] not in formula_field_set and (item["member"], item["field"]) not in conflicted_keys
        for item in missing
    )
    ai_records = list(ai_records_by_id.values())
    ai_schema = _strip_formula_fields_for_ai(effective_schema, formula_field_set)
    ai_rows = (
        [{k: v for k, v in row.items() if k not in formula_field_set} for row in rows]
        if formula_field_set
        else rows
    )
    ai_result = (
        _ai_extract_missing(message, ai_schema, ai_rows, ai_records, member_context)
        if member_ids and has_unresolved_missing and ai_records
        else None
    )
    if ai_result and isinstance(ai_result.get("data"), list):
        ai_evidence = ai_result.get("evidence", [])
        for index, candidate in enumerate(ai_result["data"][: len(rows)]):
            if not isinstance(candidate, dict):
                continue
            member_id = member_ids[index]
            for field_name in properties:
                if field_name == member_key or field_name in formula_field_set:
                    continue
                if (member_id, field_name) in conflicted_keys:
                    continue
                if rows[index].get(field_name) is not None:
                    continue
                cand_val = candidate.get(field_name)
                if cand_val is None:
                    continue

                citations = _find_field_ai_citations(ai_evidence, member_id, field_name)
                effective_field_schema = effective_properties.get(field_name, {})
                declared_unit = _declared_field_unit(properties.get(field_name, {}))
                validation = validate_field_evidence(
                    db,
                    project_id=project_id,
                    member_id=member_id,
                    field_name=field_name,
                    candidate_value=cand_val,
                    cited_evidence_ids=citations,
                    field_schema=effective_field_schema,
                    revision_ids=revision_ids,
                )
                if not validation.accepted:
                    # Keep null and record why the AI candidate was rejected.
                    reason = validation.rejected[0]["reason"] if validation.rejected else "field_not_supported"
                    for item in missing:
                        if item["member"] == member_id and item["field"] == field_name:
                            item["reason"] = reason
                    continue

                # Check if distinct validated citations disagree on value/unit.
                aliases = properties.get(field_name, {}).get("aliases", []) if isinstance(properties.get(field_name), dict) else []
                conflict_groups: dict[tuple[Any, str | None], dict[str, Any]] = {}
                for ev_id in validation.valid_evidence_ids:
                    rec, _ = _load_evidence_status(db, ev_id, project_id, revision_ids)
                    if rec is None:
                        continue
                    for obs in _collect_field_observations(rec, member_id, field_name, aliases):
                        k = _observation_key(obs.value, obs.unit)
                        entry = conflict_groups.setdefault(k, {"value": obs.value, "unit": obs.unit, "evidence_ids": set()})
                        entry["evidence_ids"].add(ev_id)

                if len(conflict_groups) > 1:
                    rows[index][field_name] = None
                    conflicted_keys.add((member_id, field_name))
                    member_conflicted_fields[index].add(field_name)
                    member_missing_fields[index].discard(field_name)
                    missing[:] = [
                        item for item in missing if not (item["member"] == member_id and item["field"] == field_name)
                    ]
                    conflict_record = _build_conflict_record(member_id, field_name, conflict_groups)
                    conflicts.append(conflict_record)
                    for ev_id in conflict_record["evidence_ids"]:
                        evidence_payload[ev_id] = {
                            "evidence_id": ev_id,
                            "member": member_id,
                            "field": field_name,
                            "status_override": "conflicting",
                        }
                    member_field_provenance[index][field_name] = {
                        "value": None,
                        "unit": declared_unit,
                        "origin": "extracted",
                        "evidence_ids": list(conflict_record["evidence_ids"]),
                        "status": "conflicting",
                    }
                    continue

                resolved_unit = next(
                    (u for u in validation.units_by_evidence.values() if u is not None),
                    declared_unit,
                )
                rows[index][field_name] = cand_val
                member_extracted_values[index][field_name] = cand_val
                member_extracted_units[index][field_name] = resolved_unit
                member_missing_fields[index].discard(field_name)
                missing[:] = [
                    item for item in missing if not (item["member"] == member_id and item["field"] == field_name)
                ]
                for ev_id in validation.valid_evidence_ids:
                    unit = validation.units_by_evidence.get(ev_id) or resolved_unit
                    existing = evidence_payload.get(ev_id, {})
                    if existing.get("status_override") == "conflicting":
                        continue
                    evidence_payload[ev_id] = {
                        "evidence_id": ev_id,
                        "member": member_id,
                        "field": field_name,
                        **({"unit": unit} if unit is not None else {}),
                    }
                member_field_provenance[index][field_name] = {
                    "value": cand_val,
                    "unit": resolved_unit,
                    "origin": "extracted",
                    "evidence_ids": sorted(validation.valid_evidence_ids),
                    "status": "extracted",
                }

    # Execute deterministic formulas independently for each member AFTER extraction & validation.
    if compiled_formulas:
        for index, member_id in enumerate(target_member_ids):
            calculated_vals, calc_results = evaluate_member_formulas(
                member_id=member_id,
                compiled_formulas=compiled_formulas,
                execution_order=formula_order,
                extracted_values=member_extracted_values[index],
                extracted_units=member_extracted_units[index],
                conflicted_fields=member_conflicted_fields[index],
                missing_fields=member_missing_fields[index],
                field_schemas=effective_properties,
            )
            for field_name in formula_order:
                calc = calc_results[field_name]
                rows[index][field_name] = calculated_vals[field_name]
                member_field_provenance[index][field_name] = calc.to_provenance()
                if calc.status == "blocked_conflict":
                    _attach_blocked_formula(
                        conflicts,
                        member_id,
                        field_name,
                        calc.conflicting_dependencies,
                        formula_deps_map,
                    )
                elif calc.status == "blocked_missing":
                    missing.append(
                        {
                            "member": member_id or None,
                            "field": field_name,
                            "reason": "missing_formula_dependency",
                            "dependencies": calc.missing_dependencies,
                        }
                    )
                elif calc.status == "error":
                    missing.append(
                        {
                            "member": member_id or None,
                            "field": field_name,
                            "reason": calc.error or "formula_calculation_error",
                        }
                    )

    # Load final evidence payload strictly scoped to project_id and valid revisions.
    evidence: list[dict[str, Any]] = []
    if evidence_payload:
        valid_uuids: list[UUID] = []
        for ev_id in evidence_payload:
            try:
                valid_uuids.append(UUID(str(ev_id)))
            except (ValueError, TypeError):
                continue
        if valid_uuids:
            source_records = (
                _valid_evidence_query(db, project_id, revision_ids)
                .filter(EvidenceRecord.id.in_(valid_uuids))
                .all()
            )
            for record in source_records:
                meta = dict(evidence_payload[str(record.id)])
                status_override = meta.pop("status_override", None)
                meta.update(
                    {
                        "document_id": str(record.document_id),
                        "revision_id": str(record.revision_id),
                        "source_type": record.source_type,
                        "location": record.location,
                        "source_text": record.original_text,
                        "status": status_override or record.status,
                    }
                )
                evidence.append(meta)

    # Assemble final output using the actual root structure (object vs array) and validate against effective nullable schema.
    if root_kind == "object":
        output_data: Any = rows[0] if rows else {field_name: None for field_name in properties}
    else:
        output_data = rows
    validate_output_against_schema(output_data, original_schema, use_effective_nullable=True)

    provenance: list[dict[str, Any]] = [
        {"member": member_id or None, "fields": member_field_provenance[index]}
        for index, member_id in enumerate(target_member_ids)
    ]

    any_non_null = any(
        value is not None
        for row in rows
        for key, value in row.items()
        if key != member_key
    )
    if conflicts:
        status = "conflicting"
    elif not missing:
        status = "completed"
    elif evidence or any_non_null:
        status = "partially_supported"
    else:
        status = "unsupported"

    settings = get_settings()
    model_cfg = {
        "method": "field_validated_evidence_with_formulas" if compiled_formulas else "field_validated_evidence",
        "effective_schema": effective_schema,
        "document_revision_ids": sorted({item["revision_id"] for item in evidence}),
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": settings.embedding_dimensions,
        "retrieval_diagnostics": retrieval_diagnostics,
        "formulas": {
            name: {
                "expression": cf.expression,
                "dependencies": cf.dependencies,
                "unit": cf.declared_unit or cf.inferred_unit,
            }
            for name, cf in compiled_formulas.items()
        },
        "formula_execution_order": formula_order,
        "provenance": provenance,
    }

    query = StructuralQuery(
        project_id=project_id,
        user_message=message,
        schema_id=schema_id,
        schema_version=schema_version,
        schema_definition=original_schema,
        retrieval_evidence_ids=[item["evidence_id"] for item in evidence],
        extracted_output=output_data,
        missing_fields=missing,
        conflicts=conflicts,
        model_configuration=model_cfg,
        validation_status=status,
        completed_at=datetime.now(timezone.utc),
    )
    db.add(query)
    db.flush()
    return {
        "query_id": query.id,
        "schema_version": schema_version,
        "status": status,
        "data": output_data,
        "missing_fields": missing,
        "evidence": evidence,
        "conflicts": conflicts,
        "provenance": provenance,
    }
