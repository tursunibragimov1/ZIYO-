"""Core model testlari: telegram_id unique, UsageDaily unique, Subject egasi.

Har bir test alohida sessiyada ishlaydi; unique buzilishi IntegrityError beradi.
"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.learning import AuditLog, Material, MaterialPage, Subject, UsageDaily
from app.models.settings import AppSetting
from app.models.user import User
from app.services import referral as referral_service


def _user(telegram_id: str, suffix: str) -> User:
    return User(
        email=f"core_{suffix}@test.local",
        password_hash="x",
        full_name="Core Test",
        referral_code=referral_service.generate_referral_code(),
        telegram_id=telegram_id,
    )


@pytest.mark.asyncio
async def test_telegram_id_unique(session_maker):
    tg = f"core_tg_{uuid4().hex[:8]}"
    async with session_maker() as db:
        db.add(_user(tg, "a"))
        await db.commit()
    async with session_maker() as db:
        db.add(_user(tg, "b"))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


@pytest.mark.asyncio
async def test_usage_daily_unique(session_maker, telegram_user):
    today = date.today()
    async with session_maker() as db:
        db.add(UsageDaily(user_id=telegram_user.id, usage_date=today, service="tutor", count=1))
        await db.commit()
    async with session_maker() as db:
        db.add(UsageDaily(user_id=telegram_user.id, usage_date=today, service="tutor", count=1))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


@pytest.mark.asyncio
async def test_subject_belongs_to_owner(session_maker, telegram_user):
    name = f"Fan-{uuid4().hex[:8]}"
    async with session_maker() as db:
        subj = Subject(user_id=telegram_user.id, name=name)
        db.add(subj)
        await db.commit()
        await db.refresh(subj)
        assert subj.user_id == telegram_user.id
        # Boshqa foydalanuvchi shu nom bilan fan yaratishi mumkin (unique faqat egasi ichida)
        other = _user(f"core_tg_{uuid4().hex[:8]}", "other")
        db.add(other)
        await db.flush()
        db.add(Subject(user_id=other.id, name=name))
        await db.commit()
    # Xuddi shu egada bir xil nom takrorlanmasligi kerak
    async with session_maker() as db:
        db.add(Subject(user_id=telegram_user.id, name=name))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


@pytest.mark.asyncio
async def test_material_page_and_audit_log(session_maker, telegram_user):
    async with session_maker() as db:
        subj = Subject(user_id=telegram_user.id, name=f"MatFan-{uuid4().hex[:8]}")
        db.add(subj)
        await db.flush()
        mat = Material(
            subject_id=subj.id, user_id=telegram_user.id,
            title="dars.pdf", filename="dars.pdf", storage_path="/tmp/dars.pdf",
            file_path="/tmp/dars.pdf", file_type="pdf",
        )
        db.add(mat)
        await db.flush()
        db.add(MaterialPage(material_id=mat.id, page_number=1, text="Birinchi sahifa"))
        db.add(AuditLog(actor_id=telegram_user.id, action="test.action", details={"x": 1}))
        await db.commit()
        assert mat.user_id == telegram_user.id
        assert mat.filename == "dars.pdf"
        assert mat.storage_path == "/tmp/dars.pdf"


@pytest.mark.asyncio
async def test_app_setting_defaults_seeded(seeded):
    from sqlalchemy import select

    async with seeded() as db:
        rows = {
            r.key: r.value
            for r in (await db.execute(select(AppSetting))).scalars().all()
        }
    assert rows.get("ai_daily_per_user") == 5
    assert rows.get("ocr_daily_per_user") == 2
    assert rows.get("global_ai_daily") == 150
