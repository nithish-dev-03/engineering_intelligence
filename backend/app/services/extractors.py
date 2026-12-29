from pathlib import Path
import shutil
import subprocess
from sqlalchemy.orm import Session
from ..core.config import get_settings
from ..models import Document, DocumentRevision, EvidenceRecord

def _jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None: return value
    if isinstance(value, (list, tuple)): return [_jsonable(item) for item in value]
    if hasattr(value, "x") and hasattr(value, "y"):
        return {"x": float(value.x), "y": float(value.y), "z": float(getattr(value, "z", 0))}
    return str(value)

def _cad_attributes(entity):
    try: attributes = entity.dxfattribs()
    except (AttributeError, TypeError): attributes = {}
    return {key: _jsonable(value) for key, value in attributes.items()}

def _cad_text(kind, handle, attributes):
    lines = [f"CAD entity {handle}", f"Type: {kind}"]
    for key, value in attributes.items(): lines.append(f"{key}: {value}")
    return "\n".join(lines)
def _evidence(db, document, revision, source_type, location, text, method):
    if text and text.strip(): db.add(EvidenceRecord(project_id=document.project_id, document_id=document.id, revision_id=revision.id, source_type=source_type, location=location, original_text=text[:20000], extraction_method=method))
def extract_pdf(path: Path, db: Session, document: Document, revision: DocumentRevision):
    import fitz
    pdf = fitz.open(path); scanned = 0
    for index, page in enumerate(pdf):
        text = page.get_text("text"); scanned += len(text.strip()) < 20
        _evidence(db, document, revision, "pdf", {"page_number": index + 1, "rect": [0, 0, page.rect.width, page.rect.height]}, text, "native_text")
    return {"pages": len(pdf), "scanned_pages": scanned}
def extract_excel(path: Path, db: Session, document: Document, revision: DocumentRevision):
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True, data_only=False); cells = 0
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            values = [f"{cell.coordinate}: {cell.value}" for cell in row if cell.value is not None]
            if values: _evidence(db, document, revision, "excel", {"sheet": sheet.title, "cells": [x.split(':')[0] for x in values]}, " | ".join(values), "openpyxl"); cells += len(values)
    return {"sheets": len(book.sheetnames), "cells": cells}
def extract_dxf(path: Path, db: Session, document: Document, revision: DocumentRevision):
    import ezdxf
    drawing = ezdxf.readfile(path); counts = {}
    for entity in drawing.modelspace():
        kind = entity.dxftype(); counts[kind] = counts.get(kind, 0) + 1
        handle = entity.dxf.handle; attributes = _cad_attributes(entity)
        text = _cad_text(kind, handle, attributes)
        layer = attributes.get("layer")
        _evidence(db, document, revision, "cad_entity", {"handle": handle, "entity_type": kind, "layer": layer, "attributes": attributes}, text, "ezdxf")
    return {"version": drawing.dxfversion, "entities": sum(counts.values()), "entity_counts": counts}
def convert_dwg(path: Path, output_dir: Path) -> Path:
    settings = get_settings()
    if not settings.oda_file_converter_path: raise RuntimeError("ODA_FILE_CONVERTER_PATH is not configured; DWG conversion was not attempted")
    output_dir.mkdir(parents=True, exist_ok=True); command = [settings.oda_file_converter_path, str(path.parent), str(output_dir), settings.cad_output_version, "DXF", "0", "1"]
    if shutil.which("xvfb-run"):
        command = ["xvfb-run", "-a", *command]
    subprocess.run(command, check=True, timeout=settings.cad_conversion_timeout, capture_output=True, text=True)
    result = output_dir / f"{path.stem}.dxf"
    if not result.exists(): raise RuntimeError("ODA completed without producing the expected DXF")
    return result
def extract_document(path: Path, db: Session, document: Document, revision: DocumentRevision):
    if path.suffix.lower() == ".pdf": return extract_pdf(path, db, document, revision)
    if path.suffix.lower() in {".xlsx", ".xlsm"}: return extract_excel(path, db, document, revision)
    if path.suffix.lower() == ".dxf": return extract_dxf(path, db, document, revision)
    if path.suffix.lower() == ".dwg": return extract_dxf(convert_dwg(path, get_settings().temp_dir / str(document.id)), db, document, revision)
    raise ValueError(f"No extractor for {path.suffix}")

