import asyncio
import logging
import os
import re
import shutil
import sys
import tempfile
from urllib.parse import urlparse

import httpx
import yt_dlp
from shazamio import Shazam
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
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
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()  # for "Matnga aylantirish"
MAX_BYTES = 49 * 1024 * 1024  # Telegram bot upload limit is 50 MB
WHISPER_MAX_BYTES = 25 * 1024 * 1024  # OpenAI transcription upload limit
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
ALLOWED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "instagr.am")

MENU_TEXT = (
    "<b>🎬 Video yuklovchi bot</b>\n\n"
    "YouTube yoki Instagram havolasini yuboring, men videoni yuklab beraman.\n\n"
    "Quyidagi amallardan birini tanlasangiz, <i>keyingi</i> havolada shu amal bajariladi:"
)

MODE_PROMPTS = {
    "music": "🎵 Havolani yuboring, videodagi musiqani topib beraman.",
    "text": "📝 Havolani yuboring, videodagi nutqni matnga aylantirib beraman.",
    "audio": "🔊 Havolani yuboring, videoning ovozini MP3 qilib yuboraman.",
}


def menu_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎵  Musiqani topish", callback_data="mode:music")],
            [InlineKeyboardButton("📝  Matnga aylantirish", callback_data="mode:text")],
            [InlineKeyboardButton("🔊  Ovozini ajratish", callback_data="mode:audio")],
        ]
    )


def extract_url(text: str | None) -> str | None:
    for raw in URL_RE.findall(text or ""):
        url = raw.rstrip(").,!?>\"'")
        host = (urlparse(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
            return url
    return None


def download(url: str, outdir: str, audio_only: bool = False) -> tuple[str, str]:
    """Blocking download. Returns (file_path, title)."""
    if audio_only:
        opts = {
            "outtmpl": os.path.join(outdir, "%(id)s.%(ext)s"),
            "format": "bestaudio/best",
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}
            ],
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "restrictfilenames": True,
        }
        wanted_ext = ".mp3"
    else:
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
        wanted_ext = ".mp4"

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title") or ""

    files = [os.path.join(outdir, f) for f in os.listdir(outdir)]
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        raise RuntimeError("yuklangan fayl topilmadi")
    preferred = [f for f in files if f.lower().endswith(wanted_ext)]
    path = max(preferred or files, key=os.path.getsize)
    return path, title


async def recognize_music(path: str) -> str | None:
    """Returns 'Artist — Title' or None if no match."""
    out = await Shazam().recognize(path)
    track = out.get("track") if out else None
    if not track:
        return None
    return f"{track.get('subtitle', '')} — {track.get('title', '')}".strip(" —")


async def transcribe(path: str) -> str:
    if not OPENAI_API_KEY:
        raise RuntimeError("Matnga aylantirish sozlanmagan (OPENAI_API_KEY kerak)")
    if os.path.getsize(path) > WHISPER_MAX_BYTES:
        raise RuntimeError("audio 25 MB dan katta, matnga aylantirib bo'lmaydi")
    async with httpx.AsyncClient(timeout=300) as client:
        with open(path, "rb") as f:
            resp = await client.post(
                "https://api.openai.com/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                data={"model": "whisper-1"},
                files={"file": (os.path.basename(path), f, "audio/mpeg")},
            )
        resp.raise_for_status()
        return resp.json().get("text", "").strip()


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("mode", None)
    await update.message.reply_text(
        MENU_TEXT,
        parse_mode=ParseMode.HTML,
        reply_markup=menu_markup(),
    )


async def on_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    mode = query.data.split(":", 1)[1]
    if mode not in MODE_PROMPTS:
        return
    context.user_data["mode"] = mode
    await query.message.reply_text(MODE_PROMPTS[mode])


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = extract_url(update.message.text)
    if not url:
        await update.message.reply_text(
            "Iltimos, YouTube yoki Instagram havolasini yuboring."
        )
        return

    mode = context.user_data.pop("mode", "video")
    status = await update.message.reply_text("⏳ Ishlanmoqda...")
    tmp = tempfile.mkdtemp(prefix="vid_")
    try:
        if mode == "video":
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
            return

        # Audio-based modes: download only the audio track.
        path, title = await asyncio.to_thread(download, url, tmp, True)

        if mode == "audio":
            if os.path.getsize(path) > MAX_BYTES:
                await status.edit_text("❌ Ovoz fayli 50 MB dan katta.")
                return
            with open(path, "rb") as f:
                await update.message.reply_audio(
                    audio=f,
                    title=(title[:200] or None),
                )
            await status.delete()

        elif mode == "music":
            result = await recognize_music(path)
            await status.delete()
            if result:
                await update.message.reply_text(f"🎵 Topildi: <b>{result}</b>", parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_text("😕 Videodagi musiqa aniqlanmadi.")

        elif mode == "text":
            text = await transcribe(path)
            await status.delete()
            if not text:
                await update.message.reply_text("😕 Videoda nutq topilmadi.")
            else:
                for i in range(0, len(text), 4000):
                    await update.message.reply_text(text[i : i + 4000])

    except Exception as exc:  # noqa: BLE001
        log.exception("%s failed for %s", mode, url)
        reason = str(exc).replace("\n", " ")[:200]
        await status.edit_text(
            "❌ Bajarib bo'lmadi. Havola ochiq ekanini tekshiring.\n"
            f"Sabab: {type(exc).__name__}: {reason}"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "CHANGE_ME":
        log.error("BOT_TOKEN o'rnatilmagan. Railway Variables ichida BOT_TOKEN ni o'zgartiring.")
        sys.exit(1)

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler(["start", "menu"], start))
    app.add_handler(CallbackQueryHandler(on_menu_button, pattern=r"^mode:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    log.info("Bot ishga tushdi")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
