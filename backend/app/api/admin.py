"""Admin API: users, services, referral settings, promo codes, campaigns,
AI provider status, tasks, logs, audit. Every mutation writes AdminAction."""
from datetime import datetime, UTC, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin
from app.core.database import get_db
from app.models.learning import AdminAction, AIProviderStatus, SystemLog
from app.models.service import Service, Task
from app.models.user import PromoCode, ReferralCampaign, ReferralReward, User
from app.schemas.admin import AdminUserUpdate, CampaignCreate, PromoCreate, ServiceUpdate, SettingsUpdate
from app.schemas.auth import UserOut
from app.services import settings_service
from app.services.ai.registry import provider_statuses

router = APIRouter(prefix="/admin", tags=["Admin"])


async def _audit(db: AsyncSession, admin: User, action: str, target_type: str, target_id: str, details: dict | None = None):
    db.add(AdminAction(admin_id=admin.id, action=action, target_type=target_type, target_id=str(target_id), details=details))


@router.get("/users")
async def list_users(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
                     limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    total = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    rows = (await db.execute(select(User).order_by(User.created_at.desc()).limit(limit).offset(offset))).scalars().all()
    return {"total": int(total), "items": [UserOut.model_validate(u).model_dump(mode="json") for u in rows]}


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(user_id: UUID, payload: AdminUserUpdate, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
    if payload.role is not None:
        user.role = payload.role
    if payload.tier is not None:
        user.tier = payload.tier
    if payload.credits is not None:
        user.credits = payload.credits
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.premium_days is not None:
        now = datetime.now(UTC)
        base = user.premium_until if (user.premium_until and user.premium_until > now) else now
        user.premium_until = base + timedelta(days=payload.premium_days)
        user.tier = "premium"
    await _audit(db, admin, "user.update", "user", user.id, payload.model_dump(exclude_none=True))
    await db.commit()
    await db.refresh(user)
    return user


@router.get("/services")
async def list_services(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Service).order_by(Service.slug))).scalars().all()
    return [{"id": str(s.id), "name": s.name, "slug": s.slug, "credit_cost": s.credit_cost,
             "tier_required": s.tier_required, "is_active": s.is_active} for s in rows]


@router.patch("/services/{service_id}")
async def update_service(service_id: UUID, payload: ServiceUpdate, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    svc = (await db.execute(select(Service).where(Service.id == service_id))).scalar_one_or_none()
    if svc is None:
        raise HTTPException(status_code=404, detail="Xizmat topilmadi")
    if payload.credit_cost is not None:
        svc.credit_cost = payload.credit_cost
    if payload.tier_required is not None:
        svc.tier_required = payload.tier_required
    if payload.is_active is not None:
        svc.is_active = payload.is_active
    if payload.name is not None:
        svc.name = payload.name
    if payload.description is not None:
        svc.description = payload.description
    await _audit(db, admin, "service.update", "service", svc.id, payload.model_dump(exclude_none=True))
    await db.commit()
    return {"id": str(svc.id), "credit_cost": svc.credit_cost, "tier_required": svc.tier_required, "is_active": svc.is_active}


@router.get("/settings")
async def get_settings_admin(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    return await settings_service.get_all_settings(db)


@router.patch("/settings")
async def update_settings(payload: SettingsUpdate, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    for k, v in payload.values.items():
        await settings_service.set_setting(db, k, v)
    await _audit(db, admin, "settings.update", "settings", "app", payload.values)
    await db.commit()
    return await settings_service.get_all_settings(db)


@router.get("/referral/rewards")
async def list_rewards(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
                       limit: int = Query(50, ge=1, le=200)):
    rows = (await db.execute(select(ReferralReward).order_by(ReferralReward.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "referrer_id": str(r.referrer_id), "referred_id": str(r.referred_id),
             "reward_type": r.reward_type, "amount": r.amount, "status": str(r.status),
             "transaction_id": r.transaction_id, "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]


@router.get("/promo-codes")
async def list_promos(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(PromoCode).order_by(PromoCode.created_at.desc()))).scalars().all()
    return [{"id": str(p.id), "code": p.code, "reward_type": p.reward_type, "reward_amount": p.reward_amount,
             "max_uses": p.max_uses, "used_count": p.used_count, "is_active": p.is_active,
             "expires_at": p.expires_at.isoformat() if p.expires_at else None} for p in rows]


@router.post("/promo-codes", status_code=201)
async def create_promo(payload: PromoCreate, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    code = payload.code.strip().upper()
    existing = (await db.execute(select(PromoCode).where(PromoCode.code == code))).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="Bu promo-kod allaqachon mavjud")
    promo = PromoCode(code=code, reward_type=payload.reward_type, reward_amount=payload.reward_amount,
                      max_uses=payload.max_uses, expires_at=payload.expires_at, created_by_id=admin.id)
    db.add(promo)
    await _audit(db, admin, "promo.create", "promo_code", code, payload.model_dump(mode="json"))
    await db.commit()
    await db.refresh(promo)
    return {"id": str(promo.id), "code": promo.code}


@router.post("/campaigns", status_code=201)
async def create_campaign(payload: CampaignCreate, admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    camp = ReferralCampaign(name=payload.name, description=payload.description, reward_config=payload.reward_config,
                            start_date=payload.start_date, end_date=payload.end_date, is_active=payload.is_active,
                            created_by_id=admin.id)
    db.add(camp)
    await _audit(db, admin, "campaign.create", "campaign", payload.name, payload.model_dump(mode="json"))
    await db.commit()
    await db.refresh(camp)
    return {"id": str(camp.id), "name": camp.name}


@router.get("/ai-providers")
async def ai_providers(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db)):
    statuses = provider_statuses()
    # persist snapshot
    for s in statuses:
        row = (await db.execute(select(AIProviderStatus).where(AIProviderStatus.provider_name == s["provider"]))).scalar_one_or_none()
        if row is None:
            db.add(AIProviderStatus(provider_name=s["provider"], is_available=s["configured"], last_checked=datetime.now(UTC)))
        else:
            row.is_available = s["configured"]
            row.last_checked = datetime.now(UTC)
    await db.commit()
    return statuses


@router.get("/tasks")
async def list_tasks(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
                     limit: int = Query(50, ge=1, le=200)):
    rows = (await db.execute(select(Task).order_by(Task.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(t.id), "user_id": str(t.user_id), "status": str(t.status),
             "error_message": t.error_message, "retry_count": t.retry_count,
             "created_at": t.created_at.isoformat() if t.created_at else None} for t in rows]


@router.get("/logs")
async def list_logs(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
                    limit: int = Query(50, ge=1, le=200)):
    rows = (await db.execute(select(SystemLog).order_by(SystemLog.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "level": r.level, "message": r.message, "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]


@router.get("/audit")
async def list_audit(admin: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
                     limit: int = Query(50, ge=1, le=200)):
    rows = (await db.execute(select(AdminAction).order_by(AdminAction.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(r.id), "admin_id": str(r.admin_id), "action": r.action, "target_type": r.target_type,
             "target_id": r.target_id, "details": r.details, "created_at": r.created_at.isoformat() if r.created_at else None} for r in rows]
