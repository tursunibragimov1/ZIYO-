"""The five services + subjects/RAG + exams.

Flow for generation services: create Task (QUEUED) + Usage, check credits,
run inline via tasks.run_task (local) — status transitions are real and
pollable via GET /tasks/{id}. Demo AI output is labelled ai_mode="demo".
"""
import asyncio
from datetime import datetime, UTC
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.database import get_db
from app.models.content import Document, DocumentStatus, DocumentType, Presentation
from app.models.learning import (
    ChatMessage, ChatSession, Exam, ExamAttempt, ExamStatus, Material, Question, Subject,
)
from app.models.service import Service, ServiceType, Task, TaskStatus, UserServiceUsage
from app.models.user import User
from app.schemas.services import (
    ChatResponse, DocumentOut, EssayGenerateRequest, ExamOut, ExamResult, ExamSubmitRequest,
    MaterialOut, PresentationGenerateRequest, QuestionOut, QuestionUpdate,
    SourceRef, SubjectChatRequest, SubjectCreate, SubjectOut, TaskOut, TutorAskRequest,
)
from app.services import documents as doc_service
from app.services import files as file_service
from app.services import ocr as ocr_service
from app.services import rag as rag_service
from app.services import referral as referral_service, settings_service, tasks as task_service
from app.services.ai.base import QuotaExceeded
from app.services.ai.registry import get_provider
from app.services.credits import is_premium_active
from app.services.exam_parser import ai_parse, heuristic_parse

settings = get_settings()
router = APIRouter(tags=["Services"])


# ---------- helpers ----------

async def _get_service(db: AsyncSession, slug: str) -> Service:
    svc = (await db.execute(select(Service).where(Service.slug == slug))).scalar_one_or_none()
    if svc is None:
        raise HTTPException(status_code=404, detail="Xizmat topilmadi")
    return svc


async def _charge(db: AsyncSession, user: User, svc: Service, task: Task, input_data: dict) -> UserServiceUsage:
    cost = svc.credit_cost
    if svc.tier_required == "premium" and not is_premium_active(user):
        raise HTTPException(status_code=403, detail="Bu xizmat Premium tarifda mavjud")
    if user.credits < cost:
        raise HTTPException(status_code=402, detail=f"Kredit yetarli emas. Kerak: {cost}, sizda: {user.credits}")
    user.credits -= cost
    usage = UserServiceUsage(
        user_id=user.id, service_id=svc.id, credits_used=cost,
        status=TaskStatus.QUEUED, input_data=input_data, task_id=task.id,
    )
    db.add(usage)
    await db.flush()
    return usage


async def _generate_text(prompt: str, system: str = ""):
    """Try providers in priority order; quota -> next provider; all quota -> QuotaExceeded."""
    from app.services.ai.registry import get_all_providers
    providers = get_all_providers()
    last_err: Exception | None = None
    tried_real = False
    for name in settings.AI_PROVIDER_PRIORITY:
        p = providers.get(name)
        if p is None or not p.is_configured():
            continue
        tried_real = True
        try:
            return await p.generate_text(prompt, system=system)
        except QuotaExceeded as e:
            last_err = e
            continue
        except Exception as e:  # connection error etc -> try next
            last_err = e
            continue
    if last_err is not None and tried_real:
        raise QuotaExceeded(str(last_err))
    if settings.AI_ALLOW_DEMO:
        return await providers["demo"].generate_text(prompt, system=system)
    raise RuntimeError("AI provayder sozlanmagan (.env ga bepul kalit qo'shing)")


def _doc_out(doc: Document) -> DocumentOut:
    ai_mode = None
    if isinstance(doc.generation_config, dict):
        ai_mode = doc.generation_config.get("ai_mode")
    return DocumentOut(
        id=doc.id, title=doc.title, document_type=str(doc.document_type),
        status=str(doc.status), topic=doc.topic, subject=doc.subject,
        work_type=doc.work_type, volume_pages=doc.volume_pages,
        file_format=doc.file_format, page_count=doc.page_count,
        word_count=doc.word_count, ai_mode=ai_mode, created_at=doc.created_at,
    )


# ---------- catalog ----------

@router.get("/services")
async def list_services(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(Service).where(Service.is_active == True))).scalars().all()  # noqa: E712
    return [
        {"id": str(s.id), "name": s.name, "slug": s.slug, "service_type": str(s.service_type),
         "description": s.description, "credit_cost": s.credit_cost, "tier_required": s.tier_required}
        for s in rows
    ]


# ---------- 1. Essay ----------

@router.post("/services/essay/generate", response_model=TaskOut)
async def generate_essay(payload: EssayGenerateRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    svc = await _get_service(db, "essay")
    task = await task_service.create_task(db, user.id, svc.id, payload.model_dump())
    await _charge(db, user, svc, task, payload.model_dump())
    doc = Document(
        user_id=user.id, title=payload.topic, document_type=DocumentType.ESSAY,
        status=DocumentStatus.GENERATING, topic=payload.topic, subject=payload.subject,
        work_type=payload.work_type, volume_pages=payload.volume_pages,
        generation_config={"ai_mode": None},
    )
    db.add(doc)
    await db.flush()
    task_id, doc_id = task.id, doc.id
    await db.commit()

    async def runner(run_db: AsyncSession, run_task: Task):
        d = (await run_db.execute(select(Document).where(Document.id == doc_id))).scalar_one()
        prompt = (
            f"Mavzu: {payload.topic}\nFan: {payload.subject or '—'}\nIsh turi: {payload.work_type}\n"
            f"Hajm: taxminan {payload.volume_pages} bet. Til: {payload.language}.\n"
            "Kirish, asosiy qism (bo'limlar bilan) va xulosa yoz. Akademik uslubda."
        )
        ai = await _generate_text(prompt, system="Siz o'zbek tilidagi akademik matnlar yozuvchisiz.")
        dest_dir = file_service.user_upload_dir(user.id) / "documents"
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = payload.format
        dest = dest_dir / f"{doc_id}.{ext}"
        meta = {"subject": payload.subject, "work_type": payload.work_type, "volume_pages": payload.volume_pages}
        if ext == "docx":
            info = doc_service.build_docx(payload.topic, ai, dest, meta)
        else:
            info = doc_service.build_pdf(payload.topic, ai, dest, meta)
        d.file_path = str(dest)
        d.file_format = ext
        d.page_count = info.get("page_count") or payload.volume_pages
        d.word_count = info.get("word_count")
        d.status = DocumentStatus.COMPLETED
        d.completed_at = datetime.now(UTC)
        d.generation_config = {"ai_mode": ai.ai_mode, "provider": ai.provider, "model": ai.model, "fallback": info.get("fallback", False)}
        return {"document_id": str(doc_id), "ai_mode": ai.ai_mode, "provider": ai.provider, **info}

    asyncio.create_task(task_service.run_task(task_id, runner))
    return TaskOut(id=task_id, status="queued", service_slug="essay", created_at=datetime.now(UTC))


# ---------- 2. Presentation ----------

@router.post("/services/presentation/generate", response_model=TaskOut)
async def generate_presentation(payload: PresentationGenerateRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    svc = await _get_service(db, "presentation")
    task = await task_service.create_task(db, user.id, svc.id, payload.model_dump())
    await _charge(db, user, svc, task, payload.model_dump())
    doc = Document(
        user_id=user.id, title=payload.topic, document_type=DocumentType.PRESENTATION,
        status=DocumentStatus.GENERATING, topic=payload.topic, subject=payload.subject,
        generation_config={"ai_mode": None},
    )
    db.add(doc)
    await db.flush()
    task_id, doc_id = task.id, doc.id
    await db.commit()

    async def runner(run_db: AsyncSession, run_task: Task):
        d = (await run_db.execute(select(Document).where(Document.id == doc_id))).scalar_one()
        prompt = (
            f"Mavzu: {payload.topic}\nFan: {payload.subject or '—'}\n"
            f"{payload.slides_count} ta slayd uchun har bir slayd sarlavhasi va 3-5 ta qisqa band yoz. "
            "Har bir slaydni alohida bo'lim sifatida ajrat."
        )
        ai = await _generate_text(prompt, system="Siz taqdimot slaydlarini tayyorlovchi mutaxassissiz.")
        slides = doc_service.slides_from_text(ai.text, payload.slides_count)
        dest_dir = file_service.user_upload_dir(user.id) / "documents"
        dest_dir.mkdir(parents=True, exist_ok=True)
        ext = payload.format
        dest = dest_dir / f"{doc_id}.{ext}"
        if ext == "pptx":
            info = doc_service.build_pptx(payload.topic, slides, ai, dest)
        else:
            # PDF: reuse text builder with slide text
            joined = "\n\n".join(f"{s['title']}\n" + "\n".join(f"- {b}" for b in s["bullets"]) for s in slides)
            from app.services.ai.base import AIResult
            info = doc_service.build_pdf(payload.topic, AIResult(text=joined, provider=ai.provider, ai_mode=ai.ai_mode), dest, {"subject": payload.subject})
        pres = Presentation(document_id=doc_id, slides_count=len(slides), template=payload.template, slide_contents=slides)
        run_db.add(pres)
        d.file_path = str(dest)
        d.file_format = ext
        d.status = DocumentStatus.COMPLETED
        d.completed_at = datetime.now(UTC)
        d.generation_config = {"ai_mode": ai.ai_mode, "provider": ai.provider, "model": ai.model, "fallback": info.get("fallback", False)}
        return {"document_id": str(doc_id), "ai_mode": ai.ai_mode, "provider": ai.provider, "slides_count": len(slides), **info}

    asyncio.create_task(task_service.run_task(task_id, runner))
    return TaskOut(id=task_id, status="queued", service_slug="presentation", created_at=datetime.now(UTC))


# ---------- documents ----------

@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(
        select(Document).where(Document.user_id == user.id).order_by(Document.created_at.desc()).limit(100)
    )).scalars().all()
    return [_doc_out(d) for d in rows]


@router.get("/documents/{doc_id}/download")
async def download_document(doc_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    doc = (await db.execute(select(Document).where(Document.id == doc_id, Document.user_id == user.id))).scalar_one_or_none()
    if doc is None or not doc.file_path:
        raise HTTPException(status_code=404, detail="Hujjat yoki fayl topilmadi")
    path = file_service.ensure_inside_uploads(Path(doc.file_path), user.id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Fayl diskda topilmadi")
    return FileResponse(str(path), filename=path.name, media_type="application/octet-stream")


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    doc = (await db.execute(select(Document).where(Document.id == doc_id, Document.user_id == user.id))).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Hujjat topilmadi")
    if doc.file_path:
        try:
            Path(doc.file_path).unlink(missing_ok=True)
        except Exception:
            pass
    await db.delete(doc)
    await db.commit()
    return {"ok": True}


# ---------- tasks ----------

@router.get("/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    task = (await db.execute(select(Task).where(Task.id == task_id, Task.user_id == user.id))).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Vazifa topilmadi")
    svc = (await db.execute(select(Service).where(Service.id == task.service_id))).scalar_one_or_none()
    return TaskOut(
        id=task.id, status=task.status.value if hasattr(task.status, "value") else str(task.status),
        service_slug=svc.slug if svc else None,
        error_message=task.error_message, output_data=task.output_data, retry_count=task.retry_count,
        created_at=task.created_at, completed_at=task.completed_at,
    )


# ---------- 4. AI Tutor ----------

@router.post("/services/tutor/ask", response_model=ChatResponse)
async def tutor_ask(payload: TutorAskRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    svc = await _get_service(db, "tutor")
    cost = await settings_service.get_setting(db, "tutor_credits")
    if user.credits < cost:
        raise HTTPException(status_code=402, detail=f"Kredit yetarli emas. Kerak: {cost}")
    user.credits -= cost

    session_id = payload.session_id
    if session_id is None:
        session = ChatSession(user_id=user.id, title=(payload.subject or "AI ustoz")[:100])
        db.add(session)
        await db.flush()
        session_id = session.id
    else:
        session = (await db.execute(select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user.id))).scalar_one_or_none()
        if session is None:
            raise HTTPException(status_code=404, detail="Suhbat topilmadi")

    db.add(ChatMessage(session_id=session_id, role="user", content=payload.question))
    level_hint = {"school": "Maktab o'quvchisiga sodda tilda", "student": "Talabaga", "advanced": "Chuqur darajada"}.get(payload.level, "Talabaga")
    prompt = (
        f"{level_hint} tushuntir. Mavzu: {payload.subject or 'umumiy'}.\n"
        f"Savol: {payload.question}\n"
        "Bosqichma-bosqich, misollar bilan, sodda o'zbek tilida javob ber."
    )
    try:
        ai = await _generate_text(prompt, system="Siz sabrli va tushunarli AI ustozsiz.")
    except QuotaExceeded as e:
        await db.rollback()
        raise HTTPException(status_code=503, detail=f"Barcha bepul AI kvotalari tugadi. Keyinroq urinib ko'ring. ({e})")
    answer = ai.text
    db.add(ChatMessage(session_id=session_id, role="assistant", content=answer, sources=[]))
    await referral_service.grant_first_use_rewards(db, user)
    await db.commit()
    return ChatResponse(answer=answer, sources=[], session_id=session_id, ai_mode=ai.ai_mode, provider=ai.provider)


# ---------- 5. Subjects + RAG ----------

@router.post("/services/subjects", response_model=SubjectOut)
async def create_subject(payload: SubjectCreate, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    if not is_premium_active(user):
        limit = await settings_service.get_setting(db, "free_max_subjects")
        cnt = (await db.execute(select(func.count()).select_from(Subject).where(Subject.user_id == user.id))).scalar_one()
        if int(cnt) >= limit:
            raise HTTPException(status_code=403, detail=f"Bepul tarifda fanlar limiti: {limit} ta. Premium tarifda ko'proq fan yaratish mumkin.")
    subj = Subject(user_id=user.id, name=payload.name, description=payload.description)
    db.add(subj)
    await db.commit()
    await db.refresh(subj)
    return SubjectOut(id=subj.id, name=subj.name, description=subj.description, materials_count=0, created_at=subj.created_at)


@router.get("/services/subjects", response_model=list[SubjectOut])
async def list_subjects(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(
        select(Subject).where(Subject.user_id == user.id).order_by(Subject.created_at.desc())
    )).scalars().all()
    out = []
    for s in rows:
        cnt = (await db.execute(select(func.count()).select_from(Material).where(Material.subject_id == s.id))).scalar_one()
        out.append(SubjectOut(id=s.id, name=s.name, description=s.description, materials_count=int(cnt), created_at=s.created_at))
    return out


@router.delete("/services/subjects/{subject_id}")
async def delete_subject(subject_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    subj = (await db.execute(select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id))).scalar_one_or_none()
    if subj is None:
        raise HTTPException(status_code=404, detail="Fan topilmadi")
    await db.delete(subj)
    await db.commit()
    return {"ok": True}


@router.post("/services/subjects/{subject_id}/materials", response_model=MaterialOut)
async def upload_material(subject_id: UUID, file: UploadFile = File(...), db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    subj = (await db.execute(select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id))).scalar_one_or_none()
    if subj is None:
        raise HTTPException(status_code=404, detail="Fan topilmadi")
    dest, ext = await file_service.save_upload(file, user.id)
    try:
        pages = ocr_service.extract_text_pages(dest, ext)
    except RuntimeError as e:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(e))
    mat = Material(
        subject_id=subject_id, title=file.filename or dest.name,
        file_path=str(dest), file_type=ext.lstrip("."),
        page_count=len(pages), char_count=sum(len(t) for _, t in pages),
    )
    db.add(mat)
    await db.flush()
    await rag_service.index_material(db, mat.id, pages)
    await db.commit()
    await db.refresh(mat)
    return MaterialOut(id=mat.id, subject_id=mat.subject_id, title=mat.title, file_type=mat.file_type,
                       page_count=mat.page_count, char_count=mat.char_count, created_at=mat.created_at)


@router.get("/services/subjects/{subject_id}/materials", response_model=list[MaterialOut])
async def list_materials(subject_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    subj = (await db.execute(select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id))).scalar_one_or_none()
    if subj is None:
        raise HTTPException(status_code=404, detail="Fan topilmadi")
    rows = (await db.execute(select(Material).where(Material.subject_id == subject_id).order_by(Material.created_at.desc()))).scalars().all()
    return [MaterialOut(id=m.id, subject_id=m.subject_id, title=m.title, file_type=m.file_type, page_count=m.page_count, char_count=m.char_count, created_at=m.created_at) for m in rows]


@router.post("/services/subjects/{subject_id}/chat", response_model=ChatResponse)
async def subject_chat(subject_id: UUID, payload: SubjectChatRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    subj = (await db.execute(select(Subject).where(Subject.id == subject_id, Subject.user_id == user.id))).scalar_one_or_none()
    if subj is None:
        raise HTTPException(status_code=404, detail="Fan topilmadi")
    svc = await _get_service(db, "subject_chat")
    cost = await settings_service.get_setting(db, "subject_chat_credits")
    if user.credits < cost:
        raise HTTPException(status_code=402, detail=f"Kredit yetarli emas. Kerak: {cost}")
    user.credits -= cost

    sources = await rag_service.retrieve(db, subject_id, payload.question, top_k=5)
    session_id = payload.session_id
    if session_id is None:
        session = ChatSession(user_id=user.id, subject_id=subject_id, title=payload.question[:80])
        db.add(session)
        await db.flush()
        session_id = session.id

    db.add(ChatMessage(session_id=session_id, role="user", content=payload.question))

    if not sources:
        answer = (
            "Kechirasiz, yuklangan materiallaringizda bu savolga javob topilmadi. "
            "Iltimos, boshqa so'zlar bilan so'rab ko'ring yoki materialni to'liq yuklaganingizni tekshiring. "
            "Men faqat sizning materiallaringizga asoslanaman."
        )
        db.add(ChatMessage(session_id=session_id, role="assistant", content=answer, sources=[]))
        await referral_service.grant_first_use_rewards(db, user)
        await db.commit()
        return ChatResponse(answer=answer, sources=[], session_id=session_id, ai_mode="none", provider="rag", found_in_materials=False)

    context = rag_service.build_context(sources)
    prompt = (
        f"Faqat quyidagi materiallardan foydalanib javob ber. Agar javob materialda bo'lmasa, "
        f"'materialda topilmadi' deb ochiq ayt. Javobda sahifa raqamlarini ko'rsat.\n\n"
        f"Materiallar:\n{context}\n\nSavol: {payload.question}"
    )
    try:
        ai = await _generate_text(prompt, system="Siz faqat berilgan materiallarga asoslanadigan yordamchisiz.")
    except QuotaExceeded as e:
        await db.rollback()
        raise HTTPException(status_code=503, detail=f"Barcha bepul AI kvotalari tugadi. ({e})")
    answer = ai.text
    src_refs = [SourceRef(material_id=UUID(s["material_id"]), title=s["title"], page=s["page"], snippet=s["snippet"]) for s in sources]
    db.add(ChatMessage(session_id=session_id, role="assistant", content=answer, sources=[s.model_dump(mode="json") for s in src_refs]))
    await referral_service.grant_first_use_rewards(db, user)
    await db.commit()
    return ChatResponse(answer=answer, sources=src_refs, session_id=session_id, ai_mode=ai.ai_mode, provider=ai.provider, found_in_materials=True)


# ---------- 3. Exam / OCR ----------

@router.post("/services/exam/process", response_model=ExamOut)
async def process_exam(file: UploadFile = File(...), title: str = "Yangi imtihon", db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    svc = await _get_service(db, "exam")
    cost = await settings_service.get_setting(db, "exam_credits")
    if user.credits < cost:
        raise HTTPException(status_code=402, detail=f"Kredit yetarli emas. Kerak: {cost}")
    dest, ext = await file_service.save_upload(file, user.id)
    try:
        pages = ocr_service.extract_text_pages(dest, ext)
    except RuntimeError as e:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=str(e))
    if not pages:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="Fayldan matn ajratib bo'lmadi (skanerlangan PDF bo'lsa OCR kerak)")

    questions = heuristic_parse(pages)
    ai_mode = "heuristic"
    if not questions:
        # Try real AI structuring only if a real provider is configured.
        try:
            provider = get_provider()
            if provider.ai_mode == "real":
                async def _gen(p):
                    return await provider.generate_text(p)
                questions = await ai_parse(pages, None, _gen)
                ai_mode = "real"
        except Exception:
            pass

    user.credits -= cost
    exam = Exam(user_id=user.id, title=title, source_file_path=str(dest), status=ExamStatus.READY, total_questions=len(questions))
    db.add(exam)
    await db.flush()
    for i, q in enumerate(questions, start=1):
        db.add(Question(
            exam_id=exam.id, question_text=q["question_text"], options=q.get("options", []),
            correct_answer=q.get("correct_answer"), explanation=q.get("explanation"),
            page_number=q.get("page_number"), question_number=i,
        ))
    await referral_service.grant_first_use_rewards(db, user)
    await db.commit()
    await db.refresh(exam)
    return ExamOut(id=exam.id, title=exam.title, status=str(exam.status), total_questions=exam.total_questions, created_at=exam.created_at)


@router.get("/exams", response_model=list[ExamOut])
async def list_exams(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(Exam).where(Exam.user_id == user.id).order_by(Exam.created_at.desc()).limit(100))).scalars().all()
    return [ExamOut(id=e.id, title=e.title, status=str(e.status), total_questions=e.total_questions, created_at=e.created_at) for e in rows]


@router.get("/exams/{exam_id}", response_model=ExamOut)
async def get_exam(exam_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    exam = (await db.execute(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))).scalar_one_or_none()
    if exam is None:
        raise HTTPException(status_code=404, detail="Imtihon topilmadi")
    return ExamOut(id=exam.id, title=exam.title, status=str(exam.status), total_questions=exam.total_questions, created_at=exam.created_at)


@router.get("/exams/{exam_id}/questions", response_model=list[QuestionOut])
async def list_questions(exam_id: UUID, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    exam = (await db.execute(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))).scalar_one_or_none()
    if exam is None:
        raise HTTPException(status_code=404, detail="Imtihon topilmadi")
    rows = (await db.execute(select(Question).where(Question.exam_id == exam_id).order_by(Question.question_number))).scalars().all()
    return [QuestionOut.model_validate(q) for q in rows]


@router.patch("/exams/{exam_id}/questions/{question_id}", response_model=QuestionOut)
async def update_question(exam_id: UUID, question_id: UUID, payload: QuestionUpdate, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    exam = (await db.execute(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))).scalar_one_or_none()
    if exam is None:
        raise HTTPException(status_code=404, detail="Imtihon topilmadi")
    q = (await db.execute(select(Question).where(Question.id == question_id, Question.exam_id == exam_id))).scalar_one_or_none()
    if q is None:
        raise HTTPException(status_code=404, detail="Savol topilmadi")
    if payload.question_text is not None:
        q.question_text = payload.question_text
    if payload.options is not None:
        q.options = payload.options
    if payload.correct_answer is not None:
        q.correct_answer = payload.correct_answer
    if payload.explanation is not None:
        q.explanation = payload.explanation
    if payload.is_verified is not None:
        q.is_verified = payload.is_verified
    await db.commit()
    await db.refresh(q)
    return QuestionOut.model_validate(q)


@router.post("/exams/{exam_id}/submit", response_model=ExamResult)
async def submit_exam(exam_id: UUID, payload: ExamSubmitRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    exam = (await db.execute(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))).scalar_one_or_none()
    if exam is None:
        raise HTTPException(status_code=404, detail="Imtihon topilmadi")
    questions = (await db.execute(select(Question).where(Question.exam_id == exam_id).order_by(Question.question_number))).scalars().all()
    details = []
    correct = 0
    for q in questions:
        given = payload.answers.get(str(q.id))
        is_correct = given is not None and q.correct_answer is not None and given.upper() == str(q.correct_answer).upper()
        if is_correct:
            correct += 1
        details.append({
            "question_id": str(q.id), "given": given, "correct_answer": q.correct_answer,
            "is_correct": is_correct, "explanation": q.explanation,
        })
    total = len(questions)
    score = round(correct * 100 / total, 1) if total else 0.0
    attempt = ExamAttempt(exam_id=exam_id, user_id=user.id, score=score, answers=payload.answers, completed_at=datetime.now(UTC))
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)
    return ExamResult(attempt_id=attempt.id, score_percent=score, correct=correct, total=total, details=details)
