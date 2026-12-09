# -*- coding: utf-8 -*-
"""Native Edge WebView2 host for Geta Desktop Studio (100% offline-capable)."""

import base64
import io
import os
import random
import socket
import sys

import webview
from PIL import Image

from api_client import GetaApiClient
from config import (
    DEFAULT_DAYS,
    DEFAULT_GETA_URL,
    get_app_data_dir,
    is_windows_autorun_enabled,
    load_config,
    save_config,
    set_windows_autorun,
)
from sys_tools import (
    SystemMetricsReader,
    cancel_shutdown,
    clean_windows_temp,
    get_startup_apps,
    get_wifi_profiles,
    launch_target,
    run_quick_action,
    schedule_shutdown,
    win_clipboard_get,
    win_clipboard_set,
)
from wallpaper_engine import apply_wallpaper

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def _studio_html_path() -> str:
    for base in (RESOURCE_DIR, APP_DIR):
        p = os.path.join(base, "assets", "studio.html")
        if os.path.exists(p):
            return p
    return ""


class StudioBridgeApi:
    """Python-to-JS bridge powering Geta Desktop Studio offline and online."""

    def __init__(self, ipc_port: int):
        self._ipc_port = ipc_port
        self._win = None
        self._metrics = SystemMetricsReader()

    def attach_window(self, win):
        self._win = win

    def _resolve_ipc_port(self) -> int:
        if self._ipc_port:
            return self._ipc_port
        pf = os.path.join(get_app_data_dir(), "ipc.port")
        if os.path.exists(pf):
            try:
                p = int(open(pf, "r", encoding="utf-8").read().strip())
                if p > 0:
                    self._ipc_port = p
                    return p
            except Exception:
                pass
        return 0

    def _send_ipc(self, cmd: str) -> bool:
        port = self._resolve_ipc_port()
        if not port:
            return False
        for attempt in range(2):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1.5) as s:
                    s.sendall((cmd + "\n").encode("utf-8"))
                return True
            except Exception:
                self._ipc_port = 0
                port = self._resolve_ipc_port()
                if not port:
                    break
        return False

    def get_state(self) -> dict:
        cfg = load_config()
        cfg["autorun"] = is_windows_autorun_enabled() or bool(cfg.get("autorun", False))
        return {
            "cfg": cfg,
            "days": DEFAULT_DAYS,
            "metrics": self._metrics.sample(),
            "startup_apps": get_startup_apps(),
        }

    def set_language(self, lang: str) -> dict:
        cfg = load_config()
        cfg["lang"] = "fa" if lang == "fa" else "en"
        save_config(cfg)
        return {"ok": True, "lang": cfg["lang"]}

    def get_metrics(self) -> dict:
        return self._metrics.sample()

    def update_widgets(self, patch: dict) -> dict:
        cfg = load_config()
        w = cfg.setdefault("widgets", {})
        for k, v in (patch or {}).items():
            w[k] = v
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        return {"ok": True, "widgets": w}

    def reset_widget_positions(self) -> dict:
        return self.update_widgets({
            "clock_pos": [48, 48],
            "market_pos": [48, 345],
            "sysmon_pos": [468, 48],
            "clock_scale": 1.0,
            "market_scale": 1.0,
            "sysmon_scale": 1.0,
            "clock_liquid": 0.85,
            "market_liquid": 0.95,
            "sysmon_liquid": 0.95,
        })

    def refresh_market_now(self) -> dict:
        self._send_ipc("REFRESH_MARKET")
        return {"ok": True}

    def update_wallpaper(self, wallpaper_cfg: dict) -> dict:
        cfg = load_config()
        cfg["wallpaper"] = wallpaper_cfg
        cfg["wallpaper"]["last_applied_key"] = ""
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        return {"ok": True}

    def pick_wallpaper_image(self) -> dict:
        if not self._win:
            return {"ok": False}
        res = self._win.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=("Image Files (*.png;*.jpg;*.jpeg;*.webp;*.bmp)",),
        )
        if res and len(res) > 0:
            path = res[0]
            return {"ok": True, "path": path, "name": os.path.basename(path), "preview": self.get_image_preview(path)}
        return {"ok": False}

    def get_image_preview(self, path: str) -> str:
        if not path or not os.path.isfile(path):
            return ""
        try:
            im = Image.open(path).convert("RGB")
            im.thumbnail((220, 130), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=80)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return ""

    def apply_wallpaper_now(self, path: str) -> dict:
        ok, msg = apply_wallpaper(path)
        return {"ok": ok, "message": msg}

    def shuffle_wallpaper_now(self) -> dict:
        cfg = load_config()
        sched = (cfg.get("wallpaper") or {}).get("schedule") or {}
        imgs = []
        for slots in sched.values():
            for s in slots or []:
                p = (s.get("image") or "").strip()
                if p and os.path.isfile(p):
                    imgs.append(p)
        if not imgs:
            return {"ok": False, "message": "No wallpaper images configured yet."}
        chosen = random.choice(imgs)
        ok, msg = apply_wallpaper(chosen)
        return {"ok": ok, "message": msg}

    # --- Windows Power & Utility Actions ---
    def clean_temp(self) -> dict:
        return clean_windows_temp()

    def set_shutdown_timer(self, minutes: int) -> dict:
        ok, msg = schedule_shutdown(minutes)
        return {"ok": ok, "message": msg}

    def abort_shutdown(self) -> dict:
        ok, msg = cancel_shutdown()
        return {"ok": ok, "message": msg}

    def quick_action(self, action: str) -> dict:
        ok, msg = run_quick_action(action)
        return {"ok": ok, "message": msg}

    def get_wifi_passwords(self) -> list:
        return get_wifi_profiles()

    def pick_launcher_app(self) -> dict:
        if not self._win:
            return {"ok": False}
        res = self._win.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=("Executables & Files (*.exe;*.lnk;*.bat;*.cmd;*.*)",),
        )
        if res and len(res) > 0:
            path = res[0]
            name = os.path.splitext(os.path.basename(path))[0]
            return {"ok": True, "name": name, "target": path}
        return {"ok": False}

    def save_launchers(self, launchers: list) -> dict:
        cfg = load_config()
        cfg["launchers"] = (launchers or [])[:24]
        save_config(cfg)
        return {"ok": True}

    def launch_app(self, target: str) -> dict:
        ok, msg = launch_target(target)
        return {"ok": ok, "message": msg}

    def notify_tray(self, title: str, msg: str) -> dict:
        self._send_ipc(f"NOTIFY:{title}|{msg}")
        return {"ok": True}

    def save_notes(self, notes: list) -> dict:
        cfg = load_config()
        cfg["notes"] = notes[:50]
        save_config(cfg)
        return {"ok": True}

    def read_clipboard(self) -> str:
        return win_clipboard_get()

    def copy_text(self, text: str) -> bool:
        return win_clipboard_set(text)

    def save_settings(self, server_url: str, autorun: bool, minimize_to_tray: bool) -> dict:
        cfg = load_config()
        cfg["server_url"] = (server_url or DEFAULT_GETA_URL).strip().rstrip("/")
        cfg["minimize_to_tray"] = bool(minimize_to_tray)
        ok_auto, msg_auto = set_windows_autorun(bool(autorun))
        cfg["autorun"] = bool(autorun) if ok_auto else False
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        return {"ok": True, "message": "Saved" if ok_auto else msg_auto, "startup_apps": get_startup_apps()}

    def test_main_server(self, url: str) -> dict:
        api = GetaApiClient(server_url=(url or DEFAULT_GETA_URL).strip())
        try:
            d = api.check_health()
            return {"ok": True, "message": f"Online: {d.get('service', 'Geta Cloud')}"}
        except Exception:
            return {"ok": False, "message": "Offline — Geta AI unreachable"}

    def open_geta_chat(self) -> dict:
        self._send_ipc("OPEN_GETA")
        return {"ok": True}

    def summon_jarvis(self) -> dict:
        self._send_ipc("OPEN_JARVIS")
        return {"ok": True}

    def get_jarvis_status(self) -> dict:
        import json as _json
        from jarvis_actions import OFFLINE_VOICE_PRESETS, load_file_commands
        from voice_engine import load_offline_voice_commands, load_wake_templates
        cfg = load_config()
        jcfg = cfg.get("jarvis") or {}
        tmpls = load_wake_templates()
        off_cmds = load_offline_voice_commands()
        file_cmds = load_file_commands()
        train_st = {}
        st_path = os.path.join(get_app_data_dir(), "wake_train_status.json")
        if os.path.exists(st_path):
            try:
                with open(st_path, "r", encoding="utf-8") as f:
                    train_st = _json.load(f)
            except Exception:
                pass
        mic_ok = True
        try:
            from PyQt6.QtMultimedia import QMediaDevices
            dev = QMediaDevices.defaultAudioInput()
            mic_ok = dev is not None and not dev.isNull()
        except Exception:
            mic_ok = True
        return {
            "jarvis": jcfg,
            "samples_count": len(tmpls),
            "labels": list(dict.fromkeys(t.get("label", "Hey Geta") for t in tmpls)),
            "offline_cmds_count": len(off_cmds),
            "offline_cmds": [{"id": c["id"], "label": c["label"], "action_key": c["action_key"], "action_param": c.get("action_param", "")} for c in off_cmds],
            "offline_presets": OFFLINE_VOICE_PRESETS,
            "file_cmds": file_cmds,
            "mic_available": mic_ok,
            "train_status": train_st,
        }

    def browse_command_file(self) -> dict:
        if not self._win:
            return {"ok": False}
        res = self._win.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=("All Files (*.*)",),
        )
        if res and len(res) > 0:
            fp = res[0]
            return {"ok": True, "path": fp, "name": os.path.basename(fp)}
        return {"ok": False}

    def add_file_command(self, phrase: str, file_path: str) -> dict:
        from jarvis_actions import add_file_command
        ok, msg, item = add_file_command(phrase, file_path)
        return {"ok": ok, "message": msg, "item": item}

    def delete_file_command(self, cmd_id: str) -> dict:
        from jarvis_actions import delete_file_command
        ok = delete_file_command(cmd_id)
        return {"ok": ok}

    def update_jarvis(self, patch: dict) -> dict:
        cfg = load_config()
        j = cfg.setdefault("jarvis", {})
        for k, v in (patch or {}).items():
            j[k] = v
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        return {"ok": True, "jarvis": j}

    def start_wake_training(self, label: str = "Hey Geta / هی گتا") -> dict:
        lbl = (label or "Hey Geta / هی گتا").strip()[:40]
        if not self._send_ipc(f"TRAIN_WAKE_WORD:{lbl}"):
            return {"ok": False, "message": "ابتدا Geta.exe را باز بگذارید تا سرویس پس‌زمینه متصل شود."}
        return {"ok": True, "message": "Recording for 1.7s... Say 'Hey Geta' now!"}

    def start_offline_cmd_training(self, action_key: str, action_param: str = "", label: str = "") -> dict:
        ak = (action_key or "").strip()[:40].replace("|", "")
        ap = (action_param or "").strip()[:420].replace("|", "")
        lbl = (label or os.path.basename(ap) or ap or ak).strip()[:45].replace("|", "")
        if not ak:
            return {"ok": False, "message": "یک دستور آفلاین انتخاب کنید."}
        if ak in ("open_app", "close_app") and not ap:
            return {"ok": False, "message": "نام برنامه دلخواه را بنویسید (مثلاً telegram یا notepad)."}
        if ak == "open_file" and (not ap or not os.path.exists(ap)):
            return {"ok": False, "message": "ابتدا فایل معتبر انتخاب کنید."}
        if not self._send_ipc(f"TRAIN_OFFLINE_CMD:{ak}|{ap}|{lbl}"):
            return {"ok": False, "message": "ابتدا Geta.exe را باز بگذارید تا سرویس پس‌زمینه متصل شود."}
        return {"ok": True, "message": f"Listening 1.7s for offline command '{lbl}'..."}

    def delete_offline_cmd(self, cmd_id: str) -> dict:
        from voice_engine import delete_offline_voice_command
        ok = delete_offline_voice_command(cmd_id)
        return {"ok": ok}

    def clear_offline_cmds(self) -> dict:
        from voice_engine import get_offline_commands_path
        p = get_offline_commands_path()
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
        self._send_ipc("CLEAR_OFFLINE_CMDS")
        return {"ok": True, "offline_cmds_count": 0}

    def run_offline_command_text(self, text: str) -> dict:
        from jarvis_actions import execute_jarvis_actions, try_offline_jarvis_command
        res = try_offline_jarvis_command(text or "", load_config().get("lang", "fa"))
        if res is None:
            return {"ok": False, "message": "دستور آفلاین شناخته نشد."}
        logs = execute_jarvis_actions(res.get("actions") or [], {"reload_config": lambda: self._send_ipc("RELOAD_CONFIG"), "open_geta": lambda: self._send_ipc("OPEN_GETA")})
        return {"ok": True, "reply": res.get("reply", ""), "logs": logs}

    def clear_wake_samples(self) -> dict:
        from voice_engine import get_wake_samples_path
        p = get_wake_samples_path()
        if os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
        self._send_ipc("CLEAR_WAKE_WORDS")
        return {"ok": True, "samples_count": 0}

    # ---- VAR (Visual Action Replay) Studio API ----
    def list_vars(self) -> dict:
        from var_engine import list_var_recordings
        state = {"mode": "idle", "info": ""}
        st_p = os.path.join(get_app_data_dir(), "var_state.json")
        if os.path.exists(st_p):
            try:
                import json as _json
                with open(st_p, "r", encoding="utf-8") as f:
                    state = _json.load(f)
            except Exception:
                pass
        return {"ok": True, "vars": list_var_recordings(), "state": state}

    def start_var_record(self) -> dict:
        ok = self._send_ipc("VAR_START")
        return {"ok": ok, "message": "VAR Recording started (Alt+M to stop)." if ok else "سرویس Geta در پس‌زمینه فعال نیست."}

    def stop_var_record(self) -> dict:
        ok = self._send_ipc("VAR_STOP")
        return {"ok": ok, "message": "VAR stopped." if ok else "سرویس Geta در پس‌زمینه فعال نیست."}

    def play_var(self, var_id: str, speed: float = 1.0) -> dict:
        if self._win:
            try:
                self._win.minimize()
            except Exception:
                pass
        ok = self._send_ipc(f"VAR_PLAY:{var_id}|{speed}")
        return {"ok": ok, "message": "Playing VAR (Alt+M to abort)..." if ok else "سرویس Geta در پس‌زمینه فعال نیست."}

    def rename_var(self, var_id: str, new_name: str) -> dict:
        from var_engine import rename_var_recording
        ok, msg = rename_var_recording(var_id, new_name)
        return {"ok": ok, "message": msg}

    def delete_var(self, var_id: str) -> dict:
        from var_engine import delete_var_recording
        ok, msg = delete_var_recording(var_id)
        return {"ok": ok, "message": msg}

    # ---- Offline Background Webcam Hand-Gesture Studio API ----
    def get_webcam_status(self) -> dict:
        import json as _json
        from webcam_engine import GESTURE_DEFS, WEBCAM_ACTIONS, load_custom_gestures
        cfg = load_config()
        wcfg = cfg.get("webcam") or {}
        st = {"enabled": bool(wcfg.get("enabled", False)), "active": False, "gesture": "none", "gesture_label": "", "action": "none", "confidence": 0.0, "error": "", "preview_port": 0}
        st_p = os.path.join(get_app_data_dir(), "webcam_state.json")
        if os.path.exists(st_p):
            try:
                with open(st_p, "r", encoding="utf-8") as f:
                    loaded = _json.load(f)
                if isinstance(loaded, dict):
                    st.update(loaded)
            except Exception:
                pass
        raw_customs = load_custom_gestures()
        customs = [
            {
                "id": c["id"],
                "name": c["name"],
                "action": c["action"],
                "cal_key": c.get("cal_key", ""),
                "frames": len(c.get("prototypes") or []),
            }
            for c in raw_customs
        ]
        cal_keys = [c.get("cal_key") for c in raw_customs if c.get("cal_key")]
        return {
            "ok": True,
            "webcam": wcfg,
            "status": st,
            "gestures": GESTURE_DEFS,
            "actions": WEBCAM_ACTIONS,
            "custom_gestures": customs,
            "calibration_done": bool(wcfg.get("calibration_done", False)),
            "calibrated_keys": cal_keys,
        }

    def get_webcam_preview(self) -> dict:
        import json as _json
        import urllib.request
        st_p = os.path.join(get_app_data_dir(), "webcam_state.json")
        port = 0
        if os.path.exists(st_p):
            try:
                with open(st_p, "r", encoding="utf-8") as f:
                    port = int((_json.load(f) or {}).get("preview_port") or 0)
            except Exception:
                port = 0
        if port > 0:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/frame.json", timeout=0.6) as resp:
                    return _json.loads(resp.read().decode("utf-8"))
            except Exception:
                pass
        self._send_ipc("WEBCAM_PREVIEW_PING")
        return {"ok": False, "img": "", "status": self.get_webcam_status()["status"], "recording": {"state": "idle"}}

    def stop_webcam_preview(self) -> dict:
        self._send_ipc("WEBCAM_PREVIEW_OFF")
        return {"ok": True}

    def start_webcam_record(self, name: str, action: str, cal_key: str = "") -> dict:
        clean_name = (name or "My Gesture").replace("|", " ").replace(":", " ").strip()[:40]
        clean_act = (action or "none").replace("|", "").replace(":", "").strip()[:40]
        clean_cal = (cal_key or "").replace("|", "").replace(":", "").strip()[:32]
        ok = self._send_ipc(f"WEBCAM_RECORD:{clean_name}|{clean_act}|{clean_cal}")
        return {"ok": ok, "message": f"Hold pose for '{clean_name}'..." if ok else "سرویس Geta در پس‌زمینه باز نیست."}

    def update_custom_gesture_action(self, cid: str, action: str) -> dict:
        from webcam_engine import load_custom_gestures, save_custom_gestures
        items = load_custom_gestures()
        found = False
        for it in items:
            if it["id"] == cid:
                it["action"] = str(action or "none")
                found = True
        if found:
            save_custom_gestures(items)
            self._send_ipc("WEBCAM_RELOAD_CUSTOM")
        return {"ok": found}

    def delete_custom_gesture(self, cid: str) -> dict:
        from webcam_engine import load_custom_gestures, save_custom_gestures
        items = [it for it in load_custom_gestures() if it["id"] != cid]
        save_custom_gestures(items)
        self._send_ipc("WEBCAM_RELOAD_CUSTOM")
        return {"ok": True}

    def clear_custom_gestures(self) -> dict:
        from webcam_engine import save_custom_gestures
        save_custom_gestures([])
        self._send_ipc("WEBCAM_RELOAD_CUSTOM")
        return {"ok": True}

    def update_webcam(self, patch: dict) -> dict:
        cfg = load_config()
        w = cfg.setdefault("webcam", {})
        for k, v in (patch or {}).items():
            if k == "mappings" and isinstance(v, dict):
                m = w.setdefault("mappings", {})
                for gk, ak in v.items():
                    m[str(gk)] = str(ak)
            else:
                w[k] = v
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        if patch and patch.get("enabled") is False:
            self._send_ipc("WEBCAM_PREVIEW_OFF")
        return {"ok": True, "webcam": w}

    def reset_webcam_defaults(self) -> dict:
        from config import default_config
        cfg = load_config()
        cfg["webcam"] = default_config()["webcam"]
        save_config(cfg)
        self._send_ipc("RELOAD_CONFIG")
        return {"ok": True, "webcam": cfg["webcam"]}

    # ---- Geta Desktop 2.0 & Ecosystem Bridge APIs ----
    def desktop2_spotlight(self, query: str = "") -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, "results": rt["desktop2"].spotlight.search(query)}

    def desktop2_network_doctor(self) -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, **rt["desktop2"].network_doctor.diagnose()}

    def desktop2_spaces(self) -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, "spaces": rt["desktop2"].spaces.list_spaces()}

    def desktop2_clipboard_search(self, query: str = "") -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, "items": rt["desktop2"].clipboard.search(query)}

    def desktop2_timeline(self, limit: int = 30) -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, "events": rt["desktop2"].timeline(limit=limit)}

    def desktop2_permissions(self) -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        return {"ok": True, "policies": rt["permissions"].get_all_policies()}

    def desktop2_set_permission(self, scope: str, level: str) -> dict:
        from jarvis_actions import get_phase3_runtime
        rt = get_phase3_runtime()
        rt["permissions"].set_policy(scope, level, persist=True)
        return {"ok": True, "policies": rt["permissions"].get_all_policies()}


def run_studio_window(ipc_port: int = 0, initial_tab: str = "widgets", icon_path: str = ""):
    from prereqs import ensure_webview2_installed
    ensure_webview2_installed()
    html_path = _studio_html_path()
    if not html_path:
        raise FileNotFoundError("assets/studio.html not found")

    profile_dir = os.path.join(get_app_data_dir(), "webview_studio_profile")
    os.makedirs(profile_dir, exist_ok=True)
    os.environ.setdefault("WEBVIEW2_USER_DATA_FOLDER", profile_dir)

    api = StudioBridgeApi(ipc_port)
    win = webview.create_window(
        title="Geta Desktop Studio",
        url=html_path,
        js_api=api,
        width=1200,
        height=790,
        min_size=(880, 560),
        background_color="#000000",
        text_select=True,
    )
    api.attach_window(win)

    def _on_loaded():
        try:
            win.evaluate_js(
                f"window.__INITIAL_TAB__ = '{initial_tab}'; "
                f"if (window.switchTab) window.switchTab('{initial_tab}'); "
                f"if (window.init) window.init();"
            )
        except Exception:
            pass

    win.events.loaded += _on_loaded

    start_kwargs = {
        "gui": "edgechromium",
        "private_mode": False,
        "storage_path": profile_dir,
    }
    if icon_path and os.path.exists(icon_path):
        start_kwargs["icon"] = icon_path

    webview.start(**start_kwargs)
