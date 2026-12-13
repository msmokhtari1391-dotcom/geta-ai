# -*- coding: utf-8 -*-
# موتور مشترک بازی‌های گتا: وضعیت مستقل هر بازی، قفل، ساخت + اعتبارسنجی + تولید دوباره
import json
import random
import re
import threading
import time

from .ai import llm, today_line
from .tg import send, edit, msg_id, typing, send_long
from .storage import LOCK, save_db

BACK = [{"text": "🏠 منوی اصلی", "callback_data": "m:menu"}]
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_LOCKS = {}


def fa(x):
    return str(x).translate(FA)


def en(x):
    return str(x).translate(EN)


def glock(cid, game):
    with LOCK:
        return _LOCKS.setdefault((str(cid), game), threading.Lock())


def entropy():
    """فقط یه بذر تصادفی برای اینکه مدل هر بار از یه جای تازه شروع کنه (محتوا نیست)."""
    return "%08x-%05d-%s" % (random.getrandbits(32), random.randint(0, 99999), time.strftime("%H%M%S"))


# ---------- وضعیت بازی (هر چت، هر بازی جدا؛ روی دیسک ذخیره میشه) ----------

def get(c, game):
    return c.setdefault("sess", {}).get(game)


def put(c, game, s):
    with LOCK:
        c.setdefault("sess", {})[game] = s
    save_db()


def drop(c, game):
    with LOCK:
        c.setdefault("sess", {}).pop(game, None)
    save_db()


def track(s, res):
    """پیام‌های هر بازی رو نگه می‌داریم تا ریپلای روشون به همون بازی برسه (همه‌ی تیکه‌های پیام بلند هم)."""
    mid = msg_id(res or {})
    ids = list((res or {}).get("_all_mids") or []) or ([mid] if mid else [])
    for x in ids:
        if x not in s.setdefault("mids", []):
            s["mids"].append(x)
    s["mids"] = s.get("mids", [])[-150:]
    return mid


def game_of_reply(c, rep_mid):
    for g, s in (c.get("sess") or {}).items():
        if s and rep_mid in s.get("mids", []):
            return g
    return None


def history(c, key, item=None, n=25):
    """عنوان‌های بازی‌های قبلی تا تکراری نشن."""
    h = c.setdefault("ghist", {}).setdefault(key, [])
    if item:
        h.append(str(item)[:120])
        del h[:-n]
    return h


# ---------- پیام «دارم می‌سازم» که مرحله به مرحله آپدیت میشه ----------

SPIN = ["◐", "◓", "◑", "◒"]


def bar(pct, n=12):
    pct = max(0, min(100, int(pct)))
    k = int(round(pct * n / 100))
    return "▰" * k + "▱" * (n - k) + " " + fa(pct) + "٪"


class Progress:
    """پیام زنده‌ی «دارم می‌سازم»: نوار پیشرفت، مرحله‌ها با تیک، زمان سپری‌شده و یه ticker که
    وسط کارهای طولانی هم نوار رو آروم جلو می‌بره (تا حس نشه بات هنگ کرده)."""

    def __init__(self, cid, text, reply_to=None, title=None, stages=None):
        self.cid = cid
        self.title = title or text
        self.stages = list(stages or [])       # لیست اسم مرحله‌ها (اختیاری) برای چک‌لیست
        self.cur = -1
        self.pct = 2.0
        self.cap = 12.0
        self.text = text
        self.t0 = time.time()
        self.k = 0
        self.alive = True
        self._lk = threading.Lock()
        self._last = ""
        typing(cid)
        self.mid = msg_id(send(cid, self._render(), reply_to=reply_to))
        threading.Thread(target=self._tick, daemon=True).start()

    def _render(self):
        lines = [self.title, "", bar(self.pct) + "  " + SPIN[self.k % 4]]
        if self.stages:
            lines.append("")
            for i, st in enumerate(self.stages):
                mark = "✅" if i < self.cur else ("⏳" if i == self.cur else "▫️")
                lines.append(mark + " " + st)
        if self.text and self.text != self.title:
            lines += ["", self.text]
        lines.append("\n⏱ " + fa(int(time.time() - self.t0)) + " ثانیه")
        return "\n".join(lines)

    def _push(self):
        with self._lk:
            if not (self.mid and self.alive):
                return
            t = self._render()
            if t != self._last:
                self._last = t
                edit(self.cid, self.mid, t)

    def _tick(self):
        while self.alive:
            time.sleep(3.5)
            if not self.alive:
                break
            self.k += 1
            if self.pct < self.cap:
                self.pct = min(self.cap, self.pct + max(0.6, (self.cap - self.pct) * 0.12))
            if self.k % 2 == 0:
                typing(self.cid)
            self._push()

    def stage(self, i, text=None, pct=None, cap=None):
        """رفتن به مرحله‌ی i از stages."""
        self.cur = i
        n = max(1, len(self.stages))
        self.pct = max(self.pct, pct if pct is not None else 100.0 * i / n + 2)
        self.cap = min(96, cap if cap is not None else 100.0 * (i + 1) / n - 2)
        if text:
            self.text = text
        typing(self.cid)
        self._push()

    def step(self, text, pct=None):
        """سازگاری با کد قدیمی: یه مرحله‌ی تازه با متن جدید."""
        self.text = text
        if self.stages:
            self.cur = min(len(self.stages) - 1, self.cur + 1)
        self.pct = max(self.pct, pct if pct is not None else self.pct + (95 - self.pct) * 0.3)
        self.cap = min(96, self.pct + (95 - self.pct) * 0.5)
        typing(self.cid)
        self._push()

    def done(self, text=None, markup=None):
        self.alive = False
        with self._lk:
            if self.mid and text:
                return edit(self.cid, self.mid, text, markup)
            if self.mid:
                from .tg import call
                call("deleteMessage", chat_id=self.cid, message_id=self.mid)


class Typing:
    """تا وقتی کار طولانی داره انجام میشه «در حال تایپ...» رو زنده نگه می‌داره."""

    def __init__(self, cid):
        self.cid = cid
        self.on = True

    def __enter__(self):
        typing(self.cid)
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        while self.on:
            time.sleep(4)
            if self.on:
                typing(self.cid)

    def __exit__(self, *a):
        self.on = False


# ---------- ساخت + اعتبارسنجی + تولید دوباره ----------

AUDIT_SYS = (
    "تو یه ممیز منطقی دقیق و منصف هستی. یه محتوای تولیدشده برای بازی بهت داده میشه. "
    "دنبال ایرادهای «جدی» بگرد: تناقض منطقی واقعی، ناپیوستگی زمانی، ناسازگاری مدارک با اتفاقات، نتیجه‌ای که با شواهد نمی‌خونه، "
    "اطلاعات ناقص که حل کردن یا ادامه دادن رو غیرممکن می‌کنه، و اشتباه تاریخی/فنی آشکار.\n"
    "تناقض‌هایی که عمدا به‌عنوان سرنخ طراحی شدن (مثل دروغ مظنون‌ها یا سرنخ گمراه‌کننده) ایراد نیستن.\n"
    "ایرادهای سلیقه‌ای، جزئی، نگارشی یا «می‌شد بهتر باشه» رو اصلا نگیر. اگه ایراد جدی نیست ok=true بده.\n"
    "خروجی فقط JSON: {\"ok\": true/false, \"problems\": [\"فقط ایرادهای جدی، به فارسی، دقیق و کوتاه\"]}"
)


def audit(what, data, extra="", light=False):
    """بررسی منطقی با مدل. لیست ایرادهای جدی رو برمی‌گردونه ([] یعنی سالمه)."""
    body = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
    d = llm(AUDIT_SYS + ("\n" + extra if extra else ""), "نوع محتوا: " + what + "\n\n" + body[:30000],
            temp=0.1, json_mode=True, max_tokens=1500, timeout=90, light=light)
    if not isinstance(d, dict):
        print("auditor unavailable for", what)
        return []
    if d.get("ok") is True or d.get("ok") in ("true", "True"):
        return []
    probs = [str(p) for p in (d.get("problems") or []) if str(p).strip()]
    return probs[:6]


class Soft(list):
    """ایرادهایی که از ممیز هوش مصنوعی اومدن (نه از چک ساختاری). اگه همه‌ی تلاش‌ها همین ایرادها رو داشتن،
    به‌جای اینکه بازی اصلا شروع نشه، کم‌ایرادترین نسخه‌ی سالمِ ساختاری استفاده میشه."""


class Hard(list):
    """ایرادی که حتی از ممیز آخر هم بیاد، قطعی حساب میشه (مثلا پرونده‌ی دادگاه اصلا واقعی نیست)."""


def soft(fn):
    def w(d):
        return Soft(fn(d) or [])
    return w


def build_valid(make, checks, tries=3, label="", progress=None, steps=None):
    """make(feedback) -> dict ؛ checks: لیست تابع‌هایی که لیست ایراد برمی‌گردونن.
    تا وقتی یه نسخه‌ی بی‌ایراد ساخته نشه دوباره می‌سازه (حداکثر tries بار).
    آخرین چک (ممیز منطقی) «نرم» حساب میشه: اگه هیچ نسخه‌ای کاملا تایید نشد، بهترین نسخه‌ای که چک‌های ساختاری رو
    پاس کرده برمی‌گرده تا بازی گیر نکنه."""
    feedback = []
    best, best_n = None, 10 ** 6
    steps = steps or ("🛠 دارم می‌سازم...", "🧪 دارم منطقش رو چک می‌کنم...", "♻️ یه جاش لنگ میزد، دارم از نو می‌سازم...")
    for i in range(tries):
        if progress:
            progress.step(steps[0] if i == 0 else steps[2] + " (" + fa(i + 1) + "/" + fa(tries) + ")")
        try:
            data = make(feedback)
        except Exception as e:
            print(label, "make error:", e)
            data = None
        if not isinstance(data, dict):
            feedback = ["خروجی قبلی JSON معتبر و کامل نبود؛ دقیقا طبق ساختار خواسته‌شده بنویس."]
            continue
        problems = []
        is_soft = False
        for j, chk in enumerate(checks):
            last = j == len(checks) - 1 and len(checks) > 1
            if progress and last:
                progress.step(steps[1])
            try:
                problems = chk(data) or []
            except Exception as e:
                print(label, "check error:", e)
                problems = [] if last else ["خطای بررسی: " + str(e)[:100]]
            if problems:
                is_soft = isinstance(problems, Soft) or (last and not isinstance(problems, Hard))
                break
        if not problems:
            return data
        print(label, "rejected (try", i + 1, "):", problems)
        if is_soft and len(problems) < best_n:
            best, best_n = data, len(problems)
        feedback = list(problems)
    if best is not None:
        print(label, "using best structurally-valid version (", best_n, "soft problems )")
    return best


def feedback_text(fb):
    if not fb:
        return ""
    return ("\n\nنسخه‌ی قبلی که ساختی این ایرادها رو داشت و رد شد؛ این بار یه نسخه‌ی کاملا جدید و "
            "بی‌ایراد بساز:\n" + "\n".join("- " + p for p in fb))


def ask_json(system, user, temp=0.9, max_tokens=6000, timeout=120, light=False, think=False):
    return llm(system, user, temp=temp, json_mode=True, max_tokens=max_tokens, timeout=timeout, light=light, think=think)


def short(s, n=300):
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def uname(user):
    return (user.get("first_name") or user.get("username") or "کاربر")[:25]


def dname(user):
    """اسم دقیق همونی که توی اپ بله نشون داده میشه (اسم + فامیل)، بدون کوتاه کردن."""
    user = user or {}
    n = " ".join(x.strip() for x in (user.get("first_name") or "", user.get("last_name") or "") if x and x.strip())
    return n or (user.get("username") or "ناشناس")


def det_title(user):
    """«کارآگاه <اسم دقیق>»"""
    return "کارآگاه " + dname(user)


def now_line():
    return today_line()


def tehran_year():
    from .ai import tehran_now
    return tehran_now().year
