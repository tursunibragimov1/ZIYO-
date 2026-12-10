"""Admin schemas."""
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class AdminUserUpdate(BaseModel):
    role: Optional[str] = Field(default=None, pattern="^(user|admin)$")
    tier: Optional[str] = Field(default=None, pattern="^(free|premium)$")
    credits: Optional[int] = Field(default=None, ge=0)
    is_active: Optional[bool] = None
    premium_days: Optional[int] = Field(default=None, ge=0, le=3650)


class ServiceUpdate(BaseModel):
    credit_cost: Optional[int] = Field(default=None, ge=0)
    tier_required: Optional[str] = Field(default=None, pattern="^(free|premium)$")
    is_active: Optional[bool] = None
    name: Optional[str] = None
    description: Optional[str] = None


class PromoCreate(BaseModel):
    code: str = Field(min_length=3, max_length=50)
    reward_type: str = Field(pattern="^(credits|premium_days)$")
    reward_amount: int = Field(ge=1)
    max_uses: int = Field(default=1, ge=1)
    expires_at: Optional[datetime] = None


class CampaignCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    description: Optional[str] = None
    reward_config: dict = {}
    start_date: datetime
    end_date: Optional[datetime] = None
    is_active: bool = True


class SettingsUpdate(BaseModel):
    values: dict  # key -> value, e.g. {"referral_reward_credits": 150}
