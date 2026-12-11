"""Shared text generation: try real providers in priority order.

Quota exhaustion on one provider -> try the next free provider.
All real providers exhausted -> QuotaExceeded (task goes to WAITING).
No real provider configured -> demo provider (only if AI_ALLOW_DEMO),
always labelled ai_mode="demo". Never pretends demo output is real AI.

Note: backend/app/api/services.py still has its own copy of this logic
(legacy); new code (bot_service) should use this module.
"""
from app.core.config import get_settings
from app.services.ai.base import QuotaExceeded
from app.services.ai.registry import get_all_providers

settings = get_settings()


async def generate_text(prompt: str, system: str = ""):
    providers = get_all_providers()
    last_err: Exception | None = None
    tried_real = False
    for name in settings.AI_PROVIDER_PRIORITY:
        p = providers.get(name)
        if p is None or not p.is_configured():
            continue
        tried_real = True
        try:
            return await p.generate_text(prompt, system=system)
        except QuotaExceeded as e:
            last_err = e
            continue
        except Exception as e:  # connection error etc -> try next provider
            last_err = e
            continue
    if last_err is not None and tried_real:
        raise QuotaExceeded(str(last_err))
    if settings.AI_ALLOW_DEMO:
        return await providers["demo"].generate_text(prompt, system=system)
    raise RuntimeError(
        "Hech qanday AI provayder sozlanmagan. .env da GROQ_API_KEY / "
        "GEMINI_API_KEY / OPENROUTER_API_KEY / HUGGINGFACE_API_KEY dan "
        "birini sozlang yoki AI_ALLOW_DEMO=true qiling."
    )
