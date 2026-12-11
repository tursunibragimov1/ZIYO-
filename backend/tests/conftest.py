"""Test fixtures: temp SQLite DB, seeded services, telegram user."""
import os
import sys
import tempfile
from pathlib import Path

# backend/ ni sys.path ga qo'shamiz (app.* importlari uchun)
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Test DB va bot o'chirilgan holda (polling boshlanmasligi uchun)
_tmp = tempfile.mkdtemp(prefix="ziyo_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{_tmp}/test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-tests-only")
os.environ.setdefault("ENABLE_TELEGRAM_BOT", "false")
os.environ.setdefault("UPLOAD_DIR", f"{_tmp}/uploads")

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.core.database import Base  # noqa: E402
import app.models  # noqa: E402,F401 — create_all dan oldin barcha modellar metadata da bo'lsin
from app.services import seed as seed_service  # noqa: E402


@pytest_asyncio.fixture(scope="session")
async def engine():
    from app.core.config import get_settings
    eng = create_async_engine(get_settings().DATABASE_URL)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture(scope="session")
async def session_maker(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture(scope="session")
async def seeded(session_maker):
    async with session_maker() as db:
        await seed_service.seed(db)
    return session_maker


@pytest.fixture(scope="session")
def telegram_id() -> int:
    return 123456789


@pytest_asyncio.fixture(scope="session")
async def telegram_user(seeded, telegram_id):
    from app.services import bot_service
    user = await bot_service.ensure_user(telegram_id, "testuser", "Test User")
    return user
