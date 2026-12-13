# -*- coding: utf-8 -*-
# 🎬 سناریوساز گتا: دنیای داستان همون لحظه ساخته میشه و هر صحنه فقط بعد از تصمیم بازیکن‌ها تولید میشه.
# وضعیت کامل (تصمیم‌ها، وسایل، روابط، رازها، وضعیت شخصیت‌ها، مسیر) نگه داشته میشه و هر صحنه قبل از نمایش چک میشه.
import json
import random
import threading
import time

from . import engine as E
from .tg import send, edit, answer_cb, typing, send_long

GAME = "sc"
VOTE_SECS = 25
MIN_TURNS, MAX_TURNS = 6, 14

GENRES = {
    "mystery": "🕵️ معمایی", "crime": "🔪 جنایی", "horror": "👻 ترسناک", "thriller": "⚡ هیجانی",
    "scifi": "🚀 علمی‌تخیلی", "survival": "🏕 بقا", "school": "🏫 مدرسه‌ای", "heist": "💰 سرقت",
    "adventure": "🗺 ماجراجویی", "comedy": "😂 کمدی", "psych": "🧠 روان‌شناختی", "apoc": "☢️ آخرالزمانی",
}

WORLD_SYS = """تو یه داستان‌نویس و طراح بازی نقش‌آفرینی متنی هستی. پایه‌ی یه سناریوی تعاملی و شاخه‌ای کاملا تازه رو بساز.
ژانر: {genre}. مکان، زمان، آدم‌ها و بحران رو خودت انتخاب کن؛ غیرکلیشه‌ای، منطقی و با ژانر هماهنگ.
توجه: کل داستان رو ننویس. فقط «دنیا» و صحنه‌ی شروع رو بساز؛ ادامه بعدا بر اساس تصمیم بازیکن‌ها ساخته میشه.
پایان‌ها فقط «احتمالی»ان و هیچ‌کدوم قطعی نیست.

خروجی فقط JSON:
{{
 "title": "", "genre": "", "place": "", "time": "", "atmosphere": "",
 "player_role": "بازیکن‌ها کی‌ان و چرا اینجان",
 "characters": [{{"id": "C1", "name": "", "role": "", "traits": "", "wants": "", "secret": "راز مخفی"}}],
 "relationships": [{{"a": "C1", "b": "C2", "relation": ""}}],
 "goal": "هدف اصلی بازیکن‌ها",
 "crisis": "مشکل یا بحران",
 "hidden_info": ["اطلاعات مخفی که ممکنه کشف بشه"],
 "possible_events": ["اتفاق‌هایی که بسته به تصمیم‌ها ممکنه رخ بدن"],
 "paths": ["چند مسیر کلی که داستان می‌تونه بره"],
 "possible_endings": [{{"type": "خوب|بد|تلخ‌وشیرین|مخفی", "condition": "چه تصمیم‌هایی بهش می‌رسه"}}],
 "start_items": ["وسایلی که بازیکن‌ها اول دارن"],
 "opening": "صحنه‌ی اول در ۵-۸ جمله، سینمایی و پرکشش، که به یه نقطه‌ی تصمیم می‌رسه",
 "options": ["گزینه‌ی A", "گزینه‌ی B", "گزینه‌ی C"]
}}"""

TURN_SYS = """تو گرداننده‌ی یه داستان تعاملی و شاخه‌ای هستی. دنیای داستان و وضعیت فعلی پایین اومده و بازیکن‌ها یه تصمیم گرفتن.
صحنه‌ی بعدی رو «دقیقا» بر اساس همین تصمیم بساز.
قواعد:
- تصمیم‌های قبلی باید واقعا روی این صحنه اثر بذارن (عواقب، رابطه‌ها، چیزهایی که دارن یا از دست دادن).
- با وضعیت فعلی هیچ تناقضی نداشته باش: شخصیت مرده/غایب کاری نمی‌کنه، وسیله‌ای که ندارن استفاده نمیشه، چیزی که کشف نشده رو نمی‌دونن.
- هر از گاهی یه راز از hidden_info یا secret شخصیت‌ها رو (اگه منطقیه) لو بده یا یه سرنخ ازش بده.
- ۵-۸ جمله، سینمایی، زنده، فارسی. آخرش به یه نقطه‌ی تصمیم جدید برسه با ۳ گزینه‌ی متفاوت و معنادار (یکی‌شون ریسکی).
- نوبت فعلی {turn} است. {pace}
- اگه داستان تموم میشه، ending رو پر کن؛ پایان باید نتیجه‌ی منطقی تصمیم‌های بازیکن‌ها باشه، نه از پیش‌تعیین‌شده.
خروجی فقط JSON:
{{
 "scene": "",
 "options": ["", "", ""],
 "changes": {{
   "add_items": [], "remove_items": [], "discovered": ["اطلاعاتی که الان کشف شد"],
   "events": ["اتفاق مهم این صحنه در یه خط"], "resolved_secrets": ["رازهایی که حل شد"],
   "new_secrets": ["رازهای حل‌نشده‌ی جدید"],
   "char_status": {{"C1": "وضعیت جدید (اگه عوض شد)"}}, "relations": {{"C2": "رابطه‌ی جدید با بازیکن‌ها (اگه عوض شد)"}},
   "path": "مسیر کلی داستان الان چیه، یه خط"
 }},
 "ending": null
}}
(اگه تموم شد: "ending": {{"type": "", "title": "", "epilogue": "۳-۵ جمله که توضیح بده چطور تصمیم‌هاشون به این پایان رسید"}} و options خالی)"""


def genre_menu(cid, mid=None):
    ks = list(GENRES.items())
    rows = [[{"text": v, "callback_data": "sc:g:" + k} for k, v in ks[i:i + 3]] for i in range(0, len(ks), 3)]
    rows.append([{"text": "🎲 تصادفی", "callback_data": "sc:g:rand"}])
    rows.append(E.BACK)
    t = "🎬 سناریوساز گتا\n\nژانر رو انتخاب کنید؛ بقیه‌ش (دنیا، آدم‌ها، بحران و هر صحنه) همون لحظه ساخته میشه 👇"
    return edit(cid, mid, t, {"inline_keyboard": rows}) if mid else send(cid, t, markup={"inline_keyboard": rows})


def check_world(d):
    p = []
    chars = [x for x in (d.get("characters") or []) if isinstance(x, dict)]
    for i, x in enumerate(chars):
        x["id"] = str(x.get("id") or ("C" + str(i + 1))).strip().upper()
    d["characters"] = chars
    ids = [x["id"] for x in chars]
    if not d.get("title") or not d.get("opening"):
        p.append("بخش‌های اصلی (عنوان، صحنه‌ی اول) کامل نیست")
    if len(ids) < 2:
        p.append("حداقل ۲ شخصیت لازمه")
    if len(set(ids)) != len(ids):
        p.append("id شخصیت‌ها تکراریه")
    opts = [str(o).strip() for o in (d.get("options") or []) if str(o).strip()]
    d["options"] = opts
    if len(opts) < 2:
        p.append("گزینه‌های صحنه‌ی اول کمه")
    return p


def check_world_quality(d):
    p = []
    ids = [x.get("id") for x in d.get("characters") or []]
    if not d.get("goal") or not d.get("crisis"):
        p.append("هدف یا بحران داستان مشخص نیست")
    rels = []
    for r in d.get("relationships") or []:
        if isinstance(r, dict) and r.get("a") in ids and r.get("b") in ids:
            rels.append(r)
        else:
            p.append("رابطه به شخصیت ناموجود اشاره می‌کنه")
    d["relationships"] = rels
    if len(d.get("possible_endings") or []) < 2:
        p.append("حداقل ۲ پایان احتمالی لازمه")
    return E.Soft(p)


def logic_world(d):
    return E.audit("پایه‌ی یه داستان تعاملی (دنیا، شخصیت‌ها، رازها، صحنه‌ی اول)", d, light=True, extra=(
        "چک کن مکان/زمان/فناوری با هم بخونن، رابطه‌ها و رازها با هم تناقض نداشته باشن، صحنه‌ی اول با دنیا بخونه، "
        "و گزینه‌ها با صحنه‌ی اول جور باشن."))


def new_state(d):
    return {"turn": 1, "decisions": [], "items": list(d.get("start_items") or []), "discovered": [], "events": [],
            "secrets": list(d.get("hidden_info") or [])[:6], "status": {x["id"]: "حاضر و سالم" for x in d.get("characters", [])},
            "relations": {x["id"]: next((r.get("relation") for r in d.get("relationships", []) if x["id"] in (r.get("a"), r.get("b"))), "نامشخص")
                          for x in d.get("characters", [])},
            "path": "شروع ماجرا", "scenes": [d.get("opening", "")]}


def scene_markup(opts, votes=None):
    votes = votes or {}
    rows = []
    for i, o in enumerate(opts[:4]):
        n = sum(1 for v in votes.values() if v == i)
        rows.append([{"text": "ABCD"[i] + ") " + E.short(o, 45) + (" (" + E.fa(n) + ")" if n else ""), "callback_data": "sc:c:" + str(i)}])
    rows.append([{"text": "🎒 وضعیت", "callback_data": "sc:st"}, {"text": "🛑 پایان", "callback_data": "sc:quit"}])
    return {"inline_keyboard": rows}


def scene_text(title, turn, scene, opts):
    return ("🎬 " + title + " | صحنه‌ی " + E.fa(turn) + "\n\n" + scene + "\n\n" +
            "\n".join("ABCD"[i] + ") " + o for i, o in enumerate(opts[:4])) +
            "\n\n✍️ یا روی همین پیام ریپلای کنید و کار دلخواهتون رو بنویسید.")


def start(c, cid, user, genre):
    lk = E.glock(cid, GAME)
    if not lk.acquire(blocking=False):
        return send(cid, "صبر کن، دارم دنیا رو می‌سازم 🎬")
    try:
        g = GENRES.get(genre) or random.choice(list(GENRES.values()))
        hist = E.history(c, "sc")
        pr = E.Progress(cid, "🎬 دارم دنیای داستان رو می‌سازم... (" + g + ")")

        def make(fb):
            return E.ask_json(WORLD_SYS.format(genre=g), "بذر: " + E.entropy() + "\nاین داستان‌ها قبلا ساخته شدن، شبیهشون نساز:\n" +
                              ("\n".join("- " + h for h in hist) or "-") + E.feedback_text(fb), temp=1.05, max_tokens=5000, timeout=120)
        d = E.build_valid(make, [check_world, check_world_quality, logic_world], tries=3, label="world", progress=pr, steps=(
            "🎬 دارم دنیا، آدم‌ها و رازهاشون رو می‌چینم...", "🧪 دارم منطق دنیای داستان رو چک می‌کنم...",
            "♻️ یه چیزی تو این دنیا جور نبود، دارم از نو می‌سازمش..."))
        if not d:
            return pr.done("😵 این بار دنیا درست درنیومد. دوباره بزنید.", {"inline_keyboard": [[{"text": "🔁 دوباره", "callback_data": "sc:menu"}], E.BACK]})
        pr.done()
        E.history(c, "sc", d.get("title", "") + " | " + d.get("place", ""))
        st = new_state(d)
        s = {"world": d, "state": st, "opts": d.get("options", [])[:3], "votes": {}, "mids": [], "busy": False, "vote_mid": None}
        intro = ("🎬 «" + d.get("title", "") + "» | " + g + "\n📍 " + d.get("place", "") + " | 🕰 " + d.get("time", "") +
                 "\n🎭 شما: " + d.get("player_role", "") + "\n🎯 هدف: " + d.get("goal", "") +
                 "\n👥 " + "، ".join(x.get("name", "") + " (" + x.get("role", "") + ")" for x in d.get("characters", [])))
        E.track(s, send(cid, intro))
        res = send(cid, scene_text(d.get("title", ""), 1, d.get("opening", ""), s["opts"]), markup=scene_markup(s["opts"]))
        s["vote_mid"] = E.track(s, res)
        E.put(c, GAME, s)
    finally:
        lk.release()


def check_turn(st, world, ended_ok):
    def chk(t):
        p = []
        ch = t.get("changes") or {}
        if not t.get("scene"):
            return ["صحنه خالیه"]
        en = t.get("ending")
        if not isinstance(en, dict) or not (en.get("title") or en.get("epilogue")):
            t["ending"] = None
        if not t.get("ending"):
            t["options"] = [str(o).strip() for o in (t.get("options") or []) if str(o).strip()]
        if not t.get("ending") and len(t.get("options") or []) < 2:
            p.append("گزینه‌های صحنه کمه")
        if t.get("ending") and not ended_ok:
            p.append("داستان خیلی زود تموم شد؛ هنوز باید ادامه پیدا کنه")
        # وسیله/شخصیت ناموجود رو بی‌سروصدا حذف می‌کنیم (به‌جای رد کردن کل صحنه)
        if isinstance(ch, dict):
            ch["remove_items"] = [it for it in (ch.get("remove_items") or []) if it in st["items"]]
            ch["char_status"] = {k: v for k, v in (ch.get("char_status") or {}).items() if k in st["status"]}
            ch["relations"] = {k: v for k, v in (ch.get("relations") or {}).items() if k in st["relations"]}
        return p

    def logic(t):
        brief = {"state_before": {k: v for k, v in st.items() if k != "scenes"}, "characters": world.get("characters"),
                 "last_scene": st["scenes"][-1][:800], "decision": st["decisions"][-1] if st["decisions"] else "", "new": t}
        return E.audit("یه صحنه‌ی جدید از داستان تعاملی، در مقایسه با وضعیت قبلی", brief, light=True, extra=(
            "فقط این‌ها رو چک کن: صحنه نتیجه‌ی همون تصمیم باشه؛ شخصیت مرده/غایب کاری نکنه؛ وسیله‌ای که بازیکن‌ها ندارن "
            "استفاده نشه؛ با اتفاق‌ها و اطلاعات قبلی تناقض نداشته باشه؛ پایان (اگه هست) با تصمیم‌ها بخونه."))
    return [chk, logic]


def advance(c, cid, choice_text, who):
    s = E.get(c, GAME)
    if not s or s.get("busy"):
        return
    s["busy"] = True
    E.put(c, GAME, s)
    try:
        st, w = s["state"], s["world"]
        st["decisions"].append(choice_text)
        turn = st["turn"] + 1
        ended_ok = turn > MIN_TURNS
        pace = ("هنوز زوده که داستان تموم بشه." if turn <= MIN_TURNS else
                "داستان داره به اوج می‌رسه؛ اگه تصمیم‌ها منطقا به یه پایان می‌رسونن، می‌تونی تمومش کنی." if turn < MAX_TURNS else
                "این آخرین صحنه‌ست: حتما با یه پایان منطقی بر اساس همه‌ی تصمیم‌ها تمومش کن.")
        world_pub = {k: v for k, v in w.items() if k not in ("opening", "options")}
        stat = {k: v for k, v in st.items() if k != "scenes"}
        pr = E.Progress(cid, "🎬 " + who + " تصمیم گرفت: «" + E.short(choice_text, 80) + "»\n⏳ داستان داره جلو میره...")

        def make(fb):
            return E.ask_json(TURN_SYS.format(turn=E.fa(turn), pace=pace),
                              "دنیا:\n" + json.dumps(world_pub, ensure_ascii=False) + "\n\nوضعیت فعلی:\n" + json.dumps(stat, ensure_ascii=False) +
                              "\n\nدو صحنه‌ی آخر:\n" + "\n---\n".join(x[:900] for x in st["scenes"][-2:]) +
                              "\n\nتصمیم بازیکن‌ها: " + choice_text + E.feedback_text(fb), temp=0.9, max_tokens=3000, timeout=100)
        t = E.build_valid(make, check_turn(st, w, ended_ok), tries=3, label="scene", progress=pr, steps=(
            "🎬 «" + E.short(choice_text, 60) + "»\n⏳ داستان داره جلو میره...", "🧪 دارم چک می‌کنم با قبلی‌ها تناقض نداشته باشه...",
            "♻️ این ادامه با قبلی‌ها نمی‌خوند، دارم درستش می‌نویسم..."))
        if not t:
            st["decisions"].pop()
            pr.done("😵 ادامه‌ی داستان درست درنیومد، دوباره انتخاب کنید.", scene_markup(s["opts"]))
            return
        pr.done()
        ch = t.get("changes") or {}
        st["items"] = [i for i in st["items"] if i not in (ch.get("remove_items") or [])] + list(ch.get("add_items") or [])
        st["discovered"] += list(ch.get("discovered") or [])
        st["events"] = (st["events"] + list(ch.get("events") or []))[-20:]
        st["secrets"] = [x for x in st["secrets"] if x not in (ch.get("resolved_secrets") or [])] + list(ch.get("new_secrets") or [])
        st["status"].update({k: v for k, v in (ch.get("char_status") or {}).items() if k in st["status"]})
        st["relations"].update({k: v for k, v in (ch.get("relations") or {}).items() if k in st["relations"]})
        if ch.get("path"):
            st["path"] = ch["path"]
        st["scenes"] = (st["scenes"] + [t["scene"]])[-4:]
        st["turn"] = turn
        if t.get("ending"):
            en = t["ending"]
            txt = ("🎬 " + w.get("title", "") + " | صحنه‌ی آخر\n\n" + t["scene"] + "\n\n━━━━ 🏁 پایان: " + en.get("title", "") +
                   " (" + en.get("type", "") + ") ━━━━\n" + en.get("epilogue", "") + "\n\n🧭 مسیرتون:\n" +
                   "\n".join(E.fa(i + 1) + ". " + d for i, d in enumerate(st["decisions"])))
            unres = [x for x in st["secrets"]][:4]
            if unres:
                txt += "\n\n🔒 رازهایی که هیچ‌وقت نفهمیدید:\n" + "\n".join("• " + x for x in unres)
            E.drop(c, GAME)
            return send_long(cid, txt, markup={"inline_keyboard": [[{"text": "🎬 سناریوی جدید", "callback_data": "sc:menu"}], E.BACK]})
        s["opts"] = t.get("options", [])[:3]
        s["votes"] = {}
        res = send(cid, scene_text(w.get("title", ""), turn, t["scene"], s["opts"]), markup=scene_markup(s["opts"]))
        s["vote_mid"] = E.track(s, res)
    finally:
        s["busy"] = False
        if E.get(c, GAME):
            E.put(c, GAME, s)


def status_text(s):
    st, w = s["state"], s["world"]
    names = {x["id"]: x.get("name", x["id"]) for x in w.get("characters", [])}
    return ("🎒 وضعیت | صحنه‌ی " + E.fa(st["turn"]) + "\n🧭 مسیر: " + st["path"] +
            "\n\n🎒 وسایل: " + ("، ".join(st["items"]) or "هیچی") +
            "\n\n🔍 کشف‌شده‌ها:\n" + ("\n".join("• " + x for x in st["discovered"][-10:]) or "هنوز هیچی") +
            "\n\n👥 شخصیت‌ها:\n" + "\n".join("• " + names.get(k, k) + ": " + v + " | رابطه: " + st["relations"].get(k, "-") for k, v in st["status"].items()) +
            "\n\n📜 تصمیم‌های قبلی:\n" + ("\n".join(E.fa(i + 1) + ". " + d for i, d in enumerate(st["decisions"])) or "-") +
            "\n\n🔒 رازهای حل‌نشده: " + E.fa(len(st["secrets"])) + " تا")


def _close_vote(c, cid, token):
    time.sleep(VOTE_SECS)
    s = E.get(c, GAME)
    if not s or s.get("vote_token") != token or not s["votes"]:
        return
    counts = [sum(1 for v in s["votes"].values() if v == i) for i in range(len(s["opts"]))]
    top = max(counts)
    pick = random.choice([i for i, n in enumerate(counts) if n == top])
    s["vote_token"] = None
    E.put(c, GAME, s)
    advance(c, cid, s["opts"][pick], "رأی اکثریت (" + E.fa(top) + " رأی)")


def on_callback(c, cid, mid, user, data, cb_id, chat_type="group"):
    act = data[3:]
    if act == "menu":
        answer_cb(cb_id)
        return genre_menu(cid, mid)
    if act.startswith("g:"):
        answer_cb(cb_id, "🎬 دارم دنیا رو می‌سازم...")
        return start(c, cid, user, act[2:])
    s = E.get(c, GAME)
    if not s:
        return answer_cb(cb_id, "سناریوی فعالی نیست 🎬", True)
    if act == "st":
        answer_cb(cb_id)
        E.track(s, send_long(cid, status_text(s)))
        return E.put(c, GAME, s)
    if act == "quit":
        answer_cb(cb_id)
        E.drop(c, GAME)
        return send(cid, "🛑 سناریو بسته شد. هر وقت خواستید یکی جدید بسازید 🎬",
                    markup={"inline_keyboard": [[{"text": "🎬 سناریوی جدید", "callback_data": "sc:menu"}], E.BACK]})
    if act.startswith("c:"):
        if s.get("busy"):
            return answer_cb(cb_id, "صبر کنید، داستان داره ساخته میشه ⏳")
        if mid != s.get("vote_mid"):
            return answer_cb(cb_id, "این صحنه گذشته؛ روی صحنه‌ی آخر انتخاب کنید", True)
        i = int(act[2:])
        if i >= len(s["opts"]):
            return answer_cb(cb_id)
        if chat_type == "private":
            answer_cb(cb_id, "انتخاب شد: " + "ABCD"[i])
            return advance(c, cid, s["opts"][i], E.uname(user))
        first = not s["votes"]
        s["votes"][str(user.get("id"))] = i
        answer_cb(cb_id, "رأیت ثبت شد: " + "ABCD"[i] + (" | " + E.fa(VOTE_SECS) + " ثانیه برای رأی بقیه ⏳" if first else ""))
        edit(cid, mid, scene_text(s["world"].get("title", ""), s["state"]["turn"], s["state"]["scenes"][-1], s["opts"]) +
             "\n\n🗳 رأی‌گیری بازه... (" + E.fa(VOTE_SECS) + " ثانیه)", scene_markup(s["opts"], s["votes"]))
        if first:
            s["vote_token"] = E.entropy()
            E.put(c, GAME, s)
            threading.Thread(target=_close_vote, args=(c, cid, s["vote_token"]), daemon=True).start()
        else:
            E.put(c, GAME, s)


def on_reply(c, m, user):
    """کار دلخواه: بازیکن به‌جای گزینه‌ها خودش تصمیم رو می‌نویسه."""
    s = E.get(c, GAME)
    if not s:
        return
    if s.get("busy"):
        return send(m["chat"]["id"], "⏳ صبر کنید، صحنه‌ی قبلی داره ساخته میشه.", reply_to=m.get("message_id"))
    s["vote_token"] = None
    E.put(c, GAME, s)
    advance(c, m["chat"]["id"], (m.get("text") or "").strip()[:300], E.uname(user))
