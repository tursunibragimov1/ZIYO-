"""Admin-configurable settings stored in DB (fallback to .env defaults).

Keys: referral_reward_credits, referral_reward_premium_days, free_total_credits,
premium_monthly_credits, essay_credits, presentation_credits, exam_credits,
tutor_credits, subject_chat_credits, max_referrals_per_user.
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.settings import AppSetting

settings = get_settings()

DEFAULTS: dict[str, int] = {
    "referral_reward_credits": settings.REFERRAL_REWARD_CREDITS,
    "referral_reward_premium_days": settings.REFERRAL_REWARD_PREMIUM_DAYS,
    "free_total_credits": settings.FREE_TOTAL_CREDITS,
    "premium_monthly_credits": settings.PREMIUM_MONTHLY_CREDITS,
    "essay_credits": settings.ESSAY_CREDITS,
    "presentation_credits": settings.PRESENTATION_CREDITS,
    "exam_credits": settings.EXAM_CREDITS,
    "tutor_credits": settings.TUTOR_CREDITS_PER_MSG,
    "subject_chat_credits": settings.SUBJECT_CHAT_CREDITS_PER_MSG,
    "max_referrals_per_user": settings.MAX_REFERRALS_PER_USER,
    "free_max_subjects": settings.FREE_MAX_SUBJECTS,
    "bot_free_credits": settings.BOT_FREE_CREDITS,
}


async def get_setting(db: AsyncSession, key: str) -> int:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
    if row is not None and isinstance(row.value, (int, float)):
        return int(row.value)
    return int(DEFAULTS.get(key, 0))


async def get_all_settings(db: AsyncSession) -> dict[str, int]:
    rows = (await db.execute(select(AppSetting))).scalars().all()
    out = dict(DEFAULTS)
    for r in rows:
        if isinstance(r.value, (int, float)):
            out[r.key] = int(r.value)
    return out


async def set_setting(db: AsyncSession, key: str, value) -> None:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == key))).scalar_one_or_none()
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
