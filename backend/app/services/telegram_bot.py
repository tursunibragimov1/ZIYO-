"""Telegram bot (python-telegram-bot polling) — FastAPI bilan bitta jarayonda.

Muammo (Render logi): Uvicorn ishlaydi, lekin bot hech qachon ishga
tushmaydi — chunki start command faqat ``uvicorn backend.app.main:app``
edi va polling jarayoni alohida boshlanmasdi.

Yechim: bot shu yerda, FastAPI ``lifespan`` ichida parallel ishga
tushadi (bitta event loop, bitta DB — ``bot_service`` to'g'ridan-to'g'ri
chaqiriladi, HTTP kerak emas):

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

Shutdown: ``updater.stop() -> app.stop() -> app.shutdown()``.

Token faqat ``TELEGRAM_BOT_TOKEN`` env dan olinadi va hech qachon
logga yozilmaydi. Token yo'q bo'lsa bot o'chirilgan deb loglanadi va
veb API baribir ishlaydi (server qulab tushmaydi).
"""
import asyncio
import logging
from pathlib import Path
from uuid import UUID

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.core.config import get_settings
from app.services import bot_service
from app.services.bot_service import BotError

settings = get_settings()
logger = logging.getLogger("ziyo.telegram_bot")

_BOT_APP: Application | None = None
_LOCK_FH = None  # ochiq lock fayl handle (bitta nusxa himoyasi)
_BG_TASKS: set[asyncio.Task] = set()  # GC dan himoya


# ------------------------------------------------------------------ lock

def _acquire_lock() -> bool:
    """Bir vaqtda faqat bitta bot nusxasi (polling Conflict dan himoya)."""
    global _LOCK_FH
    try:
        import fcntl
    except ImportError:  # Windows va h.k. — locksiz davom etamiz
        return True
    try:
        path = Path(settings.BOT_LOCK_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "w")  # noqa: SIM115 - handle lock uchun ochiq qoladi
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fh.write("locked\n")
        fh.flush()
        _LOCK_FH = fh
        return True
    except (BlockingIOError, OSError) as e:
        logger.warning("Bot lock olinmadi (%s) — boshqa nusxa ishlayapti, polling boshlanmaydi", e)
        return False


def _release_lock() -> None:
    global _LOCK_FH
    if _LOCK_FH is not None:
        try:
            _LOCK_FH.close()
        except Exception:  # noqa: BLE001
            pass
        _LOCK_FH = None


# ------------------------------------------------------------------ status

def bot_status() -> dict:
    """Health endpoint uchun holat. Token qiymati HECH QACHON qaytarilmaydi."""
    running = False
    if _BOT_APP is not None:
        try:
            running = bool(_BOT_APP.updater and _BOT_APP.updater.running)
        except Exception:  # noqa: BLE001
            running = False
    return {
        "enabled": bool(settings.ENABLE_TELEGRAM_BOT),
        "configured": bool((settings.TELEGRAM_BOT_TOKEN or "").strip()),
        "running": running,
    }


# ------------------------------------------------------------------ helpers

def _tg_id(update: Update) -> int:
    return int(update.effective_user.id)


def _chunks(text: str, size: int = 4000) -> list[str]:
    text = text or ""
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


async def _send(update: Update, text: str, reply_markup=None) -> None:
    chat = update.effective_chat
    parts = _chunks(text)
    for i, part in enumerate(parts):
        await chat.send_message(
            part,
            reply_markup=reply_markup if i == len(parts) - 1 else None,
        )


# Pastki (reply) klaviatura tugmalari matni — on_text shu matnlarni taniydi.
BTN_SUBJECTS = "📖 Mening fanlarim"
BTN_TUTOR = "🧠 AI ustoz"
BTN_REFERRAL = "🎁 Referal"
BTN_PROFILE = "👤 Profil"
BTN_SETTINGS = "⚙️ Sozlamalar"
BTN_HOME = "🏠 Asosiy menyu"


def main_keyboard() -> ReplyKeyboardMarkup:
    """Asosiy menyu: yozish joyi ustidagi pastki klaviatura (resize=True)."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton(BTN_SUBJECTS), KeyboardButton(BTN_TUTOR)],
            [KeyboardButton(BTN_REFERRAL), KeyboardButton(BTN_PROFILE)],
            [KeyboardButton(BTN_SETTINGS)],
        ],
        resize_keyboard=True,
    )


def home_keyboard() -> ReplyKeyboardMarkup:
    """Ichki bo'limlar uchun: pastda faqat 'Asosiy menyu' tugmasi."""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(BTN_HOME)]],
        resize_keyboard=True,
    )


async def _send_inner(update: Update, text: str, inline_markup=None) -> None:
    """Ichki bo'lim xabari: inline tugmalar bo'lsa ular, keyin pastda 🏠 klaviatura.

    Telegram bitta xabarda ham inline, ham reply klaviaturani ko'rsatmaydi,
    shuning uchun reply klaviatura alohida xabar bilan o'rnatiladi
    (inline tugmalar oldingi xabarda bosiladigan bo'lib qoladi).
    """
    if inline_markup is None:
        await _send(update, text, reply_markup=home_keyboard())
    else:
        await _send(update, text, reply_markup=inline_markup)
        await _send(
            update,
            "🏠 Asosiy menyuga qaytish uchun pastdagi tugmani bosing.",
            reply_markup=home_keyboard(),
        )


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task


async def _watch_task(bot, chat_id: int, telegram_id: int, task_id) -> None:
    """Vazifa tugagach hujjatni Telegramga yuborish (polling bilan kutish)."""
    try:
        for _ in range(80):  # ~4 daqiqa
            await asyncio.sleep(3)
            try:
                st = await bot_service.get_task_status(telegram_id, task_id)
            except Exception:  # noqa: BLE001 - keyingi urinishda tekshiramiz
                continue
            status = str(st.get("status", "")).lower()
            if "succeeded" in status:
                try:
                    path, _fmt = await bot_service.get_document_file(
                        telegram_id, UUID(str((st.get("output_data") or {}).get("document_id")))
                    )
                except Exception as e:  # noqa: BLE001
                    logger.exception("Hujjat fayli olinmadi: %s", e)
                    await bot.send_message(chat_id, "✅ Vazifa tayyor, lekin faylni yuborib bo'lmadi. /profile orqali tekshiring.")
                    return
                with open(path, "rb") as fh:
                    await bot.send_document(chat_id=chat_id, document=fh, filename=path.name)
                return
            if "failed" in status:
                err_text = st.get('error_message') or "noma'lum xato"
                await bot.send_message(chat_id, f"❌ Xato: {err_text}")
                return
            if "waiting" in status:
                await bot.send_message(chat_id, "⏳ Bepul AI kvotasi tugadi — vazifa WAITING holatida. Kvota bo'shagach avtomatik davom etadi.")
                return
        await bot.send_message(chat_id, "⏳ Vazifa hali bajarilmoqda. Holatni /profile orqali tekshiring.")
    except Exception:  # noqa: BLE001
        logger.exception("Task kuzatuvchisi xato berdi")


async def _download_bytes(message) -> tuple[bytes, str]:
    if message.document is not None:
        f = await message.document.get_file()
        return bytes(await f.download_as_bytearray()), message.document.file_name or "file.pdf"
    if message.photo:
        f = await message.photo[-1].get_file()
        return bytes(await f.download_as_bytearray()), "photo.jpg"
    raise BotError("Fayl topilmadi. PDF yoki rasm yuboring.")


# ------------------------------------------------------------------ commands

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    ref = args[0] if args else None
    try:
        await bot_service.ensure_user(_tg_id(update), update.effective_user.username,
                                      update.effective_user.full_name, ref)
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send(
        update,
        "👋 ZIYO+ ga xush kelibsiz!\nBilim. Imkoniyat. Kelajak.\n\n"
        "Quyidagi xizmatlardan birini tanlang:",
        reply_markup=main_keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _send(
        update,
        "Yordam:\n"
        "/essay <mavzu> — referat (DOCX)\n"
        "/presentation <mavzu> — taqdimot (PPTX)\n"
        "/tutor <savol> — AI ustoz javobi\n"
        "/subjects — mening fanlarim\n"
        "/profile — profil va kreditlar\n"
        "/referral — referal havolangiz\n"
        "/credits — kredit balansi",
        reply_markup=main_keyboard(),
    )


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await bot_service.ensure_user(_tg_id(update), update.effective_user.username,
                                      update.effective_user.full_name)
        p = await bot_service.get_profile(_tg_id(update))
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send(
        update,
        f"👤 {p['full_name']}\n"
        f"💎 Kreditlar: {p['credits']} · Tarif: {p['tier']}\n"
        f"🎚 Rejim: {p['mode']} (simple/pro)\n"
        f"🎁 Referal kod: {p['referral_code']}",
        reply_markup=main_keyboard(),
    )


async def credits_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        p = await bot_service.get_profile(_tg_id(update))
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send(update, f"💎 Kreditlar: {p['credits']} · Tarif: {p['tier']}", reply_markup=main_keyboard())


async def referral_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        s = await bot_service.get_referral_stats(_tg_id(update))
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send(
        update,
        f"🎁 Referal havolangiz:\n{s['referral_link']}\n\n"
        f"Takliflar: {s['total_referrals']} · Mukofotlar: {s['completed_rewards']} · "
        f"Jami kredit: {s['total_credits_earned']}",
        reply_markup=main_keyboard(),
    )


async def subjects_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_subjects(update, context)


async def tutor_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = " ".join(context.args or []).strip()
    if not q:
        context.user_data["awaiting"] = "tutor_question"
        await _send(update, "🧠 Savolingizni yozing:")
        return
    await _answer_tutor(update, q)


async def essay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(context.args or []).strip()
    if not topic:
        context.user_data["awaiting"] = "essay_topic"
        await _send(update, "📚 Referat mavzusini yozing:")
        return
    await _start_essay(update, context, topic)


async def presentation_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(context.args or []).strip()
    if not topic:
        context.user_data["awaiting"] = "presentation_topic"
        await _send(update, "📊 Taqdimot mavzusini yozing:")
        return
    await _start_presentation(update, context, topic)


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await bot_service.is_admin(_tg_id(update)):
        await _send(update, "⛔ Bu buyruq faqat administrator uchun.")
        return
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Statistika", callback_data="admin:stats"),
         InlineKeyboardButton("👥 Foydalanuvchilar", callback_data="admin:users")],
        [InlineKeyboardButton("📋 Vazifalar", callback_data="admin:tasks"),
         InlineKeyboardButton("🧾 Audit jurnali", callback_data="admin:audit")],
    ])
    await _send_inner(update, "⚙️ Administrator paneli:", kb)


# ------------------------------------------------------------------ flows

async def _answer_tutor(update: Update, question: str) -> None:
    try:
        res = await bot_service.tutor_ask(_tg_id(update), question)
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    prefix = "🤖 AI ustoz:\n" if res.get("ai_mode") == "real" else "ℹ️ Demo rejimi (haqiqiy AI sozlanmagan):\n"
    await _send_inner(update, prefix + (res.get("answer") or ""))


async def _start_essay(update: Update, context: ContextTypes.DEFAULT_TYPE, topic: str) -> None:
    try:
        task_id = await bot_service.create_essay(_tg_id(update), topic)
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send_inner(update, "📝 Referat tayyorlanmoqda... Tayyor bo'lgach faylni shu yerga yuboraman.")
    _spawn(_watch_task(context.bot, update.effective_chat.id, _tg_id(update), task_id))


async def _start_presentation(update: Update, context: ContextTypes.DEFAULT_TYPE, topic: str) -> None:
    try:
        task_id = await bot_service.create_presentation(_tg_id(update), topic)
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    await _send_inner(update, "📊 Taqdimot tayyorlanmoqda... Tayyor bo'lgach faylni shu yerga yuboraman.")
    _spawn(_watch_task(context.bot, update.effective_chat.id, _tg_id(update), task_id))


async def _show_subjects(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        subjects = await bot_service.list_subjects(_tg_id(update))
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    rows = [[InlineKeyboardButton(f"📖 {s['name']} ({s['materials_count']} fayl)",
                                   callback_data=f"subject:{s['id']}")] for s in subjects]
    rows.append([InlineKeyboardButton("➕ Yangi fan yaratish", callback_data="subject_new")])
    await _send_inner(update, "📖 Mening fanlarim:", InlineKeyboardMarkup(rows))


def _subject_keyboard(subject_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 Materiallar bo'yicha savol", callback_data=f"subject_chat:{subject_id}")],
        [InlineKeyboardButton("📝 Konspekt tayyorlash", callback_data=f"subject_summary:{subject_id}")],
        [InlineKeyboardButton("⬆️ Material yuklash (PDF)", callback_data=f"subject_upload:{subject_id}")],
        [InlineKeyboardButton("📂 Materiallar ro'yxati", callback_data=f"subject_materials:{subject_id}")],
        [InlineKeyboardButton("🗑 Fanni o'chirish", callback_data=f"subject_delete:{subject_id}")],
        [InlineKeyboardButton("⬅️ Fanlar ro'yxati", callback_data="menu:subjects")],
        [InlineKeyboardButton(BTN_HOME, callback_data="menu:home")],
    ])


async def _send_exam_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    exam = context.user_data.get("exam") or {}
    questions = exam.get("questions") or []
    idx = exam.get("idx", 0)
    if idx >= len(questions):
        await _finish_exam(update, context)
        return
    q = questions[idx]
    options = q.get("options") or []
    text = f"📝 Savol {idx + 1}/{len(questions)}\n{q['question_text']}"
    if options:
        rows = []
        for i, opt in enumerate(options):
            letter = opt[0].upper() if opt and opt[0].isalpha() else chr(65 + i)
            rows.append([InlineKeyboardButton(opt[:60], callback_data=f"exam_answer:{letter}")])
        await _send(update, text, reply_markup=InlineKeyboardMarkup(rows))
    else:
        context.user_data["awaiting"] = "exam_text_answer"
        await _send_inner(update, text + "\n\nJavobingizni matn qilib yozing:")


async def _finish_exam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    exam = context.user_data.pop("exam", {}) or {}
    answers = exam.get("answers") or {}
    try:
        res = await bot_service.submit_exam_answers(_tg_id(update), UUID(exam["exam_id"]), answers)
    except BotError as e:
        await _send(update, f"⚠️ {e}")
        return
    lines = [f"🏁 Test yakunlandi!\nNatija: {res['score_percent']}% ({res['correct']}/{res['total']} to'g'ri)"]
    for d in res["details"]:
        if not d["is_correct"]:
            correct_text = d.get('correct_answer') or "faylda ko'rsatilmagan"
            lines.append(
                f"\n❌ Noto'g'ri: {d.get('given') or '—'}"
                f"\n✅ To'g'ri javob: {correct_text}"
                + (f"\n💡 {d['explanation']}" if d.get("explanation") else "")
            )
    await _send(update, "\n".join(lines), reply_markup=main_keyboard())


# ------------------------------------------------------------------ text / files

async def _show_main_menu(update: Update, text: str = "Quyidagi xizmatlardan birini tanlang:") -> None:
    await _send(update, text, reply_markup=main_keyboard())


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.effective_message.text or "").strip()
    # Pastki klaviatura tugmalari matni — awaiting dan oldin tekshiriladi,
    # aks holda tugma bosilishi kutilayotgan javob sifatida yutilib ketadi.
    if text == BTN_HOME:
        context.user_data.pop("awaiting", None)
        context.user_data.pop("subject_id", None)
        await _show_main_menu(update)
        return
    if text == BTN_SUBJECTS:
        context.user_data.pop("awaiting", None)
        await _show_subjects(update, context)
        return
    if text == BTN_TUTOR:
        context.user_data["awaiting"] = "tutor_question"
        await _send_inner(update, "🧠 Savolingizni yozing:")
        return
    if text == BTN_REFERRAL:
        context.user_data.pop("awaiting", None)
        await referral_cmd(update, context)
        return
    if text == BTN_PROFILE:
        context.user_data.pop("awaiting", None)
        await profile_cmd(update, context)
        return
    if text == BTN_SETTINGS:
        context.user_data.pop("awaiting", None)
        await _show_settings(update)
        return
    awaiting = context.user_data.pop("awaiting", None)
    tg = _tg_id(update)
    try:
        if awaiting == "essay_topic":
            await _start_essay(update, context, text)
        elif awaiting == "presentation_topic":
            await _start_presentation(update, context, text)
        elif awaiting == "tutor_question":
            await _answer_tutor(update, text)
        elif awaiting == "subject_name":
            res = await bot_service.create_subject(tg, text)
            await _send_inner(update, f"✅ Fan yaratildi: {res['name']}\nEndi material yuklang:",
                              _subject_keyboard(res["id"]))
        elif awaiting == "subject_chat":
            sid = context.user_data.pop("subject_id", None)
            if not sid:
                await _send(update, "Avval fanni tanlang (📖 Mening fanlarim).")
                return
            res = await bot_service.subject_chat(tg, UUID(sid), text)
            src = ""
            if res.get("sources"):
                src = "\n\n📄 Manbalar:\n" + "\n".join(
                    f"• {s['title']}, {s['page'] or '?'}-sahifa" for s in res["sources"]
                )
            await _send_inner(update, res["answer"] + src)
        elif awaiting == "promo_code":
            msg = await bot_service.apply_promo(tg, text)
            await _send_inner(update, f"🎉 {msg}")
        elif awaiting == "exam_text_answer":
            exam = context.user_data.get("exam") or {}
            questions = exam.get("questions") or []
            idx = exam.get("idx", 0)
            if idx < len(questions):
                exam.setdefault("answers", {})[questions[idx]["id"]] = text
                exam["idx"] = idx + 1
                await _send_exam_question(update, context)
        else:
            await _show_main_menu(update)
    except BotError as e:
        await _send(update, f"⚠️ {e}")


async def on_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    awaiting = context.user_data.get("awaiting")
    tg = _tg_id(update)
    try:
        content, filename = await _download_bytes(update.effective_message)
        if awaiting == "exam_file":
            context.user_data.pop("awaiting", None)
            res = await bot_service.process_exam_file(tg, filename, content)
            questions = await bot_service.get_exam_questions(tg, UUID(res["id"]))
            if not questions:
                await _send(update, "⚠️ Fayldan savollar ajratib bo'lmadi. Matnli PDF yuboring yoki savollarni qo'lda tekshiring.")
                return
            context.user_data["exam"] = {"exam_id": res["id"], "questions": questions, "idx": 0, "answers": {}}
            await _send(update, f"✅ {res['total_questions']} ta savol ajratildi. Test boshlanadi!")
            await _send_exam_question(update, context)
        elif awaiting == "upload_material":
            sid = context.user_data.pop("subject_id", None)
            context.user_data.pop("awaiting", None)
            if not sid:
                await _send(update, "Avval fanni tanlang (📖 Mening fanlarim).")
                return
            res = await bot_service.upload_material(tg, UUID(sid), filename, content)
            await _send(update, f"✅ Material yuklandi: {res['title']} ({res['page_count']} sahifa)")
        else:
            await _send(update, "Avval menyudan xizmatni tanlang: 📝 Imtihon (fayl yuborish) yoki 📖 Mening fanlarim → Material yuklash.")
    except BotError as e:
        await _send(update, f"⚠️ {e}")


# ------------------------------------------------------------------ callbacks

async def _show_settings(update: Update) -> None:
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🎚 Oddiy rejim", callback_data="mode:simple"),
         InlineKeyboardButton("🎓 Professional rejim", callback_data="mode:pro")],
        [InlineKeyboardButton("🎁 Promo-kod ishlatish", callback_data="promo")],
        [InlineKeyboardButton("🗑 Ma'lumotlarimni o'chirish", callback_data="delete_data")],
    ])
    await _send_inner(update, "⚙️ Sozlamalar:", kb)


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    tg = _tg_id(update)
    chat_update = update  # _send effective_chat orqali ishlaydi

    async def reply(text: str, kb=None):
        # Inline tugmalar bo'lsa — ichki bo'lim (🏠 pastda), bo'lmasa asosiy menyu.
        if kb is None:
            await _send(chat_update, text, reply_markup=main_keyboard())
        else:
            await _send_inner(chat_update, text, kb)

    try:
        if data.startswith("menu:"):
            section = data.split(":", 1)[1]
            if section == "essay":
                context.user_data["awaiting"] = "essay_topic"
                await reply("📚 Referat mavzusini yozing:")
            elif section == "presentation":
                context.user_data["awaiting"] = "presentation_topic"
                await reply("📊 Taqdimot mavzusini yozing:")
            elif section == "tutor":
                context.user_data["awaiting"] = "tutor_question"
                await reply("🧠 Savolingizni yozing:")
            elif section == "exam":
                context.user_data["awaiting"] = "exam_file"
                await reply("📝 Imtihon faylini yuboring (PDF yoki rasm). Savollar OCR orqali ajratiladi:")
            elif section == "subjects":
                await _show_subjects(update, context)
            elif section == "referral":
                await referral_cmd(update, context)
            elif section == "profile":
                await profile_cmd(update, context)
            elif section == "settings":
                await _show_settings(update)
            elif section == "home":
                context.user_data.pop("awaiting", None)
                context.user_data.pop("subject_id", None)
                await _show_main_menu(update)
            return

        if data.startswith("mode:"):
            mode = data.split(":", 1)[1]
            await bot_service.set_mode(tg, mode)
            await reply(f"✅ Rejim o'rnatildi: {mode}")
            return

        if data == "promo":
            context.user_data["awaiting"] = "promo_code"
            await reply("🎁 Promo-kodni yozing:")
            return

        if data == "delete_data":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Ha, o'chirish", callback_data="delete_data_confirm")],
                [InlineKeyboardButton("⬅️ Bekor qilish", callback_data="menu:settings")],
            ])
            await reply("⚠️ Barcha ma'lumotlaringiz va fayllaringiz o'chiriladi. Tasdiqlaysizmi?", kb)
            return
        if data == "delete_data_confirm":
            await bot_service.delete_user_data(tg)
            await reply("🗑 Ma'lumotlaringiz o'chirildi. Qayta boshlash uchun /start bosing.")
            return

        if data == "subject_new":
            context.user_data["awaiting"] = "subject_name"
            await reply("📖 Yangi fan nomini yozing:")
            return

        if data.startswith("subject:"):
            sid = data.split(":", 1)[1]
            await reply("📖 Fan:", _subject_keyboard(sid))
            return

        if data.startswith("subject_chat:"):
            sid = data.split(":", 1)[1]
            context.user_data["awaiting"] = "subject_chat"
            context.user_data["subject_id"] = sid
            await reply("💬 Savolingizni yozing (faqat shu fan materiallari asosida javob beriladi):")
            return

        if data.startswith("subject_summary:"):
            sid = data.split(":", 1)[1]
            res = await bot_service.subject_summary(tg, UUID(sid))
            prefix = "" if res.get("ai_mode") == "real" else "ℹ️ Demo rejimi:\n"
            await reply(prefix + res["answer"])
            return

        if data.startswith("subject_upload:"):
            sid = data.split(":", 1)[1]
            context.user_data["awaiting"] = "upload_material"
            context.user_data["subject_id"] = sid
            await reply("⬆️ PDF/ma'ruza faylini yuboring:")
            return

        if data.startswith("subject_materials:"):
            sid = data.split(":", 1)[1]
            mats = await bot_service.list_materials(tg, UUID(sid))
            text = "📂 Materiallar:\n" + ("\n".join(f"• {m['title']} ({m['page_count']} sahifa)" for m in mats) or "Hali material yo'q.")
            await reply(text, _subject_keyboard(sid))
            return

        if data.startswith("subject_delete_confirm:"):
            sid = data.split(":", 1)[1]
            await bot_service.delete_subject(tg, UUID(sid))
            await reply("🗑 Fan o'chirildi.")
            return

        if data.startswith("subject_delete:"):
            sid = data.split(":", 1)[1]
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Ha, o'chirish", callback_data=f"subject_delete_confirm:{sid}")],
                [InlineKeyboardButton("⬅️ Bekor qilish", callback_data=f"subject:{sid}")],
            ])
            await reply("⚠️ Fanni va barcha materiallarini o'chirishni tasdiqlaysizmi?", kb)
            return

        if data.startswith("exam_answer:"):
            letter = data.split(":", 1)[1]
            exam = context.user_data.get("exam") or {}
            questions = exam.get("questions") or []
            idx = exam.get("idx", 0)
            if idx >= len(questions):
                return
            q = questions[idx]
            exam.setdefault("answers", {})[q["id"]] = letter
            exam["idx"] = idx + 1
            correct = q.get("correct_answer")
            if correct:
                fb = "✅ To'g'ri!" if letter.upper() == str(correct).upper() else f"❌ Noto'g'ri. To'g'ri javob: {correct}"
            else:
                fb = "ℹ️ Bu savolning to'g'ri javobi faylda ko'rsatilmagan."
            if q.get("explanation"):
                fb += f"\n💡 {q['explanation']}"
            await reply(fb)
            await _send_exam_question(update, context)
            return

        if data.startswith("admin:"):
            if not await bot_service.is_admin(tg):
                await reply("⛔ Faqat administrator uchun.")
                return
            section = data.split(":", 1)[1]
            if section == "stats":
                s = await bot_service.admin_stats(tg)
                providers = ", ".join(
                    f"{p['provider']}({'real' if p['ai_mode'] == 'real' and p['configured'] else p['ai_mode']})"
                    for p in s["ai_providers"]
                )
                await reply(
                    f"📊 Statistika:\nFoydalanuvchilar: {s['total_users']} (faol: {s['active_users']}, premium: {s['premium_users']})\n"
                    f"Vazifalar: {s['total_tasks']} (xato: {s['failed_tasks']})\n"
                    f"Referal mukofotlari: {s['completed_referral_rewards']}\n"
                    f"OCR: {'bor' if s['ocr_available'] else 'yo‘q'}\nAI: {providers}"
                )
            elif section == "users":
                users = await bot_service.admin_list_users(tg, limit=15)
                await reply("👥 Oxirgi foydalanuvchilar:\n" + "\n".join(
                    f"• {u['full_name']} (tg:{u['telegram_id']}) — {u['credits']} kredit, {u['tier']}" for u in users
                ) or "Yo'q")
            elif section == "tasks":
                tasks = await bot_service.admin_list_tasks(tg, limit=15)
                await reply("📋 Oxirgi vazifalar:\n" + "\n".join(
                    f"• {t['status']} retry={t['retry_count']} {t.get('error_message') or ''}" for t in tasks
                ) or "Yo'q")
            elif section == "audit":
                rows = await bot_service.admin_list_audit(tg, limit=15)
                await reply("🧾 Audit jurnali:\n" + "\n".join(
                    f"• {r['action']} → {r['target_type']}:{r['target_id']}" for r in rows
                ) or "Yo'q")
            return
    except BotError as e:
        await reply(f"⚠️ {e}")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Telegram API / handler xatolarini logga yozish (token logga tushmaydi)."""
    logger.exception("Telegram handler xatosi", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat is not None:
        try:
            await update.effective_chat.send_message(
                "⚠️ Kutilmagan xato yuz berdi. Iltimos, keyinroq qayta urinib ko'ring."
            )
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ lifecycle

def build_application(token: str) -> Application:
    """Application yaratish (initialize qilinmagan). Handlerlar shu yerda."""
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("credits", credits_cmd))
    app.add_handler(CommandHandler("referral", referral_cmd))
    app.add_handler(CommandHandler("subjects", subjects_cmd))
    app.add_handler(CommandHandler("tutor", tutor_cmd))
    app.add_handler(CommandHandler("essay", essay_cmd))
    app.add_handler(CommandHandler("presentation", presentation_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.Document.ALL | filters.PHOTO, on_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(error_handler)
    return app


async def _shutdown_app(app: Application) -> None:
    try:
        if app.updater is not None and app.updater.running:
            await app.updater.stop()
    except Exception:  # noqa: BLE001
        logger.exception("Updater to'xtatishda xato")
    try:
        await app.stop()
    except Exception:  # noqa: BLE001
        logger.exception("Application.stop da xato")
    try:
        await app.shutdown()
    except Exception:  # noqa: BLE001
        logger.exception("Application.shutdown da xato")


async def start_telegram_bot() -> Application | None:
    """Pollingni boshlash: initialize -> start -> start_polling.

    Xato bo'lsa None qaytaradi va FastAPI ishini to'xtatmaydi.
    Token mavjudligi tekshiriladi, qiymati logga yozilmaydi.
    """
    global _BOT_APP
    if not settings.ENABLE_TELEGRAM_BOT:
        logger.info("Telegram bot o'chirilgan (ENABLE_TELEGRAM_BOT=false)")
        return None
    token = (settings.TELEGRAM_BOT_TOKEN or "").strip()
    if not token:
        logger.warning(
            "TELEGRAM_BOT_TOKEN yo'q — Telegram bot ishga tushmadi (faqat veb API ishlaydi). "
            "Hosting Environment Variables ga TELEGRAM_BOT_TOKEN qo'shing."
        )
        return None
    if _BOT_APP is not None:
        logger.warning("Telegram bot allaqachon ishga tushirilgan")
        return _BOT_APP
    if not _acquire_lock():
        return None

    app = build_application(token)
    try:
        await app.initialize()
        await app.start()
        await app.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=Update.ALL_TYPES,
        )
        try:
            me = await app.bot.get_me()
            logger.info("Telegram bot polling boshlandi: @%s", me.username)
        except Exception:  # noqa: BLE001 - polling allaqachon ketmoqda
            logger.warning("Bot polling boshlandi (get_me tekshiruvi o'tmadi, tarmoqqa qarang)")
        _BOT_APP = app
        return app
    except Exception:  # noqa: BLE001 - token/API xatosi serverni yiqitmasin
        logger.exception(
            "Telegram bot ishga tushmadi — TELEGRAM_BOT_TOKEN to'g'riligini va "
            "Telegram API ga ulanishni tekshiring (token logga yozilmaydi)"
        )
        await _shutdown_app(app)
        _release_lock()
        return None


async def stop_telegram_bot(app: Application | None = None) -> None:
    """Shutdown: updater.stop -> app.stop -> app.shutdown + lock bo'shatish."""
    global _BOT_APP
    target = app or _BOT_APP
    if target is not None:
        await _shutdown_app(target)
    if _BOT_APP is target:
        _BOT_APP = None
    _release_lock()
    logger.info("Telegram bot to'xtatildi")


async def run_standalone() -> None:
    """Alohida jarayon sifatida ishlatish (telegram-bot/ hosting uchun)."""
    app = await start_telegram_bot()
    if app is None:
        raise SystemExit(
            "Bot ishga tushmadi: TELEGRAM_BOT_TOKEN ni tekshiring "
            "(yoki ENABLE_TELEGRAM_BOT=true qiling)."
        )
    try:
        await asyncio.Event().wait()
    except asyncio.CancelledError:
        pass
    finally:
        await stop_telegram_bot(app)


def main() -> None:
    asyncio.run(run_standalone())


if __name__ == "__main__":
    main()
