# -*- coding: utf-8 -*-
# ⚖️ دادگاه گتا: هر بار یه پرونده‌ی «واقعی» و عمومی همون لحظه با سرچ زنده پیدا و تبدیل به یه دادگاه قابل بازی میشه.
# هیچ پرونده‌ای از قبل ذخیره نشده. هیچ مدرک، شاهد یا رأیی ساخته نمیشه؛ موارد مورد اختلاف علامت می‌خورن.
import json
import random

from . import engine as E
from .ai import grounded, parse_json, web_context, llm, domain
from .tg import send, answer_cb, typing, send_long
from . import games as G

GAME = "ct"

ROLES = {"judge": "👨‍⚖️ قاضی", "pros": "👨‍💼 دادستان", "def": "🧑‍💼 وکیل مدافع", "inv": "🔎 بازپرس", "jury": "👥 هیئت منصفه"}
PHASES = [("intro", "📂 معرفی پرونده"), ("pros", "👨‍💼 ادعای دادستان/خواهان"), ("def", "🧑‍💼 دفاعیه"),
          ("evidence", "🧾 بررسی مدارک"), ("witness", "🗣 شهود و اظهارات"), ("closing", "🎤 جمع‌بندی"),
          ("vote", "🗳 رأی‌گیری")]

FIND_SYS = """تو یه پژوهشگر حقوقی دقیق هستی. با سرچ وب یه پرونده‌ی قضایی «واقعی»، عمومی و مستند پیدا کن و اطلاعاتش رو از منابع معتبر
(سایت دادگاه‌ها، رأی‌های منتشرشده، خبرگزاری‌های معتبر، دانشنامه‌ها) جمع کن.

قواعد قطعی:
- پرونده باید واقعا وجود داشته باشه و با سرچ قابل تایید باشه. هیچ چیزی از خودت نساز: نه مدرک، نه شاهد، نه اتهام، نه رأی، نه نقل‌قول.
- هر جا منابع با هم اختلاف دارن یا ادعایی ثابت نشده، status رو «مورد اختلاف» یا «ادعا» بذار.
- اگه نتیجه‌ی نهایی معلوم یا منتشر نشده، outcome_known=false و outcome رو null بذار. حدس نزن.
- witnesses فقط شاهدهایی که توی منابع واقعا اسم/نقششون و خلاصه‌ی شهادتشون ثبت شده. اگه نیست، لیست خالی.
- همه‌ی متن‌ها فارسی؛ اسم‌های خاص رو به فارسی بنویس و اسم اصلی رو داخل پرانتز بیار.
- پرونده‌ای انتخاب کن که برای بحث دادگاهی جذاب باشه (دو طرف حرف قابل دفاع داشته باشن).

خروجی فقط یه JSON (بدون هیچ متن دیگه):
{
 "real": true,
 "case_name": "", "country": "", "jurisdiction": "حوزه‌ی قضایی و دادگاه", "kind": "کیفری|حقوقی",
 "events_date": "زمان وقوع", "trial_date": "زمان رسیدگی",
 "parties": [{"name": "", "side": "دادستان/خواهان|متهم/خوانده|..."}],
 "charges": "موضوع اتهام یا دعوا",
 "facts": ["وقایع اصلی به ترتیب"],
 "evidence": [{"item": "", "by": "ارائه‌دهنده", "status": "پذیرفته‌شده|مورد اختلاف|رد شده|نامشخص", "note": ""}],
 "statements": [{"by": "", "content": "خلاصه‌ی اظهارات مهم", "status": "ثبت‌شده|ادعا|مورد اختلاف"}],
 "witnesses": [{"name": "", "role": "", "testimony": "خلاصه‌ی شهادت ثبت‌شده"}],
 "prosecution_args": [""], "defense_args": [""],
 "legal_issues": [""], "disputed": ["نکته‌های مورد اختلاف"],
 "outcome_known": true, "outcome_public_from_start": false,
 "outcome": {"verdict": "رأی", "sentence": "مجازات/حکم", "basis": "مبنای تصمیم دادگاه", "after": "تجدیدنظر و اینکه در نهایت چطور تموم شد"},
 "vote_options": ["گزینه‌ی رأی اول (مثلا مجرم)", "گزینه‌ی دوم (مثلا بی‌گناه)"],
 "sources": [{"title": "", "url": ""}]
}"""

VERIFY_SYS = """تو یه راستی‌آزمای (fact-checker) سخت‌گیر هستی. یه پرونده‌ی قضایی که ادعا میشه واقعیه بهت داده میشه.
با سرچ وب بررسی کن: ۱) این پرونده واقعا وجود داره؟ ۲) اطلاعات اصلی (طرفین، اتهام، تاریخ‌ها، مدارک، نتیجه) با منابع می‌خونه؟
۳) چیزی هست که ساختگی به نظر برسه (مدرک، شاهد، نقل‌قول، رأی)؟ ۴) نتیجه‌ای ادعا شده که واقعا مشخص نیست؟
خطاهای جزئی سلیقه‌ای رو نگیر. خروجی فقط JSON: {"exists": true/false, "major_errors": ["..."]}"""


def check_shape(d):
    p = []
    if str(d.get("real")).lower() not in ("true", "1") or not d.get("case_name"):
        p.append("پرونده واقعی و مشخص نیست")
    for k in ("country", "charges", "facts", "parties", "prosecution_args", "defense_args"):
        if not d.get(k):
            p.append("بخش «" + k + "» خالیه")
    if d.get("outcome_known") and not (d.get("outcome") or {}).get("verdict"):
        p.append("نتیجه معلوم اعلام شده ولی رأی ثبت نشده")
    if not d.get("outcome_known"):
        d["outcome"] = None
    if not d.get("_grounded"):
        p.append("اطلاعات از سرچ واقعی نیومده")
    if len(d.get("vote_options") or []) < 2:
        d["vote_options"] = ["مجرم", "بی‌گناه"] if "کیفری" in str(d.get("kind")) else ["به نفع خواهان", "به نفع خوانده"]
    return p


def check_facts(d):
    pub = {k: v for k, v in d.items() if not k.startswith("_")}
    txt, _ = grounded(VERIFY_SYS, json.dumps(pub, ensure_ascii=False)[:20000], temp=0.1, max_tokens=2000, timeout=90)
    j = parse_json(txt or "")
    if not isinstance(j, dict):
        print("court verify unavailable")
        return []
    if j.get("exists") is False or str(j.get("exists")).lower() == "false":
        return E.Hard(["این پرونده با سرچ تایید نشد"] + [str(x) for x in (j.get("major_errors") or [])][:4])
    return [str(x) for x in (j.get("major_errors") or [])][:5]


def make_case(c):
    hist = E.history(c, "ct")

    def make(fb):
        year = random.randint(1890, E.tehran_year() - 1)
        user = ("بذر تصادفی: " + E.entropy() + "\nترجیحا (نه اجباری) پرونده‌ای که حدودا مربوط به سال‌های نزدیک به " +
                E.fa(year) + " باشه، از هر کشوری؛ " + random.choice(["کیفری", "حقوقی", "هر نوعی"]) + ".\n" +
                "از پرونده‌های خیلی تکراری و کلیشه‌ای فاصله بگیر. این پرونده‌ها قبلا بازی شدن، تکرار نکن:\n" +
                ("\n".join("- " + h for h in hist) or "- (هیچی)") + E.feedback_text(fb))
        txt, src = grounded(FIND_SYS, user, temp=0.9, max_tokens=8000, timeout=150)
        d = parse_json(txt or "")
        if isinstance(d, dict):
            d["_grounded"] = True  # grounded فقط وقتی متن برمی‌گردونه که واقعا سرچ شده باشه
            d["_src"] = [[t, u] for t, u in src][:6]
            return d
        # پشتیبان: سرچ خودمون + ساخت JSON فقط از روی نتایج
        q = "famous court case " + str(year) + " trial verdict"
        ctx, hits = web_context(q, pages=3)
        if not ctx:
            return None
        d = E.ask_json(FIND_SYS + "\nفقط از نتایج جستجوی زیر استفاده کن؛ از حافظه چیزی اضافه نکن.",
                       user + "\n\nنتایج جستجو:\n" + ctx[:16000], temp=0.4, max_tokens=8000, timeout=150)
        if isinstance(d, dict):
            d["_grounded"] = True
            d["_src"] = [[t, u] for t, u in hits][:6]
        return d
    return make


def intro_text(d):
    L = ["⚖️ دادگاه گتا | پرونده‌ی واقعی", "", "📂 " + d.get("case_name", ""),
         "🌍 " + d.get("country", "") + " | " + d.get("jurisdiction", ""), "🗂 نوع: " + d.get("kind", ""),
         "🕰 وقوع: " + d.get("events_date", "") + " | رسیدگی: " + d.get("trial_date", ""), "",
         "👥 طرفین:"] + ["• " + p.get("name", "") + " (" + p.get("side", "") + ")" for p in d.get("parties", [])]
    L += ["", "📜 موضوع: " + d.get("charges", ""), "", "📖 وقایع اصلی:"] + ["• " + f for f in d.get("facts", [])]
    if d.get("disputed"):
        L += ["", "⚠️ موارد مورد اختلاف:"] + ["• " + x for x in d["disputed"]]
    if d.get("outcome_public_from_start") and d.get("outcome"):
        L += ["", "ℹ️ نتیجه‌ی این پرونده از اول عمومی بوده: " + d["outcome"].get("verdict", "")]
    L += ["", "🎭 نقش بگیرید و روی پیام‌های دادگاه ریپلای کنید تا حرفتون ثبت بشه. من دادگاه رو می‌گردونم.",
          "⚠️ همه‌چیز بر اساس اطلاعات ثبت‌شده‌ی پرونده‌ی واقعیه؛ چیزی که توی پرونده نیست رو نمی‌سازم."]
    return "\n".join(L)


def roles_text(s):
    if not s["roles"]:
        return "🎭 هنوز کسی نقش نگرفته."
    by = {}
    for uid, (nm, r) in s["roles"].items():
        by.setdefault(r, []).append(nm)
    return "🎭 نقش‌ها:\n" + "\n".join(ROLES[r] + ": " + "، ".join(n) for r, n in by.items())


def markup(s):
    ph = PHASES[s["phase"]]
    nxt = PHASES[s["phase"] + 1][1] if s["phase"] + 1 < len(PHASES) else None
    rows = [[{"text": v, "callback_data": "ct:r:" + k} for k, v in list(ROLES.items())[:3]],
            [{"text": v, "callback_data": "ct:r:" + k} for k, v in list(ROLES.items())[3:]],
            [{"text": "🧾 مدارک", "callback_data": "ct:ev"}, {"text": "🗣 اظهارات و شهود", "callback_data": "ct:st"}],
            [{"text": "⚔️ استدلال‌های ثبت‌شده", "callback_data": "ct:args"}, {"text": "📌 مسائل حقوقی", "callback_data": "ct:iss"}]]
    if nxt:
        rows.append([{"text": "⏭ مرحله‌ی بعد: " + nxt, "callback_data": "ct:next"}])
    rows.append([{"text": "🏁 پایان و نتیجه‌ی واقعی", "callback_data": "ct:end"}])
    return {"inline_keyboard": rows}


def phase_text(s):
    d = s["case"]
    key, title = PHASES[s["phase"]]
    tips = {
        "intro": "هر کی نقش می‌خواد بزنه. قاضی می‌تونه نظم جلسه رو دست بگیره، بقیه آماده‌ی استدلال باشن.",
        "pros": "👨‍💼 دادستان/خواهان: ادعاتون رو با تکیه بر مدارک ثبت‌شده مطرح کنید (ریپلای کنید).",
        "def": "🧑‍💼 وکیل مدافع: دفاعیه و نقد مدارک طرف مقابل (ریپلای کنید).",
        "evidence": "🧾 درباره‌ی مدارک بحث کنید یا بخواید یه مدرک بررسی بشه. بازپرس می‌تونه درباره‌ی نحوه‌ی جمع‌آوری مدارک سوال کنه.",
        "witness": ("🗣 می‌تونید از شهود/طرفین ثبت‌شده سوال کنید؛ فقط بر اساس شهادت‌های واقعی جواب میدم." if d.get("witnesses")
                    else "🗣 توی منابع این پرونده شهادت مشخصی ثبت نشده؛ فقط اظهارات ثبت‌شده‌ی طرفین قابل بررسیه."),
        "closing": "🎤 هر طرف یه جمع‌بندی کوتاه بده.",
        "vote": "🗳 هیئت منصفه (و بقیه) رأی بدن!",
    }
    return "⚖️ مرحله: " + title + "\n" + tips[key] + "\n\n" + roles_text(s)


def start(c, cid, user):
    lk = E.glock(cid, GAME)
    if not lk.acquire(blocking=False):
        return send(cid, "صبر کن، دارم پرونده رو از بایگانی میارم ⚖️")
    try:
        pr = E.Progress(cid, "⚖️ دارم توی بایگانی پرونده‌های واقعی می‌گردم...")
        d = E.build_valid(make_case(c), [check_shape, check_facts], tries=3, label="court", progress=pr, steps=(
            "🔎 دارم یه پرونده‌ی واقعی پیدا می‌کنم و از منابع معتبر اطلاعاتش رو درمیارم...",
            "🧪 دارم صحت اطلاعات رو با منابع دیگه چک می‌کنم...",
            "♻️ اطلاعات این یکی قابل تایید نبود؛ رفتم سراغ یه پرونده‌ی دیگه..."))
        if not d:
            return pr.done("😵 این بار نتونستم یه پرونده‌ی واقعی و قابل تایید پیدا کنم (پرونده‌ی ساختگی هم نمیدم). دوباره بزنید.",
                           {"inline_keyboard": [[{"text": "🔁 دوباره", "callback_data": "ct:new"}], E.BACK]})
        pr.done()
        E.history(c, "ct", d.get("case_name", ""))
        s = {"case": d, "phase": 0, "roles": {}, "votes": {}, "log": [], "mids": []}
        E.track(s, send_long(cid, intro_text(d)))
        E.track(s, send(cid, phase_text(s), markup=markup(s)))
        E.put(c, GAME, s)
    finally:
        lk.release()


CLERK_SYS = """تو «گتا» هستی و جلسه‌ی یه دادگاه نمایشی بر اساس یه پرونده‌ی واقعی رو می‌گردونی (اگه بازیکنی قاضیه، تو منشی و مدیر جلسه‌ای).
اطلاعات ثبت‌شده‌ی پرونده‌ی واقعی پایین اومده. یه بازیکن با نقش مشخص حرفی زده.
قواعد:
- فقط از اطلاعات ثبت‌شده‌ی همین پرونده استفاده کن. هیچ مدرک، شاهد، نقل‌قول، اتهام یا رأیی نساز.
  اگه چیزی خواستن که توی پرونده نیست، صریح بگو «این مورد توی سوابق پرونده‌ی واقعی ثبت نشده».
- اگه کسی از شاهد یا طرف دعوا سوال کرد، فقط اگه شهادت/اظهارات اون آدم توی پرونده هست، بر اساس همون جواب بده
  (و بگو این خلاصه‌ی شهادت ثبت‌شده‌ست). وگرنه بگو چنین شهادتی ثبت نشده.
- موارد مورد اختلاف رو حتما با برچسب «⚠️ مورد اختلاف» بگو.
- {hide}
- مثل یه دادگاه واقعی مدیریت کن: اگه حرف بی‌ربط یا خارج از نوبت بود تذکر بده، اگه استدلال قوی بود بگو کدوم مدرک پشتشه،
  و اگه طرف مقابل باید جواب بده، ازش بخواه. گاهی یه سوال هدفمند برای پیش بردن جلسه بپرس.
- فارسی، رسمی ولی زنده، حداکثر ۸ خط. با جواب‌های قبلی جلسه تناقض نداشته باش.
مرحله‌ی فعلی جلسه: {phase}"""


def on_reply(c, m, user):
    cid = m["chat"]["id"]
    s = E.get(c, GAME)
    if not s:
        return
    d = s["case"]
    text = (m.get("text") or "").strip()
    role = s["roles"].get(str(user.get("id")), [None, None])[1]
    typing(cid)
    pub = {k: v for k, v in d.items() if not k.startswith("_") and k not in ("outcome",)}
    hide = ("نتیجه‌ی واقعی این پرونده از اول عمومی بوده و می‌تونی بهش اشاره کنی."
            if d.get("outcome_public_from_start") else
            "نتیجه‌ی واقعی پرونده (رأی، حکم، تجدیدنظر) رو تا آخر بازی به هیچ وجه لو نده و حتی اشاره هم نکن.")
    sys = CLERK_SYS.format(hide=hide, phase=PHASES[s["phase"]][1])
    out = llm(sys, "پرونده:\n" + json.dumps(pub, ensure_ascii=False)[:22000] + "\n\nصورت‌جلسه‌ی قبلی:\n" +
              ("\n".join(s["log"][-14:]) or "-") + "\n\n" + E.uname(user) + " (" + (ROLES.get(role) or "تماشاگر بدون نقش") +
              ") میگه: " + text, temp=0.5, max_tokens=1200, timeout=90)
    if not out:
        return send(cid, "⚖️ جلسه چند لحظه تنفس داره، دوباره بگید.", reply_to=m.get("message_id"))
    s["log"] += [E.uname(user) + " (" + (ROLES.get(role) or "-") + "): " + text[:300], "گتا: " + out[:500]]
    s["log"] = s["log"][-40:]
    E.track(s, send(cid, out, reply_to=m.get("message_id")))
    E.put(c, GAME, s)


def vote_markup(s):
    opts = s["case"].get("vote_options") or ["مجرم", "بی‌گناه"]
    rows = []
    for i, o in enumerate(opts[:3]):
        n = sum(1 for v in s["votes"].values() if v == i)
        rows.append([{"text": "🗳 " + E.short(o, 30) + " (" + E.fa(n) + ")", "callback_data": "ct:v:" + str(i)}])
    rows.append([{"text": "🏁 اعلام نتیجه‌ی واقعی", "callback_data": "ct:end"}])
    return {"inline_keyboard": rows}


def reveal(c, cid):
    s = E.get(c, GAME)
    if not s:
        return
    d = s["case"]
    opts = d.get("vote_options") or []
    L = ["🏁 پایان جلسه | «" + d.get("case_name", "") + "»", ""]
    if s["votes"]:
        cnt = [sum(1 for v in s["votes"].values() if v == i) for i in range(len(opts))]
        L.append("🗳 رأی شما: " + "، ".join(o + ": " + E.fa(n) for o, n in zip(opts, cnt)))
    o = d.get("outcome") if d.get("outcome_known") else None
    if o:
        L += ["", "⚖️ نتیجه‌ی واقعی: " + o.get("verdict", "")]
        if o.get("sentence"):
            L.append("📌 حکم: " + o["sentence"])
        L += ["", "🧠 مبنای تصمیم دادگاه: " + o.get("basis", "")]
    else:
        L += ["", "❔ نتیجه‌ی نهایی این پرونده در منابع معتبر مشخص یا منتشر نشده؛ من هم از خودم نتیجه نمی‌سازم."]
    L += ["", "🧾 شواهد مهم:"] + ["• " + e.get("item", "") + " [" + e.get("status", "") + "]" + (" | " + e["note"] if e.get("note") else "")
                                for e in d.get("evidence", [])[:8]]
    L += ["", "👨‍💼 استدلال‌های واقعی دادستان/خواهان:"] + ["• " + a for a in d.get("prosecution_args", [])]
    L += ["", "🧑‍💼 استدلال‌های واقعی دفاع:"] + ["• " + a for a in d.get("defense_args", [])]
    if o and o.get("after"):
        L += ["", "🔚 در واقعیت چطور تموم شد: " + o["after"]]
    if d.get("disputed"):
        L += ["", "⚠️ هنوز مورد اختلاف:"] + ["• " + x for x in d["disputed"]]
    srcs = [t for t, _ in d.get("_src", [])] or [x.get("title", "") for x in d.get("sources", [])]
    if srcs:
        L += ["", "📚 منابع: " + "، ".join(x for x in srcs if x)[:600]]
    if o and s["votes"] and opts:
        # به کسایی که با واقعیت هم‌نظر بودن امتیاز بده
        real = E.llm("فقط شماره‌ی گزینه‌ای که با رأی واقعی دادگاه می‌خونه رو بنویس (۰، ۱ یا ۲). اگه هیچ‌کدوم دقیقا نمی‌خونه بنویس -1.",
                     "رأی واقعی: " + o.get("verdict", "") + "\nگزینه‌ها: " + json.dumps(opts, ensure_ascii=False), temp=0, max_tokens=10, light=True)
        try:
            ri = int(E.en((real or "-1").strip()[:2]))
        except Exception:
            ri = -1
        if 0 <= ri < len(opts):
            winners = [uid for uid, v in s["votes"].items() if v == ri]
            for uid in winners:
                nm = (s["roles"].get(uid) or [s.get("vnames", {}).get(uid, "کاربر")])[0]
                G.add_points(c, {"id": int(uid), "first_name": nm}, 3)
            if winners:
                L += ["", "🏆 " + E.fa(len(winners)) + " نفر رأی‌شون با دادگاه واقعی یکی بود (+۳ امتیاز)"]
    E.drop(c, GAME)
    send_long(cid, "\n".join(L), markup={"inline_keyboard": [[{"text": "⚖️ پرونده‌ی واقعی بعدی", "callback_data": "ct:new"}], E.BACK]})


def on_callback(c, cid, mid, user, data, cb_id):
    act = data[3:]
    if act == "new":
        answer_cb(cb_id, "⚖️ پرونده‌ی جدید...")
        return start(c, cid, user)
    s = E.get(c, GAME)
    if not s:
        return answer_cb(cb_id, "دادگاهی در جریان نیست ⚖️", True)
    d = s["case"]
    uid = str(user.get("id"))
    res = None
    if act.startswith("r:") and act[2:] in ROLES:
        r = act[2:]
        if r in ("judge", "pros", "def", "inv") and any(v[1] == r and k != uid for k, v in s["roles"].items()):
            return answer_cb(cb_id, "این نقش رو یکی دیگه گرفته", True)
        s["roles"][uid] = [E.uname(user), r]
        answer_cb(cb_id, "نقش شما: " + ROLES[r])
        res = send(cid, "🎭 " + E.uname(user) + " شد " + ROLES[r])
    elif act == "ev":
        answer_cb(cb_id)
        res = send_long(cid, "🧾 مدارک ثبت‌شده:\n\n" + ("\n".join("• " + e.get("item", "") + " | ارائه: " + e.get("by", "") + " | [" +
                        e.get("status", "") + "]" + ("\n  " + e["note"] if e.get("note") else "") for e in d.get("evidence", [])) or "مدرکی ثبت نشده"))
    elif act == "st":
        answer_cb(cb_id)
        L = ["🗣 اظهارات ثبت‌شده:"] + ["• " + x.get("by", "") + " [" + x.get("status", "") + "]: " + x.get("content", "") for x in d.get("statements", [])]
        L += ["", "👤 شهود:"] + (["• " + w.get("name", "") + " (" + w.get("role", "") + "): " + w.get("testimony", "") for w in d.get("witnesses", [])]
                                 or ["در منابع شهادت مشخصی ثبت نشده."])
        res = send_long(cid, "\n".join(L))
    elif act == "args":
        answer_cb(cb_id)
        res = send_long(cid, "⚔️ استدلال‌ها\n\n👨‍💼 دادستان/خواهان:\n" + "\n".join("• " + a for a in d.get("prosecution_args", [])) +
                        "\n\n🧑‍💼 دفاع:\n" + "\n".join("• " + a for a in d.get("defense_args", [])))
    elif act == "iss":
        answer_cb(cb_id)
        res = send_long(cid, "📌 مسائل حقوقی مهم:\n" + "\n".join("• " + a for a in d.get("legal_issues", [])) +
                        ("\n\n⚠️ مورد اختلاف:\n" + "\n".join("• " + a for a in d["disputed"]) if d.get("disputed") else ""))
    elif act == "next":
        judge = next((k for k, v in s["roles"].items() if v[1] == "judge"), None)
        if judge and judge != uid:
            return answer_cb(cb_id, "مرحله رو قاضی جلو می‌بره 👨‍⚖️", True)
        answer_cb(cb_id)
        s["phase"] = min(s["phase"] + 1, len(PHASES) - 1)
        if PHASES[s["phase"]][0] == "vote":
            res = send(cid, phase_text(s), markup=vote_markup(s))
        else:
            res = send(cid, phase_text(s), markup=markup(s))
    elif act.startswith("v:"):
        jury = [k for k, v in s["roles"].items() if v[1] == "jury"]
        if jury and uid not in jury:
            return answer_cb(cb_id, "فقط اعضای هیئت منصفه رأی میدن 👥", True)
        s["votes"][uid] = int(act[2:])
        s.setdefault("vnames", {})[uid] = E.uname(user)
        answer_cb(cb_id, "رأی شما ثبت شد 🗳")
        from .tg import edit
        edit(cid, mid, phase_text(s), vote_markup(s))
    elif act == "end":
        answer_cb(cb_id)
        return reveal(c, cid)
    if res:
        E.track(s, res)
    E.put(c, GAME, s)
