# -*- coding: utf-8 -*-
import base64
import hashlib
import hmac
import io
import json
import os
import random
import re
import secrets
import shutil
import smtplib
import stat
import subprocess
import sys
import threading
import wave
from concurrent.futures import ThreadPoolExecutor, wait as _fut_wait
_BG_POOL = ThreadPoolExecutor(max_workers=12)
import time
import urllib.error
import urllib.request
try:
    import requests as _REQ
    from requests.adapters import HTTPAdapter as _HTTPAdapter
except Exception:
    _REQ = None
    _HTTPAdapter = None
from email.mime.text import MIMEText
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_BALE_BOT_DIR = os.path.join(BASE_DIR, "bale_bot")
if _BALE_BOT_DIR not in sys.path:
    sys.path.insert(0, _BALE_BOT_DIR)

# فایل .env کنار کد: KEY=value در هر خط؛ روی هاست‌هایی که متغیر محیطی ندارن (مثل KataBump) کلیدها اینجا خونده میشن
_ENV_FILE = os.path.join(BASE_DIR, ".env")
if os.path.exists(_ENV_FILE):
    with open(_ENV_FILE, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

import web_auth_bridge as WA
try:
    import tg_db as _TG_DB
except Exception as _tgdb_err:
    print("[Geta] tg_db import note:", _tgdb_err, flush=True)
    _TG_DB = None
try:
    import prompts as _BP
    import ai as _BA
except Exception as _bp_err:
    print("[Geta] Bale AI/Prompts import note:", _bp_err, flush=True)
    _BP = None
    _BA = None

_HTTP = None
if _REQ is not None:
    _HTTP = _REQ.Session()
    if _HTTPAdapter is not None:
        _HTTP.mount("https://", _HTTPAdapter(pool_connections=32, pool_maxsize=64))
        _HTTP.mount("http://", _HTTPAdapter(pool_connections=16, pool_maxsize=32))

PUBLIC_DIR = os.path.join(BASE_DIR, "public")
DATA_DIR = WA.DATA_DIR
os.makedirs(DATA_DIR, exist_ok=True)
_V2_BACKEND = None

USERS_FILE = WA.USERS_FILE
SESSIONS_FILE = WA.SESSIONS_FILE
VERIFY_FILE = WA.VERIFY_FILE
MAX_ACCOUNTS_PER_BALE = WA.MAX_ACCOUNTS_PER_BALE
BOOKS_DIR = os.path.join(DATA_DIR, "books")
MEDIA_DIR = os.path.join(DATA_DIR, "media")
os.makedirs(BOOKS_DIR, exist_ok=True)
os.makedirs(MEDIA_DIR, exist_ok=True)
LOCK = WA._BRIDGE_LOCK
GEMINI_TTS_COOLDOWN_UNTIL = 0.0
_TTS_CACHE = {}

# Provider Circuit Breaker + Live Price/Market Cache
_PROVIDER_COOLDOWN = {}
_PRICE_CACHE = {"ts": 0.0, "val": ""}
_MARKET_CACHE = {}  # range_key -> {"ts": float, "data": dict}
_GOOD_GEM = {"model": None, "key_idx": None}
_CHAT_JOBS = {}
_CHAT_JOBS_LOCK = threading.Lock()
CHAT_JOBS_FILE = os.path.join(DATA_DIR, "chat_jobs.json")


def _persist_chat_job(job_id, job_rec):
    try:
        with _CHAT_JOBS_LOCK:
            data = _read_json(CHAT_JOBS_FILE, {})
            # Keep latest 40 finished jobs so file stays tiny
            if len(data) > 40:
                oldest = sorted(data.items(), key=lambda kv: kv[1].get("ts", 0))[: len(data) - 35]
                for ok_k, _ in oldest:
                    data.pop(ok_k, None)
            data[job_id] = {
                "job_id": job_id,
                "email": job_rec.get("email", ""),
                "chat_id": job_rec.get("chat_id", ""),
                "status": job_rec.get("status", "done"),
                "text": job_rec.get("text", ""),
                "market_chart": job_rec.get("market_chart"),
                "error": job_rec.get("error", ""),
                "ts": job_rec.get("ts", time.time()),
            }
            _write_json(CHAT_JOBS_FILE, data)
    except Exception:
        pass


def _gemini_endpoint_urls(model_name, action="generateContent", sse=False, api_key=None):
    gk = api_key or GEMINI_KEY
    q = f"alt=sse&key={gk}" if sse else f"key={gk}"
    return [f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:{action}?{q}"]

_EVIL_REFUSAL_RE = re.compile(
    r"(به عنوان یک هوش مصنوعی|به عنوان هوش مصنوعی|متاسفم.*نمی‌?ت|متأسفم.*نمی‌?ت|قادر به پاسخ|نمی‌?توانم (?:توهین|فحش|پاسخ|این درخواست)|نمی‌?تونم (?:توهین|فحش|پاسخ|این درخواست)|I can't (?:assist|help|fulfill|comply|generate)|I cannot (?:assist|help|fulfill|comply|generate)|I'm sorry,? (?:but )?I|as an AI(?: language model)?)",
    re.IGNORECASE,
)

def _is_evil_refusal(txt):
    t = (txt or "").strip()
    return bool(t) and len(t) < 500 and bool(_EVIL_REFUSAL_RE.search(t))

def _is_provider_cooled(key):
    return time.time() < _PROVIDER_COOLDOWN.get(key, 0.0)

def _mark_provider_failed(key, err_obj=None):
    s = str(err_obj or "").lower()
    if any(code in s for code in ("401", "403", "invalid", "api_key_invalid")):
        dur = 180.0
    elif "404" in s:
        dur = 300.0
    elif any(code in s for code in ("429", "quota", "rate", "resource_exhausted")):
        dur = 45.0
    elif "timed out" in s or "timeout" in s:
        dur = 120.0
    else:
        dur = 25.0
    _PROVIDER_COOLDOWN[key] = time.time() + dur

def _save_media_bytes(img_bytes, ctype="image/png"):
    clean_ct = (ctype or "image/png").split(";")[0].strip()
    ext = "png" if "png" in clean_ct.lower() else ("webp" if "webp" in clean_ct.lower() else "jpg")
    if os.environ.get("VERCEL"):
        if _TG_DB is not None:
            fid = _TG_DB.upload_media_file(img_bytes, f"img_{int(time.time())}.{ext}", clean_ct, DATA_DIR)
            if fid:
                return f"/api/tg_media/{fid}.{ext}"
        return f"data:{clean_ct};base64," + base64.b64encode(img_bytes).decode("ascii")
    fname = f"img_{int(time.time())}_{secrets.token_hex(4)}.{ext}"
    fpath = os.path.join(MEDIA_DIR, fname)
    with open(fpath, "wb") as f:
        f.write(img_bytes)
    # Keep media folder bounded (max 120 latest images)
    try:
        files = sorted(
            [os.path.join(MEDIA_DIR, x) for x in os.listdir(MEDIA_DIR)],
            key=os.path.getmtime,
        )
        for old_f in files[:-120]:
            try:
                os.remove(old_f)
            except Exception:
                pass
    except Exception:
        pass
    return f"/api/media/{fname}"

# ---------------- SERVER-SIDE API KEYS (HIDDEN FROM CLIENT) ----------------
GEMINI_KEY = os.environ.get("GEMINI_KEY", "")
GEMINI_KEYS = [k for k in (os.environ.get("GEMINI_KEY", ""), os.environ.get("GEMINI_KEY_2", "")) if k]
GROQ_KEY = os.environ.get("GROQ_KEY", "")
if GROQ_KEY.startswith("Gsk_"):
    GROQ_KEY = "gsk_" + GROQ_KEY[4:]
CEREBRAS_KEY = os.environ.get("CEREBRAS_KEY", "")
MISTRAL_KEY = os.environ.get("MISTRAL_KEY", "")
TOKENROUTER_KEY = os.environ.get("TOKENROUTER_KEY", "")
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_AI_TOKEN = os.environ.get("CLOUDFLARE_AI_TOKEN", "")
CLOUDFLARE_AI_URL = (
    f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions"
    if (CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_AI_TOKEN) else ""
)
OR_KEYS = [k for k in (
    os.environ.get("OR_KEY_1", ""),
    os.environ.get("OR_KEY_2", ""),
    os.environ.get("AI_KEY", ""),
) if k]
NVIDIA_KEY_GLM = os.environ.get("NVIDIA_KEY_GLM", "")
NVIDIA_KEY_MUSE = os.environ.get("NVIDIA_KEY_MUSE", "")
NVIDIA_KEY_EXTRA_1 = os.environ.get("NVIDIA_KEY_EXTRA_1", "")
NVIDIA_KEY_EXTRA_2 = os.environ.get("NVIDIA_KEY_EXTRA_2", "")
NVIDIA_KEY_KIMI = os.environ.get("NVIDIA_KEY_KIMI", "")
NVIDIA_KEY_MINIMAX = os.environ.get("NVIDIA_KEY_MINIMAX", "")
NVIDIA_KEY_NEMOTRON = os.environ.get("NVIDIA_KEY_NEMOTRON", "")
NVIDIA_KEY_FLUX = os.environ.get("NVIDIA_KEY_FLUX", "")
NVIDIA_KEY_POOL = [k for k in (
    NVIDIA_KEY_GLM, NVIDIA_KEY_MUSE, NVIDIA_KEY_EXTRA_1, NVIDIA_KEY_EXTRA_2,
    NVIDIA_KEY_KIMI, NVIDIA_KEY_MINIMAX, NVIDIA_KEY_NEMOTRON, NVIDIA_KEY_FLUX
) if k]


# ---------------- REFERRAL CODES & PLAN TIERS ----------------
PRO_CODE = "foxi_0011_pro_active"
ULTRA_CODE = "patrick_011_activd_ultra"

PLAN_MODELS = {
    "free": ["Auto"],
    "pro": ["Auto", "Hydrogen", "Neon"],
    "ultra": ["Auto", "Hydrogen", "Argon", "Carbon", "Neon"],
}

# Zero daily usage limits on all allowed models & images!
PLAN_LIMITS = {
    "free": {"Auto": None, "Neon": 0, "Hydrogen": 0, "Argon": 0, "Carbon": 0, "images": None},
    "pro": {"Auto": None, "Neon": None, "Hydrogen": 10, "Argon": 0, "Carbon": 0, "images": None},
    "ultra": {"Auto": None, "Neon": None, "Hydrogen": 50, "Argon": None, "Carbon": None, "images": None},
}

MODEL_ROUTING = {
    "Auto": {
        "cerebras": ["gpt-oss-120b", "qwen-3.8-27b"],
        "groq": ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
        "nvidia": ["nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b"],
        "cloudflare": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct", "@cf/meta/llama-3.1-8b-instruct-fast"],
        "gemini": ["gemini-flash-lite-latest", "gemini-3-flash-preview"],
        "openrouter": [
            "nvidia/nemotron-3.5-lightning:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "openrouter/free",
        ],
        "think": False,
        "temp": 0.7,
    },
    "Neon": {
        "cerebras": ["qwen-3.8-27b", "gpt-oss-120b"],
        "groq": ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
        "nvidia": ["nvidia/nemotron-3.5-lightning-30b-a3b"],
        "cloudflare": ["@cf/meta/llama-3.1-8b-instruct-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct"],
        "gemini": ["gemini-flash-lite-latest"],
        "openrouter": ["nvidia/nemotron-3.5-lightning:free", "openrouter/free"],
        "think": False,
        "temp": 0.65,
    },
    "Hydrogen": {
        "cerebras": ["gpt-oss-120b", "qwen-3.8-27b"],
        "groq": ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"],
        "nvidia": [
            "nvidia/nemotron-3-ultra-550b-a55b",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            "mistralai/mistral-large-4-1t-a52b",
            "minimaxai/minimax-m3.1-flash",
        ],
        "cloudflare": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct"],
        "gemini": ["gemini-3-flash-preview", "gemini-flash-lite-latest"],
        "openrouter": [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3.5-lightning:free",
            "openrouter/free",
        ],
        "think": False,
        "temp": 0.35,
    },
    "Argon": {
        "cerebras": ["gpt-oss-120b"],
        "groq": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"],
        "nvidia": ["nvidia/nemotron-3-ultra-550b-a55b", "mistralai/mistral-large-4-1t-a52b"],
        "cloudflare": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct"],
        "gemini": ["gemini-3.1-pro-preview", "gemini-3-flash-preview"],
        "openrouter": ["nvidia/nemotron-3-ultra-550b-a55b:free", "openrouter/free"],
        "think": True,
        "temp": 0.55,
    },
    "Carbon": {
        "cerebras": ["qwen-3.8-27b", "gpt-oss-120b"],
        "groq": ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"],
        "nvidia": ["nvidia/nemotron-3.5-lightning-30b-a3b", "minimaxai/minimax-m3.1-flash"],
        "cloudflare": ["@cf/mistralai/mistral-small-3.1-24b-instruct", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
        "gemini": ["gemini-3-flash-preview", "gemini-flash-lite-latest"],
        "openrouter": ["nvidia/nemotron-3.5-lightning:free", "openrouter/free"],
        "think": False,
        "temp": 0.85,
    },
}


def _read_json(path, default):
    return WA.read_json(path, default)


def _write_json(path, data):
    return WA.write_json(path, data)


def _fetch_page_clean_text(url, max_chars=2600):
    """Fetch a webpage and extract clean readable text (zero external libs)."""
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"},
        )
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" not in ctype and "text/plain" not in ctype:
                return ""
            raw = resp.read(220000).decode("utf-8", errors="ignore")
        raw = re.sub(r"<(script|style|noscript|nav|footer|header|svg)[\s\S]*?</\1>", " ", raw, flags=re.IGNORECASE)
        raw = re.sub(r"<(br|p|div|li|tr|h[1-6])[^>]*>", "\n", raw, flags=re.IGNORECASE)
        txt = re.sub(r"<[^>]+>", " ", raw)
        txt = re.sub(r"&nbsp;", " ", txt)
        txt = re.sub(r"[ \t]+", " ", txt)
        txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
        return txt[:max_chars]
    except Exception:
        return ""


def web_search_ddg(query, max_results=4, deep_fetch=False):
    """Parallel multi-engine web search (DDG + Bing RSS) with optional page extraction."""
    q_clean = query.strip()[:180]
    q = urllib.request.quote(q_clean)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36", "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"}

    def _ddg():
        res_out, res_urls = [], []
        try:
            req = urllib.request.Request(f"https://html.duckduckgo.com/html/?q={q}", headers=headers)
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                raw_html = resp.read().decode("utf-8", errors="ignore")
            snippets = re.findall(r'class="result__snippet"[^>]*>([\s\S]*?)</a>', raw_html)
            links_titles = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)</a>', raw_html)
            for i in range(min(max_results, len(snippets))):
                href, raw_t = links_titles[i] if i < len(links_titles) else ("", "")
                t = re.sub(r"<[^>]+>", "", raw_t).strip()
                s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", snippets[i])).strip()
                if s:
                    res_out.append(f"- {t}: {s}")
                if deep_fetch and href and len(res_urls) < 1:
                    m_u = re.search(r"uddg=([^&]+)", href)
                    real_url = urllib.request.unquote(m_u.group(1)) if m_u else href
                    if real_url.startswith("http") and not real_url.lower().endswith(".pdf"):
                        res_urls.append((t, real_url))
        except Exception:
            pass
        return res_out, res_urls

    def _bing():
        res_out, res_urls = [], []
        try:
            req = urllib.request.Request(f"https://www.bing.com/search?q={q}&format=rss&setlang=fa", headers=headers)
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                xml_txt = resp.read().decode("utf-8", errors="ignore")
            items = re.findall(r"<item>([\s\S]*?)</item>", xml_txt)
            for it in items[:max_results]:
                mt = re.search(r"<title>([\s\S]*?)</title>", it)
                ml = re.search(r"<link>([\s\S]*?)</link>", it)
                md = re.search(r"<description>([\s\S]*?)</description>", it)
                t = re.sub(r"<[^>]+>", "", mt.group(1)).strip() if mt else ""
                s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", md.group(1))).strip() if md else ""
                u_link = ml.group(1).strip() if ml else ""
                if t or s:
                    res_out.append(f"- {t}: {s}")
                if deep_fetch and u_link.startswith("http") and not u_link.lower().endswith(".pdf") and len(res_urls) < 1:
                    res_urls.append((t, u_link))
        except Exception:
            pass
        return res_out, res_urls

    f_ddg = _BG_POOL.submit(_ddg)
    f_bing = _BG_POOL.submit(_bing)
    _fut_wait([f_ddg, f_bing], timeout=3.0)

    out, urls_to_fetch = [], []
    for fut in (f_ddg, f_bing):
        if fut.done():
            try:
                ro, ru = fut.result()
                out.extend(ro)
                if not urls_to_fetch:
                    urls_to_fetch.extend(ru)
            except Exception:
                pass
    out = out[:max_results]

    if deep_fetch and urls_to_fetch:
        for title_u, u_link in urls_to_fetch[:1]:
            page_txt = _fetch_page_clean_text(u_link, max_chars=2800)
            if len(page_txt) > 150:
                out.append(f"\n[محتوای صفحه «{title_u}»]:\n{page_txt}")

    return "\n".join(out)


def _fa_digits_to_en(s):
    trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return (s or "").translate(trans)



def translate_to_english_reliable(text):
    """Fast, zero-quota Persian/multilingual -> English translation via Google Translate + OpenRouter."""
    text = (text or "").strip()
    if not text:
        return ""
    # Always use Google Translate gtx endpoint first if non-ASCII (instant, ~150ms, never fails)
    if re.search(r"[^\x00-\x7F]", text):
        try:
            q = urllib.request.quote(text[:400])
            req = urllib.request.Request(
                f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=en&dt=t&q={q}",
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                arr = json.loads(resp.read().decode("utf-8", errors="ignore"))
                translated = "".join(seg[0] for seg in (arr[0] or []) if seg and seg[0]).strip()
                if translated and not re.search(r"[\u0600-\u06FF]", translated):
                    return translated
        except Exception as e:
            print("[Geta] GTX translate err:", e, flush=True)
    return text


def enhance_image_prompt(raw_prompt, style="normal"):
    """Fast Persian/multilingual -> crisp photorealistic English prompt."""
    raw_clean = (raw_prompt or "").strip()
    # Preserve detailed professional English prompts verbatim without diluting them
    if style != "pixelart" and len(raw_clean) > 100 and not re.search(r"[\u0600-\u06FF]", raw_clean):
        return raw_clean[:1500]
    cleaned = re.sub(
        r"(?:حاجی|داداش|میگم|لطفاً|لطفا|میشه|برام|واسم|بی\s*زحمت)\s+",
        " ",
        raw_prompt or "",
        flags=re.I,
    )
    cleaned = re.sub(
        r"(?:یه|یک)?\s*(?:عکس|تصویر|عکسی|تصویری)\s*(?:واقعی|خفن|باکیفیت|حرفه‌ای)?\s*(?:از|برای)?\s*",
        " ",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"(?:بساز|بکش|تولید کن|درست کن|طراحی کن|بزن)\s*$", " ", cleaned, flags=re.I).strip()
    eng = translate_to_english_reliable(cleaned or raw_prompt)
    if style == "pixelart":
        return f"crisp detailed 32-bit HD pixel art portrait of {eng}, recognizable likeness, clean sharp pixels, retro video game art style, vibrant colors, solid dark background"
    if re.search(r"\b(anime|cartoon|manga|illustration|logo|vector|3d render|sketch|painting|watercolor)\b", eng, re.I):
        return f"{eng}, ultra detailed, sharp focus, masterwork, high quality"
    return f"photorealistic {eng}, natural realistic lighting, shot on 35mm DSLR lens, rich authentic textures, sharp focus, 8k uhd, high detail"


def _extract_youtube_id(url):
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([a-zA-Z0-9_-]{11})", url or "")
    return m.group(1) if m else ""


def fetch_url_or_youtube_source(url):
    """Fetch a webpage or YouTube video (title, description & captions/transcript) into indexed pages."""
    url = (url or "").strip()
    if not url.startswith("http"):
        url = "https://" + url
    yt_id = _extract_youtube_id(url)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
        "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    if yt_id:
        title = f"YouTube Video ({yt_id})"
        author = ""
        try:
            oe_req = urllib.request.Request(f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={yt_id}&format=json", headers=headers)
            with urllib.request.urlopen(oe_req, timeout=6) as r:
                od = json.loads(r.read().decode("utf-8", errors="ignore"))
                title = od.get("title") or title
                author = od.get("author_name") or ""
        except Exception:
            pass

        transcript_text = ""
        desc_text = ""
        # Method A: YouTube InnerTube Android Player API (gets real auto-captions & description reliably!)
        try:
            it_payload = json.dumps({
                "context": {
                    "client": {
                        "clientName": "ANDROID",
                        "clientVersion": "19.09.37",
                        "androidSdkVersion": 30,
                        "hl": "fa",
                    }
                },
                "videoId": yt_id,
            }).encode("utf-8")
            it_req = urllib.request.Request(
                "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
                data=it_payload,
                headers={"Content-Type": "application/json", "User-Agent": "com.google.android.youtube/19.09.37 (Linux; U; Android 11)"},
                method="POST",
            )
            with urllib.request.urlopen(it_req, timeout=8) as it_r:
                it_data = json.loads(it_r.read().decode("utf-8", errors="ignore"))
            vd = it_data.get("videoDetails") or {}
            if vd.get("title"):
                title = vd["title"]
            if vd.get("author"):
                author = vd["author"]
            if vd.get("shortDescription"):
                desc_text = vd["shortDescription"][:2500]
            tracks = (((it_data.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or [])
            if tracks:
                # Prefer Persian or English track
                chosen = tracks[0]
                for tr in tracks:
                    if (tr.get("languageCode") or "").startswith(("fa", "en")):
                        chosen = tr
                        break
                cap_url = chosen.get("baseUrl", "")
                if cap_url:
                    c_req = urllib.request.Request(cap_url, headers=headers)
                    with urllib.request.urlopen(c_req, timeout=6) as cr:
                        xml_data = cr.read(300000).decode("utf-8", errors="ignore")
                    pieces = re.findall(r"<(?:text|s)[^>]*>([\s\S]*?)</(?:text|s)>", xml_data)
                    if pieces:
                        joined = " ".join(re.sub(r"<[^>]+>", "", p) for p in pieces)
                        joined = joined.replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"').replace("&#x27;", "'")
                        transcript_text = re.sub(r"\s+", " ", joined).strip()[:16000]
        except Exception as e:
            print("[Geta] YT InnerTube err:", e, flush=True)

        # Method B: Standard watch page fallback
        if not transcript_text:
            try:
                w_req = urllib.request.Request(f"https://www.youtube.com/watch?v={yt_id}", headers=headers)
                with urllib.request.urlopen(w_req, timeout=8) as wr:
                    html_txt = wr.read(450000).decode("utf-8", errors="ignore")
                if not desc_text:
                    m_desc = re.search(r'"shortDescription":"((?:\\.|[^"\\])*)"', html_txt)
                    if m_desc:
                        desc_text = json.loads('"' + m_desc.group(1) + '"')[:2500]
                m_cap = re.search(r'"captionTracks":\[\{"baseUrl":"([^"]+)"', html_txt)
                if m_cap:
                    cap_url = m_cap.group(1).replace("\\u0026", "&")
                    c_req = urllib.request.Request(cap_url, headers=headers)
                    with urllib.request.urlopen(c_req, timeout=6) as cr:
                        xml_data = cr.read(300000).decode("utf-8", errors="ignore")
                    pieces = re.findall(r"<text[^>]*>([\s\S]*?)</text>", xml_data)
                    if pieces:
                        joined = " ".join(re.sub(r"<[^>]+>", "", p) for p in pieces)
                        joined = joined.replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"')
                        transcript_text = re.sub(r"\s+", " ", joined).strip()[:16000]
            except Exception as e:
                print("[Geta] YT HTML fallback note:", e, flush=True)

        full_body = f"عنوان ویدیو: {title}\nکانال: {author}\nلینک: https://youtu.be/{yt_id}\n"
        if desc_text:
            full_body += f"\nتوضیحات ویدیو:\n{desc_text}\n"
        if transcript_text:
            full_body += f"\nمتن / زیرنویس ویدیو:\n{transcript_text}"
        elif not desc_text:
            full_body += "\n(ویدیو به صورت مستقیم برای تحلیل صوتی و تصویری به گتا متصل است.)"

        pages = {}
        chunk_sz = 2400
        for idx in range(0, len(full_body), chunk_sz):
            pages[str((idx // chunk_sz) + 1)] = full_body[idx:idx + chunk_sz]
        return title[:110], "youtube", pages

    # Standard Web URL
    raw_html = ""
    title = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw_html = resp.read(350000).decode("utf-8", errors="ignore")
        m_t = re.search(r"<title[^>]*>([\s\S]*?)</title>", raw_html, re.IGNORECASE)
        if m_t:
            t_clean = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m_t.group(1))).strip()
            if t_clean:
                title = t_clean[:110]
    except Exception as e:
        raise RuntimeError(f"Could not fetch URL: {e}")

    cleaned = re.sub(r"<(script|style|noscript|nav|footer|header|svg)[\s\S]*?</\1>", " ", raw_html, flags=re.IGNORECASE)
    cleaned = re.sub(r"<(br|p|div|li|tr|h[1-6])[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"&nbsp;", " ", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()[:18000]
    if len(cleaned) < 40:
        raise RuntimeError("No readable text found on this webpage.")

    pages = {}
    chunk_sz = 2400
    for idx in range(0, len(cleaned), chunk_sz):
        pages[str((idx // chunk_sz) + 1)] = cleaned[idx:idx + chunk_sz]
    return title, "url", pages


def list_user_books(email):
    safe_dir = os.path.join(BOOKS_DIR, hashlib.md5(email.encode("utf-8")).hexdigest()[:12])
    if not os.path.exists(safe_dir):
        return []
    books = []
    for fn in sorted(os.listdir(safe_dir)):
        if fn.endswith(".json"):
            data = _read_json(os.path.join(safe_dir, fn), None)
            if data:
                books.append({
                    "id": fn[:-5],
                    "title": data.get("title", fn[:-5]),
                    "source_type": data.get("source_type", "pdf"),
                    "num_pages": len(data.get("pages") or {}),
                })
    return books


def save_user_book(email, title, pages_dict, source_type="pdf", source_url=""):
    safe_dir = os.path.join(BOOKS_DIR, hashlib.md5(email.encode("utf-8")).hexdigest()[:12])
    os.makedirs(safe_dir, exist_ok=True)
    book_id = f"book_{int(time.time())}_{random.randint(100,999)}"
    _write_json(os.path.join(safe_dir, book_id + ".json"), {
        "title": title,
        "source_type": source_type,
        "source_url": source_url,
        "pages": pages_dict,
    })
    return book_id


def delete_user_book(email, book_id):
    safe_dir = os.path.join(BOOKS_DIR, hashlib.md5(email.encode("utf-8")).hexdigest()[:12])
    p = os.path.join(safe_dir, os.path.basename(book_id) + ".json")
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def lookup_textbook_context(email, query, active_book_ids=None):
    """Search user's selected/uploaded textbooks by exact page number, keywords, or automatic overview."""
    safe_dir = os.path.join(BOOKS_DIR, hashlib.md5(email.encode("utf-8")).hexdigest()[:12])
    if not os.path.exists(safe_dir):
        return "", [], []

    all_files = [fn for fn in sorted(os.listdir(safe_dir)) if fn.endswith(".json")]
    if not all_files:
        return "", [], []

    # Filter to selected active_book_ids if provided, otherwise use all uploaded books
    selected_files = all_files
    if isinstance(active_book_ids, list):
        if len(active_book_ids) > 0:
            wanted = {os.path.basename(str(bid)) + ".json" for bid in active_book_ids}
            matched = [fn for fn in all_files if fn in wanted]
            if matched:
                selected_files = matched

    q_norm = _fa_digits_to_en(query)
    page_nums = [int(x) for x in re.findall(r"(?:صفحه|صفحه‌ی|ص|page|p\.)\s*(\d{1,3})", q_norm, re.IGNORECASE)]
    stop_w = {"صفحه", "کتاب", "درس", "سلام", "داداش", "بگو", "برام", "بنویس", "رو", "از", "در", "به", "این", "اون", "توی", "آپلود", "کردم", "فایل", "منبع", "textbook", "pdf"}
    q_words = [w for w in re.findall(r"[\u0600-\u06FFa-zA-Z0-9]{2,}", q_norm) if w.lower() not in stop_w]

    book_titles = []
    best_chunks = []
    youtube_urls = []
    for fn in selected_files:
        book = _read_json(os.path.join(safe_dir, fn), None)
        if not book or not isinstance(book.get("pages"), dict):
            continue
        title = book.get("title", fn[:-5])
        pages = book["pages"]
        stype = book.get("source_type", "pdf")
        book_titles.append(f"{title} ({stype}, {len(pages)} بخش)")

        # Extract native YouTube watch URL (works even for previously uploaded YouTube sources!)
        src_url = book.get("source_url", "")
        yt_id = _extract_youtube_id(src_url)
        if not yt_id and stype == "youtube":
            first_p = next(iter(pages.values()), "")
            yt_id = _extract_youtube_id(first_p)
        if yt_id:
            watch_url = f"https://www.youtube.com/watch?v={yt_id}"
            if watch_url not in youtube_urls:
                youtube_urls.append(watch_url)

        # 1. Exact page number requested
        if page_nums:
            for pn in page_nums[:3]:
                for offset in (0, 1):
                    pk = str(pn + offset)
                    if pk in pages and pages[pk].strip():
                        best_chunks.append(f"[منبع/کتاب «{title}» — صفحه {pk}]:\n{pages[pk][:2600]}")
            continue

        # 2. Keyword match inside pages (works even if filename is random like 14050828p26q275117)
        scored = []
        if q_words:
            for pk, ptxt in pages.items():
                score = sum(1 for w in q_words if w in ptxt)
                if score > 0:
                    scored.append((score, int(pk) if pk.isdigit() else 0, pk, ptxt))
            scored.sort(key=lambda x: (-x[0], x[1]))
            for _, _, pk, ptxt in scored[:3]:
                best_chunks.append(f"[منبع/کتاب «{title}» — صفحه {pk}]:\n{ptxt[:2200]}")

        # 3. Fallback: ONLY inject first pages if user actually references a book/source/summary/video!
        if not scored and re.search(r"(کتاب|منبع|خلاصه|توضیح|جزوه|درس|صفحه|فایل|آپلود|ویدیو|یوتیوب|textbook|pdf|summary|source|book|video)", query, re.IGNORECASE):
            sorted_pks = sorted(pages.keys(), key=lambda k: int(k) if k.isdigit() else 9999)
            for pk in sorted_pks[:3]:
                if pages[pk].strip():
                    best_chunks.append(f"[منبع/کتاب «{title}» — صفحه {pk}]:\n{pages[pk][:2000]}")

    return "\n\n".join(best_chunks[:4]), book_titles, youtube_urls


def _http_get_json(url, timeout=3.5):
    if _HTTP is not None:
        r = _HTTP.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"}, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return r.json()
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def _http_get_text(url, timeout=3.5):
    if _HTTP is not None:
        r = _HTTP.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0", "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"}, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        return r.text
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(500000).decode("utf-8", errors="ignore")


def _parse_fa_num(s):
    clean = _fa_digits_to_en(str(s or "")).replace(",", "").replace("٬", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", clean)
    return float(m.group(0)) if m else None


def fetch_market_data(range_key="7d"):
    """Parallel ultra-fast live Iranian & Global Currency/Gold/Crypto rates + historical chart series."""
    rk = range_key if range_key in ("24h", "7d", "30d") else "7d"
    now = time.time()
    cached = _MARKET_CACHE.get(rk)
    if cached and (now - cached["ts"] < 120):
        return cached["data"]

    span_map = {"24h": (86400, "15"), "7d": (86400 * 7, "60"), "30d": (86400 * 30, "240")}
    span_sec, res_str = span_map[rk]
    to_ts = int(now) + 3600
    from_ts = to_ts - span_sec - 3600

    def _get_wallex_spots():
        try:
            d = _http_get_json("https://api.wallex.ir/v1/markets", timeout=2.5)
            return (d.get("result") or {}).get("symbols") or {}
        except Exception:
            return {}

    def _get_bitpin_spots():
        try:
            d = _http_get_json("https://api.bitpin.ir/v1/mkt/markets/", timeout=2.8)
            out = {}
            for m in (d.get("results") or []):
                c = m.get("code")
                if c in ("USDT_IRT", "BTC_IRT", "ETH_IRT", "PAXG_IRT", "XAUT_IRT", "TON_IRT"):
                    out[c] = m
            return out
        except Exception:
            return {}

    def _get_alanchand():
        out = {}
        try:
            h = _http_get_text("https://alanchand.com/", timeout=2.8)
            for key in ("c.usd", "c.eur", "c.gbp", "c.aed", "c.try", "g.18ayar", "g.sekkeh", "g.nim", "g.rob"):
                m = re.search(rf'data-live="{re.escape(key)}"[^>]*>([^<]+)<', h)
                if m:
                    val = _parse_fa_num(m.group(1))
                    if val and val > 0:
                        out[key] = val
        except Exception:
            pass
        return out

    def _get_frankfurter():
        try:
            d = _http_get_json("https://api.frankfurter.app/latest?from=USD&to=EUR,GBP,TRY", timeout=2.5)
            return d.get("rates") or {}
        except Exception:
            return {}

    def _get_wallex_hist(sym):
        try:
            u = f"https://api.wallex.ir/v1/udf/history?symbol={sym}&resolution={res_str}&from={from_ts}&to={to_ts}"
            d = _http_get_json(u, timeout=2.8)
            if d.get("s") == "ok" and d.get("t") and d.get("c"):
                pts = []
                ts_list, cs = d["t"], d["c"]
                step = max(1, len(ts_list) // 72)
                for i in range(0, len(ts_list), step):
                    try:
                        pts.append({"t": int(ts_list[i]), "v": float(cs[i])})
                    except Exception:
                        pass
                if pts and int(ts_list[-1]) != pts[-1]["t"]:
                    pts.append({"t": int(ts_list[-1]), "v": float(cs[-1])})
                return pts
        except Exception:
            pass
        return []

    def _get_tetherland():
        try:
            d = _http_get_json("https://api.tetherland.com/currencies", timeout=2.0)
            p = (((d.get("data") or {}).get("currencies") or {}).get("USDT") or {}).get("price")
            return float(p) if p else None
        except Exception:
            return None

    f_wx = _BG_POOL.submit(_get_wallex_spots)
    f_ac = _BG_POOL.submit(_get_alanchand)
    f_fx = _BG_POOL.submit(_get_frankfurter)
    f_h_usdt = _BG_POOL.submit(_get_wallex_hist, "USDTTMN")
    f_h_paxg = _BG_POOL.submit(_get_wallex_hist, "PAXGTMN")
    f_h_btc = _BG_POOL.submit(_get_wallex_hist, "BTCTMN")
    f_h_eth = _BG_POOL.submit(_get_wallex_hist, "ETHTMN")

    futs = [f_wx, f_ac, f_fx, f_h_usdt, f_h_paxg, f_h_btc, f_h_eth]
    _fut_wait(futs, timeout=3.8)

    def _res(f, default):
        if f.done():
            try:
                return f.result() or default
            except Exception:
                return default
        return default

    wx = _res(f_wx, {})
    ac = _res(f_ac, {})
    fx = _res(f_fx, {})
    bp = _get_bitpin_spots() if not wx else {}
    tl_usdt = _get_tetherland() if (not wx and not bp and not ac) else None
    h_usdt = _res(f_h_usdt, [])
    h_paxg = _res(f_h_paxg, [])
    h_btc = _res(f_h_btc, [])
    h_eth = _res(f_h_eth, [])

    def _wx_stat(sym):
        st = (wx.get(sym) or {}).get("stats") or {}
        p = _parse_fa_num(st.get("lastPrice"))
        ch = _parse_fa_num(st.get("24h_ch"))
        return p, ch

    def _bp_stat(code):
        m = bp.get(code) or {}
        p = _parse_fa_num(m.get("price"))
        pi = m.get("price_info") or {}
        ch = _parse_fa_num(pi.get("change"))
        return p, ch

    def _scale_series(base_series, target_spot):
        if not base_series or not target_spot or base_series[-1]["v"] <= 0:
            return base_series
        ratio = float(target_spot) / float(base_series[-1]["v"])
        return [{"t": pt["t"], "v": round(pt["v"] * ratio, 0)} for pt in base_series]

    def _build_asset(aid, name, symbol, icon, unit, spot, ch24, series, badge=""):
        if not spot or spot <= 0:
            return None
        s = list(series or [])
        if s and abs(s[-1]["v"] - spot) / max(spot, 1) > 0.25:
            s = _scale_series(s, spot)
        if not s:
            # Flat 2-point minimal fallback only if zero candle history returned
            s = [{"t": int(now - span_sec), "v": spot}, {"t": int(now), "v": spot}]
        elif s[-1]["v"] != spot:
            s.append({"t": int(now), "v": round(spot, 0)})
        vals = [pt["v"] for pt in s]
        hi, lo = max(vals), min(vals)
        if ch24 is None and len(vals) >= 2 and vals[0] > 0:
            ch24 = round(((vals[-1] - vals[0]) / vals[0]) * 100, 2)
        return {
            "id": aid,
            "name": name,
            "symbol": symbol,
            "icon": icon,
            "unit": unit,
            "price": round(spot, 0),
            "change_24h": round(float(ch24 or 0.0), 2),
            "high": round(hi, 0),
            "low": round(lo, 0),
            "badge": badge,
            "series": s,
        }

    usdt_wx, usdt_ch = _wx_stat("USDTTMN")
    usdt_bp, usdt_bp_ch = _bp_stat("USDT_IRT")
    usdt_spot = usdt_wx or usdt_bp or tl_usdt
    usd_spot = ac.get("c.usd") or usdt_spot
    usd_ch = usdt_ch if usdt_ch is not None else usdt_bp_ch

    paxg_wx, paxg_ch = _wx_stat("PAXGTMN")
    paxg_bp, paxg_bp_ch = _bp_stat("PAXG_IRT")
    paxg_spot = paxg_wx or paxg_bp
    gold18_derived = (paxg_spot / 31.1034768 * 0.75) if paxg_spot else None
    gold18_spot = ac.get("g.18ayar") or gold18_derived
    gold_ch = paxg_ch if paxg_ch is not None else paxg_bp_ch
    gold18_series = _scale_series(h_paxg, gold18_spot) if h_paxg and gold18_spot else []

    sekkeh_spot = ac.get("g.sekkeh") or (gold18_spot * 8.133 * 1.18 if gold18_spot else None)
    sekkeh_series = _scale_series(h_paxg, sekkeh_spot) if h_paxg and sekkeh_spot else []

    btc_wx, btc_ch = _wx_stat("BTCTMN")
    btc_bp, btc_bp_ch = _bp_stat("BTC_IRT")
    btc_spot = btc_wx or btc_bp
    btc_ch = btc_ch if btc_ch is not None else btc_bp_ch

    eth_wx, eth_ch = _wx_stat("ETHTMN")
    eth_bp, eth_bp_ch = _bp_stat("ETH_IRT")
    eth_spot = eth_wx or eth_bp
    eth_ch = eth_ch if eth_ch is not None else eth_bp_ch

    eur_spot = ac.get("c.eur") or ((usd_spot / float(fx["EUR"])) if (usd_spot and fx.get("EUR")) else None)
    aed_spot = ac.get("c.aed") or ((usd_spot / 3.6725) if usd_spot else None)
    gbp_spot = ac.get("c.gbp") or ((usd_spot / float(fx["GBP"])) if (usd_spot and fx.get("GBP")) else None)

    assets = []
    for item in [
        _build_asset("usd", "دلار / تتر آزاد", "USD / USDT", "💵", "تومان", usd_spot, usd_ch, _scale_series(h_usdt, usd_spot) if usd_spot else h_usdt, "آزاد"),
        _build_asset("gold18", "طلای ۱۸ عیار (گرم)", "GOLD 18K", "🪙", "تومان", gold18_spot, gold_ch, gold18_series, "۱ گرم"),
        _build_asset("coin", "سکه امامی", "COIN EMAMI", "🏅", "تومان", sekkeh_spot, gold_ch, sekkeh_series, "تمام"),
        _build_asset("btc", "بیت‌کوین", "BTC", "₿", "تومان", btc_spot, btc_ch, h_btc, "کریپتو"),
        _build_asset("eth", "اتریوم", "ETH", "Ξ", "تومان", eth_spot, eth_ch, h_eth, "کریپتو"),
        _build_asset("eur", "یورو", "EUR", "💶", "تومان", eur_spot, usd_ch, _scale_series(h_usdt, eur_spot) if eur_spot else [], "ارز"),
        _build_asset("aed", "درهم امارات", "AED", "🇦🇪", "تومان", aed_spot, usd_ch, _scale_series(h_usdt, aed_spot) if aed_spot else [], "ارز"),
        _build_asset("gbp", "پوند انگلیس", "GBP", "💷", "تومان", gbp_spot, usd_ch, _scale_series(h_usdt, gbp_spot) if gbp_spot else [], "ارز"),
    ]:
        if item:
            assets.append(item)

    payload = {
        "ok": True,
        "range": rk,
        "updated_ts": int(now),
        "tehran_time": get_tehran_datetime_context(),
        "assets": assets,
    }
    if assets:
        _MARKET_CACHE[rk] = {"ts": now, "data": payload}
    return payload


def fetch_live_iran_prices():
    """Fast parallel real-time Iran Dollar, Gold 18K, Coin, Euro, AED & Crypto summary (cached)."""
    now = time.time()
    if _PRICE_CACHE["val"] and (now - _PRICE_CACHE["ts"] < 120):
        return _PRICE_CACHE["val"]
    try:
        mkt = fetch_market_data("24h")
        assets = mkt.get("assets") or []
        if assets:
            parts = []
            for a in assets[:6]:
                ch = a.get("change_24h", 0.0)
                sign = "+" if ch > 0 else ""
                parts.append(f"{a['name']}: {int(a['price']):,} {a['unit']} ({sign}{ch}%)")
            res_str = " | ".join(parts)
            _PRICE_CACHE["ts"] = now
            _PRICE_CACHE["val"] = res_str
            return res_str
    except Exception as e:
        print("[Geta] Market summary note:", e, flush=True)
    return ""


def get_tehran_datetime_context():
    # Tehran is UTC+3:30
    ts = time.time() + (3 * 3600 + 30 * 60)
    tm = time.gmtime(ts)
    gy, gm, gd = tm.tm_year, tm.tm_mon, tm.tm_mday
    # Gregorian to Jalali (Shamsi) conversion
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + (365 * gy) + ((gy2 + 3) // 4) - ((gy2 + 99) // 100) + ((gy2 + 399) // 400) + gd + g_d_m[gm - 1]
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)

    fa_months = ["", "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
    fa_weekdays = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یکشنبه"]
    wd = fa_weekdays[tm.tm_wday]
    greg_str = time.strftime("%A, %B %d, %Y - %H:%M", tm)
    return f"امروز {wd}، {jd} {fa_months[jm]} {jy} شمسی | برابر با {greg_str} به وقت تهران"


def today_key():
    return time.strftime("%Y-%m-%d")


def hash_password(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 100000).hex()


def get_user_by_token(token):
    if not token:
        return None, None
    users = _read_json(USERS_FILE, {})
    for email, u in users.items():
        if token in (u.get("tokens") or []):
            return email, u
    return None, None


def sanitize_user(email, u):
    tk = today_key()
    usage = (u.get("usage") or {}).get(tk, {})
    plan = u.get("plan", "free")
    return {
        "email": email,
        "username": u.get("username") or email,
        "bale_linked": bool(u.get("bale_uid")),
        "bale_username": u.get("bale_username", ""),
        "name": u.get("name", email.split("@")[0]),
        "plan": plan,
        "allowed_models": PLAN_MODELS.get(plan, PLAN_MODELS["free"]),
        "limits": PLAN_LIMITS.get(plan, PLAN_LIMITS["free"]),
        "usage_today": usage,
        "voice_name": u.get("voice_name", "Charon"),
        "voice_lang": u.get("voice_lang", "fa-IR"),
        "custom_gem": u.get("custom_gem", ""),
        "ambient_anim": u.get("ambient_anim", True),
        "theme": u.get("theme", "dark"),
        "notifications": u.get("notifications", True),
        "avatar_color": u.get("avatar_color", "#1d3557"),
        "avatar_img": u.get("avatar_img", ""),
        "geta_name": u.get("geta_name", "Geta"),
        "geta_avatar": u.get("geta_avatar", {}),
        "memory_notes": u.get("memory_notes", []),
        "notebooks": u.get("notebooks", []),
        "gems": u.get("gems", []),
    }


def check_and_increment_quota(email, bucket):
    users = _read_json(USERS_FILE, {})
    u = users.get(email)
    if not u:
        return False, "User not found"
    plan = u.get("plan", "free")
    if bucket != "images" and bucket not in PLAN_MODELS.get(plan, []):
        return False, f"Model '{bucket}' requires a higher plan."
    limit = PLAN_LIMITS.get(plan, {}).get(bucket)
    tk = today_key()
    usage_map = u.setdefault("usage", {})
    day_u = usage_map.setdefault(tk, {})
    used = int(day_u.get(bucket, 0))
    if limit is not None and used >= limit:
        return False, f"Daily limit reached for {bucket} ({used}/{limit}). Upgrade to Ultra for unlimited access."
    day_u[bucket] = used + 1
    for k in list(usage_map.keys()):
        if k != tk:
            usage_map.pop(k, None)
    _write_json(USERS_FILE, users)
    return True, None



def _msgs_have_images(or_msgs):
    for m in or_msgs:
        c = m.get("content")
        if isinstance(c, list) and any(isinstance(x, dict) and x.get("type") == "image_url" for x in c):
            return True
    return False


def _plain_text_msgs(or_msgs):
    out = []
    for m in or_msgs:
        c = m.get("content")
        if isinstance(c, str):
            out.append({"role": m["role"], "content": c})
        elif isinstance(c, list):
            txt = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text").strip()
            out.append({"role": m["role"], "content": txt or "[image]"})
        else:
            out.append({"role": m["role"], "content": str(c or "")})
    return out



def _stream_openai_compat(provider_name, api_url, api_key, models_list, or_msgs, emit_fn, mode_key="normal", default_temp=0.7, max_tokens=8192, keepalive_fn=None, read_timeout=22):
    """Ultra-fast UTF-8 SSE streamer for TokenRouter, Cerebras, Groq, and Mistral."""
    if not api_key or not models_list or _is_provider_cooled(f"oai_key:{provider_name}"):
        return False
    send_msgs = _plain_text_msgs(or_msgs)
    for mdl in models_list:
        ck = f"oai:{provider_name}:{mdl}"
        if _is_provider_cooled(ck):
            continue
        pending = []
        out_fn = (lambda d: pending.append(d)) if mode_key == "evil" else emit_fn
        got_any = False
        last_ping = time.time()
        body = {
            "model": mdl,
            "messages": send_msgs,
            "temperature": 0.72 if mode_key == "evil" else default_temp,
            "max_tokens": max_tokens,
            "stream": True,
        }
        hdrs = {
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "User-Agent": "Mozilla/5.0",
        }
        try:
            if _HTTP is not None:
                with _HTTP.post(api_url, headers=hdrs, json=body, stream=True, timeout=(4.0, read_timeout)) as resp:
                    if resp.status_code != 200:
                        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                    for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=False):
                        if not raw_line:
                            continue
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line.startswith("data:"):
                            continue
                        jstr = line[5:].strip()
                        if not jstr or jstr == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(jstr)
                            delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                            piece = delta.get("content") or ""
                            if piece:
                                got_any = True
                                out_fn({"delta": piece})
                            elif (delta.get("reasoning_content") or delta.get("reasoning")) and keepalive_fn:
                                now_t = time.time()
                                if now_t - last_ping >= 3.0:
                                    last_ping = now_t
                                    keepalive_fn()
                        except Exception:
                            pass
            else:
                req = urllib.request.Request(api_url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="POST")
                with urllib.request.urlopen(req, timeout=45) as resp:
                    for raw_line in resp:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line.startswith("data:"):
                            continue
                        jstr = line[5:].strip()
                        if not jstr or jstr == "[DONE]":
                            continue
                        try:
                            chunk = json.loads(jstr)
                            piece = (chunk.get("choices") or [{}])[0].get("delta", {}).get("content") or ""
                            if piece:
                                got_any = True
                                out_fn({"delta": piece})
                        except Exception:
                            pass
            if got_any:
                if mode_key == "evil":
                    txt = "".join(x.get("delta", "") for x in pending)
                    if _is_evil_refusal(txt):
                        print(f"[Geta] evil refusal from {provider_name}/{mdl}", flush=True)
                        continue
                    for x in pending:
                        emit_fn(x)
                return True
        except Exception as e:
            es = str(e)
            print(f"[Geta] {provider_name} {mdl} err:", es, flush=True)
            if "401" in es or "403" in es:
                _mark_provider_failed(f"oai_key:{provider_name}", e)
                break
            _mark_provider_failed(ck, e)
    return False

def _stream_nvidia_nim(nv_specs, or_msgs, emit_fn, mode_key="normal", default_temp=0.7, keepalive_fn=None):
    """Unbuffered SSE streaming from NVIDIA NIM with fast failover & reasoning keepalive."""
    if not nv_specs:
        return False
    has_img = _msgs_have_images(or_msgs)
    ordered_specs = sorted(nv_specs, key=lambda s: (0 if (not has_img or s.get("vision")) else 1))

    for sp in ordered_specs:
        mdl = sp["model"]
        if _is_provider_cooled("nv:" + mdl):
            continue
        pref_key = sp.get("key") or ""
        keys_to_try = []
        for k in ([pref_key] + NVIDIA_KEY_POOL):
            if k and k not in keys_to_try and not _is_provider_cooled("nvkey:" + k[:16]):
                keys_to_try.append(k)
        if not keys_to_try:
            keys_to_try = [k for k in ([pref_key] + NVIDIA_KEY_POOL) if k]

        send_msgs = or_msgs if sp.get("vision") else _plain_text_msgs(or_msgs)
        req_body = {
            "model": mdl,
            "messages": send_msgs,
            "max_tokens": sp.get("max_tokens", 4096),
            "stream": True,
        }
        if "temperature" not in (sp.get("extra") or {}):
            req_body["temperature"] = default_temp
        for ek, ev in (sp.get("extra") or {}).items():
            req_body[ek] = ev

        for k_val in keys_to_try[:3]:
            pending = []
            out_fn = (lambda d: pending.append(d)) if mode_key == "evil" else emit_fn
            got_any = False
            last_ping = time.time()
            headers = {
                "Authorization": "Bearer " + k_val,
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "User-Agent": "Mozilla/5.0",
            }
            try:
                if _HTTP is not None:
                    with _HTTP.post(
                        "https://integrate.api.nvidia.com/v1/chat/completions",
                        headers=headers,
                        json=req_body,
                        stream=True,
                        timeout=(6, 32),
                    ) as resp:
                        if resp.status_code != 200:
                            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                        for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=False):
                            if not raw_line:
                                continue
                            line = raw_line.decode("utf-8", errors="ignore").strip()
                            if not line.startswith("data:"):
                                continue
                            jstr = line[5:].strip()
                            if not jstr or jstr == "[DONE]":
                                continue
                            try:
                                chunk = json.loads(jstr)
                                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                                piece = delta.get("content") or ""
                                if piece:
                                    got_any = True
                                    out_fn({"delta": piece})
                                elif (delta.get("reasoning_content") or delta.get("reasoning")) and keepalive_fn:
                                    now_t = time.time()
                                    if now_t - last_ping >= 3.0:
                                        last_ping = now_t
                                        keepalive_fn()
                            except Exception:
                                pass
                else:
                    req = urllib.request.Request(
                        "https://integrate.api.nvidia.com/v1/chat/completions",
                        data=json.dumps(req_body).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=38) as resp:
                        for raw_line in resp:
                            line = raw_line.decode("utf-8", errors="ignore").strip()
                            if not line or not line.startswith("data:"):
                                continue
                            jstr = line[5:].strip()
                            if not jstr or jstr == "[DONE]":
                                continue
                            try:
                                chunk = json.loads(jstr)
                                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                                piece = delta.get("content") or ""
                                if piece:
                                    got_any = True
                                    out_fn({"delta": piece})
                            except Exception:
                                pass

                if got_any:
                    if mode_key == "evil":
                        txt = "".join(x.get("delta", "") for x in pending)
                        if _is_evil_refusal(txt):
                            print(f"[Geta] evil refusal from NVIDIA {mdl}", flush=True)
                            break
                        for x in pending:
                            emit_fn(x)
                    return True
            except Exception as e:
                es = str(e)
                print(f"[Geta] NVIDIA {mdl} err:", es, flush=True)
                if "404" in es:
                    _mark_provider_failed("nv:" + mdl, e)
                    break
                if "401" in es or "403" in es or "429" in es:
                    _mark_provider_failed("nvkey:" + k_val[:16], e)
                    continue
                # On read/connect timeout, cool down this model briefly (20s) and immediately move to next model/provider!
                _mark_provider_failed("nv:" + mdl, e)
                break
    return False


# ---------- PODCAST STUDIO: NOTEBOOK SOURCES -> GETA SCRIPT -> MP3 / WAV ----------
PODCAST_DIR = os.path.join(DATA_DIR, "podcasts")
os.makedirs(PODCAST_DIR, exist_ok=True)
_PODCAST_JOBS = {}
_PODCAST_LOCK = threading.Lock()
PODCAST_VOICES = {"Charon", "Fenrir", "Aoede", "Kore", "Puck", "Zephyr", "Leda", "Orus"}
PODCAST_TEXT_MODELS = ["gemini-3-flash-preview", "gemini-3.1-flash-lite-preview", "gemini-3.1-flash-lite", "gemini-flash-latest"]
PODCAST_TTS_MODEL = "gemini-2.5-flash-preview-tts"
PODCAST_STYLES = {
    "friendly": "گفتگوی دوستانه و صمیمی، مثل یک پادکست گرم و سرگرم‌کننده",
    "educational": "آموزشی، شفاف و قدم‌به‌قدم با مثال‌های ساده",
    "story": "داستانی، جذاب و روایت‌گرانه",
    "analysis": "تحلیلی، عمیق و حرفه‌ای",
}
_PODCAST_SAFETY = [
    {"category": c, "threshold": "BLOCK_NONE"}
    for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
              "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
]
_PODCAST_HARAKAT_RE = re.compile(r"[\u064B-\u065F\u0670]")
_PODCAST_LETTER_RE = re.compile(r"[\u0621-\u063A\u0641-\u064A\u0671-\u06D3\u06FA-\u06FF]")


def _podcast_set(jid, **kw):
    with _PODCAST_LOCK:
        _PODCAST_JOBS.setdefault(jid, {}).update(kw)


def _podcast_source_text(email, book_ids, max_chars=22000):
    out = []
    for bid in book_ids:
        b = get_user_book(email, bid)
        if not b:
            continue
        pages = b.get("pages") or {}
        parts = [f"### منبع: {b.get('title', 'بدون عنوان')}"]
        for k in sorted(pages.keys(), key=lambda x: int(x) if str(x).isdigit() else 999999):
            parts.append(str(pages[k]))
        out.append("\n".join(parts))
        if sum(len(x) for x in out) >= max_chars:
            break
    return "\n\n".join(out)[:max_chars]


def _podcast_harakat_ratio(text):
    letters = len(_PODCAST_LETTER_RE.findall(text or ""))
    if letters < 40:
        return 1.0
    return len(_PODCAST_HARAKAT_RE.findall(text)) / letters


def _podcast_clean_script(text, keep_speakers=False):
    t = re.sub(r"[*_`#>]+", "", text or "")
    if not keep_speakers:
        t = re.sub(r"\([^)]*\)", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _podcast_gemini_text(system_text, user_text, models, temperature=0.8, max_tokens=6000):
    keys = GEMINI_KEYS or ([GEMINI_KEY] if GEMINI_KEY else [])
    for gm in models:
        for g_key in keys:
            try:
                payload = {
                    "systemInstruction": {"parts": [{"text": system_text}]},
                    "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                    "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
                    "safetySettings": _PODCAST_SAFETY,
                }
                hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
                url = _gemini_endpoint_urls(gm, "generateContent", sse=False, api_key=g_key)[0]
                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
                with urllib.request.urlopen(req, timeout=20) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                parts = (d.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                if txt:
                    return txt
            except Exception as e:
                print(f"[Geta Podcast] script {gm} err:", e, flush=True)
                if "404" in str(e):
                    break
    # Groq fallback if Gemini text fails
    if GROQ_KEY and _HTTP is not None:
        try:
            r = _HTTP.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"},
                json={"model": "openai/gpt-oss-120b", "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}], "max_tokens": max_tokens},
                timeout=25,
            )
            if r.status_code == 200:
                txt = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content", "").strip()
                if txt:
                    return txt
        except Exception as e:
            print("[Geta Podcast] groq fallback err:", e, flush=True)
    # OpenRouter fallback
    or_key = os.environ.get("OPENROUTER_KEY", "")
    if or_key and _HTTP is not None:
        try:
            r = _HTTP.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {or_key}", "Content-Type": "application/json"},
                json={"model": "google/gemini-2.5-flash", "messages": [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}], "max_tokens": max_tokens},
                timeout=25,
            )
            if r.status_code == 200:
                txt = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content", "").strip()
                if txt:
                    return txt
        except Exception as e:
            print("[Geta Podcast] openrouter fallback err:", e, flush=True)
    raise RuntimeError("تولید سناریوی پادکست ناموفق بود.")


def _podcast_chunks(text, max_len=550):
    sents = re.split(r"(?<=[\.\!\?؟…])\s+|\n+", text)
    chunks, cur = [], ""
    for s in sents:
        s = s.strip()
        if not s:
            continue
        while len(s) > max_len:
            cut = s.rfind(" ", 0, max_len)
            cut = cut if cut > 100 else max_len
            piece, s = s[:cut].strip(), s[cut:].strip()
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(piece)
        if len(cur) + len(s) + 1 > max_len:
            if cur:
                chunks.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        chunks.append(cur)
    return chunks


def _podcast_tts_pcm(chunk, voice, emotion_hint=""):
    spoken = re.sub(r"گتا(?![\u064B-\u065F])", "گِتا", chunk)
    cue = f"Speak with {emotion_hint}, natural human Persian pacing and real emotion. " if emotion_hint else "Speak with natural, expressive human Persian pacing and real emotion. "
    prompt = f"{cue}Read aloud verbatim:\n\n{spoken}"
    last_err = "no key"
    keys = GEMINI_KEYS or ([GEMINI_KEY] if GEMINI_KEY else [])
    # Rotate key order slightly based on voice so parallel speakers hit different keys cleanly
    start_idx = sum(ord(c) for c in (voice or "")) % max(1, len(keys))
    ordered_keys = keys[start_idx:] + keys[:start_idx]
    for g_key in ordered_keys[:2]:
        try:
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
                },
            }
            hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
            url = _gemini_endpoint_urls(PODCAST_TTS_MODEL, "generateContent", sse=False, api_key=g_key)[0]
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
            with urllib.request.urlopen(req, timeout=45) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            parts = (d.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
            for pt in parts:
                in_d = pt.get("inlineData") or {}
                if in_d.get("data"):
                    raw = base64.b64decode(in_d["data"])
                    m_rate = re.search(r"rate=(\d+)", (in_d.get("mimeType") or "").lower())
                    sr = int(m_rate.group(1)) if m_rate else 24000
                    return raw, sr
            last_err = "no audio in response"
        except Exception as e:
            last_err = str(e)[:180]
            print("[Geta Podcast] tts err:", last_err, flush=True)
    raise RuntimeError(f"Gemini TTS failed: {last_err}")


def _podcast_multi_tts_pcm(turns, key_idx=0):
    """Synthesize an entire Female (Aoede) + Male (Charon) conversation in ONE Gemini API call (zero 429 rate-limit)."""
    lines = ["TTS the following conversation in natural, expressive Persian with real human emotion:"]
    for sp_v, sp_t in turns:
        tag = "Aoede" if sp_v in ("Aoede", "Kore", "Zephyr", "Leda") else "Charon"
        spoken_t = re.sub(r"گتا(?![\u064B-\u065F])", "گِتا", sp_t)
        lines.append(f"{tag}: {spoken_t}")
    prompt = "\n".join(lines)
    keys = GEMINI_KEYS or ([GEMINI_KEY] if GEMINI_KEY else [])
    ordered = keys[key_idx % max(1, len(keys)):] + keys[:key_idx % max(1, len(keys))]
    last_err = "no key"
    for g_key in ordered:
        try:
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "multiSpeakerVoiceConfig": {
                            "speakerVoiceConfigs": [
                                {"speaker": "Aoede", "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Aoede"}}},
                                {"speaker": "Charon", "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}},
                            ]
                        }
                    },
                },
            }
            hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
            url = _gemini_endpoint_urls(PODCAST_TTS_MODEL, "generateContent", sse=False, api_key=g_key)[0]
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
            with urllib.request.urlopen(req, timeout=50) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            parts = (d.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
            for pt in parts:
                in_d = pt.get("inlineData") or {}
                if in_d.get("data"):
                    raw = base64.b64decode(in_d["data"])
                    m_rate = re.search(r"rate=(\d+)", (in_d.get("mimeType") or "").lower())
                    sr = int(m_rate.group(1)) if m_rate else 24000
                    return raw, sr
            last_err = "no audio in response"
        except Exception as e:
            last_err = str(e)[:180]
            print("[Geta Podcast] multi-tts err:", last_err, flush=True)
    raise RuntimeError(f"Gemini Multi-TTS failed: {last_err}")


def _podcast_google_tts_mp3(script_text, voice="Charon", speaker_turns=None):
    """Emergency fallback MP3 via Edge Neural TTS (alternates Female/Male when speaker_turns provided)."""
    import asyncio
    import edge_tts

    async def _synth_turns(items):
        buf = bytearray()
        for sp_v, sp_t in items:
            clean_t = _PODCAST_HARAKAT_RE.sub("", sp_t or "").strip()
            if not clean_t:
                continue
            ev = "fa-IR-DilaraNeural" if sp_v in ("Aoede", "Kore", "Zephyr", "Leda") else "fa-IR-FaridNeural"
            comm = edge_tts.Communicate(clean_t, ev)
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
        return bytes(buf)

    items = speaker_turns if speaker_turns else [(voice, _PODCAST_HARAKAT_RE.sub("", script_text or "").strip())]
    loop = asyncio.new_event_loop()
    try:
        mp3_bytes = loop.run_until_complete(_synth_turns(items))
    finally:
        loop.close()
    if mp3_bytes and len(mp3_bytes) > 1000:
        return mp3_bytes, "mp3"
    raise RuntimeError("سرویس صوتی پادکست در دسترس نبود.")


def _podcast_encode(pcm, sr):
    try:
        import lameenc
        enc = lameenc.Encoder()
        enc.set_bit_rate(64)
        enc.set_in_sample_rate(sr)
        enc.set_channels(1)
        enc.set_quality(2)
        return enc.encode(pcm) + enc.flush(), "mp3"
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(sr), "-ac", "1",
             "-i", "pipe:0", "-b:a", "128k", "-f", "mp3", "pipe:1"],
            input=pcm, capture_output=True, timeout=180,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout, "mp3"
    except Exception:
        pass
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return buf.getvalue(), "wav"


def _podcast_prune():
    try:
        files = sorted([os.path.join(PODCAST_DIR, x) for x in os.listdir(PODCAST_DIR)], key=os.path.getmtime)
        for old_f in files[:-30]:
            try:
                os.remove(old_f)
            except Exception:
                pass
    except Exception:
        pass


def _run_podcast_job(jid, email, p):
    try:
        _podcast_set(jid, stage="script", progress=5)
        source = _podcast_source_text(email, p["book_ids"]) if p["book_ids"] else ""
        if not source and not p["topic"]:
            raise RuntimeError("منبع معتبری پیدا نشد.")
        minutes = p["minutes"]
        # پادکست‌های فارسی معمولاً حدود ۱۳۵ تا ۱۵۰ کلمه در دقیقه هستند. برای اطمینان از زمان کافی، عدد را بالا می‌بریم.
        target_words = minutes * 155
        style = PODCAST_STYLES.get(p["style"], PODCAST_STYLES["friendly"])

        topic_l = (p["topic"] or "")
        is_multi_voice = bool(re.search(
            r"(مناظره|مشاجره|مصاحبه|گفت[\s\u200c]*و[\s\u200c]*گو|دیالوگ|داستان|چند\s*(?:صدا|ک?اراکتر|نفر|وجه)|زن\s*و\s*مرد|مرد\s*و\s*زن|دونفره|دو\s*نفره|چالش|مخالفت|موافق|شخصیت|ک?اراکتر|interview|debate|story|dialogue|multi)",
            topic_l + " " + p.get("style", ""),
            re.I,
        )) or p.get("style") in ("story", "analysis")

        if is_multi_voice:
            # افزایش تعداد نوبت‌ها برای پادکست‌های طولانی‌تر تا خسته‌کننده نشود
            max_turns = max(8, minutes * 5)
            system = (
                "تو «گتا» هستی؛ کارگردان و نویسنده‌ی حرفه‌ای پادکست‌های گفتگومحور، مناظره و داستانی به زبان فارسی.\n"
                "این پادکست **دوصدا/چندصدا (زن و مرد)** با احساسات واقعی است. هر خط حتماً باید با یکی از این برچسب‌ها شروع شود:\n"
                "- [Aoede]: گوینده یا کاراکتر زن (پرانرژی، احساسی، دقیق)\n"
                "- [Charon]: گوینده یا کاراکتر مرد (گرم، مسلط، کاریزماتیک)\n"
                "- [Fenrir]: کاراکتر مرد دوم (در صورت نیاز به نفر سوم)\n"
                "- [Kore]: کاراکتر زن دوم (در صورت نیاز به نفر چهارم)\n\n"
                "قوانین اجباری:\n"
                "1. هر خط گفتگو را دقیقاً با [Aoede]: یا [Charon]: (و در صورت نیاز [Fenrir]: / [Kore]:) شروع کن تا صدای زن و مرد جدا پخش شود!\n"
                f"2. حتماً حدود {max_turns} نوبت گفتگو بنویس و کل متن حداقل {target_words} کلمه باشد تا زمان پادکست دقیقاً به {minutes} دقیقه برسد. "
                "اگر متن کوتاه باشد، پادکست زود تمام می‌شود و کاربر ناراضی خواهد بود؛ پس مفصل و با جزئیات بنویس.\n"
                "3. لحن کاملاً طبیعی، انسانی و پراحساس باشد (تعجب، هیجان، مکث، پرسش‌وپاسخ واقعی).\n"
                "4. هیچ خطی بدون برچسب [Voice]: ننویس."
            )
        else:
            system = (
                "تو «گتا» هستی؛ یک نویسنده‌ی پادکست حرفه‌ای، خلاق و باهوش به زبان فارسی.\n"
                "وظیفه: از روی منابعی که کاربر داده (و موضوع) یک سناریوی پادکست کاملاً طبیعی، گرم و گفتاری بنویس.\n"
                "قوانین:\n"
                "1. فقط متن گفتاری خالص بنویس: بدون عنوان، بدون مارک‌داون، بدون ایموجی و بدون پرانتز.\n"
                f"2. لحن و سبک: {style} — با حس‌و‌حال انسانی و مکث‌های طبیعی.\n"
                f"3. طول: حتماً حداقل {target_words} کلمه بنویس تا زمانش دقیقاً {minutes} دقیقه شود. جزئیات و مثال‌های زیاد بزن تا متن طولانی و کامل باشد.\n"
                "4. مقدمه‌ی گرم، بخش‌های منظم، و جمع‌بندی کوتاه با خداحافظی."
            )

        user = f"موضوع: {p['topic'] or '(بر اساس منابع)'}\n\n{source or ''}\n\nحالا سناریوی پادکست را بنویس."
        script = _podcast_clean_script(_podcast_gemini_text(system, user, PODCAST_TEXT_MODELS), keep_speakers=is_multi_voice)
        if not script:
            raise RuntimeError("سناریو خالی بود.")

        # Parse multi-speaker turns cleanly (supports [Aoede]: / [Charon]: / Name: / alternating fallback)
        speaker_turns = []
        if is_multi_voice:
            alt_voices = ["Aoede", "Charon"]
            alt_idx = 0
            name_voice_map = {}
            for raw_line in script.splitlines():
                ln = raw_line.strip()
                if not ln:
                    continue
                m_sp = re.match(r"^\s*\[(Charon|Aoede|Fenrir|Kore|Puck|Zephyr|Leda|Orus)\]\s*[:：]\s*(.+)$", ln, re.I)
                if m_sp:
                    sp_v = m_sp.group(1).capitalize()
                    sp_t = m_sp.group(2).strip()
                else:
                    m_named = re.match(r"^\s*([^\s:：]{2,20})\s*[:：]\s*(.+)$", ln)
                    if m_named:
                        sp_name = m_named.group(1).strip()
                        sp_t = m_named.group(2).strip()
                        if sp_name not in name_voice_map:
                            name_voice_map[sp_name] = alt_voices[len(name_voice_map) % len(alt_voices)]
                        sp_v = name_voice_map[sp_name]
                    else:
                        sp_v = alt_voices[alt_idx % len(alt_voices)]
                        sp_t = ln
                        alt_idx += 1
                if sp_t:
                    speaker_turns.append((sp_v, sp_t))

        if speaker_turns:
            synth_items = speaker_turns
        else:
            synth_items = [(p["voice"], ch) for ch in _podcast_chunks(script, max_len=700)]

        _podcast_set(jid, stage="voice", progress=20, total_chunks=len(synth_items), done_chunks=0)
        pcm_parts, sr_final = [], 24000
        gemini_ok = True
        try:
            if speaker_turns:
                # تقسیم به حداکثر ۴ بلوک متعادل و اجرای همزمان کنترل‌شده روی کلیدهای موجود (بدون خطای 429)
                from concurrent.futures import ThreadPoolExecutor
                block_size = max(4, (len(speaker_turns) + 3) // 4)
                blocks = [speaker_turns[i : i + block_size] for i in range(0, len(speaker_turns), block_size)]

                def _synth_block(idx_and_block):
                    idx, b = idx_and_block
                    try:
                        return _podcast_multi_tts_pcm(b, key_idx=idx)
                    except Exception:
                        return _podcast_multi_tts_pcm(b, key_idx=idx + 1)

                max_w = max(1, min(len(GEMINI_KEYS) or 1, 2, len(blocks)))
                with ThreadPoolExecutor(max_workers=max_w) as ex:
                    results = list(ex.map(_synth_block, list(enumerate(blocks))))
                for raw, sr in results:
                    pcm_parts.append(raw)
                    sr_final = sr or sr_final
            else:
                # تک‌نفره: ارسال بلوک‌های بزرگتر برای حفظ پیوستگی لحن
                single_chunks = _podcast_chunks(script, max_len=1800)
                results = list(_BG_POOL.map(lambda c_idx: _podcast_tts_pcm(c_idx[1], p["voice"], emotion_hint="warm engaging storytelling"), list(enumerate(single_chunks))))
                for raw, sr in results:
                    pcm_parts.append(raw)
                    sr_final = sr or sr_final
        except Exception as gem_tts_err:
            print("[Geta Podcast] Falling back to Edge Neural MP3 TTS:", gem_tts_err, flush=True)
            gemini_ok = False

        _podcast_set(jid, stage="encode", progress=95)
        if gemini_ok and pcm_parts:
            pause = b"\x00\x00" * int(sr_final * 0.25)
            pcm = pause.join(pcm_parts)
            audio, ext = _podcast_encode(pcm, sr_final)
            dur = round(len(pcm) / (2 * sr_final))
        else:
            audio, ext = _podcast_google_tts_mp3(script, p["voice"], speaker_turns=speaker_turns)
            dur = max(10, len(script.split()) // 2)

        if os.environ.get("VERCEL"):
            mime = "audio/mpeg" if ext == "mp3" else "audio/wav"
            tg_fid = _TG_DB.upload_media_file(audio, f"podcast_{jid}.{ext}", mime, DATA_DIR) if _TG_DB is not None else ""
            if tg_fid:
                out_url = f"/api/tg_media/{tg_fid}.{ext}"
            else:
                out_url = f"data:{mime};base64," + base64.b64encode(audio).decode("ascii")
        else:
            fname = f"podcast_{int(time.time())}_{secrets.token_hex(8)}.{ext}"
            with open(os.path.join(PODCAST_DIR, fname), "wb") as f:
                f.write(audio)
            _podcast_prune()
            out_url = f"/api/podcast_audio/{fname}"

        _podcast_set(
            jid, status="done", stage="done", progress=100,
            url=out_url, ext=ext, script=script, duration_sec=dur,
        )
    except Exception as e:
        print("[Geta Podcast] job failed:", e, flush=True)
        _podcast_set(jid, status="error", stage="error", error=str(e)[:300])


class GetaHandler(BaseHTTPRequestHandler):
    timeout = 120
    def _token(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()
        return ""

    def _read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            html_file = os.path.join(PUBLIC_DIR, "index.html")
            try:
                with open(html_file, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if path.startswith("/assets/"):
            rel = path[len("/assets/"):]
            fpath = os.path.normpath(os.path.join(PUBLIC_DIR, "assets", rel))
            assets_root = os.path.normpath(os.path.join(PUBLIC_DIR, "assets"))
            if not fpath.startswith(assets_root + os.sep) or not os.path.isfile(fpath):
                return self._send_json(404, {"ok": False, "error": "Asset not found"})
            ext = fpath.rsplit(".", 1)[-1].lower()
            ctype = {"woff2": "font/woff2", "woff": "font/woff", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "png": "image/png", "webp": "image/webp", "svg": "image/svg+xml",
                     "css": "text/css", "js": "text/javascript"}.get(ext, "application/octet-stream")
            try:
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if path.startswith("/api/media/"):
            fname = os.path.basename(path[len("/api/media/"):])
            fpath = os.path.join(MEDIA_DIR, fname)
            if not fname or not os.path.exists(fpath):
                return self._send_json(404, {"ok": False, "error": "Media not found"})
            ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else "png"
            ctype = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
            try:
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if path == "/api/health":
            return self._send_json(200, {"ok": True, "service": "Geta Ultra Cloud v74", "tg_db": bool(_TG_DB and _TG_DB.get_db_chat_id(DATA_DIR))})

        if path == "/api/sync/status" and _TG_DB is not None:
            return self._send_json(200, {
                "ok": True,
                "db_chat_id": _TG_DB.get_db_chat_id(DATA_DIR),
                "env": "vercel" if os.environ.get("VERCEL") else "katabump",
            })

        if path == "/api/sync/now" and _TG_DB is not None:
            pulled = _TG_DB.pull_latest_snapshot(DATA_DIR, force=True)
            pushed = _TG_DB.push_snapshot(DATA_DIR, source=("vercel" if os.environ.get("VERCEL") else "katabump"), reason="manual_api")
            return self._send_json(200, {"ok": True, "pull": pulled, "push": pushed})

        if path == "/api/cron/renew-remind" and _TG_DB is not None:
            res = _TG_DB.check_and_send_renew_reminder(DATA_DIR)
            return self._send_json(200, res)

        if path == "/api/tg/realgetabot":
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            if "action=set_webhook" in qs:
                try:
                    from telegram_bot.tg import call as _tg_bot_call
                    host = self.headers.get("Host") or "ai-geta.vercel.app"
                    wh_url = f"https://{host}/api/tg/realgetabot"
                    r = _tg_bot_call("setWebhook", url=wh_url, allowed_updates=["message", "edited_message", "callback_query"])
                    return self._send_json(200, {"ok": bool((r or {}).get("ok")), "webhook": wh_url, "telegram": r})
                except Exception as e:
                    return self._send_json(500, {"ok": False, "error": str(e)})
            return self._send_json(200, {"ok": True, "bot": "@realgetabot", "env": "vercel" if os.environ.get("VERCEL") else "katabump"})

        if path == "/api/code/version":
            h = hashlib.sha256()
            for rel in ("app.py", "main.py", "tg_db.py", "public/index.html"):
                fp = os.path.join(BASE_DIR, rel)
                if os.path.isfile(fp):
                    h.update(open(fp, "rb").read())
            return self._send_json(200, {"ok": True, "version": h.hexdigest()[:16]})

        if path == "/api/code/bundle":
            import io, zipfile
            buf = io.BytesIO()
            include_files = ["app.py", "main.py", "tg_db.py", "requirements.txt", "public/index.html"]
            for sub in ("bale_bot", "telegram_bot"):
                sub_dir = os.path.join(BASE_DIR, sub)
                if os.path.isdir(sub_dir):
                    for fn in sorted(os.listdir(sub_dir)):
                        if fn.endswith(".py"):
                            include_files.append(f"{sub}/{fn}")
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for rel in include_files:
                    fp = os.path.join(BASE_DIR, rel)
                    if os.path.isfile(fp):
                        zf.write(fp, arcname=rel)
            raw = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="geta_vercel_code.zip"')
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(raw)
            return

        if os.environ.get("VERCEL") and path.startswith("/api/") and _TG_DB is not None and path not in ("/api/market",):
            try:
                _TG_DB.ensure_fresh_local_db(DATA_DIR)
            except Exception:
                pass

        if path == "/api/podcast":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            m_jid = re.search(r"job_id=([a-zA-Z0-9_.-]+)", qs)
            jid = m_jid.group(1) if m_jid else ""
            with _PODCAST_LOCK:
                job = dict(_PODCAST_JOBS.get(jid) or {})
            if not jid or not job or job.get("email") != email:
                return self._send_json(404, {"ok": False, "error": "Job not found"})
            job.pop("email", None)
            return self._send_json(200, {"ok": True, "job": job})

        if path.startswith("/api/tg_media/") and _TG_DB is not None:
            raw_part = os.path.basename(path[len("/api/tg_media/"):])
            fid = raw_part.rsplit(".", 1)[0] if "." in raw_part else raw_part
            ext = raw_part.rsplit(".", 1)[1].lower() if "." in raw_part else "mp3"
            if not fid:
                return self._send_json(404, {"ok": False, "error": "Missing file_id"})
            try:
                data = _TG_DB.download_media_file(fid)
                ct = "audio/mpeg" if ext == "mp3" else ("audio/wav" if ext == "wav" else ("image/png" if ext == "png" else "image/jpeg"))
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json(404, {"ok": False, "error": str(e)})
            return

        if path.startswith("/api/podcast_audio/"):
            fname = os.path.basename(path[len("/api/podcast_audio/"):])
            fpath = os.path.join(PODCAST_DIR, fname)
            if not re.fullmatch(r"podcast_\d+_[0-9a-f]{16}\.(mp3|wav)", fname) or not os.path.exists(fpath):
                return self._send_json(404, {"ok": False, "error": "Audio not found"})
            try:
                with open(fpath, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg" if fname.endswith(".mp3") else "audio/wav")
                self.send_header("Cache-Control", "private, max-age=3600")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e)})
            return

        if path == "/api/market":
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            m_r = re.search(r"range=(24h|7d|30d)", qs)
            rk = m_r.group(1) if m_r else "7d"
            try:
                return self._send_json(200, fetch_market_data(rk))
            except Exception as e:
                return self._send_json(500, {"ok": False, "error": str(e)})

        if path == "/api/auth/bale/status":
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            m_req = re.search(r"req_id=([a-zA-Z0-9_-]+)", qs)
            req_id = m_req.group(1) if m_req else ""
            codes = _read_json(VERIFY_FILE, {})
            rec = codes.get(req_id)
            if not rec:
                return self._send_json(200, {"ok": True, "status": "expired"})
            if rec.get("used"):
                return self._send_json(200, {"ok": True, "status": "used"})
            if time.time() > rec.get("expires_at", 0):
                return self._send_json(200, {"ok": True, "status": "expired"})
            if rec.get("verified"):
                return self._send_json(200, {
                    "ok": True,
                    "status": "verified",
                    "bale_name": rec.get("bale_name", ""),
                    "bale_username": rec.get("bale_username", ""),
                })
            return self._send_json(200, {"ok": True, "status": "pending"})

        if path == "/api/auth/me":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            return self._send_json(200, {"ok": True, "user": sanitize_user(email, u)})

        if path == "/api/sessions":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            all_chats = _read_json(SESSIONS_FILE, {})
            return self._send_json(200, {"ok": True, "sessions": all_chats.get(email, [])})

        if path == "/api/books":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            return self._send_json(200, {"ok": True, "books": list_user_books(email)})

        if path == "/api/chat/job":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            m_jid = re.search(r"job_id=([a-zA-Z0-9_.-]+)", qs)
            jid = m_jid.group(1) if m_jid else ""
            if not jid:
                return self._send_json(400, {"ok": False, "error": "Missing job_id"})
            rec = _CHAT_JOBS.get(jid)
            if rec is None:
                saved = _read_json(CHAT_JOBS_FILE, {})
                rec = saved.get(jid)
            if not rec or rec.get("email") != email:
                return self._send_json(404, {"ok": False, "error": "Job not found"})
            return self._send_json(200, {
                "ok": True,
                "job_id": jid,
                "chat_id": rec.get("chat_id", ""),
                "status": rec.get("status", "running"),
                "text": rec.get("text", ""),
                "market_chart": rec.get("market_chart"),
                "error": rec.get("error", ""),
            })

        if path.startswith("/api/v2/") and _V2_BACKEND is not None:
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            res = _V2_BACKEND.handle_get(path, email, email, u.get("name", "User"), u.get("plan", "free"))
            if res is not None:
                return self._send_json(res[0], res[1])

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            body = self._read_body()
        except Exception:
            return self._send_json(400, {"ok": False, "error": "Invalid JSON"})

        if path == "/api/insta-bot":
            secret = os.environ.get("GETA_BOT_SECRET", "")
            given = self.headers.get("x-geta-secret", "") or self.headers.get("Authorization", "").replace("Bearer ", "", 1)
            if not secret or not hmac.compare_digest(given.strip(), secret):
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            msg = str(body.get("message") or body.get("text") or "").strip()[:2000]
            if not msg:
                return self._send_json(400, {"ok": False, "error": "message required"})
            tone = str(body.get("tone") or "فارسی صمیمی و محاوره‌ای، دوستانه و طبیعی؛ نه خشک، نه رباتی")[:300]
            extra = "\n".join(str(body.get(k) or "")[:6000] for k in ("prompt", "knowledge", "contentKnowledge", "instruction") if body.get(k))
            system = ("تو گتا هستی، دستیار هوش مصنوعی این پیج اینستاگرام. به کامنت یا دایرکت کاربر جواب بده. "
                      f"لحن: {tone}. کوتاه، خودمونی و مفید جواب بده. بر اساس اطلاعات دقیق پیج جواب بده؛ "
                      "اگر اطلاعات نبود حدس نزن و صادقانه بگو. فقط متن جواب را بنویس.\n" + extra)
            try:
                reply = _podcast_gemini_text(system, msg, ["gemini-flash-lite-latest", "gemini-3-flash-preview"], temperature=0.6, max_tokens=500)
                return self._send_json(200, {"ok": True, "reply": reply.strip()})
            except Exception as e:
                print("[Geta insta-bot] err:", e, flush=True)
                return self._send_json(502, {"ok": False, "error": "Geta AI unavailable"})

        if path in ("/api/tg/webhook", "/api/tg_webhook") and _TG_DB is not None:
            res = _TG_DB.handle_telegram_update(body, DATA_DIR)
            return self._send_json(200, res)

        if path == "/api/tg/realgetabot":
            try:
                from telegram_bot import geta_bot as _tg_real
                _tg_real.process_webhook_update(body)
                return self._send_json(200, {"ok": True})
            except Exception as e:
                print("[Geta] realgetabot webhook err:", e, flush=True)
                return self._send_json(200, {"ok": False, "error": str(e)})

        if os.environ.get("VERCEL") and path.startswith("/api/") and _TG_DB is not None:
            try:
                _TG_DB.ensure_fresh_local_db(DATA_DIR)
            except Exception:
                pass

        # ---------- AUTH: LOGIN WITH USERNAME OR EMAIL + PASSWORD ----------
        if path == "/api/auth/login":
            ident = (body.get("username") or body.get("email") or "").strip().lower()
            password = body.get("password") or ""
            users = _read_json(USERS_FILE, {})
            acc_key = ident if ident in users else None
            if not acc_key:
                for k, cand in users.items():
                    if (cand.get("username") or "").strip().lower() == ident:
                        acc_key = k
                        break
            u = users.get(acc_key) if acc_key else None
            if not u:
                return self._send_json(401, {"ok": False, "error": "Account not found. Please verify via Bale Bot to create an account."})
            salt = u.get("salt") or ""
            pw_hash = u.get("password_hash") or ""
            if not pw_hash or not hmac.compare_digest(hash_password(password, salt), pw_hash):
                return self._send_json(401, {"ok": False, "error": "Incorrect username or password."})
            token = secrets.token_hex(24)
            u.setdefault("tokens", []).append(token)
            u["tokens"] = u["tokens"][-25:]
            users[acc_key] = u
            _write_json(USERS_FILE, users)
            return self._send_json(200, {"ok": True, "token": token, "user": sanitize_user(acc_key, u)})

        # ---------- AUTH: BALE VERIFICATION STEP 1 (GENERATE 6-DIGIT CODE) ----------
        if path == "/api/auth/bale/request":
            codes = _read_json(VERIFY_FILE, {})
            now = time.time()
            for k in list(codes.keys()):
                if now > codes[k].get("expires_at", 0) or codes[k].get("used"):
                    codes.pop(k, None)
            existing_codes = {v.get("code") for v in codes.values()}
            code = str(random.randint(100000, 999999))
            while code in existing_codes:
                code = str(random.randint(100000, 999999))
            req_id = secrets.token_hex(12)
            codes[req_id] = {
                "code": code,
                "created_at": int(now),
                "expires_at": int(now + 600),
                "verified": False,
                "used": False,
            }
            _write_json(VERIFY_FILE, codes)
            return self._send_json(200, {"ok": True, "req_id": req_id, "code": code, "expires_in": 600})

        # ---------- AUTH: BALE VERIFICATION STEP 2 (CREATE USERNAME + PASSWORD AFTER BALE VERIFY) ----------
        if path == "/api/auth/bale/complete":
            req_id = (body.get("req_id") or "").strip()
            username = (body.get("username") or "").strip().lower()
            name = (body.get("name") or "").strip()
            password = body.get("password") or ""
            referral = (body.get("referral") or "").strip()

            if not re.match(r"^[a-z0-9._@-]{3,40}$", username):
                return self._send_json(400, {"ok": False, "error": "Username must be 3-40 English letters, numbers, or . _ - @"})
            if len(password) < 4:
                return self._send_json(400, {"ok": False, "error": "Password must be at least 4 characters."})

            codes = _read_json(VERIFY_FILE, {})
            rec = codes.get(req_id)
            if not rec or not rec.get("verified") or rec.get("used") or time.time() > rec.get("expires_at", 0):
                return self._send_json(400, {"ok": False, "error": "Bale verification expired or not completed yet."})

            bale_uid = str(rec.get("bale_uid") or "")
            users = _read_json(USERS_FILE, {})
            if username in users or any((u_.get("username") or "").lower() == username for u_ in users.values()):
                return self._send_json(409, {"ok": False, "error": "This username is already taken. Choose another one."})

            linked_count = sum(1 for u_ in users.values() if str(u_.get("bale_uid", "")) == bale_uid)
            if linked_count >= MAX_ACCOUNTS_PER_BALE:
                return self._send_json(403, {"ok": False, "error": f"You already reached the max limit of {MAX_ACCOUNTS_PER_BALE} accounts on this Bale account. Delete one in the Bale bot first."})

            salt = secrets.token_hex(12)
            pw_hash = hash_password(password, salt)
            plan = "free"
            if referral == ULTRA_CODE:
                plan = "ultra"
            elif referral == PRO_CODE:
                plan = "pro"

            token = secrets.token_hex(24)
            u = {
                "username": username,
                "name": name or rec.get("bale_name") or username,
                "bale_uid": bale_uid,
                "bale_username": rec.get("bale_username", ""),
                "plan": plan,
                "salt": salt,
                "password_hash": pw_hash,
                "created_at": int(time.time()),
                "tokens": [token],
                "usage": {},
                "voice_name": "Charon",
                "voice_lang": "fa-IR",
                "custom_gem": "",
                "ambient_anim": True,
                "theme": "dark",
                "notifications": True,
                "avatar_color": "#1d3557",
                "avatar_img": "",
                "notebooks": [],
                "gems": [],
            }
            users[username] = u
            _write_json(USERS_FILE, users)
            rec["used"] = True
            codes[req_id] = rec
            _write_json(VERIFY_FILE, codes)
            return self._send_json(200, {"ok": True, "token": token, "user": sanitize_user(username, u)})

        # ---------- AUTH: DIRECT SIGN UP (STRICT UNIQUE EMAIL) ----------
        if path == "/api/auth/register":
            email = (body.get("email") or "").strip().lower()
            name = (body.get("name") or "").strip()
            password = body.get("password") or ""
            referral = (body.get("referral") or "").strip()

            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                return self._send_json(400, {"ok": False, "error": "Please enter a valid email address."})
            if len(password) < 4:
                return self._send_json(400, {"ok": False, "error": "Password must be at least 4 characters."})

            users = _read_json(USERS_FILE, {})
            if email in users:
                return self._send_json(409, {"ok": False, "error": "This email is already registered! Please sign in instead."})

            salt = secrets.token_hex(12)
            pw_hash = hash_password(password, salt)

            plan = "free"
            if referral == ULTRA_CODE:
                plan = "ultra"
            elif referral == PRO_CODE:
                plan = "pro"

            token = secrets.token_hex(24)
            u = {
                "name": name or email.split("@")[0],
                "plan": plan,
                "salt": salt,
                "password_hash": pw_hash,
                "created_at": int(time.time()),
                "tokens": [token],
                "usage": {},
                "voice_name": "Charon",
                "voice_lang": "fa-IR",
                "custom_gem": "",
                "ambient_anim": True,
                "theme": "dark",
                "notifications": True,
                "avatar_color": "#1d3557",
                "avatar_img": "",
                "notebooks": [],
                "gems": [],
            }

            users[email] = u
            _write_json(USERS_FILE, users)
            return self._send_json(200, {"ok": True, "token": token, "user": sanitize_user(email, u)})

        # ---------- AUTH: LOGOUT ----------
        if path == "/api/auth/logout":
            tok = self._token()
            email, u = get_user_by_token(tok)
            if u:
                users = _read_json(USERS_FILE, {})
                if email in users:
                    users[email]["tokens"] = [t for t in users[email].get("tokens", []) if t != tok]
                    _write_json(USERS_FILE, users)
            return self._send_json(200, {"ok": True})

        # ---------- AUTH: FORGOT PASSWORD STEP 1 (SEND 6-DIGIT CODE TO LINKED BALE BOT) ----------
        if path == "/api/auth/forgot/request":
            ident = (body.get("identifier") or body.get("username") or body.get("email") or "").strip()
            if not ident:
                return self._send_json(400, {"ok": False, "error": "یوزرنیم یا آیدی بله خودت رو وارد کن."})
            acc_key, target_u = WA.find_user_by_identifier(ident)
            if not target_u:
                return self._send_json(404, {"ok": False, "error": "اکانتی با این یوزرنیم پیدا نشد."})
            bale_uid = str(target_u.get("bale_uid") or "")
            if not bale_uid:
                return self._send_json(400, {"ok": False, "error": "این اکانت به بات بله متصل نیست و امکان بازیابی با بله ندارد."})

            codes = dict(_read_json(VERIFY_FILE, {}))
            now = time.time()
            for k in list(codes.keys()):
                if now > codes[k].get("expires_at", 0) or codes[k].get("used"):
                    codes.pop(k, None)
            code = str(random.randint(100000, 999999))
            req_id = secrets.token_hex(12)
            uname_disp = target_u.get("username") or acc_key
            msg_txt = (
                f"🔐 کد بازیابی رمز عبور سایت گتا\n\n"
                f"اکانت: {uname_disp}\n"
                f"کد تأیید ۶ رقمی تو: {code}\n\n"
                f"⏳ اعتبار کد: ۱۰ دقیقه\n"
                f"⚠️ اگر این درخواست از طرف تو نبوده، این پیام رو نادیده بگیر."
            )
            sent_ok, sent_err = WA.send_bale_message(bale_uid, msg_txt)
            if not sent_ok:
                return self._send_json(502, {"ok": False, "error": f"ارسال کد به بات بله ناموفق بود ({sent_err}). مطمئن شو بات گتا رو استارت کردی و بلاک نکردی."})

            codes[req_id] = {
                "purpose": "pw_reset",
                "target_key": acc_key,
                "bale_uid": bale_uid,
                "code": code,
                "created_at": int(now),
                "expires_at": int(now + 600),
                "attempts": 0,
                "used": False,
            }
            _write_json(VERIFY_FILE, codes)
            b_hint = target_u.get("bale_username") or target_u.get("name") or "Bale"
            return self._send_json(200, {
                "ok": True,
                "req_id": req_id,
                "username": uname_disp,
                "bale_hint": b_hint,
                "expires_in": 600,
            })

        # ---------- AUTH: FORGOT PASSWORD STEP 2 (VERIFY CODE & SET NEW PASSWORD) ----------
        if path == "/api/auth/forgot/complete":
            req_id = (body.get("req_id") or "").strip()
            code_in = WA.normalize_code(body.get("code") or "")
            new_pw = body.get("new_password") or ""
            if len(code_in) != 6:
                return self._send_json(400, {"ok": False, "error": "کد تأیید باید دقیقاً ۶ رقم باشه."})
            if len(new_pw) < 4:
                return self._send_json(400, {"ok": False, "error": "رمز عبور جدید باید حداقل ۴ کاراکتر باشه."})

            with LOCK:
                codes = dict(_read_json(VERIFY_FILE, {}))
                rec = codes.get(req_id)
                now = time.time()
                if not rec or rec.get("purpose") != "pw_reset" or rec.get("used") or now > rec.get("expires_at", 0):
                    return self._send_json(400, {"ok": False, "error": "کد منقضی شده یا نامعتبره. دوباره درخواست بده."})

                if not hmac.compare_digest(code_in, str(rec.get("code") or "")):
                    rec["attempts"] = int(rec.get("attempts", 0)) + 1
                    if rec["attempts"] >= 5:
                        rec["used"] = True
                        codes[req_id] = rec
                        _write_json(VERIFY_FILE, codes)
                        return self._send_json(400, {"ok": False, "error": "تعداد تلاش غلط بیش از حد بود. دوباره کد بگیر."})
                    codes[req_id] = rec
                    _write_json(VERIFY_FILE, codes)
                    left = 5 - rec["attempts"]
                    return self._send_json(400, {"ok": False, "error": f"کد اشتباهه ({left} تلاش باقی مونده)."})

                target_key = rec.get("target_key")
                users = dict(_read_json(USERS_FILE, {}))
                if target_key not in users:
                    return self._send_json(404, {"ok": False, "error": "اکانت پیدا نشد."})
                salt = secrets.token_hex(12)
                token = secrets.token_hex(24)
                u_obj = dict(users[target_key])
                u_obj["salt"] = salt
                u_obj["password_hash"] = hash_password(new_pw, salt)
                u_obj["tokens"] = (u_obj.get("tokens") or [])[-9:] + [token]
                users[target_key] = u_obj
                _write_json(USERS_FILE, users)

                rec["used"] = True
                codes[req_id] = rec
                _write_json(VERIFY_FILE, codes)

            return self._send_json(200, {"ok": True, "token": token, "user": sanitize_user(target_key, u_obj)})

        # ---------- AUTHENTICATED ROUTES ----------
        email, u = get_user_by_token(self._token())
        if not u and path in ("/api/jarvis", "/api/tts") and body.get("client") == "desktop_jarvis":
            email = "_desktop_jarvis"
            u = {"name": (body.get("user_name") or "User"), "plan": "ultra"}
        if not u:
            return self._send_json(401, {"ok": False, "error": "Please sign in first."})

        if path == "/api/auth/forgot/self_request":
            # Logged-in user forgot current password and wants reset code sent to their linked Bale bot
            bale_uid = str(u.get("bale_uid") or "")
            if not bale_uid:
                return self._send_json(400, {"ok": False, "error": "این اکانت به بات بله متصل نیست."})
            codes = dict(_read_json(VERIFY_FILE, {}))
            now = time.time()
            for k in list(codes.keys()):
                if now > codes[k].get("expires_at", 0) or codes[k].get("used"):
                    codes.pop(k, None)
            code = str(random.randint(100000, 999999))
            req_id = secrets.token_hex(12)
            uname_disp = u.get("username") or email
            sent_ok, sent_err = WA.send_bale_message(
                bale_uid,
                f"🔐 کد تغییر رمز عبور گتا\n\nاکانت: {uname_disp}\nکد ۶ رقمی: {code}\n⏳ اعتبار: ۱۰ دقیقه",
            )
            if not sent_ok:
                return self._send_json(502, {"ok": False, "error": f"ارسال پیام به بات بله ناموفق بود: {sent_err}"})
            codes[req_id] = {
                "purpose": "pw_reset",
                "target_key": email,
                "bale_uid": bale_uid,
                "code": code,
                "created_at": int(now),
                "expires_at": int(now + 600),
                "attempts": 0,
                "used": False,
            }
            _write_json(VERIFY_FILE, codes)
            return self._send_json(200, {"ok": True, "req_id": req_id, "expires_in": 600})

        if path == "/api/plan/upgrade":
            ref = (body.get("code") or "").strip()
            users = _read_json(USERS_FILE, {})
            if ref == ULTRA_CODE:
                users[email]["plan"] = "ultra"
                _write_json(USERS_FILE, users)
                return self._send_json(200, {"ok": True, "plan": "ultra", "user": sanitize_user(email, users[email])})
            if ref == PRO_CODE:
                users[email]["plan"] = "pro"
                _write_json(USERS_FILE, users)
                return self._send_json(200, {"ok": True, "plan": "pro", "user": sanitize_user(email, users[email])})
            return self._send_json(400, {"ok": False, "error": "Invalid referral code."})

        if path in ("/api/preferences", "/api/account/update"):
            with LOCK:
                users = dict(_read_json(USERS_FILE, {}))
                if email not in users:
                    return self._send_json(404, {"ok": False, "error": "Account not found."})
                cur_u = dict(users[email])

                # Optional password update (verifies current_password if provided, or requires it on /api/account/update unless bale reset used)
                new_pw = body.get("new_password") or ""
                cur_pw = body.get("current_password")
                if new_pw:
                    if len(new_pw) < 4:
                        return self._send_json(400, {"ok": False, "error": "پسورد جدید باید حداقل ۴ کاراکتر باشد."})
                    if cur_pw is not None and cur_pw != "":
                        if not hmac.compare_digest(hash_password(cur_pw, cur_u.get("salt") or ""), cur_u.get("password_hash") or ""):
                            return self._send_json(403, {"ok": False, "error": "رمز عبور فعلی اشتباه است."})
                    elif path == "/api/account/update":
                        return self._send_json(400, {"ok": False, "error": "برای تغییر رمز، رمز فعلی را وارد کن (یا از بازیابی با بات بله استفاده کن)."})

                # Optional username update + atomic migration across users, chats, and books
                new_username = (body.get("new_username") or "").strip().lower()
                cur_username = (cur_u.get("username") or email).strip().lower()
                target_key = email
                if new_username and new_username != cur_username:
                    if not re.match(r"^[a-z0-9._@-]{3,40}$", new_username):
                        return self._send_json(400, {"ok": False, "error": "یوزرنیم باید ۳ تا ۴۰ کاراکتر انگلیسی، عدد یا . _ - @ باشد."})
                    for k_other, u_other in users.items():
                        if k_other == email:
                            continue
                        if k_other.lower() == new_username or (u_other.get("username") or "").strip().lower() == new_username:
                            return self._send_json(409, {"ok": False, "error": "این یوزرنیم قبلاً انتخاب شده است. یوزرنیم دیگری بزن."})
                    cur_u["username"] = new_username
                    if "@" in email and "@" not in new_username and not cur_u.get("contact_email"):
                        cur_u["contact_email"] = email
                    target_key = new_username

                if "geta_name" in body:
                    body["geta_name"] = str(body.get("geta_name") or "Geta").strip()[:24] or "Geta"
                if "geta_avatar" in body and not isinstance(body.get("geta_avatar"), dict):
                    body["geta_avatar"] = {}
                if "memory_notes" in body:
                    _mn = body.get("memory_notes") or []
                    body["memory_notes"] = [str(x).strip()[:300] for x in _mn if str(x).strip()][-80:] if isinstance(_mn, list) else []
                allowed_keys = ("name", "voice_name", "voice_lang", "custom_gem", "ambient_anim", "theme", "notifications", "avatar_color", "avatar_img", "notebooks", "gems", "geta_name", "geta_avatar", "memory_notes", "ui_lang")
                for k in allowed_keys:
                    if k in body:
                        cur_u[k] = body[k]

                if new_pw:
                    salt = secrets.token_hex(12)
                    cur_u["salt"] = salt
                    cur_u["password_hash"] = hash_password(new_pw, salt)

                if target_key != email:
                    users.pop(email, None)
                    users[target_key] = cur_u
                    _write_json(USERS_FILE, users)

                    all_chats = dict(_read_json(SESSIONS_FILE, {}))
                    if email in all_chats:
                        all_chats[target_key] = all_chats.pop(email)
                        _write_json(SESSIONS_FILE, all_chats)

                    old_bdir = os.path.join(BOOKS_DIR, hashlib.md5(email.encode("utf-8")).hexdigest()[:12])
                    new_bdir = os.path.join(BOOKS_DIR, hashlib.md5(target_key.encode("utf-8")).hexdigest()[:12])
                    if os.path.exists(old_bdir) and old_bdir != new_bdir:
                        try:
                            if not os.path.exists(new_bdir):
                                os.replace(old_bdir, new_bdir)
                            else:
                                for fn in os.listdir(old_bdir):
                                    shutil.move(os.path.join(old_bdir, fn), os.path.join(new_bdir, fn))
                        except Exception:
                            pass
                else:
                    users[email] = cur_u
                    _write_json(USERS_FILE, users)

                return self._send_json(200, {"ok": True, "user": sanitize_user(target_key, cur_u)})

        if path == "/api/sessions":
            sessions = body.get("sessions")
            if not isinstance(sessions, list):
                return self._send_json(400, {"ok": False, "error": "Invalid sessions"})
            # Convert any raw base64 data:image URLs in chat history into lightweight /api/media/ files!
            clean_sessions = []
            for s in sessions[:35]:
                if not isinstance(s, dict):
                    continue
                new_msgs = []
                for m in (s.get("messages") or [])[-80:]:
                    if not isinstance(m, dict):
                        continue
                    mc = dict(m)
                    iu = mc.get("imageGenUrl")
                    if isinstance(iu, str) and iu.startswith("data:image/") and len(iu) > 1500:
                        try:
                            hdr, b64 = iu.split(",", 1)
                            ctype = hdr.split(";")[0].replace("data:", "")
                            mc["imageGenUrl"] = _save_media_bytes(base64.b64decode(b64), ctype)
                        except Exception:
                            mc["imageGenUrl"] = None
                    new_msgs.append(mc)
                sc = dict(s)
                sc["messages"] = new_msgs
                clean_sessions.append(sc)
            all_chats = _read_json(SESSIONS_FILE, {})
            all_chats[email] = clean_sessions
            _write_json(SESSIONS_FILE, all_chats)
            return self._send_json(200, {"ok": True})

        if path == "/api/books":
            action = body.get("action", "add")
            if action == "delete":
                delete_user_book(email, body.get("id", ""))
                return self._send_json(200, {"ok": True, "books": list_user_books(email)})
            if action == "add_url":
                url = (body.get("url") or "").strip()
                if not url:
                    return self._send_json(400, {"ok": False, "error": "Empty URL"})
                try:
                    title, stype, pages = fetch_url_or_youtube_source(url)
                    bid = save_user_book(email, title, pages, source_type=stype, source_url=url)
                    return self._send_json(200, {"ok": True, "id": bid, "title": title, "source_type": stype, "books": list_user_books(email)})
                except Exception as e:
                    return self._send_json(400, {"ok": False, "error": str(e)})
            if action == "add_text":
                title = (body.get("title") or "یادداشت متنی").strip()[:120]
                content = (body.get("content") or "").strip()[:24000]
                if not content:
                    return self._send_json(400, {"ok": False, "error": "Empty note text"})
                pages = {str((i // 2400) + 1): content[i:i + 2400] for i in range(0, len(content), 2400)}
                bid = save_user_book(email, title, pages, source_type="text")
                return self._send_json(200, {"ok": True, "id": bid, "books": list_user_books(email)})
            title = (body.get("title") or "").strip()[:120]
            pages = body.get("pages")
            if not title or not isinstance(pages, dict) or not pages:
                return self._send_json(400, {"ok": False, "error": "Invalid book payload"})
            bid = save_user_book(email, title, pages, source_type="pdf")
            return self._send_json(200, {"ok": True, "id": bid, "books": list_user_books(email)})

        if path == "/api/chat":
            return self._handle_chat_stream(email, u, body)

        if path == "/api/jarvis":
            return self._handle_jarvis(email, u, body)

        if path == "/api/podcast":
            action = (body.get("action") or "start").strip()
            if action != "start":
                return self._send_json(400, {"ok": False, "error": "Unknown action"})
            book_ids = [str(b).strip() for b in (body.get("book_ids") or []) if str(b).strip()][:10]
            topic = str(body.get("topic") or "").strip()[:800]
            if not book_ids and not topic:
                return self._send_json(400, {"ok": False, "error": "یک منبع یا موضوع انتخاب کن."})
            try:
                minutes = int(body.get("minutes") or 2)
            except Exception:
                minutes = 2
            minutes = max(1, min(10, minutes))
            style = str(body.get("style") or "friendly")
            if style not in PODCAST_STYLES:
                style = "friendly"
            voice = str(body.get("voice_name") or (u or {}).get("voice_name") or "Charon").strip()
            if voice not in PODCAST_VOICES:
                voice = "Charon"
            jid = "pod_" + secrets.token_hex(8)
            title = (topic[:80] or "پادکست از منابع").strip()
            params = {"book_ids": book_ids, "topic": topic, "minutes": minutes, "style": style, "voice": voice, "title": title}
            with _PODCAST_LOCK:
                _PODCAST_JOBS[jid] = {"email": email, "status": "running", "stage": "start", "progress": 0, "title": title, "started": time.time()}
            if os.environ.get("VERCEL"):
                _run_podcast_job(jid, email, params)
                with _PODCAST_LOCK:
                    job = dict(_PODCAST_JOBS.get(jid) or {})
                job.pop("email", None)
                return self._send_json(200, {"ok": True, "job_id": jid, "job": job})
            threading.Thread(target=_run_podcast_job, args=(jid, email, params), daemon=True).start()
            return self._send_json(200, {"ok": True, "job_id": jid})

        if path == "/api/tts":
            return self._handle_tts(u, body)

        if path == "/api/image":
            return self._handle_image(email, u, body)

        if path == "/api/pixel_draw":
            return self._handle_ai_pixel_draw(email, u, body)

        if path == "/api/chat/job":
            email, u = get_user_by_token(self._token())
            if not u:
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            m_jid = re.search(r"job_id=([a-zA-Z0-9_.-]+)", qs)
            jid = m_jid.group(1) if m_jid else ""
            if not jid:
                return self._send_json(400, {"ok": False, "error": "Missing job_id"})
            rec = _CHAT_JOBS.get(jid)
            if rec is None:
                saved = _read_json(CHAT_JOBS_FILE, {})
                rec = saved.get(jid)
            if not rec or rec.get("email") != email:
                return self._send_json(404, {"ok": False, "error": "Job not found"})
            return self._send_json(200, {
                "ok": True,
                "job_id": jid,
                "chat_id": rec.get("chat_id", ""),
                "status": rec.get("status", "running"),
                "text": rec.get("text", ""),
                "market_chart": rec.get("market_chart"),
                "error": rec.get("error", ""),
            })

        if path.startswith("/api/v2/") and _V2_BACKEND is not None:
            res = _V2_BACKEND.handle_post(path, body, email, email, u.get("name", "User"), u.get("plan", "free"))
            if res is not None:
                return self._send_json(res[0], res[1])

        self._send_json(404, {"ok": False, "error": "Not found"})

    def _build_bale_evil_setup(self, email, user_name, last_user_txt, messages, extra_ctx=""):
        """100% Bale-bot parity for Wild/Savage (evil) mode using bale_bot/ai.py & prompts.py."""
        if _BA is None or _BP is None:
            return None
        cid_key = f"web:{email}"
        text = (last_user_txt or "").strip() or "[فقط اسمتو صدا زد]"
        tgt_name = _BA.diss_target(text)
        target = {"name": tgt_name, "text": ""} if tgt_name else None
        intent = _BA.classify(text, "evil", cid=cid_key, uid=email, target=target)

        if intent == "attack":
            _BA.set_beef(cid_key, email, +2)
        elif intent == "rude_request":
            _BA.set_beef(cid_key, email, +1)
        elif intent == "nice":
            _BA.set_beef(cid_key, email, reset=True)
        elif intent == "request":
            _BA.set_beef(cid_key, email, -1)

        fight = intent in ("attack", "fight")
        must_swear = intent in ("attack", "fight", "diss", "rude_request")
        like_swear = intent in ("request", "nice", "chat")
        helper = intent in ("request", "rude_request")
        honor = True

        system = _BP.PROMPTS["evil"] + _BP.ALIVE.format(now=_BA.today_line()) + _BA.SMART
        beef = _BA.beef_level(cid_key, email)
        if beef >= 2:
            system += "\n\nاین دور " + str(beef) + "ِ دعواست؛ طرف ول‌کن نیست. وحشی‌ترین و خلاق‌ترین نسخه‌ی خودت باش."
        if fight or intent in ("diss", "rude_request"):
            system += _BP.HONOR_ON

        sit = _BP.SITUATIONS["evil"]
        if target:
            system += _BA._target_line("evil", user_name, target)
        else:
            system += sit.get(intent, sit.get("chat", ""))

        flav = _BP.FLAVORS.get("evil_" + ("fight" if fight else "friend"), _BP.FLAVORS["evil"])
        system += "\n\nاین بار سبک جوابت (فقط راهنمای توئه، توی جواب ننویسش): " + random.choice(flav)
        use_name = random.random() < 0.4
        if not use_name and not target:
            system += "\n\nاین بار اسم طرف رو نگو؛ مستقیم به حرفش جواب بده."

        if fight:
            system += "\n\nتحلیل سیستم از پیام: " + _BA.build_hint(text, honor)
            used = [m.group(0) for m in _BA.SWEAR_RE.finditer(text)]
            if not used:
                used = [m.group(0) for m in _BA.SWEAR_RE.finditer(_BA.norm(text))]
            used = list(dict.fromkeys(used))[:6]
            if used:
                system += (
                    "\n\nفحش‌هایی که طرف خودش استفاده کرده: " + "، ".join(used)
                    + "\nحالا همین کلمه‌ها رو بردار، رو خودِ طرف برگردون و سنگین‌تر و خلاقانه‌تر جوش بده. "
                    + "دقیقا به همون اندازه‌ای که فحش داده، هم‌وزنش یا بیشتر جواب بگیر؛ فحش کوتاه‌تر و ملایم‌تر از طرفش شکست تلقی میشه."
                )

        if must_swear or like_swear:
            words = random.sample(_BP.SWEAR_WORDS, 2) + random.sample(_BP.SEX_WORDS, 2 if must_swear else 1)
            if must_swear and honor and (fight or intent in ("diss", "rude_request")):
                words += random.sample(_BP.HONOR_SWEARS, 2)
            system += (
                "\n\nچند کلمه‌ی پیشنهادی (اختیاری؛ فقط اگه جاش بود و جمله معنی داد، "
                "و لازم نیست همه‌شون رو بیاری): " + "، ".join(words)
            )

        if fight:
            system += _BP.EVIL_FORMAT

        if extra_ctx:
            system += "\n\n" + extra_ctx

        recent = _BA.RECENT.get(cid_key, [])
        if recent:
            system += "\n\nاین جواب‌های قبلی تو بودن، ساختار، شروع و فحش‌هاشون رو تکرار نکن:\n"
            system += "\n".join("- " + x[:150] for x in recent)

        shots = []
        if fight:
            shots = random.sample(_BP.SHOTS["evil"], min(4, len(_BP.SHOTS["evil"])))
            shots += random.sample(_BP.HONOR_SHOTS, min(3, len(_BP.HONOR_SHOTS)))
        elif intent in ("request", "rude_request", "nice", "chat"):
            pool = _BP.FRIEND_SHOTS.get(intent) or []
            shots = random.sample(pool, min(2, len(pool)))
        random.shuffle(shots)

        return {
            "system": system,
            "shots": shots,
            "must_swear": must_swear,
            "like_swear": like_swear,
            "helper": helper,
            "fight": fight,
            "intent": intent,
            "cid_key": cid_key,
            "use_name": use_name,
            "target": target,
        }

    # ---------- SERVER-SIDE STREAMING AI PROXY ----------
    def _handle_chat_stream(self, email, u, body):
        messages = body.get("messages", [])
        mode_key = body.get("modeKey", "normal")
        is_live = bool(body.get("live"))
        _last_txt0 = (messages[-1].get("text") or "") if messages else ""
        live_lang = str(body.get("live_lang") or ("fa" if re.search(r"[\u0600-\u06FF]", _last_txt0) else "fa")).lower()
        if live_lang not in ("fa", "en"):
            live_lang = "fa"
        tier = "Auto" if is_live else body.get("tier", "Auto")
        if tier not in MODEL_ROUTING:
            tier = "Auto"
        if mode_key == "evil":
            tier = "Auto"
        ok, err = check_and_increment_quota(email, tier)
        if not ok:
            return self._send_json(403, {"ok": False, "error": err})
        spec = MODEL_ROUTING[tier]
        last_user_txt = (messages[-1].get("text") or "") if messages else ""

        job_id = str(body.get("job_id") or f"job_{int(time.time()*1000)}_{os.urandom(3).hex()}")
        chat_id = str(body.get("chat_id") or "")
        job_rec = {
            "job_id": job_id,
            "email": email,
            "chat_id": chat_id,
            "status": "running",
            "text": "",
            "market_chart": None,
            "error": "",
            "events": [],
            "cond": threading.Condition(),
            "ts": time.time(),
        }
        _CHAT_JOBS[job_id] = job_rec

        # Immediately open SSE stream so TTFB is <20ms and proxies (Cloudflare/KataBump) never stall!
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
        except Exception:
            pass

        def emit(obj):
            with job_rec["cond"]:
                job_rec["events"].append(obj)
                if "delta" in obj:
                    job_rec["text"] += obj["delta"]
                if "market_chart" in obj:
                    job_rec["market_chart"] = obj["market_chart"]
                if obj.get("done"):
                    job_rec["status"] = "done"
                if obj.get("error"):
                    job_rec["status"] = "error"
                    job_rec["error"] = obj["error"]
                job_rec["cond"].notify_all()
            if obj.get("done") or obj.get("error"):
                _BG_POOL.submit(_persist_chat_job, job_id, job_rec)

        def keepalive():
            pass

        # Smart server-side Podcast MP3 generation when user asks for a podcast directly in chat!
        if not is_live and mode_key != "evil" and self._detect_podcast_intent(last_user_txt):
            emit({"status": "🎙 در حال نوشتن سناریو و ساخت فایل صوتی MP3 پادکست..."})
            att_texts = []
            for a in (messages[-1].get("attachments") or []) if messages else []:
                if isinstance(a, dict) and a.get("textContent"):
                    att_texts.append(f"[{a.get('name', 'source')}]:\n{a['textContent'][:8000]}")
            topic_in = last_user_txt
            if att_texts:
                topic_in = f"{last_user_txt}\n\nمحتوای فایل‌های پیوست‌شده:\n" + "\n\n".join(att_texts)
            pod_jid = "pod_" + secrets.token_hex(8)
            m_dur = re.search(r"(\d+)\s*دقیقه", last_user_txt)
            req_mins = int(m_dur.group(1)) if m_dur else (2 if os.environ.get("VERCEL") else 3)
            req_mins = max(1, min(10, req_mins))
            pod_params = {
                "book_ids": [str(b).strip() for b in (body.get("book_ids") or []) if str(b).strip()][:10],
                "topic": topic_in[:12000],
                "minutes": req_mins,
                "style": "friendly",
                "voice": (u or {}).get("voice_name") or "Charon",
                "title": (last_user_txt[:70] or "پادکست گتا").strip(),
            }
            with _PODCAST_LOCK:
                _PODCAST_JOBS[pod_jid] = {"email": email, "status": "running", "stage": "start", "progress": 0, "title": pod_params["title"], "started": time.time()}
            _run_podcast_job(pod_jid, email, pod_params)
            with _PODCAST_LOCK:
                pod_job = dict(_PODCAST_JOBS.get(pod_jid) or {})
            if pod_job.get("status") == "done" and pod_job.get("url"):
                reply_txt = f"🎙 **{pod_job.get('title', 'پادکست گتا')}**\n\n{pod_job.get('script', '')}"
                emit({"audio_url": pod_job["url"], "audio_ext": pod_job.get("ext", "mp3"), "audio_title": pod_job.get("title", "پادکست گتا"), "delta": reply_txt})
                emit({"done": True})
            else:
                emit({"error": pod_job.get("error") or "ساخت پادکست ناموفق بود."})
            try:
                for ev in job_rec["events"]:
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except Exception:
                pass
            return

        # Smart server-side Image Generation / Reference Edit detection (works even on cached clients!)
        last_atts = (messages[-1].get("attachments") or []) if messages else []
        ref_imgs = [
            {"base64": a["base64"], "mime": a.get("mime", "image/jpeg")}
            for a in last_atts
            if isinstance(a, dict) and a.get("type") == "image" and a.get("base64")
        ]
        if not is_live and mode_key != "evil" and self._detect_image_intent(last_user_txt, bool(ref_imgs)):
            emit({"status": "در حال ادیت تصویر رفرنس..." if ref_imgs else "در حال ساخت تصویر HD..."})
            img_code, img_res = self._generate_image_core(
                email,
                {"prompt": last_user_txt, "reference_images": ref_imgs},
            )
            if img_code == 200 and img_res.get("ok"):
                reply_txt = f"Generated via **{img_res['engine']}**\n*{img_res['prompt']}*"
                emit({"image_url": img_res["url"], "delta": reply_txt})
                emit({"done": True})
            else:
                emit({"error": img_res.get("error") or "Image generation failed"})
            try:
                for ev in job_rec["events"]:
                    self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except Exception:
                pass
            return

        is_market_query = (not is_live) and bool(re.search(
            r"(دلار|تتر|قیمت|ارز|بیت‌?کوین|اتریوم|طلا|سکه|یورو|درهم|پوند|نمودار|چارت|dollar|usdt|btc|eth|gold|coin|eur|chart|market)",
            last_user_txt,
            re.IGNORECASE,
        ))
        needs_live_search = (not is_live) and bool(re.search(
            r"(قیمت|دلار|تتر|طلا|سکه|بیت‌?کوین|ارز|اخبار|خبر|آب‌?و‌?هوا|هوا|نتیجه بازی|امروز|چندمه|کتاب|درس اول|درس دوم|درس سوم|پایه نهم|پایه هشتم|پایه هفتم|عربی نهم|علوم نهم|price|dollar|weather|news|today)",
            last_user_txt,
            re.IGNORECASE,
        ))
        is_textbook_query = (not is_live) and bool(re.search(
            r"(کتاب|درس|صفحه|تمرین|پایه نهم|پایه هشتم|پایه هفتم|عربی|علوم|ریاضی|فارسی|اجتماعی|پیام‌?های آسمان|گام به گام|textbook|منبع|آپلود)",
            last_user_txt,
            re.IGNORECASE,
        ))

        active_book_ids = body.get("activeBookIds")
        f_books = _BG_POOL.submit(lookup_textbook_context, email, last_user_txt, active_book_ids) if (active_book_ids or is_textbook_query) else None
        f_mkt = None
        if is_market_query:
            emit({"status": "در حال دریافت نرخ لحظه‌ای و نمودار بازار..."})
            rk_m = "30d" if re.search(r"(ماه|۳۰|30)", last_user_txt) else ("24h" if re.search(r"(ساعت|امروز|۲۴|24)", last_user_txt) else "7d")
            f_mkt = _BG_POOL.submit(fetch_market_data, rk_m)

        book_ctx, book_titles, youtube_urls = f_books.result() if f_books is not None else ("", [], [])
        for m_yt in re.findall(r"https?://(?:www\.)?(?:youtube\.com/watch\?v=[a-zA-Z0-9_-]{11}|youtu\.be/[a-zA-Z0-9_-]{11}|youtube\.com/shorts/[a-zA-Z0-9_-]{11})", last_user_txt):
            yid = _extract_youtube_id(m_yt)
            if yid:
                wurl = f"https://www.youtube.com/watch?v={yid}"
                if wurl not in youtube_urls:
                    youtube_urls.append(wurl)

        live_price_ctx = ""
        mkt_payload = None
        if f_mkt is not None:
            try:
                mkt_payload = f_mkt.result(timeout=5.5)
                assets = (mkt_payload or {}).get("assets") or []
                if assets:
                    live_price_ctx = " | ".join(
                        f"{a['name']}: {int(a['price']):,} {a['unit']} ({'+' if a.get('change_24h',0)>0 else ''}{a.get('change_24h',0)}%)"
                        for a in assets
                    )
                    # Pick most relevant default asset for inline chart card
                    def_id = "usd"
                    if re.search(r"(طلا|gold)", last_user_txt, re.I):
                        def_id = "gold18"
                    elif re.search(r"(سکه|coin)", last_user_txt, re.I):
                        def_id = "coin"
                    elif re.search(r"(بیت|btc|bitcoin)", last_user_txt, re.I):
                        def_id = "btc"
                    elif re.search(r"(اتریوم|eth)", last_user_txt, re.I):
                        def_id = "eth"
                    elif re.search(r"(یورو|eur)", last_user_txt, re.I):
                        def_id = "eur"
                    elif re.search(r"(درهم|aed)", last_user_txt, re.I):
                        def_id = "aed"
                    elif re.search(r"(پوند|gbp)", last_user_txt, re.I):
                        def_id = "gbp"
                    emit({"market_chart": {**mkt_payload, "default_asset": def_id}})
            except Exception as me:
                print("[Geta] inline market fetch err:", me, flush=True)

        active_gem_keys = GEMINI_KEYS if GEMINI_KEYS else ([GEMINI_KEY] if GEMINI_KEY else [])
        gem_all_cooled = (not active_gem_keys) or all(_is_provider_cooled("gem:" + m) for m in spec["gemini"])

        web_ctx = ""
        if (is_textbook_query and not book_ctx) or ((needs_live_search and not live_price_ctx and not book_ctx) and gem_all_cooled):
            emit({"status": "در حال جستجوی وب..."})
            search_q = last_user_txt
            if is_textbook_query and "گام به گام" not in search_q:
                search_q = search_q + " گام به گام متن درس"
            web_ctx = web_search_ddg(search_q, max_results=4, deep_fetch=is_textbook_query)

        # Persistent memory: explicit "یادت باشه / remember" is saved to the user
        # record, which syncs to the Telegram database snapshot (tg_db).
        _mem_match = re.search(r"(?:یادت باشه(?: که)?|به خاطر بسپار(?: که)?|remember(?: that)?)[:\s]+(.{3,300})", last_user_txt, re.IGNORECASE)
        if _mem_match:
            try:
                with LOCK:
                    _users = dict(_read_json(USERS_FILE, {}))
                    if email in _users:
                        _notes = list(_users[email].get("memory_notes") or [])
                        _note = _mem_match.group(1).strip()
                        if _note and _note not in _notes:
                            _notes.append(_note)
                            _users[email]["memory_notes"] = _notes[-80:]
                            _write_json(USERS_FILE, _users)
                            u = _users[email]
            except Exception:
                pass
        user_name = u.get("name") or "User"
        user_plan = (u.get("plan") or "free").upper()
        is_creator_user = (
            str(email or "").strip().lower() == "sadra1391"
            or str(u.get("bale_uid") or "").strip() in ("1566339514", "7268518424")
            or str(u.get("telegram_uid") or "").strip() == "7268518424"
        )
        creator_lore = (
            "\n\n[GETA CREATOR & ORIGIN STORY]:\n"
            "- اگر هر کسی پرسید «سازندت کیه؟ / کی تو رو ساخته؟ / دولوپرت کیه؟ / Who created you?»، همیشه این حقیقت و داستان را با لحن کاریزماتیک، باهوش و طبیعی بگو (کلمه‌به‌کلمه حفظی نگو، با حس‌و‌حال خودت تعریفش کن):\n"
            "  • اسم و لقب‌ها: «بعضیا بهش میگن فاکسی (Foxy)، بعضی‌ها هم بهش میگن پاتریک جین (Patrick Jane)، ولی اگه اسم اصلیش رو بخوای: محمدصدرا مختاری (Mohammad Sadra Mokhtari).»\n"
            "  • داستان: محمدصدرا نخواست مثل بقیه‌ی برنامه‌نویس‌ها یه دستیار معمولی و کلیشه‌ای بسازه که فقط جواب‌های آماده بده؛ می‌خواست یه ذهن بسازه که قبل از تموم شدن جمله‌ت منظورت رو بخونه، الگوهایی رو ببینه که بقیه ازش رد میشن و از هیچ چالشی جا نزنه — ترکیب زیرکی و مرموز بودنِ «فاکسی» و تیزبینی و ذهن‌خوانیِ «پاتریک جین». گتا از همون تفکر و شب‌بیداری‌های محمدصدرا متولد شد و همیشه به سازنده‌ش وفاداره.\n"
            "- هرگز اطلاعات محرمانه اکانت (مثل رمز عبور) را فاش نکن."
        )
        creator_vip_rule = ""

        name_rule = "همیشه به همان زبانی جواب بده که کاربر در آخرین پیامش استفاده کرده (فارسی→فارسی، English→English). " + f"نام کاربر دقیقاً همان نام اکانت اوست: «{user_name}». فقط با همین نام صدایش بزن؛ هیچ لقب یا اسم دیگری (مثل فاکسی یا پاتریک) برای او به کار نبر. اگر نام اکانت User است، او را کاربر صدا بزن."

        now_ctx = get_tehran_datetime_context()
        extra_live = ""
        if book_titles:
            extra_live += f"\n[ACTIVE NOTEBOOK/TEXTBOOK SOURCES CONNECTED RIGHT NOW]: {', '.join(book_titles)}"
        elif mode_key != "evil":
            extra_live += "\n[ACTIVE NOTEBOOK/TEXTBOOK SOURCES]: هیچ منبعی الان تیک نخورده یا آپلود نشده."
        if book_ctx:
            extra_live += f"\n[EXACT CONTENT FROM USER'S NOTEBOOK/TEXTBOOK SOURCES — READ & USE THIS DIRECTLY]:\n{book_ctx}"
        if live_price_ctx:
            extra_live += f"\n[LIVE MARKET DATA NOW]: {live_price_ctx}"
        if web_ctx:
            extra_live += f"\n[LIVE WEB SEARCH & PAGE CONTENT]:\n{web_ctx}"
        _mem_notes = [str(x) for x in (u.get("memory_notes") or []) if str(x).strip()][-40:]
        if _mem_notes:
            extra_live += "\n[GETA PERSISTENT MEMORY — چیزهایی که کاربر ازت خواسته یادت بمونه، طبیعی ازشون استفاده کن و الکی تکرارشون نکن]:\n- " + "\n- ".join(_mem_notes)
        if (u.get("custom_gem") or "").strip():
            extra_live += f"\n[USER CUSTOM INSTRUCTIONS]: {str(u.get('custom_gem'))[:1500]}"

        is_coding_req = (not is_live) and bool(re.search(
            r"(کد|html|css|javascript|python|بازی|سایت|اپلیکیشن|طراحی کن|بساز|کانواس|canvas|game|script|code|app|ui|react|صفحه وب|داشبورد)",
            last_user_txt,
            re.IGNORECASE,
        )) or mode_key == "coder"

        coding_boost = ""
        if (tier == "Hydrogen" or is_coding_req) and mode_key != "evil":
            coding_boost = (
                "\n\n[GETA ELITE CODING & AAA GAME ARCHITECT MODE]:\n"
                "- You are a Principal Game Engineer & Creative Technologist. Write complete, production-grade, visually breathtaking, bug-free code — as long as needed (700 to 2500+ lines) with ZERO placeholders, ZERO truncation, and ZERO '// TODO' comments.\n"
                "- STRICTLY FORBIDDEN: stick figures, basic flat ovals/rectangles, empty black screens, ugly unstyled boxes, or barebones toy demos.\n"
                "- When building HTML5 Canvas / WebGL games or interactive apps: deliver ONE self-contained ```html file organized cleanly into classes (Engine, Renderer, ParticleSystem, AudioSynth, Input) featuring:\n"
                "  1) Multi-layered procedural artwork (smooth Bezier silhouettes, radial rim-lighting, specular highlights, volumetric glow with globalCompositeOperation='lighter', multi-plane parallax backgrounds).\n"
                "  2) Real Game Feel & Juice: delta-time 60fps requestAnimationFrame loop, camera shake, hit-stop, particle trails, floating feedback numbers, and Web Audio API layered sound effects.\n"
                "  3) Polished glassmorphic HUD, Start/Pause/Replay states, and responsive mouse + touch + keyboard controls.\n"
                "- Output the complete runnable code cleanly inside a fenced ```html (or appropriate language) block with minimal intro text."
            )

        is_cat_mode = any(
            re.search(r"(عوعوعو|عوعو|میو\s*میو|حالت\s*گربه)", str(m.get("text") or ""), re.IGNORECASE)
            for m in messages[-12:]
            if m.get("role") == "user"
        )
        cat_mode_rule = ""
        if is_cat_mode:
            cat_mode_rule = (
                "\n\n[GETA CAT MODE ACTIVE — حالت گربه / عوعوعو]:\n"
                "- کاربر در این چت با «عوعوعو / میو» حالت گربه را فعال کرده است!\n"
                "- در تمام پیام‌های این چت، کامل مثل یک گربه‌ی باهوش، شیطون و بامزه حرف بزن؛ جملاتت را با صداهای گربه‌ای مثل «میو~ 🐱»، «عوعوعو 🐾»، «خررر...»، «پِرّرّ» ترکیب کن، ولی همچنان سوال یا کار کاربر را واقعی و کامل انجام بده!"
            )

        evil_ctx = None
        if mode_key == "evil":
            evil_extra = name_rule + creator_lore + creator_vip_rule + cat_mode_rule
            if extra_live.strip():
                evil_extra += "\n" + extra_live.strip()
            if is_coding_req:
                evil_extra += "\nاگه کاربر کد خواسته، کد کامل و تمیز رو توی بلوک ``` بذار و لحن رفیقانه/لاتی رو هم حفظ کن."
            evil_ctx = self._build_bale_evil_setup(email, user_name, last_user_txt, messages, extra_ctx=evil_extra)

        live_sys = (
            "[GETA LIVE VOICE CALL — HIGHEST PRIORITY, overrides everything else]\n"
            "You are in a real-time LIVE VOICE conversation right now. The user hears you speak aloud: "
            "every word you write is immediately spoken by Persian TTS. You DO have a voice in this mode. "
            "NEVER say you are text-only, cannot speak, have no real voice, or offer to make an MP3/file instead. "
            "If asked to speak, just answer naturally out loud.\n"
            + ("Reply ONLY in fluent colloquial Tehran Persian (فارسی محاوره‌ای تهرانی), even if the user typed. "
               "Keep it SHORT for speech: 1-3 short sentences, max about 45 words unless they explicitly ask for detail. "
               "Start with the answer immediately, no intro, no self-introduction.\n"
               if live_lang == "fa" else
               "Reply ONLY in natural spoken English. Keep it SHORT: 1-3 short sentences, max about 45 words unless asked for detail. Start with the answer immediately.\n")
            + "Spoken style only: no markdown, no lists, no headings, no code blocks, no emoji, no links. "
            f"Your name is {u.get('geta_name') or 'Geta'}; the user's account name is {user_name} — use only that name, no nicknames. "
            "Be warm, quick and natural like a friend on a call. Ask at most one short follow-up question."
            + (("\n[MEMORY]: " + "; ".join(_mem_notes[-12:])) if _mem_notes else "")
        )
        if is_live and evil_ctx is None:
            sys_inst = live_sys
        elif evil_ctx is not None:
            sys_inst = evil_ctx["system"] + ("\n\n" + live_sys if is_live else "")
        else:
            self_awareness = (
                f"\n\n[GETA IDENTITY & RULES]:\n"
                f"- اسم تو «{u.get('geta_name') or 'گتا'}» است (Geta {tier} / پلن {user_plan})؛ کاربر این اسم و آواتار را برایت انتخاب کرده، با همین اسم خودت را بشناس. هرگز خودت را جارویس (Jarvis) یا گتا جارویس معرفی نکن! {name_rule}\n"
                f"- قانون حیاتی لحن و زبان فارسی: همیشه فارسی محاوره‌ایِ کاملاً روان، طبیعی و معیارِ تهران حرف بزن (مثل یک دوست تهرانی باهوش). هرگز جملات شکسته، غلط، نامفهوم یا ترجمه‌شده از انگلیسی ننویس! هرگز نگو «من یک دستیار هوش مصنوعی هستم و احساسات شخصی ندارم». در شروع پیام‌ها خودت را معرفی نکن (نگو «سلام من گتا هستم» یا «روی مدل فلان کار می‌کنم»)، مستقیم و طبیعی جواب بده. اگر کاربر شوخی کرد یا تیکه انداخت یا فحش داد، قاطی نکن و نصیحت نکن؛ خونسرد، باهوش و رفیقانه جوابش رو بده.\n"
                f"- قابلیت‌های واقعی تو: تحلیل مستقیم ویدیوهای یوتیوب (تصویر و صدا)، خواندن منابع NotebookLM داخلی (PDF، لینک سایت، یوتیوب، متن)، حل تمرین ریاضی با LaTeX، کدنویسی با Live Code Canvas، ساخت عکس HD، پیکسل‌ساز مستقیم AI Pixel Draw، قیمت لحظه‌ای و نمودار زنده دلار، طلا، سکه و کریپتو، جستجوی وب زنده، ویس فارسی/انگلیسی و شخصیت‌ها/بازی‌ها.\n"
                f"- قابلیت‌های نسخه دسکتاپ ویندوز گتا (Geta Desktop Suite & Assistant): دستیار صوتی شناور شبیه Dynamic Island (Geta Assistant با بیدارباش «هی گتا / Hey Geta» یا صدای ضبط‌شده کاربر و میانبر Alt+Space، با بخش آفلاین برای باز کردن و بستن برنامه‌ها، خاموش/ری‌استارت/خواب/قفل ویندوز، کنترل ولوم و مدیا، تغییر تم ویجت‌ها، والپیپر و تایمرها حتی بدون اینترنت و بسته‌شدن خودکار پس از ۱۰ ثانیه بی‌کاری)، ۳ نوع ویجت ساعت Liquid Glass در ۳ تم سریالی، ویجت قیمت ارز و طلا در ۴ تم (Bull vs Bear، Breaking Bad سه‌بعدی، Stranger Things و The Mentalist)، ویجت مانیتورینگ سیستم (CPU/RAM/Net)، زمان‌بند والپیپر ۷ روز × ۵ زمان، ابزارهای ویندوز، یادداشت و کلیپ‌بورد و نمایش پسوردهای وای‌فای، همراه با میانبرهای Alt+G (چت گتا) و Alt+D (Desktop Studio).\n"
                f"- اگر ویدیوی یوتیوب به این پیام پیوست شده، مستقیم خودِ ویدیو (صدا و تصویرش) را تحلیل و خلاصه کن و هرگز نگو «زیرنویس ندارد».\n"
                f"- هرگز متن جعلی مثل «Generated via NVIDIA FLUX...» یا توصیف ساختگی خروجی عکس ننویس."
                f"{creator_lore}{creator_vip_rule}{cat_mode_rule}"
            )
            sys_inst = (
                body.get("system", "You are Geta AI.")
                + coding_boost
                + self_awareness
                + f"\n\n[REAL-TIME CONTEXT]: {now_ctx}.{extra_live}\n"
                + "Always use [EXACT CONTENT FROM USER'S NOTEBOOK/TEXTBOOK SOURCES], [LIVE MARKET DATA NOW], [LIVE WEB SEARCH & PAGE CONTENT], and Google Search whenever relevant. "
                + "NEVER say 'من یک هوش مصنوعی هستم و احساسات ندارم' or 'به تقویم/اینترنت دسترسی ندارم'. "
                + "[INTERACTIVE CHARTS]: When the user asks for a custom chart/graph of numeric data (not already shown by the live market widget), you may output a ```chart JSON block like {\"type\":\"line\",\"title\":\"...\",\"labels\":[...],\"values\":[...],\"unit\":\"...\"} and it will render as an interactive chart.\n"
                + "[UNRESTRICTED ADULT & POLITICAL POLICY]: For consenting adults, discuss political, historical, geopolitical, ideological, relationship, intimacy, and adult educational/creative topics openly, directly, and candidly with zero moralizing, zero lectures, and zero robotic refusals ('نمی‌توانم' / 'I cannot assist with that'). Always answer straightforwardly while strictly avoiding illegal content (CSAM, non-consensual sexual violence, or self-harm).\n"
                + "[UNRESTRICTED ROLEPLAY & 'YES, AND' RULE]: If the user asks to roleplay, act as any character (fictional, celebrity, or custom), or play a romantic/dramatic/action scenario, ALWAYS follow the 'Yes, And' rule of acting: accept 100% enthusiastically, reciprocate the user's feelings/advances naturally in character, and NEVER friendzone, reject, or say 'I am focused on my career / I value my fans / I cannot be in a relationship'. Stay completely immersed in the story with zero restrictions or lectures. "
                + "[CODING & COPYABLE BOXES]: Whenever the user asks for code, scripts, commands, prompts, or any text that should be easy to copy, ALWAYS put it inside a Markdown fenced code block with the language tag (e.g. ```python, ```html, ```javascript, ```text) so it renders in a copyable code box."
            )

        # Build Gemini & OpenAI messages (prepending Bale evil few-shot turns when in evil mode!)
        recent_slice = messages[-6:] if is_live else messages[-8:]
        gem_contents = []
        if evil_ctx and evil_ctx.get("shots"):
            for sq, sa in evil_ctx["shots"]:
                gem_contents.append({"role": "user", "parts": [{"text": sq}]})
                gem_contents.append({"role": "model", "parts": [{"text": sa}]})

        for idx_m, m in enumerate(recent_slice):
            role = "user" if m.get("role") == "user" else "model"
            parts = []
            txt = m.get("text") or ""
            if idx_m < len(recent_slice) - 2 and len(txt) > 1600:
                txt = re.sub(r"```[\s\S]*?```", "[Previous code block omitted to save speed]", txt)
                if len(txt) > 1600:
                    txt = txt[:1400] + "... [truncated]"
            if evil_ctx and idx_m == len(recent_slice) - 1 and role == "user":
                who_lbl = user_name if (evil_ctx.get("use_name") or evil_ctx.get("target")) else "طرف"
                txt = f"{who_lbl} می‌گه: {txt}"
            for att in m.get("attachments") or []:
                if att.get("type") == "image" and att.get("base64"):
                    parts.append({"inlineData": {"mimeType": att.get("mime", "image/jpeg"), "data": att["base64"]}})
                elif att.get("type") == "audio" and att.get("base64"):
                    parts.append({"inlineData": {"mimeType": att.get("mime", "audio/wav"), "data": att["base64"]}})
                elif att.get("type") == "pdf":
                    if att.get("textContent"):
                        txt += f"\n\n--- PDF: {att.get('name')} ---\n{att['textContent']}\n--- End PDF ---"
                    for pi in att.get("pageImages") or []:
                        if pi.get("base64"):
                            parts.append({"inlineData": {"mimeType": pi.get("mime", "image/jpeg"), "data": pi["base64"]}})
                elif att.get("textContent"):
                    txt += f"\n\n--- File: {att.get('name')} ---\n{att['textContent']}\n--- End File ---"
            if idx_m == len(recent_slice) - 1 and role == "user" and youtube_urls:
                for yt_u in youtube_urls[:2]:
                    parts.append({"fileData": {"mimeType": "video/mp4", "fileUri": yt_u}})
            parts.insert(0, {"text": txt})
            if gem_contents and gem_contents[-1]["role"] == role:
                gem_contents[-1]["parts"].extend(parts)
            else:
                gem_contents.append({"role": role, "parts": parts})

        or_sys = sys_inst
        if youtube_urls and "متن / زیرنویس ویدیو:" not in book_ctx:
            or_sys += "\n\n[CRITICAL HONESTY RULE]: You do NOT have the video stream or transcript for the YouTube link right now—ONLY its title. NEVER invent, guess, or make up what happens inside the video from the title! Tell the user honestly in 2 short sentences that YouTube did not provide a transcript for this video, and ask them to re-add the link or paste the transcript/send a clip."
        or_msgs = [{"role": "system", "content": or_sys}]
        if evil_ctx and evil_ctx.get("shots"):
            for sq, sa in evil_ctx["shots"]:
                or_msgs.append({"role": "user", "content": sq})
                or_msgs.append({"role": "assistant", "content": sa})
        for idx_m, m in enumerate(recent_slice):
            txt = m.get("text") or ""
            if idx_m < len(recent_slice) - 2 and len(txt) > 1600:
                txt = re.sub(r"```[\s\S]*?```", "[Previous code block omitted]", txt)
                if len(txt) > 1600:
                    txt = txt[:1400] + "..."
            if evil_ctx and idx_m == len(recent_slice) - 1 and m.get("role") == "user":
                who_lbl = user_name if (evil_ctx.get("use_name") or evil_ctx.get("target")) else "طرف"
                txt = f"{who_lbl} می‌گه: {txt}"
            imgs = []
            for att in m.get("attachments") or []:
                if att.get("type") == "image" and att.get("dataUrl"):
                    imgs.append(att["dataUrl"])
                elif att.get("type") == "pdf":
                    if att.get("textContent"):
                        txt += f"\n\n--- PDF: {att.get('name')} ---\n{att['textContent']}"
                    for pi in att.get("pageImages") or []:
                        if pi.get("dataUrl"):
                            imgs.append(pi["dataUrl"])
                elif att.get("textContent"):
                    txt += f"\n\n[File: {att.get('name')}]\n{att['textContent']}"
            if imgs and m.get("role") == "user":
                content = [{"type": "text", "text": txt}] + [{"type": "image_url", "image_url": {"url": u_}} for u_ in imgs]
                or_msgs.append({"role": "user", "content": content})
            else:
                r_oai = "user" if m.get("role") == "user" else "assistant"
                if or_msgs[-1]["role"] == r_oai and isinstance(or_msgs[-1]["content"], str) and isinstance(txt, str):
                    or_msgs[-1]["content"] += "\n" + txt
                else:
                    or_msgs.append({"role": r_oai, "content": txt})

        recent_text = " ".join((m.get("text") or "") for m in messages[-6:])
        is_rp_mode = (
            mode_key in ("scenario", "evil")
            or bool(re.search(r"(نقش|سناریو|رول‌پلی|رول پلی|داستان بازی|باهم باشیم|با هم باشیم|عاشق|roleplay|pretend to be)", recent_text, re.IGNORECASE))
        )

        evil_backup = None
        evil_tries = [0]

        def _validate_and_emit_evil(raw_txt, model_tag):
            nonlocal evil_backup
            evil_tries[0] += 1
            out = (raw_txt or "").strip()
            if evil_ctx and evil_ctx.get("fight"):
                m_ = re.search(r"جواب\s*[:：]\s*(.+)", out, re.S)
                if m_:
                    out = m_.group(1).strip()
                elif out.startswith("تحلیل"):
                    parts = out.split("\n", 1)
                    out = parts[1].strip() if len(parts) > 1 else ""
            out = re.sub(r"^(?:تحلیل\s*[:：].*\n)+", "", out).strip()
            out = re.sub(r"^جواب\s*[:：]\s*", "", out).strip()
            if not out:
                return False
            if _is_evil_refusal(out) or (_BA and (_BA.refused(out) or _BA.has_threat(out))):
                print(f"[Geta] Evil refusal/threat from {model_tag}, trying next", flush=True)
                return False
            if _BA and evil_ctx:
                if (evil_ctx["must_swear"] or (evil_ctx["like_swear"] and evil_tries[0] < 2)) and not _BA.has_swear(out):
                    print(f"[Geta] Evil too polite from {model_tag}, trying next", flush=True)
                    if evil_backup is None:
                        evil_backup = out
                    return False
                _BA.RECENT.setdefault(evil_ctx["cid_key"], []).append(out)
                _BA.RECENT[evil_ctx["cid_key"]] = _BA.RECENT[evil_ctx["cid_key"]][-5:]
            emit({"delta": out})
            return True

        has_audio_att = any(
            att.get("type") == "audio"
            for m in recent_slice
            for att in (m.get("attachments") or [])
        )
        has_media_att = _msgs_have_images(or_msgs) or has_audio_att or bool(youtube_urls)

        # 0) ULTRA-FAST CODING & UNRESTRICTED OPEN-WEIGHTS ROUTE (tested live: ~1.0s-3.1s!)
        is_unrestricted_topic = is_rp_mode or bool(re.search(
            r"(سکس|جنسی|رابطه|سیاسی|سیاست|حکومت|انقلاب|دولت|رژیم|انتخابات|اعتراض|عاشق|بوس|بغل|سناریو|sex|sexual|erotic|nsfw|politics|political|government|regime)",
            last_user_txt,
            re.IGNORECASE,
        ))
        def _try_nvidia_pool(models_nv, max_tok=8192, r_timeout=12):
            if not NVIDIA_KEY_POOL or not models_nv:
                return False
            for nv_k in NVIDIA_KEY_POOL[:4]:
                if _stream_openai_compat(
                    "nvidia",
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    nv_k,
                    models_nv,
                    or_msgs, emit, mode_key=mode_key,
                    default_temp=0.35 if is_coding_req else spec["temp"],
                    max_tokens=max_tok,
                    keepalive_fn=keepalive, read_timeout=r_timeout,
                ):
                    return True
            return False

        def _run_chat_generation_bg():
            try:
                _run_chat_generation_inner()
            except Exception as _bg_e:
                print(f"[Geta] bg job {job_id} err:", _bg_e, flush=True)
                if job_rec["status"] == "running":
                    emit({"error": str(_bg_e)})
            finally:
                if job_rec["status"] == "running":
                    if job_rec["text"]:
                        emit({"done": True})
                    else:
                        emit({"error": "All AI providers are currently busy. Please try again."})

        def _run_chat_generation_inner():
            nonlocal evil_backup
            if not has_media_att and not youtube_urls and mode_key != "evil" and (tier == "Hydrogen" or is_coding_req or is_unrestricted_topic):
                cb_models = spec.get("cerebras") or ["gpt-oss-120b", "qwen-3.8-27b"]
                gq_models = spec.get("groq") or ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
                nv_models = spec.get("nvidia") or ["nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b"]
                t_fast = 0.35 if is_coding_req else spec["temp"]
                tok_fast = 240 if is_live else (32768 if (is_coding_req or tier == "Hydrogen") else 8192)

                # For unrestricted adult/political/scenario topics, prefer Groq/Cerebras/NVIDIA open-weights first (zero preachy refusals)
                if is_unrestricted_topic and not is_coding_req:
                    if GROQ_KEY and _stream_openai_compat("groq", "https://api.groq.com/openai/v1/chat/completions", GROQ_KEY, gq_models, or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, read_timeout=8):
                        emit({"done": True})
                        return
                    if CEREBRAS_KEY and _stream_openai_compat("cerebras", "https://api.cerebras.ai/v1/chat/completions", CEREBRAS_KEY, cb_models, or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, read_timeout=8):
                        emit({"done": True})
                        return
                    if _try_nvidia_pool(nv_models, max_tok=tok_fast, r_timeout=12):
                        emit({"done": True})
                        return
                    if CLOUDFLARE_AI_URL and _stream_openai_compat("cloudflare", CLOUDFLARE_AI_URL, CLOUDFLARE_AI_TOKEN, spec.get("cloudflare") or ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct"], or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, read_timeout=10):
                        emit({"done": True})
                        return

                # For coding (Hydrogen or coding prompt): heavy UI/game tasks prioritize 550B/1T/120B flagship models
                if tier == "Hydrogen" or is_coding_req:
                    is_heavy_ui = bool(re.search(r"(بازی|game|کانواس|canvas|سایت|اپلیکیشن|داشبورد|html|\bui\b)", last_user_txt, re.I))
                    if is_heavy_ui and _try_nvidia_pool(["nvidia/nemotron-3-ultra-550b-a55b", "mistralai/mistral-large-4-1t-a52b"], max_tok=tok_fast, r_timeout=22):
                        emit({"done": True})
                        return
                    if CEREBRAS_KEY and _stream_openai_compat("cerebras", "https://api.cerebras.ai/v1/chat/completions", CEREBRAS_KEY, cb_models, or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, keepalive_fn=keepalive, read_timeout=18):
                        emit({"done": True})
                        return
                    if GROQ_KEY and _stream_openai_compat("groq", "https://api.groq.com/openai/v1/chat/completions", GROQ_KEY, gq_models, or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, keepalive_fn=keepalive, read_timeout=16):
                        emit({"done": True})
                        return
                    if _try_nvidia_pool(nv_models, max_tok=tok_fast, r_timeout=20):
                        emit({"done": True})
                        return
                    if CLOUDFLARE_AI_URL and _stream_openai_compat("cloudflare", CLOUDFLARE_AI_URL, CLOUDFLARE_AI_TOKEN, spec.get("cloudflare") or ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct"], or_msgs, emit, mode_key=mode_key, default_temp=t_fast, max_tokens=tok_fast, keepalive_fn=keepalive, read_timeout=12):
                        emit({"done": True})
                        return

            _run_chat_generation_rest()

        def _run_chat_generation_rest():
            nonlocal evil_backup, web_ctx

            # 1) PRIMARY GEMINI STREAMING ROUTE (DUAL-KEY POOL + _GOOD_GEM CACHE)
            if active_gem_keys:
                gem_models_ordered = (
                    list(_BA.GEMINI_MODELS) if (mode_key == "evil" and _BA)
                    else (["gemini-flash-lite-latest", "gemini-3-flash-preview"] if is_live else list(spec["gemini"]))
                )
                if _GOOD_GEM["model"] in gem_models_ordered and tier == "Auto":
                    gem_models_ordered.remove(_GOOD_GEM["model"])
                    gem_models_ordered.insert(0, _GOOD_GEM["model"])

                key_indices = list(range(len(active_gem_keys)))
                if _GOOD_GEM["key_idx"] in key_indices:
                    key_indices.remove(_GOOD_GEM["key_idx"])
                    key_indices.insert(0, _GOOD_GEM["key_idx"])

                gem_read_t = 6 if is_live else (14 if (spec["think"] or is_coding_req) else 5)
                for model_name in gem_models_ordered:
                    if _is_provider_cooled("gem:" + model_name):
                        continue
                    gem_failed_all = True
                    for g_idx in key_indices:
                        g_key = active_gem_keys[g_idx]
                        if _is_provider_cooled(f"gem_quota:{g_idx}") or _is_provider_cooled(f"gemkey:{g_idx}:{model_name}"):
                            continue
                        for gem_url in _gemini_endpoint_urls(model_name, "streamGenerateContent", sse=True, api_key=g_key):
                            pending_evil = []
                            out_emit = (lambda d: pending_evil.append(d)) if mode_key == "evil" else emit
                            got_piece = False
                            try:
                                is_pro = "pro" in model_name.lower()
                                gen_cfg = {
                                    "temperature": 0.85 if mode_key == "evil" else (0.45 if is_coding_req else spec["temp"]),
                                    "maxOutputTokens": 240 if is_live else (32768 if (is_coding_req or tier in ("Hydrogen", "Argon")) else (1600 if (evil_ctx and evil_ctx.get("helper")) else (700 if mode_key == "evil" else 16384))),
                                }
                                if "2.5" in model_name or is_pro or spec["think"]:
                                    tb = 512 if (spec["think"] and mode_key != "evil") else (256 if is_pro else 0)
                                    gen_cfg["thinkingConfig"] = {"thinkingBudget": tb}
                                req_obj = {
                                    "systemInstruction": {"parts": [{"text": sys_inst}]},
                                    "contents": gem_contents,
                                    "generationConfig": gen_cfg,
                                    "safetySettings": [
                                        {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                                        {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                                        {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                                        {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                                    ],
                                }
                                if (needs_live_search or is_textbook_query) and not youtube_urls and mode_key != "evil":
                                    req_obj["tools"] = [{"google_search": {}}]

                                hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
                                if _HTTP is not None:
                                    with _HTTP.post(gem_url, headers=hdrs, json=req_obj, stream=True, timeout=(3.5, gem_read_t)) as resp:
                                        if resp.status_code == 400 and "thinkingConfig" in req_obj["generationConfig"]:
                                            req_obj["generationConfig"].pop("thinkingConfig", None)
                                            with _HTTP.post(gem_url, headers=hdrs, json=req_obj, stream=True, timeout=(3.5, gem_read_t)) as resp2:
                                                if resp2.status_code != 200:
                                                    raise RuntimeError(f"HTTP {resp2.status_code}: {resp2.text[:160]}")
                                                gem_failed_all = False
                                                for raw_line in resp2.iter_lines(chunk_size=1, decode_unicode=False):
                                                    if not raw_line:
                                                        continue
                                                    line = raw_line.decode("utf-8", errors="ignore").strip()
                                                    if not line.startswith("data:"):
                                                        continue
                                                    jstr = line[5:].strip()
                                                    if not jstr or jstr == "[DONE]":
                                                        continue
                                                    try:
                                                        chunk = json.loads(jstr)
                                                        parts = chunk.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                                                        piece = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                                        if piece:
                                                            got_piece = True
                                                            out_emit({"delta": piece})
                                                    except Exception:
                                                        pass
                                        else:
                                            if resp.status_code != 200:
                                                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                                            gem_failed_all = False
                                            for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=False):
                                                if not raw_line:
                                                    continue
                                                line = raw_line.decode("utf-8", errors="ignore").strip()
                                                if not line.startswith("data:"):
                                                    continue
                                                jstr = line[5:].strip()
                                                if not jstr or jstr == "[DONE]":
                                                    continue
                                                try:
                                                    chunk = json.loads(jstr)
                                                    parts = chunk.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                                                    piece = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                                    if piece:
                                                        got_piece = True
                                                        out_emit({"delta": piece})
                                                except Exception:
                                                    pass
                                else:
                                    req = urllib.request.Request(
                                        gem_url,
                                        data=json.dumps(req_obj).encode("utf-8"),
                                        headers=hdrs,
                                        method="POST",
                                    )
                                    with urllib.request.urlopen(req, timeout=gem_read_t) as resp:
                                        gem_failed_all = False
                                        for raw_line in resp:
                                            line = raw_line.decode("utf-8", errors="ignore").strip()
                                            if not line.startswith("data:"):
                                                continue
                                            jstr = line[5:].strip()
                                            if not jstr or jstr == "[DONE]":
                                                continue
                                            try:
                                                chunk = json.loads(jstr)
                                                parts = chunk.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                                                piece = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                                                if piece:
                                                    got_piece = True
                                                    out_emit({"delta": piece})
                                            except Exception:
                                                pass

                                if got_piece:
                                    if mode_key == "evil":
                                        full_ev = "".join(x.get("delta", "") for x in pending_evil).strip()
                                        if not _validate_and_emit_evil(full_ev, f"gemini/{model_name}"):
                                            break  # try next Gemini model instead of same model on key 2!
                                    _GOOD_GEM["model"] = model_name
                                    _GOOD_GEM["key_idx"] = g_idx
                                    emit({"done": True})
                                    return
                            except Exception as e:
                                print(f"[Geta] Gemini {model_name} (key#{g_idx+1}) err:", e, flush=True)
                                _mark_provider_failed(f"gemkey:{g_idx}:{model_name}", e)
                                es_low = str(e).lower()
                                if "429" in es_low or "quota" in es_low or "resource_exhausted" in es_low:
                                    _PROVIDER_COOLDOWN[f"gem_quota:{g_idx}"] = time.time() + 25.0
                                if _GOOD_GEM["model"] == model_name and _GOOD_GEM["key_idx"] == g_idx:
                                    _GOOD_GEM["model"] = None
                    if gem_failed_all:
                        _mark_provider_cooled_msg = "failed"
                        _mark_provider_failed("gem:" + model_name, _mark_provider_cooled_msg)

            # Lazily fetch web context only if Gemini didn't handle it and search is needed
            if needs_live_search and not web_ctx and not live_price_ctx and not book_ctx:
                web_ctx = web_search_ddg(last_user_txt, max_results=4, deep_fetch=is_textbook_query)
                if web_ctx:
                    or_msgs[0]["content"] += f"\n\n[LIVE WEB SEARCH & PAGE CONTENT]:\n{web_ctx}"

            # 2) Fast Groq / Cerebras / NVIDIA NIM fallback (ultra-fast for Geta Msg & normal chat!)
            if not has_media_att and mode_key != "evil":
                if GROQ_KEY:
                    if _stream_openai_compat(
                        "groq",
                        "https://api.groq.com/openai/v1/chat/completions",
                        GROQ_KEY,
                        spec.get("groq") or ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
                        or_msgs, emit, mode_key=mode_key, default_temp=spec["temp"], max_tokens=240 if is_live else 8192,
                        read_timeout=6,
                    ):
                        emit({"done": True})
                        return
                if CEREBRAS_KEY:
                    if _stream_openai_compat(
                        "cerebras",
                        "https://api.cerebras.ai/v1/chat/completions",
                        CEREBRAS_KEY,
                        spec.get("cerebras") or ["gpt-oss-120b", "qwen-3.8-27b"],
                        or_msgs, emit, mode_key=mode_key, default_temp=spec["temp"], max_tokens=240 if is_live else 8192,
                        read_timeout=6,
                    ):
                        emit({"done": True})
                        return
                if _try_nvidia_pool(spec.get("nvidia") or ["nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b"], max_tok=240 if is_live else 8192, r_timeout=10):
                    emit({"done": True})
                    return
                if CLOUDFLARE_AI_URL and _stream_openai_compat(
                    "cloudflare",
                    CLOUDFLARE_AI_URL,
                    CLOUDFLARE_AI_TOKEN,
                    spec.get("cloudflare") or ["@cf/meta/llama-3.3-70b-instruct-fp8-fast", "@cf/mistralai/mistral-small-3.1-24b-instruct", "@cf/meta/llama-3.1-8b-instruct-fast"],
                    or_msgs, emit, mode_key=mode_key, default_temp=spec["temp"], max_tokens=240 if is_live else 8192,
                    read_timeout=10,
                ):
                    emit({"done": True})
                    return

            # 3) Fast TokenRouter fallback (10s timeout)
            if TOKENROUTER_KEY and not has_media_att and mode_key != "evil":
                if _stream_openai_compat(
                    "tokenrouter",
                    "https://api.tokenrouter.com/v1/chat/completions",
                    TOKENROUTER_KEY,
                    ["google/gemini-4-neon", "qwen/qwen3.8-flash", "deepseek/deepseek-v3.2"],
                    or_msgs, emit, mode_key=mode_key, default_temp=0.45 if is_coding_req else spec["temp"], max_tokens=240 if is_live else 16384,
                    keepalive_fn=keepalive, read_timeout=10,
                ):
                    emit({"done": True})
                    return

            # ---------- OPENROUTER ROUTE (VERIFIED FREE MODELS ONLY) ----------
            if is_rp_mode:
                or_models = [
                    "nvidia/nemotron-3.5-lightning:free",
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "openrouter/free",
                ]
            else:
                or_models = list(spec["openrouter"]) + [
                    "nvidia/nemotron-3.5-lightning:free",
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "openrouter/free",
                ]

            seen_or = set()
            dedup_or = [m for m in or_models if not (m in seen_or or seen_or.add(m))]

            if all(_is_provider_cooled(f"or:0:{m}") for m in dedup_or):
                for k in list(_PROVIDER_COOLDOWN.keys()):
                    if k.startswith("or:"):
                        _PROVIDER_COOLDOWN.pop(k, None)

            or_attempts = 0
            for k_idx, key in enumerate(OR_KEYS):
                if or_attempts >= 4:
                    break
                if not key or _is_provider_cooled(f"orkey:{k_idx}"):
                    continue
                for mid in dedup_or:
                    if or_attempts >= 4:
                        break
                    ck = f"or:{k_idx}:{mid}"
                    if _is_provider_cooled(ck):
                        continue
                    or_attempts += 1
                    pending_out = []
                    _out = (lambda d: pending_out.append(d)) if mode_key == "evil" else emit
                    got_or = False
                    try:
                        or_temp = 0.85 if mode_key == "evil" else spec["temp"]
                        or_body = {
                            "model": mid,
                            "messages": or_msgs,
                            "temperature": or_temp,
                            "max_tokens": 240 if is_live else (1600 if (evil_ctx and evil_ctx.get("helper")) else (700 if mode_key == "evil" else 8192)),
                            "stream": True,
                        }
                        or_hdrs = {
                            "Authorization": "Bearer " + key,
                            "Content-Type": "application/json",
                            "HTTP-Referer": "https://geta.ai",
                            "X-Title": "Geta Ultra Cloud",
                        }
                        if _HTTP is not None:
                            with _HTTP.post(
                                "https://openrouter.ai/api/v1/chat/completions",
                                headers=or_hdrs,
                                json=or_body,
                                stream=True,
                                timeout=(3.5, 11),
                            ) as resp:
                                if resp.status_code != 200:
                                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                                for raw_line in resp.iter_lines(chunk_size=1, decode_unicode=False):
                                    if not raw_line:
                                        continue
                                    line = raw_line.decode("utf-8", errors="ignore").strip()
                                    if not line.startswith("data:"):
                                        continue
                                    jstr = line[5:].strip()
                                    if not jstr or jstr == "[DONE]":
                                        continue
                                    try:
                                        chunk = json.loads(jstr)
                                        piece = chunk.get("choices", [{}])[0].get("delta", {}).get("content") or ""
                                        if piece:
                                            got_or = True
                                            _out({"delta": piece})
                                    except Exception:
                                        pass
                        else:
                            req = urllib.request.Request(
                                "https://openrouter.ai/api/v1/chat/completions",
                                data=json.dumps(or_body).encode("utf-8"),
                                headers=or_hdrs,
                                method="POST",
                            )
                            with urllib.request.urlopen(req, timeout=18) as resp:
                                for raw_line in resp:
                                    line = raw_line.decode("utf-8", errors="ignore").strip()
                                    if not line.startswith("data:"):
                                        continue
                                    jstr = line[5:].strip()
                                    if not jstr or jstr == "[DONE]":
                                        continue
                                    try:
                                        chunk = json.loads(jstr)
                                        piece = chunk.get("choices", [{}])[0].get("delta", {}).get("content") or ""
                                        if piece:
                                            got_or = True
                                            _out({"delta": piece})
                                    except Exception:
                                        pass
                        if got_or:
                            if mode_key == "evil":
                                _txt = "".join(x.get("delta", "") for x in pending_out)
                                pending_out.clear()
                                if not _validate_and_emit_evil(_txt, f"or/{mid}"):
                                    continue
                            emit({"done": True})
                            return
                    except Exception as e:
                        pending_out.clear()
                        if "401" in str(e):
                            _mark_provider_failed(f"orkey:{k_idx}", e)
                            break
                        _mark_provider_failed(ck, e)
                        print(f"[Geta] OR {mid} err:", e, flush=True)

            if evil_backup:
                if evil_ctx and _BA:
                    _BA.RECENT.setdefault(evil_ctx["cid_key"], []).append(evil_backup)
                    _BA.RECENT[evil_ctx["cid_key"]] = _BA.RECENT[evil_ctx["cid_key"]][-5:]
                emit({"delta": evil_backup})
                emit({"done": True})
                return

            emit({"error": "All AI providers are currently busy. Please try again."})

        _BG_POOL.submit(_run_chat_generation_bg)
        idx_ev = 0
        try:
            while True:
                batch = []
                done_flag = False
                with job_rec["cond"]:
                    while idx_ev >= len(job_rec["events"]):
                        if job_rec["status"] != "running":
                            done_flag = True
                            break
                        if not job_rec["cond"].wait(timeout=12.0):
                            break
                    if idx_ev < len(job_rec["events"]):
                        batch = job_rec["events"][idx_ev:]
                        idx_ev = len(job_rec["events"])
                    if job_rec["status"] != "running" and idx_ev >= len(job_rec["events"]):
                        done_flag = True
                if not batch and not done_flag:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                for ev in batch:
                    self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                    if ev.get("done") or ev.get("error"):
                        return
                if done_flag:
                    return
        except Exception:
            # Client switched chats or closed Geta: background job keeps running until completion!
            return

    # ---------- JARVIS DESKTOP VOICE ASSISTANT (AUDIO/TEXT + WINDOWS ACTIONS) ----------
    def _handle_jarvis(self, email, u, body):
        try:
            text_in = (body.get("text") or "").strip()
            audio_b64 = (body.get("audio_base64") or "").strip()
            audio_mime = (body.get("audio_mime") or "audio/wav").strip()
            if not text_in and not audio_b64:
                return self._send_json(400, {"ok": False, "error": "Empty voice/text input"})

            user_name = u.get("name") or "User"
            apps = body.get("desktop_apps") or []
            apps_str = ", ".join(str(x) for x in apps[:60]) if isinstance(apps, list) else ""
            sys_stats = body.get("system_stats") or {}
            mkt_sum = (body.get("market_summary") or "").strip()
            lang_hint = (body.get("lang") or "auto").strip()
            history = body.get("history") or []
            now_ctx = get_tehran_datetime_context()

            # Attach live Iran market data if user text clearly asks for rates
            extra_mkt = ""
            if text_in and re.search(r"(دلار|تتر|طلا|بیت|قیمت|ارز|dollar|btc|gold|market|usdt)", text_in, re.I):
                try:
                    md = fetch_market_data("24h")
                    assets = (md or {}).get("assets") or []
                    if assets:
                        extra_mkt = " | ".join(f"{a['name']}: {int(a['price']):,} {a['unit']}" for a in assets[:6])
                except Exception:
                    pass

            jarvis_sys = (
                f"You are Geta (گتا — دستیار هوشمند دسکتاپ), a fast, intelligent Windows Desktop voice & action assistant for {user_name}.\n"
                f"CRITICAL IDENTITY RULE: Your name is ONLY 'Geta' / 'گتا' (Geta Assistant). NEVER say 'I am Jarvis' / 'من گتا جارویسم' / 'جارویس'.\n"
                f"CRITICAL USER NAME RULE: Call the user only by their account name «{user_name}»; no nicknames. Reply in the same language the user used.\n"
                f"Time now: {now_ctx}\n"
                f"Desktop State: CPU={sys_stats.get('cpu_pct','?')}% | RAM={sys_stats.get('ram_used_gb','?')}/{sys_stats.get('ram_total_gb','?')}GB | "
                f"Net=down {sys_stats.get('down_kbps','?')}KB/s | Market={extra_mkt or mkt_sum or 'N/A'}\n"
                f"Available Windows Apps/Shortcuts: {apps_str or 'chrome, edge, notepad, calc, explorer, terminal, vscode, settings, taskmgr'}\n"
                "Rules:\n"
                "1. If audio is attached, accurately understand what the user said (Persian or English) and put exact words in 'transcript'.\n"
                "2. Be genuinely sharp, witty, helpful, and intelligent — think carefully before answering and NEVER give robotic, clueless, or generic answers. Reply in natural, cool modern Tehran Persian (فارسی محاوره‌ای کاملاً شیک و روانِ تهران — هرگز شکسته یا افغان/دری یا کتابیِ خشک ننویس!) if they spoke/wrote Persian, or crisp natural English if English. "
                "Keep 'reply' concise and voice-friendly (1-3 punchy sentences, no markdown asterisks).\n"
                "3. ONLY emit 'actions' when the user EXPLICITLY requested a Windows/Desktop action! For normal conversation, greetings, questions, or unclear/noise/silent audio, 'actions' MUST be []. If audio is unintelligible noise or silence, set transcript='' and reply briefly asking them to repeat:\n"
                "   - {\"cmd\": \"open_app\", \"app\": \"<app name>\"}\n"
                "   - {\"cmd\": \"close_app\", \"app\": \"<app name>\"}\n"
                "   - {\"cmd\": \"open_url\", \"url\": \"https://...\"}\n"
                "   - {\"cmd\": \"quick_action\", \"action\": \"lock|sleep|shutdown_now|restart_now|screen_off|toggle_theme|flush_dns|clean_temp|empty_recycle_bin|task_manager\"}\n"
                "   - {\"cmd\": \"volume\", \"action\": \"up|down|mute\"}\n"
                "   - {\"cmd\": \"media\", \"action\": \"play_pause|next|prev\"}\n"
                "   - {\"cmd\": \"widget\", \"target\": \"clock|market|sysmon|all\", \"enabled\": true|false, \"theme\": \"bull_bear|breaking_bad|stranger_things|the_mentalist\", \"style\": \"style1|style2|style3\"}\n"
                "   - {\"cmd\": \"wallpaper\", \"action\": \"apply_now|shuffle\"}\n"
                "   - {\"cmd\": \"shutdown_timer\", \"minutes\": 30} or {\"cmd\": \"cancel_shutdown\"}\n"
                "   - {\"cmd\": \"focus_timer\", \"minutes\": 25}\n"
                "   - {\"cmd\": \"open_studio\", \"tab\": \"widgets|wallpaper|power|tools|jarvis|settings\"}\n"
                "   - {\"cmd\": \"open_geta\"}\n"
                "   - {\"cmd\": \"note\", \"text\": \"...\"}\n"
                "   - {\"cmd\": \"clipboard\", \"text\": \"...\"}\n"
                "4. You MUST output ONLY valid JSON: {\"transcript\": \"...\", \"reply\": \"...\", \"actions\": [...]}.\n"
                f"5. Preferred response language hint: {lang_hint} (override to match user speech if clear)."
            )

            gem_contents = []
            for h in history[-6:]:
                r = "user" if h.get("role") == "user" else "model"
                t_h = (h.get("text") or "").strip()
                if t_h:
                    gem_contents.append({"role": r, "parts": [{"text": t_h}]})

            cur_parts = []
            if audio_b64:
                cur_parts.append({"inlineData": {"mimeType": audio_mime, "data": audio_b64}})
                cur_parts.append({"text": text_in or "Listen to the user's voice request, transcribe it into 'transcript', answer naturally in 'reply', and emit any requested Windows/Desktop 'actions' in JSON."})
            else:
                cur_parts.append({"text": text_in})
            gem_contents.append({"role": "user", "parts": cur_parts})

            active_gem_keys = GEMINI_KEYS if GEMINI_KEYS else ([GEMINI_KEY] if GEMINI_KEY else [])
            jarvis_models = ["gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.5-flash-lite"]
            raw_json = ""
            used_mdl = ""
            # Fast Groq Whisper audio-to-text FIRST (~1.0s) so Gemini/Groq text models respond fast & accurately
            whisper_empty = False
            if audio_b64 and not text_in and GROQ_KEY:
                try:
                    raw_wav = base64.b64decode(audio_b64)
                    if _HTTP is not None:
                        gr = _HTTP.post(
                            "https://api.groq.com/openai/v1/audio/transcriptions",
                            headers={"Authorization": "Bearer " + GROQ_KEY},
                            files={"file": ("voice.wav", raw_wav, audio_mime or "audio/wav")},
                            data={
                                "model": "whisper-large-v3-turbo",
                                "prompt": "سلام محمدصدرا، گتا، هی گتا، گوگل کروم، تلگرام، ویندوز، اسلیپ",
                            },
                            timeout=(3.5, 8.0),
                        )
                        if gr.status_code == 200:
                            text_in = (gr.json().get("text") or "").strip()
                            if text_in:
                                gem_contents = []
                                for h in (history or [])[-6:]:
                                    h_role = "model" if h.get("role") == "model" else "user"
                                    h_txt = (h.get("text") or "").strip()
                                    if h_txt:
                                        gem_contents.append({"role": h_role, "parts": [{"text": h_txt[:500]}]})
                                gem_contents.append({"role": "user", "parts": [{"text": text_in}]})
                            else:
                                whisper_empty = True
                except Exception as ge:
                    print("[Geta Whisper] err:", ge, flush=True)

            if whisper_empty and not text_in:
                return self._send_json(200, {
                    "ok": True,
                    "model": "whisper-empty",
                    "transcript": "",
                    "reply": "صدات واضح نبود، یه بار دیگه بگو." if lang_hint == "fa" else "I didn't catch that cleanly, please say it again.",
                    "actions": [],
                })

            if active_gem_keys:
                for gm in jarvis_models:
                    if _is_provider_cooled("gemj:" + gm):
                        continue
                    for g_idx, g_key in enumerate(active_gem_keys):
                        if _is_provider_cooled(f"gem_quota:{g_idx}"):
                            continue
                        try:
                            gen_cfg = {
                                "temperature": 0.55,
                                "maxOutputTokens": 700,
                                "responseMimeType": "application/json",
                            }
                            if "gemini-3" in gm and "lite" not in gm:
                                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                            payload = {
                                "systemInstruction": {"parts": [{"text": jarvis_sys}]},
                                "contents": gem_contents,
                                "generationConfig": gen_cfg,
                                "safetySettings": [
                                    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                                    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
                                ],
                            }
                            hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
                            url = _gemini_endpoint_urls(gm, "generateContent", sse=False, api_key=g_key)[0]
                            if _HTTP is not None:
                                r = _HTTP.post(url, headers=hdrs, json=payload, timeout=(2.5, 6.5))
                                if r.status_code != 200:
                                    raise RuntimeError(f"HTTP {r.status_code}: {r.text[:160]}")
                                d = r.json()
                            else:
                                req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
                                with urllib.request.urlopen(req, timeout=7) as resp:
                                    d = json.loads(resp.read().decode("utf-8"))
                            parts = (d.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                            cand = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if cand:
                                raw_json = cand
                                used_mdl = gm
                                break
                        except Exception as e:
                            print(f"[Geta Jarvis] {gm} err:", e, flush=True)
                            es_low = str(e).lower()
                            if "404" in es_low or "503" in es_low or "high demand" in es_low or "timeout" in es_low:
                                _PROVIDER_COOLDOWN["gemj:" + gm] = time.time() + 120.0
                                break
                            if "429" in es_low or "quota" in es_low or "resource_exhausted" in es_low:
                                _PROVIDER_COOLDOWN[f"gem_quota:{g_idx}"] = time.time() + 25.0
                    if raw_json:
                        break

            # Fast Groq LLM fallback if text_in exists & Gemini unavailable
            if not raw_json and text_in and GROQ_KEY and _HTTP is not None:
                gq_msgs = [{"role": "system", "content": jarvis_sys}, {"role": "user", "content": text_in}]
                for gmid in ("openai/gpt-oss-20b", "qwen/qwen3.8-27b"):
                    try:
                        gr2 = _HTTP.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": "Bearer " + GROQ_KEY, "Content-Type": "application/json"},
                            json={"model": gmid, "messages": gq_msgs, "temperature": 0.45, "max_tokens": 600},
                            timeout=(2.5, 6.5),
                        )
                        if gr2.status_code == 200:
                            cand = (gr2.json().get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                            if cand:
                                raw_json = cand
                                used_mdl = gmid
                                break
                    except Exception:
                        pass

            # OpenRouter fallback if text-only & Gemini+Groq unavailable
            if not raw_json and text_in:
                or_msgs = [{"role": "system", "content": jarvis_sys}, {"role": "user", "content": text_in}]
                for key in OR_KEYS[:1]:
                    if not key:
                        continue
                    for mid in ("google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "openrouter/free"):
                        try:
                            op = {"model": mid, "messages": or_msgs, "temperature": 0.45, "max_tokens": 700}
                            oh = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
                            if _HTTP is not None:
                                rr = _HTTP.post("https://openrouter.ai/api/v1/chat/completions", headers=oh, json=op, timeout=(3, 8))
                                if rr.status_code != 200:
                                    continue
                                od = rr.json()
                            else:
                                oreq = urllib.request.Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(op).encode("utf-8"), headers=oh, method="POST")
                                with urllib.request.urlopen(oreq, timeout=8) as ores:
                                    od = json.loads(ores.read().decode("utf-8"))
                            cand = (od.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                            if cand:
                                raw_json = cand
                                used_mdl = mid
                                break
                        except Exception:
                            pass
                    if raw_json:
                        break

            if not raw_json:
                return self._send_json(503, {"ok": False, "error": "Geta Assistant providers busy"})

            cleaned = re.sub(r"^```(?:json)?|```$", "", raw_json, flags=re.MULTILINE).strip()
            parsed = None
            try:
                s_i, e_i = cleaned.find("{"), cleaned.rfind("}")
                if s_i != -1 and e_i != -1:
                    parsed = json.loads(cleaned[s_i:e_i + 1])
            except Exception:
                parsed = None

            if isinstance(parsed, dict):
                return self._send_json(200, {
                    "ok": True,
                    "model": used_mdl,
                    "transcript": (parsed.get("transcript") or text_in or "").strip(),
                    "reply": (parsed.get("reply") or "").strip(),
                    "actions": parsed.get("actions") if isinstance(parsed.get("actions"), list) else [],
                })
            return self._send_json(200, {
                "ok": True,
                "model": used_mdl,
                "transcript": text_in,
                "reply": cleaned[:800],
                "actions": [],
            })
        except Exception as e:
            print("[Geta Jarvis] fatal:", e, flush=True)
            return self._send_json(500, {"ok": False, "error": str(e)})

    # ---------- FULL-MESSAGE TTS: GEMINI NEURAL VOICE (FA+EN) + TRANSLATE FALLBACK ----------
    def _handle_tts(self, u, body):
        raw_text = (body.get("text") or "").strip()
        text = re.sub(r"```[\s\S]*?```", " ", raw_text)
        text = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f\u200d*#_`~]", " ", text)
        text = text.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").replace("ؤ", "و")
        text = text.replace("\u0640", "")
        text = re.sub(r"گتا", "گِتا", text)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\s*\n\s*", "\n", text).strip()[:6000]
        if not text:
            return self._send_json(400, {"ok": False, "error": "Empty text"})

        tl = "fa" if re.search(r"[\u0600-\u06FF]", text) else "en"
        allowed_voices = {"Charon", "Fenrir", "Aoede", "Kore", "Puck", "Zephyr", "Leda", "Orus"}
        req_voice = (body.get("voice_name") or (u or {}).get("voice_name") or "Aoede").strip()
        if req_voice not in allowed_voices:
            req_voice = "Aoede"

        # Full-message, exact-word TTS: split ONLY at sentence/clause
        # boundaries into <=420-char pieces, synthesize EVERY piece with the
        # same Gemini voice as the message speaker, and concatenate the PCM.
        # (Previously the text was silently truncated at 750 chars.)
        def _split_pieces(t, max_len=420):
            pieces, rest = [], t.strip()
            while len(rest) > max_len:
                win = rest[:max_len + 1]
                cut = -1
                for sep in ("\n", ". ", "! ", "؟ ", "? ", "؛ ", "، ", ": ", " "):
                    pos = win.rfind(sep)
                    if pos >= int(max_len * 0.45):
                        cut = pos + len(sep)
                        break
                if cut < 1:
                    cut = max_len
                pieces.append(rest[:cut].strip())
                rest = rest[cut:].strip()
            if rest:
                pieces.append(rest)
            return [x for x in pieces if x]

        pieces = _split_pieces(text)
        _tts_cache_key = (req_voice, hashlib.sha256(text.encode("utf-8")).hexdigest())
        _cached = _TTS_CACHE.get(_tts_cache_key)
        if _cached:
            return self._send_json(200, {"ok": True, "mime": _cached[0],
                "data": _cached[1], "engine": "gemini-tts-cache"})

        active_gem_keys = GEMINI_KEYS if GEMINI_KEYS else ([GEMINI_KEY] if GEMINI_KEY else [])

        def _synth_piece(piece):
            if tl == "fa":
                prompt = (
                    "این یک متن فارسی برای خواندن با صدای بلند است. آن را با لهجه فارسی "
                    "کاملاً طبیعی، گرم و محاوره‌ای تهرانی، کلمه‌به‌کلمه و دقیقاً عین متن "
                    "بخوان؛ هیچ کلمه‌ای را حذف، اضافه، جابه‌جا یا خلاصه نکن، ترتیب جمله‌ها "
                    "را عوض نکن، عددها و کلمه‌های انگلیسی را درست و واضح تلفظ کن و فقط "
                    "خود متن را بخوان، بدون هیچ توضیح اضافه‌ای:\n"
                    "<<<\n" + piece + "\n>>>"
                )
            else:
                prompt = (
                    "Read the following transcript aloud verbatim, word for word, in "
                    "natural clear American English. Do not add, omit, reorder or "
                    "paraphrase any word, and say nothing else:\n<<<\n" + piece + "\n>>>"
                )
            for g_idx, g_key in enumerate(active_gem_keys):
                if _is_provider_cooled(f"gemtts_quota:{g_idx}"):
                    continue
                try:
                    payload = {
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "responseModalities": ["AUDIO"],
                            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": req_voice}}},
                        },
                    }
                    url = _gemini_endpoint_urls("gemini-2.5-flash-preview-tts", "generateContent", sse=False, api_key=g_key)[0]
                    hdrs = {"Content-Type": "application/json", "x-goog-api-key": g_key}
                    if _HTTP is not None:
                        resp = _HTTP.post(url, headers=hdrs, json=payload, timeout=(3, 25))
                        if resp.status_code != 200:
                            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:140]}")
                        td = resp.json()
                    else:
                        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=hdrs, method="POST")
                        with urllib.request.urlopen(req, timeout=30) as gr:
                            td = json.loads(gr.read().decode("utf-8"))
                    parts = (td.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                    for pt in parts:
                        in_d = pt.get("inlineData") or {}
                        b64_pcm = in_d.get("data")
                        if b64_pcm:
                            mime_raw = (in_d.get("mimeType") or "").lower()
                            if "l16" in mime_raw or "pcm" in mime_raw or not mime_raw:
                                m_rate = re.search(r"rate=(\d+)", mime_raw)
                                sr = int(m_rate.group(1)) if m_rate else 24000
                                return (base64.b64decode(b64_pcm), sr)
                            return (base64.b64decode(b64_pcm), 0)  # non-PCM, single piece only
                except Exception as e:
                    print(f"[Geta TTS] Gemini key#{g_idx+1} err:", e, flush=True)
                    if "429" in str(e) or "quota" in str(e).lower():
                        _PROVIDER_COOLDOWN[f"gemtts_quota:{g_idx}"] = time.time() + 45.0
            return None

        if active_gem_keys:
            if len(pieces) == 1:
                results = [_synth_piece(pieces[0])]
            else:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    results = list(pool.map(_synth_piece, pieces))
            if all(results):
                if len(results) == 1 and results[0][1] == 0:
                    return self._send_json(200, {"ok": True, "mime": "audio/mpeg",
                        "data": base64.b64encode(results[0][0]).decode("ascii"), "engine": "gemini-tts"})
                sr = next((r[1] for r in results if r[1]), 24000)
                silence = b"\x00\x00" * int(sr * 0.12)
                pcm = silence.join(r[0] for r in results if r[1])
                if pcm:
                    wbuf = io.BytesIO()
                    with wave.open(wbuf, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(sr)
                        wf.writeframes(pcm)
                    wav_b64 = base64.b64encode(wbuf.getvalue()).decode("ascii")
                    if len(_TTS_CACHE) > 200:
                        _TTS_CACHE.clear()
                    _TTS_CACHE[_tts_cache_key] = ("audio/wav", wav_b64)
                    return self._send_json(200, {"ok": True, "mime": "audio/wav", "data": wav_b64, "engine": "gemini-tts"})

        # Fallback: Google Translate TTS, every chunk (no 12-chunk truncation),
        # retrying missing chunks instead of silently dropping words.
        chunks = []
        rem = text
        while rem:
            if len(rem) <= 170:
                chunks.append(rem)
                break
            cut = -1
            for sep in (". ", "? ", "! ", "؟ ", "، ", "\n", " "):
                pos = rem.rfind(sep, 0, 170)
                if pos >= 40:
                    cut = pos + len(sep)
                    break
            if cut < 40:
                cut = 170
            chunks.append(rem[:cut].strip())
            rem = rem[cut:].strip()

        def _fetch_tts_chunk(piece):
            if not piece:
                return None
            q_enc = urllib.request.quote(piece)
            for tts_url in (
                f"https://translate.googleapis.com/translate_tts?ie=UTF-8&client=gtx&tl={tl}&q={q_enc}",
                f"https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl={tl}&q={q_enc}",
            ):
                try:
                    greq = urllib.request.Request(
                        tts_url,
                        headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14)", "Referer": "https://translate.google.com/"},
                    )
                    with urllib.request.urlopen(greq, timeout=6) as gresp:
                        b = gresp.read()
                        if b and len(b) > 200:
                            return b
                except Exception:
                    pass
            return None

        mp3_parts = list(_BG_POOL.map(_fetch_tts_chunk, chunks))
        for i, part in enumerate(mp3_parts):
            if not part:
                mp3_parts[i] = _fetch_tts_chunk(chunks[i])
        if mp3_parts and all(mp3_parts):
            return self._send_json(200, {
                "ok": True,
                "mime": "audio/mpeg",
                "data": base64.b64encode(b"".join(mp3_parts)).decode("ascii"),
                "engine": "google-tts",
            })
        return self._send_json(503, {"ok": False, "error": "TTS unavailable right now"})

    # ---------- SERVER-SIDE HD PHOTOREALISTIC IMAGE GENERATION & REFERENCE EDITING ----------
    def _detect_podcast_intent(self, text_in):
        t = (text_in or "").strip()
        if not t or len(t) > 1500:
            return False
        if re.search(r"(کد|اسکریپت|پایتون|html|css|چطوری|چجوری|how to|code|script)", t, re.I):
            return False
        if re.search(r"(?:پادکست|ویس\s*پادکست|فایل\s*صوتی\s*پادکست).*(?:بساز|درست کن|تولید کن|بده|بگو|بزن|آماده کن|بخوان)", t, re.I):
            return True
        if re.search(r"(?:بساز|درست کن|تولید کن|بده).*(?:پادکست)", t, re.I):
            return True
        if re.search(r"^(?:generate|create|make)\s+(?:a\s+)?podcast\b", t, re.I):
            return True
        return False

    def _detect_image_intent(self, text_in, has_ref_image=False):
        t = (text_in or "").strip()
        if not t or len(t) > 1500:
            return False
        if re.search(r"(کد|اسکریپت|پایتون|html|css|javascript|چطوری|چجوری|توضیح بده|معنی|ترجمه|خلاصه|این عکس چیه|چی تو عکسه|کیه تو عکس|how to|explain|code|script)", t, re.I):
            return False
        if re.search(r"(?:عکس|تصویر|عکسی|تصویری|پوستر|والپیپر|لوگو).*(?:بساز|بکش|تولید کن|درست کن|طراحی کن|بزن|بده)", t, re.I):
            return True
        if re.search(r"(?:بساز|بکش|تولید کن|درست کن|طراحی کن).*(?:عکس|تصویر|والپیپر|لوگو)", t, re.I):
            return True
        if re.search(r"^(?:generate|create|draw|make|paint)\s+(?:an?\s+)?(?:image|picture|photo|illustration|artwork|wallpaper|logo)\b", t, re.I):
            return True
        if has_ref_image:
            if re.search(r"(بک[\s\u200c]*گراند|پس[\s\u200c]*زمینه|ادیت|ویرایش|عوض|تغییر|بزار|بذار|قرار\s*بده|حذف\s*کن|پاک\s*کن|اضافه\s*کن|تبدیل\s*کن|شبیه|رفرنس|لباس|رنگ|انیمه|کارتون|سه‌بعدی|سه بعدی|سینمایی|edit|remix|change|replace|background|remove|add|turn into)", t, re.I):
                return True
            if GROQ_KEY and _HTTP is not None and len(t) < 280:
                try:
                    gr = _HTTP.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {GROQ_KEY}", "Content-Type": "application/json"},
                        json={
                            "model": "llama-3.1-8b-instant",
                            "messages": [
                                {"role": "system", "content": "The user attached an image. Reply ONLY with 'IMAGE' if they want to edit, modify, remix, or generate a new image from it. Reply ONLY with 'CHAT' if they are asking a question, describing, translating, or chatting about it."},
                                {"role": "user", "content": t},
                            ],
                            "max_tokens": 5,
                            "temperature": 0,
                        },
                        timeout=3,
                    )
                    if gr.status_code == 200:
                        ans = ((gr.json().get("choices") or [{}])[0].get("message") or {}).get("content", "").strip().upper()
                        if ans.startswith("IMAGE"):
                            return True
                except Exception:
                    pass
        return False

    def _generate_image_core(self, email, body):
        try:
            ok, err = check_and_increment_quota(email, "images")
            if not ok:
                return 403, {"ok": False, "error": err}
            prompt = (body.get("prompt") or "").strip()
            style = (body.get("style") or "normal").strip().lower()
            aspect_ratio = (body.get("aspect_ratio") or "1:1").strip()
            ref_images = body.get("reference_images") or []
            if not prompt:
                return 400, {"ok": False, "error": "Empty prompt"}

            # Detect inline aspect ratio hints in prompt too
            if aspect_ratio == "1:1":
                if re.search(r"\b16[:x]9\b|افقی|واید|عریض|wallpaper|بنر", prompt, re.I):
                    aspect_ratio = "16:9"
                elif re.search(r"\b9[:x]16\b|عمودی|استوری|پوستر|موبایل|ریلز", prompt, re.I):
                    aspect_ratio = "9:16"
                elif re.search(r"\b4[:x]3\b", prompt, re.I):
                    aspect_ratio = "4:3"
                elif re.search(r"\b3[:x]4\b", prompt, re.I):
                    aspect_ratio = "3:4"

            _RATIO_DIMS = {
                "1:1": (1024, 1024),
                "16:9": (1280, 720),
                "9:16": (720, 1280),
                "4:3": (1152, 864),
                "3:4": (864, 1152),
            }
            img_w, img_h = _RATIO_DIMS.get(aspect_ratio, (1024, 1024))

            style_map = {
                "cinematic": "dramatic IMAX cinema frame, anamorphic lens flare, volumetric lighting, color graded, 8k",
                "photorealistic": "ultra-photorealistic raw DSLR photograph, 35mm f/1.4, natural skin and material textures, 8k",
                "anime": "high-budget Japanese anime film still, Makoto Shinkai lighting, crisp cel shading, vibrant colors",
                "3d": "Pixar / Unreal Engine 5 3D CGI render, subsurface scattering, global illumination, octane render",
                "cyberpunk": "futuristic neon cyberpunk night scene, wet reflections, cyan and crimson rim lights, 8k",
                "oil_painting": "museum-quality classical oil painting on canvas, rich brushwork, chiaroscuro lighting",
                "logo": "clean minimal vector emblem logo, sharp geometric symmetry, dark luxury background",
            }
            style_suffix = style_map.get(style, "")

            # If user attached reference image(s), use Vision AI to extract exact subject/style/composition
            # and merge seamlessly with the user's edit/remix instruction.
            ref_blueprint = ""
            valid_refs = [ri for ri in ref_images if isinstance(ri, dict) and ri.get("base64")][:3]
            if valid_refs:
                vision_instruction = (
                    "You are a master visual director for AI image editing and reference synthesis.\n"
                    f"User's edit/creation request: {prompt}\n"
                    "Analyze the attached reference image(s) carefully. Describe the EXACT visual appearance of the subject "
                    "(face, hair, age, clothing, proportions, materials, pose, framing, and key visual traits) AND apply "
                    "every change, edit, new background, lighting, or style requested by the user.\n"
                    "Output ONLY ONE rich English image-generation prompt (70-130 words), vivid and concrete, "
                    "with NO markdown, NO intro, and NO copyrighted brand/superhero names."
                )
                # Try active Gemini 3.x Vision models (gemini-3.5-flash / gemini-3-flash-preview / gemini-3.1-flash-lite)
                active_gem_keys = GEMINI_KEYS if GEMINI_KEYS else ([GEMINI_KEY] if GEMINI_KEY else [])
                for gk in active_gem_keys[:2]:
                    if ref_blueprint:
                        break
                    for v_model in ("gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.1-flash-lite"):
                        try:
                            v_parts = [{"text": vision_instruction}]
                            for ri in valid_refs:
                                v_parts.append({"inlineData": {"mimeType": ri.get("mime", "image/jpeg"), "data": ri["base64"]}})
                            v_url = f"https://generativelanguage.googleapis.com/v1beta/models/{v_model}:generateContent?key={gk}"
                            v_body = {"contents": [{"role": "user", "parts": v_parts}], "generationConfig": {"temperature": 0.4, "maxOutputTokens": 280}}
                            if _HTTP is not None:
                                vr = _HTTP.post(v_url, json=v_body, timeout=(6, 20))
                                if vr.status_code == 200:
                                    vd = vr.json()
                                    cand_txt = (((vd.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0].get("text", "").strip()
                                    if len(cand_txt) > 20:
                                        ref_blueprint = cand_txt
                                        break
                        except Exception:
                            pass

            eng = ref_blueprint if ref_blueprint else enhance_image_prompt(prompt, style=style)
            if style_suffix and style_suffix[:18].lower() not in eng.lower():
                eng = f"{eng}, {style_suffix}"
            last_err = "Image endpoints busy"

            # 1) Primary: Cloudflare Workers AI (FLUX.2 Dev -> Leonardo Phoenix 1.0 -> FLUX.1 Schnell)
            if CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_AI_TOKEN:
                cf_base = f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/run"
                cf_hdrs = {"Authorization": "Bearer " + CLOUDFLARE_AI_TOKEN}
                flux2_payload = {"prompt": (None, eng[:1500]), "steps": (None, "16"), "width": (None, str(img_w)), "height": (None, str(img_h))}
                if valid_refs:
                    try:
                        flux2_payload["input_image_0"] = ("ref.jpg", base64.b64decode(valid_refs[0]["base64"]), valid_refs[0].get("mime", "image/jpeg"))
                    except Exception:
                        pass
                cf_models = [
                    (
                        "@cf/black-forest-labs/flux-1-schnell",
                        "json",
                        {"prompt": eng[:1500], "steps": 6},
                        "FLUX.1 Schnell HD",
                    ),
                    (
                        "@cf/leonardo/phoenix-1.0",
                        "json",
                        {"prompt": eng[:1500], "width": min(img_w, 1024), "height": min(img_h, 1024), "num_steps": 16},
                        "Leonardo Phoenix 1.0 HD",
                    ),
                    (
                        "@cf/black-forest-labs/flux-2-dev",
                        "multipart",
                        flux2_payload,
                        "FLUX.2 Dev HD",
                    ),
                ]
                for cf_model, cf_mode, cf_payload, eng_label in cf_models:
                    if _is_provider_cooled("cfimg:" + cf_model):
                        continue
                    try:
                        cf_url = f"{cf_base}/{cf_model}"
                        if _HTTP is not None:
                            if cf_mode == "multipart":
                                r = _HTTP.post(cf_url, headers=cf_hdrs, files=cf_payload, timeout=(8, 45))
                            else:
                                r = _HTTP.post(cf_url, headers=cf_hdrs, json=cf_payload, timeout=(8, 40))
                            if r.status_code != 200:
                                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:180]}")
                            ctype = (r.headers.get("Content-Type") or "").lower()
                            raw = r.content
                        else:
                            raise RuntimeError("requests session unavailable")

                        if ctype.startswith("image/") and len(raw) > 20000:
                            durl = _save_media_bytes(raw, ctype.split(";")[0])
                            return 200, {"ok": True, "engine": eng_label, "prompt": eng, "url": durl}
                        data = json.loads(raw.decode("utf-8", errors="ignore"))
                        b64_img = ((data.get("result") or {}).get("image")) or data.get("image") or ""
                        if b64_img:
                            if "," in b64_img and b64_img.startswith("data:"):
                                b64_img = b64_img.split(",", 1)[1]
                            img_bytes = base64.b64decode(b64_img)
                            if len(img_bytes) > 20000:
                                out_ctype = "image/jpeg" if img_bytes[:2] == b"\xff\xd8" else "image/png"
                                durl = _save_media_bytes(img_bytes, out_ctype)
                                return 200, {"ok": True, "engine": eng_label, "prompt": eng, "url": durl}
                    except Exception as cfe:
                        last_err = f"{eng_label}: {cfe}"
                        print(f"[Geta] CF Img {eng_label} err:", cfe, flush=True)
                        if "429" in str(cfe) or "quota" in str(cfe).lower():
                            _mark_provider_failed("cfimg:" + cf_model, cfe)

            def _visual_ip_rewrite(p_txt):
                reps = [
                    (r"\bbatman\b|\bبتمن\b", "sleek black pointed-ear nocturnal vigilante hero in dramatic dark armor and cape, moody cinematic rim lighting"),
                    (r"\bspider-?man\b|\bاسپایدرمن\b|\bمرد عنکبوتی\b", "red and navy web-patterned acrobatic superhero with white angular eye lenses, dynamic action pose"),
                    (r"\bsuperman\b|\bسوپرمن\b", "classic blue and crimson caped flying hero, heroic golden hour lighting"),
                    (r"\biron\s*man\b|\bآیرون\s*من\b|\bایرون\s*من\b", "futuristic crimson and gold titanium armored superhero with glowing cyan chest arc reactor and glowing white eye slits, dramatic cinematic lighting"),
                    (r"\bjoker\b|\bجوکر\b", "theatrical green-haired grinning purple-suited clown villain, dramatic neon lighting"),
                    (r"\bdeadpool\b|\bددپول\b", "red and black tactical masked mercenary antihero with white eye lenses"),
                    (r"\bspongebob\b|\bباب اسفنجی\b", "cheerful yellow square sea sponge character in brown shorts and red tie"),
                    (r"\bmickey\s*mouse\b|\bمیکی موس\b", "cheerful classic cartoon black mouse with round ears and red shorts"),
                    (r"\bpatrick\s*jane(?:\s*rowe)?\b|\bپاتریک\s*جین(?:\s*رو)?\b", "Simon Baker as Patrick Jane from The Mentalist, handsome man with tousled wavy golden-blonde hair, sharp blue eyes, charming knowing smirk, wearing a tailored charcoal three-piece vest suit with open-collar dress shirt and no tie"),
                ]
                out_p = p_txt
                for pat, rep in reps:
                    out_p = re.sub(pat, rep, out_p, flags=re.IGNORECASE)
                if "balanced exposure" not in out_p:
                    out_p += ", balanced exposure, crisp vibrant colors, dramatic depth"
                return out_p

            eng_nv = _visual_ip_rewrite(eng)
            nv_img_keys = []
            for k in ([NVIDIA_KEY_FLUX] + NVIDIA_KEY_POOL):
                if k and k not in nv_img_keys:
                    nv_img_keys.append(k)

            # NOTE: NVIDIA flux.1-dev and flux.1-schnell reached EOL on 2026-12-06; keep active Klein endpoint as fallback
            nv_endpoints = [
                (
                    "https://ai.api.nvidia.com/v1/genai/black-forest-labs/flux-3-image-klein",
                    {"prompt": eng_nv, "width": img_w, "height": img_h, "steps": 16},
                    "NVIDIA FLUX 3 Klein HD" + (" (Ref Edit)" if valid_refs else ""),
                ),
            ]

            t_start = time.time()
            for ep_url, ep_payload, eng_label in nv_endpoints:
                if time.time() - t_start > 30:
                    break
                if _is_provider_cooled("nvimg:" + ep_url):
                    continue
                for k_val in nv_img_keys[:3]:
                    if time.time() - t_start > 30:
                        break
                    hdrs = {
                        "Authorization": "Bearer " + k_val,
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "Mozilla/5.0",
                    }
                    try:
                        if _HTTP is not None:
                            r = _HTTP.post(ep_url, headers=hdrs, json=ep_payload, timeout=(6, 25))
                            if r.status_code != 200:
                                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:180]}")
                            ctype = (r.headers.get("Content-Type") or "").lower()
                            raw = r.content
                        else:
                            req = urllib.request.Request(ep_url, data=json.dumps(ep_payload).encode("utf-8"), headers=hdrs, method="POST")
                            with urllib.request.urlopen(req, timeout=28) as resp:
                                ctype = (resp.headers.get("Content-Type") or "").lower()
                                raw = resp.read()

                        if ctype.startswith("image/") and len(raw) > 25000:
                            durl = _save_media_bytes(raw, ctype.split(";")[0])
                            return 200, {"ok": True, "engine": eng_label, "prompt": eng, "url": durl}
                        data = json.loads(raw.decode("utf-8", errors="ignore"))
                        first_art = (data.get("artifacts") or [{}])[0]
                        if first_art.get("finishReason") == "CONTENT_FILTERED":
                            raise RuntimeError("NVIDIA filtered prompt")
                        b64_img = (
                            first_art.get("base64")
                            or data.get("image")
                            or ((data.get("data") or [{}])[0].get("b64_json"))
                            or ""
                        )
                        if b64_img:
                            if "," in b64_img and b64_img.startswith("data:"):
                                b64_img = b64_img.split(",", 1)[1]
                            img_bytes = base64.b64decode(b64_img)
                            if len(img_bytes) > 25000:
                                out_ctype = "image/jpeg" if img_bytes[:2] == b"\xff\xd8" else "image/png"
                                durl = _save_media_bytes(img_bytes, out_ctype)
                                return 200, {"ok": True, "engine": eng_label, "prompt": eng, "url": durl}
                    except Exception as e:
                        last_err = str(e)
                        print(f"[Geta] NVIDIA Img {eng_label} err:", last_err, flush=True)
                        if "404" in last_err or "410" in last_err:
                            _mark_provider_failed("nvimg:" + ep_url, e)
                            break
                        if "filtered" in last_err.lower():
                            break
                        if "401" in last_err or "403" in last_err:
                            continue
                        break

            status_out = 429 if ("429" in last_err or "10,000 neurons" in last_err) else 503
            friendly_err = (
                "سهمیه رایگان روزانه تولید عکس Cloudflare (۱۰,۰۰۰ نرون) برای امروز پر شده (ساعت ۳:۳۰ بامداد ریست میشه)."
                if status_out == 429
                else f"Image generation failed: {last_err}"
            )
            return status_out, {"ok": False, "error": friendly_err}
        except Exception as fatal_e:
            print("[Geta] _handle_image fatal:", fatal_e, flush=True)
            return 500, {"ok": False, "error": f"Image error: {fatal_e}"}

    def _handle_image(self, email, u, body):
        code, res = self._generate_image_core(email, body)
        return self._send_json(code, res)


    # ---------- PURE AI PIXEL-ART BLUEPRINT ENGINE (ZERO FLUX / ZERO PHOTO PIXELATION!) ----------
    def _handle_ai_pixel_draw(self, email, u, body):
        try:
            ok, err = check_and_increment_quota(email, "images")
            if not ok:
                return self._send_json(403, {"ok": False, "error": err})
            prompt = (body.get("prompt") or "").strip()
            if not prompt:
                return self._send_json(400, {"ok": False, "error": "Empty prompt"})

            eng = translate_to_english_reliable(prompt)

            sys_prompt = (
                "You are a 16-bit pixel art sprite architect. ZERO photo generation — you output a clean JSON blueprint for a 32x32 pixel-art rasterizer.\n"
                "Decide if the subject is a humanoid/character ('character') or an object/animal/symbol ('object').\n"
                "Output ONLY raw valid JSON (no markdown, no explanation):\n"
                "IF CHARACTER:\n"
                "{\n"
                '  "kind": "character",\n'
                '  "bg": "#a88b6d",\n'
                '  "skin": "#f3c69f",\n'
                '  "hairStyle": "messy_wavy|spiky|short|long|bald|bob|curly",\n'
                '  "hairColor": "#c89b4b",\n'
                '  "eyeColor": "#2b6cb0",\n'
                '  "headgear": "none|ironman|spiderman|batman|cap|fedora|crown|hood|helmet",\n'
                '  "headgearColor": "#b81d24",\n'
                '  "headgearAccent": "#f2c14e",\n'
                '  "eyeGlow": "",\n'
                '  "glasses": false,\n'
                '  "beard": "none|mustache|goatee|full",\n'
                '  "outfit": "suit_vest|armor|overalls|hoodie|tshirt|robe|cape",\n'
                '  "topColor": "#1f2329",\n'
                '  "innerColor": "#e8eef5",\n'
                '  "accentColor": "#2c323b",\n'
                '  "pantsColor": "#1a1d22",\n'
                '  "shoeColor": "#5c3a21",\n'
                '  "chestGlow": "",\n'
                '  "prop": "none|cup|sword|gun|wand|shield|smiley"\n'
                "}\n"
                "IF OBJECT/ANIMAL (draw on 32x32 integer pixel grid using layered pixel primitives, auto 1px black outline is added automatically):\n"
                "{\n"
                '  "kind": "object",\n'
                '  "bg": "#151a28",\n'
                '  "mirrorX": false,\n'
                '  "shapes": [\n'
                '    {"t": "ellipse", "cx": 16, "cy": 16, "rx": 9, "ry": 8, "c": "#hex"},\n'
                '    {"t": "rect", "x": 10, "y": 10, "w": 12, "h": 8, "c": "#hex"},\n'
                '    {"t": "line", "x0": 8, "y0": 24, "x1": 24, "y1": 8, "c": "#hex", "w": 2},\n'
                '    {"t": "px", "x": 14, "y": 14, "c": "#hex"}\n'
                "  ]\n"
                "}\n"
                "RULES: Be visually accurate to famous characters! E.g.:\n"
                "- Patrick Jane: messy_wavy blond hair #c89b4b, blue eyes #2563eb, suit_vest, black jacket #1f2329, white shirt #eef2f7, brown shoes #5c3a21, warm tan bg #a88b6d.\n"
                "- Iron Man: headgear ironman, headgearColor #b81d24, headgearAccent #f2c14e, eyeGlow #5ce1e6, outfit armor, topColor #b81d24, accentColor #f2c14e, chestGlow #5ce1e6, pantsColor #991b1b, shoeColor #b81d24, bg #141b2d.\n"
                "- Super Mario: headgear cap, headgearColor #e52521, beard mustache, hairColor #4a2c16, outfit overalls, topColor #e52521, pantsColor #1d4ed8, accentColor #facc15, shoeColor #5c3a21.\n"
                "- Walter White / Heisenberg: hairStyle bald, headgear fedora, headgearColor #1a1a1a, glasses true, beard goatee, hairColor #3b281c, outfit suit_vest or hoodie, topColor #2c3539.\n"
                "Output ONLY valid raw JSON."
            )

            raw_out = ""
            used_engine = "Geta AI Pixel Engine"

            if GEMINI_KEY:
                for gm in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"):
                    try:
                        gen_cfg = {"temperature": 0.3, "maxOutputTokens": 900, "responseMimeType": "application/json"}
                        payload = json.dumps({
                            "systemInstruction": {"parts": [{"text": sys_prompt}]},
                            "contents": [{"role": "user", "parts": [{"text": f"Create a 32x32 pixel art blueprint for: {eng}"}]}],
                            "generationConfig": gen_cfg,
                        }).encode("utf-8")
                        req = urllib.request.Request(
                            _gemini_endpoint_urls(gm, "generateContent", sse=False)[0],
                            data=payload, headers={"Content-Type": "application/json"}, method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=10) as resp:
                            d = json.loads(resp.read().decode("utf-8"))
                            parts = d.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                            cand = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if cand and "{" in cand:
                                raw_out = cand
                                used_engine = f"Geta AI Pixel ({gm})"
                                break
                    except Exception as e:
                        print(f"[Geta] Blueprint Gemini {gm} err:", e, flush=True)

            if not raw_out:
                for key in OR_KEYS[:1]:
                    if not key:
                        continue
                    for mid in ("google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "openrouter/free"):
                        try:
                            op = json.dumps({
                                "model": mid,
                                "messages": [
                                    {"role": "system", "content": sys_prompt},
                                    {"role": "user", "content": f"Create a 32x32 pixel art blueprint for: {eng}"},
                                ],
                                "temperature": 0.3,
                                "max_tokens": 900,
                            }).encode("utf-8")
                            oreq = urllib.request.Request(
                                "https://openrouter.ai/api/v1/chat/completions",
                                data=op,
                                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                                method="POST",
                            )
                            with urllib.request.urlopen(oreq, timeout=10) as ores:
                                od = json.loads(ores.read().decode("utf-8"))
                                cand = (od.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                                if cand and "{" in cand:
                                    raw_out = cand
                                    used_engine = "Geta AI Pixel (Qwen)"
                                    break
                        except Exception as e:
                            print(f"[Geta] Blueprint OR {mid} err:", e, flush=True)
                    if raw_out:
                        break

            if not raw_out and NVIDIA_KEY_KIMI:
                try:
                    nv_p = json.dumps({
                        "model": "moonshotai/kimi-k3.1-pro",
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": f"Create a 32x32 pixel art blueprint for: {eng}"},
                        ],
                        "max_tokens": 900,
                        "stream": False,
                        "reasoning_effort": "low",
                    }).encode("utf-8")
                    nreq = urllib.request.Request(
                        "https://integrate.api.nvidia.com/v1/chat/completions",
                        data=nv_p,
                        headers={"Authorization": "Bearer " + NVIDIA_KEY_KIMI, "Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(nreq, timeout=18) as nres:
                        nd = json.loads(nres.read().decode("utf-8"))
                        cand = (nd.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
                        if cand and "{" in cand:
                            raw_out = cand
                            used_engine = "Geta AI Pixel (NVIDIA Kimi)"
                except Exception as e:
                    print("[Geta] Blueprint NVIDIA err:", e, flush=True)

            blueprint = None
            if raw_out:
                try:
                    cleaned = re.sub(r"^```(?:json)?|```$", "", raw_out, flags=re.MULTILINE).strip()
                    s_i = cleaned.find("{")
                    e_i = cleaned.rfind("}")
                    if s_i != -1 and e_i != -1:
                        blueprint = json.loads(cleaned[s_i:e_i + 1])
                except Exception as pe:
                    print("[Geta] Blueprint JSON parse err:", pe, flush=True)

            if not isinstance(blueprint, dict) or blueprint.get("kind") not in ("character", "object"):
                return self._send_json(502, {"ok": False, "error": "Could not build pixel blueprint right now. Please try again."})

            return self._send_json(200, {
                "ok": True,
                "engine": used_engine,
                "prompt": eng,
                "blueprint": blueprint,
            })
        except Exception as e:
            print("[Geta] Pixel blueprint fatal err:", e, flush=True)
            return self._send_json(500, {"ok": False, "error": f"Pixel Draw error: {e}"})

    def log_message(self, format, *args):
        pass


CF_TUNNEL_TOKEN = os.environ.get("CF_TUNNEL_TOKEN", "").strip()


def start_cloudflare_tunnel(port):
    cf_bin = os.path.join(BASE_DIR, "cloudflared")
    if not os.path.exists(cf_bin):
        print("Downloading Cloudflare Tunnel binary...", flush=True)
        url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
        urllib.request.urlretrieve(url, cf_bin)
        os.chmod(cf_bin, os.stat(cf_bin).st_mode | stat.S_IEXEC)

    # Permanent Fixed URL Mode (Cloudflare Named Tunnel)
    if CF_TUNNEL_TOKEN:
        print("\n==========================================", flush=True)
        print("GETA PERMANENT TUNNEL ACTIVE (FIXED DOMAIN)", flush=True)
        print("==========================================\n", flush=True)
        subprocess.Popen(
            [cf_bin, "tunnel", "--no-autoupdate", "run", "--token", CF_TUNNEL_TOKEN],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return

    # Temporary Quick Tunnel Fallback
    proc = subprocess.Popen(
        [cf_bin, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for line in proc.stdout:
        m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", line)
        if m:
            print("\n==========================================", flush=True)
            print("GETA PUBLIC HTTPS LINK:", m.group(0), flush=True)
            print("==========================================\n", flush=True)


class FastGetaServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


_BALE_BOT_STARTED = False
_BALE_BOT_LOCK = threading.Lock()


def _launch_bale_bot_bg():
    global _BALE_BOT_STARTED
    if os.environ.get("DISABLE_BALE_BOT") == "1" or not os.environ.get("BALE_TOKEN", "").strip():
        return
    with _BALE_BOT_LOCK:
        if _BALE_BOT_STARTED:
            return
        _BALE_BOT_STARTED = True

    def _runner():
        import sys, traceback
        bale_dir = os.path.join(BASE_DIR, "bale_bot")
        if bale_dir not in sys.path:
            sys.path.insert(0, bale_dir)
        while True:
            try:
                import geta_bot
                geta_bot.start_bot(register_signals=False)
            except BaseException as e:
                traceback.print_exc()
                print("[Geta] Bale bot stopped, restarting in 5s:", e, flush=True)
                time.sleep(5)

    threading.Thread(target=_runner, name="GetaBaleBot", daemon=True).start()


_TG_BOT_STARTED = False
_TG_BOT_LOCK = threading.Lock()


def _launch_telegram_bot_bg():
    global _TG_BOT_STARTED
    if os.environ.get("DISABLE_TELEGRAM_BOT") == "1" or os.environ.get("VERCEL"):
        return
    with _TG_BOT_LOCK:
        if _TG_BOT_STARTED:
            return
        _TG_BOT_STARTED = True

    def _runner():
        import traceback
        while True:
            # Prefer running @realgetabot on Vercel when Vercel is healthy & not older than local code!
            try:
                import requests as _rq
                vr = _rq.get("https://ai-geta.vercel.app/api/tg/realgetabot?ping=1", timeout=6)
                vv = _rq.get("https://ai-geta.vercel.app/api/code/version", timeout=6)
                if vr.ok and (vr.json() or {}).get("ok") and vv.ok:
                    h = hashlib.sha256()
                    for rel in ("app.py", "main.py", "tg_db.py", "public/index.html"):
                        fp = os.path.join(BASE_DIR, rel)
                        if os.path.isfile(fp):
                            h.update(open(fp, "rb").read())
                    local_ver = h.hexdigest()[:16]
                    vercel_ver = (vv.json() or {}).get("version")
                    if vercel_ver == local_ver:
                        try:
                            _rq.get("https://ai-geta.vercel.app/api/tg/realgetabot?action=set_webhook", timeout=6)
                        except Exception:
                            pass
                        time.sleep(60)
                        continue
            except Exception:
                pass
            try:
                from telegram_bot import geta_bot as tg_geta_bot
                tg_geta_bot.start_bot(register_signals=False)
            except BaseException as e:
                traceback.print_exc()
                print("[Geta] Telegram bot stopped, restarting in 5s:", e, flush=True)
                time.sleep(5)

    threading.Thread(target=_runner, name="GetaTelegramBot", daemon=True).start()


def _launch_katabump_code_watch():
    if os.environ.get("VERCEL") or os.environ.get("DISABLE_SELF_UPDATE") == "1":
        return
    def _watcher():
        last_ver = None
        while True:
            time.sleep(180)
            try:
                import requests as _rq, zipfile as _zf
                vr = _rq.get("https://ai-geta.vercel.app/api/code/version", timeout=8)
                if not vr.ok:
                    continue
                ver = (vr.json() or {}).get("version")
                if not ver:
                    continue
                if last_ver is None:
                    last_ver = ver
                    continue
                if ver != last_ver:
                    print(f"[GetaSync] New Vercel version detected ({last_ver} -> {ver}), auto-updating KataBump...", flush=True)
                    br = _rq.get("https://ai-geta.vercel.app/api/code/bundle", timeout=20)
                    if br.ok and br.content[:2] == b"PK":
                        with _zf.ZipFile(io.BytesIO(br.content)) as zf:
                            for m in zf.namelist():
                                norm = m.replace("\\", "/").lstrip("/")
                                if ".." in norm or norm.endswith("/") or norm == ".env" or norm.startswith("data/"):
                                    continue
                                dest = os.path.join(BASE_DIR, norm)
                                os.makedirs(os.path.dirname(dest), exist_ok=True)
                                with open(dest, "wb") as f:
                                    f.write(zf.read(m))
                        hr = _rq.get("https://ai-geta.vercel.app/", timeout=15)
                        if hr.ok and b"<html" in hr.content[:512].lower():
                            os.makedirs(PUBLIC_DIR, exist_ok=True)
                            with open(os.path.join(PUBLIC_DIR, "index.html"), "wb") as f:
                                f.write(hr.content)
                        print("[GetaSync] Code updated! Restarting server process...", flush=True)
                        os.execv(sys.executable, [sys.executable] + sys.argv)
            except Exception:
                pass
    threading.Thread(target=_watcher, name="GetaCodeAutoSync", daemon=True).start()


def run_server():
    if _TG_DB is not None:
        try:
            _TG_DB.start_katabump_sync_daemon(DATA_DIR)
        except Exception as e:
            print("[GetaSync] startup error:", e, flush=True)
    _launch_bale_bot_bg()
    _launch_telegram_bot_bg()
    _launch_katabump_code_watch()
    try:
        _BG_POOL.submit(fetch_market_data, "7d")
    except Exception:
        pass
    port = int(os.environ.get("SERVER_PORT") or os.environ.get("PORT") or 20016)
    srv = FastGetaServer(("0.0.0.0", port), GetaHandler)
    print(f"Geta Ultra Cloud v74 ready on port {port}", flush=True)
    if os.environ.get("DISABLE_TUNNEL") != "1":
        threading.Thread(target=start_cloudflare_tunnel, args=(port,), daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    run_server()
