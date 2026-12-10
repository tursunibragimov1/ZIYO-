"""RAG over user materials: chunking + keyword retrieval (works at 0 so'm,
no embedding API needed). Embeddings column exists for future pgvector use;
retrieval currently uses TF-style keyword scoring over chunks, which is
honest and effective for Uzbek lecture texts. Answers must cite page numbers
and must say "materialda topilmadi" when nothing relevant is found.
"""
import math
import re
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learning import MaterialChunk

TOKEN_RE = re.compile(r"[a-zA-Z0ʻ'ʼ`]+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text) if len(t) > 2]


def chunk_text(text: str, page_number: int | None, chunk_size: int = 1200, overlap: int = 200) -> list[dict]:
    chunks = []
    start = 0
    idx = 0
    while start < len(text):
        end = start + chunk_size
        piece = text[start:end].strip()
        if piece:
            chunks.append({"content": piece, "page_number": page_number, "chunk_index": idx})
            idx += 1
        if end >= len(text):
            break
        start = end - overlap
    return chunks


async def index_material(db: AsyncSession, material_id, pages: list[tuple[int, str]]) -> int:
    total = 0
    for page_no, text in pages:
        for c in chunk_text(text, page_no):
            db.add(MaterialChunk(material_id=material_id, **c))
            total += 1
    await db.flush()
    return total


def _score(query_tokens: Counter, chunk_tokens: Counter, doc_len: int) -> float:
    score = 0.0
    for tok, qf in query_tokens.items():
        tf = chunk_tokens.get(tok, 0)
        if tf:
            score += qf * (1 + math.log(tf)) / (1 + math.log(doc_len + 1))
    return score


async def retrieve(db: AsyncSession, subject_id, query: str, top_k: int = 5) -> list[dict]:
    """Return relevant chunks with material title + page. Empty if no match."""
    from app.models.learning import Material

    rows = (await db.execute(
        select(MaterialChunk, Material.title)
        .join(Material, MaterialChunk.material_id == Material.id)
        .where(Material.subject_id == subject_id)
    )).all()
    if not rows:
        return []
    q_tokens = Counter(tokenize(query))
    if not q_tokens:
        return []
    scored = []
    for chunk, title in rows:
        c_tokens = Counter(tokenize(chunk.content))
        s = _score(q_tokens, c_tokens, len(c_tokens))
        if s > 0:
            scored.append((s, chunk, title))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "material_id": str(chunk.material_id),
            "title": title,
            "page": chunk.page_number,
            "snippet": chunk.content[:400],
            "score": round(s, 4),
        }
        for s, chunk, title in scored[:top_k]
    ]


def build_context(sources: list[dict]) -> str:
    parts = []
    for s in sources:
        page = f", {s['page']}-sahifa" if s.get("page") else ""
        parts.append(f"[{s['title']}{page}]\n{s['snippet']}")
    return "\n\n---\n\n".join(parts)
