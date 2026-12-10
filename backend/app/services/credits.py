"""Credit / tier helpers. Premium is active if tier=premium and premium_until
is in the future (or null for lifetime premium granted by admin)."""
from datetime import datetime, UTC

from app.models.user import User, UserTier


def is_premium_active(user: User) -> bool:
    if user.tier != UserTier.PREMIUM:
        return False
    if user.premium_until is None:
        return True  # lifetime premium
    pu = user.premium_until
    if pu.tzinfo is None:
        pu = pu.replace(tzinfo=UTC)
    return pu > datetime.now(UTC)


def effective_tier(user: User) -> str:
    return "premium" if is_premium_active(user) else "free"
