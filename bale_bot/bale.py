# -*- coding: utf-8 -*-
# ارتباط با API بله
import time
import requests
from config import BALE_TOKEN

API = "https://tapi.bale.ai/bot" + BALE_TOKEN + "/"
_S = requests.Session()


def call(method, **params):
    timeout = 60 if method == "getUpdates" else 30
    for attempt in range(2):
        try:
            r = _S.post(API + method, json=params, timeout=timeout)
            try:
                return r.json()
            except Exception:
                print("call bad json:", method, r.status_code, r.text[:200])
                return {}
        except Exception as e:
            print("call error:", method, e)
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
        p["reply_to_message_id"] = reply_to
    if markup:
        p["reply_markup"] = markup
    res = call("sendMessage", **p)
    if reply_to and not res.get("ok"):
        # پیامی که روش ریپلای کردیم پاک شده؟ بدون ریپلای بفرست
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
    res["_all_mids"] = mids   # همه‌ی تیکه‌ها؛ که ریپلای روی هر کدوم به بازی برسه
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
