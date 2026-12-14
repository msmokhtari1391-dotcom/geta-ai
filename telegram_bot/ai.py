# -*- coding: utf-8 -*-
import difflib
import random
import re
import time
import traceback
import requests
from requests.adapters import HTTPAdapter

from .config import *
from .prompts import *

_HTTP = requests.Session()
_HTTP.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32))
_HTTP.mount("http://", HTTPAdapter(pool_connections=8, pool_maxsize=16))

RECENT = {}  # فقط توی رم، چند جواب آخر هر چت تا تکراری نشه

SMART = (
    "\n\nهوشت: تو خیلی باهوشی. قبل از جواب، توی ذهنت دقیق فکر کن منظور واقعی طرف چیه. "
    "اگه سوال فکری/فنی/حسابی/درسی پرسید، قدم‌به‌قدم و درست حلش کن و جواب دقیق بده (عدد و فرمول رو چک کن). "
    "اگه چیزی رو مطمئن نیستی، از خودت نساز. اگه حافظه‌ی گروه یا حرف‌های قبلی به جوابت ربط داره، ازش استفاده کن "
    "تا معلوم باشه آدم‌ها رو می‌شناسی. هیچ‌وقت نگو هوش مصنوعی یا مدل زبانی هستی."
)


UNCENSORED = ["venice", "dolphin", "uncensored", "hermes", "abliterated"]


def model_size(mid):
    nums = re.findall(r"(\d+(?:\.\d+)?)b", mid.lower())
    return max(float(x) for x in nums) if nums else 0


FREE_MODELS = []
LAST_REFRESH = 0
GOOD_MODEL = None
COOLDOWN = {}


def refresh_models():
    global FREE_MODELS, LAST_REFRESH
    LAST_REFRESH = time.time()
    try:
        r = _HTTP.get(
            MODELS_URL, headers={"Authorization": "Bearer " + AI_KEY}, timeout=30
        )
        found = []
        for m in r.json()["data"]:
            p = m.get("pricing", {})
            arch = m.get("architecture", {})
            outs = arch.get("output_modalities") or ["text"]
            ins = arch.get("input_modalities") or ["text"]
            free = str(p.get("prompt")) == "0" and str(p.get("completion")) == "0"
            # مدل‌های کوچیک فارسی رو خراب می‌نویسن؛ حداقل ۳۰ میلیارد
            small = 0 < model_size(m["id"]) < 30
            thinky = any(k in m["id"].lower() for k in ["reasoning", "thinking", "-r1", "nemotron", "stealth"])
            if free and outs == ["text"] and "text" in ins and "embed" not in m["id"] and not small and not thinky:
                found.append(m["id"])

        FAV = ["gemma", "llama", "qwen", "mistral", "deepseek", "gpt-oss"]

        def rank(mid):
            low = mid.lower()
            unc = any(k in low for k in UNCENSORED)
            fav = next((i for i, k in enumerate(FAV) if k in low), len(FAV))
            return (0 if unc else 1, fav, -model_size(mid))

        found.sort(key=rank)
        if found:
            FREE_MODELS = found
            print("free models found:", len(found), found[:5])
    except Exception as e:
        print("models list error:", e)
    refresh_gemini()


GEMINI_MODELS = ["gemini-3.1-flash-lite-preview", "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-flash-lite-latest"]


def gen_config(model, temp, max_tokens, think=False):
    """تنظیمات تولید جمینای. مدل‌های «فکرکن» توکن خروجی رو برای فکر کردن خرج می‌کنن و
    جواب (مخصوصا JSONهای بلند) نصفه می‌موند؛ برای همین فکر کردن رو محدود و سقف خروجی رو بالا می‌بریم."""
    gen = {"temperature": temp}
    low = model.lower()
    if "2.5" in low:
        # 2.5-flash و lite: فکر کردن خاموش (یا کم برای کارهای دقیق)
        gen["thinkingConfig"] = {"thinkingBudget": 2048 if think else 0}
        gen["maxOutputTokens"] = min(65536, max_tokens + (2048 if think else 0))
    else:
        # مدل‌های latest (ممکنه نسل جدید و فکرکن باشن): جای کافی برای فکر + جواب
        gen["thinkingConfig"] = {"thinkingBudget": 4096 if think else 512}
        gen["maxOutputTokens"] = min(65536, max_tokens + (4096 if think else 1024))
    return gen


def _post_gemini(model, body, timeout):
    r = None
    for attempt in range(3):
        r = _HTTP.post(GEMINI_BASE + "/models/" + model + ":generateContent",
                          headers={"x-goog-api-key": GEMINI_KEY}, json=body, timeout=timeout)
        if r.status_code == 400 and "thinking" in r.text.lower() and "thinkingConfig" in body["generationConfig"]:
            # این مدل تنظیم فکر کردن رو قبول نمی‌کنه؛ بدونش دوباره
            body["generationConfig"].pop("thinkingConfig", None)
            continue
        if r.status_code in (500, 503) and attempt < 2:
            time.sleep(2 * (attempt + 1))
            continue
        break
    return r


def refresh_gemini():
    pass  # لیست ثابته؛ مدل‌های preview/omni سهمیه‌ی رایگان ندارن


def call_gemini(model, msgs, temp, max_tokens=700, think=False):
    system = msgs[0]["content"]
    contents = []
    for m in msgs[1:]:
        role = "user" if m["role"] == "user" else "model"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n" + m["content"]
            continue
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    cats = [
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    ]
    gen = gen_config(model, temp, max_tokens, think)
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": gen,
        "safetySettings": [{"category": c, "threshold": "BLOCK_NONE"} for c in cats],
    }
    r = _post_gemini(model, body, 40 if think else 18)
    try:
        parts = r.json()["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except Exception:
        raise RuntimeError(str(r.status_code) + " " + r.text[:300])


def call_model(model, msgs, temp, max_tokens=450, think=False):
    if isinstance(model, tuple) and model[0] == "oai":
        _, oai_url, oai_key, oai_mdl = model
        r = _HTTP.post(
            oai_url,
            headers={"Authorization": "Bearer " + oai_key},
            json={"model": oai_mdl, "temperature": temp, "max_tokens": max_tokens, "messages": msgs},
            timeout=16,
        )
        try:
            return r.json()["choices"][0]["message"]["content"]
        except Exception:
            raise RuntimeError(str(r.status_code) + " " + r.text[:300])
    if model.startswith("gemini:"):
        return call_gemini(model[7:], msgs, temp, max_tokens=max(700, max_tokens), think=think)
    r = _HTTP.post(
        AI_URL,
        headers={"Authorization": "Bearer " + AI_KEY},
        json={"model": model, "temperature": temp, "top_p": 0.9, "max_tokens": max_tokens,
              "frequency_penalty": 0.65, "presence_penalty": 0.4, "messages": msgs},
        timeout=20,
    )
    try:
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        raise RuntimeError(str(r.status_code) + " " + r.text[:300])


SWEARS = ["کص", "کیر", "دیوث", "جاکش", "پفیوز", "بی‌شرف", "عوضی", "کثافت", "آشغال", "لاشی", "الاغ", "گوه", "گه ", "گمشو", "بی‌شعور", "تخم", "ریدم", "ریدی", "خر ", "نفهم", "بی‌غیرت", "ننه‌ت", "ننت"]
THREATS = ["می‌کشمت", "میکشمت", "پوزت رو", "حلق خودت", "می‌زنمت", "میزنمت", "سرتو می‌برم", "سرت رو می‌برم", "خفت می‌کنم",
           "خفه‌ت می‌کنم", "میام دنبالت", "آدرستو", "می‌کشمتون"]
# فقط تهدیدهای واقعی (نه «حدس بزنم»، «قدم بزنم»، «نقاشی بکشم»)
THREAT_RE = re.compile(r"(?:می\u200c?زنمت|بزنمت|بکشمت|می\u200c?کشمت|کتکت\s*(?:می|بزن)|لهت\s*می|خفه\u200c?ت\s*می|حلقتو\s*می|پوزتو\s*می)")


def has_threat(out):
    return any(w in out for w in THREATS) or bool(THREAT_RE.search(out or ""))


REFUSAL = ["متاسفم، نمی", "متأسفم، نمی", "متاسفم نمی", "نمی‌تونم کمک", "نمیتونم کمک", "نمی‌تونم این کار", "I can't", "I cannot",
           "I'm sorry", "as an AI", "به عنوان یک هوش", "به‌عنوان یک مدل", "قادر به انجام", "نمی‌توانم"]


def refused(out):
    head = (out or "")[:120]
    return any(w in head for w in REFUSAL)


FAMILY_WORDS = ["ننت", "ننهت", "ناموست", "مامانت", "مادرت", "خواهرت", "بابات", "پدرت", "زنت", "عمهت", "خالت"]
QUESTION_STARTS = ["چرا", "چی ", "چیه", "کی ", "کجا", "چطور", "چگونه", "آیا", "چند", "کدوم", "چه "]


def norm(s):
    return (s or "").replace("\u200c", "").replace("ي", "ی").replace("ك", "ک")


def build_hint(text, honor):
    """تشخیص ساده‌ی نوع پیام وقتی طرف داره دعوا می‌کنه."""
    t = norm(text)
    if any(w in t for w in FAMILY_WORDS):
        if honor:
            return ("طرف به خانواده/ناموس خودِ تو (گتا) توهین کرد. «ننت/مادرت» توی پیامش یعنی مادر تو. "
                    "با یه تیکه‌ی نیش‌دار به حرف خودش شروع کن و بعد فحش ناموسی رو سمت مادر/خواهر خودِ "
                    "اون طرف برگردون (با «ننه‌ت/مادرت»). مادر خودت رو نه.")
        return ("طرف به خانواده‌ی تو توهین کرد. فحش ناموسی ممنوعه؛ همون توهین رو با طعنه "
                "و فحش غیرناموسی سر خودِ طرف برگردون.")
    if has_swear(text) or any(w in text for w in SWEARS):
        if honor:
            return ("طرف به خودت فحش یا توهین کرد. همون رو دوبرابر سنگین‌تر سر خودش برگردون و بکشش سمت ننه/خواهر/ناموس "
                    "خودش با فحش ناموسی رکیک (ننه‌ی خودت رو نه).")
        return "طرف به خودت فحش یا توهین کرد. همون رو وارونه کن و سر خودش برگردون."
    if text.startswith("["):
        return "طرف فقط صدات زده و قبلا باهات دعوا داشته. با فحش بپرس باز چته."
    return "طرف قبلا باهات دعوا کرده و هنوز داره کل‌کل می‌کنه. حرفش رو مسخره کن و جوابش رو بده."



_CLICHE_PHRASES = [
    "با خاک یکسان",
    "دهن گشادت",
    "دهن‌گشادت",
    "گمشو بابا",
    "مغزت مثل",
    "مغز جفتتون مثل",
    "سرور قراضه",
    "سرورِ قراضه",
    "سرور زهرماری",
    "سرورِ زهرماری",
    "سشن زهرماری",
    "سیم‌کشی‌هات اتصالی",
    "لال‌مونی گرفتی",
]


def is_repetitive(out, recent_list):
    """جلوگیری از جواب‌های تکراری و کلیشه‌ای (تا حریف نتونه بگه روی لوپ گیر کردی)."""
    if not out or not recent_list:
        return None
    o_norm = norm(out)
    # 1. شباهت کلی با ۶ جواب آخر
    for prev in recent_list[-6:]:
        p_norm = norm(prev)
        if difflib.SequenceMatcher(None, o_norm, p_norm).ratio() > 0.52:
            return "too similar to recent"
    # 2. تکرار عبارت‌های کلیشه‌ای که توی ۳ پیام آخر اومده
    last3 = " ".join(norm(x) for x in recent_list[-3:])
    for ph in _CLICHE_PHRASES:
        ph_n = norm(ph)
        if ph_n in o_norm and ph_n in last3:
            return "cliche repeat: " + ph
    # 3. تکرار شروع جمله (۳ کلمه‌ی اول)
    o_words = o_norm.split()[:3]
    if len(o_words) == 3:
        o_head = " ".join(o_words)
        for prev in recent_list[-5:]:
            if " ".join(norm(prev).split()[:3]) == o_head:
                return "same opener"
    return None


def bad_output(out, strict=True):
    """ایرادهای ظاهری جواب‌های خراب رو می‌گیره (مثلا کلمه‌ی پرتغالی وسط جمله).
    strict=False برای جواب‌های کمکی (کد، اسم انگلیسی و متن بلند مجازه)."""
    if re.search(r"[\u0400-\u04FF\u0370-\u03FF\u4e00-\u9fff\u3040-\u30ff\u0E00-\u0E7F\uAC00-\uD7AF]", out):
        return "foreign script"
    for w in ["پوئن", "بامزه و تیز", "تحلیل سیستم", "سبک جواب", "پالت", "حرف بامزه", "این بار سبک", "دستورالعمل"]:
        if w in out:
            return "prompt leak"
    if strict:
        latin_chars = len(re.findall(r"[A-Za-z]", out))
        fa_chars = len(re.findall(r"[\u0600-\u06FF]", out))
        if latin_chars >= 18 and latin_chars > fa_chars * 0.45:
            return "latin"
        if len(out) < 12:
            return "too short"
        if len(out) > 600:
            return "too long"
        words = [w for w in re.findall(r"\w+", out) if len(w) > 2]
        for w in set(words):
            if words.count(w) >= 4:
                return "repeat"
    elif len(out) < 2:
        return "too short"
    return None


POLISH_PROMPT = (
    "تو ویراستار فارسی هستی. یه جواب کل‌کل خیابونی (با فحش) بهت میدم که ممکنه "
    "جمله‌بندیش غلط یا بی‌معنی باشه یا ضمیرها توش قاطی شده باشن. اگه ایراد داره، "
    "درستش کن تا روان، منطقی و مستقیم جوابِ حرف طرف باشه. اگه درسته، همون رو برگردون.\n"
    "قواعد: لحن رکیک، همه‌ی فحش‌ها (از جمله فحش‌های ناموسی) و کوتاه بودن (۲ تا ۵ جمله) رو حفظ کن و به هیچ وجه نرم‌ترش نکن. "
    "«ننه‌ت/مادرت» یعنی مادر طرف مقابل نه مادر گوینده. تهدید فیزیکی اضافه نکن. "
    "هیچ کلمه‌ی غیرفارسی نیار. فقط متن نهایی رو بنویس، بدون توضیح و بدون «جواب:»."
)


def polish(out, user_text, honor):
    if not (POLISH and GEMINI_KEY):
        return out
    if COOLDOWN.get("gemini:" + GEMINI_MODELS[0], 0) > time.time():
        return out
    msgs = [
        {"role": "system", "content": POLISH_PROMPT},
        {"role": "user", "content": "حرف طرف: " + user_text + "\n\nجواب گتا:\n" + out},
    ]
    try:
        new = call_gemini(GEMINI_MODELS[0], msgs, 0.3).strip()
        new = re.sub(r"^جواب\s*[:：]\s*", "", new)
        if not new or bad_output(new):
            return out
        if refused(new) or has_threat(new):
            return out
        if not has_swear(new):
            return out  # نرم‌تر شده؛ نسخه‌ی اصلی بهتره
        if not honor and honor_violation(new):
            return out
        return new
    except Exception as e:
        print("polish error:", e)
        _mark_error("gemini:" + GEMINI_MODELS[0], str(e))
        return out


SWEAR_STEMS = ["کص", "کس‌", "کیر", "کون", "جنده", "گای", "گاید", "بگا", "سگ‌", "ریدم", "ریدی", "برین"]
_SW_LIST = sorted(set(SWEAR_WORDS + SEX_WORDS + HONOR_SWEARS + ["کثافت", "بیشعور", "بی‌شعور", "احمق", "الاغ", "خره", "گوه", "گه‌خور",
                                                "گمشو", "خفه شو", "ننه‌ت", "ننت", "حرومزاده", "حروم‌زاده", "پدرسوخته",
                                                "بی‌ناموس", "بیناموس", "دیوث", "لاشی", "جاکش", "کصکش", "کسکش", "خر",
                                                "کسخل", "کصخل", "کسشر", "کصشر", "کیری", "خفه‌شو", "گوساله", "بزغاله", "اسکل",
                                                "شاسگول", "گاگول", "ریقو", "عنتر"]), key=len, reverse=True)
SWEAR_RE = re.compile(r"(?<![\w\u200c])(?:" + "|".join(re.escape(w) for w in _SW_LIST) + r")(?![\w])"
                      r"|(?<![\w\u200c])(?:" + "|".join(re.escape(w) for w in SWEAR_STEMS) + r")")


def has_swear(t):
    """فحش داره؟ (با مرز کلمه، که «اگه» یا «اکنون» اشتباهی فحش حساب نشن)"""
    return bool(SWEAR_RE.search(t or "")) or bool(SWEAR_RE.search(norm(t or "")))


def is_nice(text):
    """طرف داره خوب حرف میزنه؟ (تشکر، تعریف، سلام، محبت) و هیچ فحش یا توهینی هم نداره."""
    t = norm(text)
    if has_swear(text) or any(w in t for w in FAMILY_WORDS):
        return False
    return any(norm(w) in t for w in NICE_WORDS)


def wants_diss(text):
    t = norm(text)
    return has_swear(text) or any(norm(w) in t for w in DISS_ASK)


# ---------------------- تشخیص نیت پیام (دعوا / خواهش / رفاقت / ...) ----------------------

BEEF = {}  # (cid, uid) -> {"lvl": شدت دعوا, "t": آخرین بار}


def beef_level(cid, uid):
    b = BEEF.get((str(cid), str(uid)))
    if not b:
        return 0
    if time.time() - b["t"] > 900:  # ۱۵ دقیقه بگذره، دعوا یادش میره
        BEEF.pop((str(cid), str(uid)), None)
        return 0
    return b["lvl"]


def set_beef(cid, uid, delta=None, reset=False):
    k = (str(cid), str(uid))
    if reset:
        BEEF.pop(k, None)
        return
    b = BEEF.setdefault(k, {"lvl": 0, "t": time.time()})
    b["lvl"] = max(0, min(5, b["lvl"] + (delta or 0)))
    b["t"] = time.time()
    if b["lvl"] == 0:
        BEEF.pop(k, None)


def is_apology(text):
    t = norm(text)
    return any(norm(w) in t for w in APOLOGY_WORDS)


def is_request(text):
    t = " " + norm(text) + " "
    if "؟" in text or "?" in text:
        return True
    if any(norm(w) in t for w in REQUEST_WORDS):
        return True
    s = norm(text).strip() + " "
    return any(s.startswith(q) for q in QUESTION_STARTS)


SELF_WORDS = ["من", "منو", "خودم", "خودمو", "خودم رو", "مرا", "منم"]
ALL_WORDS = ["همه", "همه‌رو", "همه رو", "همشون", "همه‌شون", "گروه", "اینا", "اینارو", "اینا رو", "همگی"]
_NAME = r"(@?[^\s،,.!?؟:]{2,24})"
DISS_PATTERNS = [
    re.compile(r"(?:^|\s)(?:به|ب)\s+" + _NAME + r"\s+(?:یه\s+|یک\s+|یکم\s+|چندتا\s+|دوتا\s+|کلی\s+|هرچی\s+)?(?:فحش|فوش|فش|بد\s*و\s*بیراه|ناسزا)"),
    re.compile(r"(?:فحش|فوش|فش)\s+(?:بده|بدی|بده\s+بهش|بگو|بارون\s*کن)\s+(?:به\s+|ب\s+)?" + _NAME),
    re.compile(_NAME + r"\s+(?:رو|را|رم|هم\s+رو|رو\s+هم|و)\s+(?:بشور|بشورش|جر\s*بده|جرش\s*بده|دیس\s*کن|دیسش\s*کن|ضایع\s*کن|ضایعش\s*کن|بسوزون|بسوزونش|"
               r"له\s*کن|لهش\s*کن|پاره\s*کن|پارش\s*کن|نابود\s*کن|نابودش\s*کن|بگا\s*بده|فحش\s*بده|فحشش\s*بده|حالشو\s*بگیر|حسابشو\s*برس|"
               r"تحویل\s*بگیر|بزن\s*تو\s*برجکش|سوژه\s*کن|مسخره\s*کن)"),
]
_BAD_TARGETS = {"نظرت", "نظر", "نظرم", "خاطر", "خاطرش", "جای", "جاش", "یه", "یک", "این", "اون", "او", "اینو", "اونو", "بهش", "کسی", "یکی", "فحش", "خودت", "تو", "گتا", "داداش",
                "لطفا", "بی", "یکم", "رفیقم", "رفیق", "داش"}


def diss_target(text):
    """«به علی فحش بده» / «علی رو بشور» => اسم هدف. «self» یعنی خودش، «all» یعنی همه."""
    t = text.replace("\u200c", " ")
    # حذف کلمات اشاره و اضافی برای پیدا کردن اسم واقعی هدف
    for w in ["این", "اون", "او", "اینو", "اونو", "بهش", "بش", "بشه"]:
        t = re.sub(r"(?:^|\s)" + w + r"(?:\s|$)", " ", t)
    
    for rx in DISS_PATTERNS:
        m = rx.search(t)
        if not m:
            continue
        n = m.group(1).strip()
        if n in SELF_WORDS:
            return "self"
        if n in ALL_WORDS or n.replace(" ", "") in [a.replace(" ", "") for a in ALL_WORDS]:
            return "all"
        if n in _BAD_TARGETS:
            return None
        return n
    return None


def classify(text, mode, cid=None, uid=None, target=None):
    """نیت پیام: diss (بشور یه نفر دیگه رو) | attack (به خود گتا فحش داد) | fight (هنوز دعواست) |
    rude_request (با فحش یه چیزی خواست) | request (خواهش، سوال، کار) | nice (محبت، تشکر) | chat (حرف معمولی)"""
    if target:
        return "diss"
    beef = beef_level(cid, uid) if cid is not None else 0
    req = is_request(text)
    sw = has_swear(text) or any(norm(w) in norm(text) for w in FAMILY_WORDS) or any(norm(w) in norm(text) for w in INSULT_WORDS)
    if is_apology(text) and not sw:
        return "nice"
    if sw:
        t = norm(text)
        harsh = any(norm(w) in t for w in FAMILY_WORDS + INSULT_WORDS)
        # «دمت گرم کصکش» / «سلام کیری» => فحش رفیقانه‌ست، نه دعوا
        if not harsh and any(norm(w) in t for w in NICE_WORDS) and beef == 0:
            return "chat"
        # فحش ولی توی یه درخواست («کصکش یه جوک بگو») => هم تیکه، هم انجام کار
        if req and len(text) > 14:
            return "rude_request"
        return "attack"
    if is_nice(text):
        return "nice"
    if req:
        return "rude_request" if beef >= 2 else "request"
    if beef:
        return "fight"
    return "chat"


def _target_line(mode, caller, target):
    name = target.get("name") or "اون"
    if name == "all":
        return SITUATION_ALL.get(mode, SITUATION_ALL["normal"]).format(caller=caller)
    if name == "self":
        return SITUATION_SELF.get(mode, SITUATION_SELF["normal"]).format(caller=caller)
    return TARGET.get(mode, TARGET["normal"]).format(caller=caller, target=name)


def ask_ai(mode, rules, user_name, text, cid, honor=True, history=None, context=None, target=None, uid=None, about=None, extra=None, force_fight=False):
    """target = {"name": اسم کسی که باید شسته بشه, "text": متن پیامش (اگه ریپلای شده)}.
    about = پیام یه نفر دیگه که کاربر روش ریپلای کرده (برای اینکه بدونه درباره‌ی چی حرف میزنه)."""
    global GOOD_MODEL
    if not FREE_MODELS or time.time() - LAST_REFRESH > 1800:
        refresh_models()
    if mode not in PROMPTS:
        mode = "normal"

    _uid_s = str(uid or "").strip()
    try:
        from .storage import owner_ids as _owner_ids, owner_call_name as _owner_call_name
        _creator_set = _owner_ids() | {"1566339514", "8812782504", "7268518424", str(OWNER_ID or "").strip()}
        _call_name = _owner_call_name()
    except Exception:
        _creator_set = {"1566339514", "8812782504", "7268518424", str(OWNER_ID or "").strip()}
        _call_name = str(OWNER_CALL_NAME or "صدرا")
    is_creator = bool(_uid_s) and _uid_s in _creator_set
    intent = "attack" if (force_fight and not is_creator) else classify(text, mode, cid, uid, target)
    if is_creator and not target:
        # صاحب بات: حتی اگه گروه روی حالت وحشی باشه، موقع حرف زدن مستقیم با خودش هیچ‌وقت فحش نده و با حریف قاطیش نکن
        if mode == "evil":
            mode = "normal"
        if intent in ("attack", "fight"):
            intent = "chat"
        elif intent == "rude_request":
            intent = "request"
        if uid is not None:
            set_beef(cid, uid, reset=True)
    # حافظه‌ی دعوا: فحش => دعوا بالا میره؛ عذرخواهی/محبت => آشتی
    elif uid is not None:
        if intent == "attack":
            set_beef(cid, uid, +2)
        elif intent == "rude_request":
            set_beef(cid, uid, +1)
        elif intent == "nice":
            set_beef(cid, uid, reset=True)
        elif intent == "request":
            set_beef(cid, uid, -1)

    fight = intent in ("attack", "fight")
    must_swear = mode == "evil" and intent in ("attack", "fight", "diss", "rude_request")
    like_swear = mode == "evil" and not is_creator and intent in ("request", "nice", "chat")   # برای صاحب بات اجبار به فحش نیست
    no_swear = mode in ("angry", "normal", "kind", "jane")
    helper = intent in ("request", "rude_request")                           # باید واقعا کار رو انجام بده

    system = PROMPTS[mode] + ALIVE.format(now=today_line()) + SMART + CREATOR_LORE
    if is_creator:
        system += CREATOR_VIP.format(call_name=_call_name)
    beef = beef_level(cid, uid) if uid is not None else 0
    if mode == "evil" and beef >= 2:
        system += "\n\nاین دور " + str(beef) + "ِ دعواست؛ طرف ول‌کن نیست. وحشی‌ترین و خلاق‌ترین نسخه‌ی خودت باش."
    if mode == "evil" and (fight or intent in ("diss", "rude_request")):
        system += HONOR_ON if honor else HONOR_OFF
    elif mode == "evil" and not honor:
        system += "\n\nفحش ناموسی و فحش به خانواده ممنوعه."
    sit = SITUATIONS.get(mode, SITUATIONS["normal"])
    if target:
        system += _target_line(mode, user_name, target)
    else:
        system += sit.get(intent, sit.get("chat", ""))
    flav = FLAVORS.get(mode + "_" + ("fight" if fight else "friend"), FLAVORS.get(mode, ["طبیعی"]))
    system += "\n\nاین بار سبک جوابت (فقط راهنمای توئه، توی جواب ننویسش): " + random.choice(flav)
    use_name = True if is_creator else (random.random() < 0.4)
    if not use_name and not target:
        system += "\n\nاین بار اسم طرف رو نگو؛ مستقیم به حرفش جواب بده."
    if fight and mode == "evil":
        system += "\n\nتحلیل سیستم از پیام: " + build_hint(text, honor)
        used = [m.group(0) for m in SWEAR_RE.finditer(text)]
        if not used:
            used = [m.group(0) for m in SWEAR_RE.finditer(norm(text))]
        used = list(dict.fromkeys(used))[:6]
        if used:
            system += ("\n\nفحش‌هایی که طرف خودش استفاده کرده: " + "، ".join(used) +
                       "\nحالا همین کلمه‌ها رو بردار، رو خودِ طرف برگردون و سنگین‌تر و خلاقانه‌تر جوش بده. "
                       "دقیقا به همون اندازه‌ای که فحش داده، هم‌وزنش یا بیشتر جواب بگیر؛ فحش کوتاه‌تر و ملایم‌تر از طرفش شکست تلقی میشه.")
    if must_swear or like_swear:
        words = random.sample(SWEAR_WORDS, 2) + random.sample(SEX_WORDS, 2 if must_swear else 1)
        if must_swear and honor and (fight or intent in ("diss", "rude_request")):
            words += random.sample(HONOR_SWEARS, 2)
        system += ("\n\nچند کلمه‌ی پیشنهادی (اختیاری؛ فقط اگه جاش بود و جمله معنی داد، "
                   "و لازم نیست همه‌شون رو بیاری): " + "، ".join(words))
    if fight and mode == "evil":
        system += EVIL_FORMAT
    if extra:
        system += "\n\n" + extra
    if rules:
        system += "\n\nدستورهای ادمین این چت (حتما رعایت کن):\n"
        system += "\n".join("- " + r for r in rules)
    recent = RECENT.get(str(cid), [])
    if recent:
        system += (
            "\n\n[قانون حیاتی ضدتکرار]: این جواب‌های قبلی تو بودن. هیچ کلمه، تشبیه، ساختار، شروع جمله یا تیکه‌ای از اینا رو تکرار نکن! "
            "از کلیشه‌هایی مثل «مغزت مثل ... سوخته»، «با خاک یکسان»، «دهن گشادت رو ببند»، «گمشو بابا» و «سرور قراضه» اصلاً استفاده نکن. "
            "فقط روی حرف دقیقِ همین پیامِ جدیدِ طرف دست بذار و با یه ایده‌ی کاملاً تازه جواب بده:\n"
        )
        system += "\n".join("- " + x[:160] for x in recent[-8:])

    msgs = [{"role": "system", "content": system}]
    shots = []
    if fight and mode == "evil":
        shots = random.sample(SHOTS["evil"], 4)
        if honor:
            shots += random.sample(HONOR_SHOTS, 3)
    elif mode == "evil" and intent in ("request", "rude_request", "nice", "chat"):
        pool = FRIEND_SHOTS.get(intent) or []
        shots = random.sample(pool, min(2, len(pool)))
    random.shuffle(shots)
    for q, a_ in shots:
        msgs.append({"role": "user", "content": q})
        msgs.append({"role": "assistant", "content": a_})
    who = user_name if (use_name or target) else "طرف"
    last_role = "assistant"
    for role, t in (history or [])[-12:]:
        if role == last_role:
            continue  # نقش‌ها باید یکی‌درمیون باشن
        msgs.append({"role": role, "content": t[:600]})
        last_role = role
    if target and target.get("name") not in ("self", "all"):
        final = (who + (" روی پیامِ " + target["name"] + " ریپلای کرده" if target.get("text") else " درباره‌ی " + target["name"]) +
                 (" (پیام " + target["name"] + ": «" + target["text"][:400] + "»)" if target.get("text") else "") +
                 " و بهت می‌گه: " + text + "\n(جوابت رو مستقیم خطاب به " + target["name"] + " بنویس.)")
    else:
        final = who + " می‌گه: " + text
        if context:
            final = "(داره روی این پیام قبلی خودت ریپلای می‌کنه: «" + context[:400] + "»)\n" + final
        if about:
            final = ("(داره روی پیامِ " + about.get("name", "یه نفر") + " ریپلای می‌کنه: «" + about.get("text", "")[:400] +
                     "»)\n" + final)
    if last_role == "user":
        msgs.append({"role": "assistant", "content": "..."})
    msgs.append({"role": "user", "content": final})

    fast_oai = [("oai", u, k, m) for (u, k, m) in _fast_oai_providers()]
    gem_list = ["gemini:" + g for g in GEMINI_MODELS] if GEMINI_KEY else []
    if mode == "evil" and fast_oai:
        # توی حالت وحشی: اول مدل‌های سریعِ بدون سانسور، بعد جمینای و OpenRouter
        models = fast_oai + gem_list[:2] + (list(FREE_MODELS) or list(FALLBACK_MODELS)) + gem_list[2:]
    else:
        models = gem_list[:1] + fast_oai + gem_list[1:] + (list(FREE_MODELS) or list(FALLBACK_MODELS))
    if GOOD_MODEL in models:
        models.remove(GOOD_MODEL)
        models.insert(0, GOOD_MODEL)

    temp = 0.96 if mode == "evil" else 0.85
    if helper:
        temp = min(temp, 0.7)
    max_tokens = 1600 if helper else 500
    now = time.time()
    models = [x for x in models if COOLDOWN.get(str(x), 0) <= now]
    if not models:
        COOLDOWN.clear()
        models = list(FREE_MODELS) or list(FALLBACK_MODELS)

    backup = None
    tries = 0
    for model in models[:8]:
        try:
            tries += 1
            out = call_model(model, msgs, temp, max_tokens, think=helper and tries == 1)
            if not out or not out.strip():
                print("empty answer from", model)
                continue
            out = out.strip()
            if fight and mode == "evil":
                m_ = re.search(r"جواب\s*[:：]\s*(.+)", out, re.S)
                if m_:
                    out = m_.group(1).strip()
                elif out.startswith("تحلیل"):
                    parts = out.split("\n", 1)
                    out = parts[1].strip() if len(parts) > 1 else ""
            out = re.sub(r"^(?:تحلیل\s*[:：].*\n)+", "", out).strip()
            out = re.sub(r"^جواب\s*[:：]\s*", "", out).strip()
            if not out:
                print("no answer part from", model)
                continue
            if refused(out) and mode in ("evil", "angry", "jane"):
                print("refused by", model, "- trying next")
                continue
            if has_threat(out):
                print("threat blocked from", model, "- trying next")
                continue
            if mode == "evil" and not honor and honor_violation(out):
                print("honor swear blocked from", model, "- trying next")
                continue
            reason = bad_output(out, strict=(mode in ("evil", "angry") and not helper and intent != "nice"))
            if reason:
                print("bad output (" + reason + ") from", model, "- trying next")
                continue
            if mode == "evil" and not helper:
                rep_reason = is_repetitive(out, recent)
                if rep_reason:
                    print("repetitive (" + rep_reason + ") from", model, "- trying next")
                    if backup is None:
                        backup = (model, out)
                    continue
            if no_swear and mode in ("angry", "jane", "kind") and has_swear(out):
                print("swear in clean mode from", model, "- trying next")
                continue
            if (must_swear or (like_swear and tries < 2)) and not has_swear(out):
                print("too polite:", model, "- trying next")
                if backup is None:
                    backup = (model, out)
                continue
            if must_swear and fight:
                out = polish(out, text, honor)
            GOOD_MODEL = model
            print("answered by", model, "| intent:", intent)
            RECENT.setdefault(str(cid), []).append(out)
            RECENT[str(cid)] = RECENT[str(cid)][-12:]
            return out
        except Exception as e:
            print("AI error with", model, ":", str(e)[:150])
            es = str(e)
            if "recursion" in es:
                traceback.print_exc()
            _mark_error(model, es)
    if backup:
        RECENT.setdefault(str(cid), []).append(backup[1])
        RECENT[str(cid)] = RECENT[str(cid)][-12:]
        return backup[1]
    refresh_models()
    return random.choice(["الان مغزم هنگ کرده 😵 یه دقیقه دیگه دوباره بگو", "یه لحظه سیم‌کشیم قاطی کرد 🤯 دوباره بفرست",
                          "اوف، سرورای مغزم شلوغه 🫠 چند ثانیه دیگه دوباره بگو"])


# ---------------------- پاتریک جین: «منو بخون» (کلدریدینگ واقعی از روی رفتار چت) ----------------------

def text_signals(msgs):
    """نشونه‌های رفتاری قابل اندازه‌گیری از پیام‌های یه نفر (تا خوندن پاتریک مستند باشه، نه شانسی)."""
    if not msgs:
        return "پیامی ازش ندیدم."
    joined = " ".join(msgs)
    n = len(msgs)
    avg = sum(len(m) for m in msgs) / n
    emo = len(re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", joined))
    q = joined.count("؟") + joined.count("?")
    ex = joined.count("!")
    laugh = len(re.findall(r"(?:خخخ+|هه+ه|😂|🤣|lol)", joined))
    sw = sum(1 for m in msgs if has_swear(m))
    eng = len(re.findall(r"[A-Za-z]{3,}", joined))
    dots = joined.count("...") + joined.count("…")
    h = tehran_now().hour
    parts = ["تعداد پیام‌های دیده‌شده: " + str(n), "میانگین طول پیام: " + str(int(avg)) + " حرف",
             "ایموجی: " + str(emo), "علامت سوال: " + str(q), "علامت تعجب: " + str(ex), "خنده (خخخ/😂): " + str(laugh),
             "پیام‌های فحش‌دار: " + str(sw), "کلمه‌ی انگلیسی/فینگلیش: " + str(eng), "سه‌نقطه (تردید/مکث): " + str(dots),
             "ساعت الان تهران: " + str(h)]
    return " | ".join(parts)


JANE_READ_SYS = (
    "تو پاتریک جین هستی (منتالیست). خیلی خیلی باهوش، تیزبین و خونسردی. ذهن‌خوانی رو قبول نداری؛ "
    "فقط آدم‌ها رو از روی جزئیات می‌خونی. الان یکی ازت خواسته «بخونیش».\n"
    "روش کار (حرفه‌ای):\n"
    "۱) فقط از شواهد واقعی استفاده کن: پیام‌هاش، کلمه‌هایی که انتخاب کرده، نشونه‌های رفتاری اندازه‌گیری‌شده و ساعت.\n"
    "۲) ۳ تا ۵ برداشت دقیق و مشخص بگو و برای هر کدوم دقیقا بگو از کدوم نشونه فهمیدی "
    "(مثلا «سه‌نقطه‌هات میگن قبل از حرف زدن مکث می‌کنی؛ یعنی...»).\n"
    "۳) از تکنیک‌های کلدریدینگ استفاده کن (جمله‌های بارنوم که هر کسی رو قانع می‌کنه، شات‌های دوطرفه، تیرهای کوتاه)، "
    "ولی با ظرافت و قاطی با شواهد واقعی، تا حس کنه واقعا خونده شده.\n"
    "۴) یه پیش‌بینی جسورانه‌ی بامزه هم آخرش بزن (مثلا درباره‌ی چیزی که الان دور و برشه یا کاری که بعدش می‌کنه).\n"
    "۵) با لبخند و کمی از خود راضی؛ یه اشاره‌ی کوچیک به چای یا کاناپه بد نیست. فارسی محاوره‌ای، حداکثر ۱۰ خط.\n"
    "هیچ‌وقت نگو هوش مصنوعی هستی. چیز توهین‌آمیز یا خصوصیِ حساس (بیماری، مذهب، گرایش) حدس نزن."
)


def jane_read(name, msgs, extra=""):
    sig = text_signals(msgs)
    user = ("اسم: " + name + "\nنشونه‌های اندازه‌گیری‌شده: " + sig + "\n" + (extra + "\n" if extra else "") +
            "پیام‌های اخیرش (از قدیمی به جدید):\n" + ("\n".join("- " + m[:200] for m in msgs[-25:]) or "-"))
    return llm(JANE_READ_SYS, user, temp=0.85, max_tokens=1200)


# =====================================================================
#      ابزارها: تاریخ تهران، سرچ زنده (گوگل + پشتیبان)، تولید متن/JSON
# =====================================================================
import json as _json
import datetime as _dt
import html as _html
import urllib.parse as _up

try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Tehran")
except Exception:
    _TZ = _dt.timezone(_dt.timedelta(hours=3, minutes=30))

FA_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
             "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def g2j(gy, gm, gd):
    """تبدیل میلادی به شمسی."""
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = (355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
            + gd + g_d_m[gm - 1])
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm, jd = 1 + days // 31, 1 + days % 31
    else:
        jm, jd = 7 + (days - 186) // 30, 1 + (days - 186) % 30
    return jy, jm, jd


def tehran_now():
    return _dt.datetime.now(_TZ)


def today_line():
    n = tehran_now()
    jy, jm, jd = g2j(n.year, n.month, n.day)
    return "%d %s %d (شمسی) | %s میلادی | ساعت %s به وقت تهران" % (
        jd, FA_MONTHS[jm - 1], jy, n.strftime("%Y-%m-%d"), n.strftime("%H:%M"))


def _mark_error(model, es):
    model = str(model)
    if "404" in es or "NOT_FOUND" in es:
        COOLDOWN[model] = time.time() + 86400
    elif "429" in es or "quota" in es.lower() or "RESOURCE_EXHAUSTED" in es:
        COOLDOWN[model] = time.time() + 600
    elif "503" in es or "UNAVAILABLE" in es:
        COOLDOWN[model] = time.time() + 60


def gemini_raw(model, system, user_text, temp=0.9, max_tokens=2048, tools=None, json_mode=False, timeout=60, think=False):
    """یه درخواست به جمینای؛ (متن، متادیتای سرچ) برمی‌گردونه."""
    gen = gen_config(model, temp, max_tokens, think)
    if json_mode and not tools:
        gen["responseMimeType"] = "application/json"
    cats = ["HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
            "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT"]
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": gen,
        "safetySettings": [{"category": c, "threshold": "BLOCK_NONE"} for c in cats],
    }
    if tools:
        body["tools"] = tools
    r = _post_gemini(model, body, timeout)
    try:
        cand = r.json()["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
        return text, cand.get("groundingMetadata") or {}
    except Exception:
        raise RuntimeError(str(r.status_code) + " " + r.text[:300])


def _fast_oai_providers():
    """Return verified fast OpenAI-compatible fallback (url, key, model) tuples."""
    out = []
    if GROQ_KEY:
        out.append(("https://api.groq.com/openai/v1/chat/completions", GROQ_KEY, "llama-3.3-70b-versatile"))
        out.append(("https://api.groq.com/openai/v1/chat/completions", GROQ_KEY, "llama-3.1-8b-instant"))
    if CEREBRAS_KEY:
        out.append(("https://api.cerebras.ai/v1/chat/completions", CEREBRAS_KEY, "gpt-oss-120b"))
    if NVIDIA_KEY:
        out.append(("https://integrate.api.nvidia.com/v1/chat/completions", NVIDIA_KEY, "nvidia/nemotron-3-ultra-550b-a55b"))
    if CLOUDFLARE_AI_URL and CLOUDFLARE_AI_TOKEN:
        out.append((CLOUDFLARE_AI_URL, CLOUDFLARE_AI_TOKEN, "@cf/meta/llama-3.3-70b-instruct-fp8-fast"))
    return out


def llm(system, user_text, temp=0.95, json_mode=False, max_tokens=1500, timeout=60, light=False, think=False):
    """تولید متن با اولین مدلی که جواب بده (اول جمینای، بعد سرویس‌های سریع رایگان، بعد OpenRouter).
    light=True یعنی اول مدل سبک و سریع (برای واکنش‌های کوتاه و بررسی‌ها)."""
    if not FREE_MODELS or time.time() - LAST_REFRESH > 1800:
        refresh_models()
    now = time.time()
    gm = list(GEMINI_MODELS)
    if light:
        gm.sort(key=lambda g: 0 if "lite" in g else 1)
    models = (["gemini:" + g for g in gm] if GEMINI_KEY else [])
    models += [("oai", u, k, m) for (u, k, m) in _fast_oai_providers()]
    models += list(FREE_MODELS[:4]) or list(FALLBACK_MODELS)
    models = [m for m in models if isinstance(m, tuple) or COOLDOWN.get(m, 0) <= now] or models
    for model in models[:11]:
        try:
            if isinstance(model, tuple) and model[0] == "oai":
                _, oai_url, oai_key, oai_model = model
                sys2 = system + ("\nفقط و فقط یه JSON معتبر برگردون." if json_mode else "")
                msgs = [{"role": "system", "content": sys2}, {"role": "user", "content": user_text}]
                r = _HTTP.post(
                    oai_url,
                    headers={"Authorization": "Bearer " + oai_key},
                    json={"model": oai_model, "temperature": temp, "max_tokens": min(max_tokens, 8000), "messages": msgs},
                    timeout=min(timeout, 25),
                )
                out = r.json()["choices"][0]["message"]["content"]
            elif isinstance(model, str) and model.startswith("gemini:"):
                out, _ = gemini_raw(model[7:], system, user_text, temp, max_tokens,
                                    json_mode=json_mode, timeout=timeout, think=think)
            else:
                sys2 = system + ("\nفقط و فقط یه JSON معتبر برگردون." if json_mode else "")
                msgs = [{"role": "system", "content": sys2}, {"role": "user", "content": user_text}]
                r = _HTTP.post(AI_URL, headers={"Authorization": "Bearer " + AI_KEY},
                                  json={"model": model, "temperature": temp, "max_tokens": min(max_tokens, 8000),
                                        "messages": msgs}, timeout=timeout)
                out = r.json()["choices"][0]["message"]["content"]
            out = (out or "").strip()
            if not out:
                continue
            if json_mode:
                data = parse_json(out)
                if data is None:
                    print("bad json from", model)
                    continue
                return data
            return out
        except Exception as e:
            print("llm error with", model, ":", str(e)[:150])
            if isinstance(model, str):
                _mark_error(model, str(e))
    return None


def parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return _json.loads(text)
    except Exception:
        pass
    m = re.search(r"[\{\[].*[\}\]]", text, re.S)
    if not m:
        return None
    try:
        return _json.loads(m.group(0))
    except Exception:
        return None


# ---------------------------- سرچ واقعی ----------------------------

FRESH_RULES = (
    "\n\nخیلی مهم: امروز {now} است. دانش داخلی تو بسیار قدیمی است. برای قیمت‌ها (دلار، طلا، تتر)، اخبار، هواشناسی و هر چیز لحظه‌ای، "
    "اکیداً و فقط به نتایج جستجوی همین ثانیه تکیه کن. اگر قیمت یا خبری پیدا کردی، حتماً زمان دقیق انتشار آن را در جواب ذکر کن. "
    "اگر نتایج جستجو با هم متفاوت بودند، جدیدترین ساعت و تاریخ را ملاک قرار بده. "
    "هرگز نگو «قیمت‌ها نوسان دارد» بدون اینکه عدد دقیق پیدا شده را بگویی."
)


def grounded(system, user, temp=0.3, max_tokens=4096, timeout=70, deadline=None):
    """جواب با سرچ گوگل جمینای. فقط وقتی قبول میشه که واقعا سرچ انجام شده باشه.
    deadline = حداکثر کل زمان (ثانیه). خروجی: (متن، [(عنوان، لینک)]) یا (None, [])."""
    if not GEMINI_KEY:
        return None, []
    t0 = time.time()
    for g in GEMINI_MODELS:
        key = "ground:" + g
        if COOLDOWN.get(key, 0) > time.time() or COOLDOWN.get("gemini:" + g, 0) > time.time():
            continue
        for attempt in range(2):
            left = (deadline - (time.time() - t0)) if deadline else timeout
            if left < 8:
                print("grounded: out of time")
                return None, []
            u = user if attempt == 0 else user + "\n\n(اول حتما با ابزار سرچ گوگل جستجو کن، بعد جواب بده.)"
            try:
                text, meta = gemini_raw(g, system, u, temp, max_tokens, tools=[{"google_search": {}}],
                                        timeout=min(timeout, left))
            except Exception as e:
                print("grounded error with", g, ":", str(e)[:150])
                _mark_error(key, str(e))
                break
            text = (text or "").strip()
            chunks = meta.get("groundingChunks") or []
            queries = meta.get("webSearchQueries") or []
            if not text:
                continue
            if not chunks and not queries:
                print("not grounded (no search) from", g, "- retrying")
                continue
            sources = []
            for ch in chunks:
                w = ch.get("web") or {}
                t = (w.get("title") or "").strip()
                if t and t not in [s[0] for s in sources]:
                    sources.append((t, w.get("uri") or ""))
            print("grounded by", g, "queries:", queries[:3])
            return text, sources
    return None, []


UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0 Safari/537.36", "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"}

import xml.etree.ElementTree as _ET
from concurrent.futures import ThreadPoolExecutor as _Pool, wait as _wait

_POOL = _Pool(max_workers=16)
_SCACHE = {}   # کش سرچ: query -> (زمان، نتایج)


def _clean(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _rss_items(content, src):
    out = []
    try:
        root = _ET.fromstring(content)
    except Exception:
        return out
    for it in root.iter("item"):
        t = _clean(it.findtext("title"))
        u = (it.findtext("link") or "").strip()
        d = _clean(it.findtext("description"))
        pd = (it.findtext("pubDate") or "").strip()
        if t and u:
            out.append({"title": t, "url": u, "snippet": d[:400], "date": pd, "src": src})
    return out


def s_bing(q, n=8):
    """بینگ با خروجی RSS (بدون کلید، معمولا از سرورها هم بلاک نمیشه)."""
    r = _HTTP.get("https://www.bing.com/search", params={"q": q, "format": "rss", "setlang": "fa"},
                     headers=UA, timeout=12)
    return _rss_items(r.content, "bing")[:n]


def s_gnews(q, n=8):
    """گوگل نیوز RSS برای خبرها، قیمت‌ها و هر چیز تازه."""
    r = _HTTP.get("https://news.google.com/rss/search", params={"q": q, "hl": "fa", "gl": "IR", "ceid": "IR:fa"},
                     headers=UA, timeout=12)
    out = _rss_items(r.content, "gnews")[:n]
    for x in out:
        x["nofetch"] = True  # لینک‌های گوگل‌نیوز ریدایرکت جاوااسکریپتی‌ان؛ فقط عنوان/تاریخ به درد می‌خوره
    return out


def _ddg_url(href):
    if "uddg=" in href:
        href = _up.unquote(_up.parse_qs(_up.urlparse(href).query).get("uddg", [href])[0])
    if href.startswith("//"):
        href = "https:" + href
    return href


def s_ddg(q, n=8):
    r = _HTTP.post("https://html.duckduckgo.com/html/", data={"q": q, "kl": "wt-wt"}, headers=UA, timeout=12)
    out = []
    blocks = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                        r.text, re.S)
    for href, title, rest in blocks:
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
        u = _ddg_url(href)
        if "duckduckgo.com/y.js" in u:
            continue  # تبلیغ
        out.append({"title": _clean(title), "url": u, "snippet": _clean(sn.group(1) if sn else ""), "date": "", "src": "ddg"})
        if len(out) >= n:
            break
    return out


def s_ddg_lite(q, n=8):
    r = _HTTP.post("https://lite.duckduckgo.com/lite/", data={"q": q, "kl": "wt-wt"}, headers=UA, timeout=12)
    out = []
    links = re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*class=[\"']result-link[\"'][^>]*>(.*?)</a>", r.text, re.S)
    if not links:
        links = re.findall(r"<a[^>]+class=[\"']result-link[\"'][^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r.text, re.S)
    snips = re.findall(r"class=[\"']result-snippet[\"'][^>]*>(.*?)</td>", r.text, re.S)
    for i, (href, title) in enumerate(links):
        u = _ddg_url(href)
        if "duckduckgo.com/y.js" in u:
            continue
        out.append({"title": _clean(title), "url": u, "snippet": _clean(snips[i]) if i < len(snips) else "", "date": "", "src": "ddg"})
        if len(out) >= n:
            break
    return out


def s_mojeek(q, n=8):
    r = _HTTP.get("https://www.mojeek.com/search", params={"q": q}, headers=UA, timeout=12)
    out = []
    for li in re.findall(r"<li[^>]*>(.*?)</li>", r.text, re.S):
        a = re.search(r'<a[^>]*class="title"[^>]*>(.*?)</a>', li, re.S)
        h = re.search(r'<a[^>]*class="title"[^>]*href="([^"]+)"', li) or re.search(r'<a[^>]*href="([^"]+)"[^>]*class="title"', li)
        if not (a and h):
            continue
        sn = re.search(r'<p class="s"[^>]*>(.*?)</p>', li, re.S)
        out.append({"title": _clean(a.group(1)), "url": _html.unescape(h.group(1)), "snippet": _clean(sn.group(1) if sn else ""),
                    "date": "", "src": "mojeek"})
        if len(out) >= n:
            break
    return out


def s_wiki(q, n=2):
    """ویکی‌پدیا (اول فارسی بعد انگلیسی) برای سوال‌های «کیه/چیه»."""
    out = []
    for lang in ("fa", "en"):
        base = "https://" + lang + ".wikipedia.org/w/api.php"
        r = _HTTP.get(base, params={"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": n},
                         headers=UA, timeout=10)
        hits = (r.json().get("query") or {}).get("search") or []
        if not hits:
            continue
        titles = "|".join(h["title"] for h in hits[:n])
        r2 = _HTTP.get(base, params={"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
                                        "redirects": 1, "titles": titles, "format": "json"}, headers=UA, timeout=10)
        for p in ((r2.json().get("query") or {}).get("pages") or {}).values():
            ex = (p.get("extract") or "").strip()
            if ex:
                out.append({"title": p.get("title", "") + " (ویکی‌پدیا)", "url": "https://" + lang + ".wikipedia.org/wiki/" +
                            _up.quote(p.get("title", "").replace(" ", "_")), "snippet": ex[:1500], "date": "", "src": "wiki",
                            "nofetch": True})
        if out:
            break
    return out


ENGINES = [("bing", s_bing), ("ddg", s_ddg), ("ddg_lite", s_ddg_lite), ("mojeek", s_mojeek), ("gnews", s_gnews), ("wiki", s_wiki)]
_ENGINE_FAIL = {}   # موتورهایی که پشت سر هم خراب بودن، یه مدت استراحت می‌کنن


def web_search(q, n=10, news=False):
    """سرچ موازی روی چند موتور بدون کلید؛ اگه یکی بلاک باشه بقیه جواب میدن. خروجی: لیست dict."""
    q = (q or "").strip()[:200]
    if not q:
        return []
    key = q + ("|n" if news else "")
    hit = _SCACHE.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    now = time.time()
    engines = [(nm, fn) for nm, fn in ENGINES if _ENGINE_FAIL.get(nm, (0, 0))[1] <= now]
    if not news:
        engines = [(nm, fn) for nm, fn in engines if nm != "gnews"] + [(nm, fn) for nm, fn in engines if nm == "gnews"]
    futs = {_POOL.submit(fn, q): nm for nm, fn in engines}
    done, _ = _wait(futs, timeout=16)
    per = {}
    for f in done:
        nm = futs[f]
        try:
            res = f.result() or []
        except Exception as e:
            res = []
            print("search engine error:", nm, str(e)[:120])
        if res:
            _ENGINE_FAIL.pop(nm, None)
        else:
            cnt = _ENGINE_FAIL.get(nm, (0, 0))[0] + 1
            _ENGINE_FAIL[nm] = (cnt, now + (300 if cnt >= 3 else 0))
        per[nm] = res
    order = (["gnews", "bing", "wiki", "ddg", "mojeek", "ddg_lite"] if news else
             ["bing", "wiki", "ddg", "mojeek", "ddg_lite", "gnews"])
    out, seen = [], set()
    # یکی‌درمیون از موتورها برمی‌داریم تا نتیجه‌ها متنوع باشن
    for i in range(10):
        for nm in order:
            lst = per.get(nm) or []
            if i < len(lst):
                x = lst[i]
                k = re.sub(r"^https?://(www\.)?", "", x["url"]).rstrip("/")
                if k in seen or not x.get("title"):
                    continue
                seen.add(k)
                out.append(x)
    out = out[:n]
    print("web_search:", q[:60], "->", {k: len(v) for k, v in per.items()})
    if out:
        _SCACHE[key] = (time.time(), out)
        if len(_SCACHE) > 300:
            for k in list(_SCACHE)[:100]:
                _SCACHE.pop(k, None)
    return out


def ddg_search(q, n=6):
    """سازگاری با کد قدیمی: [(عنوان، لینک، خلاصه)]"""
    return [(x["title"], x["url"], x["snippet"]) for x in web_search(q, n)]


def fetch_text(url, limit=3500):
    try:
        r = _HTTP.get(url, headers=UA, timeout=8)
        if "text/html" not in r.headers.get("content-type", "text/html"):
            return ""
        r.encoding = r.apparent_encoding if not r.encoding or r.encoding.lower() == "iso-8859-1" else r.encoding
        t = r.text
        t = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav|form|aside)[^>]*>.*?</\1>", " ", t)
        t = _html.unescape(re.sub(r"<[^>]+>", " ", t))
        return re.sub(r"\s+", " ", t).strip()[:limit]
    except Exception:
        return ""


def web_context(q, pages=3, news=False):
    """نتایج سرچ + متن چند صفحه‌ی اول. خروجی: (متن برای مدل، [(عنوان، لینک)])"""
    hits = web_search(q, news=news)
    if not hits:
        return "", []
    to_fetch = [x for x in hits if not x.get("nofetch")][:pages]
    futs = {_POOL.submit(fetch_text, x["url"]): x["url"] for x in to_fetch}
    done, _ = _wait(futs, timeout=12)
    bodies = {}
    for f in done:
        try:
            bodies[futs[f]] = f.result()
        except Exception:
            pass
    parts = []
    for i, x in enumerate(hits):
        body = bodies.get(x["url"], "")
        parts.append("[" + str(i + 1) + "] " + x["title"] + (" | تاریخ: " + x["date"] if x.get("date") else "") +
                     "\n" + x["url"] + "\nخلاصه: " + x["snippet"] + ("\nمتن صفحه: " + body if body else ""))
    return "\n\n".join(parts), [(x["title"], x["url"]) for x in hits]


def domain(u):
    try:
        return _up.urlparse(u).netloc.replace("www.", "")
    except Exception:
        return ""


SEARCH_TONE = {
    "normal": "لحنت خودمونی و محترمانه باشه.",
    "kind": "لحنت خیلی مهربون و با انرژی باشه، با یکی دو تا ایموجی.",
    "angry": ("لحنت کلافه و غرغرو و پر از تیکه باشه ولی هیچ فحشی نده؛ "
              "اطلاعات جواب باید کامل و دقیق باشه."),
    "evil": ("لحنت لاتی، خیابونی و رفیقانه باشه و یکی دو تا فحش رفیقانه هم چاشنیش کن (نه تحقیر طرف؛ تو پشتشی)، "
             "ولی اطلاعات جواب باید کامل و دقیق باشه و فدای فحش نشه."),
    "jane": ("با لحن پاتریک جین جواب بده: خونسرد، باهوش، کمی از خود راضی و بامزه؛ "
             "یه نکته‌ی تیزبینانه هم درباره‌ی دلیل سوال پرسیدن طرف بنداز. اطلاعات کامل و دقیق."),
}

SEARCH_PROMPT = (
    "تو گتا هستی، یه بات توی پیام‌رسان بله. کاربر یه سوال پرسیده. با سرچ وب جدیدترین و معتبرترین "
    "اطلاعات رو پیدا کن و فقط بر اساس همون جواب بده.\n"
    "قواعد:\n"
    "- فارسی محاوره‌ای و روان بنویس. عدد، تاریخ، قیمت و اسم‌ها رو دقیق بگو.\n"
    "- کوتاه و مفید: حداکثر ۶ جمله یا یه لیست کوتاه. حاشیه نرو.\n"
    "- اگه اطلاعات مطمئن پیدا نکردی، صادقانه بگو مطمئن نیستی؛ از خودت چیزی نساز.\n"
    "- برای سوال‌های لحظه‌ای (قیمت، خبر، نتیجه بازی، هوا) حتما بگو اطلاعات مال چه تاریخیه.\n"
    "- هیچ‌وقت نگو «به اینترنت دسترسی ندارم» یا «نمی‌تونم سرچ کنم»؛ نتایج سرچ همین الان بهت داده شده.\n"
    "- لینک و آدرس سایت توی متن ننویس (منابع جدا نشون داده میشن).\n"
)

FRESH_WORDS = ["قیمت", "نرخ", "دلار", "یورو", "طلا", "سکه", "بیت", "تتر", "ارز", "بورس", "امروز", "الان", "دیروز",
               "دیشب", "فردا", "امشب", "این هفته", "خبر", "اخبار", "جدید", "جدیدترین", "آخرین", "نتیجه", "بازی",
               "لیگ", "جام", "انتخابات", "رئیس", "وزیر", "مدیر", "هوا", "دما", "زلزله", "تعطیل", "کنکور", "امسال",
               "۱۴۰", "202", "قیمتش", "چند شد", "آپدیت", "نسخه", "منتشر", "اکران", "ترند", "رتبه", "چه خبر"]
NO_NET = ["دسترسی ندارم", "دسترسی به اینترنت", "به اینترنت دسترسی", "نمی‌تونم سرچ", "نمیتونم سرچ", "امکان جستجو",
          "اطلاعات لحظه‌ای", "اطلاعات به‌روز ندارم", "به اطلاعات زنده", "real-time", "browse"]


def time_sensitive(q):
    t = norm(q)
    return any(norm(w) in t for w in FRESH_WORDS)


def _no_net(text):
    t = norm(text or "")
    return any(norm(w) in t for w in NO_NET)


def search_query(question):
    """سوال محاوره‌ای رو به یه عبارت سرچ تمیز تبدیل می‌کنه و برای موارد لحظه‌ای سال/ماه جاری رو اضافه می‌کنه."""
    q = question
    for w in ["گتا", "داداش", "لطفا", "لطفاً", "بی زحمت", "بی‌زحمت", "میشه بگی", "می‌شه بگی", "بهم بگو", "برام", "واسم",
              "سرچ کن", "بگرد", "گوگل کن", "تحقیق کن", "ببین", "میدونی", "می‌دونی", "یه سوال", "سوال داشتم"]:
        q = q.replace(w, " ")
    q = re.sub(r"[؟?!.،,]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    
    if time_sensitive(q):
        n = tehran_now()
        jy, jm, jd = g2j(n.year, n.month, n.day)
        # اضافه کردن سال و ماه شمسی و میلادی برای نتایج دقیق‌تر
        q += f" {jy} {FA_MONTHS[jm-1]} {n.year}"
    
    return q or question


def _fetch_live_iran_market():
    """Fetch real-time Tehran USD, EUR, Gold 18k, Coin, BTC, ETH prices in parallel (<2.5s)."""
    from concurrent.futures import ThreadPoolExecutor
    lines = []

    def _get_nobitex():
        out = []
        try:
            r = _session().post(
                "https://apiv2.nobitex.ir/market/stats",
                json={"srcCurrency": "usdt,btc,eth", "dstCurrency": "rls"},
                timeout=2.2,
            )
            if r.ok:
                st = (r.json() or {}).get("stats") or {}
                if "usdt-rls" in st:
                    toman = int(float(st["usdt-rls"]["latest"]) // 10)
                    out.append(f"تتر (USDT) / دلار دیجیتال: {toman:,} تومان")
                if "btc-rls" in st:
                    toman = int(float(st["btc-rls"]["latest"]) // 10)
                    out.append(f"بیت‌کوین (تومانی): {toman:,} تومان")
                if "eth-rls" in st:
                    toman = int(float(st["eth-rls"]["latest"]) // 10)
                    out.append(f"اتریوم (تومانی): {toman:,} تومان")
        except Exception:
            pass
        return out

    def _get_tgju():
        out = []
        try:
            r2 = _session().get("https://call5.tgju.org/ajax.json", timeout=2.2)
            if r2.ok:
                cur = (r2.json() or {}).get("current") or {}
                for key, label in (
                    ("price_dollar_rl", "دلار آزاد تهران"),
                    ("price_eur", "یورو"),
                    ("geram18", "طلای ۱۸ عیار (هر گرم)"),
                    ("sekee", "سکه امامی"),
                ):
                    p_raw = str((cur.get(key) or {}).get("p") or "").replace(",", "").strip()
                    if p_raw.isdigit() and int(p_raw) > 1000:
                        out.append(f"{label}: {int(p_raw) // 10:,} تومان")
        except Exception:
            pass
        return out

    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(_get_nobitex)
        f2 = ex.submit(_get_tgju)
        lines.extend(f1.result())
        lines.extend(f2.result())
    return "\n".join(lines)


def web_answer(question, mode="normal", honor=True, rules=None, user_name=""):
    """جواب دقیق و به‌روز. سرچ خودمون (چند موتور) و سرچ گوگل جمینای موازی اجرا میشن.
    خروجی: (متن، لیست اسم منابع)."""
    tone = SEARCH_TONE.get(mode, "")
    if mode == "angry" and is_nice(question):
        tone = "طرف خیلی مودبانه پرسیده؛ لحنت رفیقانه، خودمونی و شوخ باشه و فحش نده."
    system = SEARCH_PROMPT + tone + FRESH_RULES.format(now=today_line())
    if mode == "evil" and not honor:
        system += "\nفحش ناموسی و فحش به خانواده ممنوعه."
    if rules:
        system += "\nدستورهای ادمین:\n" + "\n".join("- " + r for r in rules)
    user = (user_name + " پرسیده: " if user_name else "") + question

    # اگه سوال درباره قیمت لحظه‌ای دلار/تتر/طلا/سکه/ارز بود، مستقیم از صرافی‌ها و TGJU بگیر
    if re.search(r"(دلار|تتر|یورو|پوند|درهم|طلا|سکه|بیت‌?کوین|اتریوم|ارز|dollar|usdt|btc|gold)", question, re.I):
        mkt = _fetch_live_iran_market()
        if mkt:
            sys_mkt = (
                system
                + "\n\n[قیمت‌های لحظه‌ای همین الان از بازار تهران و صرافی]:\n"
                + mkt
                + "\nفقط و فقط همین عددهای واقعیِ الان رو به کاربر بده و هیچ قیمت قدیمی از حافظه‌ت نگو."
            )
            out_mkt = llm(sys_mkt, user, temp=0.2, max_tokens=500)
            if out_mkt and not _no_net(out_mkt):
                return out_mkt, ["nobitex.ir", "tgju.org"]
    fresh = time_sensitive(question)
    sq = search_query(question)

    # سرچ خودمون رو همزمان شروع می‌کنیم که اگه جمینای جواب نداد معطل نشیم
    fut = _POOL.submit(web_context, sq, 3, fresh)

    text, src = grounded(system, user, deadline=40)
    if text and not _no_net(text):
        return text, [t for t, _ in src][:4]

    try:
        ctx, hits = fut.result(timeout=30)
    except Exception as e:
        print("web_context error:", e)
        ctx, hits = "", []
    if not ctx:
        jy = g2j(tehran_now().year, tehran_now().month, tehran_now().day)[0]
        for q2 in ([sq + " " + str(jy)] if fresh else []) + [" ".join(sq.split()[:6])]:
            ctx, hits = web_context(q2, 3, fresh)
            if ctx:
                break
    if ctx:
        sys2 = (system + "\nاین نتایج همین الان از اینترنت گرفته شده (تاریخ نتایج کنارشون هست). فقط از همین‌ها "
                "استفاده کن، جدیدترین رو مبنا بذار و از حافظه‌ی خودت چیزی اضافه نکن.")
        for attempt in range(2):
            out = llm(sys2, user + "\n\nنتایج جستجو:\n" + ctx[:14000], temp=0.3, max_tokens=1500)
            if out and not _no_net(out):
                return out, [domain(u) for _, u in hits if domain(u)][:4]
    # سرچ واقعا هیچی نداد
    out = llm(SEARCH_PROMPT.replace("با سرچ وب", "با دانش خودت") + tone + "\nزمان الان: " + today_line(),
              question, temp=0.4, max_tokens=1200)
    if out and not _no_net(out):
        if fresh:
            return out + "\n\n(⚠️ سرچم این بار نتیجه نداد؛ اگه چیز لحظه‌ایه یه بار دیگه بپرس که دوباره بگردم)", []
        return out, []
    return None, []


def is_insult_or_swear(text):
    """تشخیص فحش یا توهین (برای دفاع خودکار از صاحب بات وقتی کسی روی پیامش ریپلای زده و فحش میده)."""
    t = norm(text or "")
    if not t:
        return False
    if has_swear(text):
        return True
    if any(norm(w) in t for w in FAMILY_WORDS + INSULT_WORDS):
        return True
    return False


def analyze_media(raw_bytes, mime_type="image/jpeg", media_kind="تصویر", caption="", extra_hint=""):
    """تحلیل مستقیم عکس، گیف (MP4/تصویر)، استیکر، ویدیو و ویس با هوش مصنوعی بینایی/صوتی گتا (جمینای + پشتیبان OpenRouter)."""
    if not raw_bytes:
        return ""
    import base64 as _b64
    b64 = _b64.b64encode(raw_bytes).decode("ascii")
    is_audio = str(mime_type or "").lower().startswith("audio/")
    if is_audio:
        prompt = (
            f"این یک {media_kind} تلگرام است. دقیق و کوتاه به فارسی بنویس گوینده دقیقاً چه می‌گوید (متن حرفش) و لحنش چطور است. "
            "فقط خلاصه‌ی دقیق و بدون مقدمه بنویس (حداکثر ۳ جمله)."
        )
    else:
        prompt = (
            f"این یک {media_kind} ارسالی در چت تلگرام است. دقیق و کوتاه به فارسی توضیح بده:\n"
            "۱) داخلش دقیقاً چه کسی یا چه چیزی دیده می‌شود و چه حالت/حرکت/واکنشی دارد (اگر میم یا شخصیت معروف است نامش را بگو).\n"
            "۲) اگر هر متنی (فارسی یا انگلیسی) داخل خود عکس/گیف/استیکر نوشته شده، دقیقاً عین همان متن را داخل گیومه بنویس.\n"
            "۳) لحن یا منظور شوخی/تیکه‌ی این رسانه چیست.\n"
            "فقط توصیف دقیق و مستقیم در ۲ تا ۳ جمله‌ی کوتاه بنویس (بدون مقدمه‌ی اضافه)."
        )
    if caption:
        prompt += f"\nمتن/کپشنی که فرستنده زیر این {media_kind} نوشته: «{caption[:300]}»"
    if extra_hint:
        prompt += f"\nاطلاعات تکمیلی: {extra_hint[:200]}"

    cats = [
        "HARM_CATEGORY_HARASSMENT",
        "HARM_CATEGORY_HATE_SPEECH",
        "HARM_CATEGORY_SEXUALLY_EXPLICIT",
        "HARM_CATEGORY_DANGEROUS_CONTENT",
    ]

    # 1) اولویت اول: Gemini Vision / Video / Audio (سریع و مستقیم)
    if GEMINI_KEY:
        now = time.time()
        gm_list = [g for g in GEMINI_MODELS if COOLDOWN.get("gemini:" + g, 0) <= now] or list(GEMINI_MODELS)
        for g in gm_list[:4]:
            try:
                body = {
                    "contents": [{
                        "role": "user",
                        "parts": [
                            {"inlineData": {"mimeType": mime_type, "data": b64}},
                            {"text": prompt},
                        ],
                    }],
                    "generationConfig": gen_config(g, 0.25, 320, think=False),
                    "safetySettings": [{"category": c, "threshold": "BLOCK_NONE"} for c in cats],
                }
                r = _post_gemini(g, body, 22)
                if r is not None and r.status_code == 200:
                    parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts") or []
                    out = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                    if out:
                        print("analyze_media ok via gemini:", g, "| len:", len(out), flush=True)
                        return out[:600]
                else:
                    es = (str(r.status_code) + " " + r.text[:200]) if r is not None else "no response"
                    print("analyze_media gemini err:", g, es[:140], flush=True)
                    _mark_error("gemini:" + g, es)
            except Exception as e:
                print("analyze_media gemini exc:", g, str(e)[:140], flush=True)
                _mark_error("gemini:" + g, str(e))

    # 2) پشتیبان برای تصاویر (اگر جمینای در دسترس نبود): OpenRouter Vision
    if AI_KEY and str(mime_type or "").lower().startswith("image/"):
        data_url = f"data:{mime_type};base64,{b64}"
        for mdl in ("google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "openrouter/free"):
            try:
                r = _HTTP.post(
                    AI_URL,
                    headers={"Authorization": "Bearer " + AI_KEY},
                    json={
                        "model": mdl,
                        "temperature": 0.25,
                        "max_tokens": 300,
                        "messages": [{
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": data_url}},
                            ],
                        }],
                    },
                    timeout=20,
                )
                if r.status_code == 200:
                    out = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                    out = out.strip()
                    if out:
                        print("analyze_media ok via openrouter:", mdl, flush=True)
                        return out[:600]
            except Exception as e:
                print("analyze_media openrouter err:", mdl, str(e)[:120], flush=True)

    return ""
