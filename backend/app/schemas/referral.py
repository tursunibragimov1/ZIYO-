"""Referral / promo / credits schemas."""
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class ReferralStats(BaseModel):
    referral_code: str
    referral_link: str
    total_referrals: int = 0
    completed_rewards: int = 0
    pending_rewards: int = 0
    total_credits_earned: int = 0
    rank: Optional[int] = None


class ReferralRewardOut(BaseModel):
    id: UUID
    referrer_id: UUID
    referred_id: UUID
    reward_type: str
    amount: int
    status: str
    transaction_id: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class PromoApplyRequest(BaseModel):
    code: str = Field(min_length=3, max_length=50)


class PromoApplyResponse(BaseModel):
    message: str
    reward_type: str
    amount: int
    new_credits: int
    premium_until: Optional[datetime] = None


class CreditsOut(BaseModel):
    credits: int
    tier: str
    premium_until: Optional[datetime] = None
    is_premium_active: bool
