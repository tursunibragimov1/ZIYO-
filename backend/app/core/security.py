from datetime import datetime, timedelta, UTC
from typing import Optional, Dict, Any
from uuid import uuid4

from jose import jwt, JWTError
from passlib.context import CryptContext
from pydantic import BaseModel

from app.core.config import get_settings

settings = get_settings()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=settings.BCRYPT_ROUNDS)


class TokenData(BaseModel):
    sub: str
    email: str
    role: str
    tier: str
    exp: int
    iat: int
    jti: str
    type: str  # "access" or "refresh"


def _prep_password(password: str) -> bytes:
    # bcrypt truncates at 72 bytes; pre-hash long passwords with SHA-256 (base64)
    # so registration/login never crash on long passwords. Applied identically
    # in hash and verify.
    import base64, hashlib
    if len(password.encode("utf-8")) > 72:
        password = base64.b64encode(hashlib.sha256(password.encode()).digest()).decode()
    return password.encode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        import bcrypt as _bcrypt
        return _bcrypt.checkpw(_prep_password(plain_password), hashed_password.encode("utf-8"))
    except Exception:
        try:
            return pwd_context.verify(plain_password, hashed_password)
        except Exception:
            return False


def get_password_hash(password: str) -> str:
    try:
        import bcrypt as _bcrypt
        return _bcrypt.hashpw(_prep_password(password), _bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)).decode("utf-8")
    except Exception:
        return pwd_context.hash(password)


def create_token(
    subject: str,
    email: str,
    role: str,
    tier: str,
    expires_delta: timedelta,
    token_type: str,
) -> str:
    now = datetime.now(UTC)
    expire = now + expires_delta
    jti = str(uuid4())
    to_encode = {
        "sub": subject,
        "email": email,
        "role": role,
        "tier": tier,
        "exp": int(expire.timestamp()),
        "iat": int(now.timestamp()),
        "jti": jti,
        "type": token_type,
    }
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_access_token(
    subject: str,
    email: str,
    role: str,
    tier: str,
) -> str:
    return create_token(
        subject=subject,
        email=email,
        role=role,
        tier=tier,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        token_type="access",
    )


def create_refresh_token(
    subject: str,
    email: str,
    role: str,
    tier: str,
) -> str:
    return create_token(
        subject=subject,
        email=email,
        role=role,
        tier=tier,
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        token_type="refresh",
    )


def decode_token(token: str) -> Optional[TokenData]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return TokenData(**payload)
    except JWTError:
        return None


def verify_token(token: str, token_type: str = "access") -> Optional[TokenData]:
    token_data = decode_token(token)
    if not token_data:
        return None
    if token_data.type != token_type:
        return None
    return token_data