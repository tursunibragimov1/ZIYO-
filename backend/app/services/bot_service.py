"""Bot service layer — Telegram bot uchun barcha biznes-logika.

Bot (telegram-bot/bot/main.py) shu modulni to'g'ridan-to'g'ri chaqiradi
(HTTP API orqali emas): bitta jarayonda ishlaydi, fayllarni Telegramga
to'g'ridan-to'g'ri yuborish mumkin. FastAPI API (app/api/services.py)
alohida qoladi — ikkalasi ham bitta DB va bitta servis qatlamini bo'lishadi.

Har bir funksiya o'zining AsyncSession sini ochadi (bot handlerlari
session boshqarmaydi). Xatolar BotError sifatida ko'tariladi — bot
foydalanuvchiga tushunarli o'zbekcha xabar ko'rsatadi.
"""
import asyncio
import logging
from datetime import datetime, UTC, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_maker
from app.core.security import get_password_hash
from app.models.content import Document, DocumentStatus, DocumentType, Presentation
from app.models.learning import (
    AdminAction, ChatMessage, ChatSession, Exam, ExamAttempt, ExamStatus,
    Material, Question, Subject,
)
from app.models.service import Service, Task, TaskStatus, UserServiceUsage
from app.models.user import (
    PromoCode, PromoCodeUsage, ReferralReward, ReferralRewardStatus,
    User, UserRole, UserTier,
)
from app.services import documents as doc_service
from app.services import files as file_service
from app.services import ocr as ocr_service
from app.services import rag as rag_service
from app.services import referral as referral_service
from app.services import settings_service
from app.services import tasks as task_service
from app.services.ai.base import AIResult, QuotaExceeded
from app.services.ai.generation import generate_text
from app.services.ai.registry import provider_statuses
from app.services.credits import is_premium_active
from app.services.exam_parser import heuristic_parse

settings = get_settings()
logger = logging.getLogger("ziyo.bot_service")


class BotError(Exception):
    """Foydalanuvchiga ko'rsatiladigan xato (o'zbekcha matn bilan)."""


# ---------------------------------------------------------------- helpers

async def _get_service(db: AsyncSession, slug: str) -> Service:
    svc = (await db.execute(select(Service).where(Service.slug == slug))).scalar_one_or_none()
    if svc is None:
        raise BotError("Xizmat topilmadi. Administratorga murojaat qiling.")
    return svc


async def _charge(db: AsyncSession, user: User, svc: Service, task: Task | None, input_data: dict) -> UserServiceUsage:
    cost = svc.credit_cost
    if svc.tier_required == "premium" and not is_premium_active(user):
        raise BotError("Bu xizmat faqat Premium tarifda mavjud.")
    if user.credits < cost:
        raise BotError(f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}. Referal orqali kredit olishingiz mumkin.")
    user.credits -= cost
    usage = UserServiceUsage(
        user_id=user.id, service_id=svc.id, credits_used=cost,
        status=TaskStatus.QUEUED, input_data=input_data,
        task_id=task.id if task else None,
    )
    db.add(usage)
    await db.flush()
    return usage


def _is_admin(user: User) -> bool:
    """Admin: DB role=admin YOKI ADMIN_TELEGRAM_ID env mosligi."""
    if user.role == UserRole.ADMIN:
        return True
    admin_tg = (settings.ADMIN_TELEGRAM_ID or "").strip()
    return bool(admin_tg) and str(user.telegram_id or "") == admin_tg


# ---------------------------------------------------------------- user

async def ensure_user(telegram_id: int, username: str | None, full_name: str | None,
                      referral_code: str | None = None) -> User:
    """Telegram foydalanuvchisini topish yoki yaratish (referal bilan)."""
    tg = str(telegram_id)
    async with async_session_maker() as db:
        user = (await db.execute(select(User).where(User.telegram_id == tg))).scalar_one_or_none()
        if user is not None:
            if not user.is_active:
                raise BotError("Akkauntingiz bloklangan. Administratorga murojaat qiling.")
            # Ism yangilangan bo'lsa saqlaymiz
            if full_name and user.full_name != full_name:
                user.full_name = full_name
                await db.commit()
            return user

        free_credits = await settings_service.get_setting(db, "bot_free_credits")
        user = User(
            email=f"tg_{tg}@telegram.local",
            password_hash=get_password_hash(f"tg-{tg}-{settings.SECRET_KEY[:16]}"),
            full_name=full_name or username or "Telegram foydalanuvchisi",
            referral_code=referral_service.generate_referral_code(),
            credits=free_credits,
            telegram_id=tg,
        )
        db.add(user)
        await db.flush()
        if referral_code:
            referrer = await referral_service.resolve_referrer(db, referral_code, user.id)
            if referrer is not None:
                user.referred_by_id = referrer.id
        # ADMIN_TELEGRAM_ID egasi avtomatik admin bo'ladi
        if _is_admin(user):
            user.role = UserRole.ADMIN
        await db.commit()
        await db.refresh(user)
        return user


async def get_user_by_telegram(telegram_id: int) -> User | None:
    async with async_session_maker() as db:
        return (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()


async def set_mode(telegram_id: int, mode: str) -> str:
    if mode not in ("simple", "pro"):
        raise BotError("Rejim 'simple' yoki 'pro' bo'lishi kerak.")
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        user.mode = mode
        await db.commit()
        return mode


async def delete_user_data(telegram_id: int) -> None:
    """Foydalanuvchining barcha ma'lumotlari va fayllarini o'chirish."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            return
        uid = user.id
        # Fayllarni diskdan o'chirish
        base = Path(settings.UPLOAD_DIR) / str(uid)
        if base.exists():
            import shutil
            shutil.rmtree(base, ignore_errors=True)
        await db.delete(user)
        await db.commit()


# ---------------------------------------------------------------- profile / referral

async def get_profile(telegram_id: int) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        return {
            "id": str(user.id),
            "full_name": user.full_name,
            "email": user.email,
            "credits": user.credits,
            "tier": "premium" if is_premium_active(user) else "free",
            "premium_until": user.premium_until.isoformat() if user.premium_until else None,
            "mode": user.mode,
            "referral_code": user.referral_code,
            "is_admin": _is_admin(user),
            "created_at": user.created_at.isoformat() if user.created_at else None,
        }


async def get_referral_stats(telegram_id: int) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        total = (await db.execute(
            select(func.count()).select_from(User).where(User.referred_by_id == user.id)
        )).scalar_one()
        completed = (await db.execute(
            select(func.count()).select_from(ReferralReward).where(
                ReferralReward.referrer_id == user.id,
                ReferralReward.status == ReferralRewardStatus.COMPLETED)
        )).scalar_one()
        earned = (await db.execute(
            select(func.coalesce(func.sum(ReferralReward.amount), 0)).where(
                ReferralReward.referrer_id == user.id,
                ReferralReward.status == ReferralRewardStatus.COMPLETED,
                ReferralReward.reward_type == "credits")
        )).scalar_one()
        bot_name = settings.TELEGRAM_BOT_USERNAME or "ziyo_plus_bot"
        return {
            "referral_code": user.referral_code,
            "referral_link": f"https://t.me/{bot_name}?start={user.referral_code}",
            "total_referrals": int(total),
            "completed_rewards": int(completed),
            "total_credits_earned": int(earned),
        }


async def get_referral_history(telegram_id: int, limit: int = 20) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        rows = (await db.execute(
            select(ReferralReward).where(ReferralReward.referrer_id == user.id)
            .order_by(ReferralReward.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {
                "reward_type": r.reward_type, "amount": r.amount,
                "status": str(r.status),
                "transaction_id": r.transaction_id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]


async def apply_promo(telegram_id: int, code: str) -> str:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        code = code.strip().upper()
        promo = (await db.execute(
            select(PromoCode).where(PromoCode.code == code)
        )).scalar_one_or_none()
        if promo is None or not promo.is_active:
            raise BotError("Promo-kod topilmadi yoki faol emas.")
        now = datetime.now(UTC)
        if promo.expires_at is not None:
            exp = promo.expires_at if promo.expires_at.tzinfo else promo.expires_at.replace(tzinfo=UTC)
            if exp < now:
                raise BotError("Promo-kod muddati tugagan.")
        if promo.used_count >= promo.max_uses:
            raise BotError("Promo-kod limiti tugagan.")
        already = (await db.execute(
            select(PromoCodeUsage).where(
                PromoCodeUsage.promo_code_id == promo.id,
                PromoCodeUsage.user_id == user.id)
        )).scalar_one_or_none()
        if already is not None:
            raise BotError("Siz bu promo-kodni allaqachon ishlatgansiz.")
        promo.used_count += 1
        db.add(PromoCodeUsage(promo_code_id=promo.id, user_id=user.id))
        if promo.reward_type == "credits":
            user.credits += promo.reward_amount
            msg = f"🎉 {promo.reward_amount} kredit qo'shildi! Balans: {user.credits}"
        elif promo.reward_type == "premium_days":
            base = user.premium_until if (user.premium_until and user.premium_until > now) else now
            user.premium_until = base + timedelta(days=promo.reward_amount)
            user.tier = UserTier.PREMIUM
            msg = f"🎉 {promo.reward_amount} kun Premium berildi!"
        else:
            raise BotError("Noma'lum mukofot turi.")
        await db.commit()
        return msg


# ---------------------------------------------------------------- essay / presentation

async def create_essay(telegram_id: int, topic: str, subject: str | None = None,
                       work_type: str = "referat", volume_pages: int = 10,
                       fmt: str = "docx", mode: str = "simple") -> UUID:
    """Referat yaratish vazifasini boshlash. Task ID qaytaradi."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        svc = await _get_service(db, "essay")
        input_data = {
            "topic": topic, "subject": subject, "work_type": work_type,
            "volume_pages": volume_pages, "format": fmt, "mode": mode,
        }
        task = await task_service.create_task(db, user.id, svc.id, input_data)
        await _charge(db, user, svc, task, input_data)
        doc = Document(
            user_id=user.id, title=topic, document_type=DocumentType.ESSAY,
            status=DocumentStatus.GENERATING, topic=topic, subject=subject,
            work_type=work_type, volume_pages=volume_pages,
            generation_config={"ai_mode": None},
        )
        db.add(doc)
        await db.flush()
        task_id, doc_id, user_id = task.id, doc.id, user.id
        await db.commit()

    async def runner(run_db: AsyncSession, run_task: Task):
        d = (await run_db.execute(select(Document).where(Document.id == doc_id))).scalar_one()
        level = "Chuqur, professional darajada" if mode == "pro" else "Sodda va tushunarli darajada"
        prompt = (
            f"Mavzu: {topic}\nFan: {subject or '—'}\nIsh turi: {work_type}\n"
            f"Hajm: taxminan {volume_pages} bet. Daraja: {level}.\n"
            "Quyidagi tuzilmada yoz: Reja, Kirish, Asosiy qism (bo'limlar bilan), "
            "Xulosa, Foydalanilgan adabiyotlar. Akademik uslubda, o'zbek tilida. "
            "Soxta manbalar o'ylab topma — faqat umumiy tan olingan adabiyotlarni ko'rsat."
        )
        ai = await generate_text(prompt, system="Siz o'zbek tilidagi akademik matnlar yozuvchisiz.")
        dest_dir = file_service.user_upload_dir(user_id) / "documents"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{doc_id}.{fmt}"
        meta = {"subject": subject, "work_type": work_type, "volume_pages": volume_pages}
        if fmt == "docx":
            info = doc_service.build_docx(topic, ai, dest, meta)
        else:
            info = doc_service.build_pdf(topic, ai, dest, meta)
        d.file_path = str(dest)
        d.file_format = fmt
        d.page_count = info.get("page_count") or volume_pages
        d.word_count = info.get("word_count")
        d.status = DocumentStatus.COMPLETED
        d.completed_at = datetime.now(UTC)
        d.generation_config = {
            "ai_mode": ai.ai_mode, "provider": ai.provider, "model": ai.model,
            "fallback": info.get("fallback", False),
        }
        return {"document_id": str(doc_id), "ai_mode": ai.ai_mode, "provider": ai.provider, **info}

    asyncio.create_task(task_service.run_task(task_id, runner))
    return task_id


async def create_presentation(telegram_id: int, topic: str, subject: str | None = None,
                              slides_count: int = 10, fmt: str = "pptx",
                              template: str = "default", mode: str = "simple") -> UUID:
    """Taqdimot yaratish vazifasini boshlash. Task ID qaytaradi."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        svc = await _get_service(db, "presentation")
        input_data = {
            "topic": topic, "subject": subject, "slides_count": slides_count,
            "format": fmt, "template": template, "mode": mode,
        }
        task = await task_service.create_task(db, user.id, svc.id, input_data)
        await _charge(db, user, svc, task, input_data)
        doc = Document(
            user_id=user.id, title=topic, document_type=DocumentType.PRESENTATION,
            status=DocumentStatus.GENERATING, topic=topic, subject=subject,
            generation_config={"ai_mode": None},
        )
        db.add(doc)
        await db.flush()
        task_id, doc_id, user_id = task.id, doc.id, user.id
        await db.commit()

    async def runner(run_db: AsyncSession, run_task: Task):
        d = (await run_db.execute(select(Document).where(Document.id == doc_id))).scalar_one()
        level = "Chuqur, professional darajada" if mode == "pro" else "Sodda va tushunarli darajada"
        prompt = (
            f"Mavzu: {topic}\nFan: {subject or '—'}\n"
            f"{slides_count} ta slayd uchun har bir slayd sarlavhasi va 3-5 ta qisqa band yoz. "
            f"Daraja: {level}. Har bir slaydni alohida bo'lim sifatida ajrat. "
            "Birinchi slayd — sarlavha, oxirgisi — xulosa."
        )
        ai = await generate_text(prompt, system="Siz taqdimot slaydlarini tayyorlovchi mutaxassissiz.")
        slides = doc_service.slides_from_text(ai.text, slides_count)
        dest_dir = file_service.user_upload_dir(user_id) / "documents"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{doc_id}.{fmt}"
        if fmt == "pptx":
            info = doc_service.build_pptx(topic, slides, ai, dest)
        else:
            joined = "\n\n".join(
                f"{s['title']}\n" + "\n".join(f"- {b}" for b in s["bullets"]) for s in slides
            )
            info = doc_service.build_pdf(
                topic,
                AIResult(text=joined, provider=ai.provider, ai_mode=ai.ai_mode),
                dest, {"subject": subject},
            )
        pres = Presentation(
            document_id=doc_id, slides_count=len(slides),
            template=template, slide_contents=slides,
        )
        run_db.add(pres)
        d.file_path = str(dest)
        d.file_format = fmt
        d.status = DocumentStatus.COMPLETED
        d.completed_at = datetime.now(UTC)
        d.generation_config = {
            "ai_mode": ai.ai_mode, "provider": ai.provider, "model": ai.model,
            "fallback": info.get("fallback", False),
        }
        return {"document_id": str(doc_id), "ai_mode": ai.ai_mode, "provider": ai.provider,
                "slides_count": len(slides), **info}

    asyncio.create_task(task_service.run_task(task_id, runner))
    return task_id


async def get_task_status(telegram_id: int, task_id: UUID) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        task = (await db.execute(
            select(Task).where(Task.id == task_id, Task.user_id == user.id)
        )).scalar_one_or_none()
        if task is None:
            raise BotError("Vazifa topilmadi.")
        return {
            "id": str(task.id),
            "status": str(task.status.value if hasattr(task.status, "value") else task.status),
            "error_message": task.error_message,
            "output_data": task.output_data,
            "retry_count": task.retry_count,
        }


async def get_document_file(telegram_id: int, document_id: UUID) -> tuple[Path, str]:
    """Hujjat faylini egalik tekshiruvi bilan qaytarish (path, format)."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        doc = (await db.execute(
            select(Document).where(Document.id == document_id, Document.user_id == user.id)
        )).scalar_one_or_none()
        if doc is None or not doc.file_path:
            raise BotError("Hujjat yoki fayl topilmadi.")
        path = file_service.ensure_inside_uploads(Path(doc.file_path), user.id)
        if not path.exists():
            raise BotError("Fayl diskda topilmadi.")
        return path, doc.file_format or path.suffix.lstrip(".")


async def list_documents(telegram_id: int, limit: int = 10) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        rows = (await db.execute(
            select(Document).where(Document.user_id == user.id)
            .order_by(Document.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {
                "id": str(d.id), "title": d.title,
                "document_type": str(d.document_type), "status": str(d.status),
                "file_format": d.file_format,
                "ai_mode": (d.generation_config or {}).get("ai_mode"),
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in rows
        ]


# ---------------------------------------------------------------- tutor

async def tutor_ask(telegram_id: int, question: str, subject: str | None = None,
                    level: str = "student", session_id: UUID | None = None) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        svc = await _get_service(db, "tutor")
        cost = await settings_service.get_setting(db, "tutor_credits")
        if user.credits < cost:
            raise BotError(f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}.")
        user.credits -= cost

        if session_id is None:
            session = ChatSession(user_id=user.id, title=(subject or "AI ustoz")[:100])
            db.add(session)
            await db.flush()
            session_id = session.id
        else:
            session = (await db.execute(
                select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id)
            )).scalar_one_or_none()
            if session is None:
                raise BotError("Suhbat topilmadi.")

        db.add(ChatMessage(session_id=session_id, role="user", content=question))
        level_hint = {
            "school": "Maktab o'quvchisiga sodda tilda",
            "student": "Talabaga",
            "advanced": "Chuqur darajada",
        }.get(level, "Talabaga")
        prompt = (
            f"{level_hint} tushuntir. Mavzu: {subject or 'umumiy'}.\n"
            f"Savol: {question}\n"
            "Bosqichma-bosqich, misollar bilan, sodda o'zbek tilida javob ber. "
            "Kerak bo'lsa oxirida 2-3 ta mashq taklif qil."
        )
        try:
            ai = await generate_text(prompt, system="Siz sabrli va tushunarli AI ustozsiz.")
        except QuotaExceeded as e:
            await db.rollback()
            raise BotError(f"Barcha bepul AI kvotalari tugadi. Keyinroq urinib ko'ring. ({e})")
        db.add(ChatMessage(session_id=session_id, role="assistant", content=ai.text, sources=[]))
        await referral_service.grant_first_use_rewards(db, user)
        await db.commit()
        return {
            "answer": ai.text, "session_id": str(session_id),
            "ai_mode": ai.ai_mode, "provider": ai.provider,
        }


# ---------------------------------------------------------------- subjects / RAG

async def create_subject(telegram_id: int, name: str, description: str | None = None) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        if not is_premium_active(user):
            limit = await settings_service.get_setting(db, "free_max_subjects")
            cnt = (await db.execute(
                select(func.count()).select_from(Subject).where(Subject.user_id == user.id)
            )).scalar_one()
            if int(cnt) >= limit:
                raise BotError(f"Bepul tarifda fanlar limiti: {limit} ta. Premium tarifda ko'proq fan yaratish mumkin.")
        subj = Subject(user_id=user.id, name=name, description=description)
        db.add(subj)
        await db.commit()
        await db.refresh(subj)
        return {"id": str(subj.id), "name": subj.name, "description": subj.description}


async def list_subjects(telegram_id: int) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        rows = (await db.execute(
            select(Subject).where(Subject.user_id == user.id).order_by(Subject.created_at.desc())
        )).scalars().all()
        out = []
        for s in rows:
            cnt = (await db.execute(
                select(func.count()).select_from(Material).where(Material.subject_id == s.id)
            )).scalar_one()
            out.append({
                "id": str(s.id), "name": s.name, "description": s.description,
                "materials_count": int(cnt),
            })
        return out


async def delete_subject(telegram_id: int, subject_id: UUID) -> None:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        subj = (await db.execute(
            select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id)
        )).scalar_one_or_none()
        if subj is None:
            raise BotError("Fan topilmadi.")
        await db.delete(subj)
        await db.commit()


async def upload_material(telegram_id: int, subject_id: UUID, filename: str,
                          content: bytes) -> dict:
    """Material yuklash: faylni saqlash, matn ajratish, RAG indekslash."""
    ext = Path(filename).suffix.lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        ext_text = ext or "noma'lum"
        allowed_text = ", ".join(settings.ALLOWED_EXTENSIONS)
        raise BotError(f"Ruxsat etilmagan fayl turi: {ext_text}. Ruxsat: {allowed_text}")
    if len(content) > settings.MAX_FILE_SIZE:
        raise BotError("Fayl hajmi juda katta (maks 50MB).")
    if not content:
        raise BotError("Bo'sh fayl yuklandi.")

    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        subj = (await db.execute(
            select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id)
        )).scalar_one_or_none()
        if subj is None:
            raise BotError("Fan topilmadi.")

        dest_dir = file_service.user_upload_dir(user.id)
        dest = dest_dir / f"{__import__('os').urandom(6).hex()}_{file_service.safe_filename(filename)}"
        dest.write_bytes(content)
        try:
            pages = ocr_service.extract_text_pages(dest, ext)
        except RuntimeError as e:
            dest.unlink(missing_ok=True)
            raise BotError(str(e))
        if not pages:
            dest.unlink(missing_ok=True)
            raise BotError("Fayldan matn ajratib bo'lmadi (skanerlangan PDF bo'lsa OCR kerak).")

        mat = Material(
            subject_id=subject_id, title=filename,
            file_path=str(dest), file_type=ext.lstrip("."),
            page_count=len(pages), char_count=sum(len(t) for _, t in pages),
        )
        db.add(mat)
        await db.flush()
        await rag_service.index_material(db, mat.id, pages)
        await db.commit()
        await db.refresh(mat)
        return {
            "id": str(mat.id), "title": mat.title, "file_type": mat.file_type,
            "page_count": mat.page_count, "char_count": mat.char_count,
        }


async def list_materials(telegram_id: int, subject_id: UUID) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        subj = (await db.execute(
            select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id)
        )).scalar_one_or_none()
        if subj is None:
            raise BotError("Fan topilmadi.")
        rows = (await db.execute(
            select(Material).where(Material.subject_id == subject_id)
            .order_by(Material.created_at.desc())
        )).scalars().all()
        return [
            {
                "id": str(m.id), "title": m.title, "file_type": m.file_type,
                "page_count": m.page_count, "char_count": m.char_count,
            }
            for m in rows
        ]


async def subject_chat(telegram_id: int, subject_id: UUID, question: str,
                       session_id: UUID | None = None) -> dict:
    """Fan materiali asosida javob. Javob bo'lmasa — ochiq aytadi."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        subj = (await db.execute(
            select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id)
        )).scalar_one_or_none()
        if subj is None:
            raise BotError("Fan topilmadi.")
        cost = await settings_service.get_setting(db, "subject_chat_credits")
        if user.credits < cost:
            raise BotError(f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}.")
        user.credits -= cost

        sources = await rag_service.retrieve(db, subject_id, question, top_k=5)
        if session_id is None:
            session = ChatSession(user_id=user.id, subject_id=subject_id, title=question[:80])
            db.add(session)
            await db.flush()
            session_id = session.id

        db.add(ChatMessage(session_id=session_id, role="user", content=question))

        if not sources:
            answer = (
                "Kechirasiz, yuklangan materiallaringizda bu savolga javob topilmadi. "
                "Iltimos, boshqa so'zlar bilan so'rab ko'ring yoki materialni to'liq "
                "yuklaganingizni tekshiring. Men faqat sizning materiallaringizga asoslanaman."
            )
            db.add(ChatMessage(session_id=session_id, role="assistant", content=answer, sources=[]))
            await referral_service.grant_first_use_rewards(db, user)
            await db.commit()
            return {
                "answer": answer, "sources": [], "session_id": str(session_id),
                "ai_mode": "none", "provider": "rag", "found_in_materials": False,
            }

        context = rag_service.build_context(sources)
        prompt = (
            "Faqat quyidagi materiallardan foydalanib javob ber. Agar javob materialda "
            "bo'lmasa, 'materialda topilmadi' deb ochiq ayt. Javobda sahifa raqamlarini ko'rsat.\n\n"
            f"Materiallar:\n{context}\n\nSavol: {question}"
        )
        try:
            ai = await generate_text(prompt, system="Siz faqat berilgan materiallarga asoslanadigan yordamchisiz.")
        except QuotaExceeded as e:
            await db.rollback()
            raise BotError(f"Barcha bepul AI kvotalari tugadi. ({e})")
        src_refs = [
            {"material_id": s["material_id"], "title": s["title"], "page": s["page"], "snippet": s["snippet"]}
            for s in sources
        ]
        db.add(ChatMessage(session_id=session_id, role="assistant", content=ai.text, sources=src_refs))
        await referral_service.grant_first_use_rewards(db, user)
        await db.commit()
        return {
            "answer": ai.text, "sources": src_refs, "session_id": str(session_id),
            "ai_mode": ai.ai_mode, "provider": ai.provider, "found_in_materials": True,
        }


async def subject_summary(telegram_id: int, subject_id: UUID) -> dict:
    """Fan materiallari bo'yicha konspekt/xulosa (RAG + AI)."""
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        subj = (await db.execute(
            select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id)
        )).scalar_one_or_none()
        if subj is None:
            raise BotError("Fan topilmadi.")
        mats = (await db.execute(
            select(Material).where(Material.subject_id == subject_id)
        )).scalars().all()
        if not mats:
            raise BotError("Bu fanda materiallar yo'q. Avval PDF/ma'ruza yuklang.")
        cost = await settings_service.get_setting(db, "subject_chat_credits")
        if user.credits < cost:
            raise BotError(f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}.")
        user.credits -= cost

        # Barcha chunklardan namuna matn (konspekt uchun)
        from app.models.learning import MaterialChunk
        chunks = (await db.execute(
            select(MaterialChunk, Material.title)
            .join(Material, MaterialChunk.material_id == Material.id)
            .where(Material.subject_id == subject_id)
            .order_by(MaterialChunk.page_number)
            .limit(30)
        )).all()
        if not chunks:
            await db.rollback()
            raise BotError("Materiallardan matn topilmadi.")
        context = "\n\n".join(
            f"[{title}, {chunk.page_number or '?'} -sahifa]\n{chunk.content[:800]}"
            for chunk, title in chunks
        )[:12000]
        prompt = (
            "Quyidagi materiallar asosida qisqa konspekt tayyorla: asosiy tushunchalar, "
            "ta'riflar va xulosalar. Faqat materialdagi ma'lumotlardan foydalan.\n\n"
            f"Materiallar:\n{context}"
        )
        try:
            ai = await generate_text(prompt, system="Siz konspekt tayyorlovchi yordamchisiz.")
        except QuotaExceeded as e:
            await db.rollback()
            raise BotError(f"Barcha bepul AI kvotalari tugadi. ({e})")
        await referral_service.grant_first_use_rewards(db, user)
        await db.commit()
        return {"answer": ai.text, "ai_mode": ai.ai_mode, "provider": ai.provider}


# ---------------------------------------------------------------- exam

async def process_exam_file(telegram_id: int, filename: str, content: bytes,
                            title: str = "Yangi imtihon") -> dict:
    """PDF/rasmdan savollar ajratish (OCR + heuristic parser)."""
    ext = Path(filename).suffix.lower()
    if ext not in settings.ALLOWED_EXTENSIONS:
        ext_text = ext or "noma'lum"
        allowed_text = ", ".join(settings.ALLOWED_EXTENSIONS)
        raise BotError(f"Ruxsat etilmagan fayl turi: {ext_text}. Ruxsat: {allowed_text}")
    if len(content) > settings.MAX_FILE_SIZE:
        raise BotError("Fayl hajmi juda katta (maks 50MB).")
    if not content:
        raise BotError("Bo'sh fayl yuklandi.")

    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        cost = await settings_service.get_setting(db, "exam_credits")
        if user.credits < cost:
            raise BotError(f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}.")

        dest_dir = file_service.user_upload_dir(user.id)
        dest = dest_dir / f"{__import__('os').urandom(6).hex()}_{file_service.safe_filename(filename)}"
        dest.write_bytes(content)
        try:
            pages = ocr_service.extract_text_pages(dest, ext)
        except RuntimeError as e:
            dest.unlink(missing_ok=True)
            raise BotError(str(e))
        if not pages:
            dest.unlink(missing_ok=True)
            raise BotError("Fayldan matn ajratib bo'lmadi (skanerlangan PDF bo'lsa OCR kerak).")

        questions = heuristic_parse(pages)
        user.credits -= cost
        exam = Exam(
            user_id=user.id, title=title, source_file_path=str(dest),
            status=ExamStatus.READY, total_questions=len(questions),
        )
        db.add(exam)
        await db.flush()
        for i, q in enumerate(questions, start=1):
            db.add(Question(
                exam_id=exam.id, question_text=q["question_text"],
                options=q.get("options", []),
                correct_answer=q.get("correct_answer"),
                explanation=q.get("explanation"),
                page_number=q.get("page_number"), question_number=i,
            ))
        await referral_service.grant_first_use_rewards(db, user)
        await db.commit()
        await db.refresh(exam)
        return {
            "id": str(exam.id), "title": exam.title,
            "total_questions": exam.total_questions,
            "ocr_available": ocr_service.ocr_available(),
        }


async def list_exams(telegram_id: int, limit: int = 10) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        rows = (await db.execute(
            select(Exam).where(Exam.user_id == user.id)
            .order_by(Exam.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {"id": str(e.id), "title": e.title, "total_questions": e.total_questions,
             "status": str(e.status)}
            for e in rows
        ]


async def get_exam_questions(telegram_id: int, exam_id: UUID) -> list[dict]:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        exam = (await db.execute(
            select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id)
        )).scalar_one_or_none()
        if exam is None:
            raise BotError("Imtihon topilmadi.")
        rows = (await db.execute(
            select(Question).where(Question.exam_id == exam_id)
            .order_by(Question.question_number)
        )).scalars().all()
        return [
            {
                "id": str(q.id), "question_text": q.question_text,
                "options": q.options or [], "correct_answer": q.correct_answer,
                "explanation": q.explanation, "page_number": q.page_number,
                "question_number": q.question_number, "is_verified": q.is_verified,
            }
            for q in rows
        ]


async def submit_exam_answers(telegram_id: int, exam_id: UUID, answers: dict[str, str]) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        exam = (await db.execute(
            select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id)
        )).scalar_one_or_none()
        if exam is None:
            raise BotError("Imtihon topilmadi.")
        questions = (await db.execute(
            select(Question).where(Question.exam_id == exam_id)
            .order_by(Question.question_number)
        )).scalars().all()
        details = []
        correct = 0
        for q in questions:
            given = answers.get(str(q.id))
            is_correct = (
                given is not None and q.correct_answer is not None
                and given.upper() == str(q.correct_answer).upper()
            )
            if is_correct:
                correct += 1
            details.append({
                "question_id": str(q.id), "given": given,
                "correct_answer": q.correct_answer, "is_correct": is_correct,
                "explanation": q.explanation,
            })
        total = len(questions)
        score = round(correct * 100 / total, 1) if total else 0.0
        attempt = ExamAttempt(
            exam_id=exam_id, user_id=user.id, score=score,
            answers=answers, completed_at=datetime.now(UTC),
        )
        db.add(attempt)
        await db.commit()
        return {
            "score_percent": score, "correct": correct, "total": total,
            "details": details,
        }


async def update_question(telegram_id: int, exam_id: UUID, question_id: UUID,
                          question_text: str | None = None,
                          options: list[str] | None = None,
                          correct_answer: str | None = None,
                          explanation: str | None = None,
                          is_verified: bool | None = None) -> dict:
    async with async_session_maker() as db:
        user = (await db.execute(
            select(User).where(User.telegram_id == str(telegram_id))
        )).scalar_one_or_none()
        if user is None:
            raise BotError("Foydalanuvchi topilmadi. /start bosing.")
        exam = (await db.execute(
            select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id)
        )).scalar_one_or_none()
        if exam is None:
            raise BotError("Imtihon topilmadi.")
        q = (await db.execute(
            select(Question).where(Question.id == question_id, Question.exam_id == exam_id)
        )).scalar_one_or_none()
        if q is None:
            raise BotError("Savol topilmadi.")
        if question_text is not None:
            q.question_text = question_text
        if options is not None:
            q.options = options
        if correct_answer is not None:
            q.correct_answer = correct_answer
        if explanation is not None:
            q.explanation = explanation
        if is_verified is not None:
            q.is_verified = q.is_verified or is_verified
        await db.commit()
        await db.refresh(q)
        return {
            "id": str(q.id), "question_text": q.question_text,
            "options": q.options or [], "correct_answer": q.correct_answer,
            "is_verified": q.is_verified,
        }


# ---------------------------------------------------------------- admin

async def _require_admin(db: AsyncSession, telegram_id: int) -> User:
    user = (await db.execute(
        select(User).where(User.telegram_id == str(telegram_id))
    )).scalar_one_or_none()
    if user is None or not _is_admin(user):
        raise BotError("Bu buyruq faqat administrator uchun.")
    return user


async def _audit(db: AsyncSession, admin: User, action: str, target_type: str, target_id: str, details: dict | None = None):
    db.add(AdminAction(
        admin_id=admin.id, action=action, target_type=target_type,
        target_id=str(target_id), details=details,
    ))


async def admin_stats(telegram_id: int) -> dict:
    async with async_session_maker() as db:
        await _require_admin(db, telegram_id)
        total_users = (await db.execute(select(func.count()).select_from(User))).scalar_one()
        active_users = (await db.execute(
            select(func.count()).select_from(User).where(User.is_active == True)  # noqa: E712
        )).scalar_one()
        premium_users = (await db.execute(
            select(func.count()).select_from(User).where(User.tier == UserTier.PREMIUM)
        )).scalar_one()
        total_tasks = (await db.execute(select(func.count()).select_from(Task))).scalar_one()
        failed_tasks = (await db.execute(
            select(func.count()).select_from(Task).where(Task.status == TaskStatus.FAILED)
        )).scalar_one()
        total_rewards = (await db.execute(
            select(func.count()).select_from(ReferralReward).where(
                ReferralReward.status == ReferralRewardStatus.COMPLETED)
        )).scalar_one()
        return {
            "total_users": int(total_users),
            "active_users": int(active_users),
            "premium_users": int(premium_users),
            "total_tasks": int(total_tasks),
            "failed_tasks": int(failed_tasks),
            "completed_referral_rewards": int(total_rewards),
            "ai_providers": provider_statuses(),
            "ocr_available": ocr_service.ocr_available(),
        }


async def admin_list_users(telegram_id: int, limit: int = 20) -> list[dict]:
    async with async_session_maker() as db:
        await _require_admin(db, telegram_id)
        rows = (await db.execute(
            select(User).order_by(User.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {
                "id": str(u.id), "full_name": u.full_name,
                "telegram_id": u.telegram_id, "credits": u.credits,
                "tier": str(u.tier), "is_active": u.is_active,
                "referral_code": u.referral_code,
                "created_at": u.created_at.isoformat() if u.created_at else None,
            }
            for u in rows
        ]


async def admin_set_credits(telegram_id: int, target_telegram_id: int, credits: int) -> str:
    async with async_session_maker() as db:
        admin = await _require_admin(db, telegram_id)
        target = (await db.execute(
            select(User).where(User.telegram_id == str(target_telegram_id))
        )).scalar_one_or_none()
        if target is None:
            raise BotError("Foydalanuvchi topilmadi.")
        target.credits = credits
        await _audit(db, admin, "user.credits", "user", target.id, {"credits": credits})
        await db.commit()
        return f"Foydalanuvchi {target.full_name} kreditlari {credits} ga o'rnatildi."


async def admin_block_user(telegram_id: int, target_telegram_id: int, block: bool = True) -> str:
    async with async_session_maker() as db:
        admin = await _require_admin(db, telegram_id)
        target = (await db.execute(
            select(User).where(User.telegram_id == str(target_telegram_id))
        )).scalar_one_or_none()
        if target is None:
            raise BotError("Foydalanuvchi topilmadi.")
        target.is_active = not block
        await _audit(db, admin, "user.block" if block else "user.unblock", "user", target.id, {"is_active": target.is_active})
        await db.commit()
        return f"Foydalanuvchi {'bloklandi' if block else 'blokdan chiqarildi'}: {target.full_name}"


async def admin_set_setting(telegram_id: int, key: str, value: int) -> str:
    async with async_session_maker() as db:
        admin = await _require_admin(db, telegram_id)
        await settings_service.set_setting(db, key, value)
        await _audit(db, admin, "settings.update", "setting", key, {key: value})
        await db.commit()
        return f"Sozlama yangilandi: {key} = {value}"


async def admin_get_settings(telegram_id: int) -> dict:
    async with async_session_maker() as db:
        await _require_admin(db, telegram_id)
        return await settings_service.get_all_settings(db)


async def admin_create_promo(telegram_id: int, code: str, reward_type: str,
                             reward_amount: int, max_uses: int = 1) -> str:
    async with async_session_maker() as db:
        admin = await _require_admin(db, telegram_id)
        code = code.strip().upper()
        existing = (await db.execute(
            select(PromoCode).where(PromoCode.code == code)
        )).scalar_one_or_none()
        if existing is not None:
            raise BotError("Bu promo-kod allaqachon mavjud.")
        promo = PromoCode(
            code=code, reward_type=reward_type, reward_amount=reward_amount,
            max_uses=max_uses, created_by_id=admin.id,
        )
        db.add(promo)
        await _audit(db, admin, "promo.create", "promo_code", code,
                     {"reward_type": reward_type, "reward_amount": reward_amount})
        await db.commit()
        return f"Promo-kod yaratildi: {code} ({reward_amount} {reward_type})"


async def admin_list_tasks(telegram_id: int, limit: int = 20) -> list[dict]:
    async with async_session_maker() as db:
        await _require_admin(db, telegram_id)
        rows = (await db.execute(
            select(Task).order_by(Task.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {
                "id": str(t.id), "user_id": str(t.user_id), "status": str(t.status),
                "error_message": t.error_message, "retry_count": t.retry_count,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in rows
        ]


async def admin_list_audit(telegram_id: int, limit: int = 20) -> list[dict]:
    async with async_session_maker() as db:
        await _require_admin(db, telegram_id)
        rows = (await db.execute(
            select(AdminAction).order_by(AdminAction.created_at.desc()).limit(limit)
        )).scalars().all()
        return [
            {
                "action": r.action, "target_type": r.target_type,
                "target_id": r.target_id, "details": r.details,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]


async def is_admin(telegram_id: int) -> bool:
    user = await get_user_by_telegram(telegram_id)
    return bool(user and _is_admin(user))
