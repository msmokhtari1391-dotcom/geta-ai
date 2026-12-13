# -*- coding: utf-8 -*-
# 🔎 کارآگاه گتا (نسخه‌ی ۲): تحقیقات واقعی و تیمی.
# - هیچ مدرکی مفت داده نمیشه: باید صحنه رو بگردید، از قاضی مجوز بگیرید (بازرسی، ریز تماس، حساب بانکی، دوربین،
#   توقیف گوشی، نمونه‌ی DNA، کالبدشکافی، بازداشت)، نمونه بفرستید آزمایشگاه، شاهد پیدا کنید و مظنون رو با مدرک گیر بندازید.
# - هر کار «زمان بازی» می‌خوره و پرونده مهلت داره. نتیجه‌ی آزمایشگاه و استعلام‌ها چند ساعت بعد می‌رسه.
# - قفل‌های مدارک توی کد اجرا میشن (نه با حرف مدل)؛ ساختار پرونده قبل از نمایش از نظر «قابل حل بودن» و «سختی» شبیه‌سازی میشه.
# - چند نفر با هم روی یه پرونده کار می‌کنن؛ هر کس تخصص خودش رو داره و سهمش ثبت میشه.
# - گتا همه رو «کارآگاه <اسم دقیق توی بله>» صدا می‌زنه.
import json
import math
import random
import re
import threading
import time

from . import engine as E
from .tg import send, answer_cb, send_long
from .storage import save_db, sys_data, LOCK
from . import games as G

GAME = "det"
VERSION = 2
DEADLINE_H = 120          # مهلت کل تحقیقات (ساعت بازی)
START_H = 8               # تحقیقات ساعت ۸ صبح روز اول شروع میشه
MAX_STRIKES = 2           # چند بار میشه پرونده رو اشتباه به دادستان داد
LAWYER_LIMIT = 4          # فشار بیشتر از این => مظنون وکیل می‌خواد

ROLES = {
    "lead": ("🎖 سرپرست پرونده", "تصمیم نهایی و گزارش به دادستان"),
    "csi": ("🔬 کارشناس صحنه‌ی جرم", "بازرسی‌ها و آزمایشگاه ۴۰٪ سریع‌تر"),
    "cyber": ("💻 کارشناس سایبری", "ریز تماس، دوربین و گوشی‌ها ۴۰٪ سریع‌تر"),
    "inter": ("🗣 بازجو", "مظنون‌ها دیرتر وکیل می‌خوان؛ بازجویی نصف وقت"),
    "legal": ("⚖️ رابط قضایی", "قاضی باهاش راحت‌تره و تصمیم‌ها زودتر صادر میشه"),
}

# نوع مجوز: (برچسب، هدف: S=مظنون/V=قربانی/L=مکان، ساعت تا رسیدن نتیجه، تخصصی که سرعتش رو بالا می‌بره)
WARRANTS = {
    "search": ("🏠 حکم بازرسی مکان", "L", 0, "csi"),
    "cctv": ("📹 فیلم دوربین‌های مداربسته", "L", 4, "cyber"),
    "phone": ("📞 ریز مکالمات و پیامک‌ها", "SV", 6, "cyber"),
    "bank": ("🏦 گردش حساب بانکی", "SV", 8, None),
    "device": ("💻 توقیف و بررسی فنی گوشی/لپ‌تاپ", "SV", 10, "cyber"),
    "sample": ("🧬 اخذ نمونه‌ی DNA و اثر انگشت", "S", 6, "csi"),
    "autopsy": ("🩺 کالبدشکافی پزشکی قانونی", "V", 8, "csi"),
    "records": ("📑 استعلام اسناد رسمی (گمرک، مالیات، ثبت شرکت، ملک، سفر)", "SV", 8, "legal"),
    "arrest": ("🚔 قرار بازداشت موقت", "S", 0, None),
}
TOKEN_RE = re.compile(r"^(start|search|visit|cctv|phone|bank|device|records|sample|autopsy|lab|crack|witness|ev):?([A-Z]+\d*)?$")

# ============================ نوع پرونده ============================
# (برچسب، توضیح برای نویسنده‌ی پرونده، قربانی مرده؟)
CASE_TYPES = {
    "murder": ("🔪 قتل", "قتل عمد. قربانی مرده (dead=true). صحنه‌سازی، زمان مرگ گمراه‌کننده یا قاتلی که آلیبای ساختگی محکم داره.", True),
    "serial": ("🩸 قتل زنجیره‌ای", "قتل زنجیره‌ای: حداقل ۳ قربانی در چند هفته/ماه با یه الگوی مشترک (امضا، انتخاب قربانی، زمان). victim = آخرین قربانی "
               "(dead=true) و قربانی‌های قبلی توی other_victims. یکی از قتل‌ها کار یه مقلد (copycat) یا قاتل دیگه‌ست که فقط شبیه الگوئه، "
               "و همین بازیکن رو گمراه می‌کنه. الگو باید منطقی و قابل کشف باشه.", True),
    "theft": ("💎 سرقت", "سرقت حرفه‌ای (جواهر، اثر هنری، گاوصندوق، انبار، عتیقه). قربانی زنده‌ست (dead=false)؛ می‌تونه آدم یا شرکت باشه. "
              "کار خودی (inside job)، سرقت ساختگی برای بیمه، یا جعل بدل به‌جای اصل.", False),
    "smuggle": ("🚢 قاچاق کالا", "قاچاق سازمان‌یافته (کالا، سوخت، دارو، عتیقه یا حیوانات کمیاب) از مرز/گمرک/بندر. کسی که ماجرا رو لو داده یا "
                "محموله‌ای که گم شده = قربانی (می‌تونه زنده یا مرده باشه). اسناد گمرکی جعلی، شرکت پوششی، مأمور خریداری‌شده.", None),
    "drugs": ("💊 مواد مخدر", "پرونده‌ی شبکه‌ی توزیع/تولید مواد مخدر (شیشه، هروئین، قرص). سرنخ از یه مرگ بر اثر مصرف یا یه کشفیات شروع میشه. "
              "باید سر شبکه رو پیدا کنن نه خرده‌فروش؛ پول‌شویی، مخبر دوجانبه، پلیس یا داروساز آلوده.", None),
    "tax": ("🧾 فرار مالیاتی و پولشویی", "فرار مالیاتی کلان و پولشویی: فاکتورسازی، شرکت‌های کاغذی، حساب اجاره‌ای، صرافی، ملک به نام دیگران. "
            "قربانی = سازمان امور مالیاتی/دولت یا حسابرسی که ناپدید شده یا تهدید شده (dead معمولا false). مدارک بیشتر مالی و سندیه.", None),
    "fraud": ("💸 کلاهبرداری", "کلاهبرداری بزرگ (هرمی، پیش‌فروش ملک/خودرو، سرمایه‌گذاری قلابی، جعل هویت). صدها مال‌باخته ولی victim = یه "
              "شاکی اصلی (dead=false). مقصر واقعی پشت یه آدم ظاهری (صوری) قایم شده.", False),
    "kidnap": ("🚐 آدم‌ربایی", "آدم‌ربایی با درخواست باج یا ناپدید شدن مشکوک. victim = گروگان (dead=false مگر اینکه بعدا پیدا شده باشه). "
               "شاید خودش در ربوده شدنش دست داشته؛ یا آدم‌ربا از نزدیکانه.", False),
    "cyber": ("💻 جرم سایبری", "هک، باج‌افزار، اخاذی اینترنتی، دزدی رمزارز یا نشت اطلاعات. ردپای دیجیتال جعلی که به بی‌گناه اشاره می‌کنه؛ "
              "VPN، IP عاریه، حساب‌های جعلی. victim = شخص یا شرکت (dead=false).", False),
    "arson": ("🔥 آتش‌سوزی عمدی", "آتش‌سوزی عمدی (کارخونه، انبار، پاساژ، خونه) که اول اتفاقی به نظر میاد. انگیزه: بیمه، از بین بردن مدرک، "
              "انتقام یا تخلیه‌ی ملک. شاید کسی هم توش مرده باشه.", None),
    "corrupt": ("🏛 رشوه و فساد اداری", "فساد اداری: رشوه، زمین‌خواری، مناقصه‌ی صوری، مجوز فروشی. victim = افشاگر یا بازرسی که تهدید/حذف شده "
                "یا خود بیت‌المال. زنجیره‌ی واسطه‌ها و پول‌هایی که دست‌به‌دست شدن.", None),
    "missing": ("🕳 ناپدید شدن مرموز", "یه نفر بی‌ردپا ناپدید شده. هنوز معلوم نیست زنده‌ست یا نه (حقیقت رو خودت تعیین کن و dead رو هم بر اساس "
                "دونسته‌ی اولیه‌ی پلیس بذار). شاید خودش فرار کرده، شاید کشته شده، شاید هویتش رو عوض کرده.", None),
}
TYPE_WORDS = {
    "serial": ("زنجیره", "سریالی"), "murder": ("قتل", "جنایت"), "theft": ("دزدی", "سرقت"), "smuggle": ("قاچاق",),
    "drugs": ("مواد", "مخدر", "شیشه", "هروئین"), "tax": ("مالیات", "پولشویی", "پول‌شویی", "فرار مالیاتی"),
    "fraud": ("کلاهبرداری", "کلاه‌برداری"), "kidnap": ("آدم‌ربایی", "آدم ربایی", "گروگان"), "cyber": ("سایبری", "هک"),
    "arson": ("آتش", "حریق"), "corrupt": ("رشوه", "فساد", "اختلاس"), "missing": ("ناپدید", "گمشده"),
}


def type_label(k):
    return CASE_TYPES.get(k or "", ("🗂 جنایی",))[0]


def type_from_text(text):
    t = (text or "").replace("\u200c", " ")
    for k, ws in TYPE_WORDS.items():   # ترتیب مهمه: «قتل زنجیره‌ای» قبل از «قتل»
        if any(w.replace("\u200c", " ") in t for w in ws):
            return k
    return None

# ============================ ساخت پرونده ============================

CORE_SYS = """تو یه نویسنده‌ی حرفه‌ای پرونده‌های جنایی و طراح بازی‌های کارآگاهی خیلی سخت هستی (در حد پرونده‌های واقعی اداره‌ی آگاهی).
مرحله‌ی ۱ از ۲: «حقیقت» و «آدم‌ها» و «مکان‌ها»ی یه پرونده‌ی کاملا تازه رو بساز. مدارک رو هنوز نساز.

قواعد:
- همه چیز فارسی. «نوع پرونده» توی پیام مشخص شده و پرونده باید دقیقا از همون نوع باشه. شهر، دوره (ترجیحا ایران امروز یا
  دهه‌های اخیر، گاهی جای دیگه) و ایده‌ی اصلی رو خودت انتخاب کن؛ کلیشه نباشه. فناوری باید با دوره بخونه (era_tech رو دقیق بنویس).
- واقع‌گرایی (خیلی مهم): پرونده باید مثل یه پرونده‌ی واقعی پلیس آگاهی/دادسرا «معنی‌دار» باشه. هر کار هر آدم دلیل داره؛
  انگیزه‌ها ملموسن (مبلغ دقیق، سند، رابطه، بدهی، ارث، رقابت، آبرو). روش جرم از نظر فنی/پزشکی/مالی شدنیه. بدون جادو،
  تصادف‌های باورنکردنی، دوقلوی گمشده، علمی‌تخیلی یا «همه مقصرن».
- دنیای واقعی شلوغه: شواهد متناقض باید طبیعی باشن: حداقل یه شاهد «صادقانه» اشتباه می‌کنه (ساعت، چهره، صدا)، حداقل یه بی‌گناه
  دروغ میگه چون یه راز دیگه داره، و حداقل یه چیز هست که اول به نفع مقصر به نظر میاد (آلیبای ساختگی) و بعد معلوم میشه جعلیه.
- پرونده «خیلی سخت» باشه: یه پیچش (twist) واقعی داشته باشه: مثلا صحنه‌سازی، زمان مرگ گمراه‌کننده، هویت جعلی،
  قربانی‌ای که خودش چیزی رو پنهان می‌کرده، همدستی که خودش هم فریب خورده، دو جرم جدا که روی هم افتادن و ...
- ۵ تا ۶ مظنون. دقیقا یک مقصر اصلی (حداکثر یک همدست). حداقل سه بی‌گناه باید جدی مشکوک باشن (انگیزه‌ی قوی + فرصت ظاهری + یه راز).
  مقصر نباید مشکوک‌ترین آدم در نگاه اول باشه، ولی منصفانه قابل کشف باشه.
- هر مظنون: knows (چی می‌دونه و اگه درست بپرسن میگه)، lies (دقیقا درباره‌ی چی دروغ میگه و چرا)، secret (راز شخصی که شاید ربطی به جرم نداشته باشه)،
  pressure_point (چه چیزی گیرش میندازه).
- ۲ تا ۴ شاهد؛ statement با ساعت، و hidden_detail: جزئیاتی که فقط اگه کارآگاه دقیقا درباره‌ش بپرسه میگه.
- ۴ تا ۷ مکان (L1..). L1 همیشه صحنه‌ی جرمه و access=public. مکان‌های شخصی (خونه، دفتر، ماشین) access=private و برای بازرسی حکم می‌خوان.
  owner = id مظنون/قربانی صاحبش یا null.
- solution.true_timeline: ترتیب واقعی همه‌ی اتفاق‌ها (شامل کارهای مخفی مقصر) با ساعت HH:MM.
- idها دقیقا: S1.. مظنون، W1.. شاهد، L1.. مکان. قربانی/شاکی اصلی = V (اگه شرکت/سازمانه، name اسم اون باشه).
- other_victims فقط برای قتل زنجیره‌ای یا وقتی چند قربانی داره؛ وگرنه [].

خروجی فقط JSON:
{"title":"","crime":"","place":"","when":"تاریخ و دوره","era_tech":"فناوری‌های در دسترس",
 "brief":"گزارش اولیه‌ی پلیس در ۳-۴ جمله (کم‌اطلاعات و بدون لو دادن حقیقت)",
 "victim":{"name":"","age":"","job":"","about":"","condition":"","dead":true},
 "other_victims":[{"name":"","when":"","how":""}],
 "related_people":[{"name":"","role":""}],
 "suspects":[{"id":"S1","name":"","age":"","job":"","relation":"","motive":"انگیزه‌ی محتمل از دید پلیس","alibi":"ادعای خودش",
              "personality":"","knows":"","lies":"","secret":"","pressure_point":""}],
 "witnesses":[{"id":"W1","name":"","who":"","statement":"","hidden_detail":"","reliability":"(مخفی)"}],
 "locations":[{"id":"L1","name":"","desc":"","access":"public|private","owner":null}],
 "solution":{"culprit":"S3","accomplice":null,"motive":"","method":"","twist":"",
             "true_timeline":[{"time":"HH:MM","event":""}],"summary":"۴ تا ۶ جمله"}}"""

EVID_SYS = """تو طراح مدارک و «مسیر کشف» یه بازی کارآگاهی خیلی سخت و واقع‌گرایانه هستی.
مرحله‌ی ۲ از ۲: حقیقت و آدم‌ها و مکان‌های پرونده پایین اومده. حالا مدارک و قفل‌هاشون رو طوری طراحی کن که بازیکن‌ها
مثل پلیس واقعی مجبور باشن کار کنن: صحنه رو بگردن، از قاضی حکم بگیرن، نمونه بفرستن آزمایشگاه، شاهد پیدا کنن و مظنون رو با مدرک گیر بندازن.
هیچ چیز مهمی نباید مفت توی گزارش اولیه باشه.

هر مدرک یه requires داره = لیست شرط‌هایی که «همه‌شون» باید برقرار باشن تا پیدا بشه. توکن‌های مجاز (دقیقا همین شکل):
- "start" : از اول توی گزارش اولیه هست (حداکثر ۳ مدرک، و هیچ‌کدوم کلیدی و قاطع نباشن)
- "search:L1" : با گشتن اون مکان پیدا میشه (مکان private اول حکم بازرسی می‌خواد؛ این رو کد خودش اجرا می‌کنه)
- "cctv:L2" : فیلم دوربین‌های اون مکان (حکم می‌خواد)
- "phone:S2" یا "phone:V" : ریز تماس/پیامک | "bank:S4" : گردش حساب | "device:S1" : محتوای گوشی/لپ‌تاپ توقیف‌شده
- "records:S3" : استعلام اسناد رسمی (گمرک، مالیات، ثبت شرکت، ملک، سوابق سفر و ...) درباره‌ی اون آدم
- "sample:S3" : نمونه‌ی DNA/اثر انگشت مظنون (معمولا کنار "lab:E5" میاد تا تطبیق داده بشه)
- "autopsy:V" : کالبدشکافی (فقط اگه قربانی مرده)
- "lab:E5" : نتیجه‌ی آزمایشگاه روی مدرک E5 (E5 باید lab_kind داشته باشه). نتیجه‌ی آزمایشگاه خودش یه مدرک جداست با همین توکن.
- "crack:S2" : وقتی مظنون S2 با مدرک‌های breaks_with خودش روبه‌رو بشه و کم بیاره، این رو میگه
- "witness:W1" : بعد از گرفتن اظهارات شاهد W1
- "ev:E3" : فقط بعد از پیدا شدن E3 معنی پیدا می‌کنه (مثلا کلیدی که توی E3 بود)
مثال: {"requires":["search:L3","ev:E4"]} یعنی بعد از پیدا کردن E4 و بازرسی L3 پیدا میشه.

قواعد سختی (خیلی مهم):
- ۱۴ تا ۲۰ مدرک: فیزیکی، دیجیتال، پزشکی قانونی، مالی، اسناد، اظهارات (متناسب با نوع پرونده؛ مثلا فرار مالیاتی بیشتر مالی و سندی،
  قاچاق بیشتر گمرکی و حمل‌ونقل، سایبری بیشتر دیجیتال).
- هر مدرک «description» دقیق و ملموس داره (مبلغ، ساعت، پلاک، شماره‌ی فاکتور، متن پیامک) نه کلی‌گویی؛ و meaning منطقی.
- key_evidence: ۳ تا ۵ مدرک که کنار هم فقط و فقط مقصر رو ثابت می‌کنن. هیچ‌کدوم "start" نباشن. حداقل دوتاشون پشت حکم قضایی باشن،
  حداقل یکی نتیجه‌ی آزمایشگاه (lab:) و حداقل یکی زنجیره‌ی دومرحله‌ای (به یه مدرک دیگه یا crack وابسته).
- همه‌ی مدارک باید قابل رسیدن باشن (زنجیره‌ی دور نداشته باشن؛ مدرک نمی‌تونه به خودش یا به چیزی که بعد از خودش میاد وابسته باشه).
- cracks: برای ۲ تا ۳ مظنون (حتما شامل مقصر): breaks_with = مدرک‌هایی که اگه بهش نشون بدن کم میاره (باید بدون crack همون مظنون قابل رسیدن باشن)؛
  admits = دقیقا چی اعتراف می‌کنه (بی‌گناه‌ها رازشون رو میگن، نه جرم رو؛ مقصر فقط یه تیکه از حقیقت رو لو میده نه اعتراف کامل).
- red_herrings: حداقل ۳ سرنخ گمراه‌کننده که به بی‌گناه‌ها اشاره می‌کنن ولی توضیح بی‌گناهانه دارن (و اون توضیح هم با یه مدرک دیگه قابل کشفه).
- contradictions: ۳ تا ۵ تناقض بین اظهارات/مدارک که بازیکن باید خودش پیدا کنه.
- false_alibi: حداقل ۱ مدرک که اول مقصر رو تبرئه می‌کنه (آلیبای جعلی، رسید، فیلم، شاهد خریداری‌شده) و با یه مدرک دیگه رد میشه.
- حداقل ۲ مدرک واقعا دوپهلو باشن (هم به مقصر و هم به یه بی‌گناه بخورن) تا بازیکن مجبور شه کنار هم بذاره.
- timeline: ۶ تا ۱۲ رویداد که پلیس می‌تونه بدونه، هر کدوم source داره: "police" (از اول معلومه) یا id یه مدرک/شاهد/مظنون (وقتی اون کشف بشه معلوم میشه).
- مدرک‌هایی که lab_kind دارن (مثلا «DNA»، «اثر انگشت»، «سم‌شناسی»، «بالستیک»، «خط‌شناسی»، «فیبر و پارچه») lab_hours هم دارن (۶ تا ۲۴).
- مدرک‌های بی‌ربط/خنثی هم بذار (مثل پرونده‌ی واقعی) ولی معنیشون رو بنویس.
- فناوری با era_tech بخونه.

خروجی فقط JSON:
{"evidence":[{"id":"E1","name":"","type":"فیزیکی|دیجیتال|پزشکی قانونی|مالی|سند|اظهارات","location":"L1 یا null",
   "requires":["start"],"description":"چیزی که بازیکن می‌بینه","meaning":"معنی واقعی (مخفی)","lab_kind":null,"lab_hours":0}],
 "cracks":[{"suspect":"S3","breaks_with":["E7","E11"],"admits":""}],
 "timeline":[{"time":"HH:MM","event":"","source":"police"}],
 "contradictions":[{"between":["W1","S2"],"detail":""}],
 "red_herrings":[{"ref":"E4","points_to":"S1","why_misleading":"","cleared_by":"E9"}],
 "false_alibi":[{"ref":"E6","seems":"چرا اول مقصر رو تبرئه می‌کنه","debunked_by":"E15"}],
 "key_evidence":[{"ref":"E12","why":""}],
 "how_to_solve":["قدم ۱","..."],
 "theories":[{"theory":"","why_plausible":"","verdict":""}]}"""


def _truthy(v):
    return v is True or str(v).strip().lower() in ("true", "1", "yes", "بله", "آره")


def _id(x):
    return str(x or "").strip().upper().replace(" ", "")


def norm_core(d):
    for key, pre in (("suspects", "S"), ("witnesses", "W"), ("locations", "L")):
        lst = [x for x in (d.get(key) or []) if isinstance(x, dict)]
        for i, x in enumerate(lst):
            x["id"] = _id(x.get("id") or (pre + str(i + 1)))
        d[key] = lst
    for l in d["locations"]:
        l["access"] = "public" if str(l.get("access", "")).lower().startswith("pub") or l["id"] == "L1" else "private"
    v = d.get("victim") if isinstance(d.get("victim"), dict) else {}
    v["dead"] = _truthy(v.get("dead", True))
    d["victim"] = v
    sol = d.get("solution") if isinstance(d.get("solution"), dict) else {}
    sol["culprit"] = _id(sol.get("culprit"))
    for x in d["suspects"]:
        if sol["culprit"] == _id(x.get("name")):
            sol["culprit"] = x["id"]
    if str(sol.get("accomplice") or "").strip().lower() in ("", "null", "none"):
        sol["accomplice"] = None
    else:
        sol["accomplice"] = _id(sol["accomplice"])
    d["solution"] = sol
    return d


def norm_evid(d):
    lst = [x for x in (d.get("evidence") or []) if isinstance(x, dict)]
    for i, x in enumerate(lst):
        x["id"] = _id(x.get("id") or ("E" + str(i + 1)))
        req = x.get("requires") or ["start"]
        if isinstance(req, str):
            req = [req]
        x["requires"] = [str(r).strip().replace(" ", "").replace("：", ":").lower().replace(":", ":", 1) for r in req if str(r).strip()]
        # توکن‌ها: نوع کوچیک، id بزرگ
        fixed = []
        for r in x["requires"]:
            if ":" in r:
                a, b = r.split(":", 1)
                fixed.append(a + ":" + b.upper())
            else:
                fixed.append(r)
        x["requires"] = fixed or ["start"]
        lk = x.get("lab_kind")
        x["lab_kind"] = None if str(lk or "").strip().lower() in ("", "null", "none") else str(lk)
        try:
            x["lab_hours"] = max(4, min(30, int(float(E.en(x.get("lab_hours") or 12)))))
        except Exception:
            x["lab_hours"] = 12
        if x.get("location"):
            x["location"] = _id(x["location"])
    d["evidence"] = lst
    for ck in d.get("cracks") or []:
        ck["suspect"] = _id(ck.get("suspect"))
        ck["breaks_with"] = [_id(r) for r in ck.get("breaks_with") or []]
    sol = d.get("solution") or {}
    sol["key_evidence"] = [k for k in (sol.get("key_evidence") or d.get("key_evidence") or []) if isinstance(k, dict)]
    for k in sol["key_evidence"]:
        k["ref"] = _id(k.get("ref"))
    d["solution"] = sol
    return d


def tok(t):
    m = TOKEN_RE.match(t or "")
    return (m.group(1), m.group(2) or "") if m else (None, None)


def simulate(d, limit=60):
    """شبیه‌سازی کامل بازی با «بازیکن همه‌چیزدان»: هر مدرک توی کدوم دور پیدا میشه؟ (عمق زنجیره)
    فرض: هر حکمی که خواسته بشه صادر میشه. خروجی: {eid: depth}"""
    sids = {s["id"] for s in d["suspects"]}
    lids = {l["id"] for l in d["locations"]}
    wids = {w["id"] for w in d["witnesses"]}
    ev = {e["id"]: e for e in d["evidence"]}
    cracks = {c["suspect"]: c for c in d.get("cracks") or []}
    sat = {"start"}
    found = {}
    rnd = 0
    while rnd < limit:
        new = [e["id"] for e in d["evidence"] if e["id"] not in found and all(r in sat for r in e["requires"])]
        for x in new:
            found[x] = rnd
        add = set()
        for l in lids:
            add |= {"search:" + l, "visit:" + l, "cctv:" + l}
        for s in sids | {"V"}:
            add |= {"phone:" + s, "bank:" + s, "device:" + s, "records:" + s}
        for s in sids:
            add.add("sample:" + s)
        add.add("autopsy:V")
        for w in wids:
            add.add("witness:" + w)
        for x in found:
            add.add("ev:" + x)
            if ev[x].get("lab_kind"):
                add.add("lab:" + x)
        for sid, ck in cracks.items():
            if any(b in found for b in ck.get("breaks_with") or []):
                add.add("crack:" + sid)
        if not new and add <= sat:
            break
        sat |= add
        rnd += 1
    return found


def check_core(d):
    norm_core(d)
    p = []
    sids = [s["id"] for s in d["suspects"]]
    if not d.get("title") or not d.get("victim"):
        p.append("عنوان یا قربانی نداره")
    if not 5 <= len(sids) <= 7:
        p.append("تعداد مظنون‌ها باید ۵ تا ۶ باشه (الان " + str(len(sids)) + ")")
    if d.get("_ctype") == "serial" and len(d.get("other_victims") or []) < 2:
        p.append("قتل زنجیره‌ای حداقل ۲ قربانی قبلی توی other_victims لازم داره")
    if len(set(sids)) != len(sids):
        p.append("id مظنون‌ها تکراریه")
    if d["solution"].get("culprit") not in sids:
        p.append("مقصر جزو مظنون‌ها نیست")
    if not 4 <= len(d["locations"]) <= 8:
        p.append("مکان‌ها باید ۴ تا ۷ تا باشن")
    if not any(l["access"] == "private" for l in d["locations"]):
        p.append("حداقل یه مکان خصوصی (نیازمند حکم) لازمه")
    if len(d["witnesses"]) < 2:
        p.append("حداقل ۲ شاهد لازمه")
    if not d["solution"].get("method") or not d["solution"].get("summary"):
        p.append("روش یا خلاصه‌ی حقیقت نوشته نشده")
    if len(d["solution"].get("true_timeline") or []) < 6:
        p.append("خط زمانی واقعی کوتاهه (حداقل ۶)")
    return E.Hard(p) if p else []


def check_evid(d):
    """قفل‌ها، قابل حل بودن و سختی واقعی پرونده با شبیه‌سازی."""
    norm_evid(d)
    p = []
    ev = {e["id"]: e for e in d["evidence"]}
    sids = {s["id"] for s in d["suspects"]}
    lids = {l["id"] for l in d["locations"]}
    wids = {w["id"] for w in d["witnesses"]}
    if not 12 <= len(ev) <= 26:
        p.append("تعداد مدارک باید ۱۴ تا ۲۲ باشه (الان " + str(len(ev)) + ")")
    if len(ev) != len(d["evidence"]):
        p.append("id مدارک تکراریه")
    for e in d["evidence"]:
        for r in e["requires"]:
            k, ref = tok(r)
            if not k:
                p.append(e["id"] + ": توکن نامعتبر «" + r + "»")
                continue
            if k in ("search", "visit", "cctv") and ref not in lids:
                p.append(e["id"] + ": مکان ناموجود " + ref)
            if k in ("phone", "bank", "device", "records") and ref not in sids | {"V"}:
                p.append(e["id"] + ": آدم ناموجود " + ref)
            if k in ("sample", "crack") and ref not in sids:
                p.append(e["id"] + ": مظنون ناموجود " + ref)
            if k == "witness" and ref not in wids:
                p.append(e["id"] + ": شاهد ناموجود " + ref)
            if k in ("lab", "ev") and ref not in ev:
                p.append(e["id"] + ": مدرک ناموجود " + ref)
            if k == "lab" and ref in ev and not ev[ref].get("lab_kind"):
                ev[ref]["lab_kind"] = "آزمایش جنایی"   # خودمون درستش می‌کنیم
            if k == "autopsy" and not d["victim"].get("dead"):
                p.append(e["id"] + ": قربانی زنده‌ست ولی کالبدشکافی خواسته")
    if p:
        return E.Hard(p[:8])
    starts = [e for e in d["evidence"] if e["requires"] == ["start"]]
    if len(starts) > 4:
        # مدارک مفت زیادی‌ان؛ بقیه رو به گشتن صحنه منتقل می‌کنیم
        for e in starts[3:]:
            e["requires"] = ["search:L1"]
    if not starts:
        d["evidence"][0]["requires"] = ["start"]
    found = simulate(d)
    keys = key_ids(d)
    if len(keys) < 3:
        p.append("حداقل ۳ مدرک کلیدی لازمه")
    for k in keys:
        if k not in ev:
            p.append("مدرک کلیدی ناموجود: " + str(k))
        elif k not in found:
            p.append("مدرک کلیدی " + k + " هیچ‌وقت قابل پیدا شدن نیست (زنجیره‌ی قفلش بسته‌ست)")
        elif ev[k]["requires"] == ["start"]:
            p.append("مدرک کلیدی " + k + " نباید از اول در دسترس باشه")
    unreachable = [x for x in ev if x not in found]
    if len(unreachable) > 2:
        p.append("این مدارک هیچ‌وقت پیدا نمیشن: " + "، ".join(unreachable[:6]))
    if p:
        return E.Hard(p[:8])
    for x in unreachable:   # یکی دو تا بن‌بست: بی‌سروصدا حذف
        d["evidence"] = [e for e in d["evidence"] if e["id"] != x]
    # سختی
    soft = []
    wtypes = ("search", "cctv", "phone", "bank", "device", "records", "sample", "autopsy")
    priv = {l["id"] for l in d["locations"] if l["access"] == "private"}

    def needs_warrant(e):
        for r in e["requires"]:
            k, ref = tok(r)
            if k in ("cctv", "phone", "bank", "device", "records", "sample", "autopsy") or (k == "search" and ref in priv):
                return True
        return False
    kev = [ev[k] for k in keys if k in ev]
    if sum(1 for e in kev if needs_warrant(e)) < 2:
        soft.append("حداقل ۲ مدرک کلیدی باید پشت حکم قضایی باشن")
    if not any(any(r.startswith("lab:") for r in e["requires"]) for e in kev):
        soft.append("حداقل یه مدرک کلیدی باید نتیجه‌ی آزمایشگاه باشه")
    if max([found.get(k, 0) for k in keys] or [0]) < 2:
        soft.append("مسیر کشف خیلی کوتاهه؛ حداقل یه مدرک کلیدی باید زنجیره‌ی چندمرحله‌ای داشته باشه")
    if d["solution"]["culprit"] not in {c["suspect"] for c in d.get("cracks") or []}:
        soft.append("مقصر باید breaks_with داشته باشه (cracks)")
    # تعمیر بی‌سروصدا به‌جای ساختن از نو (سریع‌تر): سرنخ‌هایی که به خود مقصر اشاره دارن یا مدرکشون نیست حذف میشن
    d["red_herrings"] = [r for r in d.get("red_herrings") or [] if isinstance(r, dict) and
                         _id(r.get("points_to")) != d["solution"]["culprit"]]
    d["false_alibi"] = [x for x in d.get("false_alibi") or [] if isinstance(x, dict) and _id(x.get("ref")) in ev]
    for x in d["false_alibi"]:
        x["ref"], x["debunked_by"] = _id(x.get("ref")), _id(x.get("debunked_by"))
    if len(d["red_herrings"]) < 2:
        soft.append("حداقل ۳ سرنخ گمراه‌کننده (به بی‌گناه‌ها) لازمه")
    if not d["false_alibi"]:
        soft.append("false_alibi لازمه: مدرکی که اول مقصر رو تبرئه کنه و بعد رد بشه")
    if len(d.get("contradictions") or []) < 2:
        soft.append("تناقض‌ها کمن")
    err = _times_ok(d.get("solution", {}).get("true_timeline") or [])
    if err:
        soft.append("خط زمانی واقعی: " + err)
    return E.Soft(soft)


def _times_ok(lst):
    prev, wraps = None, 0
    for x in lst:
        m = re.match(r"^\s*(\d{1,2})[:٫:](\d{2})", E.en(x.get("time", "")))
        if not m:
            return None if not x.get("time") else "ساعت «" + str(x.get("time")) + "» فرمت HH:MM نداره"
        t = int(m.group(1)) * 60 + int(m.group(2))
        if prev is not None and t < prev:
            wraps += 1
            if wraps > 2:
                return "ترتیب زمانی به‌هم‌ریخته‌ست"
        prev = t
    return None


def check_logic(d):
    brief = {k: d.get(k) for k in ("title", "crime", "when", "era_tech", "victim", "suspects", "witnesses", "locations",
                                   "other_victims", "solution", "evidence", "cracks", "red_herrings", "false_alibi",
                                   "contradictions")}
    return E.audit("پرونده‌ی بازی کارآگاهی سخت (" + type_label(d.get("_ctype")) + "، شامل حقیقت مخفی و قفل مدارک)", brief, light=True, extra=(
        "به‌طور خاص: ۱) مقصر طبق خط زمانی واقعی فرصت داشته؟ ۲) آلیبای بی‌گناه‌ها با مدارک می‌خونه؟ "
        "۳) مدارک کلیدی کنار هم واقعا و فقط مقصر رو ثابت می‌کنن؟ ۴) سرنخ‌های گمراه‌کننده توضیح بی‌گناهانه دارن؟ "
        "۵) هیچ ناسازگاری تاریخی/فناوری با era_tech نیست؟ ۶) معنی مدارک با حقیقت می‌خونه؟ "
        "۷) admits مقصر اعتراف کامل نیست و admits بی‌گناه‌ها اونا رو مجرم نشون نمیده؟ ۸) پرونده معنی‌دار و باورپذیره و false_alibi واقعا رد میشه؟ (قفل‌ها و توکن‌ها رو کد چک کرده، اونا رو نگیر)"))


STAGES = ["🧠 طراحی جرم و حقیقت مخفی", "👥 ساخت آدم‌ها، انگیزه‌ها، دروغ‌ها و رازها", "🧾 چیدن مدارک، قفل‌ها و مسیر کشف",
          "🧮 شبیه‌سازی کامل پرونده (قابل حل بودن + سختی)", "🧪 ممیزی منطقی و پزشکی قانونی", "📂 تشکیل پرونده و تیم تحقیق"]


BUILD_BUDGET = 210   # حداکثر ثانیه برای ساخت؛ بعدش بهترین نسخه‌ی سالم برمی‌گرده


def build_case(c, pr, ctype="murder", hist=None):
    """ساخت دومرحله‌ای + شبیه‌سازی + ممیزی. برای سرعت: ایرادهای کوچیک توی کد تعمیر میشن، ممیز با مدل سبک اجرا میشه
    و ساخت دوباره فقط وقتی ایراد جدیه و وقت هست."""
    t0 = time.time()
    hist = E.history(c, "det") if hist is None else hist
    label, guide, dead = CASE_TYPES.get(ctype, CASE_TYPES["murder"])
    fb_core, best, best_n = [], None, 10 ** 6

    def late(sec=0):
        return time.time() - t0 > BUILD_BUDGET - sec

    for attempt in range(2):
        if attempt and (late(90) and best):
            break
        pr.stage(0, "🕯 دارم یه پرونده‌ی " + label + " تازه از دل شهر بیرون می‌کشم..." if attempt == 0 else
                 "♻️ پرونده‌ی قبلی لنگ میزد، پاره‌ش کردم؛ دارم از نو می‌نویسم (" + E.fa(attempt + 1) + "/۲)")
        user = ("بذر تصادفی: " + E.entropy() + "\nنوع پرونده: " + label + "\nراهنمای این نوع: " + guide +
                ("\nقربانی/شاکی اصلی " + ("مرده (dead=true)" if dead else "زنده‌ست (dead=false)") if dead is not None else "") +
                "\nسختی: خیلی خیلی سخت، چندلایه، با پیچش واقعی و شواهد متناقض ولی کاملا منطقی و قابل حل\n"
                "این پرونده‌ها قبلا ساخته شدن؛ ایده، شهر و آدم‌ها باید با همه‌شون فرق کنه:\n" +
                ("\n".join("- " + h for h in hist[-15:]) or "- (هیچی)") + E.feedback_text(fb_core))
        core = E.ask_json(CORE_SYS, user, temp=0.95, max_tokens=8000, timeout=120)
        if not isinstance(core, dict):
            fb_core = ["خروجی JSON معتبر و کامل نبود."]
            continue
        core["_ctype"] = ctype
        if dead is not None and isinstance(core.get("victim"), dict):
            core["victim"]["dead"] = dead
        pr.stage(1, "👥 " + E.short(core.get("title", ""), 60))
        try:
            probs = check_core(core)
        except Exception as e:
            probs = ["خطای ساختار: " + str(e)[:80]]
        if probs:
            print("det core rejected:", probs)
            fb_core = list(probs)
            continue
        fb_ev = []
        for sub in range(2):
            if sub and late(80):
                break
            pr.stage(2, "🔒 دارم مدارک رو پشت حکم‌ها، آزمایشگاه و دروغ‌های مظنون‌ها قفل می‌کنم..." if sub == 0 else
                     "🔧 قفل‌های مدارک یه جا گیر داشت؛ دارم مسیر کشف رو از نو می‌چینم...")
            ev = E.ask_json(EVID_SYS, "پرونده (مرحله‌ی ۱):\n" + json.dumps(core, ensure_ascii=False) + E.feedback_text(fb_ev),
                            temp=0.7, max_tokens=12000, timeout=140)
            if not isinstance(ev, dict):
                fb_ev = ["خروجی JSON معتبر و کامل نبود."]
                continue
            d = dict(core)
            for k in ("evidence", "cracks", "timeline", "contradictions", "red_herrings", "false_alibi", "theories"):
                d[k] = ev.get(k) or []
            d["solution"] = dict(core["solution"])
            d["solution"]["key_evidence"] = ev.get("key_evidence") or []
            d["solution"]["how_to_solve"] = ev.get("how_to_solve") or []
            pr.stage(3, "🧮 دارم پرونده رو یه بار کامل «بازی» می‌کنم ببینم واقعا قابل حله...")
            try:
                probs = check_evid(d)
            except Exception as e:
                probs = E.Hard(["خطای بررسی: " + str(e)[:80]])
            if probs and isinstance(probs, E.Hard):
                print("det evidence rejected:", probs)
                fb_ev = list(probs)
                continue
            soft = list(probs or [])
            if not late(40):
                pr.stage(4, "🧪 کارشناس ارشد داره منطق و جزئیات رو چک می‌کنه...")
                try:
                    soft += list(check_logic(d) or [])
                except Exception as e:
                    print("det audit error:", e)
            if len(soft) < best_n:
                best, best_n = d, len(soft)
            if len(soft) <= 2 or late(80):
                return best
            print("det soft problems:", soft)
            fb_ev = soft
        fb_core = fb_ev or fb_core
    return best


# ---------- انبار پرونده‌های آماده (برای اینکه پرونده‌ی بعدی تقریبا فوری برسه) ----------

POOL_MAX = 1
_BUSY = set()
_GEN = threading.Semaphore(1)   # هم‌زمان فقط یه ساخت پس‌زمینه (سهمیه‌ی API نترکه)


class _Quiet:
    """Progress بی‌صدا برای ساخت پس‌زمینه."""
    def stage(self, *a, **k):
        pass

    def done(self, *a, **k):
        pass


def _pool():
    s = sys_data()
    return s.setdefault("det_pool", {})


def pool_take(ctype, hist):
    seen = set(h.split(" | ")[0] for h in hist)
    with LOCK:
        lst = _pool().get(ctype) or []
        for i, d in enumerate(lst):
            if d.get("title") not in seen:
                lst.pop(i)
                save_db()
                return d
    return None


def pool_fill(ctype):
    """یه پرونده‌ی آماده‌ی دیگه از همین نوع رو پشت صحنه می‌سازه."""
    if ctype in _BUSY or len(_pool().get(ctype) or []) >= POOL_MAX:
        return
    _BUSY.add(ctype)

    def run():
        try:
            with _GEN:
                hist = []
                for cc in list(__import__("storage").DB.values()):
                    if isinstance(cc, dict):
                        hist += (cc.get("ghist") or {}).get("det") or []
                d = build_case({}, _Quiet(), ctype, hist=hist[-15:])
                if d:
                    with LOCK:
                        _pool().setdefault(ctype, []).append(d)
                    save_db()
                    print("det pool ready:", ctype, d.get("title"))
        except Exception as e:
            print("det pool error:", e)
        finally:
            _BUSY.discard(ctype)
    threading.Thread(target=run, daemon=True).start()


# ============================ وضعیت بازی ============================

def ev_map(d):
    return {e["id"]: e for e in d.get("evidence", [])}


def sname(d, xid):
    xid = _id(xid)
    if xid == "V":
        return (d.get("victim") or {}).get("name", "قربانی")
    for key in ("suspects", "witnesses", "evidence", "locations"):
        for x in d.get(key, []):
            if x.get("id") == xid:
                return x.get("name", xid)
    return xid or "-"


def clock(h):
    h = START_H + h
    day = int(h // 24) + 1
    hh = int(h % 24)
    mm = int(round((h - int(h)) * 60)) % 60
    return "روز " + E.fa(day) + "، ساعت " + E.fa("%02d:%02d" % (hh, mm))


def left_h(s):
    return max(0, DEADLINE_H - s["clock"])


def member(s, user):
    """هر کی دست به پرونده بزنه عضو تیم میشه؛ اسمش همیشه دقیقا همونی که توی بله هست."""
    uid = str(user.get("id"))
    t = s.setdefault("team", {})
    if uid not in t:
        t[uid] = {"name": E.dname(user), "role": "lead" if not t else None, "pts": 0,
                  "u": {k: user.get(k) for k in ("id", "first_name", "last_name", "username")}}
    else:
        t[uid]["name"] = E.dname(user)
        t[uid]["u"] = {k: user.get(k) for k in ("id", "first_name", "last_name", "username")}
    return t[uid]


def role_of(s, user):
    return (s.get("team", {}).get(str(user.get("id"))) or {}).get("role")


def credit(s, user, n, why=""):
    if not user:
        return
    m = member(s, user)
    m["pts"] = m.get("pts", 0) + n
    if why:
        s.setdefault("credits", []).append(m["name"] + ": " + why)
        s["credits"] = s["credits"][-60:]


def hdr(user):
    return "🕵️ " + E.det_title(user) + "\n"


def cost(s, user, hours, kind=None):
    """زمان بازی رو جلو می‌بره (تخصص طرف سرعتش رو بالا می‌بره)."""
    if kind and role_of(s, user) == kind:
        hours *= 0.5 if kind == "inter" else 0.6
    s["clock"] = round(s["clock"] + hours, 2)


def satisfied(s):
    return set(s["sat"]) | {"ev:" + x for x in s["found"]}


def reveal_new(s, user=None, why=""):
    """هر مدرکی که همه‌ی شرط‌هاش برقرار شده رو کشف می‌کنه. خروجی: لیست مدارک تازه."""
    d = s["case"]
    out = []
    for _ in range(6):
        sat = satisfied(s)
        new = [e for e in d["evidence"] if e["id"] not in s["found"] and all(r in sat for r in e["requires"])]
        if not new:
            break
        for e in new:
            s["found"].append(e["id"])
            s["by"][e["id"]] = (s.get("team", {}).get(str((user or {}).get("id"))) or {}).get("name", "-")
            out.append(e)
            if user:
                credit(s, user, 2 if e["id"] in key_ids(d) else 1)
    return out


def key_ids(d):
    return [k.get("ref") for k in (d.get("solution") or {}).get("key_evidence") or []]


def ev_line(e, s=None):
    lab = ""
    if s is not None and e.get("lab_kind"):
        if "lab:" + e["id"] in s["sat"]:
            lab = " | 🧪 آزمایش شد"
        elif any(p["token"] == "lab:" + e["id"] for p in s["pending"]):
            lab = " | 🧪 توی آزمایشگاه"
        else:
            lab = " | 🧪 قابل آزمایش (" + e["lab_kind"] + ")"
    return ("🔹 [" + e["id"] + "] " + e.get("name", "") + " (" + e.get("type", "") + ")" + lab +
            ("\n   📍 " + sname(s["case"], e["location"]) if s is not None and e.get("location") else "") +
            "\n   " + e.get("description", ""))


def found_text(new, s, head="🆕 مدرک تازه"):
    if not new:
        return ""
    return "\n\n" + head + ":\n" + "\n".join(ev_line(e, s) for e in new)


def process_pending(s, cid):
    """نتیجه‌هایی که وقتشون رسیده رو تحویل میده."""
    due = [p for p in s["pending"] if p["at"] <= s["clock"]]
    if not due:
        return
    s["pending"] = [p for p in s["pending"] if p["at"] > s["clock"]]
    for p in sorted(due, key=lambda x: x["at"]):
        s["sat"].append(p["token"])
        u = (s.get("team", {}).get(p.get("uid") or "") or {}).get("u")
        new = reveal_new(s, u)
        txt = "📬 " + p["label"] + " رسید (" + clock(p["at"]) + ")"
        if u:
            txt = "🕵️ " + E.det_title(u) + "\n" + txt
        if new:
            txt += found_text(new, s, "🔎 چیزی که درومد")
        else:
            txt += "\n\n" + random.choice(["هیچ چیز مشکوکی توش نبود. بعضی وقت‌ها جواب «هیچی» هم یه جوابه.",
                                           "نتیجه منفی بود؛ این مسیر به جایی نمی‌رسه.", "چیز به‌دردبخوری توش پیدا نشد 🤷"])
        E.track(s, send_long(cid, txt))


def check_deadline(c, cid, s):
    if s["clock"] >= DEADLINE_H and not s.get("over"):
        s["over"] = True
        reveal(c, cid, None, None, "⌛ مهلت تحقیقات تموم شد. دادستانی پرونده رو از تیمتون گرفت و مظنون اصلی... ناپدید شد.",
               outcome="timeout")
        return True
    return False


# ============================ نمایش ============================

def markup(s=None):
    return {"inline_keyboard": [
        [{"text": "📂 پرونده", "callback_data": "dt:brief"}, {"text": "👥 مظنون‌ها", "callback_data": "dt:sus"}],
        [{"text": "🗣 شاهدها", "callback_data": "dt:wit"}, {"text": "🧾 مدارک کشف‌شده", "callback_data": "dt:ev"}],
        [{"text": "📍 مکان‌ها و بازرسی", "callback_data": "dt:loc"}, {"text": "⚖️ درخواست مجوز", "callback_data": "dt:w"}],
        [{"text": "🧪 آزمایشگاه", "callback_data": "dt:lab"}, {"text": "🕒 خط زمانی", "callback_data": "dt:tl"}],
        [{"text": "📓 دفترچه", "callback_data": "dt:nb"}, {"text": "🗂 وضعیت و تیم", "callback_data": "dt:st"}],
        [{"text": "🚔 بازداشت", "callback_data": "dt:arr"}, {"text": "📝 گزارش به دادستان", "callback_data": "dt:rep"}],
        [{"text": "⏩ صبر تا نتیجه", "callback_data": "dt:wait"}, {"text": "🕵️ پیوستن به تیم", "callback_data": "dt:join"}],
        [{"text": "🏳️ تسلیم", "callback_data": "dt:give"}, {"text": "📊 کارنامه‌ی من", "callback_data": "dt:me"}],
    ]}


HOWTO = ("\n\n💬 همه‌چیز مثل دنیای واقعیه: هیچ مدرکی مفت نیست. روی هر پیام پرونده ریپلای کنید و هر کاری خواستید بکنید:\n"
         "«از مظنون ۲ بپرس دیشب ساعت ۱۱ کجا بوده» | «با شاهد ۱ صحبت کن» | «مدرک ۴ رو بذار جلوی مظنون ۳» | "
         "«اظهارات شاهد ۲ و مظنون ۵ رو مقایسه کن» | «نظریه: ...»\n"
         "🔒 بازرسی خونه‌ها، ریز تماس، حساب بانکی، دوربین‌ها، گوشی‌ها، DNA و بازداشت = مجوز قاضی (با دلیل محکم).\n"
         "⏳ هر کاری وقت می‌بره و پرونده مهلت داره. چند نفری بازی کنید و تخصص بگیرید (🕵️ پیوستن به تیم).")


def intro_text(d, s):
    v = d.get("victim") or {}
    lines = ["🔎 پرونده‌ی جدید: «" + d.get("title", "") + "»", "",
             "🗂 نوع: " + type_label(d.get("_ctype")) + " | " + d.get("crime", ""), "📍 مکان: " + d.get("place", ""), "🕰 زمان: " + d.get("when", ""),
             ("💀 قربانی: " if v.get("dead") else "🎯 قربانی/شاکی: ") + v.get("name", "") + (" (" + E.fa(v.get("age")) + " ساله، " + v.get("job", "") + ")" if v.get("age") else ""),
             "   " + v.get("condition", "")]
    ov = [x for x in d.get("other_victims") or [] if isinstance(x, dict) and x.get("name")]
    if ov:
        lines += ["🩸 قربانی‌های قبلی:"] + ["   • " + x.get("name", "") + " | " + x.get("when", "") + " | " + x.get("how", "") for x in ov]
    lines += ["", "📋 گزارش اولیه‌ی پلیس:", d.get("brief", ""), "",
             "👥 مظنون‌ها: " + "، ".join(E.fa(i + 1) + ". " + x.get("name", "") for i, x in enumerate(d.get("suspects", []))),
             "🗣 شاهدها: " + "، ".join(w.get("name", "") + " (" + w.get("who", "") + ")" for w in d.get("witnesses", [])),
             "📍 مکان‌ها: " + "، ".join(l.get("name", "") + ("" if l["access"] == "public" else " 🔒") for l in d.get("locations", []))]
    start = [ev_map(d)[x] for x in s["found"]]
    if start:
        lines += ["", "🧾 چیزی که پلیس از اول داره:"] + [ev_line(e, s) for e in start]
    lines += ["", "⏳ " + clock(s["clock"]) + " | مهلت: " + E.fa(DEADLINE_H) + " ساعت", "🎖 سرپرست: " +
              E.det_title(next(iter(s["team"].values()))["u"])]
    return "\n".join(lines) + HOWTO


def suspects_text(d, s):
    out = ["👥 پرونده‌ی مظنون‌ها", ""]
    for i, x in enumerate(d.get("suspects", [])):
        sid = x["id"]
        st = s["sus"].get(sid, {})
        tags = []
        if sid in s["arrested"]:
            tags.append("🚔 بازداشت")
        if st.get("cracked"):
            tags.append("💥 کم آورده")
        if st.get("lawyer_until", -1) > s["clock"]:
            tags.append("👨‍⚖️ با وکیل (تا " + clock(st["lawyer_until"]) + ")")
        if st.get("talked"):
            tags.append("😰 فشار " + E.fa(st.get("stress", 0)) + "/" + E.fa(LAWYER_LIMIT))
        out += [E.fa(i + 1) + ") [" + sid + "] " + x.get("name", "") + " | " + E.fa(x.get("age", "")) + " ساله، " + x.get("job", "") +
                ("  " + " ".join(tags) if tags else ""),
                "🔗 " + x.get("relation", ""), "💭 انگیزه‌ی محتمل: " + x.get("motive", ""),
                ("🗣 ادعای خودش: " + x.get("alibi", "") if st.get("talked") else "🗣 هنوز بازجویی نشده"),
                "🎭 " + x.get("personality", ""), ""]
    return "\n".join(out)


def witness_text(d, s):
    out = ["🗣 شاهدها", ""]
    for w in d.get("witnesses", []):
        got = "witness:" + w["id"] in s["sat"]
        out += ["👤 [" + w["id"] + "] " + w.get("name", "") + " (" + w.get("who", "") + ")",
                ("«" + w.get("statement", "") + "»" if got else "🔇 هنوز ازش اظهارات نگرفتید (ریپلای کنید: «با شاهد " +
                 E.fa(w["id"][1:]) + " صحبت کن»)"), ""]
    return "\n".join(out)


def evidence_text(d, s):
    em = ev_map(d)
    lst = [em[x] for x in s["found"] if x in em]
    out = ["🧾 مدارک کشف‌شده (" + E.fa(len(lst)) + ")", ""]
    out += [ev_line(e, s) + "\n   👤 کاشف: " + s["by"].get(e["id"], "-") for e in lst]
    out.append("\n❓ هنوز کلی چیز هست که پیدا نکردید. پلیس واقعی منتظر گزارش نمی‌مونه 😉")
    return "\n".join(out)


def timeline_text(d, s):
    known = set(s["found"]) | {x[8:] for x in s["sat"] if x.startswith("witness:")} | \
        {k for k, v in s["sus"].items() if v.get("talked")}
    out = ["🕒 خط زمانی (چیزی که تیم تا الان می‌دونه)", ""]
    for t in d.get("timeline", []):
        src = _id(t.get("source"))
        if src in ("POLICE", "") or src in known:
            out.append("⏱ " + E.fa(t.get("time", "")) + " | " + t.get("event", "") +
                       ("" if src in ("POLICE", "") else "  〔" + sname(d, src) + "〕"))
    hidden = len(d.get("timeline", [])) - (len(out) - 2)
    if hidden > 0:
        out.append("\n🔒 " + E.fa(hidden) + " بازه‌ی زمانی هنوز خالیه؛ با شاهدها، مدارک و بازجویی پرش کنید.")
    return "\n".join(out)


def status_text(d, s):
    out = ["🗂 وضعیت تحقیقات", "⏳ " + clock(s["clock"]) + " | مونده: " + E.fa(int(left_h(s))) + " ساعت",
           "⚖️ اعتبار پیش قاضی: " + E.fa(s["cred"]) + "/۱۰۰ | ❌ خطا پیش دادستان: " + E.fa(s["strikes"]) + "/" + E.fa(MAX_STRIKES),
           "🧾 مدرک کشف‌شده: " + E.fa(len(s["found"])), ""]
    if s["warrants"]:
        out.append("📜 مجوزهای صادرشده:")
        out += ["• " + WARRANTS[w.split(":")[0]][0] + " ← " + sname(d, w.split(":")[1]) for w in s["warrants"]]
        out.append("")
    if s["pending"]:
        out.append("📬 در انتظار نتیجه:")
        out += ["• " + p["label"] + " ← " + clock(p["at"]) for p in sorted(s["pending"], key=lambda x: x["at"])]
        out.append("")
    out.append("👮 تیم تحقیق:")
    for m in sorted(s["team"].values(), key=lambda x: -x.get("pts", 0)):
        r = ROLES.get(m.get("role") or "", ("🕵️ کارآگاه", ""))[0]
        out.append("• " + E.det_title(m["u"]) + " | " + r + " | سهم: " + E.fa(m.get("pts", 0)))
    return "\n".join(out)


def notebook_text(s):
    nb = s.get("notes") or []
    if not nb:
        return "📓 دفترچه هنوز خالیه. با بازجویی، بازرسی و مدارک پرش کنید."
    return "📓 دفترچه‌ی تیم\n\n" + "\n".join("• " + n for n in nb[-30:])


# ============================ شروع ============================

def type_menu(c, cid, user, edit_mid=None):
    rows, row = [], []
    for k, v in CASE_TYPES.items():
        ready = " ⚡" if _pool().get(k) else ""
        row.append({"text": v[0] + ready, "callback_data": "dt:ty:" + k})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "🎲 شانسی", "callback_data": "dt:ty:rnd"}])
    rows.append([{"text": "📊 کارنامه‌ی من", "callback_data": "dt:me"}, {"text": "🏅 کارآگاه‌های گروه", "callback_data": "dt:board"}])
    rows.append(E.BACK)
    txt = ("🕵️ " + E.det_title(user) + "، چه پرونده‌ای بیاد روی میزت؟\n\n"
           "همه‌شون سخت، چندلایه و با شواهد متناقضن؛ مثل پرونده‌های واقعی.\n⚡ = یه پرونده‌ی آماده داره و فوری میاد")
    return send(cid, txt, markup={"inline_keyboard": rows})


def start(c, cid, user, text=None):
    """منوی انتخاب نوع پرونده (اگه نوعش توی متن اومده بود، مستقیم همون)."""
    k = type_from_text(text) if text else None
    if k:
        return start_case(c, cid, user, k)
    return type_menu(c, cid, user)


def start_case(c, cid, user, ctype):
    if ctype == "rnd" or ctype not in CASE_TYPES:
        ready = [k for k in CASE_TYPES if _pool().get(k)]
        ctype = random.choice(ready or list(CASE_TYPES))
    lk = E.glock(cid, GAME)
    if not lk.acquire(blocking=False):
        return send(cid, "🕵️ " + E.det_title(user) + "، صبر کن؛ دارم یه پرونده می‌سازم.")
    try:
        old = E.get(c, GAME)
        label = type_label(ctype)
        title = ("🗂 پرونده‌ی قبلی بایگانی شد. " if old else "") + "🕵️ " + E.det_title(user) + "، یه پرونده‌ی " + label + " داره روی میزت میاد..."
        d = pool_take(ctype, E.history(c, "det"))
        pr = None
        if not d:
            pr = E.Progress(cid, title, title=title, stages=STAGES)
            try:
                d = build_case(c, pr, ctype)
            except Exception:
                import traceback
                traceback.print_exc()
                d = None
            if not d:
                return pr.done("😵 این بار نتونستم یه پرونده‌ی بی‌نقص بسازم (پرونده‌ی خراب بهتون نمیدم). دوباره بزنید.",
                               {"inline_keyboard": [[{"text": "🔁 دوباره", "callback_data": "dt:ty:" + ctype}], E.BACK]})
            pr.stage(5, "📂 دارم تیم تحقیق رو تشکیل میدم...", pct=97, cap=99)
        d["_ctype"] = ctype
        E.history(c, "det", d.get("title", "") + " | " + label + " | " + d.get("crime", "") + " | " + d.get("place", ""))
        s = {"v": VERSION, "case": d, "found": [], "by": {}, "sat": ["start"], "warrants": [], "pending": [], "arrested": [],
             "sus": {x["id"]: {"stress": 0} for x in d["suspects"]}, "clock": 0.0, "cred": 100, "strikes": 0,
             "notes": [], "log": [], "mids": [], "awaits": {}, "team": {}, "credits": []}
        member(s, user)
        reveal_new(s)
        if pr:
            pr.done()
        E.track(s, send_long(cid, intro_text(d, s), markup=markup(s)))
        E.put(c, GAME, s)
    finally:
        lk.release()
    pool_fill(ctype)   # پرونده‌ی بعدی همین نوع از الان پشت صحنه ساخته میشه


# ============================ کارنامه‌ی کارآگاه (فقط نمایش، امتیازی نیست) ============================

OUTCOMES = {"correct": "✅ درست", "wrong": "❌ غلط", "gave": "🏳️ تسلیم", "timeout": "⌛ مهلت تموم شد"}


def _stats():
    return sys_data().setdefault("det_stats", {})


def record(c, s, outcome):
    """نتیجه‌ی پرونده برای همه‌ی اعضای تیم ثبت میشه (برای همه‌ی گروه‌ها مشترکه، چون کارآگاه همون آدمه)."""
    ct = (s.get("case") or {}).get("_ctype") or "murder"
    with LOCK:
        st = _stats()
        for uid, mm in (s.get("team") or {}).items():
            r = st.setdefault(str(uid), {"name": mm.get("name", ""), "total": 0, "correct": 0, "wrong": 0, "gave": 0,
                                        "timeout": 0, "types": {}})
            r["name"] = mm.get("name") or r.get("name", "")
            r["total"] = r.get("total", 0) + 1
            r[outcome] = r.get(outcome, 0) + 1
            t = r.setdefault("types", {}).setdefault(ct, {"total": 0, "correct": 0})
            t["total"] += 1
            if outcome == "correct":
                t["correct"] += 1
            r["last"] = int(time.time())
        pl = c.setdefault("det_players", [])
        for uid in (s.get("team") or {}):
            if str(uid) not in pl:
                pl.append(str(uid))
    save_db()


def stats_text(user):
    r = _stats().get(str(user.get("id")))
    head = "📊 کارنامه‌ی " + E.det_title(user)
    if not r or not r.get("total"):
        return head + "\n\nهنوز هیچ پرونده‌ای نبستی. یه پرونده بردار ببینیم چند مرده حلاجی 😏"
    done = r.get("correct", 0) + r.get("wrong", 0) + r.get("timeout", 0)
    acc = int(round(100.0 * r.get("correct", 0) / done)) if done else 0
    lines = [head, "",
             "🗂 کل پرونده‌ها: " + E.fa(r.get("total", 0)),
             "✅ درست حل کرده: " + E.fa(r.get("correct", 0)),
             "❌ غلط: " + E.fa(r.get("wrong", 0)),
             "🏳️ تسلیم شده: " + E.fa(r.get("gave", 0)),
             "⌛ مهلتش تموم شده: " + E.fa(r.get("timeout", 0)),
             "🎯 دقت: " + E.fa(acc) + "٪"]
    ty = sorted((r.get("types") or {}).items(), key=lambda x: (-x[1].get("total", 0)))
    if ty:
        lines += ["", "📂 به تفکیک نوع:"]
        lines += ["• " + type_label(k) + ": " + E.fa(v.get("total", 0)) + " پرونده، " + E.fa(v.get("correct", 0)) + " درست" for k, v in ty]
    lines += ["", "(فقط آماره، امتیازی نداره)"]
    return "\n".join(lines)


def board_text(c):
    st = _stats()
    rows = [st[u] for u in c.get("det_players") or [] if u in st]
    if not rows:
        return "🏅 هنوز هیچ کارآگاهی توی این گروه پرونده‌ای نبسته."
    rows.sort(key=lambda r: (-r.get("correct", 0), r.get("wrong", 0), -r.get("total", 0)))
    out = ["🏅 کارآگاه‌های این گروه", ""]
    for i, r in enumerate(rows[:15]):
        out.append(E.fa(i + 1) + ". کارآگاه " + r.get("name", "") + " | 🗂 " + E.fa(r.get("total", 0)) + " | ✅ " +
                   E.fa(r.get("correct", 0)) + " | ❌ " + E.fa(r.get("wrong", 0)) + " | 🏳️ " + E.fa(r.get("gave", 0)) +
                   " | ⌛ " + E.fa(r.get("timeout", 0)))
    return "\n".join(out)


# ============================ بازجویی / کارهای آزاد ============================

GM_SYS = """تو «گتا» هستی، گرداننده‌ی یه بازی کارآگاهی خیلی سخت و واقع‌گرا. پرونده‌ی کامل (شامل حقیقت مخفی) و وضعیت تحقیقات پایین اومده.
یکی از کارآگاه‌های تیم یه پیام داده: ممکنه از مظنون بازجویی کنه، با شاهد حرف بزنه، مدرکی رو جلوی کسی بذاره، یه مدرک کشف‌شده رو دقیق‌تر
بررسی کنه، اظهارات رو مقایسه کنه، نظریه بده یا یه کار پلیسی بخواد.

قواعد خیلی مهم:
- فقط و فقط بر اساس همین پرونده. هیچ آدم، مدرک یا اتفاق جدیدی نساز. چیزی که ثبت نشده: «چنین چیزی توی پرونده نیست» یا مظنون «یادم نیست/نمی‌دونم».
- فقط به مدارکی که توی found هستن می‌تونی اشاره کنی. مدارک کشف‌نشده رو لو نده و حتی وجودشون رو هم نگو.
  اگه کارآگاه کاری خواست که مجوز یا آزمایشگاه یا بازرسی لازم داره (مثلا «گوشیش رو چک کن»، «خونه‌ش رو بگرد»)،
  توضیح بده که باید از دکمه‌ی «⚖️ درخواست مجوز» / «📍 مکان‌ها و بازرسی» / «🧪 آزمایشگاه» اقدام کنن. خودت نتیجه نده.
- مظنون با شخصیت خودش حرف بزنه، چیزی که توی knows هست رو فقط با سوال درست بگه، درباره‌ی lies دروغ بگه. وقتی مدرکی رو جلوش می‌ذارن
  که دروغش رو رو می‌کنه، دستپاچه بشه یا داستانش رو عوض کنه (ولی اعتراف کامل نکنه). مقصر هیچ‌وقت خودش اعتراف کامل نمی‌کنه.
- اگه مظنون بازداشته، فضای اتاق بازجویی؛ اگه نه، توی خونه/محل کارش.
- شاهدها همون statement رو میگن؛ hidden_detail رو فقط اگه دقیقا درباره‌ی همون موضوع بپرسن.
- حقیقت نهایی، id مقصر، meaning مدارک، تناقض‌ها و verdict نظریه‌ها رو مستقیم لو نده. اگه دو تا چیز کشف‌شده رو مقایسه کردن و واقعا
  تناقض دارن، می‌تونی بگی «این دو تا با هم نمی‌خونن» و جزئیاتش رو بگی.
- برای نظریه: بدون گفتن درست یا غلط بودن، بگو کدوم مدارک کشف‌شده باهاش می‌خونن یا نمی‌خونن و چی هنوز توضیح داده نشده.
- کارآگاه رو دقیقا «{title}» صدا بزن (همین اسم، بدون تغییر). اگه اسم کارآگاه دیگه‌ای از تیم رو آوردی هم با «کارآگاه + اسم» بگو.
- با log قبلی تناقض نداشته باش. فارسی، زنده، سینمایی ولی کوتاه (حداکثر ۹ خط).

خروجی فقط JSON:
{"target":"S2 یا W1 یا null (با کی حرف زد)","kind":"interrogate|interview|examine|compare|theory|procedure|other",
 "confronted":["E5"],"pressure":0,"reply":"متن جواب","note":"یه خط برای دفترچه (یا خالی)","hours":1}
- confronted: idِ مدارکِ کشف‌شده‌ای که کارآگاه صریحا جلوی target گذاشت (فقط اگه واقعا گذاشت).
- pressure: ۰ تا ۲؛ چقدر کارآگاه به مظنون فشار آورد/تهدید کرد."""


def _target_from_text(d, text):
    t = E.en(text)
    m = re.search(r"(?:مظنون|متهم)\s*(?:شماره\s*)?(\d+)", t)
    if m:
        i = int(m.group(1))
        if 1 <= i <= len(d["suspects"]):
            return d["suspects"][i - 1]["id"]
    m = re.search(r"شاهد\s*(?:شماره\s*)?(\d+)", t)
    if m:
        i = int(m.group(1))
        if 1 <= i <= len(d["witnesses"]):
            return d["witnesses"][i - 1]["id"]
    for x in d["suspects"] + d["witnesses"]:
        nm = (x.get("name") or "").split()
        if nm and len(nm[0]) > 2 and nm[0] in text:
            return x["id"]
    return None


def on_reply(c, m, user):
    cid = m["chat"]["id"]
    s = E.get(c, GAME)
    if not s or s.get("v") != VERSION:
        return send(cid, "این پرونده مال نسخه‌ی قدیمیه. یه پرونده‌ی جدید بسازید 🔎",
                    markup={"inline_keyboard": [[{"text": "🔎 پرونده‌ی جدید", "callback_data": "dt:new"}]]})
    text = (m.get("text") or "").strip()
    if not text:
        return
    rep_mid = str((m.get("reply_to_message") or {}).get("message_id"))
    lk = E.glock(cid, "det_act")
    if not lk.acquire(timeout=90):
        return send(cid, hdr(user) + "یه لحظه، یکی از همکارات داره یه کاری می‌کنه ⏳", reply_to=m.get("message_id"))
    try:
        s = E.get(c, GAME)
        if not s:
            return
        member(s, user)
        aw = s["awaits"].get(rep_mid)
        if aw:
            s["awaits"].pop(rep_mid, None)
            if aw["kind"] == "warrant":
                return judge_warrant(c, cid, m, user, s, aw["wtype"], aw["target"], text)
            if aw["kind"] == "report":
                return final_report(c, cid, m, user, s, text)
        return gm_turn(c, cid, m, user, s, text)
    finally:
        lk.release()


def gm_turn(c, cid, m, user, s, text):
    d = s["case"]
    em = ev_map(d)
    guess = _target_from_text(d, text)
    # مظنونی که وکیل گرفته حرف نمی‌زنه
    if guess and guess.startswith("S"):
        st = s["sus"].setdefault(guess, {"stress": 0})
        if st.get("lawyer_until", -1) > s["clock"]:
            return E.track(s, send(cid, hdr(user) + "👨‍⚖️ وکیل " + sname(d, guess) + ": «موکل من فعلا هیچ صحبتی نمی‌کنه. " +
                                   clock(st["lawyer_until"]) + " دوباره تشریف بیارید.»\n\n(می‌تونید با «⏩ صبر تا نتیجه» یا کارهای دیگه وقت رو جلو ببرید)",
                                   reply_to=m.get("message_id")))
    pub = {"found": s["found"], "found_evidence": [em[x] for x in s["found"] if x in em],
           "arrested": s["arrested"], "interviewed": [x[8:] for x in s["sat"] if x.startswith("witness:")],
           "suspect_state": s["sus"], "time": clock(s["clock"])}
    log = "\n".join(s["log"][-16:])
    with E.Typing(cid):
        out = E.ask_json(GM_SYS.replace("{title}", E.det_title(user)),
                         "پرونده:\n" + json.dumps(d, ensure_ascii=False) + "\n\nوضعیت تحقیقات:\n" + json.dumps(pub, ensure_ascii=False) +
                         "\n\nlog:\n" + (log or "-") + "\n\nپیام " + E.det_title(user) + ": " + text,
                         temp=0.5, max_tokens=2500, timeout=100)
    if not isinstance(out, dict) or not out.get("reply"):
        return send(cid, hdr(user) + "🕵️ ارتباط با بی‌سیم قطع شد، دوباره بگو.", reply_to=m.get("message_id"))
    tgt = _id(out.get("target")) or guess or ""
    extra = ""
    hours = 1.0
    try:
        hours = max(0.25, min(4, float(E.en(out.get("hours") or 1))))
    except Exception:
        pass
    if tgt.startswith("W") and any(w["id"] == tgt for w in d["witnesses"]):
        if "witness:" + tgt not in s["sat"]:
            s["sat"].append("witness:" + tgt)
            credit(s, user, 1, "اظهارات " + sname(d, tgt) + " رو گرفت")
            w = next(w for w in d["witnesses"] if w["id"] == tgt)
            extra += "\n\n📝 اظهارات رسمی " + w.get("name", "") + " ثبت شد:\n«" + w.get("statement", "") + "»"
    if tgt.startswith("S") and tgt in s["sus"]:
        st = s["sus"][tgt]
        if not st.get("talked"):
            st["talked"] = True
            sx = next(x for x in d["suspects"] if x["id"] == tgt)
            extra += "\n\n📝 ادعای رسمی " + sx.get("name", "") + " ثبت شد: «" + sx.get("alibi", "") + "»"
        try:
            pz = int(float(E.en(out.get("pressure") or 0)))
        except Exception:
            pz = 0
        st["stress"] = st.get("stress", 0) + max(0, min(2, pz))
        conf = [_id(x) for x in out.get("confronted") or [] if _id(x) in s["found"]]
        ck = next((k for k in d.get("cracks") or [] if k["suspect"] == tgt), None)
        if ck and not st.get("cracked") and set(conf) & set(ck.get("breaks_with") or []):
            st["cracked"] = True
            s["sat"].append("crack:" + tgt)
            credit(s, user, 4, sname(d, tgt) + " رو با مدرک گیر انداخت")
            extra += "\n\n💥 " + sname(d, tgt) + " کم آورد!\n«" + ck.get("admits", "") + "»"
            new = reveal_new(s, user)
            extra += found_text(new, s)
        limit = LAWYER_LIMIT + (2 if role_of(s, user) == "inter" else 0)
        if st["stress"] >= limit and not st.get("cracked"):
            st["lawyer_until"] = s["clock"] + 8
            st["stress"] = 1
            extra += "\n\n👨‍⚖️ " + sname(d, tgt) + " دیگه حرف نمی‌زنه و وکیل خواست. تا ۸ ساعت نمی‌تونید بازجوییش کنید."
    new = reveal_new(s, user)
    extra += found_text(new, s)
    if out.get("note"):
        s["notes"].append(E.short(out["note"], 220) + " (" + E.dname(user) + ")")
    s["log"] += [E.det_title(user) + ": " + text[:300], "گتا: " + str(out["reply"])[:600]]
    s["log"] = s["log"][-40:]
    cost(s, user, hours, "inter" if tgt.startswith("S") else None)
    res = send_long(cid, hdr(user) + str(out["reply"]) + extra + "\n\n⏳ " + clock(s["clock"]), reply_to=m.get("message_id"))
    E.track(s, res)
    process_pending(s, cid)
    if not check_deadline(c, cid, s):
        E.put(c, GAME, s)


# ============================ مجوزهای قضایی ============================

JUDGE_SYS = """تو «قاضی کشیک دادسرای جنایی» هستی؛ جدی، منطقی و سخت‌گیر، مثل یه بازپرس واقعی.
یه کارآگاه برای یه مجوز تحقیقاتی درخواست داده. فقط بر اساس «چیزی که تیم تا الان کشف کرده» تصمیم بگیر (حقیقت پرونده رو نمی‌دونی).
- اگه دلیلش مشخص، مستند به مدرک/اظهارات کشف‌شده و متناسب با شدت مجوزه => صادر کن.
- دلیل کلی («حس می‌کنم»، «مشکوکه»، «شاید») یا بی‌ربط => رد کن و بگو چی کم داره.
- مجوزهای سنگین (بازداشت، توقیف گوشی، بازرسی خونه) دلیل قوی‌تر می‌خوان. بازداشت فقط با «دلایل و قرائن کافی» از چند منبع.
- اعتبار تیم پیش تو: {cred}/۱۰۰. اگه پایینه سخت‌گیرتر باش. {legal}
- فارسی، رسمی، ۲ تا ۳ جمله. کارآگاه رو «{title}» صدا بزن.
خروجی فقط JSON: {"granted": true/false, "reason": "متن تصمیم"}"""


def warrant_targets(d, wtype):
    kinds = WARRANTS[wtype][1]
    out = []
    if "S" in kinds:
        out += [(x["id"], x.get("name", "")) for x in d["suspects"]]
    if "V" in kinds:
        out.append(("V", (d.get("victim") or {}).get("name", "قربانی") + " (قربانی)"))
    if "L" in kinds:
        out += [(l["id"], l.get("name", "")) for l in d["locations"] if wtype != "search" or l["access"] == "private"]
    return out


def judge_warrant(c, cid, m, user, s, wtype, target, text):
    d = s["case"]
    key = wtype + ":" + target
    label = WARRANTS[wtype][0] + " ← " + sname(d, target)
    if key in s["warrants"]:
        return send(cid, hdr(user) + "این مجوز رو قبلا گرفتید ✅", reply_to=m.get("message_id"))
    em = ev_map(d)
    known = {"found_evidence": [{k: em[x].get(k) for k in ("id", "name", "type", "description")} for x in s["found"] if x in em],
             "statements": [w.get("name", "") + ": " + w.get("statement", "") for w in d["witnesses"] if "witness:" + w["id"] in s["sat"]],
             "notes": s["notes"][-15:]}
    legal = "این کارآگاه رابط قضایی پرونده‌ست و درخواست‌هاش رو حرفه‌ای تنظیم می‌کنه؛ یه کم منعطف‌تر باش." if role_of(s, user) == "legal" else ""
    if len(text.replace(" ", "")) < 15:
        j = {"granted": False, "reason": "درخواست بدون دلیل مشخص قابل بررسی نیست. بنویسید بر اساس کدوم مدرک یا اظهارات این مجوز لازمه."}
    else:
        with E.Typing(cid):
            j = E.ask_json(JUDGE_SYS.replace("{cred}", E.fa(s["cred"])).replace("{legal}", legal).replace("{title}", E.det_title(user)),
                           "پرونده (اطلاعات عمومی): " + d.get("title", "") + " | " + d.get("crime", "") + " | قربانی: " + sname(d, "V") +
                           "\nمظنون‌ها: " + "، ".join(x["id"] + "=" + x.get("name", "") + " (" + x.get("relation", "") + ")" for x in d["suspects"]) +
                           "\n\nچیزی که تیم کشف کرده:\n" + json.dumps(known, ensure_ascii=False) +
                           "\n\nدرخواست: " + label + "\nدلیل کارآگاه: " + text, temp=0.2, max_tokens=600, timeout=60) or {}
    cost(s, user, 2, "legal")
    ok = _truthy(j.get("granted"))
    reason = str(j.get("reason") or ("صادر شد." if ok else "رد شد."))
    if not ok:
        s["cred"] = max(0, s["cred"] - 8)
        res = send(cid, hdr(user) + "⚖️ قاضی کشیک: ❌ درخواست " + label + " رد شد.\n«" + reason + "»\n\n📉 اعتبار تیم: " +
                   E.fa(s["cred"]) + "/۱۰۰ | ⏳ " + clock(s["clock"]), reply_to=m.get("message_id"))
        E.track(s, res)
        process_pending(s, cid)
        if not check_deadline(c, cid, s):
            E.put(c, GAME, s)
        return
    s["warrants"].append(key)
    s["cred"] = min(100, s["cred"] + 2)
    credit(s, user, 1, "مجوز " + label + " رو گرفت")
    txt = hdr(user) + "⚖️ قاضی کشیک: ✅ " + label + " صادر شد.\n«" + reason + "»"
    if wtype == "arrest":
        if target not in s["arrested"]:
            s["arrested"].append(target)
        txt += "\n\n🚔 " + sname(d, target) + " بازداشت شد و الان توی اتاق بازجوییه. حالا می‌تونید «📝 گزارش به دادستان» بدید."
    elif wtype == "search":
        txt += "\n\n🏠 حالا از «📍 مکان‌ها و بازرسی» برید سراغ " + sname(d, target) + "."
    else:
        hours = WARRANTS[wtype][2] * (0.6 if WARRANTS[wtype][3] and role_of(s, user) == WARRANTS[wtype][3] else 1)
        s["pending"].append({"at": s["clock"] + hours, "token": key, "label": label, "uid": str(user.get("id"))})
        txt += "\n\n📬 نتیجه حدود " + E.fa(int(math.ceil(hours))) + " ساعت دیگه می‌رسه (" + clock(s["clock"] + hours) + ")."
    E.track(s, send(cid, txt + "\n⏳ " + clock(s["clock"]), reply_to=m.get("message_id")))
    process_pending(s, cid)
    if not check_deadline(c, cid, s):
        E.put(c, GAME, s)


def ask_warrant(c, cid, user, s, wtype, target):
    d = s["case"]
    label = WARRANTS[wtype][0] + " ← " + sname(d, target)
    if wtype == "autopsy":
        # کالبدشکافی توی مرگ مشکوک روال قانونیه
        return judge_auto(c, cid, user, s, wtype, target, "مرگ مشکوک؛ طبق روال، جسد به پزشکی قانونی ارجاع میشه.")
    res = send(cid, hdr(user) + "📝 درخواست: " + label + "\n\nروی همین پیام ریپلای کن و دلیل قانونی بیار: بر اساس کدوم مدرک (با شماره)"
                                 " یا کدوم اظهارات، این مجوز لازمه؟ قاضی با «حس می‌کنم» حکم نمیده 😏")
    mid = E.track(s, res)
    if mid:
        s["awaits"][str(mid)] = {"kind": "warrant", "wtype": wtype, "target": target, "uid": str(user.get("id"))}
    E.put(c, GAME, s)


def judge_auto(c, cid, user, s, wtype, target, why):
    d = s["case"]
    key = wtype + ":" + target
    if key in s["warrants"]:
        return E.track(s, send(cid, hdr(user) + "قبلا انجام شده ✅"))
    s["warrants"].append(key)
    hours = WARRANTS[wtype][2] * (0.6 if role_of(s, user) == WARRANTS[wtype][3] else 1)
    cost(s, user, 1)
    s["pending"].append({"at": s["clock"] + hours, "token": key, "label": WARRANTS[wtype][0], "uid": str(user.get("id"))})
    E.track(s, send(cid, hdr(user) + "🩺 " + why + "\n📬 نتیجه حدود " + E.fa(int(math.ceil(hours))) + " ساعت دیگه (" +
                    clock(s["clock"] + hours) + ")"))
    process_pending(s, cid)
    E.put(c, GAME, s)


# ============================ بازرسی و آزمایشگاه ============================

def do_search(c, cid, user, s, lid):
    d = s["case"]
    loc = next((l for l in d["locations"] if l["id"] == lid), None)
    if not loc:
        return
    if loc["access"] == "private" and "search:" + lid not in s["warrants"]:
        return E.track(s, send(cid, hdr(user) + "🔒 " + loc.get("name", "") + " ملک خصوصیه" +
                               (" (" + sname(d, loc["owner"]) + ")" if loc.get("owner") else "") +
                               ". بدون حکم بازرسی هر چی پیدا کنید توی دادگاه قابل استناد نیست.\n⚖️ اول از قاضی «حکم بازرسی» بگیرید.",
                               markup={"inline_keyboard": [[{"text": "⚖️ درخواست حکم بازرسی", "callback_data": "dt:wg:search:" + lid}]]}))
    again = ("search:" + lid) in s["sat"]
    cost(s, user, 1 if again else 2.5, "csi")
    for t in ("search:" + lid, "visit:" + lid):
        if t not in s["sat"]:
            s["sat"].append(t)
    new = reveal_new(s, user)
    txt = hdr(user) + "🔍 بازرسی " + loc.get("name", "") + "\n" + loc.get("desc", "")
    if new:
        txt += found_text(new, s, "🧤 چیزهایی که پیدا شد")
        credit(s, user, 0, "بازرسی " + loc.get("name", ""))
    else:
        txt += "\n\n" + ("این بار چیز تازه‌ای پیدا نشد." if again else "چیز به‌دردبخوری پیدا نشد.")
    rest = [e for e in d["evidence"] if e["id"] not in s["found"] and
            any(r in ("search:" + lid, "visit:" + lid) for r in e["requires"])]
    if rest:
        txt += "\n\n🤔 حس می‌کنی این‌جا هنوز یه چیزی هست... ولی فعلا نمی‌دونی دنبال چی باید بگردی."
    E.track(s, send_long(cid, txt + "\n\n⏳ " + clock(s["clock"])))
    process_pending(s, cid)
    if not check_deadline(c, cid, s):
        E.put(c, GAME, s)


def do_lab(c, cid, user, s, eid):
    d = s["case"]
    e = ev_map(d).get(eid)
    if not e or eid not in s["found"] or not e.get("lab_kind"):
        return
    tokn = "lab:" + eid
    if tokn in s["sat"] or any(p["token"] == tokn for p in s["pending"]):
        return E.track(s, send(cid, hdr(user) + "این نمونه قبلا رفته آزمایشگاه."))
    hours = e.get("lab_hours", 12) * (0.6 if role_of(s, user) == "csi" else 1)
    cost(s, user, 0.5)
    s["pending"].append({"at": s["clock"] + hours, "token": tokn, "label": "🧪 نتیجه‌ی " + e["lab_kind"] + " روی «" + e.get("name", "") + "»",
                         "uid": str(user.get("id"))})
    # نتیجه‌ی آزمایشی که به نمونه‌ی مظنون نیاز داره ولی هنوز نمونه نگرفتید
    need = [r for x in d["evidence"] if tokn in x["requires"] for r in x["requires"] if r.startswith("sample:") and r not in s["sat"]]
    tip = "\n💡 آزمایشگاه: برای تطبیق، نمونه‌ی مظنون‌ها هم لازمه (مجوز «🧬 اخذ نمونه»)." if need else ""
    E.track(s, send(cid, hdr(user) + "🧪 «" + e.get("name", "") + "» رفت آزمایشگاه (" + e["lab_kind"] + ").\n📬 جواب حدود " +
                    E.fa(int(math.ceil(hours))) + " ساعت دیگه: " + clock(s["clock"] + hours) + tip))
    process_pending(s, cid)
    E.put(c, GAME, s)


# ============================ گزارش نهایی ============================

PROSEC_SYS = """تو «دادستان» هستی. تیم کارآگاه‌ها گزارش نهایی پرونده رو داده. حقیقت پرونده رو داری.
گزارش رو با حقیقت مقایسه کن. خروجی فقط JSON:
{"accused":"id مظنونی که متهم کردن یا null","motive":0-100,"method":0-100,"timeline":0-100,
 "cited":["idِ مدارکی که توی گزارش به‌عنوان دلیل آوردن"],"accomplice":"id همدستی که گفتن یا null",
 "comment":"۲ جمله‌ی رسمی درباره‌ی کیفیت گزارش، بدون لو دادن حقیقت اگه غلط بود"}"""


def final_report(c, cid, m, user, s, text):
    d = s["case"]
    sol = d["solution"]
    with E.Typing(cid):
        j = E.ask_json(PROSEC_SYS, "حقیقت:\n" + json.dumps(sol, ensure_ascii=False) + "\nمظنون‌ها: " +
                       json.dumps([{k: x.get(k) for k in ("id", "name")} for x in d["suspects"]], ensure_ascii=False) +
                       "\nمدارک: " + json.dumps([{k: e.get(k) for k in ("id", "name")} for e in d["evidence"]], ensure_ascii=False) +
                       "\n\nگزارش " + E.det_title(user) + ":\n" + text, temp=0.1, max_tokens=800, timeout=80) or {}
    acc = _id(j.get("accused"))

    def num(k):
        try:
            return max(0, min(100, int(float(E.en(str(j.get(k) or 0)).replace("%", "")))))
        except Exception:
            return 0
    keys = key_ids(d)
    cited = {_id(x) for x in j.get("cited") or []}
    proven = [k for k in keys if k in s["found"] and (k in cited or len(cited) == 0)]
    need = max(2, int(math.ceil(len(keys) * 0.6)))
    score = int(num("motive") * 0.35 + num("method") * 0.4 + num("timeline") * 0.25)
    head = (hdr(user) + "📝 گزارش نهایی به دادستان رسید.\n🧑‍⚖️ دادستان: «" + str(j.get("comment") or "") + "»\n" +
            "📊 انگیزه " + E.fa(num("motive")) + " | روش " + E.fa(num("method")) + " | خط زمانی " + E.fa(num("timeline")) +
            " | مدرک کلیدی محکم: " + E.fa(len(proven)) + "/" + E.fa(len(keys)))
    if acc == sol["culprit"] and acc in s["arrested"] and len(proven) >= need and score >= 50:
        bonus = 10 + (5 if s["strikes"] == 0 else 0) + int(left_h(s) // 24) * 2
        credit(s, user, bonus, "گزارش نهایی و محکومیت")
        for mm in s["team"].values():
            mm["pts"] = mm.get("pts", 0) + 5
        if sol.get("accomplice") and _id(j.get("accomplice")) == sol["accomplice"]:
            credit(s, user, 5, "همدست رو هم گرفت")
        return reveal(c, cid, user, True, head)
    s["strikes"] += 1
    if acc != sol["culprit"]:
        why = "❌ دادگاه متهم رو تبرئه کرد. شواهد علیه " + sname(d, acc) + " کافی نبود... شاید اصلا آدم اشتباهی رو گرفتید."
        if acc in s["arrested"]:
            s["arrested"].remove(acc)
        s["cred"] = max(0, s["cred"] - 25)
    elif acc not in s["arrested"]:
        why = "❌ متهم اصلا بازداشت نشده! اول قرار بازداشت بگیرید."
    else:
        why = "⚠️ دادستان: «متهم شاید درست باشه، ولی با این مدارک توی دادگاه تبرئه میشه.» برید مدرک محکم‌تر پیدا کنید."
    cost(s, user, 12)
    if s["strikes"] >= MAX_STRIKES + 1 or (s["strikes"] >= MAX_STRIKES and acc != sol["culprit"]):
        return reveal(c, cid, user, False, head + "\n\n" + why + "\n\n🗂 پرونده از تیمتون گرفته شد.")
    E.track(s, send(cid, head + "\n\n" + why + "\n\n❌ خطا: " + E.fa(s["strikes"]) + "/" + E.fa(MAX_STRIKES) + " | ⏳ " + clock(s["clock"]),
                    reply_to=m.get("message_id"), markup=markup(s)))
    process_pending(s, cid)
    if not check_deadline(c, cid, s):
        E.put(c, GAME, s)


def reveal(c, cid, user, correct, head, outcome=None):
    s = E.get(c, GAME)
    if not s:
        return
    try:
        record(c, s, outcome or ("correct" if correct is True else "wrong" if correct is False else "gave"))
    except Exception as e:
        print("det stats error:", e)
    d = s["case"]
    sol = d.get("solution") or {}
    em = ev_map(d)
    # امتیاز تیم توی جدول امتیاز گروه
    for mm in s.get("team", {}).values():
        if mm.get("pts"):
            try:
                G.add_points(c, mm["u"], mm["pts"] if correct else max(1, mm["pts"] // 3))
            except Exception as e:
                print("det points error:", e)
    lines = [head, ""] if head else []
    if correct is True:
        lines.append("✅ محکومیت! " + E.det_title(user) + " و تیمش پرونده رو بستن 🏆")
    elif correct is False:
        lines.append("❌ پرونده بسته شد... حقیقت این بود:")
    lines += ["", "━━━━━━ 🔓 حقیقت پرونده «" + d.get("title", "") + "» ━━━━━━", "",
              "🧑‍⚖️ مقصر: " + sname(d, sol.get("culprit")) + (" | همدست: " + sname(d, sol["accomplice"]) if sol.get("accomplice") else ""),
              "🎯 انگیزه: " + sol.get("motive", ""), "🛠 روش: " + sol.get("method", ""),
              ("🌀 پیچش پرونده: " + sol["twist"] if sol.get("twist") else ""), "", "📖 چی شد: " + sol.get("summary", ""), "",
              "🕒 ترتیب واقعی اتفاق‌ها:"]
    lines += ["⏱ " + E.fa(t.get("time", "")) + " | " + t.get("event", "") for t in sol.get("true_timeline", [])]
    lines += ["", "🔑 مدارک کلیدی:"]
    for k in sol.get("key_evidence", []):
        e = em.get(k.get("ref")) or {}
        got = "✅" if k.get("ref") in s["found"] else "❌ پیدا نکردید"
        how = "، ".join(_req_label(d, r) for r in e.get("requires", []))
        lines.append("• " + got + " " + e.get("name", k.get("ref", "")) + ": " + k.get("why", "") + ("\n   🔓 راهش: " + how if how else ""))
    lines += ["", "🪤 سرنخ‌های گمراه‌کننده:"]
    lines += ["• " + sname(d, r.get("ref")) + " (به " + sname(d, r.get("points_to")) + " اشاره داشت): " + r.get("why_misleading", "")
              for r in d.get("red_herrings", [])]
    if d.get("false_alibi"):
        lines += ["", "🎭 آلیبای جعلی:"]
        lines += ["• " + sname(d, x.get("ref")) + ": " + x.get("seems", "") + " (رد شد با: " + sname(d, x.get("debunked_by")) + ")"
                  for x in d["false_alibi"]]
    lines += ["", "⚡ تناقض‌ها:"]
    lines += ["• " + " ↔ ".join(sname(d, x) for x in t.get("between", [])) + ": " + t.get("detail", "") for t in d.get("contradictions", [])]
    lines += ["", "🧭 مسیر حل:"] + [E.fa(i + 1) + ". " + st for i, st in enumerate(sol.get("how_to_solve", []))]
    lines += ["", "📊 آمار: " + E.fa(len(s["found"])) + " از " + E.fa(len(d["evidence"])) + " مدرک | " + clock(s["clock"]),
              "", "👮 تیم:"]
    lines += ["• " + E.det_title(mm["u"]) + ": " + E.fa(mm.get("pts", 0)) + " امتیاز" for mm in
              sorted(s.get("team", {}).values(), key=lambda x: -x.get("pts", 0))]
    E.drop(c, GAME)
    send_long(cid, "\n".join(x for x in lines if x is not None),
              markup={"inline_keyboard": [[{"text": "🔎 پرونده‌ی جدید", "callback_data": "dt:new"},
                                           {"text": "📊 کارنامه‌ی من", "callback_data": "dt:me"}], E.BACK]})


def _req_label(d, r):
    k, ref = tok(r)
    return {"start": "از اول", "search": "بازرسی " + sname(d, ref), "visit": "رفتن به " + sname(d, ref),
            "cctv": "دوربین‌های " + sname(d, ref), "phone": "ریز تماس " + sname(d, ref), "bank": "حساب بانکی " + sname(d, ref),
            "device": "گوشی/لپ‌تاپ " + sname(d, ref), "records": "استعلام اسناد " + sname(d, ref), "sample": "نمونه‌ی DNA " + sname(d, ref), "autopsy": "کالبدشکافی",
            "lab": "آزمایشگاه روی " + sname(d, ref), "crack": "گیر انداختن " + sname(d, ref),
            "witness": "اظهارات " + sname(d, ref), "ev": "بعد از " + sname(d, ref)}.get(k, r)


# ============================ دکمه‌ها ============================

def on_callback(c, cid, mid, user, data, cb_id):
    act = data[3:]
    if act == "new":
        answer_cb(cb_id)
        return type_menu(c, cid, user)
    if act.startswith("ty:"):
        answer_cb(cb_id, "🕵️ پرونده‌ی جدید...")
        return start_case(c, cid, user, act[3:])
    if act == "me":
        answer_cb(cb_id)
        return send(cid, stats_text(user))
    if act == "board":
        answer_cb(cb_id)
        return send(cid, board_text(c))
    s = E.get(c, GAME)
    if not s:
        return answer_cb(cb_id, "پرونده‌ی فعالی نیست؛ یکی جدید بساز 🔎", True)
    if s.get("v") != VERSION:
        answer_cb(cb_id)
        E.drop(c, GAME)
        return send(cid, "🗂 این پرونده مال نسخه‌ی قدیمی بود و بایگانی شد. یه پرونده‌ی جدید و خیلی سخت‌تر بسازید 😈",
                    markup={"inline_keyboard": [[{"text": "🔎 پرونده‌ی جدید", "callback_data": "dt:new"}]]})
    lk = E.glock(cid, "det_act")
    if not lk.acquire(timeout=60):
        return answer_cb(cb_id, "⏳ یه لحظه، یکی از همکارات داره کار می‌کنه")
    try:
        s = E.get(c, GAME)
        if not s:
            return answer_cb(cb_id, "پرونده بسته شده", True)
        return _cb(c, cid, mid, user, act, cb_id, s)
    finally:
        lk.release()


def _cb(c, cid, mid, user, act, cb_id, s):
    d = s["case"]
    member(s, user)
    res = None
    if act == "brief":
        answer_cb(cb_id)
        res = send_long(cid, intro_text(d, s), markup=markup(s))
    elif act == "sus":
        answer_cb(cb_id)
        res = send_long(cid, suspects_text(d, s))
    elif act == "ev":
        answer_cb(cb_id)
        res = send_long(cid, evidence_text(d, s))
    elif act == "wit":
        answer_cb(cb_id)
        res = send_long(cid, witness_text(d, s))
    elif act == "tl":
        answer_cb(cb_id)
        res = send_long(cid, timeline_text(d, s))
    elif act == "nb":
        answer_cb(cb_id)
        res = send_long(cid, notebook_text(s))
    elif act == "st":
        answer_cb(cb_id)
        res = send_long(cid, status_text(d, s))
    elif act == "join":
        answer_cb(cb_id, "به تیم خوش اومدی 🕵️")
        rows = [[{"text": v[0] + " | " + v[1], "callback_data": "dt:role:" + k}] for k, v in ROLES.items() if k != "lead"]
        res = send(cid, "🕵️ " + E.det_title(user) + " به تیم تحقیق پیوست!\nتخصصت رو انتخاب کن (هر کدوم یه مزیت واقعی دارن):",
                   markup={"inline_keyboard": rows})
    elif act.startswith("role:"):
        r = act[5:]
        if r in ROLES and r != "lead":
            mm = member(s, user)
            if mm.get("role") == "lead":
                answer_cb(cb_id, "تو سرپرست پرونده‌ای؛ سرپرست همه‌کاره‌ست 😎", True)
            else:
                mm["role"] = r
                answer_cb(cb_id, "✅ " + ROLES[r][0])
                res = send(cid, "🕵️ " + E.det_title(user) + " شد " + ROLES[r][0] + " (" + ROLES[r][1] + ")")
    elif act == "loc":
        answer_cb(cb_id)
        rows = []
        for l in d["locations"]:
            lock = "" if l["access"] == "public" or "search:" + l["id"] in s["warrants"] else " 🔒"
            done = " ✔️" if "search:" + l["id"] in s["sat"] else ""
            rows.append([{"text": "📍 " + E.short(l.get("name", ""), 34) + lock + done, "callback_data": "dt:sr:" + l["id"]}])
        res = send(cid, "📍 کجا رو بگردیم؟ (🔒 = حکم بازرسی لازمه | ✔️ = قبلا گشتید)", markup={"inline_keyboard": rows})
    elif act.startswith("sr:"):
        answer_cb(cb_id, "🔍 دارم میرم...")
        return do_search(c, cid, user, s, act[3:])
    elif act == "w":
        answer_cb(cb_id)
        rows = [[{"text": v[0], "callback_data": "dt:wt:" + k}] for k, v in WARRANTS.items()
                if not (k == "autopsy" and not d["victim"].get("dead"))]
        res = send(cid, "⚖️ چه مجوزی از قاضی می‌خوای؟\n(هر درخواست ۲ ساعت وقت می‌گیره؛ درخواست بی‌دلیل اعتبار تیم رو میاره پایین)",
                   markup={"inline_keyboard": rows})
    elif act.startswith("wt:"):
        wt = act[3:]
        if wt not in WARRANTS:
            return answer_cb(cb_id)
        answer_cb(cb_id)
        tg = warrant_targets(d, wt)
        if not tg:
            res = send(cid, "برای این مجوز هدفی وجود نداره.")
        else:
            rows = [[{"text": ("✅ " if wt + ":" + t in s["warrants"] else "") + E.short(n, 38), "callback_data": "dt:wg:" + wt + ":" + t}]
                    for t, n in tg]
            res = send(cid, WARRANTS[wt][0] + " برای کی/کجا؟", markup={"inline_keyboard": rows})
    elif act.startswith("wg:"):
        parts = act.split(":")
        if len(parts) == 3 and parts[1] in WARRANTS:
            answer_cb(cb_id)
            return ask_warrant(c, cid, user, s, parts[1], parts[2])
        return answer_cb(cb_id)
    elif act == "lab":
        answer_cb(cb_id)
        em = ev_map(d)
        cand = [em[x] for x in s["found"] if x in em and em[x].get("lab_kind") and "lab:" + x not in s["sat"]
                and not any(p["token"] == "lab:" + x for p in s["pending"])]
        if not cand:
            res = send(cid, "🧪 فعلا نمونه‌ای ندارید که قابل آزمایش باشه (یا همه رفتن آزمایشگاه). اول برید صحنه‌ها رو بگردید.")
        else:
            rows = [[{"text": "🧪 " + E.short(e.get("name", ""), 30) + " | " + E.short(e["lab_kind"], 14), "callback_data": "dt:lb:" + e["id"]}]
                    for e in cand[:12]]
            res = send(cid, "🧪 کدوم نمونه بره آزمایشگاه؟", markup={"inline_keyboard": rows})
    elif act.startswith("lb:"):
        answer_cb(cb_id, "🧪 فرستادم")
        return do_lab(c, cid, user, s, act[3:])
    elif act == "wait":
        if not s["pending"]:
            return answer_cb(cb_id, "منتظر هیچ نتیجه‌ای نیستید.", True)
        answer_cb(cb_id, "⏩ ...")
        nxt = min(p["at"] for p in s["pending"])
        s["clock"] = max(s["clock"], nxt)
        res = send(cid, "⏩ تیم منتظر موند تا " + clock(s["clock"]) + " ☕")
        E.track(s, res)
        res = None
        process_pending(s, cid)
        if check_deadline(c, cid, s):
            return
    elif act == "arr":
        answer_cb(cb_id)
        rows = [[{"text": ("🚔 " if x["id"] in s["arrested"] else "🎯 ") + x.get("name", ""), "callback_data": "dt:wg:arrest:" + x["id"]}]
                for x in d["suspects"]]
        res = send(cid, "🚔 کی رو بازداشت کنیم؟ (قاضی باید با «دلایل و قرائن کافی» قرار بازداشت صادر کنه)", markup={"inline_keyboard": rows})
    elif act == "rep":
        answer_cb(cb_id)
        if not s["arrested"]:
            res = send(cid, "📝 اول باید یه نفر رو بازداشت کنید (🚔 بازداشت). دادستان روی هوا کیفرخواست نمی‌نویسه.")
        else:
            res = send(cid, hdr(user) + "📝 روی همین پیام ریپلای کن و گزارش نهایی رو کامل بنویس:\n"
                                        "۱) مقصر کیه (و همدست اگه هست) ۲) انگیزه ۳) روش ۴) ترتیب اتفاق‌ها ۵) شماره‌ی مدارکی که ثابتش می‌کنن\n"
                                        "⚠️ گزارش ضعیف = تبرئه‌ی متهم + ۱۲ ساعت تأخیر. فقط " + E.fa(MAX_STRIKES) + " بار فرصت اشتباه دارید.")
            mm = E.track(s, res)
            if mm:
                s["awaits"][str(mm)] = {"kind": "report", "uid": str(user.get("id"))}
            res = None
    elif act == "give":
        answer_cb(cb_id)
        res = send(cid, "🏳️ مطمئنید؟ حقیقت رو بگم پرونده بسته میشه.", markup={"inline_keyboard": [
            [{"text": "آره، بگو", "callback_data": "dt:giveok"}, {"text": "نه هنوز", "callback_data": "dt:st"}]]})
    elif act == "giveok":
        answer_cb(cb_id)
        return reveal(c, cid, None, None, "🏳️ تیم تسلیم شد. این شما و این حقیقت:", outcome="gave")
    else:
        answer_cb(cb_id)
    if res:
        E.track(s, res)
    E.put(c, GAME, s)
