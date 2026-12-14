# -*- coding: utf-8 -*-
# ارتباط با API تلگرام (معادل bale.py)
import threading
import time
import requests
from .config import TELEGRAM_BOT_TOKEN

API = "https://api.telegram.org/bot" + TELEGRAM_BOT_TOKEN + "/"
_TL = threading.local()


def _session():
    s = getattr(_TL, "s", None)
    if s is None:
        s = requests.Session()
        _TL.s = s
    return s


def call(method, **params):
    timeout = 45 if method == "getUpdates" else 20
    for attempt in range(2):
        try:
            r = _session().post(API + method, json=params, timeout=timeout)
            try:
                data = r.json()
            except Exception:
                print("tg call bad json:", method, r.status_code, r.text[:200], flush=True)
                return {}
            if not data.get("ok") and data.get("error_code") == 429 and attempt == 0 and method != "getUpdates":
                wait_s = min(10, int(((data.get("parameters") or {}).get("retry_after")) or 2))
                time.sleep(wait_s)
                continue
            return data
        except Exception as e:
            print("tg call error:", method, e, flush=True)
            if attempt == 0 and method != "getUpdates":
                time.sleep(1.5)
                continue
            return {}
    return {}


def _txt(text):
    text = str(text if text is not None else "").strip()
    return (text or "…")[:4000]


def send(cid, text, reply_to=None, markup=None):
    p = {"chat_id": cid, "text": _txt(text)}
    if reply_to:
        # استفاده از فرمت جدید reply_parameters برای اطمینان از ریپلای صحیح در همه کلاینت‌ها
        p["reply_parameters"] = {
            "message_id": reply_to,
            "chat_id": cid,
            "allow_sending_without_reply": True
        }
    if markup:
        p["reply_markup"] = markup
    
    res = call("sendMessage", **p)
    # اگر با متد جدید خطا داد (مثلاً در کلاینت‌های قدیمی بله)، با متد قدیمی تلاش کن
    if reply_to and not res.get("ok"):
        print(f"[TG] send reply_parameters failed cid={cid} reply_to={reply_to}: {res}", flush=True)
        p.pop("reply_parameters", None)
        p["reply_to_message_id"] = reply_to
        res = call("sendMessage", **p)
        if not res.get("ok"):
            print(f"[TG] send reply_to_message_id failed cid={cid} reply_to={reply_to}: {res}", flush=True)
            p.pop("reply_to_message_id", None)
            res = call("sendMessage", **p)
    return res


def edit(cid, mid, text, markup=None):
    if not mid:
        return {}
    p = {"chat_id": cid, "message_id": mid, "text": _txt(text)}
    if markup:
        p["reply_markup"] = markup
    return call("editMessageText", **p)


def answer_cb(cb_id, text="", alert=False):
    return call("answerCallbackQuery", callback_query_id=cb_id, text=(text or "")[:190], show_alert=alert)


def typing(cid):
    call("sendChatAction", chat_id=cid, action="typing")


def msg_id(res):
    return ((res or {}).get("result") or {}).get("message_id")


def split_text(text, size=3800):
    chunks, cur = [], ""
    for para in str(text or "").split("\n"):
        while len(para) > size:
            if cur.strip():
                chunks.append(cur)
            cur = ""
            chunks.append(para[:size])
            para = para[size:]
        if len(cur) + len(para) + 1 > size and cur.strip():
            chunks.append(cur)
            cur = ""
        cur += para + "\n"
    if cur.strip():
        chunks.append(cur)
    return [c.strip() for c in chunks if c.strip()] or ["…"]


def send_long(cid, text, reply_to=None, markup=None):
    """متن‌های بلند رو چند تیکه می‌فرسته؛ دکمه‌ها زیر تیکه‌ی آخر میان."""
    chunks = split_text(text)
    res, mids = {}, []
    for i, ch in enumerate(chunks):
        last = i == len(chunks) - 1
        res = send(cid, ch, reply_to=reply_to if i == 0 else None, markup=markup if last else None)
        m = msg_id(res)
        if m:
            mids.append(m)
    res = dict(res or {})
    res["_all_mids"] = mids
    return res


def edit_or_send(cid, mid, text, reply_to=None, markup=None):
    """پیام «صبر کن...» رو با جواب عوض می‌کنه؛ اگه جواب بلند بود یا ادیت نشد، پاکش می‌کنه و جواب رو می‌فرسته."""
    chunks = split_text(text)
    if mid and len(chunks) == 1:
        res = edit(cid, mid, chunks[0], markup)
        if res.get("ok"):
            return res
    if mid:
        call("deleteMessage", chat_id=cid, message_id=mid)
    return send_long(cid, text, reply_to=reply_to, markup=markup)


FILE_API = "https://api.telegram.org/file/bot" + TELEGRAM_BOT_TOKEN + "/"


def download_file(file_id, max_bytes=6 * 1024 * 1024):
    """دانلود فایل رسانه‌ای (عکس، گیف، استیکر، ویدیو، ویس) از سرور تلگرام با file_id."""
    if not file_id:
        return None, ""
    try:
        info = call("getFile", file_id=file_id)
        res = (info or {}).get("result") or {}
        fpath = res.get("file_path") or ""
        fsize = int(res.get("file_size") or 0)
        if not fpath:
            return None, ""
        if fsize and fsize > max_bytes:
            return None, fpath
        r = _session().get(FILE_API + fpath, timeout=20)
        if r.status_code != 200:
            return None, fpath
        data = r.content
        if not data or len(data) > max_bytes:
            return None, fpath
        return data, fpath
    except Exception as e:
        print("tg download_file error:", e, flush=True)
        return None, ""
