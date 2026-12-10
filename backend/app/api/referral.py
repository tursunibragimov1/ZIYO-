"""Referral + promo + credits endpoints."""
from datetime import datetime, UTC, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.models.user import PromoCode, PromoCodeUsage, ReferralReward, ReferralRewardStatus, User
from app.schemas.referral import CreditsOut, PromoApplyRequest, PromoApplyResponse, ReferralRewardOut, ReferralStats
from app.services.credits import is_premium_active

settings = get_settings()
router = APIRouter(prefix="/referral", tags=["Referral"])


@router.get("/code")
async def my_code(user: User = Depends(get_current_user)):
    return {"referral_code": user.referral_code, "referral_link": f"https://t.me/{settings.TELEGRAM_BOT_USERNAME or 'ziyo_plus_bot'}?start={user.referral_code}"}


@router.get("/stats", response_model=ReferralStats)
async def stats(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    total = (await db.execute(select(func.count()).select_from(User).where(User.referred_by_id == user.id))).scalar_one()
    completed = (await db.execute(select(func.count()).select_from(ReferralReward).where(
        ReferralReward.referrer_id == user.id, ReferralReward.status == ReferralRewardStatus.COMPLETED))).scalar_one()
    pending = (await db.execute(select(func.count()).select_from(ReferralReward).where(
        ReferralReward.referrer_id == user.id, ReferralReward.status == ReferralRewardStatus.PENDING))).scalar_one()
    earned = (await db.execute(select(func.coalesce(func.sum(ReferralReward.amount), 0)).where(
        ReferralReward.referrer_id == user.id, ReferralReward.status == ReferralRewardStatus.COMPLETED,
        ReferralReward.reward_type == "credits"))).scalar_one()
    # rank by completed referrals
    rank_row = (await db.execute(select(func.count()).select_from(ReferralReward).where(
        ReferralReward.status == ReferralRewardStatus.COMPLETED,
        ReferralReward.referrer_id == user.id))).scalar_one()
    return ReferralStats(
        referral_code=user.referral_code,
        referral_link=f"https://t.me/{settings.TELEGRAM_BOT_USERNAME or 'ziyo_plus_bot'}?start={user.referral_code}",
        total_referrals=int(total), completed_rewards=int(completed), pending_rewards=int(pending),
        total_credits_earned=int(earned), rank=int(rank_row) if rank_row else None,
    )


@router.get("/history", response_model=list[ReferralRewardOut])
async def history(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(ReferralReward).where(ReferralReward.referrer_id == user.id).order_by(ReferralReward.created_at.desc()).limit(100)
    )).scalars().all()
    return [ReferralRewardOut.model_validate(r) for r in rows]


@router.post("/apply-promo", response_model=PromoApplyResponse)
async def apply_promo(payload: PromoApplyRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    code = payload.code.strip().upper()
    promo = (await db.execute(select(PromoCode).where(PromoCode.code == code))).scalar_one_or_none()
    if promo is None or not promo.is_active:
        raise HTTPException(status_code=404, detail="Promo-kod topilmadi yoki faol emas")
    now = datetime.now(UTC)
    if promo.expires_at is not None:
        exp = promo.expires_at if promo.expires_at.tzinfo else promo.expires_at.replace(tzinfo=UTC)
        if exp < now:
            raise HTTPException(status_code=400, detail="Promo-kod muddati tugagan")
    if promo.used_count >= promo.max_uses:
        raise HTTPException(status_code=400, detail="Promo-kod limiti tugagan")
    already = (await db.execute(select(PromoCodeUsage).where(
        PromoCodeUsage.promo_code_id == promo.id, PromoCodeUsage.user_id == user.id))).scalar_one_or_none()
    if already is not None:
        raise HTTPException(status_code=400, detail="Siz bu promo-kodni allaqachon ishlatgansiz")

    promo.used_count += 1
    db.add(PromoCodeUsage(promo_code_id=promo.id, user_id=user.id))
    if promo.reward_type == "credits":
        user.credits += promo.reward_amount
        msg = f"{promo.reward_amount} kredit qo'shildi"
    elif promo.reward_type == "premium_days":
        base = user.premium_until if (user.premium_until and user.premium_until > now) else now
        user.premium_until = base + timedelta(days=promo.reward_amount)
        user.tier = "premium"
        msg = f"{promo.reward_amount} kun Premium berildi"
    else:
        raise HTTPException(status_code=400, detail="Noma'lum mukofot turi")
    await db.commit()
    await db.refresh(user)
    return PromoApplyResponse(message=msg, reward_type=promo.reward_type, amount=promo.reward_amount,
                              new_credits=user.credits, premium_until=user.premium_until)


@router.get("/credits", response_model=CreditsOut)
async def my_credits(user: User = Depends(get_current_user)):
    return CreditsOut(credits=user.credits, tier=str(user.tier), premium_until=user.premium_until,
                      is_premium_active=is_premium_active(user))
