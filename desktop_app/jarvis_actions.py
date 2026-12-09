# -*- coding: utf-8 -*-
"""Clean Windows Desktop Action Executor, Process Closer & Strict Offline Command Engine for Geta Assistant."""

import csv
import datetime
import io
import json
import os
import re
import subprocess
import sys
import time
import webbrowser
from difflib import SequenceMatcher

from api_client import _load_market_cache
from config import get_app_data_dir, load_config, save_config
from sys_tools import (
    SystemMetricsReader,
    cancel_shutdown,
    clean_windows_temp,
    run_quick_action,
    schedule_shutdown,
    win_clipboard_get,
    win_clipboard_set,
)

# Common English + Persian phonetic aliases -> executable / URI / launcher hint
BUILTIN_APP_ALIASES = {
    "chrome": ("chrome.exe", "google chrome", "کروم", "گوگل کروم", "مرورگر"),
    "msedge": ("msedge.exe", "edge", "اج", "مایکروسافت اج"),
    "firefox": ("firefox.exe", "فایرفاکس"),
    "code": ("code.exe", "vscode", "vs code", "وی اس کد", "کد"),
    "notepad": ("notepad.exe", "نوت پد", "نوت‌پد", "یادداشت", "دفترچه یادداشت"),
    "calc": ("calc.exe", "calculator", "ماشین حساب"),
    "explorer": ("explorer.exe", "file explorer", "فایل اکسپلورر", "مای کامپیوتر", "کامپیوتر"),
    "wt": ("wt.exe", "terminal", "windows terminal", "ترمینال"),
    "powershell": ("powershell.exe", "پاورشل"),
    "cmd": ("cmd.exe", "command prompt", "خط فرمان"),
    "ms-settings:": ("ms-settings:", "settings", "تنظیمات ویندوز"),
    "taskmgr": ("taskmgr.exe", "task manager", "تسک منیجر", "مدیریت وظایف"),
    "mspaint": ("mspaint.exe", "paint", "پینت", "نقاشی"),
    "snippingtool": ("snippingtool.exe", "snip", "اسکرین شات"),
    "control": ("control.exe", "control panel", "کنترل پنل"),
    "telegram": ("telegram.exe", "telegram desktop", "تلگرام", "تلگرامو", "تلگرامم", "تله گرام"),
    "discord": ("discord.exe", "دیسکورد"),
    "spotify": ("spotify.exe", "اسپاتیفای"),
    "steam": ("steam.exe", "استیم"),
    "bale": ("bale", "بله"),
    "vlc": ("vlc.exe", "vlc", "وی ال سی", "پلیر"),
    "winword": ("winword.exe", "word", "ورد"),
    "excel": ("excel.exe", "اکسل"),
}

_CLOSE_PROCESS_MAP = {
    "chrome": ("chrome.exe",),
    "msedge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "code": ("Code.exe",),
    "notepad": ("notepad.exe",),
    "calc": ("CalculatorApp.exe", "calc.exe"),
    "wt": ("WindowsTerminal.exe", "wt.exe"),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "cmd": ("cmd.exe",),
    "ms-settings:": ("SystemSettings.exe",),
    "taskmgr": ("Taskmgr.exe",),
    "mspaint": ("mspaint.exe",),
    "snippingtool": ("SnippingTool.exe", "ScreenSketch.exe"),
    "telegram": ("Telegram.exe", "AyuGram.exe", "Unigram.exe"),
    "discord": ("Discord.exe",),
    "spotify": ("Spotify.exe",),
    "steam": ("steam.exe",),
    "bale": ("Bale.exe",),
    "vlc": ("vlc.exe",),
    "winword": ("WINWORD.EXE",),
    "excel": ("EXCEL.EXE",),
}

_APP_INDEX_CACHE: dict[str, str] = {}

PERSIAN_APP_TRANSLIT = {
    "فتوشاپ": "photoshop",
    "پریمیر": "premiere",
    "افتر افکت": "after effects",
    "افترافکت": "after effects",
    "الستریتور": "illustrator",
    "ایلاستریتور": "illustrator",
    "اکروبات": "acrobat",
    "آکروبات": "acrobat",
    "بلندر": "blender",
    "انی دسک": "anydesk",
    "انیدسک": "anydesk",
    "ویتوری": "v2rayn",
    "وی تو ری": "v2rayn",
    "واتساپ": "whatsapp",
    "واتس اپ": "whatsapp",
    "اینستاگرام": "instagram",
    "کانتر": "counter-strike",
    "استیم": "steam",
    "دیسکورد": "discord",
    "اسپاتیفای": "spotify",
    "او بی اس": "obs",
    "کپ کات": "capcut",
    "پاورپوینت": "powerpnt",
    "پاور پوینت": "powerpnt",
    "ورد": "winword",
    "وورد": "winword",
    "مایکروسافت ورد": "winword",
    "اکسل": "excel",
    "نوت پد": "notepad",
    "نوتپد": "notepad",
    "پایتون": "python",
    "آنتی گراویتی": "antigravity",
    "آرموری کریت": "armoury crate",
    "مدیا انکودر": "media encoder",
    "کروم": "chrome",
    "تلگرام": "telegram",
    "فایرفاکس": "firefox",
    "وی اس کد": "code",
}


def _normalize_persian(s: str) -> str:
    txt = (s or "").replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    txt = re.sub(r"[؟?!.،,\"'`()\[\]{}]+", " ", txt)
    return re.sub(r"\s+", " ", txt).strip().lower()


def _transliterate_app_query(q: str) -> list[str]:
    norm = _normalize_persian(q)
    cands = [norm]
    if norm in PERSIAN_APP_TRANSLIT:
        cands.append(PERSIAN_APP_TRANSLIT[norm])
    for fa_k, en_v in PERSIAN_APP_TRANSLIT.items():
        if fa_k in norm and en_v not in cands:
            cands.append(en_v)
    return [c for c in cands if c]


def _scan_start_apps_uwp() -> dict[str, str]:
    out: dict[str, str] = {}
    if sys.platform != "win32":
        return out
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
             "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", errors="ignore",
            timeout=3.5, startupinfo=si, creationflags=0x08000000,
        )
        raw = (r.stdout or "").strip()
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            for it in (data if isinstance(data, list) else []):
                nm = str(it.get("Name") or "").strip()
                aid = str(it.get("AppID") or "").strip()
                if nm and aid and "uninstall" not in nm.lower():
                    out.setdefault(nm.lower(), f"shell:AppsFolder\\{aid}")
    except Exception:
        pass
    return out


def discover_windows_apps(force: bool = False) -> dict[str, str]:
    """Scan Start Menu, Desktop, Registry App Paths, LocalAppData Programs, Studio launchers, and StartApps."""
    global _APP_INDEX_CACHE
    if _APP_INDEX_CACHE and not force:
        return dict(_APP_INDEX_CACHE)

    found: dict[str, str] = {}
    if sys.platform == "win32":
        scan_dirs = [
            os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
            os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
            os.path.join(os.path.expanduser("~"), "Desktop"),
        ]
        for root_dir in scan_dirs:
            if not root_dir or not os.path.isdir(root_dir):
                continue
            try:
                for cur, _, files in os.walk(root_dir):
                    for fn in files:
                        low = fn.lower()
                        if low.endswith((".lnk", ".url", ".exe")):
                            stem = os.path.splitext(fn)[0].strip()
                            if stem and "uninstall" not in stem.lower():
                                found.setdefault(stem.lower(), os.path.join(cur, fn))
            except Exception:
                pass

        # Scan %LOCALAPPDATA%\Programs up to 2 levels deep for user-installed desktop apps
        loc_prog = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")
        if loc_prog and os.path.isdir(loc_prog):
            try:
                for sub in os.listdir(loc_prog):
                    sp = os.path.join(loc_prog, sub)
                    if os.path.isdir(sp):
                        for fn in os.listdir(sp):
                            if fn.lower().endswith(".exe") and "uninstall" not in fn.lower() and "update" not in fn.lower():
                                stem = os.path.splitext(fn)[0].strip().lower()
                                found.setdefault(stem, os.path.join(sp, fn))
                                found.setdefault(sub.strip().lower(), os.path.join(sp, fn))
            except Exception:
                pass

        try:
            import winreg

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as key:
                        idx = 0
                        while True:
                            try:
                                sub_name = winreg.EnumKey(key, idx)
                                idx += 1
                                with winreg.OpenKey(key, sub_name) as sk:
                                    val, _ = winreg.QueryValueEx(sk, None)
                                    if val:
                                        clean = str(val).strip().strip('"')
                                        found.setdefault(os.path.splitext(sub_name)[0].lower(), clean)
                            except OSError:
                                break
                except OSError:
                    pass
        except Exception:
            pass

    cfg = load_config()
    for item in cfg.get("launchers") or []:
        nm = (item.get("name") or "").strip().lower()
        tg = (item.get("target") or "").strip()
        if nm and tg:
            found[nm] = tg

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        direct_candidates = {
            "telegram": [
                os.path.join(appdata, r"Telegram Desktop\Telegram.exe"),
                os.path.join(localappdata, r"Telegram Desktop\Telegram.exe"),
                os.path.join(appdata, r"AyuGram Desktop\AyuGram.exe"),
            ],
            "spotify": [os.path.join(appdata, r"Spotify\Spotify.exe")],
            "discord": [os.path.join(localappdata, r"Discord\Update.exe")],
            "code": [os.path.join(localappdata, r"Programs\Microsoft VS Code\Code.exe")],
        }
        for cname, paths in direct_candidates.items():
            for p_exe in paths:
                if p_exe and os.path.isfile(p_exe):
                    found.setdefault(cname, p_exe)
                    break

        for u_name, u_cmd in _scan_start_apps_uwp().items():
            found.setdefault(u_name, u_cmd)

    _APP_INDEX_CACHE = found
    return dict(found)


def list_app_names(limit: int = 160) -> list[str]:
    apps = discover_windows_apps()
    names = sorted({k.title() for k in apps.keys() if len(k) > 1 and not k.startswith("=")})
    priority = [
        "Chrome", "Edge", "Firefox", "Telegram", "Discord", "Spotify", "Steam",
        "VLC", "WhatsApp", "Bale", "VS Code", "Code", "Notepad", "Calculator",
        "Explorer", "Settings", "Terminal", "Task Manager", "Word", "Excel",
        "PowerPoint", "Photoshop", "Premiere Pro", "Blender", "AnyDesk", "v2rayN", "OBS Studio",
    ]
    base: list[str] = []
    seen = set()
    core_builtin = {"chrome", "edge", "notepad", "calculator", "explorer", "settings", "terminal", "task manager", "vs code"}
    junk_words = ("verifier", "manual", "help", "readme", "documentation", "release notes", "uninstall")
    for p in priority:
        pl = p.lower()
        if pl in core_builtin or pl in apps or any(pl in k for k in apps):
            if pl not in seen:
                base.append(p)
                seen.add(pl)
    for n in names:
        nl = n.lower()
        if nl not in seen and not any(jw in nl for jw in junk_words):
            base.append(n)
            seen.add(nl)
        if len(base) >= limit:
            break
    return base


def _send_vk(vk_code: int, times: int = 1) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        KEYEVENTF_KEYUP = 0x0002
        u32 = ctypes.windll.user32
        for _ in range(max(1, times)):
            u32.keybd_event(vk_code, 0, 0, 0)
            u32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def _launch_app_target(target: str) -> None:
    if str(target).startswith("shell:"):
        subprocess.Popen(["explorer.exe", target], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        os.startfile(target)


def open_windows_app(query: str) -> tuple[bool, str]:
    q_raw = (query or "").strip().lower()
    if not q_raw:
        return False, "No app specified"

    queries = _transliterate_app_query(q_raw)

    for target, kws in BUILTIN_APP_ALIASES.items():
        for qc in queries:
            if qc == target or any(k == qc or (len(k) >= 3 and k in qc) for k in kws):
                if target.startswith("ms-"):
                    try:
                        os.startfile(target)
                        return True, f"Opened {query}"
                    except Exception:
                        pass
                apps = discover_windows_apps()
                stem = os.path.splitext(target)[0].lower()
                for k_app, path_app in apps.items():
                    if k_app == stem or stem in k_app:
                        try:
                            _launch_app_target(path_app)
                            return True, f"Opened {k_app.title()}"
                        except Exception:
                            pass
                try:
                    subprocess.Popen(target, shell=True)
                    return True, f"Opened {target}"
                except Exception as e:
                    return False, str(e)

    apps = discover_windows_apps()
    best_key, best_score = "", 0.0
    for qc in queries:
        q_toks = set(re.findall(r"[a-z0-9\u0600-\u06ff]+", qc))
        for name in apps:
            if qc == name:
                best_key, best_score = name, 1.0
                break
            if qc in name or name in qc:
                sc = 0.89 + min(0.10, len(qc) / max(1, len(name)) * 0.10)
            else:
                n_toks = set(re.findall(r"[a-z0-9\u0600-\u06ff]+", name))
                overlap = len(q_toks & n_toks) / max(1, len(q_toks)) if q_toks else 0.0
                sc = max(overlap * 0.90, SequenceMatcher(None, qc, name).ratio())
            if sc > best_score:
                best_key, best_score = name, sc
        if best_score >= 0.99:
            break

    if best_key and best_score >= 0.56:
        target = apps[best_key]
        try:
            _launch_app_target(target)
            return True, f"Opened {best_key.title()}"
        except Exception:
            try:
                subprocess.Popen(target, shell=True)
                return True, f"Opened {best_key.title()}"
            except Exception as e:
                return False, str(e)

    if "." in q_raw and " " not in q_raw:
        try:
            webbrowser.open("https://" + q_raw if not q_raw.startswith("http") else q_raw)
            return True, f"Opened {q_raw}"
        except Exception:
            pass

    return False, f"App '{query}' not found"


def _list_running_processes() -> list[str]:
    if sys.platform != "win32":
        return []
    try:
        res = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=0x08000000,
        )
        names: list[str] = []
        seen = set()
        for row in csv.reader(io.StringIO(res.stdout)):
            if row and row[0]:
                nm = row[0].strip()
                low = nm.lower()
                if nm and low not in seen:
                    seen.add(low)
                    names.append(nm)
        return names
    except Exception:
        return []


def close_windows_app(query: str) -> tuple[bool, str]:
    """Close a running Windows application cleanly by alias, Persian name, or process name."""
    if sys.platform != "win32":
        return False, "Only supported on Windows"
    q_raw = (query or "").strip().lower()
    if not q_raw:
        return False, "No app specified to close"
    queries = _transliterate_app_query(q_raw)

    candidates: list[str] = []
    for key, kws in BUILTIN_APP_ALIASES.items():
        if any(qc == key or any(k == qc or (len(k) >= 3 and k in qc) for k in kws) for qc in queries):
            candidates.extend(_CLOSE_PROCESS_MAP.get(key, ()))
            if key.endswith(".exe"):
                candidates.append(key)

    running = _list_running_processes()
    running_low = {r.lower(): r for r in running}

    killed: list[str] = []
    tried = set()
    for cand in candidates:
        low = cand.lower()
        if low in tried:
            continue
        tried.add(low)
        real_name = running_low.get(low, cand)
        r = subprocess.run(
            ["taskkill", "/IM", real_name, "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=0x08000000,
        )
        if r.returncode == 0:
            killed.append(real_name)

    if killed:
        return True, f"Closed {', '.join(killed)}"

    protected = {"explorer.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "dwm.exe", "svchost.exe", "system", "geta.exe"}
    best_proc, best_sc = "", 0.0
    for qc in queries:
        q_clean = re.sub(r"\.exe$", "", qc).strip()
        for proc in running:
            plow = proc.lower()
            if plow in protected:
                continue
            stem = os.path.splitext(plow)[0]
            if q_clean == stem or (len(q_clean) >= 3 and q_clean in stem):
                sc = 0.92 if q_clean == stem else 0.85
            else:
                sc = SequenceMatcher(None, q_clean, stem).ratio()
            if sc > best_sc:
                best_sc, best_proc = sc, proc

    if best_proc and best_sc >= 0.62:
        r = subprocess.run(
            ["taskkill", "/IM", best_proc, "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=0x08000000,
        )
        if r.returncode == 0:
            return True, f"Closed {best_proc}"

    return False, f"'{query}' is not currently running"


DANGEROUS_QUICK_ACTIONS = {"shutdown_now", "restart_now", "hibernate", "sleep", "empty_recycle_bin"}


def get_file_commands_path() -> str:
    return os.path.join(get_app_data_dir(), "custom_file_commands.json")


def load_file_commands() -> list[dict]:
    p = get_file_commands_path()
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
        out = []
        for it in (raw if isinstance(raw, list) else []):
            if isinstance(it, dict) and it.get("phrase") and it.get("path"):
                out.append({
                    "id": str(it.get("id") or f"fc_{len(out)}"),
                    "phrase": str(it["phrase"]).strip(),
                    "path": str(it["path"]).strip(),
                    "created_at": float(it.get("created_at") or 0.0),
                })
        return out
    except Exception:
        return []


def save_file_commands(items: list[dict]) -> None:
    p = get_file_commands_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def add_file_command(phrase: str, file_path: str) -> tuple[bool, str, dict | None]:
    ph = (phrase or "").strip()
    fp = (file_path or "").strip()
    if not ph:
        return False, "عبارت دستور را بنویسید.", None
    if not fp or not os.path.exists(fp):
        return False, "فایل انتخاب‌شده وجود ندارد.", None
    items = load_file_commands()
    item = {
        "id": f"fc_{int(time.time() * 1000)}",
        "phrase": ph[:80],
        "path": fp,
        "created_at": time.time(),
    }
    items.append(item)
    save_file_commands(items)
    return True, "ذخیره شد.", item


def delete_file_command(cmd_id: str) -> bool:
    items = load_file_commands()
    nxt = [it for it in items if it.get("id") != cmd_id]
    if len(nxt) == len(items):
        return False
    save_file_commands(nxt)
    return True


def match_custom_file_command(text: str) -> dict | None:
    """Match user text/transcript against custom Command -> File mappings."""
    q_raw = _normalize_persian(text)
    if not q_raw:
        return None
    q_clean = re.sub(r"^(?:هی گتا|گتا|hey geta|geta|میگم|لطفا|لطفاً|میشه|بی زحمت|برام)\s+", "", q_raw).strip() or q_raw
    q_stripped = re.sub(r"\s+(?:رو|را)?\s*(?:باز کن|بازش کن|اجرا کن|بیار بالا)$", "", q_clean).strip() or q_clean
    items = load_file_commands()
    if not items:
        return None

    best_item = None
    best_sc = 0.0
    for it in items:
        ph = _normalize_persian(it.get("phrase", ""))
        if not ph:
            continue
        if q_clean == ph or q_stripped == ph:
            best_item, best_sc = it, 1.0
            break
        if len(ph) >= 3 and (ph in q_clean or ph in q_stripped):
            sc = 0.94
        else:
            sc = max(
                SequenceMatcher(None, q_clean, ph).ratio(),
                SequenceMatcher(None, q_stripped, ph).ratio(),
            )
        if sc > best_sc:
            best_sc, best_item = sc, it

    if best_item and best_sc >= 0.78:
        fname = os.path.basename(best_item["path"]) or best_item["path"]
        is_fa = bool(re.search(r"[\u0600-\u06FF]", text or best_item["phrase"]))
        return {
            "reply": f"چشم محمدصدرا، «{fname}» رو برات باز کردم." if is_fa else f"Opening {fname}.",
            "actions": [{"cmd": "open_file", "path": best_item["path"], "label": best_item["phrase"]}],
        }
    return None


def _find_editor_hwnd(target: str) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    tgt = (target or "active").lower()
    want_cls = {"notepad": "Notepad", "word": "OpusApp"}.get(tgt, "")
    if not want_cls:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)

    u32 = ctypes.windll.user32
    found: list[int] = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        if u32.IsWindowVisible(hwnd):
            cls_buf = ctypes.create_unicode_buffer(128)
            u32.GetClassNameW(hwnd, cls_buf, 128)
            if cls_buf.value == want_cls:
                found.append(int(hwnd))
                return False
        return True

    u32.EnumWindows(EnumProc(_cb), 0)
    return found[0] if found else 0


def _focus_hwnd(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    SW_RESTORE = 9
    try:
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, SW_RESTORE)
        fg = u32.GetForegroundWindow()
        cur_tid = k32.GetCurrentThreadId()
        fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = u32.GetWindowThreadProcessId(hwnd, None)
        if fg_tid and fg_tid != cur_tid:
            u32.AttachThreadInput(fg_tid, cur_tid, True)
        if tgt_tid and tgt_tid != cur_tid:
            u32.AttachThreadInput(tgt_tid, cur_tid, True)
        u32.BringWindowToTop(hwnd)
        u32.SetForegroundWindow(hwnd)
        if fg_tid and fg_tid != cur_tid:
            u32.AttachThreadInput(fg_tid, cur_tid, False)
        if tgt_tid and tgt_tid != cur_tid:
            u32.AttachThreadInput(tgt_tid, cur_tid, False)
        return True
    except Exception:
        return False


def dictate_to_editor(target: str, text: str, auto_open: bool = True) -> tuple[bool, str]:
    """Focus Word or Notepad (opening if needed) and paste Persian/English Unicode text reliably."""
    if sys.platform != "win32":
        return False, "Only supported on Windows"
    tgt = (target or "notepad").strip().lower()
    if tgt in ("winword", "وورد", "ورد"):
        tgt = "word"
    elif tgt in ("نوت‌پد", "نوت پد", "نوتپد", "یادداشت"):
        tgt = "notepad"

    hwnd = _find_editor_hwnd(tgt)
    launched_new = False
    if not hwnd and auto_open and tgt in ("notepad", "word"):
        launched_new = True
        open_windows_app("notepad" if tgt == "notepad" else "word")
        deadline = time.monotonic() + 4.5
        while time.monotonic() < deadline:
            time.sleep(0.18)
            hwnd = _find_editor_hwnd(tgt)
            if hwnd:
                time.sleep(0.35 if tgt == "notepad" else 0.75)
                break

    if not hwnd and tgt in ("notepad", "word"):
        return False, f"Could not focus {tgt.title()}"

    if hwnd:
        _focus_hwnd(hwnd)
        time.sleep(0.08 if not launched_new else 0.15)

    clean_t = (text or "").strip()
    if not clean_t:
        return True, f"Focused {tgt.title()}"

    import ctypes
    u32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    VK_RETURN = 0x0D
    VK_V = 0x56

    if clean_t in ("__ENTER__", "خط بعد", "خط بعدی", "اینتر"):
        u32.keybd_event(VK_RETURN, 0, 0, 0)
        u32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
        return True, f"New line in {tgt.title()}"

    prev_clip = win_clipboard_get()
    win_clipboard_set(text)
    time.sleep(0.03)
    u32.keybd_event(VK_CONTROL, 0, 0, 0)
    u32.keybd_event(VK_V, 0, 0, 0)
    u32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
    u32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.07)
    if prev_clip:
        try:
            win_clipboard_set(prev_clip)
        except Exception:
            pass
    return True, f"Wrote to {tgt.title()}"


def split_safe_and_dangerous_actions(actions: list) -> tuple[list, list]:
    """Separate safe actions from destructive power/bin commands that require user confirmation."""
    safe: list = []
    dangerous: list = []
    for act in (actions or [])[:8]:
        if not isinstance(act, dict):
            continue
        cmd = (act.get("cmd") or "").strip().lower()
        ak = (act.get("action") or "").strip().lower()
        if cmd == "quick_action" and ak in DANGEROUS_QUICK_ACTIONS:
            dangerous.append(act)
        else:
            safe.append(act)
    return safe, dangerous


def execute_assistant_actions(actions: list, host_callbacks: dict | None = None, allow_dangerous: bool = False) -> list[str]:
    """Execute structured Geta Assistant desktop actions; blocks destructive power actions unless explicitly confirmed."""
    if not isinstance(actions, list):
        return []
    cbs = host_callbacks or {}
    logs: list[str] = []

    for act in actions[:8]:
        if not isinstance(act, dict):
            continue
        cmd = (act.get("cmd") or "").strip().lower()

        if cmd == "open_app":
            ok, msg = open_windows_app(act.get("app") or act.get("target") or "")
            logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "close_app":
            ok, msg = close_windows_app(act.get("app") or act.get("target") or "")
            logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "open_url":
            url = (act.get("url") or "").strip()
            if url and not url.startswith(("http://", "https://")):
                url = "https://" + url
            if url:
                webbrowser.open(url)
                logs.append(f"✓ Opened {url}")

        elif cmd == "quick_action":
            ak = (act.get("action") or "").strip()
            if ak.lower() in DANGEROUS_QUICK_ACTIONS and not allow_dangerous:
                logs.append(f"⚠ در انتظار تایید: {ak}")
                continue
            if ak == "clean_temp":
                res = clean_windows_temp()
                logs.append(f"✓ Cleaned {res.get('removed_files', 0)} temp items ({res.get('freed_mb', 0)} MB)")
            else:
                ok, msg = run_quick_action(ak)
                logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "volume":
            va = (act.get("action") or "up").strip().lower()
            if va == "up":
                _send_vk(0xAF, 4)
                logs.append("✓ Volume Up")
            elif va == "down":
                _send_vk(0xAE, 4)
                logs.append("✓ Volume Down")
            elif va == "mute":
                _send_vk(0xAD, 1)
                logs.append("✓ Toggled Mute")

        elif cmd == "media":
            ma = (act.get("action") or "play_pause").strip().lower()
            if ma == "play_pause":
                _send_vk(0xB3, 1)
                logs.append("✓ Play / Pause")
            elif ma == "next":
                _send_vk(0xB0, 1)
                logs.append("✓ Next Track")
            elif ma == "prev":
                _send_vk(0xB1, 1)
                logs.append("✓ Previous Track")

        elif cmd == "widget":
            cfg = load_config()
            w = cfg.setdefault("widgets", {})
            target = (act.get("target") or "all").lower()
            if "enabled" in act:
                en = bool(act["enabled"])
                if target in ("clock", "all"):
                    w["clock_enabled"] = en
                if target in ("market", "all"):
                    w["market_enabled"] = en
                if target in ("sysmon", "all"):
                    w["sysmon_enabled"] = en
            if act.get("theme"):
                th = str(act["theme"]).strip()
                if target in ("clock", "all"):
                    w["clock_theme"] = th
                if target in ("market", "all"):
                    w["market_theme"] = th
            if act.get("style"):
                w["clock_style"] = str(act["style"]).strip()
            save_config(cfg)
            if "reload_config" in cbs:
                cbs["reload_config"]()
            logs.append(f"✓ Updated {target} widget")

        elif cmd == "wallpaper":
            act_wp = (act.get("action") or "shuffle").lower()
            if act_wp == "shuffle" and "shuffle_wallpaper" in cbs:
                cbs["shuffle_wallpaper"]()
                logs.append("✓ Shuffled wallpaper")
            elif "apply_wallpaper" in cbs:
                cbs["apply_wallpaper"]()
                logs.append("✓ Applied scheduled wallpaper")

        elif cmd == "shutdown_timer":
            mins = int(act.get("minutes") or 30)
            ok, msg = schedule_shutdown(mins)
            logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "cancel_shutdown":
            ok, msg = cancel_shutdown()
            logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "focus_timer":
            mins = int(act.get("minutes") or 25)
            if "open_studio" in cbs:
                cbs["open_studio"]("power")
            logs.append(f"✓ Focus timer ({mins}m) ready in Studio")

        elif cmd == "open_studio":
            tab = (act.get("tab") or "widgets").strip()
            if "open_studio" in cbs:
                cbs["open_studio"](tab)
            logs.append(f"✓ Opened Desktop Studio ({tab})")

        elif cmd == "open_geta":
            if "open_geta" in cbs:
                cbs["open_geta"]()
            logs.append("✓ Opened Geta AI")

        elif cmd == "note":
            txt = (act.get("text") or "").strip()
            if txt:
                cfg = load_config()
                notes = list(cfg.get("notes") or [])
                notes.insert(0, txt)
                cfg["notes"] = notes[:50]
                save_config(cfg)
                logs.append("✓ Saved to Desktop Notes")

        elif cmd == "clipboard":
            txt = (act.get("text") or "").strip()
            if txt:
                win_clipboard_set(txt)
                logs.append("✓ Copied to Clipboard")

        elif cmd == "open_file":
            fp = (act.get("path") or act.get("file") or "").strip()
            if fp and os.path.exists(fp):
                try:
                    os.startfile(fp)
                    logs.append(f"✓ Opened {os.path.basename(fp)}")
                except Exception as e:
                    logs.append(f"✕ {e}")
            else:
                logs.append("✕ File not found")

        elif cmd == "dictate_text":
            tgt = (act.get("target") or "notepad").strip()
            txt = act.get("text") or ""
            ok, msg = dictate_to_editor(tgt, txt, auto_open=True)
            logs.append(("✓ " if ok else "✕ ") + msg)

        elif cmd == "dictate_connect":
            tgt = (act.get("target") or "notepad").strip().lower()
            ok, msg = dictate_to_editor(tgt, "", auto_open=True)
            if "set_dictation_target" in cbs:
                cbs["set_dictation_target"](tgt)
            logs.append(("✓ " if ok else "✕ ") + f"Connected to {tgt.title()} (Dictation ON)")

        elif cmd == "dictate_disconnect":
            if "set_dictation_target" in cbs:
                cbs["set_dictation_target"]("")
            logs.append("✓ Dictation Stopped")

    return logs


# Backwards-compatible alias
execute_jarvis_actions = execute_assistant_actions

OFFLINE_VOICE_PRESETS = [
    {"key": "open_app", "en": "Open Custom App...", "fa": "باز کردن برنامه دلخواه..."},
    {"key": "close_app", "en": "Close Custom App...", "fa": "بستن برنامه دلخواه..."},
    {"key": "open_chrome", "en": "Open Chrome", "fa": "باز کردن گوگل کروم"},
    {"key": "close_chrome", "en": "Close Chrome", "fa": "بستن گوگل کروم"},
    {"key": "sleep", "en": "Sleep Windows", "fa": "اسلیپ (خواب) ویندوز"},
    {"key": "shutdown_now", "en": "Shut Down Windows", "fa": "خاموش کردن ویندوز"},
    {"key": "lock", "en": "Lock PC", "fa": "قفل کردن ویندوز"},
    {"key": "restart_now", "en": "Restart Windows", "fa": "ری‌استارت ویندوز"},
    {"key": "cancel_shutdown", "en": "Cancel Shutdown", "fa": "لغو خاموشی"},
    {"key": "volume_up", "en": "Volume Up", "fa": "زیاد کردن صدا"},
    {"key": "volume_down", "en": "Volume Down", "fa": "کم کردن صدا"},
    {"key": "mute", "en": "Mute / Unmute", "fa": "بی‌صدا کردن"},
    {"key": "open_explorer", "en": "Open File Explorer", "fa": "باز کردن مای کامپیوتر"},
    {"key": "open_notepad", "en": "Open Notepad", "fa": "باز کردن نوت‌پد"},
    {"key": "open_calc", "en": "Open Calculator", "fa": "باز کردن ماشین حساب"},
    {"key": "open_studio", "en": "Open Desktop Studio", "fa": "باز کردن دسکتاپ استودیو"},
    {"key": "open_geta", "en": "Open Geta AI Chat", "fa": "باز کردن چت گتا"},
    {"key": "shuffle_wp", "en": "Shuffle Wallpaper", "fa": "تغییر والپیپر"},
    {"key": "sys_stats", "en": "System CPU & RAM", "fa": "گزارش CPU و رم"},
]


def build_preset_result(preset_key: str, param: str = "", is_fa: bool = True) -> dict | None:
    k = (preset_key or "").strip().lower()
    p = (param or "").strip()
    if k == "open_app" and p:
        return {"reply": f"چشم محمدصدرا، {p} رو باز کردم." if is_fa else f"Opening {p}.", "actions": [{"cmd": "open_app", "app": p}]}
    if k == "close_app" and p:
        return {"reply": f"چشم محمدصدرا، {p} رو بستم." if is_fa else f"Closing {p}.", "actions": [{"cmd": "close_app", "app": p}]}
    if k == "open_file" and p:
        fname = os.path.basename(p) or p
        return {"reply": f"چشم محمدصدرا، فایل «{fname}» رو باز کردم." if is_fa else f"Opening {fname}.", "actions": [{"cmd": "open_file", "path": p}]}
    mapping = {
        "open_chrome": ("چشم، کروم رو باز کردم.", "Opening Chrome.", [{"cmd": "open_app", "app": "chrome"}]),
        "close_chrome": ("گوگل کروم بسته شد.", "Closing Chrome.", [{"cmd": "close_app", "app": "chrome"}]),
        "open_explorer": ("فایل اکسپلورر باز شد.", "Opening File Explorer.", [{"cmd": "open_app", "app": "explorer"}]),
        "open_notepad": ("نوت‌پد باز شد.", "Opening Notepad.", [{"cmd": "open_app", "app": "notepad"}]),
        "open_calc": ("ماشین حساب باز شد.", "Opening Calculator.", [{"cmd": "open_app", "app": "calc"}]),
        "sleep": ("ویندوز به حالت Sleep می‌رود.", "Putting Windows to sleep.", [{"cmd": "quick_action", "action": "sleep"}]),
        "shutdown_now": ("ویندوز تا ۵ ثانیه دیگر خاموش می‌شود.", "Shutting down Windows in 5 seconds.", [{"cmd": "quick_action", "action": "shutdown_now"}]),
        "restart_now": ("ویندوز تا ۵ ثانیه دیگر ری‌استارت می‌شود.", "Restarting Windows in 5 seconds.", [{"cmd": "quick_action", "action": "restart_now"}]),
        "cancel_shutdown": ("تایمر خاموشی لغو شد.", "Shutdown cancelled.", [{"cmd": "cancel_shutdown"}]),
        "lock": ("سیستم قفل شد.", "PC locked.", [{"cmd": "quick_action", "action": "lock"}]),
        "volume_up": ("صدا زیاد شد.", "Volume turned up.", [{"cmd": "volume", "action": "up"}]),
        "volume_down": ("صدا کم شد.", "Volume turned down.", [{"cmd": "volume", "action": "down"}]),
        "mute": ("وضعیت صدا تغییر کرد.", "Toggled mute.", [{"cmd": "volume", "action": "mute"}]),
        "open_studio": ("دسکتاپ استودیو باز شد.", "Opening Desktop Studio.", [{"cmd": "open_studio", "tab": "widgets"}]),
        "open_geta": ("چت گتا باز شد.", "Opening Geta AI.", [{"cmd": "open_geta"}]),
        "shuffle_wp": ("والپیپر تغییر کرد.", "Wallpaper shuffled.", [{"cmd": "wallpaper", "action": "shuffle"}]),
    }
    if k in mapping:
        r_fa, r_en, acts = mapping[k]
        return {"reply": r_fa if is_fa else r_en, "actions": acts}
    if k == "sys_stats":
        m = SystemMetricsReader().sample()
        return {
            "reply": (
                f"پردازنده {m['cpu_pct']}٪ و رم {m['ram_used_gb']} از {m['ram_total_gb']} گیگ در حال استفاده‌ست."
                if is_fa else f"CPU {m['cpu_pct']}%, RAM {m['ram_used_gb']}/{m['ram_total_gb']} GB."
            ),
            "actions": [],
        }
    return None


def _strip_polite_prefix(raw: str) -> str:
    s = re.sub(r"[؟?!.،,]+$", "", (raw or "").strip())
    for _ in range(3):
        s = re.sub(r"^(?:هی\s*گتا|گتا|hey\s+geta|geta|لطفا|لطفاً|میشه|بی\s*زحمت|برام|برو|من)\s+", "", s.strip(), flags=re.I)
    s = re.sub(r"^(?:برنامه|نرم‌?افزار|اپ|پنجره)\s+", "", s.strip())
    s = re.sub(r"\s+(?:رو|را|برام|لطفا|لطفاً)$", "", s.strip())
    return s.strip()


def parse_offline_command(text: str, lang: str = "fa", strict_action_only: bool = False) -> dict | None:
    """
    Strict intent parser without false-positive substring traps.
    - Checks user's Custom File Commands first (runs BOTH online & offline).
    - Handles Word/Notepad live dictation connections & one-shot writing.
    """
    custom_file_hit = match_custom_file_command(text)
    if custom_file_hit is not None:
        return custom_file_hit

    t = re.sub(r"[؟?!.،]+$", "", (text or "").strip()).strip()
    if not t:
        return None
    t_clean = re.sub(r"^(?:هی\s*گتا|گتا|hey\s+geta|hi\s+geta|ok\s+geta|میگم)[,،:!\s]*", "", t, flags=re.I).strip() or t
    t_clean = re.sub(r"^(?:لطفاً|لطفا|میشه|بی\s*زحمت)\s+", "", t_clean, flags=re.I).strip() or t_clean
    tl = t_clean.lower().strip()
    is_fa = bool(re.search(r"[\u0600-\u06FF]", t_clean)) or lang == "fa"

    # 0) Word / Notepad Dictation Connection & One-Shot Writing (checked BEFORE max-word guard so long dictated sentences work!)
    if re.search(r"^(?:تایپ(?:\s+صوتی)?\s+(?:تموم\s+شد|رو\s+قطع\s+کن|متوقف|بسه)|توقف\s+تایپ|از\s+(?:ورد|وورد|نوت\s*پد|نوت‌پد)\s+قطع\s+شو|stop\s+dictation|disconnect\s+(?:word|notepad))$", tl):
        return {"reply": "تایپ زنده قطع شد." if is_fa else "Dictation stopped.", "actions": [{"cmd": "dictate_disconnect"}]}

    m_conn_fa = re.search(r"(?:به\s+(ورد|وورد|word|نوت\s*پد|نوت‌پد|نوتپد|notepad)\s*(?:وصل\s*شو|متصل\s*شو|وصل\s*کن)|(?:حالت\s+)?تایپ(?:\s+صوتی)?\s+(?:توی|در|داخل)\s+(ورد|وورد|word|نوت\s*پد|نوت‌پد|نوتپد|notepad)|^(?:connect\s+to|dictate\s+(?:in|to))\s+(word|notepad))", tl)
    if m_conn_fa:
        raw_t = next(g for g in m_conn_fa.groups() if g)
        tgt = "word" if raw_t in ("word", "ورد", "وورد") else "notepad"
        lbl = "Word" if tgt == "word" else "Notepad"
        return {
            "reply": f"به {lbl} وصل شدم محمدصدرا! الان هرچی بگی مستقیم تایپ می‌کنم (وقتی تموم شد بگو «تایپ تموم شد»)." if is_fa else f"Connected to {lbl}. Speak naturally and I'll type it for you!",
            "actions": [{"cmd": "dictate_connect", "target": tgt}],
        }

    m_write_target = re.match(r"^(?:توی|در|داخل|تو)\s+(ورد|وورد|word|نوت\s*پد|نوت‌پد|نوتپد|notepad)\s+بنویس[:\s]+(.+)$", t_clean, flags=re.I)
    if m_write_target:
        raw_t, body = m_write_target.group(1).lower(), m_write_target.group(2).strip()
        tgt = "word" if raw_t in ("word", "ورد", "وورد") else "notepad"
        return {"reply": f"توی {raw_t} نوشتم." if is_fa else f"Wrote in {tgt}.", "actions": [{"cmd": "dictate_text", "target": tgt, "text": body}]}

    m_write_en = re.match(r"^(?:write|type)\s+(?:in\s+(word|notepad)\s*[:,\s]+|[:\s]+)(.+)$", t_clean, flags=re.I)
    if m_write_en:
        tgt = (m_write_en.group(1) or "active").lower()
        body = m_write_en.group(2).strip()
        return {"reply": f"تایپ شد." if is_fa else f"Typed text.", "actions": [{"cmd": "dictate_text", "target": tgt, "text": body}]}

    m_write_active = re.match(r"^(?:بنویس|تایپ\s+کن)[:\s]+(.+)$", t_clean)
    if m_write_active:
        body = m_write_active.group(1).strip()
        return {"reply": "نوشتم." if is_fa else "Typed.", "actions": [{"cmd": "dictate_text", "target": "active", "text": body}]}

    # Reject overly long conversational multi-sentence inputs from local shortcutting
    if len(tl.split()) > 10:
        return None

    # 1) Explicit Power Commands (exact intent phrases, checked before app open/close)
    if re.search(r"^(?:cancel|abort|stop)\s+shutdown$|(?:لغو|کنسل)\s+خاموش|خاموش\s+نکن", tl):
        return {"reply": "خاموشی ویندوز لغو شد." if is_fa else "Shutdown cancelled.", "actions": [{"cmd": "cancel_shutdown"}]}

    if re.search(r"^(?:turn\s+off\s+(?:screen|display)|screen\s+off)$|^(?:صفحه|مانیتور)\s*(?:رو|را)?\s*خاموش\s*کن$", tl):
        return {"reply": "صفحه نمایش خاموش شد." if is_fa else "Turning display off.", "actions": [{"cmd": "quick_action", "action": "screen_off"}]}

    m_shut_timer = re.search(r"(?:خاموش|shutdown|shut\s+down).{0,18}?(\d+)\s*(?:دقیقه|min|minute)", tl)
    if m_shut_timer:
        mins = max(1, int(m_shut_timer.group(1)))
        return {"reply": f"سیستم تا {mins} دقیقه دیگر خاموش می‌شود." if is_fa else f"Shutdown scheduled in {mins}m.", "actions": [{"cmd": "shutdown_timer", "minutes": mins}]}

    if re.search(r"^(?:restart|reboot)\s+(?:pc|windows|computer)$|^(?:سیستم|ویندوز|کامپیوتر|لپتاپ)\s+(?:رو|را)?\s*(?:ری\s*استارت|ریستارت)\s*(?:کن)?$", tl):
        return {"reply": "برای ری‌استارت کردن ویندوز دکمه‌ی تایید را بزنید." if is_fa else "Confirm to restart Windows.", "actions": [{"cmd": "quick_action", "action": "restart_now"}]}

    if re.search(r"^(?:hibernate\s+(?:pc|windows)|(?:سیستم|ویندوز|لپتاپ)\s+(?:رو|را)?\s*هایبرنیت\s*کن)$", tl):
        return {"reply": "برای Hibernate دکمه‌ی تایید را بزنید." if is_fa else "Confirm to hibernate Windows.", "actions": [{"cmd": "quick_action", "action": "hibernate"}]}

    if re.search(r"^(?:sleep\s+(?:pc|windows|computer)|put\s+pc\s+to\s+sleep)$|^(?:سیستم|ویندوز|کامپیوتر|لپتاپ)\s+(?:رو|را)?\s*(?:اسلیپ|خواب)\s*کن$|^حالت\s*اسلیپ\s*(?:ویندوز|سیستم)$", tl):
        return {"reply": "برای رفتن به حالت Sleep دکمه‌ی تایید را بزنید." if is_fa else "Confirm to put Windows to sleep.", "actions": [{"cmd": "quick_action", "action": "sleep"}]}

    if re.search(r"^(?:shut\s*down|shutdown|power\s*off)\s+(?:pc|windows|computer)$|^(?:سیستم|ویندوز|کامپیوتر|لپتاپ)\s+(?:رو|را)?\s*خاموش\s*(?:کن|شه)$|^خاموش\s+کردن\s+(?:ویندوز|سیستم|لپتاپ)$", tl):
        return {"reply": "آیا مطمئنی سیستم خاموش شود؟ دکمه‌ی تایید را بزن." if is_fa else "Are you sure you want to shut down Windows? Click Confirm.", "actions": [{"cmd": "quick_action", "action": "shutdown_now"}]}

    if re.search(r"^(?:lock(?:\s+(?:pc|screen|windows|computer))?)$|^(?:سیستم|ویندوز|کامپیوتر|لپتاپ)?\s*(?:رو|را)?\s*قفل\s*(?:کن|شه)$", tl):
        return {"reply": "سیستم قفل شد." if is_fa else "Locking PC.", "actions": [{"cmd": "quick_action", "action": "lock"}]}

    # 2) Close app (short explicit close commands, <= 5 words)
    m_close_en = re.match(r"^(?:please\s+)?(?:close|kill|quit|exit)\s+([a-z0-9 _.\-]{2,35})$", tl)
    m_close_fa1 = re.match(r"^(?:برنامه|نرم‌?افزار|اپ|پنجره)?\s*(.{2,30}?)\s*(?:رو|را)?\s*(?:برام\s+)?(?:ببند|ببندی|ببندش|بسته\s*کن|بسته\s*شه)$", t_clean)
    m_close_fa2 = re.match(r"^(?:ببند|ببندی|بستن)\s+(.{2,30})$", t_clean)
    if m_close_en or m_close_fa1 or m_close_fa2:
        raw_tgt = (m_close_en or m_close_fa2 or m_close_fa1).group(1)
        target = _strip_polite_prefix(raw_tgt)
        if target and len(target.split()) <= 3:
            return {"reply": f"چشم محمدصدرا، {target} رو بستم." if is_fa else f"Closing {target}.", "actions": [{"cmd": "close_app", "app": target}]}

    # 3) Open app (short explicit open commands, <= 5 words)
    m_open_en = re.match(r"^(?:please\s+)?(?:open|launch|start)\s+([a-z0-9 _.\-]{2,35})$", tl)
    m_open_fa1 = re.match(r"^(?:برنامه|نرم‌?افزار|اپ)?\s*(.{2,30}?)\s*(?:رو|را)?\s*(?:برام\s+)?(?:باز\s*کن|باز\s*کنی|بازش\s*کن|باز\s*شه|اجرا\s*کن|بیار\s*بالا)$", t_clean)
    m_open_fa2 = re.match(r"^(?:باز\s*کن|باز\s*کنی|باز\s*کردن|اجرای)\s+(.{2,30})$", t_clean)
    if m_open_en or m_open_fa1 or m_open_fa2:
        raw_tgt = (m_open_en or m_open_fa2 or m_open_fa1).group(1)
        target = _strip_polite_prefix(raw_tgt)
        if target and len(target.split()) <= 3:
            if target in ("چت گتا", "گتا", "geta", "geta chat"):
                return {"reply": "چت گتا باز شد." if is_fa else "Opening Geta AI.", "actions": [{"cmd": "open_geta"}]}
            return {"reply": f"چشم محمدصدرا، {target} رو باز کردم." if is_fa else f"Opening {target}.", "actions": [{"cmd": "open_app", "app": target}]}

    # 4) Explicit Volume / Media / Maintenance / Widgets (word-anchored!)
    if re.search(r"^(?:volume\s+up|turn\s+up\s+volume)$|صدا\s*(?:رو|را)?\s*(?:زیاد|بلند|بالا)\s*کن", tl):
        return {"reply": "صدا زیاد شد." if is_fa else "Volume Up.", "actions": [{"cmd": "volume", "action": "up"}]}
    if re.search(r"^(?:volume\s+down|turn\s+down\s+volume)$|صدا\s*(?:رو|را)?\s*(?:کم|پایین)\s*کن", tl):
        return {"reply": "صدا کم شد." if is_fa else "Volume Down.", "actions": [{"cmd": "volume", "action": "down"}]}
    if re.search(r"^(?:mute|unmute)$|^(?:صدا\s*(?:رو|را)?\s*)?(?:میوت|بی‌?صدا|ساکت)\s*(?:کن)?$", tl):
        return {"reply": "وضعیت صدا تغییر کرد." if is_fa else "Toggled mute.", "actions": [{"cmd": "volume", "action": "mute"}]}
    if re.search(r"^(?:clean\s+temp)$|^(?:فایل‌های\s+موقت|تمپ)\s*(?:رو|را)?\s*پاک\s*کن$", tl):
        return {"reply": "فایل‌های موقت ویندوز پاک‌سازی شدند." if is_fa else "Cleaned temp files.", "actions": [{"cmd": "quick_action", "action": "clean_temp"}]}
    if re.search(r"^(?:flush\s+dns)$|(?:پاکسازی|فلش)\s*dns|کش\s*dns", tl):
        return {"reply": "حافظه DNS پاک‌سازی شد." if is_fa else "Flushed DNS cache.", "actions": [{"cmd": "quick_action", "action": "flush_dns"}]}
    if re.search(r"^(?:empty\s+(?:recycle\s+)?bin)$|تخلیه\s*سطل\s*زباله|سطل\s*زباله\s*رو\s*خالی\s*کن", tl):
        return {"reply": "سطل زباله تخلیه شد." if is_fa else "Emptied Recycle Bin.", "actions": [{"cmd": "quick_action", "action": "empty_recycle_bin"}]}
    if re.search(r"^(?:task\s*manager)$|^تسک\s*منیجر\s*(?:رو)?\s*باز\s*کن$", tl):
        return {"reply": "تسک منیجر باز شد." if is_fa else "Opening Task Manager.", "actions": [{"cmd": "quick_action", "action": "task_manager"}]}
    if re.search(r"^(?:shuffle\s+wallpaper|change\s+wallpaper)$|^والپیپر\s*(?:رو)?\s*عوض\s*کن$", tl):
        return {"reply": "والپیپر تغییر کرد." if is_fa else "Shuffled wallpaper.", "actions": [{"cmd": "wallpaper", "action": "shuffle"}]}
    if re.search(r"^(?:open\s+studio)$|^(?:استودیو|تنظیمات\s+دسکتاپ)\s*(?:رو)?\s*باز\s*کن$", tl):
        return {"reply": "دسکتاپ استودیو باز شد." if is_fa else "Opening Desktop Studio.", "actions": [{"cmd": "open_studio", "tab": "widgets"}]}

    if strict_action_only:
        return None

    # 5) Offline-only local info fallbacks (NEVER intercept online questions!)
    if re.search(r"^(?:what\s+time\s+is\s+it|current\s+time)$|^(?:الان\s+)?ساعت\s+چنده\??$", tl):
        now = datetime.datetime.now()
        return {
            "reply": (
                f"الان ساعت {now.strftime('%H:%M')} و تاریخ {now.strftime('%Y-%m-%d')} است."
                if is_fa else f"It is {now.strftime('%I:%M %p')} ({now.strftime('%Y-%m-%d')})."
            ),
            "actions": [],
        }

    if re.search(r"^(?:system\s+status|cpu|ram)$|وضعیت\s+(?:سیستم|cpu|رم)", tl):
        m = SystemMetricsReader().sample()
        return {
            "reply": (
                f"پردازنده {m['cpu_pct']}٪ و رم {m['ram_used_gb']} از {m['ram_total_gb']} گیگ است."
                if is_fa else f"CPU {m['cpu_pct']}%, RAM {m['ram_used_gb']}/{m['ram_total_gb']} GB."
            ),
            "actions": [],
        }

    if re.search(r"^(?:dollar|gold|btc|usdt)\s*price$|^(?:قیمت\s+)?(?:دلار|طلا|تتر|بیت‌?کوین)\s*(?:چنده)?\??$", tl):
        cached = _load_market_cache()
        assets = cached.get("assets") or []
        if assets:
            parts = [f"{a['code']}: {int(a['price']):,} {a['unit']}" for a in assets[:4]]
            prefix = "آفلاین هستم؛ آخرین قیمت ذخیره‌شده: " if is_fa else "Offline cached prices: "
            return {"reply": prefix + " | ".join(parts), "actions": []}

    if re.search(r"^(?:سلام(?:\s+(?:خوبی|گتا|دستیار))?|hello|hi(?:\s+geta)?)[!.؟?]*$", tl):
        return {
            "reply": "سلام محمدصدرا جان! الان آفلاینم ولی کارای ویندوز مثل باز و بسته کردن برنامه، اسلیپ، صدا و وضعیت سیستم رو انجام می‌دم."
            if is_fa else "Hey Sadra! I'm offline right now, but I can still open/close apps, sleep, lock, adjust volume, or check system status.",
            "actions": [],
        }

    return None


# Backwards-compatible alias
try_offline_jarvis_command = parse_offline_command

_CORE_RUNTIME_CACHE = None


def get_core_runtime():
    """Return shared Phase-1 Geta 2.0 (PermissionCenter, GetaToolRegistry, GetaIntelligenceCore) wired to desktop actions."""
    global _CORE_RUNTIME_CACHE
    if _CORE_RUNTIME_CACHE is not None:
        return _CORE_RUNTIME_CACHE
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from geta_core import (
        AuditLogger,
        GetaIntelligenceCore,
        GetaToolRegistry,
        PermissionCenter,
        register_builtin_desktop_tools,
    )
    cfg = load_config()
    perm_store = os.path.join(get_app_data_dir(), "permissions.json")
    audit = AuditLogger()
    perms = PermissionCenter(
        store_path=perm_store,
        initial_policies=cfg.get("permissions") if isinstance(cfg.get("permissions"), dict) else None,
        audit_logger=audit,
    )
    reg = GetaToolRegistry(permission_center=perms, audit_logger=audit)
    register_builtin_desktop_tools(
        reg,
        lambda acts, allow_dangerous=False: execute_assistant_actions(acts, allow_dangerous=allow_dangerous),
    )
    core = GetaIntelligenceCore(
        registry=reg,
        audit_logger=audit,
        preserve_quality=bool((cfg.get("intelligence") or {}).get("preserve_quality_over_latency", True)),
    )
    _CORE_RUNTIME_CACHE = (perms, reg, core)
    return _CORE_RUNTIME_CACHE


_PHASE2_RUNTIME_CACHE = None


def get_phase2_runtime() -> dict:
    """Return full Geta 2.0 Phase-2 runtime (memory, agent, vision, autopilot, live_context, voice2)."""
    global _PHASE2_RUNTIME_CACHE
    if _PHASE2_RUNTIME_CACHE is not None:
        return _PHASE2_RUNTIME_CACHE
    perms, reg, core = get_core_runtime()
    from geta_core import (
        GetaAgentEngine,
        GetaAutopilot,
        GetaLiveContext,
        GetaMemoryStore,
        GetaVisionEngine,
        VoicePipeline2,
        WakeWordGate,
    )
    cfg = load_config()
    jcfg = cfg.get("jarvis") or {}
    mem = GetaMemoryStore(
        store_path=os.path.join(get_app_data_dir(), "memory.json"),
        permission_center=perms,
        audit_logger=core.audit,
    )
    agent = GetaAgentEngine(core=core, registry=reg, memory=mem, audit_logger=core.audit)
    vision = GetaVisionEngine(permission_center=perms, audit_logger=core.audit)
    live_ctx = GetaLiveContext(permission_center=perms, memory_store=mem, audit_logger=core.audit)
    autopilot = GetaAutopilot(permission_center=perms, audit_logger=core.audit)
    wake = WakeWordGate(
        sensitivity=float(jcfg.get("sensitivity", 0.30)),
        permission_center=perms,
        audit_logger=core.audit,
    )
    voice2 = VoicePipeline2(
        core=core,
        wake_gate=wake,
        memory=mem,
        system_state_fn=lambda: SystemMetricsReader().sample(),
        apps_fn=lambda: list_app_names(150),
        audit_logger=core.audit,
    )
    _PHASE2_RUNTIME_CACHE = {
        "permissions": perms,
        "registry": reg,
        "core": core,
        "memory": mem,
        "agent": agent,
        "vision": vision,
        "live_context": live_ctx,
        "autopilot": autopilot,
        "voice2": voice2,
    }
    return _PHASE2_RUNTIME_CACHE


_PHASE3_RUNTIME_CACHE = None


def get_phase3_runtime() -> dict:
    """Return full Geta 2.0 Phase-3 ecosystem runtime (Phase 2 + Desktop 2.0 Hub, Identity & Sync)."""
    global _PHASE3_RUNTIME_CACHE
    if _PHASE3_RUNTIME_CACHE is not None:
        return _PHASE3_RUNTIME_CACHE
    rt = dict(get_phase2_runtime())
    from geta_core.desktop2 import GetaDesktop2Hub
    from geta_core.sync import GetaIdentityManager, GetaSyncEngine

    app_dir = get_app_data_dir()
    audit = rt["core"].audit
    desktop2 = GetaDesktop2Hub(
        app_data_dir=app_dir,
        permissions=rt["permissions"],
        registry=rt["registry"],
        memory=rt["memory"],
        audit=audit,
        apps_fn=lambda: list_app_names(150),
    )
    identity = GetaIdentityManager(store_path=os.path.join(app_dir, "identity.json"), audit_logger=audit)
    sync = GetaSyncEngine(store_path=os.path.join(app_dir, "sync.json"), permission_center=rt["permissions"], audit_logger=audit)
    rt.update({"desktop2": desktop2, "identity": identity, "sync": sync})
    _PHASE3_RUNTIME_CACHE = rt
    return _PHASE3_RUNTIME_CACHE
