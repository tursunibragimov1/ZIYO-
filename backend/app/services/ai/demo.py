"""Demo provider — used ONLY when no real free provider is configured.

It builds a structured template from the prompt (topic extraction) so the
whole pipeline (DOCX/PPTX generation, tasks, credits) can be tested end-to-end
at 0 so'm. Output is always labelled ``ai_mode="demo"`` and every generated
document/chat answer carries a visible DEMO notice. It never claims to be AI.
"""
import re

from app.services.ai.base import AIProvider, AIResult


def _extract_topic(prompt: str) -> str:
    m = re.search(r"[Mm]avzu[:\s]+(.+)", prompt)
    if m:
        return m.group(1).strip().split("\n")[0][:200]
    m = re.search(r"[Tt]opic[:\s]+(.+)", prompt)
    if m:
        return m.group(1).strip().split("\n")[0][:200]
    # Tutor / subject-chat prompts: "Savol: ..." — use the question as topic
    m = re.search(r"Savol[:\s]+(.+)", prompt, re.S)
    if m:
        return m.group(1).strip().split("\n")[0][:200]
    return "tanlangan mavzu"


class DemoProvider(AIProvider):
    name = "demo"
    ai_mode = "demo"

    def is_configured(self) -> bool:
        return True  # always available locally, but clearly demo

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        topic = _extract_topic(prompt)
        text = (
            f"[DEMO REJIMI — bu matn sun'iy intellekt tomonidan emas, shablon asosida tayyorlandi]\n\n"
            f"Mavzu: {topic}\n\n"
            f"Kirish\n{topic} — zamonaviy ta'lim va ilm-fan uchun dolzarb masalalardan biridir. "
            f"Ushbu ishda mavzuning asosiy jihatlari, tarixiy rivojlanishi va amaliy ahamiyati ko'rib chiqiladi.\n\n"
            f"Asosiy qism\nBirinchi navbatda, {topic} tushunchasining mohiyati va asosiy belgilari tahlil qilinadi. "
            f"Keyingi bosqichda mavzuga oid asosiy yondashuvlar, nazariy asoslar va amaliy misollar keltiriladi. "
            f"Shuningdek, mavzuning jamiyat va soha rivojlanishidagi o'rni alohida yoritiladi.\n\n"
            f"Xulosa\nYuqoridagilardan kelib chiqib, {topic} mavzusi chuqur o'rganishni talab qiladigan dolzarb yo'nalish ekani ta'kidlanadi. "
            f"Kelgusida ushbu yo'nalishda qo'shimcha tadqiqotlar olib borish maqsadga muvofiqdir.\n\n"
            f"[Eslatma: Haqiqiy AI matni uchun .env da bepul provayder kaliti (GROQ_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY) "
            f"yoki mahalliy Ollama sozlang. Hozir demo shablon ishlatilmoqda.]"
        )
        return AIResult(text=text, provider=self.name, ai_mode="demo", model="template-v1")
