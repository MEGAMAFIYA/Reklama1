"""
🤖 Student AI — LITE versiya.

Bu botda faqat quyidagilar qoldirilgan:
  • /developer > 📢 Reklama     (handlers/ads.py)
  • /developer > 👥 Guruh       (handlers/groups.py)
  • /developer > ☁️ RENDER      (render_api.py, render_env_pdf.py, render_keepalive.py)
  • 🌐 HTTP health-server       (Render + UptimeRobot uchun: GET/HEAD -> 200)

Render'da Web Service sifatida ishga tushiriladi (Start Command: `python bot.py`).
UptimeRobot monitori botning ochiq URL manziliga (masalan https://nom.onrender.com/health)
har 5 daqiqada so'rov yuboradi — shu tufayli bepul servis uxlab qolmaydi.
"""

import asyncio
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import telegram.error
from telegram import Update, BotCommand, BotCommandScopeChat, BotCommandScopeDefault
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    ChosenInlineResultHandler,
    CommandHandler,
    ConversationHandler,
    InlineQueryHandler,
    MessageHandler,
    filters,
)

import cancel_registry
import config
import render_keepalive
from config import TELEGRAM_TOKEN
from handlers import ads, developer, mention_dispatch

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# httpx/telegram kutubxonalari har 10 soniyada "getUpdates" ni INFO darajasida yozib,
# logni to'ldirib yuboradi — faqat haqiqiy xatoliklar ko'rinsin.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


# ============================================================
# 🌐 HTTP HEALTH SERVER (Render port + UptimeRobot)
# ============================================================

class HealthHandler(BaseHTTPRequestHandler):
    """Har qanday GET/HEAD so'rovga 200 qaytaradi.

    UptimeRobot (bepul reja) odatda HEAD yoki GET yuboradi — ikkalasi ham qo'llab-quvvatlanadi.
    /health, /healthz, /ping, /uptime va / — hammasi bir xil ishlaydi."""

    server_version = "StudentAI"
    sys_version = ""

    def _send_ok(self, with_body: bool) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path in ("/health", "/healthz", "/status"):
            body = json.dumps({"status": "ok"}).encode("utf-8")
            ctype = "application/json; charset=utf-8"
        else:
            body = "Student AI bot ishlamoqda!".encode("utf-8")
            ctype = "text/plain; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if with_body:
            self.wfile.write(body)

    def do_GET(self):
        self._send_ok(True)

    def do_HEAD(self):
        self._send_ok(False)

    def do_POST(self):
        # Ba'zi monitorlar POST yuboradi — ularga ham 200 qaytaramiz.
        self._send_ok(True)

    def log_message(self, format, *args):  # sokin: har ping uchun log yozilmasin
        return


def start_health_server() -> None:
    port = int(os.getenv("PORT", "10000"))
    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
        print(f"🌐 HTTP server ishga tushdi: 0.0.0.0:{port}")
        server.serve_forever()
    except Exception as e:
        logger.error("HTTP server xatosi: %s", e, exc_info=True)


# ============================================================
# 🤖 BOT
# ============================================================

BOT_COMMANDS = [
    BotCommand("start", "Botni ishga tushirish"),
]


async def _post_init(application):
    """Bot ishga tushganda: buyruqlar, username, saqlangan reklamalar / deploy kuzatuvi / uxlamaslik."""
    try:
        await application.bot.set_my_commands(BOT_COMMANDS, scope=BotCommandScopeDefault())
    except Exception:
        logger.exception("BOT_DEFAULT_COMMANDS_SET_FAILED")

    # Reklama tugmasi va "@Bot ad:<id>" inline so'rovi uchun HAQIQIY bot username.
    try:
        me = await application.bot.get_me()
        if me and me.username:
            mention_dispatch.set_bot_username(me.username)
    except Exception as e:
        logger.warning("Bot username'ni get_me() orqali olishda xato (fallback ishlatiladi): %s", e)

    # /developer faqat adminlarning shaxsiy "/" menyusida ko'rinadi.
    for admin_id in config.ADMIN_IDS:
        try:
            await application.bot.set_my_commands(
                BOT_COMMANDS + [BotCommand("developer", "🔧 Developer (faqat admin)")],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception as e:
            logger.warning("/developer buyrug'ini admin (%s) uchun o'rnatishda xato: %s", admin_id, e)

    # ☁️ Deploy xabarnomasi: tugamagan deploy kuzatuvlarini qayta tiklaymiz.
    try:
        developer.resume_render_deploy_notifications(application)
    except Exception as e:
        logger.error("☁️ Deploy kuzatuvini tiklashda xato: %s", e, exc_info=True)

    # 😴 Render "Uxlamaslik" fon tsikli (ro'yxat storage'da saqlanadi).
    try:
        render_keepalive.start()
    except Exception as e:
        logger.error("😴 Render keep-alive tsiklini ishga tushirishda xato: %s: %s", type(e).__name__, e, exc_info=True)

    # 📢 Saqlangan reklamalarni qayta rejalashtirish.
    try:
        ads.reschedule_all(application)
    except Exception as e:
        logger.error("📢 Reklamalarni qayta rejalashtirishda xato: %s: %s", type(e).__name__, e, exc_info=True)


async def _start_cmd(update: Update, context):
    user = update.effective_user
    if user and user.id in config.ADMIN_IDS:
        await update.message.reply_text("👋 Salom! Boshqaruv paneli uchun /developer ni yuboring.")
    else:
        await update.message.reply_text("👋 Salom! Bu bot hozircha faqat administratorlar uchun ishlaydi.")


async def _cancel_cmd(update: Update, context):
    cancel_registry.cancel_user_jobs(
        update.effective_chat.id if update.effective_chat else None,
        update.effective_user.id if update.effective_user else None,
    )
    context.user_data.clear()
    await update.message.reply_text("❌ Bekor qilindi.")
    return ConversationHandler.END


async def _cancel_cb(update: Update, context):
    """Har qanday xabar ostidagi '❌ Bekor qilish' tugmasi (callback_data="cancel:all")."""
    query = update.callback_query
    user = update.effective_user
    chat = update.effective_chat
    cancel_registry.cancel_user_jobs(chat.id if chat else None, user.id if user else None)
    context.user_data.pop("dev_action", None)
    try:
        await query.answer("❌ Bekor qilindi")
    except Exception:
        pass
    try:
        await query.edit_message_text("❌ Bekor qilindi.")
    except Exception:
        try:
            await query.message.reply_text("❌ Bekor qilindi.")
        except Exception as exc:
            logger.info("❌ Bekor qilish xabarini yuborib bo'lmadi: %s: %s", type(exc).__name__, exc)
    return ConversationHandler.END


async def _on_inline_query(update: Update, context):
    """Faqat reklama uchun: akkaunt "@Bot ad:<id>" so'raganda reklama natijasi qaytariladi.
    Boshqa har qanday inline so'rovga bo'sh javob beriladi."""
    q = (update.inline_query.query or "").strip()
    if q.lower().startswith("ad:"):
        await ads.on_inline_ad_query(update, context)
        return
    await update.inline_query.answer([], cache_time=5, is_personal=True)


async def _on_chosen_inline(update: Update, context):
    """Reklama natijasi tanlanganda hech narsa qilinmaydi (faqat log)."""
    chosen = update.chosen_inline_result
    if chosen and (chosen.result_id or "").startswith("ads_"):
        logger.info("📢 [CHOSEN_INLINE] reklama natijasi yuborildi (user_id=%s)", getattr(chosen.from_user, "id", "?"))


async def _error_handler(update, context):
    err = context.error
    if isinstance(err, telegram.error.Conflict):
        logger.critical("🚫 Telegram Conflict: shu token bilan boshqa instance ishlayapti: %s", err)
        return
    if isinstance(err, (telegram.error.NetworkError, telegram.error.TimedOut)):
        logger.warning("Tarmoq xatosi (vaqtinchalik): %s", err)
        return
    logger.error("Kutilmagan xato: %s", err, exc_info=err)


class CancellableApplication(Application):
    """Har bir update'ni qayta ishlayotgan vazifani (asyncio.Task) cancel_registry'da qayd etadi —
    '❌ Bekor qilish' ishlab turgan jarayonning o'zini to'xtata oladi va Render deploy
    foydalanuvchi topshirig'i bajarilayotganda bloklanadi (qarang: developer.py > rdeploy)."""

    async def process_update(self, update):
        chat_id = user_id = None
        try:
            chat = getattr(update, "effective_chat", None)
            user = getattr(update, "effective_user", None)
            chat_id = chat.id if chat else None
            user_id = user.id if user else None
        except Exception:
            pass
        task = asyncio.current_task() if user_id is not None else None
        if task is not None:
            cancel_registry.track(chat_id, user_id, task)
        try:
            await super().process_update(update)
        finally:
            if task is not None:
                cancel_registry.untrack(chat_id, user_id, task)


def build_developer_conv():
    """👨‍💻 /developer — faqat adminlar uchun (ruxsat handlers/developer.py ichida tekshiriladi)."""
    return ConversationHandler(
        entry_points=[CommandHandler("developer", developer.entry)],
        states={
            developer.DEV_MENU: [
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, developer.on_text),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
            developer.DEV_WAIT_ENVPDF: [
                MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.Document.ALL, developer.on_env_pdf_input),
                CallbackQueryHandler(developer.on_callback, pattern="^dev:"),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", developer.cancel),
            CallbackQueryHandler(_cancel_cb, pattern=r"^cancel:all$"),
        ],
        name="developer_conv",
        # /developer istalgan bosqichda qayta yuborilsa, conversation qotib qolmay qayta boshlanadi.
        allow_reentry=True,
    )


def main():
    if not TELEGRAM_TOKEN:
        print("❌ TELEGRAM_TOKEN o'rnatilmagan!")
        return

    print("🤖 Bot ishga tushmoqda...")

    # Render port tekshiruvi va UptimeRobot uchun HTTP server DARHOL ishga tushadi.
    Thread(target=start_health_server, daemon=True).start()

    CONCURRENT_UPDATES = 32

    app = (
        ApplicationBuilder()
        .application_class(CancellableApplication)
        .token(TELEGRAM_TOKEN)
        .concurrent_updates(CONCURRENT_UPDATES)
        .connect_timeout(60)
        .read_timeout(60)
        .write_timeout(60)
        .pool_timeout(60)
        .post_init(_post_init)
        .build()
    )

    # Python 3.13+ da main thread uchun implicit event loop har doim ham yaratilmaydi.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    loop.set_default_executor(ThreadPoolExecutor(max_workers=CONCURRENT_UPDATES))

    app.add_handler(CommandHandler("start", _start_cmd))
    app.add_handler(CommandHandler("cancel", _cancel_cmd))
    app.add_handler(CallbackQueryHandler(_cancel_cb, pattern=r"^cancel:all$"))
    app.add_handler(build_developer_conv())

    # Reklama: akkaunt "@Bot ad:<id>" inline so'rovini bajaradi.
    app.add_handler(InlineQueryHandler(_on_inline_query))
    app.add_handler(ChosenInlineResultHandler(_on_chosen_inline))

    app.add_error_handler(_error_handler)

    print("✅ Bot tayyor! /developer yuboring.")
    try:
        # Render rolling deploy paytida eski process hali polling qilayotgan bo'lishi mumkin:
        # GitHub lease-lock (agar GITHUB_TOKEN/GITHUB_REPO sozlangan bo'lsa) yangi processni
        # eskisi to'xtaguncha kutdiradi; sozlanmagan bo'lsa lock talab qilinmaydi.
        with config.github_distributed_lock(
            "telegram_polling", lease_seconds=180, wait_timeout=600, heartbeat=True
        ) as polling_lock_acquired:
            if not polling_lock_acquired:
                raise RuntimeError(
                    "Telegram polling uchun yagona instance lock olinmadi. "
                    "Eski instance to'xtaganini va GitHub ulanishini tekshiring."
                )
            logger.info("BOT_POLLING_LOCK_ACQUIRED; allowed_updates=ALL_TYPES")
            app.run_polling(
                drop_pending_updates=True,
                bootstrap_retries=config.POLLING_BOOTSTRAP_RETRIES,
                allowed_updates=Update.ALL_TYPES,
            )
    except telegram.error.Conflict as e:
        logger.critical(
            "🚫 Telegram Conflict: shu token bilan ishlayotgan boshqa server/process bor "
            "yoki webhook/polling aralashuvi. Tafsilot: %s", e
        )
        raise


if __name__ == "__main__":
    main()
