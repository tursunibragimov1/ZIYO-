"""ZIYO+ Telegram bot — alohida jarayon entrypoint (ixtiyoriy).

Asosiy rejim: bot FastAPI bilan bitta jarayonda ishlaydi
(``backend/app/services/telegram_bot.py``, lifespan ichida polling).
Bu fayl faqat botni alohida jarayon sifatida ishga tushirish uchun —
mantiq bir xil modulda, bu yerda faqat ``sys.path`` sozlanadi.

Ishga tushirish (repo rootdan):
    python -m telegram-bot.bot.main   # yoki
    PYTHONPATH=backend python telegram-bot/bot/main.py
"""
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.telegram_bot import main  # noqa: E402,F401

if __name__ == "__main__":
    main()
