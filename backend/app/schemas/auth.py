"""Auth & user schemas (Uzbek UI strings live in frontend; API errors are Uzbek)."""
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=20)
    referral_code: Optional[str] = Field(default=None, max_length=20)
    mode: str = Field(default="simple", pattern="^(simple|pro)$")

    @field_validator("email", mode="before")
    @classmethod
    def _lower_email(cls, v):
        return v.strip().lower() if isinstance(v, str) else v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class UserOut(BaseModel):
    id: UUID
    email: str
    phone: Optional[str] = None
    full_name: str
    role: str
    tier: str
    credits: int
    referral_code: str
    referred_by_id: Optional[UUID] = None
    is_active: bool
    is_verified: bool
    premium_until: Optional[datetime] = None
    mode: str = "simple"
    telegram_id: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=20)
    mode: Optional[str] = Field(default=None, pattern="^(simple|pro)$")


class TelegramAuthRequest(BaseModel):
    """Telegram WebApp initData or bot-issued one-time code exchange."""
    telegram_id: str
    username: Optional[str] = None
    full_name: Optional[str] = None
    referral_code: Optional[str] = None
