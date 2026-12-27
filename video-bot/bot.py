import asyncio
import logging
import os
import re
import shutil
import sys
import tempfile
from urllib.parse import urlparse

import yt_dlp
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
# httpx logs every request URL, which contains the bot token. Keep it out of logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("videobot")

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
MAX_BYTES = 49 * 1024 * 1024  # Telegram bot upload limit is 50 MB
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
ALLOWED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "instagr.am")


def extract_url(text: str | None) -> str | None:
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip(").,!?>\"'")
        host = (urlparse(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
            return url
    return None


def download(url: str, outdir: str) -> tuple[str, str]:
    """Blocking download. Returns (file_path, title)."""
    opts = {
        "outtmpl": os.path.join(outdir, "%(id)s.%(ext)s"),
        "format": (
            "bv*[ext=mp4][height<=720]+ba[ext=m4a]/"
            "b[ext=mp4][height<=720]/b[height<=720]/b"
        ),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title") or ""

    files = [os.path.join(outdir, f) for f in os.listdir(outdir)]
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        raise RuntimeError("yuklangan fayl topilmadi")
    mp4 = [f for f in files if f.lower().endswith(".mp4")]
    path = max(mp4 or files, key=os.path.getsize)
    return path, title


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Salom! YouTube yoki Instagram havolasini yuboring, "
        "men videoni yuklab beraman."
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = extract_url(update.message.text)
    if not url:
        await update.message.reply_text(
            "Iltimos, YouTube yoki Instagram havolasini yuboring."
        )
        return

    status = await update.message.reply_text("⏳ Yuklanmoqda...")
    tmp = tempfile.mkdtemp(prefix="vid_")
    try:
        await context.bot.send_chat_action(
            update.effective_chat.id, ChatAction.UPLOAD_VIDEO
        )
        path, title = await asyncio.to_thread(download, url, tmp)

        if os.path.getsize(path) > MAX_BYTES:
            await status.edit_text(
                "❌ Video 50 MB dan katta, Telegram orqali yuborib bo'lmaydi."
            )
            return

        with open(path, "rb") as f:
            await update.message.reply_video(
                video=f,
                caption=(title[:1000] or None),
                supports_streaming=True,
            )
        await status.delete()
    except Exception as exc:  # noqa: BLE001
        log.exception("download failed for %s", url)
        reason = str(exc).replace("\n", " ")[:200]
        await status.edit_text(
            "❌ Yuklab bo'lmadi. Havola ochiq ekanini tekshiring.\n"
            f"Sabab: {type(exc).__name__}: {reason}"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "CHANGE_ME":
        log.error("BOT_TOKEN o'rnatilmagan. Railway Variables ichida BOT_TOKEN ni o'zgartiring.")
        sys.exit(1)

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    log.info("Bot ishga tushdi")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
