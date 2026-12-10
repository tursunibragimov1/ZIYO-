"""Document generation: essay -> DOCX/PDF, presentation -> PPTX/PDF.

Uses python-docx / python-pptx / pypdf when available. If a library is
missing, falls back to a plain-text file with the same extension contract
so local dev without optional deps still works (and is labelled honestly
in the task output via ``format_fallback``).
"""
from pathlib import Path

from app.services.ai.base import AIResult


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Split generated text into (heading, body) by blank lines / known headings."""
    parts = [p.strip() for p in text.split("\n\n") if p.strip()]
    sections: list[tuple[str, str]] = []
    for p in parts:
        lines = p.split("\n", 1)
        if len(lines) == 2 and len(lines[0]) < 80:
            sections.append((lines[0].strip(), lines[1].strip()))
        else:
            sections.append(("", p))
    return sections or [("", text)]


def build_docx(title: str, ai: AIResult, dest: Path, meta: dict) -> dict:
    info = {"format": "docx", "fallback": False}
    try:
        from docx import Document as DocxDocument
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc = DocxDocument()
        h = doc.add_heading(title, level=0)
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p = doc.add_paragraph(
            f"Fan: {meta.get('subject') or '—'}  |  Ish turi: {meta.get('work_type') or 'referat'}  |  "
            f"Hajm: {meta.get('volume_pages') or '—'} bet"
        )
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for heading, body in _split_sections(ai.text):
            if heading:
                doc.add_heading(heading, level=1)
            para = doc.add_paragraph(body)
            for run in para.runs:
                run.font.size = Pt(12)
        doc.add_paragraph(f"\n[{ai.provider} · {ai.ai_mode} rejimi]")
        doc.save(str(dest))
        info["word_count"] = len(ai.text.split())
        return info
    except Exception:
        dest.write_text(f"{title}\n\n{ai.text}", encoding="utf-8")
        info["fallback"] = True
        info["word_count"] = len(ai.text.split())
        return info


def _escape_pdf_text(text: str) -> bytes:
    """Encode a line for a PDF literal string (WinAnsi/cp1252, escaped)."""
    raw = text.encode("cp1252", errors="replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def build_pdf(title: str, ai: AIResult, dest: Path, meta: dict) -> dict:
    info = {"format": "pdf", "fallback": False}
    try:
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        lines = [title, "", f"Fan: {meta.get('subject') or '—'}", ""] + ai.text.split("\n")
        wrapped: list[str] = []
        for line in lines:
            wrapped.extend(_wrap(line, 80))
        per_page = 45
        pages_lines = [wrapped[i:i + per_page] for i in range(0, len(wrapped), per_page)] or [[""]]

        def _font(base: str) -> DictionaryObject:
            font = DictionaryObject()
            font.update({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject(f"/{base}"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            })
            return font

        writer = PdfWriter()
        for page_index, page_lines in enumerate(pages_lines):
            page = writer.add_blank_page(width=595, height=842)
            fonts = DictionaryObject()
            fonts[NameObject("/F1")] = _font("Helvetica")
            fonts[NameObject("/F2")] = _font("Helvetica-Bold")
            resources = DictionaryObject()
            resources[NameObject("/Font")] = fonts
            page[NameObject("/Resources")] = resources

            if page_index == 0:
                stream = bytearray(b"BT\n/F2 16 Tf\n20 TL\n72 770 Td\n")
            else:
                stream = bytearray(b"BT\n/F1 11 Tf\n14 TL\n72 770 Td\n")
            for i, line in enumerate(page_lines):
                if i > 0:
                    stream += b"T*\n"
                    if page_index == 0 and i == 1:
                        stream += b"/F1 11 Tf\n14 TL\n"
                stream += b"(" + _escape_pdf_text(line) + b") Tj\n"
            stream += b"ET\n"
            content = DecodedStreamObject()
            content.set_data(bytes(stream))
            page[NameObject("/Contents")] = writer._add_object(content)

        with open(dest, "wb") as fh:
            writer.write(fh)
        info["page_count"] = len(pages_lines)
        info["word_count"] = len(ai.text.split())
        return info
    except Exception:
        dest.write_text(f"{title}\n\n{ai.text}", encoding="utf-8")
        info["fallback"] = True
        info["word_count"] = len(ai.text.split())
        return info


def _wrap(line: str, width: int) -> list[str]:
    if len(line) <= width:
        return [line]
    out = []
    while line:
        out.append(line[:width])
        line = line[width:]
    return out


def build_pptx(title: str, slides: list[dict], ai: AIResult, dest: Path) -> dict:
    info = {"format": "pptx", "fallback": False, "slides_count": len(slides)}
    try:
        from pptx import Presentation as PptxPresentation
        from pptx.util import Inches, Pt

        prs = PptxPresentation()
        # Title slide
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = title
        if len(slide.placeholders) > 1:
            slide.placeholders[1].text = f"ZIYO+ · {ai.provider} ({ai.ai_mode})"
        for s in slides:
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = s.get("title", "")
            tf = slide.placeholders[1].text_frame
            tf.clear()
            for bullet in s.get("bullets", []):
                p = tf.add_paragraph()
                p.text = bullet
                p.font.size = Pt(18)
        prs.save(str(dest))
        return info
    except Exception:
        lines = [title, ""]
        for s in slides:
            lines.append(f"## {s.get('title','')}")
            lines += [f"- {b}" for b in s.get("bullets", [])]
            lines.append("")
        dest.write_text("\n".join(lines), encoding="utf-8")
        info["fallback"] = True
        return info


def slides_from_text(text: str, slides_count: int) -> list[dict]:
    """Turn generated text into slide dicts (title + bullets)."""
    sections = _split_sections(text)
    slides: list[dict] = []
    for i in range(slides_count):
        if i < len(sections):
            heading, body = sections[i]
            bullets = [b.strip(" -•") for b in body.split("\n") if b.strip()][:5]
            if not bullets and body:
                bullets = [body[:180]]
            slides.append({"title": heading or f"Slayd {i+1}", "bullets": bullets or ["—"]})
        else:
            slides.append({"title": f"Slayd {i+1}", "bullets": ["—"]})
    return slides
