# -*- coding: utf-8 -*-
"""Smart Intent-Aware VAR (Visual Action Replay) — Understands apps, windows, typing, scrolls & clicks (<= 20 MB)."""

import ctypes
from ctypes import wintypes
import gzip
import json
import os
import subprocess
import sys
import threading
import time
import uuid

from PyQt6.QtCore import QObject, pyqtSignal

from config import get_app_data_dir

MAX_VAR_BYTES = 20 * 1024 * 1024  # Strict 20 MB per saved VAR recording
MAX_VAR_EVENTS = 160_000

WM_QUIT = 0x0012
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_CAPITAL = 0x14
VK_N = 0x4E
VK_M = 0x4D

# Keys handled via virtual key events (navigation/control/function), NOT converted to KEYEVENTF_UNICODE text
_NON_TEXT_VKS = {
    0x08, 0x09, 0x0D, 0x10, 0x11, 0x12, 0x13, 0x14, 0x1B,
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
    0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5,
} | set(range(0x70, 0x88))  # F1..F24

# System shell surfaces where clicking followed by a newly opened app means "Launch App"
_SHELL_LAUNCHER_EXES = {
    "explorer.exe",
    "shellexperiencehost.exe",
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "searchapp.exe",
    "lockapp.exe",
}
_SHELL_LAUNCHER_CLASSES = {
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "MSTaskListWClass",
    "MSTaskSwWClass",
    "Progman",
    "WorkerW",
    "SysListView32",
    "Windows.UI.Core.CoreWindow",
}

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t


def get_vars_dir() -> str:
    d = os.path.join(get_app_data_dir(), "vars")
    os.makedirs(d, exist_ok=True)
    return d


def _var_path(var_id: str) -> str:
    safe = "".join(ch for ch in str(var_id) if ch.isalnum() or ch in ("-", "_"))
    return os.path.join(get_vars_dir(), f"{safe}.var.json.gz")


if sys.platform == "win32":
    class _MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("pt", wintypes.POINT),
            ("mouseData", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", _MOUSEINPUT),
            ("ki", _KEYBDINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUT_UNION),
        ]

    _USER32 = ctypes.windll.user32
    _KERNEL32 = ctypes.windll.kernel32
    _HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

    _USER32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _USER32.SetWindowsHookExW.restype = wintypes.HHOOK
    _USER32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, WPARAM, LPARAM]
    _USER32.CallNextHookEx.restype = LRESULT
    _USER32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _USER32.UnhookWindowsHookEx.restype = wintypes.BOOL
    _USER32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    _USER32.SendInput.restype = wintypes.UINT


def _get_virtual_screen() -> tuple[int, int, int, int]:
    if sys.platform != "win32":
        return 0, 0, 1920, 1080
    vx = _USER32.GetSystemMetrics(76)
    vy = _USER32.GetSystemMetrics(77)
    vw = max(1, _USER32.GetSystemMetrics(78))
    vh = max(1, _USER32.GetSystemMetrics(79))
    return vx, vy, vw, vh


def _process_exe_path(pid: int) -> str:
    if sys.platform != "win32" or not pid:
        return ""
    h = _KERNEL32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        sz = wintypes.DWORD(len(buf))
        if _KERNEL32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
            return buf.value
    except Exception:
        pass
    finally:
        _KERNEL32.CloseHandle(h)
    return ""


def _inspect_hwnd(hwnd: int) -> dict:
    if sys.platform != "win32" or not hwnd:
        return {}
    try:
        root = _USER32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT = 2
        ln = _USER32.GetWindowTextLengthW(root)
        title = ""
        if ln > 0:
            tb = ctypes.create_unicode_buffer(ln + 1)
            _USER32.GetWindowTextW(root, tb, ln + 1)
            title = tb.value.strip()

        cb = ctypes.create_unicode_buffer(128)
        _USER32.GetClassNameW(hwnd, cb, 128)
        cls_name = cb.value.strip()

        rc = wintypes.RECT()
        _USER32.GetWindowRect(root, ctypes.byref(rc))

        pid = wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(root, ctypes.byref(pid))
        exe_path = _process_exe_path(pid.value)
        exe_name = os.path.basename(exe_path).lower() if exe_path else ""

        return {
            "hwnd": int(root),
            "exe": exe_name,
            "path": exe_path,
            "title": title[:100],
            "class": cls_name,
            "rect": [int(rc.left), int(rc.top), max(1, int(rc.right - rc.left)), max(1, int(rc.bottom - rc.top))],
        }
    except Exception:
        return {}


def _inspect_point_context(x: int, y: int) -> dict:
    if sys.platform != "win32":
        return {}
    try:
        pt = wintypes.POINT(int(x), int(y))
        hwnd = _USER32.WindowFromPoint(pt)
        info = _inspect_hwnd(hwnd)
        if not info:
            return {}
        rx, ry, rw, rh = info["rect"]
        info["ox"] = int(x - rx)
        info["oy"] = int(y - ry)
        info["rx"] = round((x - rx) / max(1, rw), 4)
        info["ry"] = round((y - ry) / max(1, rh), 4)
        return info
    except Exception:
        return {}


def _vk_to_unicode_char(vk: int, sc: int, shift: bool, caps: bool) -> str:
    if sys.platform != "win32":
        return ""
    try:
        fg = _USER32.GetForegroundWindow()
        tid = _USER32.GetWindowThreadProcessId(fg, None) if fg else 0
        hkl = _USER32.GetKeyboardLayout(tid)
        kb_state = (ctypes.c_ubyte * 256)()
        if shift:
            kb_state[VK_SHIFT] = 0x80
        if caps:
            kb_state[VK_CAPITAL] = 0x01
        buf = ctypes.create_unicode_buffer(8)
        rc = _USER32.ToUnicodeEx(vk, sc, kb_state, buf, len(buf), 4, hkl)
        if rc == 1:
            ch = buf.value[0]
            if ch and ord(ch) >= 32:
                return ch
    except Exception:
        pass
    return ""


def snapshot_open_windows() -> dict:
    """Capture currently open visible desktop windows & executable paths."""
    if sys.platform != "win32":
        return {"open_apps": [], "foreground_app": ""}

    ignored_exes = {
        "geta.exe",
        "textinputhost.exe",
        "searchhost.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
        "lockapp.exe",
        "applicationframehost.exe",
        "systemsettings.exe",
        "taskmgr.exe",
    }
    fg_hwnd = _USER32.GetForegroundWindow()
    found: list[dict] = []
    seen_exes: set[str] = set()
    fg_exe = ""

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lp):
        if not _USER32.IsWindowVisible(hwnd):
            return True
        if _USER32.GetWindow(hwnd, 4):
            return True
        length = _USER32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _USER32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True
        rc = wintypes.RECT()
        _USER32.GetWindowRect(hwnd, ctypes.byref(rc))
        if (rc.right - rc.left) < 120 or (rc.bottom - rc.top) < 80:
            return True

        pid = wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe_path = _process_exe_path(pid.value)
        if not exe_path:
            return True
        exe_name = os.path.basename(exe_path).lower()
        if exe_name in ignored_exes:
            return True

        is_fg = hwnd == fg_hwnd
        nonlocal fg_exe
        if is_fg:
            fg_exe = exe_name
        if exe_name not in seen_exes:
            seen_exes.add(exe_name)
            found.append({
                "exe": exe_name,
                "path": exe_path,
                "title": title[:100],
                "rect": [int(rc.left), int(rc.top), int(rc.right - rc.left), int(rc.bottom - rc.top)],
                "maximized": bool(_USER32.IsZoomed(hwnd)),
                "foreground": is_fg,
            })
        return True

    _USER32.EnumWindows(WNDENUMPROC(_cb), 0)
    found.reverse()
    return {"open_apps": found[:25], "foreground_app": fg_exe}


def _find_visible_hwnd_by_exe(target_exe: str, title_hint: str = "") -> int:
    if sys.platform != "win32" or not target_exe:
        return 0
    low_target = target_exe.lower()
    low_hint = (title_hint or "").lower().strip()
    exact_match = [0]
    exe_match = [0]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lp):
        if not _USER32.IsWindowVisible(hwnd):
            return True
        if _USER32.GetWindow(hwnd, 4):
            return True
        ln = _USER32.GetWindowTextLengthW(hwnd)
        if ln <= 0:
            return True
        pid = wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe_path = _process_exe_path(pid.value)
        if exe_path and os.path.basename(exe_path).lower() == low_target:
            if not exe_match[0]:
                exe_match[0] = hwnd
            if low_hint:
                tb = ctypes.create_unicode_buffer(ln + 1)
                _USER32.GetWindowTextW(hwnd, tb, ln + 1)
                if low_hint[:18] in tb.value.lower():
                    exact_match[0] = hwnd
                    return False
            else:
                return False
        return True

    _USER32.EnumWindows(WNDENUMPROC(_cb), 0)
    return exact_match[0] or exe_match[0]


def _restore_and_focus_hwnd(hwnd: int, maximized: bool = False, rect: list | None = None):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        if _USER32.IsIconic(hwnd):
            _USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
        elif maximized:
            _USER32.ShowWindow(hwnd, 3)
        if not maximized and rect and len(rect) == 4:
            x, y, w, h = [int(v) for v in rect]
            if w >= 200 and h >= 140:
                _USER32.SetWindowPos(hwnd, 0, x, y, w, h, 0x0040)
        fg = _USER32.GetForegroundWindow()
        if fg != hwnd:
            cur_tid = _KERNEL32.GetCurrentThreadId()
            fg_tid = _USER32.GetWindowThreadProcessId(fg, None) if fg else 0
            if fg_tid and fg_tid != cur_tid:
                _USER32.AttachThreadInput(fg_tid, cur_tid, True)
                _USER32.BringWindowToTop(hwnd)
                _USER32.SetForegroundWindow(hwnd)
                _USER32.AttachThreadInput(fg_tid, cur_tid, False)
            else:
                _USER32.BringWindowToTop(hwnd)
                _USER32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _ensure_app_open_and_focused(exe: str, path: str = "", title_hint: str = "", abort_ev: threading.Event | None = None, wait_sec: float = 8.0) -> int:
    """Launch app if not already running/visible, wait until window is ready, and bring to focus."""
    if sys.platform != "win32" or not exe:
        return 0
    hwnd = _find_visible_hwnd_by_exe(exe, title_hint=title_hint)
    if not hwnd:
        launched = False
        if path and os.path.exists(path):
            try:
                os.startfile(path)
                launched = True
            except Exception:
                try:
                    subprocess.Popen([path])
                    launched = True
                except Exception:
                    pass
        if not launched:
            try:
                subprocess.Popen(exe, shell=True)
                launched = True
            except Exception:
                pass
        if launched:
            deadline = time.monotonic() + wait_sec
            while time.monotonic() < deadline:
                if abort_ev and abort_ev.is_set():
                    return 0
                hwnd = _find_visible_hwnd_by_exe(exe, title_hint=title_hint)
                if hwnd:
                    time.sleep(0.55)
                    break
                time.sleep(0.25)
    if hwnd:
        _restore_and_focus_hwnd(hwnd)
        time.sleep(0.15)
    return hwnd


def restore_snapshot_apps(snapshot: dict, abort_ev: threading.Event | None = None):
    """Ensure every app that was open when VAR started is launched, positioned, and focused cleanly."""
    open_apps = list((snapshot or {}).get("open_apps") or [])
    fg_app = ((snapshot or {}).get("foreground_app") or "").lower()
    for app_info in open_apps:
        if abort_ev and abort_ev.is_set():
            return
        exe = (app_info.get("exe") or "").strip()
        path = (app_info.get("path") or "").strip()
        if not exe:
            continue
        hwnd = _ensure_app_open_and_focused(exe, path, abort_ev=abort_ev, wait_sec=6.5)
        if hwnd and exe.lower() != fg_app:
            _restore_and_focus_hwnd(hwnd, bool(app_info.get("maximized")), app_info.get("rect"))

    if fg_app:
        fg_info = next((a for a in open_apps if (a.get("exe") or "").lower() == fg_app), {})
        hwnd = _find_visible_hwnd_by_exe(fg_app)
        if hwnd:
            _restore_and_focus_hwnd(hwnd, bool(fg_info.get("maximized")), fg_info.get("rect"))
            time.sleep(0.25)


def compile_semantic_steps(events: list, app_launches: list[dict], snapshot: dict) -> list[dict]:
    """Distill low-level mouse/key stream into high-level semantic intent steps for intelligent replay."""
    steps: list[dict] = []
    # Index app launches by timestamp so shell clicks right before an app launch collapse cleanly into "launch"
    launches = sorted(list(app_launches or []), key=lambda a: float(a.get("t", 0)))
    consumed_launches: set[int] = set()

    def _find_launch_after(t_click: float) -> dict | None:
        for idx, al in enumerate(launches):
            if idx in consumed_launches:
                continue
            dt = float(al.get("t", 0)) - t_click
            if -0.2 <= dt <= 2.8:
                consumed_launches.add(idx)
                return al
        return None

    text_buf: list[str] = []
    text_t0 = 0.0
    text_ctx: dict = {}

    def _flush_text():
        nonlocal text_buf, text_t0, text_ctx
        if text_buf:
            txt = "".join(text_buf)
            steps.append({
                "kind": "type",
                "t": text_t0,
                "text": txt,
                "ctx": text_ctx,
                "label": f"تایپ «{txt[:28]}»" + (f" در {text_ctx.get('exe')}" if text_ctx.get("exe") else ""),
            })
            text_buf = []

    i = 0
    n = len(events)
    while i < n:
        ev = events[i]
        kind = ev[0]
        t = float(ev[1])

        if kind == "txt":
            ch = str(ev[2])
            ctx = ev[3] if len(ev) > 3 and isinstance(ev[3], dict) else {}
            if not text_buf:
                text_t0 = t
                text_ctx = ctx
            elif ctx.get("exe") and text_ctx.get("exe") and ctx.get("exe") != text_ctx.get("exe"):
                _flush_text()
                text_t0 = t
                text_ctx = ctx
            text_buf.append(ch)
            i += 1
            continue

        _flush_text()

        if kind == "md":
            btn, x, y = int(ev[2]), int(ev[3]), int(ev[4])
            ctx = ev[5] if len(ev) > 5 and isinstance(ev[5], dict) else {}
            exe = (ctx.get("exe") or "").lower()
            cls = ctx.get("class") or ""
            is_shell_click = exe in _SHELL_LAUNCHER_EXES or cls in _SHELL_LAUNCHER_CLASSES
            if is_shell_click:
                al = _find_launch_after(t)
                if al is not None:
                    steps.append({
                        "kind": "launch",
                        "t": t,
                        "exe": al.get("exe", ""),
                        "path": al.get("path", ""),
                        "title": al.get("title", ""),
                        "label": f"باز کردن {al.get('exe', 'App')}",
                    })
                    # Skip companion mu click on same taskbar/desktop target
                    i += 1
                    while i < n and events[i][0] in ("m", "mu") and float(events[i][1]) - t < 0.35:
                        i += 1
                    continue
            steps.append({
                "kind": "click",
                "t": t,
                "btn": btn,
                "x": x,
                "y": y,
                "ctx": ctx,
                "label": f"کلیک در {exe or 'Desktop'}" + (f" ({ctx.get('title', '')[:22]})" if ctx.get("title") else ""),
            })
        elif kind == "mw":
            steps.append({
                "kind": "scroll",
                "t": t,
                "delta": int(ev[2]),
                "x": int(ev[3]),
                "y": int(ev[4]),
                "ctx": ev[5] if len(ev) > 5 and isinstance(ev[5], dict) else {},
                "label": "اسکرول صفحه",
            })
        elif kind == "kd":
            vk = int(ev[2])
            if vk == 0x0D:
                steps.append({"kind": "key", "t": t, "vk": vk, "label": "کلید Enter"})
        i += 1

    _flush_text()

    # Add any remaining app launches discovered by polling (e.g. via Start/Search)
    for idx, al in enumerate(launches):
        if idx not in consumed_launches:
            steps.append({
                "kind": "launch",
                "t": float(al.get("t", 0)),
                "exe": al.get("exe", ""),
                "path": al.get("path", ""),
                "title": al.get("title", ""),
                "label": f"باز کردن {al.get('exe', 'App')}",
            })

    steps.sort(key=lambda s: float(s.get("t", 0)))
    return steps[:300]


def list_var_recordings() -> list[dict]:
    """List all saved VAR files with metadata & semantic step summaries cleanly sorted newest first."""
    vdir = get_vars_dir()
    out: list[dict] = []
    for fn in os.listdir(vdir):
        if not fn.endswith(".var.json.gz"):
            continue
        fp = os.path.join(vdir, fn)
        try:
            sz = os.path.getsize(fp)
            with gzip.open(fp, "rt", encoding="utf-8") as gf:
                data = json.load(gf)
            steps = data.get("steps") or []
            step_labels = [s.get("label", "") for s in steps[:6] if s.get("label")]
            out.append({
                "id": data.get("id") or fn.replace(".var.json.gz", ""),
                "name": data.get("name") or "VAR Recording",
                "created_at": float(data.get("created_at") or os.path.getmtime(fp)),
                "duration_sec": round(float(data.get("duration_sec") or 0), 1),
                "event_count": len(data.get("events") or []),
                "step_count": len(steps),
                "step_summary": " ← ".join(step_labels) if step_labels else "",
                "size_bytes": sz,
                "open_apps": [a.get("exe", "") for a in (data.get("snapshot") or {}).get("open_apps", []) if a.get("exe")],
            })
        except Exception:
            pass
    out.sort(key=lambda x: x["created_at"], reverse=True)
    return out


def load_var_recording(var_id: str) -> dict | None:
    fp = _var_path(var_id)
    if not os.path.exists(fp):
        return None
    try:
        with gzip.open(fp, "rt", encoding="utf-8") as gf:
            return json.load(gf)
    except Exception:
        return None


def save_var_recording(payload: dict) -> tuple[bool, str, dict]:
    """Compress and save VAR recording while strictly enforcing <= 20 MB per file."""
    var_id = payload.get("id") or f"var_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    payload["id"] = var_id
    events = list(payload.get("events") or [])

    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    comp = gzip.compress(raw_bytes, compresslevel=6)
    while len(comp) > MAX_VAR_BYTES and len(events) > 10:
        events = events[: int(len(events) * 0.8)]
        payload["events"] = events
        payload["truncated_20mb"] = True
        raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        comp = gzip.compress(raw_bytes, compresslevel=6)

    fp = _var_path(var_id)
    tmp = fp + ".tmp"
    with open(tmp, "wb") as f:
        f.write(comp)
    os.replace(tmp, fp)
    meta = {
        "id": var_id,
        "name": payload.get("name") or "VAR Recording",
        "duration_sec": round(float(payload.get("duration_sec") or 0), 1),
        "event_count": len(events),
        "step_count": len(payload.get("steps") or []),
        "size_bytes": len(comp),
    }
    return True, f"Saved '{meta['name']}' ({len(comp)/1024:.1f} KB)", meta


def rename_var_recording(var_id: str, new_name: str) -> tuple[bool, str]:
    data = load_var_recording(var_id)
    if not data:
        return False, "VAR recording not found."
    clean = (new_name or "").strip()[:80]
    if not clean:
        return False, "Name cannot be empty."
    data["name"] = clean
    ok, msg, _ = save_var_recording(data)
    return ok, msg


def delete_var_recording(var_id: str) -> tuple[bool, str]:
    fp = _var_path(var_id)
    if os.path.exists(fp):
        try:
            os.remove(fp)
            return True, "Deleted."
        except Exception as e:
            return False, str(e)
    return False, "Not found."


class VarManager(QObject):
    """Coordinates Alt+N intent-aware recording, Alt+M stopping/saving, and intelligent Win32 playback."""

    state_changed = pyqtSignal(str, str)  # mode: idle|recording|playing, info_text
    recording_saved = pyqtSignal(dict)
    playback_finished = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = "idle"
        self._lock = threading.Lock()
        self._events: list[list] = []
        self._app_launches: list[dict] = []
        self._known_open_exes: set[str] = set()
        self._snapshot: dict = {}
        self._rec_start_ts = 0.0
        self._last_move_ts = 0.0
        self._last_move_xy = (-99999, -99999)
        self._screen_rect = (0, 0, 1920, 1080)
        self._hook_tid = 0
        self._hook_thread: threading.Thread | None = None
        self._poll_thread: threading.Thread | None = None
        self._play_abort = threading.Event()
        self._play_thread: threading.Thread | None = None

    @property
    def mode(self) -> str:
        return self._mode

    def start_recording(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "VAR requires Windows."
        with self._lock:
            if self._mode == "recording":
                return False, "VAR recording already active."
            if self._mode == "playing":
                self._play_abort.set()
            self._mode = "recording"
            self._events = []
            self._app_launches = []
            self._rec_start_ts = time.monotonic()
            self._last_move_ts = 0.0
            self._last_move_xy = (-99999, -99999)
            self._screen_rect = _get_virtual_screen()
            self._snapshot = snapshot_open_windows()
            self._known_open_exes = {a.get("exe", "").lower() for a in (self._snapshot.get("open_apps") or []) if a.get("exe")}

        self._hook_thread = threading.Thread(target=self._hook_loop, daemon=True)
        self._hook_thread.start()
        self._poll_thread = threading.Thread(target=self._app_watch_loop, daemon=True)
        self._poll_thread.start()
        apps_cnt = len(self._snapshot.get("open_apps") or [])
        self.state_changed.emit("recording", f"VAR Recording · {apps_cnt} app(s) snapshot")
        return True, "VAR Recording started."

    def _app_watch_loop(self):
        """Watch for newly launched apps while recording so replay can launch & wait for them reliably."""
        while self._mode == "recording":
            try:
                cur_snap = snapshot_open_windows()
                t = round(time.monotonic() - self._rec_start_ts, 3)
                for a in cur_snap.get("open_apps") or []:
                    exe = (a.get("exe") or "").lower()
                    if exe and exe not in self._known_open_exes and exe not in _SHELL_LAUNCHER_EXES:
                        self._known_open_exes.add(exe)
                        self._app_launches.append({
                            "t": t,
                            "exe": exe,
                            "path": a.get("path", ""),
                            "title": a.get("title", ""),
                        })
            except Exception:
                pass
            time.sleep(0.35)

    def stop_recording(self) -> tuple[bool, str, dict]:
        if self._mode != "recording":
            return False, "Not recording.", {}
        if sys.platform == "win32" and self._hook_tid:
            try:
                _USER32.PostThreadMessageW(self._hook_tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._hook_thread and self._hook_thread.is_alive():
            self._hook_thread.join(timeout=1.5)

        with self._lock:
            self._mode = "idle"
            events = list(self._events)
            launches = list(self._app_launches)
            self._events = []
            self._app_launches = []
            dur = max(0.0, time.monotonic() - self._rec_start_ts)
            snap = self._snapshot
            vx, vy, vw, vh = self._screen_rect

        steps = compile_semantic_steps(events, launches, snap)
        idx_n = len(list_var_recordings()) + 1
        fg = (snap.get("foreground_app") or "").replace(".exe", "")
        if not fg and launches:
            fg = launches[0].get("exe", "").replace(".exe", "")
        default_name = f"VAR #{idx_n}" + (f" ({fg})" if fg else "")
        payload = {
            "id": f"var_{int(time.time())}_{uuid.uuid4().hex[:6]}",
            "name": default_name,
            "created_at": time.time(),
            "duration_sec": round(dur, 2),
            "screen": [vx, vy, vw, vh],
            "snapshot": snap,
            "app_launches": launches,
            "steps": steps,
            "events": events,
        }
        ok, msg, meta = save_var_recording(payload)
        self.state_changed.emit("idle", msg)
        if ok:
            self.recording_saved.emit(meta)
        return ok, msg, meta

    def stop_playback(self) -> bool:
        if self._mode == "playing":
            self._play_abort.set()
            return True
        return False

    def start_playback(self, var_id: str, speed: float = 1.0, initial_delay: float = 1.0) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "VAR requires Windows."
        if self._mode == "recording":
            return False, "Stop VAR recording (Alt+M) before replaying."
        if self._mode == "playing":
            return False, "Another VAR replay is running."
        data = load_var_recording(var_id)
        if not data:
            return False, "Saved VAR recording not found."

        self._mode = "playing"
        self._play_abort.clear()
        self.state_changed.emit("playing", f"VAR Playing: {data.get('name', var_id)}")
        self._play_thread = threading.Thread(
            target=self._replay_worker,
            args=(data, max(0.25, min(4.0, float(speed))), max(0.0, float(initial_delay))),
            daemon=True,
        )
        self._play_thread.start()
        return True, f"Replaying {data.get('name', var_id)}..."

    def _hook_loop(self):
        self._hook_tid = _KERNEL32.GetCurrentThreadId()

        def _held(vk_a: int, vk_b: int = 0) -> bool:
            st = bool(_USER32.GetAsyncKeyState(vk_a) & 0x8000)
            if not st and vk_b:
                st = bool(_USER32.GetAsyncKeyState(vk_b) & 0x8000)
            return st

        def _mouse_proc(nCode, wParam, lParam):
            if nCode >= 0 and self._mode == "recording":
                ms = ctypes.cast(lParam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                if not (ms.flags & 0x01):
                    t = round(time.monotonic() - self._rec_start_ts, 4)
                    x, y = int(ms.pt.x), int(ms.pt.y)
                    ev = None
                    if wParam == WM_MOUSEMOVE:
                        if (t - self._last_move_ts) >= 0.016 and (
                            abs(x - self._last_move_xy[0]) >= 3 or abs(y - self._last_move_xy[1]) >= 3
                        ):
                            self._last_move_ts = t
                            self._last_move_xy = (x, y)
                            ev = ["m", t, x, y]
                    elif wParam in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
                        btn = 0 if wParam == WM_LBUTTONDOWN else (1 if wParam == WM_RBUTTONDOWN else 2)
                        ctx = _inspect_point_context(x, y)
                        ev = ["md", t, btn, x, y, ctx]
                    elif wParam in (WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP):
                        btn = 0 if wParam == WM_LBUTTONUP else (1 if wParam == WM_RBUTTONUP else 2)
                        ev = ["mu", t, btn, x, y]
                    elif wParam == WM_MOUSEWHEEL:
                        delta = ctypes.c_int16((ms.mouseData >> 16) & 0xFFFF).value
                        ctx = _inspect_point_context(x, y)
                        ev = ["mw", t, int(delta), x, y, ctx]
                    if ev is not None and len(self._events) < MAX_VAR_EVENTS:
                        self._events.append(ev)
            return _USER32.CallNextHookEx(None, nCode, wParam, lParam)

        unicode_down_vks: set[int] = set()

        def _kbd_proc(nCode, wParam, lParam):
            if nCode >= 0 and self._mode == "recording":
                kb = ctypes.cast(lParam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                if not (kb.flags & 0x10):
                    vk = int(kb.vkCode)
                    sc = int(kb.scanCode)
                    ext = 1 if (kb.flags & 0x01) else 0
                    is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    alt_on = _held(VK_MENU, VK_LMENU) or _held(VK_RMENU)
                    if vk in (VK_N, VK_M) and alt_on:
                        return _USER32.CallNextHookEx(None, nCode, wParam, lParam)

                    t = round(time.monotonic() - self._rec_start_ts, 4)
                    ctrl_on = _held(VK_CONTROL, VK_LCONTROL) or _held(VK_RCONTROL)
                    win_on = _held(VK_LWIN, VK_RWIN)

                    if is_down and not ctrl_on and not alt_on and not win_on and vk not in _NON_TEXT_VKS:
                        shift_on = _held(VK_SHIFT, VK_LSHIFT) or _held(VK_RSHIFT)
                        caps_on = bool(_USER32.GetKeyState(VK_CAPITAL) & 0x01)
                        ch = _vk_to_unicode_char(vk, sc, shift_on, caps_on)
                        if ch:
                            unicode_down_vks.add(vk)
                            ctx = _inspect_hwnd(_USER32.GetForegroundWindow())
                            if len(self._events) < MAX_VAR_EVENTS:
                                self._events.append(["txt", t, ch, ctx])
                            return _USER32.CallNextHookEx(None, nCode, wParam, lParam)
                    elif not is_down and vk in unicode_down_vks:
                        unicode_down_vks.discard(vk)
                        return _USER32.CallNextHookEx(None, nCode, wParam, lParam)

                    if len(self._events) < MAX_VAR_EVENTS:
                        self._events.append(["kd" if is_down else "ku", t, vk, sc, ext])
            return _USER32.CallNextHookEx(None, nCode, wParam, lParam)

        m_cb = _HOOKPROC(_mouse_proc)
        k_cb = _HOOKPROC(_kbd_proc)
        hm = _USER32.SetWindowsHookExW(WH_MOUSE_LL, m_cb, None, 0)
        hk = _USER32.SetWindowsHookExW(WH_KEYBOARD_LL, k_cb, None, 0)

        msg = wintypes.MSG()
        while _USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _USER32.TranslateMessage(ctypes.byref(msg))
            _USER32.DispatchMessageW(ctypes.byref(msg))

        if hm:
            _USER32.UnhookWindowsHookEx(hm)
        if hk:
            _USER32.UnhookWindowsHookEx(hk)
        self._hook_tid = 0

    def _map_point_smart(self, x: int, y: int, ctx: dict | None, rec_screen: list[int]) -> tuple[int, int]:
        """Map target point dynamically to the live window position/size (toolbar-aware + DPI-aware)."""
        if ctx and ctx.get("exe") and ctx.get("rect") and ctx["exe"] not in _SHELL_LAUNCHER_EXES:
            hwnd = _find_visible_hwnd_by_exe(ctx["exe"], title_hint=ctx.get("title", ""))
            if hwnd:
                live = _inspect_hwnd(hwnd)
                lrect = live.get("rect")
                if lrect and len(lrect) == 4:
                    lw_x, lw_y, lw_w, lw_h = lrect
                    oy = ctx.get("oy")
                    ox = ctx.get("ox")
                    rec_rect = ctx["rect"]
                    # Top Chrome/toolbar region (<115px from window top) stays anchored by fixed pixel offset from top-left
                    if oy is not None and ox is not None and 0 <= int(oy) <= 115 and abs(lw_w - rec_rect[2]) < 160:
                        return lw_x + int(ox), lw_y + int(oy)
                    rx = ctx.get("rx")
                    ry = ctx.get("ry")
                    if rx is not None and ry is not None:
                        return int(round(lw_x + float(rx) * lw_w)), int(round(lw_y + float(ry) * lw_h))

        cur_vx, cur_vy, cur_vw, cur_vh = _get_virtual_screen()
        if rec_screen and len(rec_screen) == 4 and rec_screen[2] > 0 and rec_screen[3] > 0:
            rx, ry, rw, rh = rec_screen
            return int(round((x - rx) / rw * cur_vw + cur_vx)), int(round((y - ry) / rh * cur_vh + cur_vy))
        return x, y

    def _send_mouse(self, flags: int, x: int, y: int, data: int, rec_screen: list[int], ctx: dict | None = None):
        nx, ny = self._map_point_smart(x, y, ctx, rec_screen)
        cur_vx, cur_vy, cur_vw, cur_vh = _get_virtual_screen()
        abs_x = int(max(0, min(65535, ((nx - cur_vx) * 65535) // max(1, cur_vw - 1))))
        abs_y = int(max(0, min(65535, ((ny - cur_vy) * 65535) // max(1, cur_vh - 1))))

        inp = _INPUT()
        inp.type = INPUT_MOUSE
        inp.u.mi = _MOUSEINPUT(
            dx=abs_x,
            dy=abs_y,
            mouseData=ctypes.c_uint32(data).value,
            dwFlags=flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
            time=0,
            dwExtraInfo=0,
        )
        _USER32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _send_key(self, vk: int, sc: int, ext: int, up: bool):
        flags = 0
        if ext:
            flags |= KEYEVENTF_EXTENDEDKEY
        if up:
            flags |= KEYEVENTF_KEYUP
        inp = _INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=sc, dwFlags=flags, time=0, dwExtraInfo=0)
        _USER32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _send_unicode_char(self, ch: str):
        if not ch:
            return
        code = ord(ch)
        for up_flag in (0, KEYEVENTF_KEYUP):
            inp = _INPUT()
            inp.type = INPUT_KEYBOARD
            inp.u.ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | up_flag, time=0, dwExtraInfo=0)
            _USER32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _replay_worker(self, data: dict, speed: float, initial_delay: float):
        held_keys: set[tuple[int, int, int]] = set()
        held_btns: set[int] = set()
        aborted = False
        try:
            if initial_delay > 0 and self._play_abort.wait(initial_delay):
                aborted = True
                return

            # 1) Restore exact initial open apps snapshot (e.g. Telegram, Chrome...)
            restore_snapshot_apps(data.get("snapshot") or {}, abort_ev=self._play_abort)
            if self._play_abort.is_set():
                aborted = True
                return

            # 2) Index semantic launches so fragile Taskbar/Desktop icon clicks are replaced with deterministic launch+wait
            launch_steps = [s for s in (data.get("steps") or []) if s.get("kind") == "launch" and s.get("exe")]
            next_launch_idx = 0

            events = data.get("events") or []
            rec_screen = data.get("screen") or []
            active_ctx: dict | None = None
            play_t0 = time.monotonic()
            skipped_until_t = -1.0

            for ev in events:
                if self._play_abort.is_set():
                    aborted = True
                    break
                if not isinstance(ev, list) or len(ev) < 3:
                    continue
                kind = ev[0]
                ev_t = float(ev[1])
                if ev_t < skipped_until_t:
                    continue

                # If a scheduled app launch occurs at or before this event, ensure the app is launched & ready FIRST!
                while next_launch_idx < len(launch_steps) and float(launch_steps[next_launch_idx]["t"]) <= ev_t + 0.05:
                    ls = launch_steps[next_launch_idx]
                    next_launch_idx += 1
                    self.state_changed.emit("playing", f"VAR: Opening {ls.get('exe', '')}...")
                    t_before = time.monotonic()
                    _ensure_app_open_and_focused(ls.get("exe", ""), ls.get("path", ""), ls.get("title", ""), abort_ev=self._play_abort, wait_sec=8.0)
                    # Shift clock forward so waiting for app boot doesn't fast-forward subsequent actions
                    play_t0 += (time.monotonic() - t_before)
                    skipped_until_t = max(skipped_until_t, ev_t + 0.35)

                target_t = ev_t / speed
                wait_s = (play_t0 + target_t) - time.monotonic()
                if wait_s > 0.002 and self._play_abort.wait(wait_s):
                    aborted = True
                    break

                if kind == "m" and len(ev) >= 4:
                    self._send_mouse(MOUSEEVENTF_MOVE, int(ev[2]), int(ev[3]), 0, rec_screen, ctx=active_ctx)
                elif kind == "md" and len(ev) >= 5:
                    btn, x, y = int(ev[2]), int(ev[3]), int(ev[4])
                    ctx = ev[5] if len(ev) > 5 and isinstance(ev[5], dict) else None
                    if ctx:
                        active_ctx = ctx
                        tgt_exe = (ctx.get("exe") or "").lower()
                        cls = ctx.get("class") or ""
                        # Check if this taskbar/desktop click corresponds to an upcoming app launch -> execute deterministic launch instead!
                        if (tgt_exe in _SHELL_LAUNCHER_EXES or cls in _SHELL_LAUNCHER_CLASSES) and next_launch_idx < len(launch_steps):
                            ls = launch_steps[next_launch_idx]
                            if abs(float(ls["t"]) - ev_t) <= 0.4:
                                next_launch_idx += 1
                                self.state_changed.emit("playing", f"VAR: Opening {ls.get('exe', '')}...")
                                t_before = time.monotonic()
                                _ensure_app_open_and_focused(ls.get("exe", ""), ls.get("path", ""), ls.get("title", ""), abort_ev=self._play_abort, wait_sec=8.0)
                                play_t0 += (time.monotonic() - t_before)
                                skipped_until_t = ev_t + 0.35
                                continue
                        # Ensure target window is visible & focused before clicking inside it!
                        if tgt_exe and tgt_exe not in _SHELL_LAUNCHER_EXES:
                            t_before = time.monotonic()
                            _ensure_app_open_and_focused(tgt_exe, ctx.get("path", ""), ctx.get("title", ""), abort_ev=self._play_abort, wait_sec=5.0)
                            play_t0 += (time.monotonic() - t_before)

                    flag = {0: MOUSEEVENTF_LEFTDOWN, 1: MOUSEEVENTF_RIGHTDOWN, 2: MOUSEEVENTF_MIDDLEDOWN}.get(btn, MOUSEEVENTF_LEFTDOWN)
                    held_btns.add(btn)
                    self._send_mouse(MOUSEEVENTF_MOVE | flag, x, y, 0, rec_screen, ctx=ctx)
                elif kind == "mu" and len(ev) >= 5:
                    btn, x, y = int(ev[2]), int(ev[3]), int(ev[4])
                    flag = {0: MOUSEEVENTF_LEFTUP, 1: MOUSEEVENTF_RIGHTUP, 2: MOUSEEVENTF_MIDDLEUP}.get(btn, MOUSEEVENTF_LEFTUP)
                    held_btns.discard(btn)
                    self._send_mouse(MOUSEEVENTF_MOVE | flag, x, y, 0, rec_screen, ctx=active_ctx)
                elif kind == "mw" and len(ev) >= 5:
                    ctx = ev[5] if len(ev) > 5 and isinstance(ev[5], dict) else active_ctx
                    self._send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_WHEEL, int(ev[3]), int(ev[4]), int(ev[2]), rec_screen, ctx=ctx)
                elif kind == "txt" and len(ev) >= 3:
                    ctx = ev[3] if len(ev) > 3 and isinstance(ev[3], dict) else None
                    if ctx and ctx.get("exe") and ctx["exe"] not in _SHELL_LAUNCHER_EXES:
                        hwnd = _find_visible_hwnd_by_exe(ctx["exe"], title_hint=ctx.get("title", ""))
                        if hwnd and _USER32.GetForegroundWindow() != hwnd:
                            _restore_and_focus_hwnd(hwnd)
                            time.sleep(0.08)
                    self._send_unicode_char(str(ev[2]))
                elif kind == "kd" and len(ev) >= 5:
                    vk, sc, ext = int(ev[2]), int(ev[3]), int(ev[4])
                    held_keys.add((vk, sc, ext))
                    self._send_key(vk, sc, ext, up=False)
                elif kind == "ku" and len(ev) >= 5:
                    vk, sc, ext = int(ev[2]), int(ev[3]), int(ev[4])
                    held_keys.discard((vk, sc, ext))
                    self._send_key(vk, sc, ext, up=True)
        finally:
            for btn in list(held_btns):
                flag = {0: MOUSEEVENTF_LEFTUP, 1: MOUSEEVENTF_RIGHTUP, 2: MOUSEEVENTF_MIDDLEUP}.get(btn, MOUSEEVENTF_LEFTUP)
                try:
                    self._send_mouse(flag, 0, 0, 0, [])
                except Exception:
                    pass
            for vk, sc, ext in list(held_keys):
                try:
                    self._send_key(vk, sc, ext, up=True)
                except Exception:
                    pass
            self._mode = "idle"
            msg = "VAR playback stopped (Alt+M)." if aborted else f"Finished replaying '{data.get('name', 'VAR')}'."
            self.state_changed.emit("idle", msg)
            self.playback_finished.emit(not aborted, msg)
