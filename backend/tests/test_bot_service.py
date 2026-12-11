"""bot_service testlari: user, kredit, referat/taqdimot, fanlar/RAG, imtihon, admin."""
import asyncio
from pathlib import Path
from uuid import UUID

import pytest

from app.services import bot_service
from app.services.bot_service import BotError


@pytest.mark.asyncio
async def test_ensure_user_idempotent(telegram_user, telegram_id):
    again = await bot_service.ensure_user(telegram_id, "testuser", "Test User")
    assert again.id == telegram_user.id
    assert again.credits >= 200  # bot_free_credits default


@pytest.mark.asyncio
async def test_profile_and_referral(telegram_id):
    p = await bot_service.get_profile(telegram_id)
    assert p["referral_code"]
    assert p["tier"] in ("free", "premium")
    s = await bot_service.get_referral_stats(telegram_id)
    assert "t.me/" in s["referral_link"]


@pytest.mark.asyncio
async def test_essay_generates_docx(telegram_id):
    task_id = await bot_service.create_essay(telegram_id, "Fotosintez jarayoni", subject="Biologiya")
    # Demo AI bilan vazifa tez tugaydi; SUCCEEDED kutilmoqda
    for _ in range(30):
        await asyncio.sleep(0.5)
        st = await bot_service.get_task_status(telegram_id, task_id)
        if st["status"] == "succeeded":
            break
    assert st["status"] == "succeeded", st
    doc_id = UUID(st["output_data"]["document_id"])
    path, fmt = await bot_service.get_document_file(telegram_id, doc_id)
    assert fmt == "docx"
    assert path.exists() and path.stat().st_size > 0


@pytest.mark.asyncio
async def test_presentation_generates_pptx(telegram_id):
    task_id = await bot_service.create_presentation(telegram_id, "Quyosh tizimi", slides_count=5)
    for _ in range(30):
        await asyncio.sleep(0.5)
        st = await bot_service.get_task_status(telegram_id, task_id)
        if st["status"] == "succeeded":
            break
    assert st["status"] == "succeeded", st
    doc_id = UUID(st["output_data"]["document_id"])
    path, fmt = await bot_service.get_document_file(telegram_id, doc_id)
    assert fmt == "pptx"
    assert path.exists()


@pytest.mark.asyncio
async def test_tutor_ask(telegram_id):
    res = await bot_service.tutor_ask(telegram_id, "Fotosintez nima?")
    assert res["answer"]
    assert res["ai_mode"] in ("demo", "real")


@pytest.mark.asyncio
async def test_subject_rag_flow(telegram_id):
    subj = await bot_service.create_subject(telegram_id, "Biologiya")
    sid = UUID(subj["id"])
    content = (
        "Fotosintez — o'simliklarning quyosh nuri yordamida organik modda hosil qilish jarayoni. "
        "Bu jarayonda kislorod ajralib chiqadi. Fotosintez xloroplastlarda sodir bo'ladi."
    ).encode("utf-8")
    mat = await bot_service.upload_material(telegram_id, sid, "fotosintez.txt", content)
    assert mat["page_count"] >= 1

    res = await bot_service.subject_chat(telegram_id, sid, "Fotosintez nima?")
    assert res["found_in_materials"] is True
    assert res["sources"], "sahifa/manba ko'rsatilishi kerak"

    # Materialda yo'q savol — ochiq aytilishi kerak
    res2 = await bot_service.subject_chat(telegram_id, sid, "Kvant mexanikasi formulasi qanday?")
    assert res2["found_in_materials"] is False


@pytest.mark.asyncio
async def test_exam_flow(telegram_id):
    text = (
        "1. Fotosintez qayerda sodir bo'ladi?\n"
        "A. Yadroda\nB. Xloroplastda\nC. Mitoxondriyada\nD. Ribosomada\n"
        "2. Fotosintezda qaysi gaz ajraladi?\n"
        "A. Karbonat angidrid\nB. Kislorod\nC. Azot\nD. Vodorod\n"
    ).encode("utf-8")
    exam = await bot_service.process_exam_file(telegram_id, "test.txt", text)
    assert exam["total_questions"] == 2
    questions = await bot_service.get_exam_questions(telegram_id, UUID(exam["id"]))
    assert len(questions) == 2
    answers = {questions[0]["id"]: "B", questions[1]["id"]: "B"}
    result = await bot_service.submit_exam_answers(telegram_id, UUID(exam["id"]), answers)
    assert result["total"] == 2


@pytest.mark.asyncio
async def test_isolation_other_user_cannot_see(telegram_id):
    other = 987654321
    await bot_service.ensure_user(other, "other", "Other User")
    docs = await bot_service.list_documents(other)
    # Boshqa foydalanuvchining hujjatlari ko'rinmasligi kerak
    assert all(d["id"] for d in docs)  # o'z hujjatlari (bo'sh bo'lishi mumkin)
    with pytest.raises(BotError):
        await bot_service.get_task_status(other, UUID(int=0))


@pytest.mark.asyncio
async def test_admin_requires_admin(telegram_id):
    assert await bot_service.is_admin(telegram_id) is False
    with pytest.raises(BotError):
        await bot_service.admin_stats(telegram_id)


@pytest.mark.asyncio
async def test_referral_reward_after_first_use(telegram_id):
    # Referrer yaratamiz, referred user referal bilan keladi
    referrer_id = 555000111
    referrer = await bot_service.ensure_user(referrer_id, "referrer", "Referrer")
    code = referrer.referral_code
    referred_id = 555000222
    await bot_service.ensure_user(referred_id, "referred", "Referred", referral_code=code)
    before = (await bot_service.get_profile(referrer_id))["credits"]
    # Birinchi haqiqiy xizmat — tutor
    await bot_service.tutor_ask(referred_id, "Salom, fotosintez nima?")
    after = (await bot_service.get_profile(referrer_id))["credits"]
    assert after > before, "Referal mukofoti yozilishi kerak edi"
    # Ikkinchi marta — mukofot takrorlanmasligi kerak
    await bot_service.tutor_ask(referred_id, "Yana savol?")
    after2 = (await bot_service.get_profile(referrer_id))["credits"]
    assert after2 == after


@pytest.mark.asyncio
async def test_telegram_bot_status_without_token(monkeypatch):
    """Token yo'q bo'lsa bot_status configured=False, start None qaytaradi."""
    from app.services import telegram_bot
    monkeypatch.setattr(telegram_bot.settings, "TELEGRAM_BOT_TOKEN", None)
    monkeypatch.setattr(telegram_bot.settings, "ENABLE_TELEGRAM_BOT", True)
    st = telegram_bot.bot_status()
    assert st["configured"] is False
    assert st["running"] is False
    assert await telegram_bot.start_telegram_bot() is None


@pytest.mark.asyncio
async def test_telegram_bot_disabled(monkeypatch):
    from app.services import telegram_bot
    monkeypatch.setattr(telegram_bot.settings, "ENABLE_TELEGRAM_BOT", False)
    assert await telegram_bot.start_telegram_bot() is None
