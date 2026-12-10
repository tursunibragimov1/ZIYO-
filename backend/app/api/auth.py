"""Auth endpoints: register, login, refresh, me, telegram link."""
from datetime import datetime, UTC

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, create_refresh_token, get_password_hash, verify_password, verify_token
from app.models.user import User
from app.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TelegramAuthRequest, TokenResponse, UserOut, UserUpdate
from app.services import referral as referral_service, settings_service

settings = get_settings()
router = APIRouter(prefix="/auth", tags=["Auth"])


def _tokens(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(str(user.id), user.email, str(user.role), str(user.tier)),
        refresh_token=create_refresh_token(str(user.id), user.email, str(user.role), str(user.tier)),
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    existing = (await db.execute(select(User).where(User.email == payload.email))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="Bu email allaqachon ro'yxatdan o'tgan")
    if payload.phone:
        by_phone = (await db.execute(select(User).where(User.phone == payload.phone))).scalar_one_or_none()
        if by_phone is not None:
            raise HTTPException(status_code=409, detail="Bu telefon allaqachon ro'yxatdan o'tgan")

    free_credits = await settings_service.get_setting(db, "free_total_credits")
    user = User(
        email=payload.email,
        phone=payload.phone,
        password_hash=get_password_hash(payload.password),
        full_name=payload.full_name,
        referral_code=referral_service.generate_referral_code(),
        credits=free_credits,
        mode=payload.mode or "simple",
    )
    db.add(user)
    await db.flush()

    if payload.referral_code:
        referrer = await referral_service.resolve_referrer(db, payload.referral_code, user.id)
        if referrer is not None:
            user.referred_by_id = referrer.id

    await db.commit()
    await db.refresh(user)
    return _tokens(user)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.email == payload.email.lower()))).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email yoki parol noto'g'ri")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Akkaunt bloklangan")
    user.last_login_at = datetime.now(UTC)
    await db.commit()
    return _tokens(user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    data = verify_token(payload.refresh_token, "refresh")
    if data is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token yaroqsiz")
    user = (await db.execute(select(User).where(User.id == data.sub))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Foydalanuvchi topilmadi")
    return _tokens(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserOut)
async def update_me(payload: UserUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.phone is not None:
        user.phone = payload.phone
    if payload.mode is not None:
        user.mode = payload.mode
    await db.commit()
    await db.refresh(user)
    return user


@router.post("/telegram", response_model=TokenResponse)
async def telegram_auth(payload: TelegramAuthRequest, db: AsyncSession = Depends(get_db)):
    """Link/create account by Telegram id. NOTE: production must verify
    Telegram WebApp initData HMAC (TELEGRAM_BOT_TOKEN) before trusting
    telegram_id — see telegram-bot README. This endpoint is for the bot
    backend-to-backend call; the bot validates the user server-side."""
    user = (await db.execute(select(User).where(User.telegram_id == payload.telegram_id))).scalar_one_or_none()
    if user is None:
        free_credits = await settings_service.get_setting(db, "free_total_credits")
        user = User(
            email=f"tg_{payload.telegram_id}@telegram.local",
            password_hash=get_password_hash(f"tg-{payload.telegram_id}-{settings.SECRET_KEY[:8]}"),
            full_name=payload.full_name or payload.username or "Telegram foydalanuvchisi",
            referral_code=referral_service.generate_referral_code(),
            credits=free_credits,
            telegram_id=payload.telegram_id,
        )
        db.add(user)
        await db.flush()
        if payload.referral_code:
            referrer = await referral_service.resolve_referrer(db, payload.referral_code, user.id)
            if referrer is not None:
                user.referred_by_id = referrer.id
    await db.commit()
    await db.refresh(user)
    return _tokens(user)
