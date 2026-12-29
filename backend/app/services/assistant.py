import re
from sqlalchemy.orm import Session
from ..models import EvidenceRecord

DIMENSION_RE = re.compile(r"\b\d{2,5}\s*[xX×]\s*\d{2,5}\b")

def _excerpt(text: str, terms: list[str]) -> str:
    clean = " ".join(text.split())
    if len(clean) <= 520: return clean
    lower = clean.lower(); position = min((lower.find(term.lower()) for term in terms if lower.find(term.lower()) >= 0), default=0)
    start = max(0, position - 180); excerpt = clean[start:start + 520]
    return f"…{excerpt}" if start else excerpt

def _location_label(location: dict) -> str:
    if "page_number" in location: return f"page {location['page_number']}"
    if "sheet" in location: return f"sheet {location['sheet']}"
    if "handle" in location: return f"CAD entity {location['handle']}"
    return "uploaded evidence"

def evidence_answer(db: Session, project_id, question: str) -> dict:
    member_ids = re.findall(r"\b[A-Z]{1,4}\d+\b", question.upper()); query = db.query(EvidenceRecord).filter(EvidenceRecord.project_id == project_id)
    if member_ids: query = query.filter(*[EvidenceRecord.original_text.ilike(f"%{member}%") for member in member_ids])
    records = query.order_by(EvidenceRecord.created_at.desc()).limit(12).all()
    if not records: return {"answer": "I could not find a matching statement in the uploaded project evidence. Try a member ID such as F3, or ask about a specific document page.", "verified": False, "sources": []}
    dimensions = sorted({match.replace(" ", "") for record in records for match in DIMENSION_RE.findall(record.original_text or "")})
    subject = ", ".join(member_ids) if member_ids else "your question"
    cad_records = [r for r in records if r.source_type == "cad_entity"]
    detail_lines = []
    for record in cad_records[:8]:
        attributes = record.location.get("attributes", {})
        useful = [f"{key}={value}" for key, value in attributes.items() if key in {"layer", "insert", "start", "end", "center", "radius", "text", "height", "rotation", "xscale", "yscale", "extrusion", "defpoint", "defpoint2", "defpoint3"}]
        if useful: detail_lines.append(f"- `{record.location.get('handle', 'unknown')}`: " + ", ".join(useful))
    details = "\n".join(detail_lines)
    answer = (f"### Findings\n\n- **Member/query:** {subject}\n- **Dimensions found:** {', '.join(dimensions) or 'Not explicitly stated'}\n- **Evidence records:** {len(records)}\n" + (f"\n### CAD details\n\n{details}\n" if details else "") + "\n> These are source-reported values and still require engineering review.")
    return {"answer": answer, "verified": True, "sources": [{"evidence_id": str(r.id), "source_type": r.source_type, "location": r.location, "location_label": _location_label(r.location), "excerpt": _excerpt(r.original_text or "", member_ids), "attributes": r.location.get("attributes", {}), "status": r.status} for r in records]}

