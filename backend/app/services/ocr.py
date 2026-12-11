"""OCR adapter: PDF text extraction (pypdf) + image OCR (Tesseract if installed).

Returns per-page text so questions keep their page_number. If Tesseract is not
installed, image OCR raises a clear error instead of pretending to work.
"""
import shutil
from pathlib import Path

from app.core.config import get_settings

settings = get_settings()


def extract_pdf_pages(path: Path) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except Exception as e:
        raise RuntimeError(f"pypdf o'rnatilmagan: {e}")
    try:
        reader = PdfReader(str(path))
    except Exception as e:
        raise RuntimeError(f"PDF o'qib bo'lmadi: {e}")
    pages = []
    for i, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append((i, text))
    return pages


def ocr_image(path: Path) -> str:
    if not shutil.which(settings.TESSERACT_CMD):
        raise RuntimeError(
            "Tesseract OCR o'rnatilmagan. Rasm OCR uchun tesseract-ocr ni o'rnating "
            "(masalan: apt install tesseract-ocr tesseract-ocr-uzb) yoki PDF (matnli) yuklang."
        )
    try:
        import pytesseract
        from PIL import Image
    except Exception as e:
        raise RuntimeError(f"OCR kutubxonalari yetishmaydi (pytesseract/Pillow): {e}")
    return pytesseract.image_to_string(Image.open(str(path)), lang=settings.TESSERACT_LANG)


def extract_text_pages(path: Path, ext: str) -> list[tuple[int, str]]:
    ext = ext.lower()
    if ext == ".pdf":
        return extract_pdf_pages(path)
    if ext in {".jpg", ".jpeg", ".png", ".bmp", ".tiff"}:
        text = ocr_image(path)
        return [(1, text)] if text.strip() else []
    if ext in {".txt", ".md"}:
        return [(1, path.read_text(encoding="utf-8", errors="ignore"))]
    if ext == ".docx":
        try:
            from docx import Document as DocxDocument
            doc = DocxDocument(str(path))
            text = "\n".join(p.text for p in doc.paragraphs)
            return [(1, text)] if text.strip() else []
        except Exception as e:
            raise RuntimeError(f"DOCX o'qib bo'lmadi: {e}")
    raise RuntimeError(f"Qo'llab-quvvatlanmaydigan format: {ext}")


def ocr_available() -> bool:
    """True if the Tesseract binary is installed (image OCR possible)."""
    return shutil.which(settings.TESSERACT_CMD) is not None
