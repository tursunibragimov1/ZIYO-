"""Parse OCR/PDF text into questions.

Strategy (honest, no fake AI):
1. Heuristic parser for common test formats (numbered questions, A/B/C/D options).
2. If heuristics find nothing and a real AI provider is configured, ask AI to
   structure the text into JSON questions.
3. Otherwise return what was found (possibly empty) — the user can edit/add
   questions manually in the UI (verify step). Never invents questions.
"""
import json
import re

from app.services.ai.base import AIResult

OPTION_RE = re.compile(r"^\s*([A-Da-d])[\.\)]\s*(.+)$")
QUESTION_RE = re.compile(r"^\s*(?:\d+[\.\)]|Q[:\s])\s*(.+)$")


def heuristic_parse(pages: list[tuple[int, str]]) -> list[dict]:
    questions: list[dict] = []
    current: dict | None = None

    def flush():
        nonlocal current
        if current and current["question_text"].strip():
            questions.append(current)
        current = None

    for page_no, text in pages:
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            opt = OPTION_RE.match(line)
            qm = QUESTION_RE.match(line)
            if qm and not opt:
                flush()
                current = {
                    "question_text": qm.group(1).strip(),
                    "options": [],
                    "correct_answer": None,
                    "explanation": None,
                    "page_number": page_no,
                }
            elif opt and current is not None:
                current["options"].append(f"{opt.group(1).upper()}. {opt.group(2).strip()}")
            elif current is not None and current["options"]:
                # continuation of last option
                current["options"][-1] += " " + line
            elif current is not None:
                current["question_text"] += " " + line
    flush()
    # Keep only plausible questions (text + at least 2 options OR standalone)
    return [q for q in questions if q["question_text"]]


async def ai_parse(pages: list[tuple[int, str]], ai: AIResult | None, generate) -> list[dict]:
    """Ask a REAL provider to structure text. ``generate`` is an async callable
    prompt->AIResult. Only called when ai_mode == 'real'."""
    joined = "\n\n".join(f"[Sahifa {p}]\n{t}" for p, t in pages)[:12000]
    prompt = (
        "Quyidagi matndan test savollarini ajratib ol. Faqat JSON array qaytar: "
        '[{"question_text": "...", "options": ["A. ...", "B. ..."], "correct_answer": "A", '
        '"explanation": "...", "page_number": 1}]. '
        "Matnda bo'lmagan savol o'ylab topma.\n\n" + joined
    )
    result = await generate(prompt)
    if result.ai_mode != "real":
        return []
    m = re.search(r"\[.*\]", result.text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict) and item.get("question_text"):
            out.append({
                "question_text": str(item["question_text"]),
                "options": [str(o) for o in item.get("options", [])],
                "correct_answer": item.get("correct_answer"),
                "explanation": item.get("explanation"),
                "page_number": item.get("page_number"),
            })
    return out
