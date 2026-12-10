# ZIYO-
ZIYO+ — Talabalar uchun sun’iy intellekt platformasi

## Render deploy

- **Root Directory:** `backend`
- **Python:** Render avtomatik tanlaydi — `.python-version` fayli yo'q, versiya pinlanmagan.
- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Env:** `.env.example` dagi o'zgaruvchilarni Render Environment bo'limiga kiriting (`DATABASE_URL`, `SECRET_KEY` va h.k.).
- Wheel xatosi chiqsa: **Clear build cache & deploy** qiling.

### Pillow wheel xatosi (Render)

Render'da pillow o'rnatilayotganda build wheel xatoligi chiqyapti. Sabab: eski pillow versiyalari yangi Python uchun wheelga ega emas, Render esa yangi servisda Python 3.13/3.14 ni standart qiladi — pip manbadan build qilishga urinib xato beradi. Yechim: `backend/requirements.txt` da barcha paketlar versiyasiz yozilgan (faqat nomlar) — pip/Render har bir paketning eng yangi mos versiyasini va wheelini avtomatik tanlaydi. `PIL.Image.open` API o'zgarmagan, kodga tegish shart emas.
