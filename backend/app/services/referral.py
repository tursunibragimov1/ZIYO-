"""Referral rewards: granted ONLY after the referred user's first successful
real service use. Idempotent via unique transaction_id + unique
(referrer_id, referred_id) constraint. Anti-abuse: no self-referral, one
reward per referred user, per-user referral cap from settings.
"""
import secrets
import string
from datetime import datetime, UTC, timedelta
from uuid import uuid4

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.user import ReferralReward, ReferralRewardStatus, User
from app.services import settings_service

settings = get_settings()


def generate_referral_code(length: int | None = None) -> str:
    alphabet = string.ascii_uppercase + string.digits
    n = length or settings.REFERRAL_CODE_LENGTH
    return "".join(secrets.choice(alphabet) for _ in range(n))


async def resolve_referrer(db: AsyncSession, code: str | None, new_user_id) -> User | None:
    """Return referrer for a code, or None if invalid/self-referral/cap reached."""
    if not code:
        return None
    referrer = (await db.execute(
        select(User).where(User.referral_code == code.strip().upper())
    )).scalar_one_or_none()
    if referrer is None or str(referrer.id) == str(new_user_id):
        return None
    cap = await settings_service.get_setting(db, "max_referrals_per_user")
    if cap > 0:
        count = (await db.execute(
            select(func.count()).select_from(User).where(User.referred_by_id == referrer.id)
        )).scalar_one()
        if count >= cap:
            return None
    return referrer


async def grant_first_use_rewards(db: AsyncSession, user: User, service_usage_id=None) -> list[ReferralReward]:
    """Called after a user's FIRST successful service task.

    Grants credits to both sides (+ temporary premium to referrer per settings).
    Idempotent: if a reward row already exists for this pair, nothing happens.
    """
    if user.referred_by_id is None:
        return []
    existing = (await db.execute(
        select(ReferralReward).where(
            ReferralReward.referred_id == user.id,
            ReferralReward.referrer_id == user.referred_by_id,
        )
    )).scalar_one_or_none()
    if existing is not None:
        return []

    referrer = (await db.execute(select(User).where(User.id == user.referred_by_id))).scalar_one_or_none()
    if referrer is None:
        return []

    credits = await settings_service.get_setting(db, "referral_reward_credits")
    premium_days = await settings_service.get_setting(db, "referral_reward_premium_days")
    now = datetime.now(UTC)
    rewards: list[ReferralReward] = []

    # Referrer: credits (+ premium days if configured)
    if credits > 0:
        referrer.credits += credits
        rewards.append(ReferralReward(
            referrer_id=referrer.id, referred_id=user.id,
            reward_type="credits", amount=credits,
            status=ReferralRewardStatus.COMPLETED,
            transaction_id=f"ref-{uuid4()}",
            service_usage_id=service_usage_id,
            completed_at=now,
        ))
    if premium_days > 0:
        base = referrer.premium_until if (referrer.premium_until and referrer.premium_until > now) else now
        referrer.premium_until = base + timedelta(days=premium_days)
        referrer.tier = "premium"
        rewards.append(ReferralReward(
            referrer_id=referrer.id, referred_id=user.id,
            reward_type="premium_days", amount=premium_days,
            status=ReferralRewardStatus.COMPLETED,
            transaction_id=f"ref-prem-{uuid4()}",
            service_usage_id=service_usage_id,
            completed_at=now,
        ))

    # Referred user: welcome credits
    if credits > 0:
        user.credits += credits
        rewards.append(ReferralReward(
            referrer_id=referrer.id, referred_id=user.id,
            reward_type="welcome_credits", amount=credits,
            status=ReferralRewardStatus.COMPLETED,
            transaction_id=f"ref-welcome-{uuid4()}",
            service_usage_id=service_usage_id,
            completed_at=now,
        ))

    for r in rewards:
        db.add(r)
    return rewards
