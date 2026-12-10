"""AI provider adapters (swappable, free-tier first, demo clearly labelled)."""
from app.services.ai.base import AIProvider, AIResult, QuotaExceeded
from app.services.ai.registry import get_provider, get_all_providers, provider_statuses

__all__ = ["AIProvider", "AIResult", "QuotaExceeded", "get_provider", "get_all_providers", "provider_statuses"]
