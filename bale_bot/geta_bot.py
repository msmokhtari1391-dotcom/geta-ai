# -*- coding: utf-8 -*-
# Geta (گتا) - Bale messenger bot
import hashlib
import hmac
import os
import re
import signal
import threading
import time
from collections import deque

from config import *
from ai import (ask_ai, refresh_models, web_answer, llm, QUESTION_STARTS, wants_diss, diss_target, has_swear,
                time_sensitive, jane_read, text_signals)
from bale import call, send, edit, answer_cb, typing, msg_id, edit_or_send, send_long
from storage import DB, LOCK, save_db, chat_data, sys_data, is_owner, owner_id
import backup
import games as G
import engine as E
import detective as DT
import mindread as MR
import court as CT
import scenario as SC
from ai import tehran_now
import random
import web_auth_bridge as WA

if not BALE_TOKEN:
    raise SystemExit("BALE_TOKEN رو توی Environment Variables تنظیم کن")

LOG = {}  # چند پیام آخر هر چت (فقط رم) برای «گتا خلاصه»
ULOG = {}  # چند پیام آخر هر نفر توی هر چت (برای اینکه پاتریک جین بتونه «بخونتش»)
JANE_MIDS = {}  # پیام‌هایی که پاتریک جین توی گپ فرستاده (ریپلای روشون = ادامه‌ی حرف با پاتریک)
CONV = {}  # حافظه‌ی کوتاه گفتگو با گتا (هر چت) تا رشته‌ی حرف رو نگه داره
FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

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

OWNER_EXTRA = (
    "این کاربر سازنده و صاحب تو است و اسمش «" + OWNER_CALL_NAME + "» است. همیشه با رفاقت و احترام «" + OWNER_CALL_NAME +
    "» صداش کن، به حرف‌هاش خوب گوش بده و هر چیزی که ازت خواست انجام بده."
)


def owner_extra(user, extra=None):
    """برای سازنده یه یادآوری به پرامپت اضافه می‌کنه (بقیه‌ی extra ها دست‌نخورده می‌مونن)."""
    if not is_owner(user):
        return extra
    return (extra + "\n\n" + OWNER_EXTRA) if extra else OWNER_EXTRA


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
    if rep_from.get("id") and rep_from.get("id") != BOT_ID and not rep_from.get("is_bot"):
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

    text = (m.get("text") or "").strip()
    if not text:
        return
    mid = m.get("message_id")
    rep = m.get("reply_to_message") or {}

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
    context = (rep.get("text") or "").strip() if replied_me else None
    called = text.startswith(NAME) and (len(text) == len(NAME) or text[len(NAME)] in " \n،,:!؟?.")
    # «پاتریک ...» بدون «گتا» هم کار می‌کنه
    jane_called = text.startswith("پاتریک") and (len(text) == 6 or text[6] in " \n،,:!؟?.")
    log_msg(cid, user, text, to_log=not (called or replied_me or jane_called))
    if not called and not replied_me and not jane_called:
        return
    if jane_called and not called:
        rest = text
    else:
        rest = text[len(NAME):] if called else text
    rest = rest.lstrip(" \n،,:!.")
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

    name = OWNER_CALL_NAME if owner else G.uname(user)
    conv = CONV.setdefault(str(cid), deque(maxlen=12))
    other = (rep and rep_from.get("id") and rep_from.get("id") not in (BOT_ID, uid) and not rep_from.get("is_bot"))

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
            ans = ask_ai("jane", c["rules"], name, q, cid, c["honor"], history=list(conv), context=context, uid=uid,
                         about=about, extra=owner_extra(user, jane_extra(cid, user)))
        conv.append(("user", name + " (به پاتریک): " + q[:400]))
        conv.append(("assistant", ans[:600]))
        res = edit_or_send(cid, wait_id, "🎩 " + ans, reply_to=mid)
        jane_mark(cid, res if (res or {}).get("result") else {"result": {"message_id": wait_id}})
        return

    # ---- شستن یه نفر دیگه: ریپلای روی پیامش + «گتا بشورش» یا «گتا به علی فحش بده» ----
    tgt_name = diss_target(rest)
    target = None
    if other and (wants_diss(rest) or tgt_name):
        target = {"name": G.uname(rep_from), "text": (rep.get("text") or rep.get("caption") or "").strip()}
        if tgt_name in ("self", "all"):
            target = {"name": tgt_name, "text": ""}
    elif tgt_name:
        target = {"name": tgt_name, "text": ""}
    if target:
        typing(cid)
        reply_to = rep.get("message_id") if (other and target["name"] not in ("self", "all")) else mid
        wait_id = msg_id(send(cid, random.choice(WAITS), reply_to=reply_to))
        mode = eff_mode(c)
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

    # ---- بقیه پیام‌ها -> هوش مصنوعی، با حافظه‌ی گفتگو ----
    typing(cid)
    wait_id = msg_id(send(cid, random.choice(WAITS), reply_to=mid))
    about = {"name": G.uname(rep_from), "text": (rep.get("text") or rep.get("caption") or "")} if other else None
    mode = eff_mode(c)
    answer = ask_ai(mode, c["rules"], name, rest, cid, c["honor"], history=list(conv), context=context, uid=uid,
                    about=about, extra=owner_extra(user, jane_extra(cid, user) if mode == "jane" else None))
    conv.append(("user", name + ": " + rest[:400]))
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

def handle(u):
    try:
        if "message" in u:
            on_message(u["message"])
        elif "callback_query" in u:
            on_callback(u["callback_query"])
    except Exception as e:
        import traceback
        traceback.print_exc()
        print("handler error:", e)


BOT_ID = None


def start_bot(register_signals=True):
    global BOT_ID
    me = call("getMe") or {}
    BOT_ID = (me.get("result") or {}).get("id")
    print("Geta Bale Bot is running. bot id =", BOT_ID, flush=True)
    res = call("setMyCommands", commands=[{"command": a, "description": b} for a, b in COMMANDS])
    print("Bale setMyCommands:", (res or {}).get("ok"), flush=True)
    try:
        refresh_models()
    except Exception as e:
        print("Bale refresh_models note:", e, flush=True)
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
            r = call("getUpdates", offset=offset, timeout=30)
            if not r or not r.get("ok"):
                if r:
                    print("Bale getUpdates failed:", str(r)[:200], flush=True)
                time.sleep(3)
                continue
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                threading.Thread(target=handle, args=(u,), daemon=True).start()
        except Exception as e:
            print("Bale poll loop err:", e, flush=True)
            time.sleep(3)


if __name__ == "__main__":
    start_bot(register_signals=True)
