# -*- coding: utf-8 -*-
# ذخیره‌سازی روی data.json (با قفل که چند ترد با هم خرابش نکنن)
import json
import os
import threading
import time

from config import DB_FILE as _RAW_DB_FILE, OWNER_ID, OWNER_USERNAME
import backup

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_FILE = _RAW_DB_FILE if os.path.isabs(_RAW_DB_FILE) else os.path.join(_ROOT_DIR, _RAW_DB_FILE)

LOCK = threading.RLock()


def _load():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print("db load error:", e)
    return {}


backup.restore()   # اگه سرور از نو بالا اومده و data.json نیست، از گیت‌هاب برمی‌گرده
DB = _load()


def save_db():
    with LOCK:
        try:
            data = None
            for _ in range(5):   # ترد دیگه همزمان دیتا رو عوض کنه، دوباره امتحان کن
                try:
                    data = json.dumps(DB, ensure_ascii=False, indent=1)
                    break
                except RuntimeError:
                    time.sleep(0.05)
            if data is None:
                return
            tmp = f"{DB_FILE}.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, DB_FILE)
        except Exception as e:
            print("db save error:", e)


def chat_data(cid):
    cid = str(cid)
    with LOCK:
        if cid not in DB:
            DB[cid] = {"mode": "normal", "owner": None, "rules": []}
        c = DB[cid]
        c.setdefault("honor", True)
        c["honor"] = True  # فحش ناموسی همیشه آزاد؛ دستور «ناموس نده» دیگر اثر ندارد
        c.setdefault("search", True)      # جواب سوال‌ها با سرچ گوگل
        c.setdefault("spice", "fun")      # تندی بازی‌ها
        c.setdefault("players", {})       # پروفایل علاقه‌مندی اعضا
        c.setdefault("spice_votes", {})
        c.setdefault("scores", {})
        c.setdefault("td_hist", [])       # سوال‌های قبلی جرعت حقیقت (برای تکراری نشدن)
        c.setdefault("game_hist", [])     # کوییز/چالش/معماهای قبلی
        return c


def sys_data():
    with LOCK:
        s = DB.setdefault("_sys", {})
        s.setdefault("reminders", [])
        return s


# ---------- سازنده‌ی بات ----------


def _clean_un(u):
    return str(u or "").strip().lstrip("@").lower()


def owner_id():
    """آیدی عددی سازنده (از OWNER_ID یا همونی که اولین بار با آیدی بله شناخته شد)."""
    return str(sys_data().get("owner_id") or OWNER_ID or "")


def is_owner(user):
    """سازنده رو با آیدی بله می‌شناسه و بعدش آیدی عددیش رو قفل می‌کنه (که با عوض شدن اسم کسی نتونه جاش بیاد)."""
    uid = str((user or {}).get("id") or "")
    if not uid:
        return False
    oid = owner_id()
    if oid:
        return uid == oid
    un = _clean_un((user or {}).get("username"))
    if un and un == _clean_un(OWNER_USERNAME):
        with LOCK:
            sys_data()["owner_id"] = uid
        save_db()
        print("owner locked to id", uid)
        return True
    return False
