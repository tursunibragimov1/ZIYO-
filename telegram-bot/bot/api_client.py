"""Thin async client for the ZIYO+ backend API (single source of truth).

The bot never touches the DB directly — all auth/credits/services go
through the backend, so web and Telegram share one user system.
"""
import os

import httpx

API_BASE = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")
API_PREFIX = "/api/v1"


class BackendClient:
    def __init__(self):
        self._tokens: dict[int, str] = {}  # telegram_id -> access_token (in-memory cache)

    async def _request(self, method: str, path: str, telegram_id: int | None = None, **kw):
        headers = kw.pop("headers", {})
        if telegram_id is not None and telegram_id in self._tokens:
            headers["Authorization"] = f"Bearer {self._tokens[telegram_id]}"
        async with httpx.AsyncClient(timeout=120) as c:
            resp = await c.request(method, f"{API_BASE}{API_PREFIX}{path}", headers=headers, **kw)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text[:200])
            except Exception:
                detail = resp.text[:200]
            raise RuntimeError(detail)
        return resp.json() if resp.content else {}

    async def ensure_user(self, telegram_id: int, username: str | None, full_name: str | None, referral_code: str | None = None) -> dict:
        data = await self._request("POST", "/auth/telegram", json={
            "telegram_id": str(telegram_id), "username": username,
            "full_name": full_name, "referral_code": referral_code,
        })
        self._tokens[telegram_id] = data["access_token"]
        return data

    async def me(self, telegram_id: int) -> dict:
        return await self._request("GET", "/auth/me", telegram_id=telegram_id)

    async def credits(self, telegram_id: int) -> dict:
        return await self._request("GET", "/referral/credits", telegram_id=telegram_id)

    async def referral_stats(self, telegram_id: int) -> dict:
        return await self._request("GET", "/referral/stats", telegram_id=telegram_id)

    async def tutor_ask(self, telegram_id: int, question: str) -> dict:
        return await self._request("POST", "/services/tutor/ask", telegram_id=telegram_id, json={"question": question})

    async def essay(self, telegram_id: int, topic: str, subject: str | None = None, pages: int = 10) -> dict:
        return await self._request("POST", "/services/essay/generate", telegram_id=telegram_id,
                                   json={"topic": topic, "subject": subject, "volume_pages": pages, "format": "docx"})

    async def presentation(self, telegram_id: int, topic: str, slides: int = 10) -> dict:
        return await self._request("POST", "/services/presentation/generate", telegram_id=telegram_id,
                                   json={"topic": topic, "slides_count": slides, "format": "pptx"})

    async def task_status(self, telegram_id: int, task_id: str) -> dict:
        return await self._request("GET", f"/tasks/{task_id}", telegram_id=telegram_id)

    async def download_document(self, telegram_id: int, document_id: str) -> bytes:
        headers = {"Authorization": f"Bearer {self._tokens[telegram_id]}"}
        async with httpx.AsyncClient(timeout=120) as c:
            resp = await c.get(f"{API_BASE}{API_PREFIX}/documents/{document_id}/download", headers=headers)
        resp.raise_for_status()
        return resp.content
