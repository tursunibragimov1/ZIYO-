"""Seed default services + first admin (from .env) on startup. Idempotent."""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import get_password_hash
from app.models.service import Service, ServiceType
from app.models.settings import AppSetting
from app.models.user import User, UserRole
from app.services import referral as referral_service, settings_service

settings = get_settings()
logger = logging.getLogger("ziyo.seed")

DEFAULT_SERVICES = [
    ("Referat / mustaqil ish", "essay", ServiceType.ESSAY, "Mavzu asosida DOCX/PDF referat", "essay_credits"),
    ("Taqdimot generatori", "presentation", ServiceType.PRESENTATION, "Mavzu asosida PPTX/PDF taqdimot", "presentation_credits"),
    ("Imtihon test simulyatori", "exam", ServiceType.EXAM, "PDF/rasmdan OCR savollar, interaktiv test", "exam_credits"),
    ("AI ustoz", "tutor", ServiceType.TUTOR, "Murakkab mavzularni sodda tushuntirish", "tutor_credits"),
    ("Mening fanlarim (RAG chat)", "subject_chat", ServiceType.SUBJECT_CHAT, "Materiallaringiz asosida javob + sahifa", "subject_chat_credits"),
]


DEFAULT_APP_SETTINGS = {
    "ai_daily_per_user": 5,
    "ocr_daily_per_user": 2,
    "global_ai_daily": 150,
}


async def seed(db: AsyncSession) -> None:
    # AppSetting boshlang'ich qiymatlari — faqat yo'q bo'lsa qo'shiladi (mavjud qiymat buzilmaydi).
    for key, value in DEFAULT_APP_SETTINGS.items():
        existing_setting = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
        if existing_setting is None:
            db.add(AppSetting(key=key, value=value))
    for name, slug, stype, desc, cost_key in DEFAULT_SERVICES:
        existing = (await db.execute(select(Service).where(Service.slug == slug))).scalar_one_or_none()
        if existing is None:
            cost = await settings_service.get_setting(db, cost_key)
            db.add(Service(name=name, slug=slug, service_type=stype, description=desc, credit_cost=cost, tier_required="free", is_active=True))

    if settings.ADMIN_EMAIL and settings.ADMIN_PASSWORD:
        admin = (await db.execute(select(User).where(User.email == settings.ADMIN_EMAIL.lower()))).scalar_one_or_none()
        if admin is None:
            admin = User(
                email=settings.ADMIN_EMAIL.lower(),
                password_hash=get_password_hash(settings.ADMIN_PASSWORD),
                full_name=settings.ADMIN_FULL_NAME,
                role=UserRole.ADMIN,
                tier="premium",
                credits=100000,
                referral_code=referral_service.generate_referral_code(),
                is_verified=True,
            )
            db.add(admin)
            logger.info("Seeded admin user %s", settings.ADMIN_EMAIL)
    await db.commit()
