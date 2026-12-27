import asyncio
import base64
import logging
import os
import re
import shutil
import sys
import tempfile
import uuid
from urllib.parse import urlparse

import httpx
import yt_dlp
from shazamio import Shazam
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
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
MAX_STORED_SOURCES = 1000
YT_COOKIE_FILE = "/tmp/yt_cookies.txt"
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
ALLOWED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "instagr.am")

WELCOME_TEXT = (
    "🎬 <b>Assalomu alaykum!</b>\n\n"
    "Men YouTube va Instagram videolarini yuklab beruvchi botman.\n\n"
    "📌 <b>Qanday ishlaydi?</b>\n"
    "1. YouTube yoki Instagram havolasini yuboring\n"
    "2. Videoni bir zumda olasiz\n"
    "3. Video ostidagi tugmalar orqali musiqasini toping, "
    "matnga aylantiring yoki ovozini ajrating\n\n"
    "Havolani yuboring 👇"
)


def action_markup(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎵  Musiqani topish", callback_data=f"music:{key}")],
            [InlineKeyboardButton("📝  Matnga aylantirish", callback_data=f"text:{key}")],
            [InlineKeyboardButton("🔊  Ovozini ajratish", callback_data=f"audio:{key}")],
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
            # Other YouTube app clients often work when the default web client is refused.
            "extractor_args": {
                "youtube": {"player_client": ["tv_embedded", "web_embedded", "mweb", "android", "ios"]}
            },
        }
        wanted_ext = ".mp3"
    else:
        opts = {
            "outtmpl": os.path.join(outdir, "%(id)s.%(ext)s"),
            # A single ready mp4 first: no merge step, so it is much faster.
            "format": (
                "b[ext=mp4][height<=720]/"
                "bv*[ext=mp4][height<=720]+ba[ext=m4a]/b[height<=720]/b"
            ),
            "concurrent_fragment_downloads": 8,
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "restrictfilenames": True,
            # Other YouTube app clients often work when the default web client is refused.
            "extractor_args": {
                "youtube": {"player_client": ["tv_embedded", "web_embedded", "mweb", "android", "ios"]}
            },
        }
        wanted_ext = ".mp4"

    if os.path.exists(YT_COOKIE_FILE):
        opts["cookiefile"] = YT_COOKIE_FILE  # logged-in YouTube cookies, if provided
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


GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()  # Google AI Studio key
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "").strip()  # empty = detect automatically
GEMINI_MAX_BYTES = 20 * 1024 * 1024  # inline audio limit for the Gemini API


async def transcribe(path: str) -> str:
    if GEMINI_API_KEY:
        return await transcribe_gemini(path)
    if OPENAI_API_KEY:
        return await transcribe_openai(path)
    raise RuntimeError("Matnga aylantirish sozlanmagan (GEMINI_API_KEY kerak)")


async def gemini_candidates(client: httpx.AsyncClient) -> list[str]:
    """Models this key can use for audio, stable ones first, preview ones after."""
    resp = await client.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers={"x-goog-api-key": GEMINI_API_KEY},
        params={"pageSize": 1000},
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Gemini modellar ro'yxati {resp.status_code}: {resp.text[:300]}")
    names = []
    for m in resp.json().get("models", []):
        name = m.get("name", "").removeprefix("models/")
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if "flash" not in name or any(x in name for x in ("lite", "tts", "image", "live", "embedding")):
            continue
        names.append(name)
    if not names:
        raise RuntimeError("bu kalit uchun audio qabul qiladigan Gemini modeli topilmadi")
    unstable_markers = ("preview", "exp", "omni", "latest")
    stable = sorted((n for n in names if not any(x in n for x in unstable_markers)), reverse=True)
    unstable = sorted((n for n in names if any(x in n for x in unstable_markers)), reverse=True)
    return stable + unstable


def remember_text(context: ContextTypes.DEFAULT_TYPE, text: str) -> str:
    """Store a transcript under a short key so the translate button can find it."""
    texts = context.bot_data.setdefault("texts", {})
    key = uuid.uuid4().hex[:12]
    texts[key] = text
    while len(texts) > MAX_STORED_SOURCES:
        texts.pop(next(iter(texts)))
    return key


def translate_markup(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🌐  O'zbek tiliga tarjima qilish", callback_data=f"translate:{key}")]]
    )


async def gemini_generate(parts: list[dict]) -> str:
    """Send parts to Gemini and return the text answer, trying usable models in order."""
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY kerak")
    body = {"contents": [{"parts": parts}]}
    async with httpx.AsyncClient(timeout=300) as client:
        candidates = [GEMINI_MODEL] if GEMINI_MODEL else await gemini_candidates(client)
        errors = []
        for model in candidates[:6]:
            try:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                    json=body,
                )
            except httpx.TimeoutException:
                # This model did not answer in time: try the next one.
                errors.append(f"{model} timeout")
                continue
            if resp.status_code in (404, 429, 500, 503):
                errors.append(f"{model} {resp.status_code}")
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini {resp.status_code} ({model}): {resp.text[:300]}")
            out = resp.json()["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in out).strip()
    raise RuntimeError("Gemini modellari ishlamadi: " + "; ".join(errors))


async def translate_callback(query, context: ContextTypes.DEFAULT_TYPE) -> None:
    key = query.data.partition(":")[2]
    text = context.bot_data.get("texts", {}).get(key)
    if not text:
        await query.message.reply_text("⚠️ Bu matn eskirgan. Videoni qayta yuboring.")
        return
    status = await query.message.reply_text("⏳ Tarjima qilinmoqda...")
    try:
        translated = await gemini_generate(
            [{"text": "Quyidagi matnni o'zbek tiliga tarjima qil. Faqat tarjimani qaytar.\n\n" + text}]
        )
        await status.delete()
        if not translated:
            await query.message.reply_text("😕 Tarjima natijasi bo'sh chiqdi.")
            return
        for i in range(0, len(translated), 4000):
            await query.message.reply_text(translated[i : i + 4000])
    except Exception as exc:  # noqa: BLE001
        await report_error(status, exc, "", "translate")


async def transcribe_gemini(path: str) -> str:
    if os.path.getsize(path) > GEMINI_MAX_BYTES:
        raise RuntimeError("audio 20 MB dan katta, matnga aylantirib bo'lmaydi")
    with open(path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode("ascii")
    body = {
        "contents": [
            {
                "parts": [
                    {"text": "Bu audiodagi nutqni so'zma-so'z matnga aylantir. Faqat matnni qaytar."},
                    {"inline_data": {"mime_type": "audio/mpeg", "data": audio_b64}},
                ]
            }
        ]
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(300, read=120)) as client:
        candidates = [GEMINI_MODEL] if GEMINI_MODEL else await gemini_candidates(client)
        errors = []
        data = None
        for model in candidates[:6]:
            try:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                    json=body,
                )
            except httpx.TimeoutException:
                # This model did not answer in time: try the next one.
                errors.append(f"{model} timeout")
                continue
            if resp.status_code in (404, 429, 500, 503):
                # Not available for this key, or its free quota for this model is used up.
                errors.append(f"{model} {resp.status_code}")
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini {resp.status_code} ({model}): {resp.text[:300]}")
            data = resp.json()
            log.info("Gemini model ishlatildi: %s", model)
            break
        if data is None:
            raise RuntimeError("Gemini modellari ishlamadi: " + "; ".join(errors))
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


async def transcribe_openai(path: str) -> str:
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


def remember_source(context: ContextTypes.DEFAULT_TYPE, url: str) -> str:
    """Store the video's link under a short key so the buttons can find it later."""
    sources = context.bot_data.setdefault("sources", {})
    key = uuid.uuid4().hex[:12]
    sources[key] = url
    while len(sources) > MAX_STORED_SOURCES:
        sources.pop(next(iter(sources)))
    return key


async def report_error(status: Message, exc: Exception, url: str, mode: str) -> None:
    log.exception("%s failed for %s", mode, url)
    reason = str(exc).replace("\n", " ")[:200]
    await status.edit_text(
        "❌ Bajarib bo'lmadi. Havola ochiq ekanini tekshiring.\n"
        f"Sabab: {type(exc).__name__}: {reason}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(WELCOME_TEXT, parse_mode=ParseMode.HTML)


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

        key = remember_source(context, url)
        with open(path, "rb") as f:
            await update.message.reply_video(
                video=f,
                caption=(title[:1000] or None),
                supports_streaming=True,
                reply_markup=action_markup(key),
            )
        await status.delete()
    except Exception as exc:  # noqa: BLE001
        await report_error(status, exc, url, "video")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def on_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if query.data.startswith("translate:"):
        await translate_callback(query, context)
        return
    mode, _, key = query.data.partition(":")
    url = context.bot_data.get("sources", {}).get(key)
    if mode not in ("music", "text", "audio") or not url:
        await query.message.reply_text(
            "⚠️ Bu tugma eskirgan. Videoni qayta yuboring."
        )
        return

    message = query.message  # the video message the buttons are attached to
    status = await message.reply_text("⏳ Ishlanmoqda...")
    tmp = tempfile.mkdtemp(prefix="aud_")
    try:
        path, title = await asyncio.to_thread(download, url, tmp, True)

        if mode == "audio":
            if os.path.getsize(path) > MAX_BYTES:
                await status.edit_text("❌ Ovoz fayli 50 MB dan katta.")
                return
            with open(path, "rb") as f:
                await message.reply_audio(audio=f, title=(title[:200] or None))
            await status.delete()

        elif mode == "music":
            result = await recognize_music(path)
            await status.delete()
            if result:
                await message.reply_text(
                    f"🎵 Topildi: <b>{result}</b>", parse_mode=ParseMode.HTML
                )
            else:
                await message.reply_text("😕 Videodagi musiqa aniqlanmadi.")
            # Always send the track itself, so the user gets the music file too.
            if os.path.getsize(path) <= MAX_BYTES:
                with open(path, "rb") as f:
                    await message.reply_audio(
                        audio=f,
                        title=(result or title or "Musiqa")[:200],
                    )

        elif mode == "text":
            text = await transcribe(path)
            await status.delete()
            if not text:
                await message.reply_text("😕 Videoda nutq topilmadi.")
            else:
                key2 = remember_text(context, text)
                chunks = [text[i : i + 4000] for i in range(0, len(text), 4000)]
                for n, chunk in enumerate(chunks):
                    is_last = n == len(chunks) - 1
                    await message.reply_text(
                        chunk,
                        reply_markup=translate_markup(key2) if is_last else None,
                    )

    except Exception as exc:  # noqa: BLE001
        await report_error(status, exc, url, mode)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    if not BOT_TOKEN or BOT_TOKEN == "CHANGE_ME":
        log.error("BOT_TOKEN o'rnatilmagan. Railway Variables ichida BOT_TOKEN ni o'zgartiring.")
        sys.exit(1)

    # YouTube may ask the server to prove it is not a bot. Cookies from a logged-in
    # browser (Netscape format) in the YT_COOKIES variable fix that.
    if os.environ.get("YT_COOKIES", "").strip():
        with open(YT_COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write(os.environ["YT_COOKIES"].replace("\\n", "\n").strip() + "\n")
        log.info("YouTube cookies yuklandi")

    # Videos and audio take a while to upload; the default Telegram timeouts are too short.
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(30)
        .read_timeout(120)
        .write_timeout(300)
        .media_write_timeout(600)
        .build()
    )
    app.add_handler(CommandHandler(["start", "menu"], start))
    app.add_handler(CallbackQueryHandler(on_action, pattern=r"^(music|text|audio|translate):"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    log.info("Bot ishga tushdi")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
