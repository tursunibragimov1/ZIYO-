# ZIYO-
ZIYO+ — Talabalar uchun sun’iy intellekt platformasi

## Render deploy

- **Root Directory:** `backend` (yoki bo'sh — `.python-version` ikkala joyda ham bor)
- **Python:** `3.12.7` — `.python-version` fayli bilan pinlangan. Render defaulti (3.13/3.14) eski binary paketlarda wheel xatosi beradi, shuning uchun versiyani o'zgartirmang.
- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Env:** `.env.example` dagi o'zgaruvchilarni Render Environment bo'limiga kiriting (`DATABASE_URL`, `SECRET_KEY` va h.k.).
- Wheel xatosi chiqsa: **Clear build cache & deploy** qiling.

### Pillow wheel xatosi (Render)

Render'da pillow o'rnatilayotganda build wheel xatoligi chiqyapti. Sabab: `pillow==10.3.0` Python 3.13 uchun wheelga ega emas, Render esa yangi servisda Python 3.13/3.14 ni standart qiladi — pip manbadan build qilishga urinib xato beradi. Yechim: `backend/requirements.txt` da `pillow==11.3.0` (cp312/cp313 wheel mavjud) va `.python-version` da Python `3.12.7` pinlangan. `PIL.Image.open` API o'zgarmagan, kodga tegish shart emas.
