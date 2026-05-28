#!/usr/bin/env python3
# UPDATED_BUILD_V2
# coding: utf-8
# kino_serial_bot_updated.py
# Aiogram 3.22 ga mos, Termux-friendly.
# #part 1 — konfiguratsiya, helperlar, DB
# #part 2 — admin oqimlari
# #part 3 — user oqimlari va ishga tushirish

import os
import re
import json
import asyncio
import logging
import datetime
import html
import shutil
import hashlib
import tempfile
import random
import subprocess
import sys
import contextvars
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from urllib.parse import quote_plus, unquote_plus

import aiohttp

import aiosqlite
from aiogram import Bot, Dispatcher
from random import randint
from aiogram.filters import Command
from aiogram.types import (
    Message,
    CallbackQuery,
    ChatJoinRequest,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
    FSInputFile,
)
from aiogram.client.default import DefaultBotProperties

# --------------------- LOGGING ---------------------
import traceback
import inspect

DEBUG_MODE = False  # Loglar o'chirildi
logger = logging.getLogger("BotLogger")

# Faqat DEBUG va INFO loglar o'chirildi — WARNING va ERROR har doim yoziladi
logging.disable(logging.INFO)

# Stderr ga chiqarish uchun handler qo'shamiz (log_error ishlashi uchun)
if not logger.handlers:
    _error_handler = logging.StreamHandler()
    _error_handler.setLevel(logging.WARNING)
    logger.addHandler(_error_handler)
    logger.setLevel(logging.WARNING)

logging.getLogger("aiogram").addHandler(logging.NullHandler())
logging.getLogger("aiosqlite").addHandler(logging.NullHandler())


def log_info(msg: str, **kwargs) -> None:
    if not DEBUG_MODE:
        return
    extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
    logger.info(f"{msg}" + (f" | {extra}" if extra else ""))


def log_warn(msg: str, **kwargs) -> None:
    extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
    logger.warning(f"⚠️ {msg}" + (f" | {extra}" if extra else ""))


def log_error(msg: str, exc: Optional[Exception] = None, **kwargs) -> None:
    # XATOLAR har doim yoziladi (DEBUG_MODE dan qat'iy nazar)
    frame = inspect.currentframe().f_back
    func_name = frame.f_code.co_name
    line_no = frame.f_lineno
    file_name = frame.f_code.co_filename.split("/")[-1]
    extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
    location = f"{file_name}:{line_no} in {func_name}()"
    logger.error(
        f"🔴 XATO | {location}\n"
        f"   Xabar : {msg}"
        + (f"\n   Qo'shimcha: {extra}" if extra else "")
        + (f"\n   Exception : {type(exc).__name__}: {exc}" if exc else "")
        + (f"\n   Traceback :\n{''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))}" if exc else "")
    )

def log_db(query: str, params: Any = None) -> None:
    if not DEBUG_MODE:
        return
    logger.debug(f"🗄️ SQL | {query.strip()[:120]}" + (f" | params={params}" if params else ""))


def log_handler(handler_name: str, user_id: int = 0, data: str = "") -> None:
    if not DEBUG_MODE:
        return
    logger.debug(
        f"📨 HANDLER | {handler_name}"
        + (f" | user_id={user_id}" if user_id else "")
        + (f" | data={data[:80]}" if data else "")
    )


def log_state(action: str, step: str, user_id: int = 0) -> None:
    if not DEBUG_MODE:
        return
    logger.debug(f"🔄 STATE | action={action} | step={step} | user={user_id}")


def log_ad(event: str, ad_id: int = 0, user_id: int = 0, code: str = "") -> None:
    if not DEBUG_MODE:
        return
    logger.debug(
        f"📢 AD | {event}"
        + (f" | ad_id={ad_id}" if ad_id else "")
        + (f" | user={user_id}" if user_id else "")
        + (f" | code={code}" if code else "")
    )


def log_copyright(event: str, code: str = "", user_id: int = 0) -> None:
    if not DEBUG_MODE:
        return
    logger.debug(
        f"🔒 COPYRIGHT | {event}"
        + (f" | code={code}" if code else "")
        + (f" | user={user_id}" if user_id else "")
    )

# --------------------- KONFIG ---------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "8951919672:AAFfEjua6QhNTp3QAhP4IIVLo9nn5mnUQuQ").strip()
if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN kerak. Masalan: export BOT_TOKEN='<token>'")

try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "7794986117"))
except Exception:
    ADMIN_ID = 0

DB_FILE = os.getenv("DB_FILE", "kino_serial_bot.db").strip() or "kino_serial_bot.db"
VALIDATION_TTL = int(os.getenv("VALIDATION_TTL", "3600"))
REQUIRED_CHANNEL = os.getenv("REQUIRED_CHANNEL", "").strip()

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=None))
dp = Dispatcher()

admin_states: Dict[int, Dict[str, Any]] = {}
user_states: Dict[int, Dict[str, Any]] = {}
# Master admin doim bor; qo'shimcha adminlar DB va cache orqali boshqariladi.
admin_ids_cache: set[int] = {ADMIN_ID}

# Kontent istisno oqimi uchun task-local kontekst.
_exempt_code_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("exempt_code", default=None)

# ===================== KUCHLI DEBUG / TRACE SYSTEM =====================
# Xatolarni aniq topish uchun kuchli diagnostika qatlami.

import traceback as _traceback

DEBUG_TRACE = False
TRACE_ADMIN_ID = ADMIN_ID
TRACE_MAX_CHARS = 3500


def _short_trace(v: Any, limit: int = 240) -> str:
    try:
        s = "" if v is None else str(v)
    except Exception:
        s = repr(v)
    s = s.replace("\n", "\\n").replace("\r", "\\r")
    if len(s) > limit:
        return s[: limit - 1] + "…"
    return s


def _state_trace_repr(state: Optional[Dict[str, Any]]) -> str:
    if not state:
        return "-"
    try:
        items = []
        for k, v in state.items():
            if k in {"file_id", "screenshot_file_id"}:
                items.append(f"{k}=<hidden>")
            else:
                items.append(f"{k}={_short_trace(v)}")
        return ", ".join(items)
    except Exception:
        return repr(state)


def _message_trace_kind(message: Message) -> str:
    if message.text:
        return "text"
    if message.photo:
        return "photo"
    if message.video:
        return "video"
    if message.document:
        return "document"
    if message.animation:
        return "animation"
    if message.audio:
        return "audio"
    if message.voice:
        return "voice"
    if message.sticker:
        return "sticker"
    return "unknown"


class Track:
    """Default diagnostika qatlami.

    DEBUG_TRACE yoqilganda: qayerda xato chiqqani, qaysi funksiya va qator
    ekanini log qiladi. Unhandled exception'lar uchun sys/asyncio hook'larni
    ham ulab qo'yadi.
    """

    _installed: bool = False

    @classmethod
    def _location(cls) -> str:
        frame = inspect.currentframe()
        if not frame or not frame.f_back or not frame.f_back.f_back:
            return "<unknown>"
        caller = frame.f_back.f_back
        try:
            file_name = Path(caller.f_code.co_filename).name
        except Exception:
            file_name = str(caller.f_code.co_filename)
        return f"{file_name}:{caller.f_lineno} in {caller.f_code.co_name}()"

    @classmethod
    def info(cls, where: str, **kwargs) -> None:
        if not DEBUG_TRACE:
            return
        extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
        logger.info("[TRACK] %s%s%s", where, " | " if extra else "", extra)

    @classmethod
    def warn(cls, where: str, **kwargs) -> None:
        if not DEBUG_TRACE:
            return
        extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
        logger.warning("[TRACK] %s%s%s", where, " | " if extra else "", extra)

    @classmethod
    def error(cls, where: str, exc: Optional[Exception] = None, **kwargs) -> None:
        if not DEBUG_TRACE:
            return
        location = cls._location()
        extra = " | ".join(f"{k}={v}" for k, v in kwargs.items())
        message = f"[TRACK-ERROR] {location} | {where}"
        if extra:
            message += f" | {extra}"
        if exc is not None:
            message += f"\nException: {type(exc).__name__}: {exc}"
            message += f"\nTraceback:\n{''.join(_traceback.format_exception(type(exc), exc, exc.__traceback__))}"
        logger.error(message)

    @classmethod
    def exception(cls, where: str, exc: Exception, **kwargs) -> None:
        cls.error(where, exc=exc, **kwargs)

    @classmethod
    def install(cls) -> None:
        if cls._installed:
            return
        cls._installed = True

        def _sys_excepthook(exc_type, exc, tb):
            if DEBUG_TRACE:
                logger.error(
                    "[TRACK-SYS] Unhandled exception at %s:%s in %s()\n%s: %s\n%s",
                    tb.tb_frame.f_code.co_filename if tb else '<unknown>',
                    tb.tb_lineno if tb else 0,
                    tb.tb_frame.f_code.co_name if tb else '<unknown>',
                    exc_type.__name__,
                    exc,
                    ''.join(_traceback.format_exception(exc_type, exc, tb)),
                )
            else:
                logger.error("Unhandled exception: %s: %s", exc_type.__name__, exc)

        sys.excepthook = _sys_excepthook

    @classmethod
    def set_asyncio_loop_handler(cls, loop: asyncio.AbstractEventLoop) -> None:
        if not DEBUG_TRACE:
            return

        def _handle_exception(loop, context):
            msg = context.get('message', 'Asyncio exception')
            exc = context.get('exception')
            where = context.get('future') or context.get('task') or 'asyncio-loop'
            if exc:
                logger.error(
                    "[TRACK-ASYNC] %s | %s\n%s",
                    where,
                    msg,
                    ''.join(_traceback.format_exception(type(exc), exc, exc.__traceback__)),
                )
            else:
                logger.error("[TRACK-ASYNC] %s | %s", where, msg)

        loop.set_exception_handler(_handle_exception)


async def trace_notify(
    where: str,
    *,
    message: Optional[Message] = None,
    user_id: Optional[int] = None,
    state: Optional[Dict[str, Any]] = None,
    note: str = "",
    exc: Optional[Exception] = None,
):
    """
    Juda kuchli diagnostika:
    - qayerda bo'ldi
    - user/admin kim
    - update turi
    - state
    - traceback
    """
    if not DEBUG_TRACE:
        return

    uid = user_id
    if uid is None and message and message.from_user:
        uid = message.from_user.id

    lines = [
        "🧭 <b>TRACE</b>",
        f"• Joy: <code>{html.escape(where)}</code>",
    ]

    if uid is not None:
        lines.append(f"• User ID: <code>{uid}</code>")

    if message is not None:
        lines.append(f"• Update turi: <code>{html.escape(_message_trace_kind(message))}</code>")
        if message.text:
            lines.append(f"• Text: <code>{html.escape(_short_trace(message.text, 700))}</code>")
        if message.caption:
            lines.append(f"• Caption: <code>{html.escape(_short_trace(message.caption, 700))}</code>")

    if state is not None:
        lines.append(f"• State: <code>{html.escape(_state_trace_repr(state))}</code>")

    if note:
        lines.append(f"• Note: <code>{html.escape(_short_trace(note, 1000))}</code>")

    if exc is not None:
        tb = "".join(_traceback.format_exception(type(exc), exc, exc.__traceback__))
        lines.append("")
        lines.append("<b>Traceback:</b>")
        lines.append(f"<code>{html.escape(_short_trace(tb, TRACE_MAX_CHARS))}</code>")
        try:
            Track.exception(where, exc, user_id=uid, state=state, note=note)
        except Exception:
            pass

    text = "\n".join(lines)

    try:
        logger.info(
            "[TRACE] %s | uid=%s | kind=%s | note=%s | state=%s",
            where,
            uid,
            _message_trace_kind(message) if message else "-",
            note,
            _state_trace_repr(state),
        )
    except Exception:
        pass

    targets = []
    if TRACE_ADMIN_ID:
        targets.append(int(TRACE_ADMIN_ID))
    if uid is not None and uid in admin_ids_cache:
        targets.append(uid)

    sent_to = set()
    for target in targets:
        if target in sent_to:
            continue
        sent_to.add(target)
        try:
            await safe_send(target, text)
        except Exception:
            logger.exception("trace_notify send failed")


async def admin_stateful_router(message: Message) -> bool:
    """
    Admin update'larini status bilan kuzatib boruvchi qavat.
    Asosiy handle_admin_stateful'ni o'rab oladi.
    """
    if not message.from_user:
        return False
    admin_id = message.from_user.id
    state = admin_states.get(admin_id)
    try:
        await trace_notify(
            "admin_stateful_router:entry",
            message=message,
            user_id=admin_id,
            state=state,
            note="admin routerga kirdi",
        )
        handled = await handle_admin_stateful(message)
        await trace_notify(
            "admin_stateful_router:exit",
            message=message,
            user_id=admin_id,
            state=admin_states.get(admin_id),
            note=f"handled={handled}",
        )
        return handled
    except Exception as exc:
        await trace_notify(
            "admin_stateful_router:exception",
            message=message,
            user_id=admin_id,
            state=admin_states.get(admin_id),
            exc=exc,
        )
        await safe_send(
            admin_id,
            "⚠️ Admin oqimida xatolik yuz berdi.\n"
            "Muammoni keyinroq tekshirib ko'ring.",
            reply_markup=admin_main_kb(),
        )
        return True


EPISODES_PER_PAGE = 24
PUBLISH_DELAY_SECONDS = 1.5
NAMLESS_PREVIEW_SECONDS = 20
NAMLESS_CACHE_DIR = Path(os.getenv("NAMLESS_CACHE_DIR", "nameless_cache")).resolve()
SERIES_POSTER_CACHE_DIR = Path(os.getenv("SERIES_POSTER_CACHE_DIR", "series_poster_cache")).resolve()
TMDB_API_KEY = os.getenv("TMDB_API_KEY", "a01a1fa9bd0bf0292e0f80125bcd01ed").strip()
TMDB_LANGUAGE = os.getenv("TMDB_LANGUAGE", "en-US").strip() or "en-US"
publish_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
bot_identity: Dict[str, Any] = {"id": None, "username": None}

# ===================== NAZORATCHI (manual + nightly repair) =====================
NAZORATCHI_TASK: Optional[asyncio.Task] = None
NAZORATCHI_ENABLED: bool = False
NAZORATCHI_LOCK = asyncio.Lock()
NAZORATCHI_LAST_RUN_AT: Optional[str] = None
NAZORATCHI_NIGHT_HOUR = 2
NAZORATCHI_NIGHT_MINUTE = 0
NAZORATCHI_TZ = datetime.timezone(datetime.timedelta(hours=5))


# ===================== HELPERLAR =====================
def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def safe_text(val: Optional[str]) -> str:
    return (val or "").strip()


def normalize_optional_text(val: Optional[str]) -> Optional[str]:
    s = safe_text(val)
    if not s or s == "-":
        return None
    return s


def normalize_language_input(val: Optional[str]) -> Optional[str]:
    s = safe_text(val)
    if not s or s == "-":
        return None
    # Admin faqat ildiz so'zni yuboradi, bot "tilida" qo'shadi.
    low = s.lower()
    if low.endswith(" tilida"):
        return s[:-7].strip()
    if low.endswith("tilida"):
        return s[:-6].strip()
    return s


def display_language(val: Optional[str]) -> str:
    s = normalize_language_input(val)
    if not s:
        return "-"
    return f"{s} tilida"


def normalize_quality_input(val: Optional[str]) -> Optional[str]:
    s = safe_text(val)
    if not s or s == "-":
        return None
    s = s.replace(" ", "")
    m = re.fullmatch(r"(\d+)(?:[pP])?", s)
    if m:
        return m.group(1)
    # Agar admin "1080p" yuborsa, bazada "1080" saqlaymiz.
    m2 = re.fullmatch(r"(\d+)[pP]", s)
    if m2:
        return m2.group(1)
    return s.rstrip("pP")


def display_quality(val: Optional[str]) -> str:
    s = normalize_quality_input(val)
    if not s:
        return "-"
    if s.lower().endswith("p"):
        return s
    if re.fullmatch(r"\d+", s):
        return f"{s}p"
    return s


def make_tg_url(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    v = val.strip()
    if not v:
        return None
    if v.startswith("http://") or v.startswith("https://"):
        return v
    if v.startswith("@"):
        return f"https://t.me/{v[1:]}"
    if v.startswith("t.me/"):
        return f"https://{v}"
    if v.startswith("telegram.me/"):
        return f"https://{v}"
    if re.fullmatch(r"[A-Za-z0-9_]{3,}", v):
        return f"https://t.me/{v}"
    return v


def normalize_invite_for_compare(invite: Optional[str]) -> str:
    if not invite:
        return ""
    v = invite.strip().lower()
    v = re.sub(r"^https?://", "", v)
    v = v.replace("www.", "")
    v = v.rstrip("/")
    return v


def fmt_page_link() -> str:
    link = make_tg_url(settings_cache.get("codes_link") or "")
    if link:
        return link
    if REQUIRED_CHANNEL:
        required = make_tg_url(REQUIRED_CHANNEL)
        return required or REQUIRED_CHANNEL
    return "https://t.me/your_channel"


def build_page_link_html(label: str = "Bizning sahifamiz") -> str:
    url = html.escape(fmt_page_link(), quote=True)
    label_s = html.escape(label)
    return f'<a href="{url}">{label_s}</a>'


# ===================== BOT MATNLARI (YANGILANGAN) =====================

def welcome_text(display_name: str) -> str:
    return (
        f"🎬 Salom, {display_name}! Botga xush kelibsiz!\n\n"
        "Bu yerda minglab kino va seriallar siz uchun tayyor. "
        "Bepul, tez va qulay — hech qanday qo'shimcha harakatsiz. 🍿\n\n"
        "📌 Kino yoki serial kodini yuboring, qolganini biz qilamiz!"
    )


def welcome_text_no_sub(display_name: str) -> str:
    return (
        f"👋 Assalomu alaykum, {display_name}!\n\n"
        "🎬 Botimizga xush kelibsiz — bu yerda eng yangi va eng zo'r kinolar bor!\n\n"
        "⚡️ Boshlash uchun faqat bitta qadam qoldi:"
    )


SUBSCRIBE_PROMPT = (
    "🔐 Kinolarimizdan foydalanish uchun quyidagi kanallarga a'zo bo'ling.\n\n"
    "Bu bepul va atigi 10 soniya vaqt oladi — undan keyin barcha kinolar ochiladi! 🚀"
)

SUBSCRIBE_CHECK_PENDING = (
    "⏳ Tekshirilmoqda...\n\n"
    "Barcha kanallarga a'zo bo'ldingizmi? ✅ tugmasini bosing!"
)

SUBSCRIBE_OK = (
    "🎉 Zo'r! A'zolik tasdiqlandi!\n\n"
    "Endi barcha kinolar va seriallar sizniki. "
    "Kino kodini yuboring va tomosha boshlang! 🍿"
)

SUBSCRIBE_STILL_MISSING = (
    "😕 Hali barcha kanallarga qo'shilmaganga o'xshaysiz.\n\n"
    "Iltimos, yuqoridagi barcha kanallarga a'zo bo'ling va qayta tekshiring. "
    "Bu faqat bir marta kerak bo'ladi! 💪"
)


def code_not_found_text(code: str) -> str:
    return (
        f"🔍 Kod topilmadi: <code>{code}</code>\n\n"
        "Ehtimol kod noto'g'ri yozilgan yoki hali bazaga qo'shilmagan. "
        "Kodni qayta tekshirib yuboring yoki sahifamizdan yangi kod oling 👇"
    )


EPISODE_NOT_FOUND = (
    "😔 Bunday qism mavjud emas yoki hali yuklanmagan.\n\n"
    "Serial qismlarini ko'rish uchun serial kodini yuboring."
)


def build_movie_caption_new(title, quality, language, genre, country, year, description, code) -> str:
    parts = []

    if title:
        parts.append(f"🎬 <b>{html.escape(str(title))}</b>")
    else:
        parts.append("🎬 <b>Nomsiz kino</b>")

    parts.append("")

    if quality:
        parts.append(f"🖥 Sifat: <b>{html.escape(display_quality(quality))}</b>")

    if language:
        parts.append(f"🌐 Til: <b>{html.escape(display_language(language))}</b>")

    if genre:
        parts.append(f"🎭 Janr: {html.escape(str(genre))}")

    if country:
        parts.append(f"🏳️ Davlat: {html.escape(str(country))}")

    if year:
        parts.append(f"📅 Yil: {html.escape(str(year))}")

    if description:
        parts.append("")
        parts.append(f"📖 <i>{html.escape(str(description))}</i>")

    parts.append("")
    parts.append(f"🔖 Kod: <code>{html.escape(str(code))}</code>")
    parts.append(f"📌 {build_page_link_html()}")

    return "\n".join(parts)


def build_episode_caption_new(series_title: str, language: Optional[str], episode_number: int, season_num: Optional[int] = None) -> str:
    lang = display_language(language)

    if season_num:
        ep_label = f"{season_num}-fasl | {episode_number}-qism"
    else:
        ep_label = f"{episode_number}-qism"

    return (
        f"📺 <b>{html.escape(series_title)}</b>\n"
        f"▶️ {ep_label} — <i>{html.escape(lang)}</i>\n\n"
        f"📌 {build_page_link_html()}"
    )


def build_channel_movie_caption_new(title, year, genre, country, rating, votes, overview, language, code) -> str:
    parts = []

    parts.append(f"🎬 <b>{html.escape(title or 'Film')}</b>")
    parts.append(f"🌐 <b>Til:</b> {html.escape(language or 'O\'zbek tilida')}")

    if genre:
        parts.append(f"🎭 <b>Janr:</b> {html.escape(genre)}")

    if year:
        parts.append(f"📅 <b>Yil:</b> {html.escape(str(year))}")

    if country:
        parts.append(f"🏳️ <b>Davlat:</b> {html.escape(country)}")

    if rating is not None:
        rating_str = f"{float(rating):.1f}/10"
        if votes:
            rating_str += f" ({int(votes):,} ovoz)"
        stars = "⭐" * min(5, int(float(rating) / 2))
        parts.append(f"{stars} <b>Reyting:</b> {html.escape(rating_str)}")

    if overview:
        parts.append("")
        parts.append(f"📝 <i>{html.escape(str(overview))}</i>")

    parts.append("")
    parts.append(f"🔖 <b>Kod:</b> <code>{html.escape(str(code))}</code>")
    parts.append("👇 <b>Ko'rish uchun tugmani bosing</b>")

    return "\n".join(parts)


def build_channel_series_caption_new(title, year, genre, country, rating, votes, overview, language, code, page_link_html) -> str:
    parts = []

    parts.append(f"📺 <b>{html.escape(title or 'Serial')}</b>")
    parts.append(f"🌐 <b>Til:</b> {html.escape(language or 'O\'zbek tilida')}")

    if genre:
        parts.append(f"🎭 <b>Janr:</b> {html.escape(genre)}")

    if year:
        parts.append(f"📅 <b>Yil:</b> {html.escape(str(year))}")

    if country:
        parts.append(f"🏳️ <b>Davlat:</b> {html.escape(country)}")

    if rating is not None:
        rating_str = f"{float(rating):.1f}/10"
        if votes:
            rating_str += f" ({int(votes):,} ovoz)"
        stars = "⭐" * min(5, int(float(rating) / 2))
        parts.append(f"{stars} <b>Reyting:</b> {html.escape(rating_str)}")

    if overview:
        parts.append("")
        parts.append(f"📝 <i>{html.escape(str(overview))}</i>")

    parts.append("")
    parts.append(f"🔖 <b>Kod:</b> <code>{html.escape(str(code))}</code>")
    parts.append(f"📌 {page_link_html}")

    return "\n".join(parts)


MEDIA_ERROR = (
    "😔 Voy, texnik muammo yuz berdi!\n\n"
    "Kino yoki qismni yuborib bo'lmadi. Admin bu haqda xabardor qilindi — "
    "tez orada tuzatamiz. Qayta urinib ko'ring! 🔄"
)

MEDIA_REPAIR_SUCCESS = (
    "✅ Muammo hal qilindi! Endi qayta yuborib ko'ring."
)


def build_nameless_caption_new(code: str, downloads: Optional[int] = None) -> str:
    parts = [
        "🎬 <b>Maxsus kino</b>",
        "",
        "👀 Bu kinoni to'liq ko'rish uchun quyidagi tugmani bosing!",
    ]
    if downloads is not None:
        parts.extend(["", f"⬇️ Yuklanishlar: <b>{int(downloads or 0)}</b>"])
    parts.extend(["", f"🔖 Kod: <code>{html.escape(str(code))}</code>"])
    return "\n".join(parts)


def premium_locked_text(title: str = "") -> str:
    name = f"«{title}»" if title else "Bu kontent"
    return (
        f"🔐 {name} — faqat <b>Premium</b> a'zolar uchun!\n\n"
        "⭐ <b>Premium obuna beradi:</b>\n"
        "🎬 Maxsus kino va seriallar — avval siz ko'rasiz\n"
        "🚫 Reklama yo'q — to'xtovsiz tomosha\n"
        "⚡️ Tezkor yuborish — bir zumda\n"
        "🏆 VIP support — har doim yoningizda\n\n"
        "👇 Hoziroq Premium oling va yangi tajribani his qiling!"
    )


PREMIUM_WELCOME = (
    "⭐ <b>Premium Obuna</b>\n\n"
    "🎬 Maxsus kino va seriallar\n"
    "🚫 Reklama yo'q — sof tomosha\n"
    "⚡️ Tezkor yuborish\n"
    "🏆 VIP support\n\n"
    "💛 Hamma imkoniyat — bitta obunada!\n\n"
    "Quyidan tarifni tanlang 👇"
)

PREMIUM_BALANCE = "👛 <b>Hisobingiz:</b> {balance} so'm"

PREMIUM_ACTIVATED = (
    "🎉 <b>Tabriklaymiz! Premium faollashtirildi!</b>\n\n"
    "⭐ Obuna muddat: <b>{until}</b>\n\n"
    "✅ Reklama o'chirildi\n"
    "🎬 Maxsus kontentlar ochildi\n"
    "⚡️ VIP rejimda xush kelibsiz!\n\n"
    "Endi barcha premium kinolar sizniki — tomosha boshlang 🍿"
)

PREMIUM_NOT_ENOUGH_BALANCE = (
    "💸 <b>Hisobda yetarli mablag' yo'q.</b>\n\n"
    "Kerak: <b>{price} so'm</b>\n"
    "Hisobda: <b>{balance} so'm</b>\n\n"
    "💳 Hisobni to'ldiring va premium oling! 👇"
)

PAYMENT_INSTRUCTIONS = (
    "💳 <b>To'lov ma'lumotlari</b>\n\n"
    "Karta: <code>{card_number}</code>\n"
    "Egasi: <b>{owner_name}</b>\n"
    "Summa: <b>{amount} so'm</b>\n\n"
    "⚠️ Aynan shu summani o'tkazing — boshqacha bo'lsa aniqlanmaydi!\n\n"
    "To'lovni amalga oshirgach, skrinshot yuboring 📸"
)

PAYMENT_RECEIVED = (
    "✅ Skrinshot qabul qilindi!\n\n"
    "📋 Order ID: <code>{order_id}</code>\n\n"
    "Admin tekshiradi va hisobingizga pul qo'shiladi. "
    "Bu odatda bir necha daqiqa oladi. ⏳"
)

PAYMENT_APPROVED = (
    "🎉 To'lov tasdiqlandi!\n\n"
    "Hisobingizga <b>{amount} so'm</b> qo'shildi.\n"
    "Endi premium obuna sotib olishingiz mumkin! ⭐"
)

PAYMENT_REJECTED = (
    "❌ Afsuski, to'lov tasdiqlanmadi.\n\n"
    "Sabab: {reason}\n\n"
    "Savollaringiz bo'lsa, adminga yozing."
)


HELP_TEXT = (
    "ℹ️ <b>Bot haqida</b>\n\n"
    "🎬 Bu bot orqali kino va seriallarni bepul yuklab olishingiz mumkin!\n\n"
    "<b>Qanday ishlaydi?</b>\n"
    "1️⃣ Bizning kanaldan kino kodini oling\n"
    "2️⃣ Kodini botga yuboring\n"
    "3️⃣ Kino yoki serial to'g'ridan-to'g'ri yuboriladi! 📥\n\n"
    "<b>Misollar:</b>\n"
    "• Kino kodi: <code>101</code>\n"
    "• Serial kodi: <code>1001</code>\n"
    "• Qism kodi: <code>1001-5</code> (5-qism)\n\n"
    "Muammo bo'lsa — adminimizga yozing 🛠"
)


BTN_WATCH_MOVIE = "▶️ Kinoni ko'rish"
BTN_WATCH_SERIES = "▶️ Serialni ko'rish"
BTN_WATCH_VIDEO = "▶️ Videoni ko'rish"
BTN_GET_CODES = "🎬 Kino kodlarini olish"
BTN_CHECK_SUB = "✅ A'zolikni tekshirish"
BTN_JOIN = "➕ Qo'shilish"
BTN_SHARE = "🔗 Do'stlarga ulashish"
BTN_HIDE = "🙈 Yashirish"
BTN_PREMIUM = "⭐ Premium olish"
BTN_BALANCE = "👛 Hisobim"
BTN_TOPUP = "💰 Hisob to'ldirish"
BTN_BACK = "↩️ Orqaga"
BTN_CANCEL_PAYMENT = "❌ Bekor qilish"
BTN_PAID = "💳 To'lovni qildim — skrinshot yuborish"
BTN_BUY_PLAN = "✅ Sotib olish"


def series_choose_episode_text(title: str, episode_count: int) -> str:
    return (
        f"📺 <b>{html.escape(title)}</b>\n\n"
        f"Jami {episode_count} ta qism mavjud.\n"
        "Qaysi qismni ko'rmoqchisiz? 👇"
    )

# ===================== END BOT MATNLARI =====================
def build_start_kb() -> InlineKeyboardMarkup:
    link = fmt_page_link()
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📥 Kodlarni olish", url=link)]
        ]
    )


def build_series_episode_label(series_code: str, episode_number: int, season_num: Optional[int] = None) -> str:
    if season_num:
        return f"{season_num}-fasl | {episode_number}-qism"
    return f"{episode_number}-qism"


def build_episode_caption(series_title: str, language: Optional[str], episode_number: int, season_num: Optional[int] = None, downloads: Optional[int] = None) -> str:
    lang = display_language(language)
    if season_num:
        ep_label = f"{season_num}-fasl | {episode_number}-qism"
    else:
        ep_label = f"{episode_number}-qism"

    parts = [
        f"📺 <b>{html.escape(series_title)}</b>",
        f"▶️ {ep_label} — <i>{html.escape(lang)}</i>",
    ]
    if downloads is not None:
        parts.append(f"⬇️ Yuklanishlar: <b>{int(downloads or 0)}</b>")
    parts.extend(["", f"📌 {build_page_link_html()}"])
    return "\n".join(parts)
def build_movie_caption(title: Optional[str], quality: Optional[str], language: Optional[str],
                        genre: Optional[str], country: Optional[str], year: Optional[str],
                        description: Optional[str], code: str, downloads: Optional[int] = None) -> str:
    parts = []
    if title:
        parts.append(f"🎬 <b>{html.escape(str(title))}</b>")
    else:
        parts.append("🎬 <b>Nomsiz kino</b>")

    parts.append("")

    if quality:
        parts.append(f"🖥 Sifat: <b>{html.escape(display_quality(quality))}</b>")

    if language:
        parts.append(f"🌐 Til: <b>{html.escape(display_language(language))}</b>")

    if genre:
        parts.append(f"🎭 Janr: {html.escape(str(genre))}")

    if country:
        parts.append(f"🏳️ Davlat: {html.escape(str(country))}")

    if year:
        parts.append(f"📅 Yil: {html.escape(str(year))}")

    if downloads is not None:
        parts.append(f"⬇️ Yuklanishlar: <b>{int(downloads or 0)}</b>")

    if description:
        parts.append("")
        parts.append(f"📖 <i>{html.escape(str(description))}</i>")

    parts.append("")
    parts.append(f"🔖 Kod: <code>{html.escape(str(code))}</code>")
    parts.append(f"📌 {build_page_link_html()}")
    return "\n".join(parts)
def build_movie_share_caption(code: str, title: Optional[str]) -> str:
    if title:
        return f"{title}\nKod: {code}"
    return f"Kod: {code}"


def parse_episode_range(text: str) -> Tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", text)
    if not m:
        raise ValueError("Diapazon noto'g'ri")
    a = int(m.group(1))
    b = int(m.group(2))
    if a <= 0 or b <= 0 or a > b:
        raise ValueError("Boshlanish va tugash noto'g'ri")
    return a, b


def ensure_parent(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)



def normalize_channel_input(val: str) -> str:
    v = safe_text(val)
    if v.startswith("https://t.me/"):
        v = v[len("https://t.me/"):]
    if v.startswith("http://t.me/"):
        v = v[len("http://t.me/"):]
    if v.startswith("t.me/"):
        v = v[len("t.me/"):]
    if v.startswith("@"):
        v = v[1:]
    return v.strip()


def normalize_social_link_key(val: str) -> str:
    v = safe_text(val).strip()
    if not v:
        return ""
    v = re.sub(r"^https?://", "", v, flags=re.IGNORECASE)
    v = v.replace("www.", "")
    v = v.rstrip("/")
    return v.lower()


def normalize_social_link_url(val: str) -> str:
    v = safe_text(val).strip()
    if not v:
        return ""
    if v.startswith("http://") or v.startswith("https://"):
        return v
    return f"https://{v.lstrip('/')}"


def truncate_text(text: Optional[str], limit: int = 700) -> Optional[str]:
    if not text:
        return None
    s = text.strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip() + "…"


def build_start_url(kind: str, code: str) -> str:
    prefix = {"movie": "m", "series": "s", "nameless": "n"}.get(kind, "m")
    # watch_bot_link sozlamasi bo'lsa — o'sha botga, aks holda o'zimizga
    custom_link = safe_text(settings_cache.get("watch_bot_link") or "")
    if custom_link:
        # custom_link = "https://t.me/OtherBot" yoki "@OtherBot" formatda
        if custom_link.startswith("https://t.me/"):
            username = custom_link[len("https://t.me/"):].split("/")[0].split("?")[0]
        elif custom_link.startswith("@"):
            username = custom_link[1:]
        else:
            username = custom_link.strip("@").split("/")[0]
    else:
        username = bot_identity.get("username") or "your_bot"
    payload = f"{prefix}-{code}"
    return f"https://t.me/{username}?start={payload}"


def get_search_link_url() -> Optional[str]:
    raw = safe_text(settings_cache.get("search_link") or "")
    if not raw:
        return None
    url = normalize_button_url(raw)
    return url or None


def build_search_link_row() -> Optional[List[InlineKeyboardButton]]:
    url = get_search_link_url()
    if not url:
        return None
    return [InlineKeyboardButton(text="🔍 Kinolarni qidirish", url=url)]


# ------------------------------------------------------------
# Ichki nomlash qoidasi:
# Yangi qo'shilgan helperlar alfavitning oxiriga yaqin prefikslar
# bilan yoziladi (omega/zeta), shunda keyingi AI ham bu bo'limni
# osongina topadi va eski handlerlar bilan chalkashtirmaydi.
# Har yangi katta versiya alohida faylga chiqadi: v1, v2, v3, v4, ...
# Bu yerda avvalgi nomlar buzilmaydi, faqat yangi qatlamlar qo'shiladi.
# ------------------------------------------------------------

def content_hide_is_enabled() -> bool:
    return safe_text(settings_cache.get("content_hide_enabled") or "0") == "1"


def content_hide_hours() -> int:
    raw = safe_text(settings_cache.get("content_hide_hours") or "3")
    try:
        value = int(raw)
    except Exception:
        value = 3
    return max(1, min(value, 168))


async def zeta_schedule_content_delete(chat_id: int, message_id: int, note_message_id: Optional[int], delay_hours: int) -> None:
    try:
        await asyncio.sleep(max(1, delay_hours) * 3600)
    except Exception:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass
    if note_message_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=note_message_id)
        except Exception:
            pass


async def omega_send_hidden_content_notice(user_id: int, sent_message: Any, kind_label: str) -> None:
    if not content_hide_is_enabled():
        return
    hours = content_hide_hours()
    note = (
        f"ℹ️ Eslatma: Bu <b>{html.escape(kind_label)}</b> <b>{hours}</b> soatdan keyin o'chiriladi."
    )
    note_msg = await safe_send(
        user_id,
        note,
        reply_to_message_id=getattr(sent_message, "message_id", None),
        parse_mode="HTML",
    )
    sent_id = getattr(sent_message, "message_id", None)
    note_id = getattr(note_msg, "message_id", None) if note_msg else None
    if sent_id:
        safe_create_task(zeta_schedule_content_delete(user_id, int(sent_id), note_id, hours), name=f"autodel-{user_id}-{sent_id}")


def build_public_inline_kb(kind: str, code: str) -> InlineKeyboardMarkup:
    """
    Kanal postiga inline tugmalar.
    Kino korish / Serial korish / Video korish.
    """
    start_url = build_start_url(kind, code)
    if kind == "movie":
        btn_text = BTN_WATCH_MOVIE
    elif kind == "series":
        btn_text = BTN_WATCH_SERIES
    elif kind == "nameless":
        btn_text = BTN_WATCH_VIDEO
    else:
        btn_text = "▶️ Ko'rish"
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text=btn_text, url=start_url)]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def build_yes_no_inline_kb(prefix: str, code: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Ha", callback_data=f"{prefix}:yes:{code}"),
                InlineKeyboardButton(text="❌ Yo'q", callback_data=f"{prefix}:no:{code}"),
            ]
        ]
    )


def extract_media_from_message(message: Message) -> Tuple[Optional[str], Optional[str]]:
    if message.video:
        return message.video.file_id, "video"
    if message.photo:
        return message.photo[-1].file_id, "photo"
    if message.document:
        return message.document.file_id, "document"
    if message.animation:
        return message.animation.file_id, "animation"
    if message.audio:
        return message.audio.file_id, "audio"
    if message.voice:
        return message.voice.file_id, "voice"
    return None, None

def has_recent_validation(subscribed: int, last_validated_at: Optional[datetime.datetime]) -> bool:
    if not subscribed or not last_validated_at:
        return False
    return (now_utc() - last_validated_at).total_seconds() < VALIDATION_TTL


async def ensure_user_subscription(user_id: int) -> Tuple[bool, List[Tuple[str, Optional[str], Optional[str], Optional[str]]]]:
    if await premium_user_has_active(user_id):
        return True, []
    subscribed, last_validated_at = await get_user_record_db(user_id)
    if has_recent_validation(subscribed, last_validated_at):
        return True, []
    ok, missing = await check_user_all(user_id)
    if ok:
        await update_user_last_validated(user_id, now_utc())
        return True, []
    await invalidate_user_subscription(user_id)
    return False, missing


def movie_caption_from_db(movie_row: Tuple[Any, ...], code: str, description_override: Optional[str] = None) -> str:
    title, _file_id, _file_type, year, genre, quality, language, description, country, downloads = movie_row
    description_value = description_override if description_override is not None else description
    return build_movie_caption(title, quality, language, genre, country, year, description_value, code, downloads=downloads)


async def edit_published_movie_caption(code: str, new_description: str) -> bool:
    post = await get_publish_post(code)
    movie = await get_movie_db(code)
    if not post or not movie:
        return False
    kind = post[0]
    status = post[2]
    channel_id = post[7]
    message_id = post[8]
    if kind != "movie" or status != "published" or not channel_id or not message_id:
        return False

    new_caption = movie_caption_from_db(movie, code, description_override=new_description)
    try:
        await bot.edit_message_caption(
            chat_id=channel_id,
            message_id=int(message_id),
            caption=new_caption,
            parse_mode="HTML",
            reply_markup=build_public_inline_kb("movie", code),
        )
    except Exception:
        logger.exception("edit_published_movie_caption failed")
        return False

    title, file_id, file_type, year, genre, quality, language, _description, country, downloads = movie
    await update_movie_meta_db(code, title, year, genre, quality, language, new_description, country)
    await update_publish_post_status(code, caption=new_caption)
    return True


async def publish_manual_wait_button_nameless_from_message(code: str, message: Message, replace_existing: bool = False) -> bool:
    publish_channel = safe_text(await settings_get("publish_channel"))
    if not publish_channel:
        return False

    if not await is_bot_admin_in_channel(publish_channel):
        await safe_send(ADMIN_ID, f"⚠️ Bot {publish_channel} kanalida admin emas yoki kanal topilmadi. Publish to'xtadi.")
        return False

    file_id, file_type = extract_media_from_message(message)
    if not file_id or not file_type:
        return False

    existing_post = await get_publish_post(code)
    if replace_existing and existing_post:
        old_channel_id = existing_post[7]
        old_message_id = existing_post[8]
        if old_channel_id and old_message_id:
            try:
                await bot.delete_message(chat_id=old_channel_id, message_id=int(old_message_id))
            except Exception:
                pass

    await add_movie_db(code, None, file_id, file_type, None, None, None, None, None, None, str(message.chat.id), message.message_id)

    caption = build_channel_nameless_caption(code)
    try:
        sent = None
        if file_type == "video":
            sent = await bot.send_video(
                publish_channel,
                file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("nameless", code),
                supports_streaming=True,
            )
        elif file_type == "photo":
            sent = await bot.send_photo(
                publish_channel,
                file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("nameless", code),
            )
        elif file_type == "animation":
            sent = await bot.send_animation(
                publish_channel,
                file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("nameless", code),
            )
        elif file_type == "document":
            sent = await bot.send_document(
                publish_channel,
                file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("nameless", code),
            )
        else:
            return False
    except Exception:
        logger.exception("publish_manual_wait_button_nameless_from_message failed")
        return False

    await upsert_publish_post(
        kind="nameless",
        code=code,
        status="published",
        channel_id=publish_channel,
        message_id=sent.message_id if sent else None,
        caption=caption,
    )
    return True


async def queue_old_content_for_publish() -> Tuple[int, int]:
    queued = 0
    skipped = 0

    async def _queue_one(kind: str, code: str, source_title: Optional[str]):
        nonlocal queued, skipped
        post = await get_publish_post(code)
        if post and safe_text(post[2]) == "published":
            skipped += 1
            return
        if post and safe_text(post[2]) in {"queued", "pending_review", "failed_preview", "failed"}:
            skipped += 1
            return
        await queue_publish(kind, code, source_title=source_title)
        queued += 1

    movies = await list_movies_db(limit=5000)
    for row in movies:
        code = str(row[0])
        title = row[1]
        await _queue_one("movie", code, title)

    series = await list_series_db(limit=5000)
    for row in series:
        code = str(row[0])
        title = row[1]
        await _queue_one("series", code, title)

    return queued, skipped



async def tg_api_json(method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    timeout = aiohttp.ClientTimeout(total=120)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, data=payload or {}) as resp:
            try:
                data = await resp.json(content_type=None)
            except Exception:
                try:
                    text = await resp.text()
                except Exception:
                    text = ""
                data = {"ok": False, "description": text or f"HTTP {resp.status}"}
            if resp.status >= 400 and not data.get("ok"):
                return data
            return data


async def tg_get_me() -> Dict[str, Any]:
    try:
        res = await tg_api_json("getMe")
        if res.get("ok"):
            return res.get("result", {}) or {}
    except Exception:
        logger.exception("getMe failed")
    return {}


async def tg_get_file_path(file_id: str) -> Optional[str]:
    try:
        res = await tg_api_json("getFile", {"file_id": file_id})
        if res.get("ok"):
            return (res.get("result") or {}).get("file_path")
    except Exception:
        logger.exception("getFile failed")
    return None


async def download_telegram_file(file_id: str, destination: Path) -> bool:
    file_id = safe_text(file_id)
    if not file_id:
        logger.error("download_telegram_file: file_id bo'sh")
        return False

    try:
        ensure_parent(str(destination))

        # Aiogram'ning o'z API chaqiruvi avval sinab ko'riladi.
        # Bu manual HTTP qatlamidan ko'ra barqarorroq bo'lishi mumkin.
        tg_file = await bot.get_file(file_id)
        file_path = safe_text(getattr(tg_file, "file_path", None))
        if not file_path:
            logger.error("download_telegram_file: file_path topilmadi. file_id=%r", file_id)
            return False

        # Faylni localga yuklab olamiz.
        await bot.download_file(file_path, destination=destination)
        if not destination.exists() or destination.stat().st_size <= 0:
            logger.error("download_telegram_file: yuklangan fayl bo'sh. file_id=%r", file_id)
            return False
        return True
    except Exception:
        logger.exception("download_telegram_file failed. file_id=%r", file_id)
        return False


def get_nameless_source_path(code: str, file_type: Optional[str] = None) -> Path:
    code = safe_text(code) or "unknown"
    suffix = ".mp4"
    ft = safe_text(file_type).lower()
    if ft == "document":
        suffix = ".bin"
    elif ft == "animation":
        suffix = ".mp4"
    elif ft == "video":
        suffix = ".mp4"
    return NAMLESS_CACHE_DIR / code / f"source{suffix}"


async def cache_nameless_source(code: str, file_id: str, file_type: str) -> Tuple[bool, Optional[str], Optional[Path]]:
    source_path = get_nameless_source_path(code, file_type)
    try:
        ensure_parent(str(source_path))
        ok = await download_telegram_file(file_id, source_path)
        if not ok:
            return False, "Telegram faylni localga yuklab bo'lmadi", None
        return True, None, source_path
    except Exception as exc:
        logger.exception("cache_nameless_source failed. code=%s", code)
        return False, str(exc) or "cache yaratishda xatolik", None


def cleanup_nameless_cache(code: str) -> None:
    code = safe_text(code) or "unknown"
    root = NAMLESS_CACHE_DIR / code
    try:
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
    except Exception:
        pass


async def translate_text(text: Optional[str], target: str = "en") -> Optional[str]:
    s = safe_text(text)
    if not s:
        return None
    url = "https://translate.googleapis.com/translate_a/single"
    params = {"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": s}
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, params=params) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
        translated = "".join(part[0] for part in data[0] if part and part[0])
        return translated.strip() or None
    except Exception:
        logger.exception("translate_text failed")
        return None


async def tmdb_request(path: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not TMDB_API_KEY:
        return None
    url = f"https://api.themoviedb.org/3{path}"
    q = dict(params)
    q["api_key"] = TMDB_API_KEY
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, params=q) as resp:
                resp.raise_for_status()
                return await resp.json()
    except Exception:
        logger.exception("TMDb request failed: %s", path)
        return None



async def tmdb_search(kind: str, query: str) -> Optional[Dict[str, Any]]:
    path = "/search/movie" if kind == "movie" else "/search/tv"
    data = await tmdb_request(path, {"query": query, "language": TMDB_LANGUAGE, "include_adult": "false", "page": 1})
    if not data:
        return None
    results = data.get("results") or []
    if not results:
        return None
    return results[0]


async def tmdb_search_candidates(kind: str, query: str, limit: int = 8) -> List[Dict[str, Any]]:
    path = "/search/movie" if kind == "movie" else "/search/tv"
    data = await tmdb_request(path, {"query": query, "language": TMDB_LANGUAGE, "include_adult": "false", "page": 1})
    if not data:
        return []
    results = data.get("results") or []
    if not results:
        return []
    return [item for item in results[:limit] if isinstance(item, dict) and item.get("id")]


async def tmdb_details(kind: str, tmdb_id: int) -> Optional[Dict[str, Any]]:
    path = "/movie/{}".format(int(tmdb_id)) if safe_text(kind) == "movie" else "/tv/{}".format(int(tmdb_id))
    data = await tmdb_request(path, {"language": TMDB_LANGUAGE, "append_to_response": "videos,images,external_ids"})
    if not data or not isinstance(data, dict):
        return None
    return data


# ─────────────────────────────────────────────
# TMDb Treyler yordamchi funksiyalari
# ─────────────────────────────────────────────

async def tmdb_fetch_videos(kind: str, tmdb_id: int) -> List[Dict[str, Any]]:
    """TMDb /videos endpointidan barcha videolarni oladi."""
    path = f"/movie/{tmdb_id}/videos" if kind == "movie" else f"/tv/{tmdb_id}/videos"
    data = await tmdb_request(path, {"language": "en-US"})
    if not data:
        return []
    return [v for v in (data.get("results") or []) if isinstance(v, dict)]


def _pick_best_trailer(videos: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """YouTube official trailerlardan eng yaxshisini tanlaydi.

    Tartiblash: Official Trailer > Trailer > Teaser, so'ng eng yuqori
    view_count yoki birinchisi.
    """
    if not videos:
        return None
    yt = [v for v in videos if v.get("site") == "YouTube" and v.get("key")]
    if not yt:
        return None

    def _priority(v: Dict[str, Any]) -> int:
        name = (v.get("name") or "").lower()
        vtype = (v.get("type") or "").lower()
        p = 0
        if vtype == "trailer":
            p += 10
        elif vtype == "teaser":
            p += 5
        if "official" in name:
            p += 3
        if "trailer" in name:
            p += 2
        return p

    yt.sort(key=_priority, reverse=True)
    return yt[0]


def youtube_watch_url(key: str) -> str:
    return f"https://www.youtube.com/watch?v={key}"


async def fetch_trailer_for_code(code: str, kind: str) -> Optional[Dict[str, Any]]:
    """Kod bo'yicha TMDb ID ni topib, treyler key'ini qaytaradi.

    Returns dict: {"youtube_key": str, "youtube_url": str, "title": str, "tmdb_id": int}
    yoki None.
    """
    tmdb_id: Optional[int] = None
    title_for_search: Optional[str] = None

    post = await get_publish_post(code)
    if post and post[11]:
        try:
            tmdb_id = int(post[11])
        except Exception:
            pass

    if not tmdb_id:
        if kind == "movie":
            mv = await get_movie_db(code)
            if mv:
                title_for_search = safe_text(mv[0])
        else:
            meta = await get_series_meta(code)
            if meta:
                title_for_search = safe_text(meta[0])

        if title_for_search:
            candidate = await tmdb_search(kind, title_for_search)
            if candidate and candidate.get("id"):
                tmdb_id = int(candidate["id"])

    if not tmdb_id:
        return None

    videos = await tmdb_fetch_videos(kind, tmdb_id)
    best = _pick_best_trailer(videos)
    if not best:
        return None

    key = best["key"]
    title_val = best.get("name") or "Treyler"
    return {
        "youtube_key": key,
        "youtube_url": youtube_watch_url(key),
        "title": title_val,
        "tmdb_id": tmdb_id,
    }


# ─────────────────────────────────────────────
# Treyler DB operatsiyalari
# ─────────────────────────────────────────────

async def get_trailer_cache(code: str) -> Optional[Tuple[Any, ...]]:
    """trailers jadvalidan qatorni qaytaradi.

    Columns(idx): 0=code,1=kind,2=tmdb_id,3=youtube_key,4=youtube_url,
                  5=backup_chat_id,6=backup_message_id,7=title,
                  8=manually_set,9=updated_at
    """
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT code,kind,tmdb_id,youtube_key,youtube_url,"
            "backup_chat_id,backup_message_id,title,manually_set,updated_at "
            "FROM trailers WHERE code=?",
            (safe_text(code),),
        )
        return await cur.fetchone()


async def upsert_trailer_cache(
    code: str,
    kind: str,
    tmdb_id: Optional[int] = None,
    youtube_key: Optional[str] = None,
    youtube_url: Optional[str] = None,
    backup_chat_id: Optional[str] = None,
    backup_message_id: Optional[int] = None,
    title: Optional[str] = None,
    manually_set: bool = False,
) -> None:
    """Treyler ma'lumotlarini yozadi. manually_set=True bo'lsa boshqa
    avtomatik funksiyalar ustidan yoza olmaydi."""
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO trailers(
                code,kind,tmdb_id,youtube_key,youtube_url,
                backup_chat_id,backup_message_id,title,manually_set,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(code) DO UPDATE SET
                kind        = excluded.kind,
                tmdb_id     = COALESCE(excluded.tmdb_id,     trailers.tmdb_id),
                youtube_key = COALESCE(excluded.youtube_key, trailers.youtube_key),
                youtube_url = COALESCE(excluded.youtube_url, trailers.youtube_url),
                backup_chat_id    = COALESCE(excluded.backup_chat_id,    trailers.backup_chat_id),
                backup_message_id = COALESCE(excluded.backup_message_id, trailers.backup_message_id),
                title       = COALESCE(excluded.title,       trailers.title),
                manually_set = CASE WHEN excluded.manually_set=1 THEN 1
                                    ELSE trailers.manually_set END,
                updated_at  = excluded.updated_at
            """,
            (
                safe_text(code), safe_text(kind),
                int(tmdb_id) if tmdb_id is not None else None,
                safe_text(youtube_key) or None,
                safe_text(youtube_url) or None,
                safe_text(backup_chat_id) or None,
                int(backup_message_id) if backup_message_id is not None else None,
                safe_text(title) or None,
                1 if manually_set else 0,
                now_utc().isoformat(),
            ),
        )
        await db.commit()


async def delete_trailer_cache(code: str) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM trailers WHERE code=?", (safe_text(code),))
        await db.commit()


async def ensure_trailer_backup(code: str, kind: str) -> Optional[Tuple[Optional[str], Optional[int]]]:
    """Treyler backup_chat_id + backup_message_id ni qaytaradi.

    Agar backup yo'q bo'lsa — TMDb dan topib backup kanalga yuboradi va
    trailers jadvalini yangilaydi.

    Returns: (backup_chat_id, backup_message_id) yoki None.
    """
    cached = await get_trailer_cache(code)
    backup_chat = safe_text(cached[5]) if cached and len(cached) > 5 else None
    backup_msg  = int(cached[6]) if cached and len(cached) > 6 and cached[6] is not None else None
    yt_url      = safe_text(cached[4]) if cached and len(cached) > 4 else None
    yt_key      = safe_text(cached[3]) if cached and len(cached) > 3 else None

    if backup_chat and backup_msg:
        return backup_chat, backup_msg

    # Backup yo'q — treyler URL olish
    if not yt_url:
        info = await fetch_trailer_for_code(code, kind)
        if not info:
            return None
        yt_key = info["youtube_key"]
        yt_url = info["youtube_url"]
        await upsert_trailer_cache(
            code, kind,
            tmdb_id=info.get("tmdb_id"),
            youtube_key=yt_key,
            youtube_url=yt_url,
            title=info.get("title"),
            manually_set=False,
        )

    # Backup kanalga "Treyler" xabarini yuborish
    backup_channels = await get_active_backup_channel_ids()
    if not backup_channels:
        # Backup kanal yo'q — URL ni to'g'ridan qaytaramiz (inline tugma bo'ladi)
        return None

    bc = backup_channels[0]
    try:
        cached_now = await get_trailer_cache(code)
        trl_title = safe_text(cached_now[7]) if cached_now and len(cached_now) > 7 else "Treyler"
        kind_label = "🎬 Film" if kind == "movie" else "📺 Serial"
        bsent = await bot.send_message(
            bc,
            (
                f'{kind_label} treyleri: <a href="' + yt_url + '">' + html.escape(trl_title) + '</a>\n'
                f'🔖 Kod: <code>{code}</code>'
            ),
            parse_mode="HTML",
            disable_web_page_preview=False,
        )
        if bsent:
            await upsert_trailer_cache(
                code, kind,
                backup_chat_id=str(bc),
                backup_message_id=bsent.message_id,
                manually_set=False,
            )
            return str(bc), bsent.message_id
    except Exception:
        logger.exception("ensure_trailer_backup: backup kanalga yuborishda xatolik code=%s", code)

    return None


async def send_trailer_to_user(user_id: int, code: str, kind: str) -> bool:
    """Foydalanuvchiga treylerni yuboradi.

    Tartib:
    1. Backup kanaldan copy_message
    2. Backup yo'q → YouTube URL bilan inline tugma yuborish
    3. Treyler umuman topilmasa → xato xabari
    """
    if kind not in {"movie", "series"}:
        return False
    # Treyler URL ni olishdan oldin backup ni tayyorlaymiz
    backup = await ensure_trailer_backup(code, kind)
    cached = await get_trailer_cache(code)
    yt_url = safe_text(cached[4]) if cached and len(cached) > 4 else None
    trl_title = safe_text(cached[7]) if cached and len(cached) > 7 else "Treyler"

    if not yt_url and backup is None:
        await safe_send(user_id, "⚠️ Bu uchun treyler topilmadi.")
        return False

    kind_label = "🎬" if kind == "movie" else "📺"

    # Backup mavjud bo'lsa copy_message
    if backup:
        backup_chat_id, backup_msg_id = backup
        try:
            await bot.copy_message(
                chat_id=user_id,
                from_chat_id=backup_chat_id,
                message_id=backup_msg_id,
            )
            return True
        except Exception:
            logger.info("send_trailer_to_user: copy_message failed, fallback to URL")

    # Fallback: YouTube URL bilan inline tugma
    if yt_url:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=f"▶️ {kind_label} Treylerni ko'rish",
                url=yt_url,
            )
        ]])
        await safe_send(
            user_id,
            f"{kind_label} <b>Treyler</b>: {html.escape(trl_title)}",
            reply_markup=kb,
        )
        return True

    await safe_send(user_id, "⚠️ Treyler topilmadi.")
    return False


def _tmdb_normalize_text(value: Optional[str]) -> str:
    text = safe_text(value).lower()
    text = re.sub(r"[^\w\s\u0400-\u04FF\u0500-\u052F\u0600-\u06FF]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _normalize_tmdb_match_text(value: Optional[str]) -> str:
    return _tmdb_normalize_text(value)


def _compact_tmdb_key(value: Optional[str]) -> str:
    return re.sub(r"\s+", "", _tmdb_normalize_text(value))


def _extract_year_from_title(title: str) -> Optional[int]:
    m = re.search(r"(19\d{2}|20\d{2})", safe_text(title))
    if not m:
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None


async def wikipedia_search_titles(query: str, limit: int = 6) -> List[str]:
    query = safe_text(query)
    if not query:
        return []
    try:
        url = "https://en.wikipedia.org/w/api.php"
        params = {
            "action": "opensearch",
            "search": query,
            "limit": limit,
            "namespace": 0,
            "format": "json",
        }
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, params=params) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
        titles = data[1] if isinstance(data, list) and len(data) > 1 else []
        out: List[str] = []
        for title in titles or []:
            s = safe_text(title)
            if s and s not in out:
                out.append(s)
        return out
    except Exception:
        return []


def _score_tmdb_match(
    kind: str,
    details: Dict[str, Any],
    source_title: str,
    candidate_query: str,
    local_duration_minutes: Optional[int] = None,
    local_episode_count: Optional[int] = None,
) -> Optional[int]:
    kind = safe_text(kind)
    source_key = _tmdb_normalize_text(source_title).replace(' ', '')
    candidate_key = _tmdb_normalize_text(candidate_query).replace(' ', '')
    title_value = details.get("title") if kind == "movie" else (details.get("name") or details.get("original_name"))
    title_key = _tmdb_normalize_text(title_value).replace(' ', '')
    original_key = _tmdb_normalize_text(details.get("original_title") if kind == "movie" else details.get("original_name")).replace(' ', '')
    full_key = title_key or original_key
    if not full_key:
        return None

    score = 0
    if source_key and full_key == source_key:
        score -= 40
    elif source_key and (source_key in full_key or full_key in source_key):
        score -= 15
    elif candidate_key and full_key == candidate_key:
        score -= 18
    elif candidate_key and (candidate_key in full_key or full_key in candidate_key):
        score -= 6
    else:
        score += 10

    year = _extract_year_from_title(source_title)
    if kind == "movie":
        release_date = safe_text(details.get("release_date"))
        if year and release_date[:4].isdigit():
            try:
                score += 0 if int(release_date[:4]) == year else 6
            except Exception:
                pass
        runtime = details.get("runtime")
        if local_duration_minutes is not None and runtime:
            try:
                diff = abs(int(runtime) - int(local_duration_minutes))
                if diff > 5:
                    return None
                score += diff
            except Exception:
                pass
    else:
        first_air_date = safe_text(details.get("first_air_date"))
        if year and first_air_date[:4].isdigit():
            try:
                score += 0 if int(first_air_date[:4]) == year else 4
            except Exception:
                pass
        total_eps = details.get("number_of_episodes")
        if local_episode_count is not None and total_eps is not None:
            try:
                diff = abs(int(total_eps) - int(local_episode_count))
                if diff > 5:
                    return None
                score += diff * 2
            except Exception:
                pass

    vote_average = details.get("vote_average")
    vote_count = details.get("vote_count")
    if isinstance(vote_average, (int, float)):
        score -= min(5, int(float(vote_average)))
    if isinstance(vote_count, int):
        if vote_count >= 1000:
            score -= 3
        elif vote_count >= 100:
            score -= 1
    return score




def safe_create_task(coro, *, name: Optional[str] = None) -> asyncio.Task:
    """asyncio.create_task() o'rovi — xatolarni jimgina yo'qotmaslik uchun.
    Fire-and-forget tasklarda xato bo'lsa, log yoziladi."""
    task = asyncio.create_task(coro, name=name)
    def _on_done(t: asyncio.Task) -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.exception(
                "safe_create_task '%s' kutilmagan xatolik bilan tugadi: %s",
                t.get_name(), exc,
                exc_info=exc,
            )
    task.add_done_callback(_on_done)
    return task


TMDB_VARIANT_PAGE_SIZE = 10
TMDB_VARIANT_MAX_RESULTS = 10
TMDB_VARIANT_SESSION_PREFIX = "tmdbv"
tmdb_variant_sessions: Dict[str, Dict[str, Any]] = {}


def _tmdb_kind_label(kind: str) -> str:
    return "Film" if safe_text(kind) == "movie" else "Serial"


def _tmdb_kind_short(kind: str) -> str:
    return "movie" if safe_text(kind) == "movie" else "series"


def _tmdb_title_from_details(kind: str, details: Dict[str, Any]) -> str:
    if safe_text(kind) == "movie":
        return safe_text(details.get("title") or details.get("original_title"))
    return safe_text(details.get("name") or details.get("original_name"))


def _tmdb_country_from_details(kind: str, details: Dict[str, Any]) -> str:
    if safe_text(kind) == "movie":
        countries = normalize_tmdb_name_list(details.get("production_countries"))
    else:
        countries = normalize_tmdb_name_list(details.get("origin_country"))
        if not countries:
            countries = normalize_tmdb_name_list(details.get("production_countries"))
    return ", ".join(countries) if countries else "-"


def _tmdb_year_from_details(kind: str, details: Dict[str, Any]) -> str:
    if safe_text(kind) == "movie":
        return safe_text((details.get("release_date") or "")[:4]) or "-"
    return safe_text((details.get("first_air_date") or "")[:4]) or "-"


def _tmdb_runtime_text(kind: str, details: Dict[str, Any]) -> str:
    if safe_text(kind) == "movie":
        runtime = details.get("runtime")
        try:
            if runtime is None:
                return "-"
            minutes = int(runtime)
            return f"{minutes // 60} soat {minutes % 60} daqiqa" if minutes >= 60 else f"{minutes} daqiqa"
        except Exception:
            return "-"
    eps = details.get("number_of_episodes")
    seasons = details.get("number_of_seasons")
    parts = []
    try:
        if seasons is not None:
            parts.append(f"{int(seasons)} fasl")
    except Exception:
        pass
    try:
        if eps is not None:
            parts.append(f"{int(eps)} qism")
    except Exception:
        pass
    return " | ".join(parts) if parts else "-"


def _tmdb_variant_line(kind: str, idx: int, details: Dict[str, Any]) -> str:
    title = _tmdb_title_from_details(kind, details) or "-"
    year = _tmdb_year_from_details(kind, details)
    country = _tmdb_country_from_details(kind, details)
    runtime = _tmdb_runtime_text(kind, details)
    score = details.get("_tmdb_score")
    score_text = f" | score: {score}" if isinstance(score, (int, float)) else ""
    return f"{idx}. {title} — {year} — {country} — {runtime}{score_text}"


def _tmdb_variant_session_key(admin_id: int, action: str, code: str, title: str) -> str:
    base = f"{admin_id}:{action}:{code}:{safe_text(title)}:{now_utc().isoformat()}"
    digest = hashlib.sha1(base.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"{TMDB_VARIANT_SESSION_PREFIX}{digest}"


def _tmdb_store_session(session_id: str, data: Dict[str, Any]) -> None:
    tmdb_variant_sessions[session_id] = data


def _tmdb_get_session(session_id: str) -> Optional[Dict[str, Any]]:
    return tmdb_variant_sessions.get(session_id)


TMDB_SESSION_TTL_SECONDS = 3600  # 1 soat

def _tmdb_clear_session(session_id: str) -> None:
    tmdb_variant_sessions.pop(session_id, None)


def _tmdb_cleanup_expired_sessions() -> int:
    """Muddati o'tgan (1 soatdan eski) sessionlarni xotiradan tozalaydi."""
    now = now_utc()
    expired = []
    for sid, session in tmdb_variant_sessions.items():
        try:
            created_at_str = session.get("created_at")
            if not created_at_str:
                expired.append(sid)
                continue
            created_at = datetime.datetime.fromisoformat(created_at_str)
            if not created_at.tzinfo:
                created_at = created_at.replace(tzinfo=datetime.timezone.utc)
            if (now - created_at).total_seconds() > TMDB_SESSION_TTL_SECONDS:
                expired.append(sid)
        except Exception:
            expired.append(sid)
    for sid in expired:
        tmdb_variant_sessions.pop(sid, None)
    if expired:
        logger.info("tmdb_variant_sessions: %d eskirgan session tozalandi.", len(expired))
    return len(expired)


def _tmdb_variants_keyboard(session_id: str, candidates: List[Dict[str, Any]], offset: int = 0) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    chunk = candidates[offset: offset + TMDB_VARIANT_PAGE_SIZE]
    for local_idx, _item in enumerate(chunk, start=1):
        absolute_idx = offset + local_idx - 1
        rows.append([InlineKeyboardButton(text=str(local_idx), callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:pick:{absolute_idx}")])

    nav: List[InlineKeyboardButton] = []
    if offset > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Ortga", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:page:{max(0, offset - TMDB_VARIANT_PAGE_SIZE)}"))
    nav.append(InlineKeyboardButton(text="🔄 Yangilash", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:refresh:{offset}"))
    if offset + TMDB_VARIANT_PAGE_SIZE < len(candidates):
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:page:{offset + TMDB_VARIANT_PAGE_SIZE}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="✏️ Nomni qayta yozish", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:rename")])
    rows.append([InlineKeyboardButton(text="↩️ Orqaga", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _tmdb_choice_keyboard(session_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🧠 Auto (taxminan)", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:auto"),
                InlineKeyboardButton(text="🧭 Manual (10 ta)", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:manual"),
            ],
            [InlineKeyboardButton(text="✏️ Nomni qayta yozish", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:rename")],
            [InlineKeyboardButton(text="↩️ Orqaga", callback_data=f"{TMDB_VARIANT_SESSION_PREFIX}:{session_id}:back")],
        ]
    )


def _tmdb_variants_text(kind: str, source_title: str, candidates: List[Dict[str, Any]], offset: int = 0) -> str:
    kind_label = _tmdb_kind_label(kind)
    lines = [
        f"🔎 {kind_label} uchun top 10 varyant",
        f"• Kiruvchi nom: {safe_text(source_title) or '-'}",
        "",
    ]
    chunk = candidates[offset: offset + TMDB_VARIANT_PAGE_SIZE]
    if not chunk:
        lines.append("Variant topilmadi.")
    else:
        for local_idx, item in enumerate(chunk, start=1):
            lines.append(_tmdb_variant_line(kind, local_idx + offset, item))
    lines.append("")
    lines.append("Pastdagi tugmalardan birini tanlang.")
    return "\n".join(lines)


async def _tmdb_build_candidate_queries(source_title: str) -> List[str]:
    raw = safe_text(source_title)
    if not raw:
        return []

    queries: List[str] = []

    def add(q: Optional[str]) -> None:
        q_s = safe_text(q)
        if q_s and q_s.lower() not in {x.lower() for x in queries}:
            queries.append(q_s)

    def normalize_text(value: Optional[str]) -> str:
        try:
            return _tmdb_normalize_text(value)
        except Exception:
            return safe_text(value).lower().strip()

    add(raw)
    add(re.sub(r"\s+", " ", raw).strip())
    add(re.sub(r"[_\-]+", " ", raw))
    add(normalize_text(raw))
    add(normalize_text(raw).title())

    # Tarjima fallback: faqat ishlasa qo‘shamiz, ishlamasa bot yiqilmaydi.
    for lang in ("en", "ru", "uz"):
        tr = None
        try:
            tr = await translate_text(raw, lang)
        except Exception:
            tr = None
        add(tr)
        if tr:
            add(re.sub(r"[_\-]+", " ", tr))
            add(normalize_text(tr))

    # Wikipedia bosqichi ixtiyoriy: nom bo‘lmasa yoki helper yo‘q bo‘lsa, shunchaki o‘tkazib yuboradi.
    wiki_search = globals().get("wikipedia_search_titles")
    if callable(wiki_search):
        try:
            wiki_titles = await wiki_search(raw)
        except Exception:
            wiki_titles = []
        for wiki_title in wiki_titles or []:
            add(wiki_title)

    cleaned = re.sub(r"[\[\]\(\)\{\}\|]", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    add(cleaned)

    # Qo'shimcha xavfsiz fallbacklar: qidiruv bo‘sh qolmasin.
    compact = normalize_text(raw).replace(" ", "")
    if compact:
        add(compact)
        if len(compact) > 6:
            add(compact[: min(len(compact), 32)])

    return queries[:18]


async def resolve_tmdb_candidates(
    kind: str,
    source_title: str,
    local_duration_minutes: Optional[int] = None,
    local_episode_count: Optional[int] = None,
    limit: int = TMDB_VARIANT_MAX_RESULTS,
) -> List[Dict[str, Any]]:
    kind = safe_text(kind)
    source_title = safe_text(source_title)
    if not kind or not source_title:
        return []

    candidate_queries = await _tmdb_build_candidate_queries(source_title)
    seen_ids: set[int] = set()
    scored: List[Dict[str, Any]] = []

    for query in candidate_queries:
        try:
            results = await tmdb_search_candidates(kind, query, limit=12)
        except Exception:
            results = []

        for item in results:
            try:
                tmdb_id_int = int(item.get("id"))
            except Exception:
                continue
            if tmdb_id_int in seen_ids:
                continue
            seen_ids.add(tmdb_id_int)

            details = await tmdb_details(kind, tmdb_id_int)
            if not details:
                continue

            score = _score_tmdb_match(
                kind,
                details,
                source_title=source_title,
                candidate_query=query,
                local_duration_minutes=local_duration_minutes,
                local_episode_count=local_episode_count,
            )
            if score is None:
                continue

            enriched = dict(details)
            enriched["_tmdb_score"] = score
            enriched["_tmdb_query"] = query
            scored.append(enriched)

    scored.sort(key=lambda d: (
        int(d.get("_tmdb_score", 10**9)) if isinstance(d.get("_tmdb_score"), (int, float)) else 10**9,
        safe_text(_tmdb_title_from_details(kind, d)).lower(),
        int(d.get("id") or 10**9),
    ))

    return scored[: max(1, int(limit))]


async def resolve_tmdb(
    kind: str,
    source_title: str,
    local_duration_minutes: Optional[int] = None,
    local_episode_count: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    candidates = await resolve_tmdb_candidates(
        kind,
        source_title,
        local_duration_minutes=local_duration_minutes,
        local_episode_count=local_episode_count,
        limit=1,
    )
    return candidates[0] if candidates else None



async def _tmdb_start_selection_session(
    admin_id: int,
    action: str,
    kind: str,
    source_title: str,
    payload: Dict[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    session_id = _tmdb_variant_session_key(admin_id, action, safe_text(payload.get("code")) or "-", source_title)
    session = {
        "session_id": session_id,
        "admin_id": admin_id,
        "action": action,
        "kind": safe_text(kind),
        "source_title": safe_text(source_title),
        "payload": dict(payload),
        "offset": 0,
        "stage": "choice",
        "created_at": now_utc().isoformat(),
    }
    _tmdb_store_session(session_id, session)
    return session_id, session


async def _tmdb_render_choice_message(session: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    kind = safe_text(session.get("kind"))
    source_title = safe_text(session.get("source_title"))
    action = safe_text(session.get("action"))
    title = "Top 10 varyant"
    if action == "fix_post":
        title = "Top 10 varyant — postni tuzatish"
    elif action == "add_movie":
        title = "Top 10 varyant — kino qo'shish"
    elif action == "add_series":
        title = "Top 10 varyant — serial qo'shish"
    text = (
        f"🔎 {title}\n"
        f"• Nom: {source_title or '-'}\n"
        f"• Tur: {_tmdb_kind_label(kind)}\n\n"
        "Auto tanlasangiz bot eng yaqin variantni oladi.\n"
        "Manual tanlasangiz 10 ta taxmin ichidan tanlaysiz."
    )
    return text, _tmdb_choice_keyboard(session["session_id"])


async def _tmdb_build_manual_results(session: Dict[str, Any], refresh: bool = False) -> List[Dict[str, Any]]:
    kind = safe_text(session.get("kind"))
    source_title = safe_text(session.get("source_title"))
    payload = session.get("payload") or {}
    limit = int(payload.get("limit") or max(TMDB_VARIANT_MAX_RESULTS, 50))
    local_duration_minutes = payload.get("local_duration_minutes")
    local_episode_count = payload.get("local_episode_count")
    results = await resolve_tmdb_candidates(
        kind,
        source_title,
        local_duration_minutes=local_duration_minutes,
        local_episode_count=local_episode_count,
        limit=limit,
    )
    session["candidates"] = results
    session["offset"] = 0
    session["stage"] = "variants"
    session["refresh_at"] = now_utc().isoformat()
    session["refresh_requested"] = bool(refresh)
    _tmdb_store_session(session["session_id"], session)
    return results


def _tmdb_variants_keyboard_for_session(session: Dict[str, Any]) -> InlineKeyboardMarkup:
    candidates = session.get("candidates") or []
    offset = int(session.get("offset") or 0)
    return _tmdb_variants_keyboard(session["session_id"], candidates, offset=offset)


async def _tmdb_edit_call_message(call: CallbackQuery, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None) -> None:
    try:
        await call.message.edit_text(text, reply_markup=reply_markup, disable_web_page_preview=True)
    except Exception:
        try:
            await safe_send(call.from_user.id, text, reply_markup=reply_markup)
        except Exception:
            pass


async def _tmdb_finalize_auto_or_manual(session: Dict[str, Any], details: Dict[str, Any]) -> bool:
    action = safe_text(session.get("action"))
    admin_id = int(session.get("admin_id") or 0)
    if action == "fix_post":
        return await _finalize_fix_post_tmdb(session, details)
    if action == "preview_sozlash":
        return await _finalize_preview_sozlash_tmdb(session, details)
    if action == "add_movie":
        return await _finalize_add_movie_tmdb(session, details)
    if action == "add_series":
        return await _finalize_add_series_tmdb(session, details)
    return False


async def _finalize_preview_sozlash_tmdb(session: Dict[str, Any], details: Dict[str, Any]) -> bool:
    """Preview sozlash: serial uchun yangi poster va caption olib, preview cache + backup kanalga saqlaydi.
    Hech qaysi publish_posts yozuviga va eskirgan TMDb logikasiga halaqit bermaydi.
    """
    admin_id = int(session.get("admin_id") or 0)
    payload = session.get("payload") or {}
    code = safe_text(payload.get("code"))
    current_title = safe_text(payload.get("current_title")) or safe_text(payload.get("original_title"))
    if not code:
        await safe_send(admin_id, "⚠️ Kod topilmadi.", reply_markup=admin_settings_kb())
        return False

    meta = await get_series_meta(code)
    if not meta:
        await safe_send(admin_id, f"⚠️ Serial topilmadi: {code}", reply_markup=admin_settings_kb())
        return False

    try:
        caption_html, poster_url, title_uz = await build_channel_series_caption(code, details, current_title)

        genres = normalize_tmdb_name_list(details.get("genres"))
        countries = normalize_tmdb_name_list(details.get("origin_country"))
        if not countries:
            countries = normalize_tmdb_name_list(details.get("production_countries"))
        overview = details.get("overview") or None
        if genres:
            await translate_genres_to_uz(genres)
        if countries:
            await translate_countries_to_uz(countries)
        overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
        final_title = title_uz or current_title
        await update_series_meta_db(code, final_title, meta[1], overview_uz)
        # TMDB original nomini saqlash (keyingi qidiruvlar uchun)
        tmdb_original_name = safe_text(details.get("original_name") or details.get("original_title") or _tmdb_title_from_details("series", details))
        if tmdb_original_name:
            await set_series_original_title(code, tmdb_original_name)

        local_path: Optional[Path] = None
        if poster_url:
            try:
                local_path = get_series_poster_local_path(code)
                ok_local = await download_url_to_file(poster_url, local_path)
                if not ok_local:
                    local_path = None
            except Exception:
                local_path = None

        await upsert_series_preview_cache_full(
            code,
            final_title,
            poster_url=poster_url,
            poster_file_id=None,
            poster_local_path=str(local_path) if local_path else None,
            preview_backup_chat_id=None,
            preview_backup_message_id=None,
            manually_set=True,
            force_reset=True,
        )

        backup_file_id: Optional[str] = None
        backup_chat_id_saved: Optional[str] = None
        backup_msg_id: Optional[int] = None
        if poster_url:
            try:
                backup_channels = await get_active_backup_channel_ids()
                backup_chat_id = backup_channels[0] if backup_channels else None
                if backup_chat_id:
                    backup_sent = await bot.send_photo(
                        backup_chat_id,
                        poster_url,
                        caption=f"preview:{code}:{final_title}",
                        parse_mode=None,
                    )
                    if backup_sent and getattr(backup_sent, "photo", None):
                        backup_file_id = backup_sent.photo[-1].file_id
                        backup_chat_id_saved = str(backup_chat_id)
                        backup_msg_id = backup_sent.message_id
                        await upsert_series_preview_cache_full(
                            code,
                            final_title,
                            poster_url=poster_url,
                            poster_file_id=backup_file_id,
                            poster_local_path=str(local_path) if local_path else None,
                            preview_backup_chat_id=backup_chat_id_saved,
                            preview_backup_message_id=backup_msg_id,
                            manually_set=True,
                            force_reset=False,
                        )
            except Exception:
                logger.exception("preview_sozlash: backup kanalga yuborishda xatolik")

        result_lines = [
            "✅ Preview yangilandi!",
            f"📺 Serial: <b>{html.escape(final_title)}</b>",
            f"✏️ Admin belgilagan nomi: <b>{html.escape(current_title or '-')}</b>",
            f"🔖 Kod: <code>{html.escape(code)}</code>",
        ]
        if poster_url:
            result_lines.append("🖼 Poster: mavjud")
        else:
            result_lines.append("⚠️ Poster: topilmadi")
        if backup_chat_id_saved and backup_msg_id:
            result_lines.append("💾 Backup ga saqlandi")
        await safe_send(admin_id, "\n".join(result_lines), reply_markup=admin_settings_kb())
        return True
    except Exception:
        logger.exception("preview_sozlash finalize failed")
        await safe_send(admin_id, "⚠️ Preview sozlashda xatolik bo'ldi.", reply_markup=admin_settings_kb())
        return False

async def _finalize_add_movie_tmdb(session: Dict[str, Any], details: Dict[str, Any]) -> bool:
    admin_id = int(session.get("admin_id") or 0)
    payload = session.get("payload") or {}
    title = safe_text(payload.get("title"))
    quality = normalize_quality_input(payload.get("quality"))
    file_id = safe_text(payload.get("file_id"))
    file_type = safe_text(payload.get("file_type"))
    if not title or not quality or not file_id or not file_type:
        return False

    if not await get_active_backup_channel_ids():
        await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
        return False

    title_uz = _tmdb_title_from_details("movie", details) or title
    original_title_tmdb = safe_text(details.get("original_title") or _tmdb_title_from_details("movie", details) or title)
    genres = normalize_tmdb_name_list(details.get("genres"))
    countries = normalize_tmdb_name_list(details.get("production_countries"))
    year = (details.get("release_date") or "")[:4] or None
    overview = details.get("overview") or None
    genre_uz = await translate_genres_to_uz(genres) if genres else None
    country_uz = await translate_countries_to_uz(countries) if countries else None
    overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
    code = await allocate_numeric_code("movie", "next_code", 100)
    await add_movie_db(
        code=code,
        title=title_uz,
        file_id=file_id,
        file_type=file_type,
        year=year,
        genre=genre_uz,
        quality=quality,
        language="uzbek",
        description=overview_uz,
        country=country_uz,
        source_chat_id=payload.get("source_chat_id"),
        source_message_id=payload.get("source_message_id"),
        original_title=original_title_tmdb,
    )
    await backup_movie_to_active_storage_channels(
        code=code,
        title=title_uz,
        file_id=file_id,
        file_type=file_type,
        source_chat_id=payload.get("source_chat_id"),
        source_message_id=payload.get("source_message_id"),
    )
    await queue_publish("movie", code, source_title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="movie")
    await safe_send(admin_id, f"✅ Kino saqlandi. Kod: {code}", reply_markup=admin_main_kb())
    return True


async def _finalize_add_series_tmdb(session: Dict[str, Any], details: Dict[str, Any]) -> bool:
    admin_id = int(session.get("admin_id") or 0)
    payload = session.get("payload") or {}
    title = safe_text(payload.get("title"))
    language = normalize_language_input(payload.get("language")) or "uzbek"
    episodes = payload.get("episodes") or []
    if not title or not episodes:
        return False

    if not await get_active_backup_channel_ids():
        await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
        return False

    title_uz = _tmdb_title_from_details("series", details) or title
    original_name_tmdb = safe_text(details.get("original_name") or details.get("original_title") or _tmdb_title_from_details("series", details) or title)
    genres = normalize_tmdb_name_list(details.get("genres"))
    countries = normalize_tmdb_name_list(details.get("origin_country"))
    if not countries:
        countries = normalize_tmdb_name_list(details.get("production_countries"))
    overview = details.get("overview") or None
    genre_uz = await translate_genres_to_uz(genres) if genres else None
    country_uz = await translate_countries_to_uz(countries) if countries else None
    overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
    series_code = await allocate_numeric_code("series", "next_series_code", 1000)
    await add_series_db(series_code, title_uz, language, overview_uz, original_title=original_name_tmdb)
    safe_create_task(sync_series_preview_cache(series_code, title_uz))
    for fid, ftype, src_chat, src_msg in episodes:
        ep_num = await allocate_episode_number(series_code)
        await add_episode_db(series_code, ep_num, fid, ftype, None, src_chat, src_msg)
        await backup_episode_to_active_storage_channels(
            series_code=series_code,
            series_title=title_uz,
            episode_number=ep_num,
            file_id=fid,
            file_type=ftype,
            episode_title=None,
            source_chat_id=src_chat,
            source_message_id=src_msg,
        )
    await auto_assign_series_seasons_from_tmdb(series_code, title_uz)
    await queue_publish("series", series_code, source_title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="tv")
    await safe_send(admin_id, f"✅ Serial saqlandi. Kod: {series_code}\nJami qism: {len(episodes)}", reply_markup=admin_main_kb())
    return True


async def _finalize_fix_post_tmdb(session: Dict[str, Any], details: Dict[str, Any]) -> bool:
    admin_id = int(session.get("admin_id") or 0)
    payload = session.get("payload") or {}
    code = safe_text(payload.get("code"))
    kind = safe_text(payload.get("kind"))
    original_title = safe_text(payload.get("original_title"))
    old_channel = safe_text(payload.get("old_channel"))
    old_message_id = payload.get("old_message_id")
    if not code or kind not in {"movie", "series"}:
        return False

    publish_channel = safe_text(await settings_get("publish_channel")) or old_channel
    if not publish_channel:
        await safe_send(admin_id, "⚠️ Publish channel topilmadi. Avval sozlamada publish channelni belgilang.", reply_markup=admin_settings_kb())
        return False

    try:
        if kind == "movie":
            caption, poster_url, title_uz = await build_channel_movie_caption(code, details, original_title)
            genres = normalize_tmdb_name_list(details.get("genres"))
            countries = normalize_tmdb_name_list(details.get("production_countries"))
            year = (details.get("release_date") or "")[:4] or None
            overview = details.get("overview") or None
            genre_uz = await translate_genres_to_uz(genres) if genres else None
            country_uz = await translate_countries_to_uz(countries) if countries else None
            overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
            mv = await get_movie_db(code)
            if mv:
                _, file_id, file_type, _, _, quality, _, _, _, _ = mv
                await update_movie_meta_db(code, title_uz or original_title, year, genre_uz, quality, "uzbek", overview_uz, country_uz)
            if poster_url:
                sent = await bot.send_photo(publish_channel, poster_url, caption=caption, parse_mode="HTML", reply_markup=build_public_inline_kb("movie", code))
            else:
                sent = await bot.send_message(publish_channel, caption, parse_mode="HTML", reply_markup=build_public_inline_kb("movie", code), disable_web_page_preview=True)
            await update_publish_post_status(code, status="published", channel_id=publish_channel, message_id=sent.message_id, poster_url=poster_url, caption=caption, title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="movie", reason=None)
        else:
            caption, poster_url, title_uz = await build_channel_series_caption(code, details, original_title)
            genres = normalize_tmdb_name_list(details.get("genres"))
            countries = normalize_tmdb_name_list(details.get("origin_country"))
            if not countries:
                countries = normalize_tmdb_name_list(details.get("production_countries"))
            overview = details.get("overview") or None
            genre_uz = await translate_genres_to_uz(genres) if genres else None
            country_uz = await translate_countries_to_uz(countries) if countries else None
            overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
            await update_series_meta_db(code, title_uz or original_title, "uzbek", overview_uz)
            # Eski preview cache ni tozalab, yangi posterni saqlash
            local_path: Optional[Path] = None
            if poster_url:
                try:
                    local_path = get_series_poster_local_path(code)
                    ok_local = await download_url_to_file(poster_url, local_path)
                    if not ok_local:
                        local_path = None
                except Exception:
                    local_path = None
            # Preview cache ni yangilash (eski backup o'chiriladi)
            await upsert_series_preview_cache_full(
                code,
                title_uz or original_title,
                poster_url=poster_url,
                poster_file_id=None,
                poster_local_path=str(local_path) if local_path else None,
                preview_backup_chat_id=None,
                preview_backup_message_id=None,
                force_reset=True,
            )
            if poster_url:
                sent = await bot.send_photo(publish_channel, poster_url, caption=caption, parse_mode="HTML", reply_markup=build_public_inline_kb("series", code))
                # Backup kanalga ham preview yuboramiz
                try:
                    backup_channels = await get_active_backup_channel_ids()
                    backup_chat_id = backup_channels[0] if backup_channels else None
                    if backup_chat_id:
                        backup_sent = await bot.send_photo(
                            backup_chat_id, poster_url,
                            caption=f"preview:{code}:{title_uz or original_title}",
                            parse_mode=None,
                        )
                        if backup_sent and getattr(backup_sent, "photo", None):
                            fid = backup_sent.photo[-1].file_id
                            await upsert_series_preview_cache_full(
                                code, title_uz or original_title,
                                poster_url=poster_url,
                                poster_file_id=fid,
                                poster_local_path=str(local_path) if local_path else None,
                                preview_backup_chat_id=str(backup_chat_id),
                                preview_backup_message_id=backup_sent.message_id,
                                force_reset=False,
                            )
                except Exception:
                    logger.exception("fix_post: preview backup saqlashda xatolik")
            else:
                sent = await bot.send_message(publish_channel, caption, parse_mode="HTML", reply_markup=build_public_inline_kb("series", code), disable_web_page_preview=True)
            await update_publish_post_status(code, status="published", channel_id=publish_channel, message_id=sent.message_id, poster_url=poster_url, caption=caption, title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="tv", reason=None)

        if old_channel and old_message_id:
            try:
                await bot.delete_message(old_channel, int(old_message_id))
            except Exception:
                pass

        await safe_send(admin_id, f"✅ {('Film' if kind == 'movie' else 'Serial')} posti tuzatildi: {code}", reply_markup=admin_settings_kb())
        return True
    except Exception as exc:
        await trace_notify("fix_post:finalize_failed", user_id=admin_id, state=session, note=f"code={code} kind={kind}", exc=exc)
        return False



def tmdb_poster_url(poster_path: Optional[str]) -> Optional[str]:
    if not poster_path:
        return None
    return f"https://image.tmdb.org/t/p/w780{poster_path}"


async def translate_genres_to_uz(genre_names: List[str]) -> Optional[str]:
    if not genre_names:
        return None
    out = []
    for g in genre_names:
        t = await translate_text(g, "uz")
        out.append(t or g)
    return ", ".join(out)


async def translate_countries_to_uz(country_names: List[str]) -> Optional[str]:
    if not country_names:
        return None
    out = []
    for c in country_names:
        t = await translate_text(c, "uz")
        out.append(t or c)
    return ", ".join(out)


def normalize_tmdb_name_list(values: Optional[List[Any]]) -> List[str]:
    out: List[str] = []
    for item in values or []:
        if isinstance(item, dict):
            name = safe_text(item.get("name"))
        else:
            name = safe_text(item)
        if name:
            out.append(name)
    return out


def _movie_title_from_details(details: Dict[str, Any]) -> str:
    return (details.get("title") or details.get("original_title") or "").strip()


def _series_title_from_details(details: Dict[str, Any]) -> str:
    return (details.get("name") or details.get("original_name") or "").strip()



async def build_channel_movie_caption(code: str, details: Optional[Dict[str, Any]], source_title: Optional[str]) -> Tuple[str, Optional[str], Optional[str]]:
    if not details:
        text = (
            "⚠️ Film nomi noaniq yoki noto'g'ri tarjima\n\n"
            f"🔖 Kod: {html.escape(code)}\n"
            "🛠 Sozlash -> Postni sozlash"
        )
        return text, None, None

    title_src = _movie_title_from_details(details) or (source_title or "")
    title_uz = await translate_text(title_src, "uz") or title_src
    genres = normalize_tmdb_name_list(details.get("genres"))
    countries = normalize_tmdb_name_list(details.get("production_countries"))
    genre_uz = await translate_genres_to_uz(genres) if genres else None
    country_uz = await translate_countries_to_uz(countries) if countries else None
    overview = details.get("overview") or ""
    overview_uz = await translate_text(overview, "uz") if overview else None
    overview_uz = truncate_text(overview_uz or overview, 800)
    year = (details.get("release_date") or "")[:4] or "-"
    rating = details.get("vote_average")
    votes = details.get("vote_count")
    poster = tmdb_poster_url(details.get("poster_path"))
    lines = [
        f"🎬 <b>{html.escape(title_uz or source_title or 'Film')}</b>",
        f"🌐 <b>Til:</b> {html.escape(display_language('uzbek'))}",
    ]
    if genre_uz:
        lines.append(f"🎭 <b>Janr:</b> {html.escape(genre_uz)}")
    if year:
        lines.append(f"📅 <b>Yil:</b> {html.escape(str(year))}")
    if country_uz:
        lines.append(f"🏳️ <b>Davlat:</b> {html.escape(country_uz)}")
    if rating is not None:
        rating_text = f"{float(rating):.1f}/10"
        if votes is not None:
            rating_text = f"{rating_text} ({int(votes):,} ovoz)"
        lines.append(f"⭐ <b>Reyting:</b> {html.escape(rating_text)}")
    if overview_uz:
        lines.append("")
        lines.append(f"📝 <i>{html.escape(overview_uz)}</i>")
    lines.append("")
    lines.append(f"🔖 <b>Kod:</b> <code>{html.escape(code)}</code>")
    lines.append(f"📌 {build_page_link_html()}")
    return "\n".join(lines), poster, title_uz
async def build_channel_series_caption(code: str, details: Optional[Dict[str, Any]], source_title: Optional[str]) -> Tuple[str, Optional[str], Optional[str]]:
    if not details:
        text = (
            "⚠️ Serial nomi noaniq yoki noto'g'ri tarjima\n\n"
            f"🔖 Kod: {html.escape(code)}\n"
            "🛠 Sozlash -> Postni sozlash"
        )
        return text, None, None

    title_src = _series_title_from_details(details) or (source_title or "")
    title_uz = await translate_text(title_src, "uz") or title_src
    genres = normalize_tmdb_name_list(details.get("genres"))
    countries = normalize_tmdb_name_list(details.get("origin_country"))
    if not countries:
        countries = normalize_tmdb_name_list(details.get("production_countries"))
    genre_uz = await translate_genres_to_uz(genres) if genres else None
    country_uz = await translate_countries_to_uz(countries) if countries else None
    overview = details.get("overview") or ""
    overview_uz = await translate_text(overview, "uz") if overview else None
    overview_uz = truncate_text(overview_uz or overview, 800)
    year = (details.get("first_air_date") or "")[:4] or "-"
    rating = details.get("vote_average")
    votes = details.get("vote_count")
    poster = tmdb_poster_url(details.get("poster_path"))
    lines = [
        f"📺 <b>{html.escape(title_uz or source_title or 'Serial')}</b>",
        f"🌐 <b>Til:</b> {html.escape(display_language('uzbek'))}",
    ]
    if genre_uz:
        lines.append(f"🎭 <b>Janr:</b> {html.escape(genre_uz)}")
    if year:
        lines.append(f"📅 <b>Yil:</b> {html.escape(str(year))}")
    if country_uz:
        lines.append(f"🏳️ <b>Davlat:</b> {html.escape(country_uz)}")
    if rating is not None:
        rating_text = f"{float(rating):.1f}/10"
        if votes is not None:
            rating_text = f"{rating_text} ({int(votes):,} ovoz)"
        lines.append(f"⭐ <b>Reyting:</b> {html.escape(rating_text)}")
    if overview_uz:
        lines.append("")
        lines.append(f"📝 <i>{html.escape(overview_uz)}</i>")
    lines.append("")
    lines.append(f"🔖 <b>Kod:</b> <code>{html.escape(code)}</code>")
    lines.append(f"📌 {build_page_link_html()}")
    return "\n".join(lines), poster, title_uz
async def get_series_preview_cache(series_code: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT series_code, title, poster_url, poster_file_id, poster_local_path, preview_backup_chat_id, preview_backup_message_id, updated_at, manually_set
            FROM series_previews
            WHERE series_code = ?
            """,
            (safe_text(series_code),),
        )
        return await cur.fetchone()


async def upsert_series_preview_cache_full(
    series_code: str,
    title: Optional[str],
    poster_url: Optional[str] = None,
    poster_file_id: Optional[str] = None,
    poster_local_path: Optional[str] = None,
    preview_backup_chat_id: Optional[str] = None,
    preview_backup_message_id: Optional[int] = None,
    manually_set: Optional[bool] = None,
    force_reset: bool = False,
):
    """force_reset=True bo'lsa, eski backup ma'lumotlari o'chirib yangilanadi."""
    if force_reset:
        async with aiosqlite.connect(DB_FILE) as db:
            if manually_set is None:
                await db.execute(
                    """
                    INSERT INTO series_previews(series_code, title, poster_url, poster_file_id, poster_local_path, preview_backup_chat_id, preview_backup_message_id, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(series_code) DO UPDATE SET
                        title = excluded.title,
                        poster_url = excluded.poster_url,
                        poster_file_id = excluded.poster_file_id,
                        poster_local_path = excluded.poster_local_path,
                        preview_backup_chat_id = excluded.preview_backup_chat_id,
                        preview_backup_message_id = excluded.preview_backup_message_id,
                        updated_at = excluded.updated_at
                    """,
                    (
                        safe_text(series_code),
                        safe_text(title),
                        safe_text(poster_url) or None,
                        safe_text(poster_file_id) or None,
                        safe_text(poster_local_path) or None,
                        safe_text(preview_backup_chat_id) or None,
                        int(preview_backup_message_id) if preview_backup_message_id is not None else None,
                        now_utc().isoformat(),
                    ),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO series_previews(series_code, title, poster_url, poster_file_id, poster_local_path, preview_backup_chat_id, preview_backup_message_id, updated_at, manually_set)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(series_code) DO UPDATE SET
                        title = excluded.title,
                        poster_url = excluded.poster_url,
                        poster_file_id = excluded.poster_file_id,
                        poster_local_path = excluded.poster_local_path,
                        preview_backup_chat_id = excluded.preview_backup_chat_id,
                        preview_backup_message_id = excluded.preview_backup_message_id,
                        updated_at = excluded.updated_at,
                        manually_set = excluded.manually_set
                    """,
                    (
                        safe_text(series_code),
                        safe_text(title),
                        safe_text(poster_url) or None,
                        safe_text(poster_file_id) or None,
                        safe_text(poster_local_path) or None,
                        safe_text(preview_backup_chat_id) or None,
                        int(preview_backup_message_id) if preview_backup_message_id is not None else None,
                        now_utc().isoformat(),
                        1 if manually_set else 0,
                    ),
                )
            await db.commit()
        return
    await upsert_series_preview_cache(
        series_code, title,
        poster_url=poster_url, poster_file_id=poster_file_id,
        poster_local_path=poster_local_path,
        preview_backup_chat_id=preview_backup_chat_id,
        preview_backup_message_id=preview_backup_message_id,
        manually_set=manually_set,
    )

async def upsert_series_preview_cache(
    series_code: str,
    title: Optional[str],
    poster_url: Optional[str] = None,
    poster_file_id: Optional[str] = None,
    poster_local_path: Optional[str] = None,
    preview_backup_chat_id: Optional[str] = None,
    preview_backup_message_id: Optional[int] = None,
    manually_set: Optional[bool] = None,
):
    async with aiosqlite.connect(DB_FILE) as db:
        if manually_set is None:
            await db.execute(
                """
                INSERT INTO series_previews(series_code, title, poster_url, poster_file_id, poster_local_path, preview_backup_chat_id, preview_backup_message_id, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(series_code) DO UPDATE SET
                    title = COALESCE(excluded.title, series_previews.title),
                    poster_url = COALESCE(excluded.poster_url, series_previews.poster_url),
                    poster_file_id = COALESCE(excluded.poster_file_id, series_previews.poster_file_id),
                    poster_local_path = COALESCE(excluded.poster_local_path, series_previews.poster_local_path),
                    preview_backup_chat_id = COALESCE(excluded.preview_backup_chat_id, series_previews.preview_backup_chat_id),
                    preview_backup_message_id = COALESCE(excluded.preview_backup_message_id, series_previews.preview_backup_message_id),
                    updated_at = excluded.updated_at
                """,
                (
                    safe_text(series_code),
                    safe_text(title),
                    safe_text(poster_url) or None,
                    safe_text(poster_file_id) or None,
                    safe_text(poster_local_path) or None,
                    safe_text(preview_backup_chat_id) or None,
                    int(preview_backup_message_id) if preview_backup_message_id is not None else None,
                    now_utc().isoformat(),
                ),
            )
        else:
            await db.execute(
                """
                INSERT INTO series_previews(series_code, title, poster_url, poster_file_id, poster_local_path, preview_backup_chat_id, preview_backup_message_id, updated_at, manually_set)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(series_code) DO UPDATE SET
                    title = COALESCE(excluded.title, series_previews.title),
                    poster_url = COALESCE(excluded.poster_url, series_previews.poster_url),
                    poster_file_id = COALESCE(excluded.poster_file_id, series_previews.poster_file_id),
                    poster_local_path = COALESCE(excluded.poster_local_path, series_previews.poster_local_path),
                    preview_backup_chat_id = COALESCE(excluded.preview_backup_chat_id, series_previews.preview_backup_chat_id),
                    preview_backup_message_id = COALESCE(excluded.preview_backup_message_id, series_previews.preview_backup_message_id),
                    updated_at = excluded.updated_at,
                    manually_set = excluded.manually_set
                """,
                (
                    safe_text(series_code),
                    safe_text(title),
                    safe_text(poster_url) or None,
                    safe_text(poster_file_id) or None,
                    safe_text(poster_local_path) or None,
                    safe_text(preview_backup_chat_id) or None,
                    int(preview_backup_message_id) if preview_backup_message_id is not None else None,
                    now_utc().isoformat(),
                    1 if manually_set else 0,
                ),
            )
        await db.commit()

async def download_url_to_file(url: str, destination: Path, retries: int = 3, retry_delay: float = 2.0) -> bool:
    url = safe_text(url)
    if not url:
        return False
    ensure_parent(str(destination))
    timeout = aiohttp.ClientTimeout(total=60)
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; Termux) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0 Mobile Safari/537.36"
    }
    for attempt in range(1, retries + 1):
        try:
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        logger.warning("download_url_to_file: HTTP %s | url=%s | attempt=%s", resp.status, url, attempt)
                        return False
                    data = await resp.read()
            if not data:
                return False
            destination.write_bytes(data)
            return destination.exists() and destination.stat().st_size > 0
        except (aiohttp.ClientConnectorDNSError, aiohttp.ClientConnectorError) as exc:
            if attempt < retries:
                logger.warning("download_url_to_file DNS/network xato (attempt %s/%s): %s | %s", attempt, retries, url, exc)
                await asyncio.sleep(retry_delay)
            else:
                logger.error("download_url_to_file muvaffaqiyatsiz (%s ta urinishdan keyin): %s | %s", retries, url, exc)
        except Exception:
            logger.exception("download_url_to_file failed: %s", url)
            return False
    return False


def get_series_poster_local_path(series_code: str) -> Path:
    return SERIES_POSTER_CACHE_DIR / safe_text(series_code) / "poster.jpg"


async def sync_series_preview_cache(series_code: str, source_title: Optional[str]) -> Optional[Tuple[str, Optional[str]]]:
    title = safe_text(source_title)
    if not title:
        meta = await get_series_meta(series_code)
        if meta:
            title = safe_text(meta[0])
    if not title:
        return None

    # Original (TMDB) nom saqlangan bo'lsa — uni ishlatamiz (taxmin emas, aniq nom)
    stored_original = await get_series_original_title(series_code)
    tmdb_search_title = stored_original or title

    eps = await get_series_episodes(series_code)
    cached = await get_series_preview_cache(series_code)
    cached_title = safe_text(cached[1]) if cached and len(cached) > 1 else None
    cached_poster_url = safe_text(cached[2]) if cached and len(cached) > 2 else None
    cached_file_id = safe_text(cached[3]) if cached and len(cached) > 3 else None
    cached_local_path = safe_text(cached[4]) if cached and len(cached) > 4 else None
    cached_backup_chat_id = safe_text(cached[5]) if cached and len(cached) > 5 else None
    cached_backup_message_id = int(cached[6]) if cached and len(cached) > 6 and cached[6] is not None else None
    cached_manually_set = bool(cached[8]) if cached and len(cached) > 8 and cached[8] is not None else False

    # Manual preview bo'lsa TMDb ga qaytmaymiz.
    if cached and cached_title and (cached_manually_set or safe_text(cached_title) == title):
        caption_html = await build_series_fallback_caption(series_code, cached_title, (await get_series_meta(series_code) or (None, None, None, None))[1])
        return caption_html, cached_poster_url or None

    details = await resolve_tmdb("series", tmdb_search_title, local_episode_count=len(eps) if eps else None)
    if not details:
        return None

    caption_html, poster_url, title_uz = await build_channel_series_caption(series_code, details, title)

    local_path: Optional[Path] = None
    if poster_url:
        local_path = get_series_poster_local_path(series_code)
        try:
            ok_local = await download_url_to_file(poster_url, local_path)
            if not ok_local:
                local_path = None
        except Exception:
            local_path = None

    await upsert_series_preview_cache(
        series_code,
        title_uz or title,
        poster_url=poster_url,
        poster_file_id=None,
        poster_local_path=str(local_path) if local_path else None,
        preview_backup_chat_id=cached_backup_chat_id or None,
        preview_backup_message_id=cached_backup_message_id,
        manually_set=cached_manually_set,
    )
    return caption_html, poster_url


async def warmup_all_series_preview_cache(limit: int = 5000) -> None:
    try:
        rows = await list_series_db(limit=limit)
    except Exception:
        logger.exception("warmup_all_series_preview_cache: list_series_db failed")
        return

    for row in rows:
        try:
            series_code = str(row[0])
            title = safe_text(row[1])
            if not series_code or not title:
                continue
            await sync_series_preview_cache(series_code, title)
        except Exception:
            logger.exception("warmup_all_series_preview_cache failed for series=%r", row)


async def build_series_fallback_caption(series_code: str, title: Optional[str], language: Optional[str], downloads: Optional[int] = None) -> str:
    title_s = safe_text(title) or series_code
    lang_s = display_language(language)
    parts = [
        f"📺 <b>{html.escape(title_s)}</b>",
        f"🌐 <b>Til:</b> {html.escape(lang_s)}",
    ]
    if downloads is not None:
        parts.append(f"⬇️ Yuklanishlar: <b>{int(downloads or 0)}</b>")
    parts.extend(["", f"🔖 <b>Kod:</b> {html.escape(series_code)}", f"📌 {build_page_link_html()}"])
    return "\n".join(parts)



async def send_series_preview_to_user(user_id: int, series_code: str, meta: Optional[Tuple[Any, ...]] = None) -> bool:
    if meta is None:
        meta = await get_series_meta(series_code)
    if not meta:
        return False

    title, language, description, created_at = meta
    eps = await get_series_episodes(series_code)
    if not eps:
        await safe_send(user_id, "❌ Bu serialda qism topilmadi.")
        return True

    loading_msg = await safe_send(user_id, "⏳ Serial yuborilmoqda...")

    cached = await get_series_preview_cache(series_code)
    cached_title = safe_text(cached[1]) if cached and len(cached) > 1 else None
    cached_poster_url = safe_text(cached[2]) if cached and len(cached) > 2 else None
    cached_file_id = safe_text(cached[3]) if cached and len(cached) > 3 else None
    cached_local_path = safe_text(cached[4]) if cached and len(cached) > 4 else None
    cached_backup_chat_id = safe_text(cached[5]) if cached and len(cached) > 5 else None
    cached_backup_message_id = int(cached[6]) if cached and len(cached) > 6 and cached[6] is not None else None
    cached_manually_set = bool(cached[8]) if cached and len(cached) > 8 and cached[8] is not None else False

    generated_caption_html: Optional[str] = None
    if (not cached or not cached_title) and not cached_manually_set:
        try:
            preview_result = await sync_series_preview_cache(series_code, title)
            if preview_result:
                generated_caption_html = preview_result[0]
        except Exception:
            logger.exception("send_series_preview_to_user: sync_series_preview_cache failed")
        cached = await get_series_preview_cache(series_code)
        cached_title = safe_text(cached[1]) if cached and len(cached) > 1 else None
        cached_poster_url = safe_text(cached[2]) if cached and len(cached) > 2 else None
        cached_file_id = safe_text(cached[3]) if cached and len(cached) > 3 else None
        cached_local_path = safe_text(cached[4]) if cached and len(cached) > 4 else None
        cached_backup_chat_id = safe_text(cached[5]) if cached and len(cached) > 5 else None
        cached_backup_message_id = int(cached[6]) if cached and len(cached) > 6 and cached[6] is not None else None
        cached_manually_set = bool(cached[8]) if cached and len(cached) > 8 and cached[8] is not None else False

    series_downloads = await get_series_downloads_total(series_code)
    caption_html = generated_caption_html or await build_series_fallback_caption(series_code, cached_title or title, language, downloads=series_downloads)
    kb = build_series_episodes_kb(series_code, eps, page=0, per_page=EPISODES_PER_PAGE)

    async def _cleanup_loading() -> None:
        if loading_msg is None:
            return
        try:
            await bot.delete_message(chat_id=user_id, message_id=loading_msg.message_id)
        except Exception:
            pass

    if cached_backup_chat_id and cached_backup_message_id:
        try:
            sent_copy = await bot.copy_message(
                chat_id=user_id,
                from_chat_id=cached_backup_chat_id,
                message_id=cached_backup_message_id,
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb,
            )
            if sent_copy and content_hide_is_enabled():
                await omega_send_hidden_content_notice(user_id, sent_copy, "serial")
            await increment_user_stat(user_id, "series_sends", 1)
            await _cleanup_loading()
            return True
        except Exception:
            logger.info("send_series_preview_to_user: cached backup copy failed")

    async def _send_backup_and_copy() -> bool:
        active_backup_channels = await get_active_backup_channel_ids()
        if not active_backup_channels:
            return False
        backup_chat_id = active_backup_channels[0]
        sent = None
        try:
            if cached_local_path:
                p = Path(cached_local_path)
                if p.exists() and p.stat().st_size > 0:
                    sent = await bot.send_photo(
                        backup_chat_id,
                        FSInputFile(str(p)),
                        caption=caption_html,
                        parse_mode="HTML",
                        reply_markup=kb,
                    )
            if sent is None and cached_file_id and await is_media_file_id_alive(cached_file_id):
                sent = await bot.send_photo(
                    backup_chat_id,
                    cached_file_id,
                    caption=caption_html,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            if sent is None and cached_poster_url:
                sent = await bot.send_photo(
                    backup_chat_id,
                    cached_poster_url,
                    caption=caption_html,
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            if sent is None:
                sent = await bot.send_message(
                    backup_chat_id,
                    caption_html,
                    parse_mode="HTML",
                    reply_markup=kb,
                    disable_web_page_preview=True,
                )
        except Exception:
            logger.exception("send_series_preview_to_user: backup preview send failed")
            return False

        if not sent:
            return False

        new_file_id = None
        if getattr(sent, "photo", None):
            try:
                new_file_id = sent.photo[-1].file_id
            except Exception:
                new_file_id = None

        await upsert_series_preview_cache(
            series_code,
            cached_title or title,
            poster_url=cached_poster_url or None,
            poster_file_id=new_file_id or cached_file_id or None,
            poster_local_path=cached_local_path or None,
            preview_backup_chat_id=str(backup_chat_id),
            preview_backup_message_id=sent.message_id,
            manually_set=cached_manually_set,
        )

        try:
            sent_copy = await bot.copy_message(
                chat_id=user_id,
                from_chat_id=backup_chat_id,
                message_id=sent.message_id,
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb,
            )
            if sent_copy and content_hide_is_enabled():
                await omega_send_hidden_content_notice(user_id, sent_copy, "serial")
            return True
        except Exception:
            logger.exception("send_series_preview_to_user: copy from backup to user failed")
            return False

    if await _send_backup_and_copy():
        await _cleanup_loading()
        return True

    local_path: Optional[Path] = None
    if cached_local_path:
        p = Path(cached_local_path)
        if p.exists() and p.stat().st_size > 0:
            local_path = p
    if local_path is None and cached_poster_url:
        p = get_series_poster_local_path(series_code)
        if p.exists() and p.stat().st_size > 0:
            local_path = p
        else:
            try:
                if await download_url_to_file(cached_poster_url, p):
                    local_path = p
                    await upsert_series_preview_cache(
                        series_code,
                        cached_title or title,
                        poster_url=cached_poster_url,
                        poster_local_path=str(p),
                        poster_file_id=cached_file_id or None,
                        preview_backup_chat_id=cached_backup_chat_id or None,
                        preview_backup_message_id=cached_backup_message_id,
                        manually_set=cached_manually_set,
                    )
            except Exception:
                local_path = None

    async def _send_media_from_path(path: Path) -> bool:
        try:
            sent = await bot.send_photo(
                user_id,
                FSInputFile(str(path)),
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb,
            )
            if sent and content_hide_is_enabled():
                await omega_send_hidden_content_notice(user_id, sent, "serial")
            if sent and getattr(sent, "photo", None):
                try:
                    new_file_id = sent.photo[-1].file_id
                    if new_file_id:
                        await upsert_series_preview_cache(
                            series_code,
                            cached_title or title,
                            poster_url=cached_poster_url or None,
                            poster_file_id=new_file_id,
                            poster_local_path=str(path),
                            preview_backup_chat_id=cached_backup_chat_id or None,
                            preview_backup_message_id=cached_backup_message_id,
                            manually_set=cached_manually_set,
                        )
                except Exception:
                    pass
            return True
        except Exception:
            logger.exception("send_series_preview_to_user: local path send failed")
            return False

    async def _send_media_by_file_id(file_id: str) -> bool:
        try:
            if not await is_media_file_id_alive(file_id):
                return False
            sent = await bot.send_photo(
                user_id,
                file_id,
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb,
            )
            if sent and content_hide_is_enabled():
                await omega_send_hidden_content_notice(user_id, sent, "serial")
            if sent and getattr(sent, "photo", None):
                try:
                    new_file_id = sent.photo[-1].file_id
                    if new_file_id:
                        await upsert_series_preview_cache(
                            series_code,
                            cached_title or title,
                            poster_url=cached_poster_url or None,
                            poster_file_id=new_file_id,
                            poster_local_path=cached_local_path,
                            manually_set=cached_manually_set,
                        )
                except Exception:
                    pass
            return True
        except Exception:
            logger.info("send_series_preview_to_user: cached file_id failed")
            return False

    async def _send_media_by_url(url: str) -> bool:
        try:
            sent = await bot.send_photo(
                user_id,
                url,
                caption=caption_html,
                parse_mode="HTML",
                reply_markup=kb,
            )
            if sent and content_hide_is_enabled():
                await omega_send_hidden_content_notice(user_id, sent, "serial")
            new_local = get_series_poster_local_path(series_code)
            try:
                if await download_url_to_file(url, new_local):
                    await upsert_series_preview_cache(
                        series_code,
                        cached_title or title,
                        poster_url=url,
                        poster_local_path=str(new_local),
                        poster_file_id=cached_file_id or None,
                        preview_backup_chat_id=cached_backup_chat_id or None,
                        preview_backup_message_id=cached_backup_message_id,
                        manually_set=cached_manually_set,
                    )
            except Exception:
                pass
            if sent and getattr(sent, "photo", None):
                try:
                    new_file_id = sent.photo[-1].file_id
                    if new_file_id:
                        await upsert_series_preview_cache(
                            series_code,
                            cached_title or title,
                            poster_url=url,
                            poster_file_id=new_file_id,
                            poster_local_path=str(new_local) if new_local.exists() else None,
                            preview_backup_chat_id=cached_backup_chat_id or None,
                            preview_backup_message_id=cached_backup_message_id,
                            manually_set=cached_manually_set,
                        )
                except Exception:
                    pass
            return True
        except Exception:
            logger.info("send_series_preview_to_user: poster url failed")
            return False

    if local_path and await _send_media_from_path(local_path):
        await _cleanup_loading()
        return True
    if cached_file_id and await _send_media_by_file_id(cached_file_id):
        await _cleanup_loading()
        return True
    if cached_poster_url and await _send_media_by_url(cached_poster_url):
        await _cleanup_loading()
        return True

    sent_final = await safe_send(user_id, caption_html, parse_mode="HTML", reply_markup=kb)
    if sent_final and content_hide_is_enabled():
        await omega_send_hidden_content_notice(user_id, sent_final, "serial")
    await _cleanup_loading()
    return True


def build_channel_nameless_caption(code: str) -> str:
    return (
        "🎬 <b>Maxsus kino</b>\n\n"
        "👀 Bu kinoni to'liq ko'rish uchun pastdagi tugmani bosing!\n\n"
        f"🔖 Kod: <code>{html.escape(str(code))}</code>"
    )
def replace_caption_title(caption: Optional[str], kind: str, new_title: str) -> Optional[str]:
    if not caption:
        return caption
    lines = caption.splitlines()
    if not lines:
        return caption
    prefix = "🎬" if kind == "movie" else "📺" if kind == "series" else "📹"
    title_line = f"{prefix} <b>{html.escape(new_title)}</b>"
    for idx, line in enumerate(lines):
        if line.startswith("🎬 <b>") or line.startswith("📺 <b>"):
            lines[idx] = title_line
            return "\n".join(lines)
    lines.insert(0, title_line)
    return "\n".join(lines)


def _movie_or_series_caption_prefix(kind: str) -> str:
    return "🎬" if kind == "movie" else "📺" if kind == "series" else "📹"


def admin_context_menu_keyboard(action: Optional[str]):
    action = safe_text(action)
    if action == "account_menu":
        return admin_account_kb()
    if action == "settings_menu":
        return admin_settings_kb()
    if action == "series_settings_menu":
        return admin_series_settings_kb()
    if action == "admin_menu":
        return build_admin_admin_kb()
    if action == "copyright_menu":
        return admin_copyright_menu_kb()
    if action == "reklama_menu":
        return admin_reklama_kb()
    if action == "social_menu":
        return admin_social_menu_kb()
    if action == "search_link_menu":
        return admin_search_menu_kb()
    if action == "safety_menu":
        return admin_safety_menu_kb()
    if action == "caption_menu":
        return admin_caption_menu_kb()
    if action == "premium_menu":
        return build_admin_premium_kb()
    return admin_main_kb()


def admin_unknown_input_message(action: Optional[str], step: Optional[str], text: Optional[str]) -> str:
    action_s = safe_text(action) or "-"
    step_s = safe_text(step) or "-"
    text_s = safe_text(text) or "-"

    lines = [
        "⚠️ Bu yozuvga mos handler topilmadi.",
        f"• Bo'lim: {action_s}",
        f"• Holat: {step_s}",
        f"• Yozilgan matn: {text_s}",
    ]

    if action_s == "account_menu":
        lines += [
            "",
            "Kanallar bo'limida quyidagi yo'nalishlar bor:",
            "• 📣 Published channel",
            "• 👥 Majburiy Guruhlar",
            "• 👁 Join monitoring",
            "• 💾 Backup source",
            "• 💳 To'lov guruhlari",
            "",
            "Agar shu yerda tugma bosilsa-yu ishlamasa, state uzilgan bo'lishi mumkin.",
        ]
    elif action_s == "settings_menu":
        lines += [
            "",
            "Sozlash bo'limida menyudagi tugmalardan birini bosing.",
        ]
    elif action_s == "series_settings_menu":
        lines += [
            "",
            "Serial sozlash bo'limida mos tugmani tanlang.",
        ]
    elif action_s == "admin_menu":
        lines += [
            "",
            "Admin bo'limida menyudan amal tanlang.",
        ]
    elif action_s == "caption_menu":
        lines += [
            "",
            "Caption bo'limida faqat caption tuzatish tugmalari ishlaydi.",
        ]
    elif action_s == "social_menu":
        lines += [
            "",
            "Ijtimoiy tarmoq bo'limida qo'shish/o'chirish/ro'yxat tugmalarini bosing.",
        ]
    elif action_s == "search_link_menu":
        lines += [
            "",
            "Qidirish havolasi bo'limida qo'shish, almashtirish yoki o'chirish tugmalarini bosing.",
        ]

    return "\n".join(lines)





def build_premium_features_back_kb(back_callback_data: str = "premium2") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⭐ Premium olish", callback_data="premium2")],
            [InlineKeyboardButton(text="↩️ Orqaga", callback_data=back_callback_data)],
        ]
    )


async def finalize_simple_movie_add(
    admin_id: int,
    state: Dict[str, Any],
    preview_message: Optional[Message] = None,
) -> bool:
    title = safe_text(state.get("title"))
    language = safe_text(state.get("language"))
    quality = normalize_quality_input(state.get("quality"))
    genre = safe_text(state.get("genre"))
    country = safe_text(state.get("country"))
    year = safe_text(state.get("year"))
    description = normalize_optional_text(state.get("description"))
    source_chat_id = safe_text(state.get("source_chat_id"))
    source_message_id = state.get("source_message_id")
    file_id = safe_text(state.get("file_id"))
    file_type = safe_text(state.get("file_type")).lower()
    publish_to_channel = bool(state.get("publish_to_channel"))

    if not title or not file_id or not file_type:
        await safe_send(admin_id, "Sessiya buzildi. Qaytadan urinib ko'ring.", reply_markup=admin_media_kb())
        return False

    code = await allocate_numeric_code("movie", "next_movie_code", 100)

    await add_movie_db(
        code=code,
        title=title,
        file_id=file_id,
        file_type=file_type,
        year=year or None,
        genre=genre or None,
        quality=quality or None,
        language=language or None,
        description=description,
        country=country or None,
        source_chat_id=source_chat_id or None,
        source_message_id=source_message_id,
    )

    backup_ok = await backup_movie_to_active_storage_channels(
        code=code,
        title=title,
        file_id=file_id,
        file_type=file_type,
        source_chat_id=source_chat_id or None,
        source_message_id=source_message_id,
    )

    caption = build_movie_caption_new(title, quality, language, genre, country, year, description, code)

    published_ok = False
    published_note = ""
    if publish_to_channel:
        publish_channel = safe_text(await settings_get("publish_channel"))
        if not publish_channel:
            published_note = "⚠️ Published channel topilmadi. Kino saqlandi, lekin kanalga chiqarilmadi."
        elif not await is_bot_admin_in_channel(publish_channel):
            published_note = f"⚠️ Bot {publish_channel} kanalida admin emas. Kino saqlandi, lekin kanalga chiqarilmadi."
        else:
            pub_file_id = None
            pub_file_type = None
            if preview_message is not None:
                pub_file_id, pub_file_type = extract_media_from_message(preview_message)
            if not pub_file_id or not pub_file_type:
                pub_file_id, pub_file_type = file_id, file_type
            sent = await send_media_with_fallback(
                publish_channel,
                pub_file_id,
                pub_file_type,
                caption=caption,
                reply_markup=build_public_inline_kb("movie", code),
                return_message=True,
            )
            if sent:
                published_ok = True
                await upsert_publish_post(
                    kind="movie",
                    code=code,
                    status="published",
                    title=title,
                    source_title=title,
                    channel_id=publish_channel,
                    message_id=getattr(sent, "message_id", None),
                    caption=caption,
                    tmdb_id=None,
                    tmdb_type=None,
                )
            else:
                published_note = "⚠️ Preview kanalga yuborilmadi, lekin kino saqlandi."

    await safe_send(
        admin_id,
        (
            f"✅ Oddiy kino saqlandi.\n"
            f"🔖 Kod: <code>{html.escape(code)}</code>\n"
            f"🗄 Backup: {'✅' if backup_ok else '❌'}\n"
            f"📣 Kanal: {'✅' if published_ok else '❌'}"
            + (f"\n{published_note}" if published_note else "")
        ),
        reply_markup=admin_media_kb(),
    )
    return True

async def handle_admin_reklama_menu(message: Message) -> bool:
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False
    admin_id = message.from_user.id
    text = safe_text(message.text)
    st = admin_states.get(admin_id) or {}

    if text == "📌 Reklama add":
        admin_states[admin_id] = {"action": "ad_add", "step": "wait_name"}
        await safe_send(admin_id, "📌 Reklama nomini yuboring (faqat admin uchun).", reply_markup=admin_reklama_kb())
        return True

    if text == "❌ Reklama remove":
        admin_states[admin_id] = {"action": "ad_remove", "step": "wait_id"}
        rows = await list_ads_db()
        if rows:
            lines = ["🗑 O'chiriladigan reklama ID sini yuboring:", ""]
            for ad_id, name, _text, _mf, _mt, _bt, _bu, is_active, impressions, clicks, created_at in rows[:20]:
                status_text = "✅ Faol" if int(is_active or 0) == 1 else "❌ O'chgan"
                lines.append(f"• {ad_id} | {safe_text(name) or '-'} | {status_text}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_nav_kb())
        else:
            await safe_send(admin_id, "Reklamalar yo'q.", reply_markup=admin_reklama_kb())
        return True

    if text == "✏️ Edit reklama":
        admin_states[admin_id] = {"action": "ad_edit", "step": "wait_id"}
        await safe_send(admin_id, "Tahrirlanadigan reklama ID sini yuboring.", reply_markup=admin_nav_kb())
        return True

    if text == "🔛 Reklama on/off":
        enabled = await ads_global_is_enabled()
        admin_states[admin_id] = {"action": "ad_global_toggle", "step": "confirm", "enabled": enabled}
        current = "✅ YOQIQ" if enabled else "❌ O'CHIQ"
        action_word = "o'chirish" if enabled else "yoqish"
        await safe_send(
            admin_id,
            f"Joriy holat: {current}\n\nReklama tizimini {action_word}ni tasdiqlaysizmi?",
            reply_markup=admin_nav_kb(),
        )
        return True

    if text == "📋 Reklamalar ro'yxati":
        rows = await list_ads_db(limit=200)
        if not rows:
            await safe_send(admin_id, "📭 Reklamalar yo'q.", reply_markup=admin_reklama_kb())
            return True
        lines = ["📋 Reklamalar ro'yxati:"]
        for ad_id, name, _text, _mf, _mt, _bt, _bu, is_active, impressions, clicks, created_at in rows:
            attached = await count_movie_ads_for_ad(int(ad_id))
            lines.append(
                f"\n🆔 ID: {ad_id}\n📛 Nom: {safe_text(name) or '-'}\n📊 Holat: {'✅ Faol' if int(is_active or 0) == 1 else '❌ Nofaol'}\n🎬 Biriktirilganlar: {attached} ta\n👁 Ko'rishlar: {int(impressions or 0)}\n📅 Yaratilgan: {safe_text(created_at) or '-'}"
            )
        await safe_send(admin_id, "\n".join(lines), reply_markup=admin_nav_kb())
        return True

    if text == "🔗 Reklama biriktirish":
        admin_states[admin_id] = {"action": "ad_attach", "step": "wait_movie_code"}
        await safe_send(admin_id, "Kino kodini yuboring (faqat movies, serial emas).", reply_markup=admin_nav_kb())
        return True

    if text == "✂️ Reklamani uzish":
        admin_states[admin_id] = {"action": "ad_detach", "step": "wait_mode"}
        await safe_send(admin_id, "Kino kodi yoki Reklama ID bo'yicha uzish uchun qiymat yuboring.", reply_markup=admin_nav_kb())
        return True

    if text == "📄 Biriktirilganlar ro'yxati":
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute(
                """
                SELECT ma.movie_code, m.title, ma.ad_id, a.name, a.is_active
                FROM movie_ads ma
                LEFT JOIN movies m ON m.code = ma.movie_code
                LEFT JOIN ads a ON a.id = ma.ad_id
                ORDER BY ma.movie_code ASC, ma.ad_id ASC
                """
            )
            rows2 = await cur.fetchall()

        if not rows2:
            await safe_send(admin_id, "Biriktirish yo'q.", reply_markup=admin_reklama_kb())
            return True

        attached_lines = ["📄 Biriktirilganlar ro'yxati:"]
        current_code = None
        for movie_code, title, ad_id, ad_name, is_active in rows2:
            movie_code = safe_text(movie_code)
            if movie_code != current_code:
                current_code = movie_code
                attached_lines.append(f"\n🎬 Kod: {movie_code} | Nom: {safe_text(title) or '-'}")
            attached_lines.append(
                f"   └─ 📢 ID={ad_id} {safe_text(ad_name) or '-'} {'✅' if int(is_active or 0) == 1 else '❌'}"
            )
        await safe_send(admin_id, "\n".join(attached_lines), reply_markup=admin_reklama_kb())
        return True

    if text == "📊 Reklamalar statistikasi":
        rows = await list_ads_db(limit=200)
        if not rows:
            await safe_send(admin_id, "Reklamalar yo'q.", reply_markup=admin_reklama_kb())
            return True
        lines = ["📊 Reklamalar statistikasi:"]
        for ad_id, name, _text, _mf, _mt, _bt, _bu, is_active, impressions, clicks, created_at in rows:
            attached = await count_movie_ads_for_ad(int(ad_id))
            imp = int(impressions or 0)
            clk = int(clicks or 0)
            ctr = f"{(clk / imp * 100):.1f}%" if imp else "0.0%"
            lines.append(
                f"\n📢 ID: {ad_id} | {safe_text(name) or '-'}\n👁 {imp} | 🔗 {clk} | 📈 CTR {ctr}\n🎬 Biriktirilgan: {attached} ta\n📅 {safe_text(created_at) or '-'}"
            )
        await safe_send(admin_id, "\n".join(lines), reply_markup=admin_nav_kb())
        return True

    if text in {"↩️ Orqaga", "❌ Cancel"}:
        await reset_to_main_admin(admin_id)
        return True

    await safe_send(admin_id, admin_unknown_input_message("reklama_menu", st.get("step"), text), reply_markup=admin_reklama_kb())
    return True


async def handle_admin_copyright_menu(message: Message) -> bool:
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False
    admin_id = message.from_user.id
    text = safe_text(message.text)
    st = admin_states.get(admin_id) or {}

    if text == "➕ Ruxsat berish":
        admin_states[admin_id] = {"action": "copyright_allow_add", "step": "wait_id"}
        await safe_send(admin_id, "Ruxsat beriladigan user ID ni yuboring.", reply_markup=admin_copyright_menu_kb())
        return True

    if text == "➖ Ruxsatni olish":
        admin_states[admin_id] = {"action": "copyright_allow_remove", "step": "wait_id"}
        await safe_send(admin_id, "Ruxsat olinadigan user ID ni yuboring.", reply_markup=admin_copyright_menu_kb())
        return True

    if text == "📄 Ro'yxat":
        rows = await list_copyright_allow_users()
        if not rows:
            await safe_send(admin_id, "📭 Allowlist bo'sh.", reply_markup=admin_copyright_menu_kb())
            return True
        lines = ["📄 Copyright ruxsatlar ro'yxati:"]
        for uid, added_at in rows:
            lines.append(f"• {uid} | {added_at or '-'}")
        await safe_send(admin_id, "\n".join(lines), reply_markup=admin_copyright_menu_kb())
        return True

    if text == "🔓 Istisno qo'shish":
        admin_states[admin_id] = {"action": "content_exempt_add", "step": "wait_code"}
        await safe_send(admin_id, "Istisno qilinadigan kino/serial kodini yuboring.", reply_markup=admin_copyright_menu_kb())
        return True

    if text == "🔒 Istisno o'chirish":
        admin_states[admin_id] = {"action": "content_exempt_remove", "step": "wait_code"}
        await safe_send(admin_id, "Istisnodan chiqariladigan kodni yuboring.", reply_markup=admin_copyright_menu_kb())
        return True

    if text == "📋 Istisnolar ro'yxati":
        rows = await list_content_copyright_exempt()
        if not rows:
            await safe_send(admin_id, "📭 Hech qanday kontent istisno qilinmagan.", reply_markup=admin_copyright_menu_kb())
            return True
        lines = ["🔓 Istisnolar ro'yxati:"]
        for code, kind, notes, added_at in rows:
            lines.append(f"• {code} | {kind} | {safe_text(notes) or '-'} | {safe_text(added_at) or '-'}")
        await safe_send(admin_id, "\n".join(lines), reply_markup=admin_copyright_menu_kb())
        return True

    if text == "🔍 Kontent holati":
        admin_states[admin_id] = {"action": "content_exempt_status", "step": "wait_code"}
        await safe_send(admin_id, "🔍 Kontent holati\n\nTekshiriladigan kodni yuboring.", reply_markup=admin_copyright_menu_kb())
        return True

    if text == "🛡 Copyright yoqish/o'chirish":
        enabled = copyright_is_enabled_cached()
        if enabled:
            await settings_set("copyright_enabled", "0")
            settings_cache["copyright_enabled"] = "0"
            await safe_send(admin_id, "🛡 Copyright o'chirildi.", reply_markup=admin_copyright_menu_kb())
        else:
            await settings_set("copyright_enabled", "1")
            settings_cache["copyright_enabled"] = "1"
            await safe_send(admin_id, "🛡 Copyright yoqildi.", reply_markup=admin_copyright_menu_kb())
        return True

    if text in {"↩️ Orqaga", "❌ Cancel"}:
        admin_states[admin_id] = {"action": "odamlar_menu", "step": "menu"}
        await safe_send(admin_id, "👤 Odamlar va Huquq menyusi.", reply_markup=admin_odamlar_kb())
        return True

    # TUZATILDI: noto'g'ri kiritilgan matn uchun xatolik o'rniga menyu qayta ko'rsatiladi
    await safe_send(admin_id, "🔒 Copyright boshqaruvi menyusi.", reply_markup=admin_copyright_menu_kb())
    return True


async def handle_admin_reklama_state(message: Message) -> bool:
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False

    admin_id = message.from_user.id
    st = admin_states.get(admin_id) or {}
    action = safe_text(st.get("action"))
    step = safe_text(st.get("step"))
    text = safe_text(message.text)

    # Reklama oqimidagi prompt bosqichlarida menyu tugmalari ustunroq bo'lishi kerak.
    if action in REKLAMA_STATE_ACTIONS:
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return True
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, "📢 Reklama menyusi.", reply_markup=admin_nav_kb())
            return True
        if text in REKLAMA_MENU_TEXTS:
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            if await handle_admin_reklama_menu(message):
                return True

    if action == "copyright_allow_add" and step == "wait_id":
        uid = _safe_int(text)
        if not uid:
            await safe_send(admin_id, "User ID son bo'lishi kerak.", reply_markup=admin_copyright_menu_kb())
            return True
        added = await add_copyright_allow_user(uid)
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(
            admin_id,
            f"✅ User ruxsatga qo'shildi: {uid}" if added else f"ℹ️ Oldin mavjud edi: {uid}",
            reply_markup=admin_copyright_menu_kb(),
        )
        return True

    if action == "copyright_allow_remove" and step == "wait_id":
        uid = _safe_int(text)
        if not uid:
            await safe_send(admin_id, "User ID son bo'lishi kerak.", reply_markup=admin_copyright_menu_kb())
            return True
        removed = await remove_copyright_allow_user(uid)
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(
            admin_id,
            f"✅ User ruxsatdan olindi: {uid}" if removed else f"ℹ️ Bunday user topilmadi: {uid}",
            reply_markup=admin_copyright_menu_kb(),
        )
        return True

    if action == "content_exempt_add" and step == "wait_code":
        code = text
        if not code:
            await safe_send(admin_id, "Kod bo'sh bo'lmasin.", reply_markup=admin_copyright_menu_kb())
            return True
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute("SELECT code, title FROM movies WHERE code = ?", (code,))
            movie_row = await cur.fetchone()
            cur = await db.execute("SELECT series_code, title FROM series WHERE series_code = ?", (code,))
            series_row = await cur.fetchone()
        if movie_row:
            kind = "movie" if safe_text(movie_row[1]) else "nameless"
            title = safe_text(movie_row[1]) or "Nomsiz kino"
        elif series_row:
            kind = "series"
            title = safe_text(series_row[1]) or "Serial"
        else:
            await safe_send(admin_id, f"❌ Bunday kod topilmadi: {code}", reply_markup=admin_copyright_menu_kb())
            return True
        admin_states[admin_id] = {"action": "content_exempt_add", "step": "confirm", "code": code, "kind": kind, "title": title}
        await safe_send(
            admin_id,
            f"✅ Topildi!\n🎬 Nomi: {title}\n🔖 Kod: {code}\n📁 Tur: {kind}\n\nDavom etasizmi? Ha / Yo'q",
            reply_markup=admin_flow_kb(),
        )
        return True

    if action == "content_exempt_add" and step == "confirm":
        if text.lower() not in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
            await safe_send(admin_id, "❌ Bekor qilindi.", reply_markup=admin_copyright_menu_kb())
            return True
        admin_states[admin_id] = {"action": "content_exempt_add", "step": "wait_notes", "code": st.get("code"), "kind": st.get("kind"), "title": st.get("title")}
        await safe_send(admin_id, "Ixtiyoriy izoh yuboring yoki '-' yozing.", reply_markup=admin_flow_kb())
        return True

    if action == "content_exempt_add" and step == "wait_notes":
        code = safe_text(st.get("code"))
        kind = safe_text(st.get("kind"))
        notes = None if text in {"", "-"} else text
        try:
            ok = await add_content_copyright_exempt(code, kind, notes)
        except Exception as exc:
            await safe_send(admin_id, f"Xatolik: {exc}", reply_markup=admin_copyright_menu_kb())
            admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
            return True
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(
            admin_id,
            f"✅ Kod {code} istisno ro'yxatiga qo'shildi." if ok else f"ℹ️ Kod {code} oldin mavjud edi.",
            reply_markup=admin_copyright_menu_kb(),
        )
        return True

    if action == "content_exempt_remove" and step == "wait_code":
        code = text
        row = await get_content_exempt_status(code)
        if not row:
            await safe_send(admin_id, f"❌ Kod {code} istisnolar ro'yxatida yo'q.", reply_markup=admin_copyright_menu_kb())
            return True
        _, kind, notes, added_at = row
        admin_states[admin_id] = {"action": "content_exempt_remove", "step": "confirm", "code": code}
        await safe_send(
            admin_id,
            f"🔓 Hozir istisno: Kod {code} ({kind})\nChiqarsizmi? Ha / Yo'q",
            reply_markup=admin_flow_kb(),
        )
        return True

    if action == "content_exempt_remove" and step == "confirm":
        if text.lower() not in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
            await safe_send(admin_id, "❌ Bekor qilindi.", reply_markup=admin_copyright_menu_kb())
            return True
        code = safe_text(st.get("code"))
        removed = await remove_content_copyright_exempt(code)
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(
            admin_id,
            f"✅ Kod {code} istisnodan chiqarildi." if removed else f"ℹ️ Kod {code} topilmadi.",
            reply_markup=admin_copyright_menu_kb(),
        )
        return True

    if action == "content_exempt_status" and step == "wait_code":
        code = text
        row = await get_content_exempt_status(code)
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        if not row:
            await safe_send(admin_id, f"ℹ️ Kod {code} istisnoda emas.", reply_markup=admin_copyright_menu_kb())
            return True
        code_v, kind_v, notes_v, added_at_v = row
        await safe_send(
            admin_id,
            f"🔍 Kontent holati:\n• Kod: {code_v}\n• Tur: {kind_v}\n• Izoh: {safe_text(notes_v) or '-'}\n• Qo'shilgan: {safe_text(added_at_v) or '-'}",
            reply_markup=admin_copyright_menu_kb(),
        )
        return True

    if action == "ad_add" and step == "wait_name":
        if not text:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin.", reply_markup=admin_nav_kb())
            return True
        admin_states[admin_id] = {"action": "ad_add", "step": "collect_content", "name": text, "buttons": []}
        await safe_send(admin_id, "Reklama matni yoki rasm/video + caption yuboring.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_add" and step == "collect_content":
        media_file_id, media_type = extract_media_from_message(message)
        text_value = safe_text(message.caption or message.text)
        if not text_value and not media_file_id:
            await safe_send(admin_id, "Matn yoki media yuboring.", reply_markup=admin_nav_kb())
            return True
        admin_states[admin_id] = {
            "action": "ad_add",
            "step": "wait_button_decision",
            "name": st.get("name"),
            "text_value": text_value,
            "media_file_id": media_file_id,
            "media_type": media_type,
            "buttons": [],
        }
        await safe_send(admin_id, "Inline tugma qo'shmoqchimisiz? ha / yoq", reply_markup=admin_yes_no_kb())
        return True

    if action == "ad_add" and step == "wait_button_decision":
        if text.lower() in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {**st, "action": "ad_add", "step": "choose_mode", "buttons": []}
            await safe_send(admin_id, "Tugmalarni qay tariqa qo'shishni tanlang.", reply_markup=admin_mode_kb())
            return True
        name = safe_text(st.get("name"))
        text_value = safe_text(st.get("text_value"))
        media_file_id = st.get("media_file_id")
        media_type = st.get("media_type")
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute(
                """
                INSERT INTO ads (name, text, media_file_id, media_type, button_text, button_url, is_active, impressions, clicks, created_at)
                VALUES (?, ?, ?, ?, NULL, NULL, 1, 0, 0, ?)
                """,
                (name, text_value, media_file_id, media_type, now_utc().isoformat()),
            )
            await db.commit()
            ad_id = cur.lastrowid
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama qo'shildi! ID: {ad_id}, Nom: {name}", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_add" and step == "choose_mode":
        if text.lower() == "auto":
            admin_states[admin_id] = {**st, "step": "auto_collecting", "mode": "auto", "buttons": []}
            await safe_send(
                admin_id,
                "Auto rejim: link yuboring. Tugagach 'Tugatdim ✅' bosing.",
                reply_markup=admin_button_flow_kb(),
            )
            return True
        if text.lower() == "manual":
            admin_states[admin_id] = {**st, "step": "manual_wait_button_name", "mode": "manual", "buttons": [], "pending_name": None}
            await safe_send(admin_id, "Manual rejim: avval tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
            return True
        await safe_send(admin_id, "Auto yoki Manual tanlang.", reply_markup=admin_mode_kb())
        return True

    if action == "ad_add" and step == "auto_collecting":
        if text == "Tugatdim ✅":
            buttons = list(st.get("buttons") or [])
            bt_json, bu_json = serialize_inline_buttons(buttons)
            name = safe_text(st.get("name"))
            text_value = safe_text(st.get("text_value"))
            media_file_id = st.get("media_file_id")
            media_type = st.get("media_type")
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute(
                    """
                    INSERT INTO ads (name, text, media_file_id, media_type, button_text, button_url, is_active, impressions, clicks, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 0, 0, ?)
                    """,
                    (name, text_value, media_file_id, media_type, bt_json, bu_json, now_utc().isoformat()),
                )
                await db.commit()
                ad_id = cur.lastrowid
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Reklama qo'shildi! ID: {ad_id}, Nom: {name}", reply_markup=admin_reklama_kb())
            return True
        url = normalize_button_url(text)
        if not url:
            await safe_send(admin_id, "Link yuboring yoki 'Tugatdim ✅' bosing.", reply_markup=admin_button_flow_kb())
            return True
        buttons = list(st.get("buttons") or [])
        buttons.append((infer_auto_button_label(url), url))
        admin_states[admin_id] = {**st, "buttons": buttons, "step": "finish"}
        await safe_send(
            admin_id,
            f"✅ Qabul qilindi: {buttons[-1][0]}\nYana link yuboring yoki tugatish tugmasini bosing.",
            reply_markup=admin_button_flow_kb(),
        )
        return True

    if action == "ad_add" and step == "manual_wait_button_name":
        if text == "Tugatdim ✅":
            buttons = list(st.get("buttons") or [])
            if not buttons:
                await safe_send(admin_id, "Kamida bitta tugma qo'shing yoki Cancel bosing.", reply_markup=admin_button_flow_kb())
                return True
            bt_json, bu_json = serialize_inline_buttons(buttons)
            name = safe_text(st.get("name"))
            text_value = safe_text(st.get("text_value"))
            media_file_id = st.get("media_file_id")
            media_type = st.get("media_type")
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute(
                    """
                    INSERT INTO ads (name, text, media_file_id, media_type, button_text, button_url, is_active, impressions, clicks, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 0, 0, ?)
                    """,
                    (name, text_value, media_file_id, media_type, bt_json, bu_json, now_utc().isoformat()),
                )
                await db.commit()
                ad_id = cur.lastrowid
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Reklama qo'shildi! ID: {ad_id}, Nom: {name}", reply_markup=admin_reklama_kb())
            return True
        if not text:
            await safe_send(admin_id, "Tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
            return True
        admin_states[admin_id] = {**st, "pending_name": text, "step": "manual_wait_button_url"}
        await safe_send(admin_id, "Endi shu tugma uchun istalgan linkni yuboring.", reply_markup=admin_button_flow_kb())
        return True

    if action == "ad_add" and step == "manual_wait_button_url":
        if text in {"Tugatdim ✅", "Yana qo'shish"}:
            await safe_send(admin_id, "Avval linkni yuboring.", reply_markup=admin_button_flow_kb())
            return True
        pending_name = safe_text(st.get("pending_name"))
        if not pending_name:
            admin_states[admin_id] = {**st, "step": "manual_wait_button_name"}
            await safe_send(admin_id, "Avval tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
            return True
        url = normalize_button_url(text)
        if not url:
            await safe_send(admin_id, "Linkni yuboring.", reply_markup=admin_button_flow_kb())
            return True
        buttons = list(st.get("buttons") or [])
        buttons.append((pending_name, url))
        admin_states[admin_id] = {**st, "buttons": buttons, "pending_name": None, "step": "finish"}
        await safe_send(
            admin_id,
            f"✅ Qabul qilindi: {pending_name}\nYana qo'shish yoki tugatish tugmasini bosing.",
            reply_markup=admin_button_flow_kb(),
        )
        return True

    if action == "ad_add" and step == "finish":
        if text == "Yana qo'shish":
            admin_states[admin_id] = {**st, "step": "manual_wait_button_name", "pending_name": None}
            await safe_send(admin_id, "Keyingi tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
            return True
        if text == "Tugatdim ✅":
            buttons = list(st.get("buttons") or [])
            bt_json, bu_json = serialize_inline_buttons(buttons)
            name = safe_text(st.get("name"))
            text_value = safe_text(st.get("text_value"))
            media_file_id = st.get("media_file_id")
            media_type = st.get("media_type")
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute(
                    """
                    INSERT INTO ads (name, text, media_file_id, media_type, button_text, button_url, is_active, impressions, clicks, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 0, 0, ?)
                    """,
                    (name, text_value, media_file_id, media_type, bt_json, bu_json, now_utc().isoformat()),
                )
                await db.commit()
                ad_id = cur.lastrowid
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Reklama qo'shildi! ID: {ad_id}, Nom: {name}", reply_markup=admin_reklama_kb())
            return True
        await safe_send(admin_id, "Yana qo'shish yoki Tugatdim ✅ ni bosing.", reply_markup=admin_button_flow_kb())
        return True

    if action == "ad_remove" and step == "wait_id":
        ad_id = _safe_int(text)
        if not ad_id:
            await safe_send(admin_id, "ID son bo'lishi kerak.", reply_markup=admin_nav_kb())
            return True
        ad_row = await get_ad_by_id(ad_id)
        if not ad_row:
            await safe_send(admin_id, f"❌ Reklama topilmadi: {ad_id}", reply_markup=admin_nav_kb())
            return True
        admin_states[admin_id] = {"action": "ad_remove", "step": "confirm", "ad_id": ad_id}
        await safe_send(admin_id, f"ID={ad_id} '{safe_text(ad_row[1])}' reklamani o'chirasizmi? Ha / Yo'q", reply_markup=admin_nav_kb())
        return True

    if action == "ad_remove" and step == "confirm":
        if text.lower() not in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, "❌ Bekor qilindi.", reply_markup=admin_nav_kb())
            return True
        ad_id = _safe_int(st.get("ad_id"))
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("DELETE FROM movie_ads WHERE ad_id = ?", (ad_id,))
            await db.execute("DELETE FROM ads WHERE id = ?", (ad_id,))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, "✅ Reklama va barcha biriktirishlar o'chirildi.", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_edit" and step == "wait_id":
        ad_id = _safe_int(text)
        ad_row = await get_ad_by_id(ad_id or 0)
        if not ad_row:
            await safe_send(admin_id, "Reklama topilmadi.", reply_markup=admin_nav_kb())
            return True
        admin_states[admin_id] = {"action": "ad_edit", "step": "wait_field", "ad_id": ad_id}
        await safe_send(admin_id, "Nimani o'zgartiramiz? Matn / Media / Tugma / Nom", reply_markup=admin_nav_kb())
        return True

    if action == "ad_edit" and step == "wait_field":
        choice = text.lower()
        if choice.startswith("matn"):
            admin_states[admin_id] = {"action": "ad_edit", "step": "wait_text", "ad_id": st.get("ad_id")}
            await safe_send(admin_id, "Yangi reklama matnini yuboring.", reply_markup=admin_nav_kb())
            return True
        if choice.startswith("media") or choice.startswith("🖼"):
            admin_states[admin_id] = {"action": "ad_edit", "step": "wait_media", "ad_id": st.get("ad_id")}
            await safe_send(admin_id, "Yangi rasm yoki video yuboring.", reply_markup=admin_nav_kb())
            return True
        if choice.startswith("tugma") or choice.startswith("🔗"):
            admin_states[admin_id] = {"action": "ad_edit", "step": "wait_button", "ad_id": st.get("ad_id")}
            await safe_send(admin_id, "Yangi tugma: 'Matn | URL' yoki 'O'chirish' deb yozing.", reply_markup=admin_nav_kb())
            return True
        if choice.startswith("nom") or choice.startswith("📛"):
            admin_states[admin_id] = {"action": "ad_edit", "step": "wait_name", "ad_id": st.get("ad_id")}
            await safe_send(admin_id, "Yangi nomni yuboring.", reply_markup=admin_nav_kb())
            return True
        await safe_send(admin_id, "Matn / Media / Tugma / Nom dan birini yozing.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_edit" and step == "wait_text":
        ad_id = _safe_int(st.get("ad_id"))
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE ads SET text = ? WHERE id = ?", (text, ad_id))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama yangilandi. ID: {ad_id}", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_edit" and step == "wait_media":
        media_file_id, media_type = extract_media_from_message(message)
        if not media_file_id or not media_type:
            await safe_send(admin_id, "Rasm yoki video yuboring.", reply_markup=admin_nav_kb())
            return True
        ad_id = _safe_int(st.get("ad_id"))
        caption_text = safe_text(message.caption or message.text)
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE ads SET media_file_id = ?, media_type = ?, text = ? WHERE id = ?", (media_file_id, media_type, caption_text, ad_id))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama yangilandi. ID: {ad_id}", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_edit" and step == "wait_button":
        ad_id = _safe_int(st.get("ad_id"))
        if text.lower() in {"o'chirish", "ochirish", "delete", "-"}:
            async with aiosqlite.connect(DB_FILE) as db:
                await db.execute("UPDATE ads SET button_text = NULL, button_url = NULL WHERE id = ?", (ad_id,))
                await db.commit()
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Reklama yangilandi. ID: {ad_id}", reply_markup=admin_nav_kb())
            return True
        if "|" not in text:
            await safe_send(admin_id, "Format: Matn | URL", reply_markup=admin_flow_kb())
            return True
        bt, bu = [x.strip() for x in text.split("|", 1)]
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE ads SET button_text = ?, button_url = ? WHERE id = ?", (bt, bu, ad_id))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama yangilandi. ID: {ad_id}", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_edit" and step == "wait_name":
        ad_id = _safe_int(st.get("ad_id"))
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE ads SET name = ? WHERE id = ?", (text, ad_id))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama yangilandi. ID: {ad_id}", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_global_toggle" and step == "confirm":
        if text.lower() not in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, "❌ Bekor qilindi.", reply_markup=admin_nav_kb())
            return True
        enabled = bool(st.get("enabled"))
        new_value = "0" if enabled else "1"
        await settings_set("ads_global_enabled", new_value)
        settings_cache["ads_global_enabled"] = new_value
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        state_text = "O'CHIRILDI" if enabled else "YOQILDI"
        await safe_send(admin_id, f"✅ Reklama tizimi {state_text}.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_attach" and step == "wait_movie_code":
        code = text
        mv = await get_movie_db(code)
        if not mv:
            await safe_send(admin_id, f"❌ Bunday kino topilmadi: {code}", reply_markup=admin_nav_kb())
            return True
        title = safe_text(mv[0]) or "Nomsiz kino"
        admin_states[admin_id] = {"action": "ad_attach", "step": "wait_ad_id", "movie_code": code, "movie_title": title}
        rows = await list_ads_db(limit=50)
        active_list = [r for r in rows if int(r[7] or 0) == 1]
        if active_list:
            lines = [f"🎬 Kino: {title} ({code})", "Faol reklamalar:"]
            for row in active_list[:20]:
                lines.append(f"• {row[0]} | {safe_text(row[1]) or '-'}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_nav_kb())
        else:
            await safe_send(admin_id, f"🎬 Kino: {title} ({code})\nFaol reklamalar yo'q.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_attach" and step == "wait_ad_id":
        ad_id = _safe_int(text)
        if not ad_id:
            await safe_send(admin_id, "Reklama ID son bo'lishi kerak.", reply_markup=admin_nav_kb())
            return True
        movie_code = safe_text(st.get("movie_code"))
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO movie_ads (movie_code, ad_id, created_at)
                VALUES (?, ?, ?)
                """,
                (movie_code, ad_id, now_utc().isoformat()),
            )
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Reklama biriktirildi. Kod {movie_code} uchun ID={ad_id} reklama chiqadi.", reply_markup=admin_reklama_kb())
        return True

    if action == "ad_detach" and step == "wait_mode":
        admin_states[admin_id] = {"action": "ad_detach", "step": "wait_value"}
        await safe_send(admin_id, "Kino kodi yoki Reklama ID bo'yicha uzish uchun qiymat yuboring.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_detach" and step == "wait_value":
        if text.lower() == "hammasi":
            admin_states[admin_id] = {"action": "ad_detach", "step": "wait_mode_all"}
            await safe_send(admin_id, "Qaysi reklama ID bo'yicha uzamiz? Yoki yana 'hammasi'.", reply_markup=admin_nav_kb())
            return True
        if text.isdigit():
            movie_code = text
            async with aiosqlite.connect(DB_FILE) as db:
                await db.execute("DELETE FROM movie_ads WHERE movie_code = ?", (movie_code,))
                await db.commit()
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, "✅ Biriktirish uzildi.", reply_markup=admin_nav_kb())
            return True
        await safe_send(admin_id, "Kod yoki ID yuboring.", reply_markup=admin_nav_kb())
        return True

    if action == "ad_detach" and step == "wait_mode_all":
        ad_id = _safe_int(text)
        if not ad_id:
            await safe_send(admin_id, "Reklama ID son bo'lishi kerak.", reply_markup=admin_flow_kb())
            return True
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("DELETE FROM movie_ads WHERE ad_id = ?", (ad_id,))
            await db.commit()
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, "✅ Biriktirish uzildi.", reply_markup=admin_reklama_kb())
        return True

    return False


async def trim_telegram_video_preview(
    file_id: str,
    seconds: int = NAMLESS_PREVIEW_SECONDS,
    source_path: Optional[Path] = None,
) -> Tuple[Optional[tempfile.TemporaryDirectory], Optional[Path], Optional[str]]:
    file_id = safe_text(file_id)
    if not file_id and source_path is None:
        return None, None, "file_id bo'sh"

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        logger.error("ffmpeg topilmadi. Nameless preview qilinmadi.")
        return None, None, "ffmpeg topilmadi"

    temp_dir = tempfile.TemporaryDirectory(prefix="nameless_preview_")
    temp_root = Path(temp_dir.name)
    output_path = temp_root / "preview.mp4"
    source_file: Optional[Path] = None

    try:
        if source_path is not None and source_path.exists():
            source_file = source_path
        else:
            source_file = temp_root / "source.bin"
            if not await download_telegram_file(file_id, source_file):
                try:
                    temp_dir.cleanup()
                except Exception:
                    pass
                return None, None, "Telegram faylni yuklab bo'lmadi (getFile/download bosqichi)"

        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source_file),
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(output_path),
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _stdout, stderr = await proc.communicate()
        if proc.returncode != 0 or not output_path.exists():
            err_text = safe_text((stderr or b"").decode("utf-8", errors="ignore"))
            logger.error("ffmpeg preview xatosi: %s", err_text or f"returncode={proc.returncode}")
            try:
                temp_dir.cleanup()
            except Exception:
                pass
            return None, None, err_text or f"ffmpeg returncode={proc.returncode}"

        return temp_dir, output_path, None
    except Exception as exc:
        logger.exception("Nameless preview yaratishda xatolik")
        try:
            temp_dir.cleanup()
        except Exception:
            pass
        return None, None, str(exc) or "preview yaratishda kutilmagan xatolik"


async def update_published_post_title(code: str, kind: str, new_title: str) -> bool:
    post = await get_publish_post(code)
    if not post:
        return False

    channel_id = post[7]
    message_id = post[8]
    poster_url = post[9]
    caption = post[10]
    if not channel_id or not message_id:
        await update_publish_post_status(code, title=new_title)
        return False

    new_caption = replace_caption_title(caption, kind, new_title)
    if not new_caption:
        prefix = _movie_or_series_caption_prefix(kind)
        new_caption = f"{prefix} <b>{html.escape(new_title)}</b>\n\n🔖 <b>Kod:</b> {html.escape(code)}"

    try:
        if poster_url:
            await bot.edit_message_caption(
                chat_id=channel_id,
                message_id=int(message_id),
                caption=new_caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb(kind, code),
            )
        else:
            await bot.edit_message_text(
                chat_id=channel_id,
                message_id=int(message_id),
                text=new_caption or "",
                parse_mode="HTML",
                reply_markup=build_public_inline_kb(kind, code),
                disable_web_page_preview=True,
            )
    except Exception:
        logger.exception("Published post title edit failed")

    await update_publish_post_status(
        code,
        title=new_title,
        caption=new_caption,
    )
    return True


async def apply_manual_title_fix(code: str, kind: str, new_title: str) -> bool:
    if kind == "movie":
        mv = await get_movie_db(code)
        if not mv:
            return False
        title, file_id, file_type, year, genre, quality, language, description, country, downloads = mv
        await update_movie_meta_db(code, new_title, year, genre, quality, language, description, country)
    elif kind == "series":
        meta = await get_series_meta(code)
        if not meta:
            return False
        title, language, description, created_at = meta
        await update_series_meta_db(code, new_title, language, description)
    else:
        return False

    await update_published_post_title(code, kind, new_title)
    return True


# ===================== DB =====================
settings_cache: Dict[str, str] = {}




# ===================== KOMPATIBILIK / NAZORATCHI YORDAMCHILARI =====================
# Eski nusxalarda ba'zi helperlar yo'qolib qolgan bo'lsa ham bot yiqilmasligi uchun
# bu blok ularni oldindan kafolatlaydi.

async def init_db():
    log_handler("init_db")
    ensure_parent(DB_FILE)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS ads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                text TEXT,
                media_file_id TEXT,
                media_type TEXT,
                button_text TEXT,
                button_url TEXT,
                is_active INTEGER DEFAULT 1,
                impressions INTEGER DEFAULT 0,
                clicks INTEGER DEFAULT 0,
                created_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS movie_ads (
                movie_code TEXT NOT NULL,
                ad_id INTEGER NOT NULL,
                created_at TEXT,
                PRIMARY KEY (movie_code, ad_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS copyright_exempt_content (
                code TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                notes TEXT,
                added_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                subscribed INTEGER DEFAULT 0,
                last_validated_at TEXT,
                last_seen_at TEXT,
                total_messages INTEGER DEFAULT 0
            )
            """
        )
        try:
            await db.execute("ALTER TABLE users ADD COLUMN username TEXT")
        except Exception:
            pass
        try:
            await db.execute("ALTER TABLE users ADD COLUMN first_name TEXT")
        except Exception:
            pass
        try:
            await db.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT")
        except Exception:
            pass
        try:
            await db.execute("ALTER TABLE users ADD COLUMN total_messages INTEGER DEFAULT 0")
        except Exception:
            pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS blocked_users (
                user_id INTEGER PRIMARY KEY,
                blocked_until TEXT,
                blocked_by INTEGER,
                reason TEXT,
                blocked_at TEXT,
                username TEXT,
                first_name TEXT,
                total_messages INTEGER DEFAULT 0,
                last_seen_at TEXT
            )
            """
        )
        try:
            cur = await db.execute("PRAGMA table_info(blocked_users)")
            blocked_cols = {str(row[1]) for row in await cur.fetchall()}
            for col, ddl in {
                "blocked_until": "TEXT",
                "blocked_by": "INTEGER",
                "reason": "TEXT",
                "blocked_at": "TEXT",
                "username": "TEXT",
                "first_name": "TEXT",
                "total_messages": "INTEGER DEFAULT 0",
                "last_seen_at": "TEXT",
            }.items():
                if col not in blocked_cols:
                    try:
                        await db.execute(f"ALTER TABLE blocked_users ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
        except Exception:
            pass

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_stats (
                user_id INTEGER PRIMARY KEY,
                movie_sends INTEGER DEFAULT 0,
                series_sends INTEGER DEFAULT 0,
                ad_views INTEGER DEFAULT 0,
                ad_clicks INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        try:
            cur = await db.execute("PRAGMA table_info(user_stats)")
            stat_cols = {str(row[1]) for row in await cur.fetchall()}
            for col, ddl in {
                "movie_sends": "INTEGER DEFAULT 0",
                "series_sends": "INTEGER DEFAULT 0",
                "ad_views": "INTEGER DEFAULT 0",
                "ad_clicks": "INTEGER DEFAULT 0",
                "created_at": "TEXT",
                "updated_at": "TEXT",
            }.items():
                if col not in stat_cols:
                    try:
                        await db.execute(f"ALTER TABLE user_stats ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
        except Exception:
            pass

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS groups (
                chat_id TEXT PRIMARY KEY,
                username TEXT,
                title TEXT,
                invite TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS join_monitored (
                chat_id TEXT PRIMARY KEY,
                invite TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS social_networks (
                link_key TEXT PRIMARY KEY,
                link TEXT,
                added_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_join_requests (
                user_id INTEGER,
                chat_id TEXT,
                requested_at TEXT,
                PRIMARY KEY (user_id, chat_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS publish_posts (
                kind TEXT,
                code TEXT PRIMARY KEY,
                status TEXT,
                title TEXT,
                source_title TEXT,
                search_title TEXT,
                reason TEXT,
                channel_id TEXT,
                message_id INTEGER,
                poster_url TEXT,
                caption TEXT,
                tmdb_id TEXT,
                tmdb_type TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS movies (
                code TEXT PRIMARY KEY,
                title TEXT,
                file_id TEXT,
                file_type TEXT,
                year TEXT,
                genre TEXT,
                quality TEXT,
                language TEXT,
                description TEXT,
                country TEXT,
                downloads INTEGER DEFAULT 0,
                original_title TEXT
            )
            """
        )
        try:
            cur = await db.execute("PRAGMA table_info(movies)")
            movie_cols = [row[1] for row in await cur.fetchall()]
            if "original_title" not in movie_cols:
                await db.execute("ALTER TABLE movies ADD COLUMN original_title TEXT")
        except Exception:
            pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS series (
                series_code TEXT PRIMARY KEY,
                title TEXT,
                language TEXT,
                description TEXT,
                created_at TEXT,
                original_title TEXT
            )
            """
        )
        try:
            cur = await db.execute("PRAGMA table_info(series)")
            series_cols = [row[1] for row in await cur.fetchall()]
            if "original_title" not in series_cols:
                await db.execute("ALTER TABLE series ADD COLUMN original_title TEXT")
        except Exception:
            pass
        # Series jadvaliga caption ustunlar (genre, country, year, quality)
        for _col, _ctype in [("genre", "TEXT"), ("country", "TEXT"), ("year", "TEXT"), ("quality", "TEXT")]:
            try:
                await db.execute(f"ALTER TABLE series ADD COLUMN {_col} {_ctype}")
                await db.commit()
            except Exception:
                pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS series_previews (
                series_code TEXT PRIMARY KEY,
                title TEXT,
                poster_url TEXT,
                poster_file_id TEXT,
                poster_local_path TEXT,
                preview_backup_chat_id TEXT,
                preview_backup_message_id INTEGER,
                updated_at TEXT,
                manually_set INTEGER DEFAULT 0
            )
            """
        )
        try:
            cur = await db.execute("PRAGMA table_info(series_previews)")
            cols = [row[1] for row in await cur.fetchall()]
            if "manually_set" not in cols:
                await db.execute("ALTER TABLE series_previews ADD COLUMN manually_set INTEGER DEFAULT 0")
        except Exception:
            pass
        # trailers jadvali eski bazalarda bo'lmasligi mumkin — yaratamiz
        try:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS trailers (
                    code            TEXT PRIMARY KEY,
                    kind            TEXT NOT NULL,
                    tmdb_id         INTEGER,
                    youtube_key     TEXT,
                    youtube_url     TEXT,
                    backup_chat_id  TEXT,
                    backup_message_id INTEGER,
                    title           TEXT,
                    manually_set    INTEGER DEFAULT 0,
                    updated_at      TEXT
                )
            """)
        except Exception:
            pass
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS episodes (
                series_code TEXT,
                episode_number INTEGER,
                file_id TEXT,
                file_type TEXT,
                episode_title TEXT,
                downloads INTEGER DEFAULT 0,
                PRIMARY KEY (series_code, episode_number)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS series_seasons (
                series_code TEXT,
                season_number INTEGER,
                start_episode INTEGER,
                end_episode INTEGER,
                PRIMARY KEY (series_code, season_number)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS trailers (
                code            TEXT PRIMARY KEY,
                kind            TEXT NOT NULL,
                tmdb_id         INTEGER,
                youtube_key     TEXT,
                youtube_url     TEXT,
                backup_chat_id  TEXT,
                backup_message_id INTEGER,
                title           TEXT,
                manually_set    INTEGER DEFAULT 0,
                updated_at      TEXT
            )

            """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS copyright_allowlist (
                user_id INTEGER PRIMARY KEY,
                added_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_admins (
                user_id INTEGER PRIMARY KEY,
                added_by INTEGER,
                added_at TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_items (
                code TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT,
                created_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_plans (
                plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
                months INTEGER NOT NULL,
                price INTEGER NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_balances (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER DEFAULT 0,
                updated_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS premium_subscriptions (
                user_id INTEGER PRIMARY KEY,
                active_until TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                method TEXT NOT NULL,
                card_number TEXT NOT NULL,
                owner_name TEXT NOT NULL,
                note TEXT,
                is_active INTEGER DEFAULT 1,
                created_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_requests (
                order_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                requested_amount INTEGER NOT NULL,
                payable_amount INTEGER NOT NULL,
                method TEXT NOT NULL,
                status TEXT NOT NULL,
                screenshot_file_id TEXT,
                card_id INTEGER,
                admin_id INTEGER,
                rejection_reason TEXT,
                created_at TEXT,
                updated_at TEXT,
                approved_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                created_at TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS code_recycle_pool (
                kind TEXT NOT NULL,
                scope TEXT DEFAULT '',
                code INTEGER NOT NULL,
                created_at TEXT,
                PRIMARY KEY (kind, scope, code)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS managed_channels (
                chat_id TEXT PRIMARY KEY,
                title TEXT,
                username TEXT,
                purpose TEXT DEFAULT 'storage',
                status TEXT DEFAULT 'active',
                added_at TEXT,
                updated_at TEXT,
                last_snapshot_file_id TEXT,
                last_snapshot_path TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS account_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT,
                file_id TEXT,
                file_name TEXT,
                created_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS account_backup_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                phase TEXT DEFAULT 'content',
                status TEXT DEFAULT 'idle',
                signature TEXT,
                snapshot_path TEXT,
                item_index INTEGER DEFAULT 0,
                target_index INTEGER DEFAULT 0,
                total_items INTEGER DEFAULT 0,
                total_targets INTEGER DEFAULT 0,
                last_item_key TEXT,
                updated_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS archive_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT,
                code TEXT,
                episode_number INTEGER,
                chat_id TEXT,
                message_id INTEGER,
                file_id TEXT,
                file_type TEXT,
                caption TEXT,
                created_at TEXT
            )
            """
        )
        for ddl in [
            "ALTER TABLE movies ADD COLUMN source_chat_id TEXT",
            "ALTER TABLE movies ADD COLUMN source_message_id INTEGER",
            "ALTER TABLE movies ADD COLUMN archive_chat_id TEXT",
            "ALTER TABLE movies ADD COLUMN archive_message_id INTEGER",
            "ALTER TABLE episodes ADD COLUMN source_chat_id TEXT",
            "ALTER TABLE episodes ADD COLUMN source_message_id INTEGER",
            "ALTER TABLE episodes ADD COLUMN archive_chat_id TEXT",
            "ALTER TABLE episodes ADD COLUMN archive_message_id INTEGER",
            "ALTER TABLE payment_requests ADD COLUMN card_id INTEGER",
            "ALTER TABLE series_previews ADD COLUMN poster_local_path TEXT",
            "ALTER TABLE series_previews ADD COLUMN preview_backup_chat_id TEXT",
            "ALTER TABLE series_previews ADD COLUMN preview_backup_message_id INTEGER",
        ]:
            try:
                await db.execute(ddl)
            except Exception as e:
                if "duplicate column name" not in str(e).lower() and "duplicate" not in str(e).lower():
                    raise

        await db.commit()

        await db.execute(
            "INSERT OR IGNORE INTO bot_admins(user_id, added_by, added_at) VALUES(?, ?, ?)",
            (int(ADMIN_ID), int(ADMIN_ID), now_utc().isoformat()),
        )
        await db.commit()

    await ensure_payment_requests_schema()

    # default settings
    await settings_set("next_code", await settings_get("next_code") or "100")
    await settings_set("next_series_code", await settings_get("next_series_code") or "1000")
    await settings_set("next_nameless_code", await settings_get("next_nameless_code") or "1")
    await settings_set("codes_link", await settings_get("codes_link") or "")
    await settings_set("publish_channel", await settings_get("publish_channel") or "")
    await settings_set("copyright_enabled", await settings_get("copyright_enabled") or "0")
    await settings_set("premium_enabled", await settings_get("premium_enabled") or "1")
    await settings_set("last_account_snapshot_path", await settings_get("last_account_snapshot_path") or "")
    await settings_set("search_link", await settings_get("search_link") or "")
    await settings_set("content_hide_enabled", await settings_get("content_hide_enabled") or "0")
    await settings_set("content_hide_hours", await settings_get("content_hide_hours") or "3")
    await settings_set("search_link", await settings_get("search_link") or "")


async def settings_get(key: str) -> Optional[str]:
    if key in settings_cache:
        return settings_cache[key]
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        if row:
            value = row[0]
            settings_cache[key] = value
            return value
        return None


async def settings_set(key: str, value: str):
    settings_cache[key] = value
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
            (key, value),
        )
        await db.commit()



async def ensure_payment_requests_schema():
    """payment_requests jadvalini eski va yangi sxemalar bilan moslaydi.

    Eski bazalarda quyidagi ustunlar bo'lishi mumkin:
    - id, user_id, card_id, amount, receipt_file_id, receipt_file_type,
      status, admin_id, admin_note, created_at, decided_at

    Joriy kod esa quyidagi ustunlarga tayanadi:
    - order_id, user_id, requested_amount, payable_amount, method, status,
      screenshot_file_id, card_id, admin_id, rejection_reason, created_at,
      updated_at, approved_at

    Ushbu funksiya mavjud jadvalni buzmasdan yetishmayotgan ustunlarni qo'shadi
    va eski yozuvlarni yangi formatga moslab to'ldiradi.
    """
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_requests (
                order_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                requested_amount INTEGER NOT NULL,
                payable_amount INTEGER NOT NULL,
                method TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'waiting_payment',
                screenshot_file_id TEXT,
                card_id INTEGER,
                admin_id INTEGER,
                rejection_reason TEXT,
                created_at TEXT,
                updated_at TEXT,
                approved_at TEXT
            )
            """
        )

        cur = await db.execute("PRAGMA table_info(payment_requests)")
        rows = await cur.fetchall()
        cols = {str(r[1]) for r in rows}

        # Legacy bazada yetishmaydigan ustunlarni qo'shamiz.
        for ddl in [
            "ALTER TABLE payment_requests ADD COLUMN order_id TEXT",
            "ALTER TABLE payment_requests ADD COLUMN requested_amount INTEGER",
            "ALTER TABLE payment_requests ADD COLUMN payable_amount INTEGER",
            "ALTER TABLE payment_requests ADD COLUMN method TEXT",
            "ALTER TABLE payment_requests ADD COLUMN screenshot_file_id TEXT",
            "ALTER TABLE payment_requests ADD COLUMN rejection_reason TEXT",
            "ALTER TABLE payment_requests ADD COLUMN updated_at TEXT",
            "ALTER TABLE payment_requests ADD COLUMN approved_at TEXT",
        ]:
            try:
                if "ADD COLUMN order_id" in ddl and "order_id" in cols:
                    continue
                if "ADD COLUMN requested_amount" in ddl and "requested_amount" in cols:
                    continue
                if "ADD COLUMN payable_amount" in ddl and "payable_amount" in cols:
                    continue
                if "ADD COLUMN method" in ddl and "method" in cols:
                    continue
                if "ADD COLUMN screenshot_file_id" in ddl and "screenshot_file_id" in cols:
                    continue
                if "ADD COLUMN rejection_reason" in ddl and "rejection_reason" in cols:
                    continue
                if "ADD COLUMN updated_at" in ddl and "updated_at" in cols:
                    continue
                if "ADD COLUMN approved_at" in ddl and "approved_at" in cols:
                    continue
                await db.execute(ddl)
            except Exception as e:
                if "duplicate column name" not in str(e).lower() and "duplicate" not in str(e).lower():
                    raise

        # Eski yozuvlarni yangi ustunlarga moslab to'ldiramiz.
        cur = await db.execute("PRAGMA table_info(payment_requests)")
        rows = await cur.fetchall()
        cols = {str(r[1]) for r in rows}

        if "order_id" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET order_id = COALESCE(order_id, 'LEGACY' || printf('%08d', id))
                WHERE order_id IS NULL OR TRIM(order_id) = ''
                """
            )

        if "requested_amount" in cols and "amount" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET requested_amount = COALESCE(requested_amount, amount)
                WHERE requested_amount IS NULL OR requested_amount = 0
                """
            )

        if "payable_amount" in cols and "amount" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET payable_amount = COALESCE(payable_amount, amount)
                WHERE payable_amount IS NULL OR payable_amount = 0
                """
            )

        if "method" in cols and "card_id" in cols:
            # Karta orqali method topilsa shu yerga yozamiz; topilmasa legacy qoldiramiz.
            try:
                await db.execute(
                    """
                    UPDATE payment_requests
                    SET method = COALESCE(
                        method,
                        (
                            SELECT LOWER(COALESCE(method, ''))
                            FROM payment_cards
                            WHERE payment_cards.id = payment_requests.card_id
                        ),
                        'legacy'
                    )
                    WHERE method IS NULL OR TRIM(method) = ''
                    """
                )
            except Exception:
                pass

        if "screenshot_file_id" in cols and "receipt_file_id" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET screenshot_file_id = COALESCE(screenshot_file_id, receipt_file_id)
                WHERE screenshot_file_id IS NULL OR TRIM(screenshot_file_id) = ''
                """
            )

        if "rejection_reason" in cols and "admin_note" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET rejection_reason = COALESCE(rejection_reason, admin_note)
                WHERE rejection_reason IS NULL OR TRIM(rejection_reason) = ''
                """
            )

        if "updated_at" in cols:
            if "decided_at" in cols:
                await db.execute(
                    """
                    UPDATE payment_requests
                    SET updated_at = COALESCE(updated_at, decided_at, created_at)
                    WHERE updated_at IS NULL OR TRIM(updated_at) = ''
                    """
                )
            else:
                await db.execute(
                    """
                    UPDATE payment_requests
                    SET updated_at = COALESCE(updated_at, created_at)
                    WHERE updated_at IS NULL OR TRIM(updated_at) = ''
                    """
                )

        if "approved_at" in cols:
            if "decided_at" in cols:
                await db.execute(
                    """
                    UPDATE payment_requests
                    SET approved_at = COALESCE(
                        approved_at,
                        CASE WHEN LOWER(COALESCE(status, '')) = 'approved' THEN decided_at ELSE NULL END
                    )
                    WHERE approved_at IS NULL OR TRIM(approved_at) = ''
                    """
                )

        if "status" in cols:
            await db.execute(
                """
                UPDATE payment_requests
                SET status = CASE LOWER(COALESCE(status, ''))
                    WHEN 'pending' THEN 'waiting_payment'
                    WHEN 'waiting' THEN 'waiting_payment'
                    WHEN 'paid' THEN 'sent_to_admin'
                    WHEN 'sent' THEN 'sent_to_admin'
                    WHEN 'declined' THEN 'rejected'
                    WHEN 'cancelled' THEN 'rejected'
                    WHEN 'canceled' THEN 'rejected'
                    ELSE status
                END
                WHERE status IS NOT NULL
                """
            )

        try:
            await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_requests_order_id ON payment_requests(order_id)")
        except Exception:
            pass

        await db.commit()


async def _nazoratchi_tz_now() -> datetime.datetime:
    return datetime.datetime.now(NAZORATCHI_TZ)


async def _sleep_until_next_night() -> None:
    now_local = await _nazoratchi_tz_now()
    run_at = now_local.replace(
        hour=NAZORATCHI_NIGHT_HOUR,
        minute=NAZORATCHI_NIGHT_MINUTE,
        second=0,
        microsecond=0,
    )
    if run_at <= now_local:
        run_at += datetime.timedelta(days=1)
    seconds = max(1.0, (run_at - now_local).total_seconds())
    await asyncio.sleep(seconds)


async def list_archive_messages_db(kind: Optional[str] = None, code: Optional[str] = None, episode_number: Optional[int] = None) -> List[Tuple[Any, ...]]:
    query = "SELECT id, kind, code, episode_number, chat_id, message_id, file_id, file_type, caption, created_at FROM archive_messages"
    where = []
    params: List[Any] = []
    if kind:
        where.append("kind = ?")
        params.append(safe_text(kind))
    if code is not None:
        where.append("code = ?")
        params.append(safe_text(code))
    if episode_number is not None:
        where.append("episode_number = ?")
        params.append(int(episode_number))
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY id DESC"
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(query, tuple(params))
        return await cur.fetchall()


async def find_archive_candidates(kind: str, code: str, episode_number: Optional[int] = None, title: Optional[str] = None, limit: int = 20) -> List[Tuple[Any, ...]]:
    rows = await list_archive_messages_db(kind=kind, code=code, episode_number=episode_number)
    if rows:
        return rows[:limit]
    if title:
        title_s = safe_text(title)
        if title_s:
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute(
                    "SELECT id, kind, code, episode_number, chat_id, message_id, file_id, file_type, caption, created_at FROM archive_messages WHERE kind = ? AND caption LIKE ? ORDER BY id DESC LIMIT ?",
                    (safe_text(kind), f"%{title_s}%", int(limit)),
                )
                return await cur.fetchall()
    return []


def _nazoratchi_item_label(kind: str, code: str, episode_number: Optional[int] = None) -> str:
    kind_s = safe_text(kind) or "?"
    code_s = safe_text(code) or "?"
    if episode_number is None:
        return f"{kind_s}|{code_s}"
    return f"{kind_s}|{code_s}-{episode_number}"


async def cleanup_duplicate_archive_messages(notify_admin: bool = True) -> Dict[str, Any]:
    rows = await list_archive_messages_db()
    groups: Dict[Tuple[str, str, Any, str], List[Tuple[Any, ...]]] = {}
    for row in rows:
        key = (safe_text(row[1]), safe_text(row[2]), row[3], str(row[4]))
        groups.setdefault(key, []).append(row)

    duplicate_groups = 0
    deleted = 0
    report_lines: List[str] = []
    for key, items in groups.items():
        if len(items) <= 1:
            continue
        duplicate_groups += 1
        kind, code, episode_number, chat_id = key
        keep = sorted(items, key=lambda r: int(r[0] or 0), reverse=True)[0]
        report_lines.append(f"• {_nazoratchi_item_label(kind, code, episode_number)} | chat={chat_id} | {len(items)} ta")
        for row in items:
            if row[0] == keep[0]:
                continue
            try:
                await bot.delete_message(chat_id=str(row[4]), message_id=int(row[5]))
            except Exception:
                pass
            try:
                async with aiosqlite.connect(DB_FILE) as db:
                    await db.execute("DELETE FROM archive_messages WHERE id = ?", (int(row[0]),))
                    await db.commit()
                deleted += 1
            except Exception:
                pass

    return {"duplicate_groups": duplicate_groups, "deleted": deleted, "report_lines": report_lines}


async def cleanup_duplicate_episode_rows(notify_admin: bool = True) -> Dict[str, Any]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT series_code, episode_number, COUNT(*) AS cnt, MAX(id) AS keep_id
            FROM episodes
            GROUP BY series_code, episode_number
            HAVING COUNT(*) > 1
            ORDER BY cnt DESC, series_code, episode_number
            """
        )
        dup_groups = await cur.fetchall()

    duplicate_groups = 0
    deleted = 0
    report_lines: List[str] = []
    for series_code, episode_number, cnt, keep_id in dup_groups:
        duplicate_groups += 1
        report_lines.append(f"• {_nazoratchi_item_label('episode', series_code, episode_number)} | {cnt} ta")
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute(
                """
                SELECT id, archive_chat_id, archive_message_id
                FROM episodes
                WHERE series_code = ? AND episode_number = ? AND id != ?
                ORDER BY id DESC
                """,
                (series_code, episode_number, int(keep_id)),
            )
            rows = await cur.fetchall()
            for row in rows:
                row_id, archive_chat_id, archive_message_id = row
                try:
                    if archive_chat_id and archive_message_id:
                        await bot.delete_message(chat_id=str(archive_chat_id), message_id=int(archive_message_id))
                except Exception:
                    pass
                try:
                    await db.execute("DELETE FROM episodes WHERE id = ?", (int(row_id),))
                    deleted += 1
                except Exception:
                    pass
            await db.commit()

    if notify_admin and (duplicate_groups or deleted):
        text = [
            "🕵 Nazoratchi episode duplicate tahlili yakunlandi.",
            f"• Guruhlar: {duplicate_groups}",
            f"• O'chirilgan ortiqcha yozuvlar: {deleted}",
        ]
        if report_lines:
            text.append("")
            text.append("Topilgan duplicate episode guruhlar:")
            text.extend(report_lines[:30])
        await safe_send(ADMIN_ID, "\n".join(text))
    return {"duplicate_groups": duplicate_groups, "deleted": deleted, "report_lines": report_lines}


async def cleanup_duplicate_content_records(notify_admin: bool = True) -> Dict[str, Any]:
    archive_result = await cleanup_duplicate_archive_messages(notify_admin=False)
    episode_result = await cleanup_duplicate_episode_rows(notify_admin=False)
    total_groups = int(archive_result.get("duplicate_groups", 0)) + int(episode_result.get("duplicate_groups", 0))
    total_deleted = int(archive_result.get("deleted", 0)) + int(episode_result.get("deleted", 0))
    report_lines = list(archive_result.get("report_lines", [])) + list(episode_result.get("report_lines", []))

    if notify_admin and (total_groups or total_deleted):
        text = [
            "🕵 Nazoratchi duplicate tahlili yakunlandi.",
            f"• Guruhlar: {total_groups}",
            f"• O'chirilgan ortiqcha yozuvlar: {total_deleted}",
        ]
        if report_lines:
            text.append("")
            text.append("Topilgan duplicate guruhlar:")
            text.extend(report_lines[:40])
        await safe_send(ADMIN_ID, "\n".join(text))

    return {
        "duplicate_groups": total_groups,
        "deleted": total_deleted,
        "report_lines": report_lines,
    }


async def nazoratchi_repair_media(
    kind: str,
    code: str,
    *,
    episode_number: Optional[int] = None,
    user_id: Optional[int] = None,
    caption: Optional[str] = None,
    reply_markup: Optional[Any] = None,
    source_title: Optional[str] = None,
) -> bool:
    """Backup ichidan media topib, DB yozuvini qayta bog'laydi.

    Muhim: bu funksiya userga media yubormaydi. Avval DB tuzatiladi, keyin
    calling taraf qayta yuborishni alohida qiladi. Shunda copyright/protect_content
    oqimi buzilmaydi.
    """
    kind = safe_text(kind)
    code = safe_text(code)
    if not kind or not code:
        return False

    if kind in {"movie", "nameless"}:
        full = await get_movie_db_full(code)
        if not full:
            return False
        (
            title,
            file_id,
            file_type,
            year,
            genre,
            quality,
            language,
            description,
            country,
            downloads,
            source_chat_id,
            source_message_id,
            archive_chat_id,
            archive_message_id,
        ) = full
        title_for_search = safe_text(title) or safe_text(source_title) or code
        candidates = await find_archive_candidates("movie", code, title=title_for_search)
        if not candidates:
            return False
        for row in candidates:
            chat_id, message_id, candidate_file_id, candidate_file_type = row[4], row[5], row[6], row[7]
            try:
                await add_movie_db(
                    code=code,
                    title=title,
                    file_id=safe_text(candidate_file_id) or file_id,
                    file_type=safe_text(candidate_file_type) or file_type,
                    year=year,
                    genre=genre,
                    quality=quality,
                    language=language,
                    description=description,
                    country=country,
                    source_chat_id=source_chat_id,
                    source_message_id=source_message_id,
                    archive_chat_id=str(chat_id),
                    archive_message_id=int(message_id),
                )
                return True
            except Exception:
                continue
        return False

    if kind == "episode":
        if not episode_number:
            return False
        ep = await get_episode_db_full(code, int(episode_number))
        meta = await get_series_meta(code)
        if not ep or not meta:
            return False
        file_id, file_type, ep_title, downloads, source_chat_id, source_message_id, archive_chat_id, archive_message_id = ep
        series_title = safe_text(meta[0])
        candidates = await find_archive_candidates("episode", code, episode_number=int(episode_number), title=series_title)
        if not candidates:
            return False
        for row in candidates:
            chat_id, message_id, candidate_file_id, candidate_file_type = row[4], row[5], row[6], row[7]
            try:
                await add_episode_db(
                    code,
                    int(episode_number),
                    safe_text(candidate_file_id) or file_id,
                    safe_text(candidate_file_type) or file_type,
                    ep_title,
                    source_chat_id,
                    source_message_id,
                    str(chat_id),
                    int(message_id),
                )
                return True
            except Exception:
                continue
        return False

    return False


async def run_nazoratchi_scan(trigger: str = "manual") -> Dict[str, Any]:
    """Kechasi yoki qo'lda ishlaydigan tahlil: duplicate tozalash va buzilgan media file_id'larini tiklash."""
    global NAZORATCHI_LAST_RUN_AT
    async with NAZORATCHI_LOCK:
        repaired = 0
        missing = 0
        invalid_file_ids = 0
        missing_items: List[str] = []
        duplicate_result = await cleanup_duplicate_content_records(notify_admin=True)

        try:
            movie_codes = [r[0] for r in await list_movies_db(limit=1000000)]
        except Exception:
            movie_codes = []
        for code in movie_codes:
            try:
                full = await get_movie_db_full(code)
                if not full:
                    continue
                title, file_id, file_type, year, genre, quality, language, description, country, downloads, source_chat_id, source_message_id, archive_chat_id, archive_message_id = full
                refs_missing = not file_id or not archive_chat_id or not archive_message_id or not source_chat_id or not source_message_id
                file_broken = False
                if file_id:
                    file_broken = not await is_media_file_id_alive(file_id)
                if refs_missing or file_broken:
                    if file_broken:
                        invalid_file_ids += 1
                    ok = await nazoratchi_repair_media(
                        "movie",
                        code,
                        user_id=None,
                        source_title=title,
                    )
                    if ok:
                        repaired += 1
                    else:
                        missing += 1
                        missing_items.append(_nazoratchi_item_label("movie", code))
            except Exception:
                missing += 1
                missing_items.append(_nazoratchi_item_label("movie", code))

        try:
            series_rows = await list_series_db(limit=1000000)
        except Exception:
            series_rows = []
        for series_code, series_title, language, description, created_at in series_rows:
            try:
                eps = await get_series_episodes(series_code)
            except Exception:
                eps = []
            for ep in eps:
                try:
                    epn = int(ep[0])
                    full_ep = await get_episode_db_full(series_code, epn)
                    if not full_ep:
                        missing += 1
                        missing_items.append(_nazoratchi_item_label("episode", series_code, epn))
                        continue
                    file_id, file_type, ep_title, downloads, source_chat_id, source_message_id, archive_chat_id, archive_message_id = full_ep
                    refs_missing = not file_id or not archive_chat_id or not archive_message_id or not source_chat_id or not source_message_id
                    file_broken = False
                    if file_id:
                        file_broken = not await is_media_file_id_alive(file_id)
                    if refs_missing or file_broken:
                        if file_broken:
                            invalid_file_ids += 1
                        ok = await nazoratchi_repair_media(
                            "episode",
                            series_code,
                            episode_number=epn,
                            user_id=None,
                            source_title=series_title,
                        )
                        if ok:
                            repaired += 1
                        else:
                            missing += 1
                            missing_items.append(_nazoratchi_item_label("episode", series_code, epn))
                except Exception:
                    missing += 1
                    try:
                        missing_items.append(_nazoratchi_item_label("episode", series_code, int(ep[0])))
                    except Exception:
                        missing_items.append(_nazoratchi_item_label("episode", series_code))

        NAZORATCHI_LAST_RUN_AT = now_utc().isoformat()
        lines = [
            "🕵 Nazoratchi skani tugadi.",
            f"• Trigger: {trigger}",
            f"• Qayta bog'langan: {repaired}",
            f"• Buzilgan file_id: {invalid_file_ids}",
            f"• Topilmadi: {missing}",
            f"• Duplicate guruhlar: {duplicate_result.get('duplicate_groups', 0)}",
            f"• O'chirilgan ortiqcha yozuvlar: {duplicate_result.get('deleted', 0)}",
        ]
        if missing_items:
            lines.append("")
            lines.append("Topilmadi ro'yxati:")
            lines.extend(missing_items[:50])
        if duplicate_result.get('report_lines'):
            lines.append("")
            lines.append("Duplicate ro'yxati:")
            lines.extend(list(duplicate_result.get('report_lines', []))[:30])
        await safe_send(ADMIN_ID, "\n".join(lines))
        return {"repaired": repaired, "missing": missing, "invalid_file_ids": invalid_file_ids, "missing_items": missing_items, **duplicate_result}


async def _nazoratchi_loop() -> None:
    global NAZORATCHI_ENABLED, NAZORATCHI_TASK
    try:
        # Birinchi ishga tushishda tezkor skan
        await run_nazoratchi_scan(trigger="manual-start")
        while NAZORATCHI_ENABLED:
            await _sleep_until_next_night()
            if not NAZORATCHI_ENABLED:
                break
            await run_nazoratchi_scan(trigger="nightly")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.exception("nazoratchi loop error")
        try:
            await safe_send(ADMIN_ID, f"⚠️ Nazoratchi to'xtab qoldi: {exc}")
        except Exception:
            pass
    finally:
        NAZORATCHI_ENABLED = False
        NAZORATCHI_TASK = None


async def start_nazoratchi_service(admin_id: int) -> bool:
    global NAZORATCHI_ENABLED, NAZORATCHI_TASK
    if NAZORATCHI_TASK and not NAZORATCHI_TASK.done() and NAZORATCHI_ENABLED:
        await safe_send(admin_id, "🕵 Nazoratchi ishlayapti. To'xtasa yana ishga tushirishingiz mumkin.")
        return False

    NAZORATCHI_ENABLED = True
    NAZORATCHI_TASK = asyncio.create_task(_nazoratchi_loop())
    await safe_send(admin_id, "🕵 Nazoratchi ishga tushdi. Endi u fonda ishlaydi va kechasi avtomatik skan qiladi.")
    return True


async def trigger_nazoratchi_on_media_error(kind: str, code: str, *, episode_number: Optional[int] = None, user_id: Optional[int] = None, caption: Optional[str] = None, reply_markup: Optional[Any] = None, source_title: Optional[str] = None) -> bool:
    """Media yuborishda xatolik chiqsa, backupdan qayta tiklashga urinadi.

    Bu yerda userga qayta yuborilmaydi. DB tuzatilgach calling taraf qayta yuboradi.
    """
    try:
        ok = await nazoratchi_repair_media(kind, code, episode_number=episode_number, user_id=None, caption=caption, reply_markup=reply_markup, source_title=source_title)
        if ok:
            await safe_send(ADMIN_ID, f"✅ Nazoratchi tikladi: {kind} | {code}{('-' + str(episode_number)) if episode_number is not None else ''}")
            return True
        await safe_send(ADMIN_ID, f"⚠️ Nazoratchi topa olmadi: {kind} | {code}{('-' + str(episode_number)) if episode_number is not None else ''}")
    except Exception as exc:
        logger.exception("trigger_nazoratchi_on_media_error failed")
        try:
            await safe_send(ADMIN_ID, f"⚠️ Nazoratchi repair xatosi: {kind} | {code} | {exc}")
        except Exception:
            pass
    return False


async def ensure_code_recycle_table():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS code_recycle_pool (
                kind TEXT NOT NULL,
                scope TEXT DEFAULT '',
                code INTEGER NOT NULL,
                created_at TEXT,
                PRIMARY KEY (kind, scope, code)
            )
            """
        )
        await db.commit()


async def recycle_code(kind: str, code: int, scope: str = ""):
    try:
        code_int = int(code)
    except Exception:
        return
    await ensure_code_recycle_table()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO code_recycle_pool(kind, scope, code, created_at)
            VALUES(?, ?, ?, ?)
            """,
            (safe_text(kind), safe_text(scope), code_int, now_utc().isoformat()),
        )
        await db.commit()


async def pop_recycled_code(kind: str, scope: str = "") -> Optional[int]:
    await ensure_code_recycle_table()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT code
            FROM code_recycle_pool
            WHERE kind = ? AND scope = ?
            ORDER BY code ASC
            LIMIT 1
            """,
            (safe_text(kind), safe_text(scope)),
        )
        row = await cur.fetchone()
        if not row:
            return None
        code = int(row[0])
        await db.execute(
            """
            DELETE FROM code_recycle_pool
            WHERE kind = ? AND scope = ? AND code = ?
            """,
            (safe_text(kind), safe_text(scope), code),
        )
        await db.commit()
        return code


async def allocate_numeric_code(
    kind: str,
    setting_key: str,
    start_value: int,
    scope: str = "",
    nameless_threshold: Optional[int] = None,
    nameless_floor: Optional[int] = None,
) -> str:
    recycled = await pop_recycled_code(kind, scope)
    if recycled is not None:
        return str(recycled)

    current_raw = await settings_get(setting_key)
    try:
        current = int(current_raw or start_value)
    except Exception:
        current = start_value

    if kind == "movie":
        movie_count = await count_movie_content_rows()
        if movie_count >= 4999:
            current = max(current, 10000)
        elif movie_count >= 999:
            current = max(current, 3000)

    if kind == "nameless":
        if nameless_threshold is None:
            nameless_threshold = 99
        if nameless_floor is None:
            nameless_floor = 5000
        cnt = await count_nameless_movies()
        if cnt >= nameless_threshold:
            current = max(current, nameless_floor)

    await settings_set(setting_key, str(current + 1))
    return str(current)


async def allocate_episode_number(series_code: str) -> int:
    recycled = await pop_recycled_code("episode", scope=str(series_code))
    if recycled is not None:
        return recycled

    max_num = await get_max_episode_number(series_code)
    return int(max_num) + 1


async def recycle_episode_number(series_code: str, episode_number: int):
    await recycle_code("episode", int(episode_number), scope=str(series_code))


async def recycle_movie_code(code: str):
    if re.fullmatch(r"\d+", safe_text(code)):
        await recycle_code("movie", int(code))


async def recycle_series_code(series_code: str):
    if re.fullmatch(r"\d+", safe_text(series_code)):
        await recycle_code("series", int(series_code))


async def recycle_nameless_code(code: str):
    if re.fullmatch(r"\d+", safe_text(code)):
        await recycle_code("nameless", int(code))



async def add_user_db(user_id: int, username: Optional[str] = None, first_name: Optional[str] = None):
    uid = _safe_int(user_id)
    if uid is None or uid < 100000:
        logger.warning("add_user_db: invalid user_id skipped: %r", user_id)
        return
    await ensure_account_backup_state_table()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO users(user_id, subscribed, last_validated_at, username, first_name, last_seen_at, total_messages)
            VALUES(?, 0, NULL, ?, ?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET
                username = COALESCE(excluded.username, users.username),
                first_name = COALESCE(excluded.first_name, users.first_name),
                last_seen_at = excluded.last_seen_at
            """,
            (uid, safe_text(username) or None, safe_text(first_name) or None, now_utc().isoformat()),
        )
        await db.commit()


async def update_user_last_validated(user_id: int, validated_at: datetime.datetime):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE users SET subscribed = 1, last_validated_at = ?, last_seen_at = ? WHERE user_id = ?",
            (validated_at.isoformat(), validated_at.isoformat(), user_id),
        )
        await db.commit()


async def invalidate_user_subscription(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE users SET subscribed = 0, last_seen_at = ? WHERE user_id = ?", (now_utc().isoformat(), user_id))
        await db.commit()


async def get_user_record_db(user_id: int) -> Tuple[int, Optional[datetime.datetime]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT subscribed, last_validated_at FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cur.fetchone()
    if not row:
        return 0, None
    subscribed = int(row[0] or 0)
    last_validated_at = None
    if row[1]:
        try:
            last_validated_at = datetime.datetime.fromisoformat(row[1])
            if last_validated_at.tzinfo is None:
                last_validated_at = last_validated_at.replace(tzinfo=datetime.timezone.utc)
        except Exception:
            last_validated_at = None
    return subscribed, last_validated_at


async def increment_user_messages(user_id: int, username: Optional[str] = None, first_name: Optional[str] = None) -> None:
    uid = _safe_int(user_id)
    if uid is None or uid < 100000:
        return
    await add_user_db(uid, username=username, first_name=first_name)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE users SET total_messages = COALESCE(total_messages, 0) + 1, last_seen_at = ? WHERE user_id = ?",
            (now_utc().isoformat(), uid),
        )
        await db.commit()


async def is_user_blocked(user_id: int) -> bool:
    uid = _safe_int(user_id)
    if uid is None:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT blocked_until FROM blocked_users WHERE user_id = ?",
            (uid,),
        )
        row = await cur.fetchone()
        if not row:
            return False
        blocked_until = safe_text(row[0])
        if not blocked_until:
            return True
        try:
            dt = datetime.datetime.fromisoformat(blocked_until)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt > now_utc()
        except Exception:
            return True


def parse_block_duration(raw: str) -> Optional[datetime.timedelta]:
    text = safe_text(raw).lower().replace(" ", "")
    if not text:
        return None
    if text in {"permanent", "perm", "forever", "doimiy"}:
        return None
    total = datetime.timedelta()
    for num, unit in re.findall(r"(\d+)([dhm])", text):
        val = int(num)
        if unit == "d":
            total += datetime.timedelta(days=val)
        elif unit == "h":
            total += datetime.timedelta(hours=val)
        elif unit == "m":
            total += datetime.timedelta(minutes=val)
    return total if total.total_seconds() > 0 else None


async def ensure_user_block_stats_schema() -> None:
    """Legacy DB'larda blok/statistik jadval ustunlarini moslaydi."""
    async with aiosqlite.connect(DB_FILE) as db:
        try:
            cur = await db.execute("PRAGMA table_info(blocked_users)")
            blocked_cols = {str(row[1]) for row in await cur.fetchall()}
            for col, ddl in {
                "blocked_until": "TEXT",
                "blocked_by": "INTEGER",
                "reason": "TEXT",
                "blocked_at": "TEXT",
                "username": "TEXT",
                "first_name": "TEXT",
                "total_messages": "INTEGER DEFAULT 0",
                "last_seen_at": "TEXT",
            }.items():
                if col not in blocked_cols:
                    try:
                        await db.execute(f"ALTER TABLE blocked_users ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
        except Exception:
            pass

        try:
            cur = await db.execute("PRAGMA table_info(user_stats)")
            stat_cols = {str(row[1]) for row in await cur.fetchall()}
            for col, ddl in {
                "movie_sends": "INTEGER DEFAULT 0",
                "series_sends": "INTEGER DEFAULT 0",
                "ad_views": "INTEGER DEFAULT 0",
                "ad_clicks": "INTEGER DEFAULT 0",
                "created_at": "TEXT",
                "updated_at": "TEXT",
            }.items():
                if col not in stat_cols:
                    try:
                        await db.execute(f"ALTER TABLE user_stats ADD COLUMN {col} {ddl}")
                    except Exception:
                        pass
        except Exception:
            pass

        await db.commit()


def _parse_block_request(raw_text: str) -> Tuple[Optional[int], Optional[str], Optional[str]]:
    text = safe_text(raw_text)
    m = re.fullmatch(r"(\d+)\s+([\w\d]+)(?:\s+(.+))?", text)
    if not m:
        return None, None, None
    uid = _safe_int(m.group(1))
    duration = safe_text(m.group(2))
    reason = normalize_optional_text(m.group(3))
    return uid, duration, reason


async def block_user_db(user_id: int, duration_text: str, blocked_by: int, reason: Optional[str] = None) -> Optional[datetime.datetime]:
    uid = _safe_int(user_id)
    if uid is None:
        return None
    delta = parse_block_duration(duration_text)
    await ensure_user_block_stats_schema()
    until = None if delta is None else now_utc() + delta
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO blocked_users(user_id, blocked_until, blocked_by, reason, blocked_at)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                blocked_until = excluded.blocked_until,
                blocked_by = excluded.blocked_by,
                reason = excluded.reason,
                blocked_at = excluded.blocked_at
            """,
            (uid, until.isoformat() if until else None, int(blocked_by), safe_text(reason) or None, now_utc().isoformat()),
        )
        await db.commit()
    return until


async def unblock_user_db(user_id: int) -> bool:
    uid = _safe_int(user_id)
    if uid is None:
        return False
    await ensure_user_block_stats_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM blocked_users WHERE user_id = ?", (uid,))
        await db.commit()
    return cur.rowcount > 0


async def list_blocked_users_db(limit: int = 200) -> List[Tuple[Any, ...]]:
    await ensure_user_block_stats_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT b.user_id, b.blocked_until, b.blocked_by, b.reason, b.blocked_at,
                   u.username, u.first_name, u.total_messages, u.last_seen_at
            FROM blocked_users b
            LEFT JOIN users u ON u.user_id = b.user_id
            ORDER BY COALESCE(b.blocked_at, '') DESC, b.user_id DESC
            LIMIT ?
            """,
            (int(limit),),
        )
        return await cur.fetchall()


async def get_user_profile_db(user_id: int) -> Optional[Tuple[Any, ...]]:
    uid = _safe_int(user_id)
    if uid is None:
        return None
    await ensure_user_block_stats_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT u.user_id, u.username, u.first_name, u.subscribed, u.last_validated_at, u.total_messages, u.last_seen_at,
                   COALESCE(us.movie_sends, 0), COALESCE(us.series_sends, 0), COALESCE(us.ad_views, 0), COALESCE(us.ad_clicks, 0),
                   b.blocked_until, b.reason
            FROM users u
            LEFT JOIN user_stats us ON us.user_id = u.user_id
            LEFT JOIN blocked_users b ON b.user_id = u.user_id
            WHERE u.user_id = ?
            """,
            (uid,),
        )
        return await cur.fetchone()


async def increment_user_stat(user_id: int, column: str, amount: int = 1) -> None:
    uid = _safe_int(user_id)
    if uid is None or amount == 0:
        return
    await ensure_user_block_stats_schema()
    column = column.strip()
    if column not in {"movie_sends", "series_sends", "ad_views", "ad_clicks"}:
        return
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO user_stats(user_id, movie_sends, series_sends, ad_views, ad_clicks, created_at, updated_at)
            VALUES(?, 0, 0, 0, 0, ?, ?)
            ON CONFLICT(user_id) DO NOTHING
            """,
            (uid, now_utc().isoformat(), now_utc().isoformat()),
        )
        await db.execute(
            f"UPDATE user_stats SET {column} = COALESCE({column}, 0) + ?, updated_at = ? WHERE user_id = ?",
            (amount, now_utc().isoformat(), uid),
        )
        await db.commit()


async def get_top_users_db(limit: int = 50) -> List[Tuple[Any, ...]]:
    await ensure_user_block_stats_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT u.user_id, u.username, u.first_name, COALESCE(us.movie_sends, 0), COALESCE(us.series_sends, 0),
                   COALESCE(us.ad_views, 0), COALESCE(us.ad_clicks, 0), COALESCE(u.total_messages, 0), u.last_seen_at
            FROM users u
            LEFT JOIN user_stats us ON us.user_id = u.user_id
            ORDER BY (COALESCE(us.movie_sends, 0) + COALESCE(us.series_sends, 0) + COALESCE(us.ad_views, 0) + COALESCE(us.ad_clicks, 0)) DESC,
                     COALESCE(u.total_messages, 0) DESC,
                     u.user_id ASC
            LIMIT ?
            """,
            (int(limit),),
        )
        return await cur.fetchall()


async def add_group_db(chat_id: str, username: Optional[str], title: Optional[str], invite: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO groups(chat_id, username, title, invite) VALUES(?, ?, ?, ?)",
            (str(chat_id), username, title, invite),
        )
        await db.commit()


async def remove_group_db(chat_id: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM groups WHERE chat_id = ?", (str(chat_id),))
        await db.commit()


async def list_groups_db() -> List[Tuple[str, Optional[str], Optional[str], Optional[str]]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT chat_id, username, title, invite FROM groups ORDER BY chat_id")
        return await cur.fetchall()


async def add_join_monitored_db(chat_id: str, invite: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO join_monitored(chat_id, invite) VALUES(?, ?)",
            (str(chat_id), invite),
        )
        await db.commit()


async def remove_join_monitored_db(chat_id: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM join_monitored WHERE chat_id = ?", (str(chat_id),))
        await db.commit()


async def list_join_monitored_db() -> List[Tuple[str, Optional[str]]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT chat_id, invite FROM join_monitored ORDER BY chat_id")
        return await cur.fetchall()


async def load_admin_cache() -> None:
    ids = {int(ADMIN_ID)} if ADMIN_ID else set()
    try:
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute("SELECT user_id FROM bot_admins ORDER BY user_id")
            rows = await cur.fetchall()
        for (uid,) in rows:
            try:
                ids.add(int(uid))
            except Exception:
                continue
    except Exception:
        logger.exception("load_admin_cache failed")
    admin_ids_cache.clear()
    admin_ids_cache.update(ids or {int(ADMIN_ID)})


async def is_admin_user(user_id: int) -> bool:
    try:
        return int(user_id) in admin_ids_cache
    except Exception:
        return False


async def add_admin_db(user_id: int, added_by: Optional[int] = None) -> bool:
    uid = int(user_id)
    if uid == int(ADMIN_ID):
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO bot_admins(user_id, added_by, added_at) VALUES(?, ?, ?)",
            (uid, int(added_by or ADMIN_ID), now_utc().isoformat()),
        )
        await db.commit()
    admin_ids_cache.add(uid)
    return True


async def remove_admin_db(user_id: int) -> bool:
    uid = int(user_id)
    if uid == int(ADMIN_ID):
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM bot_admins WHERE user_id = ?", (uid,))
        await db.commit()
    admin_ids_cache.discard(uid)
    return bool(cur.rowcount)


async def list_admins_db() -> List[Tuple[int, Optional[int], Optional[str]]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT user_id, added_by, added_at FROM bot_admins WHERE user_id != ? ORDER BY user_id",
            (int(ADMIN_ID),),
        )
        return await cur.fetchall()


async def notify_admins(text: str, reply_markup=None):
    for admin_id in sorted(admin_ids_cache):
        await safe_send(admin_id, text, reply_markup=reply_markup)


async def notify_admins_media(file_id: str, file_type: str, caption: Optional[str] = None, reply_markup=None):
    for admin_id in sorted(admin_ids_cache):
        await safe_send_media(admin_id, file_id, file_type, caption=caption, reply_markup=reply_markup)


async def add_social_network_db(link: str) -> bool:
    key = normalize_social_link_key(link)
    url = normalize_social_link_url(link)
    if not key or not url:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO social_networks(link_key, link, added_at) VALUES(?, ?, ?)",
            (key, url, now_utc().isoformat()),
        )
        await db.commit()
        return cur.rowcount > 0


async def remove_social_network_db(link: str) -> bool:
    key = normalize_social_link_key(link)
    if not key:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM social_networks WHERE link_key = ?", (key,))
        await db.commit()
        return cur.rowcount > 0


async def list_social_networks_db() -> List[Tuple[str, str]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT link, added_at FROM social_networks ORDER BY added_at DESC")
        rows = await cur.fetchall()
    return [(safe_text(link), safe_text(added_at)) for link, added_at in rows]


async def is_join_monitored_db(chat_id: str) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT 1 FROM join_monitored WHERE chat_id = ?", (str(chat_id),))
        return await cur.fetchone() is not None


async def add_pending_join_request_db(user_id: int, chat_id: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO pending_join_requests(user_id, chat_id, requested_at) VALUES(?, ?, ?)",
            (user_id, str(chat_id), now_utc().isoformat()),
        )
        await db.commit()


async def list_pending_for_user_db(user_id: int) -> List[Tuple[str, str]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT chat_id, requested_at FROM pending_join_requests WHERE user_id = ?",
            (user_id,),
        )
        return await cur.fetchall()


async def add_movie_db(
    code: str,
    title: Optional[str],
    file_id: str,
    file_type: str,
    year: Optional[str],
    genre: Optional[str],
    quality: Optional[str],
    language: Optional[str],
    description: Optional[str],
    country: Optional[str],
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
    archive_chat_id: Optional[str] = None,
    archive_message_id: Optional[int] = None,
    original_title: Optional[str] = None,
):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO movies
            (code, title, file_id, file_type, year, genre, quality, language, description, country, downloads,
             source_chat_id, source_message_id, archive_chat_id, archive_message_id, original_title)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT downloads FROM movies WHERE code = ?), 0), ?, ?, ?, ?, ?)
            """,
            (
                code,
                title,
                file_id,
                file_type,
                year,
                genre,
                quality,
                language,
                description,
                country,
                code,
                source_chat_id,
                source_message_id,
                archive_chat_id,
                archive_message_id,
                original_title,
            ),
        )
        await db.commit()


async def update_movie_meta_db(code: str, title: Optional[str], year: Optional[str], genre: Optional[str],
                               quality: Optional[str], language: Optional[str], description: Optional[str], country: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            UPDATE movies
            SET title = ?, year = ?, genre = ?, quality = ?, language = ?, description = ?, country = ?
            WHERE code = ?
            """,
            (title, year, genre, quality, language, description, country, code),
        )
        await db.commit()


async def remove_movie_db(code: str) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT 1 FROM movies WHERE code = ?", (code,))
        exists = await cur.fetchone()
        if not exists:
            return False
        await db.execute("DELETE FROM movies WHERE code = ?", (code,))
        await db.commit()
    await recycle_movie_code(code)
    return True


async def get_movie_db(code: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT title, file_id, file_type, year, genre, quality, language, description, country, downloads
            FROM movies WHERE code = ?
            """,
            (code,),
        )
        return await cur.fetchone()


async def get_movie_db_full(code: str) -> Optional[Tuple[Any, ...]]:
    """Movie uchun to'liq yozuvni qaytaradi: media + source/archive havolalar."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT
                title,
                file_id,
                file_type,
                year,
                genre,
                quality,
                language,
                description,
                country,
                downloads,
                source_chat_id,
                source_message_id,
                archive_chat_id,
                archive_message_id
            FROM movies
            WHERE code = ?
            ORDER BY rowid DESC
            LIMIT 1
            """,
            (code,),
        )
        return await cur.fetchone()


async def increment_movie_downloads(code: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE movies SET downloads = downloads + 1 WHERE code = ?", (code,))
        await db.commit()


async def increment_episode_downloads(series_code: str, episode_number: int):
    """Serial qismi yuklab olinganini hisoblaydi."""
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE episodes SET downloads = downloads + 1 WHERE series_code = ? AND episode_number = ?",
            (safe_text(series_code), int(episode_number)),
        )
        await db.commit()


async def get_series_downloads_total(series_code: str) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT COALESCE(SUM(downloads), 0) FROM episodes WHERE series_code = ?", (safe_text(series_code),))
        row = await cur.fetchone()
    return int(row[0] or 0) if row else 0


async def add_series_db(series_code: str, title: str, language: Optional[str], description: Optional[str], original_title: Optional[str] = None):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO series(series_code, title, language, description, created_at, original_title)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (series_code, title, language, description, now_utc().isoformat(), original_title),
        )
        await db.commit()


async def set_series_original_title(series_code: str, original_title: str) -> None:
    """Serial uchun original (TMDB) nomni saqlaydi."""
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE series SET original_title = ? WHERE series_code = ?",
            (safe_text(original_title) or None, series_code),
        )
        await db.commit()


async def get_series_original_title(series_code: str) -> Optional[str]:
    """Serial uchun saqlangan original nomni qaytaradi."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT original_title FROM series WHERE series_code = ?",
            (series_code,),
        )
        row = await cur.fetchone()
        return safe_text(row[0]) if row and row[0] else None


async def set_movie_original_title(code: str, original_title: str) -> None:
    """Kino uchun original (TMDB) nomni saqlaydi."""
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE movies SET original_title = ? WHERE code = ?",
            (safe_text(original_title) or None, code),
        )
        await db.commit()


async def get_movie_original_title(code: str) -> Optional[str]:
    """Kino uchun saqlangan original nomni qaytaradi."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT original_title FROM movies WHERE code = ?",
            (code,),
        )
        row = await cur.fetchone()
        return safe_text(row[0]) if row and row[0] else None


async def replace_series_meta_db(series_code: str, title: str, language: Optional[str], description: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE series SET title = ?, language = ?, description = ?, created_at = ? WHERE series_code = ?",
            (title, language, description, now_utc().isoformat(), series_code),
        )
        await db.commit()


async def update_series_meta_db(series_code: str, title: Optional[str], language: Optional[str], description: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE series SET title = ?, language = ?, description = ? WHERE series_code = ?",
            (title, language, description, series_code),
        )
        await db.commit()


async def add_episode_db(
    series_code: str,
    episode_number: int,
    file_id: str,
    file_type: str,
    episode_title: Optional[str] = None,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
    archive_chat_id: Optional[str] = None,
    archive_message_id: Optional[int] = None,
):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO episodes(
                series_code, episode_number, file_id, file_type, episode_title, downloads,
                source_chat_id, source_message_id, archive_chat_id, archive_message_id
            )
            VALUES (
                ?, ?, ?, ?, ?, COALESCE((SELECT downloads FROM episodes WHERE series_code = ? AND episode_number = ?), 0),
                ?, ?, ?, ?
            )
            """,
            (
                series_code,
                episode_number,
                file_id,
                file_type,
                episode_title,
                series_code,
                episode_number,
                source_chat_id,
                source_message_id,
                archive_chat_id,
                archive_message_id,
            ),
        )
        await db.commit()



async def remove_episode_db(series_code: str, episode_number: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT 1 FROM episodes WHERE series_code = ? AND episode_number = ?",
            (series_code, episode_number),
        )
        exists = await cur.fetchone()
        if not exists:
            return False
        await db.execute(
            "DELETE FROM episodes WHERE series_code = ? AND episode_number = ?",
            (series_code, episode_number),
        )
        await db.commit()
    await recycle_episode_number(series_code, episode_number)
    return True


async def get_series_meta(series_code: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT title, language, description, created_at FROM series WHERE series_code = ?",
            (series_code,),
        )
        return await cur.fetchone()


async def get_series_episodes(series_code: str) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT e.episode_number, e.file_id, e.file_type, e.episode_title, e.downloads
            FROM episodes e
            JOIN (
                SELECT episode_number, MAX(id) AS max_id
                FROM episodes
                WHERE series_code = ?
                GROUP BY episode_number
            ) latest
            ON latest.max_id = e.id
            WHERE e.series_code = ?
            ORDER BY e.episode_number
            """,
            (series_code, series_code),
        )
        return await cur.fetchall()


async def get_episode_db(series_code: str, episode_number: int) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT file_id, file_type, episode_title, downloads
            FROM episodes
            WHERE series_code = ? AND episode_number = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (series_code, episode_number),
        )
        return await cur.fetchone()


async def get_episode_record_db(series_code: str, episode_number: int) -> Optional[Tuple[Any, ...]]:
    """Qismni yangilashda kerak bo'ladigan barcha maydonlarni qaytaradi."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT
                file_id,
                file_type,
                episode_title,
                downloads,
                source_chat_id,
                source_message_id,
                archive_chat_id,
                archive_message_id
            FROM episodes
            WHERE series_code = ? AND episode_number = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (series_code, episode_number),
        )
        return await cur.fetchone()


async def get_episode_db_full(series_code: str, episode_number: int) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT file_id, file_type, episode_title, downloads,
                   source_chat_id, source_message_id, archive_chat_id, archive_message_id
            FROM episodes
            WHERE series_code = ? AND episode_number = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (series_code, episode_number),
        )
        return await cur.fetchone()


async def get_series_seasons_db(series_code: str) -> List[Tuple[Any, ...]]:
    """Serial fasllarini tartib bilan qaytaradi: (season_number, start_episode, end_episode)."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT season_number, start_episode, end_episode
            FROM series_seasons
            WHERE series_code = ?
            ORDER BY season_number ASC
            """,
            (series_code,),
        )
        return await cur.fetchall()


async def add_series_season_db(series_code: str, season_number: int, start_episode: int, end_episode: int) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO series_seasons(series_code, season_number, start_episode, end_episode)
            VALUES(?, ?, ?, ?)
            """,
            (series_code, int(season_number), int(start_episode), int(end_episode)),
        )
        await db.commit()


async def delete_series_season_db(series_code: str, season_number: int) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            DELETE FROM series_seasons
            WHERE series_code = ? AND season_number = ?
            """,
            (series_code, int(season_number)),
        )
        await db.commit()


async def get_episode_season(series_code: str, episode_number: int) -> Optional[int]:
    """Berilgan qism qaysi faslga tegishli ekanini topadi."""
    try:
        seasons = await get_series_seasons_db(series_code)
    except Exception:
        seasons = []
    for season_number, start_episode, end_episode in seasons:
        try:
            sn = int(season_number)
            start_ep = int(start_episode)
            end_ep = int(end_episode)
        except Exception:
            continue
        if start_ep <= int(episode_number) <= end_ep:
            return sn
    return None


async def get_max_episode_number(series_code: str) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT COALESCE(MAX(episode_number), 0)
            FROM episodes
            WHERE series_code = ?
            """,
            (series_code,),
        )
        row = await cur.fetchone()
        return int(row[0] or 0) if row else 0


async def count_nameless_movies() -> int:
    """Nameless kodlar uchun ishlatiladigan film sonini qaytaradi."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT COUNT(*)
            FROM movies
            WHERE COALESCE(title, '') = ''
               OR COALESCE(file_id, '') = ''
               OR COALESCE(file_type, '') = ''
            """
        )
        row = await cur.fetchone()
        return int(row[0] or 0) if row else 0


async def count_movie_content_rows() -> int:
    """Film kodlari uchun ishlatiladigan asosiy kino sonini qaytaradi."""
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT COUNT(*)
            FROM movies
            WHERE COALESCE(title, '') <> ''
              AND COALESCE(file_id, '') <> ''
              AND COALESCE(file_type, '') <> ''
            """
        )
        row = await cur.fetchone()
        return int(row[0] or 0) if row else 0


async def record_archive_message(
    kind: str,
    code: str,
    episode_number: Optional[int],
    chat_id: Optional[str],
    message_id: Optional[int],
    file_id: Optional[str],
    file_type: Optional[str],
    caption: Optional[str],
) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO archive_messages(
                kind, code, episode_number, chat_id, message_id, file_id, file_type, caption, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                safe_text(kind),
                safe_text(code),
                int(episode_number) if episode_number is not None else None,
                safe_text(chat_id) or None,
                int(message_id) if message_id is not None else None,
                safe_text(file_id) or None,
                safe_text(file_type) or None,
                safe_text(caption) or None,
                now_utc().isoformat(),
            ),
        )
        await db.commit()


async def update_movie_backup_refs(code: str, archive_chat_id: Optional[str], archive_message_id: Optional[int]) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            UPDATE movies
            SET archive_chat_id = ?, archive_message_id = ?
            WHERE code = ?
            """,
            (safe_text(archive_chat_id) or None, int(archive_message_id) if archive_message_id is not None else None, code),
        )
        await db.commit()


async def update_episode_backup_refs(series_code: str, episode_number: int, archive_chat_id: Optional[str], archive_message_id: Optional[int]) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            UPDATE episodes
            SET archive_chat_id = ?, archive_message_id = ?
            WHERE series_code = ? AND episode_number = ?
            """,
            (safe_text(archive_chat_id) or None, int(archive_message_id) if archive_message_id is not None else None, series_code, int(episode_number)),
        )
        await db.commit()


async def send_media_with_fallback(
    user_id: int,
    file_id: Optional[str],
    file_type: Optional[str],
    caption: Optional[str] = None,
    reply_markup: Optional[Any] = None,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
    archive_chat_id: Optional[str] = None,
    archive_message_id: Optional[int] = None,
    return_message: bool = False,
) -> Any:
    """Media yuborishda avval file_id, keyin source, so'ng archive nusxadan foydalanadi.

    Muhim:
    - file_id noto'g'ri bo'lsa, bot endi xatoni to'kib tashlamaydi va darhol fallbackga o'tadi.
    - archive nusxa source yo'q bo'lganda ham ishlaydi.
    - shu joydagi xatolar nazoratchi repair oqimiga signal bo'lib boradi.
    """
    file_id_text = safe_text(file_id)
    file_type_text = safe_text(file_type).lower()

    async def _send_by_file_id() -> Any:
        if not file_id_text:
            return False

        _pm = _auto_parse_mode_for_text(caption) if caption else None
        try:
            if file_type_text == "video":
                return await bot.send_video(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            elif file_type_text == "document":
                return await bot.send_document(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            elif file_type_text == "animation":
                return await bot.send_animation(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            elif file_type_text == "photo":
                return await bot.send_photo(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            elif file_type_text == "audio":
                return await bot.send_audio(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            elif file_type_text == "voice":
                return await bot.send_voice(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            else:
                return await bot.send_document(user_id, file_id_text, caption=caption, reply_markup=reply_markup, parse_mode=_pm)
            return True
        except Exception as exc:
            msg = str(exc).lower()
            # Bad file_id / URL bo'lsa, bu normal fallback signalidir.
            if "wrong file identifier" in msg or "http url specified" in msg:
                logger.info("send_media_with_fallback: file_id yaroqsiz, fallbackga o'tildi")
                return False
            raise

    async def _copy_from(chat_id: Optional[str], message_id: Optional[int], with_caption: bool = True) -> bool:
        """Xabarni nusxalaydi. Xabar o'chirilgan/topilmagan bo'lsa — False qaytaradi."""
        if not chat_id or not message_id:
            return False
        try:
            kwargs: Dict[str, Any] = {
                "chat_id": user_id,
                "from_chat_id": str(chat_id),
                "message_id": int(message_id),
            }
            if with_caption:
                kwargs["caption"] = caption
                kwargs["parse_mode"] = "HTML"
                kwargs["reply_markup"] = reply_markup
            await bot.copy_message(**kwargs)
            return True
        except Exception as exc:
            msg = str(exc).lower()
            if any(phrase in msg for phrase in (
                "message to copy not found",
                "message not found",
                "chat not found",
                "bot was kicked",
                "bot is not a member",
                "have no rights",
                "forbidden",
                "not enough rights",
            )):
                logger.info(
                    "send_media_with_fallback: copy kutilgan xato (chat=%s msg=%s): %s",
                    chat_id, message_id, exc,
                )
                return False
            raise

    async def _copy_fallback() -> bool:
        failed_ids: set = set()

        # 1) source chat/message
        try:
            msg = await _copy_from(source_chat_id, source_message_id, with_caption=True)
            if msg:
                return msg if return_message else True
            else:
                failed_ids.add((source_chat_id, source_message_id))
        except Exception:
            logger.warning("send_media_with_fallback: source copy xatosi", exc_info=True)

        # 2) archive chat/message
        try:
            msg = await _copy_from(archive_chat_id, archive_message_id, with_caption=True)
            if msg:
                return msg if return_message else True
            else:
                failed_ids.add((archive_chat_id, archive_message_id))
        except Exception:
            logger.warning("send_media_with_fallback: archive copy xatosi", exc_info=True)

        # 3) Faqat caption uzunligi/formati sababli muvaffaqiyatsiz bo'lganlarga captionsiz qayta urinamiz.
        #    "message not found" xatosi bilan failed_ids ga tushganlarni o'tkazib yuboramiz.
        for chat_id, message_id in ((source_chat_id, source_message_id), (archive_chat_id, archive_message_id)):
            if not chat_id or not message_id:
                continue
            if (chat_id, message_id) in failed_ids:
                continue
            try:
                msg = await bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=str(chat_id),
                    message_id=int(message_id),
                )
                return msg if return_message else True
            except Exception:
                continue

        return False

    # Oldindan file_id tekshiruvi: buzilgan bo'lsa, ortiqcha TelegramBadRequest chiqarmaymiz.
    if file_id_text:
        try:
            if not await is_media_file_id_alive(file_id_text):
                file_id_text = ""
        except Exception:
            # Tekshiruvning o'zi muvaffaqiyatsiz bo'lsa ham, fallback zanjirini buzmaymiz.
            pass

    try:
        if await _send_by_file_id():
            return True
    except Exception:
        logger.info("send_media_with_fallback: file_id yaroqsiz yoki ishlamadi, fallbackga o‘tildi")

    # file_id ishlamasa, source/archive nusxani tekshiramiz.
    return await _copy_fallback()




async def is_media_file_id_alive(file_id: Optional[str]) -> bool:
    file_id_text = safe_text(file_id)
    if not file_id_text:
        return False
    try:
        tg_file = await bot.get_file(file_id_text)
        return bool(getattr(tg_file, "file_path", None))
    except Exception:
        return False





def build_backup_caption_for_movie(code: str, title: Optional[str]) -> str:
    title_text = safe_text(title) or f"Kod {code}"
    return html.escape(title_text)


def build_backup_caption_for_series(series_code: str, series_title: Optional[str], episode_number: int, episode_title: Optional[str] = None) -> str:
    title_text = safe_text(series_title) or f"Serial {series_code}"
    ep_text = safe_text(episode_title) or f"{episode_number}-qism"
    return html.escape(f"{title_text} | {ep_text}")


async def build_backup_content_stream() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []

    movie_rows = await list_movies_db(limit=1000000)
    for code, title, year, genre, quality, language, country, downloads in movie_rows:
        full = await get_movie_db_full(code)
        if not full:
            continue
        (
            title2,
            file_id,
            file_type,
            year2,
            genre2,
            quality2,
            language2,
            description2,
            country2,
            downloads2,
            source_chat_id,
            source_message_id,
            archive_chat_id,
            archive_message_id,
        ) = full
        items.append(
            {
                "kind": "movie",
                "code": code,
                "sort_code": int(code) if str(code).isdigit() else 0,
                "file_id": file_id,
                "file_type": file_type,
                "caption": build_backup_caption_for_movie(code, title2),
                "title": title2,
                "source_chat_id": source_chat_id,
                "source_message_id": source_message_id,
                "archive_chat_id": archive_chat_id,
                "archive_message_id": archive_message_id,
            }
        )

    series_rows = await list_series_db(limit=1000000)
    for series_code, series_title, language, description, created_at in series_rows:
        eps = await get_series_episodes(series_code)
        for ep in eps:
            episode_number = int(ep[0])
            full_ep = await get_episode_db_full(series_code, episode_number)
            if not full_ep:
                continue
            file_id, file_type, episode_title, downloads2, source_chat_id, source_message_id, archive_chat_id, archive_message_id = full_ep
            items.append(
                {
                    "kind": "episode",
                    "code": series_code,
                    "sort_code": int(series_code) if str(series_code).isdigit() else 0,
                    "episode_number": episode_number,
                    "file_id": file_id,
                    "file_type": file_type,
                    "caption": build_backup_caption_for_series(series_code, series_title, episode_number, episode_title),
                    "series_title": series_title,
                    "episode_title": episode_title,
                    "source_chat_id": source_chat_id,
                    "source_message_id": source_message_id,
                    "archive_chat_id": archive_chat_id,
                    "archive_message_id": archive_message_id,
                }
            )

    items.sort(key=lambda x: (0 if x["kind"] == "movie" else 1, x["sort_code"], x.get("episode_number") or 0))
    return items




def _backup_item_key(item: Dict[str, Any]) -> str:
    kind = safe_text(item.get("kind"))
    code = safe_text(item.get("code"))
    episode = item.get("episode_number")
    return f"{kind}:{code}:{episode if episode is not None else ''}"


def _build_backup_signature(items: List[Dict[str, Any]], targets: List[str]) -> str:
    raw = "|".join(targets) + "||" + "|".join(_backup_item_key(item) for item in items)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def ensure_account_backup_state_table():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS account_backup_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                phase TEXT DEFAULT 'content',
                status TEXT DEFAULT 'idle',
                signature TEXT,
                snapshot_path TEXT,
                item_index INTEGER DEFAULT 0,
                target_index INTEGER DEFAULT 0,
                total_items INTEGER DEFAULT 0,
                total_targets INTEGER DEFAULT 0,
                last_item_key TEXT,
                updated_at TEXT
            )
            """
        )
        await db.commit()


async def get_account_backup_state() -> Optional[Dict[str, Any]]:
    await ensure_account_backup_state_table()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT phase, status, signature, snapshot_path, item_index, target_index, total_items, total_targets, last_item_key, updated_at
            FROM account_backup_state
            WHERE id = 1
            """
        )
        row = await cur.fetchone()
        if not row:
            return None
        return {
            "phase": row[0],
            "status": row[1],
            "signature": row[2],
            "snapshot_path": row[3],
            "item_index": int(row[4] or 0),
            "target_index": int(row[5] or 0),
            "total_items": int(row[6] or 0),
            "total_targets": int(row[7] or 0),
            "last_item_key": row[8],
            "updated_at": row[9],
        }


async def set_account_backup_state(
    *,
    phase: str,
    status: str,
    signature: str,
    snapshot_path: str,
    item_index: int,
    target_index: int,
    total_items: int,
    total_targets: int,
    last_item_key: Optional[str] = None,
):
    await ensure_account_backup_state_table()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO account_backup_state(
                id, phase, status, signature, snapshot_path,
                item_index, target_index, total_items, total_targets, last_item_key, updated_at
            ) VALUES(1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                phase = excluded.phase,
                status = excluded.status,
                signature = excluded.signature,
                snapshot_path = excluded.snapshot_path,
                item_index = excluded.item_index,
                target_index = excluded.target_index,
                total_items = excluded.total_items,
                total_targets = excluded.total_targets,
                last_item_key = excluded.last_item_key,
                updated_at = excluded.updated_at
            """,
            (
                phase,
                status,
                signature,
                snapshot_path,
                int(item_index),
                int(target_index),
                int(total_items),
                int(total_targets),
                last_item_key,
                now_utc().isoformat(),
            ),
        )
        await db.commit()


async def clear_account_backup_state():
    await ensure_account_backup_state_table()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM account_backup_state WHERE id = 1")
        await db.commit()


async def mark_account_backup_progress(
    *,
    phase: str,
    signature: str,
    snapshot_path: str,
    item_index: int,
    target_index: int,
    total_items: int,
    total_targets: int,
    last_item_key: Optional[str] = None,
    status: str = "running",
):
    await set_account_backup_state(
        phase=phase,
        status=status,
        signature=signature,
        snapshot_path=snapshot_path,
        item_index=item_index,
        target_index=target_index,
        total_items=total_items,
        total_targets=total_targets,
        last_item_key=last_item_key,
    )


async def reset_account_backup_state_for_restart(signature: str, snapshot_path: str, total_items: int, total_targets: int):
    await set_account_backup_state(
        phase="content",
        status="running",
        signature=signature,
        snapshot_path=snapshot_path,
        item_index=0,
        target_index=0,
        total_items=total_items,
        total_targets=total_targets,
        last_item_key=None,
    )

BACKUP_ITEM_DELAY_SECONDS = 1.6
BACKUP_MAX_RETRIES = 5


async def send_backup_item_to_channel(channel_id: str, item: Dict[str, Any]) -> Optional[Any]:
    file_id = safe_text(item.get("file_id"))
    file_type = safe_text(item.get("file_type")).lower()
    caption = item.get("caption") or None
    kind = safe_text(item.get("kind"))
    code = safe_text(item.get("code"))
    episode_number = item.get("episode_number")

    archive_chat_id = item.get("archive_chat_id")
    archive_message_id = item.get("archive_message_id")

    async def _copy_from(chat_id, message_id):
        if not chat_id or not message_id:
            return None
        return await bot.copy_message(
            chat_id=channel_id,
            from_chat_id=str(chat_id),
            message_id=int(message_id),
            caption=caption,
            parse_mode="HTML",
        )

    for attempt in range(1, BACKUP_MAX_RETRIES + 1):
        try:
            await asyncio.sleep(BACKUP_ITEM_DELAY_SECONDS)

            sent = None
            if file_type == "video":
                sent = await bot.send_video(channel_id, file_id, caption=caption, parse_mode="HTML", supports_streaming=True)
            elif file_type == "photo":
                sent = await bot.send_photo(channel_id, file_id, caption=caption, parse_mode="HTML")
            elif file_type == "animation":
                sent = await bot.send_animation(channel_id, file_id, caption=caption, parse_mode="HTML")
            elif file_type == "document":
                sent = await bot.send_document(channel_id, file_id, caption=caption, parse_mode="HTML")
            elif file_type == "audio":
                sent = await bot.send_audio(channel_id, file_id, caption=caption, parse_mode="HTML")
            elif file_type == "voice":
                sent = await bot.send_voice(channel_id, file_id, caption=caption, parse_mode="HTML")
            else:
                sent = await _copy_from(archive_chat_id, archive_message_id)

            if sent:
                if kind == "movie":
                    await update_movie_backup_refs(code, str(channel_id), getattr(sent, "message_id", None))
                elif kind == "episode":
                    await update_episode_backup_refs(code, int(episode_number), str(channel_id), getattr(sent, "message_id", None))
                await record_archive_message(kind, code, episode_number, str(channel_id), getattr(sent, "message_id", 0), file_id, file_type, caption)
                return sent

            if archive_chat_id and archive_message_id:
                sent = await _copy_from(archive_chat_id, archive_message_id)
                if sent:
                    if kind == "movie":
                        await update_movie_backup_refs(code, str(channel_id), getattr(sent, "message_id", None))
                    elif kind == "episode":
                        await update_episode_backup_refs(code, int(episode_number), str(channel_id), getattr(sent, "message_id", None))
                    await record_archive_message(kind, code, episode_number, str(channel_id), getattr(sent, "message_id", 0), file_id, file_type, caption)
                    return sent

            return None
        except Exception as e:
            msg = str(e).lower()
            if "wrong file identifier" in msg or "http url specified" in msg:
                if archive_chat_id and archive_message_id:
                    try:
                        sent = await _copy_from(archive_chat_id, archive_message_id)
                        if sent:
                            if kind == "movie":
                                await update_movie_backup_refs(code, str(channel_id), getattr(sent, "message_id", None))
                            elif kind == "episode":
                                await update_episode_backup_refs(code, int(episode_number), str(channel_id), getattr(sent, "message_id", None))
                            await record_archive_message(kind, code, episode_number, str(channel_id), getattr(sent, "message_id", 0), file_id, file_type, caption)
                            return sent
                    except Exception:
                        pass
                logger.warning("backup bad file_id: channel=%s kind=%s code=%s", channel_id, kind, code)
                return None

            if attempt >= BACKUP_MAX_RETRIES:
                logger.exception("send_backup_item_to_channel failed chat=%s type=%s attempt=%s/%s", channel_id, file_type, attempt, BACKUP_MAX_RETRIES)
                return None
            await asyncio.sleep(2 * attempt)

    return None


async def get_active_backup_channel_ids() -> List[str]:
    rows = await list_managed_channels_db()
    active = []
    for chat_id, title, username, purpose, status, added_at, updated_at in rows:
        if safe_text(purpose) == "storage" and safe_text(status) == "active":
            active.append(str(chat_id))
    return active


async def is_active_backup_storage_chat(chat_id: Any) -> bool:
    """Berilgan chat backup/storage kanali sifatida faol ishlayaptimi."""
    target = str(chat_id)
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT 1
            FROM managed_channels
            WHERE chat_id = ? AND purpose = 'storage' AND status = 'active'
            LIMIT 1
            """,
            (target,),
        )
        return await cur.fetchone() is not None


async def build_movie_backup_item(
    code: str,
    title: Optional[str],
    file_id: str,
    file_type: str,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
) -> Dict[str, Any]:
    return {
        "kind": "movie",
        "code": code,
        "file_id": file_id,
        "file_type": file_type,
        "caption": build_backup_caption_for_movie(code, title),
        "title": title,
        "source_chat_id": source_chat_id,
        "source_message_id": source_message_id,
        "archive_chat_id": None,
        "archive_message_id": None,
    }


async def build_episode_backup_item(
    series_code: str,
    series_title: Optional[str],
    episode_number: int,
    file_id: str,
    file_type: str,
    episode_title: Optional[str] = None,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
) -> Dict[str, Any]:
    return {
        "kind": "episode",
        "code": series_code,
        "episode_number": episode_number,
        "file_id": file_id,
        "file_type": file_type,
        "caption": build_backup_caption_for_series(series_code, series_title, episode_number, episode_title),
        "title": series_title,
        "episode_title": episode_title,
        "source_chat_id": source_chat_id,
        "source_message_id": source_message_id,
        "archive_chat_id": None,
        "archive_message_id": None,
    }


async def backup_item_to_active_storage_channels(item: Dict[str, Any]) -> bool:
    targets = await get_active_backup_channel_ids()
    if not targets:
        return False
    sent_any = False
    for chat_id in targets:
        sent = await send_backup_item_to_channel(chat_id, item)
        sent_any = sent_any or bool(sent)
        await asyncio.sleep(0.2)
    return sent_any


async def backup_movie_to_active_storage_channels(
    code: str,
    title: Optional[str],
    file_id: str,
    file_type: str,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
) -> bool:
    item = await build_movie_backup_item(code, title, file_id, file_type, source_chat_id, source_message_id)
    return await backup_item_to_active_storage_channels(item)


async def backup_nameless_to_active_storage_channels(
    code: str,
    file_id: str,
    file_type: str,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
) -> bool:
    item = await build_movie_backup_item(code, None, file_id, file_type, source_chat_id, source_message_id)
    return await backup_item_to_active_storage_channels(item)


async def backup_episode_to_active_storage_channels(
    series_code: str,
    series_title: Optional[str],
    episode_number: int,
    file_id: str,
    file_type: str,
    episode_title: Optional[str] = None,
    source_chat_id: Optional[str] = None,
    source_message_id: Optional[int] = None,
) -> bool:
    item = await build_episode_backup_item(
        series_code,
        series_title,
        episode_number,
        file_id,
        file_type,
        episode_title=episode_title,
        source_chat_id=source_chat_id,
        source_message_id=source_message_id,
    )
    return await backup_item_to_active_storage_channels(item)


async def _export_account_snapshot_to_channels_impl():

    snapshot_dir = Path(DB_FILE).with_name("account_snapshots")
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = snapshot_dir / f"snapshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    shutil.copy2(DB_FILE, snapshot_path)
    await settings_set("last_account_snapshot_path", str(snapshot_path))

    rows = await list_managed_channels_db()
    active_targets = [r[0] for r in rows if safe_text(r[3]) == "storage" and safe_text(r[4]) == "active"]
    if not active_targets:
        await safe_send(ADMIN_ID, "⚠️ Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish -> 💾 Akkountga saqlash")
        return False

    items = await build_backup_content_stream()
    if not items:
        await safe_send(ADMIN_ID, "⚠️ Saqlash uchun kontent topilmadi.")
        return False

    signature = _build_backup_signature(items, active_targets)
    existing = await get_account_backup_state()

    start_item_index = 0
    start_target_index = 0
    start_snapshot_target_index = 0
    phase = "content"
    if existing and existing.get("signature") == signature and existing.get("status") in {"running", "paused"}:
        phase = existing.get("phase") or "content"
        start_item_index = min(max(int(existing.get("item_index") or 0), 0), len(items))
        start_target_index = min(max(int(existing.get("target_index") or 0), 0), len(active_targets))
        start_snapshot_target_index = start_target_index if phase == "snapshot" else 0
    else:
        await reset_account_backup_state_for_restart(signature, str(snapshot_path), len(items), len(active_targets))

    progress_msg = await safe_send(
        ADMIN_ID,
        f"⏳ Akkount saqlanmoqda...\nKontentlar: {len(items)}\nChannellar: {len(active_targets)}\nBoshlanish: {start_item_index + 1 if start_item_index < len(items) else len(items)}",
    )

    sent_count = 0
    fail_count = 0

    try:
        for idx in range(start_item_index, len(items)):
            item = items[idx]
            item_key = _backup_item_key(item)
            target_begin = start_target_index if idx == start_item_index and phase == "content" else 0
            for t_idx in range(target_begin, len(active_targets)):
                chat_id = active_targets[t_idx]
                try:
                    sent = await send_backup_item_to_channel(chat_id, item)
                    if sent:
                        sent_count += 1
                    else:
                        fail_count += 1
                except Exception:
                    fail_count += 1
                    logger.exception("backup send failed for channel=%s item=%s", chat_id, item.get("code"))
                    await safe_send(ADMIN_ID, f"⚠️ Yuborishda xatolik: {chat_id} | {item.get('code')}")
                    await mark_account_backup_progress(
                        phase="content",
                        signature=signature,
                        snapshot_path=str(snapshot_path),
                        item_index=idx,
                        target_index=t_idx,
                        total_items=len(items),
                        total_targets=len(active_targets),
                        last_item_key=item_key,
                        status="paused",
                    )
                    continue

                await mark_account_backup_progress(
                    phase="content",
                    signature=signature,
                    snapshot_path=str(snapshot_path),
                    item_index=idx,
                    target_index=t_idx + 1,
                    total_items=len(items),
                    total_targets=len(active_targets),
                    last_item_key=item_key,
                    status="running",
                )

            await mark_account_backup_progress(
                phase="content",
                signature=signature,
                snapshot_path=str(snapshot_path),
                item_index=idx + 1,
                target_index=0,
                total_items=len(items),
                total_targets=len(active_targets),
                last_item_key=item_key,
                status="running",
            )
            if progress_msg:
                try:
                    await progress_msg.edit_text(
                        f"⏳ Akkount saqlanmoqda...\nKontentlar: {len(items)}\nYuborilgan elementlar: {idx + 1}\nChannellar: {len(active_targets)}\nMuvaffaqiyat: {sent_count}\nXatolik: {fail_count}",
                    )
                except Exception:
                    pass

        await mark_account_backup_progress(
            phase="snapshot",
            signature=signature,
            snapshot_path=str(snapshot_path),
            item_index=len(items),
            target_index=0,
            total_items=len(items),
            total_targets=len(active_targets),
            last_item_key=None,
            status="running",
        )

        await safe_send(ADMIN_ID, f"📦 DB snapshot tayyorlandi: {snapshot_path.name}")
        for t_idx, chat_id in enumerate(active_targets[start_snapshot_target_index:], start=start_snapshot_target_index):
            try:
                sent = await bot.send_document(chat_id, FSInputFile(str(snapshot_path)), caption="DB snapshot")
                await set_managed_channel_snapshot(chat_id, str(sent.document.file_id), str(snapshot_path))
                await mark_account_backup_progress(
                    phase="snapshot",
                    signature=signature,
                    snapshot_path=str(snapshot_path),
                    item_index=len(items),
                    target_index=t_idx + 1,
                    total_items=len(items),
                    total_targets=len(active_targets),
                    last_item_key=None,
                    status="running",
                )
                await asyncio.sleep(1.0)
            except Exception:
                logger.exception("snapshot send failed to %s", chat_id)
                await safe_send(ADMIN_ID, f"⚠️ Snapshot yuborishda xatolik: {chat_id}")
                await mark_account_backup_progress(
                    phase="snapshot",
                    signature=signature,
                    snapshot_path=str(snapshot_path),
                    item_index=len(items),
                    target_index=t_idx,
                    total_items=len(items),
                    total_targets=len(active_targets),
                    last_item_key=None,
                    status="paused",
                )
                continue

        try:
            admin_doc = await bot.send_document(ADMIN_ID, FSInputFile(str(snapshot_path)), caption="DB snapshot")
            await store_account_snapshot_message_id(admin_doc.message_id if admin_doc else None)
        except Exception:
            logger.exception("admin snapshot send failed")

        await clear_account_backup_state()
        await safe_send(
            ADMIN_ID,
            f"✅ Akkount saqlandi.\nKontentlar yuborildi: {len(items)}\nChannellar: {len(active_targets)}\nSnapshot: {snapshot_path.name}",
            reply_markup=admin_channels_kb(),
        )
        return True
    except Exception:
        logger.exception("export_account_snapshot_to_channels interrupted")
        await mark_account_backup_progress(
            phase="content" if phase == "content" else phase,
            signature=signature,
            snapshot_path=str(snapshot_path),
            item_index=min(len(items), start_item_index),
            target_index=min(len(active_targets), start_target_index),
            total_items=len(items),
            total_targets=len(active_targets),
            last_item_key=None,
            status="paused",
        )
        await safe_send(ADMIN_ID, "⚠️ Akkount saqlash to'xtab qoldi. Keyingi urinishda shu joyidan davom etadi.")
        return False


async def list_movies_db(limit: int = 500) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT code, title, year, genre, quality, language, country, downloads
            FROM movies
            ORDER BY CAST(code AS INTEGER) ASC
            LIMIT ?
            """,
            (limit,),
        )
        return await cur.fetchall()


async def list_series_db(limit: int = 500) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT series_code, title, language, description, created_at
            FROM series
            ORDER BY CAST(series_code AS INTEGER) ASC
            LIMIT ?
            """,
            (limit,),
        )
        return await cur.fetchall()


async def export_db_copy() -> str:
    src = Path(DB_FILE)
    dst = Path(f"{src.stem}_backup_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}{src.suffix}")
    shutil.copyfile(src, dst)
    return str(dst)


async def make_movies_report_file() -> str:
    rows = await list_movies_db()
    path = Path(f"movies_report_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
    lines = ["KINO RO'YXATI", "====================", ""]
    for code, title, year, genre, quality, language, country, downloads in rows:
        lines.append(f"Kod: {code}")
        lines.append(f"Nomi: {title or '-'}")
        lines.append(f"Yil: {year or '-'} | Janr: {genre or '-'} | Sifat: {display_quality(quality)} | Til: {display_language(language)} | Davlat: {country or '-'} | Yuklab olingan: {downloads or 0}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


async def make_series_report_file() -> str:
    rows = await list_series_db()
    path = Path(f"series_report_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt")
    lines = ["SERIAL RO'YXATI", "====================", ""]
    for code, title, language, description, created_at in rows:
        lines.append(f"Kod: {code}")
        lines.append(f"Nomi: {title or '-'}")
        lines.append(f"Til: {display_language(language)}")
        lines.append(f"Yaratilgan: {created_at or '-'}")
        if description:
            lines.append(f"Izoh: {description}")
        seasons = await get_series_seasons_db(code)
        if seasons:
            season_line = ", ".join([f"{sn}-fasl:{a}-{b}" for sn, a, b in seasons])
            lines.append(f"Fasllar: {season_line}")
        eps = await get_series_episodes(code)
        lines.append(f"Qismlar: {len(eps)}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)



# ===================== PUBLISH QUEUE =====================
async def upsert_publish_post(kind: str, code: str, status: str, title: Optional[str] = None,
                             source_title: Optional[str] = None, search_title: Optional[str] = None,
                             reason: Optional[str] = None, channel_id: Optional[str] = None,
                             message_id: Optional[int] = None, poster_url: Optional[str] = None,
                             caption: Optional[str] = None, tmdb_id: Optional[str] = None,
                             tmdb_type: Optional[str] = None):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO publish_posts(
                kind, code, status, title, source_title, search_title, reason, channel_id,
                message_id, poster_url, caption, tmdb_id, tmdb_type, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                kind=excluded.kind,
                status=excluded.status,
                title=excluded.title,
                source_title=excluded.source_title,
                search_title=excluded.search_title,
                reason=excluded.reason,
                channel_id=excluded.channel_id,
                message_id=excluded.message_id,
                poster_url=excluded.poster_url,
                caption=excluded.caption,
                tmdb_id=excluded.tmdb_id,
                tmdb_type=excluded.tmdb_type,
                updated_at=excluded.updated_at
            """,
            (
                kind, code, status, title, source_title, search_title, reason, channel_id,
                message_id, poster_url, caption, tmdb_id, tmdb_type, now_utc().isoformat(), now_utc().isoformat()
            ),
        )
        await db.commit()


async def update_publish_post_status(code: str, **fields):
    if not fields:
        return
    keys = list(fields.keys())
    values = list(fields.values())
    set_sql = ", ".join([f"{k}=?" for k in keys] + ["updated_at=?"])
    values.append(now_utc().isoformat())
    values.append(code)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(f"UPDATE publish_posts SET {set_sql} WHERE code = ?", values)
        await db.commit()


async def get_publish_post(code: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT kind, code, status, title, source_title, search_title, reason, channel_id, message_id, poster_url, caption, tmdb_id, tmdb_type, created_at, updated_at FROM publish_posts WHERE code = ?",
            (code,),
        )
        return await cur.fetchone()


async def list_queued_publish_posts() -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT kind, code FROM publish_posts WHERE status = 'queued' ORDER BY created_at ASC"
        )
        return await cur.fetchall()


async def is_bot_admin_in_channel(channel: str) -> bool:
    bot_id = bot_identity.get("id")
    if not bot_id:
        return False
    try:
        res = await tg_api_json("getChatMember", {"chat_id": channel, "user_id": bot_id})
        if not res.get("ok"):
            return False
        return res.get("result", {}).get("status") in {"administrator", "creator"}
    except Exception:
        return False


async def queue_publish(kind: str, code: str, source_title: Optional[str] = None, tmdb_id: Optional[str] = None, tmdb_type: Optional[str] = None):
    await upsert_publish_post(kind=kind, code=code, status="queued", source_title=source_title, search_title=source_title, tmdb_id=tmdb_id, tmdb_type=tmdb_type)
    await publish_queue.put({"kind": kind, "code": code, "source_title": source_title})


async def load_pending_publish_jobs():
    rows = await list_queued_publish_posts()
    for kind, code in rows:
        await publish_queue.put({"kind": kind, "code": code})


async def publish_movie_or_series(kind: str, code: str, source_title: Optional[str] = None, force_details: Optional[Dict[str, Any]] = None):
    publish_channel = safe_text(await settings_get("publish_channel"))
    if not publish_channel:
        await upsert_publish_post(kind=kind, code=code, status="queued", reason="publish_channel_not_set", source_title=source_title)
        return False

    if not await is_bot_admin_in_channel(publish_channel):
        await safe_send(ADMIN_ID, f"⚠️ Bot {publish_channel} kanalida admin emas yoki kanal topilmadi. Publish to'xtadi.")
        await upsert_publish_post(kind=kind, code=code, status="queued", reason="bot_not_admin", channel_id=publish_channel, source_title=source_title)
        return False

    post = await get_publish_post(code)
    manual_title_override = safe_text(post[3]) if post and post[3] else None

    details = force_details
    if not details and post and safe_text(post[11]):
        try:
            details = await tmdb_details(kind, int(post[11]))
        except Exception:
            details = None
    if not details:
        details = await resolve_tmdb(kind, source_title or "")
    if not details:
        reason = "Film nomi noaniq yoki noto'g'ri tarjima" if kind == "movie" else "Serial nomi noaniq yoki noto'g'ri tarjima"
        await upsert_publish_post(kind=kind, code=code, status="pending_review", reason=reason, channel_id=publish_channel, source_title=source_title)
        sent = await bot.send_message(
            publish_channel,
            f"⚠️ {reason}\n\n🔖 Kod: {code}\n🛠 Sozlash -> Postni sozlash",
        )
        await update_publish_post_status(code, status="pending_review", channel_id=publish_channel, message_id=sent.message_id, reason=reason)
        await asyncio.sleep(PUBLISH_DELAY_SECONDS)
        return False

    if kind == "movie":
        caption, poster_url, title_uz = await build_channel_movie_caption(code, details, source_title)
        if manual_title_override:
            title_uz = manual_title_override
            caption = replace_caption_title(caption, "movie", title_uz) or caption
        genres = normalize_tmdb_name_list(details.get("genres"))
        countries = normalize_tmdb_name_list(details.get("production_countries"))
        year = (details.get("release_date") or "")[:4] or None
        overview = details.get("overview") or None
        genre_uz = await translate_genres_to_uz(genres) if genres else None
        country_uz = await translate_countries_to_uz(countries) if countries else None
        overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
        mv = await get_movie_db(code)
        if mv:
            _, file_id, file_type, _, _, quality, _, _, _, _ = mv
            await update_movie_meta_db(code, title_uz or source_title, year, genre_uz, quality, "uzbek", overview_uz, country_uz)
        sent = None
        if poster_url:
            sent = await bot.send_photo(
                publish_channel,
                poster_url,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("movie", code),
            )
        else:
            sent = await bot.send_message(
                publish_channel,
                caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("movie", code),
                disable_web_page_preview=True,
            )
        await update_publish_post_status(code, status="published", channel_id=publish_channel, message_id=sent.message_id, poster_url=poster_url, caption=caption, title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="movie", reason=None)
        await asyncio.sleep(PUBLISH_DELAY_SECONDS)
        return True

    if kind == "series":
        caption, poster_url, title_uz = await build_channel_series_caption(code, details, source_title)
        if manual_title_override:
            title_uz = manual_title_override
            caption = replace_caption_title(caption, "series", title_uz) or caption
        genres = normalize_tmdb_name_list(details.get("genres"))
        countries = normalize_tmdb_name_list(details.get("origin_country"))
        if not countries:
            countries = normalize_tmdb_name_list(details.get("production_countries"))
        overview = details.get("overview") or None
        genre_uz = await translate_genres_to_uz(genres) if genres else None
        country_uz = await translate_countries_to_uz(countries) if countries else None
        overview_uz = truncate_text(await translate_text(overview, "uz") if overview else overview, 800)
        await update_series_meta_db(code, title_uz or source_title, "uzbek", overview_uz)

        # TMDb'dagi season_count / episode_count asosida fasllarni avtomatik yozamiz.
        await auto_assign_series_seasons_from_tmdb(code, title_uz or source_title)

        sent = None
        if poster_url:
            sent = await bot.send_photo(
                publish_channel,
                poster_url,
                caption=caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("series", code),
            )
        else:
            sent = await bot.send_message(
                publish_channel,
                caption,
                parse_mode="HTML",
                reply_markup=build_public_inline_kb("series", code),
                disable_web_page_preview=True,
            )
        await update_publish_post_status(code, status="published", channel_id=publish_channel, message_id=sent.message_id, poster_url=poster_url, caption=caption, title=title_uz, tmdb_id=str(details.get("id")), tmdb_type="tv", reason=None)
        await asyncio.sleep(PUBLISH_DELAY_SECONDS)
        return True

    return False



# ===================== AUTO SEASON CONTROL =====================
AUTO_SERIES_SEASONS_ENABLED = False

async def auto_assign_series_seasons_from_tmdb(series_code: str, series_title: Optional[str] = None) -> bool:
    """
    Auto fasllarga bo'lish hozir o'chirilgan.
    """
    return False


async def publish_nameless_movie(code: str, file_id: str, file_type: str):
    publish_channel = safe_text(await settings_get("publish_channel"))
    if not publish_channel:
        await upsert_publish_post(kind="nameless", code=code, status="queued", reason="publish_channel_not_set")
        return False

    if not await is_bot_admin_in_channel(publish_channel):
        await safe_send(ADMIN_ID, f"⚠️ Bot {publish_channel} kanalida admin emas yoki kanal topilmadi. Publish to'xtadi.")
        await upsert_publish_post(kind="nameless", code=code, status="queued", reason="bot_not_admin", channel_id=publish_channel)
        return False

    file_id = safe_text(file_id)
    file_type = safe_text(file_type)
    caption = build_channel_nameless_caption(code)
    temp_dir: Optional[tempfile.TemporaryDirectory] = None
    preview_path: Optional[Path] = None
    source_path = get_nameless_source_path(code, file_type)

    try:
        if not source_path.exists():
            cache_ok, cache_error, cached_path = await cache_nameless_source(code, file_id, file_type)
            if not cache_ok or cached_path is None:
                missing_reason = cache_error or "nameless source cache qilinmadi"
                err = f"Nameless preview yaratilmadi. code={code}. Sabab: {missing_reason}"
                logger.error(err)
                await safe_send(
                    ADMIN_ID,
                    f"⚠️ Nameless preview yaratilmadi.\nKod: {code}\nSabab: {missing_reason}\n\nOriginal media yuborilmadi.",
                    reply_markup=admin_settings_kb(),
                )
                await upsert_publish_post(kind="nameless", code=code, status="failed_preview", reason=missing_reason, channel_id=publish_channel)
                return False
            source_path = cached_path

        temp_dir, preview_path, preview_error = await trim_telegram_video_preview(
            file_id,
            NAMLESS_PREVIEW_SECONDS,
            source_path=source_path,
        )
        if not preview_path:
            missing_reason = preview_error or "noma'lum"
            err = f"Nameless preview yaratilmadi. code={code}. Sabab: {missing_reason}"
            logger.error(err)
            await safe_send(
                ADMIN_ID,
                f"⚠️ Nameless preview yaratilmadi.\nKod: {code}\nSabab: {missing_reason}\n\nOriginal media yuborilmadi.",
                reply_markup=admin_settings_kb(),
            )
            await upsert_publish_post(kind="nameless", code=code, status="failed_preview", reason=missing_reason, channel_id=publish_channel)
            return False

        sent = await bot.send_video(
            publish_channel,
            FSInputFile(preview_path),
            caption=caption,
            parse_mode="HTML",
            reply_markup=build_public_inline_kb("nameless", code),
            supports_streaming=True,
        )

        await upsert_publish_post(kind="nameless", code=code, status="published", channel_id=publish_channel, message_id=sent.message_id, caption=caption)
        await asyncio.sleep(PUBLISH_DELAY_SECONDS)
        return True
    except Exception as exc:
        logger.exception("nameless publish failed")
        await safe_send(
            ADMIN_ID,
            f"⚠️ Nameless publish xatosi.\nKod: {code}\nSabab: {exc}",
            reply_markup=admin_settings_kb(),
        )
        await upsert_publish_post(kind="nameless", code=code, status="failed", reason="publish_failed", channel_id=publish_channel)
        return False
    finally:
        try:
            if temp_dir is not None:
                temp_dir.cleanup()
        except Exception:
            pass
        try:
            cleanup_nameless_cache(code)
        except Exception:
            pass


async def process_publish_job(job: Dict[str, Any]):
    log_handler("process_publish_job", data=safe_text(job.get("kind")) + ":" + safe_text(job.get("code")))
    kind = job.get("kind")
    code = job.get("code")
    if not kind or not code:
        return
    publish_channel = safe_text(await settings_get("publish_channel"))
    if not publish_channel:
        await asyncio.sleep(5)
        await publish_queue.put(job)
        return
    if kind == "nameless":
        mv = await get_movie_db(code)
        if not mv:
            return
        _, file_id, file_type, *_ = mv
        await publish_nameless_movie(code, file_id, file_type)
        return
    if kind == "movie":
        mv = await get_movie_db(code)
        if not mv:
            return
        source_title = mv[0]
        await publish_movie_or_series("movie", code, source_title=source_title)
        return
    if kind == "series":
        meta = await get_series_meta(code)
        if not meta:
            return
        source_title = meta[0]
        await publish_movie_or_series("series", code, source_title=source_title)
        return


async def publish_worker():
    log_handler("publish_worker")
    while True:
        job = await publish_queue.get()
        try:
            await process_publish_job(job)
        except Exception:
            logger.exception("publish_worker error")
        finally:
            publish_queue.task_done()


# ===================== CHANNEL / ACCOUNT HELPERLAR =====================
async def get_chat_info(chat_id: str) -> Dict[str, Any]:
    return await tg_api_json("getChat", {"chat_id": chat_id})


async def transfer_publish_posts(old_channel: str, new_channel: str):
    log_handler("transfer_publish_posts", data=f"{safe_text(old_channel)}->{safe_text(new_channel)}")
    rows = await list_published_posts_for_channel(old_channel)
    if not rows:
        return
    for kind, code, message_id in rows:
        try:
            await bot.copy_message(
                chat_id=new_channel,
                from_chat_id=old_channel,
                message_id=int(message_id),
                caption=None,
            )
            await update_publish_post_channel(code, new_channel)
            await asyncio.sleep(0.6)
        except Exception:
            logger.exception("transfer_publish_posts failed for %s", code)


async def add_managed_channel_db(
    chat_id: str,
    title: Optional[str],
    username: Optional[str],
    purpose: str = "storage",
    status: str = "active",
):
    """Insert or update a managed channel without ever breaking existing snapshot data.

    This version is intentionally split into two safe steps:
    1) INSERT OR IGNORE the row if it does not exist yet.
    2) UPDATE the mutable fields.

    That avoids placeholder-count mistakes and keeps:
    - added_at
    - last_snapshot_file_id
    - last_snapshot_path
    intact for existing rows.
    """
    chat_id = str(chat_id)
    now = now_utc().isoformat()

    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO managed_channels(
                chat_id,
                added_at,
                updated_at,
                last_snapshot_file_id,
                last_snapshot_path
            )
            VALUES(?, ?, ?, NULL, NULL)
            """,
            (chat_id, now, now),
        )

        await db.execute(
            """
            UPDATE managed_channels
            SET
                title = ?,
                username = ?,
                purpose = ?,
                status = ?,
                updated_at = ?
            WHERE chat_id = ?
            """,
            (
                title,
                username,
                purpose,
                status,
                now,
                chat_id,
            ),
        )
        await db.commit()


async def remove_managed_channel_db(chat_id: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM managed_channels WHERE chat_id = ?", (str(chat_id),))
        await db.commit()


async def list_managed_channels_db() -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT chat_id, title, username, purpose, status, added_at, updated_at FROM managed_channels ORDER BY added_at DESC"
        )
        return await cur.fetchall()


async def get_managed_channel_db(chat_id: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT chat_id, title, username, purpose, status, added_at, updated_at, last_snapshot_file_id, last_snapshot_path FROM managed_channels WHERE chat_id = ?",
            (str(chat_id),),
        )
        return await cur.fetchone()


async def add_payment_group_db(chat_id: str, title: Optional[str], username: Optional[str], status: str = "active"):
    await add_managed_channel_db(chat_id, title, username, purpose="payment", status=status)


async def remove_payment_group_db(chat_id: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM managed_channels WHERE chat_id = ? AND purpose = 'payment'", (str(chat_id),))
        await db.commit()


async def list_payment_groups_db() -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT chat_id, title, username, purpose, status, added_at, updated_at FROM managed_channels WHERE purpose = 'payment' ORDER BY added_at DESC"
        )
        return await cur.fetchall()


async def get_active_payment_group_ids() -> List[str]:
    rows = await list_payment_groups_db()
    out = []
    for chat_id, title, username, purpose, status, added_at, updated_at in rows:
        if safe_text(status) == "active":
            out.append(str(chat_id))
    return out


async def notify_payment_groups_text(text: str):
    for chat_id in await get_active_payment_group_ids():
        try:
            await safe_send(chat_id, text)
        except Exception:
            logger.exception("notify_payment_groups_text failed")


async def notify_payment_groups_media(file_id: str, file_type: str, caption: Optional[str] = None):
    for chat_id in await get_active_payment_group_ids():
        try:
            await safe_send_media(chat_id, file_id, file_type, caption=caption)
        except Exception:
            logger.exception("notify_payment_groups_media failed")


async def update_managed_channel_status(chat_id: str, status: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE managed_channels SET status = ?, updated_at = ? WHERE chat_id = ?",
            (status, now_utc().isoformat(), str(chat_id)),
        )
        await db.commit()


async def set_managed_channel_snapshot(chat_id: str, file_id: str, file_path: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE managed_channels SET last_snapshot_file_id = ?, last_snapshot_path = ?, updated_at = ? WHERE chat_id = ?",
            (file_id, file_path, now_utc().isoformat(), str(chat_id)),
        )
        await db.execute(
            "INSERT INTO account_snapshots(chat_id, file_id, file_name, created_at) VALUES(?, ?, ?, ?)",
            (str(chat_id), file_id, Path(file_path).name, now_utc().isoformat()),
        )
        await db.commit()


async def get_latest_snapshot_for_channel(chat_id: str) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT file_id, file_name FROM account_snapshots WHERE chat_id = ? ORDER BY id DESC LIMIT 1",
            (str(chat_id),),
        )
        return await cur.fetchone()


async def account_channel_watcher():
    await asyncio.sleep(10)
    while True:
        try:
            rows = await list_managed_channels_db()
            for chat_id, title, username, purpose, status, added_at, updated_at in rows:
                if safe_text(status) != "pending":
                    continue
                if await is_bot_admin_in_channel(chat_id):
                    await update_managed_channel_status(chat_id, "active")
                    await safe_send(ADMIN_ID, f"✅ Channel admin tasdiqlandi: {chat_id}")
        except Exception:
            logger.exception("account_channel_watcher error")
        await asyncio.sleep(60)


async def export_account_snapshot_to_channels():
    return await _export_account_snapshot_to_channels_impl()


async def import_account_snapshot_from_channel(chat_id: str):
    row = await get_managed_channel_db(chat_id)
    if not row:
        return False
    file_id = row[7]
    file_path = row[8]
    if not file_id and not file_path:
        return False
    target_path = Path(DB_FILE).with_suffix(".imported.db")
    try:
        if file_id:
            await bot.download(file_id, destination=str(target_path))
        elif file_path and Path(file_path).exists():
            shutil.copy2(file_path, target_path)
        else:
            return False
        shutil.copy2(target_path, DB_FILE)
        await reload_settings_cache_from_db()
        return True
    except Exception:
        logger.exception("import_account_snapshot_from_channel failed")
        return False


async def reload_settings_cache_from_db():
    settings_cache.clear()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT key, value FROM settings")
        rows = await cur.fetchall()
    for k, v in rows:
        settings_cache[k] = v


# ===================== KEYBOARDLAR =====================
def admin_main_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📺 Media"), KeyboardButton(text="📝 Post menyusi")],
        [KeyboardButton(text="🎬 Kino va Serial"), KeyboardButton(text="🔗 Ssilkalar")],
        [KeyboardButton(text="📣 E'lon boshqaruvi"), KeyboardButton(text="📊 Ma'lumotlar")],
        [KeyboardButton(text="👤 Odamlar va Huquq"), KeyboardButton(text="⚙️ Sozlash")],
        [KeyboardButton(text="📡 Kanallar")],
        [KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_media_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎬 Oddiy kino qo'shish"), KeyboardButton(text="🎬 Kino qo'shish")],
        [KeyboardButton(text="📺 Serial qo'shish"), KeyboardButton(text="🎫 Nomsiz kino")],
        [KeyboardButton(text="🗑 Remove Movie")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_elon_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📢 Reklama"), KeyboardButton(text="⭐ Premium")],
        [KeyboardButton(text="📣 Broadcast")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_malumotlar_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📚 Ro'yxatlar"), KeyboardButton(text="🗂 DB eksport")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_odamlar_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="👥 Foydalanuvchilar"), KeyboardButton(text="👮 Admin")],
        [KeyboardButton(text="🔒 Copyright boshqaruvi")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_post_menu_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🛠 Postni tuzatish"), KeyboardButton(text="🚀 Eskilarni post qilish")],
        [KeyboardButton(text="🖼 Preview sozlash"), KeyboardButton(text="🎞 Nomsizni post qilish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_ssilkalar_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🔗 Set ssilka"), KeyboardButton(text="🧹 Reset ssilka")],
        [KeyboardButton(text="📣 Ijtimoiy tarmoq"), KeyboardButton(text="🔍 Kinolarni qidirish")],
        [KeyboardButton(text="🤖 Ko'rish havolasi"), KeyboardButton(text="❌ Ko'rish havolasini o'chirish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_kino_serial_sozlash_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎬 Kinoni sozlash"), KeyboardButton(text="📺 Serialni sozlash")],
        [KeyboardButton(text="📝 Nomni tuzatish"), KeyboardButton(text="📝 Captionlarni tuzatish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_copyright_full_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Ruxsat berish"), KeyboardButton(text="➖ Ruxsatni olish")],
        [KeyboardButton(text="📄 Ro'yxat")],
        [KeyboardButton(text="🔓 Istisno qo'shish"), KeyboardButton(text="🔒 Istisno o'chirish")],
        [KeyboardButton(text="📋 Istisnolar ro'yxati"), KeyboardButton(text="🔍 Kontent holati")],
        [KeyboardButton(text="🛡 Copyright yoqish/o'chirish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_users_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="Foydalanuvchilar royxati"), KeyboardButton(text="foydalanuvchini Bloklash")],
        [KeyboardButton(text="foydalanuvchini blokdan chiqarish"), KeyboardButton(text="bloklanganlar royxati")],
        [KeyboardButton(text="foydalanuvchini topish"), KeyboardButton(text="Foydalanuvchilar statikasi")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_settings_kb() -> ReplyKeyboardMarkup:
    copyright_button = "🛡 Copyright o'chirish" if copyright_is_enabled_cached() else "🛡 Copyright yoqish"
    rows = [
        [KeyboardButton(text="🚀 Eskilarni post qilish"), KeyboardButton(text="📝 Captionlarni tuzatish")],
        [KeyboardButton(text="🛠 Postni tuzatish"), KeyboardButton(text="📝 Nomni tuzatish")],
        [KeyboardButton(text="🖼 Preview sozlash"), KeyboardButton(text="🎞 Nomsizni post qilish")],
        [KeyboardButton(text="🎬 Kinoni sozlash"), KeyboardButton(text="📺 Serialni sozlash")],
        [KeyboardButton(text="📣 Ijtimoiy tarmoq"), KeyboardButton(text="🛡 Havfsizlik")],
        [KeyboardButton(text="🔍 Kinolarni qidirish"), KeyboardButton(text="🔗 Set ssilka")],
        [KeyboardButton(text="🧹 Reset ssilka"), KeyboardButton(text="🤖 Ko'rish havolasi")],
        [KeyboardButton(text="❌ Ko'rish havolasini o'chirish")],
        [KeyboardButton(text=copyright_button), KeyboardButton(text="👤 Copyright ruxsatlari")],
        [KeyboardButton(text="↩️ Orqaga")],
        [KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_search_menu_kb() -> ReplyKeyboardMarkup:
    current = get_search_link_url()
    rows = [
        [KeyboardButton(text="➕ Qidirish havolasini qo'shish"), KeyboardButton(text="♻️ Qidirish havolasini almashtirish")],
        [KeyboardButton(text="🧹 Qidirish havolasini o'chirish"), KeyboardButton(text="📋 Qidirish holati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_safety_menu_kb() -> ReplyKeyboardMarkup:
    # Havfsizlik menusi: kontentni reply qilib eslatish va keyin avtomatik yashirish.
    # ON/OFF holati ham, saqlangan soat ham shu yerdan boshqariladi.
    state = "ON" if content_hide_is_enabled() else "OFF"
    hours = content_hide_hours()
    rows = [
        [KeyboardButton(text=f"🔛 Himoyani yoqish ({state})"), KeyboardButton(text="🔘 Himoyani o'chirish")],
        [KeyboardButton(text=f"⏱ Vaqtni sozlash ({hours} soat)"), KeyboardButton(text="📋 Himoya holati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_channels_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="📣 Published channel"), KeyboardButton(text="👥 Majburiy Guruhlar")],
        [KeyboardButton(text="👁 Join monitoring"), KeyboardButton(text="💾 Backup source")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_publish_channel_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Published channel qo'shish"), KeyboardButton(text="♻️ Published channel o'zgartirish")],
        [KeyboardButton(text="🗑 Published channel o'chirish"), KeyboardButton(text="📋 Published channel holati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_groups_menu_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Guruh qo'shish"), KeyboardButton(text="➖ Guruh o'chirish")],
        [KeyboardButton(text="📋 Guruhlar ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_join_monitor_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Monitoring qo'shish"), KeyboardButton(text="➖ Monitoring o'chirish")],
        [KeyboardButton(text="📄 Monitoring ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_backup_source_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Channel qo'shish"), KeyboardButton(text="➖ Channel o'chirish")],
        [KeyboardButton(text="📋 Channel ro'yxati"), KeyboardButton(text="💾 Akkountga saqlash")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_payment_groups_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Karta guruh qo'shish"), KeyboardButton(text="➖ Karta guruh uzish")],
        [KeyboardButton(text="📋 Karta guruhlar ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


admin_account_kb = admin_channels_kb


def admin_copyright_menu_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Ruxsat berish"), KeyboardButton(text="➖ Ruxsatni olish")],
        [KeyboardButton(text="📄 Ro'yxat")],
        [KeyboardButton(text="🔓 Istisno qo'shish"), KeyboardButton(text="🔒 Istisno o'chirish")],
        [KeyboardButton(text="📋 Istisnolar ro'yxati"), KeyboardButton(text="🔍 Kontent holati")],
        [KeyboardButton(text="🛡 Copyright yoqish/o'chirish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_reklama_kb() -> ReplyKeyboardMarkup:
    onoff_text = "🔴 Reklama tizimi o'chirish" if safe_text(settings_cache.get("ads_global_enabled") or "1") not in {"0", "false", "no", "off"} else "🟢 Reklama tizimini yoqish"
    rows = [
        [KeyboardButton(text="📌 Reklama add"), KeyboardButton(text="❌ Reklama remove")],
        [KeyboardButton(text="✏️ Edit reklama"), KeyboardButton(text="🔛 Reklama on/off")],
        [KeyboardButton(text="📋 Reklamalar ro'yxati")],
        [KeyboardButton(text="🔗 Reklama biriktirish"), KeyboardButton(text="✂️ Reklamani uzish")],
        [KeyboardButton(text="📄 Biriktirilganlar ro'yxati"), KeyboardButton(text="📊 Reklamalar statistikasi")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

def admin_series_settings_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="♻️ Serial replace")],
        [KeyboardButton(text="➕ Serial davomiga qo'shish")],
        [KeyboardButton(text="🧩 Fasllarga bo'lish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_caption_menu_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🛠 Post captionini tuzatish")],
        [KeyboardButton(text="🎬 Kino/serial captionini tuzatish")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_social_menu_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Ijtimoiy tarmoq qo'shish")],
        [KeyboardButton(text="➖ Ijtimoiy tarmoq uzish")],
        [KeyboardButton(text="📋 Ijtimoiy tarmoqlar ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_flow_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Cancel")]],
        resize_keyboard=True,
    )


def admin_nav_kb(include_back: bool = True) -> ReplyKeyboardMarkup:
    rows = []
    if include_back:
        rows.append([KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")])
    else:
        rows.append([KeyboardButton(text="❌ Cancel")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_cancel_kb() -> ReplyKeyboardMarkup:
    return admin_flow_kb()


def collect_episodes_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="Tugatdim ✅")],
        [KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)



INLINE_BUTTON_PLATFORM_HINTS = [
    ("telegram.me/", "Telegram"),
    ("t.me/", "Telegram"),
    ("telegram", "Telegram"),
    ("instagram.com", "Instagram"),
    ("instagram", "Instagram"),
    ("tiktok.com", "TikTok"),
    ("tiktok", "TikTok"),
    ("youtube.com", "YouTube"),
    ("youtu.be", "YouTube"),
    ("youtube", "YouTube"),
    ("facebook.com", "Facebook"),
    ("facebook", "Facebook"),
    ("x.com", "X"),
    ("twitter.com", "X"),
    ("twitter", "X"),
    ("whatsapp.com", "WhatsApp"),
    ("wa.me", "WhatsApp"),
    ("whatsapp", "WhatsApp"),
    ("github.com", "GitHub"),
    ("github", "GitHub"),
    ("reddit.com", "Reddit"),
    ("reddit", "Reddit"),
    ("spotify.com", "Spotify"),
    ("spotify", "Spotify"),
    ("linkedin.com", "LinkedIn"),
    ("linkedin", "LinkedIn"),
]


def admin_yes_no_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="ha"), KeyboardButton(text="yoq")],
            [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
        ],
        resize_keyboard=True,
    )


def admin_mode_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Auto"), KeyboardButton(text="Manual")],
            [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
        ],
        resize_keyboard=True,
    )


def admin_button_flow_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Tugatdim ✅")],
            [KeyboardButton(text="Yana qo'shish")],
            [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
        ],
        resize_keyboard=True,
    )


def normalize_button_url(raw: Optional[str]) -> str:
    s = safe_text(raw).strip()
    if not s:
        return ""

    # URL'ni qayta yig'ishda ortiqcha slash qo'shib yubormaslik kerak.
    s = re.sub(r"\s+", "", s)
    s = s.replace("https//", "https://").replace("http//", "http://")
    s = s.replace("https:/", "https://").replace("http:/", "http://")

    # Scheme bor bo'lsa, `scheme:///host` ko'rinishini `scheme://host` ga tushiramiz.
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):\/\/(.*)$", s)
    if m:
        scheme = m.group(1).lower()
        rest = m.group(2).lstrip("/")
        if not rest:
            return ""
        return f"{scheme}://{rest}"

    if s.startswith("//"):
        return "https://" + s.lstrip("/")

    if s.startswith("@"):
        return f"https://t.me/{s[1:]}"

    if s.startswith(("t.me/", "telegram.me/", "www.")):
        return "https://" + s.lstrip("/")

    if re.fullmatch(r"(?:[\w-]+\.)+[A-Za-z]{2,}(/.*)?", s):
        return "https://" + s

    if " " not in s and any(hint in s.lower() for hint in ("instagram", "tiktok", "youtube", "telegram", "t.me", "facebook", "twitter", "x.com", "whatsapp", "github", "reddit", "spotify", "linkedin")):
        return "https://" + s.lstrip("/")

    return ""


def infer_auto_button_label(raw: Optional[str]) -> str:
    s = safe_text(raw).lower()
    if not s:
        return "Link"
    for needle, label in INLINE_BUTTON_PLATFORM_HINTS:
        if needle in s:
            return label
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = s.lstrip("/")
    host = s.split("/")[0]
    if host:
        host = host.replace("www.", "")
        if "." in host:
            host = host.split(".")[0]
        return host[:1].upper() + host[1:]
    return "Link"


def parse_inline_button_pairs(button_text: Optional[str], button_url: Optional[str]) -> List[Tuple[str, str]]:
    bt = safe_text(button_text)
    bu = safe_text(button_url)
    if not bt or not bu:
        return []
    try:
        texts = json.loads(bt)
        urls = json.loads(bu)
        if isinstance(texts, list) and isinstance(urls, list):
            pairs: List[Tuple[str, str]] = []
            for t, u in zip(texts, urls):
                t_s = safe_text(t)
                u_s = safe_text(u)
                if t_s and u_s:
                    pairs.append((t_s, normalize_button_url(u_s)))
            if pairs:
                return pairs
    except Exception:
        pass
    return [(bt, normalize_button_url(bu))]


def build_inline_buttons_markup(buttons: List[Tuple[str, str]]) -> Optional[InlineKeyboardMarkup]:
    clean_buttons = [(safe_text(t), normalize_button_url(u)) for t, u in buttons if safe_text(t) and safe_text(u)]
    clean_buttons = [(t, u) for t, u in clean_buttons if t and u]
    if not clean_buttons:
        return None

    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for text, url in clean_buttons:
        row.append(InlineKeyboardButton(text=text, url=url))
        if len(row) >= 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def serialize_inline_buttons(buttons: List[Tuple[str, str]]) -> Tuple[Optional[str], Optional[str]]:
    clean = [(safe_text(t), normalize_button_url(u)) for t, u in buttons if safe_text(t) and safe_text(u)]
    clean = [(t, u) for t, u in clean if t and u]
    if not clean:
        return None, None
    texts = [t for t, _u in clean]
    urls = [u for _t, u in clean]
    return json.dumps(texts, ensure_ascii=False), json.dumps(urls, ensure_ascii=False)


async def groups_inline_kb(missing: List[Tuple[str, Optional[str], Optional[str], Optional[str]]]) -> InlineKeyboardMarkup:
    rows = []
    for chat_id, username, title, invite in missing:
        url = make_tg_url(invite) or make_tg_url(username)
        button_text = "Qo'shilish"
        if url:
            rows.append([InlineKeyboardButton(text=button_text, url=url)])
        else:
            rows.append([InlineKeyboardButton(text=button_text, callback_data=f"dummy:{chat_id}")])

    social_rows = await list_social_networks_db()
    for social_row in social_rows:
        # list_social_networks_db() hozir (link, added_at) qaytaradi.
        # Eski yoki aralash formatlar uchun xavfsiz fallback qoldiramiz.
        link = None
        if isinstance(social_row, (tuple, list)):
            if len(social_row) >= 3:
                # Eski ehtimoliy format: (link_key, link, added_at)
                link = social_row[1]
            elif len(social_row) >= 2:
                # Joriy format: (link, added_at)
                link = social_row[0]
            elif len(social_row) == 1:
                link = social_row[0]
        elif isinstance(social_row, dict):
            link = social_row.get("link") or social_row.get("url")
        else:
            link = social_row

        url = normalize_social_link_url(link)
        if not url:
            logger.warning("groups_inline_kb: invalid social link row=%r resolved_link=%r", social_row, link)
            continue
        rows.append([InlineKeyboardButton(text="Qo'shilish", url=url)])

    rows.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="check_sub")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_movie_kb(code: str, title: Optional[str], kind: str = "movie", trailer_code: Optional[str] = None) -> InlineKeyboardMarkup:
    from urllib.parse import quote_plus
    link = fmt_page_link()
    share_text = quote_plus(build_movie_share_caption(code, title))
    share_url = f"https://t.me/share/url?url={quote_plus(link)}&text={share_text}"
    rows = [
        [
            InlineKeyboardButton(text="🔁 Ulashish", url=share_url),
            InlineKeyboardButton(text="↗️ Uzatish", callback_data=f"movie:transfer:{code}"),
        ],
        [InlineKeyboardButton(text="🎬 Treylerni ko'rish", callback_data=f"trl:{kind}:{trailer_code or code}")],
        [
            InlineKeyboardButton(text="🏆 Top 15", callback_data="top15"),
            InlineKeyboardButton(text="⭐ Premium", callback_data="premium2"),
        ],
        [InlineKeyboardButton(text=BTN_GET_CODES, url=link)],
        [InlineKeyboardButton(text=BTN_HIDE, callback_data=f"movie:hide:{code}")],
    ]
    search_row = build_search_link_row()
    if search_row:
        rows.append(search_row)
    else:
        rows.append([InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_user_share_kb(code: str, title: Optional[str], kind: str = "movie", trailer_code: Optional[str] = None) -> InlineKeyboardMarkup:
    return build_movie_kb(code, title, kind=kind, trailer_code=trailer_code)


def build_episodes_inline_kb(series_code: str, episodes: List[Tuple[Any, ...]], page: int = 0, per_page: int = EPISODES_PER_PAGE) -> InlineKeyboardMarkup:
    total = len(episodes)
    if total == 0:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Bo'sh", callback_data="dummy:0")]])

    # Bir xil qism raqamlari kirib qolsa, ularni bitta tugmaga qisqartiramiz.
    # Bu DB yoki importdagi takrorlarni userga ko'rsatib yubormaslik uchun kerak.
    unique_episodes: List[Tuple[int, Tuple[Any, ...]]] = []
    seen_episode_numbers: set[int] = set()
    duplicate_count = 0
    for ep in episodes:
        try:
            ep_num = int(ep[0])
        except Exception:
            continue
        if ep_num in seen_episode_numbers:
            duplicate_count += 1
            continue
        seen_episode_numbers.add(ep_num)
        unique_episodes.append((ep_num, ep))

    if duplicate_count:
        logger.warning("build_episodes_inline_kb: series=%s duplicate episode buttons skipped=%s", series_code, duplicate_count)

    pages = (len(unique_episodes) - 1) // per_page + 1
    page = max(0, min(page, pages - 1))
    start = page * per_page
    chunk = unique_episodes[start:start + per_page]

    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for ep_num, _ep in chunk:
        row.append(InlineKeyboardButton(text=f"{ep_num}-qism", callback_data=f"play:{series_code}:{ep_num}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)

    nav: List[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"page:{series_code}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="dummy:page"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"page:{series_code}:{page + 1}"))
    rows.append(nav)
    # Seriyalar uchun eng pastda Treyler tugmasi qo'shiladi
    rows.append([
        InlineKeyboardButton(
            text="🎬 Treylerni ko'rish",
            callback_data=f"trl:series:{series_code}",
        )
    ])
    rows.append([InlineKeyboardButton(text="🏆 Top 15", callback_data="top15")])
    search_row = build_search_link_row()
    if search_row:
        rows.append(search_row)
    else:
        rows.append([InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_series_episodes_kb(series_code: str, episodes: List[Tuple[Any, ...]], page: int = 0, per_page: int = EPISODES_PER_PAGE) -> InlineKeyboardMarkup:
    return build_episodes_inline_kb(series_code, episodes, page=page, per_page=per_page)


def build_caption_editor_plan(kind: str) -> List[Tuple[str, str]]:
    if kind == "movie":
        return [
            ("title", "🎬 Film nomi"),
            ("language", "🌐 Tili"),
            ("quality", "📹 Sifati"),
            ("genre", "🎞 Janri"),
            ("country", "🏳️ Davlati"),
            ("year", "📅 Yili"),
            ("description", "✍️ Izohi"),
        ]
    if kind == "series":
        return [
            ("title", "📺 Serial nomi"),
            ("language", "🌐 Tili"),
            ("genre", "🎞 Janri"),
            ("country", "🏳️ Davlati"),
            ("year", "📅 Yili"),
            ("description", "✍️ Izohi"),
        ]
    return []


def build_caption_preview_block(caption: Optional[str]) -> str:
    text = safe_text(caption) or "-"
    return truncate_text(text, 3000) or text


def build_admin_movie_caption_from_fields(code: str, data: Dict[str, Any]) -> str:
    return build_movie_caption(
        data.get("title"),
        data.get("quality"),
        data.get("language"),
        data.get("genre"),
        data.get("country"),
        data.get("year"),
        data.get("description"),
        code,
    )


def build_admin_series_caption_from_fields(code: str, data: Dict[str, Any]) -> str:
    title = safe_text(data.get("title"))
    language = safe_text(data.get("language"))
    genre = safe_text(data.get("genre"))
    country = safe_text(data.get("country"))
    year = safe_text(data.get("year"))
    description = safe_text(data.get("description"))

    parts: List[str] = []
    if title:
        parts.append(f"📺 Nomi: {title}")
    if language:
        parts.append(f"🌐 Til: {language}")
    if genre:
        parts.append(f"🎞 Janr: {genre}")
    if country:
        parts.append(f"🏳️ Davlat: {country}")
    if year:
        parts.append(f"📅 Yil: {year}")
    if description:
        parts.append("")
        parts.append(f"✍️ Izoh: {description}")
    parts.append("")
    parts.append(f"🔖 Kod: {code}")
    parts.append(f"📌 {build_page_link_html()}")
    return "\n".join(parts)


def get_caption_editor_next_prompt(kind: str, field_key: str) -> str:
    prompts = {
        "title": "Yangi nomni yuboring.",
        "language": "Yangi tilni yuboring.",
        "quality": "Yangi sifatni yuboring.",
        "genre": "Yangi janrni yuboring.",
        "country": "Yangi davlatni yuboring.",
        "year": "Yangi yilni yuboring.",
        "description": "Yangi izohni yuboring.",
    }
    return prompts.get(field_key, "Qiymatni yuboring.")


def build_caption_editor_status_text(kind: str, code: str, current_caption: Optional[str], mode: str) -> str:
    title = "Post captioni" if mode == "post" else "Kino/serial captioni"
    header = f"📝 {title} tuzatish\n\n🔖 Kod: {code}\n\n"
    header += "📄 Hozirgi caption:\n"
    header += build_caption_preview_block(current_caption)
    return header


async def send_admin_caption_editor_step(mode: str, kind: str, code: str, data: Optional[Dict[str, Any]] = None):
    data = data or {}
    plan = build_caption_editor_plan(kind)
    index = int(data.get("index") or 0)
    if index <= 0:
        await safe_send(
            ADMIN_ID,
            build_caption_editor_status_text(kind, code, data.get("current_caption"), mode)
            + f"\n\n{get_caption_editor_next_prompt(kind, plan[0][0])}",
            reply_markup=admin_flow_kb(),
        )
        return
    if index >= len(plan):
        return

    field_key, field_title = plan[index]
    await safe_send(
        ADMIN_ID,
        f"{field_title} yuboring.",
        reply_markup=admin_flow_kb(),
    )


async def finalize_caption_editor(mode: str, kind: str, code: str, data: Dict[str, Any]) -> bool:
    if kind == "movie":
        new_caption = build_admin_movie_caption_from_fields(code, data)
    elif kind == "series":
        new_caption = build_admin_series_caption_from_fields(code, data)
    else:
        return False

    post = await get_publish_post(code)

    if post:
        channel_id = safe_text(post[7])
        message_id = post[8]
        poster_url = post[9]
        try:
            if poster_url:
                await bot.edit_message_caption(
                    chat_id=channel_id,
                    message_id=int(message_id),
                    caption=new_caption,
                    parse_mode="HTML",
                    reply_markup=build_public_inline_kb(kind, code),
                )
            else:
                await bot.edit_message_text(
                    chat_id=channel_id,
                    message_id=int(message_id),
                    text=new_caption,
                    parse_mode="HTML",
                    reply_markup=build_public_inline_kb(kind, code),
                    disable_web_page_preview=True,
                )
        except Exception:
            logger.exception("finalize_caption_editor edit failed")
            return False

    if mode == "post":
        await update_publish_post_status(code, caption=new_caption, title=safe_text(data.get("title")) or None)
    else:
        if kind == "movie":
            await update_movie_meta_db(
                code,
                safe_text(data.get("title")) or None,
                safe_text(data.get("year")) or None,
                safe_text(data.get("genre")) or None,
                normalize_quality_input(data.get("quality")),
                safe_text(data.get("language")) or None,
                safe_text(data.get("description")) or None,
                safe_text(data.get("country")) or None,
            )
        else:
            await update_series_meta_db(
                code,
                safe_text(data.get("title")) or None,
                safe_text(data.get("language")) or None,
                safe_text(data.get("description")) or None,
            )
        if post:
            await update_publish_post_status(code, caption=new_caption, title=safe_text(data.get("title")) or None)

    return True


# ===================== COPYRIGHT / CONTENT PROTECTION =====================
def copyright_is_enabled_cached() -> bool:
    return safe_text(settings_cache.get("copyright_enabled", "0")).lower() in {"1", "true", "yes", "on"}


async def copyright_is_enabled() -> bool:
    val = await settings_get("copyright_enabled")
    return safe_text(val or "0").lower() in {"1", "true", "yes", "on"}


async def set_copyright_enabled(enabled: bool) -> None:
    await settings_set("copyright_enabled", "1" if enabled else "0")


async def is_copyright_allowed(user_id: int) -> bool:
    if int(user_id) == int(ADMIN_ID):
        return True
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT 1 FROM copyright_allowlist WHERE user_id = ?", (int(user_id),))
        return await cur.fetchone() is not None


async def add_copyright_allow_user(user_id: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "INSERT OR IGNORE INTO copyright_allowlist(user_id, added_at) VALUES(?, ?)",
            (int(user_id), now_utc().isoformat()),
        )
        await db.commit()
        return cur.rowcount > 0


async def remove_copyright_allow_user(user_id: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("DELETE FROM copyright_allowlist WHERE user_id = ?", (int(user_id),))
        await db.commit()
        return cur.rowcount > 0


async def list_copyright_allow_users() -> List[Tuple[int, str]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT user_id, added_at FROM copyright_allowlist ORDER BY user_id ASC")
        rows = await cur.fetchall()
    return [(int(uid), safe_text(added_at)) for uid, added_at in rows]


async def is_content_copyright_exempt(code: str) -> bool:
    code_s = safe_text(code)
    if not code_s:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT 1 FROM copyright_exempt_content WHERE code = ?",
            (code_s,),
        )
        return await cur.fetchone() is not None


async def add_content_copyright_exempt(code: str, kind: str, notes: Optional[str] = None) -> bool:
    code_s = safe_text(code)
    kind_s = safe_text(kind).lower()
    if kind_s not in {"movie", "series", "nameless"}:
        raise ValueError("kind noto'g'ri")
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            INSERT OR IGNORE INTO copyright_exempt_content (code, kind, notes, added_at)
            VALUES (?, ?, ?, ?)
            """,
            (code_s, kind_s, safe_text(notes) or None, now_utc().isoformat()),
        )
        await db.commit()
        return cur.rowcount > 0


async def remove_content_copyright_exempt(code: str) -> bool:
    code_s = safe_text(code)
    if not code_s:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "DELETE FROM copyright_exempt_content WHERE code = ?",
            (code_s,),
        )
        await db.commit()
        return cur.rowcount > 0


async def list_content_copyright_exempt() -> List[Tuple[str, str, Optional[str], Optional[str]]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT code, kind, notes, added_at FROM copyright_exempt_content ORDER BY added_at DESC"
        )
        rows = await cur.fetchall()
    return [(safe_text(code), safe_text(kind), notes if notes is None else safe_text(notes), safe_text(added_at)) for code, kind, notes, added_at in rows]


async def get_content_exempt_status(code: str) -> Optional[Tuple[str, str, Optional[str], Optional[str]]]:
    code_s = safe_text(code)
    if not code_s:
        return None
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT code, kind, notes, added_at FROM copyright_exempt_content WHERE code = ?",
            (code_s,),
        )
        row = await cur.fetchone()
    if not row:
        return None
    code_v, kind_v, notes_v, added_at_v = row
    return safe_text(code_v), safe_text(kind_v), notes_v if notes_v is None else safe_text(notes_v), safe_text(added_at_v)


async def ads_global_is_enabled() -> bool:
    val = safe_text(await settings_get("ads_global_enabled") or "1")
    return val not in {"0", "false", "no", "off"}


async def get_ad_by_id(ad_id: int) -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT id, name, text, media_file_id, media_type, button_text, button_url,
                   is_active, impressions, clicks, created_at
            FROM ads WHERE id = ?
            """,
            (int(ad_id),),
        )
        return await cur.fetchone()


async def list_ads_db(limit: int = 500) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT id, name, text, media_file_id, media_type, button_text, button_url,
                   is_active, impressions, clicks, created_at
            FROM ads ORDER BY COALESCE(created_at, '') DESC, id DESC LIMIT ?
            """,
            (int(limit),),
        )
        return await cur.fetchall()


async def count_movie_ads_for_ad(ad_id: int) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM movie_ads WHERE ad_id = ?",
            (int(ad_id),),
        )
        row = await cur.fetchone()
    return int(row[0] or 0) if row else 0


async def list_movie_ads(movie_code: str) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT a.id, a.name, a.text, a.media_file_id, a.media_type, a.button_text,
                   a.button_url, a.is_active, a.impressions, a.clicks, a.created_at
            FROM movie_ads ma
            JOIN ads a ON a.id = ma.ad_id
            WHERE ma.movie_code = ?
            ORDER BY ma.created_at DESC, a.id DESC
            """,
            (safe_text(movie_code),),
        )
        return await cur.fetchall()


async def get_movie_ads(movie_code: str) -> List[Tuple[Any, ...]]:
    rows = await list_movie_ads(movie_code)
    return [row for row in rows if int(row[7] or 0) == 1]


async def get_random_active_ad() -> Optional[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT id, name, text, media_file_id, media_type, button_text, button_url,
                   is_active, impressions, clicks, created_at
            FROM ads
            WHERE is_active = 1
            ORDER BY RANDOM()
            LIMIT 1
            """
        )
        return await cur.fetchone()


async def get_movie_specific_ad(movie_code: str) -> Optional[Tuple[Any, ...]]:
    rows = await get_movie_ads(movie_code)
    if rows:
        return random.choice(rows)
    return await get_random_active_ad()


async def increment_ad_impressions(ad_id: int) -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE ads SET impressions = COALESCE(impressions, 0) + 1 WHERE id = ?",
            (int(ad_id),),
        )
        await db.commit()



def _ad_buttons(ad_row: Tuple[Any, ...], movie_code: Optional[str] = None) -> Optional[InlineKeyboardMarkup]:
    """Reklama tugmalari uchun URL keyboard va premium tugmasi."""
    _, _, _, _, _, button_text, button_url, *_ = ad_row
    buttons = parse_inline_button_pairs(button_text, button_url)
    kb = build_inline_buttons_markup(buttons)

    extra_rows: List[List[InlineKeyboardButton]] = []
    if movie_code is not None:
        extra_rows.append([
            InlineKeyboardButton(
                text="🚫 Reklamani olib tashlash",
                callback_data=f"ad_premium:{int(ad_row[0])}:{movie_code}",
            )
        ])

    if extra_rows:
        if kb:
            return InlineKeyboardMarkup(inline_keyboard=(kb.inline_keyboard + extra_rows))
        return InlineKeyboardMarkup(inline_keyboard=extra_rows)
    return kb


async def send_ad_to_user(user_id: int, ad_row: Tuple[Any, ...], movie_code: Optional[str] = None) -> bool:
    if not ad_row:
        return False
    ad_id, name, text_value, media_file_id, media_type, button_text, button_url, is_active, impressions, clicks, created_at = ad_row
    if int(is_active or 0) != 1:
        return False

    caption = safe_text(text_value)
    kb = _ad_buttons(ad_row, movie_code=movie_code)

    try:
        if safe_text(media_type) == "photo" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "photo", caption=caption or None, reply_markup=kb)
        elif safe_text(media_type) == "video" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "video", caption=caption or None, reply_markup=kb)
        elif safe_text(media_type) == "animation" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "animation", caption=caption or None, reply_markup=kb)
        elif safe_text(media_type) == "document" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "document", caption=caption or None, reply_markup=kb)
        elif safe_text(media_type) == "audio" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "audio", caption=caption or None, reply_markup=kb)
        elif safe_text(media_type) == "voice" and safe_text(media_file_id):
            ok, _reason = await _send_with_media_fallback(user_id, media_file_id, "voice", caption=caption or None, reply_markup=kb)
        else:
            ok, _reason = await _send_with_text_fallback(user_id, caption or "", reply_markup=kb)

        if not ok:
            logger.warning("send_ad_to_user fallback failed: ad_id=%s user_id=%s reason=%s", ad_id, user_id, _reason)
            return False

        await increment_ad_impressions(int(ad_id))
        await increment_user_stat(user_id, "ad_views", 1)
        return True
    except Exception:
        logger.exception("send_ad_to_user failed: %s", ad_id)
        return False


async def send_movie_ad_after_content(user_id: int, movie_code: str) -> bool:
    ad_row = await get_movie_specific_ad(movie_code)
    if not ad_row:
        return False
    return await send_ad_to_user(user_id, ad_row, movie_code=movie_code)


def _is_fatal_broadcast_error(reason: str) -> bool:
    r = safe_text(reason).lower()
    return any(
        marker in r
        for marker in (
            "chat not found",
            "bot was blocked",
            "user is deactivated",
            "forbidden",
            "user not found",
            "can't initiate conversation",
        )
    )


async def _cleanup_broadcast_user(user_id: int) -> None:
    try:
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("DELETE FROM users WHERE user_id = ?", (int(user_id),))
            await db.commit()
    except Exception:
        logger.exception("cleanup broadcast user failed: %s", user_id)

def _safe_int(value: Any) -> Optional[int]:
    try:
        return int(str(value).strip())
    except Exception:
        return None


def _is_valid_telegram_user_id(user_id: Any) -> bool:
    uid = _safe_int(user_id)
    return uid is not None and uid >= 100000



async def should_protect_content(chat_id: Any) -> bool:
    chat_int = _safe_int(chat_id)

    # Adminga yuborilayotgan xabarlar va storage/backup kanallari himoyadan chiqariladi.
    # Barcha adminlar uchun himoya o'chiriladi.
    if chat_int is not None and chat_int in admin_ids_cache:
        return False
    if await is_active_backup_storage_chat(chat_id):
        return False

    # Copyright o‘chiq bo‘lsa, hech narsa majburan himoyalanmaydi.
    if not await copyright_is_enabled():
        return False

    # Kontent istisno bo‘lsa, shu oqim himoyasiz yuboriladi.
    exempt_code = _exempt_code_var.get()
    if exempt_code and await is_content_copyright_exempt(exempt_code):
        return False

    # Private chat / no-id holatlarida himoya yoqiladi.
    if chat_int is None:
        return True

    # Copyright allowlist foydalanuvchilari uchun himoya o'chiriladi.
    if await is_copyright_allowed(chat_int):
        return False

    return True


_original_send_message = bot.send_message
_original_send_video = bot.send_video
_original_send_document = bot.send_document
_original_send_animation = bot.send_animation
_original_send_photo = bot.send_photo
_original_send_audio = bot.send_audio
_original_send_voice = bot.send_voice


async def _send_message_wrapped(chat_id, text, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_message(chat_id, text, *args, protect_content=protect_content, **kwargs)


async def _send_video_wrapped(chat_id, video, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_video(chat_id, video, *args, protect_content=protect_content, **kwargs)


async def _send_document_wrapped(chat_id, document, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_document(chat_id, document, *args, protect_content=protect_content, **kwargs)


async def _send_animation_wrapped(chat_id, animation, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_animation(chat_id, animation, *args, protect_content=protect_content, **kwargs)


async def _send_photo_wrapped(chat_id, photo, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_photo(chat_id, photo, *args, protect_content=protect_content, **kwargs)


async def _send_audio_wrapped(chat_id, audio, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_audio(chat_id, audio, *args, protect_content=protect_content, **kwargs)


async def _send_voice_wrapped(chat_id, voice, *args, protect_content: Optional[bool] = None, **kwargs):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_send_voice(chat_id, voice, *args, protect_content=protect_content, **kwargs)


_original_copy_message = bot.copy_message


async def _copy_message_wrapped(
    chat_id,
    from_chat_id,
    message_id,
    *args,
    protect_content: Optional[bool] = None,
    **kwargs,
):
    if protect_content is None:
        protect_content = await should_protect_content(chat_id)
    return await _original_copy_message(
        chat_id,
        from_chat_id,
        message_id,
        *args,
        protect_content=protect_content,
        **kwargs,
    )


bot.send_message = _send_message_wrapped
bot.send_video = _send_video_wrapped
bot.send_document = _send_document_wrapped
bot.send_animation = _send_animation_wrapped
bot.send_photo = _send_photo_wrapped
bot.send_audio = _send_audio_wrapped
bot.send_voice = _send_voice_wrapped
bot.copy_message = _copy_message_wrapped


# ===================== XAVFSIZ YUBORISH =====================
def _auto_parse_mode_for_text(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    # HTML belgilari bor bo'lsa avtomatik HTML sifatida yuboramiz.
    if any(tag in text for tag in ("<b>", "</b>", "<code>", "</code>", "<i>", "</i>", "<u>", "</u>", "<a ", "</a>")):
        return "HTML"
    return None


async def _user_edit_or_send(
    call: CallbackQuery,
    text: str,
    reply_markup=None,
    parse_mode: Optional[str] = None,
) -> None:
    """User callback handlerlar uchun universal yordamchi.
    Avval mavjud xabarni edit_text bilan tahrirlashga urinadi.
    Agar xabar media (rasm/video) bo'lsa yoki tahrirlash imkonsiz bo'lsa,
    yangi xabar yuboradi — lekin bu istisnoy holat.
    """
    pm = parse_mode if parse_mode is not None else _auto_parse_mode_for_text(text)
    try:
        await call.message.edit_text(
            text,
            reply_markup=reply_markup,
            parse_mode=pm,
            disable_web_page_preview=True,
        )
    except Exception:
        # Media xabar yoki boshqa tahrirlash imkonsiz holat — fallback
        await safe_send(call.from_user.id, text, reply_markup=reply_markup, parse_mode=pm)


async def safe_send(
    chat_id: int,
    text: str,
    reply_markup=None,
    disable_web_page_preview: bool = True,
    parse_mode: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
):
    try:
        pm = parse_mode if parse_mode is not None else _auto_parse_mode_for_text(text)
        kwargs = dict(
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
            parse_mode=pm,
        )
        if reply_to_message_id is not None:
            kwargs["reply_to_message_id"] = int(reply_to_message_id)
        return await bot.send_message(**kwargs)
    except Exception:
        logger.exception("safe_send xatosi: %s", chat_id)
        return None


async def safe_send_media(chat_id: int, file_id: str, file_type: str, caption: Optional[str] = None, reply_markup=None, parse_mode: Optional[str] = "HTML"):
    try:
        if file_type == "video":
            return await bot.send_video(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        if file_type == "document":
            return await bot.send_document(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        if file_type == "animation":
            return await bot.send_animation(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        if file_type == "photo":
            return await bot.send_photo(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        if file_type == "audio":
            return await bot.send_audio(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        if file_type == "voice":
            return await bot.send_voice(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
        return await bot.send_document(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=parse_mode)
    except Exception:
        logger.exception("safe_send_media xatosi: %s", chat_id)
        return None


async def send_any_media_like_message(chat_id: int, message: Message, caption: Optional[str] = None, reply_markup=None):
    try:
        if message.video:
            return await bot.send_video(chat_id, message.video.file_id, caption=caption, reply_markup=reply_markup)
        if message.document:
            return await bot.send_document(chat_id, message.document.file_id, caption=caption, reply_markup=reply_markup)
        if message.animation:
            return await bot.send_animation(chat_id, message.animation.file_id, caption=caption, reply_markup=reply_markup)
        if message.photo:
            return await bot.send_photo(chat_id, message.photo[-1].file_id, caption=caption, reply_markup=reply_markup)
        if message.audio:
            return await bot.send_audio(chat_id, message.audio.file_id, caption=caption, reply_markup=reply_markup)
        if message.voice:
            return await bot.send_voice(chat_id, message.voice.file_id, caption=caption, reply_markup=reply_markup)
        return await bot.send_message(chat_id, caption or "", reply_markup=reply_markup)
    except Exception:
        logger.exception("send_any_media_like_message xatosi: %s", chat_id)
        return None


# ===================== SUB CHECK =====================
async def check_user_all(user_id: int) -> Tuple[bool, List[Tuple[str, Optional[str], Optional[str], Optional[str]]]]:
    missing: List[Tuple[str, Optional[str], Optional[str], Optional[str]]] = []

    if await premium_user_has_active(user_id):
        return True, []

    monitored = await list_join_monitored_db()
    groups = await list_groups_db()

    # Monitored join-request chatlar
    for chat_id, invite in monitored:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            if getattr(member, "status", None) in ("member", "administrator", "creator"):
                continue
        except Exception:
            pass

        # Pending bo'lsa, hali kutilyapti deb hisoblaymiz
        pending_rows = await list_pending_for_user_db(user_id)
        pending_chat_ids = {str(row[0]) for row in pending_rows}
        if str(chat_id) in pending_chat_ids:
            continue

        # U yerda aynan nima borligini topamiz
        found = False
        for g_chat_id, g_username, g_title, g_invite in groups:
            if str(g_chat_id) == str(chat_id):
                missing.append((g_chat_id, g_username, g_title, g_invite))
                found = True
                break
        if not found:
            missing.append((chat_id, None, None, invite))

    # Oddiy majburiy guruhlar
    for chat_id, username, title, invite in groups:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            if getattr(member, "status", None) in ("member", "administrator", "creator"):
                continue
        except Exception:
            pass
        if (chat_id, username, title, invite) not in missing:
            missing.append((chat_id, username, title, invite))

    return (len(missing) == 0), missing


# ===================== BROADCAST =====================
BROADCAST_MEDIA_TYPES = {"video", "document", "animation", "photo", "audio", "voice"}


def build_broadcast_snapshot(message: Message) -> Dict[str, Any]:
    file_id, file_type = extract_media_from_message(message)
    payload: Dict[str, Any] = {
        "chat_id": int(message.chat.id) if message.chat else None,
        "message_id": int(message.message_id) if message.message_id else None,
        "kind": "text",
        "text": safe_text(message.text),
        "caption": safe_text(message.caption),
        "file_id": file_id,
        "file_type": file_type,
        "from_user_id": int(message.from_user.id) if message.from_user else None,
    }

    if file_id and file_type:
        payload["kind"] = file_type
    elif payload["text"]:
        payload["kind"] = "text"
    elif payload["caption"]:
        payload["kind"] = "text"

    return payload


def _format_failure_reasons(failure_reasons: Dict[str, int], limit: int = 3) -> str:
    if not failure_reasons:
        return ""
    items = sorted(failure_reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return " | ".join(f"{reason}: {count}" for reason, count in items)


async def _send_with_text_fallback(chat_id: int, text: str, reply_markup=None, *, force_html: bool = False) -> Tuple[bool, Optional[str]]:
    candidates = []
    if text:
        candidates.append(_auto_parse_mode_for_text(text) if not force_html else "HTML")
        candidates.append(None)
    else:
        candidates.append(None)
    last_exc = None
    for pm in candidates:
        try:
            await bot.send_message(
                chat_id,
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
                parse_mode=pm,
            )
            return True, None
        except Exception as exc:
            last_exc = exc
    return False, str(last_exc) if last_exc else "send_message failed"


async def _send_with_media_fallback(chat_id: int, file_id: str, file_type: str, caption: Optional[str] = None, reply_markup=None) -> Tuple[bool, Optional[str]]:
    last_exc = None
    for pm in (_auto_parse_mode_for_text(caption) if caption else None, None):
        try:
            if file_type == "video":
                await bot.send_video(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            elif file_type == "document":
                await bot.send_document(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            elif file_type == "animation":
                await bot.send_animation(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            elif file_type == "photo":
                await bot.send_photo(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            elif file_type == "audio":
                await bot.send_audio(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            elif file_type == "voice":
                await bot.send_voice(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            else:
                await bot.send_document(chat_id, file_id, caption=caption, reply_markup=reply_markup, parse_mode=pm)
            return True, None
        except Exception as exc:
            last_exc = exc
    return False, str(last_exc) if last_exc else "send_media failed"


async def _send_broadcast_payload_to_user(
    user_id: int,
    payload: Dict[str, Any],
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Tuple[bool, Optional[str]]:
    chat_id = payload.get("chat_id")
    message_id = payload.get("message_id")
    kind = safe_text(payload.get("kind")).lower()
    text = safe_text(payload.get("text"))
    caption = safe_text(payload.get("caption"))
    file_id = safe_text(payload.get("file_id"))
    file_type = safe_text(payload.get("file_type")).lower()
    last_exc: Optional[Exception] = None

    try:
        if kind == "text":
            msg_text = text or caption or ""
            if msg_text:
                ok, reason = await _send_with_text_fallback(int(user_id), msg_text, reply_markup=reply_markup)
                if ok:
                    return True, None
                last_exc = Exception(reason or "text send failed")

        if file_id and file_type in BROADCAST_MEDIA_TYPES:
            ok, reason = await _send_with_media_fallback(
                int(user_id),
                file_id,
                file_type,
                caption=caption or None,
                reply_markup=reply_markup,
            )
            if ok:
                return True, None
            last_exc = Exception(reason or "media send failed")

        if chat_id and message_id:
            try:
                await bot.copy_message(
                    chat_id=int(user_id),
                    from_chat_id=int(chat_id),
                    message_id=int(message_id),
                    reply_markup=reply_markup,
                )
                return True, None
            except Exception as exc:
                last_exc = exc

        fallback_text = text or caption or ""
        if fallback_text:
            ok, reason = await _send_with_text_fallback(int(user_id), fallback_text, reply_markup=reply_markup)
            if ok:
                return True, None
            last_exc = Exception(reason or "fallback text send failed")

        return False, str(last_exc) if last_exc else "unsupported payload"
    except Exception as exc:
        return False, str(exc)


async def broadcast_payload_to_users(

    payload: Dict[str, Any],
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Dict[str, Any]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT user_id FROM users WHERE CAST(user_id AS INTEGER) >= 100000 ORDER BY user_id")
        rows = await cur.fetchall()

    success = 0
    failed = 0
    failure_reasons: Dict[str, int] = {}

    for (uid,) in rows:
        if not _is_valid_telegram_user_id(uid):
            failed += 1
            reason_key = "invalid user id"
            failure_reasons[reason_key] = failure_reasons.get(reason_key, 0) + 1
            log_warn("broadcast skipped invalid user id", user_id=uid, reason=reason_key)
            continue
        try:
            ok, reason = await _send_broadcast_payload_to_user(int(uid), payload, reply_markup=reply_markup)
            if ok:
                success += 1
            else:
                failed += 1
                reason_key = safe_text(reason) or "unknown"
                failure_reasons[reason_key] = failure_reasons.get(reason_key, 0) + 1
                log_warn("broadcast user failed", user_id=int(uid), reason=reason_key)
                if _is_fatal_broadcast_error(reason_key):
                    await _cleanup_broadcast_user(int(uid))
        except Exception as exc:
            failed += 1
            reason_key = str(exc)
            failure_reasons[reason_key] = failure_reasons.get(reason_key, 0) + 1
            log_error("broadcast user exception", exc=exc, user=int(uid))
        await asyncio.sleep(0.03)

    return {
        "success": success,
        "failed": failed,
        "total": len(rows),
        "failure_reasons": failure_reasons,
    }


async def broadcast_to_users(
    source_chat_id: Any,
    source_message_id: Any,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    # Eski broadcast_to_users(file_id, file_type, caption) chaqiruvini ham ushlab qolamiz.
    if payload is None and isinstance(source_message_id, str) and source_message_id.lower() in BROADCAST_MEDIA_TYPES:
        maybe_caption = reply_markup if isinstance(reply_markup, str) else None
        payload = {
            "chat_id": None,
            "message_id": None,
            "kind": source_message_id.lower(),
            "text": "",
            "caption": maybe_caption or "",
            "file_id": safe_text(source_chat_id),
            "file_type": source_message_id.lower(),
        }
        reply_markup = None

    if payload is None:
        try:
            chat_id_int = int(source_chat_id)
        except Exception:
            chat_id_int = 0
        try:
            message_id_int = int(source_message_id)
        except Exception:
            message_id_int = 0

        payload = {
            "chat_id": chat_id_int,
            "message_id": message_id_int,
            "kind": "copy",
            "text": "",
            "caption": "",
            "file_id": None,
            "file_type": None,
        }

    return await broadcast_payload_to_users(payload, reply_markup=reply_markup)


# ===================== ADMIN HANDLERS =====================
async def reset_to_main_admin(admin_id: int):
    admin_states.pop(admin_id, None)
    await safe_send(admin_id, "🔧 Admin panel.", reply_markup=admin_main_kb())


async def reset_to_settings_admin(admin_id: int):
    admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
    await safe_send(admin_id, "⚙️ Sozlash menyusi.", reply_markup=admin_settings_kb())


async def reset_to_series_settings_admin(admin_id: int):
    admin_states[admin_id] = {"action": "series_settings_menu", "step": "menu"}
    await safe_send(admin_id, "📺 Serial sozlash menyusi.", reply_markup=admin_series_settings_kb())


async def reset_to_premium_admin(admin_id: int):
    admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
    await safe_send(admin_id, "⭐ Premium menyusi.", reply_markup=build_admin_premium_kb())


async def reset_to_account_admin(admin_id: int):
    admin_states[admin_id] = {"action": "account_menu", "step": "menu"}
    await safe_send(admin_id, "📡 Kanallar menyusi.", reply_markup=admin_channels_kb())


def _broadcast_yes_token(text: Optional[str]) -> bool:
    s = safe_text(text).lower().strip()
    return s in {"ha", "yes", "ok", "y", "yoq", "yo'q", "no", "n", "✅ ha", "ha ✅"}


async def handle_admin_broadcast_state(message: Message) -> bool:
    """Broadcast oqimi — barcha return True bilan qaytadi"""
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False
    admin_id = message.from_user.id
    st = admin_states.get(admin_id)
    if not st:
        return False
    action = safe_text(st.get("action"))
    if action != "broadcast":
        return False

    step = safe_text(st.get("step"))
    text = safe_text(message.text)

    if text == "❌ Cancel":
        admin_states.pop(admin_id, None)
        await reset_to_main_admin(admin_id)
        return True

    if text == "↩️ Orqaga":
        admin_states.pop(admin_id, None)
        await reset_to_main_admin(admin_id)
        return True

    if step == "wait_mode":
        if text == "Auto":
            admin_states[admin_id] = {**st, "step": "wait_message", "mode": "auto"}
            await safe_send(admin_id, "📣 Broadcast xabarini yuboring (matn yoki media).", reply_markup=admin_flow_kb())
            return True
        if text == "Manual":
            admin_states[admin_id] = {
                **st, "step": "manual_wait_button_name", "mode": "manual",
                "buttons": [], "pending_name": None,
            }
            await safe_send(admin_id, "📣 Broadcast xabarini yuboring (matn yoki media).\nKeyin tugmalar qo'shishingiz mumkin.", reply_markup=admin_flow_kb())
            return True
        await safe_send(admin_id, "Auto yoki Manual tanlang.", reply_markup=admin_mode_kb())
        return True

    if step in {"wait_message", "manual_wait_message"}:
        payload = build_broadcast_snapshot(message)
        mode = safe_text(st.get("mode")) or "auto"
        if mode == "auto":
            admin_states.pop(admin_id, None)
            result = await broadcast_payload_to_users(payload)
            await safe_send(
                admin_id,
                f"✅ Broadcast yakunlandi.\n"
                f"Jami: {result.get('total', 0)}\n"
                f"Yuborildi: {result.get('success', 0)}\n"
                f"Xatolik: {result.get('failed', 0)}",
                reply_markup=admin_main_kb(),
            )
        else:
            admin_states[admin_id] = {
                **st, "step": "manual_wait_button_name",
                "source_payload": payload, "buttons": [], "pending_name": None,
            }
            await safe_send(
                admin_id,
                "✅ Xabar qabul qilindi!\n\n"
                "Endi tugma nomini yuboring (masalan: 'Kino ko'rish').\n"
                "Tugmasiz yuborish uchun: Tugatdim ✅",
                reply_markup=admin_button_flow_kb(),
            )
        return True

    # Quyidagi steplar faqat yangi oqim (source_payload mavjud) uchun.
    # Eski oqim (source_chat_id/source_message_id) uchun eski handler ishlatiladi.
    if step in {"manual_wait_button_name", "manual_wait_button_url", "manual_finish"} and not st.get("source_payload"):
        return False

    if step == "manual_wait_button_name":
        if text == "Tugatdim ✅":
            buttons = st.get("buttons") or []
            source_payload = st.get("source_payload") or {}
            admin_states.pop(admin_id, None)
            reply_markup = build_inline_buttons_markup(buttons) if buttons else None
            result = await broadcast_payload_to_users(source_payload, reply_markup=reply_markup)
            await safe_send(
                admin_id,
                f"✅ Broadcast yakunlandi.\n"
                f"Jami: {result.get('total', 0)}\n"
                f"Yuborildi: {result.get('success', 0)}\n"
                f"Xatolik: {result.get('failed', 0)}",
                reply_markup=admin_main_kb(),
            )
            return True
        if text == "Yana qo'shish":
            await safe_send(admin_id, "Keyingi tugma nomini yuboring:", reply_markup=admin_button_flow_kb())
            return True
        btn_name = text.strip()
        if not btn_name:
            await safe_send(admin_id, "Tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
            return True
        admin_states[admin_id] = {**st, "pending_name": btn_name, "step": "manual_wait_button_url"}
        await safe_send(
            admin_id,
            f"✅ Nom qabul qilindi: <b>{html.escape(btn_name)}</b>\n\n"
            f"Endi shu tugma uchun URL linkni yuboring:",
            reply_markup=admin_button_flow_kb(),
        )
        return True

    if step == "manual_wait_button_url":
        if text == "Tugatdim ✅":
            await safe_send(admin_id, "Avval linkni yuboring.", reply_markup=admin_button_flow_kb())
            return True
        if text == "Yana qo'shish":
            await safe_send(admin_id, "Avval joriy tugma uchun link yuboring.", reply_markup=admin_button_flow_kb())
            return True
        pending_name = safe_text(st.get("pending_name"))
        url = normalize_button_url(text)
        if not url:
            await safe_send(admin_id, "To'g'ri URL kiriting.", reply_markup=admin_button_flow_kb())
            return True
        buttons = list(st.get("buttons") or [])
        buttons.append((pending_name, url))
        admin_states[admin_id] = {**st, "buttons": buttons, "pending_name": None, "step": "manual_finish"}
        await safe_send(
            admin_id,
            f"✅ Tugma qo'shildi: <b>{html.escape(pending_name or '-')}</b>\n"
            f"Jami tugmalar: <b>{len(buttons)} ta</b>\n\n"
            f"Yana qo'shish yoki tugatish?",
            reply_markup=admin_button_flow_kb(),
        )
        return True

    if step == "manual_finish":
        if text == "Yana qo'shish":
            admin_states[admin_id] = {**st, "step": "manual_wait_button_name", "pending_name": None}
            await safe_send(admin_id, "Keyingi tugma nomini yuboring:", reply_markup=admin_button_flow_kb())
            return True
        if text == "Tugatdim ✅":
            buttons = st.get("buttons") or []
            source_payload = st.get("source_payload") or {}
            reply_markup = build_inline_buttons_markup(buttons) if buttons else None
            admin_states.pop(admin_id, None)
            result = await broadcast_payload_to_users(source_payload, reply_markup=reply_markup)
            await safe_send(
                admin_id,
                f"✅ Broadcast yakunlandi.\n"
                f"Jami: {result.get('total', 0)}\n"
                f"Yuborildi: {result.get('success', 0)}\n"
                f"Xatolik: {result.get('failed', 0)}",
                reply_markup=admin_main_kb(),
            )
            return True
        await safe_send(admin_id, "Yana qo'shish yoki Tugatdim ✅", reply_markup=admin_button_flow_kb())
        return True

    return False


ADMIN_MENU_TEXTS = {

    "🎬 Oddiy kino qo'shish",
    "🎬 Kino qo'shish",
    "🎫 Nomsiz kino",
    "📺 Serial qo'shish",
    "⚙️ Sozlash",
    "📣 Broadcast",
    "📚 Ro'yxatlar",
    "🗂 DB eksport",
    "👥 Foydalanuvchilar",
    "📡 Kanallar",
    "🗑 Remove Movie",
    "🚀 Eskilarni post qilish",
    "📝 Captionlarni tuzatish",
    "🛠 Postni tuzatish",
    "📝 Nomni tuzatish",
    "🖼 Preview sozlash",
    "🎞 Nomsizni post qilish",
    "🎬 Kinoni sozlash",
    "⭐ Premium",
    "👮 Admin",
    "📺 Serialni sozlash",
    "📣 Ijtimoiy tarmoq",
    "🔗 Set ssilka",
    "🧹 Reset ssilka",
    "🛡 Copyright yoqish",
    "🛡 Copyright o'chirish",
    "👤 Copyright ruxsatlari",
    "♻️ Serial replace",
    "➕ Serial davomiga qo'shish",
    "🧩 Fasllarga bo'lish",
    "🤖 Auto fasllar",
    "🛡 Havfsizlik",
    "➕ Ijtimoiy tarmoq qo'shish",
    "➖ Ijtimoiy tarmoq uzish",
    "📋 Ijtimoiy tarmoqlar ro'yxati",
    "🛠 Post captionini tuzatish",
    "🎬 Kino/serial captionini tuzatish",
    # Yangi menyu tugmalari
    "📺 Media",
    "📝 Post menyusi",
    "🎬 Kino va Serial",
    "🔗 Ssilkalar",
    "📣 E'lon boshqaruvi",
    "📊 Ma'lumotlar",
    "👤 Odamlar va Huquq",
    "🔒 Copyright boshqaruvi",
    "🛡 Copyright yoqish/o'chirish",
    # Media submenu
    "🎬 Kino qo'shish",
    "📺 Serial qo'shish",
    "🎫 Nomsiz kino",
    "🗑 Remove Movie",
    # Post submenu
    "🛠 Postni tuzatish",
    "🚀 Eskilarni post qilish",
    "🖼 Preview sozlash",
    "🎞 Nomsizni post qilish",
    # Kino va serial submenu
    "🎬 Kinoni sozlash",
    "📺 Serialni sozlash",
    "📝 Nomni tuzatish",
    "📝 Captionlarni tuzatish",
    # Ssilkalar submenu
    "🔗 Set ssilka",
    "🧹 Reset ssilka",
    "🤖 Ko'rish havolasi",
    "❌ Ko'rish havolasini o'chirish",
    # E'lon submenu
    "📢 Reklama",
    "⭐ Premium",
    "📣 Broadcast",
    # Ma'lumotlar submenu
    "📚 Ro'yxatlar",
    "🗂 DB eksport",
    # Odamlar submenu
    "👥 Foydalanuvchilar",
    "👮 Admin",
}


ACCOUNT_MENU_TEXTS = {
    "📡 Kanallar",
    "📣 Published channel",
    "👥 Majburiy Guruhlar",
    "👁 Join monitoring",
    "💾 Backup source",
    "💳 To'lov guruhlari",
    "📋 To'lov guruhlari ro'yxati",
    "➕ Published channel qo'shish",
    "♻️ Published channel o'zgartirish",
    "🗑 Published channel o'chirish",
    "📋 Published channel holati",
    "➕ Guruh qo'shish",
    "➖ Guruh o'chirish",
    "📋 Guruhlar ro'yxati",
    "➕ Monitoring qo'shish",
    "➖ Monitoring o'chirish",
    "📄 Monitoring ro'yxati",
    "➕ Channel qo'shish",
    "➖ Channel o'chirish",
    "📋 Channel ro'yxati",
    "💾 Akkountga saqlash",
    "📂 Akkountga kirish",
    "➕ Karta guruh qo'shish",
    "➖ Karta guruh uzish",
    "📋 Karta guruhlar ro'yxati",
}

ACCOUNT_FLOW_TEXTS = {
    "➕ Monitoring qo'shish",
    "➖ Monitoring o'chirish",
    "📄 Monitoring ro'yxati",
}

SETTINGS_FLOW_TEXTS = {
    "📣 Publish channel",
    "🚀 Eskilarni post qilish",
    "📝 Captionlarni tuzatish",
    "📝 Caption",
    "🛠 Postni tuzatish",
    "📝 Nomni tuzatish",
    "🖼 Preview sozlash",
    "🎞 Nomsizni post qilish",
    "🎬 Kinoni sozlash",
    "📺 Serialni sozlash",
    "📣 Ijtimoiy tarmoq",
    "🔍 Kinolarni qidirish",
    "🔗 Set ssilka",
    "🧹 Reset ssilka",
    "🤖 Ko'rish havolasi",
    "❌ Ko'rish havolasini o'chirish",
    "🛡 Copyright yoqish",
    "🛡 Copyright o'chirish",
    "👤 Copyright ruxsatlari",
    "♻️ Serial replace",
    "➕ Serial davomiga qo'shish",
    "🧩 Fasllarga bo'lish",
    "🤖 Auto fasllar",
    "➕ Ijtimoiy tarmoq qo'shish",
    "➖ Ijtimoiy tarmoq uzish",
    "📋 Ijtimoiy tarmoqlar ro'yxati",
    # Caption submenu tugmalari SETTINGS_FLOW_TEXTS dan olib tashlandi
    # (ular caption_menu da ishlaydi, settings_menu ga tegishli emas)
}

REKLAMA_MENU_TEXTS = {
    "📌 Reklama add",
    "❌ Reklama remove",
    "✏️ Edit reklama",
    "🔛 Reklama on/off",
    "📋 Reklamalar ro'yxati",
    "🔗 Reklama biriktirish",
    "✂️ Reklamani uzish",
    "📄 Biriktirilganlar ro'yxati",
    "📊 Reklamalar statistikasi",
}

REKLAMA_STATE_ACTIONS = {
    "ad_add",
    "ad_remove",
    "ad_edit",
    "ad_attach",
    "ad_detach",
    "ad_global_toggle",
}




# ══════════════════════════════════════════════════════════════════════════════
# CAPTION EDITING — PATCH 2
# ══════════════════════════════════════════════════════════════════════════════

MOVIE_CAPTION_FIELDS = [
    ("quality",      "1.🖥 Sifat"),
    ("language",     "2.🌐 Til"),
    ("genre",        "3.🎭 Janr"),
    ("country",      "4.🏳️ Davlat"),
    ("year",         "5.📅 Yil"),
    ("description",  "6.📖 (Izoh)"),
]

SERIES_CAPTION_FIELDS = [
    ("quality",      "1.🖥 Sifat"),
    ("language",     "2.🌐 Til"),
    ("genre",        "3.🎭 Janr"),
    ("country",      "4.🏳️ Davlat"),
    ("year",         "5.📅 Yil"),
    ("description",  "6.📖 (Izoh)"),
]

POST_CAPTION_FIELDS = [
    ("language",     "1.🌐 Til: uzbek tilida"),
    ("genre",        "2.🎭 Janr"),
    ("year",         "3.📅 Yil"),
    ("country",      "4.🏳️ Davlat"),
    ("rating",       "5.⭐ Reyting"),
    ("description",  "6.📝 (Izoh)"),
]


def _fmt_field_val(v) -> str:
    if v is None or str(v).strip() in {"", "-", "None", "none"}:
        return "—"
    return str(v).strip()


def _build_current_values_text(fields: list, data: dict) -> str:
    lines = []
    for field_key, field_label in fields:
        val = _fmt_field_val(data.get(field_key))
        lines.append(f"{field_label}: {val}")
    return "\n".join(lines)


def _build_field_choice_prompt(fields: list) -> str:
    lines = [label for _, label in fields]
    lines.append("\nIltimos o'zgartirmoqchi bo'lgan caption raqamini yuboring")
    return "\n".join(lines)


def _parse_quality_input(val: str) -> str:
    v = val.strip().lower()
    mapping = {
        "4k": "4K", "2160": "4K", "2160p": "4K", "uhd": "4K",
        "1080": "1080p", "1080p": "1080p", "fhd": "1080p",
        "720": "720p", "720p": "720p", "hd": "720p",
        "480": "480p", "480p": "480p", "sd": "480p",
        "360": "360p", "360p": "360p",
    }
    if v in mapping:
        return mapping[v]
    if v.isdigit():
        return v + "p"
    return val.strip()


async def _get_movie_caption_data(code: str) -> Optional[Dict[str, Any]]:
    """movies jadvalidan kino caption ma'lumotlarini qaytaradi"""
    mv = await get_movie_db(code)
    if not mv:
        return None
    title, file_id, file_type, year, genre, quality, language, description, country, downloads = mv
    return {
        "title": title, "quality": quality, "language": language,
        "genre": genre, "country": country, "year": year,
        "description": description,
    }


async def _get_series_caption_data(code: str) -> Optional[Dict[str, Any]]:
    """series jadvalidan serial caption ma'lumotlarini qaytaradi"""
    meta = await get_series_meta(code)
    if not meta:
        return None
    title, language, description, created_at = meta
    genre = country = year = quality = None
    try:
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute(
                "SELECT genre, country, year, quality FROM series WHERE series_code = ?", (code,)
            )
            row = await cur.fetchone()
            if row:
                genre, country, year, quality = row
    except Exception:
        pass
    return {
        "title": title, "quality": quality, "language": language,
        "genre": genre, "country": country, "year": year,
        "description": description,
    }


async def handle_content_caption_editor(message: Message) -> bool:
    """
    Kino/serial captionini tuzatish (movies/series jadvali).
    Kanal posti TEGMAYDI.
    """
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False
    admin_id = message.from_user.id
    st = admin_states.get(admin_id) or {}
    if safe_text(st.get("action")) != "content_caption_editor":
        return False

    step = safe_text(st.get("step"))
    text = safe_text(message.text)

    if step == "wait_code":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "caption_menu", "step": "menu"}
            await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
            return True
        code = text.strip()
        mv_data = await _get_movie_caption_data(code)
        if mv_data:
            kind, data, fields = "movie", mv_data, MOVIE_CAPTION_FIELDS
        else:
            sr_data = await _get_series_caption_data(code)
            if sr_data:
                kind, data, fields = "series", sr_data, SERIES_CAPTION_FIELDS
            else:
                await safe_send(
                    admin_id,
                    f"❌ Kino yoki serial topilmadi: <code>{html.escape(code)}</code>",
                    reply_markup=admin_caption_menu_kb(),
                )
                return True
        title = _fmt_field_val(data.get("title"))
        kind_name = "Kino" if kind == "movie" else "Serial"
        vals_text = _build_current_values_text(fields, data)
        choice_text = _build_field_choice_prompt(fields)
        msg = (
            f"🎬 <b>{html.escape(title)}</b>\n"
            f"🔖 Kod: <code>{html.escape(code)}</code>  |  📁 {kind_name}\n\n"
            f"📄 Hozirgi caption ma'lumotlar:\n"
            f"<pre>{html.escape(vals_text)}</pre>\n"
            f"{'━'*28}\n"
            f"{html.escape(choice_text)}"
        )
        admin_states[admin_id] = {
            "action": "content_caption_editor", "step": "wait_field_choice",
            "code": code, "kind": kind, "fields": fields, "data": data,
        }
        await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
        return True

    if step == "wait_field_choice":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "content_caption_editor", "step": "wait_code"}
            await safe_send(admin_id, "captionini ozgartirmoqchi bo'lgan kino kodini yuboring:", reply_markup=admin_flow_kb())
            return True
        try:
            choice = int(text.strip())
        except ValueError:
            await safe_send(admin_id, "Raqam yuboring (1, 2, 3 ...)", reply_markup=admin_flow_kb())
            return True
        fields = st.get("fields") or MOVIE_CAPTION_FIELDS
        if choice < 1 or choice > len(fields):
            await safe_send(admin_id, f"1 dan {len(fields)} gacha raqam yuboring.", reply_markup=admin_flow_kb())
            return True
        field_key, field_label = fields[choice - 1]
        data = st.get("data") or {}
        cur_val = _fmt_field_val(data.get(field_key))
        PROMPTS = {
            "quality":     "Yangi sifatni yuboring (masalan: 1080, 720, 4K):",
            "language":    "Yangi tilni yuboring (masalan: O'zbek):",
            "genre":       "Yangi janrni yuboring:",
            "country":     "Yangi davlatni yuboring:",
            "year":        "Yangi yilni yuboring:",
            "description": "Yangi izohni yuboring (o'chirish uchun: -):",
        }
        admin_states[admin_id] = {
            **st, "step": "wait_new_value",
            "selected_field": field_key, "selected_label": field_label,
        }
        await safe_send(
            admin_id,
            f"📝 <b>{html.escape(field_label)}</b>\n"
            f"Hozirgi: <i>{html.escape(cur_val)}</i>\n\n"
            f"{PROMPTS.get(field_key, 'Yangi qiymat yuboring:')}",
            reply_markup=admin_flow_kb(),
        )
        return True

    if step == "wait_new_value":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            code = safe_text(st.get("code"))
            data = st.get("data") or {}
            fields = st.get("fields") or MOVIE_CAPTION_FIELDS
            vals_text = _build_current_values_text(fields, data)
            choice_text = _build_field_choice_prompt(fields)
            title = _fmt_field_val(data.get("title"))
            msg = (
                f"🎬 <b>{html.escape(title)}</b>\n"
                f"🔖 Kod: <code>{html.escape(code)}</code>\n\n"
                f"<pre>{html.escape(vals_text)}</pre>\n"
                f"{'━'*28}\n"
                f"{html.escape(choice_text)}"
            )
            admin_states[admin_id] = {**st, "step": "wait_field_choice"}
            await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
            return True

        code = safe_text(st.get("code"))
        kind = safe_text(st.get("kind"))
        field_key = safe_text(st.get("selected_field"))
        field_label = safe_text(st.get("selected_label"))
        data = dict(st.get("data") or {})

        new_val = text.strip() if text.strip() != "-" else None
        if new_val and field_key == "quality":
            new_val = _parse_quality_input(new_val)

        if kind == "movie":
            mv = await get_movie_db(code)
            if mv:
                title, file_id, file_type, year, genre, quality, language, description, country, downloads = mv
                kw = {
                    "title": title, "year": year, "genre": genre,
                    "quality": quality, "language": language,
                    "description": description, "country": country,
                }
                kw[field_key] = new_val
                await update_movie_meta_db(
                    code, kw["title"], kw["year"], kw["genre"],
                    kw["quality"], kw["language"], kw["description"], kw["country"],
                )
        else:
            meta = await get_series_meta(code)
            if meta:
                title, language, description, created_at = meta
                if field_key == "language":
                    language = new_val
                elif field_key == "description":
                    description = new_val
                elif field_key == "title":
                    title = new_val
                await update_series_meta_db(code, title, language, description)
                if field_key in {"genre", "country", "year", "quality"}:
                    try:
                        async with aiosqlite.connect(DB_FILE) as db:
                            await db.execute(
                                f"UPDATE series SET {field_key} = ? WHERE series_code = ?",
                                (new_val, code),
                            )
                            await db.commit()
                    except Exception:
                        pass
        data[field_key] = new_val

        fields = st.get("fields") or MOVIE_CAPTION_FIELDS
        vals_text = _build_current_values_text(fields, data)
        choice_text = _build_field_choice_prompt(fields)
        title_disp = _fmt_field_val(data.get("title"))
        admin_states[admin_id] = {
            "action": "content_caption_editor", "step": "wait_field_choice",
            "code": code, "kind": kind, "fields": fields, "data": data,
        }
        msg = (
            f"✅ <b>{html.escape(field_label)}</b> yangilandi!\n"
            f"🔖 Kod: <code>{html.escape(code)}</code>\n\n"
            f"<pre>{html.escape(vals_text)}</pre>\n"
            f"{'━'*28}\n"
            f"{html.escape(choice_text)}"
        )
        await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
        return True

    return False


async def handle_post_caption_editor(message: Message) -> bool:
    """
    Post captionini tuzatish (publish_posts + kanal).
    Kino/serial user captioni TEGMAYDI.
    """
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False
    admin_id = message.from_user.id
    st = admin_states.get(admin_id) or {}
    if safe_text(st.get("action")) != "post_caption_editor":
        return False

    step = safe_text(st.get("step"))
    text = safe_text(message.text)

    if step == "wait_code":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "caption_menu", "step": "menu"}
            await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
            return True
        code = text.strip()
        post_data = None
        try:
            post = await get_publish_post(code)
            if post:
                post_data = {
                    "kind": post[0],
                    "caption": safe_text(post[10]) if len(post) > 10 else None,
                    "channel_id": post[7] if len(post) > 7 else None,
                    "message_id": post[8] if len(post) > 8 else None,
                    "poster_url": post[9] if len(post) > 9 else None,
                }
        except Exception:
            pass
        mv = await get_movie_db(code)
        meta = None if mv else await get_series_meta(code)
        if not mv and not meta:
            await safe_send(
                admin_id,
                f"❌ Bunday kod topilmadi: <code>{html.escape(code)}</code>",
                reply_markup=admin_caption_menu_kb(),
            )
            return True
        kind = "movie" if mv else "series"
        if not post_data:
            post_data = {"kind": kind, "caption": None, "channel_id": None, "message_id": None, "poster_url": None}

        if kind == "movie" and mv:
            title, _, _, year, genre, quality, language, description, country, _ = mv
            extract = {
                "language": language, "genre": genre, "year": year,
                "country": country, "description": description, "rating": None,
            }
        else:
            if meta:
                title, language, description, _ = meta
                extract = {"language": language, "description": description, "genre": None, "country": None, "year": None, "rating": None}
                try:
                    async with aiosqlite.connect(DB_FILE) as db:
                        cur = await db.execute(
                            "SELECT genre, country, year FROM series WHERE series_code = ?", (code,)
                        )
                        row = await cur.fetchone()
                        if row:
                            extract["genre"] = row[0]
                            extract["country"] = row[1]
                            extract["year"] = row[2]
                except Exception:
                    pass
            else:
                extract = {}

        fields = POST_CAPTION_FIELDS
        vals_text = _build_current_values_text(fields, extract)
        choice_text = _build_field_choice_prompt(fields)
        msg = (
            f"🔖 Kod: <code>{html.escape(code)}</code>  |  📁 {'Kino' if kind == 'movie' else 'Serial'}\n\n"
            f"📄 Hozirgi post caption ma'lumotlari:\n"
            f"<pre>{html.escape(vals_text)}</pre>\n"
            f"{'━'*28}\n"
            f"{html.escape(choice_text)}"
        )
        admin_states[admin_id] = {
            "action": "post_caption_editor", "step": "wait_field_choice",
            "code": code, "kind": kind, "fields": fields, "data": extract,
            "channel_id": post_data.get("channel_id"),
            "message_id": post_data.get("message_id"),
            "poster_url": post_data.get("poster_url"),
        }
        await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
        return True

    if step == "wait_field_choice":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "post_caption_editor", "step": "wait_code"}
            await safe_send(admin_id, "Post kodini yuboring.", reply_markup=admin_flow_kb())
            return True
        try:
            choice = int(text.strip())
        except ValueError:
            await safe_send(admin_id, "Raqam yuboring (1, 2, 3 ...)", reply_markup=admin_flow_kb())
            return True
        fields = st.get("fields") or POST_CAPTION_FIELDS
        if choice < 1 or choice > len(fields):
            await safe_send(admin_id, f"1 dan {len(fields)} gacha raqam yuboring.", reply_markup=admin_flow_kb())
            return True
        field_key, field_label = fields[choice - 1]
        data = st.get("data") or {}
        cur_val = _fmt_field_val(data.get(field_key))
        PROMPTS = {
            "language":    "Yangi tilni yuboring (masalan: O'zbek tilida):",
            "genre":       "Yangi janrni yuboring:",
            "year":        "Yangi yilni yuboring:",
            "country":     "Yangi davlatni yuboring:",
            "rating":      "Yangi reytingni yuboring (masalan: 8.2/10):",
            "description": "Yangi izohni yuboring (o'chirish uchun: -):",
        }
        admin_states[admin_id] = {
            **st, "step": "wait_new_value",
            "selected_field": field_key, "selected_label": field_label,
        }
        await safe_send(
            admin_id,
            f"📝 <b>{html.escape(field_label)}</b>\n"
            f"Hozirgi: <i>{html.escape(cur_val)}</i>\n\n"
            f"{PROMPTS.get(field_key, 'Yangi qiymat yuboring:')}",
            reply_markup=admin_flow_kb(),
        )
        return True

    if step == "wait_new_value":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            code = safe_text(st.get("code"))
            data = st.get("data") or {}
            fields = st.get("fields") or POST_CAPTION_FIELDS
            vals_text = _build_current_values_text(fields, data)
            choice_text = _build_field_choice_prompt(fields)
            msg = (
                f"🔖 Kod: <code>{html.escape(code)}</code>\n\n"
                f"<pre>{html.escape(vals_text)}</pre>\n"
                f"{'━'*28}\n"
                f"{html.escape(choice_text)}"
            )
            admin_states[admin_id] = {**st, "step": "wait_field_choice"}
            await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
            return True

        code = safe_text(st.get("code"))
        kind = safe_text(st.get("kind"))
        field_key = safe_text(st.get("selected_field"))
        field_label = safe_text(st.get("selected_label"))
        data = dict(st.get("data") or {})
        channel_id = st.get("channel_id")
        message_id = st.get("message_id")
        poster_url = st.get("poster_url")

        new_val = text.strip() if text.strip() != "-" else None
        data[field_key] = new_val

        await _update_post_caption_in_channel(
            code=code, kind=kind, data=data,
            channel_id=channel_id, message_id=message_id, poster_url=poster_url,
        )

        fields = st.get("fields") or POST_CAPTION_FIELDS
        vals_text = _build_current_values_text(fields, data)
        choice_text = _build_field_choice_prompt(fields)
        admin_states[admin_id] = {
            "action": "post_caption_editor", "step": "wait_field_choice",
            "code": code, "kind": kind, "fields": fields, "data": data,
            "channel_id": channel_id, "message_id": message_id, "poster_url": poster_url,
        }
        msg = (
            f"✅ <b>{html.escape(field_label)}</b> yangilandi!\n"
            f"🔖 Kod: <code>{html.escape(code)}</code>\n\n"
            f"<pre>{html.escape(vals_text)}</pre>\n"
            f"{'━'*28}\n"
            f"{html.escape(choice_text)}"
        )
        await safe_send(admin_id, msg, reply_markup=admin_flow_kb())
        return True

    return False


async def _update_post_caption_in_channel(
    code: str, kind: str, data: dict,
    channel_id, message_id, poster_url,
) -> None:
    """Kanal postidagi captionni yangilaydi (faqat kanal posti!)"""
    try:
        title = None
        if kind == "movie":
            mv = await get_movie_db(code)
            if mv:
                title = mv[0]
        else:
            meta = await get_series_meta(code)
            if meta:
                title = meta[0]
        title = safe_text(title) or code
        language = safe_text(data.get("language") or "O'zbek tilida")
        genre = safe_text(data.get("genre") or "")
        year = safe_text(data.get("year") or "")
        country = safe_text(data.get("country") or "")
        rating = safe_text(data.get("rating") or "")
        description = safe_text(data.get("description") or "")

        icon = "🎬" if kind == "movie" else "📺"
        parts = [f"{icon} <b>{html.escape(title)}</b>"]
        parts.append(f"🌐 <b>Til:</b> {html.escape(language)}")
        if genre:    parts.append(f"🎭 <b>Janr:</b> {html.escape(genre)}")
        if year:     parts.append(f"📅 <b>Yil:</b> {html.escape(year)}")
        if country:  parts.append(f"🏳️ <b>Davlat:</b> {html.escape(country)}")
        if rating:   parts.append(f"⭐ <b>Reyting:</b> {html.escape(rating)}")
        if description:
            parts.append("")
            parts.append(f"📝 <i>{html.escape(description)}</i>")
        parts.append("")
        parts.append(f"🔖 <b>Kod:</b> <code>{html.escape(code)}</code>")
        parts.append("👇 <b>Ko'rish uchun tugmani bosing</b>")
        new_caption = "\n".join(parts)

        if channel_id and message_id:
            try:
                kb = build_public_inline_kb(kind, code)
                if poster_url:
                    await bot.edit_message_caption(
                        chat_id=channel_id, message_id=int(message_id),
                        caption=new_caption, parse_mode="HTML", reply_markup=kb,
                    )
                else:
                    await bot.edit_message_text(
                        chat_id=channel_id, message_id=int(message_id),
                        text=new_caption, parse_mode="HTML",
                        reply_markup=kb, disable_web_page_preview=True,
                    )
            except Exception as e:
                logger.warning("Post caption edit xatolik: %s", e)

        try:
            await update_publish_post_status(code, caption=new_caption)
        except Exception:
            pass
    except Exception as exc:
        logger.exception("_update_post_caption_in_channel xatosi: %s", exc)


async def handle_admin_dedicated_state_router(message: Message) -> bool:
    """Route stateful admin flows that are most likely to be swallowed by generic fallbacks.

    Returns True when the message was handled here.
    """
    if not message.from_user or not await is_admin_user(message.from_user.id):
        return False

    admin_id = message.from_user.id
    st = admin_states.get(admin_id)
    if not st:
        return False

    if await handle_admin_reklama_state(message):
        return True

    text = safe_text(message.text)
    action = safe_text(st.get("action"))
    step = safe_text(st.get("step"))

    # Copyright oqimida menyu tugmalari kod deb o'qilib ketmasligi kerak.
    if action in {"copyright_allow_add", "copyright_allow_remove", "content_exempt_add", "content_exempt_remove", "content_exempt_status"}:
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return True
        if text in {"👤 Copyright ruxsatlari", "➕ Ruxsat berish", "➖ Ruxsatni olish", "📄 Ro'yxat", "🔓 Istisno qo'shish", "🔒 Istisno o'chirish", "📋 Istisnolar ro'yxati", "🔍 Kontent holati"}:
            admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
            if await handle_admin_copyright_menu(message):
                return True
            return True

    # Admin management flow
    if action == "admin_add" and step == "wait_id":
        uid = _safe_int(text)
        if not uid:
            await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_admin_kb())
            return True
        if uid == int(ADMIN_ID):
            admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
            await safe_send(admin_id, "Master adminni o'zgartirib bo'lmaydi.", reply_markup=build_admin_admin_kb())
            return True
        added = await add_admin_db(uid, added_by=admin_id)
        admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
        if added:
            await safe_send(admin_id, f"✅ Admin qo'shildi: {uid}", reply_markup=build_admin_admin_kb())
        else:
            await safe_send(admin_id, f"ℹ️ Bu admin oldinroq mavjud edi: {uid}", reply_markup=build_admin_admin_kb())
        return True

    if action == "admin_remove" and step == "wait_id":
        uid = _safe_int(text)
        if not uid:
            await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_admin_kb())
            return True
        if uid == int(ADMIN_ID):
            admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
            await safe_send(admin_id, "Master adminni o'chirib bo'lmaydi.", reply_markup=build_admin_admin_kb())
            return True
        removed = await remove_admin_db(uid)
        admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
        if removed:
            await safe_send(admin_id, f"✅ Admin uzildi: {uid}", reply_markup=build_admin_admin_kb())
        else:
            await safe_send(admin_id, f"ℹ️ Bunday admin topilmadi: {uid}", reply_markup=build_admin_admin_kb())
        return True

    # tmdb_rename: admin yangi nom yuborganda sessiyani yangilaydi
    if action == "tmdb_rename" and step == "wait_title":
        if text in {"❌ Cancel", "/cancel"}:
            sid = safe_text(st.get("session_id"))
            if sid:
                _tmdb_clear_session(sid)
            admin_states.pop(admin_id, None)
            await reset_to_main_admin(admin_id)
            return True

        new_title = safe_text(text)
        if not new_title:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin. Yangi nomni yuboring:", reply_markup=admin_flow_kb())
            return True

        sid = safe_text(st.get("session_id"))
        if not sid:
            admin_states.pop(admin_id, None)
            await reset_to_main_admin(admin_id)
            return True

        session = _tmdb_get_session(sid)
        if not session:
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "Sessiya tugagan. Qaytadan boshlang.", reply_markup=admin_main_kb())
            return True

        old_title = safe_text(session.get("source_title"))
        session["source_title"] = new_title
        session["stage"] = "choice"
        session.pop("candidates", None)
        _tmdb_store_session(sid, session)

        admin_states[admin_id] = {
            "action": session.get("action") + "_tmdb" if not str(session.get("action", "")).endswith("_tmdb") else session.get("action"),
            "step": "choice",
            "session_id": sid,
        }

        text_to_send, kb = await _tmdb_render_choice_message(session)
        # Xabarni yangilangan nom bilan yuboramiz
        updated_text = (
            f"✏️ Nom yangilandi: «{old_title}» → «{new_title}»\n\n" + text_to_send
        )
        await safe_send(admin_id, updated_text, reply_markup=kb)
        return True

    # Caption editor flow — yangi handlerlar
    if action == "content_caption_editor":
        if await handle_content_caption_editor(message):
            return True
        return False

    if action == "post_caption_editor":
        if await handle_post_caption_editor(message):
            return True
        return False

    if action in {"post_caption_editor_OLD_DISABLED", "content_caption_editor_OLD_DISABLED"}:
        mode = action.replace("_caption_editor", "")

        if step == "wait_code":
            code = safe_text(text)
            post = await get_publish_post(code)
            if not post:
                await safe_send(admin_id, "Bunday post topilmadi.", reply_markup=admin_caption_menu_kb())
                admin_states.pop(admin_id, None)
                return True

            kind = safe_text(post[0])
            if kind not in {"movie", "series"}:
                await safe_send(admin_id, "Bu post turi hozircha qo'llab-quvvatlanmaydi.", reply_markup=admin_caption_menu_kb())
                admin_states.pop(admin_id, None)
                return True

            current_caption = safe_text(post[10])
            plan = build_caption_editor_plan(kind)
            if not plan:
                await safe_send(admin_id, "Caption maydonlari topilmadi.", reply_markup=admin_caption_menu_kb())
                admin_states.pop(admin_id, None)
                return True

            admin_states[admin_id] = {
                "action": action,
                "step": "wait_field",
                "code": code,
                "kind": kind,
                "index": 0,
                "plan": plan,
                "data": {},
                "current_caption": current_caption,
            }
            await safe_send(
                admin_id,
                build_caption_editor_status_text(kind, code, current_caption, mode)
                + f"\n\n{plan[0][1]} yuboring.",
                reply_markup=admin_flow_kb(),
            )
            return True

        if step == "wait_field":
            code = safe_text(st.get("code"))
            kind = safe_text(st.get("kind"))
            plan = st.get("plan") or build_caption_editor_plan(kind)
            index = int(st.get("index") or 0)

            if index < 0 or index >= len(plan):
                admin_states.pop(admin_id, None)
                await safe_send(admin_id, "Caption holati buzildi.", reply_markup=admin_caption_menu_kb())
                return True

            value = safe_text(text)
            if not value:
                await safe_send(admin_id, f"{plan[index][1]} bo'sh bo'lmasin. Qayta yuboring.", reply_markup=admin_flow_kb())
                return True

            data = st.get("data") or {}
            field_key = plan[index][0]
            data[field_key] = value
            index += 1
            if index >= len(plan):
                ok = await finalize_caption_editor(mode, kind, code, data)
                admin_states.pop(admin_id, None)
                if ok:
                    await safe_send(admin_id, f"✅ Caption yangilandi.\nKod: {code}", reply_markup=admin_settings_kb())
                else:
                    await safe_send(admin_id, "Captionni yangilashda xatolik bo'ldi.", reply_markup=admin_settings_kb())
                return True

            admin_states[admin_id].update({"index": index, "data": data})
            await safe_send(admin_id, f"{plan[index][1]} yuboring.", reply_markup=admin_flow_kb())
            return True

    # Social menu flow
    if action == "social_menu" and step == "menu":
        if text == "➕ Ijtimoiy tarmoq qo'shish":
            admin_states[admin_id] = {"action": "social_add", "step": "wait_link"}
            await safe_send(admin_id, "Ijtimoiy tarmoq profil havolasini yuboring.", reply_markup=admin_flow_kb())
            return True
        if text == "➖ Ijtimoiy tarmoq uzish":
            admin_states[admin_id] = {"action": "social_remove", "step": "wait_link"}
            await safe_send(admin_id, "O'chirish uchun ijtimoiy tarmoq havolasini yuboring.", reply_markup=admin_flow_kb())
            return True
        if text == "📋 Ijtimoiy tarmoqlar ro'yxati":
            rows = await list_social_networks_db()
            if not rows:
                await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati bo'sh.", reply_markup=admin_social_menu_kb())
                return True
            lines = [f"{i+1}. {link} | {added_at or '-'}" for i, (link, added_at) in enumerate(rows)]
            await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati:\n\n" + "\n".join(lines), reply_markup=admin_social_menu_kb())
            return True
        await safe_send(admin_id, "Ijtimoiy tarmoq menyusi.", reply_markup=admin_social_menu_kb())
        return True

    if action in {"social_add", "social_remove"} and step == "wait_link":
        link = safe_text(text)
        if not link:
            await safe_send(admin_id, "Link bo'sh bo'lmasin.", reply_markup=admin_social_menu_kb())
            return True
        if action == "social_add":
            added = await add_social_network_db(link)
            admin_states[admin_id] = {"action": "social_menu", "step": "menu"}
            if added:
                await safe_send(admin_id, "✅ Ijtimoiy tarmoq qo'shildi.", reply_markup=admin_social_menu_kb())
            else:
                await safe_send(admin_id, "Bu ijtimoiy tarmoq oldinroq qo'shilgan yoki link noto'g'ri.", reply_markup=admin_social_menu_kb())
            return True
        removed = await remove_social_network_db(link)
        admin_states[admin_id] = {"action": "social_menu", "step": "menu"}
        if removed:
            await safe_send(admin_id, "✅ Ijtimoiy tarmoq o'chirildi.", reply_markup=admin_social_menu_kb())
        else:
            await safe_send(admin_id, "Bunday ijtimoiy tarmoq topilmadi.", reply_markup=admin_social_menu_kb())
        return True

    if action == "search_link_menu" and step == "menu":
        if text in {"➕ Qidirish havolasini qo'shish", "♻️ Qidirish havolasini almashtirish"}:
            admin_states[admin_id] = {"action": "set_search_link", "step": "wait_link"}
            await safe_send(admin_id, "Qidirish havolasini yuboring.", reply_markup=admin_cancel_kb())
            return True
        if text == "🧹 Qidirish havolasini o'chirish":
            await settings_set("search_link", "")
            settings_cache["search_link"] = ""
            await safe_send(admin_id, "✅ Qidirish havolasi o'chirildi.", reply_markup=admin_search_menu_kb())
            return True
        if text == "📋 Qidirish holati":
            current = safe_text(await settings_get("search_link")) or "O'rnatilmagan"
            await safe_send(admin_id, f"🔍 Joriy qidirish havolasi:\n<code>{html.escape(current)}</code>", reply_markup=admin_search_menu_kb())
            return True
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
            await safe_send(admin_id, "Sozlash menyusi.", reply_markup=admin_settings_kb())
            return True
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return True
        await safe_send(admin_id, "Qidirish havolasi menyusi.", reply_markup=admin_search_menu_kb())
        return True

    if action == "set_search_link" and step == "wait_link":
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "search_link_menu", "step": "menu"}
            await safe_send(admin_id, "Qidirish havolasi menyusi.", reply_markup=admin_search_menu_kb())
            return True
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return True
        link = safe_text(text)
        if not link:
            await safe_send(admin_id, "Havola bo'sh bo'lmasin.", reply_markup=admin_search_menu_kb())
            return True
        normalized = normalize_button_url(link)
        if not normalized:
            await safe_send(admin_id, "Havola noto'g'ri.", reply_markup=admin_search_menu_kb())
            return True
        await settings_set("search_link", normalized)
        settings_cache["search_link"] = normalized
        admin_states[admin_id] = {"action": "search_link_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Qidirish havolasi saqlandi:\n<code>{html.escape(normalized)}</code>", reply_markup=admin_search_menu_kb())
        return True

    if action == "safety_menu" and step == "menu":
        if text == "🔛 Himoyani yoqish" or text.startswith("🔛 Himoyani yoqish"):
            await settings_set("content_hide_enabled", "1")
            settings_cache["content_hide_enabled"] = "1"
            await safe_send(admin_id, "✅ Havfsizlik yoqildi.", reply_markup=admin_safety_menu_kb())
            return True
        if text == "🔘 Himoyani o'chirish":
            await settings_set("content_hide_enabled", "0")
            settings_cache["content_hide_enabled"] = "0"
            await safe_send(admin_id, "✅ Havfsizlik o'chirildi.", reply_markup=admin_safety_menu_kb())
            return True
        if text == "⏱ Vaqtni sozlash" or text.startswith("⏱ Vaqtni sozlash"):
            admin_states[admin_id] = {"action": "set_content_hide_hours", "step": "wait_hours"}
            await safe_send(admin_id, "Necha soatdan keyin avtomatik yashirilsin? 1-168 oralig'ida son yuboring.", reply_markup=admin_cancel_kb())
            return True
        if text == "📋 Himoya holati":
            current = "ON" if content_hide_is_enabled() else "OFF"
            hours = content_hide_hours()
            await safe_send(admin_id, f"🛡 Havfsizlik holati:\n• Holat: <b>{current}</b>\n• Soat: <b>{hours}</b>", reply_markup=admin_safety_menu_kb())
            return True
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
            await safe_send(admin_id, "Sozlash menyusi.", reply_markup=admin_settings_kb())
            return True
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return True
        await safe_send(admin_id, "Havfsizlik menyusi.", reply_markup=admin_safety_menu_kb())
        return True

    if action == "set_content_hide_hours" and step == "wait_hours":
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "safety_menu", "step": "menu"}
            await safe_send(admin_id, "Havfsizlik menyusi.", reply_markup=admin_safety_menu_kb())
            return True
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return True
        try:
            hours = int(text)
        except Exception:
            await safe_send(admin_id, "Faqat son yuboring. Masalan: 3", reply_markup=admin_cancel_kb())
            return True
        if hours < 1 or hours > 168:
            await safe_send(admin_id, "1 dan 168 gacha bo'lgan son yuboring.", reply_markup=admin_cancel_kb())
            return True
        await settings_set("content_hide_hours", str(hours))
        settings_cache["content_hide_hours"] = str(hours)
        admin_states[admin_id] = {"action": "safety_menu", "step": "menu"}
        await safe_send(admin_id, f"✅ Yangi vaqt saqlandi: {hours} soat", reply_markup=admin_safety_menu_kb())
        return True

    if action == "users_menu" and step == "menu":
        try:
            if text == "Foydalanuvchilar royxati":
                async with aiosqlite.connect(DB_FILE) as db:
                    cur = await db.execute("SELECT COUNT(*) FROM users")
                    total = int((await cur.fetchone())[0] or 0)
                    cur2 = await db.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 200")
                    rows = await cur2.fetchall()
                sample = "\n".join(str(r[0]) for r in rows) if rows else "Topilmadi."
                msg = (
                    f"Foydalanuvchilar soni: {total}\n\n"
                    f"Birinchi ID lar:\n{sample}"
                )
                await safe_send(admin_id, msg, reply_markup=admin_users_kb())
                return True

            if text == "foydalanuvchini Bloklash":
                admin_states[admin_id] = {"action": "user_block", "step": "wait_input"}
                await safe_send(
                    admin_id,
                    "Bloklash uchun yozing: <code>user_id 1d</code> yoki <code>user_id 2h</code> yoki <code>user_id 30m</code>\n\nMasalan: <code>123456789 1d</code>",
                    reply_markup=admin_flow_kb(),
                    parse_mode="HTML",
                )
                return True

            if text == "foydalanuvchini blokdan chiqarish":
                admin_states[admin_id] = {"action": "user_unblock", "step": "wait_id"}
                await safe_send(admin_id, "Blokdan chiqarish uchun user_id yuboring:", reply_markup=admin_flow_kb())
                return True

            if text == "bloklanganlar royxati":
                rows = await list_blocked_users_db()
                if not rows:
                    await safe_send(admin_id, "Bloklangan user topilmadi.", reply_markup=admin_users_kb())
                    return True
                lines = ["⛔ Bloklanganlar ro'yxati:", ""]
                for i, row in enumerate(rows[:50], start=1):
                    user_id, blocked_until, blocked_by, reason, blocked_at, username, first_name, total_messages, last_seen = row
                    until = safe_text(blocked_until) or "doimiy"
                    name = safe_text(username) or safe_text(first_name) or "-"
                    lines.append(f"{i}. {user_id} | {name} | {until} | {safe_text(reason) or '-'}")
                await safe_send(admin_id, "\n".join(lines), reply_markup=admin_users_kb())
                return True

            if text == "foydalanuvchini topish":
                admin_states[admin_id] = {"action": "user_search", "step": "wait_id"}
                await safe_send(admin_id, "Topish uchun user_id yuboring:", reply_markup=admin_flow_kb())
                return True

            if text == "Foydalanuvchilar statikasi":
                rows = await get_top_users_db(limit=50)
                if not rows:
                    await safe_send(admin_id, "Statistika uchun foydalanuvchi topilmadi.", reply_markup=admin_users_kb())
                    return True
                lines = [
                    "📊 Foydalanuvchilar statikasi (Top 50):",
                    "",
                    "№  ID         | Kino | Serial | Reklama | Click | Xabar",
                    "── ───────────┼──────┼────────┼────────┼───────┼──────",
                ]
                for idx, row in enumerate(rows, start=1):
                    user_id, username, first_name, movie_sends, series_sends, ad_views, ad_clicks, total_messages, last_seen = row
                    lines.append(
                        f"{idx:>2}. {str(user_id)[:10].ljust(10)} | {int(movie_sends or 0):>4} | {int(series_sends or 0):>6} | {int(ad_views or 0):>6} | {int(ad_clicks or 0):>5} | {int(total_messages or 0):>5}"
                    )
                text_out = "<pre>" + html.escape("\n".join(lines)) + "</pre>"
                await safe_send(admin_id, text_out, reply_markup=admin_users_kb(), parse_mode="HTML")
                return True


            if text in {"↩️ Orqaga", "❌ Cancel"}:
                await reset_to_main_admin(admin_id)
                return True

            await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
            return True
        except Exception as exc:
            log_error("users_menu handler xatosi", exc=exc, user_id=admin_id, text=text)
            await safe_send(admin_id, "⚠️ Foydalanuvchilar menyusida xatolik yuz berdi.", reply_markup=admin_users_kb())
            return True

    if action == "user_block" and step == "wait_input":
        try:
            if text in {"↩️ Orqaga", "❌ Cancel"}:
                admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
                await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
                return True

            uid, duration, reason = _parse_block_request(text)
            if uid is None or duration is None:
                await safe_send(admin_id, "Format xato. Masalan: <code>123456789 1d</code>", reply_markup=admin_flow_kb(), parse_mode="HTML")
                return True

            await add_user_db(uid)
            until = await block_user_db(uid, duration, admin_id, reason=reason)
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}

            if until is None and parse_block_duration(duration) is None:
                until_text = "doimiy"
            else:
                until_text = until.strftime("%Y-%m-%d %H:%M") if until else "doimiy"

            try:
                await safe_send(uid, f"⛔ Siz bloklangansiz. Muddat: {until_text}")
            except Exception:
                pass

            await safe_send(admin_id, f"✅ User bloklandi: {uid}\nMuddat: {until_text}", reply_markup=admin_users_kb())
            return True
        except Exception as exc:
            log_error("user_block handler xatosi", exc=exc, user_id=admin_id, text=text)
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
            await safe_send(admin_id, "⚠️ Foydalanuvchini bloklashda xatolik yuz berdi.", reply_markup=admin_users_kb())
            return True

    if action == "user_unblock" and step == "wait_id":
        try:
            if text in {"↩️ Orqaga", "❌ Cancel"}:
                admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
                await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
                return True

            uid = _safe_int(text)
            if not uid:
                await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_flow_kb())
                return True

            await add_user_db(uid)
            removed = await unblock_user_db(uid)
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}

            try:
                await safe_send(uid, "✅ Sizning blockingiz olib tashlandi.")
            except Exception:
                pass

            await safe_send(admin_id, f"✅ Blokdan chiqarildi: {uid}" if removed else f"ℹ️ Blok topilmadi: {uid}", reply_markup=admin_users_kb())
            return True
        except Exception as exc:
            log_error("user_unblock handler xatosi", exc=exc, user_id=admin_id, text=text)
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
            await safe_send(admin_id, "⚠️ Blokdan chiqarishda xatolik yuz berdi.", reply_markup=admin_users_kb())
            return True

    if action == "user_search" and step == "wait_id":
        try:
            if text in {"↩️ Orqaga", "❌ Cancel"}:
                admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
                await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
                return True

            uid = _safe_int(text)
            if not uid:
                await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_flow_kb())
                return True

            await add_user_db(uid)
            profile = await get_user_profile_db(uid)
            if not profile:
                await safe_send(admin_id, f"Topilmadi: {uid}", reply_markup=admin_users_kb())
                admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
                return True

            user_id, username, first_name, subscribed, last_validated_at, total_messages, last_seen_at, movie_sends, series_sends, ad_views, ad_clicks, blocked_until, reason = profile
            username_line = f"@{safe_text(username)}" if safe_text(username) else "-"
            subscribed_line = "ha" if int(subscribed or 0) else "yo'q"
            out = (
                "🔎 <b>Foydalanuvchi ma'lumoti</b>\n\n"
                f"ID: <code>{user_id}</code>\n"
                f"Username: {username_line}\n"
                f"Ism: {safe_text(first_name) or '-'}\n"
                f"A'zolik: {subscribed_line}\n"
                f"Kino: {int(movie_sends or 0)}\n"
                f"Serial: {int(series_sends or 0)}\n"
                f"Reklama: {int(ad_views or 0)}\n"
                f"Click: {int(ad_clicks or 0)}\n"
                f"Xabarlar: {int(total_messages or 0)}\n"
                f"Blok: {safe_text(blocked_until) or '-'}\n"
                f"Oxirgi faollik: {safe_text(last_seen_at) or '-'}\n"
                f"Sabab: {safe_text(reason) or '-'}"
            )
            await safe_send(admin_id, out, reply_markup=admin_users_kb(), parse_mode="HTML")
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
            return True
        except Exception as exc:
            log_error("user_search handler xatosi", exc=exc, user_id=admin_id, text=text)
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
            await safe_send(admin_id, "⚠️ Foydalanuvchini topishda xatolik yuz berdi.", reply_markup=admin_users_kb())
            return True
    # Caption/social menu openers
    if text == "📝 Captionlarni tuzatish" or text == "📝 Caption":
        admin_states[admin_id] = {"action": "caption_menu", "step": "menu"}
        await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
        return True

    if action == "caption_menu" and step == "menu":
        if text == "🛠 Post captionini tuzatish":
            admin_states[admin_id] = {"action": "post_caption_editor", "step": "wait_code"}
            await safe_send(admin_id, "Post kodi yuboring.", reply_markup=admin_flow_kb())
            return True
        if text == "🎬 Kino/serial captionini tuzatish":
            admin_states[admin_id] = {"action": "content_caption_editor", "step": "wait_code"}
            await safe_send(admin_id, "Kino yoki serial kodini yuboring.", reply_markup=admin_flow_kb())
            return True
        await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
        return True

    if text == "📣 Ijtimoiy tarmoq":
        admin_states[admin_id] = {"action": "social_menu", "step": "menu"}
        await safe_send(admin_id, "Ijtimoiy tarmoq menyusi.", reply_markup=admin_social_menu_kb())
        return True

    # Premium payment flow diagnostics are already handled elsewhere.
    return False


async def handle_admin_text(message: Message):
    log_handler("handle_admin_text", user_id=message.from_user.id if message.from_user else 0, data=safe_text(message.text))
    admin_id = message.from_user.id
    text = safe_text(message.text)
    st = admin_states.get(admin_id)

    # Broadcast oqimi: tugmali xabar, auto/manual va oddiy broadcast.
    if st and safe_text(st.get("action")) == "broadcast":
        step = safe_text(st.get("step"))
        if text == "❌ Cancel":
            await reset_to_main_admin(admin_id)
            return
        if text == "↩️ Orqaga":
            admin_states[admin_id] = {"action": "broadcast", "step": "ask_buttons"}
            await safe_send(admin_id, "Tugmali xabar yubormoqchimisiz? ha / yoq", reply_markup=admin_yes_no_kb())
            return

        if step == "ask_buttons":
            if text.lower() in {"ha", "yoq", "yo'q", "no", "yes", "ok"}:
                if text.lower() in {"ha", "yes", "ok"}:
                    admin_states[admin_id] = {
                        "action": "broadcast",
                        "step": "collect_content",
                        "with_buttons": True,
                        "buttons": [],
                    }
                    await safe_send(
                        admin_id,
                        "Xabar, media yoki forward yuboring. Keyin tugmalarni qo'shamiz.",
                        reply_markup=admin_flow_kb(),
                    )
                else:
                    admin_states[admin_id] = {
                        "action": "broadcast",
                        "step": "collect_content",
                        "with_buttons": False,
                    }
                    await safe_send(
                        admin_id,
                        "Broadcast uchun xabar, media yoki forward yuboring.",
                        reply_markup=admin_flow_kb(),
                    )
                return
            await safe_send(admin_id, "ha yoki yoq tugmasini bosing.", reply_markup=admin_yes_no_kb())
            return

        if step == "collect_content":
            source_chat_id = int(message.chat.id)
            source_message_id = int(message.message_id)
            if st.get("with_buttons"):
                admin_states[admin_id] = {
                    "action": "broadcast",
                    "step": "choose_mode",
                    "with_buttons": True,
                    "source_chat_id": source_chat_id,
                    "source_message_id": source_message_id,
                    "buttons": [],
                    "mode": None,
                }
                await safe_send(
                    admin_id,
                    "Tugmalarni qay tariqa qo'shishni tanlang.",
                    reply_markup=admin_mode_kb(),
                )
                return

            admin_states.pop(admin_id, None)
            result = await broadcast_to_users(source_chat_id, source_message_id, reply_markup=None, payload=st.get("source_payload"))
            await safe_send(
                admin_id,
                f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
                reply_markup=admin_main_kb(),
            )
            return

        if step == "choose_mode":
            if text.lower() == "auto":
                admin_states[admin_id] = {
                    **st,
                    "step": "auto_collecting",
                    "mode": "auto",
                    "buttons": [],
                }
                await safe_send(
                    admin_id,
                    "Auto rejim: link yuboring. Bot ularni platforma nomi bilan tugmaga aylantiradi.\nTugatgach 'Tugatdim ✅' ni bosing.",
                    reply_markup=admin_button_flow_kb(),
                )
                return
            if text.lower() == "manual":
                admin_states[admin_id] = {
                    **st,
                    "step": "manual_wait_button_name",
                    "mode": "manual",
                    "buttons": [],
                    "pending_name": None,
                }
                await safe_send(
                    admin_id,
                    "Manual rejim: avval tugma nomini yuboring.",
                    reply_markup=admin_button_flow_kb(),
                )
                return
            await safe_send(admin_id, "Auto yoki Manual tanlang.", reply_markup=admin_mode_kb())
            return

        if step == "auto_collecting":
            if text == "Tugatdim ✅":
                buttons = st.get("buttons") or []
                reply_markup = build_inline_buttons_markup(buttons)
                source_chat_id = int(st.get("source_chat_id") or 0)
                source_message_id = int(st.get("source_message_id") or 0)
                admin_states.pop(admin_id, None)
                result = await broadcast_to_users(source_chat_id, source_message_id, reply_markup=reply_markup, payload=st.get("source_payload"))
                await safe_send(
                    admin_id,
                    f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
                    reply_markup=admin_main_kb(),
                )
                return
            url = normalize_button_url(text)
            if not url:
                await safe_send(admin_id, "Link yuboring yoki 'Tugatdim ✅' bosing.", reply_markup=admin_button_flow_kb())
                return
            label = infer_auto_button_label(url)
            buttons = list(st.get("buttons") or [])
            buttons.append((label, url))
            admin_states[admin_id] = {**st, "buttons": buttons, "step": "finish"}
            await safe_send(
                admin_id,
                f"✅ Qabul qilindi: {label}\nYana link yuboring yoki tugatish tugmasini bosing.",
                reply_markup=admin_button_flow_kb(),
            )
            return

        if step == "finish":
            if text == "Tugatdim ✅":
                buttons = st.get("buttons") or []
                reply_markup = build_inline_buttons_markup(buttons)
                source_chat_id = int(st.get("source_chat_id") or 0)
                source_message_id = int(st.get("source_message_id") or 0)
                admin_states.pop(admin_id, None)
                result = await broadcast_to_users(source_chat_id, source_message_id, reply_markup=reply_markup, payload=st.get("source_payload"))
                await safe_send(
                    admin_id,
                    f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
                    reply_markup=admin_main_kb(),
                )
                return
            if text == "Yana qo'shish":
                admin_states[admin_id] = {**st, "step": "auto_collecting"}
                await safe_send(admin_id, "Keyingi linkni yuboring.", reply_markup=admin_button_flow_kb())
                return
            url = normalize_button_url(text)
            if url:
                buttons = list(st.get("buttons") or [])
                buttons.append((infer_auto_button_label(url), url))
                admin_states[admin_id] = {**st, "buttons": buttons, "step": "finish"}
                await safe_send(
                    admin_id,
                    "✅ Qabul qilindi. Yana link yuboring yoki tugatish tugmasini bosing.",
                    reply_markup=admin_button_flow_kb(),
                )
                return
            await safe_send(admin_id, "Link yuboring yoki 'Tugatdim ✅' bosing.", reply_markup=admin_button_flow_kb())
            return

        if step == "manual_wait_button_name":
            if text == "Tugatdim ✅":
                buttons = st.get("buttons") or []
                if not buttons:
                    await safe_send(admin_id, "Kamida bitta tugma qo'shing yoki Cancel bosing.", reply_markup=admin_button_flow_kb())
                    return
                reply_markup = build_inline_buttons_markup(buttons)
                source_chat_id = int(st.get("source_chat_id") or 0)
                source_message_id = int(st.get("source_message_id") or 0)
                admin_states.pop(admin_id, None)
                result = await broadcast_to_users(source_chat_id, source_message_id, reply_markup=reply_markup, payload=st.get("source_payload"))
                await safe_send(
                    admin_id,
                    f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
                    reply_markup=admin_main_kb(),
                )
                return
            if not text:
                await safe_send(admin_id, "Tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
                return
            admin_states[admin_id] = {**st, "pending_name": text, "step": "manual_wait_button_url"}
            await safe_send(admin_id, "Endi shu tugma uchun istalgan linkni yuboring.", reply_markup=admin_button_flow_kb())
            return

        if step == "manual_wait_button_url":
            if text == "Tugatdim ✅":
                await safe_send(admin_id, "Avval linkni yuboring yoki 'Yana qo'shish' bosing.", reply_markup=admin_button_flow_kb())
                return
            if text == "Yana qo'shish":
                await safe_send(admin_id, "Avval joriy tugma uchun link yuboring.", reply_markup=admin_button_flow_kb())
                return
            pending_name = safe_text(st.get("pending_name"))
            url = normalize_button_url(text)
            if not url:
                await safe_send(admin_id, "Linkni yuboring.", reply_markup=admin_button_flow_kb())
                return
            buttons = list(st.get("buttons") or [])
            buttons.append((pending_name, url))
            admin_states[admin_id] = {**st, "buttons": buttons, "pending_name": None, "step": "finish"}
            await safe_send(
                admin_id,
                f"✅ Qabul qilindi: {pending_name}\nYana qo'shish yoki tugatish tugmasini bosing.",
                reply_markup=admin_button_flow_kb(),
            )
            return

        if step == "finish":
            if text == "Yana qo'shish":
                admin_states[admin_id] = {**st, "step": "manual_wait_button_name", "pending_name": None}
                await safe_send(admin_id, "Keyingi tugma nomini yuboring.", reply_markup=admin_button_flow_kb())
                return
            if text == "Tugatdim ✅":
                buttons = st.get("buttons") or []
                reply_markup = build_inline_buttons_markup(buttons)
                source_chat_id = int(st.get("source_chat_id") or 0)
                source_message_id = int(st.get("source_message_id") or 0)
                admin_states.pop(admin_id, None)
                result = await broadcast_to_users(source_chat_id, source_message_id, reply_markup=reply_markup, payload=st.get("source_payload"))
                await safe_send(
                    admin_id,
                    f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
                    reply_markup=admin_main_kb(),
                )
                return
            await safe_send(admin_id, "Yana qo'shish yoki Tugatdim ✅ ni bosing.", reply_markup=admin_button_flow_kb())
            return
        admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
        await safe_send(admin_id, "⭐ Premium menyusi.", reply_markup=build_admin_premium_kb())
        return

    if text == "👮 Admin":
        admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
        await safe_send(admin_id, "👮 Admin menyusi.", reply_markup=build_admin_admin_kb())
        return

    if text == "📢 Reklama":
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        await safe_send(admin_id, "📢 Reklama menyusi.", reply_markup=admin_reklama_kb())
        return

    if text == "👤 Copyright ruxsatlari":
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(admin_id, "👤 Copyright ruxsatlari menyusi.", reply_markup=admin_copyright_menu_kb())
        return

    if st and st.get("action") == "reklama_menu":
        if await handle_admin_reklama_menu(message):
            return

    # Reklama menyusining tugmalari boshqa wait bosqichlarida ham menyu sifatida ishlaydi.
    if st and safe_text(message.text) in REKLAMA_MENU_TEXTS and safe_text(st.get("action")) in REKLAMA_STATE_ACTIONS:
        admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
        if await handle_admin_reklama_menu(message):
            return

    if st and st.get("action") == "copyright_menu":
        if await handle_admin_copyright_menu(message):
            return

    if st and st.get("action") == "admin_menu":
        if text == "➕ Admin qo'shish":
            admin_states[admin_id] = {"action": "admin_add", "step": "wait_id"}
            await safe_send(admin_id, "Qo'shiladigan admin user_id sini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "➖ Admin uzish":
            admin_states[admin_id] = {"action": "admin_remove", "step": "wait_id"}
            await safe_send(admin_id, "Olinadigan admin user_id sini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "👥 Adminlar ro'yxati":
            rows = await list_admins_db()
            lines = ["👥 Adminlar ro'yxati:", f"• Master admin: {ADMIN_ID}"]
            if rows:
                for user_id, added_by, added_at in rows:
                    lines.append(f"• {user_id} | added_by={added_by or '-'} | {safe_text(added_at) or '-'}")
            else:
                lines.append("• Qo'shimcha adminlar yo'q.")
            await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_admin_kb())
            return

    if st and st.get("action") == "account_menu":
        if text == "📣 Published channel":
            admin_states[admin_id] = {"action": "publish_channel_menu", "step": "menu"}
            await safe_send(admin_id, "📣 Published channel menyusi.", reply_markup=admin_publish_channel_kb())
            return
        if text == "👥 Majburiy Guruhlar":
            admin_states[admin_id] = {"action": "groups_menu", "step": "menu"}
            await safe_send(admin_id, "👥 Majburiy Guruhlar menyusi.", reply_markup=admin_groups_menu_kb())
            return
        if text == "👁 Join monitoring":
            admin_states[admin_id] = {"action": "join_monitor_menu", "step": "menu"}
            await safe_send(admin_id, "👁 Join monitoring menyusi.", reply_markup=admin_join_monitor_kb())
            return
        if text == "💾 Backup source":
            admin_states[admin_id] = {"action": "backup_source_menu", "step": "menu"}
            await safe_send(admin_id, "💾 Backup source menyusi.", reply_markup=admin_backup_source_kb())
            return
        if text == "💳 To'lov guruhlari":
            admin_states[admin_id] = {"action": "payment_groups_menu", "step": "menu"}
            await safe_send(admin_id, "💳 To'lov guruhlari menyusi.", reply_markup=admin_payment_groups_kb())
            return
        if text == "📋 To'lov guruhlari ro'yxati":
            rows = await list_payment_groups_db()
            if not rows:
                await safe_send(admin_id, "To'lov guruhlari bo'sh.", reply_markup=admin_payment_groups_kb())
                return
            lines = ["📋 To'lov guruhlari ro'yxati:"]
            for chat_id, title, username, purpose, status, added_at, updated_at in rows:
                lines.append(f"• {chat_id} | {title or '-'} | @{username or '-'} | {status}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_payment_groups_kb())
            return

        if text == "➕ Published channel qo'shish":
            existing = safe_text(await settings_get("publish_channel"))
            if existing:
                await safe_send(admin_id, f"Publish channel allaqachon mavjud: {existing}", reply_markup=admin_publish_channel_kb())
                return
            admin_states[admin_id] = {"action": "set_publish_channel", "step": "wait_channel"}
            await safe_send(admin_id, "Published channel username yoki chat_id yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "♻️ Published channel o'zgartirish":
            existing = safe_text(await settings_get("publish_channel"))
            if not existing:
                await safe_send(admin_id, "Hozir publish channel ulanmagan. Avval qo'shing.", reply_markup=admin_publish_channel_kb())
                return
            admin_states[admin_id] = {"action": "publish_channel_replace", "step": "confirm"}
            await safe_send(admin_id, f"Joriy publish channel: {existing}\nYangisiga almashtirmoqchimisiz? Ha / Yo'q", reply_markup=admin_flow_kb())
            return
        if text == "🗑 Published channel o'chirish":
            existing = safe_text(await settings_get("publish_channel"))
            if not existing:
                await safe_send(admin_id, "Publish channel allaqachon bo'sh.", reply_markup=admin_publish_channel_kb())
                return
            await settings_set("publish_channel", "")
            admin_states[admin_id] = {"action": "publish_channel_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Publish channel o'chirildi: {existing}", reply_markup=admin_publish_channel_kb())
            return
        if text == "📋 Published channel holati":
            existing = safe_text(await settings_get("publish_channel")) or "-"
            await safe_send(admin_id, f"📋 Hozirgi publish channel: {existing}", reply_markup=admin_publish_channel_kb())
            return

        if text == "➕ Guruh qo'shish":
            admin_states[admin_id] = {"action": "add_group", "step": "wait_link"}
            await safe_send(admin_id, "Majburiy guruh invite link yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "➖ Guruh o'chirish":
            admin_states[admin_id] = {"action": "remove_group", "step": "wait_chatid"}
            await safe_send(admin_id, "O'chiriladigan guruh chat_id yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "📋 Guruhlar ro'yxati":
            rows = await list_groups_db()
            if not rows:
                await safe_send(admin_id, "Guruhlar ro'yxati bo'sh.", reply_markup=admin_groups_menu_kb())
                return
            lines = ["📋 Guruhlar ro'yxati:"]
            for chat_id, username, title, invite in rows:
                lines.append(f"• {chat_id} | {title or '-'} | @{username or '-'} | {invite or '-'}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_groups_menu_kb())
            return

        if text == "➕ Monitoring qo'shish":
            admin_states[admin_id] = {"action": "add_join", "step": "wait_link"}
            await safe_send(admin_id, "Join-request monitoring uchun invite link yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "➖ Monitoring o'chirish":
            admin_states[admin_id] = {"action": "remove_join", "step": "wait_chatid"}
            await safe_send(admin_id, "Monitoringdan o'chiriladigan chat_id yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "📄 Monitoring ro'yxati":
            rows = await list_join_monitored_db()
            if not rows:
                await safe_send(admin_id, "Monitoring ro'yxati bo'sh.", reply_markup=admin_join_monitor_kb())
                return
            lines = ["📄 Monitoring ro'yxati:"]
            for chat_id, invite in rows:
                lines.append(f"• {chat_id} | {invite or '-'}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_join_monitor_kb())
            return

        if text == "➕ Channel qo'shish":
            admin_states[admin_id] = {"action": "account_add_channel", "step": "wait_channel"}
            await safe_send(admin_id, "Backup source uchun channel chat_id yoki username yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "➖ Channel o'chirish":
            admin_states[admin_id] = {"action": "account_remove_channel", "step": "wait_channel"}
            await safe_send(admin_id, "O'chiriladigan backup source channel chat_id yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "📋 Channel ro'yxati":
            rows = await list_managed_channels_db()
            rows = [r for r in rows if safe_text(r[3]) == "storage"]
            if not rows:
                await safe_send(admin_id, "Backup source kanallar bo'sh.", reply_markup=admin_backup_source_kb())
                return
            lines = ["📋 Backup source kanallari:"]
            for chat_id, title, username, purpose, status, added_at, updated_at in rows:
                lines.append(f"• {chat_id} | {title or '-'} | @{username or '-'} | {status}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_backup_source_kb())
            return
        if text == "💾 Akkountga saqlash":
            admin_states[admin_id] = {"action": "account_save", "step": "confirm"}
            await safe_send(admin_id, "Backup saqlashni tasdiqlaysizmi? Ha / Yo'q", reply_markup=admin_flow_kb())
            return
        if text == "📂 Akkountga kirish":
            admin_states[admin_id] = {"action": "account_enter", "step": "wait_channel"}
            await safe_send(admin_id, "Kirish uchun backup source channel chat_id yuboring.", reply_markup=admin_flow_kb())
            return

        if text == "➕ Karta guruh qo'shish":
            admin_states[admin_id] = {"action": "payment_group_add", "step": "wait_channel"}
            await safe_send(admin_id, "To'lov guruhining chat_id yoki username yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "➖ Karta guruh uzish":
            admin_states[admin_id] = {"action": "payment_group_remove", "step": "wait_channel"}
            await safe_send(admin_id, "O'chiriladigan to'lov guruhi chat_id yuboring.", reply_markup=admin_flow_kb())
            return
        if text in {"📋 Karta guruhlar ro'yxati", "📋 To'lov guruhlari ro'yxati"}:
            rows = await list_payment_groups_db()
            if not rows:
                await safe_send(admin_id, "To'lov guruhlari bo'sh.", reply_markup=admin_payment_groups_kb())
                return
            lines = ["📋 To'lov guruhlari ro'yxati:"]
            for chat_id, title, username, purpose, status, added_at, updated_at in rows:
                lines.append(f"• {chat_id} | {title or '-'} | @{username or '-'} | {status}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_payment_groups_kb())
            return

    if text == "❌ Cancel":
        # Cancel har doim asosiy admin panelga qaytaradi.
        await reset_to_main_admin(admin_id)
        return

    if text == "↩️ Orqaga":
        current_action = safe_text(st.get("action")) if st else ""

        account_parent_map = {
            "account_add_channel": "backup_source_menu",
            "account_remove_channel": "backup_source_menu",
            "account_save": "backup_source_menu",
            "account_enter": "backup_source_menu",
            "publish_channel_add": "publish_channel_menu",
            "publish_channel_replace": "publish_channel_menu",
            "publish_channel_remove": "publish_channel_menu",
            "publish_channel_status": "publish_channel_menu",
            "add_group": "groups_menu",
            "remove_group": "groups_menu",
            "add_join": "join_monitor_menu",
            "remove_join": "join_monitor_menu",
            "payment_group_add": "payment_groups_menu",
            "payment_group_remove": "payment_groups_menu",
        }

        menu_parent_map = {
            "publish_channel_menu": "account_menu",
            "groups_menu": "account_menu",
            "join_monitor_menu": "account_menu",
            "backup_source_menu": "account_menu",
            "payment_groups_menu": "account_menu",
        }

        if current_action in {"payment_menu", "payment_card_add", "payment_card_remove", "payment_card_on", "payment_card_off"}:
            await reset_to_premium_admin(admin_id)
        elif current_action in {"series_settings_menu", "series_replace", "series_continue", "season_split"}:
            await reset_to_settings_admin(admin_id)
        elif current_action == "copyright_menu":
            await reset_to_settings_admin(admin_id)
        elif current_action in account_parent_map:
            parent = account_parent_map[current_action]
            admin_states[admin_id] = {"action": parent, "step": "menu"}
            await safe_send(admin_id, "📡 Kanallar menyusi.", reply_markup=admin_context_menu_keyboard(parent))
        elif current_action in menu_parent_map:
            parent = menu_parent_map[current_action]
            admin_states[admin_id] = {"action": parent, "step": "menu"}
            await safe_send(admin_id, "📡 Kanallar menyusi.", reply_markup=admin_channels_kb())
        elif current_action == "settings_menu":
            await reset_to_main_admin(admin_id)
        elif current_action == "search_link_menu":
            await reset_to_settings_admin(admin_id)
        elif current_action == "account_menu":
            await reset_to_main_admin(admin_id)
        elif current_action.startswith("series_"):
            await reset_to_series_settings_admin(admin_id)
        else:
            await reset_to_main_admin(admin_id)
        return


    if st and st.get("action") == "auto_season":
        if st.get("step") == "wait_code":
            code = safe_text(text)
            if not re.fullmatch(r"\d+", code):
                await safe_send(admin_id, "Kod faqat son bo'lsin.", reply_markup=admin_series_settings_kb())
                return
            meta = await get_series_meta(code)
            if not meta:
                await safe_send(admin_id, "Bunday serial topilmadi.", reply_markup=admin_series_settings_kb())
                admin_states.pop(admin_id, None)
                return
            try:
                count = await auto_assign_series_seasons_from_tmdb(code, meta[0])
            except Exception:
                logger.exception("auto_season failed")
                count = 0
            finally:
                admin_states.pop(admin_id, None)
            if count > 0:
                await safe_send(admin_id, f"✅ Auto fasllar saqlandi. Jami fasl: {count}", reply_markup=admin_series_settings_kb())
            else:
                await safe_send(admin_id, "Ma'lumotlar bazasidan fasl ma'lumoti topilmadi yoki saqlab bo'lmadi.", reply_markup=admin_series_settings_kb())
            return

    if st and st.get("action") in {"social_add", "social_remove"}:
        if st.get("step") == "wait_link":
            link = safe_text(text)
            if not link:
                await safe_send(admin_id, "Link bo'sh bo'lmasin.", reply_markup=admin_social_menu_kb())
                return
            if st.get("action") == "social_add":
                added = await add_social_network_db(link)
                admin_states.pop(admin_id, None)
                if added:
                    await safe_send(admin_id, "✅ Ijtimoiy tarmoq qo'shildi.", reply_markup=admin_social_menu_kb())
                else:
                    await safe_send(admin_id, "Bu ijtimoiy tarmoq oldinroq qo'shilgan yoki link noto'g'ri.", reply_markup=admin_social_menu_kb())
                return
            removed = await remove_social_network_db(link)
            admin_states.pop(admin_id, None)
            if removed:
                await safe_send(admin_id, "✅ Ijtimoiy tarmoq o'chirildi.", reply_markup=admin_social_menu_kb())
            else:
                await safe_send(admin_id, "Bunday ijtimoiy tarmoq topilmadi.", reply_markup=admin_social_menu_kb())
            return

    if st and st.get("action") == "social_menu":
        if text == "➕ Ijtimoiy tarmoq qo'shish":
            admin_states[admin_id] = {"action": "social_add", "step": "wait_link"}
            await safe_send(admin_id, "Ijtimoiy tarmoq profil havolasini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "➖ Ijtimoiy tarmoq uzish":
            admin_states[admin_id] = {"action": "social_remove", "step": "wait_link"}
            await safe_send(admin_id, "O'chirish uchun ijtimoiy tarmoq havolasini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "📋 Ijtimoiy tarmoqlar ro'yxati":
            rows = await list_social_networks_db()
            if not rows:
                await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati bo'sh.", reply_markup=admin_social_menu_kb())
                return
            lines = [f"{i+1}. {link} | {added_at or '-'}" for i, (link, added_at) in enumerate(rows)]
            await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati:\n\n" + "\n".join(lines), reply_markup=admin_social_menu_kb())
            return
        await safe_send(admin_id, "Ijtimoiy tarmoq menyusi.", reply_markup=admin_social_menu_kb())
        return

    if st and st.get("action") == "copyright_menu":
        if text == "➕ Ruxsat berish":
            admin_states[admin_id] = {"action": "copyright_add", "step": "wait_user_id"}
            await safe_send(admin_id, "Ruxsat beriladigan user ID yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "➖ Ruxsatni olish":
            admin_states[admin_id] = {"action": "copyright_remove", "step": "wait_user_id"}
            await safe_send(admin_id, "Ruxsat olinadigan user ID yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "📄 Ro'yxat":
            rows = await list_copyright_allow_users()
            if not rows:
                await safe_send(admin_id, "Ruxsat berilgan userlar yo'q.", reply_markup=admin_copyright_menu_kb())
                return
            lines = [f"Jami: {len(rows)}"] + [f"{uid} | {added_at or '-'}" for uid, added_at in rows]
            await safe_send(admin_id, "\n".join(lines), reply_markup=admin_copyright_menu_kb())
            return
        await safe_send(admin_id, "Copyright menyusi.", reply_markup=admin_copyright_menu_kb())
        return

    if text == "⚙️ Sozlash":
        admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
        await safe_send(admin_id, "Qaysi bo'limni sozlaymiz?", reply_markup=admin_settings_kb())
        return

    if text in {"📝 Captionlarni tuzatish", "📝 Caption"}:
        admin_states[admin_id] = {"action": "caption_menu", "step": "menu"}
        await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
        return

    if text == "📣 Ijtimoiy tarmoq":
        admin_states[admin_id] = {"action": "social_menu", "step": "menu"}
        await safe_send(admin_id, "Ijtimoiy tarmoq menyusi.", reply_markup=admin_social_menu_kb())
        return

    if text == "🔍 Kinolarni qidirish":
        admin_states[admin_id] = {"action": "search_link_menu", "step": "menu"}
        await safe_send(admin_id, "Qidirish havolasi menyusi.", reply_markup=admin_search_menu_kb())
        return

    if text == "🛡 Havfsizlik":
        admin_states[admin_id] = {"action": "safety_menu", "step": "menu"}
        await safe_send(admin_id, "Havfsizlik menyusi.", reply_markup=admin_safety_menu_kb())
        return

    # Ijtimoiy tarmoq submenu tugmalari har qanday holatdan ham ishlashi kerak
    if text == "➕ Ijtimoiy tarmoq qo'shish":
        admin_states[admin_id] = {"action": "social_add", "step": "wait_link"}
        await safe_send(admin_id, "Ijtimoiy tarmoq profil havolasini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "➖ Ijtimoiy tarmoq uzish":
        admin_states[admin_id] = {"action": "social_remove", "step": "wait_link"}
        await safe_send(admin_id, "O'chirish uchun ijtimoiy tarmoq havolasini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "📋 Ijtimoiy tarmoqlar ro'yxati":
        rows = await list_social_networks_db()
        if not rows:
            await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati bo'sh.", reply_markup=admin_social_menu_kb())
            return
        lines = [f"{i+1}. {link} | {added_at or '-'}" for i, (link, added_at) in enumerate(rows)]
        await safe_send(admin_id, "Ijtimoiy tarmoqlar ro'yxati:\n\n" + "\n".join(lines), reply_markup=admin_social_menu_kb())
        admin_states[admin_id] = {"action": "social_menu", "step": "menu"}
        return

    if text == "📣 Publish channel":
        ch = await settings_get("publish_channel")
        if ch:
            await safe_send(admin_id, f"Publish channel allaqachon qo'shilgan: {ch}", reply_markup=admin_settings_kb())
            return
        admin_states[admin_id] = {"action": "set_publish_channel", "step": "wait_channel"}
        await safe_send(admin_id, "Publish channel username yoki id yuboring. Masalan: @kanal yoki -1001234567890", reply_markup=admin_flow_kb())
        return

    if text == "🚀 Eskilarni post qilish":
        admin_states[admin_id] = {"action": "publish_old", "step": "wait_code"}
        await safe_send(admin_id, "Eski kino yoki serial kodini yuboring. Hammasini birin-birin post qilish uchun +++ yozing.", reply_markup=admin_flow_kb())
        return

    if text == "📝 Caption":
        admin_states[admin_id] = {"action": "caption_fix", "step": "wait_code"}
        await safe_send(admin_id, "Captionini o'zgartirmoqchi bo'lgan kino kodini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🛠 Postni tuzatish":
        admin_states[admin_id] = {"action": "fix_post", "step": "wait_code"}
        await safe_send(admin_id, "Tuzatish uchun kino yoki serial kodini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🛠 Postni sozlash":
        admin_states[admin_id] = {"action": "fix_post", "step": "wait_code"}
        await safe_send(admin_id, "Tuzatish uchun kodni yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🖼 Preview sozlash":
        admin_states[admin_id] = {"action": "preview_sozlash", "step": "wait_code"}
        await safe_send(admin_id, "Preview sozlash uchun serial kodini yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "🎞 Nomsizni post qilish":
        admin_states[admin_id] = {"action": "manual_wait_button_nameless", "step": "wait_code"}
        await safe_send(admin_id, "Nomsiz kino kodini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "📝 Nomni tuzatish":
        admin_states[admin_id] = {"action": "rename_post", "step": "wait_code"}
        await safe_send(admin_id, "Nomini tuzatmoqchi bo'lgan kino yoki serial kodini yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🎬 Kinoni sozlash":
        admin_states[admin_id] = {"action": "movie_replace", "step": "wait_code"}
        await safe_send(admin_id, "Kinoni replace qilish uchun kodni yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "📺 Serialni sozlash":
        admin_states[admin_id] = {"action": "series_settings_menu", "step": "menu"}
        await safe_send(admin_id, "Serial bo'limi tanlandi.", reply_markup=admin_series_settings_kb())
        return

    if text == "🔗 Set ssilka":
        admin_states[admin_id] = {"action": "set_share", "step": "wait_share"}
        await safe_send(admin_id, "Bizning sahifamizda chiqadigan ssilkani yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🧹 Reset ssilka":
        await settings_set("codes_link", "")
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, "✅ Ssilka reset qilindi.", reply_markup=admin_settings_kb())
        return

    if text == "🤖 Ko'rish havolasi":
        current_link = safe_text(await settings_get("watch_bot_link"))
        if current_link:
            await safe_send(
                admin_id,
                f"🤖 <b>Ko'rish havolasi</b>\n\nJoriy havola: <code>{html.escape(current_link)}</code>\n\n"
                "Yangi havola qo'yish uchun avval <b>❌ Ko'rish havolasini o'chirish</b> tugmasini bosing.\n"
                "So'ng yangi havolani kiriting.",
                reply_markup=admin_settings_kb(),
            )
        else:
            admin_states[admin_id] = {"action": "set_watch_bot_link", "step": "wait_link"}
            await safe_send(
                admin_id,
                "🤖 <b>Ko'rish havolasi</b>\n\nBotni telegram havolasini yuboring.\n"
                "Masalan: <code>@MyOtherBot</code> yoki <code>https://t.me/MyOtherBot</code>",
                reply_markup=admin_cancel_kb(),
            )
        return

    if text == "❌ Ko'rish havolasini o'chirish":
        current_link = safe_text(await settings_get("watch_bot_link"))
        if not current_link:
            await safe_send(admin_id, "Ko'rish havolasi o'rnatilmagan.", reply_markup=admin_settings_kb())
        else:
            await settings_set("watch_bot_link", "")
            settings_cache["watch_bot_link"] = ""
            await safe_send(admin_id, f"✅ Ko'rish havolasi o'chirildi ({current_link}).", reply_markup=admin_settings_kb())
        admin_states.pop(admin_id, None)
        return

    if text in {"🛡 Copyright yoqish", "🛡 Copyright o'chirish"}:
        enabled = await copyright_is_enabled()
        await set_copyright_enabled(not enabled)
        admin_states.pop(admin_id, None)
        msg = "✅ Copyright yoqildi." if not enabled else "✅ Copyright o'chirildi."
        await safe_send(admin_id, msg, reply_markup=admin_settings_kb())
        return

    if text == "👤 Copyright ruxsatlari":
        admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
        await safe_send(admin_id, "Copyright ruxsatlari bo'limi.", reply_markup=admin_copyright_menu_kb())
        return

    # ── YANGI ASOSIY MENYU TUGMALARI ─────────────────────────────────────────────
    if text == "📺 Media":
        admin_states[admin_id] = {"action": "media_menu", "step": "menu"}
        await safe_send(admin_id, "📺 Media menyusi.", reply_markup=admin_media_kb())
        return

    if text == "📝 Post menyusi":
        admin_states[admin_id] = {"action": "post_menu", "step": "menu"}
        await safe_send(admin_id, "📝 Post menyusi.", reply_markup=admin_post_menu_kb())
        return

    if text == "🎬 Kino va Serial":
        admin_states[admin_id] = {"action": "kino_serial_menu", "step": "menu"}
        await safe_send(admin_id, "🎬 Kino va Serial sozlash menyusi.", reply_markup=admin_kino_serial_sozlash_kb())
        return

    if text == "🔗 Ssilkalar":
        admin_states[admin_id] = {"action": "ssilkalar_menu", "step": "menu"}
        await safe_send(admin_id, "🔗 Ssilkalar boshqaruvi menyusi.", reply_markup=admin_ssilkalar_kb())
        return

    if text == "📣 E'lon boshqaruvi":
        admin_states[admin_id] = {"action": "elon_menu", "step": "menu"}
        await safe_send(admin_id, "📣 E'lon boshqaruvi menyusi.", reply_markup=admin_elon_kb())
        return

    if text == "📊 Ma'lumotlar":
        admin_states[admin_id] = {"action": "malumotlar_menu", "step": "menu"}
        await safe_send(admin_id, "📊 Ma'lumotlar menyusi.", reply_markup=admin_malumotlar_kb())
        return

    if text == "👤 Odamlar va Huquq":
        admin_states[admin_id] = {"action": "odamlar_menu", "step": "menu"}
        await safe_send(admin_id, "👤 Odamlar va Huquq menyusi.", reply_markup=admin_odamlar_kb())
        return

    # ── E'LON SUBMENU ─────────────────────────────────────────────────────────────
    if st and st.get("action") == "elon_menu":
        if text == "📢 Reklama":
            admin_states[admin_id] = {"action": "reklama_menu", "step": "menu"}
            await safe_send(admin_id, "📢 Reklama menyusi.", reply_markup=admin_reklama_kb())
            return
        if text == "⭐ Premium":
            admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
            await safe_send(admin_id, "⭐ Premium menyusi.", reply_markup=build_admin_premium_kb())
            return
        if text == "📣 Broadcast":
            admin_states[admin_id] = {"action": "broadcast", "step": "ask_buttons", "with_buttons": None, "buttons": []}
            await safe_send(admin_id, "Tugmali xabar yubormoqchimisiz? ha / yoq", reply_markup=admin_yes_no_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "📣 E'lon boshqaruvi menyusi.", reply_markup=admin_elon_kb())
        return

    # ── MEDIA SUBMENU ─────────────────────────────────────────────────────────────
    if st and st.get("action") == "media_menu":
        if text == "🎬 Oddiy kino qo'shish":
            if not await get_active_backup_channel_ids():
                await safe_send(admin_id, "Avval zaxira kanal qo'shing.", reply_markup=admin_channels_kb())
                return
            admin_states[admin_id] = {"action": "simple_movie_add", "step": "wait_media"}
            await safe_send(admin_id, "Kino uchun media yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "🎬 Kino qo'shish":
            if not await get_active_backup_channel_ids():
                await safe_send(admin_id, "Avval zaxira kanal qo'shing.", reply_markup=admin_channels_kb())
                return
            admin_states[admin_id] = {"action": "add_movie", "step": "wait_media"}
            await safe_send(admin_id, "Kino uchun media yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "📺 Serial qo'shish":
            if not await get_active_backup_channel_ids():
                await safe_send(admin_id, "Avval zaxira kanal qo'shing.", reply_markup=admin_channels_kb())
                return
            admin_states[admin_id] = {"action": "add_series", "step": "collect_episodes", "episodes": []}
            await safe_send(admin_id, "Serial epizodlarini ketma-ket yuboring.", reply_markup=collect_episodes_kb())
            return
        if text == "🎫 Nomsiz kino":
            if not await get_active_backup_channel_ids():
                await safe_send(admin_id, "Avval zaxira kanal qo'shing.", reply_markup=admin_channels_kb())
                return
            admin_states[admin_id] = {"action": "add_nameless_batch", "step": "collect_media", "items": []}
            await safe_send(admin_id, "Nomsiz media larni yuboring. Tugatgach Tugatdim ✅ bosing.", reply_markup=collect_episodes_kb())
            return
        if text == "🗑 Remove Movie":
            admin_states[admin_id] = {"action": "remove_movie", "step": "wait_code"}
            await safe_send(admin_id, "O'chirish uchun kod yuboring (kino: 100, serial: 1000, qism: 1000-1):", reply_markup=admin_flow_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "📺 Media menyusi.", reply_markup=admin_media_kb())
        return

    # ── POST SUBMENU ──────────────────────────────────────────────────────────────
    if st and st.get("action") == "post_menu":
        if text == "🛠 Postni tuzatish":
            admin_states[admin_id] = {"action": "fix_post", "step": "wait_code"}
            await safe_send(admin_id, "Tuzatiladigan post kodini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "🚀 Eskilarni post qilish":
            admin_states[admin_id] = {"action": "publish_old", "step": "confirm"}
            await safe_send(admin_id, "⚠️ Barcha kinolar kanalga post qilinadi. Davom etasizmi?", reply_markup=admin_yes_no_kb())
            return
        if text == "🖼 Preview sozlash":
            admin_states[admin_id] = {"action": "preview_sozlash", "step": "wait_code"}
            await safe_send(admin_id, "Serial kodini yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "🎞 Nomsizni post qilish":
            admin_states[admin_id] = {"action": "nameless_post", "step": "wait_code"}
            await safe_send(admin_id, "Nomsiz post uchun kodini yuboring:", reply_markup=admin_flow_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "📝 Post menyusi.", reply_markup=admin_post_menu_kb())
        return

    # ── KINO VA SERIAL SOZLASH SUBMENU ───────────────────────────────────────────
    if st and st.get("action") == "kino_serial_menu":
        if text == "🎬 Kinoni sozlash":
            admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
            await safe_send(admin_id, "⚙️ Sozlash menyusi.", reply_markup=admin_settings_kb())
            return
        if text == "📺 Serialni sozlash":
            await reset_to_series_settings_admin(admin_id)
            return
        if text == "📝 Nomni tuzatish":
            admin_states[admin_id] = {"action": "rename_menu", "step": "wait_code"}
            await safe_send(admin_id, "Nomini o'zgartirish uchun kino/serial kodini yuboring:", reply_markup=admin_flow_kb())
            return
        if text == "📝 Captionlarni tuzatish":
            admin_states[admin_id] = {"action": "caption_menu", "step": "menu"}
            await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "🎬 Kino va Serial sozlash menyusi.", reply_markup=admin_kino_serial_sozlash_kb())
        return

    # ── SSILKALAR SUBMENU ─────────────────────────────────────────────────────────
    if st and st.get("action") == "ssilkalar_menu":
        if text == "🔗 Set ssilka":
            admin_states[admin_id] = {"action": "set_codes_link", "step": "wait_link"}
            cur_val = safe_text(await settings_get("codes_link") or "")
            await safe_send(admin_id, "Joriy havola: " + str(cur_val or "yo'q") + "\n\nYangi havolani yuboring:", reply_markup=admin_flow_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "🔗 Ssilkalar menyusi.", reply_markup=admin_ssilkalar_kb())
        return

    # ── MA'LUMOTLAR SUBMENU ───────────────────────────────────────────────────────
    if st and st.get("action") == "malumotlar_menu":
        if text == "📚 Ro'yxatlar":
            movies = await list_movies_db()
            series_list = await list_series_db()
            await safe_send(
                admin_id,
                f"📚 Ro'yxatlar:\n• Kinolar: {len(movies)} ta\n• Seriallar: {len(series_list)} ta",
                reply_markup=admin_malumotlar_kb(),
            )
            return
        if text == "🗂 DB eksport":
            try:
                mp = await make_movies_report_file()
                sp = await make_series_report_file()
                await bot.send_document(admin_id, FSInputFile(mp), caption="📚 Kinolar")
                await bot.send_document(admin_id, FSInputFile(sp), caption="📺 Seriallar")
            except Exception as exc:
                await safe_send(admin_id, f"❌ Eksport xatolik: {exc}", reply_markup=admin_malumotlar_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "📊 Ma'lumotlar menyusi.", reply_markup=admin_malumotlar_kb())
        return

    # ── ODAMLAR SUBMENU ───────────────────────────────────────────────────────────
    if st and st.get("action") == "odamlar_menu":
        if text == "👥 Foydalanuvchilar":
            admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
            await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
            return
        if text == "👮 Admin":
            admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
            await safe_send(admin_id, "👮 Admin menyusi.", reply_markup=build_admin_admin_kb())
            return
        if text == "🔒 Copyright boshqaruvi":
            admin_states[admin_id] = {"action": "copyright_menu", "step": "menu"}
            await safe_send(admin_id, "🔒 Copyright boshqaruvi menyusi.", reply_markup=admin_copyright_menu_kb())
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "👤 Odamlar va Huquq menyusi.", reply_markup=admin_odamlar_kb())
        return

    # ── CAPTION MENU ──────────────────────────────────────────────────────────────
    if st and st.get("action") == "caption_menu":
        if text == "🛠 Post captionini tuzatish":
            admin_states[admin_id] = {"action": "post_caption_editor", "step": "wait_code"}
            await safe_send(admin_id, "Post kodini yuboring.", reply_markup=admin_flow_kb())
            return
        if text == "🎬 Kino/serial captionini tuzatish":
            admin_states[admin_id] = {"action": "content_caption_editor", "step": "wait_code"}
            await safe_send(
                admin_id,
                "captionini ozgartirmoqchi bo'lgan kino kodini yuboring\n"
                "(Kino uchun: masalan 100, Serial uchun: masalan 1000):",
                reply_markup=admin_flow_kb(),
            )
            return
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "kino_serial_menu", "step": "menu"}
            await safe_send(admin_id, "🎬 Kino va Serial sozlash menyusi.", reply_markup=admin_kino_serial_sozlash_kb())
            return
        await safe_send(admin_id, "Captionlarni tuzatish menyusi.", reply_markup=admin_caption_menu_kb())
        return

    # ── RENAME MENU ───────────────────────────────────────────────────────────────
    if st and st.get("action") == "rename_menu":
        code_r = text.strip()
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "kino_serial_menu", "step": "menu"}
            await safe_send(admin_id, "🎬 Kino va Serial sozlash menyusi.", reply_markup=admin_kino_serial_sozlash_kb())
            return
        mv = await get_movie_db(code_r)
        meta_r = None if mv else await get_series_meta(code_r)
        if not mv and not meta_r:
            await safe_send(admin_id, f"❌ Topilmadi: {code_r}", reply_markup=admin_flow_kb())
            return
        kind_r = "movie" if mv else "series"
        cur_name = (mv[0] if mv else meta_r[0]) if (mv or meta_r) else "-"
        admin_states[admin_id] = {"action": "rename_wait_name", "step": "wait_name", "code": code_r, "kind": kind_r}
        await safe_send(
            admin_id,
            f"📝 Hozirgi nom: <b>{html.escape(safe_text(cur_name))}</b>\n"
            f"🔖 Kod: <code>{html.escape(code_r)}</code>\n\n"
            f"Yangi nomni yuboring:",
            reply_markup=admin_flow_kb(),
        )
        return

    if st and st.get("action") == "rename_wait_name":
        if text in {"↩️ Orqaga", "❌ Cancel"}:
            admin_states[admin_id] = {"action": "rename_menu", "step": "wait_code"}
            await safe_send(admin_id, "Nomini o'zgartirish uchun kino/serial kodini yuboring:", reply_markup=admin_flow_kb())
            return
        code_r = safe_text(st.get("code"))
        kind_r = safe_text(st.get("kind"))
        new_name = text.strip()
        if not new_name:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        if kind_r == "movie":
            mv = await get_movie_db(code_r)
            if mv:
                title, file_id, file_type, year, genre, quality, language, description, country, downloads = mv
                await update_movie_meta_db(code_r, new_name, year, genre, quality, language, description, country)
        else:
            meta_r = await get_series_meta(code_r)
            if meta_r:
                _, language, description, _ = meta_r
                await update_series_meta_db(code_r, new_name, language, description)
        admin_states[admin_id] = {"action": "kino_serial_menu", "step": "menu"}
        await safe_send(
            admin_id,
            f"✅ Nom yangilandi: <b>{html.escape(new_name)}</b>\n🔖 Kod: <code>{html.escape(code_r)}</code>",
            reply_markup=admin_kino_serial_sozlash_kb(),
        )
        return

    if text == "📡 Kanallar":
        await reset_to_account_admin(admin_id)
        return

    if text == "♻️ Serial replace":
        admin_states[admin_id] = {"action": "series_replace", "step": "wait_code"}
        await safe_send(
            admin_id,
            "Replace qilish uchun serial kodini yuboring.\n\nMisollar:\n• 1000 — butun serial\n• 1000-8 — faqat 8-qism",
            reply_markup=admin_flow_kb(),
        )
        return

    if text == "➕ Serial davomiga qo'shish":
        admin_states[admin_id] = {"action": "series_continue", "step": "wait_code"}
        await safe_send(admin_id, "Davom qo'shish uchun serial kodini yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "🧩 Fasllarga bo'lish":
        admin_states[admin_id] = {"action": "season_split", "step": "wait_code"}
        await safe_send(admin_id, "Faslga bo'lish uchun serial kodini yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "🤖 Auto fasllar":
        admin_states[admin_id] = {"action": "auto_season", "step": "wait_code"}
        await safe_send(admin_id, "Auto fasllar uchun serial kodini yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "📣 Broadcast":
        admin_states[admin_id] = {"action": "broadcast", "step": "ask_buttons", "with_buttons": None, "buttons": []}
        await safe_send(admin_id, "Tugmali xabar yubormoqchimisiz? ha / yoq", reply_markup=admin_yes_no_kb())
        return

    if text == "📚 Ro'yxatlar":
        await safe_send(
            admin_id,
            "Qaysi ro'yxat kerak?\n• 🎬 Kinolar\n• 📺 Seriallar",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[
                    [KeyboardButton(text="🎬 Kinolar ro'yxati"), KeyboardButton(text="📺 Seriallar ro'yxati")],
                    [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
                ],
                resize_keyboard=True,
            ),
        )
        return

    if text == "🎬 Kinolar ro'yxati":
        path = await make_movies_report_file()
        await bot.send_document(admin_id, FSInputFile(path), caption="🎬 Kinolar ro'yxati")
        return

    if text == "📺 Seriallar ro'yxati":
        path = await make_series_report_file()
        await bot.send_document(admin_id, FSInputFile(path), caption="📺 Seriallar ro'yxati")
        return

    if text == "🗂 DB eksport":
        path = await export_db_copy()
        await bot.send_document(admin_id, FSInputFile(path), caption="🗂 Database backup")
        return

    if text == "👥 Foydalanuvchilar":
        admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
        await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())
        return

    if text == "➕ Guruh qo'shish":
        admin_states[admin_id] = {"action": "add_group", "step": "wait_link"}
        await safe_send(admin_id, "Guruh linki yoki @username yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "➖ Guruh o'chirish":
        admin_states[admin_id] = {"action": "remove_group", "step": "wait_chatid"}
        await safe_send(admin_id, "O'chirish uchun chat_id yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "👁 Join monitoring":
        await safe_send(
            admin_id,
            "Qaysi amal kerak?",
            reply_markup=ReplyKeyboardMarkup(
                keyboard=[
                    [KeyboardButton(text="➕ Monitoring qo'shish"), KeyboardButton(text="➖ Monitoring o'chirish")],
                    [KeyboardButton(text="📄 Monitoring ro'yxati")],
                    [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
                ],
                resize_keyboard=True,
            ),
        )
        return

    if text == "➕ Monitoring qo'shish":
        admin_states[admin_id] = {"action": "add_join", "step": "wait_link"}
        await safe_send(admin_id, "Join-request monitoring uchun invite link yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "➖ Monitoring o'chirish":
        admin_states[admin_id] = {"action": "remove_join", "step": "wait_chatid"}
        await safe_send(admin_id, "Monitoringdan o'chirish uchun chat_id yuboring:", reply_markup=admin_flow_kb())
        return

    if text == "📄 Monitoring ro'yxati":
        rows = await list_join_monitored_db()
        if not rows:
            await safe_send(admin_id, "Monitoring ro'yxati bo'sh.", reply_markup=admin_main_kb())
            return
        lines = [f"{i+1}. {chat_id} | {invite or '-'}" for i, (chat_id, invite) in enumerate(rows)]
        await safe_send(admin_id, "Monitoring ro'yxati:\n\n" + "\n".join(lines), reply_markup=admin_main_kb())
        return

    if text == "🗑 Remove Movie":
        admin_states[admin_id] = {"action": "remove_movie", "step": "wait_code"}
        await safe_send(admin_id, "O'chirish uchun kod yuboring (kino: 100, serial: 1000, qism: 1000-1):", reply_markup=admin_flow_kb())
        return

    # ===== KINO QO'SHISH =====
    if text == "🎬 Kino qo'shish":
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return
        admin_states[admin_id] = {"action": "add_movie", "step": "wait_media"}
        await safe_send(admin_id, "Kino uchun media/video yuboring.", reply_markup=admin_flow_kb())
        return

    if text == "🎫 Nomsiz kino":
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return
        admin_states[admin_id] = {"action": "add_nameless_batch", "step": "collect_media", "items": []}
        await safe_send(admin_id, "Nomsiz video/media'larni ketma-ket yuboring. Tugatgach 'Tugatdim ✅' ni bosing.", reply_markup=collect_episodes_kb())
        return

    # ===== SERIAL QO'SHISH =====
    if text == "📺 Serial qo'shish":
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return
        admin_states[admin_id] = {"action": "add_series", "step": "collect_episodes", "episodes": []}
        await safe_send(admin_id, "Serial epizodlarini ketma-ket yuboring. Tugatgach 'Tugatdim ✅' ni bosing.", reply_markup=collect_episodes_kb())
        return

    await safe_send(admin_id, "Admin: menyudan amal tanlang.", reply_markup=admin_main_kb())


async def handle_admin_stateful(message: Message):
    if await handle_admin_premium_message(message):
        return
    admin_id = message.from_user.id
    text = safe_text(message.text)
    st = admin_states.get(admin_id)
    if not st:
        await handle_admin_text(message)
        return

    # Agar foydalanuvchi ishchi oqim ichida bo'lsa-yu, boshqa menyuni bossachi,
    # oqimni yopib, bosilgan menyuni oddiy buyruq sifatida qayta ishlaymiz.
    if text in ADMIN_MENU_TEXTS or text in ACCOUNT_MENU_TEXTS or text in ACCOUNT_FLOW_TEXTS or text in SETTINGS_FLOW_TEXTS:
        # Menyu tugmasi bosilganda eskirgan state chalg'itmasligi uchun
        # tegishli bo'limni qayta ochib, so'ng text handlerga uzatamiz.
        _social_submenu_texts = {
            "➕ Ijtimoiy tarmoq qo'shish",
            "➖ Ijtimoiy tarmoq uzish",
            "📋 Ijtimoiy tarmoqlar ro'yxati",
        }
        current_action = safe_text(st.get("action")) if st else ""
        if text in ACCOUNT_MENU_TEXTS:
            admin_states[admin_id] = {"action": "account_menu", "step": "menu"}
        elif text in ACCOUNT_FLOW_TEXTS:
            admin_states[admin_id] = {"action": "account_menu", "step": "menu"}
        elif text in SETTINGS_FLOW_TEXTS:
            # Ijtimoiy tarmoq submenu tugmalari social_menu state ni saqlab qolishi kerak
            _caption_submenu_texts = {
                "🛠 Post captionini tuzatish",
                "🎬 Kino/serial captionini tuzatish",
            }
            _kino_serial_submenu_texts = {
                "🎬 Kinoni sozlash", "📺 Serialni sozlash",
                "📝 Nomni tuzatish", "📝 Captionlarni tuzatish",
            }
            if current_action == "social_menu" and text in _social_submenu_texts:
                pass  # state o'zgartirilmaydi
            elif current_action == "caption_menu" and text in _caption_submenu_texts:
                pass  # caption_menu state saqlanadi
            elif current_action in {"kino_serial_menu", "media_menu", "post_menu",
                                     "ssilkalar_menu", "elon_menu", "malumotlar_menu",
                                     "odamlar_menu"} and text in _kino_serial_submenu_texts:
                pass  # submenu state saqlanadi
            else:
                admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
        await handle_admin_text(message)
        return

    action = st.get("action")
    step = st.get("step")

    if action == "broadcast":
        if await handle_admin_broadcast_state(message):
            return
        # handle_admin_broadcast_state False qaytardi — eski oqim (ask_buttons,
        # collect_content, choose_mode, auto_collecting, finish) handle_admin_text da
        await handle_admin_text(message)
        return

    if action in {"fix_post_tmdb", "preview_sozlash_tmdb", "add_movie_tmdb", "add_series_tmdb"}:
        if text == "❌ Cancel":
            sid = safe_text(st.get("session_id"))
            if sid:
                _tmdb_clear_session(sid)
            admin_states.pop(admin_id, None)
            await reset_to_main_admin(admin_id)
            return
        await safe_send(admin_id, "Tanlovni inline tugmalardan qiling.", reply_markup=admin_flow_kb())
        return


    if await handle_admin_dedicated_state_router(message):
        return

    # Agar admin oqim ichida bo'lsa ham, istalgan asosiy menyu bosilganda
    # joriy state bekor qilinadi va mos bo'lim qayta ochiladi.
    menu_override_texts = {
        "🎬 Oddiy kino qo'shish",
        "🎬 Kino qo'shish",
        "🎫 Nomsiz kino",
        "📺 Serial qo'shish",
        "⚙️ Sozlash",
        "📣 Broadcast",
        "📚 Ro'yxatlar",
        "🗂 DB eksport",
        "👥 Foydalanuvchilar",
        "Foydalanuvchilar royxati",
        "foydalanuvchini Bloklash",
        "foydalanuvchini blokdan chiqarish",
        "bloklanganlar royxati",
        "foydalanuvchini topish",
        "Foydalanuvchilar statikasi",
        "➕ Guruh qo'shish",
        "➖ Guruh o'chirish",
        "👁 Join monitoring",
        "🗑 Remove Movie",
        "📡 Kanallar",
        "📺 Media",
        "📝 Post menyusi",
        "🎬 Kino va Serial",
        "🔗 Ssilkalar",
        "📣 E'lon boshqaruvi",
        "📊 Ma'lumotlar",
        "👤 Odamlar va Huquq",
        "🔒 Copyright boshqaruvi",
        "🛡 Copyright yoqish/o'chirish",
        "📢 Reklama",
        "👤 Copyright ruxsatlari",
        "📝 Captionlarni tuzatish",
        "📝 Caption",
        "📣 Ijtimoiy tarmoq",
        "🔍 Kinolarni qidirish",
        "🛠 Postni tuzatish",
        "📝 Nomni tuzatish",
        "🎞 Nomsizni post qilish",
        "🎬 Kinoni sozlash",
        "📺 Serialni sozlash",
        "📣 Publish channel",
        "🚀 Eskilarni post qilish",
        "🛡 Copyright yoqish",
        "🛡 Copyright o'chirish",
        "👤 Copyright ruxsatlari",
        "🔗 Set ssilka",
        "🧹 Reset ssilka",
        "🤖 Ko'rish havolasi",
        "❌ Ko'rish havolasini o'chirish",
        "♻️ Serial replace",
        "➕ Serial davomiga qo'shish",
        "🧩 Fasllarga bo'lish",
        "🤖 Auto fasllar",
        "➕ Ijtimoiy tarmoq qo'shish",
        "➖ Ijtimoiy tarmoq uzish",
        "📋 Ijtimoiy tarmoqlar ro'yxati",
        "➕ Qidirish havolasini qo'shish",
        "♻️ Qidirish havolasini almashtirish",
        "🧹 Qidirish havolasini o'chirish",
        "📋 Qidirish holati",
        "🔛 Himoyani yoqish",
        "🔘 Himoyani o'chirish",
        "⏱ Vaqtni sozlash",
        "📋 Himoya holati",
        "➕ Ruxsat berish",
        "➖ Ruxsatni olish",
        "📄 Ro'yxat",
        "📋 To'lov guruhlari ro'yxati",
    }
    if text in menu_override_texts:
        # State'ni o'chirmaymiz: submenu tugmalari o'z handleriga tushishi kerak.
        await handle_admin_text(message)
        return

    # Har qanday faol jarayonda Cancel/Back avval ushlanadi.
    if text == "❌ Cancel":
        if action in {"payment_menu", "payment_card_add", "payment_card_remove", "payment_card_on", "payment_card_off"}:
            await reset_to_premium_admin(admin_id)
        elif action in {"admin_add", "admin_remove"}:
            admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
            await safe_send(admin_id, "👮 Admin menyusi.", reply_markup=build_admin_admin_kb())
        elif action == "tmdb_rename":
            sid = safe_text(st.get("session_id")) if st else None
            if sid:
                _tmdb_clear_session(sid)
            await reset_to_main_admin(admin_id)
        elif action in {"account_add_channel", "account_remove_channel", "account_save", "account_enter", "publish_channel_add", "publish_channel_replace", "publish_channel_remove", "publish_channel_status", "payment_group_add", "payment_group_remove", "publish_channel_menu", "groups_menu", "join_monitor_menu", "backup_source_menu", "payment_groups_menu"}:
            await reset_to_main_admin(admin_id)
        elif action == "account_menu":
            await reset_to_main_admin(admin_id)
        elif action == "series_settings_menu":
            await reset_to_main_admin(admin_id)
        elif action == "settings_menu":
            await reset_to_main_admin(admin_id)
        elif action in {"movie_replace", "add_movie", "add_nameless", "add_group", "remove_group", "add_join", "remove_join", "remove_movie", "broadcast", "add_series", "publish_old", "caption_fix", "manual_wait_button_nameless", "set_watch_bot_link"}:
            await reset_to_main_admin(admin_id)
        elif action in {"series_replace", "series_continue", "season_split"}:
            await reset_to_series_settings_admin(admin_id)
        else:
            await reset_to_main_admin(admin_id)
        return

    if text == "↩️ Orqaga":
        if action in {"payment_menu", "payment_card_add", "payment_card_remove", "payment_card_on", "payment_card_off"}:
            await reset_to_premium_admin(admin_id)
        elif action in {"admin_add", "admin_remove"}:
            admin_states[admin_id] = {"action": "admin_menu", "step": "menu"}
            await safe_send(admin_id, "👮 Admin menyusi.", reply_markup=build_admin_admin_kb())
        elif action in {"account_add_channel", "account_remove_channel", "account_save", "account_enter", "publish_channel_add", "publish_channel_replace", "publish_channel_remove", "publish_channel_status", "payment_group_add", "payment_group_remove", "publish_channel_menu", "groups_menu", "join_monitor_menu", "backup_source_menu", "payment_groups_menu"}:
            admin_states[admin_id] = {"action": "account_menu", "step": "menu"}
            await safe_send(admin_id, "📡 Kanallar menyusi.", reply_markup=admin_channels_kb())
        elif action == "account_menu":
            await reset_to_main_admin(admin_id)
        elif action == "series_settings_menu":
            await reset_to_settings_admin(admin_id)
        elif action == "settings_menu":
            await reset_to_main_admin(admin_id)
        elif action in {"series_replace", "series_continue", "season_split"}:
            await reset_to_series_settings_admin(admin_id)
        else:
            await reset_to_main_admin(admin_id)
        return

    if action == "account_menu" and step == "menu":
        if text in ACCOUNT_MENU_TEXTS:
            await handle_admin_text(message)
        else:
            await safe_send(admin_id, admin_unknown_input_message(action, step, text), reply_markup=admin_channels_kb())
        return

    if action in {"settings_menu", "series_settings_menu", "copyright_menu", "admin_menu", "reklama_menu"} and step == "menu":
        await handle_admin_text(message)
        return

    if action == "set_publish_channel" and step == "wait_channel":
        channel = normalize_channel_input(text)
        if not channel:
            await safe_send(admin_id, "Kanal noto'g'ri.", reply_markup=admin_cancel_kb())
            return
        existing = await settings_get("publish_channel")
        if existing:
            await safe_send(admin_id, f"Publish channel allaqachon mavjud: {existing}", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        if not await is_bot_admin_in_channel(channel):
            await safe_send(admin_id, f"⚠️ Bot ushbu kanalda admin emas yoki kanal topilmadi: {channel}", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        await settings_set("publish_channel", channel)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"✅ Publish channel saqlandi: {channel}", reply_markup=admin_settings_kb())
        await load_pending_publish_jobs()
        return

    if action == "fix_post" and step == "wait_code":
        code = text.strip()
        post = await get_publish_post(code)
        if not post:
            # publish_posts da yo'q bo'lsa ham, movies/series da bor bo'lishi mumkin
            mv = await get_movie_db(code)
            meta = await get_series_meta(code)
            if not mv and not meta:
                await safe_send(admin_id, f"❌ Bunday kod topilmadi: {code}", reply_markup=admin_settings_kb())
                admin_states.pop(admin_id, None)
                return
            kind = "movie" if mv else "series"
            status = "post_yoq"
            reason = "Hali post qilinmagan"
            admin_nomi = None
        else:
            kind = post[0]
            status = post[2]
            reason = post[6]
            admin_nomi = safe_text(post[3]) if post[3] else None  # title = admin belgilagan nom

        if kind == "nameless":
            await safe_send(admin_id, "Nomsiz postda tuzatish kerak emas.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return

        # Hozirgi kino/serial nomini ham ko'rsatamiz
        current_name = "-"
        if kind == "movie":
            mv = await get_movie_db(code)
            if mv:
                current_name = safe_text(mv[0]) or "-"
        else:
            meta = await get_series_meta(code)
            if meta:
                current_name = safe_text(meta[0]) or "-"

        info_lines = [
            f"✅ Topildi!",
            f"📋 Tur: {'Film' if kind == 'movie' else 'Serial'}",
            f"🔖 Kod: {code}",
            f"📌 Hozirgi nom: {current_name}",
        ]
        if admin_nomi:
            info_lines.append(f"✏️ Admin belgilagan nomi: {admin_nomi}")
        # original_title (TMDB da saqlangan nom) — tarjima qilinmagan
        if kind == "movie":
            orig_t = await get_movie_original_title(code)
        else:
            orig_t = await get_series_original_title(code)
        if orig_t:
            info_lines.append(f"🔤 Original nom: {orig_t}")
        info_lines.append(f"📊 Post holati: {status}")
        if reason:
            info_lines.append(f"⚠️ Sabab: {reason}")
        info_lines.append("")
        info_lines.append("Endi original inglizcha nom yuboring (qidirish uchun):")

        admin_states[admin_id] = {"action": "fix_post", "step": "wait_original_title", "code": code, "kind": kind}
        await safe_send(admin_id, "\n".join(info_lines), reply_markup=admin_cancel_kb())
        return

    if action == "fix_post" and step == "wait_original_title":
        original_title = safe_text(text)
        if not original_title:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin.", reply_markup=admin_cancel_kb())
            return

        code = safe_text(st.get("code"))
        kind = safe_text(st.get("kind"))
        if not code or kind not in {"movie", "series"}:
            await safe_send(
                admin_id,
                "⚠️ Post holati buzilgan. Qaytadan kod yuborib ko'ring.",
                reply_markup=admin_settings_kb(),
            )
            admin_states.pop(admin_id, None)
            return

        old = await get_publish_post(code)
        old_channel = safe_text(old[7]) if old else ""
        old_message_id = old[8] if old else None

        session_id, session = await _tmdb_start_selection_session(
            admin_id,
            "fix_post",
            kind,
            original_title,
            {
                "code": code,
                "kind": kind,
                "original_title": original_title,
                "old_channel": old_channel,
                "old_message_id": old_message_id,
                "prompt_chat_id": admin_id,
                "prompt_message_id": None,
            },
        )
        session["payload"]["prompt_chat_id"] = admin_id
        _tmdb_store_session(session_id, session)

        text_to_send, kb = await _tmdb_render_choice_message(session)
        sent = await safe_send(admin_id, text_to_send, reply_markup=kb)
        if sent:
            session["payload"]["prompt_message_id"] = sent.message_id
            _tmdb_store_session(session_id, session)

        admin_states[admin_id] = {
            "action": "fix_post_tmdb",
            "step": "choice",
            "session_id": session_id,
            "code": code,
            "kind": kind,
        }
        return

    if action == "rename_post" and step == "wait_code":
        code = text.strip()
        mv = await get_movie_db(code)
        meta = await get_series_meta(code)
        if not mv and not meta:
            await safe_send(admin_id, f"❌ Bunday kod topilmadi: {code}", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        kind = "movie" if mv else "series"
        current_name = safe_text(mv[0]) if mv else safe_text(meta[0]) if meta else "-"
        post = await get_publish_post(code)
        admin_nomi = safe_text(post[3]) if post and post[3] else None
        info = [
            f"📌 Hozirgi nom: {current_name or '-'}",
        ]
        if admin_nomi:
            info.append(f"✏️ Admin belgilagan nomi: {admin_nomi}")
        info.append("Yangi nomni yuboring:")
        admin_states[admin_id] = {"action": "rename_post", "step": "wait_new_name", "code": code, "kind": kind}
        await safe_send(admin_id, "\n".join(info), reply_markup=admin_cancel_kb())
        return

    if action == "rename_post" and step == "wait_new_name":
        new_name = safe_text(text)
        if not new_name:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin.", reply_markup=admin_cancel_kb())
            return
        code = safe_text(st.get("code"))
        kind = safe_text(st.get("kind"))
        ok = await apply_manual_title_fix(code, kind, new_name)
        # publish_posts title maydonini ham yangilaymiz (admin nomi sifatida)
        if ok:
            await update_publish_post_status(code, title=new_name)
        admin_states.pop(admin_id, None)
        if ok:
            await safe_send(admin_id, f"✅ Nom yangilandi: {new_name}", reply_markup=admin_settings_kb())
        else:
            await safe_send(admin_id, "Nom yangilashda xatolik.", reply_markup=admin_settings_kb())
        return

    if action == "copyright_add" and step == "wait_user_id":
        try:
            user_id = int(text.strip())
        except Exception:
            await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_flow_kb())
            return
        added = await add_copyright_allow_user(user_id)
        admin_states.pop(admin_id, None)
        if added:
            await safe_send(admin_id, f"✅ Ruxsat berildi: {user_id}", reply_markup=admin_copyright_menu_kb())
        else:
            await safe_send(admin_id, f"User oldinroq ro'yxatda bor edi: {user_id}", reply_markup=admin_copyright_menu_kb())
        return

    if action == "copyright_remove" and step == "wait_user_id":
        try:
            user_id = int(text.strip())
        except Exception:
            await safe_send(admin_id, "User ID faqat son bo'lsin.", reply_markup=admin_flow_kb())
            return
        removed = await remove_copyright_allow_user(user_id)
        admin_states.pop(admin_id, None)
        if removed:
            await safe_send(admin_id, f"✅ Ruxsat olib tashlandi: {user_id}", reply_markup=admin_copyright_menu_kb())
        else:
            await safe_send(admin_id, f"User ro'yxatda topilmadi: {user_id}", reply_markup=admin_copyright_menu_kb())
        return

    # --- GROUPS ---
    if action == "add_group" and step == "wait_link":
        invite = make_tg_url(text) or text
        admin_states[admin_id] = {"action": "add_group", "step": "wait_chatid", "invite": invite}
        await safe_send(admin_id, "Endi chat_id yuboring (masalan: -1001234567890).", reply_markup=admin_flow_kb())
        return

    if action == "add_group" and step == "wait_chatid":
        invite = st.get("invite")
        try:
            chat_id = str(int(text))
        except Exception:
            if re.fullmatch(r"-?\d{5,}", text):
                chat_id = text
            else:
                await safe_send(admin_id, "Chat ID noto'g'ri.", reply_markup=admin_flow_kb())
                return
        try:
            try:
                ch = await bot.get_chat(chat_id)
                username = getattr(ch, "username", None)
                title = getattr(ch, "title", None)
            except Exception:
                username = None
                title = None
            await add_group_db(chat_id, username, title, invite)
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"Guruh saqlandi: {chat_id}", reply_markup=admin_main_kb())
        except Exception:
            logger.exception("add_group error")
            await safe_send(admin_id, "Guruh saqlashda xatolik.", reply_markup=admin_main_kb())
        return

    if action == "remove_group" and step == "wait_chatid":
        admin_states.pop(admin_id, None)
        await remove_group_db(text)
        await safe_send(admin_id, f"Guruh o'chirildi: {text}", reply_markup=admin_main_kb())
        return

    if action == "add_join" and step == "wait_link":
        invite = make_tg_url(text) or text
        admin_states[admin_id] = {"action": "add_join", "step": "wait_chatid", "invite": invite}
        await safe_send(admin_id, "Endi monitoring chat_id yuboring.", reply_markup=admin_flow_kb())
        return

    if action == "add_join" and step == "wait_chatid":
        invite = st.get("invite")
        try:
            chat_id = str(int(text))
        except Exception:
            if re.fullmatch(r"-?\d{5,}", text):
                chat_id = text
            else:
                await safe_send(admin_id, "Chat ID noto'g'ri.", reply_markup=admin_flow_kb())
                return
        await add_join_monitored_db(chat_id, invite)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"Monitoring qo'shildi: {chat_id}", reply_markup=admin_main_kb())
        return

    if action == "remove_join" and step == "wait_chatid":
        admin_states.pop(admin_id, None)
        await remove_join_monitored_db(text)
        await safe_send(admin_id, f"Monitoring o'chirildi: {text}", reply_markup=admin_main_kb())
        return

    # --- SHARE LINK ---
    if action == "set_share" and step == "wait_share":
        await settings_set("codes_link", text.strip())
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"Share link saqlandi: {text.strip()}", reply_markup=admin_main_kb())
        return

    if action == "set_watch_bot_link" and step == "wait_link":
        new_link = safe_text(text)
        if not new_link:
            await safe_send(admin_id, "Havola bo'sh bo'lmasin.", reply_markup=admin_cancel_kb())
            return
        # Faqat 1 ta ruxsat: avval tekshiramiz
        existing = safe_text(await settings_get("watch_bot_link"))
        if existing:
            await safe_send(
                admin_id,
                f"❌ Avval joriy havolani o'chiring!\nJoriy: <code>{html.escape(existing)}</code>\n\n"
                "O'chirish uchun: <b>❌ Ko'rish havolasini o'chirish</b>",
                reply_markup=admin_settings_kb(),
            )
            admin_states.pop(admin_id, None)
            return
        # Saqlaymiz
        await settings_set("watch_bot_link", new_link)
        settings_cache["watch_bot_link"] = new_link
        admin_states.pop(admin_id, None)

        # Barcha publish_posts inline buttonlarini yangilaymiz
        progress_msg = await safe_send(admin_id, "⏳ Barcha postlar yangilanmoqda...")
        success_count = 0
        fail_count = 0
        fail_reasons: List[str] = []
        try:
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute(
                    "SELECT kind, code, channel_id, message_id FROM publish_posts WHERE status='published' AND channel_id IS NOT NULL AND message_id IS NOT NULL"
                )
                published_rows = await cur.fetchall()
        except Exception as exc:
            published_rows = []
            fail_reasons.append(str(exc))

        total = len(published_rows)
        for idx, (kind, code, channel_id, message_id) in enumerate(published_rows, start=1):
            try:
                new_kb = build_public_inline_kb(safe_text(kind), safe_text(code))
                await bot.edit_message_reply_markup(
                    chat_id=safe_text(channel_id),
                    message_id=int(message_id),
                    reply_markup=new_kb,
                )
                success_count += 1
            except Exception as exc:
                fail_count += 1
                err_str = str(exc)[:80]
                if err_str not in fail_reasons:
                    fail_reasons.append(err_str)
            if idx % 30 == 0 and progress_msg:
                try:
                    await progress_msg.edit_text(f"⏳ {idx}/{total} yangilanmoqda...")
                except Exception:
                    pass
            await asyncio.sleep(0.05)

        result_lines = [
            f"✅ Ko'rish havolasi saqlandi: <code>{html.escape(new_link)}</code>",
            f"📊 Postlar: {success_count}/{total} muvaffaqiyatli yangilandi",
        ]
        if fail_count:
            result_lines.append(f"⚠️ Xatolik: {fail_count} ta post yangilanmadi")
            if fail_reasons:
                result_lines.append(f"Sabab: {'; '.join(fail_reasons[:3])}")
        if progress_msg:
            try:
                await progress_msg.edit_text("\n".join(result_lines), parse_mode="HTML")
            except Exception:
                await safe_send(admin_id, "\n".join(result_lines), reply_markup=admin_settings_kb())
        else:
            await safe_send(admin_id, "\n".join(result_lines), reply_markup=admin_settings_kb())
        return

    if action == "remove_share" and step == "confirm":
        await settings_set("codes_link", "")
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, "Share link o'chirildi.", reply_markup=admin_main_kb())
        return

    if action == "publish_channel_replace" and step == "confirm":
        if text == "Yo'q":
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "✅ Publish channel o'zgartirish bekor qilindi.", reply_markup=admin_settings_kb())
            return
        if text == "Ha":
            admin_states[admin_id] = {"action": "publish_channel_replace", "step": "wait_channel"}
            await safe_send(admin_id, "Yangi publish channel username yoki id yuboring.", reply_markup=admin_flow_kb())
            return
        await safe_send(admin_id, "Ha yoki Yo'q ni tanlang.", reply_markup=admin_flow_kb())
        return

    if action == "publish_channel_replace" and step == "wait_channel":
        channel = normalize_channel_input(text)
        if not channel:
            await safe_send(admin_id, "Kanal noto'g'ri.", reply_markup=admin_flow_kb())
            return
        if not await is_bot_admin_in_channel(channel):
            await safe_send(admin_id, "Bot bu kanalda admin emas. Avval admin qiling va qayta urinib ko'ring.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        old_channel = safe_text(await settings_get("publish_channel"))
        await settings_set("publish_channel", channel)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"✅ Publish channel yangilandi: {channel}", reply_markup=admin_settings_kb())
        if old_channel and old_channel != channel:
            await transfer_publish_posts(old_channel, channel)
        return

    if action == "account_menu":
        await handle_admin_text(message)
        return
    # --- YANGI AMALLAR ---
    if action == "publish_old" and step == "wait_code":
        code = text.strip()
        if code == "+++":
            queued, skipped = await queue_old_content_for_publish()
            admin_states.pop(admin_id, None)
            await safe_send(
                admin_id,
                f"✅ Eski kontentlar navbatga qo'yildi.\nNavbatga qo'yildi: {queued}\nO'tkazib yuborildi: {skipped}",
                reply_markup=admin_settings_kb(),
            )
            return
        if not re.fullmatch(r"\d+", code):
            await safe_send(admin_id, "Kod faqat son bo'lsin yoki +++ yozing.", reply_markup=admin_flow_kb())
            return
        if await get_movie_db(code):
            post = await get_publish_post(code)
            if post and safe_text(post[2]) == "published":
                await safe_send(admin_id, "Bu kino allaqachon post qilingan.", reply_markup=admin_settings_kb())
                admin_states.pop(admin_id, None)
                return
            data = await get_movie_db(code)
            await queue_publish("movie", code, source_title=data[0] if data else None)
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"✅ Kino navbatga qo'yildi: {code}", reply_markup=admin_settings_kb())
            return
        if await get_series_meta(code):
            post = await get_publish_post(code)
            if post and safe_text(post[2]) == "published":
                await safe_send(admin_id, "Bu serial allaqachon post qilingan.", reply_markup=admin_settings_kb())
                admin_states.pop(admin_id, None)
                return
            meta = await get_series_meta(code)
            await queue_publish("series", code, source_title=meta[0] if meta else None)
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"✅ Serial navbatga qo'yildi: {code}", reply_markup=admin_settings_kb())
            return
        await safe_send(admin_id, "Bunday kino yoki serial topilmadi.", reply_markup=admin_settings_kb())
        admin_states.pop(admin_id, None)
        return

    # FIX: publish_old confirm stepi — post menyu orqali kelganida "ha/yo'q" javobi
    if action == "publish_old" and step == "confirm":
        lowered = text.strip().lower()
        if lowered in {"ha", "yes", "✅ Ha"}:
            queued, skipped = await queue_old_content_for_publish()
            admin_states.pop(admin_id, None)
            await safe_send(
                admin_id,
                f"✅ Barcha eski kontentlar navbatga qo'yildi.\nNavbatga qo'yildi: {queued}\nO'tkazib yuborildi: {skipped}",
                reply_markup=admin_settings_kb(),
            )
        else:
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "❌ Bekor qilindi.", reply_markup=admin_settings_kb())
        return

    if action == "caption_fix" and step == "wait_code":
        code = text.strip()
        movie = await get_movie_db(code)
        post = await get_publish_post(code)
        if not movie or movie[0] is None:
            await safe_send(admin_id, "Bunday namli kino topilmadi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        if not post or safe_text(post[0]) != "movie" or safe_text(post[2]) != "published":
            await safe_send(admin_id, "Bu kino hali post qilinmagan yoki caption o'zgartirishga tayyor emas.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        admin_states[admin_id] = {"action": "caption_fix", "step": "wait_caption", "code": code}
        await safe_send(admin_id, "Yangi caption/izohni yuboring.", reply_markup=admin_flow_kb())
        return

    if action == "caption_fix" and step == "wait_caption":
        new_caption = safe_text(text)
        if not new_caption:
            await safe_send(admin_id, "Caption bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        code = st.get("code")
        ok = await edit_published_movie_caption(code, new_caption)
        if not ok:
            await safe_send(admin_id, "Captionni yangilashda xatolik bo'ldi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        await safe_send(admin_id, f"✅ Caption yangilandi. Kod: {code}", reply_markup=admin_settings_kb())
        admin_states.pop(admin_id, None)
        return

    # ===================== PREVIEW SOZLASH =====================
    if action == "preview_sozlash" and step == "wait_code":
        code = text.strip()
        meta = await get_series_meta(code)
        if not meta:
            await safe_send(admin_id, f"❌ Bunday serial topilmadi: {code}\nFaqat seriyallar uchun ishlaydi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        title = safe_text(meta[0]) or "-"
        cached = await get_series_preview_cache(code)
        poster_url = safe_text(cached[2]) if cached and len(cached) > 2 else None
        cached_file_id = safe_text(cached[3]) if cached and len(cached) > 3 else None
        cached_local_path = safe_text(cached[4]) if cached and len(cached) > 4 else None
        cached_backup_message_id = int(cached[6]) if cached and len(cached) > 6 and cached[6] is not None else None
        has_preview = bool(poster_url or cached_file_id or cached_local_path or cached_backup_message_id)
        stored_original = await get_series_original_title(code)
        status_line = "✅ Preview mavjud" if has_preview else "❌ Preview yo'q"
        admin_states[admin_id] = {
            "action": "preview_sozlash", "step": "wait_media_or_name", "code": code, "current_title": title,
        }
        orig_line = f"\n🔤 Original nom: <code>{html.escape(stored_original)}</code>" if stored_original else ""
        await safe_send(
            admin_id,
            f"📺 Serial: <b>{html.escape(title)}</b>\n🔖 Kod: <code>{code}</code>{orig_line}\n{status_line}\n\n"
            "Preview o'rnatish uchun:\n"
            "• 🖼 <b>Rasm yuboring</b> — shu rasm to'g'ridan preview bo'ladi\n"
            "• ✍️ <b>Nom yuboring</b> — ma'lumotlar bazasidan qidirib topadi",
            reply_markup=admin_cancel_kb(),
        )
        return

    if action == "preview_sozlash" and step == "wait_media_or_name":
        code = safe_text(st.get("code"))
        current_title = safe_text(st.get("current_title")) or code
        if not code:
            await safe_send(admin_id, "Xatolik: kod topilmadi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return

        # Admin rasm yuborgan bo'lsa — to'g'ridan preview sifatida saqlash
        if message.photo:
            photo_file_id = message.photo[-1].file_id
            try:
                # Backup kanalga yuboramiz
                backup_channels = await get_active_backup_channel_ids()
                backup_chat_id = backup_channels[0] if backup_channels else None
                backup_file_id: Optional[str] = None
                backup_msg_id: Optional[int] = None
                backup_chat_id_saved: Optional[str] = None

                meta = await get_series_meta(code)
                final_title = current_title

                if backup_chat_id:
                    try:
                        backup_sent = await bot.send_photo(
                            backup_chat_id,
                            photo_file_id,
                            caption=f"preview:{code}:{final_title}",
                            parse_mode=None,
                        )
                        if backup_sent and getattr(backup_sent, "photo", None):
                            backup_file_id = backup_sent.photo[-1].file_id
                            backup_chat_id_saved = str(backup_chat_id)
                            backup_msg_id = backup_sent.message_id
                    except Exception:
                        logger.exception("preview_sozlash (manual photo): backup yuborishda xatolik")

                await upsert_series_preview_cache_full(
                    code,
                    final_title,
                    poster_url=None,
                    poster_file_id=backup_file_id or photo_file_id,
                    poster_local_path=None,
                    preview_backup_chat_id=backup_chat_id_saved,
                    preview_backup_message_id=backup_msg_id,
                    manually_set=True,
                    force_reset=True,
                )
                admin_states.pop(admin_id, None)
                result_lines = [
                    "✅ Preview saqlandi (qo'lda rasm)!",
                    f"📺 Serial: <b>{html.escape(final_title)}</b>",
                    f"🔖 Kod: <code>{html.escape(code)}</code>",
                ]
                if backup_chat_id_saved and backup_msg_id:
                    result_lines.append("💾 Backup ga saqlandi")
                else:
                    result_lines.append("⚠️ Backup kanal topilmadi — faqat file_id saqlandi")
                await safe_send(admin_id, "\n".join(result_lines), reply_markup=admin_settings_kb())
            except Exception:
                logger.exception("preview_sozlash manual photo save failed")
                await safe_send(admin_id, "⚠️ Preview saqlashda xatolik.", reply_markup=admin_settings_kb())
                admin_states.pop(admin_id, None)
            return

        # Admin matn yuborgan bo'lsa — TMDb session
        search_name = safe_text(text) if message.text else ""
        if not search_name:
            await safe_send(admin_id, "Rasm yoki qidiruv uchun nom yuboring.", reply_markup=admin_cancel_kb())
            return
        session_id, session = await _tmdb_start_selection_session(
            admin_id,
            "preview_sozlash",
            "series",
            search_name,
            {
                "code": code,
                "kind": "series",
                "original_title": search_name,
                "current_title": current_title,
                "old_channel": None,
                "old_message_id": None,
                "prompt_chat_id": admin_id,
                "prompt_message_id": None,
            },
        )
        session["payload"]["prompt_chat_id"] = admin_id
        _tmdb_store_session(session_id, session)
        text_to_send, kb = await _tmdb_render_choice_message(session)
        sent = await safe_send(admin_id, text_to_send, reply_markup=kb)
        if sent:
            session["payload"]["prompt_message_id"] = sent.message_id
            _tmdb_store_session(session_id, session)
        admin_states[admin_id] = {
            "action": "preview_sozlash_tmdb",
            "step": "choice",
            "session_id": session_id,
            "code": code,
            "kind": "series",
            "origin": "preview_sozlash",
        }
        return

    if action == "fix_post" and step == "wait_new_caption":
        code = st.get("code")
        new_caption = safe_text(text)
        if not new_caption:
            await safe_send(admin_id, "Caption bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        post = await get_publish_post(code)
        if not post:
            await safe_send(admin_id, "Post topilmadi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        kind = safe_text(post[0])
        channel_id = safe_text(post[7])
        message_id = post[8]
        try:
            if kind == "movie":
                await bot.edit_message_caption(chat_id=channel_id, message_id=int(message_id), caption=new_caption, parse_mode="HTML", reply_markup=build_public_inline_kb(kind, code))
            else:
                await bot.edit_message_text(chat_id=channel_id, message_id=int(message_id), text=new_caption, parse_mode="HTML", reply_markup=build_public_inline_kb(kind, code), disable_web_page_preview=True)
            await update_publish_post_status(code, caption=new_caption)
            await safe_send(admin_id, f"✅ Post yangilandi. Kod: {code}", reply_markup=admin_settings_kb())
        except Exception:
            logger.exception("fix_post update failed")
            await safe_send(admin_id, "Post yangilashda xatolik bo'ldi.", reply_markup=admin_settings_kb())
        admin_states.pop(admin_id, None)
        return

    if action == "manual_wait_button_nameless" and step == "wait_code":
        code = text.strip()
        movie = await get_movie_db(code)
        if not movie or movie[0] is not None:
            await safe_send(admin_id, "Bunday nomsiz kod topilmadi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        post = await get_publish_post(code)
        if post and safe_text(post[0]) == "nameless" and safe_text(post[2]) == "published":
            admin_states[admin_id] = {"action": "manual_wait_button_nameless", "step": "confirm_replace", "code": code}
            await safe_send(admin_id, "Bu nameless allaqachon post qilingan. Video/rasmini almashtirasizmi?", reply_markup=build_yes_no_inline_kb("nm_replace", code))
            return
        admin_states[admin_id] = {"action": "manual_wait_button_nameless", "step": "wait_media", "code": code, "replace_existing": False}
        await safe_send(admin_id, "Post qilish uchun video yoki rasm yuboring.", reply_markup=admin_flow_kb())
        return

    if action == "manual_wait_button_nameless" and step == "wait_media":
        code = st.get("code")
        replace_existing = bool(st.get("replace_existing"))
        ok = await publish_manual_wait_button_nameless_from_message(code, message, replace_existing=replace_existing)
        if not ok:
            await safe_send(admin_id, "Nomsizni post qilishda xatolik bo'ldi.", reply_markup=admin_settings_kb())
            admin_states.pop(admin_id, None)
            return
        await safe_send(admin_id, f"✅ Nomsiz post qilindi. Kod: {code}", reply_markup=admin_settings_kb())
        admin_states.pop(admin_id, None)
        return

    if action == "account_add_channel" and step == "wait_channel":
        channel = normalize_channel_input(text)
        if not channel:
            await safe_send(admin_id, "Kanal noto'g'ri.", reply_markup=admin_flow_kb())
            return
        info = await get_chat_info(channel)
        if not info.get("ok"):
            await safe_send(admin_id, "Channel topilmadi yoki bot kira olmadi.", reply_markup=admin_channels_kb())
            admin_states.pop(admin_id, None)
            return
        result = info.get("result", {})
        title = result.get("title")
        username = result.get("username")
        if await is_bot_admin_in_channel(channel):
            await add_managed_channel_db(channel, title, username, purpose="storage", status="active")
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"✅ Channel qo'shildi: {channel}", reply_markup=admin_channels_kb())
        else:
            await add_managed_channel_db(channel, title, username, purpose="storage", status="pending")
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"⚠️ Channel pending holatga qo'shildi: {channel}\nBotga admin huquqi berilgach avtomatik aktivlashadi.", reply_markup=admin_channels_kb())
        return

    if action == "account_remove_channel" and step == "wait_channel":
        channel = normalize_channel_input(text)
        await remove_managed_channel_db(channel)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"✅ Channel o'chirildi: {channel}", reply_markup=admin_channels_kb())
        return

    if action == "account_save" and step == "confirm":
        if text == "Yo'q":
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "Backup saqlash bekor qilindi.", reply_markup=admin_channels_kb())
            return
        if text == "Ha":
            if not await get_active_backup_channel_ids():
                admin_states.pop(admin_id, None)
                await safe_send(admin_id, "Avval zaxira kanal qo'shing. Keyin yana 💾 Akkountga saqlash ni bosing.", reply_markup=admin_channels_kb())
                return
            admin_states.pop(admin_id, None)
            ok = await export_account_snapshot_to_channels()
            if not ok:
                await safe_send(admin_id, "Snapshot saqlashda xatolik bo'ldi.", reply_markup=admin_channels_kb())
            else:
                await safe_send(admin_id, "✅ Akkount saqlandi. Agar jarayon to‘xtasa, keyingi bosishda shu joyidan davom etadi.", reply_markup=admin_channels_kb())
            return
        await safe_send(admin_id, "Ha yoki Yo'q ni tanlang.", reply_markup=admin_flow_kb())
        return

    if action == "account_enter" and step == "wait_channel":
        channel = normalize_channel_input(text)
        if not channel:
            await safe_send(admin_id, "Kanal noto'g'ri.", reply_markup=admin_flow_kb())
            return
        row = await get_managed_channel_db(channel)
        if not row:
            await safe_send(admin_id, "Bunday channel ro'yxatda yo'q.", reply_markup=admin_channels_kb())
            admin_states.pop(admin_id, None)
            return
        if not await is_bot_admin_in_channel(channel):
            await safe_send(admin_id, "Bot bu kanalda admin emas. Adminlik berilgach qayta urinib ko'ring.", reply_markup=admin_channels_kb())
            admin_states.pop(admin_id, None)
            return
        await settings_set("publish_channel", channel)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"✅ Akkountga kirildi: {channel}", reply_markup=admin_settings_kb())
        return

    if action == "payment_group_add" and step == "wait_channel":
        channel = normalize_channel_input(text)
        if not channel:
            await safe_send(admin_id, "Kanal noto'g'ri.", reply_markup=admin_flow_kb())
            return
        info = await get_chat_info(channel)
        if not info.get("ok"):
            await safe_send(admin_id, "To'lov guruhi topilmadi yoki bot kira olmadi.", reply_markup=admin_payment_groups_kb())
            admin_states.pop(admin_id, None)
            return
        result = info.get("result", {})
        title = result.get("title")
        username = result.get("username")
        if await is_bot_admin_in_channel(channel):
            await add_managed_channel_db(channel, title, username, purpose="payment", status="active")
            await safe_send(admin_id, f"✅ To'lov guruhi qo'shildi: {channel}", reply_markup=admin_payment_groups_kb())
        else:
            await add_managed_channel_db(channel, title, username, purpose="payment", status="pending")
            await safe_send(admin_id, f"⚠️ To'lov guruhi pending holatda qo'shildi: {channel}", reply_markup=admin_payment_groups_kb())
        admin_states.pop(admin_id, None)
        return

    if action == "payment_group_remove" and step == "wait_channel":
        channel = normalize_channel_input(text)
        await remove_managed_channel_db(channel)
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, f"✅ To'lov guruhi o'chirildi: {channel}", reply_markup=admin_payment_groups_kb())
        return

    # --- ODDIY KINO QO'SHISH ---
    if action == "simple_movie_add" and step == "wait_media":
        file_id, file_type = extract_media_from_message(message)
        if not file_id or not file_type:
            await safe_send(admin_id, "Kino uchun media yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {
            "action": "simple_movie_add",
            "step": "wait_title",
            "file_id": file_id,
            "file_type": file_type,
            "source_chat_id": str(message.chat.id),
            "source_message_id": message.message_id,
        }
        await safe_send(admin_id, "Kino nomini yuboring:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_title":
        title = safe_text(text)
        if not title:
            await safe_send(admin_id, "Kino nomi bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_language", "title": title}
        await safe_send(admin_id, "Kino tilini yuboring:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_language":
        language = normalize_language_input(text)
        if not language:
            await safe_send(admin_id, "Kino tilini yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_quality", "language": language}
        await safe_send(admin_id, "Kino sifatini yuboring. Masalan: 1080 yoki 720:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_quality":
        quality = normalize_quality_input(text)
        if not quality:
            await safe_send(admin_id, "Sifatni yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_genre", "quality": quality}
        await safe_send(admin_id, "Kino janrini yuboring:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_genre":
        genre = safe_text(text)
        if not genre:
            await safe_send(admin_id, "Janrni yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_country", "genre": genre}
        await safe_send(admin_id, "Kino davlatini yuboring:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_country":
        country = safe_text(text)
        if not country:
            await safe_send(admin_id, "Davlatni yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_year", "country": country}
        await safe_send(admin_id, "Kino yilini yuboring:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_year":
        year = re.sub(r"[^\d]", "", text)
        if not year:
            await safe_send(admin_id, "Yilni yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {**st, "step": "wait_description", "year": year}
        await safe_send(admin_id, "Kino izohini yuboring. O'tkazib yuborish uchun '-' yozing:", reply_markup=admin_flow_kb())
        return

    if action == "simple_movie_add" and step == "wait_description":
        description = None if text.strip() == "-" else safe_text(text)
        admin_states[admin_id] = {**st, "step": "confirm_publish", "description": description}
        await safe_send(admin_id, "Kanalga ham joylansinmi?", reply_markup=admin_yes_no_kb())
        return

    if action == "simple_movie_add" and step == "confirm_publish":
        if text.lower() in {"ha", "yes", "ok", "✅ ha"}:
            admin_states[admin_id] = {**st, "step": "wait_preview_media", "publish_to_channel": True}
            await safe_send(admin_id, "Kino posti uchun preview media yuboring:", reply_markup=admin_flow_kb())
            return
        if text.lower() in {"yoq", "yo'q", "no", "n", "❌ yo'q"}:
            await finalize_simple_movie_add(admin_id, {**st, "publish_to_channel": False}, preview_message=None)
            admin_states.pop(admin_id, None)
            return
        await safe_send(admin_id, "Ha yoki yoq tanlang.", reply_markup=admin_yes_no_kb())
        return

    if action == "simple_movie_add" and step == "wait_preview_media":
        preview_file_id, preview_file_type = extract_media_from_message(message)
        if not preview_file_id or not preview_file_type:
            await safe_send(admin_id, "Preview uchun media yuboring.", reply_markup=admin_flow_kb())
            return
        await finalize_simple_movie_add(admin_id, {**st, "publish_to_channel": True, "preview_file_id": preview_file_id, "preview_file_type": preview_file_type, "preview_chat_id": str(message.chat.id), "preview_message_id": message.message_id}, preview_message=message)
        admin_states.pop(admin_id, None)
        return

    # --- KINO QO'SHISH ---
    if action == "add_movie" and step == "wait_media":
        file_id, file_type = extract_media_from_message(message)
        if not file_id or not file_type:
            await safe_send(admin_id, "Video, rasm yoki fayl yuboring.", reply_markup=admin_flow_kb())
            return
        admin_states[admin_id] = {
            "action": "add_movie",
            "step": "wait_title",
            "file_id": file_id,
            "file_type": file_type,
        }
        await safe_send(admin_id, "Kino nomini ingliz tilida yuboring. Masalan: Avatar The Way of Water", reply_markup=admin_flow_kb())
        return

    if action == "add_movie" and step == "wait_title":
        title = safe_text(text)
        if not title:
            await safe_send(admin_id, "Kino nomi bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        st.update({"step": "wait_quality", "title": title})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Kino sifatini yuboring. Masalan: 1080 yoki 720", reply_markup=admin_flow_kb())
        return

    if action == "add_movie" and step == "wait_quality":
        quality = normalize_quality_input(text)
        if not quality:
            await safe_send(admin_id, "Sifat bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return

        data = admin_states.pop(admin_id, None) or {}
        title = safe_text(data.get("title"))
        file_id = safe_text(data.get("file_id"))
        file_type = safe_text(data.get("file_type"))
        if not title or not file_id or not file_type:
            await safe_send(admin_id, "Sessiya buzildi. Qaytadan kino qo'shing.", reply_markup=admin_main_kb())
            return

        session_id, session = await _tmdb_start_selection_session(
            admin_id,
            "add_movie",
            "movie",
            title,
            {
                "title": title,
                "quality": quality,
                "file_id": file_id,
                "file_type": file_type,
                "source_chat_id": data.get("source_chat_id"),
                "source_message_id": data.get("source_message_id"),
                "local_duration_minutes": data.get("local_duration_minutes"),
            },
        )
        text_to_send, kb = await _tmdb_render_choice_message(session)
        sent = await safe_send(admin_id, text_to_send, reply_markup=kb)
        if sent:
            session["payload"]["prompt_chat_id"] = admin_id
            session["payload"]["prompt_message_id"] = sent.message_id
            _tmdb_store_session(session_id, session)

        admin_states[admin_id] = {
            "action": "add_movie_tmdb",
            "step": "choice",
            "session_id": session_id,
            "title": title,
            "quality": quality,
            "file_id": file_id,
            "file_type": file_type,
        }
        return

    # --- NOMSIZ KINO ---
    if action == "add_nameless_batch" and step == "collect_media":
        if text == "Tugatdim ✅":
            items = st.get("items", [])
            if not items:
                await safe_send(admin_id, "Hech qanday media yuborilmadi.", reply_markup=admin_main_kb())
                admin_states.pop(admin_id, None)
                return
            if not await get_active_backup_channel_ids():
                await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
                return

            saved_codes: List[str] = []
            failed_count = 0
            for idx, (file_id, file_type, src_chat, src_msg) in enumerate(items, start=1):
                try:
                    code = await allocate_numeric_code("nameless", "next_nameless_code", 1, nameless_threshold=99, nameless_floor=5000)
                    await add_movie_db(code, None, file_id, file_type, None, None, None, None, None, None, src_chat, src_msg)
                    await cache_nameless_source(code, file_id, file_type)
                    ok = await backup_nameless_to_active_storage_channels(
                        code=code,
                        file_id=file_id,
                        file_type=file_type,
                        source_chat_id=src_chat,
                        source_message_id=src_msg,
                    )
                    if ok:
                        saved_codes.append(code)
                    else:
                        failed_count += 1
                except Exception:
                    failed_count += 1
                    logger.exception("add_nameless_batch failed at item=%s", idx)

            admin_states.pop(admin_id, None)
            summary = [f"✅ Nomsiz media saqlandi: {len(saved_codes)} ta"]
            if saved_codes:
                summary.append("Kodlar: " + ", ".join(saved_codes[:50]))
            if failed_count:
                summary.append(f"⚠️ Muvaffaqiyatsiz: {failed_count} ta")
            await safe_send(admin_id, "\n".join(summary), reply_markup=admin_main_kb())
            return

        file_id, file_type = extract_media_from_message(message)
        if not file_id or not file_type:
            await safe_send(admin_id, "Video, rasm yoki fayl yuboring.", reply_markup=collect_episodes_kb())
            return
        items = st.get("items", [])
        items.append((file_id, file_type, str(message.chat.id), message.message_id))
        st["items"] = items
        st["last_action"] = "add_nameless_batch"
        admin_states[admin_id] = st
        await safe_send(admin_id, f"✅ {len(items)} ta media qabul qilindi.", reply_markup=collect_episodes_kb())
        return
    # --- SERIAL ADD ---
    if action == "add_series" and step == "collect_episodes":
        if text == "Tugatdim ✅":
            episodes = st.get("episodes", [])
            if not episodes:
                await safe_send(admin_id, "Hech qanday qism yuborilmadi.", reply_markup=admin_main_kb())
                admin_states.pop(admin_id, None)
                return
            admin_states[admin_id] = {"action": "add_series", "step": "wait_meta", "episodes": episodes}
            await safe_send(admin_id, "Serial nomini yuboring. Tilni ham qo'shishingiz mumkin: Nom — uzbek", reply_markup=admin_flow_kb())
            return

        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        else:
            await safe_send(admin_id, "Serial qismi uchun video yoki fayl yuboring.", reply_markup=collect_episodes_kb())
            return
        episodes = st.get("episodes", [])
        episodes.append((file_id, file_type, str(message.chat.id), message.message_id))
        st["episodes"] = episodes
        st["last_action"] = "add_series"
        admin_states[admin_id] = st
        await safe_send(admin_id, f"✅ {len(episodes)}-qism qabul qilindi.", reply_markup=collect_episodes_kb())
        return

    if action == "add_series" and step == "wait_meta":
        meta = safe_text(message.text)
        if not meta:
            await safe_send(admin_id, "Serial nomini yuboring.", reply_markup=admin_flow_kb())
            return
        title = meta
        language = None
        if "—" in meta:
            left, right = [p.strip() for p in meta.split("—", 1)]
            title = left
            language = normalize_language_input(right)
        elif "-" in meta:
            left, right = [p.strip() for p in meta.split("-", 1)]
            title = left
            language = normalize_language_input(right)
        if not language:
            await safe_send(admin_id, "Tilni ham yuboring. Masalan: Serial nomi — uzbek", reply_markup=admin_flow_kb())
            return
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return

        data = admin_states.pop(admin_id, None) or {}
        episodes = data.get("episodes", [])
        if not episodes:
            await safe_send(admin_id, "Hech qanday qism topilmadi.", reply_markup=admin_main_kb())
            return

        session_id, session = await _tmdb_start_selection_session(
            admin_id,
            "add_series",
            "series",
            title,
            {
                "title": title,
                "language": language,
                "episodes": episodes,
                "source_title": title,
            },
        )
        text_to_send, kb = await _tmdb_render_choice_message(session)
        sent = await safe_send(admin_id, text_to_send, reply_markup=kb)
        if sent:
            session["payload"]["prompt_chat_id"] = admin_id
            session["payload"]["prompt_message_id"] = sent.message_id
            _tmdb_store_session(session_id, session)

        admin_states[admin_id] = {
            "action": "add_series_tmdb",
            "step": "choice",
            "session_id": session_id,
            "title": title,
            "language": language,
            "episodes": episodes,
        }
        return

    # --- MOVIE REPLACE ---
    if action == "movie_replace" and step == "wait_code":
        if not re.fullmatch(r"\d+", text):
            await safe_send(admin_id, "Kod faqat son bo'lsin.", reply_markup=admin_flow_kb())
            return
        mv = await get_movie_db(text)
        if not mv:
            await safe_send(admin_id, "Bunday kino topilmadi.", reply_markup=admin_main_kb())
            admin_states.pop(admin_id, None)
            return
        admin_states[admin_id] = {"action": "movie_replace", "step": "wait_media", "code": text}
        await safe_send(admin_id, "Yangi media/video yuboring.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_media":
        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        else:
            await safe_send(admin_id, "Video yoki fayl yuboring.", reply_markup=admin_flow_kb())
            return
        st.update({"step": "wait_title", "file_id": file_id, "file_type": file_type})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi kino nomini yuboring.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_title":
        title = normalize_optional_text(text)
        if not title:
            await safe_send(admin_id, "Nom bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        st.update({"step": "wait_language", "title": title})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi tilni yuboring. Masalan: uzbek", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_language":
        language = normalize_language_input(text)
        if not language:
            await safe_send(admin_id, "Til bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        st.update({"step": "wait_quality", "language": language})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi sifatni yuboring. Masalan: 1080", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_quality":
        quality = normalize_quality_input(text)
        if not quality:
            await safe_send(admin_id, "Sifat bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        st.update({"step": "wait_genre", "quality": quality})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi janr yuboring. '-' bo'lsa bo'sh qoldiriladi.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_genre":
        st.update({"step": "wait_country", "genre": normalize_optional_text(text)})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi davlat yuboring. '-' bo'lsa bo'sh qoldiriladi.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_country":
        st.update({"step": "wait_year", "country": normalize_optional_text(text)})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi yil yuboring. '-' bo'lsa bo'sh qoldiriladi.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_year":
        st.update({"step": "wait_description", "year": normalize_optional_text(text)})
        admin_states[admin_id] = st
        await safe_send(admin_id, "Yangi izoh yuboring. '-' bo'lsa izoh bo'lmaydi.", reply_markup=admin_flow_kb())
        return

    if action == "movie_replace" and step == "wait_description":
        description = normalize_optional_text(text)
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return
        data = admin_states.pop(admin_id, None) or {}
        await add_movie_db(
            code=data.get("code"),
            title=data.get("title"),
            file_id=data.get("file_id"),
            file_type=data.get("file_type"),
            year=data.get("year"),
            genre=data.get("genre"),
            quality=data.get("quality"),
            language=data.get("language"),
            description=description,
            country=data.get("country"),
            source_chat_id=data.get("source_chat_id"),
            source_message_id=data.get("source_message_id"),
        )
        await backup_movie_to_active_storage_channels(
            code=data.get("code"),
            title=data.get("title"),
            file_id=data.get("file_id"),
            file_type=data.get("file_type"),
            source_chat_id=data.get("source_chat_id"),
            source_message_id=data.get("source_message_id"),
        )
        await safe_send(admin_id, f"✅ Kino yangilandi. Kod: {data.get('code')}", reply_markup=admin_main_kb())
        return

    # --- SERIAL REPLACE ---
    if action == "series_replace" and step == "wait_code":
        full_match = re.fullmatch(r"(\d+)(?:-(\d+))?", text)
        if not full_match:
            await safe_send(admin_id, "Kod noto'g'ri. Faqat 1000 yoki 1000-8 formatida yuboring.", reply_markup=admin_flow_kb())
            return

        series_code = full_match.group(1)
        episode_str = full_match.group(2)

        meta = await get_series_meta(series_code)
        if not meta:
            await safe_send(admin_id, "Bunday serial topilmadi.", reply_markup=admin_main_kb())
            admin_states.pop(admin_id, None)
            return

        if episode_str:
            episode_number = int(episode_str)
            episode_row = await get_episode_record_db(series_code, episode_number)
            if not episode_row:
                await safe_send(
                    admin_id,
                    f"Bunday qism topilmadi. Kod: {series_code}-{episode_number}",
                    reply_markup=admin_main_kb(),
                )
                admin_states.pop(admin_id, None)
                return

            admin_states[admin_id] = {
                "action": "series_replace_episode",
                "step": "wait_media",
                "series_code": series_code,
                "episode_number": episode_number,
            }
            await safe_send(
                admin_id,
                f"{series_code}-{episode_number} topildi. Endi yangi media/video yuboring.",
                reply_markup=admin_flow_kb(),
            )
            return

        await clear_series_episodes_db(series_code)
        admin_states[admin_id] = {"action": "series_replace", "step": "collect_episodes", "series_code": series_code, "episodes": []}
        await safe_send(admin_id, "Yangi serial qismlarini yuboring. Tugatgach 'Tugatdim ✅' bosing.", reply_markup=collect_episodes_kb())
        return

    if action == "series_replace_episode" and step == "wait_media":
        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        else:
            await safe_send(admin_id, "Video yoki fayl yuboring.", reply_markup=admin_flow_kb())
            return

        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return

        series_code = st.get("series_code")
        episode_number = int(st.get("episode_number") or 0)
        if not series_code or episode_number <= 0:
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "Qismni yangilash holati buzildi. Qayta urinib ko'ring.", reply_markup=admin_series_settings_kb())
            return

        episode_row = await get_episode_record_db(series_code, episode_number)
        if not episode_row:
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, "Qism ma'lumoti topilmadi.", reply_markup=admin_series_settings_kb())
            return

        old_file_id, old_file_type, episode_title, downloads, source_chat_id, source_message_id, archive_chat_id, archive_message_id = episode_row
        meta = await get_series_meta(series_code)
        series_title = meta[0] if meta else None

        await add_episode_db(
            series_code,
            episode_number,
            file_id,
            file_type,
            episode_title,
            source_chat_id,
            source_message_id,
            archive_chat_id,
            archive_message_id,
        )
        await backup_episode_to_active_storage_channels(
            series_code=series_code,
            series_title=series_title,
            episode_number=episode_number,
            file_id=file_id,
            file_type=file_type,
            episode_title=episode_title,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
        )
        await auto_assign_series_seasons_from_tmdb(series_code, series_title)
        admin_states.pop(admin_id, None)
        await safe_send(
            admin_id,
            f"✅ {series_code}-{episode_number} qismi yangilandi.",
            reply_markup=admin_series_settings_kb(),
        )
        return

    if action == "series_replace" and step == "collect_episodes":
        if text == "Tugatdim ✅":
            eps = st.get("episodes", [])
            if not eps:
                await safe_send(admin_id, "Hech qanday qism yuborilmadi.", reply_markup=admin_main_kb())
                admin_states.pop(admin_id, None)
                return
            admin_states[admin_id] = {"action": "series_replace", "step": "wait_meta", "series_code": st.get("series_code"), "episodes": eps}
            await safe_send(admin_id, "Serial nomi va tilini yuboring. Masalan: Serial nomi — uzbek", reply_markup=admin_flow_kb())
            return

        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        else:
            await safe_send(admin_id, "Video yoki fayl yuboring.", reply_markup=collect_episodes_kb())
            return
        eps = st.get("episodes", [])
        eps.append((file_id, file_type, str(message.chat.id), message.message_id))
        st["episodes"] = eps
        admin_states[admin_id] = st
        await safe_send(admin_id, f"✅ {len(eps)}-qism qabul qilindi.", reply_markup=collect_episodes_kb())
        return

    if action == "series_replace" and step == "wait_meta":
        meta = safe_text(text)
        if not meta:
            await safe_send(admin_id, "Serial nomi va tilini yuboring.", reply_markup=admin_flow_kb())
            return
        title = meta
        language = None
        if "—" in meta:
            left, right = [p.strip() for p in meta.split("—", 1)]
            title = left
            language = normalize_language_input(right)
        elif "-" in meta:
            left, right = [p.strip() for p in meta.split("-", 1)]
            title = left
            language = normalize_language_input(right)
        if not language:
            await safe_send(admin_id, "Tilni ham yuboring. Masalan: Serial nomi — uzbek", reply_markup=admin_flow_kb())
            return
        if not await get_active_backup_channel_ids():
            await safe_send(admin_id, "Avval zaxira kanal qo'shing. 📡 Kanallar -> 💾 Backup source -> ➕ Channel qo'shish", reply_markup=admin_channels_kb())
            return
        data = admin_states.pop(admin_id, None) or {}
        series_code = data.get("series_code")
        await replace_series_meta_db(series_code, title, language, None)
        safe_create_task(sync_series_preview_cache(series_code, title))
        for fid, ftype, src_chat, src_msg in data.get("episodes", []):
            ep_num = await allocate_episode_number(series_code)
            await add_episode_db(series_code, ep_num, fid, ftype, None, src_chat, src_msg)
            await backup_episode_to_active_storage_channels(
                series_code=series_code,
                series_title=title,
                episode_number=ep_num,
                file_id=fid,
                file_type=ftype,
                episode_title=None,
                source_chat_id=src_chat,
                source_message_id=src_msg,
            )
        await auto_assign_series_seasons_from_tmdb(series_code, title)
        await safe_send(admin_id, f"✅ Serial replace qilindi. Kod: {series_code}", reply_markup=admin_main_kb())
        return

    # --- SERIAL CONTINUE ---
    if action == "series_continue" and step == "wait_code":
        if not re.fullmatch(r"\d+", text):
            await safe_send(admin_id, "Kod faqat son bo'lsin.", reply_markup=admin_flow_kb())
            return
        meta = await get_series_meta(text)
        if not meta:
            await safe_send(admin_id, "Bunday serial topilmadi.", reply_markup=admin_main_kb())
            admin_states.pop(admin_id, None)
            return
        admin_states[admin_id] = {"action": "series_continue", "step": "collect_episodes", "series_code": text, "episodes": [], "title": meta[0]}
        await safe_send(admin_id, "Davom qismi uchun epizodlarni yuboring. Tugatgach 'Tugatdim ✅' bosing.", reply_markup=collect_episodes_kb())
        return

    if action == "series_continue" and step == "collect_episodes":
        if text == "Tugatdim ✅":
            eps = st.get("episodes", [])
            if not eps:
                await safe_send(admin_id, "Hech qanday qism yuborilmadi.", reply_markup=admin_main_kb())
                admin_states.pop(admin_id, None)
                return
            series_code = st.get("series_code")
            start_num = await get_max_episode_number(series_code) + 1
            allocated_start = None
            for fid, ftype, src_chat, src_msg in eps:
                ep_num = await allocate_episode_number(series_code)
                if allocated_start is None:
                    allocated_start = ep_num
                await add_episode_db(series_code, ep_num, fid, ftype, None, src_chat, src_msg)
            meta = await get_series_meta(series_code)
            await auto_assign_series_seasons_from_tmdb(series_code, meta[0] if meta else None)
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"✅ Serial davomiga {len(eps)} qism qo'shildi. Boshlanish: {allocated_start if allocated_start is not None else start_num}", reply_markup=admin_main_kb())
            return

        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        else:
            await safe_send(admin_id, "Video yoki fayl yuboring.", reply_markup=collect_episodes_kb())
            return
        eps = st.get("episodes", [])
        eps.append((file_id, file_type, str(message.chat.id), message.message_id))
        st["episodes"] = eps
        admin_states[admin_id] = st
        await safe_send(admin_id, f"✅ {len(eps)}-yangi qism qabul qilindi.", reply_markup=collect_episodes_kb())
        return

    # --- SEASON SPLIT ---
    if action == "season_split" and step == "wait_code":
        if not re.fullmatch(r"\d+", text):
            await safe_send(admin_id, "Kod faqat son bo'lsin.", reply_markup=admin_flow_kb())
            return
        meta = await get_series_meta(text)
        if not meta:
            await safe_send(admin_id, "Bunday serial topilmadi.", reply_markup=admin_main_kb())
            admin_states.pop(admin_id, None)
            return
        eps = await get_series_episodes(text)
        if not eps:
            await safe_send(admin_id, "Serialda qism yo'q.", reply_markup=admin_main_kb())
            admin_states.pop(admin_id, None)
            return
        admin_states[admin_id] = {"action": "season_split", "step": "wait_range", "series_code": text, "ranges": []}
        await safe_send(
            admin_id,
            "1-fasl uchun diapazon yuboring. Masalan: 1-17\nKeyingi fasl uchun ham xuddi shu uslubda yuborasiz.\nTugatish uchun 'Tugatdim ✅' bosing.",
            reply_markup=collect_episodes_kb(),
        )
        return

    if action == "season_split" and step == "wait_range":
        if text == "Tugatdim ✅":
            ranges = st.get("ranges", [])
            if not ranges:
                await safe_send(admin_id, "Hech qanday fasl qo'shilmadi.", reply_markup=admin_main_kb())
                admin_states.pop(admin_id, None)
                return
            # Yakuniy tekshiruv: takrorlanish yo'qmi
            used = set()
            for a, b in ranges:
                for n in range(a, b + 1):
                    if n in used:
                        await safe_send(admin_id, f"❌ Takrorlangan qism topildi: {n}", reply_markup=admin_series_settings_kb())
                        admin_states.pop(admin_id, None)
                        return
                    used.add(n)
            await set_series_seasons_db(st.get("series_code"), ranges)
            admin_states.pop(admin_id, None)
            await safe_send(admin_id, f"✅ Fasllar saqlandi. Jami fasl: {len(ranges)}", reply_markup=admin_main_kb())
            return

        try:
            a, b = parse_episode_range(text)
        except Exception:
            await safe_send(admin_id, "Diapazon noto'g'ri. Masalan: 1-17", reply_markup=collect_episodes_kb())
            return

        ranges = st.get("ranges", [])
        # takroriy / o'zaro kesishma yo'qligini tekshiramiz
        for old_a, old_b in ranges:
            if not (b < old_a or a > old_b):
                await safe_send(admin_id, f"❌ Diapazon oldingi fasl bilan kesishdi: {old_a}-{old_b}", reply_markup=collect_episodes_kb())
                return
        ranges.append((a, b))
        st["ranges"] = ranges
        admin_states[admin_id] = st
        await safe_send(admin_id, f"✅ {len(ranges)}-fasl qabul qilindi: {a}-{b}", reply_markup=collect_episodes_kb())
        return

    # --- REMOVE MOVIE / SERIES / EPISODE ---
    if action == "remove_movie" and step == "wait_code":
        code = text.strip()
        admin_states.pop(admin_id, None)
        if re.fullmatch(r"\d+-\d+", code):
            sc, epn = code.split("-", 1)
            deleted = await remove_episode_db(sc, int(epn))
            if deleted:
                await safe_send(admin_id, f"✅ Qism o'chirildi: {code}", reply_markup=admin_main_kb())
            else:
                await safe_send(admin_id, "Bunday qism topilmadi.", reply_markup=admin_main_kb())
            return

        if re.fullmatch(r"\d+", code):
            mv = await get_movie_db(code)
            if mv:
                ok = await remove_movie_db(code)
                await safe_send(admin_id, "✅ Kino o'chirildi." if ok else "Kino o'chmadi.", reply_markup=admin_main_kb())
                return
            meta = await get_series_meta(code)
            if meta:
                ok = await remove_series_db(code)
                await safe_send(admin_id, "✅ Serial o'chirildi." if ok else "Serial o'chmadi.", reply_markup=admin_main_kb())
                return
        await safe_send(admin_id, "Bunday kod topilmadi.", reply_markup=admin_main_kb())
        return

    # --- BROADCAST ---
    if action == "broadcast" and step == "wait_media":
        # Media bo'lsa saqlaymiz, bo'lmasa textni ham media sifatida qabul qilamiz.
        file_id = None
        file_type = None
        if message.video:
            file_id = message.video.file_id
            file_type = "video"
        elif message.document:
            file_id = message.document.file_id
            file_type = "document"
        elif message.animation:
            file_id = message.animation.file_id
            file_type = "animation"
        elif message.photo:
            file_id = message.photo[-1].file_id
            file_type = "photo"
        elif message.audio:
            file_id = message.audio.file_id
            file_type = "audio"
        else:
            await safe_send(admin_id, "Avval media yoki video yuboring.", reply_markup=admin_flow_kb())
            return

        st["file_id"] = file_id
        st["file_type"] = file_type
        st["step"] = "wait_text"
        admin_states[admin_id] = st
        await safe_send(admin_id, "Endi broadcast matnini yuboring. Bu media ostida yuboriladi.", reply_markup=admin_flow_kb())
        return

    if action == "broadcast" and step == "wait_text":
        caption = safe_text(message.text)
        if not caption:
            await safe_send(admin_id, "Broadcast matni bo'sh bo'lmasin.", reply_markup=admin_flow_kb())
            return
        data = admin_states.pop(admin_id, None) or {}
        file_id = data.get("file_id")
        file_type = data.get("file_type")
        result = await broadcast_to_users(file_id, file_type, caption)
        await safe_send(
            admin_id,
            f"✅ Broadcast yakunlandi.\nJami: {result['total']}\nYuborildi: {result['success']}\nXatolik: {result['failed']}" + (f"\nSabablar: {_format_failure_reasons(result.get('failure_reasons', {}))}" if result.get('failed') else ""),
            reply_markup=admin_main_kb(),
        )
        return

    # --- SETTINGS HANDLERS ---
    if action == "remove_share":
        admin_states[admin_id] = {"action": "remove_share", "step": "confirm"}
        await safe_send(admin_id, "Tasdiqlash uchun biror matn yuboring. Kerak emas bo'lsa Cancel bosing.", reply_markup=admin_flow_kb())
        return

    st = admin_states.get(admin_id)
    action = safe_text(st.get("action")) if st else "-"
    step = safe_text(st.get("step")) if st else "-"
    logger.warning(
        "Noma'lum admin input: source=handle_admin_text action=%s step=%s text=%r",
        action,
        step,
        text,
    )
    await safe_send(
        admin_id,
        admin_unknown_input_message(action, step, text),
        reply_markup=admin_context_menu_keyboard(action),
    )


# ===================== CALLBACKLAR =====================
@dp.callback_query(lambda c: c.data == "check_sub")
async def cb_check_sub(call: CallbackQuery):
    user_id = call.from_user.id
    ok, missing = await check_user_all(user_id)
    if ok:
        await update_user_last_validated(user_id, now_utc())
        await call.answer("Tekshiruv muvaffaqiyatli ✅", show_alert=False)
        await _user_edit_or_send(call, "✅ A'zolik tasdiqlandi. Endi kod yuboring.")
        return
    await invalidate_user_subscription(user_id)
    kb = await groups_inline_kb(missing)
    await call.answer("Hali barcha guruhlarga qo'shilmagansiz.", show_alert=True)
    await _user_edit_or_send(call, "Kodni olish uchun quyidagilarga a'zo bo'ling:", reply_markup=kb)


@dp.callback_query(lambda c: c.data.startswith("movie:hide:"))
async def cb_movie_hide(call: CallbackQuery):
    try:
        await call.message.delete()
    except Exception:
        pass
    await call.answer("Yashirildi", show_alert=False)


@dp.callback_query(lambda c: c.data.startswith("movie:transfer:"))
async def cb_movie_transfer(call: CallbackQuery):
    user_id = call.from_user.id
    allowed = await is_copyright_allowed(user_id)
    if allowed:
        await call.answer("✅ Sizda uzatish yoqilgan, bemalol foydalanishingiz mumkin.", show_alert=True)
    else:
        await call.answer(
            "❌ Sizda uzatish funksiyasi yoqilmagan agar yoqmoqchi bolsangiz adminga murojat qiling!",
            show_alert=True,
        )


@dp.callback_query(lambda c: c.data.startswith("adclick:"))
async def cb_adclick(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, ad_id_str, idx_str, encoded_url = call.data.split(":", 3)
        ad_id = int(ad_id_str)
        idx = int(idx_str)
        url = unquote_plus(encoded_url)
    except Exception:
        await call.answer("Noto'g'ri reklama havolasi.", show_alert=True)
        return
    try:
        await increment_ad_clicks(ad_id)
        await increment_user_stat(call.from_user.id, "ad_clicks", 1)
    except Exception:
        pass
    await call.answer(url=url)


@dp.callback_query(lambda c: c.data.startswith("dummy:"))
async def cb_dummy(call: CallbackQuery):
    await call.answer("Bu tugma faqat eslatma uchun.", show_alert=True)



@dp.callback_query(lambda c: c.data.startswith("nm_replace:"))
async def cb_nm_replace(call: CallbackQuery):
    if not call.from_user:
        await call.answer("Noto'g'ri amal", show_alert=True)
        return

    admin_id = int(call.from_user.id)

    try:
        _, decision, code = call.data.split(":", 2)
    except Exception:
        await call.answer("Noto'g'ri amal", show_alert=True)
        return

    if decision == "no":
        admin_states.pop(admin_id, None)
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await call.answer("Bekor qilindi", show_alert=False)
        await safe_send(admin_id, "Nomsiz almashtirish bekor qilindi.", reply_markup=admin_settings_kb())
        return

    if decision == "yes":
        admin_states[admin_id] = {"action": "manual_wait_button_nameless", "step": "wait_media", "code": code, "replace_existing": True}
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await call.answer("Media yuboring", show_alert=False)
        await safe_send(admin_id, "Almashtirish uchun video yoki rasm yuboring.", reply_markup=admin_flow_kb())
        return

    await call.answer("Noto'g'ri amal", show_alert=True)


# ─────────────────────────────────────────────────────
# Treyler callback handler
# ─────────────────────────────────────────────────────
@dp.callback_query(lambda c: c.data.startswith("trl:"))
async def cb_trailer(call: CallbackQuery):
    """trl:kind:code formatidagi callback — foydalanuvchiga treylerni yuboradi."""
    try:
        parts = call.data.split(":")
        if len(parts) < 3:
            await call.answer("Noto'g'ri format", show_alert=True)
            return
        _, kind, code = parts[0], parts[1], ":".join(parts[2:])
    except Exception:
        await call.answer("Xatolik", show_alert=True)
        return

    if kind not in {"movie", "series"}:
        await call.answer("Bu tur uchun treyler yo'q.", show_alert=True)
        return

    await call.answer("⏳ Treyler izlanmoqda...")

    user_id = call.from_user.id

    # Avval cache tekshiramiz
    cached = await get_trailer_cache(code)
    if cached and safe_text(cached[4]):
        # URL mavjud — to'g'ridan inline button yuboramiz yoki backup orqali
        yt_url = safe_text(cached[4])
        trl_title = safe_text(cached[7]) or "Treyler"
        kind_label = "🎬" if kind == "movie" else "📺"

        # Backup mavjud bo'lsa copy_message
        backup_chat = safe_text(cached[5])
        backup_msg  = int(cached[6]) if cached[6] is not None else None
        if backup_chat and backup_msg:
            try:
                await bot.copy_message(
                    chat_id=user_id,
                    from_chat_id=backup_chat,
                    message_id=backup_msg,
                )
                return
            except Exception:
                logger.info("cb_trailer: copy_message failed, fallback")

        # Fallback: URL button
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text=f"▶️ {kind_label} Treylerni ko'rish",
                url=yt_url,
            )
        ]])
        await safe_send(
            user_id,
            f"{kind_label} <b>Treyler:</b> {html.escape(trl_title)}",
            reply_markup=kb,
        )
        return

    # Cache yo'q — TMDb dan qidiramiz (biroz vaqt ketadi)
    ok = await send_trailer_to_user(user_id, code, kind)
    if not ok:
        await safe_send(
            user_id,
            "⚠️ Afsuski bu uchun rasmiy treyler topilmadi.\nBazada mavjud emas bo'lishi mumkin.",
        )


@dp.callback_query(lambda c: c.data.startswith("page:"))
async def cb_episode_page(call: CallbackQuery):
    try:
        _, series_code, page_str = call.data.split(":")
        page = int(page_str)
    except Exception:
        await call.answer("Noto'g'ri sahifa", show_alert=True)
        return
    eps = await get_series_episodes(series_code)
    kb = build_episodes_inline_kb(series_code, eps, page=page, per_page=EPISODES_PER_PAGE)
    try:
        await call.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass
    await call.answer()


@dp.callback_query(lambda c: c.data.startswith("play:"))
async def cb_play_episode(call: CallbackQuery):
    try:
        _, series_code, ep_str = call.data.split(":")
        epn = int(ep_str)
    except Exception:
        await call.answer("Noto'g'ri qism", show_alert=True)
        return

    subscribed, last_validated_at = await get_user_record_db(call.from_user.id)
    now = now_utc()
    need_validation = True
    if subscribed and last_validated_at:
        if (now - last_validated_at).total_seconds() < VALIDATION_TTL:
            need_validation = False
    if need_validation:
        ok, missing = await check_user_all(call.from_user.id)
        if not ok:
            await invalidate_user_subscription(call.from_user.id)
            await call.answer("Avval a'zolikni tasdiqlang.", show_alert=True)
            await _user_edit_or_send(call, "Kodni olish uchun quyidagilarga a'zo bo'ling:", reply_markup=await groups_inline_kb(missing))
            return
        await update_user_last_validated(call.from_user.id, now)

    ep = await get_episode_db_full(series_code, epn)
    meta = await get_series_meta(series_code)
    if not ep or not meta:
        await call.answer("Topilmadi", show_alert=True)
        return

    (
        file_id,
        file_type,
        ep_title,
        downloads,
        source_chat_id,
        source_message_id,
        archive_chat_id,
        archive_message_id,
    ) = ep
    title, language, description, created_at = meta
    season_num = await get_episode_season(series_code, epn)

    caption = build_episode_caption(title, language, epn, season_num=season_num, downloads=downloads)
    kb = build_movie_kb(f"{series_code}-{epn}", title or "Serial", kind="series", trailer_code=series_code)

    ok = await send_media_with_fallback(
        user_id=call.from_user.id,
        file_id=file_id,
        file_type=file_type,
        caption=caption,
        reply_markup=kb,
        source_chat_id=source_chat_id,
        source_message_id=source_message_id,
        archive_chat_id=archive_chat_id,
        archive_message_id=archive_message_id,
    )
    if not ok:
        repaired = await trigger_nazoratchi_on_media_error(
            "episode",
            series_code,
            episode_number=epn,
            user_id=call.from_user.id,
            caption=caption,
            reply_markup=kb,
            source_title=title,
        )
        if repaired:
            ep2 = await get_episode_db_full(series_code, epn)
            if ep2:
                (
                    file_id2,
                    file_type2,
                    ep_title2,
                    downloads2,
                    source_chat_id2,
                    source_message_id2,
                    archive_chat_id2,
                    archive_message_id2,
                ) = ep2
                ok2 = await send_media_with_fallback(
                    user_id=call.from_user.id,
                    file_id=file_id2,
                    file_type=file_type2,
                    caption=build_episode_caption(title, language, epn, season_num=season_num, downloads=downloads2),
                    reply_markup=kb,
                    source_chat_id=source_chat_id2,
                    source_message_id=source_message_id2,
                    archive_chat_id=archive_chat_id2,
                    archive_message_id=archive_message_id2,
                )
                if ok2:
                    await increment_episode_downloads(series_code, epn)
                    await call.answer("Yuborildi ✅", show_alert=False)
                    return
            logger.exception("Episode send retry after repair failed")
        logger.exception("Episode send error")
        await safe_send(call.from_user.id, "❌ Media yuborishda xatolik yuz berdi.")
        return

    await increment_episode_downloads(series_code, epn)
    await increment_user_stat(call.from_user.id, "series_sends", 1)
    await call.answer("Yuborildi ✅", show_alert=False)


# ===================== JOIN REQUEST =====================
@dp.chat_join_request()
async def on_chat_join_request(event: ChatJoinRequest):
    # Bot adminlarga xabar yubormaydi.
    try:
        await add_pending_join_request_db(event.from_user.id, str(event.chat.id))
    except Exception:
        logger.exception("pending join save error")


# ===================== BACKGROUND CHECK =====================
async def background_sub_check():
    """Obuna tekshiruvi — foydalanuvchilarni partiyalar bilan, har biri orasida kechikish bilan tekshiradi.
    Bu Telegram API limitlariga tushib qolmaslik va botni sekinlashtirmaslik uchun."""
    await asyncio.sleep(5)
    BATCH_SIZE = 50           # bir vaqtda nechta user tekshiriladi
    BATCH_DELAY = 2.0         # partiyalar orasidagi kechikish (soniya)
    CHECK_INTERVAL = 3600     # to'liq sikl orasidagi vaqt (1 soat)
    while True:
        try:
            async with aiosqlite.connect(DB_FILE) as db:
                # Faqat subscribed=1 bo'lgan, ya'ni obunali deb belgilangan userlarni tekshirish kerak
                cur = await db.execute(
                    "SELECT user_id FROM users WHERE subscribed = 1 ORDER BY last_validated_at ASC NULLS FIRST"
                )
                users = await cur.fetchall()
            total = len(users)
            checked = 0
            invalidated = 0
            for i in range(0, total, BATCH_SIZE):
                batch = users[i: i + BATCH_SIZE]
                for (uid,) in batch:
                    try:
                        ok, _missing = await check_user_all(int(uid))
                        if not ok:
                            await invalidate_user_subscription(int(uid))
                            invalidated += 1
                        checked += 1
                    except Exception:
                        logger.exception("background_sub_check: uid=%s tekshirishda xatolik", uid)
                if i + BATCH_SIZE < total:
                    await asyncio.sleep(BATCH_DELAY)
            if total:
                logger.info(
                    "background_sub_check: %d ta user tekshirildi, %d ta obunasi bekor qilindi.",
                    checked, invalidated,
                )
            # Session tozalashni ham shu yerda bajaramiz (qo'shimcha task kerak emas)
            _tmdb_cleanup_expired_sessions()
        except Exception:
            logger.exception("background_sub_check error")
        await asyncio.sleep(CHECK_INTERVAL)


async def handle_start_payload(message: Message, payload: str) -> bool:
    p = payload.strip()
    if not p:
        return False
    if re.fullmatch(r"m-\d+", p):
        code = p.split("-", 1)[1]
        return await send_movie_to_user(message.from_user.id, code)
    if re.fullmatch(r"s-\d+", p):
        code = p.split("-", 1)[1]
        return await send_series_to_user(message.from_user.id, code)
    if re.fullmatch(r"n-\d+", p):
        code = p.split("-", 1)[1]
        return await send_movie_to_user(message.from_user.id, code)
    if re.fullmatch(r"\d+", p):
        if await send_movie_to_user(message.from_user.id, p):
            return True
        if await send_series_to_user(message.from_user.id, p):
            return True
    return False


async def send_movie_to_user(user_id: int, code: str, bypass_subscription: bool = False):
    mv = await get_movie_db_full(code)
    if not mv:
        return False

    if not bypass_subscription and await premium_user_has_active(user_id):
        bypass_subscription = True

    if not bypass_subscription:
        subscribed, last_validated_at = await get_user_record_db(user_id)
        now = now_utc()
        need_validation = True
        if subscribed and last_validated_at and (now - last_validated_at).total_seconds() < VALIDATION_TTL:
            need_validation = False
        if need_validation:
            ok, missing = await check_user_all(user_id)
            if not ok:
                await invalidate_user_subscription(user_id)
                await safe_send(user_id, "Kodni olish uchun avval a'zo bo'ling:", reply_markup=await groups_inline_kb(missing))
                return True
            await update_user_last_validated(user_id, now)

    (
        title,
        file_id,
        file_type,
        year,
        genre,
        quality,
        language,
        description,
        country,
        downloads,
        source_chat_id,
        source_message_id,
        archive_chat_id,
        archive_message_id,
    ) = mv

    # Nomsiz kino uchun maxsus caption ishlatiladi
    if not safe_text(title):
        caption = build_nameless_caption_new(code, downloads)
    else:
        caption = build_movie_caption(title, quality, language, genre, country, year, description, code, downloads=downloads)
    kb = build_user_share_kb(code, title, kind=("nameless" if not safe_text(title) else "movie"), trailer_code=code)

    token = None
    try:
        if await is_content_copyright_exempt(code):
            token = _exempt_code_var.set(code)

        sent_msg = await send_media_with_fallback(
            user_id=user_id,
            file_id=file_id,
            file_type=file_type,
            caption=caption,
            reply_markup=kb,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
            archive_chat_id=archive_chat_id,
            archive_message_id=archive_message_id,
            return_message=True,
        )
        if not sent_msg:
            repaired = await trigger_nazoratchi_on_media_error(
                "movie",
                code,
                user_id=user_id,
                caption=caption,
                reply_markup=kb,
                source_title=title,
            )
            if repaired:
                mv2 = await get_movie_db_full(code)
                if mv2:
                    (
                        title2,
                        file_id2,
                        file_type2,
                        year2,
                        genre2,
                        quality2,
                        language2,
                        description2,
                        country2,
                        downloads2,
                        source_chat_id2,
                        source_message_id2,
                        archive_chat_id2,
                        archive_message_id2,
                    ) = mv2
                    sent_msg2 = await send_media_with_fallback(
                        user_id=user_id,
                        file_id=file_id2,
                        file_type=file_type2,
                        caption=build_movie_caption(title2, quality2, language2, genre2, country2, year2, description2, code, downloads=downloads2),
                        reply_markup=kb,
                        source_chat_id=source_chat_id2,
                        source_message_id=source_message_id2,
                        archive_chat_id=archive_chat_id2,
                        archive_message_id=archive_message_id2,
                        return_message=True,
                    )
                    if sent_msg2:
                        await increment_movie_downloads(code)
                        await increment_user_stat(user_id, "movie_sends", 1)
                        if content_hide_is_enabled():
                            await omega_send_hidden_content_notice(user_id, sent_msg2, "kino" if safe_text(title2) else "nomsiz")
                        if await ads_global_is_enabled() and not await premium_user_has_active(user_id):
                            await send_movie_ad_after_content(user_id, code)
                        return True
            return False

        await increment_movie_downloads(code)
        await increment_user_stat(user_id, "movie_sends", 1)
        if content_hide_is_enabled():
            await omega_send_hidden_content_notice(user_id, sent_msg, "kino" if safe_text(title) else "nomsiz")
        if await ads_global_is_enabled() and not await premium_user_has_active(user_id):
            await send_movie_ad_after_content(user_id, code)
        return True
    finally:
        if token is not None:
            _exempt_code_var.reset(token)

async def send_series_to_user(user_id: int, code: str, bypass_subscription: bool = False):
    meta = await get_series_meta(code)
    if not meta:
        return False

    if not bypass_subscription and await premium_user_has_active(user_id):
        bypass_subscription = True

    if not bypass_subscription:
        ok, missing = await check_user_all(user_id)
        if not ok:
            await invalidate_user_subscription(user_id)
            await safe_send(user_id, "Serialni ko'rish uchun avval a'zo bo'ling:", reply_markup=await groups_inline_kb(missing))
            return True

        await update_user_last_validated(user_id, now_utc())

    ok = await send_series_preview_to_user(user_id, code, meta=meta)
    if ok:
        await increment_user_stat(user_id, "series_sends", 1)
        return True

    title, language, description, created_at = meta
    await safe_send(user_id, f"📺 {title}\n\nSerial uchun qismlar pastda.")
    eps = await get_series_episodes(code)
    if eps:
        kb = build_series_episodes_kb(code, eps, page=0, per_page=EPISODES_PER_PAGE)
        await safe_send(user_id, "Epizodlardan birini tanlang:", reply_markup=kb)
    return True


# ===================== COMMANDS / USER HANDLERS =====================
@dp.message(Command("start"))
async def cmd_start(message: Message):
    if not message.from_user:
        return
    await add_user_db(message.from_user.id, username=getattr(message.from_user, "username", None), first_name=getattr(message.from_user, "first_name", None))
    if await is_user_blocked(message.from_user.id):
        await safe_send(message.from_user.id, "⛔ Siz vaqtincha bloklangansiz. Keyinroq urinib ko'ring.")
        return

    if await is_admin_user(message.from_user.id):
        admin_id = message.from_user.id
        admin_states.pop(admin_id, None)
        await safe_send(admin_id, "🔧 Admin panelga xush kelibsiz.", reply_markup=admin_main_kb())
        return

    txt = safe_text(message.text)
    payload = None
    parts = txt.split(maxsplit=1)
    if len(parts) > 1:
        payload = parts[1].strip()

    await invalidate_user_subscription(message.from_user.id)
    ok, missing = await check_user_all(message.from_user.id)
    username = safe_text(getattr(message.from_user, "username", None))
    display_name = f"@{username}" if username else safe_text(getattr(message.from_user, "first_name", None)) or "do'stim"
    welcome_text_msg = welcome_text(display_name)

    if not ok:
        await invalidate_user_subscription(message.from_user.id)
        await safe_send(
            message.from_user.id,
            welcome_text_no_sub(display_name) + "\n\n" + SUBSCRIBE_PROMPT,
            reply_markup=await groups_inline_kb(missing),
        )
        return

    await update_user_last_validated(message.from_user.id, now_utc())

    if payload:
        handled = await handle_start_payload(message, payload)
        if handled:
            return

    await safe_send(message.from_user.id, welcome_text_msg, reply_markup=build_user_home_kb())


@dp.message(Command("help"))
async def cmd_help(message: Message):
    if not message.from_user:
        return
    if not await is_admin_user(message.from_user.id):
        ok, missing = await ensure_user_subscription(message.from_user.id)
        if not ok:
            await safe_send(message.from_user.id, SUBSCRIBE_PROMPT, reply_markup=await groups_inline_kb(missing))
            return
    await safe_send(message.from_user.id, "ℹ️ Kino yoki serial kodini yuboring.")


@dp.message(Command("settings"))
async def cmd_settings(message: Message):
    if not message.from_user:
        return
    if not await is_admin_user(message.from_user.id):
        ok, missing = await ensure_user_subscription(message.from_user.id)
        if not ok:
            await safe_send(message.from_user.id, SUBSCRIBE_PROMPT, reply_markup=await groups_inline_kb(missing))
            return
        await safe_send(message.from_user.id, "⚙️ Bu buyruq admin uchun mo'ljallangan.")
        return
    admin_id = message.from_user.id
    admin_states[admin_id] = {"action": "settings_menu", "step": "menu"}
    await safe_send(admin_id, "⚙️ Sozlash menyusi.", reply_markup=admin_settings_kb())


@dp.message(lambda m: m.from_user is not None and m.from_user.id in admin_ids_cache)
async def admin_message_router(message: Message):
    if not message.from_user:
        return
    admin_id = message.from_user.id
    try:
        await trace_notify(
            "admin_message_router:entry",
            message=message,
            user_id=admin_id,
            state=admin_states.get(admin_id),
            note="hamma admin update'lar state routerga yuboriladi",
        )
    except Exception:
        pass

    # MUHIM: text bo'lmasa ham stateful routerga uzatamiz.
    await admin_stateful_router(message)


@dp.message(lambda m: m.from_user is not None and m.from_user.id not in admin_ids_cache)
async def user_message_router(message: Message):
    if not message.from_user:
        return
    await add_user_db(message.from_user.id, username=getattr(message.from_user, "username", None), first_name=getattr(message.from_user, "first_name", None))
    await increment_user_messages(message.from_user.id, username=getattr(message.from_user, "username", None), first_name=getattr(message.from_user, "first_name", None))
    if await is_user_blocked(message.from_user.id):
        await safe_send(message.from_user.id, "⛔ Siz vaqtincha bloklangansiz. Keyinroq urinib ko'ring.")
        return

    # FIX: Premium handlerni try-catch bilan o'rab olamiz
    # Oldin exception jimgina o'chib ketardi, endi xato logga yoziladi
    try:
        if await handle_user_premium_message(message):
            return
    except Exception as exc:
        log_error(
            "user_message_router: premium handler xatosi",
            exc=exc,
            user_id=message.from_user.id,
            text=safe_text(message.text),
        )
        await safe_send(
            message.from_user.id,
            "⚠️ Texnik xatolik yuz berdi. Iltimos, qayta urinib ko'ring."
        )
        return

    ok, missing = await ensure_user_subscription(message.from_user.id)
    if not ok:
        await safe_send(
            message.from_user.id,
            SUBSCRIBE_PROMPT,
            reply_markup=await groups_inline_kb(missing),
        )
        return

    txt = safe_text(message.text)

    if txt in {BTN_BALANCE, "👛 Hisobim"}:
        await omega_send_balance_menu(message.from_user.id)
        return
    if txt in {BTN_TOPUP, "💰 Hisob to'ldirish"}:
        await omega_start_topup_from_text(message.from_user.id)
        return

    if re.fullmatch(r"m-\d+", txt):
        code = txt.split("-", 1)[1]
        if await send_movie_to_user(message.from_user.id, code):
            return
    if re.fullmatch(r"s-\d+", txt):
        code = txt.split("-", 1)[1]
        if await send_series_to_user(message.from_user.id, code):
            return
    if re.fullmatch(r"n-\d+", txt):
        code = txt.split("-", 1)[1]
        if await send_movie_to_user(message.from_user.id, code):
            return

    # Serial qism: 1000-1
    m = re.fullmatch(r"(\d+)-(\d+)", txt)
    if m:
        series_code = m.group(1)
        epn = int(m.group(2))

        # FIX: Premium serialni ham tekshiramiz
        premium_item = await premium_get_item(series_code)
        if premium_item:
            if await premium_is_enabled() and not await premium_user_has_active(message.from_user.id):
                await safe_send(
                    message.from_user.id,
                    premium_locked_text(safe_text(premium_item.get("title", ""))),
                    reply_markup=build_premium_user_menu_kb(),
                )
                return

        subscribed, last_validated_at = await get_user_record_db(message.from_user.id)
        now = now_utc()
        need_validation = True
        if has_recent_validation(subscribed, last_validated_at):
            need_validation = False
        if need_validation:
            ok, missing = await check_user_all(message.from_user.id)
            if not ok:
                await invalidate_user_subscription(message.from_user.id)
                await safe_send(message.from_user.id, SUBSCRIBE_PROMPT, reply_markup=await groups_inline_kb(missing))
                return
            await update_user_last_validated(message.from_user.id, now)

        ep = await get_episode_db(series_code, epn)
        meta = await get_series_meta(series_code)
        if not ep or not meta:
            await safe_send(message.from_user.id, EPISODE_NOT_FOUND)
            return

        await send_series_episode_to_user_bypass(message.from_user.id, series_code, epn)
        return

    # Kino yoki serial kodi: 100
    if re.fullmatch(r"\d+", txt):
        code = txt

        # FIX: Premium kinoni tekshiramiz - premium_get_item AVVAL qaraladi
        # Bu ikkinchi qavat himoya: handle_user_premium_message xato qilsa ham to'g'ri ishlaydi
        premium_item = await premium_get_item(code)
        if premium_item:
            if not await premium_is_enabled():
                await safe_send(message.from_user.id, "⚠️ Premium hozircha o'chirilgan.")
                return
            if not await premium_user_has_active(message.from_user.id):
                await safe_send(
                    message.from_user.id,
                    premium_locked_text(safe_text(premium_item.get("title", ""))),
                    reply_markup=build_premium_user_menu_kb(),
                )
                return
            # Premium bor foydalanuvchi - kontentni yubor
            kind = safe_text(premium_item.get("kind", ""))
            if kind == "series":
                await send_series_to_user_bypass_subscription(message.from_user.id, code)
            else:
                await send_movie_to_user_bypass_subscription(message.from_user.id, code)
            return

        mv = await get_movie_db(code)
        if mv:
            subscribed, last_validated_at = await get_user_record_db(message.from_user.id)
            now = now_utc()
            need_validation = True
            if has_recent_validation(subscribed, last_validated_at):
                need_validation = False
            if need_validation:
                ok, missing = await check_user_all(message.from_user.id)
                if not ok:
                    await invalidate_user_subscription(message.from_user.id)
                    await safe_send(message.from_user.id, SUBSCRIBE_PROMPT, reply_markup=await groups_inline_kb(missing))
                    return
                await update_user_last_validated(message.from_user.id, now)

            await send_movie_to_user(message.from_user.id, code, bypass_subscription=True)
            return

        meta = await get_series_meta(code)
        if meta:
            ok, missing = await check_user_all(message.from_user.id)
            if not ok:
                await invalidate_user_subscription(message.from_user.id)
                await safe_send(message.from_user.id, SUBSCRIBE_PROMPT, reply_markup=await groups_inline_kb(missing))
                return
            await update_user_last_validated(message.from_user.id, now_utc())

            await send_series_to_user(message.from_user.id, code, bypass_subscription=True)
            return

        search_row = build_search_link_row()
        if search_row:
            await safe_send(message.from_user.id, code_not_found_text(code), reply_markup=InlineKeyboardMarkup(inline_keyboard=[search_row]))
        else:
            await safe_send(message.from_user.id, code_not_found_text(code), reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")]]))
        return

    await safe_send(message.from_user.id, HELP_TEXT)



# ===================== STARTUP =====================


async def build_top15_text() -> str:
    movie_rows = []
    series_rows = []
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT code, COALESCE(title,''), COALESCE(downloads,0) FROM movies WHERE COALESCE(title,'') != '' ORDER BY downloads DESC, code ASC LIMIT 15"
        )
        movie_rows = await cur.fetchall()
        cur = await db.execute(
            """
            SELECT s.series_code, COALESCE(s.title,''), COALESCE(SUM(COALESCE(e.downloads,0)),0) AS total_downloads
            FROM series s
            LEFT JOIN episodes e ON e.series_code = s.series_code
            WHERE COALESCE(s.title,'') != ''
            GROUP BY s.series_code, s.title
            ORDER BY total_downloads DESC, s.series_code ASC
            LIMIT 15
            """
        )
        series_rows = await cur.fetchall()

    merged: List[Tuple[str, str, str, int]] = []
    for code, title, dl in movie_rows:
        merged.append(("🎬", str(code), safe_text(title), int(dl or 0)))
    for code, title, dl in series_rows:
        merged.append(("📺", str(code), safe_text(title), int(dl or 0)))

    merged.sort(key=lambda x: (-x[3], x[2].lower(), x[1]))
    merged = merged[:15]

    def _trim_title(value: str, limit: int = 28) -> str:
        s = re.sub(r"[\r\n\t]+", " ", safe_text(value))
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) > limit:
            return s[: limit - 1].rstrip() + "…"
        return s

    lines = [
        "🏆 <b>Top 15 reyting</b>",
        "",
        "<pre>",
        "№  Tur  | Yuk | Kod        | Kino/serial nomi",
        "──  ──── | ─── | ────────── | ─────────────────────────",
    ]

    for idx, (kind_icon, code, title, dl) in enumerate(merged, start=1):
        title_fmt = html.escape(_trim_title(title, 28)).ljust(28)
        code_fmt = code[:10].ljust(10)
        dl_fmt = str(dl).rjust(3)
        lines.append(f"{idx:>2}. {kind_icon}  | {dl_fmt} | {code_fmt} | {title_fmt}")

    if len(merged) == 0:
        lines.append("Topilmadi.")

    lines.append("</pre>")
    return "\n".join(lines)


# ===================== PREMIUM / PAYMENT =====================
def build_user_home_kb() -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="⭐ Premium", callback_data="premium2")],
        [InlineKeyboardButton(text="🏆 Top 15", callback_data="top15")],
    ]
    search_row = build_search_link_row()
    if search_row:
        rows.append(search_row)
    else:
        rows.append([InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_premium_user_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⭐ Premium tariflar", callback_data="premium2")],
            [InlineKeyboardButton(text="👛 Hisobim", callback_data="balance:menu")],
            [InlineKeyboardButton(text="💰 To'ldirish", callback_data="topup:start")],
            [InlineKeyboardButton(text="🌟 Premium hususiyatlari", callback_data="premium_features")],
        ]
    )


async def omega_send_balance_menu(user_id: int) -> None:
    """Hisobim tugmasi reply-kalit yoki inline orqali bosilganda bir xil chiqadi."""
    bal = await premium_user_balance(user_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💰 Hisobni to'ldirish", callback_data="topup:start")],
        [InlineKeyboardButton(text="⭐ Premium menyu", callback_data="premium2")],
    ])
    await safe_send(
        user_id,
        f"👛 Hisobingizda {premium_currency(bal)} so'm miqdorda pul.\nHisobingizni to'ldirmoqchi bo'lsangiz tugmani bosing.",
        reply_markup=kb,
    )


async def omega_start_topup_from_text(user_id: int) -> None:
    """Reply-klaviaturadan kelgan topup tugmasi uchun to'liq oqim."""
    user_states[user_id] = {"action": "topup_wait_amount", "step": "amount"}
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")],
    ])
    await safe_send(
        user_id,
        "💰 To'ldirmoqchi bo'lgan summani yuboring (so'mda).\nMinimal: 1000 so'm",
        reply_markup=kb,
    )


def build_payment_method_kb(amount: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Humo", callback_data=f"topupmethod:humo:{amount}"),
                InlineKeyboardButton(text="Uzcard", callback_data=f"topupmethod:uzcard:{amount}"),
                InlineKeyboardButton(text="Click", callback_data=f"topupmethod:click:{amount}"),
            ],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")],
        ]
    )


def build_topup_card_select_kb(order_id: str, cards: List[Tuple[Any, ...]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for row in cards:
        card_id, method, card_number, owner_name, note, is_active, created_at = row
        label = f"{method.upper()} | {card_number} | {owner_name}"
        rows.append([InlineKeyboardButton(text=label[:64], callback_data=f"topupcard:{order_id}:{card_id}")])
    rows.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_topup_confirm_kb(order_id: str, card_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💳 To'lov qildim, skrinshot yuborish", callback_data=f"topupconfirm:{order_id}:{card_id}")],
            [InlineKeyboardButton(text="❌ Cancel", callback_data="topup:cancel")],
        ]
    )


def build_request_action_kb(order_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"req:approve:{order_id}"),
                InlineKeyboardButton(text="❌ Tasdiqlamaslik", callback_data=f"req:reject:{order_id}"),
            ]
        ]
    )


def build_premium_plans_kb(plan_rows: List[Tuple[Any, ...]]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    for row in plan_rows:
        plan_id, months, price, is_active, created_at = row
        if int(is_active or 0) != 1:
            continue
        rows.append([InlineKeyboardButton(text=f"{months} oylik premium — {price} so'm", callback_data=f"premiumplan:{plan_id}")])
    rows.append([
        InlineKeyboardButton(text="👛 Hisobim", callback_data="balance:menu"),
        InlineKeyboardButton(text="💰 To'ldirish", callback_data="topup:start"),
    ])
    rows.append([InlineKeyboardButton(text="🌟 Premium hususiyatlari", callback_data="premium_features")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_admin_premium_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🎬 Premium qilish"), KeyboardButton(text="🗑 Premium olib tashlash")],
        [KeyboardButton(text="📋 Premiumlar ro'yxati"), KeyboardButton(text="✅ Premiumni yoqish" if premium_enabled_cache() else "🛑 Premiumni o'chirish")],
        [KeyboardButton(text="⚙️ Premium sozlamalar"), KeyboardButton(text="💳 To'lov")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def build_admin_premium_settings_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Oylik tarif qo'shish"), KeyboardButton(text="🗑 Oylik tarifni o'chirish")],
        [KeyboardButton(text="📋 Oylik tariflar ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def build_admin_payment_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Karta qo'shish"), KeyboardButton(text="🗑 Karta o'chirish")],
        [KeyboardButton(text="✅ Karta on"), KeyboardButton(text="⛔ Karta off")],
        [KeyboardButton(text="📋 Kartalar ro'yxati"), KeyboardButton(text="🕓 Kutilyotganlar")],
        [KeyboardButton(text="📊 Status"), KeyboardButton(text="✅ Tasdiqlash")],
        [KeyboardButton(text="❌ Tasdiqlamaslik")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def build_admin_admin_kb() -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="➕ Admin qo'shish"), KeyboardButton(text="➖ Admin uzish")],
        [KeyboardButton(text="👥 Adminlar ro'yxati")],
        [KeyboardButton(text="↩️ Orqaga"), KeyboardButton(text="❌ Cancel")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def premium_enabled_cache() -> bool:
    val = settings_cache.get("premium_enabled")
    if val is None:
        return True
    return safe_text(val).lower() not in {"0", "false", "off", "no"}


async def premium_is_enabled() -> bool:
    return safe_text(await settings_get("premium_enabled") or "1").lower() not in {"0", "false", "off", "no"}


async def premium_set_enabled(enabled: bool):
    await settings_set("premium_enabled", "1" if enabled else "0")


async def premium_get_item(code: str):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM premium_items WHERE code = ?", (safe_text(code),))
        row = await cur.fetchone()
        # sqlite3.Row .get() metodiga ega emas — dict ga o'giramiz
        return dict(row) if row else None


async def premium_set_item(code: str, kind: str, title: Optional[str]):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO premium_items(code, kind, title, created_at) VALUES(?, ?, ?, ?)",
            (safe_text(code), safe_text(kind), normalize_optional_text(title), now_utc().isoformat()),
        )
        await db.commit()


async def premium_remove_item_db(code: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM premium_items WHERE code = ?", (safe_text(code),))
        await db.commit()


async def premium_list_items() -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT code, kind, title, created_at FROM premium_items ORDER BY CAST(code AS INTEGER) ASC")
        return await cur.fetchall()


async def premium_resolve_code(code: str):
    mv = await get_movie_db_full(code)
    if mv:
        title = safe_text(mv[0]) or None
        return {"kind": "nameless" if not title else "movie", "title": title or "Nomsiz"}
    meta = await get_series_meta(code)
    if meta:
        return {"kind": "series", "title": safe_text(meta[0]) or f"Serial {code}"}
    return None


async def premium_user_has_active(user_id: int) -> bool:
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT active_until FROM premium_subscriptions WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
    if not row:
        return False
    try:
        return datetime.datetime.fromisoformat(row["active_until"]) > now_utc()
    except Exception:
        return False


async def premium_get_user_subscription(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM premium_subscriptions WHERE user_id = ?", (user_id,))
        return await cur.fetchone()


async def premium_activate_subscription(user_id: int, months: int):
    now = now_utc()
    add_days = max(1, int(months)) * 30
    existing = await premium_get_user_subscription(user_id)
    base = now
    if existing and existing["active_until"]:
        try:
            active_until = datetime.datetime.fromisoformat(existing["active_until"])
            if active_until > now:
                base = active_until
        except Exception:
            pass
    new_until = base + datetime.timedelta(days=add_days)
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO premium_subscriptions(user_id, active_until, created_at, updated_at) VALUES(?, ?, COALESCE((SELECT created_at FROM premium_subscriptions WHERE user_id=?), ?), ?)",
            (user_id, new_until.isoformat(), user_id, now.isoformat(), now.isoformat()),
        )
        await db.commit()
    return new_until


async def premium_user_balance(user_id: int) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT balance FROM user_balances WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def premium_set_user_balance(user_id: int, balance: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR REPLACE INTO user_balances(user_id, balance, updated_at) VALUES(?, ?, ?)",
            (user_id, int(balance), now_utc().isoformat()),
        )
        await db.commit()


async def premium_add_user_balance(user_id: int, amount: int):
    current = await premium_user_balance(user_id)
    await premium_set_user_balance(user_id, current + int(amount))


async def premium_deduct_user_balance(user_id: int, amount: int) -> bool:
    current = await premium_user_balance(user_id)
    amount = int(amount)
    if current < amount:
        return False
    await premium_set_user_balance(user_id, current - amount)
    return True


async def premium_add_plan(months: int, price: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO premium_plans(months, price, is_active, created_at) VALUES(?, ?, 1, ?)",
            (int(months), int(price), now_utc().isoformat()),
        )
        await db.commit()


async def premium_remove_plan(plan_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM premium_plans WHERE plan_id = ?", (int(plan_id),))
        await db.commit()


async def premium_list_plans(include_inactive: bool = False) -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        q = "SELECT plan_id, months, price, is_active, created_at FROM premium_plans"
        if not include_inactive:
            q += " WHERE is_active = 1"
        q += " ORDER BY plan_id ASC"
        cur = await db.execute(q)
        return await cur.fetchall()


async def premium_get_plan(plan_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM premium_plans WHERE plan_id = ?", (int(plan_id),))
        return await cur.fetchone()


async def premium_card_add(method: str, card_number: str, owner_name: str, note: str = ""):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO payment_cards(method, card_number, owner_name, note, is_active, created_at) VALUES(?, ?, ?, ?, 1, ?)",
            (safe_text(method).lower(), safe_text(card_number), safe_text(owner_name), normalize_optional_text(note), now_utc().isoformat()),
        )
        await db.commit()


async def premium_card_list() -> List[Tuple[Any, ...]]:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT id, method, card_number, owner_name, note, is_active, created_at FROM payment_cards ORDER BY id ASC")
        return await cur.fetchall()


async def premium_get_card(card_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM payment_cards WHERE id = ?", (int(card_id),))
        return await cur.fetchone()


async def premium_card_toggle(card_id: int, active: bool):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE payment_cards SET is_active = ? WHERE id = ?", (1 if active else 0, int(card_id)))
        await db.commit()


async def premium_card_delete(card_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM payment_cards WHERE id = ?", (int(card_id),))
        await db.commit()


async def premium_payment_attempt_count(user_id: int, hours: int = 12) -> int:
    since = (now_utc() - datetime.timedelta(hours=hours)).isoformat()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM payment_attempts WHERE user_id = ? AND created_at >= ?",
            (user_id, since),
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 0


async def premium_record_payment_attempt(user_id: int):
    await ensure_payment_requests_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("INSERT INTO payment_attempts(user_id, created_at) VALUES(?, ?)", (user_id, now_utc().isoformat()))
        await db.commit()


async def premium_generate_order_id(user_id: int) -> str:
    stamp = datetime.datetime.now().strftime("%y%m%d%H%M%S")
    rnd = random.randint(100, 999)
    return f"ORD{user_id % 1000}{stamp}{rnd}"


def premium_unique_payable_amount(amount: int, order_id: str) -> int:
    suffix = sum(ord(ch) for ch in order_id[-4:]) % 97 + 1
    return int(amount) + suffix



async def premium_create_request(user_id: int, amount: int, method: str) -> Tuple[str, int]:
    await ensure_payment_requests_schema()
    order_id = await premium_generate_order_id(user_id)
    payable = premium_unique_payable_amount(amount, order_id)
    await premium_record_payment_attempt(user_id)

    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("PRAGMA table_info(payment_requests)")
        cols = {str(r[1]) for r in await cur.fetchall()}

        if "amount" in cols:
            await db.execute(
                """
                INSERT INTO payment_requests(
                    order_id, user_id, amount, requested_amount, payable_amount, method, status,
                    screenshot_file_id, card_id, admin_id, rejection_reason, created_at, updated_at, approved_at
                )
                VALUES(?, ?, ?, ?, ?, ?, 'waiting_payment', NULL, NULL, NULL, NULL, ?, ?, NULL)
                """,
                (
                    order_id,
                    user_id,
                    int(amount),
                    int(amount),
                    int(payable),
                    safe_text(method).lower(),
                    now_utc().isoformat(),
                    now_utc().isoformat(),
                ),
            )
        else:
            await db.execute(
                """
                INSERT INTO payment_requests(
                    order_id, user_id, requested_amount, payable_amount, method, status,
                    screenshot_file_id, card_id, admin_id, rejection_reason, created_at, updated_at, approved_at
                )
                VALUES(?, ?, ?, ?, ?, 'waiting_payment', NULL, NULL, NULL, NULL, ?, ?, NULL)
                """,
                (
                    order_id,
                    user_id,
                    int(amount),
                    int(payable),
                    safe_text(method).lower(),
                    now_utc().isoformat(),
                    now_utc().isoformat(),
                ),
            )
        await db.commit()
    return order_id, payable


async def premium_get_request(order_id: str):

    await ensure_payment_requests_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM payment_requests WHERE order_id = ?", (safe_text(order_id),))
        return await cur.fetchone()


async def premium_update_request_status(order_id: str, status: str, admin_id: Optional[int] = None, rejection_reason: Optional[str] = None, screenshot_file_id: Optional[str] = None, card_id: Optional[int] = None):
    await ensure_payment_requests_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            UPDATE payment_requests
            SET status = ?, admin_id = COALESCE(?, admin_id), rejection_reason = COALESCE(?, rejection_reason), screenshot_file_id = COALESCE(?, screenshot_file_id), card_id = COALESCE(?, card_id), updated_at = ?, approved_at = CASE WHEN ? = 'approved' THEN ? ELSE approved_at END
            WHERE order_id = ?
            """,
            (status, admin_id, rejection_reason, screenshot_file_id, card_id, now_utc().isoformat(), status, now_utc().isoformat(), safe_text(order_id)),
        )
        await db.commit()


async def premium_list_pending_requests(limit: int = 50) -> List[Tuple[Any, ...]]:
    await ensure_payment_requests_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT order_id, user_id, requested_amount, payable_amount, method, status, screenshot_file_id, admin_id, rejection_reason, created_at, updated_at, approved_at
            FROM payment_requests
            WHERE status IN ('waiting_payment','sent_to_admin')
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (limit,),
        )
        return await cur.fetchall()


async def premium_count_requests_by_status(status: str) -> int:
    await ensure_payment_requests_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT COUNT(*) FROM payment_requests WHERE status = ?", (safe_text(status),))
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def premium_mark_expired_requests() -> int:
    await ensure_payment_requests_schema()
    cutoff = (now_utc() - datetime.timedelta(minutes=30)).isoformat()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            UPDATE payment_requests
            SET status = 'expired', updated_at = ?
            WHERE status IN ('waiting_payment', 'sent_to_admin') AND created_at < ?
            """,
            (now_utc().isoformat(), cutoff),
        )
        await db.commit()
        return cur.rowcount or 0


def premium_currency(amount: int) -> str:
    return f"{int(amount):,}".replace(",", " ")


async def premium_resolve_content_by_code(code: str):
    code = safe_text(code)
    mv = await get_movie_db_full(code)
    if mv:
        title = safe_text(mv[0]) or "Nomsiz"
        return "nameless" if not safe_text(mv[0]) else "movie", title
    meta = await get_series_meta(code)
    if meta:
        return "series", safe_text(meta[0]) or f"Serial {code}"
    return None, None


async def send_movie_to_user_bypass_subscription(user_id: int, code: str):
    return await send_movie_to_user(user_id, code, bypass_subscription=True)


async def send_series_to_user_bypass_subscription(user_id: int, code: str):
    return await send_series_to_user(user_id, code, bypass_subscription=True)


async def send_series_episode_to_user_bypass(user_id: int, series_code: str, epn: int):
    ep = await get_episode_db_full(series_code, epn)
    meta = await get_series_meta(series_code)
    if not ep or not meta:
        return False

    file_id, file_type, ep_title, downloads, source_chat_id, source_message_id, archive_chat_id, archive_message_id = ep
    title, language, description, created_at = meta
    season_num = await get_episode_season(series_code, epn)
    caption = build_episode_caption(title, language, epn, season_num=season_num, downloads=downloads)
    kb = build_movie_kb(f"{series_code}-{epn}", title or "Serial", kind="series", trailer_code=series_code)

    token = None
    try:
        if await is_content_copyright_exempt(series_code):
            token = _exempt_code_var.set(series_code)

        sent_msg = await send_media_with_fallback(
            user_id=user_id,
            file_id=file_id,
            file_type=file_type,
            caption=caption,
            reply_markup=kb,
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
            archive_chat_id=archive_chat_id,
            archive_message_id=archive_message_id,
            return_message=True,
        )
        if not sent_msg:
            repaired = await trigger_nazoratchi_on_media_error(
                "episode",
                series_code,
                episode_number=epn,
                user_id=user_id,
                caption=caption,
                reply_markup=kb,
                source_title=title,
            )
            if repaired:
                ep2 = await get_episode_db_full(series_code, epn)
                if ep2:
                    (
                        file_id2,
                        file_type2,
                        ep_title2,
                        downloads2,
                        source_chat_id2,
                        source_message_id2,
                        archive_chat_id2,
                        archive_message_id2,
                    ) = ep2
                    sent_msg2 = await send_media_with_fallback(
                        user_id=user_id,
                        file_id=file_id2,
                        file_type=file_type2,
                        caption=build_episode_caption(title, language, epn, season_num=season_num, downloads=downloads2),
                        reply_markup=kb,
                        source_chat_id=source_chat_id2,
                        source_message_id=source_message_id2,
                        archive_chat_id=archive_chat_id2,
                        archive_message_id=archive_message_id2,
                        return_message=True,
                    )
                    if sent_msg2:
                        await increment_episode_downloads(series_code, epn)
                        if content_hide_is_enabled():
                            await omega_send_hidden_content_notice(user_id, sent_msg2, "serial")
                        return True
            return False

        await increment_episode_downloads(series_code, epn)
        await increment_user_stat(user_id, "series_sends", 1)
        if content_hide_is_enabled():
            await omega_send_hidden_content_notice(user_id, sent_msg, "serial")
        return True
    finally:
        if token is not None:
            _exempt_code_var.reset(token)

async def _handle_user_premium_message_core(message: Message) -> bool:
    if not message.from_user:
        return False
    user_id = message.from_user.id
    txt = safe_text(message.text)
    state = user_states.get(user_id)

    if txt == "❌ Cancel":
        user_states.pop(user_id, None)
        await safe_send(user_id, "Bekor qilindi.")
        return True

    if state:
        action = safe_text(state.get("action"))
        step = safe_text(state.get("step"))

        if action == "topup_wait_amount" and step == "amount":
            amount_text = re.sub(r"[^\d]", "", txt)
            if not amount_text:
                await safe_send(user_id, "Summani faqat son bilan yuboring.")
                return True
            amount = int(amount_text)
            if amount < 1000:
                await safe_send(user_id, "Minimal summa 1000 so'm.")
                return True
            # To'lov urinish limiti: 12 soat ichida max 3 ta so'rov
            attempts = await premium_payment_attempt_count(user_id, hours=12)
            if attempts >= 3:
                await safe_send(user_id, "⚠️ 12 soat ichida 3 ta to'lov so'rovi yuborish mumkin. Iltimos, keyinroq urinib ko'ring.")
                user_states.pop(user_id, None)
                return True
            user_states[user_id] = {"action": "topup_choose_method", "amount": amount}
            await safe_send(user_id, f"💳 {premium_currency(amount)} so'm uchun to'lov usulini tanlang:", reply_markup=build_payment_method_kb(amount))
            return True

        if action == "topup_choose_card" and step == "card_select":
            await safe_send(user_id, "Pastdagi tugmalardan kartani tanlang.")
            return True

        if action == "topup_wait_confirm" and step == "confirm":
            await safe_send(user_id, "Avval 'To'lov qildim, skrinshot yuborish' tugmasini bosing.")
            return True

        if action == "topup_wait_screenshot" and step == "media":
            file_id = None
            if message.photo:
                file_id = message.photo[-1].file_id
            elif message.document:
                file_id = message.document.file_id
            elif message.video:
                file_id = message.video.file_id
            elif message.animation:
                file_id = message.animation.file_id
            if not file_id:
                await safe_send(user_id, "Iltimos, screenshot yuboring.")
                return True
            order_id = safe_text(state.get("order_id"))
            card_id = state.get("card_id")
            req = await premium_get_request(order_id)
            if not req:
                user_states.pop(user_id, None)
                await safe_send(user_id, "Ariza topilmadi.")
                return True
            await premium_update_request_status(order_id, "sent_to_admin", screenshot_file_id=file_id, card_id=int(card_id) if card_id is not None else None)
            user_states.pop(user_id, None)
            await safe_send(user_id, f"✅ Screenshot qabul qilindi.\nOrder ID: {order_id}")
            try:
                card = await premium_get_card(int(card_id)) if card_id is not None else None
                card_text = ""
                if card:
                    card_text = f"\nCard ID: {card['id']}\nMethod: {safe_text(card['method']).upper()}\nKarta: {safe_text(card['card_number'])}\nEgasi: {safe_text(card['owner_name'])}\nIzoh: {safe_text(card['note']) or '-'}"
                caption = (
                    f"🧾 Yangi to'lov arizasi\n"
                    f"Order: {order_id}\n"
                    f"User: {user_id}\n"
                    f"Method: {safe_text(req['method']).upper()}\n"
                    f"Requested: {premium_currency(req['requested_amount'])} so'm\n"
                    f"Payable: {premium_currency(req['payable_amount'])} so'm"
                    f"{card_text}"
                )
                media_type = "photo" if message.photo else "document" if message.document else "video" if message.video else "animation"
                await notify_admins_media(file_id, media_type, caption, reply_markup=build_request_action_kb(order_id))
                await notify_payment_groups_media(file_id, media_type, caption)
            except Exception:
                logger.exception("admin notify failed")
            return True

    raw = txt
    if re.fullmatch(r"[mns]-\d+", raw):
        code = raw.split("-", 1)[1]
        item = await premium_get_item(code)
        if item:
            if not await premium_is_enabled():
                await safe_send(user_id, "⚠️ Premium hozircha o'chirilgan.")
                return True
            if not await premium_user_has_active(user_id):
                await safe_send(user_id, premium_locked_text(safe_text(item.get("title", ""))), reply_markup=build_premium_user_menu_kb())
                return True
            if safe_text(item["kind"]) == "series":
                return await send_series_to_user_bypass_subscription(user_id, code)
            return await send_movie_to_user_bypass_subscription(user_id, code)

    if re.fullmatch(r"\d+", raw):
        code = raw
        item = await premium_get_item(code)
        if item:
            if not await premium_is_enabled():
                await safe_send(user_id, "⚠️ Premium hozircha o'chirilgan.")
                return True
            if not await premium_user_has_active(user_id):
                await safe_send(user_id, premium_locked_text(safe_text(item.get("title", ""))), reply_markup=build_premium_user_menu_kb())
                return True
            kind = safe_text(item["kind"])
            if kind == "series":
                return await send_series_to_user_bypass_subscription(user_id, code)
            return await send_movie_to_user_bypass_subscription(user_id, code)

    m = re.fullmatch(r"(\d+)-(\d+)", raw)
    if m:
        series_code = m.group(1)
        epn = int(m.group(2))
        item = await premium_get_item(series_code)
        if item:
            if not await premium_is_enabled():
                await safe_send(user_id, "⚠️ Premium hozircha o'chirilgan.")
                return True
            if not await premium_user_has_active(user_id):
                await safe_send(user_id, premium_locked_text(), reply_markup=build_premium_user_menu_kb())
                return True
            return await send_series_episode_to_user_bypass(user_id, series_code, epn)

    return False


async def handle_admin_premium_message(message: Message) -> bool:
    if not message.from_user:
        return False
    admin_id = message.from_user.id
    if not await is_admin_user(admin_id):
        return False
    txt = safe_text(message.text)
    state = admin_states.get(admin_id)

    if txt == "⭐ Premium":
        admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
        await safe_send(admin_id, "⭐ Premium menyusi.", reply_markup=build_admin_premium_kb())
        return True

    if not state:
        return False

    action = safe_text(state.get("action"))
    step = safe_text(state.get("step"))
    premium_actions = {
        "premium_menu",
        "premium_settings_menu",
        "premium_add_item",
        "premium_remove_item",
        "premium_plan_add",
        "premium_plan_remove",
        "payment_menu",
        "payment_card_add",
        "payment_card_remove",
        "payment_card_on",
        "payment_card_off",
    }

    if action not in premium_actions:
        return False

    if txt in {"❌ Cancel", "↩️ Orqaga"}:
        if action in {"payment_menu", "payment_card_add", "payment_card_remove", "payment_card_on", "payment_card_off"}:
            await reset_to_premium_admin(admin_id)
        elif action in {"premium_settings_menu", "premium_plan_add", "premium_plan_remove"}:
            admin_states[admin_id] = {"action": "premium_settings_menu", "step": "menu"}
            await safe_send(admin_id, "⭐ Premium sozlamalar.", reply_markup=build_admin_premium_settings_kb())
        elif action in {"premium_add_item", "premium_remove_item", "premium_menu"}:
            await reset_to_main_admin(admin_id)
        else:
            await reset_to_premium_admin(admin_id)
        return True

    if action == "premium_menu":
        if txt == "🎬 Premium qilish":
            admin_states[admin_id] = {"action": "premium_add_item", "step": "wait_code"}
            await safe_send(admin_id, "Premium qilmoqchi bo'lgan kino/serial/nomsiz kodini yuboring.", reply_markup=admin_flow_kb())
            return True
        if txt == "🗑 Premium olib tashlash":
            admin_states[admin_id] = {"action": "premium_remove_item", "step": "wait_code"}
            await safe_send(admin_id, "Premiumdan olib tashlanadigan kodni yuboring.", reply_markup=admin_flow_kb())
            return True
        if txt == "📋 Premiumlar ro'yxati":
            rows = await premium_list_items()
            if not rows:
                await safe_send(admin_id, "Premiumlar ro'yxati bo'sh.", reply_markup=build_admin_premium_kb())
                return True
            lines = ["📋 Premiumlar ro'yxati:"]
            for code, kind, title, created_at in rows:
                lines.append(f"• {safe_text(title) or 'Nomsiz'} | Kod: {code} | {kind}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_premium_kb())
            return True
        if txt in {"✅ Premiumni yoqish", "🛑 Premiumni o'chirish"}:
            enabled = await premium_is_enabled()
            await premium_set_enabled(not enabled)
            admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
            status_msg = "Premium yoqildi." if not enabled else "Premium o'chirildi."
            await safe_send(admin_id, status_msg, reply_markup=build_admin_premium_kb())
            return True
        if txt == "⚙️ Premium sozlamalar":
            admin_states[admin_id] = {"action": "premium_settings_menu", "step": "menu"}
            await safe_send(admin_id, "⭐ Premium sozlamalar.", reply_markup=build_admin_premium_settings_kb())
            return True
        if txt == "💳 To'lov":
            admin_states[admin_id] = {"action": "payment_menu", "step": "menu"}
            await safe_send(admin_id, "💳 To'lov menyusi.", reply_markup=build_admin_payment_kb())
            return True

    if action == "premium_add_item":
        if step == "wait_code":
            code = re.sub(r"[^\d]", "", txt)
            if not code:
                await safe_send(admin_id, "Kod faqat son bo'lsin.")
                return True
            resolved = await premium_resolve_content_by_code(code)
            if not resolved:
                await safe_send(admin_id, "Bunday kino/serial topilmadi.")
                return True
            admin_states[admin_id] = {"action": "premium_add_item", "step": "confirm", "code": code, "kind": resolved[0], "title": resolved[1]}
            await safe_send(admin_id, f"Topildi: {resolved[1]} | Kod: {code} | Tur: {resolved[0]}\nTasdiqlaysizmi? Ha/Yo'q", reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="Ha"), KeyboardButton(text="Yo'q")]], resize_keyboard=True))
            return True
        if step == "confirm":
            if txt == "Ha":
                await premium_set_item(safe_text(state.get("code")), safe_text(state.get("kind")), safe_text(state.get("title")))
                admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
                await safe_send(admin_id, f"✅ Premium qo'shildi: {safe_text(state.get('title'))} | {safe_text(state.get('code'))}", reply_markup=build_admin_premium_kb())
                return True
            if txt == "Yo'q":
                admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
                await safe_send(admin_id, "Bekor qilindi.", reply_markup=build_admin_premium_kb())
                return True

    if action == "premium_remove_item":
        if step == "wait_code":
            code = re.sub(r"[^\d]", "", txt)
            if not code:
                await safe_send(admin_id, "Kod faqat son bo'lsin.")
                return True
            item = await premium_get_item(code)
            if not item:
                await safe_send(admin_id, "Bunday premium topilmadi.")
                return True
            admin_states[admin_id] = {"action": "premium_remove_item", "step": "confirm", "code": code}
            await safe_send(admin_id, f"Premium olib tashlansinmi? {safe_text(item['title']) or 'Nomsiz'} | {code}\nHa/Yo'q", reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="Ha"), KeyboardButton(text="Yo'q")]], resize_keyboard=True))
            return True
        if step == "confirm":
            if txt == "Ha":
                await premium_remove_item_db(safe_text(state.get("code")))
                admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
                await safe_send(admin_id, f"✅ Premium o'chirildi: {safe_text(state.get('code'))}", reply_markup=build_admin_premium_kb())
                return True
            if txt == "Yo'q":
                admin_states[admin_id] = {"action": "premium_menu", "step": "menu"}
                await safe_send(admin_id, "Bekor qilindi.", reply_markup=build_admin_premium_kb())
                return True

    if action == "premium_settings_menu":
        if txt == "➕ Oylik tarif qo'shish":
            admin_states[admin_id] = {"action": "premium_plan_add", "step": "wait_month"}
            await safe_send(admin_id, "Oy sonini yuboring. Masalan: 1", reply_markup=admin_flow_kb())
            return True
        if txt == "🗑 Oylik tarifni o'chirish":
            admin_states[admin_id] = {"action": "premium_plan_remove", "step": "wait_id"}
            await safe_send(admin_id, "O'chiriladigan tarif ID sini yuboring.", reply_markup=admin_flow_kb())
            return True
        if txt == "📋 Oylik tariflar ro'yxati":
            rows = await premium_list_plans(include_inactive=True)
            if not rows:
                await safe_send(admin_id, "Tariflar yo'q.", reply_markup=build_admin_premium_settings_kb())
                return True
            lines = ["📋 Oylik tariflar ro'yxati:"]
            for plan_id, months, price, is_active, created_at in rows:
                lines.append(f"ID {plan_id} | {months} oylik tarif narxi — {premium_currency(price)} UZS | {'ON' if is_active else 'OFF'}")
            await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_premium_settings_kb())
            return True

    if action == "premium_plan_add":
        if step == "wait_month":
            months = re.sub(r"[^\d]", "", txt)
            if not months:
                await safe_send(admin_id, "Oy sonini son bilan yuboring.")
                return True
            admin_states[admin_id] = {"action": "premium_plan_add", "step": "wait_price", "months": int(months)}
            await safe_send(admin_id, "Narxni yuboring. Masalan: 5000", reply_markup=admin_flow_kb())
            return True
        if step == "wait_price":
            price = re.sub(r"[^\d]", "", txt)
            if not price:
                await safe_send(admin_id, "Narxni son bilan yuboring.")
                return True
            months = int(state.get("months") or 1)
            await premium_add_plan(months, int(price))
            admin_states[admin_id] = {"action": "premium_settings_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Saqlandi: {months} oylik tarif — narxi {premium_currency(int(price))} so'm", reply_markup=build_admin_premium_settings_kb())
            return True

    if action == "premium_plan_remove":
        if step == "wait_id":
            plan_id = re.sub(r"[^\d]", "", txt)
            if not plan_id:
                await safe_send(admin_id, "ID ni son bilan yuboring.")
                return True
            await premium_remove_plan(int(plan_id))
            admin_states[admin_id] = {"action": "premium_settings_menu", "step": "menu"}
            await safe_send(admin_id, f"✅ Oylik tarif o'chirildi: {plan_id}", reply_markup=build_admin_premium_settings_kb())
            return True

    if action in {"payment_menu", "payment_card_add", "payment_card_remove", "payment_card_on", "payment_card_off"}:
        if action == "payment_menu":
            if txt == "➕ Karta qo'shish":
                admin_states[admin_id] = {"action": "payment_card_add", "step": "wait_method"}
                await safe_send(admin_id, "Method yuboring: Humo / Uzcard / Click", reply_markup=admin_flow_kb())
                return True
            if txt == "🗑 Karta o'chirish":
                admin_states[admin_id] = {"action": "payment_card_remove", "step": "wait_id"}
                await safe_send(admin_id, "O'chiriladigan karta ID sini yuboring.", reply_markup=admin_flow_kb())
                return True
            if txt == "✅ Karta on":
                admin_states[admin_id] = {"action": "payment_card_on", "step": "wait_id"}
                await safe_send(admin_id, "Yoqiladigan karta ID sini yuboring.", reply_markup=admin_flow_kb())
                return True
            if txt == "⛔ Karta off":
                admin_states[admin_id] = {"action": "payment_card_off", "step": "wait_id"}
                await safe_send(admin_id, "O'chiriladigan karta ID sini yuboring.", reply_markup=admin_flow_kb())
                return True
            if txt == "📋 Kartalar ro'yxati":
                rows = await premium_card_list()
                if not rows:
                    await safe_send(admin_id, "Kartalar yo'q.", reply_markup=build_admin_payment_kb())
                    return True
                lines = ["📋 Kartalar ro'yxati:"]
                for cid, method, card_number, owner_name, note, is_active, created_at in rows:
                    lines.append(f"ID {cid} | {method.upper()} | {card_number} | {owner_name} | {safe_text(note) or '-'} | {'ON' if is_active else 'OFF'}")
                await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_payment_kb())
                return True
            if txt == "🕓 Kutilyotganlar":
                rows = await premium_list_pending_requests()
                if not rows:
                    await safe_send(admin_id, "Kutilyotgan arizalar yo'q.", reply_markup=build_admin_payment_kb())
                    return True
                lines = ["🕓 Kutilyotgan arizalar:"]
                for row in rows:
                    lines.append(f"• {row[0]} | user {row[1]} | {premium_currency(row[2])} so'm | {row[4]} | {row[5]}")
                await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_payment_kb())
                return True
            if txt == "📊 Status":
                counts = {
                    "waiting_payment": await premium_count_requests_by_status("waiting_payment"),
                    "sent_to_admin": await premium_count_requests_by_status("sent_to_admin"),
                    "approved": await premium_count_requests_by_status("approved"),
                    "rejected": await premium_count_requests_by_status("rejected"),
                    "expired": await premium_count_requests_by_status("expired"),
                }
                await safe_send(admin_id, "📊 Status:\n" + "\n".join([f"{k}: {v}" for k, v in counts.items()]), reply_markup=build_admin_payment_kb())
                return True
            if txt in {"✅ Tasdiqlash", "❌ Tasdiqlamaslik"}:
                rows = await premium_list_pending_requests()
                if not rows:
                    await safe_send(admin_id, "Kutilyotgan arizalar yo'q.", reply_markup=build_admin_payment_kb())
                    return True
                lines = ["Arizalar pastdagi inline tugmalar orqali boshqariladi:"]
                for row in rows[:10]:
                    lines.append(f"{row[0]} | user {row[1]} | {premium_currency(row[2])} so'm")
                await safe_send(admin_id, "\n".join(lines), reply_markup=build_admin_payment_kb())
                return True

        if action == "payment_card_add":
            if step == "wait_method":
                method = txt.lower()
                if method not in {"humo", "uzcard", "click"}:
                    await safe_send(admin_id, "Method faqat Humo / Uzcard / Click bo'lsin.")
                    return True
                admin_states[admin_id] = {"action": "payment_card_add", "step": "wait_number", "method": method}
                await safe_send(admin_id, "Karta raqamini yuboring.")
                return True
            if step == "wait_number":
                number = re.sub(r"[^0-9 ]", "", txt).strip()
                if not number:
                    await safe_send(admin_id, "Karta raqamini yuboring.")
                    return True
                admin_states[admin_id] = {"action": "payment_card_add", "step": "wait_owner", "method": state.get("method"), "number": number}
                await safe_send(admin_id, "Karta egasi ismini yuboring.")
                return True
            if step == "wait_owner":
                admin_states[admin_id] = {"action": "payment_card_add", "step": "wait_note", "method": state.get("method"), "number": state.get("number"), "owner": txt}
                await safe_send(admin_id, "Izoh yuboring yoki - yozing.")
                return True
            if step == "wait_note":
                note = txt if txt != "-" else ""
                await premium_card_add(state.get("method"), state.get("number"), state.get("owner"), note)
                admin_states[admin_id] = {"action": "payment_menu", "step": "menu"}
                await safe_send(admin_id, "✅ Karta qo'shildi.", reply_markup=build_admin_payment_kb())
                return True

        if step == "wait_id":
            item_id = re.sub(r"[^\d]", "", txt)
            if not item_id:
                await safe_send(admin_id, "ID ni son bilan yuboring.")
                return True
            if action == "payment_card_remove":
                await premium_card_delete(int(item_id))
                await safe_send(admin_id, f"✅ Karta o'chirildi: {item_id}", reply_markup=build_admin_payment_kb())
            elif action == "payment_card_on":
                await premium_card_toggle(int(item_id), True)
                await safe_send(admin_id, f"✅ Karta yoqildi: {item_id}", reply_markup=build_admin_payment_kb())
            elif action == "payment_card_off":
                await premium_card_toggle(int(item_id), False)
                await safe_send(admin_id, f"✅ Karta o'chirildi: {item_id}", reply_markup=build_admin_payment_kb())
            admin_states[admin_id] = {"action": "payment_menu", "step": "menu"}
            return True

    return False




@dp.callback_query(lambda c: c.data.startswith(f"{TMDB_VARIANT_SESSION_PREFIX}:"))
async def cb_tmdb_variant(call: CallbackQuery):
    if not call.from_user or not call.message:
        return

    parts = (call.data or "").split(":")
    if len(parts) < 3:
        await call.answer("Noto'g'ri amal.", show_alert=True)
        return

    _, session_id, action, *rest = parts
    session = _tmdb_get_session(session_id)
    if not session:
        await call.answer("Sessiya tugagan.", show_alert=True)
        return

    if int(session.get("admin_id") or 0) != int(call.from_user.id):
        await call.answer("Bu sessiya sizniki emas.", show_alert=True)
        return

    kind = safe_text(session.get("kind"))
    source_title = safe_text(session.get("source_title"))
    payload = session.get("payload") or {}

    try:
        if action == "back":
            session["stage"] = "choice"
            _tmdb_store_session(session_id, session)
            text_to_send, kb = await _tmdb_render_choice_message(session)
            await _tmdb_edit_call_message(call, text_to_send, kb)
            await call.answer()
            return

        if action == "auto":
            try:
                details = await resolve_tmdb(
                    kind,
                    source_title,
                    local_duration_minutes=payload.get("local_duration_minutes"),
                    local_episode_count=payload.get("local_episode_count"),
                )
            except Exception as exc:
                await trace_notify(
                    "tmdb:auto:resolve_failed",
                    user_id=call.from_user.id,
                    state=session,
                    note=f"action={session.get('action')} title={source_title}",
                    exc=exc,
                )
                await call.answer("Qidirishda xatolik bo'ldi.", show_alert=True)
                return

            if not details:
                await _tmdb_edit_call_message(
                    call,
                    f"⚠️ Hech narsa topilmadi.\n\n"
                    f"Qidirilgan nom: «{source_title}»\n\n"
                    "Manual rejimni sinab ko'ring yoki nomni qayta yozing:",
                    _tmdb_choice_keyboard(session_id),
                )
                await call.answer("Topilmadi", show_alert=True)
                return

            ok = await _tmdb_finalize_auto_or_manual(session, details)
            if ok:
                _tmdb_clear_session(session_id)
                admin_states.pop(call.from_user.id, None)
                try:
                    await call.message.edit_text("✅ Tanlov saqlandi.", reply_markup=None)
                except Exception:
                    pass
                await call.answer("Saqlandi")
                return

            await call.answer("Saqlashda xatolik bo'ldi.", show_alert=True)
            return

        if action == "manual":
            results = await _tmdb_build_manual_results(session, refresh=True)
            if not results:
                await _tmdb_edit_call_message(
                    call,
                    f"⚠️ Hech qanday variant topilmadi.\n\n"
                    f"Qidirilgan nom: «{source_title}»\n\n"
                    "Nomni qayta yozib ko'ring:",
                    _tmdb_choice_keyboard(session_id),
                )
                await call.answer("Variant topilmadi", show_alert=True)
                return

            offset = int(session.get("offset") or 0)
            text_to_send = _tmdb_variants_text(kind, source_title, results, offset=offset)
            kb = _tmdb_variants_keyboard_for_session(session)
            await _tmdb_edit_call_message(call, text_to_send, kb)
            await call.answer()
            return

        if action == "rename":
            admin_id_r = int(session.get("admin_id") or 0)
            admin_states[admin_id_r] = {
                "action": "tmdb_rename",
                "step": "wait_title",
                "session_id": session_id,
            }
            await call.answer("Yangi nom yuboring", show_alert=False)
            try:
                await call.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            await safe_send(
                admin_id_r,
                f"✏️ Yangi nomni yozing (hozirgi: «{source_title}»):\n\nBekor qilish uchun /cancel yuboring.",
                reply_markup=admin_flow_kb(),
            )
            return

        if action == "page":
            if not rest:
                await call.answer("Sahifa topilmadi.", show_alert=True)
                return
            try:
                offset = max(0, int(rest[0]))
            except Exception:
                await call.answer("Sahifa noto'g'ri.", show_alert=True)
                return
            candidates = session.get("candidates") or []
            if not candidates:
                candidates = await _tmdb_build_manual_results(session, refresh=False)
            session["offset"] = offset
            _tmdb_store_session(session_id, session)
            text_to_send = _tmdb_variants_text(kind, source_title, candidates, offset=offset)
            kb = _tmdb_variants_keyboard(session_id, candidates, offset=offset)
            await _tmdb_edit_call_message(call, text_to_send, kb)
            await call.answer()
            return

        if action == "refresh":
            if not rest:
                offset = int(session.get("offset") or 0)
            else:
                try:
                    offset = max(0, int(rest[0]))
                except Exception:
                    offset = int(session.get("offset") or 0)
            results = await resolve_tmdb_candidates(
                kind,
                source_title,
                local_duration_minutes=payload.get("local_duration_minutes"),
                local_episode_count=payload.get("local_episode_count"),
                limit=max(50, TMDB_VARIANT_PAGE_SIZE * 5),
            )
            session["candidates"] = results
            session["offset"] = min(offset, max(0, len(results) - 1)) if results else 0
            _tmdb_store_session(session_id, session)
            if not results:
                await _tmdb_edit_call_message(
                    call,
                    f"⚠️ Yangilashda ham hech narsa topilmadi.\n\n"
                    f"Qidirilgan nom: «{source_title}»\n\n"
                    "Nomni qayta yozib ko'ring:",
                    _tmdb_choice_keyboard(session_id),
                )
                await call.answer("Topilmadi", show_alert=True)
                return
            text_to_send = _tmdb_variants_text(kind, source_title, results, offset=int(session["offset"]))
            kb = _tmdb_variants_keyboard(session_id, results, offset=int(session["offset"]))
            await _tmdb_edit_call_message(call, text_to_send, kb)
            await call.answer()
            return

        if action == "pick":
            if not rest:
                await call.answer("Variant topilmadi.", show_alert=True)
                return
            try:
                pick_idx = int(rest[0])
            except Exception:
                await call.answer("Variant noto'g'ri.", show_alert=True)
                return

            candidates = session.get("candidates") or []
            if pick_idx < 0 or pick_idx >= len(candidates):
                await call.answer("Variant topilmadi.", show_alert=True)
                return

            details = candidates[pick_idx]
            ok = await _tmdb_finalize_auto_or_manual(session, details)
            if ok:
                _tmdb_clear_session(session_id)
                admin_states.pop(call.from_user.id, None)
                try:
                    await call.message.edit_text("✅ Tanlov saqlandi.", reply_markup=None)
                except Exception:
                    pass
                await call.answer("Saqlandi")
                return

            await call.answer("Saqlashda xatolik bo'ldi.", show_alert=True)
            return

        await call.answer("Noto'g'ri amal.", show_alert=True)
    except Exception as exc:
        await trace_notify(
            "cb_tmdb_variant:exception",
            user_id=call.from_user.id,
            state=session,
            note=f"call={call.data}",
            exc=exc,
        )
        await call.answer("Xatolik yuz berdi.", show_alert=True)





@dp.callback_query(lambda c: c.data.startswith("ad_premium:"))
async def cb_ad_premium(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, ad_id_str, movie_code = call.data.split(":", 2)
        ad_id = int(ad_id_str)
    except Exception:
        await call.answer("Noto'g'ri so'rov.", show_alert=True)
        return

    ad_row = await get_ad_by_id(ad_id)
    if not ad_row:
        await call.answer("Reklama topilmadi.", show_alert=True)
        return

    is_active = await premium_user_has_active(call.from_user.id)
    status_line = "✅ <b>Sizda Premium faol!</b>" if is_active else "❌ Hozircha Premium yo'q"
    text = (
        "🌟 <b>Premium Hususiyatlari</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{status_line}\n\n"
        "🚫 <b>Reklamasiz tomosha</b>\n"
        "   Hech qanday reklama ko'rmaysiz — faqat sof tomosha!\n\n"
        "🎬 <b>Maxsus kino va seriallar</b>\n"
        "   Oddiy foydalanuvchilarga yopiq kontentlar sizga ochiq.\n\n"
        "⚡️ <b>Tezkor yuborish</b>\n"
        "   Kinolar bir zumda, ustuvor tartibda yuboriladi.\n\n"
        "🏆 <b>VIP support</b>\n"
        "   Savollaringiz birinchi bo'lib ko'rib chiqiladi.\n\n"
        "🔓 <b>Cheksiz kirish</b>\n"
        "   Obuna davomida barcha kinolar — istalgan vaqtda.\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👇 Premium oling va hamma imkoniyatdan foydalaning!"
    )
    kb = build_premium_features_back_kb(f"ad_back:{ad_id}:{movie_code}")
    await _user_edit_or_send(call, text, reply_markup=kb)
    await call.answer()


@dp.callback_query(lambda c: c.data.startswith("ad_back:"))
async def cb_ad_back(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, ad_id_str, movie_code = call.data.split(":", 2)
        ad_id = int(ad_id_str)
    except Exception:
        await call.answer("Noto'g'ri so'rov.", show_alert=True)
        return

    ad_row = await get_ad_by_id(ad_id)
    if not ad_row:
        await call.answer("Reklama topilmadi.", show_alert=True)
        return

    try:
        await send_ad_to_user(call.from_user.id, ad_row, movie_code=movie_code)
        await call.answer()
    except Exception:
        await call.answer("Qaytishda xatolik.", show_alert=True)

@dp.callback_query(lambda c: c.data == "premium2")
async def cb_premium2(call: CallbackQuery):
    if not call.from_user:
        return
    if not await premium_is_enabled():
        await call.answer("Premium hozircha o'chirilgan.", show_alert=True)
        return
    plans = await premium_list_plans(include_inactive=False)
    bal = await premium_user_balance(call.from_user.id)
    sub = await premium_get_user_subscription(call.from_user.id)

    lines = [
        "⭐ <b>Premium Obuna</b>",
        "",
        "🎬 Maxsus kino va seriallar",
        "🚫 Reklama o'chiriladi",
        "⚡️ Tezkor yuborish",
        "🏆 VIP support",
        "",
        f"👛 <b>Hisobingiz:</b> {premium_currency(bal)} so'm",
    ]

    if sub and sub["active_until"]:
        try:
            dt = datetime.datetime.fromisoformat(sub["active_until"])
            if dt > now_utc():
                lines.append(f"✅ <b>Premium faol:</b> {dt.strftime('%Y-%m-%d %H:%M')} gacha")
        except Exception:
            pass

    if plans:
        lines.append("")
        lines.append("📋 <b>Tariflar:</b>")
        for row in plans:
            lines.append(f"  • {row[1]} oylik — {premium_currency(row[2])} so'm")

    kb = build_premium_plans_kb(plans) if plans else build_premium_user_menu_kb()
    await _user_edit_or_send(call, "\n".join(lines), reply_markup=kb)
    await call.answer()


@dp.callback_query(lambda c: c.data == "premium_features")
async def cb_premium_features(call: CallbackQuery):
    if not call.from_user:
        return
    is_active = await premium_user_has_active(call.from_user.id)
    status_line = "✅ <b>Sizda Premium faol!</b>" if is_active else "❌ Hozircha Premium yo'q"

    text = (
        "🌟 <b>Premium Hususiyatlari</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{status_line}\n\n"
        "🚫 <b>Reklamasiz tomosha</b>\n"
        "   Hech qanday reklama ko'rmaysiz — faqat sof tomosha!\n\n"
        "🎬 <b>Maxsus kino va seriallar</b>\n"
        "   Oddiy foydalanuvchilarga yopiq kontentlar sizga ochiq.\n\n"
        "⚡️ <b>Tezkor yuborish</b>\n"
        "   Kinolar bir zumda, ustuvor tartibda yuboriladi.\n\n"
        "🏆 <b>VIP support</b>\n"
        "   Savollaringiz birinchi bo'lib ko'rib chiqiladi.\n\n"
        "🔓 <b>Cheksiz kirish</b>\n"
        "   Obuna davomida barcha kinolar — istalgan vaqtda.\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👇 Premium oling va hamma imkoniyatdan foydalaning!"
    )
    kb = build_premium_features_back_kb("premium2")
    await _user_edit_or_send(call, text, reply_markup=kb)
    await call.answer()



@dp.callback_query(lambda c: c.data == "balance:menu")
async def cb_balance_menu(call: CallbackQuery):
    if not call.from_user:
        return
    bal = await premium_user_balance(call.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💰 Hisobni to'ldirish", callback_data="topup:start")],
        [InlineKeyboardButton(text="⭐ Premium menyu", callback_data="premium2")],
    ])
    await _user_edit_or_send(
        call,
        f"👛 <b>Hisobingiz:</b> {premium_currency(bal)} so'm\nHisobingizni to'ldirmoqchi bo'lsangiz tugmani bosing.",
        reply_markup=kb,
    )
    await call.answer()


@dp.callback_query(lambda c: c.data == "top15")
async def cb_top15(call: CallbackQuery):
    if not call.from_user:
        return
    text = await build_top15_text()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Bosh sahifa", callback_data="home:menu")],
        [InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")],
        [InlineKeyboardButton(text="⭐ Premium", callback_data="premium2")],
    ])
    await _user_edit_or_send(call, text, reply_markup=kb)
    await call.answer()

@dp.callback_query(lambda c: c.data == "search_help")
async def cb_search_help(call: CallbackQuery):
    if not call.from_user:
        return
    url = get_search_link_url()
    if url:
        await call.answer(url=url)
    else:
        await call.answer("Qidirish havolasi sozlanmagan.", show_alert=True)


@dp.callback_query(lambda c: c.data == "topup:start")
async def cb_topup_start(call: CallbackQuery):
    if not call.from_user:
        return
    user_states[call.from_user.id] = {"action": "topup_wait_amount", "step": "amount"}
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")],
    ])
    await _user_edit_or_send(
        call,
        "💰 To'ldirmoqchi bo'lgan summani yuboring (so'mda).\nMinimal: 1000 so'm",
        reply_markup=kb,
    )
    await call.answer()


@dp.callback_query(lambda c: c.data == "topup:cancel")
async def cb_topup_cancel(call: CallbackQuery):
    if not call.from_user:
        return
    user_states.pop(call.from_user.id, None)
    kb = build_premium_user_menu_kb()
    await _user_edit_or_send(call, "❌ Bekor qilindi.\n\nPremium menyuga qaytdingiz:", reply_markup=kb)
    await call.answer("Bekor qilindi.")


@dp.callback_query(lambda c: c.data.startswith("premiumplan:"))
async def cb_premium_plan(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        plan_id = int(call.data.split(":", 1)[1])
    except Exception:
        await call.answer("Noto'g'ri tarif.", show_alert=True)
        return
    plan = await premium_get_plan(plan_id)
    if not plan:
        await call.answer("Tarif topilmadi.", show_alert=True)
        return
    bal = await premium_user_balance(call.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Faollashtirish", callback_data=f"premiumactivate:{plan_id}")],
        [InlineKeyboardButton(text="💰 Hisobni to'ldirish", callback_data="topup:start")],
        [InlineKeyboardButton(text="↩️ Orqaga", callback_data="premium2")],
    ])
    await _user_edit_or_send(
        call,
        f"⭐ <b>{plan['months']} oylik Premium tarif</b>\n\n"
        f"💰 Narx: <b>{premium_currency(plan['price'])} so'm</b>\n"
        f"👛 Hisobingiz: <b>{premium_currency(bal)} so'm</b>\n\n"
        "✅ Faollashtirilgandan so'ng:\n"
        "🚫 Reklama yo'q\n"
        "🎬 Maxsus kontentlar ochiq\n"
        "⚡️ VIP rejim yoqiladi",
        reply_markup=kb,
    )
    await call.answer()


@dp.callback_query(lambda c: c.data.startswith("premiumactivate:"))
async def cb_premium_activate(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        plan_id = int(call.data.split(":", 1)[1])
    except Exception:
        await call.answer("Noto'g'ri tarif.", show_alert=True)
        return
    plan = await premium_get_plan(plan_id)
    if not plan:
        await call.answer("Tarif topilmadi.", show_alert=True)
        return
    price = int(plan["price"])
    months = int(plan["months"])
    if not await premium_deduct_user_balance(call.from_user.id, price):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💰 Hisobni to'ldirish", callback_data="topup:start")],
            [InlineKeyboardButton(text="↩️ Orqaga", callback_data="premium2")],
        ])
        await _user_edit_or_send(
            call,
            f"❌ Balans yetarli emas.\nKerak: {premium_currency(price)} so'm",
            reply_markup=kb,
        )
        await call.answer("Balans yetarli emas.", show_alert=True)
        return
    until = await premium_activate_subscription(call.from_user.id, months)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Premium menyu", callback_data="premium2")],
    ])
    await _user_edit_or_send(
        call,
        f"🎉 <b>Tabriklaymiz! Premium faollashtirildi!</b>\n\n"
        f"⭐ <b>Muddat:</b> {until.strftime('%Y-%m-%d %H:%M')} gacha\n\n"
        "✅ Reklama o'chirildi\n"
        "🎬 Maxsus kontentlar ochildi\n"
        "⚡️ VIP rejimda xush kelibsiz! 🍿",
        reply_markup=kb,
    )
    await call.answer("Faollashtirildi", show_alert=False)


@dp.callback_query(lambda c: c.data.startswith("topupmethod:"))
async def cb_topup_method(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, method, amount_str = call.data.split(":")
        amount = int(amount_str)
    except Exception:
        await call.answer("Noto'g'ri ma'lumot.", show_alert=True)
        return
    if amount < 1000:
        await call.answer("Minimal summa 1000 so'm.", show_alert=True)
        return

    active_cards = [r for r in await premium_card_list() if int(r[5] or 0) == 1 and safe_text(r[1]).lower() == method]
    if not active_cards:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")],
        ])
        await _user_edit_or_send(call, f"❌ {method.upper()} kartalari yo'q.", reply_markup=kb)
        await call.answer()
        return

    order_id, payable = await premium_create_request(call.from_user.id, amount, method)
    user_states[call.from_user.id] = {
        "action": "topup_choose_card",
        "step": "card_select",
        "order_id": order_id,
        "method": method,
        "amount": amount,
        "payable": payable,
    }
    header = [
        f"🧾 Order ID: {order_id}",
        f"💰 To'lov summasi: {premium_currency(payable)} so'm",
        "",
        f"To'lov uchun {method.upper()} kartalardan birini tanlang:",
    ]
    await _user_edit_or_send(
        call,
        "\n".join(header),
        reply_markup=build_topup_card_select_kb(order_id, active_cards),
    )
    await call.answer()


@dp.callback_query(lambda c: c.data.startswith("topupcard:"))
async def cb_topup_card_select(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, order_id, card_id_str = call.data.split(":")
        card_id = int(card_id_str)
    except Exception as exc:
        await trace_notify(
            "cb_topup_card_select:bad_callback",
            user_id=call.from_user.id if call.from_user else None,
            note=f"callback_data={call.data}",
            exc=exc,
        )
        await call.answer("Noto'g'ri karta.", show_alert=True)
        return

    state = user_states.get(call.from_user.id)
    await trace_notify(
        "cb_topup_card_select:entry",
        user_id=call.from_user.id,
        state=state,
        note=f"order_id={order_id} | card_id={card_id}",
    )

    if not state or safe_text(state.get("order_id")) != order_id:
        await trace_notify(
            "cb_topup_card_select:no_session",
            user_id=call.from_user.id,
            state=state,
            note=f"order_id={order_id}",
        )
        await call.answer("Sessiya topilmadi.", show_alert=True)
        return

    req = await premium_get_request(order_id)
    if not req or int(req["user_id"]) != call.from_user.id:
        await trace_notify(
            "cb_topup_card_select:no_request",
            user_id=call.from_user.id,
            state=state,
            note=f"order_id={order_id}",
        )
        await call.answer("Ariza topilmadi.", show_alert=True)
        return

    card = await premium_get_card(card_id)
    if not card or int(card["is_active"] or 0) != 1:
        await trace_notify(
            "cb_topup_card_select:card_inactive",
            user_id=call.from_user.id,
            state=state,
            note=f"card_id={card_id}",
        )
        await call.answer("Karta topilmadi.", show_alert=True)
        return

    new_state = {
        "action": "topup_wait_confirm",
        "step": "confirm",
        "order_id": order_id,
        "card_id": card_id,
        "method": safe_text(card["method"]),
        "amount": int(req["requested_amount"]),
        "payable": int(req["payable_amount"]),
    }
    old_state = user_states.get(call.from_user.id)
    user_states[call.from_user.id] = new_state

    await trace_notify(
        "cb_topup_card_select:state_changed",
        user_id=call.from_user.id,
        state=new_state,
        note=f"old={_state_trace_repr(old_state)}",
    )

    card_caption = (
        "💳 <b>Karta ma'lumotlari</b>\n"
        f"• Method: <b>{html.escape(safe_text(card['method']).upper())}</b>\n"
        f"• Karta: <code>{html.escape(safe_text(card['card_number']))}</code>\n"
        f"• Egasi: <b>{html.escape(safe_text(card['owner_name']))}</b>\n"
        f"• Izoh: {html.escape(safe_text(card['note']) or '-')}\n\n"
        "✅ To'lovni bajarganingizdan keyin pastdagi tugmani bosing."
    )

    await _user_edit_or_send(
        call,
        card_caption,
        reply_markup=build_topup_confirm_kb(order_id, card_id),
    )
    await call.answer("Karta tanlandi")


@dp.callback_query(lambda c: c.data.startswith("topupconfirm:"))
async def cb_topup_card_confirm(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, order_id, card_id_str = call.data.split(":")
        card_id = int(card_id_str)
    except Exception as exc:
        await trace_notify(
            "cb_topup_card_confirm:bad_callback",
            user_id=call.from_user.id if call.from_user else None,
            note=f"callback_data={call.data}",
            exc=exc,
        )
        await call.answer("Noto'g'ri ma'lumot.", show_alert=True)
        return

    state = user_states.get(call.from_user.id)
    await trace_notify(
        "cb_topup_card_confirm:entry",
        user_id=call.from_user.id,
        state=state,
        note=f"order_id={order_id} | card_id={card_id}",
    )

    if not state or safe_text(state.get("order_id")) != order_id or int(state.get("card_id") or 0) != card_id:
        await trace_notify(
            "cb_topup_card_confirm:no_session",
            user_id=call.from_user.id,
            state=state,
            note=f"order_id={order_id} | card_id={card_id}",
        )
        await call.answer("Sessiya topilmadi.", show_alert=True)
        return

    user_states[call.from_user.id] = {
        "action": "topup_wait_screenshot",
        "step": "media",
        "order_id": order_id,
        "card_id": card_id,
        "method": safe_text(state.get("method")),
        "amount": int(state.get("amount") or 0),
        "payable": int(state.get("payable") or 0),
    }

    await trace_notify(
        "cb_topup_card_confirm:state_changed",
        user_id=call.from_user.id,
        state=user_states[call.from_user.id],
        note="screenshot kutish bosqichi",
    )

    kb_cancel = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="topup:cancel")],
    ])
    await _user_edit_or_send(
        call,
        "📸 Endi to'lov screenshotini yuboring.\n"
        "Rasm, video yoki fayl bo'lishi mumkin.",
        reply_markup=kb_cancel,
    )
    await call.answer("Skrinshot yuboring")



# ===================== USER PREMIUM TRACE WRAPPER =====================
# _handle_user_premium_message_core ustidan diagnostik qavat qo'shadi.

async def handle_user_premium_message(message: Message) -> bool:
    if not message.from_user:
        return False
    user_id = message.from_user.id
    try:
        await trace_notify(
            "handle_user_premium_message:entry",
            message=message,
            user_id=user_id,
            state=user_states.get(user_id),
            note="premium oqimi tekshirilmoqda",
        )
        handled = await _handle_user_premium_message_core(message)
        await trace_notify(
            "handle_user_premium_message:exit",
            message=message,
            user_id=user_id,
            state=user_states.get(user_id),
            note=f"handled={handled}",
        )
        return handled
    except Exception as exc:
        await trace_notify(
            "handle_user_premium_message:exception",
            message=message,
            user_id=user_id,
            state=user_states.get(user_id),
            exc=exc,
        )
        raise

@dp.callback_query(lambda c: c.data.startswith("req:approve:"))
async def cb_req_approve(call: CallbackQuery):
    if not call.from_user or call.from_user.id not in admin_ids_cache:
        return
    admin_id = call.from_user.id
    order_id = call.data.split(":", 2)[2]
    req = await premium_get_request(order_id)
    if not req:
        await call.answer("Ariza topilmadi.", show_alert=True)
        return
    if safe_text(req["status"]) == "approved":
        await call.answer("Allaqachon tasdiqlangan.", show_alert=True)
        try:
            await call.message.delete()
        except Exception:
            pass
        return
    await premium_add_user_balance(int(req["user_id"]), int(req["requested_amount"]))
    await premium_update_request_status(order_id, "approved", admin_id=admin_id)
    user_msg = f"✅ To'lov tasdiqlandi.\nHisobingizga {premium_currency(req['requested_amount'])} so'm qo'shildi."
    admin_msg = f"✅ Tasdiqlandi: {order_id}"
    await safe_send(int(req["user_id"]), user_msg)
    await safe_send(admin_id, admin_msg)
    await notify_payment_groups_text(f"{user_msg}\nOrder ID: {order_id}")
    await call.answer("Tasdiqlandi", show_alert=False)
    try:
        await call.message.delete()
    except Exception:
        pass


@dp.callback_query(lambda c: c.data.startswith("req:reject:"))
async def cb_req_reject(call: CallbackQuery):
    if not call.from_user or call.from_user.id not in admin_ids_cache:
        return
    admin_id = call.from_user.id
    order_id = call.data.split(":", 2)[2]
    req = await premium_get_request(order_id)
    if not req:
        await call.answer("Ariza topilmadi.", show_alert=True)
        return
    await premium_update_request_status(order_id, "rejected", admin_id=admin_id, rejection_reason="Admin rejected")
    user_msg = f"❌ To'lov rad etildi.\nOrder ID: {order_id}"
    admin_msg = f"❌ Rad etildi: {order_id}"
    await safe_send(int(req["user_id"]), user_msg)
    await safe_send(admin_id, admin_msg)
    await notify_payment_groups_text(f"{user_msg}")
    await call.answer("Rad etildi", show_alert=False)
    try:
        await call.message.delete()
    except Exception:
        pass


async def premium_expiry_worker():
    while True:
        try:
            await premium_mark_expired_requests()
        except Exception:
            logger.exception("premium_expiry_worker xatosi")
        await asyncio.sleep(60)


# ===================== GLOBAL XATO HANDLER =====================
# Barcha aiogram handlerlarida ushlanmagan xatolarni ushlaydi
from aiogram.types import ErrorEvent

@dp.error()
async def global_error_handler(event: ErrorEvent):
    """Barcha handlerlarda ushlanmagan xatolarni logga yozadi."""
    exc = event.exception
    update = event.update

    user_id = None
    text = ""
    try:
        if update.message and update.message.from_user:
            user_id = update.message.from_user.id
            text = safe_text(update.message.text)
        elif update.callback_query and update.callback_query.from_user:
            user_id = update.callback_query.from_user.id
            text = safe_text(update.callback_query.data)
    except Exception:
        pass

    logger.error(
        "🔴 GLOBAL XATO | user_id=%s | text=%s | exc_type=%s | exc=%s",
        user_id,
        text[:80] if text else "",
        type(exc).__name__,
        exc,
        exc_info=exc,
    )

    # Bu yerda foydalanuvchiga umumiy xabar yuborilmaydi:
    # ko'p xatolar texnik, vaqtinchalik yoki allaqachon qayta ishlangan bo'ladi.
    # Log yetarli; keraksiz "xatolik yuz berdi" spam'i user chatiga chiqmaydi.

def admin_admin_kb() -> ReplyKeyboardMarkup:
    return build_admin_admin_kb()


async def clear_series_episodes_db(series_code: str) -> None:
    log_handler("clear_series_episodes_db", data=safe_text(series_code))
    series_code_s = safe_text(series_code)
    if not series_code_s:
        return
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM episodes WHERE series_code = ?", (series_code_s,))
        await db.execute("DELETE FROM series_seasons WHERE series_code = ?", (series_code_s,))
        await db.execute("DELETE FROM series_previews WHERE series_code = ?", (series_code_s,))
        await db.commit()


async def set_series_seasons_db(series_code: str, ranges: List[Tuple[int, int]]) -> None:
    log_handler("set_series_seasons_db", data=safe_text(series_code))
    series_code_s = safe_text(series_code)
    if not series_code_s:
        return
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("DELETE FROM series_seasons WHERE series_code = ?", (series_code_s,))
        for idx, (start_episode, end_episode) in enumerate(ranges, start=1):
            await db.execute(
                """
                INSERT OR REPLACE INTO series_seasons(series_code, season_number, start_episode, end_episode)
                VALUES (?, ?, ?, ?)
                """,
                (series_code_s, int(idx), int(start_episode), int(end_episode)),
            )
        await db.commit()


async def remove_series_db(series_code: str) -> bool:
    log_handler("remove_series_db", data=safe_text(series_code))
    series_code_s = safe_text(series_code)
    if not series_code_s:
        return False
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT 1 FROM series WHERE series_code = ?", (series_code_s,))
        exists = await cur.fetchone()
        if not exists:
            return False
        await db.execute("DELETE FROM episodes WHERE series_code = ?", (series_code_s,))
        await db.execute("DELETE FROM series_seasons WHERE series_code = ?", (series_code_s,))
        await db.execute("DELETE FROM series_previews WHERE series_code = ?", (series_code_s,))
        await db.execute("DELETE FROM publish_posts WHERE code = ? AND kind = 'series'", (series_code_s,))
        await db.execute("DELETE FROM series WHERE series_code = ?", (series_code_s,))
        await db.commit()
    try:
        await recycle_series_code(series_code_s)
    except Exception:
        logger.exception("recycle_series_code failed for %s", series_code_s)
    return True


async def list_published_posts_for_channel(channel_id: str) -> List[Tuple[str, str, Optional[int]]]:
    log_handler("list_published_posts_for_channel", data=safe_text(channel_id))
    channel_s = safe_text(channel_id)
    if not channel_s:
        return []
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT kind, code, message_id
            FROM publish_posts
            WHERE channel_id = ? AND status = 'published'
            ORDER BY COALESCE(updated_at, created_at) DESC
            """,
            (channel_s,),
        )
        rows = await cur.fetchall()
    return [(safe_text(kind), safe_text(code), int(message_id) if message_id is not None else None) for kind, code, message_id in rows]


async def update_publish_post_channel(code: str, new_channel: str) -> None:
    log_handler("update_publish_post_channel", data=f"{safe_text(code)}->{safe_text(new_channel)}")
    code_s = safe_text(code)
    channel_s = safe_text(new_channel)
    if not code_s or not channel_s:
        return
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE publish_posts SET channel_id = ?, updated_at = ? WHERE code = ?",
            (channel_s, now_utc().isoformat(), code_s),
        )
        await db.commit()


async def store_account_snapshot_message_id(message_id: Optional[int]) -> None:
    log_handler("store_account_snapshot_message_id", data=str(message_id))
    # Snapshot uchun alohida settings yozuvi saqlaymiz.
    try:
        await settings_set("account_snapshot_message_id", "" if message_id is None else str(int(message_id)))
    except Exception:
        logger.exception("store_account_snapshot_message_id failed")


async def log_startup_check() -> None:
    try:
        async with aiosqlite.connect(DB_FILE) as db:
            cur = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = {row[0] for row in await cur.fetchall()}
        required = {"settings", "users", "groups", "join_monitored", "social_networks", "pending_join_requests", "publish_posts", "movies", "series", "series_previews", "episodes", "series_seasons", "copyright_allowlist", "copyright_exempt_content", "bot_admins", "premium_items", "premium_plans", "user_balances", "premium_subscriptions", "payment_cards", "payment_requests", "payment_attempts", "code_recycle_pool", "managed_channels", "account_snapshots", "account_backup_state", "archive_messages", "ads", "movie_ads"}
        missing = sorted(required - tables)
        if missing:
            logger.warning("Startup check: missing tables: %s", ", ".join(missing))
        else:
            logger.info("Startup check: all required tables are present.")
    except Exception:
        logger.exception("log_startup_check failed")


# ===================== USER MANAGEMENT / COMPATIBILITY HELPERS =====================

def _fmt_duration(seconds: Optional[int]) -> str:
    if not seconds or seconds <= 0:
        return "-"
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days} kun")
    if hours:
        parts.append(f"{hours} soat")
    if minutes:
        parts.append(f"{minutes} minut")
    if secs and not parts:
        parts.append(f"{secs} soniya")
    return " ".join(parts) if parts else "0 soniya"


def _parse_duration_spec(spec: str) -> Optional[int]:
    s = safe_text(spec).lower().replace(" ", "")
    if not s:
        return None
    total = 0
    found = False
    for num, unit in re.findall(r"(\d+)([dhm])", s):
        found = True
        n = int(num)
        if unit == "d":
            total += n * 86400
        elif unit == "h":
            total += n * 3600
        elif unit == "m":
            total += n * 60
    if not found or total <= 0:
        return None
    return total


def append_download_count_to_caption(caption: Optional[str], count: int, prefix: str = "📥 Yuklashlar soni") -> str:
    base = safe_text(caption)
    count = max(0, int(count))
    extra = f"{prefix}: <b>{count}</b>"
    if not base:
        return extra
    if extra in base:
        return base
    return f"{base}\n\n{extra}"


async def ensure_user_management_schema() -> None:
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS blocked_users (
                user_id INTEGER PRIMARY KEY,
                blocked_until TEXT,
                blocked_by INTEGER,
                reason TEXT,
                blocked_at TEXT,
                username TEXT,
                first_name TEXT,
                total_messages INTEGER DEFAULT 0,
                last_seen_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_stats (
                user_id INTEGER PRIMARY KEY,
                movie_sends INTEGER DEFAULT 0,
                series_sends INTEGER DEFAULT 0,
                ad_views INTEGER DEFAULT 0,
                ad_clicks INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                activity TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        # Vaqt o'tishi bilan schema kengaysa ham eski DB buzilmasin.
        try:
            cur = await db.execute("PRAGMA table_info(users)")
            user_cols = {row[1] for row in await cur.fetchall()}
        except Exception:
            user_cols = set()
        for col, ddl in {
            "username": "TEXT",
            "first_name": "TEXT",
            "subscribed": "INTEGER DEFAULT 0",
            "last_validated_at": "TEXT",
            "last_seen_at": "TEXT",
            "total_messages": "INTEGER DEFAULT 0",
        }.items():
            if col not in user_cols:
                try:
                    await db.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
                except Exception:
                    pass
        await db.commit()


async def record_user_activity(
    user_id: int,
    *,
    movie: int = 0,
    series: int = 0,
    ad_view: int = 0,
    ad_click: int = 0,
    note: str = "",
) -> None:
    await ensure_user_management_schema()
    uid = _safe_int(user_id)
    if uid is None:
        return
    total = max(0, int(movie)) + max(0, int(series)) + max(0, int(ad_view)) + max(0, int(ad_click))
    try:
        await add_user_db(uid)
    except Exception:
        pass
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE users SET total_messages = COALESCE(total_messages, 0) + ?, last_seen_at = ? WHERE user_id = ?",
            (total if total > 0 else 1, now_utc().isoformat(), uid),
        )
        if note:
            await db.execute(
                "INSERT INTO user_activity_log(user_id, activity, created_at) VALUES(?, ?, ?)",
                (uid, safe_text(note), now_utc().isoformat()),
            )
        await db.commit()
    if movie:
        await increment_user_stat(uid, "movie_sends", int(movie))
    if series:
        await increment_user_stat(uid, "series_sends", int(series))
    if ad_view:
        await increment_user_stat(uid, "ad_views", int(ad_view))
    if ad_click:
        await increment_user_stat(uid, "ad_clicks", int(ad_click))


async def get_movie_downloads_total(code: str) -> int:
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT COALESCE(downloads, 0) FROM movies WHERE code = ?", (safe_text(code),))
        row = await cur.fetchone()
    return int(row[0] or 0) if row else 0


async def get_top_contents(limit: int = 15) -> List[Tuple[str, int, str]]:
    items: List[Tuple[str, int, str]] = []
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT code, COALESCE(title, ''), COALESCE(downloads, 0) FROM movies")
        movie_rows = await cur.fetchall()
        cur = await db.execute(
            """
            SELECT s.series_code, COALESCE(s.title, ''),
                   COALESCE((SELECT SUM(COALESCE(e.downloads, 0)) FROM episodes e WHERE e.series_code = s.series_code), 0)
            FROM series s
            """
        )
        series_rows = await cur.fetchall()
    for code, title, downloads in movie_rows:
        title_s = safe_text(title)
        if title_s:
            items.append((title_s, int(downloads or 0), safe_text(code)))
    for code, title, downloads in series_rows:
        title_s = safe_text(title)
        if title_s:
            items.append((title_s, int(downloads or 0), safe_text(code)))
    items.sort(key=lambda x: (-x[1], x[0].lower(), x[2]))
    return items[: max(1, int(limit))]


async def list_user_stats(limit: int = 50) -> List[Tuple[Any, ...]]:
    await ensure_user_management_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT u.user_id, COALESCE(u.username, ''), COALESCE(u.first_name, ''),
                   COALESCE(us.movie_sends, 0), COALESCE(us.series_sends, 0),
                   COALESCE(us.ad_views, 0), COALESCE(us.ad_clicks, 0),
                   COALESCE(u.total_messages, 0), COALESCE(u.last_seen_at, '')
            FROM users u
            LEFT JOIN user_stats us ON us.user_id = u.user_id
            ORDER BY (COALESCE(us.movie_sends, 0) + COALESCE(us.series_sends, 0) + COALESCE(us.ad_views, 0) + COALESCE(us.ad_clicks, 0)) DESC,
                     COALESCE(u.total_messages, 0) DESC,
                     u.user_id ASC
            LIMIT ?
            """,
            (int(limit),),
        )
        return await cur.fetchall()


async def search_user_records(query: str, limit: int = 50) -> List[Tuple[Any, ...]]:
    q = safe_text(query)
    await ensure_user_management_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        if re.fullmatch(r"\d+", q):
            cur = await db.execute(
                """
                SELECT u.user_id, COALESCE(u.username, ''), COALESCE(u.first_name, ''),
                       COALESCE(us.movie_sends, 0), COALESCE(us.series_sends, 0),
                       COALESCE(us.ad_views, 0), COALESCE(us.ad_clicks, 0),
                       COALESCE(u.total_messages, 0), COALESCE(u.last_seen_at, ''),
                       COALESCE(b.blocked_until, ''), COALESCE(b.reason, '')
                FROM users u
                LEFT JOIN user_stats us ON us.user_id = u.user_id
                LEFT JOIN blocked_users b ON b.user_id = u.user_id
                WHERE u.user_id = ?
                """,
                (int(q),),
            )
            rows = await cur.fetchall()
        else:
            like = f"%{q}%"
            cur = await db.execute(
                """
                SELECT u.user_id, COALESCE(u.username, ''), COALESCE(u.first_name, ''),
                       COALESCE(us.movie_sends, 0), COALESCE(us.series_sends, 0),
                       COALESCE(us.ad_views, 0), COALESCE(us.ad_clicks, 0),
                       COALESCE(u.total_messages, 0), COALESCE(u.last_seen_at, ''),
                       COALESCE(b.blocked_until, ''), COALESCE(b.reason, '')
                FROM users u
                LEFT JOIN user_stats us ON us.user_id = u.user_id
                LEFT JOIN blocked_users b ON b.user_id = u.user_id
                WHERE CAST(u.user_id AS TEXT) LIKE ?
                   OR COALESCE(u.username, '') LIKE ?
                   OR COALESCE(u.first_name, '') LIKE ?
                ORDER BY COALESCE(u.total_messages, 0) DESC, u.user_id ASC
                LIMIT ?
                """,
                (like, like, like, int(limit)),
            )
            rows = await cur.fetchall()
    return rows


async def get_active_block(user_id: int) -> Optional[Tuple[Any, ...]]:
    uid = _safe_int(user_id)
    if uid is None:
        return None
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute(
            """
            SELECT user_id, blocked_until, blocked_by, reason, blocked_at, username, first_name, total_messages, last_seen_at
            FROM blocked_users
            WHERE user_id = ?
            """,
            (uid,),
        )
        return await cur.fetchone()


async def block_user(user_id: int, duration_spec: str, blocked_by: Optional[int] = None, reason: Optional[str] = None) -> Optional[datetime.datetime]:
    seconds = _parse_duration_spec(duration_spec)
    if not seconds:
        return None
    uid = _safe_int(user_id)
    if uid is None:
        return None
    until = now_utc() + datetime.timedelta(seconds=int(seconds))
    await ensure_user_management_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            """
            INSERT INTO blocked_users(user_id, blocked_until, blocked_by, reason, blocked_at, username, first_name, total_messages, last_seen_at)
            VALUES(?, ?, ?, ?, ?, 
                   COALESCE((SELECT username FROM users WHERE user_id = ?), ''),
                   COALESCE((SELECT first_name FROM users WHERE user_id = ?), ''),
                   COALESCE((SELECT total_messages FROM users WHERE user_id = ?), 0),
                   COALESCE((SELECT last_seen_at FROM users WHERE user_id = ?), ?))
            ON CONFLICT(user_id) DO UPDATE SET
                blocked_until = excluded.blocked_until,
                blocked_by = excluded.blocked_by,
                reason = excluded.reason,
                blocked_at = excluded.blocked_at,
                username = excluded.username,
                first_name = excluded.first_name,
                total_messages = excluded.total_messages,
                last_seen_at = excluded.last_seen_at
            """,
            (
                uid,
                until.isoformat(),
                int(blocked_by) if blocked_by else None,
                safe_text(reason) or None,
                now_utc().isoformat(),
                uid, uid, uid, uid, now_utc().isoformat(),
            ),
        )
        await db.commit()
    try:
        await safe_send(uid, f"⛔ Siz { _fmt_duration(int(seconds)) } ga bloklandingiz.\n\nSabab: {safe_text(reason) or '-'}")
    except Exception:
        pass
    return until


async def unblock_user(user_id: int, notify: bool = True) -> bool:
    uid = _safe_int(user_id)
    if uid is None:
        return False
    await ensure_user_management_schema()
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT user_id FROM blocked_users WHERE user_id = ?", (uid,))
        row = await cur.fetchone()
        if not row:
            return False
        await db.execute("DELETE FROM blocked_users WHERE user_id = ?", (uid,))
        await db.commit()
    if notify:
        try:
            await safe_send(uid, "✅ Sizning blockingiz olib tashlandi.")
        except Exception:
            pass
    return True


async def list_blocked_users(limit: int = 200) -> List[Tuple[Any, ...]]:
    return await list_blocked_users_db(limit)


def build_top_rank_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Bosh sahifa", callback_data="home:menu")],
            [InlineKeyboardButton(text="⭐ Premium", callback_data="premium2")],
            [InlineKeyboardButton(text="🔍 Kinolarni qidirish", callback_data="search_help")],
        ]
    )


async def reset_to_users_admin(admin_id: int):
    admin_states[admin_id] = {"action": "users_menu", "step": "menu"}
    await safe_send(admin_id, "👥 Foydalanuvchilar menyusi.", reply_markup=admin_users_kb())


@dp.callback_query(lambda c: c.data == "home:menu")
async def cb_home_menu(call: CallbackQuery):
    if not call.from_user:
        return
    if await is_user_blocked(call.from_user.id):
        await call.answer("Siz vaqtincha bloklangansiz.", show_alert=True)
        return
    await _user_edit_or_send(
        call,
        welcome_text(safe_text(getattr(call.from_user, "first_name", None)) or "do'stim"),
        reply_markup=build_user_home_kb(),
    )
    await call.answer()


@dp.callback_query(lambda c: c.data == "toprank")
async def cb_top_rank(call: CallbackQuery):
    if not call.from_user:
        return
    if await is_user_blocked(call.from_user.id):
        await call.answer("Siz vaqtincha bloklangansiz.", show_alert=True)
        return
    rows = await get_top_contents(limit=15)
    if not rows:
        await _user_edit_or_send(call, "🏆 Hozircha reyting uchun ma'lumot yo'q.", reply_markup=build_top_rank_kb())
        await call.answer()
        return
    lines = ["🏆 Top 15 eng ko'p yuklangan kino va seriallar:", "", "<pre>"]
    for i, (title, downloads, code) in enumerate(rows, 1):
        title_s = truncate_text(title, 42) or title
        lines.append(f"{i}. {html.escape(safe_text(title_s))} | {int(downloads)} | {html.escape(safe_text(code))}")
    lines.append("</pre>")
    await _user_edit_or_send(call, "\n".join(lines), reply_markup=build_top_rank_kb(), parse_mode="HTML")
    await call.answer()


@dp.callback_query(lambda c: c.data.startswith("ad_click:"))
async def cb_ad_click(call: CallbackQuery):
    if not call.from_user:
        return
    try:
        _, ad_id_raw, idx_raw = call.data.split(":")
        ad_id = int(ad_id_raw)
        idx = int(idx_raw)
    except Exception:
        await call.answer("Reklama topilmadi.", show_alert=True)
        return
    async with aiosqlite.connect(DB_FILE) as db:
        cur = await db.execute("SELECT button_text, button_url FROM ads WHERE id = ?", (ad_id,))
        row = await cur.fetchone()
        if not row:
            await call.answer("Reklama topilmadi.", show_alert=True)
            return
        button_text, button_url = row
    buttons = parse_inline_button_pairs(button_text, button_url)
    if idx < 0 or idx >= len(buttons):
        await call.answer("Tugma topilmadi.", show_alert=True)
        return
    _, url = buttons[idx]
    await record_user_activity(call.from_user.id, ad_click=1, note=f"ad_click:{ad_id}")
    try:
        async with aiosqlite.connect(DB_FILE) as db:
            await db.execute("UPDATE ads SET clicks = COALESCE(clicks, 0) + 1 WHERE id = ?", (ad_id,))
            await db.commit()
    except Exception:
        pass
    await call.answer(url=url)


async def background_user_block_watcher() -> None:
    while True:
        try:
            await ensure_user_management_schema()
            async with aiosqlite.connect(DB_FILE) as db:
                cur = await db.execute("SELECT user_id, blocked_until FROM blocked_users")
                rows = await cur.fetchall()
            now = now_utc()
            for uid, blocked_until in rows:
                try:
                    if blocked_until:
                        until = datetime.datetime.fromisoformat(safe_text(blocked_until))
                    else:
                        until = None
                except Exception:
                    until = None
                if until and until <= now:
                    await unblock_user(int(uid), notify=True)
        except Exception:
            logger.exception("background_user_block_watcher failed")
        await asyncio.sleep(30)


async def main():
    log_handler("main")
    Track.install()
    loop = asyncio.get_running_loop()

    # Asyncio xatolarini har doim logga yozamiz (DEBUG_TRACE dan qat'iy nazar)
    def _handle_asyncio_exception(loop, context):
        msg = context.get('message', 'Asyncio exception')
        exc = context.get('exception')
        if exc:
            logger.error(
                "🔴 ASYNCIO XATO | %s | %s",
                msg,
                exc,
                exc_info=exc,
            )
        else:
            logger.error("🔴 ASYNCIO XATO | %s | context=%s", msg, context)
    loop.set_exception_handler(_handle_asyncio_exception)

    Track.set_asyncio_loop_handler(loop)
    await init_db()
    await ensure_user_management_schema()
    await load_admin_cache()
    await log_startup_check()
    if not await settings_get("codes_link"):
        await settings_set("codes_link", REQUIRED_CHANNEL or "")
    me = await tg_get_me()
    bot_identity["id"] = me.get("id")
    bot_identity["username"] = me.get("username")
    asyncio.create_task(background_sub_check())
    asyncio.create_task(background_user_block_watcher())
    asyncio.create_task(account_channel_watcher())
    asyncio.create_task(publish_worker())
    asyncio.create_task(premium_expiry_worker())
    asyncio.create_task(warmup_all_series_preview_cache())
    await load_pending_publish_jobs()
    logger.info("Bot ishga tushdi. username=%s", bot_identity.get("username"))
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot to'xtadi.")
    except Exception:
        logger.exception("Kutilmagan xatolik yuz berdi.")
