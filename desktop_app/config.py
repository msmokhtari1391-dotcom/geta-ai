# -*- coding: utf-8 -*-
"""Persistent configuration and Windows startup registry management for Geta Desktop."""

import json
import os
import sys
import threading

APP_NAME = "GetaDesktop"
APP_TITLE = "Geta AI — Desktop Suite"
VERCEL_GETA_URL = "https://ai-geta.vercel.app"
CLOUDFLARE_GETA_URL = "https://ai-geta.foxi.workers.dev"
DEFAULT_GETA_URL = VERCEL_GETA_URL
DEFAULT_GETA_ENDPOINTS = [VERCEL_GETA_URL, CLOUDFLARE_GETA_URL]

DEFAULT_DAYS = [
    ("sat", "Sat", "شنبه"),
    ("sun", "Sun", "یک‌شنبه"),
    ("mon", "Mon", "دوشنبه"),
    ("tue", "Tue", "سه‌شنبه"),
    ("wed", "Wed", "چهارشنبه"),
    ("thu", "Thu", "پنج‌شنبه"),
    ("fri", "Fri", "جمعه"),
]

WEEKDAY_TO_KEY = {
    5: "sat",
    6: "sun",
    0: "mon",
    1: "tue",
    2: "wed",
    3: "thu",
    4: "fri",
}

DEFAULT_SLOTS = [
    {"enabled": False, "time": "07:00", "image": ""},
    {"enabled": False, "time": "11:00", "image": ""},
    {"enabled": False, "time": "15:00", "image": ""},
    {"enabled": False, "time": "19:00", "image": ""},
    {"enabled": False, "time": "22:30", "image": ""},
]

_LOCK = threading.Lock()


def get_app_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def get_config_path() -> str:
    return os.path.join(get_app_data_dir(), "config.json")


def _default_wallpaper_schedule() -> dict:
    return {
        day_key: [dict(slot) for slot in DEFAULT_SLOTS]
        for day_key, _, _ in DEFAULT_DAYS
    }


def default_config() -> dict:
    return {
        "server_url": DEFAULT_GETA_URL,
        "migrated_vercel_primary": True,
        "auth_token": "",
        "lang": "en",  # en (default) | fa
        "autorun": True,
        "minimize_to_tray": True,
        "jarvis": {
            "enabled": True,
            "default_geta_wake": True,
            "wake_label": "Hey Geta / هی گتا",
            "sensitivity": 0.30,
            "voice_reply": True,
            "voice_name": "Aoede",
            "auto_close_sec": 10,
            "offline_first": True,
        },
        "widgets": {
            "clock_enabled": True,
            "clock_style": "style1",  # style1 | style2 | style3
            "clock_theme": "breaking_bad",  # breaking_bad | stranger_things | the_mentalist
            "clock_pos": [48, 48],
            "clock_on_top": False,
            "clock_24h": False,
            "clock_opacity": 0.94,
            "clock_liquid": 0.85,
            "clock_scale": 1.0,
            "market_enabled": True,
            "market_theme": "bull_bear",  # bull_bear | breaking_bad | stranger_things | the_mentalist
            "market_pos": [48, 345],
            "market_on_top": False,
            "market_refresh_sec": 45,
            "market_opacity": 0.94,
            "market_liquid": 0.95,
            "market_scale": 1.0,
            "sysmon_enabled": True,
            "sysmon_pos": [468, 48],
            "sysmon_on_top": False,
            "sysmon_opacity": 0.92,
            "sysmon_liquid": 0.95,
            "sysmon_scale": 1.0,
        },
        "wallpaper": {
            "enabled": False,
            "schedule": _default_wallpaper_schedule(),
            "last_applied_key": "",
        },
        "webcam": {
            "enabled": False,
            "calibration_done": False,
            "camera_index": 0,
            "mirror_x": True,
            "custom_only": False,
            "dual_hand_enabled": True,
            "pointer_smoothing": 0.78,
            "cursor_speed": 1.35,
            "scroll_speed": 1.0,
            "min_confidence": 0.74,
            "mappings": {
                "pointer_move": "move_mouse",
                "pinch_index": "left_click",
                "pinch_middle": "right_click",
                "pinch_pinky": "zoom_in",
                "two_fingers": "scroll_vertical",
                "three_fingers": "none",
                "open_palm": "none",
                "closed_fist": "none",
                "thumbs_up": "none",
                "thumbs_down": "none",
            },
        },
        "notes": [],
        "launchers": [],
        **_load_core_defaults(),
    }


def _load_core_defaults() -> dict:
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    try:
        from geta_core.config_schema import build_default_core_config
        return build_default_core_config()
    except Exception:
        return {
            "permissions": {
                "files": "ask",
                "applications": "allow",
                "microphone": "ask",
                "camera": "ask",
                "screen_capture": "ask",
                "system_settings": "ask",
                "automation": "ask",
                "remote_devices": "deny",
                "cloud_sync": "ask",
            },
            "intelligence": {
                "default_tier": "Auto",
                "preserve_quality_over_latency": True,
                "allow_tool_execution": True,
                "default_tool_timeout_sec": 15.0,
                "max_history_turns": 16,
            },
        }


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    path = get_config_path()
    base = default_config()
    if not os.path.exists(path):
        return base
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            merged = _deep_merge(base, raw)
            raw_url = (merged.get("server_url") or "").strip().rstrip("/")
            if raw_url in ("", "http://127.0.0.1:8080") or (
                raw_url == CLOUDFLARE_GETA_URL and not raw.get("migrated_vercel_primary")
            ):
                merged["server_url"] = DEFAULT_GETA_URL
                merged["migrated_vercel_primary"] = True
                try:
                    save_config(merged)
                except Exception:
                    pass
            elif not raw.get("migrated_vercel_primary"):
                merged["migrated_vercel_primary"] = True
                try:
                    save_config(merged)
                except Exception:
                    pass
            if not raw.get("migrated_v76_var"):
                j_cfg = merged.setdefault("jarvis", {})
                j_cfg["auto_close_sec"] = 10
                if j_cfg.get("sensitivity") in (None, 0.34, 0.26):
                    j_cfg["sensitivity"] = 0.30
                if j_cfg.get("voice_name") in (None, "", "Fenrir"):
                    j_cfg["voice_name"] = "Aoede"
                if j_cfg.get("wake_label") in (None, "", "Geta", "Geta / گتا"):
                    j_cfg["wake_label"] = "Hey Geta / هی گتا"
                merged["migrated_v75_assistant"] = True
                merged["migrated_v76_var"] = True
                try:
                    save_config(merged)
                except Exception:
                    pass
            sched = merged["wallpaper"]["schedule"]
            for day_key, _, _ in DEFAULT_DAYS:
                slots = sched.get(day_key)
                if not isinstance(slots, list):
                    slots = []
                while len(slots) < 5:
                    slots.append(dict(DEFAULT_SLOTS[len(slots)]))
                sched[day_key] = slots[:5]
            return merged
    except Exception:
        pass
    return base


def save_config(cfg: dict) -> None:
    path = get_config_path()
    with _LOCK:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def get_launch_command() -> str:
    if getattr(sys, "frozen", False):
        exe = sys.executable
        return f'"{exe}" --tray'
    script = os.path.abspath(os.path.join(os.path.dirname(__file__), "main_desktop.py"))
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    if not os.path.exists(pyw):
        pyw = sys.executable
    return f'"{pyw}" "{script}" --tray'


def set_windows_autorun(enabled: bool) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Windows only"
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_launch_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True, "OK"
    except Exception as e:
        return False, str(e)


def is_windows_autorun_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except Exception:
        return False


def get_ordered_server_urls(cfg: dict | None = None) -> list[str]:
    """Return prioritized Geta Cloud endpoints: custom (if any) -> Vercel -> Cloudflare."""
    if cfg is None:
        cfg = load_config()
    raw = (cfg.get("server_url") or "").strip().rstrip("/")
    ordered: list[str] = []
    if raw.startswith("http") and raw not in DEFAULT_GETA_ENDPOINTS:
        ordered.append(raw)
    if raw in DEFAULT_GETA_ENDPOINTS and raw != VERCEL_GETA_URL:
        ordered.append(raw)
        for ep in DEFAULT_GETA_ENDPOINTS:
            if ep not in ordered:
                ordered.append(ep)
    else:
        for ep in DEFAULT_GETA_ENDPOINTS:
            if ep not in ordered:
                ordered.append(ep)
    return ordered
