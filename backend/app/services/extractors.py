from pathlib import Path
from sqlalchemy.orm import Session
from ..models import Document, DocumentRevision, EvidenceRecord

def _jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None: return value
    if isinstance(value, (list, tuple)): return [_jsonable(item) for item in value]
    if hasattr(value, "x") and hasattr(value, "y"):
        return {"x": float(value.x), "y": float(value.y), "z": float(getattr(value, "z", 0))}
    return str(value)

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
def extract_document(path: Path, db: Session, document: Document, revision: DocumentRevision):
    if path.suffix.lower() == ".pdf": return extract_pdf(path, db, document, revision)
    if path.suffix.lower() in {".xlsx", ".xlsm"}: return extract_excel(path, db, document, revision)
    raise ValueError(f"No extractor for {path.suffix}")

