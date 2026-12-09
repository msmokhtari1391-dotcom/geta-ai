# -*- coding: utf-8 -*-
"""Clean 60 FPS Decibel-Reactive Red & Black Dynamic Island Assistant for Geta Desktop."""

import base64
import math
import re

import requests
from PyQt6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from cloud_relay import (
    build_assistant_system_prompt,
    get_http_session,
    load_relay_keys,
    prewarm_cloud_connections,
    query_gemini_assistant,
    query_groq_assistant,
    query_keyless_pollinations,
    synthesize_gemini_tts,
    transcribe_wav_groq,
)
from concurrent.futures import ThreadPoolExecutor
from config import CLOUDFLARE_GETA_URL, DEFAULT_GETA_URL, get_ordered_server_urls, load_config
from jarvis_actions import (
    build_preset_result,
    execute_assistant_actions,
    list_app_names,
    parse_offline_command,
    split_safe_and_dangerous_actions,
)
from sys_tools import SystemMetricsReader
from voice_engine import match_offline_voice_command, recognize_wav_offline_sapi

_LAST_FAST_AI_EP = CLOUDFLARE_GETA_URL
GLOW_PAD = 14
_APP_LIST_CACHE: tuple[float, list[str]] = (0.0, [])


def _get_cached_app_names(limit: int = 150) -> list[str]:
    global _APP_LIST_CACHE
    now = time.time()
    ts, cached = _APP_LIST_CACHE
    if cached and (now - ts) < 60.0:
        return cached
    apps = list_app_names(limit)
    _APP_LIST_CACHE = (now, apps)
    return apps


class _AssistantCloudThread(QThread):
    finished_result = pyqtSignal(int, dict)
    tts_ready = pyqtSignal(int, bytes, str)

    def __init__(
        self,
        req_id: int,
        endpoints: list[str],
        auth_token: str,
        user_text: str,
        audio_bytes: bytes,
        history: list[dict],
        want_tts: bool,
        voice_name: str,
        lang: str,
        force_offline: bool = False,
        sensitivity: float = 0.30,
        dictation_target: str = "",
    ):
        super().__init__()
        self._req_id = int(req_id)
        raw_eps = endpoints or [CLOUDFLARE_GETA_URL, DEFAULT_GETA_URL]
        ordered: list[str] = []
        for cand in ([_LAST_FAST_AI_EP, CLOUDFLARE_GETA_URL] + list(raw_eps)):
            c = (cand or "").strip().rstrip("/")
            if c and c not in ordered:
                ordered.append(c)
        self._endpoints = ordered
        self._token = (auth_token or "").strip()
        self._text = (user_text or "").strip()
        self._audio = audio_bytes or b""
        self._history = history[-6:]
        self._want_tts = bool(want_tts)
        self._voice_name = voice_name or "Aoede"
        self._lang = lang or "auto"
        self._force_offline = bool(force_offline)
        self._sensitivity = float(sensitivity or 0.30)
        self._dictation_target = (dictation_target or "").strip().lower()

    def _run_offline_only(self, strict_action_only: bool = False, allow_audio_dtw: bool = True) -> dict | None:
        if self._text:
            off = parse_offline_command(self._text, self._lang, strict_action_only=strict_action_only)
            if off is not None:
                return {
                    "ok": True,
                    "offline": True,
                    "transcript": self._text,
                    "reply": off["reply"],
                    "actions": off.get("actions", []),
                }
            return None

        if self._audio:
            if allow_audio_dtw:
                matched = match_offline_voice_command(self._audio, threshold=self._sensitivity)
                if matched:
                    res = build_preset_result(matched["action_key"], matched.get("action_param", ""), is_fa=True)
                    if res:
                        return {
                            "ok": True,
                            "offline": True,
                            "transcript": f"🎙 {matched['label']}",
                            "reply": res["reply"],
                            "actions": res.get("actions", []),
                        }
            if not strict_action_only and self._lang == "en":
                spoken_en = recognize_wav_offline_sapi(self._audio, lang="en")
                if spoken_en:
                    off = parse_offline_command(spoken_en, "en", strict_action_only=True)
                    if off is not None:
                        return {
                            "ok": True,
                            "offline": True,
                            "transcript": spoken_en,
                            "reply": off["reply"],
                            "actions": off.get("actions", []),
                        }
        return None

    def run(self):
        # 0) Continuous Dictation Mode -> fast verbatim Whisper/SAPI STT pasted straight into Word or Notepad!
        if self._dictation_target:
            relay_d = load_relay_keys()
            groq_d = relay_d.get("groq_key") or ""
            dt_txt = self._text
            if not dt_txt and self._audio:
                if groq_d and not self._force_offline:
                    dt_txt = (transcribe_wav_groq(self._audio, groq_d) or "").strip()
                if not dt_txt:
                    dt_txt = (recognize_wav_offline_sapi(self._audio) or "").strip()
            if not dt_txt:
                self.finished_result.emit(self._req_id, {"ok": True, "dictation_skip": True, "transcript": "", "reply": "", "actions": []})
                return
            stop_match = re.search(
                r"^(?:تایپ(?:\s+صوتی)?\s+(?:تموم\s+شد|رو\s+قطع\s+کن|متوقف|بسه)|توقف\s+تایپ|از\s+(?:ورد|وورد|نوت\s*پد|نوت‌پد)\s+قطع\s+شو|stop\s+dictation|disconnect\s+(?:word|notepad))$",
                re.sub(r"[؟?!.،]+$", "", dt_txt).strip().lower(),
            )
            if stop_match:
                self.finished_result.emit(self._req_id, {"ok": True, "transcript": dt_txt, "reply": "تایپ زنده متوقف شد.", "actions": [{"cmd": "dictate_disconnect"}]})
                return
            self.finished_result.emit(self._req_id, {
                "ok": True,
                "dictated": True,
                "transcript": dt_txt,
                "reply": f"✍ {dt_txt}",
                "actions": [{"cmd": "dictate_text", "target": self._dictation_target, "text": dt_txt + " "}],
            })
            return

        # 1) User explicitly turned on Offline Mode
        if self._force_offline:
            off_res = self._run_offline_only(strict_action_only=False)
            if off_res is not None:
                self.finished_result.emit(self._req_id, off_res)
                return
            self.finished_result.emit(self._req_id, {
                "ok": False,
                "offline": True,
                "transcript": self._text,
                "reply": (
                    "حالت آفلاین فعاله؛ دستورهای ساده (مثل «کروم رو باز کن»، «کروم رو ببند»، «اسلیپ کن»، «صدا رو زیاد کن»، «ساعت چنده») یا ویس‌های آفلاینی که توی استودیو ضبط کردی الان کار می‌کنن."
                    if self._lang == "fa" or re.search(r"[\u0600-\u06FF]", self._text) or not self._text
                    else "Offline mode active — try: Open/Close Chrome, Sleep, Shut down, Lock PC, Volume up/down."
                ),
                "actions": [],
            })
            return

        # 2) In Online Mode: ONLY short unambiguous typed OS actions shortcut locally before STT;
        # spoken voice audio ALWAYS goes to Whisper STT + AI first (never fuzzy DTW audio matching in Online Mode!).
        instant = self._run_offline_only(strict_action_only=True, allow_audio_dtw=False)
        if instant is not None:
            self.finished_result.emit(self._req_id, instant)
            return

        user_txt = self._text
        wav_in = self._audio
        relay = load_relay_keys()
        gem_keys = relay.get("gemini_keys") or []
        groq_key = relay.get("groq_key") or ""
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        res_data = None
        active_ep = self._endpoints[0]
        last_err_txt = ""
        global _LAST_FAST_AI_EP

        # Launch Groq Whisper STT immediately in parallel with local stats/app-list prep (0ms prep overhead!)
        stt_future = None
        pool = None
        if wav_in and not user_txt and groq_key:
            pool = ThreadPoolExecutor(max_workers=1)
            stt_future = pool.submit(transcribe_wav_groq, wav_in, groq_key)

        stats = {}
        try:
            stats = SystemMetricsReader().sample()
        except Exception:
            pass
        apps = _get_cached_app_names(150)
        sys_prompt = build_assistant_system_prompt("محمدصدرا", apps, stats, self._lang)

        # Stage 1: Collect parallel Groq Whisper STT result
        if stt_future is not None:
            try:
                stt_txt = stt_future.result(timeout=8.5)
            except Exception:
                stt_txt = None
            finally:
                if pool is not None:
                    pool.shutdown(wait=False)
            if stt_txt is not None:
                if not stt_txt.strip():
                    self.finished_result.emit(self._req_id, {
                        "ok": True,
                        "offline": False,
                        "transcript": "",
                        "reply": "صدات واضح نبود، یه بار دیگه بگو." if self._lang != "en" else "I didn't catch that clearly, please say it again.",
                        "actions": [],
                    })
                    return
                user_txt = stt_txt.strip()
                # Instant OS shortcut on fresh transcript (e.g. "کروم رو باز کن", "اسلیپ کن")
                fast_act = parse_offline_command(user_txt, self._lang, strict_action_only=True)
                if fast_act is not None:
                    res_data = {
                        "ok": True,
                        "offline": False,
                        "transcript": user_txt,
                        "reply": fast_act["reply"],
                        "actions": fast_act.get("actions", []),
                    }

        # Stage 2A: Direct Gemini Brain (Text + Google Search, or Multimodal Audio if STT skipped)
        if res_data is None and gem_keys:
            res_data = query_gemini_assistant(
                sys_prompt,
                user_txt,
                b"" if user_txt else wav_in,
                self._history,
                gem_keys,
            )

        # Stage 2B: Fast Groq LLM fallback (using transcribed or typed text)
        if res_data is None and user_txt and groq_key:
            res_data = query_groq_assistant(sys_prompt, user_txt, self._history, groq_key)

        # Stage 2C: Geta Cloud Server (/api/jarvis — sends text when transcribed so old server proxies succeed)
        if res_data is None:
            payload = {
                "client": "desktop_jarvis",
                "user_name": "محمدصدرا",
                "text": user_txt,
                "audio_base64": "" if user_txt else (base64.b64encode(wav_in).decode("ascii") if wav_in else ""),
                "audio_mime": "audio/wav",
                "history": self._history,
                "desktop_apps": apps,
                "system_stats": stats,
                "lang": self._lang,
            }
            for ep in self._endpoints:
                try:
                    r = get_http_session().post(
                        ep.rstrip("/") + "/api/jarvis",
                        json=payload,
                        headers=headers,
                        timeout=(2.0, 7.0),
                    )
                    if r.status_code == 200:
                        d = r.json()
                        if d.get("ok"):
                            res_data = d
                            active_ep = ep
                            _LAST_FAST_AI_EP = ep
                            break
                        last_err_txt = str(d.get("error") or "")
                    else:
                        last_err_txt = f"HTTP {r.status_code}"
                except Exception as e:
                    last_err_txt = type(e).__name__
                    continue

        # Stage 2D: Zero-API-key Pollinations HTTPS backup if user text/transcript exists
        if res_data is None and user_txt:
            res_data = query_keyless_pollinations(sys_prompt, user_txt, self._history)

        if res_data is None:
            # Try full offline fallback on transcribed text if any
            if user_txt:
                self._text = user_txt
            off_res = self._run_offline_only(strict_action_only=False)
            if off_res is not None:
                self.finished_result.emit(self._req_id, off_res)
                return
            self.finished_result.emit(self._req_id, {
                "ok": False,
                "offline": True,
                "transcript": user_txt,
                "reply": (
                    f"درخواست به سرور نرسید ({last_err_txt or 'عدم پاسخ'}). اینترنت/فیلترشکن رو چک کن یا دستور آفلاین بگو."
                    if self._lang == "fa" or re.search(r"[\u0600-\u06FF]", user_txt) or not user_txt
                    else f"Could not reach Geta Cloud ({last_err_txt or 'offline'}). Check connection or try an offline command."
                ),
                "actions": [],
            })
            return

        reply_txt = (res_data.get("reply") or "").strip()
        transcript_txt = (res_data.get("transcript") or user_txt or "").strip()
        actions_out = res_data.get("actions") if isinstance(res_data.get("actions"), list) else []

        # Emit text reply + execute verified actions IMMEDIATELY without waiting for TTS audio
        self.finished_result.emit(self._req_id, {
            "ok": True,
            "offline": False,
            "transcript": transcript_txt,
            "reply": reply_txt,
            "actions": actions_out,
        })

        # Stage 3: Natural Gemini Neural TTS ONLY (Aoede / Charon / Kore / Puck / Fenrir — NO robotic SAPI!)
        if self._want_tts and reply_txt:
            tts_bytes, tts_mime = synthesize_gemini_tts(reply_txt, self._voice_name, gem_keys)
            if tts_bytes:
                self.tts_ready.emit(self._req_id, tts_bytes, tts_mime)
                return
            try:
                tr = requests.post(
                    active_ep.rstrip("/") + "/api/tts",
                    json={
                        "client": "desktop_jarvis",
                        "text": reply_txt[:700],
                        "voice_name": self._voice_name,
                    },
                    headers=headers,
                    timeout=(3.0, 14.0),
                )
                if tr.status_code == 200:
                    td = tr.json()
                    if td.get("ok") and td.get("data"):
                        self.tts_ready.emit(self._req_id, base64.b64decode(td["data"]), td.get("mime", "audio/wav"))
            except Exception:
                pass


class _WaveformCanvas(QWidget):
    """Smooth 60 FPS decibel-reactive Crimson waveform + glowing harmonic Bezier ribbon."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        self._bars = [0.08] * 32
        self._phase = 0.0
        self._mode = "listening"
        self._live_level = 0.0
        self._smooth_db = 0.08

    def set_state(self, mode: str, level: float = 0.0):
        self._mode = mode
        self._live_level = max(0.0, min(1.0, float(level)))

    def current_energy(self) -> float:
        return self._smooth_db

    def tick(self):
        target_env = (
            self._live_level
            if self._mode == "listening"
            else (0.52 if self._mode == "thinking" else (0.68 if self._mode == "speaking" else 0.08))
        )
        alpha = 0.34 if target_env > self._smooth_db else 0.11
        self._smooth_db = self._smooth_db * (1.0 - alpha) + target_env * alpha

        speed = 0.11 + self._smooth_db * 0.14
        self._phase = (self._phase + speed) % (math.pi * 2)
        n = len(self._bars)
        for i in range(n):
            u = (i - (n - 1) / 2.0) / max(1.0, (n - 1) / 2.0)
            gauss = math.exp(-2.1 * u * u)
            if self._mode == "listening":
                wave1 = 0.5 + 0.5 * math.sin(self._phase * 1.8 + i * 0.44)
                wave2 = 0.5 + 0.5 * math.cos(self._phase * 1.1 - i * 0.28)
                amp = 0.07 + self._smooth_db * 0.92 * (0.45 + 0.55 * wave1 * wave2)
                target = max(0.06, min(1.0, amp * (0.35 + 0.65 * gauss)))
            elif self._mode == "thinking":
                pulse = 0.5 + 0.5 * math.sin(self._phase * 2.2 - i * 0.38)
                target = (0.14 + 0.66 * pulse) * (0.35 + 0.65 * gauss)
            elif self._mode == "speaking":
                pulse = 0.5 + 0.5 * math.sin(self._phase * 1.9 + i * 0.46)
                target = (0.18 + 0.78 * pulse) * (0.35 + 0.65 * gauss)
            else:
                target = (0.07 + 0.04 * math.sin(self._phase + i * 0.35)) * (0.4 + 0.6 * gauss)
            self._bars[i] = self._bars[i] * 0.62 + target * 0.38
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()
        cy = h / 2.0
        n = len(self._bars)
        gap = 4.2
        bw = max(2.4, min(3.8, (w - (n - 1) * gap) / n))
        total_w = n * bw + (n - 1) * gap
        x0 = (w - total_w) / 2.0

        grad = QLinearGradient(x0, 0, x0 + total_w, 0)
        if self._mode == "speaking":
            grad.setColorAt(0.0, QColor(220, 38, 38, 225))
            grad.setColorAt(0.5, QColor(251, 113, 133, 250))
            grad.setColorAt(1.0, QColor(254, 226, 226, 235))
        elif self._mode == "thinking":
            grad.setColorAt(0.0, QColor(153, 27, 27, 215))
            grad.setColorAt(0.5, QColor(239, 68, 68, 245))
            grad.setColorAt(1.0, QColor(251, 113, 133, 225))
        else:
            bright = min(255, int(175 + self._smooth_db * 80))
            grad.setColorAt(0.0, QColor(153, 27, 27, 210))
            grad.setColorAt(0.5, QColor(239, 68, 68, bright))
            grad.setColorAt(1.0, QColor(244, 63, 94, 220))

        ribbon = QPainterPath()
        pts: list[QPointF] = []
        for i, val in enumerate(self._bars):
            px = x0 + i * (bw + gap) + bw / 2.0
            py = cy - math.sin(self._phase * 1.4 + i * 0.42) * val * (h * 0.36)
            pts.append(QPointF(px, py))
        if pts:
            ribbon.moveTo(pts[0])
            for j in range(1, len(pts)):
                mid = QPointF((pts[j - 1].x() + pts[j].x()) / 2.0, (pts[j - 1].y() + pts[j].y()) / 2.0)
                ribbon.quadTo(pts[j - 1], mid)
            ribbon.lineTo(pts[-1])
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(248, 113, 113, int(40 + self._smooth_db * 115)), 3.6))
            p.drawPath(ribbon)
            p.setPen(QPen(QColor(254, 202, 202, int(75 + self._smooth_db * 140)), 1.3))
            p.drawPath(ribbon)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        for i, val in enumerate(self._bars):
            bh = max(3.6, val * (h - 6))
            bx = x0 + i * (bw + gap)
            by = cy - bh / 2.0
            p.drawRoundedRect(QRectF(bx, by, bw, bh), bw / 2.0, bw / 2.0)


class AssistantIslandWindow(QWidget):
    """Top-center Red-Black Dynamic Island Assistant with clean request IDs and 10s auto-close."""

    request_listen_start = pyqtSignal()
    request_listen_finish = pyqtSignal()
    followup_standby_requested = pyqtSignal()
    island_closed = pyqtSignal()

    def __init__(self, host_callbacks: dict | None = None, audio_player=None):
        super().__init__()
        self._callbacks = host_callbacks or {}
        self._audio_player = audio_player
        self._state = "hidden"  # hidden | listening | thinking | reply
        self._phase = 0.0
        self._idle_timeout_sec = max(5.0, float((load_config().get("jarvis") or {}).get("auto_close_sec", 10)))
        self._idle_elapsed = 0.0
        self._pause_countdown = False
        self._history: list[dict] = []
        self._worker: _AssistantCloudThread | None = None
        self._active_req_id = 0
        self._closing_anim = False
        self._force_offline = False
        self._dictation_target = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._geom_anim = QPropertyAnimation(self, b"geometry", self)
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.finished.connect(self._on_fade_finished)

        self._build_ui()

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_tick)
        self._anim_timer.start(16)

        if self._audio_player is not None:
            self._audio_player.speaking_started.connect(self._on_tts_started)
            self._audio_player.speaking_finished.connect(self._on_tts_finished)
        prewarm_cloud_connections()

    def _build_ui(self):
        self.setStyleSheet("""
            QLabel { background: transparent; border: none; color: #fef2f2; font-family: 'Segoe UI', Tahoma; }
            QLineEdit {
                background: rgba(24, 9, 12, 0.85);
                color: #fff1f2;
                border: 1px solid rgba(239, 68, 68, 0.28);
                border-radius: 13px;
                padding: 8px 13px;
                font-size: 12.5px;
            }
            QLineEdit:focus { border: 1px solid rgba(248, 113, 113, 0.85); background: rgba(34, 10, 14, 0.94); }
            QTextEdit {
                background: rgba(16, 6, 8, 0.78);
                color: #ffe4e6;
                border: 1px solid rgba(239, 68, 68, 0.22);
                border-radius: 15px;
                padding: 9px 11px;
                font-size: 12.5px;
                font-family: 'Segoe UI', Tahoma;
            }
            QPushButton#IslandPillBtn {
                background: rgba(255, 255, 255, 0.055);
                color: #fecdd3;
                border: 1px solid rgba(239, 68, 68, 0.28);
                border-radius: 12px;
                padding: 6px 11px;
                font-size: 11.5px;
                font-weight: 600;
            }
            QPushButton#IslandPillBtn:hover { background: rgba(220, 38, 38, 0.30); border-color: rgba(248, 113, 113, 0.7); }
            QPushButton#IslandOfflineBtn {
                background: rgba(220, 38, 38, 0.14);
                color: #fca5a5;
                border: 1px solid rgba(239, 68, 68, 0.35);
                border-radius: 10px;
                padding: 3px 9px;
                font-size: 10.5px;
                font-weight: 700;
            }
            QPushButton#IslandOfflineBtn:checked {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #b91c1c, stop:1 #ef4444);
                color: #ffffff;
                border-color: #fca5a5;
            }
            QPushButton#IslandPrimaryBtn {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #991b1b, stop:0.5 #dc2626, stop:1 #f43f5e);
                color: #ffffff;
                border: 1px solid rgba(254, 202, 202, 0.35);
                border-radius: 12px;
                padding: 7px 15px;
                font-size: 11.5px;
                font-weight: 700;
            }
            QPushButton#IslandPrimaryBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #b91c1c, stop:0.5 #ef4444, stop:1 #fb7185);
            }
        """)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(GLOW_PAD + 18, GLOW_PAD + 12, GLOW_PAD + 18, GLOW_PAD + 13)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("font-size:11px; color:#ef4444;")
        self.lbl_title = QLabel("Geta Assistant")
        self.lbl_title.setStyleSheet("font-size:13px; font-weight:800; color:#fff1f2; letter-spacing:0.3px;")
        self.lbl_status = QLabel("Listening...")
        self.lbl_status.setStyleSheet("font-size:11.5px; color:#fca5a5; font-weight:600;")

        self.btn_stop_dictate = QPushButton("⏹ قطع تایپ")
        self.btn_stop_dictate.setObjectName("IslandOfflineBtn")
        self.btn_stop_dictate.setVisible(False)
        self.btn_stop_dictate.setToolTip("قطع اتصال تایپ زنده از Word/Notepad")
        self.btn_stop_dictate.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop_dictate.clicked.connect(lambda: self.set_dictation_target(""))

        self.btn_offline = QPushButton("⚡ آفلاین")
        self.btn_offline.setObjectName("IslandOfflineBtn")
        self.btn_offline.setCheckable(True)
        self.btn_offline.setChecked(False)
        self.btn_offline.setToolTip("حالت آفلاین فوری (بدون اینترنت)")
        self.btn_offline.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_offline.toggled.connect(self._on_toggle_offline)

        self.lbl_timer = QLabel("10s")
        self.lbl_timer.setStyleSheet("font-size:10.5px; color:#fca5a5; background:rgba(220,38,38,0.16); border:1px solid rgba(239,68,68,0.28); border-radius:8px; padding:2px 6px; font-family:Consolas; font-weight:700;")
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("IslandPillBtn")
        self.btn_close.setStyleSheet("padding:0px; font-size:12px; font-weight:700; border-radius:13px;")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.dismiss_animated)

        hdr.addWidget(self.lbl_dot)
        hdr.addWidget(self.lbl_title)
        hdr.addWidget(self.lbl_status, 1)
        hdr.addWidget(self.btn_stop_dictate)
        hdr.addWidget(self.btn_offline)
        hdr.addWidget(self.lbl_timer)
        hdr.addWidget(self.btn_close)
        lay.addLayout(hdr)

        self.wave = _WaveformCanvas(self)
        lay.addWidget(self.wave)

        self.lbl_actions = QLabel("")
        self.lbl_actions.setWordWrap(True)
        self.lbl_actions.setStyleSheet("font-size:11.5px; color:#fda4af; background:rgba(220,38,38,0.14); border:1px solid rgba(239,68,68,0.25); border-radius:9px; padding:4px 8px; font-weight:600;")
        self.lbl_actions.setVisible(False)
        lay.addWidget(self.lbl_actions)

        self._pending_dangerous_actions: list = []
        self.confirm_box = QWidget(self)
        self.confirm_box.setStyleSheet("background:rgba(153,27,27,0.28); border:1px solid rgba(248,113,113,0.62); border-radius:10px;")
        c_lay = QHBoxLayout(self.confirm_box)
        c_lay.setContentsMargins(9, 5, 9, 5)
        c_lay.setSpacing(6)
        self.lbl_confirm = QLabel("⚠️ تایید دستور حساس؟")
        self.lbl_confirm.setStyleSheet("font-size:11.5px; color:#fecaca; font-weight:700; border:none; background:transparent;")
        self.btn_confirm_ok = QPushButton("✓ تایید و اجرا")
        self.btn_confirm_ok.setObjectName("IslandPrimaryBtn")
        self.btn_confirm_ok.setStyleSheet("padding:4px 10px; font-size:11px; border-radius:8px;")
        self.btn_confirm_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm_ok.clicked.connect(self._on_confirm_danger)
        self.btn_confirm_cancel = QPushButton("✕ لغو")
        self.btn_confirm_cancel.setObjectName("IslandPillBtn")
        self.btn_confirm_cancel.setStyleSheet("padding:4px 10px; font-size:11px; border-radius:8px;")
        self.btn_confirm_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm_cancel.clicked.connect(self._on_cancel_danger)
        c_lay.addWidget(self.lbl_confirm, 1)
        c_lay.addWidget(self.btn_confirm_ok)
        c_lay.addWidget(self.btn_confirm_cancel)
        self.confirm_box.setVisible(False)
        lay.addWidget(self.confirm_box)

        self.txt_reply = QTextEdit()
        self.txt_reply.setReadOnly(True)
        self.txt_reply.setVisible(False)
        self.txt_reply.setMaximumHeight(118)
        lay.addWidget(self.txt_reply, 1)

        bot = QHBoxLayout()
        bot.setSpacing(7)
        self.inp_prompt = QLineEdit()
        self.inp_prompt.setPlaceholderText("دستور بده یا هر سؤالی داری بپرس...")
        self.inp_prompt.returnPressed.connect(self._on_send_text)
        self.inp_prompt.textChanged.connect(lambda _: self.reset_idle_timer())

        self.btn_mic = QPushButton("🎙")
        self.btn_mic.setObjectName("IslandPillBtn")
        self.btn_mic.setFixedWidth(38)
        self.btn_mic.setToolTip("شروع / پایان صحبت")
        self.btn_mic.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mic.clicked.connect(self._on_mic_click)

        self.btn_send = QPushButton("ارسال")
        self.btn_send.setObjectName("IslandPrimaryBtn")
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.clicked.connect(self._on_send_text)

        bot.addWidget(self.inp_prompt, 1)
        bot.addWidget(self.btn_mic)
        bot.addWidget(self.btn_send)
        lay.addLayout(bot)

    def _on_toggle_offline(self, checked: bool):
        self._force_offline = bool(checked)
        self.reset_idle_timer()
        self.lbl_status.setText("Offline Mode ⚡" if checked else "Online Ready")

    def _target_rect(self, w: int, h: int) -> QRect:
        screen = QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        tot_w = w + GLOW_PAD * 2
        tot_h = h + GLOW_PAD * 2
        cx = geo.x() + geo.width() // 2
        return QRect(cx - tot_w // 2, max(geo.y() + 4, geo.y() + 12 - GLOW_PAD), tot_w, tot_h)

    def _animate_to(self, w: int, h: int, opening: bool = False):
        target = self._target_rect(w, h)
        self._geom_anim.stop()
        if opening or not self.isVisible():
            cx = target.x() + target.width() // 2
            start_rect = QRect(cx - 88, target.y() - 36, 176, 52)
            self.setGeometry(start_rect)
            self.setWindowOpacity(0.0)
            self.show()
            self.raise_()
            self.activateWindow()
            self._fade_anim.stop()
            self._fade_anim.setDuration(280)
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(0.99)
            self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim.start()
        self._geom_anim.setDuration(360 if opening else 260)
        self._geom_anim.setStartValue(self.geometry())
        self._geom_anim.setEndValue(target)
        self._geom_anim.setEasingCurve(QEasingCurve.Type.OutBack if opening else QEasingCurve.Type.OutQuint)
        self._geom_anim.start()

    def is_open(self) -> bool:
        return self._state != "hidden" and self.isVisible() and not self._closing_anim

    def reset_idle_timer(self):
        self._idle_elapsed = 0.0

    def summon_listening(self, trigger_reason: str = ""):
        cfg = load_config()
        self._idle_timeout_sec = max(5.0, float((cfg.get("jarvis") or {}).get("auto_close_sec", 10)))
        self._active_req_id += 1  # invalidate any in-flight earlier cloud reply
        self._closing_anim = False
        self._pause_countdown = False
        self._idle_elapsed = 0.0
        was_hidden = self._state == "hidden" or not self.isVisible()
        self._state = "listening"
        if self._audio_player is not None:
            self._audio_player.stop()
        self.lbl_title.setText("Geta Assistant")
        self.lbl_status.setText(f"Listening ({trigger_reason})..." if trigger_reason else ("Offline Ready ⚡" if self._force_offline else "Listening..."))
        self.btn_mic.setText("⏹")
        self.lbl_actions.setVisible(False)
        self._pending_dangerous_actions.clear()
        self.confirm_box.setVisible(False)
        self.txt_reply.setVisible(False)
        self.wave.set_state("listening", 0.25)
        self._animate_to(480, 140, opening=was_hidden)

    def set_dictation_target(self, target: str):
        tgt = (target or "").strip().lower()
        self._dictation_target = tgt
        if hasattr(self, "btn_stop_dictate"):
            self.btn_stop_dictate.setVisible(bool(tgt))
        if tgt:
            self._pause_countdown = True
            self.lbl_status.setText(f"✍ تایپ زنده در {tgt.title()} · صحبت کن...")
        else:
            self._pause_countdown = False
            self._idle_elapsed = 0.0
            if self.is_open():
                self.lbl_status.setText("Geta Ready · بگو «گتا»")

    def dismiss_animated(self):
        if self._closing_anim or not self.isVisible():
            return
        self._dictation_target = ""
        if hasattr(self, "btn_stop_dictate"):
            self.btn_stop_dictate.setVisible(False)
        self._active_req_id += 1
        self._closing_anim = True
        self._state = "hidden"
        if self._audio_player is not None:
            self._audio_player.stop()
        cur = self.geometry()
        cx = cur.x() + cur.width() // 2
        end_rect = QRect(cx - 72, cur.y() - 52, 144, 34)
        self._geom_anim.stop()
        self._geom_anim.setDuration(230)
        self._geom_anim.setStartValue(cur)
        self._geom_anim.setEndValue(end_rect)
        self._geom_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._geom_anim.start()

        self._fade_anim.stop()
        self._fade_anim.setDuration(210)
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_fade_finished(self):
        if self._closing_anim:
            self._closing_anim = False
            self.hide()
            self.island_closed.emit()

    def set_audio_level(self, level: float):
        if self._state == "listening":
            self.wave.set_state("listening", level)
            if level > 0.22:
                self._idle_elapsed = 0.0

    def handle_spoken_audio(self, wav_bytes: bytes):
        self.btn_mic.setText("🎙")
        self._submit_to_cloud(user_text="", audio_bytes=wav_bytes)

    def handle_no_speech(self):
        if not self.is_open():
            return
        if self._dictation_target:
            self._state = "listening"
            self._pause_countdown = True
            self.lbl_status.setText(f"✍ تایپ زنده در {self._dictation_target.title()} · بگو...")
            self.wave.set_state("listening", 0.20)
            self.request_listen_start.emit()
            return
        self._state = "reply"
        self._pause_countdown = False
        self._idle_elapsed = 0.0
        self.btn_mic.setText("🎙")
        self.lbl_status.setText("صدایی نشنیدم · دوباره بزن یا تایپ کن")
        self.wave.set_state("idle", 0.08)

    def _on_send_text(self):
        txt = self.inp_prompt.text().strip()
        if not txt:
            return
        self.inp_prompt.clear()
        self.btn_mic.setText("🎙")
        self._submit_to_cloud(user_text=txt, audio_bytes=b"")

    def _on_mic_click(self):
        self.reset_idle_timer()
        if self._state == "listening":
            self.request_listen_finish.emit()
        else:
            self.summon_listening("Mic")
            self.request_listen_start.emit()

    def _submit_to_cloud(self, user_text: str, audio_bytes: bytes):
        self._active_req_id += 1
        req_id = self._active_req_id
        self._state = "thinking"
        self._pause_countdown = True
        self._idle_elapsed = 0.0
        self.lbl_status.setText("Thinking..." if not user_text else f'Thinking: "{user_text[:34]}"')
        self.wave.set_state("thinking", 0.5)
        if not self.isVisible():
            self._animate_to(480, 140, opening=True)

        cfg = load_config()
        jcfg = cfg.get("jarvis") or {}
        want_tts = bool(jcfg.get("voice_reply", True)) and not bool(self._dictation_target)
        voice_name = str(jcfg.get("voice_name") or "Aoede")
        lang = str(cfg.get("lang") or "auto")
        endpoints = get_ordered_server_urls(cfg)
        token = str(cfg.get("auth_token") or "")

        self._worker = _AssistantCloudThread(
            req_id=req_id,
            endpoints=endpoints,
            auth_token=token,
            user_text=user_text,
            audio_bytes=audio_bytes,
            history=self._history,
            want_tts=want_tts,
            voice_name=voice_name,
            lang=lang,
            force_offline=self._force_offline,
            sensitivity=float(jcfg.get("sensitivity", 0.30)),
            dictation_target=self._dictation_target,
        )
        self._worker.finished_result.connect(self._on_cloud_result)
        self._worker.tts_ready.connect(self._on_tts_ready)
        self._worker.start()

    def _on_tts_ready(self, req_id: int, tts_bytes: bytes, tts_mime: str):
        if req_id != self._active_req_id or self._closing_anim or self._state != "reply" or not self.is_open():
            return
        if tts_bytes and self._audio_player is not None:
            if self._audio_player.play_audio_bytes(tts_bytes, tts_mime):
                self._pause_countdown = True
                self.lbl_status.setText("Speaking...")
                self.wave.set_state("speaking", 0.6)

    def _on_cloud_result(self, req_id: int, res: dict):
        if req_id != self._active_req_id or self._closing_anim:
            return
        transcript = (res.get("transcript") or "").strip()
        reply = (res.get("reply") or "").strip() or "Done."
        actions = res.get("actions") or []

        if res.get("ok"):
            if transcript:
                self._history.append({"role": "user", "text": transcript})
            self._history.append({"role": "model", "text": reply})
            self._history = self._history[-8:]

        safe_acts, danger_acts = split_safe_and_dangerous_actions(actions)
        action_logs = execute_assistant_actions(safe_acts, self._callbacks, allow_dangerous=False)
        if action_logs:
            self.lbl_actions.setText("  ·  ".join(action_logs))
            self.lbl_actions.setVisible(True)
        else:
            self.lbl_actions.setVisible(False)

        self._pending_dangerous_actions = list(danger_acts)
        if danger_acts:
            d_names = ", ".join(str(a.get("action") or a.get("cmd") or "") for a in danger_acts)
            self.lbl_confirm.setText(f"⚠️ تایید اجرای دستور سیستم ({d_names})؟")
            self.confirm_box.setVisible(True)
        else:
            self.confirm_box.setVisible(False)

        is_fa = bool(re.search(r"[\u0600-\u06FF]", reply))
        doc_opt = self.txt_reply.document().defaultTextOption()
        doc_opt.setTextDirection(Qt.LayoutDirection.RightToLeft if is_fa else Qt.LayoutDirection.LeftToRight)
        self.txt_reply.document().setDefaultTextOption(doc_opt)
        if transcript and transcript != reply:
            u_lbl = "شما" if is_fa else "You"
            g_lbl = "گتا" if is_fa else "Geta"
            self.txt_reply.setPlainText(f"{u_lbl}: {transcript}\n\n{g_lbl}: {reply}")
        else:
            self.txt_reply.setPlainText(reply)
        self.txt_reply.setVisible(True)

        self._state = "reply"
        self._idle_elapsed = 0.0
        extra_h = (34 if action_logs else 0) + (42 if danger_acts else 0)
        self._animate_to(520, 248 + extra_h, opening=False)

        self._pause_countdown = bool(danger_acts) or bool(self._dictation_target)
        if self._dictation_target and not danger_acts:
            self._state = "listening"
            self.btn_mic.setText("⏹")
            self.lbl_status.setText(f"✍ متصل به {self._dictation_target.title()} · بگو...")
            self.wave.set_state("listening", 0.25)
            self.request_listen_start.emit()
            return
        self.btn_mic.setText("🎙")
        self.lbl_status.setText("Pending Confirmation ⚠" if danger_acts else ("Offline Mode ⚡" if res.get("offline") else "Geta Ready · بگو «گتا»"))
        self.wave.set_state("idle", 0.1)
        if not danger_acts:
            self.followup_standby_requested.emit()

    def _on_confirm_danger(self):
        acts = list(self._pending_dangerous_actions)
        self._pending_dangerous_actions.clear()
        self.confirm_box.setVisible(False)
        if acts:
            logs = execute_assistant_actions(acts, self._callbacks, allow_dangerous=True)
            if logs:
                self.lbl_actions.setText("  ·  ".join(logs))
                self.lbl_actions.setVisible(True)
        self._pause_countdown = False
        self._idle_elapsed = 0.0
        self.lbl_status.setText("Confirmed ✓")

    def _on_cancel_danger(self):
        self._pending_dangerous_actions.clear()
        self.confirm_box.setVisible(False)
        self._pause_countdown = False
        self._idle_elapsed = 0.0
        self.lbl_status.setText("Cancelled ✕")

    def _on_tts_started(self):
        if self._state == "reply" and self.is_open():
            self._pause_countdown = True
            self.wave.set_state("speaking", 0.7)

    def _on_tts_finished(self):
        self._pause_countdown = False
        self._idle_elapsed = 0.0
        if self._state == "reply" and self.is_open():
            self.lbl_status.setText("Geta Ready · بگو «گتا»")
            self.wave.set_state("idle", 0.08)
            self.followup_standby_requested.emit()

    def _on_tick(self):
        if not self.isVisible() or self._closing_anim:
            return
        db_e = self.wave.current_energy()
        self._phase = (self._phase + 0.036 + db_e * 0.045) % (math.pi * 2)
        self.wave.tick()
        dot_sz = 10 + int(db_e * 4)
        self.lbl_dot.setStyleSheet(f"font-size:{dot_sz}px; color:#{'fca5a5' if db_e > 0.45 else 'ef4444'};")
        if not self._pause_countdown:
            self._idle_elapsed += 0.016
            rem = max(0.0, self._idle_timeout_sec - self._idle_elapsed)
            self.lbl_timer.setText(f"{int(math.ceil(rem))}s")
            if self._idle_elapsed >= self._idle_timeout_sec:
                self.dismiss_animated()
                return
        else:
            self.lbl_timer.setText("...")
        self.update()

    def mousePressEvent(self, event):
        self.reset_idle_timer()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        db_e = self.wave.current_energy()
        r = QRectF(GLOW_PAD, GLOW_PAD, self.width() - GLOW_PAD * 2.0, self.height() - GLOW_PAD * 2.0)
        rad = min(28.0, r.height() / 2.2)

        for layer, (expand, base_a) in enumerate(((11.0, 14), (7.0, 26), (3.5, 48))):
            e_px = expand * (0.55 + db_e * 0.65)
            alpha = min(180, int(base_a + db_e * (36 + layer * 24)))
            halo_r = r.adjusted(-e_px, -e_px, e_px, e_px)
            halo_p = QPainterPath()
            halo_p.addRoundedRect(halo_r, rad + e_px, rad + e_px)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(220, 38, 38, alpha))
            p.drawPath(halo_p)

        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)

        bg = QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0.0, QColor(8, 3, 5, 248))
        bg.setColorAt(0.55, QColor(15, 5, 9, 250))
        bg.setColorAt(1.0, QColor(5, 2, 3, 252))
        p.fillPath(path, QBrush(bg))

        p.save()
        p.setClipPath(path)
        aura = QRadialGradient(QPointF(r.center().x(), r.center().y() - 6), r.width() * (0.45 + db_e * 0.28))
        aura.setColorAt(0.0, QColor(239, 68, 68, int(34 + db_e * 58)))
        aura.setColorAt(0.65, QColor(153, 27, 27, int(14 + db_e * 26)))
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(r, QBrush(aura))

        gloss = QLinearGradient(r.topLeft(), QPointF(r.left(), r.top() + 34))
        gloss.setColorAt(0.0, QColor(255, 255, 255, 26))
        gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(r.left(), r.top(), r.width(), 34), QBrush(gloss))

        if not self._pause_countdown and self._idle_timeout_sec > 0:
            frac = max(0.0, min(1.0, 1.0 - self._idle_elapsed / self._idle_timeout_sec))
            bar_w = r.width() * frac
            prog = QLinearGradient(r.left(), 0, r.right(), 0)
            prog.setColorAt(0.0, QColor(127, 29, 29, 225))
            prog.setColorAt(0.5, QColor(239, 68, 68, 240))
            prog.setColorAt(1.0, QColor(254, 202, 202, 235))
            p.fillRect(QRectF(r.left(), r.bottom() - 2.6, bar_w, 2.6), QBrush(prog))
        p.restore()

        deg = (self._phase * 180.0 / math.pi) % 360.0
        sweep = QConicalGradient(r.center(), deg)
        peak_a = min(255, int(175 + db_e * 80))
        sweep.setColorAt(0.0, QColor(127, 29, 29, 175))
        sweep.setColorAt(0.22, QColor(248, 113, 113, peak_a))
        sweep.setColorAt(0.35, QColor(254, 226, 226, min(255, int(150 + db_e * 105))))
        sweep.setColorAt(0.50, QColor(220, 38, 38, 190))
        sweep.setColorAt(0.75, QColor(153, 27, 27, 165))
        sweep.setColorAt(1.0, QColor(127, 29, 29, 175))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(sweep), 1.6 + db_e * 0.9))
        p.drawPath(path)


# Backwards-compatible alias
JarvisIslandWindow = AssistantIslandWindow
