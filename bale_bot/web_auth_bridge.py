# -*- coding: utf-8 -*-
# پل ارتباطی امن بین بات بله گتا و سایت گتا (احراز هویت، بازیابی رمز + مدیریت و حذف اکانت‌ها)
import json
import os
import threading
import time

try:
    import requests as _REQ
except Exception:
    _REQ = None

_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(_BASE, "data"))
os.makedirs(DATA_DIR, exist_ok=True)

USERS_FILE = os.path.join(DATA_DIR, "users.json")
SESSIONS_FILE = os.path.join(DATA_DIR, "user_chats.json")
VERIFY_FILE = os.path.join(DATA_DIR, "verify_codes.json")
MAX_ACCOUNTS_PER_BALE = 2

_BRIDGE_LOCK = threading.RLock()
_JSON_CACHE = {}
_JSON_STAT = {}
_FA_TRANS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_BALE_HTTP = _REQ.Session() if _REQ else None


def read_json(path, default):
    """Thread-safe JSON reader with nanosecond+size cache invalidation shared by web & Bale bot."""
    with _BRIDGE_LOCK:
        if os.path.exists(path):
            try:
                st = os.stat(path)
                sig = (getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)
                if path in _JSON_CACHE and _JSON_STAT.get(path) == sig:
                    return _JSON_CACHE[path]
                with open(path, "r", encoding="utf-8") as f:
                    val = json.load(f)
                _JSON_CACHE[path] = val
                _JSON_STAT[path] = sig
                return val
            except Exception:
                return default
        _JSON_CACHE.pop(path, None)
        _JSON_STAT.pop(path, None)
        return default


def write_json(path, data):
    """Atomic JSON writer updating shared cache immediately."""
    with _BRIDGE_LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + f".tmp.{os.getpid()}.{threading.get_ident()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
        _JSON_CACHE[path] = data
        try:
            st = os.stat(path)
            _JSON_STAT[path] = (getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)), st.st_size)
        except Exception:
            _JSON_STAT.pop(path, None)


def update_json(path, default, fn):
    """Atomic read-modify-write under _BRIDGE_LOCK."""
    with _BRIDGE_LOCK:
        data = read_json(path, default)
        res = fn(data)
        write_json(path, data)
        return res


def normalize_code(raw):
    s = (raw or "").translate(_FA_TRANS)
    return "".join(ch for ch in s if ch.isdigit())


def _get_bale_token():
    tok = os.environ.get("BALE_TOKEN", "").strip()
    if tok:
        return tok
    env_path = os.path.join(_BASE, ".env")
    if os.path.exists(env_path):
        try:
            with open(env_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("BALE_TOKEN="):
                        return line.split("=", 1)[1].strip()
        except Exception:
            pass
    return ""


def send_bale_message(bale_uid, text):
    """Send a direct message via Bale Bot API to a linked user ID."""
    tok = _get_bale_token()
    if not tok:
        return False, "BALE_TOKEN تنظیم نشده است."
    if not bale_uid:
        return False, "آیدی بله نامعتبر است."
    url = f"https://tapi.bale.ai/bot{tok}/sendMessage"
    payload = {"chat_id": str(bale_uid), "text": str(text)[:4000]}
    try:
        if _BALE_HTTP is not None:
            r = _BALE_HTTP.post(url, json=payload, timeout=10)
            data = r.json()
        else:
            import urllib.request
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        if data.get("ok"):
            return True, "sent"
        return False, data.get("description") or "Bale API rejected message"
    except Exception as e:
        return False, str(e)


def find_user_by_identifier(ident):
    """Find (acc_key, user_dict) by acc_key, username, or @bale_username (case-insensitive)."""
    raw = (ident or "").strip().lower()
    clean = raw.lstrip("@")
    if not clean:
        return None, None
    with _BRIDGE_LOCK:
        users = read_json(USERS_FILE, {})
        if raw in users:
            return raw, users[raw]
        if clean in users:
            return clean, users[clean]
        for k, u in users.items():
            if (u.get("username") or "").strip().lower() == clean:
                return k, u
        for k, u in users.items():
            bu = (u.get("bale_username") or "").strip().lstrip("@").lower()
            if bu and bu == clean and u.get("bale_uid"):
                return k, u
    return None, None


def get_accounts_for_bale(bale_uid):
    b_str = str(bale_uid)
    with _BRIDGE_LOCK:
        users = read_json(USERS_FILE, {})
        res = []
        for key, u in users.items():
            if str(u.get("bale_uid", "")) == b_str:
                res.append({
                    "key": key,
                    "username": u.get("username") or key,
                    "name": u.get("name") or key,
                    "plan": (u.get("plan") or "free").upper(),
                    "created_at": u.get("created_at") or 0,
                })
        res.sort(key=lambda x: x["created_at"])
        return res


def count_accounts_for_bale(bale_uid):
    return len(get_accounts_for_bale(bale_uid))


def verify_site_code(code_raw, bale_user):
    code = normalize_code(code_raw)
    if len(code) != 6:
        return False, "❌ کد باید دقیقاً ۶ رقم باشه. دوباره کدی که سایت بهت نشون داده رو بفرست."

    bale_uid = str((bale_user or {}).get("id") or "")
    if not bale_uid:
        return False, "❌ خطا در شناسایی آیدی بله."

    bale_name = " ".join(filter(None, [
        (bale_user or {}).get("first_name", ""),
        (bale_user or {}).get("last_name", ""),
    ])).strip() or (bale_user or {}).get("username") or "کاربر گتا"
    bale_username = (bale_user or {}).get("username") or ""

    with _BRIDGE_LOCK:
        if count_accounts_for_bale(bale_uid) >= MAX_ACCOUNTS_PER_BALE:
            return False, (
                f"⚠️ با هر اکانت بله حداکثر {MAX_ACCOUNTS_PER_BALE} تا اکانت توی سایت گتا میشه فعال کرد!\n"
                "الان هر ۲ تا ظرفیتت پر شده. اول از بخش «👤 مدیریت اکانت‌های سایت» یکی از اکانت‌های قبلیت رو حذف کن."
            )

        codes = dict(read_json(VERIFY_FILE, {}))
        now = time.time()
        for k in list(codes.keys()):
            if now > codes[k].get("expires_at", 0):
                codes.pop(k, None)

        matched_req_id = None
        for req_id, rec in codes.items():
            if rec.get("purpose", "signup") != "signup":
                continue
            if rec.get("code") == code and not rec.get("used"):
                matched_req_id = req_id
                break

        if not matched_req_id:
            write_json(VERIFY_FILE, codes)
            return False, "❌ این کد اشتباهه یا منقضی شده! توی سایت دوباره «دریافت کد تأیید» رو بزن و کد جدید رو بفرست."

        rec = dict(codes[matched_req_id])
        if rec.get("verified"):
            return True, "✅ این کد قبلاً تأیید شده! برگرد توی سایت و یوزرنیم و پسوردت رو وارد کن."

        rec["verified"] = True
        rec["bale_uid"] = bale_uid
        rec["bale_name"] = bale_name
        rec["bale_username"] = bale_username
        rec["verified_at"] = int(now)
        codes[matched_req_id] = rec
        write_json(VERIFY_FILE, codes)

    return True, (
        f"✅ حسابت با موفقیت تأیید شد ({bale_name})!\n\n"
        "الان برگرد توی سایت گتا؛ صفحه خودکار باز میشه و می‌تونی یوزرنیم و پسوردت رو انتخاب کنی تا هرجا و روی هر سیستمی خواستی باهاش لاگین کنی 🚀"
    )


def delete_web_account(bale_uid, acc_key):
    b_str = str(bale_uid)
    with _BRIDGE_LOCK:
        users = dict(read_json(USERS_FILE, {}))
        u = users.get(acc_key)
        if not u or str(u.get("bale_uid", "")) != b_str:
            return False, "این اکانت پیدا نشد یا متعلق به تو نیست ❌"
        uname = u.get("username") or acc_key
        users.pop(acc_key, None)
        write_json(USERS_FILE, users)

        chats = dict(read_json(SESSIONS_FILE, {}))
        if acc_key in chats:
            chats.pop(acc_key, None)
            write_json(SESSIONS_FILE, chats)
    return True, f"🗑 اکانت «{uname}» با موفقیت حذف شد و ظرفیتت آزاد شد ✅"
