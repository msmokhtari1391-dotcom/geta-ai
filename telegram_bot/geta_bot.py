# -*- coding: utf-8 -*-
# Geta (گتا) - Telegram bot
import base64
import hashlib
import hmac
import json
import os
import re
import signal
import threading
import time
from collections import deque

from .config import *
from .ai import (ask_ai, refresh_models, web_answer, llm, QUESTION_STARTS, wants_diss, diss_target, has_swear,
                time_sensitive, jane_read, text_signals, is_insult_or_swear, analyze_media)
from .tg import call, send, edit, answer_cb, typing, msg_id, edit_or_send, send_long, download_file
from .storage import DB, LOCK, save_db, chat_data, sys_data, is_owner, owner_id, owner_ids, owner_call_name, set_owner_call_name
from . import backup
from . import games as G
from . import engine as E
from . import detective as DT
from . import mindread as MR
from . import court as CT
from . import scenario as SC
from .ai import tehran_now
import random
import sys
_BALE_DIR_REF = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'bale_bot')
if _BALE_DIR_REF not in sys.path:
    sys.path.insert(0, _BALE_DIR_REF)
import web_auth_bridge as WA

if not TELEGRAM_BOT_TOKEN:
    raise SystemExit("GETA_TELEGRAM_TOKEN رو تنظیم کن")

LOG = {}  # چند پیام آخر هر چت (فقط رم) برای «گتا خلاصه»
ULOG = {}  # چند پیام آخر هر نفر توی هر چت (برای اینکه پاتریک جین بتونه «بخونتش»)
JANE_MIDS = {}  # پیام‌هایی که پاتریک جین توی گپ فرستاده (ریپلای روشون = ادامه‌ی حرف با پاتریک)
CONV = {}  # حافظه‌ی کوتاه گفتگو با گتا (هر چت) تا رشته‌ی حرف رو نگه داره
FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_ROAST_LAST = {}  # جلوگیری از FloodWait در کل‌کل مداوم با ربات هدف

_ROAST_ANGLES = [
    "خیلی کوتاه و ۱ تا ۲ جمله‌ی مرگبار و کوبنده؛ مستقیم روی یکی از کلمه‌های خودش دست بذار و مسخره‌ش کن.",
    "با یه سوالِ تحقیرآمیز و نیش‌دار که اعتمادبه‌نفس پوشالیش رو پودر کنه، بدون طول دادن.",
    "استعاره یا ادعایی که توی همین پیامش آورده رو بردار و برعکسش رو بکوب تو صورت خودش.",
    "با خونسردیِ لات‌گونه و تحقیرِ باحال طوری جواب بده که انگار اصلاً در حد کل‌کل با تو نیست، با چاشنی فحش سنگین.",
    "یه سناریوی کوتاه و خنده‌دار درباره‌ی همین حرفی که الان زده بساز که کل گروه بترکن از خنده.",
]

LOCK_TRIGGERS = (
    "دهنشو سرویس", "دهنش رو سرویس", "سرویسش کن", "سرویسش",
    "قفل کن روش", "روش قفل کن", "قفلش کن", "قفل کن",
    "برو رو مخش", "برین بهش", "برین ب این", "برین به این", "برین روش", "برین تو دهنش", "بگا", "بگاش", "ننشو", "مادرشو", "خواهرشو", "پارش کن", "جرش بده", "بشورش", "فحش", "ولش نکن", "بی‌خیالش نشو", "بیخیالش نشو",
    "گیر بده بهش", "بهش گیر بده", "بیفت به جونش", "بفت به جونش",
    "هر پیامی داد", "هرچی گفت", "تا بگم بسه", "تا وقتی بگم بسه",
    "شروع کن به شستن", "حالشو جا بیار", "تیکه‌پاره‌ش کن", "تیکه پارش کن",
)

STOP_TRIGGERS = (
    "بسه", "بس کن", "بسشه", "ولش کن", "ولشون کن", "تمومش کن",
    "آروم باش", "اروم باش", "کافیه", "بیخیالش شو", "بی‌خیالش شو",
    "دست بردار", "تموم کن", "استاپ", "stop",
)


def _norm_simple(s):
    return re.sub(r"\s+", " ", (s or "").replace("\u200c", " ").replace("ي", "ی").replace("ك", "ک")).strip().lower()


def _is_lock_cmd(rest):
    t = _norm_simple(rest)
    return any(_norm_simple(k) in t for k in LOCK_TRIGGERS)


def _is_stop_cmd(text_or_rest):
    t = _norm_simple(text_or_rest).strip(" .!؟?،,:;")
    if not t:
        return False
    for k in STOP_TRIGGERS:
        kn = _norm_simple(k)
        if t == kn or t.startswith(kn + " "):
            return True
    return False


_VEGA_MUTED_CIDS = set()  # فقط در رم (با ری‌استارت سرور دوباره شکار وگا خودکار فعاله)


def _is_vega_user(user):
    if not user:
        return False
    # یوزرنیم یا باتِ هدف (Vega AI)
    un = str(user.get("username") or "").strip().lstrip("@").lower()
    if ROAST_TARGET_BOT and un and (un == ROAST_TARGET_BOT or "vega" in un):
        return True
    first = str(user.get("first_name") or "").strip().lower()
    last = str(user.get("last_name") or "").strip().lower()
    full_name = (first + " " + last).strip()
    # شناسایی وگا از روی اسم (معمولاً Vega AI یا Vega Agent هستن)
    if "vega" in full_name or "وگا" in full_name:
        return True
    return False


def _find_target_last_mid(cid, t_uid):
    """پیدا کردن آخرین آیدی پیامِ کاربر هدف در این چت از روی کش."""
    with _MSG_CACHE_LOCK:
        matches = [mid for (c_id, mid), m in MSG_CACHE.items() 
                   if c_id == str(cid) and str(m.get("user", {}).get("id")) == str(t_uid)]
    return max(matches) if matches else None


def _is_roast_target(user, c=None, cid=None):
    if not user:
        return False
    uid_str = str(user.get("id") or "")
    if c is not None:
        locked = c.get("locked_targets") or {}
        if uid_str and uid_str in locked:
            return True
    if cid is not None and str(cid) in _VEGA_MUTED_CIDS:
        return False
    return _is_vega_user(user)


_PENDING_ROASTS = {}   # (str(cid), mid) -> {"ver": int, "text": str, ...}
_PENDING_LOCK = threading.Lock()
_ROASTED_MIDS = deque(maxlen=400)  # جلوگیری از دو بار جواب دادن به یک message_id
_ROAST_DEBOUNCE_SEC = 1.2          # صبر کوتاه بعد از آخرین ادیت تا پیام استریم‌شده کامل بشه
_ROAST_MEDIA_DEBOUNCE_SEC = 0.35   # صبر خیلی کوتاه برای رسانه (در صورت ادیت فوری کپشن)
_ROAST_PLACEHOLDER_WAIT = 45.0     # صبر کافی تا ایجنت وگا فکرش رو تموم کنه و پیام اصلی رو ادیت کنه

MSG_CACHE = {}          # (str(cid), mid) -> {"text": str, "m": dict, "user": dict, "t": float}
_MSG_CACHE_LOCK = threading.Lock()
SEEN_USERS = {}         # str(cid) -> {key_lower: user_dict}
_MEDIA_DESC_CACHE = {}  # file_unique_id -> analyzed Persian text
_MEDIA_CACHE_LOCK = threading.Lock()

_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\u200e\u200f\ufeff\u2060\u2066-\u2069\u202a-\u202e\u2800\u00a0]+")

_AGENT_STATUS_PAT = re.compile(
    r"(?:vega\s*[·•\-:]\s*agent\s*run|agent\s*run|session\s*ready|context\s*loaded"
    r"|reading\s*your\s*message|analyzing\s*your\s*message|preparing\s*response"
    r"|calling\s*tool|searching\s*web|running\s*agent|thinking\.{0,3}$)",
    re.I | re.M,
)

_PLACEHOLDER_PAT = re.compile(
    r"(?:در\s*حال\s*(?:تایپ|فکر|لود|بارگذاری|پردازش|ساخت|تولید|پاسخ|جستجو|خواندن|نوشتن|آماده)"
    r"|لود\s*کردن\s*کانکست|بارگذاری\s*کانکست|چند\s*لحظه|صبر\s*کن|یه\s*لحظه"
    r"|loading|thinking|generating|processing|typing|please\s*wait|fetching|context\s*loaded)",
    re.I,
)


def _strip_invisible(text):
    return _INVISIBLE_RE.sub("", str(text or "")).strip()


def _extract_raw_text(m):
    if not isinstance(m, dict):
        return ""
    txt = (m.get("text") or m.get("caption") or "").strip()
    if not txt:
        q = m.get("quote") or {}
        if isinstance(q, dict):
            txt = (q.get("text") or "").strip()
    return txt


def _cache_msg(cid, m):
    if cid is None or not isinstance(m, dict):
        return
    mid = m.get("message_id")
    user = m.get("from") or {}
    txt = _extract_raw_text(m)
    if user.get("id"):
        u_map = SEEN_USERS.setdefault(str(cid), {})
        un = str(user.get("username") or "").strip().lstrip("@").lower()
        if un:
            u_map["@" + un] = user
            u_map[un] = user
        fn = _norm_simple(G.uname(user))
        if fn:
            u_map[fn] = user
        u_map[str(user.get("id"))] = user
    if mid is None:
        return
    key = (str(cid), mid)
    with _MSG_CACHE_LOCK:
        prev = MSG_CACHE.get(key) or {}
        merged_m = dict(prev.get("m") or {})
        merged_m.update(m)
        best_txt = txt if _strip_invisible(txt) else (prev.get("text") or txt)
        MSG_CACHE[key] = {"text": best_txt, "m": merged_m, "user": user or prev.get("user") or {}, "t": time.time()}
        if len(MSG_CACHE) > 900:
            oldest = sorted(MSG_CACHE.items(), key=lambda kv: kv[1].get("t", 0))[:200]
            for ok_k, _ in oldest:
                MSG_CACHE.pop(ok_k, None)


def _get_fresh_reply(cid, rep):
    """اگر پیام ریپلای‌شده بعداً ادیت شده باشه (مثل پیام‌های استریم وگا)، جدیدترین نسخه رو از کش برمی‌گردونه."""
    if not isinstance(rep, dict) or not rep:
        return {}
    mid = rep.get("message_id")
    if mid is None:
        return rep
    with _MSG_CACHE_LOCK:
        cached = MSG_CACHE.get((str(cid), mid))
    if not cached:
        return rep
    merged = dict(rep)
    cm = cached.get("m") or {}
    for k, v in cm.items():
        if k in ("text", "caption"):
            if _strip_invisible(v) and not _is_placeholder_text(v):
                merged[k] = v
        elif v is not None and (k not in merged or k in ("photo", "animation", "sticker", "video", "video_note", "document", "voice", "audio")):
            merged[k] = v
    if cached.get("text") and not _strip_invisible(merged.get("text") or merged.get("caption") or ""):
        merged["text"] = cached["text"]
    return merged


def _is_placeholder_text(text, is_locked_target=False):
    """تشخیص پیام‌های وضعیت/ایجنت/لودینگ یا صرفاً کاراکترهای نامرئی."""
    t = _strip_invisible(text)
    if not t:
        return True
    if re.fullmatch(r"[\.…⏳⌛🔄💭🪶⚡🧠🤖\s]+", t):
        return True
    if _AGENT_STATUS_PAT.search(t):
        fa_chars = len(re.findall(r"[\u0600-\u06FF]", t))
        # اگه هدف قفل‌شده است و حتی یه ذره فارسی داره (مثل «در حال...»)، بازم ریپلای بزن تا ساکت نمونه
        if is_locked_target and fa_chars > 2:
            return False
        if fa_chars < 15:
            return True
    if _PLACEHOLDER_PAT.search(t) and len(t) < 180:
        fa_chars = len(re.findall(r"[\u0600-\u06FF]", t))
        if is_locked_target and fa_chars > 2:
            return False
        if fa_chars < 15 or "در حال" in t or "لود کردن" in t:
            return True
    return False


_SERVICE_KEYS = (
    "new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo",
    "delete_chat_photo", "group_chat_created", "supergroup_chat_created",
    "channel_chat_created", "migrate_to_chat_id", "migrate_from_chat_id",
    "pinned_message",
)

_MEDIA_KEYS = ("photo", "animation", "sticker", "video", "video_note", "voice", "audio", "document", "dice", "poll")


def _has_media(m):
    if not isinstance(m, dict) or any(k in m for k in _SERVICE_KEYS):
        return False
    return any(bool(m.get(k)) for k in _MEDIA_KEYS)


def _describe_non_text_message(m):
    """توضیح کوتاه فقط برای پیام‌هایی که واقعاً رسانه دارن؛ برای پیام خالیِ بدون رسانه رشته‌ی خالی برمی‌گردونه تا منتظر ادیت بمونه."""
    if not isinstance(m, dict) or any(k in m for k in _SERVICE_KEYS):
        return ""
    if m.get("animation"):
        return "[یک گیف فرستاد]"
    doc = m.get("document") or {}
    if doc:
        mime = str(doc.get("mime_type") or "").lower()
        if "gif" in mime or "mp4" in mime or "video" in mime:
            return "[یک گیف فرستاد]"
        if mime.startswith("image/"):
            return "[یک عکس فرستاد]"
        return "[یک فایل فرستاد]"
    if m.get("sticker"):
        em = (m.get("sticker") or {}).get("emoji") or ""
        return f"[یک استیکر {em} فرستاد]".strip()
    if m.get("photo"):
        return "[یک عکس فرستاد]"
    if m.get("video") or m.get("video_note"):
        return "[یک ویدیو فرستاد]"
    if m.get("voice") or m.get("audio"):
        return "[یک ویس/صدا فرستاد]"
    if m.get("dice"):
        d = m.get("dice") or {}
        return f"[تاس/ایموجی شانسی {d.get('emoji', '')} با عدد {d.get('value', '')} فرستاد]".strip()
    if m.get("poll"):
        q = (m.get("poll") or {}).get("question") or ""
        return f"[نظرسنجی فرستاد: «{q[:150]}»]" if q else "[نظرسنجی فرستاد]"
    return ""


def _media_candidates(m):
    """استخراج (file_id, mime_type, media_kind, unique_id, extra_hint) به ترتیب اولویت برای تحلیل بینایی/صوتی."""
    if not isinstance(m, dict):
        return []
    cands = []

    if m.get("photo"):
        photos = [p for p in (m.get("photo") or []) if isinstance(p, dict) and p.get("file_id")]
        if photos:
            pick = photos[-1]
            for p in reversed(photos):
                if int(p.get("file_size") or 0) <= 2_500_000:
                    pick = p
                    break
            cands.append((pick["file_id"], "image/jpeg", "عکس", pick.get("file_unique_id") or pick["file_id"], ""))

    if m.get("animation"):
        ani = m.get("animation") or {}
        mime = str(ani.get("mime_type") or "video/mp4").lower()
        fsize = int(ani.get("file_size") or 0)
        fname = str(ani.get("file_name") or "")
        if ani.get("file_id") and (not fsize or fsize <= 4_000_000):
            cands.append((ani["file_id"], mime if ("/" in mime) else "video/mp4", "گیف", ani.get("file_unique_id") or ani["file_id"], fname))
        th = ani.get("thumbnail") or ani.get("thumb") or {}
        if th.get("file_id"):
            cands.append((th["file_id"], "image/jpeg", "گیف (پیش‌نمایش)", th.get("file_unique_id") or th["file_id"], fname))

    if m.get("sticker"):
        st = m.get("sticker") or {}
        em = str(st.get("emoji") or "")
        sn = str(st.get("set_name") or "")
        hint = " ".join(x for x in [f"ایموجی: {em}" if em else "", f"پک: {sn}" if sn else ""] if x)
        is_anim = bool(st.get("is_animated"))
        is_vid = bool(st.get("is_video"))
        if not is_anim and not is_vid and st.get("file_id"):
            cands.append((st["file_id"], "image/webp", "استیکر", st.get("file_unique_id") or st["file_id"], hint))
        elif is_vid and st.get("file_id") and int(st.get("file_size") or 0) <= 2_500_000:
            cands.append((st["file_id"], "video/webm", "استیکر ویدیویی", st.get("file_unique_id") or st["file_id"], hint))
        th = st.get("thumbnail") or st.get("thumb") or {}
        if th.get("file_id"):
            cands.append((th["file_id"], "image/jpeg", "استیکر", th.get("file_unique_id") or th["file_id"], hint))

    if m.get("video") or m.get("video_note"):
        vid = m.get("video") or m.get("video_note") or {}
        kind = "ویدیو مسیج" if m.get("video_note") else "ویدیو"
        fsize = int(vid.get("file_size") or 0)
        mime = str(vid.get("mime_type") or "video/mp4").lower()
        if vid.get("file_id") and (not fsize or fsize <= 4_000_000):
            cands.append((vid["file_id"], mime if "/" in mime else "video/mp4", kind, vid.get("file_unique_id") or vid["file_id"], ""))
        th = vid.get("thumbnail") or vid.get("thumb") or {}
        if th.get("file_id"):
            cands.append((th["file_id"], "image/jpeg", kind + " (فریم پیش‌نمایش)", th.get("file_unique_id") or th["file_id"], ""))

    if m.get("document"):
        doc = m.get("document") or {}
        mime = str(doc.get("mime_type") or "").lower()
        fsize = int(doc.get("file_size") or 0)
        fname = str(doc.get("file_name") or "")
        if mime.startswith("image/") and doc.get("file_id") and (not fsize or fsize <= 3_500_000):
            cands.append((doc["file_id"], mime, "گیف" if "gif" in mime else "عکس", doc.get("file_unique_id") or doc["file_id"], fname))
        elif ("mp4" in mime or "video" in mime or "webm" in mime) and doc.get("file_id") and (not fsize or fsize <= 4_000_000):
            cands.append((doc["file_id"], mime, "گیف/ویدیو", doc.get("file_unique_id") or doc["file_id"], fname))
        th = doc.get("thumbnail") or doc.get("thumb") or {}
        if th.get("file_id"):
            cands.append((th["file_id"], "image/jpeg", "رسانه", th.get("file_unique_id") or th["file_id"], fname))

    if m.get("voice") or m.get("audio"):
        au = m.get("voice") or m.get("audio") or {}
        fsize = int(au.get("file_size") or 0)
        mime = str(au.get("mime_type") or ("audio/ogg" if m.get("voice") else "audio/mpeg")).lower()
        if au.get("file_id") and (not fsize or fsize <= 4_000_000):
            cands.append((au["file_id"], mime if "/" in mime else "audio/ogg", "ویس", au.get("file_unique_id") or au["file_id"], ""))

    return cands


def _tinyasr_transcribe(raw, mime):
    """تبدیل ویس به متن با TinyASR تلگرام (مدل فارسی fa) روی ai-geta؛ خطا = رشته خالی و فال‌بک به تحلیل قبلی."""
    try:
        import requests as _rq
        url = os.environ.get("TINYASR_URL", "https://ai-geta.vercel.app/api/tinyasr")
        secret = os.environ.get("TINYASR_SECRET") or TELEGRAM_BOT_TOKEN or ""
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["x-geta-tinyasr"] = hashlib.sha256(secret.encode()).hexdigest()
        r = _rq.post(url, json={
            "audio_base64": base64.b64encode(raw).decode("ascii"),
            "mime": mime or "audio/ogg",
        }, headers=headers, timeout=55)
        if r.status_code != 200:
            print(f"[TINYASR] http {r.status_code}: {r.text[:200]}", flush=True)
            return ""
        data = r.json() or {}
        text = str(data.get("text") or "").strip()
        if text:
            print(f"[TINYASR] fa ok ({data.get('duration_sec')}s, {data.get('ms')}ms): {text[:80]}", flush=True)
        return text
    except Exception as e:
        print(f"[TINYASR] error: {e}", flush=True)
        return ""


def _inspect_message_media(m, caption=""):
    """دانلود عکس/گیف/استیکر/ویدیو/ویس از تلگرام و بررسی محتوا و متن داخلش با هوش مصنوعی گتا."""
    cands = _media_candidates(m)
    if not cands:
        return _describe_non_text_message(m)

    for fid, mime, kind, uid_key, hint in cands:
        cache_k = f"{uid_key}|{(caption or '')[:40]}"
        with _MEDIA_CACHE_LOCK:
            cached = _MEDIA_DESC_CACHE.get(cache_k)
        if cached:
            return cached
        raw, fpath = download_file(fid, max_bytes=4_500_000)
        if not raw:
            continue
        low_p = (fpath or "").lower()
        eff_mime = mime
        if low_p.endswith(".webp"):
            eff_mime = "image/webp"
        elif low_p.endswith(".png"):
            eff_mime = "image/png"
        elif low_p.endswith(".jpg") or low_p.endswith(".jpeg"):
            eff_mime = "image/jpeg"
        elif low_p.endswith(".gif"):
            eff_mime = "image/gif"
        elif low_p.endswith(".mp4"):
            eff_mime = "video/mp4"
        elif low_p.endswith(".webm"):
            eff_mime = "video/webm"
        elif low_p.endswith(".oga") or low_p.endswith(".ogg"):
            eff_mime = "audio/ogg"
        elif low_p.endswith(".mp3"):
            eff_mime = "audio/mpeg"

        desc = ""
        if kind == "ویس" or eff_mime.startswith("audio/"):
            transcript = _tinyasr_transcribe(raw, eff_mime)
            if transcript:
                desc = f"متن ویس (TinyASR فارسی): «{transcript}»"
        if not desc:
            desc = analyze_media(raw, mime_type=eff_mime, media_kind=kind, caption=caption, extra_hint=hint)
        if desc:
            formatted = f"[محتوای {kind} ارسالی: {desc}]"
            with _MEDIA_CACHE_LOCK:
                _MEDIA_DESC_CACHE[cache_k] = formatted
                if len(_MEDIA_DESC_CACHE) > 250:
                    for k_old in list(_MEDIA_DESC_CACHE)[:80]:
                        _MEDIA_DESC_CACHE.pop(k_old, None)
            return formatted

    return _describe_non_text_message(m)


def _build_full_content(cid, m, raw_text=None, inspect_media=True):
    """ساخت متن کامل پیام شامل: تحلیل واقعی عکس/گیف/استیکر/ویدیو/ویس + کپشن یا متن اصلی."""
    m = m if isinstance(m, dict) else {}
    txt = (raw_text if raw_text is not None else _extract_raw_text(m)) or ""
    txt_clean = txt.strip()
    if not _strip_invisible(txt_clean) and m.get("message_id") is not None:
        with _MSG_CACHE_LOCK:
            cm = MSG_CACHE.get((str(cid), m.get("message_id")))
        if cm and _strip_invisible(cm.get("text")):
            txt_clean = cm["text"].strip()

    has_m = _has_media(m)
    media_info = ""
    if has_m:
        media_info = _inspect_message_media(m, caption=txt_clean) if inspect_media else _describe_non_text_message(m)

    if media_info and _strip_invisible(txt_clean):
        return f"{media_info}\nمتن/کپشن زیرش: «{txt_clean}»"
    if media_info:
        return media_info
    return txt_clean


def _schedule_roast_target(c, cid, mid, user, rep, text, is_edit=False, msg_obj=None):
    """پیام‌های هدف‌های قفل‌شده (یا وگا): پیام‌های در حال استریم تا ادیت نهایی صبر می‌کنن، پیام خالیِ بدون رسانه فوری فایر نمیشه، و عکس/گیف/استیکر با بینایی گتا بررسی میشن."""
    key = (str(cid), mid)
    raw_text = (text or "").strip()
    has_m = _has_media(msg_obj)
    is_locked = _is_roast_target(user, c, cid)
    is_empty_non_media = (not _strip_invisible(raw_text)) and (not has_m)
    is_ph = True if is_empty_non_media else (False if has_m else _is_placeholder_text(raw_text, is_locked_target=is_locked))

    print(
        f"[TG-TARGET] {'EDIT' if is_edit else 'MSG'} cid={cid} mid={mid} "
        f"user={G.uname(user)} has_media={has_m} ph={is_ph} len={len(raw_text)} txt={raw_text[:60]!r}",
        flush=True,
    )

    with _PENDING_LOCK:
        if key in _ROASTED_MIDS:
            return
        entry = _PENDING_ROASTS.get(key)
        if entry is None:
            entry = {
                "ver": 0, "c": c, "cid": cid, "mid": mid, "user": user,
                "rep": rep, "text": raw_text, "msg_obj": msg_obj or {}, "has_media": has_m,
                "created": time.time(),
            }
            _PENDING_ROASTS[key] = entry
        entry["ver"] += 1
        if _strip_invisible(raw_text) or not entry.get("text"):
            entry["text"] = raw_text
        entry["user"] = user
        if rep:
            entry["rep"] = rep
        if msg_obj:
            merged_obj = dict(entry.get("msg_obj") or {})
            merged_obj.update(msg_obj)
            entry["msg_obj"] = merged_obj
            entry["has_media"] = entry.get("has_media") or has_m
        ver = entry["ver"]

    if os.environ.get("VERCEL"):
        wait_sec = 0
    elif is_ph:
        wait_sec = _ROAST_PLACEHOLDER_WAIT
    elif entry.get("has_media"):
        wait_sec = _ROAST_MEDIA_DEBOUNCE_SEC
    else:
        wait_sec = _ROAST_DEBOUNCE_SEC

    def _worker():
        try:
            if wait_sec > 0:
                time.sleep(wait_sec)
            with _PENDING_LOCK:
                cur = _PENDING_ROASTS.get(key)
                if not cur or cur["ver"] != ver:
                    return  # ادیت جدیدتر اومده؛ ترد جدید مسئولشه
                _PENDING_ROASTS.pop(key, None)
                cur_text = (cur.get("text") or "").strip()
                cur_has_media = bool(cur.get("has_media"))
                is_locked_worker = _is_roast_target(cur["user"], cur["c"], cur["cid"])
                if not cur_has_media and (not _strip_invisible(cur_text) or _is_placeholder_text(cur_text, is_locked_target=is_locked_worker)):
                    print(f"[TG-TARGET] dropped unedited placeholder/empty mid={mid}", flush=True)
                    return
                if key in _ROASTED_MIDS:
                    return
                _ROASTED_MIDS.append(key)

            final_text = _build_full_content(cur["cid"], cur.get("msg_obj") or {}, raw_text=cur_text, inspect_media=True)
            if not _strip_invisible(final_text):
                print(f"[TG-TARGET] empty after inspect mid={mid}", flush=True)
                return
            print(f"[TG-TARGET] firing reply mid={mid} txt={final_text[:90]!r}", flush=True)
            _roast_target_reply(cur["c"], cur["cid"], cur["mid"], cur["user"], cur["rep"], final_text)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[TG-TARGET] worker error mid={mid}: {e}", flush=True)

    if os.environ.get("VERCEL"):
        _worker()
    else:
        threading.Thread(target=_worker, daemon=True).start()


def _roast_target_reply(c, cid, mid, user, rep, text, custom_instruction=None, is_roast=None):
    """اجرای دستور دائمی روی هدف قفل‌شده (یا وگا): چه فحش/وحشی باشه، چه هر دستور دیگه‌ای مثل تعریف، شوخی، تیکه و ..."""
    now = time.time()
    last_t = _ROAST_LAST.get(str(cid), 0.0)
    if now - last_t < ROAST_TARGET_COOLDOWN:
        time.sleep(max(0.0, ROAST_TARGET_COOLDOWN - (now - last_t)))
    _ROAST_LAST[str(cid)] = time.time()

    uid_str = str(user.get("id") or "")
    locked_info = (c.get("locked_targets") or {}).get(uid_str) or {}
    instr = custom_instruction if custom_instruction is not None else (locked_info.get("instruction") or "")
    if is_roast is None:
        roast_mode = bool(locked_info.get("roast", True))
    else:
        roast_mode = bool(is_roast)

    target_name = G.uname(user)
    if user.get("username"):
        target_label = target_name + " (@" + str(user.get("username")).lstrip("@") + ")"
    else:
        target_label = target_name

    boss_name = owner_call_name()
    fresh_rep = _get_fresh_reply(cid, rep) if rep else {}
    replied_me = bool(fresh_rep) and (fresh_rep.get("from") or {}).get("id") == BOT_ID
    context = _extract_raw_text(fresh_rep) if replied_me else None
    conv = CONV.setdefault(str(cid), deque(maxlen=12))

    typing(cid)
    if roast_mode:
        angle = random.choice(_ROAST_ANGLES)
        # دریافت پیام‌های اخیر هدف برای تحلیل بهتر شخصیتش
        target_history = list(ULOG.get((str(cid), uid_str), []))[-10:]
        history_str = "\n".join(f"- {target_name}: {m}" for m in target_history)
        
        extra_prompt = (
            f"مخاطب مستقیم تو فقط یک نفر است: {target_label}. (با «تو» مفرد خطابش کن).\n"
            + ("او الان مستقیم روی پیام خودت ریپلای زده و داره گنده‌گوزی می‌کنه.\n" if replied_me else "او الان این پیام رو توی گروه فرستاده.\n")
            + (f"دستور اختصاصی {boss_name} (سازنده‌ت) درباره‌ی این شخص: «{instr}»\n" if instr else "")
            + f"پیام و محتوای واقعیِ الانِ {target_label} که حتماً باید بخونی و مستقیم بر اساسش جواب بدی:\n«{text[:1000]}»\n"
            + (f"\nسابقه پیام‌های اخیرش برای اینکه بشناسیش:\n{history_str}\n" if target_history else "")
            + f"سبک این جواب: {angle}\n"
            + "قانون طلایی: دقیقاً به محتوای واقعی همین پیامِ الانش جواب بده! اگر عکس/گیف/استیکر/ویدیو فرستاده، دقیقاً به چیزی که داخلش دیده میشه، متنِ نوشته شده داخل گیف/عکس و کپشن زیرش اشاره کن و مسخره‌ش کن. "
            + "ممنوعیت قطعی: هرگز الکی نگو «پیام خالی فرستادی» یا «بدون متن اومدی» چون محتوای دقیق پیامش همین بالا بهت داده شده! "
            + "جملات کلیشه‌ای مثل «مغزت مثل ... سوخته»، «با خاک یکسان»، «دهن گشادت رو ببند»، «گمشو بابا» یا «سرور قراضه» نگو! "
            + "قانون کیفیت: فارسی کاملاً روان، بدون غلط املایی و بدون تکرار حرف‌های قبلی بنویس تا طرف نتونه مسخره‌ات کنه.\n"
            + "فقط جواب مستقیم به خودش رو بنویس (بدون مقدمه و بدون «تحلیل:»)."
        )
        ans = ask_ai(
            "evil",
            c["rules"],
            target_name,
            text,
            cid,
            bool(c.get("honor", True)),
            history=list(conv)[-8:],
            context=context,
            uid=user.get("id"),
            target=None,
            extra=extra_prompt,
            force_fight=True,
        )
    else:
        extra_prompt = (
            f"دستور دائمی {boss_name} (سازنده‌ت) درباره‌ی «{target_label}»: هر وقت این شخص پیامی داد، دقیقاً این کار رو درباره‌ش انجام بده: «{instr}».\n"
            f"مخاطب مستقیم جوابت فقط و فقط «{target_label}» است (با «تو» مفرد خطابش کن).\n"
            f"پیام و محتوای واقعیِ الانِ {target_label}:\n«{text[:1000]}»\n"
            "دقیقاً به همین پیام جدید (و اگر عکس/گیف/استیکر/کپشن داشت دقیقاً به محتوای همان) واکنش نشون بده و دستور رو کامل، طبیعی، خلاقانه و غیرتکراری روش پیاده کن "
            "(اگه دستور تعریف، محبت، شوخی، تیکه، ترجمه، زبان خاص یا هر سبک دیگه‌ایه، دقیقاً همون رو اجرا کن و بی‌دلیل فحش نده مگه اینکه توی دستور خواسته شده باشه).\n"
            "فقط جواب مستقیم به خودش رو بنویس، کوتاه و جذاب."
        )
        ans = ask_ai(
            "normal",
            c["rules"],
            target_name,
            text,
            cid,
            c["honor"],
            history=list(conv)[-8:],
            context=context,
            uid=user.get("id"),
            target=None,
            extra=extra_prompt,
            force_fight=False,
        )

    if ans:
        if "بدون متن" not in text:
            conv.append(("user", f"{target_name}: {text[:450]}"))
            conv.append(("assistant", ans[:600]))
        send_long(cid, ans, reply_to=mid)
    else:
        print(f"[TG-TARGET] empty ans from ask_ai for mid={mid}", flush=True)


def _defend_owner_reply(c, cid, mid, attacker, rep, text):
    """وقتی کسی روی پیام صاحب بات ریپلای می‌زنه و فحش/توهین میده، گتا خودکار با حالت وحشی (Savage street) می‌شورتش."""
    attacker_name = G.uname(attacker)
    boss_name = owner_call_name()
    owner_msg = (rep.get("text") or rep.get("caption") or "").strip()
    conv = CONV.setdefault(str(cid), deque(maxlen=12))
    angle = random.choice(_ROAST_ANGLES)
    extra = (
        f"این شخص ({attacker_name}) روی پیامِ {boss_name} (صاحب و سازنده‌ت) ریپلای زده و بهش فحش و توهین داده! "
        f"مخاطبت فقط خودِ {attacker_name} است (مفرد). بدون هیچ رحمی، با نهایت حالت وحشی (Savage street) و خلاقیت از {boss_name} دفاع کن و تیکه‌پاره‌ش کن. "
        f"سبک این جواب: {angle} "
        "جملات کلیشه‌ای تکراری (مثل «مغزت مثل ... سوخته» یا «با خاک یکسان») نگو."
    )
    typing(cid)
    target_obj = {"name": attacker_name, "text": text}
    ctx = f"پیام {boss_name} که این روش ریپلای زده بود: «{owner_msg[:300]}»" if owner_msg else None
    ans = ask_ai(
        "evil",
        c["rules"],
        boss_name,
        text,
        cid,
        True,
        history=list(conv)[-6:],
        context=ctx,
        uid=attacker.get("id"),
        target=target_obj,
        extra=extra,
    )
    if ans:
        conv.append(("user", f"{attacker_name} (توهین به صاحب گتا): {text[:400]}"))
        conv.append(("assistant", ans[:600]))
        send_long(cid, ans, reply_to=mid)


# ---------------------------- منوی اصلی (دکمه‌های ۴ مربعی بله) ----------------------------

BTN = {
    "🔎 کارآگاه گتا": "det", "🎩 منتالیست": "mr",
    "⚖️ دادگاه گتا": "ct", "🎬 سناریوساز": "sc",
    "🎲 جرعت حقیقت": "td", "🔥 چالش": "challenge",
    "🧠 کوییز": "quiz", "🤔 کدوم بهتره": "wyr",
    "🧩 معما": "riddle", "💘 درصد عشق": "ship",
    "🎯 علاقه‌مندی‌ها": "survey", "📖 راهنما": "help",
    "🏆 امتیازها": "top", "⚙️ تنظیمات": "settings",
    "🔐 تأیید حساب سایت": "webauth", "👤 مدیریت اکانت‌های سایت": "webacc",
}


BTN_ALIAS = {"🧠 ذهن‌خوانی": "mr"}  # دکمه‌ی قدیمی


def menu_markup():
    """منوی شیشه‌ای زیر پیام (توی گروه و پی‌وی هر دو کار می‌کنه)."""
    keys = list(BTN.items())
    return {"inline_keyboard": [[{"text": k, "callback_data": "m:" + v} for k, v in keys[i:i + 2]]
                                for i in range(0, len(keys), 2)]}


def greeting():
    h = tehran_now().hour
    if 5 <= h < 12:
        g = random.choice(["صبح بخیر ☀️", "صبحتون بخیر، قهوه خوردید؟ ☕", "سلام صبحگاهی 🌤"])
    elif 12 <= h < 17:
        g = random.choice(["ظهرتون بخیر 🌞", "سلام! وسط روزه، یه بازی می‌چسبه 😏", "عصر نشده حوصله‌تون سر رفته؟ 😎"])
    elif 17 <= h < 22:
        g = random.choice(["عصرتون بخیر 🌇", "شب شد، وقت پرونده‌های جنایی 🕵️", "سلام! امشب چه کنیم؟ 😈"])
    else:
        g = random.choice(["این وقت شب بیدارید؟ 🌙 بیاید یه داستان ترسناک بسازیم 👻", "شب بخیر جغدها 🦉", "نصفه‌شبه ها... ولی من بیدارم 😏"])
    return g


COMMANDS = [
    ("menu", "منوی اصلی"), ("detective", "کارآگاه گتا"), ("mind", "منتالیست (پاتریک جین)"),
    ("court", "دادگاه پرونده‌های واقعی"), ("story", "سناریوساز"), ("truth", "جرعت حقیقت"), ("challenge", "چالش گروهی"),
    ("quiz", "کوییز"), ("wyr", "کدوم بهتره"), ("riddle", "معما"), ("profile", "علاقه‌مندی‌ها"),
    ("top", "جدول امتیاز"), ("settings", "تنظیمات"), ("help", "راهنما"),
]
CMD_MAP = {"/menu": "menu", "/start": "menu", "/detective": "det", "/mind": "mr", "/court": "ct", "/story": "sc", "/truth": "td", "/challenge": "challenge", "/quiz": "quiz",
           "/wyr": "wyr", "/riddle": "riddle", "/profile": "survey", "/top": "top",
           "/settings": "settings", "/verify": "webauth", "/accounts": "webacc", "/help": "help"}

HELP = (
    "📖 راهنمای گتا\n\n"
    "💬 گپ: هر پیامی که با «گتا» شروع بشه رو جواب میدم. روی جواب‌هام ریپلای کنی، دیگه لازم نیست «گتا» بنویسی.\n"
    "😈 حالت‌ها: نورمال | مهربون | عصبانی (تیکه میندازه، فحش نمیده) | وحشی (فحش‌دار) | 🎩 پاتریک جین\n"
    "🤝 حتی توی حالت وحشی هم رفیقتم: خوب حرف بزنی یا خواهش کنی کارت رو انجام میدم (با فحش رفیقانه 😂)؛ دعوا کنی، می‌شورمت.\n"
    "🎯 «گتا به علی فحش بده» یا «گتا علی رو بشور»، یا روی پیام یکی ریپلای کن و بنویس «گتا بشورش» 😏\n"
    "🎩 «پاتریک ...» با پاتریک جین حرف بزن | «پاتریک منو بخون» تا از روی پیام‌هات بخونتت (روی پیام یکی ریپلای کنی، اونو می‌خونه)\n"
    "🔎 «گتا کارآگاه» پرونده‌ی جنایی تازه | 🎩 «گتا منتالیست» | ⚖️ «گتا دادگاه» پرونده‌ی واقعی | 🎬 «گتا سناریو»\n"
    "🔎 سوال: «گتا قیمت دلار چنده؟» با سرچ زنده‌ی اینترنت جواب میدم. «گتا سرچ ...» هم کار می‌کنه.\n"
    "🎯 «گتا علاقه‌مندی» پروفایل بازی (اول این رو بزنید!)\n"
    "🎲 «گتا جرعت حقیقت» | 🔥 «گتا چالش» | 🧠 «گتا کوییز»\n"
    "🤔 «گتا کدوم بهتره» | 🧩 «گتا معما» | 💘 «گتا درصد عشق» (روی پیام یکی ریپلای کن)\n"
    "🏆 «گتا امتیازها»\n"
    "📝 «گتا خلاصه» خلاصه‌ی چت اخیر\n"
    "🌐 «گتا ترجمه» (روی یه پیام ریپلای کن)\n"
    "⏰ «گتا یادم بنداز ۱۰ دقیقه دیگه ...»\n"
    "🎲 «گتا تاس» | 🪙 «گتا سکه» | 👆 «گتا انتخاب کن پیتزا یا برگر»\n\n"
    "👑 فقط ادمین (کسی که منو اد کرده):\n"
    "⚙️ «گتا تنظیمات» | «گتا یادت باشه ...» | «گتا قوانین» | «گتا فراموش کن»\n"
    "🖥 «گتا تمدید کردم» (بعد هر تمدید سرور بزن تا قبل خاموش شدن خبرت کنم) | «گتا وضعیت سرور»"
)

# ---------------------------- تنظیمات ----------------------------


def settings_markup(c):
    rows = []
    for key, label in MODES.items():
        mark = "✅ " if key == c["mode"] else ""
        rows.append([{"text": mark + label, "callback_data": "mode:" + key}])
    rows.append([{"text": "🔞 فحش ناموسی: همیشه روشن", "callback_data": "honor:noop"}])
    rows.append([{"text": "🔎 سرچ خودکار اینترنت: " + ("روشن" if c["search"] else "خاموش"), "callback_data": "srch:toggle"}])
    rows.append([{"text": "🌶 تندی بازی‌ها: " + G.SPICE[c["spice"]], "callback_data": "spice:cycle"}])
    rows.append(G.BACK)
    return {"inline_keyboard": rows}


def settings_text(c):
    return ("⚙️ تنظیمات گتا\nحالت فعلی: " + MODES[c["mode"]] +
            "\nفحش ناموسی (فقط حالت وحشی): " + ("روشن" if c["honor"] else "خاموش") +
            "\nسرچ اینترنت برای سوال‌ها: " + ("روشن" if c["search"] else "خاموش") +
            "\nتندی بازی‌ها: " + G.SPICE[c["spice"]] +
            ("\n🔒 حالت وحشی هنوز برای این چت فعال نشده (با زدنش مراحل فعال‌سازی شروع میشه)"
             if not c.get("wild_ok") else ""))


def can_control(c, chat, uid):
    if uid is not None and str(uid) == owner_id():
        return True   # سازنده‌ی بات همه‌جا کنترل داره
    if chat.get("type") == "private":
        c["owner"] = uid
        return True
    if c["owner"] is None:
        c["owner"] = uid
        save_db()
        return True
    return c["owner"] == uid


def show_settings(c, chat, uid, mid=None):
    if can_control(c, chat, uid):
        send(chat["id"], settings_text(c), markup=settings_markup(c))
    else:
        send(chat["id"], "فقط کسی که منو اد کرده می‌تونه تنظیمات رو ببینه ❌", reply_to=mid)


# ---------------------------- اجرای اکشن‌های منو ----------------------------


def run_action(act, c, m, user):
    chat = m["chat"]
    cid = chat["id"]
    mid = m.get("message_id")
    if act == "webauth":
        return start_web_auth_pv(chat, user, cid)
    if act == "webacc":
        return show_web_accounts_pv(chat, user, cid)
    if act == "menu":
        return send(cid, greeting() + "\nمن گتام 😎\n\n"
                         "🔎 کارآگاه | 🎩 منتالیست | ⚖️ دادگاه واقعی | 🎬 سناریوساز\n"
                         "همه‌چیز همون لحظه ساخته میشه؛ هیچ دو بازی‌ای مثل هم نیست 👇", markup=menu_markup())
    if act == "help":
        return send(cid, HELP, markup={"inline_keyboard": [G.BACK]})
    if act == "settings":
        return show_settings(c, chat, user.get("id"), mid)
    if act == "survey":
        return G.start_survey(c, cid)
    if act == "td":
        G.ensure_player(c, user)
        save_db()
        return G.td_new_turn(c, cid)
    if act == "challenge":
        return G.challenge(c, cid)
    if act == "quiz":
        return G.quiz_menu(c, cid)
    if act == "wyr":
        return G.wyr(c, cid)
    if act == "riddle":
        return G.riddle(c, cid)
    if act == "ship":
        return G.ship(c, cid, m, user)
    if act == "det":
        return DT.start(c, cid, user, (m or {}).get("text") or "")
    if act == "mr":
        return MR.diff_menu(cid)
    if act == "ct":
        return CT.start(c, cid, user)
    if act == "sc":
        return SC.genre_menu(cid)
    if act == "top":
        return G.leaderboard(c, cid)


WORD_ACTIONS = [
    (("کارآگاه", "کاراگاه", "پرونده جدید", "پرونده‌ی جدید", "پرونده جنایی"), "det"),
    (("منتالیست", "ذهن‌خوانی", "ذهن خوانی", "ذهنمو بخون", "ذهنم رو بخون", "فکرمو بخون", "فکرم رو بخون"), "mr"),
    (("دادگاه",), "ct"), (("سناریو", "داستان بساز", "قصه بساز"), "sc"),
    (("جرعت حقیقت", "جرئت حقیقت", "جرات حقیقت", "حقیقت جرعت"), "td"),
    (("چالش",), "challenge"), (("کوییز", "کوئیز", "مسابقه"), "quiz"),
    (("کدوم بهتره", "ترجیح میدی"), "wyr"), (("معما",), "riddle"),
    (("درصد عشق", "شیپ", "درصد رفاقت"), "ship"),
    (("علاقه‌مندی", "علاقه مندی", "پروفایل"), "survey"),
    (("امتیازها", "امتیاز", "رتبه"), "top"),
]
EXACT_ACTIONS = {"منو": "menu", "راهنما": "help", "کمک": "help", "دستورات": "help"}

# ---------------------------- سازنده + قفل حالت وحشی ----------------------------

def _build_owner_extra():
    cn = owner_call_name()
    return (
        f"این کاربر صاحب و سازنده‌ی اصلی توئه و اسمی که باید صداش کنی «{cn}» است. "
        f"بیشتر مواقع فقط همون «{cn}» صداش کن. هرگز «رئیس» صداش نکن و بین «پاتریک جین»، «فاکسی»، «رئیس» و «صدرا» سوییچ نکن "
        f"(فقط وقتی خودش صریحاً دستور داد چیز دیگه‌ای صداش کنی عوضش کن). "
        "همیشه طرفداریش رو بکن و پشتش باش؛ مثل یه رفیق دست‌راست، خفن و باحال جوابش رو بده. "
        "تحت هیچ شرایطی به سازنده‌ت فحش ناموسی نده و بی‌احترامی جدی نکن (فقط گاهی خیلی کم در حد شوخیِ رفیقانه می‌تونی یه تیکه مثل «کصکش» بگی، ولی زیاده‌روی نکن و هیچ‌وقت ناموسی نگو)."
    )


def owner_extra(user, extra=None):
    """برای سازنده یه یادآوری به پرامپت اضافه می‌کنه (بقیه‌ی extra ها دست‌نخورده می‌مونن)."""
    if not is_owner(user):
        return extra
    oe = _build_owner_extra()
    return (extra + "\n\n" + oe) if extra else oe


def eff_mode(c):
    """حالت واقعی چت: اگه وحشی انتخاب شده ولی قفلش باز نشده، عصبانی (بدون فحش) اجرا میشه."""
    m = c["mode"] if c["mode"] in MODES else "normal"
    if m == "evil" and not c.get("wild_ok"):
        return "angry"
    return m


def _wild():
    s = sys_data()
    w = s.setdefault("wild", {})
    w.setdefault("pending", {})
    w.setdefault("locked", {})
    return w


def is_group_admin(cid, uid):
    r = call("getChatMember", chat_id=cid, user_id=uid)
    st = ((r or {}).get("result") or {}).get("status")
    return st in ("creator", "owner", "administrator", "admin")


def _pending(uid):
    """درخواست فعال‌سازی نیمه‌کاره‌ی این نفر (اگه منقضی شده باشه پاکش می‌کنه)."""
    w = _wild()
    p = w["pending"].get(str(uid))
    if p and time.time() - p.get("t", 0) > WILD_PENDING_MINUTES * 60:
        w["pending"].pop(str(uid), None)
        save_db()
        return None
    return p


def wild_age_markup():
    return {"inline_keyboard": [[{"text": "✅ آره، " + E.fa(WILD_MIN_AGE) + " سالمه یا بیشتر", "callback_data": "wl:y"},
                                 {"text": "❌ نه", "callback_data": "wl:n"}]]}


def wild_age_text():
    return ("🔒 فعال‌سازی حالت وحشی\n\nاین حالت فحش و حرف رکیک داره.\n"
            "سنت " + E.fa(WILD_MIN_AGE) + " سال یا بیشتره؟")


def wild_request(c, chat, user, cb_id):
    """یه ادمینِ غیرسازنده حالت وحشی رو زده و هنوز قفلش باز نشده: بردنش به پیوی ربات."""
    uid = user["id"]
    w = _wild()
    if w["locked"].get(str(uid), 0) > time.time():
        return answer_cb(cb_id, "چند بار کد غلط زدی؛ یه مدت بعد دوباره امتحان کن ⏳", True)
    w["pending"][str(uid)] = {"cid": chat["id"], "step": "age", "t": time.time(), "tries": 0}
    save_db()
    answer_cb(cb_id, "🔒 حالت وحشی قفله؛ برای فعال‌سازی بیا پیوی من")
    res = send(uid, wild_age_text(), markup=wild_age_markup())
    if chat.get("type") == "private":
        return
    if res.get("ok"):
        send(chat["id"], "🔒 حالت وحشی قفله. فعال‌سازیش یه مرحله تو پیوی من داره؛ همین الان بهت پیام دادم 📩")
    else:
        send(chat["id"], "🔒 حالت وحشی قفله. بیا پیوی من، یه بار /start بزن تا فعال‌سازی ادامه پیدا کنه 👈")


def on_wild_age(chat, user, data, mid, cb_id):
    uid = user["id"]
    p = _pending(uid)
    if chat.get("type") != "private" or not p or p.get("step") != "age":
        return answer_cb(cb_id, "این درخواست منقضی شده؛ از تنظیمات دوباره شروع کن", True)
    answer_cb(cb_id)
    if data == "wl:n":
        _wild()["pending"].pop(str(uid), None)
        save_db()
        return edit(chat["id"], mid, "❌ فعال‌سازی کنسل شد.\nاگه خواستی، از اول از تنظیمات گروه حالت وحشی رو بزن.")
    p["step"] = "code"
    p["t"] = time.time()
    save_db()
    edit(chat["id"], mid, "🔑 کد فعال‌سازی رو همینجا بفرست.\n(برای کنسل: لغو)")


def wild_pv(m, user, text):
    """پیام‌های پیوی که مربوط به فرایند فعال‌سازیه. True یعنی همین‌جا جواب داده شد."""
    uid = user.get("id")
    cid = m["chat"]["id"]
    p = _pending(uid)
    if not p:
        return False
    if p.get("step") == "age":
        if text.split()[0].split("@")[0] == "/start":
            send(cid, wild_age_text(), markup=wild_age_markup())
            return True
        return False
    # مرحله‌ی کد
    if text.strip() in ("لغو", "کنسل", "/cancel"):
        _wild()["pending"].pop(str(uid), None)
        save_db()
        send(cid, "کنسل شد ✅")
        return True
    if text.startswith("/"):
        return False
    code = text.strip().replace(" ", "").upper()
    ok = hmac.compare_digest(hashlib.sha256(code.encode("utf-8")).hexdigest(), WILD_CODE_HASH.lower())
    w = _wild()
    if ok:
        w["pending"].pop(str(uid), None)
        tc = chat_data(p["cid"])
        tc["wild_ok"] = True
        tc["mode"] = "evil"
        save_db()
        send(cid, "✅ کد درست بود؛ حالت وحشی فعال شد 😈")
        if str(p["cid"]) != str(cid):
            send(p["cid"], "😈 حالت وحشی برای این گروه فعال شد؛ همه می‌تونن ازش استفاده کنن.")
        return True
    p["tries"] = p.get("tries", 0) + 1
    if p["tries"] >= WILD_MAX_TRIES:
        w["pending"].pop(str(uid), None)
        w["locked"][str(uid)] = time.time() + WILD_LOCK_MINUTES * 60
        save_db()
        send(cid, "❌ کد چند بار غلط بود؛ فعال‌سازی کنسل شد. بعد از " + E.fa(WILD_LOCK_MINUTES) +
             " دقیقه می‌تونی از اول شروع کنی.")
        return True
    save_db()
    send(cid, "❌ کد اشتباهه. " + E.fa(WILD_MAX_TRIES - p["tries"]) + " فرصت مونده. (برای کنسل: لغو)")
    return True


# ---------------------------- ابزارهای کوچیک ----------------------------


def parse_reminder(text):
    t = text.translate(FA_DIGITS)
    t = re.sub(r"(?:یه|یک)\s*ربع", "15 دقیقه", t)
    t = re.sub(r"نیم\s*ساعت", "30 دقیقه", t)
    t = re.sub(r"(?:یه|یک)\s*(ساعت|روز|دقیقه)", r"1 \1", t)
    m = re.search(r"(\d+)\s*(ثانیه|دقیقه|ساعت|روز)", t)
    if not m:
        return None, None
    mult = {"ثانیه": 1, "دقیقه": 60, "ساعت": 3600, "روز": 86400}[m.group(2)]
    secs = int(m.group(1)) * mult
    what = (t[:m.start()] + t[m.end():]).replace("یادم بنداز", "")
    what = re.sub(r"^\s*(دیگه|بعد)\s*", "", what.strip()).strip(" ،:")
    what = re.sub(r"^(دیگه|بعد)\s+", "", what)
    return secs, what or "یه کاری داشتی 😅"


FACT_MARKERS = ["کیه", "کی بود", "کی هست", "چیه", "چی بود", "کجاست", "کجا هست", "چنده", "چند شد", "چقدر", "چند ", "چه سالی",
                "چه زمانی", "کی ساخته", "یعنی چی", "معنی", "پایتخت", "جمعیت", "قیمت", "نرخ", "نتیجه", "فرق", "تفاوت", "تاریخ",
                "کدوم کشور", "کدوم تیم", "بهترین", "جدیدترین", "آخرین", "مشخصات", "زندگینامه", "سازنده", "مخترع", "ساعت چند",
                "چه روزی", "چندمه", "تعطیل", "برنده", "قهرمان", "رکورد", "اکران", "منتشر", "آیا"]
CHAT_ONLY = ["چطوری", "خوبی", "چه خبر", "کجایی", "چیکار میکنی", "چیکار می‌کنی", "چته", "کی هستی", "اسمت چیه", "دوستم داری",
             "منو دوست داری", "عاشقمی", "حالت چطوره", "بیکاری", "خوابی", "بیداری"]


def needs_search(t):
    """این پیام واقعا سرچ اینترنتی لازم داره؟ (سوال واقعی/لحظه‌ای؛ نه گپ، نه دعوا، نه سوال درباره‌ی خود گتا)"""
    tn = t.replace("\u200c", "")
    if len(tn) < 6 or has_swear(t):
        return False
    if any(s.replace("\u200c", "") in tn for s in CHAT_ONLY) and not time_sensitive(t):
        return False
    if re.search(r"(?:^|\s)(تو|خودت|بهت|ازت|تورو|نظرت|من|منو|خودم)(?:\s|$|؟|\?)", tn) and not time_sensitive(t):
        return False  # درباره‌ی خود گتا یا خود طرفه؛ گپه
    q = "؟" in t or "?" in t or any(tn.startswith(x.replace("\u200c", "")) for x in QUESTION_STARTS)
    fact = any(m.replace("\u200c", "") in tn for m in FACT_MARKERS)
    if time_sensitive(t) and (q or fact):
        return True
    return fact and (q or len(tn) > 12)


def is_question(t):  # سازگاری با کد قدیمی
    return needs_search(t)


WAITS = ["⏳ وایسا ببینم...", "🤔 هوم...", "✍️ دارم تایپ می‌کنم...", "👀 گرفتم چی گفتی...", "😏 صبر کن...",
         "🧠 دارم فکر می‌کنم...", "⌛ یه لحظه...", "🫠 اوکی اوکی..."]


def log_msg(cid, user, text, to_log=True):
    if to_log:
        LOG.setdefault(str(cid), deque(maxlen=200)).append(G.uname(user) + ": " + text[:300])
    if user.get("id"):
        ULOG.setdefault((str(cid), str(user["id"])), deque(maxlen=40)).append(text[:300])


READ_ME = ("منو بخون", "من رو بخون", "منو تحلیل کن", "تحلیلم کن", "بخونم", "منو آنالیز کن", "درباره من بگو", "درباره‌ی من بگو",
           "منو چطور میبینی", "منو چطوری میبینی", "منو چطوری می‌بینی", "شخصیتمو بگو", "شخصیت منو بگو", "از من چی میدونی",
           "از من چی می‌دونی", "اینو بخون", "اینو تحلیل کن", "بخونش", "تحلیلش کن", "اینو آنالیز کن")
JANE_GAME = ("", "بازی", "بیا بازی", "بازی کنیم", "منتالیست", "ذهنمو بخون", "ذهنم رو بخون", "فکرمو بخون", "حدس بزن")


def jane_mark(cid, res):
    mid = msg_id(res or {})
    if mid:
        s = JANE_MIDS.setdefault(str(cid), deque(maxlen=60))
        s.append(mid)


def jane_extra(cid, user):
    """شواهد رفتاری واقعی برای پاتریک جین (تا برداشت‌هاش مستند و تیز باشه)."""
    msgs = list(ULOG.get((str(cid), str(user.get("id"))), []))[-15:]
    return ("شواهدی که از رفتار همین آدم توی چت داری (برای برداشت‌های تیزبینانه‌ت ازشون استفاده کن، ولی لیستشون نکن): " +
            text_signals(msgs) + "\nچند پیام اخیرش: " + (" | ".join(m[:120] for m in msgs[-8:]) or "-"))


def do_read(c, cid, mid, user, rep):
    """پاتریک جین یه نفر رو از روی پیام‌هاش می‌خونه."""
    who = user
    rep_from = (rep or {}).get("from") or {}
    if rep_from.get("id") and rep_from.get("id") != BOT_ID:
        who = rep_from
    msgs = list(ULOG.get((str(cid), str(who.get("id"))), []))
    if rep and rep.get("text") and who is rep_from:
        msgs.append(rep["text"])
    if len(msgs) < 3:
        extra = "پیام‌های کمی ازش دیدی؛ از همین چندتا و ساعت و نحوه‌ی صدا زدنت استفاده کن و با کلدریدینگ ماهرانه جبران کن."
    else:
        extra = ""
    p = c.get("players", {}).get(str(who.get("id"))) or {}
    if p:
        extra += " پروفایل بازیش: " + G.player_profile(p)
    typing(cid)
    wait_id = msg_id(send(cid, "🎩 بذار یه نگاه بهت بندازم... 🫖", reply_to=mid))
    out = jane_read(G.uname(who), msgs, extra) or "🎩 امروز چاییم سرد بود و تمرکز ندارم... یه بار دیگه بگو 😏"
    res = edit_or_send(cid, wait_id, "🎩 " + out, reply_to=mid)
    jane_mark(cid, res if (res or {}).get("result") else {"result": {"message_id": wait_id}})
    return res


# ---------------------------- هندل پیام‌ها ----------------------------



# ---------------------------- احراز هویت و مدیریت اکانت‌های سایت گتا ----------------------------
WEB_AUTH_WAIT = {}  # uid -> expiry_ts


def _web_acc_markup(uid):
    accs = WA.get_accounts_for_bale(uid)
    rows = []
    for idx, a in enumerate(accs):
        rows.append([{"text": f"🗑 حذف اکانت {a['username']}", "callback_data": f"wa:del:{idx}"}])
    rows.append([{"text": "🔐 تأیید اکانت جدید", "callback_data": "m:webauth"}])
    return {"inline_keyboard": rows}


def _web_acc_text(uid):
    accs = WA.get_accounts_for_bale(uid)
    if not accs:
        return (
            f"👤 مدیریت اکانت‌های سایت گتا (0 / {WA.MAX_ACCOUNTS_PER_BALE})\n\n"
            "هنوز هیچ اکانت سایتی به این اکانت بله وصل نشده.\n"
            "برای ساخت اکانت، توی سایت گتا درخواست کد بده و بعد روی «🔐 تأیید اکانت جدید» بزن."
        )
    lines = [f"👤 اکانت‌های متصل به بله تو ({len(accs)} / {WA.MAX_ACCOUNTS_PER_BALE}):\n"]
    for i, a in enumerate(accs, 1):
        lines.append(f"{i}. یوزرنیم: {a['username']}  |  اسم: {a['name']}  |  پلن: {a['plan']}")
    lines.append("\nبرای حذف هر اکانت روی دکمه‌ی حذفش بزن 👇")
    return "\n".join(lines)


def start_web_auth_pv(chat, user, cid):
    if chat.get("type") != "private":
        return send(cid, "🔐 برای تأیید حساب سایت گتا، توی پی‌وی (چت خصوصی) به من پیام بده تا کدت امن بمونه.")
    uid = user.get("id")
    if WA.count_accounts_for_bale(uid) >= WA.MAX_ACCOUNTS_PER_BALE:
        return send(
            cid,
            f"⚠️ با هر اکانت بله حداکثر {WA.MAX_ACCOUNTS_PER_BALE} تا اکانت سایت گتا میشه فعال کرد!\n"
            "اول یکی از اکانت‌های قبلیت رو حذف کن:",
            markup=_web_acc_markup(uid),
        )
    WEB_AUTH_WAIT[str(uid)] = time.time() + 300
    return send(
        cid,
        "🔐 تأیید حساب کاربری سایت گتا\n\n"
        "کد ۶ رقمی که سایت گتا الان بهت نشون داده رو همینجا بفرست:\n"
        "(برای لغو بنویس «لغو»)",
    )


def show_web_accounts_pv(chat, user, cid):
    if chat.get("type") != "private":
        return send(cid, "👤 برای مدیریت و حذف اکانت‌های سایت گتا، توی پی‌وی (چت خصوصی) به من پیام بده.")
    uid = user.get("id")
    return send(cid, _web_acc_text(uid), markup=_web_acc_markup(uid))


def handle_web_auth_pv_text(m, user, text):
    uid = str(user.get("id") or "")
    exp = WEB_AUTH_WAIT.get(uid)
    if not exp:
        return False
    if time.time() > exp:
        WEB_AUTH_WAIT.pop(uid, None)
        return False
    cid = m["chat"]["id"]
    if text in ("لغو", "کنسل", "cancel", "/cancel"):
        WEB_AUTH_WAIT.pop(uid, None)
        send(cid, "تأیید حساب لغو شد.", markup=menu_markup())
        return True
    if text.startswith("/") or text in BTN:
        WEB_AUTH_WAIT.pop(uid, None)
        return False
    ok, msg = WA.verify_site_code(text, user)
    if ok:
        WEB_AUTH_WAIT.pop(uid, None)
        send(cid, msg, markup={"inline_keyboard": [[{"text": "👤 مدیریت اکانت‌های سایت", "callback_data": "m:webacc"}]]})
    else:
        send(cid, msg, markup=_web_acc_markup(user.get("id")) if "حداکثر" in msg else None)
    return True


def on_web_auth_callback(cb, chat, cid, mid, user, data):
    uid = user.get("id")
    if chat.get("type") != "private":
        return answer_cb(cb["id"], "فقط توی پی‌وی کار می‌کنه", True)
    if data.startswith("wa:del:"):
        try:
            idx = int(data.split(":")[2])
            accs = WA.get_accounts_for_bale(uid)
            acc = accs[idx]
        except Exception:
            return answer_cb(cb["id"], "اکانت پیدا نشد", True)
        answer_cb(cb["id"])
        return edit(
            cid, mid,
            f"⚠️ مطمئنی می‌خوای اکانت «{acc['username']}» ({acc['name']}) رو برای همیشه حذف کنی؟\n"
            "کل چت‌های این اکانت توی سایت هم پاک میشه.",
            markup={"inline_keyboard": [[
                {"text": "✅ بله، حذف بشه", "callback_data": f"wa:confirm:{acc['key']}"},
                {"text": "❌ انصراف", "callback_data": "wa:list"},
            ]]},
        )
    if data.startswith("wa:confirm:"):
        acc_key = data[len("wa:confirm:"):]
        ok, msg = WA.delete_web_account(uid, acc_key)
        answer_cb(cb["id"], msg[:180], not ok)
        return edit(cid, mid, msg + "\n\n" + _web_acc_text(uid), markup=_web_acc_markup(uid))
    if data == "wa:list":
        answer_cb(cb["id"])
        return edit(cid, mid, _web_acc_text(uid), markup=_web_acc_markup(uid))

_OWNER_QUESTION_ABOUT_REPLY = (
    "این چی میگه", "این چیه", "این عکس چیه", "این گیف چیه", "این استیکر چیه", "این ویدیو چیه",
    "توضیح بده", "توضیحش بده", "معنیش چیه", "منظورش چیه", "راست میگه", "درست میگه",
    "نظرت چیه", "نظرت دربارش", "نظرت درباره", "خلاصش کن", "خلاصه کن", "چی نوشته", "توش چی",
)

_CALL_NAME_BAD_WORDS = ("چی", "چیه", "چنده", "چطور", "چجور", "چرا", "کی", "کجا", "چیکار", "چکار", "کدوم", "آیا", "؟", "?")


def _parse_call_name_cmd(rest):
    """تشخیص دستور تغییر اسم صدا زدنِ سازنده (مثلاً «منو پاتریک صدا کن» یا «از این به بعد بهم بگو فاکسی» یا «همون صدرا صدام کن»)."""
    t = _norm_simple(rest)
    if not t:
        return None
    if any(k in t for k in ("اسمم رو برگردون", "اسممو برگردون", "همون صدرا صدا", "دوباره صدرا صدا", "بازم صدرا صدا")):
        return "صدرا"
    pats = [
        r"(?:از\s+این\s+به\s+بعد\s+)?(?:منو|من\s+رو|بهم)\s+(.{1,32}?)\s+(?:صدا\s*کن|صدا\s*بزن|صدام\s*کن|صدام\s*بزن)",
        r"(?:از\s+این\s+به\s+بعد\s+)?(.{1,28}?)\s+صدام\s*(?:کن|بزن)",
        r"از\s+این\s+به\s+بعد\s+بهم\s+بگو\s+(.{1,32})",
        r"دیگه\s+(?:بهم\s+نگو|نگو)\s+[^،,.]+?(?:،|,|\s)+(?:بهم\s+)?بگو\s+(.{1,32})",
        r"اسمم\s*(?:رو|و)?\s*(?:بذار|بزار|کن)\s+(.{1,32})",
    ]
    for pat in pats:
        m_ = re.search(pat, rest.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").strip())
        if not m_:
            continue
        cand = re.sub(r"\s+", " ", m_.group(1)).strip(" ،,:!؟?.«»\"'\n\t")
        # حذف قیدهای اضافه‌ی اول/آخر
        cand = re.sub(r"^(?:فقط|همون|دیگه|به\s+جاش)\s+", "", cand).strip()
        cand = re.sub(r"\s+(?:صدا\s*کن|صدا\s*بزن|بگو)$", "", cand).strip()
        if not cand or len(cand) > 30 or len(cand.split()) > 3:
            continue
        if any(bw in cand for bw in _CALL_NAME_BAD_WORDS):
            continue
        return cand
    return None


def _is_owner_question_about_reply(rest):
    t = _norm_simple(rest)
    if not t:
        return False
    return any(_norm_simple(k) in t for k in _OWNER_QUESTION_ABOUT_REPLY)


def _find_mentioned_target_user(cid, m, rest):
    """پیدا کردن کاربرِ هدف از روی @یوزرنیم یا text_mention یا اسم «وگا» بدون نیاز به ریپلای."""
    ents = (m.get("entities") or []) + (m.get("caption_entities") or [])
    u_map = SEEN_USERS.get(str(cid)) or {}
    for ent in ents:
        if ent.get("type") == "text_mention" and isinstance(ent.get("user"), dict):
            u = ent["user"]
            if u.get("id") and u.get("id") != BOT_ID:
                return u
    for un_m in re.findall(r"@([A-Za-z0-9_]{3,})", rest or ""):
        u = u_map.get("@" + un_m.lower()) or u_map.get(un_m.lower())
        if u and u.get("id") and u.get("id") != BOT_ID:
            return u
    rn = _norm_simple(rest)
    if "وگا" in rn or "vega" in rn:
        for u in u_map.values():
            if isinstance(u, dict) and _is_vega_user(u):
                return u
        c = chat_data(cid)
        kv = c.get("known_vega_user")
        if isinstance(kv, dict) and kv.get("id"):
            return kv
    return None


def on_message(m):
    chat = m["chat"]
    cid = chat["id"]
    user = m.get("from", {})
    uid = user.get("id")
    c = chat_data(cid)
    owner = is_owner(user)   # سازنده با آیدی بله شناخته میشه و آیدی عددیش قفل میشه

    for mem in m.get("new_chat_members", []):
        if mem.get("id") == BOT_ID:
            c["owner"] = uid
            save_db()
            send(cid, "سلام، من گتا هستم 😎\nهر وقت منو خواستید بنویسید «گتا منو» 👇\n"
                      "برای شروع بازی‌ها اول «🎯 علاقه‌مندی‌ها» رو بزنید.", markup=menu_markup())

    _cache_msg(cid, m)
    text = _extract_raw_text(m)
    mid = m.get("message_id")
    rep = _get_fresh_reply(cid, m.get("reply_to_message") or {})

    # هر پیام یا ریپلای از هدف‌های قفل‌شده (یا @VegaAI_app اگه میوت نشده باشه) -> بررسی عکس/گیف/کپشن/متن + صبر تا ادیت نهایی استریم
    if not owner and uid != BOT_ID:
        if _is_vega_user(user) and user.get("id"):
            if c.get("known_vega_user", {}).get("id") != user.get("id"):
                c["known_vega_user"] = user
            if c.get("roast_vega_instruction") and str(uid) not in c.get("locked_targets", {}):
                c.setdefault("locked_targets", {})[str(uid)] = {
                    "name": G.uname(user),
                    "username": str(user.get("username") or "").strip().lstrip("@").lower(),
                    "instruction": c["roast_vega_instruction"],
                    "roast": True,
                    "at": time.time(),
                }
                save_db()
        if _is_roast_target(user, c, cid):
            if not any(k in m for k in _SERVICE_KEYS):
                return _schedule_roast_target(c, cid, mid, user, rep, text, is_edit=False, msg_obj=m)
        elif _is_vega_user(user) and str(cid) in _VEGA_MUTED_CIDS:
            print(f"[TG-TARGET] Vega muted in RAM for cid={cid} (say 'گتا برین ب این' to re-enable)", flush=True)

    if not _strip_invisible(text):
        return

    # اگه سازنده گفت «بسه» / «ولش کن» (حتی بدون نوشتن «گتا») و هدفی قفل بود یا روی پیام بات/وگا ریپلای زد -> قفل رو باز کن
    rep_from_bare = rep.get("from") or {}
    if owner and _is_stop_cmd(text) and (c.get("locked_targets") or rep_from_bare.get("id") == BOT_ID or _is_vega_user(rep_from_bare)):
        rep_from_stop = rep.get("from") or {}
        rep_stop_id = str(rep_from_stop.get("id") or "")
        locked = c.setdefault("locked_targets", {})
        cn = owner_call_name()
        if rep_stop_id and rep_stop_id in locked:
            removed = locked.pop(rep_stop_id, None)
            if str(rep_from_stop.get("username") or "").strip().lstrip("@").lower() == ROAST_TARGET_BOT:
                _VEGA_MUTED_CIDS.add(str(cid))
            save_db()
            return send(cid, f"حله {cn}، {removed.get('name', 'یارو')} رو ولش کردم 😏", reply_to=mid)
        locked.clear()
        c.pop("roast_vega_instruction", None)
        _VEGA_MUTED_CIDS.add(str(cid))
        save_db()
        return send(cid, f"حله {cn}، کل‌کل رو بستم و ولش کردم 😏 هر وقت دوباره خواستی فقط روش ریپلای کن بگو «گتا دهنشو سرویس کن».", reply_to=mid)

    # دفاع خودکار از صاحب بات: اگه کسی روی پیام صاحب بات ریپلای زد و فحش/توهین داد (یا اسمش رو برد و فحش داد) -> با حالت وحشی بشورش
    rep_uid = str((rep.get("from") or {}).get("id") or "")
    if not owner and uid != BOT_ID and is_insult_or_swear(text):
        if (rep_uid and rep_uid in owner_ids()) or re.search(r"(صدرا|فاکسی|صاحب\s*گتا|سازنده\s*گتا|heisenberg)", text, re.I):
            return _defend_owner_reply(c, cid, mid, user, rep, text)

    # فرایند تأیید کد حساب سایت گتا (توی پیوی)
    if chat.get("type") == "private" and handle_web_auth_pv_text(m, user, text):
        return

    # فرایند فعال‌سازی حالت وحشی (توی پیوی)
    if chat.get("type") == "private" and wild_pv(m, user, text):
        return

    # دکمه‌های منو
    if text in BTN or text in BTN_ALIAS:
        return run_action(BTN.get(text) or BTN_ALIAS[text], c, m, user)

    # دستورهای اسلشی
    first = text.split()[0].split("@")[0]
    if first in CMD_MAP:
        return run_action(CMD_MAP[first], c, m, user)

    # ریپلای روی پیام‌های یکی از بازی‌ها = حرکت توی همون بازی
    if rep.get("message_id"):
        g = E.game_of_reply(c, rep["message_id"])
        if g == DT.GAME:
            return DT.on_reply(c, m, user)
        if g == CT.GAME:
            return CT.on_reply(c, m, user)
        if g == SC.GAME:
            return SC.on_reply(c, m, user)
        if g == MR.GAME and MR.on_reply(c, m, user):
            return

    # ریپلای روی پیام پروفایل = توضیح درباره خود
    if c.get("survey_mid") and rep.get("message_id") == c["survey_mid"]:
        return G.on_about_reply(c, m, user)
    # ریپلای روی معما = حدس جواب
    if rep and G.check_riddle(c, m, user):
        return

    replied_me = bool(rep) and (rep.get("from") or {}).get("id") == BOT_ID
    context = _extract_raw_text(rep) if replied_me else None
    norm_text = _INVISIBLE_RE.sub("", text).replace("ي", "ی").replace("ك", "ک")
    clean_start = norm_text.lstrip(" \t\n\u200c،,:!؟?.…؛-_*~»«\"'")
    bot_un_pat = ("@" + re.escape(BOT_USERNAME)) if BOT_USERNAME else ""
    mention_called = bool(bot_un_pat and re.search(bot_un_pat, text, re.I))
    start_fa_m = re.match(r"^گتا+(?=$|[\s\u200c،,:!؟?.…؛\-_])", clean_start)
    start_en_m = re.match(r"^geta(?=$|[\s\u200c،,:!؟?.…؛\-_])", clean_start, re.I)
    start_called = bool(start_fa_m or start_en_m or clean_start.startswith(NAME))
    # همچنین اگه گفت «سلام گتا» یا «هی گتا» یا «hey geta» (اول، وسط یا آخر پیام)
    inline_m = re.search(r"(?:^|[\s\u200c،,:!؟?.…])(?:گتا+|geta)(?:$|[\s\u200c،,:!؟?.…])", clean_start, re.I)
    is_pv = chat.get("type") == "private"
    called = start_called or mention_called or bool(inline_m) or is_pv
    # «پاتریک ...» بدون «گتا» هم کار می‌کنه
    jane_called = clean_start.startswith("پاتریک") and (len(clean_start) == 6 or clean_start[6] in " \n،,:!؟?.")
    log_msg(cid, user, text, to_log=not (called or replied_me or jane_called))
    if not called and not replied_me and not jane_called:
        return
    if jane_called and not (start_called or mention_called or bool(inline_m)):
        rest = clean_start
    elif start_called:
        if start_fa_m:
            rest = clean_start[start_fa_m.end():]
        elif clean_start.startswith(NAME):
            rest = re.sub(r"^ا+", "", clean_start[len(NAME):])
        else:
            rest = clean_start[start_en_m.end():] if start_en_m else re.sub(r"^geta\b", "", clean_start, count=1, flags=re.I)
    elif mention_called:
        rest = re.sub(bot_un_pat, "", norm_text, flags=re.I)
    elif inline_m:
        rest = (clean_start[:inline_m.start()] + " " + clean_start[inline_m.end():]).strip()
    else:
        rest = clean_start
    rest = rest.lstrip(" \t\n\u200c،,:!.؛-")
    if not rest:
        rest = "[فقط اسمتو صدا زد و هیچ حرفی نزد]"
    rep_from = rep.get("from") or {}
    jane_reply = replied_me and rep.get("message_id") in JANE_MIDS.get(str(cid), ())

    if rest.startswith("تنظیمات"):
        return show_settings(c, chat, uid, mid)

    if rest.strip(" ؟?!") in EXACT_ACTIONS:
        return run_action(EXACT_ACTIONS[rest.strip(" ؟?!")], c, m, user)
    for words, act in WORD_ACTIONS:
        if any(rest.startswith(w) for w in words):
            return run_action(act, c, m, user)

    # ---- 🎩 پاتریک جین ----
    if any(rest.startswith(w) for w in READ_ME):
        return do_read(c, cid, mid, user, rep)
    jane_text = None
    for w in ("پاتریک جین", "پاتریک"):
        if rest.startswith(w) and (len(rest) == len(w) or rest[len(w)] in " \n،,:!؟?."):
            jane_text = rest[len(w):].strip(" \n،,:!.")
            break
    if jane_text is not None:
        if jane_text.strip(" ؟?") in JANE_GAME:
            return run_action("mr", c, m, user)
        if any(jane_text.startswith(w) for w in READ_ME):
            return do_read(c, cid, mid, user, rep)
    elif jane_reply:
        jane_text = rest

    if rest.startswith(("ناموس نده", "دیگه ناموس نده", "ناموس نگو", "دیگه ناموس نگو", "ناموس ممنوع")):
        return send(cid, "فحش ناموسی همیشه آزاده و از این به بعد هم خاموش نمیشه 🔞", reply_to=mid)

    if rest.startswith(("ناموس بده", "ناموس آزاد", "ناموس رو باز کن")):
        if not can_control(c, chat, uid):
            return send(cid, "این دستور فقط مال کسیه که منو اد کرده ❌", reply_to=mid)
        c["honor"] = True
        save_db()
        return send(cid, "حله، ناموس آزاد شد 😈", reply_to=mid)

    if rest.startswith("یادت باشه"):
        if not can_control(c, chat, uid):
            return send(cid, "این دستور فقط مال کسیه که منو اد کرده ❌", reply_to=mid)
        rule = rest[len("یادت باشه"):].strip(" :،\n")
        if not rule:
            return send(cid, "چی رو یادم باشه؟ مثلا: گتا یادت باشه به همه سلام کن", reply_to=mid)
        if len(c["rules"]) >= MAX_RULES:
            return send(cid, "جام پره! با «گتا فراموش کن» پاک کن", reply_to=mid)
        if "ناموس" in rule and any(x in rule for x in ["نده", "نگو", "نزن", "ممنوع", "نباید"]):
            pass  # فحش ناموسی همیشه آزاده؛ قانونی که بخواد خاموشش کنه نادیده گرفته میشه
        c["rules"].append(rule[:300])
        save_db()
        return send(cid, "باشه، یادم موند ✅", reply_to=mid)

    if rest.startswith("قوانین"):
        if c["rules"]:
            lst = "\n".join(str(i + 1) + ". " + r for i, r in enumerate(c["rules"]))
            return send(cid, "📋 دستورهای ادمین:\n" + lst, reply_to=mid)
        return send(cid, "هیچ دستوری یادم نیست.", reply_to=mid)

    if rest.startswith("فراموش کن"):
        if not can_control(c, chat, uid):
            return send(cid, "این دستور فقط مال کسیه که منو اد کرده ❌", reply_to=mid)
        c["rules"] = []
        save_db()
        return send(cid, "همه دستورها پاک شد 🧹", reply_to=mid)

    # ---- یادآور تمدید سرور ----
    if rest.startswith("تمدید کردم"):
        s = sys_data()
        s["renew"] = {"at": time.time(), "uid": uid, "warned": 0}
        save_db()
        return send(cid, "حله ✅ " + str(int(RENEW_HOURS)) + " ساعت دیگه سرور تموم میشه، " +
                    str(int(WARN_BEFORE)) + " ساعت قبلش پی‌وی بهت پیام میدم.\n"
                    "(حتما یه بار پی‌وی من /start زده باشی)", reply_to=mid)
    if rest.startswith("وضعیت سرور"):
        r = sys_data().get("renew")
        if not r:
            return send(cid, "هنوز نگفتی کی تمدید کردی. بعد تمدید بزن «گتا تمدید کردم»", reply_to=mid)
        left = r["at"] + RENEW_HOURS * 3600 - time.time()
        return send(cid, "🖥 حدودا " + str(max(0, int(left // 3600))) + " ساعت و " +
                    str(max(0, int(left % 3600 // 60))) + " دقیقه تا خاموش شدن سرور مونده.\n" + PELLA_URL, reply_to=mid)

    # ---- یادآوری ----
    if rest.startswith("یادم بنداز"):
        secs, what = parse_reminder(rest)
        if not secs:
            return send(cid, "بگو کی؟ مثلا: گتا یادم بنداز ۱۰ دقیقه دیگه زنگ بزنم", reply_to=mid)
        with LOCK:
            sys_data()["reminders"].append({"cid": cid, "mid": mid, "name": G.uname(user),
                                            "text": what[:300], "at": time.time() + secs})
        save_db()
        return send(cid, "⏰ باشه، سر وقتش یادت میندازم.", reply_to=mid)

    # ---- ابزارهای سرگرمی کوچیک ----
    if rest.startswith("تاس"):
        return send(cid, "🎲 " + str(G.random.randint(1, 6)), reply_to=mid)
    if rest.startswith("سکه"):
        return send(cid, G.random.choice(["🪙 شیر", "🪙 خط"]), reply_to=mid)
    if rest.startswith("انتخاب کن"):
        opts = [o.strip() for o in re.split(r"\s+یا\s+|،|,", rest[len("انتخاب کن"):]) if o.strip()]
        if len(opts) < 2:
            return send(cid, "مثلا: گتا انتخاب کن پیتزا یا برگر", reply_to=mid)
        return send(cid, "👆 من میگم: " + G.random.choice(opts), reply_to=mid)

    # ---- خلاصه چت ----
    if rest.startswith("خلاصه"):
        lines = list(LOG.get(str(cid), []))[-150:]
        if len(lines) < 5:
            return send(cid, "هنوز چیزی نگفتید که خلاصه کنم 🤷 (برای گروه باید منو ادمین کنید تا پیام‌ها رو ببینم)",
                        reply_to=mid)
        typing(cid)
        out = llm("چت یه گروه رو در حداکثر ۸ خط فارسی خلاصه کن: موضوع‌های اصلی، تصمیم‌ها و اینکه کی چی گفت. "
                  "بولت‌وار و بامزه.", "\n".join(lines), temp=0.5)
        return send(cid, "📝 خلاصه‌ی چت:\n\n" + (out or "الان نمی‌تونم 😵"), reply_to=mid)

    # ---- ترجمه ----
    if rest.startswith("ترجمه"):
        src = (rep.get("text") or "").strip() or re.sub(r"^\s*(?:کن|بکن)?\s*[:：]?\s*", "", rest[len("ترجمه"):]).strip()
        if not src:
            return send(cid, "روی یه پیام ریپلای کن و بنویس «گتا ترجمه»", reply_to=mid)
        typing(cid)
        out = llm("مترجم حرفه‌ای هستی. اگه متن فارسیه به انگلیسی ترجمه کن، وگرنه به فارسی روان. "
                  "فقط ترجمه رو بنویس.", src, temp=0.3)
        return send(cid, "🌐 " + (out or "الان نمی‌تونم 😵"), reply_to=mid)

    # ---- دستور تغییر اسم صدا زدنِ سازنده (مثلاً «گتا منو فاکسی صدا کن» یا «گتا همون صدرا صدام کن») ----
    if owner:
        new_cn = _parse_call_name_cmd(rest)
        if new_cn:
            saved_cn = set_owner_call_name(new_cn)
            return send(cid, f"حله، از این به بعد «{saved_cn}» صدات می‌کنم ✅", reply_to=mid)

    # ---- دستور «گتا بسه» / «گتا ولش کن» از طرف سازنده ----
    if owner and _is_stop_cmd(rest):
        locked = c.setdefault("locked_targets", {})
        rep_stop_id = str(rep_from.get("id") or "")
        cn = owner_call_name()
        if rep_stop_id and rep_stop_id in locked:
            removed = locked.pop(rep_stop_id, None)
            if str(rep_from.get("username") or "").strip().lstrip("@").lower() == ROAST_TARGET_BOT:
                _VEGA_MUTED_CIDS.add(str(cid))
            save_db()
            return send(cid, f"حله {cn}، {removed.get('name', 'یارو')} رو ولش کردم 😏", reply_to=mid)
        locked.clear()
        c.pop("roast_vega_instruction", None)
        _VEGA_MUTED_CIDS.add(str(cid))
        save_db()
        return send(cid, f"حله {cn}، کل‌کل رو بستم و ولش کردم 😏 هر وقت دوباره خواستی فقط روش ریپلای کن بگو «گتا دهنشو سرویس کن».", reply_to=mid)

    name = owner_call_name() if owner else G.uname(user)
    conv = CONV.setdefault(str(cid), deque(maxlen=16))
    # حافظه‌ی زنده‌ی بحث گروه (Agent Mode Always-On): آخرین پیام‌های گروه همیشه توی کانتکست هست تا بحث رو بفهمه
    group_ctx_lines = []
    with _MSG_CACHE_LOCK:
        for (mc_cid, _), cm in list(MSG_CACHE.items())[-30:]:
            if mc_cid == str(cid) and cm.get("text"):
                who_cm = cm.get("name") or "کاربر"
                group_ctx_lines.append(f"- {who_cm}: {cm['text'][:180]}")
    group_ctx_block = ""
    if group_ctx_lines:
        group_ctx_block = (
            "[حافظه زنده و موضوع بحث الانِ گروه (Agent Mode)]:\n"
            + "\n".join(group_ctx_lines[-14:])
            + "\n(بر اساس همین بحث واقعی جواب بده و ته پیام الکی سوال نپرس.)"
        )
    # هر کسی که کاربر روی پیامش ریپلای زده (حتی اگه بات یا یوزربات باشه) می‌تونه مخاطب دستور باشه
    other = bool(rep and rep_from.get("id") and rep_from.get("id") not in (BOT_ID, uid))

    # ---- قفل خودکار روی هر کسی که سازنده روش ریپلای زده و دستوری داده (مگر اینکه مستقیم از خود گتا سوال پرسیده باشه مثل «این عکس چیه؟») ----
    if owner and other and jane_text is None and rest != "[فقط اسمتو صدا زد و هیچ حرفی نزد]" and not _is_owner_question_about_reply(rest):
        tgt_check = diss_target(rest)
        if tgt_check not in ("self", "all"):
            t_uid = str(rep_from.get("id"))
            t_name = G.uname(rep_from)
            t_un = str(rep_from.get("username") or "").strip().lstrip("@").lower()
            is_roast_cmd = bool(_is_lock_cmd(rest) or wants_diss(rest) or tgt_check)
            c.setdefault("locked_targets", {})[t_uid] = {
                "name": t_name,
                "username": t_un,
                "instruction": rest[:300],
                "roast": is_roast_cmd,
                "at": time.time(),
            }
            if _is_vega_user(rep_from):
                _VEGA_MUTED_CIDS.discard(str(cid))
            save_db()
            typing(cid)
            rep_raw = _extract_raw_text(rep)
            rep_msg_text = _build_full_content(cid, rep, raw_text=rep_raw, inspect_media=True) or rep_raw or "[پیام]"
            # حتماً روی پیام خودِ طرف ریپلای بزن تا بفهمه با اونی
            return _roast_target_reply(
                c, cid, rep.get("message_id"), rep_from, {}, rep_msg_text,
                custom_instruction=rest, is_roast=is_roast_cmd
            )

    # ---- قفل از طریق منشن @یوزرنیم یا اسم وگا بدون ریپلای (مثلاً «گتا روی @VegaAI_app قفل کن بشورش») ----
    if owner and not other and jane_text is None and rest != "[فقط اسمتو صدا زد و هیچ حرفی نزد]":
        mentioned_u = _find_mentioned_target_user(cid, m, rest)
        if mentioned_u and (_is_lock_cmd(rest) or wants_diss(rest) or diss_target(rest) not in (None, "self", "all")):
            t_uid = str(mentioned_u.get("id"))
            t_name = G.uname(mentioned_u)
            t_un = str(mentioned_u.get("username") or "").strip().lstrip("@").lower()
            is_roast_cmd = bool(_is_lock_cmd(rest) or wants_diss(rest) or diss_target(rest))
            c.setdefault("locked_targets", {})[t_uid] = {
                "name": t_name,
                "username": t_un,
                "instruction": rest[:300],
                "roast": is_roast_cmd,
                "at": time.time(),
            }
            if _is_vega_user(mentioned_u):
                _VEGA_MUTED_CIDS.discard(str(cid))
            save_db()
            # پیدا کردن آخرین پیامش برای ریپلای کردن
            target_mid = _find_target_last_mid(cid, t_uid)
            if target_mid:
                send(cid, f"حله {name}، روی {t_name} قفل کردم و هر پیامی بده دقیقاً دستورت رو روش اجرا می‌کنم 😈", reply_to=target_mid)
                # اولین دیس رو هم همین الان بده
                with _MSG_CACHE_LOCK:
                    m_cached = MSG_CACHE.get((str(cid), target_mid)) or {}
                t_raw = m_cached.get("text") or ""
                t_full = _build_full_content(cid, m_cached.get("m") or {}, raw_text=t_raw) or t_raw or "[پیام]"
                return _roast_target_reply(c, cid, target_mid, mentioned_u, {}, t_full, custom_instruction=rest, is_roast=is_roast_cmd)
            else:
                return send(cid, f"حله {name}، روی {t_name} قفل کردم؛ اولین پیامی که بده می‌شورمش 😈", reply_to=mid)
        elif ("وگا" in _norm_simple(rest) or "vega" in _norm_simple(rest)) and (_is_lock_cmd(rest) or wants_diss(rest) or diss_target(rest) not in (None, "self", "all")):
            c["roast_vega_instruction"] = rest[:300]
            _VEGA_MUTED_CIDS.discard(str(cid))
            save_db()
            return send(cid, f"حله {name}، روی وگا قفل کردم؛ اولین پیامی که بده مستقیم ریپلای می‌زنم و می‌شورمش 😈", reply_to=mid)

    # ---- 🎩 گپ با پاتریک جین ----
    if jane_text is not None:
        q = jane_text or "[فقط اسمتو صدا زد]"
        typing(cid)
        wait_id = msg_id(send(cid, random.choice(["🎩 هوم...", "🫖 یه لحظه، چاییم...", "🎩 جالبه...", "😏 صبر کن ببینم..."]), reply_to=mid))
        about = {"name": G.uname(rep_from), "text": (rep.get("text") or "")} if other else None
        if c["search"] and needs_search(q):
            ans, src_ = web_answer(q, "jane", c["honor"], c["rules"], name)
            if ans and src_:
                ans += "\n\n📚 منابع: " + "، ".join(src_)
        else:
            ans = None
        if not ans:
            jane_ctx = owner_extra(user, (jane_extra(cid, user) + ("\n\n" + group_ctx_block if group_ctx_block else "")))
            ans = ask_ai("jane", c["rules"], name, q, cid, c["honor"], history=list(conv), context=context, uid=uid,
                         about=about, extra=jane_ctx)
        conv.append(("user", name + " (به پاتریک): " + q[:400]))
        conv.append(("assistant", ans[:600]))
        res = edit_or_send(cid, wait_id, "🎩 " + ans, reply_to=mid)
        jane_mark(cid, res if (res or {}).get("result") else {"result": {"message_id": wait_id}})
        return

    # ---- دستور روی یه نفر دیگه: ریپلای روی پیامِ هر کسی + «گتا فلان کارو انجام بده» ----
    tgt_name = diss_target(rest)
    target = None
    is_general_reply_cmd = False
    if other and not (owner and _is_owner_question_about_reply(rest)):
        rep_full = _build_full_content(cid, rep, inspect_media=True)
        target = {"name": G.uname(rep_from), "text": rep_full}
        if tgt_name in ("self", "all"):
            target = {"name": tgt_name, "text": ""}
        elif not (wants_diss(rest) or tgt_name):
            is_general_reply_cmd = True
    elif tgt_name:
        target = {"name": tgt_name, "text": ""}
    if target:
        typing(cid)
        # اگه روی کسی ریپلای زده که همون مخاطب جوابه، یا کلاً یک نفر قفل شده توی چت، روی همون ریپلای بزن
        reply_to = rep.get("message_id") if (other and target["name"] not in ("self", "all")) else None
        if not reply_to and target["name"] not in ("self", "all"):
            # اگه ریپلای نزده ولی فقط یک نفر قفل شده، آخرین پیام اون رو پیدا کن
            locked = c.get("locked_targets") or {}
            if len(locked) == 1:
                t_uid = list(locked.keys())[0]
                reply_to = _find_target_last_mid(cid, t_uid)
        
        # اگه هیچکدوم نبود، روی پیام خودِ کاربر ریپلای بزن
        if not reply_to:
            reply_to = mid
            
        wait_id = msg_id(send(cid, random.choice(WAITS), reply_to=reply_to))
        mode = eff_mode(c)
        if is_general_reply_cmd:
            extra_cmd = owner_extra(
                user,
                f"کاربر ({name}) روی پیامِ «{target['name']}» ریپلای زده و از تو خواسته دقیقاً این کار رو درباره‌ی «{target['name']}» انجام بدی: «{rest}». "
                f"مخاطب مستقیم جوابت فقط و فقط «{target['name']}» است (با «تو» مفرد خطابش کن). "
                "دقیقاً همون کاری که خواسته رو انجام بده (اگه تعریف خواسته تعریف کن، اگه شوخی/تیکه/فحش خواسته همون کار رو بکن، اگه پیامی خواسته برسونی مستقیم بهش بگو). "
                "فقط جواب مستقیم به خودش رو بنویس."
            )
            # توی دستور عمومی، اگه دستور فحش نیست، حالت رو به اندازه دستور نگه دار
            ans_mode = "normal" if (mode == "evil" and not wants_diss(rest)) else mode
            answer = ask_ai(ans_mode, c["rules"], name, rest, cid, c["honor"], history=list(conv)[-6:], target=target, uid=uid, extra=extra_cmd)
        else:
            answer = ask_ai(mode, c["rules"], name, rest, cid, c["honor"], history=list(conv)[-4:], target=target, uid=uid,
                            extra=owner_extra(user))
        shown = {"self": "خودش", "all": "کل گروه"}.get(target["name"], target["name"])
        conv.append(("user", name + " (درباره‌ی " + shown + "): " + rest[:400]))
        conv.append(("assistant", answer[:600]))
        return edit_or_send(cid, wait_id, answer, reply_to=reply_to)

    # ---- سوال با سرچ اینترنت ----
    forced = None
    for k in ("سرچ کن", "سرچ", "بگرد", "گوگل کن", "تحقیق کن", "جستجو کن"):
        if rest.startswith(k):
            forced = rest[len(k):].strip(" :،")
            break
    if forced is not None and not forced:
        return send(cid, "چی رو سرچ کنم؟ مثلا: گتا سرچ کن قیمت دلار امروز", reply_to=mid)
    if forced or (c["search"] and needs_search(rest)):
        q = forced or rest
        typing(cid)
        wait_id = msg_id(send(cid, "🔎 دارم سرچ می‌کنم...", reply_to=mid))
        ans, src = web_answer(q, eff_mode(c), c["honor"], c["rules"], name)
        if ans:
            conv.append(("user", name + ": " + q[:400]))
            conv.append(("assistant", ans[:600]))
            if src:
                ans += "\n\n📚 منابع: " + "، ".join(src)
            return edit_or_send(cid, wait_id, ans, reply_to=mid)
        if wait_id:
            call("deleteMessage", chat_id=cid, message_id=wait_id)
        rest = q  # سرچ نشد، با هوش مصنوعی معمولی جواب بده

    # ---- بقیه پیام‌ها -> هوش مصنوعی، با حافظه‌ی گفتگو و بینایی رسانه ----
    typing(cid)
    wait_id = msg_id(send(cid, random.choice(WAITS), reply_to=mid))
    own_media = _inspect_message_media(m, caption=rest) if _has_media(m) else ""
    ai_input = f"{own_media}\n{rest}" if own_media else rest
    about = None
    if other:
        rep_full = _build_full_content(cid, rep, inspect_media=True)
        about = {"name": G.uname(rep_from), "text": rep_full}
    mode = eff_mode(c)
    base_extra = jane_extra(cid, user) if mode == "jane" else ""
    if group_ctx_block:
        base_extra = (base_extra + "\n\n" + group_ctx_block).strip()
    extra_final = owner_extra(user, base_extra or None)
    if owner:
        obey_note = f"{name} پیامش رو با «گتا» شروع کرده؛ دقیق بخون چی گفته و کامل و مستقیم جواب بده یا دستورش رو اطاعت کن (ته پیام الکی سوال نپرس)."
        extra_final = (extra_final + "\n" + obey_note) if extra_final else obey_note
    answer = ask_ai(mode, c["rules"], name, ai_input, cid, c["honor"], history=list(conv), context=context, uid=uid,
                    about=about, extra=extra_final)
    conv.append(("user", name + ": " + ai_input[:450]))
    conv.append(("assistant", answer[:600]))
    edit_or_send(cid, wait_id, answer, reply_to=mid)


def on_callback(cb):
    m = cb.get("message", {})
    chat = m.get("chat", {})
    cid = chat.get("id")
    mid = m.get("message_id")
    user = cb["from"]
    uid = user["id"]
    c = chat_data(cid)
    data = cb.get("data", "")
    is_owner(user)   # قفل کردن آیدی عددی سازنده

    # ---------- دکمه‌های منو ----------
    if data.startswith("m:"):
        answer_cb(cb["id"])
        return run_action(data[2:], c, {"chat": chat, "from": user, "message_id": mid}, user)
    if data.startswith("wa:"):
        return on_web_auth_callback(cb, chat, cid, mid, user, data)
    if data in ("wl:y", "wl:n"):
        return on_wild_age(chat, user, data, mid, cb["id"])
    if data == "rd:hint":
        return G.on_riddle_hint(c, cid, mid, cb["id"])
    if data.startswith("dt:"):
        return DT.on_callback(c, cid, mid, user, data, cb["id"])
    if data.startswith("mr:"):
        return MR.on_callback(c, cid, mid, user, data, cb["id"])
    if data.startswith("ct:"):
        return CT.on_callback(c, cid, mid, user, data, cb["id"])
    if data.startswith("sc:"):
        return SC.on_callback(c, cid, mid, user, data, cb["id"], chat.get("type", "group"))

    # ---------- بازی‌ها (همه می‌تونن بزنن) ----------
    if data.startswith("int:"):
        k = data[4:]
        p = G.ensure_player(c, user)
        if k in p["ints"]:
            p["ints"].remove(k)
            answer_cb(cb["id"], "برداشته شد")
        elif k in G.INTERESTS:
            p["ints"].append(k)
            answer_cb(cb["id"], G.INTERESTS[k] + " اضافه شد ✅")
        save_db()
        return G.refresh_survey(c, cid, mid)
    if data.startswith("sp:"):
        G.ensure_player(c, user)
        c["spice_votes"][str(uid)] = data[3:]
        votes = list(c["spice_votes"].values())
        c["spice"] = max(G.SPICE, key=lambda k: votes.count(k))
        save_db()
        answer_cb(cb["id"], "رای‌ت ثبت شد: " + G.SPICE.get(data[3:], ""))
        return G.refresh_survey(c, cid, mid)
    if data == "join":
        G.ensure_player(c, user)
        save_db()
        answer_cb(cb["id"], "اومدی تو بازی ✅")
        return G.refresh_survey(c, cid, mid)
    if data.startswith("td:"):
        return G.on_td_callback(c, cid, mid, user, data, cb["id"])
    if data in ("qz:new", "qz:menu"):
        answer_cb(cb["id"])
        return G.quiz_menu(c, cid)
    if data.startswith("qz:"):
        return G.on_quiz_callback(c, cid, mid, user, data, cb["id"])
    if data == "wy:new":
        answer_cb(cb["id"])
        return G.wyr(c, cid)
    if data.startswith("wy:"):
        return G.on_wyr_callback(c, cid, mid, user, data, cb["id"])
    if data == "rd:new":
        answer_cb(cb["id"])
        return G.riddle(c, cid)
    if data == "rd:show":
        return G.on_riddle_callback(c, cid, mid, user, cb["id"])
    if data == "ch:again":
        answer_cb(cb["id"])
        return G.challenge(c, cid)

    # ---------- تنظیمات (فقط ادمین) ----------
    if not can_control(c, chat, uid):
        return answer_cb(cb["id"], "فقط کسی که منو اد کرده می‌تونه تغییر بده ❌", True)
    changed = False
    if data == "honor:noop":
        answer_cb(cb["id"], "فحش ناموسی همیشه آزاده 🔞", False)
        return
    if data == "honor:toggle":
        answer_cb(cb["id"], "فحش ناموسی همیشه آزاده 🔞", False)
        return
    elif data == "srch:toggle":
        c["search"] = not c["search"]
        changed = True
    elif data == "spice:cycle":
        ks = list(G.SPICE)
        c["spice"] = ks[(ks.index(c["spice"]) + 1) % len(ks)]
        c["spice_votes"] = {}
        changed = True
    elif data.startswith("mode:") and data[5:] in MODES:
        new = data[5:]
        if new == "evil":
            if is_owner(user):
                c["wild_ok"] = True        # سازنده بدون هیچ قفلی
            else:
                if chat.get("type") != "private" and not is_group_admin(cid, uid):
                    return answer_cb(cb["id"], "حالت وحشی رو فقط ادمین گروه می‌تونه بزنه ❌", True)
                if not c.get("wild_ok"):
                    return wild_request(c, chat, user, cb["id"])
        c["mode"] = new
        changed = True
    if changed:
        save_db()
        edit(cid, mid, settings_text(c), settings_markup(c))
    answer_cb(cb["id"], "انجام شد ✅")


# ---------------------------- زمان‌بندی (یادآوری‌ها + تمدید سرور) ----------------------------


def scheduler():
    while True:
        try:
            now = time.time()
            s = sys_data()
            due = [r for r in s["reminders"] if r["at"] <= now]
            if due:
                with LOCK:
                    s["reminders"] = [r for r in s["reminders"] if r["at"] > now]
                save_db()
                for r in due:
                    send(r["cid"], "⏰ " + r["name"] + " یادت باشه: " + r["text"], reply_to=r.get("mid"))
            rn = s.get("renew")
            target = (rn or {}).get("uid") or OWNER_ID
            if rn and target:
                left = rn["at"] + RENEW_HOURS * 3600 - now
                if left <= WARN_BEFORE * 3600 and rn.get("warned", 0) < 1:
                    rn["warned"] = 1
                    save_db()
                    send(target, "🚨 حدود " + str(int(WARN_BEFORE)) + " ساعت دیگه سرورم خاموش میشه!\n"
                                 "برو تمدیدش کن: " + PELLA_URL + "\nبعدش بهم بگو «گتا تمدید کردم»")
                elif left <= 1800 and rn.get("warned", 0) < 2:
                    rn["warned"] = 2
                    save_db()
                    send(target, "🔴 آخرین هشدار: کمتر از نیم ساعت دیگه خاموش میشم!\n" + PELLA_URL)
        except Exception as e:
            print("scheduler error:", e)
        time.sleep(20)


# ---------------------------- حلقه اصلی ----------------------------

def on_edited_message(m):
    """دریافت ادیت پیام‌های یوزربات‌ها (مثل Vega AI که اول لودینگ می‌فرسته و بعد متن اصلی رو ادیت می‌کنه)."""
    chat = m.get("chat") or {}
    cid = chat.get("id")
    if cid is None:
        return
    _cache_msg(cid, m)
    user = m.get("from") or {}
    uid = user.get("id")
    if not uid or uid == BOT_ID or is_owner(user):
        return
    c = chat_data(cid)
    if not _is_roast_target(user, c, cid):
        return
    text = _extract_raw_text(m)
    mid = m.get("message_id")
    rep = _get_fresh_reply(cid, m.get("reply_to_message") or {})
    if not any(k in m for k in _SERVICE_KEYS):
        _schedule_roast_target(c, cid, mid, user, rep, text, is_edit=True, msg_obj=m)


def handle(u):
    try:
        if "message" in u:
            on_message(u["message"])
        elif "edited_message" in u:
            on_edited_message(u["edited_message"])
        elif "callback_query" in u:
            on_callback(u["callback_query"])
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("handler error:", e)


BOT_ID = None
BOT_USERNAME = ""


def start_bot(register_signals=True):
    global BOT_ID, BOT_USERNAME
    call("deleteWebhook", drop_pending_updates=False)
    me = call("getMe") or {}
    res_me = me.get("result") or {}
    BOT_ID = res_me.get("id")
    BOT_USERNAME = str(res_me.get("username") or "").strip().lstrip("@")
    can_read = res_me.get("can_read_all_group_messages")
    print("Geta Telegram Bot is running. bot id =", BOT_ID, "username =", BOT_USERNAME, "can_read_all_group_messages =", can_read, flush=True)
    res = call("setMyCommands", commands=[{"command": a, "description": b} for a, b in COMMANDS])
    print("Telegram setMyCommands:", (res or {}).get("ok"), flush=True)
    try:
        refresh_models()
    except Exception as e:
        print("Telegram refresh_models note:", e, flush=True)
    threading.Thread(target=scheduler, daemon=True).start()
    backup.start()

    if register_signals and threading.current_thread() is threading.main_thread():
        def _on_term(*_):
            print("SIGTERM: final save + backup", flush=True)
            try:
                save_db()
                backup.push(force=True)
            finally:
                os._exit(0)
        signal.signal(signal.SIGTERM, _on_term)

    offset = 0
    while True:
        try:
            r = call("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "edited_message", "callback_query"])
            if not r or not r.get("ok"):
                if r:
                    print("Telegram getUpdates failed:", str(r)[:200], flush=True)
                time.sleep(3)
                continue
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                threading.Thread(target=handle, args=(u,), daemon=True).start()
        except Exception as e:
            print("Telegram poll loop err:", e, flush=True)
            time.sleep(3)


def process_webhook_update(u):
    """Run a single Telegram update synchronously on Vercel Serverless (zero 409 conflict)."""
    global BOT_ID, BOT_USERNAME
    if not BOT_ID:
        BOT_ID = 9049705745
    if not BOT_USERNAME:
        BOT_USERNAME = "realgetabot"
    data_dir = os.environ.get("DATA_DIR", "/tmp/geta_data")
    try:
        import tg_db
        tg_db.ensure_fresh_local_db(data_dir, max_age_sec=30)
    except Exception:
        pass
    before_dump = json.dumps(DB, ensure_ascii=False, sort_keys=True)
    handle(u)
    try:
        save_db()
        after_dump = json.dumps(DB, ensure_ascii=False, sort_keys=True)
        if after_dump != before_dump:
            import tg_db
            tg_db.push_snapshot(data_dir, source="vercel_tg", reason="tg_db_update")
    except Exception:
        pass


if __name__ == "__main__":
    start_bot(register_signals=True)
