"""Provider registry: picks the first configured real provider, else demo.

Priority comes from settings.AI_PROVIDER_PRIORITY. Demo is used only when
AI_ALLOW_DEMO is on and no real provider is configured — and is always
labelled ai_mode="demo" upstream.
"""
from app.core.config import get_settings
from app.services.ai.base import AIProvider
from app.services.ai.demo import DemoProvider
from app.services.ai.http_providers import (
    GeminiProvider, GroqProvider, HuggingFaceProvider, OllamaProvider, OpenRouterProvider,
)

settings = get_settings()

_PROVIDERS: dict[str, AIProvider] = {
    "ollama": OllamaProvider(),
    "groq": GroqProvider(),
    "gemini": GeminiProvider(),
    "openrouter": OpenRouterProvider(),
    "huggingface": HuggingFaceProvider(),
    "demo": DemoProvider(),
}


def get_all_providers() -> dict[str, AIProvider]:
    return dict(_PROVIDERS)


def get_provider() -> AIProvider:
    for name in settings.AI_PROVIDER_PRIORITY:
        p = _PROVIDERS.get(name)
        if p and p.is_configured():
            # Ollama endpoint may be set but server down — caller handles
            # connection errors by falling through to the next provider.
            return p
    if settings.AI_ALLOW_DEMO:
        return _PROVIDERS["demo"]
    raise RuntimeError(
        "Hech qanday AI provayder sozlanmagan. .env da GROQ_API_KEY / GEMINI_API_KEY / "
        "OPENROUTER_API_KEY / HUGGINGFACE_API_KEY dan birini yoki Ollama ni sozlang."
    )


def provider_statuses() -> list[dict]:
    out = []
    for name, p in _PROVIDERS.items():
        out.append({
            "provider": name,
            "ai_mode": p.ai_mode,
            "configured": p.is_configured(),
            "is_demo": p.ai_mode == "demo",
        })
    return out
