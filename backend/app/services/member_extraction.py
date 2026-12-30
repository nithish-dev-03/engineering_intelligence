import re
import json
import base64
from collections import defaultdict
from uuid import UUID

from sqlalchemy.orm import Session

from ..models import Document, DocumentRevision, EvidenceRecord, StructuralMember
from ..ai.model_factory import configured_chat_model, ModelConfigurationError


# These are intentionally conservative structural tags. The parser creates a
# member only when a drawing-like identifier is present in extracted evidence.
MEMBER_RE = re.compile(
    r"(?<![A-Z0-9])(?P<prefix>BEAM|BM|COLUMN|COL|WALL|SLAB|FOOTING|FOUNDATION|FB|GB|B|C|W|S|F)"
    r"\s*[-_ ]?\s*(?P<number>\d+[A-Z]?)(?![A-Z0-9])",
    re.IGNORECASE,
)
TYPE_NAMES = {
    "BEAM": "beam", "BM": "beam", "B": "beam",
    "COLUMN": "column", "COL": "column", "C": "column",
    "WALL": "wall", "W": "wall", "SLAB": "slab", "S": "slab",
    "FOOTING": "footing", "FOUNDATION": "footing", "F": "footing",
    "FB": "footing", "GB": "beam",
}
DIMENSION_RE = re.compile(r"\b\d{2,5}\s*[xX×]\s*\d{2,5}\b")
LEVEL_RE = re.compile(r"\b(?:LEVEL|LVL|FLOOR)\s*[-:]?\s*(?:\+?-?\d+(?:\.\d+)?(?:\s*(?:M|METERS?))?)\b", re.IGNORECASE)
FOUNDATION_ROW_RE = re.compile(r"\b(?P<mark>F\d+)\s+(?P<width>\d+(?:\.\d+)?)\s+(?P<length>\d+(?:\.\d+)?)\s+(?P<rc_thickness>\d+(?:\.\d+)?)\s+(?P<bottom_rft_long>\S+)\s+(?P<bottom_rft_short>\S+)\s+(?P<top_rft_long>\S+|-)\s+(?P<top_rft_short>\S+|-)(?=\s|$)", re.IGNORECASE)
BEAM_ROW_RE = re.compile(r"\b(?P<mark>B\d+)\s+(?P<width>\d+)\s+(?P<depth>\d+)\s+(?P<bottom_straight>\S+)\s+(?P<bottom_midspan>\S+)\s+(?P<top_straight>\S+)\s+(?P<top_cont_support>\S+)\s+(?P<top_end_support>\S+)\s+(?P<side_bars>\S+)\s+(?P<links_left>T\S+\s+C/C)\s+(?P<links_span>T\S+\s+C/C)\s+(?P<links_right>T\S+\s+C/C)", re.IGNORECASE)
CALLOUT_RE = re.compile(r"\b(?P<mark>[A-Z]{1,3}\d+)\s*\(\s*(?P<width>\d+)\s*[xX×]\s*(?P<depth>\d+)\s*\)\s*(?:T\.L|TOP\s+LEVEL)\s*\(\s*(?P<level>[^)]+)\)", re.IGNORECASE)

def _field(value, unit, evidence_ids, confidence="high"):
    return {"value": value, "unit": unit, "source_evidence_ids": sorted(set(evidence_ids)), "confidence": confidence}

def _deterministic_attributes(member_id: str, records: list[EvidenceRecord], evidence_ids: list[str], dimensions: set[str], levels: set[str]) -> dict:
    normalized_id = member_id.replace("-", "").upper()
    attributes = {}
    for record in records:
        text = " ".join((record.original_text or "").split())
        for match in FOUNDATION_ROW_RE.finditer(text):
            if match.group("mark").upper() != normalized_id: continue
            ids = [str(record.id)]
            attributes.update({
                "width": _field(float(match.group("width")), "mm", ids),
                "length": _field(float(match.group("length")), "mm", ids),
                "rc_thickness": _field(float(match.group("rc_thickness")), "mm", ids),
                "bottom_reinforcement_long": _field(match.group("bottom_rft_long"), None, ids),
                "bottom_reinforcement_short": _field(match.group("bottom_rft_short"), None, ids),
                "top_reinforcement_long": _field(None if match.group("top_rft_long") == "-" else match.group("top_rft_long"), None, ids),
                "top_reinforcement_short": _field(None if match.group("top_rft_short") == "-" else match.group("top_rft_short"), None, ids),
            })
        for match in BEAM_ROW_RE.finditer(text):
            if match.group("mark").upper() != normalized_id: continue
            ids = [str(record.id)]
            attributes.update({
                "beam_width": _field(float(match.group("width")), "mm", ids),
                "beam_depth": _field(float(match.group("depth")), "mm", ids),
                "bottom_steel_straight": _field(match.group("bottom_straight"), None, ids),
                "bottom_steel_extra_midspan": _field(None if match.group("bottom_midspan") in {"-", "--", "---"} else match.group("bottom_midspan"), None, ids),
                "top_steel_straight": _field(match.group("top_straight"), None, ids),
                "top_steel_extra_continuous_support": _field(None if match.group("top_cont_support") in {"-", "--", "---"} else match.group("top_cont_support"), None, ids),
                "top_steel_extra_end_support": _field(None if match.group("top_end_support") in {"-", "--", "---"} else match.group("top_end_support"), None, ids),
                "side_bars": _field(None if match.group("side_bars") in {"-", "--", "---"} else match.group("side_bars"), None, ids),
                "links_left": _field(match.group("links_left"), None, ids),
                "links_span": _field(match.group("links_span"), None, ids),
                "links_right": _field(match.group("links_right"), None, ids),
            })
        for match in CALLOUT_RE.finditer(text):
            if match.group("mark").upper() != normalized_id: continue
            ids = [str(record.id)]
            attributes.setdefault("member_width", _field(float(match.group("width")), "mm", ids))
            attributes.setdefault("member_depth", _field(float(match.group("depth")), "mm", ids))
            attributes["top_level"] = _field(match.group("level"), "m", ids)
    if levels and "levels" not in attributes:
        numeric_levels = [level for level in levels if re.search(r"\d", level)]
        if numeric_levels: attributes["levels"] = _field(sorted(numeric_levels), "m", evidence_ids, "medium")
    if not attributes:
        attributes["member_specific_data"] = _field(None, None, evidence_ids, "low")
    return attributes

def _ai_attributes(db: Session, member_id: str, member_type: str, records: list[EvidenceRecord]) -> dict | None:
    try:
        model = configured_chat_model("structural_extraction")
    except (ModelConfigurationError, Exception):
        return None
    evidence = "\n\n".join(f"EVIDENCE_ID={record.id}\nSOURCE={record.source_type}\nLOCATION={record.location}\n{(record.original_text or '')[:3500]}" for record in records[:8])
    prompt = f"""You are extracting structured engineering data from source evidence.\nMember ID: {member_id}\nMember type: {member_type}\n\nReturn ONLY a valid JSON object. Create dynamic snake_case keys for every field explicitly tied to {member_id}. Use descriptive names such as beam_width, beam_depth, span_length, offset_start, offset_end, pedestal_width, reinforcement_top, reinforcement_bottom, links_spacing, cover, level, coordinates, and notes when those values are explicitly present. Do not collect dimensions belonging to other members, rooms, grids, openings, or general notes. Do not use a generic dimensions array when the source identifies width, depth, length, thickness, or offset. Do not infer, calculate, or invent values. For each field use this shape: {{\"value\": <source value>, \"unit\": <unit or null>, \"source_evidence_ids\": [<IDs>], \"confidence\": \"high|medium|low\"}}. If a field is not explicitly available, omit it.\n\nSOURCE EVIDENCE:\n{evidence}"""
    try:
        content_parts = [{"type": "text", "text": prompt}]
        try:
            from langchain_core.messages import HumanMessage
            import fitz
            seen_pages = set()
            for record in records:
                page_number = record.location.get("page_number") if isinstance(record.location, dict) else None
                if record.source_type != "pdf" or not page_number or page_number in seen_pages or len(seen_pages) >= 1: continue
                document = db.get(Document, record.document_id)
                if not document: continue
                pdf = fitz.open(document.storage_key)
                page = pdf.load_page(int(page_number) - 1)
                pixmap = page.get_pixmap(matrix=fitz.Matrix(1.0, 1.0), alpha=False)
                image = base64.b64encode(pixmap.tobytes("png")).decode("ascii")
                content_parts.append({"type": "text", "text": f"Reference image for evidence {record.id}, page {page_number}. Inspect this image for dimensions, offsets, reinforcement, levels, and callouts tied to {member_id}."})
                content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}})
                seen_pages.add(page_number)
            response = model.invoke(HumanMessage(content=content_parts))
        except Exception:
            response = model.invoke(prompt)
        content = response.content if hasattr(response, "content") else str(response)
        if isinstance(content, list): content = "".join(str(item) for item in content)
        match = re.search(r"\{.*\}", str(content), re.DOTALL)
        parsed = json.loads(match.group(0)) if match else None
        return parsed if isinstance(parsed, dict) and parsed else None
    except Exception:
        return None


def _canonical(prefix: str, number: str) -> str:
    return f"{prefix.upper()}-{number.upper()}"


def normalize_members(db: Session, project_id: UUID, use_ai: bool = True) -> int:
    """Create/update member records from extracted drawing evidence.

    This is deterministic by design: values are copied from source text and
    marked for review rather than presented as approved engineering data.
    """
    records = (
        db.query(EvidenceRecord)
        .join(DocumentRevision, EvidenceRecord.revision_id == DocumentRevision.id)
        .join(Document, DocumentRevision.document_id == Document.id)
        .filter(
            EvidenceRecord.project_id == project_id,
            EvidenceRecord.document_id == Document.id,
            Document.project_id == project_id,
            DocumentRevision.is_current.is_(True),
        )
        .all()
    )
    grouped: dict[str, dict] = defaultdict(lambda: {"types": set(), "evidence_ids": [], "dimensions": set(), "levels": set()})

    for record in records:
        text = record.original_text or ""
        for match in MEMBER_RE.finditer(text):
            prefix = match.group("prefix").upper()
            member_id = _canonical(prefix, match.group("number"))
            item = grouped[member_id]
            item["types"].add(TYPE_NAMES[prefix])
            item["evidence_ids"].append(str(record.id))
            item["dimensions"].update(DIMENSION_RE.findall(text))
            item["levels"].update(LEVEL_RE.findall(text))

    for member_id, item in grouped.items():
        member = db.query(StructuralMember).filter_by(project_id=project_id, member_id=member_id).one_or_none()
        if member and (member.attributes or {}).get("_provenance", {}).get("extraction") == "ai_assisted":
            continue
        member_records = [record for record in records if member_id.replace("-", "") in (record.original_text or "").upper().replace("-", "")]
        deterministic_attributes = _deterministic_attributes(member_id, member_records, item["evidence_ids"], item["dimensions"], item["levels"])
        has_deterministic_data = any(key != "member_specific_data" for key in deterministic_attributes)
        ai_attributes = _ai_attributes(db, member_id, sorted(item["types"])[0], member_records) if use_ai and not has_deterministic_data else None
        attributes = {**deterministic_attributes, **(ai_attributes or {})}
        attributes["_provenance"] = {"extraction": "ai_assisted" if ai_attributes else "deterministic_source_text", "source_evidence_ids": sorted(set(item["evidence_ids"])), "requires_review": True}
        if member is None:
            member = StructuralMember(
                project_id=project_id,
                member_id=member_id,
                member_type=sorted(item["types"])[0],
                attributes=attributes,
                status="requires_review",
            )
            db.add(member)
        else:
            member.member_type = sorted(item["types"])[0]
            member.attributes = attributes
            member.status = "requires_review"

    return len(grouped)
