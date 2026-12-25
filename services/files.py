"""Upload validation, storage, and path-traversal-safe file serving."""

import io
from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pypdf import PdfReader

DEFAULT_UPLOAD_DIR = Path("uploads")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 10

EXT_BY_TYPE = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
}
MIME_TO_SHORT = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpeg",
}
MAGIC_HEADERS = (b"%PDF", b"\x89PNG", b"\xff\xd8\xff")


def check_pdf_pages(file_bytes: bytes) -> int:
    return len(PdfReader(io.BytesIO(file_bytes)).pages)


async def read_and_validate_upload(file: UploadFile) -> bytes:
    if file.content_type not in EXT_BY_TYPE:
        raise HTTPException(status_code=400, detail="Only PDF, JPEG, or PNG files allowed")
    file_bytes = await file.read()
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")
    if not file_bytes.startswith(MAGIC_HEADERS):
        raise HTTPException(status_code=415, detail="Invalid file signature")
    if file.content_type == "application/pdf":
        page_count = await run_in_threadpool(check_pdf_pages, file_bytes)
        if page_count > MAX_PDF_PAGES:
            raise HTTPException(status_code=400, detail="PDF too long (max 10 pages)")
    return file_bytes


def save_upload(
    file_bytes: bytes,
    content_type: str,
    upload_dir: Path = DEFAULT_UPLOAD_DIR,
) -> str:
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_key = f"{uuid.uuid4().hex}{EXT_BY_TYPE[content_type]}"
    (upload_dir / file_key).write_bytes(file_bytes)
    return file_key


def remove_upload(file_key: str, upload_dir: Path = DEFAULT_UPLOAD_DIR) -> None:
    path = upload_dir / file_key
    if path.exists():
        path.unlink()


def serve_stored_file(file_key: str, upload_dir: Path = DEFAULT_UPLOAD_DIR) -> FileResponse:
    base_dir = upload_dir.resolve()
    file_path = (base_dir / file_key).resolve()
    if base_dir not in file_path.parents or not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(file_path)
