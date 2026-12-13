# -*- coding: utf-8 -*-
import os

# فایل .env کنار کد: KEY=value؛ روی هاست‌هایی که متغیر محیطی ندارن کلیدها اینجا خونده میشن
_ENV_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
if os.path.exists(_ENV_FILE):
    with open(_ENV_FILE, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _v = _line.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

# کلیدها فقط از متغیر محیطی یا فایل .env خونده میشن
BALE_TOKEN = os.environ.get("BALE_TOKEN", "")
AI_KEY = os.environ.get("AI_KEY", "")          # کلید OpenRouter
GEMINI_KEY = os.environ.get("GEMINI_KEY", "")  # کلید Google AI Studio
GROQ_KEY = os.environ.get("GROQ_KEY", "")
if GROQ_KEY.startswith("Gsk_"):
    GROQ_KEY = "gsk_" + GROQ_KEY[4:]
CEREBRAS_KEY = os.environ.get("CEREBRAS_KEY", "")
NVIDIA_KEY = (
    os.environ.get("NVIDIA_KEY_NEMOTRON", "")
    or os.environ.get("NVIDIA_KEY_GLM", "")
    or os.environ.get("NVIDIA_KEY_EXTRA_1", "")
)
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_AI_TOKEN = os.environ.get("CLOUDFLARE_AI_TOKEN", "")
CLOUDFLARE_AI_URL = (
    f"https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions"
    if (CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_AI_TOKEN) else ""
)

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
AI_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS_URL = "https://openrouter.ai/api/v1/models"
FALLBACK_MODELS = ["google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "openrouter/free"]
POLISH = False  # پاس دومِ ویرایش جواب حذف شد تا سرعت جواب‌دهی بالا بره (فحش و لحن جواب اول حفظ میشه)

NAME = "گتا"
DB_FILE = os.environ.get("DB_FILE", "data.json")
MAX_RULES = 20

MODES = {
    "normal": "😐 نورمال",
    "kind": "😇 مهربون",
    "angry": "😤 عصبانی",
    "evil": "😈 وحشی",     # حالت فحش‌دار (کلیدش evil مونده که تنظیمات قبلی گروه‌ها نپره)
    "jane": "🎩 پاتریک جین",
}

# ---------- یادآور تمدید سرور (Pella) ----------
PELLA_URL = os.environ.get("PELLA_URL", "https://www.pella.app/server/ddc553cbcd1d4af38386bd973ad95eff/overview")
RENEW_HOURS = float(os.environ.get("RENEW_HOURS", "24"))   # سرور چند ساعت بعد از تمدید خاموش میشه
WARN_BEFORE = float(os.environ.get("WARN_BEFORE", "2"))    # چند ساعت قبلش بهت پیام بده
OWNER_ID = os.environ.get("OWNER_ID", "")                  # آیدی عددی خودت توی بله (اختیاری)

# ---------- سازنده‌ی بات (پاتریک جین) ----------
# بات تو رو با آیدی بله می‌شناسه؛ اولین باری که پیام بدی آیدی عددیت قفل میشه و از اون به بعد فقط همون عدد معتبره.
OWNER_USERNAME = os.environ.get("OWNER_USERNAME", "Xx_HEISENBERG_xX")
OWNER_CALL_NAME = os.environ.get("OWNER_CALL_NAME", "صدرا")

# ---------- قفل حالت وحشی ----------
WILD_MIN_AGE = 15   # سن اعلامی برای ادامه‌ی فرایند
# فقط هشِ کد اینجاست (خود کد توی گیت‌هاب نیست). برای عوض کردن کد: متغیر WILD_CODE_HASH توی Railway
WILD_CODE_HASH = os.environ.get("WILD_CODE_HASH", "d586c89e3768389e80becdc0d7f88d63a897c18719e4a1893322abf35ef3fadf")
WILD_MAX_TRIES = 5          # بعد از این تعداد کد غلط، فرایند کنسل میشه
WILD_LOCK_MINUTES = 60      # و تا این مدت نمی‌تونه دوباره امتحان کنه
WILD_PENDING_MINUTES = 30   # فرایند نیمه‌کاره بعد از این مدت منقضی میشه

# ---------- بکاپ خودکار data.json روی گیت‌هاب ----------
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")          # توکن گیت‌هاب (Contents: Read and write)
GITHUB_REPO = os.environ.get("GITHUB_REPO", "")            # مثل: username/Geta
BACKUP_BRANCH = os.environ.get("BACKUP_BRANCH", "data-backup")   # شاخه‌ی جدا، که ریل‌وی با هر بکاپ ری‌دیپلوی نشه
BACKUP_EVERY = int(os.environ.get("BACKUP_EVERY", "300"))  # هر چند ثانیه (فقط اگه چیزی عوض شده باشه)

# ---------- تنظیمات اختصاصی بات تلگرام ----------
# از نام متغیر GETA_TELEGRAM_TOKEN استفاده شده تا با TELEGRAM_BOT_TOKEN در tg_db.py تداخل نداشته باشد
TELEGRAM_BOT_TOKEN = os.environ.get("GETA_TELEGRAM_TOKEN", "9049705745:AAFTkq9drwHhjeq1x6ppJLQh4IdtE_-Ttfs").strip()
TG_DB_FILE = os.environ.get("TG_DB_FILE", "data_tg.json")
DB_FILE = TG_DB_FILE  # دیتابیس جدا از بات بله تا چت‌ها و بازی‌ها قاطی نشن
OWNER_ID = os.environ.get("TG_OWNER_ID", "8812782504").strip() or "8812782504"
OWNER_USERNAME = os.environ.get("TG_OWNER_USERNAME", OWNER_USERNAME)

# ربات هدفی که هر پیامش (و ریپلایش) با حالت وحشی (Savage street) جواب داده میشه
ROAST_TARGET_BOT = os.environ.get("ROAST_TARGET_BOT", "VegaAI_app").strip().lstrip("@").lower()
ROAST_TARGET_COOLDOWN = float(os.environ.get("ROAST_TARGET_COOLDOWN", "0.5"))
