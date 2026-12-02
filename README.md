# Student AI — lite

Faqat: /developer > 📢 Reklama, 👥 Guruh, ☁️ RENDER + UptimeRobot uchun health-server.

## Render
1. GitHub'ga yuklang. Render > New > Web Service, Python.
2. Build: `pip install -r requirements.txt`  Start: `python bot.py`
3. Environment'ga `.env.example` dagi qiymatlarni kiriting.
4. BotFather > Bot Settings > Inline Mode = ON (reklama uchun shart).

## UptimeRobot
Monitor turi HTTP(s), URL: `https://<servis>.onrender.com/health`, interval 5 daqiqa.
(HEAD ham, GET ham 200 qaytaradi.)

## Boshqarish
Telegramda `/developer` (faqat ADMIN_IDS).

## Test
`python -m unittest discover tests`
