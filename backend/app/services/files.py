"""File storage helpers: per-user directories, extension/size validation,
path-traversal protection. Files are never served without ownership checks
(API layer verifies user_id before returning a path)."""
import os
import re
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile

from app.core.config import get_settings

settings = get_settings()


def user_upload_dir(user_id: UUID) -> Path:
    d = Path(settings.UPLOAD_DIR) / str(user_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_filename(name: str) -> str:
    base = Path(name).name
    base = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base).strip()
    return base or "file"


def validate_upload(file: UploadFile) -> str:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        ext_text = ext or "noma'lum"
        allowed_text = ", ".join(settings.ALLOWED_EXTENSIONS)
        detail = f"Ruxsat etilmagan fayl turi: {ext_text}. Ruxsat: {allowed_text}"
        raise HTTPException(
            status_code=400,
            detail=detail,
        )
    return ext


async def save_upload(file: UploadFile, user_id: UUID) -> tuple[Path, str]:
    ext = validate_upload(file)
    content = await file.read()
    if len(content) > settings.MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Fayl hajmi juda katta (maks 50MB)")
    if not content:
        raise HTTPException(status_code=400, detail="Bo'sh fayl yuklandi")
    dest = user_upload_dir(user_id) / f"{os.urandom(6).hex()}_{safe_filename(file.filename or 'file')}"
    dest.write_bytes(content)
    return dest, ext


def ensure_inside_uploads(path: Path, user_id: UUID) -> Path:
    base = user_upload_dir(user_id).resolve()
    resolved = path.resolve()
    if base not in resolved.parents and resolved != base:
        raise HTTPException(status_code=403, detail="Faylga ruxsat yo'q")
    return resolved
