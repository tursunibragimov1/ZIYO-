"""AI provider adapter interface.

Every provider implements the same contract so the rest of the system never
depends on a concrete vendor. ``ai_mode`` is ``"real"`` for real providers and
``"demo"`` for the local demo provider — demo output is NEVER presented as
real AI (see DemoProvider).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


class QuotaExceeded(Exception):
    """Raised when a free-tier quota is exhausted -> task goes to WAITING."""


@dataclass
class AIResult:
    text: str
    provider: str
    ai_mode: str  # "real" | "demo"
    model: str = ""
    usage: dict = field(default_factory=dict)


class AIProvider(ABC):
    name: str = "base"
    ai_mode: str = "real"

    @abstractmethod
    async def generate_text(self, prompt: str, system: str = "", **kwargs) -> AIResult:
        ...

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Default: no embeddings (keyword retrieval fallback in RAG)."""
        return [[0.0] for _ in texts]

    @abstractmethod
    def is_configured(self) -> bool:
        """True only if a real API key / local endpoint is actually set up."""
        ...

    def is_available(self) -> bool:
        return self.is_configured()

    def get_name(self) -> str:
        return self.name
