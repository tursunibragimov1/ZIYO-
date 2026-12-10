"""Real free-tier HTTP providers: Ollama (local), Groq, Gemini, OpenRouter, HuggingFace.

All use httpx (already a dependency). No paid API is required: each provider is
active only when its key/endpoint is configured in .env. Quota/rate-limit
responses raise QuotaExceeded so tasks move to WAITING instead of failing.
"""
import httpx

from app.core.config import get_settings
from app.services.ai.base import AIProvider, AIResult, QuotaExceeded

settings = get_settings()


def _check(resp: httpx.Response, provider: str) -> None:
    if resp.status_code == 429:
        raise QuotaExceeded(f"{provider}: bepul kvota tugadi (429)")
    if resp.status_code >= 400:
        raise RuntimeError(f"{provider} xatosi {resp.status_code}: {resp.text[:300]}")


class OllamaProvider(AIProvider):
    name = "ollama"

    def is_configured(self) -> bool:
        return bool(settings.OLLAMA_BASE_URL)

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        url = settings.OLLAMA_BASE_URL.rstrip("/") + "/api/generate"
        payload = {"model": settings.OLLAMA_MODEL, "prompt": prompt, "stream": False}
        if system:
            payload["system"] = system
        async with httpx.AsyncClient(timeout=120) as c:
            resp = await c.post(url, json=payload)
        _check(resp, self.name)
        data = resp.json()
        return AIResult(text=data.get("response", ""), provider=self.name, ai_mode="real", model=settings.OLLAMA_MODEL)


class GroqProvider(AIProvider):
    name = "groq"

    def is_configured(self) -> bool:
        return bool(settings.GROQ_API_KEY)

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        async with httpx.AsyncClient(timeout=60) as c:
            resp = await c.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"},
                json={"model": settings.GROQ_MODEL, "messages": messages, "temperature": 0.7},
            )
        _check(resp, self.name)
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return AIResult(text=text, provider=self.name, ai_mode="real", model=settings.GROQ_MODEL)


class GeminiProvider(AIProvider):
    name = "gemini"

    def is_configured(self) -> bool:
        return bool(settings.GEMINI_API_KEY)

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        full = f"{system}\n\n{prompt}" if system else prompt
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.GEMINI_MODEL}:generateContent?key={settings.GEMINI_API_KEY}"
        )
        async with httpx.AsyncClient(timeout=60) as c:
            resp = await c.post(url, json={"contents": [{"parts": [{"text": full}]}]})
        _check(resp, self.name)
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return AIResult(text=text, provider=self.name, ai_mode="real", model=settings.GEMINI_MODEL)


class OpenRouterProvider(AIProvider):
    name = "openrouter"

    def is_configured(self) -> bool:
        return bool(settings.OPENROUTER_API_KEY)

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        async with httpx.AsyncClient(timeout=60) as c:
            resp = await c.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.OPENROUTER_API_KEY}"},
                json={"model": settings.OPENROUTER_MODEL, "messages": messages},
            )
        _check(resp, self.name)
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return AIResult(text=text, provider=self.name, ai_mode="real", model=settings.OPENROUTER_MODEL)


class HuggingFaceProvider(AIProvider):
    name = "huggingface"

    def is_configured(self) -> bool:
        return bool(settings.HUGGINGFACE_API_KEY)

    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        url = f"https://api-inference.huggingface.co/models/{settings.HUGGINGFACE_MODEL}"
        async with httpx.AsyncClient(timeout=120) as c:
            resp = await c.post(
                url,
                headers={"Authorization": f"Bearer {settings.HUGGINGFACE_API_KEY}"},
                json={"inputs": prompt, "parameters": {"max_new_tokens": 1024}},
            )
        _check(resp, self.name)
        data = resp.json()
        if isinstance(data, list) and data:
            text = data[0].get("generated_text", "")
        else:
            text = str(data)
        return AIResult(text=text, provider=self.name, ai_mode="real", model=settings.HUGGINGFACE_MODEL)
