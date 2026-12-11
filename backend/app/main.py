"""ZIYO+ FastAPI entrypoint.

Local dev: SQLite + inline tasks (0 so'm). Production: PostgreSQL via
DATABASE_URL. Alembic hooks: if backend/alembic.ini exists, migrations run
on startup; otherwise create_all fallback (dev only).
"""
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Support both import paths: ``app.main:app`` (Root Directory = backend/)
# and ``backend.app.main:app`` (Root Directory = repo root). The code below
# imports ``app.…``, so make sure ``backend/`` is on sys.path either way.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import admin as admin_api
from app.api import auth as auth_api
from app.api import referral as referral_api
from app.api import services as services_api
from app.core.config import get_settings
from app.core.database import async_session_maker, close_db, init_db
from app.services import seed as seed_service
from app.services.ai.registry import provider_statuses
from app.services.telegram_bot import bot_status, start_telegram_bot, stop_telegram_bot

settings = get_settings()
logging.basicConfig(level=getattr(logging, settings.LOG_LEVEL, logging.INFO))
logger = logging.getLogger("ziyo")


def _run_alembic_if_present() -> bool:
    ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    if not ini.exists():
        return False
    try:
        from alembic.config import Config
        from alembic import command
        cfg = Config(str(ini))
        cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL)
        command.upgrade(cfg, "head")
        logger.info("Alembic migrations applied")
        return True
    except Exception as e:
        logger.warning("Alembic failed (%s), falling back to create_all", e)
        return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not _run_alembic_if_present():
        await init_db()
    async with async_session_maker() as db:
        await seed_service.seed(db)
    logger.info("ZIYO+ started. AI providers: %s", provider_statuses())
    # Telegram bot polling — FastAPI bilan bitta jarayonda, parallel.
    # Token yo'q/xato bo'lsa ham veb API ishlayveradi (bot None qaytaradi).
    bot_app = await start_telegram_bot()
    try:
        yield
    finally:
        await stop_telegram_bot(bot_app)
        await close_db()


app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Ichki xato yuz berdi. Iltimos, keyinroq urinib ko'ring."})


@app.get("/health")
async def health():
    scheme = settings.DATABASE_URL.split("://")[0]
    providers = provider_statuses()
    real = [p for p in providers if p["ai_mode"] == "real" and p["configured"]]
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "database": scheme,
        "ai_mode": "real" if real else "demo",
        "ai_providers_configured": [p["provider"] for p in real],
        "telegram_bot": bot_status(),
    }


@app.get("/")
async def root():
    return {"app": settings.APP_NAME, "slogan": "Bilim. Imkoniyat. Kelajak.", "docs": "/docs", "health": "/health"}


prefix = settings.API_V1_PREFIX
app.include_router(auth_api.router, prefix=prefix)
app.include_router(services_api.router, prefix=prefix)
app.include_router(referral_api.router, prefix=prefix)
app.include_router(admin_api.router, prefix=prefix)

# Backwards-compatible short paths used by the Telegram bot / simple clients
app.include_router(auth_api.router, prefix="/api")
app.include_router(services_api.router, prefix="/api")
app.include_router(referral_api.router, prefix="/api")
