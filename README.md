# ZIYO-
ZIYO+ — Talabalar uchun sun’iy intellekt platformasi

## Render deploy

- **Root Directory:** `backend` (yoki bo'sh — `.python-version` ikkala joyda ham bor)
- **Python:** `3.12.7` — `.python-version` fayli bilan pinlangan. Render defaulti (3.13/3.14) eski binary paketlarda wheel xatosi beradi, shuning uchun versiyani o'zgartirmang.
- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Env:** `.env.example` dagi o'zgaruvchilarni Render Environment bo'limiga kiriting (`DATABASE_URL`, `SECRET_KEY` va h.k.).
- Wheel xatosi chiqsa: **Clear build cache & deploy** qiling.
