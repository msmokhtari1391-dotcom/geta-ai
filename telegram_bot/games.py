# -*- coding: utf-8 -*-
# بازی‌ها و سرگرمی‌های گتا: پروفایل علاقه‌مندی، جرعت حقیقت، چالش، کوییز، کدوم بهتره، معما، درصد عشق
# همه‌ی متن‌ها لحظه‌ای با هوش مصنوعی ساخته میشن (هیچ لیست سوال آماده‌ای نداریم).
import difflib
import hashlib
import random
import re
import time

from .ai import llm
from .tg import send, edit, answer_cb, typing, msg_id
from .storage import LOCK, save_db

INTERESTS = {
    "sport": "⚽ ورزش", "game": "🎮 گیم", "movie": "🎬 فیلم و سریال",
    "music": "🎵 موسیقی", "tech": "💻 تکنولوژی", "anime": "🍥 انیمه",
    "food": "🍕 غذا", "travel": "✈️ سفر", "school": "📚 درس و مدرسه",
    "friends": "💞 رفاقت و رابطه", "car": "🏎 ماشین", "meme": "😂 میم و طنز",
}
SPICE = {"soft": "😇 ملایم", "fun": "😏 باحال", "bold": "🔥 جسورانه"}
SPICE_DESC = {
    "soft": "خیلی ملایم و بی‌خطر، مناسب هر جمعی.",
    "fun": "بامزه و یکم خجالت‌آور، ولی دوستانه.",
    "bold": "جسورانه و چالشی‌تر، طوری که طرف یکم به چالش بیفته؛ ولی همچنان بدون محتوای جنسی.",
}
RED_LINES = (
    "خط قرمزها (همیشه): هیچ محتوای جنسی، هیچ کار خطرناک یا آسیب به خود و دیگران، "
    "هیچ خرج پول، هیچ درخواست اطلاعات شخصی (آدرس، شماره، رمز، عکس خصوصی)، "
    "هیچ اذیت کردن آدم‌های بیرون از گروه، هیچ توهین قومیتی، مذهبی یا جنسیتی."
)

# زاویه‌ها فقط «جهت فکر» به مدل میدن تا هر بار سوال از یه جای جدید بیاد (متن آماده نیستن)
TRUTH_ANGLES = ["خاطره‌ی خجالت‌آور", "عادت‌های عجیب", "گوشی و شبکه‌های اجتماعی", "آینده و آرزوها",
                "ترس‌ها", "اولین‌ها", "دروغ‌های کوچیک", "اعضای همین گروه", "مدرسه یا کار",
                "خانواده (با احترام)", "سلیقه‌ی عجیب", "رازهای بی‌خطر", "انتخاب‌های سخت",
                "قضاوت‌های اولیه", "کارهای یواشکی بچگی", "علاقه‌مندی‌های خودش"]
DARE_ANGLES = ["ویس", "استیکر و ایموجی", "تقلید صدا یا لهجه", "نوشتن شعر یا رپ", "تایپ با محدودیت",
               "پروفایل یا اسم موقت", "تعریف کردن از یه عضو گروه", "بازیگری", "داستان‌سازی",
               "سرعت و زمان", "علاقه‌مندی‌های خودش", "خوندن آهنگ", "طراحی با ایموجی", "اعتراف بامزه"]

BACK = [{"text": "🏠 منوی اصلی", "callback_data": "m:menu"}]

TD = {}       # وضعیت جرعت حقیقت هر چت (فقط تو رم)
QUIZ = {}     # mid -> اطلاعات کوییز
WYR = {}      # mid -> رای‌های کدوم بهتره
RIDDLE = {}   # cid -> معمای فعال


# ---------------------------- کمکی‌ها ----------------------------

def uname(user):
    return (user.get("first_name") or user.get("username") or "کاربر")[:25]


def tone(c):
    if c.get("mode") == "evil":
        return "لحنت شیطون و تیکه‌دار باشه ولی فحش رکیک نده."
    if c.get("mode") == "angry":
        return "لحنت کلافه، غرغرو و پر از تیکه‌ی بامزه باشه ولی هیچ فحشی نده."
    if c.get("mode") == "kind":
        return "لحنت مهربون و پرانرژی باشه."
    if c.get("mode") == "jane":
        return "با لحن پاتریک جین باشه: خونسرد، باهوش و موذیانه."
    return "لحنت خودمونی و باحال باشه."


def group_interests(c):
    count = {}
    for p in c["players"].values():
        for k in p.get("ints", []):
            count[k] = count.get(k, 0) + 1
    top = sorted(count, key=lambda k: -count[k])
    return [INTERESTS[k] for k in top if k in INTERESTS]


def player_profile(p):
    ints = "، ".join(INTERESTS[k] for k in p.get("ints", []) if k in INTERESTS) or "نامشخص"
    about = p.get("about") or "چیزی نگفته"
    return "علاقه‌ها: " + ints + " | درباره خودش: " + about


def similar(a, hist, th=0.62):
    a = re.sub(r"\W+", "", a)
    for h in hist:
        if difflib.SequenceMatcher(None, a, re.sub(r"\W+", "", h)).ratio() > th:
            return True
    return False


def remember(lst, text, n=60):
    lst.append(text[:200])
    del lst[:-n]


def add_points(c, user, n=1):
    with LOCK:
        s = c["scores"].setdefault(str(user["id"]), {"name": uname(user), "p": 0})
        s["name"] = uname(user)
        s["p"] += n
    save_db()


def ensure_player(c, user):
    with LOCK:
        p = c["players"].setdefault(str(user["id"]), {"name": uname(user), "ints": [], "about": ""})
        p["name"] = uname(user)
        return p


# ---------------------------- پروفایل علاقه‌مندی ----------------------------

def survey_text(c):
    lines = ["🎯 قبل بازی بگید به چی علاقه دارید تا سوال‌ها مخصوص خودتون ساخته بشه!", "",
             "۱) علاقه‌هاتو بزن (چندتا هم میشه، دوباره بزنی برمی‌داره)",
             "۲) بگو بازی چقدر تند باشه",
             "۳) یه ریپلای به همین پیام بزن و یکم از خودت بگو (مثلا: طرفدار رئالم، کنکوری‌ام، عاشق فورتنایت)",
             ""]
    if c["players"]:
        lines.append("👥 بازیکن‌ها:")
        for p in list(c["players"].values())[:25]:
            ints = " ".join(INTERESTS[k].split()[0] for k in p.get("ints", []) if k in INTERESTS)
            lines.append("• " + p["name"] + " " + ints + (" 📝" if p.get("about") else ""))
    else:
        lines.append("هنوز کسی ثبت‌نام نکرده 👀")
    lines.append("")
    lines.append("🌶 تندی بازی: " + SPICE[c["spice"]])
    return "\n".join(lines)


def survey_markup():
    keys = list(INTERESTS.items())
    rows = [[{"text": v, "callback_data": "int:" + k} for k, v in keys[i:i + 3]] for i in range(0, len(keys), 3)]
    rows.append([{"text": v, "callback_data": "sp:" + k} for k, v in SPICE.items()])
    rows.append([{"text": "🙋 منم بازی", "callback_data": "join"},
                 {"text": "▶️ شروع جرعت حقیقت", "callback_data": "td:start"}])
    rows.append(BACK)
    return {"inline_keyboard": rows}


def start_survey(c, cid):
    res = send(cid, survey_text(c), markup=survey_markup())
    c["survey_mid"] = msg_id(res)
    save_db()


def on_about_reply(c, m, user):
    """وقتی کسی به پیام پروفایل ریپلای می‌زنه."""
    p = ensure_player(c, user)
    p["about"] = (m.get("text") or "")[:250]
    save_db()
    send(m["chat"]["id"], "ثبت شد " + p["name"] + " ✅ سوال‌هات از این به بعد مخصوص خودته 😏",
         reply_to=m.get("message_id"))
    if c.get("survey_mid"):
        edit(m["chat"]["id"], c["survey_mid"], survey_text(c), survey_markup())


def refresh_survey(c, cid, mid):
    edit(cid, mid, survey_text(c), survey_markup())


# ---------------------------- جرعت حقیقت ----------------------------

def td_turn_markup():
    return {"inline_keyboard": [
        [{"text": "🫣 حقیقت", "callback_data": "td:t"}, {"text": "😈 جرعت", "callback_data": "td:d"},
         {"text": "🎲 شانسی", "callback_data": "td:r"}],
        [{"text": "⏭ نفر بعدی", "callback_data": "td:next"}, {"text": "🛑 تموم", "callback_data": "td:stop"}],
        BACK,
    ]}


def td_after_markup():
    return {"inline_keyboard": [
        [{"text": "✅ انجام داد (+۱)", "callback_data": "td:done"}, {"text": "🐔 جا زد", "callback_data": "td:chicken"}],
        [{"text": "🔄 یکی دیگه", "callback_data": "td:again"}, {"text": "⏭ نفر بعدی", "callback_data": "td:next"}],
        BACK,
    ]}


def td_pick(c, cid):
    st = TD.setdefault(str(cid), {})
    ids = list(c["players"].keys())
    if len(ids) > 1 and st.get("player") in ids:
        ids.remove(st["player"])
    st["player"] = random.choice(ids)
    return st["player"]


def td_new_turn(c, cid, mid=None):
    if not c["players"]:
        send(cid, "اول باید چندتا بازیکن ثبت‌نام کنن 👇")
        start_survey(c, cid)
        return
    pid = td_pick(c, cid)
    name = c["players"][pid]["name"]
    text = "🎯 نوبت «" + name + "» ـه!\nحقیقت یا جرعت؟ 👀"
    if mid:
        edit(cid, mid, text, td_turn_markup())
    else:
        TD[str(cid)]["mid"] = msg_id(send(cid, text, markup=td_turn_markup()))


def gen_td(c, pid, kind):
    p = c["players"].get(pid, {})
    angle = random.choice(TRUTH_ANGLES if kind == "t" else DARE_ANGLES)
    if kind == "t":
        what = ("یه سوال «حقیقت» بساز: سوال شخصی ولی بامزه که جواب دادن صادقانه بهش "
                "هیجان و خنده داشته باشه. فقط یه سوال.")
    else:
        what = ("یه «جرعت» بساز: کاری که همین الان توی همین چت بله قابل انجامه (مثلا با ویس، "
                "استیکر، متن، عکس از یه چیز بی‌خطر دور و برش) و حداکثر ۵ دقیقه طول بکشه. فقط یه کار.")
    system = (
        "تو گتا هستی و داری جرعت حقیقت رو توی یه گروه دوستانه اجرا می‌کنی. " + what + "\n"
        "باید خلاقانه، جدید و غیرتکراری باشه و تا جای ممکن به علاقه‌های همین بازیکن ربط داشته باشه.\n"
        "سطح تندی: " + SPICE_DESC[c["spice"]] + "\n" + RED_LINES + "\n" + tone(c) + "\n"
        "فقط متن نهایی رو بنویس: فارسی محاوره‌ای، یک یا دو جمله، یه ایموجی مناسب. بدون مقدمه، "
        "بدون شماره، بدون گیومه، بدون اسم بازیکن اول جمله."
    )
    hist = c["td_hist"][-30:]
    user = ("بازیکن: " + p.get("name", "?") + "\n" + player_profile(p) + "\n"
            "علاقه‌های کل گروه: " + ("، ".join(group_interests(c)[:6]) or "نامشخص") + "\n"
            "زاویه‌ی پیشنهادی این دفعه: " + angle + "\n"
            "عدد تصادفی برای تنوع: " + str(random.randint(1, 99999)) + "\n")
    if hist:
        user += "اینا قبلا اومدن؛ هیچ‌کدوم و هیچ چیز شبیهشون رو نده:\n" + "\n".join("- " + h for h in hist)
    for _ in range(3):
        out = llm(system, user, temp=1.05)
        if not out:
            break
        out = out.strip().strip("«»\"'").split("\n")[0].strip()
        if len(out) > 8 and not similar(out, hist):
            remember(c["td_hist"], out)
            save_db()
            return out
        user += "\n- " + out + " (این تکراری بود، یه چیز کاملا متفاوت بده)"
    return None


def on_td_callback(c, cid, mid, user, data, cb_id):
    st = TD.setdefault(str(cid), {})
    action = data[3:]
    uid = str(user["id"])
    if action == "start":
        ensure_player(c, user)
        save_db()
        answer_cb(cb_id, "بزن بریم 🎲")
        td_new_turn(c, cid)
        return
    if action == "stop":
        answer_cb(cb_id, "بازی تموم شد")
        edit(cid, mid, "🛑 جرعت حقیقت تموم شد.", {"inline_keyboard": [[{"text": "🎲 دوباره", "callback_data": "td:start"}], BACK]})
        TD.pop(str(cid), None)
        return
    if action == "next":
        answer_cb(cb_id)
        td_new_turn(c, cid, mid)
        return
    pid = st.get("player")
    if not pid or pid not in c["players"]:
        answer_cb(cb_id, "این دور تموم شده، از اول شروع کن", True)
        return
    name = c["players"][pid]["name"]
    is_admin = c.get("owner") == user["id"]
    if action in ("t", "d", "r", "again"):
        if uid != pid and not is_admin:
            answer_cb(cb_id, "نوبت " + name + " ـه، صبر کن 😒", True)
            return
        kind = action
        if action == "r":
            kind = random.choice(["t", "d"])
        if action == "again":
            kind = st.get("kind", "t")
        st["kind"] = kind
        answer_cb(cb_id, "صبر کن دارم یه چیز خفن می‌سازم...")
        edit(cid, mid, "⏳ دارم براتون می‌سازم...")
        out = gen_td(c, pid, kind)
        if not out:
            edit(cid, mid, "مغزم الان قفل کرد 😵 دوباره بزن", td_turn_markup())
            return
        label = "🫣 حقیقت" if kind == "t" else "😈 جرعت"
        edit(cid, mid, label + " برای «" + name + "»:\n\n" + out, td_after_markup())
        return
    if action in ("done", "chicken"):
        if uid == pid and not is_admin:
            answer_cb(cb_id, "خودت نمی‌تونی به خودت امتیاز بدی 😂 بقیه باید بزنن", True)
            return
        if action == "done":
            p = c["players"][pid]
            add_points(c, {"id": int(pid) if pid.isdigit() else pid, "first_name": p["name"]}, 1)
            answer_cb(cb_id, "+۱ برای " + name)
            send(cid, "👏 " + name + " انجامش داد و ۱ امتیاز گرفت!")
        else:
            answer_cb(cb_id, "🐔")
            send(cid, "🐔 " + name + " جا زد! بقیه براش یه مجازات بامزه انتخاب کنن 😂")
        td_new_turn(c, cid)


# ---------------------------- چالش ----------------------------

def challenge(c, cid, mid=None):
    typing(cid)
    system = ("تو گتا هستی. یه «چالش گروهی» جدید و خلاقانه برای یه گروه چت دوستانه بساز که همه‌ی "
              "اعضا همین الان توی چت بتونن انجامش بدن (مثلا با متن، ایموجی، ویس یا استیکر) و یه برنده "
              "داشته باشه. قانونش رو واضح و کوتاه بگو و یه زمان مشخص (مثلا ۲ دقیقه) بذار.\n"
              "سطح تندی: " + SPICE_DESC[c["spice"]] + "\n" + RED_LINES + "\n" + tone(c) +
              "\nحداکثر ۳ جمله، فارسی محاوره‌ای، با ایموجی. فقط متن چالش.")
    hist = c["game_hist"][-25:]
    user = ("علاقه‌های گروه: " + ("، ".join(group_interests(c)[:6]) or "عمومی") +
            "\nعدد تصادفی: " + str(random.randint(1, 99999)))
    if hist:
        user += "\nاینا قبلا اومده، شبیهشون نده:\n" + "\n".join("- " + h for h in hist)
    out = llm(system, user, temp=1.05)
    if not out:
        return send(cid, "الان ایده ندارم 😵 یه دقیقه دیگه بزن")
    remember(c["game_hist"], out)
    save_db()
    mk = {"inline_keyboard": [[{"text": "🔥 یه چالش دیگه", "callback_data": "ch:again"}], BACK]}
    send(cid, "🔥 چالش گروهی:\n\n" + out, markup=mk)


# ---------------------------- کوییز (سطح‌بندی‌شده) ----------------------------
LEVELS = {
    "easy": ("🟢 آسون", 1, "خیلی خیلی ساده؛ در حد یه بچه‌ی ۱۰ ساله که هر کسی سریع جوابشو میدونه "
                          "(مثل رنگ‌ها، حیوانات معروف، چیزای روزمره، معروف‌ترین آدم‌ها و جاها). گزینه‌های غلط واضحا غلط باشن."),
    "medium": ("🟡 متوسط", 2, "خیلی سخت‌تر از آسون؛ در حد کسی که اطلاعات عمومی خوبی داره و باید فکر کنه. "
                             "جزئیات مشخص (سال، عدد، اسم دقیق). گزینه‌های غلط باید شبیه و گول‌زننده باشن."),
    "hard": ("🔴 سخت", 4, "فوق‌العاده سخت؛ در حد متخصص و آدم‌های خوره‌ی اون موضوع، که از هر ۱۰۰ نفر شاید ۱ نفر "
                         "بلد باشه. جزئیات خیلی ریز، آمار دقیق، اسم‌های کمتر شناخته‌شده، رکوردها و تاریخ‌های دقیق. "
                         "هر چهار گزینه باید کاملا منطقی و هم‌سطح به نظر برسن. ولی جواب باید قطعی و قابل‌تایید باشه."),
}
QUIZ_ANGLES = ["رکوردها", "اولین‌ها", "اعداد و آمار", "آدم‌ها", "مکان‌ها", "تاریخچه", "اصطلاحات",
               "ریشه‌ی کلمه‌ها", "اختراع‌ها", "قوانین و جزئیات", "سازنده‌ها و مالک‌ها", "عجایب و چیزای عجیب"]


def quiz_menu(c, cid, mid=None):
    mk = {"inline_keyboard": [[{"text": v[0] + " (+" + str(v[1]) + ")", "callback_data": "qz:lv:" + k}
                               for k, v in LEVELS.items()], BACK]}
    t = "🧠 کوییز\nسطح رو انتخاب کن:"
    return edit(cid, mid, t, mk) if mid else send(cid, t, markup=mk)


def quiz(c, cid, level=None):
    if level not in LEVELS:
        return quiz_menu(c, cid)
    typing(cid)
    label, pts, desc = LEVELS[level]
    hist = c.setdefault("quiz_hist", [])
    old_q = [h.split(" => ")[0] for h in hist]
    old_a = [h.split(" => ")[-1] for h in hist[-80:]]
    topics = group_interests(c) or list(INTERESTS.values())
    for attempt in range(4):
        topic = random.choice(topics + ["اطلاعات عمومی", "تاریخ و جغرافیا", "علم", "زبان و ادبیات"])
        system = ("تو طراح سوال مسابقه هستی. یه سوال کوییز چهارگزینه‌ای فارسی بساز.\n"
                  "سطح سختی: " + desc + "\n"
                  "فقط درباره‌ی واقعیت‌های قطعی که صددرصد مطمئنی درسته (نه چیزی که با زمان عوض میشه).\n"
                  "سوال باید کاملا جدید باشه و نه خودش، نه جوابش شبیه سوال‌های قبلی نباشه.\n"
                  'خروجی فقط JSON: {"q": "سوال", "options": ["","","",""], "answer": 0, '
                  '"fact": "یه نکته‌ی جالب کوتاه درباره جواب"}\n'
                  "answer شماره‌ی گزینه‌ی درست از ۰ تا ۳ ـه. گزینه‌ها کوتاه باشن (حداکثر ۵ کلمه).")
        user = ("موضوع: " + topic + " | زاویه: " + random.choice(QUIZ_ANGLES) +
                " | عدد تصادفی: " + str(random.randint(1, 10 ** 6)))
        if old_q:
            user += "\nسوال‌های قبلی (هیچ‌کدوم و هیچ چیز شبیهشون ممنوع):\n" + "\n".join("- " + h for h in old_q[-40:])
        if old_a:
            user += "\nاین جواب‌ها قبلا اومدن، جواب سوالت هیچ‌کدومشون نباشه: " + "، ".join(old_a)
        d = llm(system, user, temp=0.95 if level != "hard" else 0.8, json_mode=True)
        try:
            q, opts, ans = str(d["q"]).strip(), [str(x) for x in d["options"]][:4], int(d["answer"])
            assert q and len(opts) == 4 and 0 <= ans < 4
        except Exception:
            continue
        if similar(q, old_q, 0.55) or _qnorm(opts[ans]) in [_qnorm(x) for x in old_a]:
            print("quiz rejected (repeat):", q[:60])
            continue
        break
    else:
        return send(cid, "سوال جدید به ذهنم نرسید 😵 دوباره بزن", markup={"inline_keyboard": [BACK]})
    order = list(range(4))
    random.shuffle(order)
    opts2 = [opts[i] for i in order]
    ans2 = order.index(ans)
    remember(hist, q[:150] + " => " + opts[ans], 200)
    save_db()
    letters = ["الف", "ب", "ج", "د"]
    rows = [[{"text": letters[i] + ") " + opts2[i][:40], "callback_data": "qz:" + str(i)}] for i in range(4)]
    rows.append(BACK)
    text = ("🧠 کوییز " + label + " (" + topic + ")\n\n" + q +
            "\n\nاولین کسی که درست بزنه +" + str(pts) + " امتیاز می‌گیره! (هر نفر یه شانس)")
    mid = msg_id(send(cid, text, markup={"inline_keyboard": rows}))
    if mid:
        QUIZ[mid] = {"ans": ans2, "opts": opts2, "q": q, "fact": d.get("fact", ""), "tried": set(),
                     "done": False, "level": level, "pts": pts, "t": time.time()}


def _qnorm(s):
    return re.sub(r"[\s\W_]+", "", str(s).replace("\u200c", "")).lower()


def on_quiz_callback(c, cid, mid, user, data, cb_id):
    if data.startswith("qz:lv:"):
        answer_cb(cb_id, "صبر کن دارم سوال می‌سازم...")
        return quiz(c, cid, data[6:])
    z = QUIZ.get(mid)
    if not z or z["done"]:
        return answer_cb(cb_id, "این کوییز تموم شده", True)
    uid = user["id"]
    if uid in z["tried"]:
        return answer_cb(cb_id, "یه بار زدی، دیگه نمیشه 😏", True)
    z["tried"].add(uid)
    if int(data[3:]) != z["ans"]:
        return answer_cb(cb_id, "❌ غلط بود!", True)
    z["done"] = True
    add_points(c, user, z["pts"])
    answer_cb(cb_id, "✅ درست بود! +" + str(z["pts"]))
    letters = ["الف", "ب", "ج", "د"]
    text = ("🧠 " + z["q"] + "\n\n✅ جواب: " + letters[z["ans"]] + ") " + z["opts"][z["ans"]] +
            "\n🏆 برنده: " + uname(user) + " (+" + str(z["pts"]) + ")")
    if z.get("fact"):
        text += "\n\n💡 " + z["fact"]
    mk = {"inline_keyboard": [[{"text": "🧠 سوال بعدی (همین سطح)", "callback_data": "qz:lv:" + z["level"]}],
                              [{"text": "🎚 عوض کردن سطح", "callback_data": "qz:menu"}], BACK]}
    edit(cid, mid, text, mk)


# ---------------------------- کدوم بهتره؟ ----------------------------
WYR_THEMES = ["قدرت‌های عجیب", "زندگی روزمره", "مدرسه و درس", "گیم", "فوتبال", "غذا", "پول و شغل",
              "سفر در زمان", "حیوانات", "تکنولوژی و گوشی", "دوستی", "خونه و اتاق", "شهرت", "فیلم و سریال",
              "ترس‌ها", "آینده", "خوابیدن", "شبکه‌های اجتماعی", "تعطیلات", "موسیقی", "لباس و استایل", "فضا"]
WYR_SHAPES = ["هر دو گزینه خوب ولی با یه هزینه‌ی عجیب", "هر دو گزینه بد ولی خنده‌دار",
              "یه انتخاب سخت اخلاقی ولی سبک و بامزه", "یه انتخاب بین دو تا سبک زندگی متضاد",
              "یه انتخاب بین دو تا محدودیت عجیب برای یه هفته", "یه انتخاب خیالی و غیرممکن"]


def wyr(c, cid):
    typing(cid)
    hist = c.setdefault("wyr_hist", [])
    ints = [i.split(" ", 1)[-1] for i in group_interests(c)]
    for attempt in range(4):
        theme = random.choice(ints + WYR_THEMES)
        shape = random.choice(WYR_SHAPES)
        system = ("یه سوال «ترجیح میدی...؟» کاملا جدید، خلاقانه و بامزه بساز که انتخاب بینش واقعا سخت باشه. "
                  "از سوال‌های معروف و کلیشه‌ای (پرواز یا نامرئی شدن، پولدار یا خوشبخت، گذشته یا آینده و ...) "
                  "استفاده نکن.\nموضوع: " + theme + "\nشکل سوال: " + shape + "\n" + RED_LINES +
                  "\nخروجی فقط JSON: {\"a\": \"گزینه اول\", \"b\": \"گزینه دوم\"} "
                  "هر گزینه حداکثر ۱۴ کلمه، فارسی محاوره‌ای، مشخص و تصویری.")
        user = "تندی: " + SPICE_DESC[c["spice"]] + " | عدد تصادفی: " + str(random.randint(1, 10 ** 6))
        if hist:
            user += "\nاینا قبلا پرسیده شدن، هیچ‌کدوم و هیچ چیز با همین ایده ممنوع:\n" + "\n".join("- " + h for h in hist[-50:])
        d = llm(system, user, temp=1.1, json_mode=True)
        try:
            a, b = str(d["a"]).strip(), str(d["b"]).strip()
            assert a and b
        except Exception:
            continue
        pair = a + " / " + b
        opts_old = [x for h in hist for x in h.split(" / ")]
        if similar(pair, hist, 0.5) or similar(a, opts_old, 0.6) or similar(b, opts_old, 0.6):
            print("wyr rejected (repeat):", pair[:60])
            continue
        remember(hist, pair, 200)
        save_db()
        v = {"a": a, "b": b, "votes": {}}
        mid = msg_id(send(cid, wyr_text(v), markup=wyr_markup(v)))
        if mid:
            WYR[mid] = v
        return
    send(cid, "ایده‌ی جدید ته کشید 😵 دوباره بزن", markup={"inline_keyboard": [BACK]})


def wyr_text(v):
    va = [x[1] for x in v["votes"].values() if x[0] == "a"]
    vb = [x[1] for x in v["votes"].values() if x[0] == "b"]
    t = "🤔 ترجیح میدی...\n\n🅰️ " + v["a"] + "\n\nیا\n\n🅱️ " + v["b"]
    if v["votes"]:
        t += "\n\n🅰️ " + str(len(va)) + " رای" + (": " + "، ".join(va) if va else "")
        t += "\n🅱️ " + str(len(vb)) + " رای" + (": " + "، ".join(vb) if vb else "")
    return t


def wyr_markup(v):
    return {"inline_keyboard": [[{"text": "🅰️", "callback_data": "wy:a"}, {"text": "🅱️", "callback_data": "wy:b"}],
                                [{"text": "🤔 یکی دیگه", "callback_data": "wy:new"}], BACK]}


def on_wyr_callback(c, cid, mid, user, data, cb_id):
    v = WYR.get(mid)
    if not v:
        return answer_cb(cb_id, "این رای‌گیری قدیمیه", True)
    v["votes"][str(user["id"])] = (data[3:], uname(user))
    answer_cb(cb_id, "رای‌ت ثبت شد ✅")
    edit(cid, mid, wyr_text(v), wyr_markup(v))


# ---------------------------- معما ----------------------------
# سبک‌ها فقط جهت فکرن (معمای آماده نداریم)؛ هر بار یه سبک و موضوع تصادفی انتخاب میشه
RIDDLE_STYLES = [
    "معمای «من کی‌ام؟» با سه سرنخ که از سخت به آسون میرن",
    "معمای منطقی کوتاه با یه پیچش هوشمندانه که جوابش یه کلمه‌ست",
    "معمای کارآگاهی خیلی کوتاه (۳ جمله) که جوابش اسم مقصر یا یه شیء کلیدیه",
    "معمای ایموجی: یه فیلم، سریال، بازی یا آهنگ معروف با ۳ تا ۵ ایموجی",
    "معمای بازی با کلمات فارسی (حذف یا اضافه کردن یه حرف، کلمه‌ی دومعنایی)",
    "معمای ریاضی یا عددی سرگرم‌کننده که با کمی فکر حل میشه و جوابش یه عدده",
    "معمای فکر جانبی (تفکر خارج از چارچوب) با جواب غافلگیرکننده",
    "معمای «حدس بزن چیه» درباره‌ی یه چیز روزمره ولی از زاویه‌ای که کسی بهش فکر نکرده",
]
RIDDLE_TOPICS = ["گیم", "فوتبال", "تکنولوژی و گوشی", "فیلم و سریال", "حیوانات", "غذا", "مدرسه",
                 "شهرها و کشورها", "علم و فضا", "اینترنت و میم", "ماشین", "موسیقی", "تاریخ", "بدن انسان"]
# معماهای کلیشه‌ای و نخ‌نما که نباید بیان
CLICHE = ["سایه", "زمان", "آینه", "سوراخ", "اسم", "شمع", "تخم مرغ", "تخم‌مرغ", "ساعت", "نفس", "راز",
          "سکوت", "آینده", "دیروز", "فردا", "پژواک", "انعکاس", "جاده", "کلید", "حوله", "قوری", "نقشه",
          "اسفنج", "ابر", "باد", "آتش", "یخ", "مداد", "کتاب", "سن", "عمر", "پله", "شانه", "سوزن", "باران"]


def riddle(c, cid):
    typing(cid)
    hist = c.setdefault("riddle_hist", [])
    used = [h.split(" => ")[-1] for h in hist]
    ints = group_interests(c)
    for attempt in range(3):
        style = random.choice(RIDDLE_STYLES)
        topic = random.choice([i.split(" ", 1)[-1] for i in ints] + RIDDLE_TOPICS) if ints else random.choice(RIDDLE_TOPICS)
        system = ("تو طراح حرفه‌ای معما و پازل هستی. یه معمای کاملا جدید، خلاقانه و جذاب به فارسی "
                  "محاوره‌ای بساز که آدم بعد از شنیدن جوابش بگه «وای، چه باحال!». معمای معروف، "
                  "کلیشه‌ای یا کتابی (از اینایی که همه شنیدن) ممنوعه. جواب باید منطقی، قطعی و قابل "
                  "حدس باشه، نه چیز بی‌ربط.\n"
                  "سبک این معما: " + style + "\nموضوع: " + topic + "\n"
                  "این جواب‌ها ممنوعن (کلیشه یا قبلا اومده): " + "، ".join(CLICHE + used[-40:]) + "\n"
                  "خروجی فقط JSON: {\"q\": \"متن معما (حداکثر ۴ جمله)\", \"a\": \"جواب کوتاه\", "
                  "\"alt\": [\"شکل‌های دیگه‌ی درست نوشتن جواب\"], \"hint\": \"یه راهنمایی که جواب رو لو نده\", "
                  "\"why\": \"یه جمله توضیح که چرا جواب اینه\"}")
        d = llm(system, "عدد تصادفی: " + str(random.randint(1, 10 ** 6)), temp=1.1, json_mode=True)
        try:
            q, a = str(d["q"]).strip(), str(d["a"]).strip()
        except Exception:
            continue
        na = _norm(a)
        if not q or not na or any(_norm(x) == na for x in CLICHE + used) or similar(q, [h.split(" => ")[0] for h in hist]):
            print("riddle rejected (repeat/cliche):", a)
            continue
        remember(hist, q[:150] + " => " + a, 120)
        save_db()
        mk = {"inline_keyboard": [[{"text": "💡 راهنمایی", "callback_data": "rd:hint"},
                                   {"text": "👀 جواب", "callback_data": "rd:show"}], BACK]}
        mid = msg_id(send(cid, "🧩 معما:\n\n" + q + "\n\nجوابتو ریپلای کن روی همین پیام! (+۲ امتیاز، با راهنمایی +۱)", markup=mk))
        RIDDLE[str(cid)] = {"mid": mid, "q": q, "a": a, "alt": [str(x) for x in d.get("alt", [])][:5],
                            "hint": str(d.get("hint", "")), "why": str(d.get("why", "")), "solved": False, "hinted": False}
        return
    send(cid, "این دفعه معمای خفن به ذهنم نرسید 😵 دوباره بزن")


def on_riddle_hint(c, cid, mid, cb_id):
    r = RIDDLE.get(str(cid))
    if not r or r["mid"] != mid or r["solved"]:
        return answer_cb(cb_id, "این معما تموم شده", True)
    r["hinted"] = True
    answer_cb(cb_id, "💡 " + (r.get("hint") or "خودت فکر کن 😏"), True)


def _norm(s):
    s = s.replace("\u200c", "").replace("ي", "ی").replace("ك", "ک").replace("ة", "ه")
    return re.sub(r"[\s\W_]+", "", s).lower()


def check_riddle(c, m, user):
    r = RIDDLE.get(str(m["chat"]["id"]))
    rep = m.get("reply_to_message") or {}
    if not r or r["solved"] or rep.get("message_id") != r["mid"]:
        return False
    guess = _norm(m.get("text") or "")
    answers = [_norm(x) for x in [r["a"]] + r["alt"] if _norm(x)]
    if guess and any(a == guess or (len(a) > 2 and a in guess) for a in answers):
        r["solved"] = True
        pts = 1 if r.get("hinted") else 2
        add_points(c, user, pts)
        send(m["chat"]["id"], "🎉 آفرین " + uname(user) + "! درسته: «" + r["a"] + "» (+" + str(pts) + ")" +
             ("\n💡 " + r["why"] if r.get("why") else ""), reply_to=m.get("message_id"),
             markup={"inline_keyboard": [[{"text": "🧩 معمای بعدی", "callback_data": "rd:new"}], BACK]})
    else:
        send(m["chat"]["id"], "❌ نه، نزدیکم نیست 😏", reply_to=m.get("message_id"))
    return True


def on_riddle_callback(c, cid, mid, user, cb_id):
    r = RIDDLE.get(str(cid))
    if not r or r["mid"] != mid:
        return answer_cb(cb_id, "این معما قدیمیه", True)
    r["solved"] = True
    answer_cb(cb_id, "جواب: " + r["a"], True)
    edit(cid, mid, "🧩 " + r["q"] + "\n\n✅ جواب: " + r["a"] + ("\n💡 " + r["why"] if r.get("why") else ""),
         {"inline_keyboard": [[{"text": "🧩 معمای بعدی", "callback_data": "rd:new"}], BACK]})


# ---------------------------- درصد عشق / رفاقت ----------------------------

def ship(c, cid, m, user):
    rep = (m.get("reply_to_message") or {}).get("from")
    if rep and rep.get("id") != user["id"]:
        a, b = uname(user), uname(rep)
        ida, idb = user["id"], rep["id"]
    else:
        ps = list(c["players"].items())
        if len(ps) < 2:
            return send(cid, "روی پیام یکی ریپلای کن و بزن «💘 درصد عشق»، یا اول چندتا بازیکن ثبت‌نام کنن.",
                        reply_to=m.get("message_id"))
        (ida, pa), (idb, pb) = random.sample(ps, 2)
        a, b = pa["name"], pb["name"]
    key = "-".join(sorted([str(ida), str(idb)])) + time.strftime("%Y%m%d")
    pct = int(hashlib.md5(key.encode()).hexdigest(), 16) % 101
    bar = "❤️" * (pct // 10) + "🤍" * (10 - pct // 10)
    line = llm("یه جمله‌ی خیلی کوتاه و بامزه (حداکثر ۱۵ کلمه، فارسی محاوره‌ای) درباره‌ی میزان رفاقت/تفاهم "
               "دو نفر با این درصد بگو. " + tone(c) + " فقط همون جمله.",
               a + " و " + b + " : " + str(pct) + "٪", temp=1.0) or ""
    send(cid, "💘 " + a + " + " + b + "\n" + bar + " " + str(pct) + "٪\n\n" + line.strip(),
         markup={"inline_keyboard": [BACK]})


# ---------------------------- جدول امتیاز ----------------------------

def leaderboard(c, cid):
    s = sorted(c["scores"].values(), key=lambda x: -x["p"])[:10]
    if not s:
        return send(cid, "هنوز هیچ‌کس امتیاز نگرفته. یه کوییز یا معما بزنید 😏")
    medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
    lines = [medals[i] + " " + x["name"] + ": " + str(x["p"]) for i, x in enumerate(s)]
    send(cid, "🏆 جدول امتیازها\n\n" + "\n".join(lines), markup={"inline_keyboard": [BACK]})
