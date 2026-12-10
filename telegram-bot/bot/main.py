"""ZIYO+ Telegram bot — Bilim. Imkoniyat. Kelajak.

Commands: /start [referral_code], /help, /profile, /credits, /referral,
/tutor <savol>, /essay <mavzu>, /presentation <mavzu>
All logic lives in the backend; the bot is a thin Telegram shell.
"""
import asyncio
import logging
import os

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from bot.api_client import BackendClient

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ziyo.bot")

client = BackendClient()
WEB_APP_URL = os.getenv("WEB_APP_URL", "")


def main_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📝 Referat", callback_data="essay"),
         InlineKeyboardButton("📊 Taqdimot", callback_data="presentation")],
        [InlineKeyboardButton("🎓 AI ustoz", callback_data="tutor"),
         InlineKeyboardButton("👤 Profil", callback_data="profile")],
        [InlineKeyboardButton("🎁 Referal", callback_data="referral"),
         InlineKeyboardButton("💎 Kreditlar", callback_data="credits")],
    ]
    if WEB_APP_URL:
        rows.append([InlineKeyboardButton("🌐 Veb-ilova", web_app={"url": WEB_APP_URL})])
    return InlineKeyboardMarkup(rows)


async def _ensure(update: Update, referral_code: str | None = None):
    u = update.effective_user
    return await client.ensure_user(u.id, u.username, u.full_name, referral_code)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args or []
    ref = args[0] if args else None
    try:
        await _ensure(update, ref)
    except Exception as e:
        logger.exception("ensure_user failed")
        await update.message.reply_text(f"⚠️ Backendga ulanib bo'lmadi: {e}\nKeyinroq /start ni qayta bosing.")
        return
    await update.message.reply_text(
        "👋 ZIYO+ ga xush kelibsiz!\nBilim. Imkoniyat. Kelajak.\n\n"
        "Quyidagi xizmatlardan foydalaning yoki buyruq yozing:\n"
        "/essay <mavzu> — referat tayyorlash\n"
        "/presentation <mavzu> — taqdimot tayyorlash\n"
        "/tutor <savol> — AI ustozga savol\n"
        "/profile — profilingiz\n/referral — referal havolangiz",
        reply_markup=main_keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Yordam:\n/essay Mavzu — referat (DOCX)\n/presentation Mavzu — taqdimot (PPTX)\n"
        "/tutor Savol — AI ustoz javobi\n/profile — profil va kreditlar\n/referral — do'stlarni taklif qiling",
        reply_markup=main_keyboard(),
    )


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await _ensure(update)
        me = await client.me(update.effective_user.id)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    await update.message.reply_text(
        f"👤 {me.get('full_name')}\n📧 {me.get('email')}\n"
        f"💎 Kreditlar: {me.get('credits')} · Tarif: {me.get('tier')}\n"
        f"🎁 Referal kod: {me.get('referral_code')}",
        reply_markup=main_keyboard(),
    )


async def credits_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await _ensure(update)
        c = await client.credits(update.effective_user.id)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    await update.message.reply_text(f"💎 Kreditlar: {c.get('credits')} · Tarif: {c.get('tier')} · Premium faol: {c.get('is_premium_active')}")


async def referral_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await _ensure(update)
        s = await client.referral_stats(update.effective_user.id)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    await update.message.reply_text(
        f"🎁 Referal havolangiz:\n{s.get('referral_link')}\n\n"
        f"Takliflar: {s.get('total_referrals')} · Mukofotlar: {s.get('completed_rewards')} · "
        f"Jami kredit: {s.get('total_credits_earned')}",
        reply_markup=main_keyboard(),
    )


async def _wait_and_send_file(update: Update, telegram_id: int, task_id: str, kind: str):
    for _ in range(60):
        await asyncio.sleep(3)
        try:
            st = await client.task_status(telegram_id, task_id)
        except Exception:
            continue
        status = str(st.get("status", "")).lower()
        if "succeeded" in status:
            doc_id = (st.get("output_data") or {}).get("document_id") if isinstance(st.get("output_data"), dict) else None
            # task_status schema doesn't expose output_data; fetch via documents list fallback is in backend.
            await update.message.reply_text("✅ Tayyor! Faylni veb-ilovadan yuklab oling yoki /profile orqali tekshiring.")
            return
        if "failed" in status:
            await update.message.reply_text(f"❌ Xato: {st.get('error_message') or 'noma'lum'}")
            return
        if "waiting" in status:
            await update.message.reply_text("⏳ Bepul AI kvotasi tugadi, vazifa navbatda (WAITING). Birozdan keyin qayta urinib ko'ring.")
            return
    await update.message.reply_text("⏳ Vazifa hali bajarilmoqda. /profile orqali holatni tekshiring.")


async def essay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(context.args or []).strip()
    if not topic:
        await update.message.reply_text("Mavzuni yozing: /essay <mavzu>")
        return
    try:
        await _ensure(update)
        task = await client.essay(update.effective_user.id, topic)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    await update.message.reply_text("📝 Referat tayyorlanmoqda...")
    asyncio.create_task(_wait_and_send_file(update, update.effective_user.id, task["id"], "essay"))


async def presentation_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    topic = " ".join(context.args or []).strip()
    if not topic:
        await update.message.reply_text("Mavzuni yozing: /presentation <mavzu>")
        return
    try:
        await _ensure(update)
        task = await client.presentation(update.effective_user.id, topic)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    await update.message.reply_text("📊 Taqdimot tayyorlanmoqda...")
    asyncio.create_task(_wait_and_send_file(update, update.effective_user.id, task["id"], "presentation"))


async def tutor_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    question = " ".join(context.args or []).strip()
    if not question:
        await update.message.reply_text("Savolingizni yozing: /tutor <savol>")
        return
    try:
        await _ensure(update)
        res = await client.tutor_ask(update.effective_user.id, question)
    except Exception as e:
        await update.message.reply_text(f"⚠️ Xato: {e}")
        return
    mode = res.get("ai_mode", "")
    prefix = "🤖 AI ustoz:\n" if mode == "real" else "ℹ️ Demo rejimi (haqiqiy AI sozlanmagan):\n"
    await update.message.reply_text(prefix + (res.get("answer") or "")[:4000])


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    fake = Update(update_id=update.update_id, message=q.message)
    fake._effective_user = q.from_user  # type: ignore[attr-defined]
    if data == "profile":
        await profile_cmd(fake, context)
    elif data == "credits":
        await credits_cmd(fake, context)
    elif data == "referral":
        await referral_cmd(fake, context)
    elif data == "essay":
        await q.message.reply_text("📝 Mavzuni yozing: /essay <mavzu>")
    elif data == "presentation":
        await q.message.reply_text("📊 Mavzuni yozing: /presentation <mavzu>")
    elif data == "tutor":
        await q.message.reply_text("🎓 Savolingizni yozing: /tutor <savol>")


def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN .env da yo'q. telegram-bot/.env.example ga qarang.")
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("credits", credits_cmd))
    app.add_handler(CommandHandler("referral", referral_cmd))
    app.add_handler(CommandHandler("essay", essay_cmd))
    app.add_handler(CommandHandler("presentation", presentation_cmd))
    app.add_handler(CommandHandler("tutor", tutor_cmd))
    from telegram.ext import CallbackQueryHandler
    app.add_handler(CallbackQueryHandler(on_callback))
    logger.info("ZIYO+ bot ishga tushdi")
    app.run_polling()


if __name__ == "__main__":
    main()
