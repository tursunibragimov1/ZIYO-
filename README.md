# ZIYO-
ZIYO+ — Talabalar uchun sun’iy intellekt platformasi. Shior: Bilim. Imkoniyat. Kelajak.

## Arxitektura (bitta jarayon)

- **FastAPI** (`backend/app/main.py`, `app`) — veb API + `/health`.
- **Telegram bot** (`backend/app/services/telegram_bot.py`) — FastAPI `lifespan`
  ichida parallel polling: `initialize() → start() → start_polling()`.
  Shutdown: `updater.stop() → app.stop() → app.shutdown()`.
  Bot `bot_service` ni to'g'ridan-to'g'ri chaqiradi (HTTP kerak emas),
  bitta DB, bitta foydalanuvchi tizimi.
- Alohida bot jarayoni ham mumkin: `telegram-bot/bot/main.py` (shu modulga delegatsiya).

## Render deploy

- **Root Directory:** repo root (empty) — `render.yaml` blueprint uses this; `backend/` also works (see Start)
- **Python:** `3.12.8` — `.python-version` (repo root va `backend/`) pinlaydi; Render Environment da ham `PYTHON_VERSION=3.12.8` qo'ying.
- **Build:** `pip install -r requirements.txt` (root fayl `backend/requirements.txt` ga yo'naltiradi; faqat production paketlar, hammasi `==` pinlangan; test/dev vositalar `backend/requirements-dev.txt` da)
- **Start:** `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT` (FastAPI ilovasi `backend/app/main.py` dagi `app` o'zgaruvchisi). Muqobil: Root Directory = `backend` bo'lsa `uvicorn app.main:app ...`, repo rootdan `uvicorn main:app ...` (root `main.py` shim) ham ishlaydi.
- **Env:** `.env.example` dagi o'zgaruvchilarni Render Environment bo'limiga kiriting (`DATABASE_URL`, `SECRET_KEY`, `TELEGRAM_BOT_TOKEN` va h.k.).
- Wheel/build xatosi chiqsa: **Clear build cache & deploy** qiling.

### Telegram bot ishga tushishi (muhim)

Bot alohida start command bilan emas, FastAPI jarayonining o'zida
`lifespan` orqali boshlanadi. Shuning uchun:

1. Render **Environment Variables** ga `TELEGRAM_BOT_TOKEN` kiriting
   (BotFather tokeni; qiymat logga hech qachon yozilmaydi).
2. `ENABLE_TELEGRAM_BOT=true` (standart) — bot polling boshlanadi.
3. Logda `Telegram bot polling boshlandi: @<bot>` yozuvini tekshiring.
4. `GET /health` javobidagi `telegram_bot: {configured, running}` ni tekshiring.
5. Botga `/start` yuboring — javob kelishi kerak.

Token yo'q bo'lsa veb API baribir ishlaydi, logda ogohlantirish chiqadi.
Bitta token bilan ikkita nusxa polling qilsa Telegram `Conflict` beradi —
bot lock fayl (`BOT_LOCK_FILE`) bilan himoyalangan.

### Pillow wheel xatosi (Render)

Render'da pillow o'rnatilayotganda build wheel xatoligi chiqyapti. Sabab: eski pillow versiyalari yangi Python uchun wheelga ega emas, Render esa yangi servisda Python 3.13/3.14 ni standart qiladi — pip manbadan build qilishga urinib xato beradi. Yechim: Python `3.12.8` ga pinlandi va `backend/requirements.txt` da `pillow==11.1.0` (Python 3.12 uchun tayyor wheel bor) yozildi. `PIL.Image.open` API o'zgarmagan, kodga tegish shart emas.

## Mahalliy ishga tushirish

```bash
cd backend
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp ../.env.example .env   # TELEGRAM_BOT_TOKEN va SECRET_KEY ni to'ldiring
uvicorn app.main:app --reload --port 8000
```

Bot alohida jarayonda (ixtiyoriy):

```bash
cd telegram-bot
pip install -r requirements.txt
python -m bot.main   # yoki repo rootdan: python telegram-bot/bot/main.py
```

## Testlar

```bash
cd backend
pip install -r requirements-dev.txt
pytest tests/ -q
```

Testlar vaqtinchalik SQLite bazada ishlaydi, bot polling o'chirilgan
(`ENABLE_TELEGRAM_BOT=false` test muhitida avtomatik).
