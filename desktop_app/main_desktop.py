# -*- coding: utf-8 -*-
"""Geta AI Native Windows Desktop Suite — Alt+G Hotkey, WebView2 Geta UI, Desktop Studio & Liquid Glass Widgets."""

import ctypes
from ctypes import wintypes
import os
import socket
import subprocess
import sys
import threading
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)


def _boot_log(msg: str):
    try:
        os.makedirs(os.path.expanduser(r"~\.geta_desktop"), exist_ok=True)
        with open(os.path.expanduser(r"~\.geta_desktop\startup.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _log_excepthook(exc_type, exc_val, exc_tb):
    _boot_log("UNCAUGHT: " + "".join(traceback.format_exception(exc_type, exc_val, exc_tb)))


sys.excepthook = _log_excepthook

from config import get_app_data_dir, load_config, save_config


def _resolve_icon_path() -> str:
    for candidate in (
        os.path.join(RESOURCE_DIR, "assets", "geta.ico"),
        os.path.join(APP_DIR, "assets", "geta.ico"),
    ):
        if os.path.exists(candidate):
            return candidate
    return ""


def _parse_arg_val(flag: str, default: str = "") -> str:
    if flag in sys.argv:
        try:
            return sys.argv[sys.argv.index(flag) + 1]
        except Exception:
            pass
    return default


# Child Mode 1: Main Geta Web UI (https://ai-geta.vercel.app -> Cloudflare fallback -> Offline UI)
if "--webview" in sys.argv:
    ipc_port = int(_parse_arg_val("--ipc-port", "0") or 0)
    from webview_host import run_webview_window

    run_webview_window(ipc_port=ipc_port, icon_path=_resolve_icon_path())
    sys.exit(0)

# Child Mode 2: Geta Desktop Studio
if "--studio" in sys.argv:
    ipc_port = int(_parse_arg_val("--ipc-port", "0") or 0)
    tab = _parse_arg_val("--tab", "widgets")
    from studio_host import run_studio_window

    run_studio_window(ipc_port=ipc_port, initial_tab=tab, icon_path=_resolve_icon_path())
    sys.exit(0)

# Uninstall mode
if "--uninstall" in sys.argv:
    try:
        from config import set_windows_autorun
        set_windows_autorun(False)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import winreg
            subprocess.run(["taskkill", "/F", "/IM", "Geta.exe"], capture_output=True)
            for p in (
                os.path.join(os.environ.get("USERPROFILE", ""), "Desktop", "Geta AI.lnk"),
                os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Geta AI.lnk"),
            ):
                if os.path.exists(p):
                    os.remove(p)
            install_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else ""
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\GetaAI", 0, winreg.KEY_READ) as uk:
                    val, _ = winreg.QueryValueEx(uk, "InstallLocation")
                    if val:
                        install_dir = val
            except Exception:
                pass
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\GetaAI")
            except Exception:
                pass
            if not install_dir:
                install_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "GetaAI")
            subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 3 > nul & rmdir /s /q "{install_dir}"', shell=True)
        except Exception:
            pass
    sys.exit(0)


from PyQt6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMenu, QSystemTrayIcon, QWidget

from api_client import GetaApiClient
from icon_gen import generate_ico, render_geta_image
from wallpaper_engine import WallpaperScheduler
from jarvis_island import JarvisIslandWindow
from var_engine import VarManager
from voice_engine import AudioReplyPlayer, VoiceCaptureEngine, get_wake_samples_path
from webcam_engine import WebcamGestureEngine
from widgets import (
    CLOCK_STYLES,
    CLOCK_THEMES,
    ClockGlassWidget,
    MarketGlassWidget,
    SystemMonitorGlassWidget,
)

WM_HOTKEY = 0x0312
HOTKEY_ID_ALT_G = 1
HOTKEY_ID_ALT_D = 2
HOTKEY_ID_ALT_SPACE = 3
HOTKEY_ID_ALT_N = 4
HOTKEY_ID_ALT_M = 5
HOTKEY_ID_ALT_0 = 6
HOTKEY_ID_ALT_9 = 7
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_G = 0x47
VK_D = 0x44
VK_SPACE = 0x20
VK_N = 0x4E
VK_M = 0x4D
VK_0 = 0x30
VK_9 = 0x39


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, handlers: dict[int, object]):
        super().__init__()
        self._handlers = handlers

    def nativeEventFilter(self, eventType, message):
        if sys.platform == "win32" and eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                cb = self._handlers.get(msg.wParam)
                if cb is not None:
                    cb()
                    return True, 0
        return False, 0


class VarHudPill(QWidget):
    """Non-blocking sleek Red-Black HUD pill while VAR records (Alt+N) or replays (Alt+M stop)."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._mode = "idle"
        self._t0 = 0.0
        self._label_txt = ""

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 7, 14, 7)
        lay.setSpacing(8)
        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("color:#ef4444; font-size:12px; background:transparent;")
        self.lbl_text = QLabel("VAR")
        self.lbl_text.setStyleSheet("color:#fff1f2; font-size:11.5px; font-weight:700; font-family:'Segoe UI', Tahoma; background:transparent;")
        lay.addWidget(self.lbl_dot)
        lay.addWidget(self.lbl_text)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._tick)
        self._toast_tmr = QTimer(self)
        self._toast_tmr.setSingleShot(True)
        self._toast_tmr.timeout.connect(self._hide_toast)

    def show_toast(self, text: str, ok: bool = True, duration_ms: int = 1600):
        """Show a brief top-right toggle pill without interrupting active VAR recording/playback."""
        if self._mode in ("recording", "playing"):
            return
        self._mode = "toast"
        self.lbl_dot.setText("●")
        self.lbl_dot.setStyleSheet(f"color:#{'4ade80' if ok else 'f87171'}; font-size:12px; background:transparent;")
        self.lbl_text.setText(text)
        self.adjustSize()
        screen = QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else None
        if geo:
            self.move(geo.right() - self.width() - 18, geo.top() + 16)
        self.show()
        self.raise_()
        self._toast_tmr.start(max(400, int(duration_ms)))

    def _hide_toast(self):
        if self._mode == "toast":
            self._mode = "idle"
            self.hide()

    def show_mode(self, mode: str, text: str = ""):
        import time as _time
        self._toast_tmr.stop()
        mode_changed = (mode != self._mode)
        self._mode = mode
        self._label_txt = text
        if mode in ("recording", "playing"):
            if mode_changed:
                self._t0 = _time.monotonic()
            self._tick()
            if not self._tmr.isActive():
                self._tmr.start(350)
            screen = QApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
            self.adjustSize()
            if geo:
                self.move(geo.right() - self.width() - 18, geo.top() + 16)
            self.show()
            self.raise_()
        else:
            self._tmr.stop()
            self.hide()

    def _tick(self):
        import time as _time
        el = int(max(0, _time.monotonic() - self._t0))
        mm, ss = divmod(el, 60)
        if self._mode == "recording":
            self.lbl_dot.setText("●" if (el % 2 == 0) else "○")
            self.lbl_dot.setStyleSheet("color:#ef4444; font-size:12px; background:transparent;")
            self.lbl_text.setText(f"VAR REC  {mm:02d}:{ss:02d}  (Alt+M Save)")
        elif self._mode == "playing":
            self.lbl_dot.setText("▶")
            self.lbl_dot.setStyleSheet("color:#fda4af; font-size:11px; background:transparent;")
            step_hint = self._label_txt[:34] if self._label_txt else "VAR PLAY"
            self.lbl_text.setText(f"{step_hint}  {mm:02d}:{ss:02d}  (Alt+M Stop)")
        self.adjustSize()
        screen = QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else None
        if geo:
            self.move(geo.right() - self.width() - 18, geo.top() + 16)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r.x(), r.y(), r.width(), r.height(), 16, 16)
        p.fillPath(path, QColor(12, 4, 7, 232))
        p.setPen(QPen(QColor(239, 68, 68, 210), 1.4))
        p.drawPath(path)


def _bring_window_front(title_prefix: str, target_pid: int = 0) -> bool:
    """Find a visible top-level window by title prefix or PID, restore if minimized, and bring to front."""
    if sys.platform != "win32":
        return False
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        matched = [0]
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lp):
            if not u32.IsWindowVisible(hwnd):
                return True
            if target_pid:
                pid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == target_pid and u32.GetWindowTextLengthW(hwnd) > 0:
                    matched[0] = hwnd
                    return False
            ln = u32.GetWindowTextLengthW(hwnd)
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                u32.GetWindowTextW(hwnd, buf, ln + 1)
                if buf.value.startswith(title_prefix):
                    matched[0] = hwnd
                    return False
            return True

        u32.EnumWindows(WNDENUMPROC(_cb), 0)
        hwnd = matched[0]
        if hwnd:
            u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            fg = u32.GetForegroundWindow()
            cur_tid = k32.GetCurrentThreadId()
            fg_tid = u32.GetWindowThreadProcessId(fg, None) if fg else 0
            if fg_tid and fg_tid != cur_tid:
                u32.AttachThreadInput(fg_tid, cur_tid, True)
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
                u32.AttachThreadInput(fg_tid, cur_tid, False)
            else:
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def _ipc_port_file() -> str:
    return os.path.join(get_app_data_dir(), "ipc.port")


def _try_notify_running_instance(cmd: str) -> bool:
    pf = _ipc_port_file()
    if not os.path.exists(pf):
        return False
    try:
        with open(pf, "r", encoding="utf-8") as f:
            port = int(f.read().strip())
        with socket.create_connection(("127.0.0.1", port), timeout=1.0) as s:
            s.sendall((cmd + "\n").encode("utf-8"))
        return True
    except Exception:
        return False


def _ensure_single_instance() -> bool:
    if sys.platform != "win32":
        return True
    try:
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\GetaDesktopSuiteMutex_v5")
        err = ctypes.windll.kernel32.GetLastError()
        sys._geta_mutex = mutex
        return err != 183
    except Exception:
        return True


def _resolve_icon() -> QIcon:
    ico_path = _resolve_icon_path()
    if not ico_path:
        fallback_ico = os.path.join(APP_DIR, "assets", "geta.ico")
        try:
            generate_ico(fallback_ico)
            ico_path = fallback_ico
        except Exception:
            pass
    if ico_path and os.path.exists(ico_path):
        return QIcon(ico_path)
    return QIcon(QPixmap.fromImage(render_geta_image(128)))


class GetaDesktopDaemon(QObject):
    """Background daemon: Alt+G Hotkey, System Tray, 3 Liquid Glass Widgets & 7x5 Wallpaper Scheduler."""

    ipc_command = pyqtSignal(str)

    def __init__(self, app_icon: QIcon):
        super().__init__()
        self._webview_proc = None
        self._webview_spawn_ts = 0.0
        self._studio_proc = None
        self._studio_spawn_ts = 0.0
        self._ipc_port = 0

        self.cfg = load_config()
        self.api = GetaApiClient(server_url=self.cfg.get("server_url", ""))

        self.ipc_command.connect(self._handle_ipc_command)
        self._start_ipc_server()
        self._init_widgets()
        self._init_wallpaper_scheduler()
        self._init_jarvis()
        self._init_var()
        self._init_webcam()
        self._init_tray(app_icon)
        self._apply_widget_config()
        self._register_alt_g()
        self._write_train_status({"state": "idle", "ok": True, "message": "", "count": 0})

    def _register_alt_g(self):
        if sys.platform != "win32":
            return
        self._hotkey_win = QWidget()
        hwnd = int(self._hotkey_win.winId())
        hotkey_table = (
            (HOTKEY_ID_ALT_G, VK_G, self.open_geta_webview),
            (HOTKEY_ID_ALT_D, VK_D, lambda: self.open_studio("widgets")),
            (HOTKEY_ID_ALT_SPACE, VK_SPACE, self.toggle_jarvis),
            (HOTKEY_ID_ALT_N, VK_N, self.start_var_record),
            (HOTKEY_ID_ALT_M, VK_M, self.stop_var_or_playback),
            (HOTKEY_ID_ALT_0, VK_0, self._toggle_jarvis_master),
            (HOTKEY_ID_ALT_9, VK_9, self._toggle_webcam_master),
        )
        handlers: dict[int, object] = {}
        for hid, vk, fn in hotkey_table:
            ctypes.windll.user32.RegisterHotKey(hwnd, hid, MOD_ALT | MOD_NOREPEAT, vk)
            handlers[hid] = fn
        self._hotkey_filter = _HotkeyFilter(handlers)
        QApplication.instance().installNativeEventFilter(self._hotkey_filter)

    def get_cfg(self) -> dict:
        return self.cfg

    def save_cfg(self, new_cfg: dict):
        self.cfg = new_cfg
        save_config(self.cfg)

    def _start_ipc_server(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(10)
        self._ipc_port = srv.getsockname()[1]
        self._ipc_sock = srv
        try:
            with open(_ipc_port_file(), "w", encoding="utf-8") as f:
                f.write(str(self._ipc_port))
        except Exception:
            pass

        def _accept_loop():
            while True:
                try:
                    conn, _ = srv.accept()
                except Exception:
                    break
                try:
                    data = conn.recv(1024).decode("utf-8", errors="ignore").strip()
                    if data:
                        for line in data.splitlines():
                            if line.strip():
                                self.ipc_command.emit(line.strip())
                except Exception:
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

        threading.Thread(target=_accept_loop, daemon=True).start()

    def _handle_ipc_command(self, cmd: str):
        _boot_log(f"ipc cmd={cmd}")
        try:
            if cmd == "OPEN_GETA":
                self.open_geta_webview()
            elif cmd.startswith("OPEN_TOOLS"):
                tab = cmd.split(":", 1)[1] if ":" in cmd else "widgets"
                self.open_studio(tab)
            elif cmd == "RELOAD_CONFIG":
                self.cfg = load_config()
                for name, fn in (
                    ("api", lambda: self.api.update_connection(self.cfg.get("server_url", ""))),
                    ("widgets", self._apply_widget_config),
                    ("wp", self.wp_scheduler.tick),
                    ("jarvis", self._reload_jarvis_config),
                    ("webcam", self._reload_webcam_config),
                ):
                    try:
                        fn()
                    except Exception as _re:
                        _boot_log(f"RELOAD_CONFIG {name} err: {_re}")
                _boot_log(f"RELOAD_CONFIG done webcam_en={(self.cfg.get('webcam') or {}).get('enabled')}")
            elif cmd == "OPEN_JARVIS":
                self.summon_jarvis("Shortcut")
            elif cmd.startswith("TRAIN_WAKE_WORD"):
                lbl = cmd.split(":", 1)[1] if ":" in cmd else "Hey Geta / هی گتا"
                self._write_train_status({"state": "recording", "ok": False, "message": "Listening for sample...", "count": 0})
                self.voice_engine.start_training_capture(lbl, duration_sec=1.65)
            elif cmd.startswith("TRAIN_OFFLINE_CMD:"):
                parts = cmd.split(":", 1)[1].split("|", 2)
                ak = parts[0] if len(parts) > 0 else ""
                ap = parts[1] if len(parts) > 1 else ""
                lbl = parts[2] if len(parts) > 2 else ak
                self._write_train_status({"state": "recording", "ok": False, "message": f"Listening for '{lbl}'...", "count": 0})
                self.voice_engine.start_training_capture(lbl, duration_sec=1.75, action_key=ak, action_param=ap)
            elif cmd == "CLEAR_OFFLINE_CMDS":
                self._write_train_status({"state": "done", "ok": True, "message": "Cleared offline voice commands.", "count": 0})
            elif cmd == "CLEAR_WAKE_WORDS":
                p = get_wake_samples_path()
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
                self.voice_engine.reload_templates()
                self._write_train_status({"state": "done", "ok": True, "message": "Cleared all custom voice samples.", "count": 0})
            elif cmd == "REFRESH_MARKET":
                self.market_widget.refresh_now()
            elif cmd == "WEBCAM_PREVIEW_PING":
                if hasattr(self, "webcam_engine"):
                    self.webcam_engine.ping_preview(2.5)
                    self._write_webcam_state()
            elif cmd == "WEBCAM_PREVIEW_OFF":
                if hasattr(self, "webcam_engine"):
                    self.webcam_engine.stop_preview_now()
                    self._write_webcam_state()
            elif cmd.startswith("WEBCAM_RECORD:"):
                body = cmd.split(":", 1)[1]
                parts = body.split("|", 2)
                rname = parts[0] if len(parts) > 0 else "My Gesture"
                ract = parts[1] if len(parts) > 1 else "none"
                rcal = parts[2] if len(parts) > 2 else ""
                if hasattr(self, "webcam_engine"):
                    self.webcam_engine.start_recording_pose(rname, ract, duration_sec=1.6, cal_key=rcal)
                    self._write_webcam_state()
            elif cmd == "WEBCAM_RELOAD_CUSTOM":
                if hasattr(self, "webcam_engine"):
                    self.webcam_engine.reload_custom_gestures()
            elif cmd == "VAR_START":
                self.start_var_record()
            elif cmd == "VAR_STOP":
                self.stop_var_or_playback()
            elif cmd.startswith("VAR_PLAY:"):
                parts = cmd.split(":", 1)[1].split("|", 1)
                vid = parts[0]
                spd = float(parts[1]) if len(parts) > 1 and parts[1] else 1.0
                self.var_mgr.start_playback(vid, speed=spd, initial_delay=1.2)
            elif cmd.startswith("NOTIFY:"):
                body = cmd[7:]
                title, msg = body.split("|", 1) if "|" in body else ("Geta AI", body)
                self.tray.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Information, 3000)
        except Exception as _ie:
            _boot_log(f"ipc handler err: {_ie}")

    def _spawn_child(self, args: list):
        if getattr(sys, "frozen", False):
            cmd = [sys.executable] + args
        else:
            cmd = [sys.executable, os.path.abspath(__file__)] + args
        return subprocess.Popen(cmd)

    def open_geta_webview(self):
        import time as _time
        if self._webview_proc is not None and self._webview_proc.poll() is None:
            if _bring_window_front("Geta AI", target_pid=self._webview_proc.pid):
                return
            if (_time.monotonic() - self._webview_spawn_ts) < 3.5:
                return
            # Stuck/hidden orphan webview proc -> terminate cleanly and respawn
            try:
                self._webview_proc.terminate()
            except Exception:
                pass
        self._webview_spawn_ts = _time.monotonic()
        self._webview_proc = self._spawn_child(["--webview", "--ipc-port", str(self._ipc_port)])

    def open_studio(self, tab: str = "widgets"):
        import time as _time
        if self._studio_proc is not None and self._studio_proc.poll() is None:
            if _bring_window_front("Geta Desktop Studio", target_pid=self._studio_proc.pid):
                return
            if (_time.monotonic() - self._studio_spawn_ts) < 3.5:
                return
            try:
                self._studio_proc.terminate()
            except Exception:
                pass
        self._studio_spawn_ts = _time.monotonic()
        self._studio_proc = self._spawn_child(["--studio", "--ipc-port", str(self._ipc_port), "--tab", tab])

    def _init_widgets(self):
        w = self.cfg.get("widgets", {})
        self.clock_widget = ClockGlassWidget(
            style=w.get("clock_style", "style1"),
            theme=w.get("clock_theme", "breaking_bad"),
            on_top=bool(w.get("clock_on_top", False)),
            use_24h=bool(w.get("clock_24h", False)),
            opacity=float(w.get("clock_opacity", 0.94)),
            liquid=float(w.get("clock_liquid", 0.85)),
            scale=float(w.get("clock_scale", 1.0)),
        )
        cpos = w.get("clock_pos") or [48, 48]
        self.clock_widget.move(int(cpos[0]), int(cpos[1]))
        self.clock_widget.position_changed.connect(lambda x, y: self._save_widget_pref("clock_pos", [x, y]))
        self.clock_widget.theme_changed.connect(lambda k: self._save_widget_pref("clock_theme", k))
        self.clock_widget.style_changed.connect(lambda k: self._save_widget_pref("clock_style", k))
        self.clock_widget.pin_toggled.connect(lambda p: self._save_widget_pref("clock_on_top", p))
        self.clock_widget.hide_requested.connect(lambda: self._set_widget_enabled("clock_enabled", False))
        self.clock_widget.tools_requested.connect(lambda: self.open_studio("widgets"))

        self.market_widget = MarketGlassWidget(
            fetch_fn=lambda: self.api.fetch_market("24h"),
            theme=w.get("market_theme", "bull_bear"),
            refresh_sec=int(w.get("market_refresh_sec", 45)),
            on_top=bool(w.get("market_on_top", False)),
            opacity=float(w.get("market_opacity", 0.94)),
            liquid=float(w.get("market_liquid", 0.95)),
            scale=float(w.get("market_scale", 1.0)),
        )
        mpos = w.get("market_pos") or [48, 345]
        self.market_widget.move(int(mpos[0]), int(mpos[1]))
        self.market_widget.position_changed.connect(lambda x, y: self._save_widget_pref("market_pos", [x, y]))
        self.market_widget.theme_changed.connect(lambda k: self._save_widget_pref("market_theme", k))
        self.market_widget.pin_toggled.connect(lambda p: self._save_widget_pref("market_on_top", p))
        self.market_widget.hide_requested.connect(lambda: self._set_widget_enabled("market_enabled", False))
        self.market_widget.tools_requested.connect(lambda: self.open_studio("widgets"))

        self.sysmon_widget = SystemMonitorGlassWidget(
            on_top=bool(w.get("sysmon_on_top", False)),
            opacity=float(w.get("sysmon_opacity", 0.92)),
            liquid=float(w.get("sysmon_liquid", 0.95)),
            scale=float(w.get("sysmon_scale", 1.0)),
        )
        spos = w.get("sysmon_pos") or [468, 48]
        self.sysmon_widget.move(int(spos[0]), int(spos[1]))
        self.sysmon_widget.position_changed.connect(lambda x, y: self._save_widget_pref("sysmon_pos", [x, y]))
        self.sysmon_widget.pin_toggled.connect(lambda p: self._save_widget_pref("sysmon_on_top", p))
        self.sysmon_widget.hide_requested.connect(lambda: self._set_widget_enabled("sysmon_enabled", False))
        self.sysmon_widget.tools_requested.connect(lambda: self.open_studio("widgets"))

    def _apply_widget_config(self):
        w = self.cfg.get("widgets", {})
        self.clock_widget.set_style(w.get("clock_style", "style1"))
        self.clock_widget.set_theme(w.get("clock_theme", "breaking_bad"))
        self.clock_widget.set_24h(bool(w.get("clock_24h", False)))
        self.clock_widget.set_on_top(bool(w.get("clock_on_top", False)))
        self.clock_widget.set_glass_opacity(float(w.get("clock_opacity", 0.94)))
        self.clock_widget.set_liquid_intensity(float(w.get("clock_liquid", 0.85)))
        self.clock_widget.set_widget_scale(float(w.get("clock_scale", 1.0)))
        cpos = w.get("clock_pos") or [48, 48]
        self.clock_widget.move(int(cpos[0]), int(cpos[1]))
        self.clock_widget.set_desktop_enabled(bool(w.get("clock_enabled", True)))

        self.market_widget.set_theme(w.get("market_theme", "bull_bear"))
        self.market_widget.set_on_top(bool(w.get("market_on_top", False)))
        self.market_widget.set_refresh_interval(int(w.get("market_refresh_sec", 45)))
        self.market_widget.set_glass_opacity(float(w.get("market_opacity", 0.94)))
        self.market_widget.set_liquid_intensity(float(w.get("market_liquid", 0.95)))
        self.market_widget.set_widget_scale(float(w.get("market_scale", 1.0)))
        mpos = w.get("market_pos") or [48, 345]
        self.market_widget.move(int(mpos[0]), int(mpos[1]))
        self.market_widget.set_desktop_enabled(bool(w.get("market_enabled", True)))

        self.sysmon_widget.set_on_top(bool(w.get("sysmon_on_top", False)))
        self.sysmon_widget.set_glass_opacity(float(w.get("sysmon_opacity", 0.92)))
        self.sysmon_widget.set_liquid_intensity(float(w.get("sysmon_liquid", 0.95)))
        self.sysmon_widget.set_widget_scale(float(w.get("sysmon_scale", 1.0)))
        spos = w.get("sysmon_pos") or [468, 48]
        self.sysmon_widget.move(int(spos[0]), int(spos[1]))
        self.sysmon_widget.set_desktop_enabled(bool(w.get("sysmon_enabled", True)))

    def _save_widget_pref(self, key: str, value):
        self.cfg["widgets"][key] = value
        save_config(self.cfg)

    def _set_widget_enabled(self, key: str, enabled: bool):
        self.cfg["widgets"][key] = enabled
        save_config(self.cfg)
        self._apply_widget_config()

    def _init_wallpaper_scheduler(self):
        self.wp_scheduler = WallpaperScheduler(
            self.get_cfg,
            self.save_cfg,
            on_applied=lambda msg: self.tray.showMessage("Geta Wallpaper", msg, QSystemTrayIcon.MessageIcon.Information, 2500)
            if hasattr(self, "tray")
            else None,
        )
        self._wp_timer = QTimer(self)
        self._wp_timer.timeout.connect(self.wp_scheduler.tick)
        self._wp_timer.start(20_000)
        QTimer.singleShot(1500, self.wp_scheduler.tick)

    def _init_jarvis(self):
        jcfg = self.cfg.get("jarvis") or {}
        self.audio_player = AudioReplyPlayer(self)
        self.voice_engine = VoiceCaptureEngine(
            self,
            standby_enabled=bool(jcfg.get("enabled", True)),
            default_geta_enabled=bool(jcfg.get("default_geta_wake", True)),
            sensitivity=float(jcfg.get("sensitivity", 0.30)),
        )
        callbacks = {
            "reload_config": lambda: self._handle_ipc_command("RELOAD_CONFIG"),
            "open_studio": self.open_studio,
            "open_geta": self.open_geta_webview,
            "apply_wallpaper": lambda: self.wp_scheduler.tick(),
            "shuffle_wallpaper": lambda: self.wp_scheduler.shuffle_now(),
        }
        self.jarvis_island = JarvisIslandWindow(host_callbacks=callbacks, audio_player=self.audio_player)
        callbacks["set_dictation_target"] = self.jarvis_island.set_dictation_target

        self.voice_engine.level_changed.connect(self.jarvis_island.set_audio_level)
        self.voice_engine.wake_triggered.connect(self._on_wake_triggered)
        self.voice_engine.command_audio_ready.connect(self._on_voice_command_audio)
        self.voice_engine.command_no_speech.connect(self.jarvis_island.handle_no_speech)
        self.voice_engine.training_finished.connect(self._on_training_finished)
        self.audio_player.speaking_started.connect(self.voice_engine.set_paused)
        self.jarvis_island.request_listen_start.connect(self._on_request_listen_again)
        self.jarvis_island.request_listen_finish.connect(self.voice_engine.finish_command_now)
        self.jarvis_island.followup_standby_requested.connect(self._on_followup_standby)
        self.jarvis_island.island_closed.connect(lambda: self.voice_engine.set_standby(follow_up=False))

    def _on_followup_standby(self):
        jcfg = self.cfg.get("jarvis") or {}
        if not jcfg.get("enabled", True):
            return
        if self.jarvis_island.is_open() and self.voice_engine._mode != self.voice_engine.MODE_COMMAND:
            self.voice_engine.set_standby(follow_up=True)

    def _on_request_listen_again(self):
        if self.jarvis_island.is_open() and self.voice_engine.has_microphone():
            self.voice_engine.start_command_listen()
        else:
            self.voice_engine.set_standby(follow_up=False)

    def _reload_jarvis_config(self):
        jcfg = self.cfg.get("jarvis") or {}
        enabled = bool(jcfg.get("enabled", True))
        self.voice_engine.reload_settings(
            standby_enabled=enabled,
            default_geta_enabled=bool(jcfg.get("default_geta_wake", True)) and enabled,
            sensitivity=float(jcfg.get("sensitivity", 0.30)),
        )
        if not enabled:
            self.voice_engine.set_paused()
            if self.jarvis_island.is_open():
                self.jarvis_island.dismiss_animated()

    def _on_wake_triggered(self, reason: str):
        jcfg = self.cfg.get("jarvis") or {}
        if not jcfg.get("enabled", True):
            return
        if getattr(self.audio_player, "_is_playing", False):
            return
        if self.voice_engine._mode == self.voice_engine.MODE_COMMAND:
            return
        self.summon_jarvis(reason)

    def summon_jarvis(self, reason: str = ""):
        jcfg = self.cfg.get("jarvis") or {}
        if not jcfg.get("enabled", True):
            return
        self.jarvis_island.summon_listening(reason)
        if self.voice_engine.has_microphone():
            self.voice_engine.start_command_listen()

    def toggle_jarvis(self):
        jcfg = self.cfg.get("jarvis") or {}
        if not jcfg.get("enabled", True):
            if self.jarvis_island.is_open():
                self.jarvis_island.dismiss_animated()
            return
        if self.jarvis_island.is_open():
            self.jarvis_island.dismiss_animated()
        else:
            self.summon_jarvis("Alt+Space")

    def _init_webcam(self):
        self.webcam_engine = WebcamGestureEngine(
            self,
            cfg_getter=self.get_cfg,
            host_callbacks={"summon_jarvis": self.summon_jarvis},
        )
        self.webcam_engine.status_changed.connect(lambda ok, msg: self._write_webcam_state())
        self.webcam_engine.gesture_changed.connect(lambda g, a: self._write_webcam_state())
        self.webcam_engine.recording_finished.connect(lambda ok, msg: self._write_webcam_state())
        self._reload_webcam_config()

    def _reload_webcam_config(self):
        if hasattr(self, "webcam_engine"):
            self.webcam_engine.reload_from_config(self.cfg.get("webcam") or {})
            self._write_webcam_state()

    def _write_webcam_state(self):
        import json as _json
        p = os.path.join(get_app_data_dir(), "webcam_state.json")
        try:
            st = self.webcam_engine.get_status() if hasattr(self, "webcam_engine") else {}
            with open(p, "w", encoding="utf-8") as f:
                _json.dump(st, f, ensure_ascii=False)
        except Exception:
            pass

    def _toggle_jarvis_master(self):
        j = self.cfg.setdefault("jarvis", {})
        new_state = not bool(j.get("enabled", True))
        j["enabled"] = new_state
        save_config(self.cfg)
        self._reload_jarvis_config()
        if hasattr(self, "var_hud"):
            self.var_hud.show_toast(
                f"🎙 Hey Geta: {'ON ✓' if new_state else 'OFF'}  (Alt+0)",
                ok=new_state,
            )

    def _toggle_webcam_master(self):
        w = self.cfg.setdefault("webcam", {})
        new_state = not bool(w.get("enabled", False))
        w["enabled"] = new_state
        save_config(self.cfg)
        if not new_state and hasattr(self, "webcam_engine"):
            self.webcam_engine.stop_preview_now()
        self._reload_webcam_config()
        if hasattr(self, "var_hud"):
            self.var_hud.show_toast(
                f"✋ Geta Webcam: {'ON ✓' if new_state else 'OFF'}  (Alt+9)",
                ok=new_state,
            )

    def _init_var(self):
        self.var_mgr = VarManager(self)
        self.var_hud = VarHudPill()
        self.var_mgr.state_changed.connect(self._on_var_state_changed)
        self.var_mgr.recording_saved.connect(self._on_var_saved)

    def _on_var_state_changed(self, mode: str, info: str):
        import json as _json
        self.var_hud.show_mode(mode, info)
        p = os.path.join(get_app_data_dir(), "var_state.json")
        try:
            with open(p, "w", encoding="utf-8") as f:
                _json.dump({"mode": mode, "info": info}, f, ensure_ascii=False)
        except Exception:
            pass

    def _on_var_saved(self, meta: dict):
        if hasattr(self, "tray"):
            self.tray.showMessage(
                "VAR Saved",
                f"ذخیره شد: {meta.get('name', 'VAR')} ({round(meta.get('size_bytes', 0)/1024, 1)} KB)",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

    def start_var_record(self):
        ok, msg = self.var_mgr.start_recording()
        if not ok and hasattr(self, "tray"):
            self.tray.showMessage("Geta VAR", msg, QSystemTrayIcon.MessageIcon.Warning, 2200)

    def stop_var_or_playback(self):
        if self.var_mgr.mode == "playing":
            self.var_mgr.stop_playback()
        elif self.var_mgr.mode == "recording":
            self.var_mgr.stop_recording()

    def _on_voice_command_audio(self, wav_bytes: bytes):
        if not self.jarvis_island.is_open():
            self.voice_engine.set_standby()
            return
        self.jarvis_island.handle_spoken_audio(wav_bytes)

    def _write_train_status(self, payload: dict):
        import json as _json
        p = os.path.join(get_app_data_dir(), "wake_train_status.json")
        try:
            with open(p, "w", encoding="utf-8") as f:
                _json.dump(payload, f, ensure_ascii=False)
        except Exception:
            pass

    def _on_training_finished(self, ok: bool, msg: str, count: int):
        self._write_train_status({"state": "done", "ok": ok, "message": msg, "count": count})

    def _init_tray(self, icon: QIcon):
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Geta AI Desktop Suite (Alt+G · Alt+Space Assistant)")

        menu = QMenu()
        act_jarvis = QAction("🎙 Geta Assistant (Alt+Space)", self)
        act_jarvis.triggered.connect(lambda: self.summon_jarvis("Tray"))
        menu.addAction(act_jarvis)

        act_ai = QAction("✦ Open Geta AI (Alt+G)", self)
        act_ai.triggered.connect(self.open_geta_webview)
        menu.addAction(act_ai)

        act_studio = QAction("⚙ Desktop Studio (Alt+D)", self)
        act_studio.triggered.connect(lambda: self.open_studio("widgets"))
        menu.addAction(act_studio)

        act_var = QAction("⏺ VAR Replay Studio (Alt+N / Alt+M)", self)
        act_var.triggered.connect(lambda: self.open_studio("var"))
        menu.addAction(act_var)

        act_cam = QAction("✋ Hand Gesture Studio (Offline Webcam)", self)
        act_cam.triggered.connect(lambda: self.open_studio("webcam"))
        menu.addAction(act_cam)

        act_tog_j = QAction("🎙 Toggle Hey Geta ON/OFF (Alt+0)", self)
        act_tog_j.triggered.connect(self._toggle_jarvis_master)
        menu.addAction(act_tog_j)

        act_tog_cam = QAction("✋ Toggle Geta Webcam ON/OFF (Alt+9)", self)
        act_tog_cam.triggered.connect(self._toggle_webcam_master)
        menu.addAction(act_tog_cam)
        menu.addSeparator()

        style_menu = QMenu("Clock Style", menu)
        for sk, sd in CLOCK_STYLES.items():
            sa = QAction(sd["name"], self)
            sa.triggered.connect(lambda _=False, k=sk: (self._save_widget_pref("clock_style", k), self._apply_widget_config()))
            style_menu.addAction(sa)
        menu.addMenu(style_menu)

        theme_menu = QMenu("Clock Theme", menu)
        for tk, td in CLOCK_THEMES.items():
            ta = QAction(td["name"], self)
            ta.triggered.connect(lambda _=False, k=tk: (self._save_widget_pref("clock_theme", k), self._apply_widget_config()))
            theme_menu.addAction(ta)
        menu.addMenu(theme_menu)

        menu.addSeparator()
        act_clk = QAction("Toggle Clock Widget", self)
        act_clk.triggered.connect(lambda: self._set_widget_enabled("clock_enabled", not self.cfg["widgets"].get("clock_enabled", True)))
        menu.addAction(act_clk)

        act_mkt = QAction("Toggle Market Widget", self)
        act_mkt.triggered.connect(lambda: self._set_widget_enabled("market_enabled", not self.cfg["widgets"].get("market_enabled", True)))
        menu.addAction(act_mkt)

        act_sys = QAction("Toggle System Monitor", self)
        act_sys.triggered.connect(lambda: self._set_widget_enabled("sysmon_enabled", not self.cfg["widgets"].get("sysmon_enabled", True)))
        menu.addAction(act_sys)

        menu.addSeparator()
        act_quit = QAction("Quit Geta", self)
        act_quit.triggered.connect(self.quit_completely)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger):
            self.open_geta_webview()

    def quit_completely(self):
        try:
            os.makedirs(os.path.expanduser(r"~\.geta_desktop"), exist_ok=True)
            with open(os.path.expanduser(r"~\.geta_desktop\startup.log"), "a", encoding="utf-8") as _lf:
                _lf.write(f"[{time.strftime('%H:%M:%S')}] quit_completely called\n")
        except Exception:
            pass
        self.tray.hide()
        if sys.platform == "win32" and hasattr(self, "_hotkey_win"):
            try:
                hwnd = int(self._hotkey_win.winId())
                for hid in (
                    HOTKEY_ID_ALT_G, HOTKEY_ID_ALT_D, HOTKEY_ID_ALT_SPACE,
                    HOTKEY_ID_ALT_N, HOTKEY_ID_ALT_M, HOTKEY_ID_ALT_0, HOTKEY_ID_ALT_9,
                ):
                    ctypes.windll.user32.UnregisterHotKey(hwnd, hid)
            except Exception:
                pass
        try:
            if getattr(self, "var_mgr", None):
                if self.var_mgr.mode == "recording":
                    self.var_mgr.stop_recording()
                elif self.var_mgr.mode == "playing":
                    self.var_mgr.stop_playback()
            if getattr(self, "webcam_engine", None):
                self.webcam_engine.shutdown_completely()
            self.voice_engine.stop()
            self.audio_player.stop()
            self.jarvis_island.close()
        except Exception:
            pass
        try:
            self._ipc_sock.close()
        except Exception:
            pass
        try:
            if os.path.exists(_ipc_port_file()):
                os.remove(_ipc_port_file())
        except Exception:
            pass
        for proc in (self._webview_proc, self._studio_proc):
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self.clock_widget.close()
        self.market_widget.close()
        self.sysmon_widget.close()
        QApplication.quit()


def main():
    _boot_log(f"main start argv={sys.argv} frozen={getattr(sys, 'frozen', False)}")
    if not _ensure_single_instance():
        _boot_log("single_instance=False exiting")
        if "--tray" not in sys.argv:
            if not _try_notify_running_instance("OPEN_GETA"):
                # Dead/unresponsive background instance -> launch webview directly so clicking EXE always opens UI!
                exe_cmd = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
                subprocess.Popen(exe_cmd + ["--webview"])
        return

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Segoe UI", 10))

    icon = _resolve_icon()
    app.setWindowIcon(icon)

    daemon = GetaDesktopDaemon(icon)
    _boot_log("daemon created, entering app.exec()")
    if "--tray" not in sys.argv:
        QTimer.singleShot(150, daemon.open_geta_webview)

    rc = app.exec()
    _boot_log(f"app.exec returned {rc}")
    sys.exit(rc)


if __name__ == "__main__":
    main()
