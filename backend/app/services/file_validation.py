from pathlib import Path
import hashlib
from fastapi import HTTPException, UploadFile
ALLOWED = {".pdf", ".xlsx", ".xlsm"}
MAGIC = {".pdf": b"%PDF", ".xlsx": b"PK", ".xlsm": b"PK"}
async def validate_and_hash(upload: UploadFile, max_bytes: int) -> tuple[str, int, str]:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED: raise HTTPException(415, f"Unsupported document type: {suffix or 'missing extension'}")
    digest = hashlib.sha256(); total = 0; first = b""
    while chunk := await upload.read(1024 * 1024):
        if not first: first = chunk[:16]
        total += len(chunk)
        if total > max_bytes: raise HTTPException(413, "Document exceeds the configured upload limit")
        digest.update(chunk)
    expected = MAGIC[suffix]
    if expected and not first.startswith(expected): raise HTTPException(415, "File content does not match its extension")
    await upload.seek(0); return digest.hexdigest(), total, suffix

async def stream_upload(upload: UploadFile, max_bytes: int, destination: Path) -> tuple[str, int, str]:
    """Validate and persist an upload in one pass instead of reading it twice."""
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(415, f"Unsupported document type: {suffix or 'missing extension'}")

    digest = hashlib.sha256()
    total = 0
    first = b""
    partial = destination.with_name(f".{destination.name}.part")
    try:
        with partial.open("wb") as output:
            while chunk := await upload.read(1024 * 1024):
                if not first:
                    first = chunk[:16]
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(413, "Document exceeds the configured upload limit")
                digest.update(chunk)
                output.write(chunk)

        expected = MAGIC[suffix]
        if expected and not first.startswith(expected):
            raise HTTPException(415, "File content does not match its extension")
        partial.replace(destination)
        return digest.hexdigest(), total, suffix
    except Exception:
        partial.unlink(missing_ok=True)
        raise

