# -*- coding: utf-8 -*-
# 🎩 منتالیست (پاتریک جین): بازیکن یه چیزی توی ذهنش انتخاب می‌کنه و گتا در نقش پاتریک جین با سوال‌های حذفی حدسش می‌زنه.
# هر جواب رو میشه با دکمه‌ی «↩️ برگرد» عوض کرد.
# موضوع هر دور تازه ساخته میشه. برای عدد، سوال‌ها با حذف واقعی گزینه‌ها انتخاب میشن؛
# برای بقیه، مدل با حافظه‌ی کامل جواب‌های قبلی سوالی می‌پرسه که بیشترین حذف رو داشته باشه.
import json
import math
import copy
import random

from . import engine as E
from .tg import send, edit, answer_cb, typing
from . import games as G

GAME = "mr"

DIFF = {
    #        اسم         بازه‌ی عدد   سوال عدد  سوال غیرعددی  وسعت موضوع
    "easy": ("🟢 آسان", 30, 8, 16, "یه دسته‌ی کوچیک و ملموس با حدود ۲۰ تا ۵۰ گزینه‌ی رایج که هر بچه‌ای می‌شناسه"),
    "mid": ("🟡 متوسط", 200, 11, 20, "یه دسته‌ی متوسط با چند صد گزینه"),
    "hard": ("🟠 سخت", 2000, 14, 22, "یه دسته‌ی بزرگ با هزاران گزینه، مثل آدم‌های معروف، فیلم‌ها یا مکان‌ها"),
    "xhard": ("🔴 خیلی سخت", 50000, 19, 25, "یه دسته‌ی خیلی وسیع یا انتزاعی (مثل مفهوم‌ها، احساس‌ها، شخصیت‌های داستانی، شغل‌ها یا اشیای خاص) که حدس زدنش واقعا سخته"),
}

ANS = {"y": "آره", "n": "نه", "d": "نمی‌دونم", "p": "تا حدی/شاید"}


def diff_menu(cid, mid=None):
    rows = [[{"text": v[0], "callback_data": "mr:d:" + k}] for k, v in DIFF.items()]
    rows.append(E.BACK)
    t = ("🎩 سلام! من پاتریک جین‌ام، منتالیست.\n"
         "نه، ذهن‌خوانی وجود نداره... من فقط آدم‌ها رو خیلی خوب می‌خونم 😏\n\n"
         "تو یه چیزی توی ذهنت انتخاب می‌کنی، من با چند تا سوال ساده از توی سرت بیرونش میکشم 🔮\n"
         "اگه یه جا اشتباهی دکمه‌ی غلط رو زدی، «↩️ برگرد» رو بزن و جوابت رو عوض کن.\n"
         "موضوع هر دور رو خودم همون لحظه انتخاب می‌کنم. سختی رو بزن:")
    return edit(cid, mid, t, {"inline_keyboard": rows}) if mid else send(cid, t, markup={"inline_keyboard": rows})


# (تعداد سوال عدد = log2(بازه) + ۳ تا همیشه با جواب‌های درست به یه عدد برسه)

# ---------------------------- منطق عدد ----------------------------

def is_prime(n):
    if n < 2:
        return False
    for i in range(2, int(math.isqrt(n)) + 1):
        if n % i == 0:
            return False
    return True


def ev_pred(p, x):
    k = p[0]
    if k == "ge":
        return x >= p[1]
    if k == "div":
        return x % p[1] == 0
    if k == "prime":
        return is_prime(x)
    if k == "square":
        return math.isqrt(x) ** 2 == x
    if k == "has":
        return str(p[1]) in str(x)
    if k == "dsum_even":
        return sum(map(int, str(x))) % 2 == 0
    if k == "last":
        return x % 10 in p[1]
    if k == "digits":
        return len(str(x)) == p[1]
    if k == "between":
        return p[1] <= x <= p[2]
    return False


def q_text(p):
    k = p[0]
    if k == "ge":
        return "عددت بزرگ‌تر یا مساوی " + E.fa(p[1]) + " هست؟"
    if k == "div":
        return "عددت بر " + E.fa(p[1]) + " بخش‌پذیره؟"
    if k == "prime":
        return "عددت اوله؟ (فقط بر ۱ و خودش بخش‌پذیر)"
    if k == "square":
        return "عددت مربع کامله؟ (مثل ۹، ۱۶، ۴۹)"
    if k == "has":
        return "توی رقم‌های عددت رقم " + E.fa(p[1]) + " هست؟"
    if k == "dsum_even":
        return "مجموع رقم‌های عددت زوجه؟"
    if k == "last":
        return "رقم یکان عددت یکی از اینهاست: " + "، ".join(E.fa(x) for x in sorted(p[1])) + "؟"
    if k == "digits":
        return "عددت " + E.fa(p[1]) + " رقمیه؟"
    if k == "between":
        return "عددت بین " + E.fa(p[1]) + " و " + E.fa(p[2]) + " هست؟ (خودشون هم حسابن)"
    return "?"


def pick_number_q(cands, asked):
    srt = sorted(cands)
    n = len(srt)
    preds = []
    for frac in (0.5, random.uniform(0.3, 0.7), random.uniform(0.4, 0.6)):
        preds.append(("ge", srt[min(n - 1, max(1, int(n * frac)))]))
    a = random.randint(0, n // 2)
    preds.append(("between", srt[a], srt[min(n - 1, a + n // 2)]))
    for d in range(2, 12):
        preds.append(("div", d))
    preds += [("prime",), ("square",), ("dsum_even",)]
    if srt[-1] >= 10:
        preds += [("has", k) for k in range(10)]
        preds += [("digits", k) for k in range(1, len(str(srt[-1])) + 1)]
    preds.append(("last", tuple(sorted(random.sample(range(10), 5)))))
    scored = []
    for p in preds:
        if p in asked:
            continue
        y = sum(1 for x in srt if ev_pred(p, x))
        if 0 < y < n:
            scored.append((abs(2 * y - n), random.random(), p))
    if not scored:
        return None
    scored.sort()
    best = scored[0][0]
    # بین سوال‌هایی که تقریبا به اندازه‌ی بهترین گزینه حذف می‌کنن، یکی رو تصادفی بردار تا هر بار فرق کنه
    # (بازه‌ی تحمل کمه تا سوال‌ها همیشه تقریبا نصف‌نصف حذف کنن و سوتی نده)
    good = [p for sc, _, p in scored if sc <= best + max(1, n // 20)]
    return random.choice(good[:4])


# ---------------------------- شخصیت پاتریک جین و واکنش ----------------------------

JANE = ("تو گتا هستی که الان نقش «پاتریک جین» (منتالیست سریال The Mentalist) رو بازی می‌کنی: خونسرد، جذاب، "
        "شوخ، کمی از خود راضی و با لبخند موذیانه. ادعای ذهن‌خوانی رو با شوخی رد می‌کنی و میگی فقط آدم‌ها رو خوب می‌خونی. "
        "گاهی به چای، کاناپه، جزئیات رفتار طرف یا تردیدش توی جواب دادن اشاره می‌کنی. فارسی محاوره‌ای.")


def react(s, situation):
    sys = (JANE + " یه جمله‌ی خیلی کوتاه (حداکثر ۱۵ کلمه) واکنش نشون بده، با یه ایموجی. "
           "واکنش‌هات قبلا اینا بوده، شبیهشون نگو: " + " | ".join(s.get("reacts", [])[-6:]))
    out = E.llm(sys, situation + "\nبذر: " + E.entropy(), temp=1.1, max_tokens=120, light=True) or ""
    out = out.strip().split("\n")[0][:160]
    if out:
        s.setdefault("reacts", []).append(out)
        s["reacts"] = s["reacts"][-10:]
    return out


BACK_ROW = [{"text": "↩️ برگرد، جواب قبلی رو عوض کنم", "callback_data": "mr:b"}]


def ans_markup(kind, back=False):
    rows = [[{"text": "✅ آره", "callback_data": "mr:a:y"}, {"text": "❌ نه", "callback_data": "mr:a:n"}]]
    if kind != "num":
        rows.append([{"text": "🤷 نمی‌دونم", "callback_data": "mr:a:d"}, {"text": "🤏 تا حدی", "callback_data": "mr:a:p"}])
    if back:
        rows.append(BACK_ROW)
    rows.append([{"text": "🛑 بی‌خیال", "callback_data": "mr:quit"}])
    return {"inline_keyboard": rows}


def guess_markup(back=False):
    rows = [[{"text": "🎯 درسته!", "callback_data": "mr:g:y"}, {"text": "🙅 نه، اشتباهه", "callback_data": "mr:g:n"}]]
    if back:
        rows.append(BACK_ROW)
    return {"inline_keyboard": rows}


def again_markup(back=False):
    rows = [[{"text": "🔁 یه دور دیگه", "callback_data": "mr:menu"}]]
    if back:
        rows.append([{"text": "↩️ اشتباه زدم، برگرد", "callback_data": "mr:b"}])
    rows.append(E.BACK)
    return {"inline_keyboard": rows}


def header(s):
    return ("🎩 منتالیست | " + DIFF[s["diff"]][0] + " | موضوع: " + s["topic"] +
            "\n❓ سوال " + E.fa(min(s["asked"] + 1, s["max_q"])) + " از " + E.fa(s["max_q"]))


# ---------------------------- برگشت (عوض کردن جواب) ----------------------------

SNAP_KEYS = ("qa", "preds", "asked", "wrong", "cur", "guess", "phase", "cands", "screen", "awarded")


def snapshot(s):
    """قبل از هر جواب، وضعیت رو نگه می‌داریم تا بازیکن بتونه برگرده و جوابش رو عوض کنه."""
    snap = {k: copy.deepcopy(s.get(k)) for k in SNAP_KEYS}
    s.setdefault("undo", []).append(snap)
    s["undo"] = s["undo"][-30:]


def restore(c, s, user):
    if not s.get("undo"):
        return False
    snap = s["undo"].pop()
    if (s.get("awarded") or 0) > (snap.get("awarded") or 0):
        G.add_points(c, user, -3)  # امتیاز بردی که با جواب اشتباه گرفته شده بود پس گرفته میشه
    for k in SNAP_KEYS:
        s[k] = snap.get(k)
    return True


def screen_markup(s):
    back = bool(s.get("undo"))
    if s.get("phase") == "guess":
        return guess_markup(back)
    if s.get("phase") == "ask":
        return ans_markup(s["kind"], back)
    return {"inline_keyboard": [[{"text": "😌 انتخاب کردم، بپرس", "callback_data": "mr:go"}]]}


# ---------------------------- شروع دور ----------------------------

TOPIC_SYS = ("تو طراح بازی «۲۰ سوالی» هستی. برای یه دور جدید یه دسته‌ی موضوعی انتخاب کن که بازیکن یه چیز ازش "
             "توی ذهنش انتخاب کنه. وسعت دسته: {width}. دسته باید واضح و مرزش مشخص باشه (بازیکن دقیقا بدونه از چی انتخاب کنه) "
             "و با سوال‌های بله/خیر قابل حدس باشه. از دسته‌های مبهم یا خیلی تخصصی که آدم معمولی نمی‌شناسه دوری کن. "
             "خروجی JSON: {{\"topic\": \"اسم کوتاه دسته\", \"instruction\": \"یه جمله به بازیکن که چی انتخاب کنه\", "
             "\"hook\": \"یه جمله‌ی نمایشی و بامزه به سبک پاتریک جین برای شروع\"}}")


def start(c, cid, user, diff):
    typing(cid)
    use_num = random.random() < 0.25
    d = DIFF[diff]
    s = {"diff": diff, "pid": user.get("id"), "pname": E.uname(user), "qa": [], "asked": 0, "max_q": d[2] if use_num else d[3],
         "wrong": [], "reacts": [], "mids": [], "phase": "ready", "undo": [], "awarded": 0}
    if use_num:
        s.update({"kind": "num", "topic": "عدد بین ۱ تا " + E.fa(d[1]), "hi": d[1], "preds": []})
        intro = "یه عدد صحیح بین ۱ تا " + E.fa(d[1]) + " توی ذهنت انتخاب کن. فقط محکم بهش فکر کن 🫖"
    else:
        hist = E.history(c, "mr")
        t = E.ask_json(TOPIC_SYS.format(width=d[4]),
                       "بذر: " + E.entropy() + "\nاین دسته‌ها اخیرا اومده، تکرار نکن: " + ("، ".join(hist) or "-"),
                       temp=1.1, max_tokens=400, light=True) or {}
        if not isinstance(t, dict) or not t.get("topic"):
            return send(cid, "🎩 چاییم سرد شد و تمرکزم پرید... یه لحظه دیگه دوباره بزن.",
                        markup={"inline_keyboard": [[{"text": "🔁 دوباره", "callback_data": "mr:d:" + diff}], E.BACK]})
        E.history(c, "mr", t["topic"])
        s.update({"kind": "free", "topic": t["topic"], "cands": []})
        intro = (t.get("hook", "") + "\n" + t.get("instruction", "")).strip()
    txt = ("🎩 منتالیست | " + DIFF[diff][0] + "\nمن پاتریک جین‌ام و الان قراره ذهنت رو بخونم 😏\n\n" + intro +
           "\n🤫 به هیچ‌کس نگو! فقط " + s["pname"] + " جواب میده.\nمن حداکثر " + E.fa(s["max_q"]) +
           " سوال دارم. اگه اشتباهی زدی، «↩️ برگرد» هست.\n\nوقتی انتخاب کردی بزن 👇")
    res = send(cid, txt, markup={"inline_keyboard": [[{"text": "😌 انتخاب کردم، بپرس", "callback_data": "mr:go"}]]})
    E.track(s, res)
    E.put(c, GAME, s)


# ---------------------------- حرکت بعدی ----------------------------

FREE_SYS = """تو یه استاد بازی «۲۰ سوالی» هستی (در نقش پاتریک جین، منتالیست). بازیکن یه چیز از دسته‌ی «{topic}» انتخاب کرده.
سختی: {diff}. تا الان {asked} سوال پرسیدی و {left} سوال مونده.

روش کار (دقیق و بدون سوتی):
۱) همه‌ی سوال و جواب‌ها رو یکی‌یکی مرور کن. «آره» و «نه» قطعی‌ان. «نمی‌دونم» هیچ اطلاعاتی نمیده. «تا حدی/شاید» یعنی نسبی یا بعضی وقتا
   (نه قطعا آره نه قطعا نه).
۲) candidates: ۵ تا ۱۲ گزینه‌ی واقعی و مشخص از همین دسته که با «همه‌ی» جواب‌های قطعی سازگارن، به ترتیب احتمال.
   هر گزینه‌ای که حتی با یکی از جواب‌ها ناسازگاره رو کنار بذار. حدس‌های ردشده: {wrong}، هیچ‌وقت دوباره نیار.
۳) اگه هنوز چند گزینه‌ی محتمل هست، بهترین سوال بله/خیر رو بپرس: سوالی که تقریبا نصف گزینه‌های ممکن (نه فقط این لیست) رو حذف کنه،
   واضح و بی‌ابهام باشه (آدم معمولی بتونه مطمئن جواب بده)، و با سوال‌های قبلی تکراری یا هم‌معنی نباشه.
   از کلی به جزئی برو. سوال‌های دو‌پهلو یا ترکیبی («الف یا ب؟») نپرس.
۴) فقط وقتی حدس بزن که واقعا مطمئنی (confidence حداقل ۸۰) یا ۱ سوال بیشتر نمونده. حدس باید یه چیز مشخص باشه، نه یه دسته.
۵) reaction: یه واکنش خیلی کوتاه و نمایشی به سبک پاتریک جین به آخرین جواب بازیکن (غیرتکراری؛ قبلی‌ها: {reacts}).
{extra}
خروجی فقط JSON:
{{"analysis": "یه خط: چی می‌دونیم", "candidates": ["..."], "confidence": 0-100, "action": "ask" یا "guess",
  "question": "سوال بله/خیر", "guess": "حدس", "reaction": ""}}"""

VERIFY_SYS = """تو داور دقیق بازی «۲۰ سوالی» هستی. دسته: «{topic}». یه حدس و همه‌ی سوال‌وجواب‌های بازیکن بهت داده میشه.
برای هر سوال بررسی کن اگه جواب واقعی «{guess}» بود، بازیکن منطقا همین جواب رو می‌داد یا نه.
«نمی‌دونم» و «تا حدی/شاید» هیچ‌وقت تناقض حساب نمیشن. فقط تناقض‌های واضح و قطعی رو بگو.
خروجی فقط JSON: {{"consistent": true/false, "conflicts": ["شماره و دلیل کوتاه"], "better": ["تا ۳ گزینه‌ی دیگه که با همه‌ی جواب‌ها کاملا سازگارن"]}}"""


def qa_text(s):
    return "\n".join(E.fa(i + 1) + ") " + q + " → " + a for i, (q, a) in enumerate(s["qa"])) or "(هنوز سوالی نپرسیدی)"


def verify_guess(s, guess):
    """قبل از حدس، دوباره با همه‌ی جواب‌ها چکش می‌کنیم که سوتی نده."""
    if not s["qa"]:
        return True, []
    j = E.ask_json(VERIFY_SYS.format(topic=s["topic"], guess=guess), "حدس: " + guess + "\n\nسوال و جواب‌ها:\n" + qa_text(s),
                   temp=0.1, max_tokens=700, timeout=60) or {}
    if not isinstance(j, dict) or "consistent" not in j:
        return True, []
    ok = j.get("consistent") is True or str(j.get("consistent")).lower() == "true"
    better = [str(x).strip() for x in (j.get("better") or []) if str(x).strip() and str(x).strip() not in s["wrong"]]
    return ok, better


def _norm(x):
    return str(x or "").replace("\u200c", "").replace(" ", "").strip().lower()


def next_move(c, cid, s, mid=None):
    left = s["max_q"] - s["asked"]
    back = bool(s.get("undo"))
    if s["kind"] == "num":
        cands = [x for x in range(1, s["hi"] + 1) if all(ev_pred(tuple(p), x) == (a == "y") for p, a in s["preds"])
                 and x not in s["wrong"]]
        if not cands:
            return lied(c, cid, s, mid)
        if len(cands) == 1 or left <= 1:
            g = random.choice(cands)
            s["guess"] = g
            s["phase"] = "guess"
            r = react(s, "داری حدس نهایی رو میزنی. " + E.fa(len(cands)) + " گزینه مونده بود.")
            return show(c, cid, s, mid, header(s) + "\n\n" + r + "\n\n🔮 عددی که توی ذهنته... " + E.fa(g) + "!", guess_markup(back))
        p = pick_number_q(cands, [tuple(x) for x, _ in s["preds"]])
        if not p:
            g = random.choice(cands)
            s["guess"], s["phase"] = g, "guess"
            return show(c, cid, s, mid, header(s) + "\n\n🔮 عددت " + E.fa(g) + " ـه!", guess_markup(back))
        s["cur"] = list(p)
        s["phase"] = "ask"
        r = react(s, "بازیکن به سوال قبلی جواب داد. هنوز " + E.fa(len(cands)) + " عدد ممکن مونده. سوال بعدیت: " + q_text(p)) if s["qa"] else ""
        return show(c, cid, s, mid, header(s) + "\n\n" + (r + "\n\n" if r else "") + "❓ " + q_text(p), ans_markup("num", back))

    wrong_n = [_norm(w) for w in s["wrong"]]
    move, extra = None, ""
    for attempt in range(4):
        mv = E.ask_json(FREE_SYS.format(topic=s["topic"], diff=DIFF[s["diff"]][4], asked=s["asked"], left=left,
                                        wrong="، ".join(map(str, s["wrong"])) or "-", reacts=" | ".join(s["reacts"][-5:]) or "-",
                                        extra=extra),
                        "سوال و جواب‌ها:\n" + qa_text(s), temp=0.35, max_tokens=1200, timeout=90, think=True) or {}
        if not isinstance(mv, dict):
            continue
        cands = [str(x).strip() for x in (mv.get("candidates") or []) if str(x).strip() and _norm(x) not in wrong_n]
        mv["candidates"] = cands
        try:
            conf = int(float(E.en(str(mv.get("confidence") or 0))))
        except Exception:
            conf = 0
        q = (mv.get("question") or "").strip()
        g = (mv.get("guess") or "").strip() or (cands[0] if cands else "")
        want_guess = mv.get("action") == "guess" or left <= 1
        # خیلی زود و بی‌دلیل حدس نزن؛ اگه هنوز سوال داریم و مطمئن نیست، بپرسه
        early = s["asked"] < 4 and conf < 95  # با ۲-۳ سوال حدس زدن یعنی شانسی؛ سوتی نده
        if want_guess and left > 1 and (conf < 75 or early) and q and not G.similar(q, [x for x, _ in s["qa"]], 0.8):
            want_guess = False
        if want_guess and g and _norm(g) not in wrong_n:
            ok, better = verify_guess(s, g)
            if not ok:
                alt = next((b for b in better + cands if _norm(b) not in wrong_n and _norm(b) != _norm(g)), None)
                if alt and verify_guess(s, alt)[0]:
                    g, ok = alt, True
            if ok or left <= 1:
                mv["action"], mv["guess"] = "guess", g
                move = mv
                break
            wrong_n.append(_norm(g))
            extra = ("\nمهم: «" + g + "» با بعضی جواب‌ها نمی‌خونه، حدسش نزن." +
                     (" هنوز " + E.fa(left) + " سوال داری؛ یه سوال دقیق‌تر بپرس." if left > 1 else ""))
            continue
        if q and left > 1 and not G.similar(q, [x for x, _ in s["qa"]], 0.8):
            mv["action"] = "ask"
            move = mv
            break
        extra = "\nمهم: سوال قبلیت تکراری یا خالی بود؛ یه سوال کاملا جدید و متفاوت بپرس."
    if not move:
        return show(c, cid, s, mid, "🎩 یه لحظه... داره از دستم در میره! دوباره بزن.",
                    {"inline_keyboard": [[{"text": "🔁 ادامه", "callback_data": "mr:go"}]] + ([BACK_ROW] if back else [])})
    s["cands"] = move.get("candidates") or []
    r = (move.get("reaction") or "").strip()
    if r:
        s["reacts"].append(r)
        s["reacts"] = s["reacts"][-10:]
    if move["action"] == "guess":
        s["guess"], s["phase"] = move["guess"], "guess"
        return show(c, cid, s, mid, header(s) + "\n\n" + r + "\n\n🔮 داره میاد... جوابت «" + move["guess"] + "» ـه!", guess_markup(back))
    s["cur"], s["phase"] = move["question"], "ask"
    return show(c, cid, s, mid, header(s) + "\n\n" + (r + "\n\n" if r and s["qa"] else "") + "❓ " + move["question"], ans_markup("free", back))


def show(c, cid, s, mid, text, mk):
    s["screen"] = text
    res = edit(cid, mid, text, mk) if mid else None
    if not (res or {}).get("ok"):
        res = send(cid, text, markup=mk)
        E.track(s, res)
    E.put(c, GAME, s)


def lied(c, cid, s, mid):
    r = react(s, "جواب‌های بازیکن با هم تناقض داشت و هیچ عددی با همه‌ش جور در نمیاد؛ با لبخند مچش رو بگیر.")
    s["phase"] = "lied"
    return show(c, cid, s, mid, "🤨 " + r + "\n\nهیچ عددی با همه‌ی جواب‌هات جور در نمیاد! یا اشتباهی یه دکمه رو زدی "
                                          "یا داری منو می‌پیچونی 😏\n↩️ اگه اشتباه زدی، برگرد و درستش کن.", again_markup(bool(s.get("undo"))))


def on_callback(c, cid, mid, user, data, cb_id):
    act = data[3:]
    if act == "menu":
        answer_cb(cb_id)
        return diff_menu(cid, mid)
    if act.startswith("d:"):
        answer_cb(cb_id, "🎩 پاتریک جین داره چاییش رو می‌خوره و موضوع رو انتخاب می‌کنه...")
        return start(c, cid, user, act[2:] if act[2:] in DIFF else "mid")
    s = E.get(c, GAME)
    if not s:
        return answer_cb(cb_id, "بازی‌ای در جریان نیست؛ یه دور جدید شروع کن 🎩", True)
    if user.get("id") != s.get("pid"):
        return answer_cb(cb_id, "فقط " + s.get("pname", "") + " جواب میده 🤫", True)
    lk = E.glock(cid, GAME)
    if not lk.acquire(blocking=False):
        return answer_cb(cb_id, "صبر کن، دارم فکر می‌کنم 🤔")
    try:
        if act == "b":
            if not restore(c, s, user):
                return answer_cb(cb_id, "جوابی نیست که برگردم 🤷", True)
            answer_cb(cb_id, "↩️ برگشتم؛ جوابت رو عوض کن")
            return show(c, cid, s, mid, (s.get("screen") or header(s)) , screen_markup(s))
        answer_cb(cb_id)
        if act == "quit":
            E.drop(c, GAME)
            return edit(cid, mid, "🛑 باشه، بازی تموم شد. ولی بین خودمون باشه، می‌دونستم چیه 😏", again_markup())
        if act == "go" and s["phase"] in ("ready", "ask"):
            if s["phase"] == "ready":
                s["phase"] = "ask"
            return next_move(c, cid, s, mid)
        if act.startswith("a:") and s["phase"] == "ask" and s.get("cur") is not None:
            a = act[2:]
            if a not in ANS or (s["kind"] == "num" and a not in ("y", "n")):
                return
            snapshot(s)
            if s["kind"] == "num":
                s["preds"].append([s["cur"], a])
                s["qa"].append([q_text(tuple(s["cur"])), ANS[a]])
            else:
                s["qa"].append([s["cur"], ANS[a]])
            s["asked"] += 1
            s["cur"] = None
            return next_move(c, cid, s, mid)
        if act.startswith("g:") and s["phase"] == "guess":
            snapshot(s)
            s["asked"] += 1
            if act == "g:y":
                r = react(s, "حدست درست بود! با " + E.fa(s["asked"]) + " سوال. با خونسردی پز بده.")
                s["phase"] = "won"
                return show(c, cid, s, mid, "🎯 " + str(s["guess"]) + "!\n\n" + r + "\n\n🎩 با " + E.fa(s["asked"]) +
                            " سوال ذهنت رو خوندم. پاتریک جین ۱ - " + s["pname"] + " ۰ 😎", again_markup(True))
            s["wrong"].append(s["guess"])
            if s["kind"] != "num":
                s["qa"].append(["آیا «" + str(s["guess"]) + "» ـه؟", "نه"])
            if s["asked"] >= s["max_q"]:
                G.add_points(c, user, 3)
                s["awarded"] = (s.get("awarded") or 0) + 1
                r = react(s, "باختی! بازیکن تونست ذهنش رو ازت قایم کنه. با غرور زخمی ولی با کلاس کنار بیا.")
                s["phase"] = "reveal"
                txt = ("😩 " + r + "\n\nبردی " + s["pname"] + "! (+۳ امتیاز)\n" +
                       ("حالا روی همین پیام ریپلای کن و بگو جوابت چی بود 👀" if s["kind"] != "num" else "حالا بگو عددت چند بود؟ (ریپلای کن)"))
                return show(c, cid, s, mid, txt, again_markup(True))
            s["phase"] = "ask"
            return next_move(c, cid, s, mid)
    finally:
        lk.release()


def on_reply(c, m, user):
    """بعد از باخت، بازیکن جوابش رو میگه و پاتریک جین جواب‌هاش رو باهاش چک می‌کنه."""
    cid = m["chat"]["id"]
    s = E.get(c, GAME)
    if not s or s.get("phase") != "reveal" or user.get("id") != s.get("pid"):
        return False
    secret = (m.get("text") or "").strip()
    typing(cid)
    if s["kind"] == "num":
        try:
            x = int(E.en(secret))
        except Exception:
            send(cid, "عدد بگو 😑", reply_to=m.get("message_id"))
            return True
        bad = [q_text(tuple(p)) for p, a in s["preds"] if ev_pred(tuple(p), x) != (a == "y")]
        txt = ("😤 " + E.fa(x) + "؟! " + ("ولی این جوابات با این عدد نمی‌خونه:\n" + "\n".join("• " + b for b in bad) +
                                         "\nیا اشتباهی زدی یا تقلب کردی 😏" if bad else "حق با تو بود، منصفانه بردی 👏"))
    else:
        sys = (JANE + " باختی. بازیکن الان گفته جوابش چی بود. سوال‌ها و جواب‌هاش رو با این جواب دقیق چک کن؛ "
               "اگه جوابی واضحا غلط داده بود با شوخی مچش رو بگیر و بگو کدوم سوال، وگرنه با کلاس قبول کن باختی. حداکثر ۴ خط.")
        txt = E.llm(sys, "دسته: " + s["topic"] + "\nجواب واقعی: " + secret + "\nسوال‌ها:\n" + qa_text(s),
                    temp=0.6, max_tokens=500) or "اوه! " + secret + "؟ باشه، قبول 😩"
    E.drop(c, GAME)
    send(cid, txt, reply_to=m.get("message_id"), markup=again_markup())
    return True
