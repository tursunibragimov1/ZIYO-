# ZIYO-
ZIYO+ — Talabalar uchun sun’iy intellekt platformasi

## Render deploy

- **Root Directory:** `backend`
- **Python:** `3.12.8` — `.python-version` (repo root va `backend/`) pinlaydi; Render Environment da ham `PYTHON_VERSION=3.12.8` qo'ying.
- **Build:** `pip install -r requirements.txt` (faqat production paketlar, hammasi `==` pinlangan; test/dev vositalar `backend/requirements-dev.txt` da)
- **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT` (FastAPI ilovasi `backend/app/main.py` dagi `app` o'zgaruvchisi; `main:app` emas — modul `app.main`)
- **Env:** `.env.example` dagi o'zgaruvchilarni Render Environment bo'limiga kiriting (`DATABASE_URL`, `SECRET_KEY` va h.k.).
- Wheel/build xatosi chiqsa: **Clear build cache & deploy** qiling.

### Pillow wheel xatosi (Render)

Render'da pillow o'rnatilayotganda build wheel xatoligi chiqyapti. Sabab: eski pillow versiyalari yangi Python uchun wheelga ega emas, Render esa yangi servisda Python 3.13/3.14 ni standart qiladi — pip manbadan build qilishga urinib xato beradi. Yechim: Python `3.12.8` ga pinlandi va `backend/requirements.txt` da `pillow==11.1.0` (Python 3.12 uchun tayyor wheel bor) yozildi. `PIL.Image.open` API o'zgarmagan, kodga tegish shart emas.
