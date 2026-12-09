# -*- coding: utf-8 -*-
"""
Geta 2.0 Vision Engine:
- Strictly permission-gated screen & active-window understanding (NEVER silently captures!)
- Reads foreground window title & process on Windows when authorized
- Captures screenshot only with explicit SCREEN_CAPTURE authorization or analyzes user-provided image
- Detects error tracebacks/dialogs, interprets UI context, and suggests actionable next steps.
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import os
import re
import sys
import time
from typing import Any, Callable

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope


@dataclass
class WindowContext:
    hwnd: int = 0
    title: str = ""
    process_name: str = ""
    pid: int = 0


@dataclass
class VisionAnalysisResult:
    authorized: bool
    summary: str
    window: WindowContext = field(default_factory=WindowContext)
    detected_errors: list[str] = field(default_factory=list)
    ui_hints: list[str] = field(default_factory=list)
    suggested_actions: list[str] = field(default_factory=list)
    screenshot_captured: bool = False
    error: str = ""
    timestamp: float = field(default_factory=time.time)


def read_foreground_window() -> WindowContext:
    """Safely read current foreground window metadata on Windows."""
    if sys.platform != "win32":
        return WindowContext()
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return WindowContext()
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        try:
            import psutil  # optional
            proc_name = psutil.Process(pid.value).name()
        except Exception:
            pass
        return WindowContext(hwnd=int(hwnd), title=buf.value.strip(), process_name=proc_name, pid=int(pid.value))
    except Exception:
        return WindowContext()


class GetaVisionEngine:
    """Authorized screen understanding & contextual UI error assistant."""

    _ERROR_HINT_RE = re.compile(
        r"(traceback|exception|error|failed|not responding|access denied|404|500|syntaxerror|typeerror|importerror|خطا|ارور)",
        re.I,
    )

    def __init__(
        self,
        permission_center: PermissionCenter | None = None,
        multimodal_analyzer: Callable[[bytes | None, WindowContext, str], str] | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._permissions = permission_center or PermissionCenter()
        self._analyzer = multimodal_analyzer
        self._audit = audit_logger or AuditLogger()
        self._last_capture_ts: float = 0.0

    def analyze_screen(
        self,
        user_question: str = "",
        capture_screenshot: bool = False,
        image_path: str = "",
        explicit_approved: bool = False,
        window_reader: Callable[[], WindowContext] | None = None,
    ) -> VisionAnalysisResult:
        """Analyze active window / screenshot ONLY after PermissionCenter.authorize(SCREEN_CAPTURE) succeeds."""
        dec = self._permissions.authorize(
            scope=PermissionScope.SCREEN_CAPTURE,
            operation="vision_analyze_screen",
            reason="Inspect active window or screenshot to assist with user request",
            is_sensitive=True,
            explicit_approved=explicit_approved,
            context={"capture_screenshot": capture_screenshot, "has_image_path": bool(image_path)},
        )
        if not dec.allowed:
            self._audit.record("vision", "denied", {"reason": dec.reason}, ok=False)
            return VisionAnalysisResult(
                authorized=False,
                summary="Screen access is not authorized. Please allow Screen Capture in Permission Center.",
                error=dec.reason,
            )

        win = (window_reader or read_foreground_window)()
        img_bytes: bytes | None = None
        did_capture = False

        if image_path and os.path.isfile(image_path):
            try:
                with open(image_path, "rb") as f:
                    img_bytes = f.read()
                did_capture = True
            except Exception as exc:
                return VisionAnalysisResult(authorized=True, summary="", window=win, error=f"Failed reading image: {exc}")
        elif capture_screenshot:
            try:
                import io
                from PIL import ImageGrab
                shot = ImageGrab.grab()
                buf = io.BytesIO()
                shot.save(buf, format="PNG")
                img_bytes = buf.getvalue()
                did_capture = True
                self._last_capture_ts = time.time()
            except Exception as exc:
                self._audit.record("vision", "capture_failed", {"error": str(exc)}, ok=False)

        detected_errors: list[str] = []
        ui_hints: list[str] = []
        suggested: list[str] = []

        combined = f"{win.title} {user_question}".strip()
        for m in self._ERROR_HINT_RE.finditer(combined):
            tok = m.group(1)
            if tok not in detected_errors:
                detected_errors.append(tok)

        tl = (win.title or "").lower()
        if "code" in tl or "pycharm" in tl or "studio" in tl:
            ui_hints.append("IDE / Editor window detected")
            suggested.append("Inspect active stack trace or open file context")
        elif "premiere" in tl or "after effects" in tl:
            ui_hints.append("Media editing suite detected")
            suggested.append("Check timeline, render queue, or export settings")
        elif "chrome" in tl or "edge" in tl or "firefox" in tl:
            ui_hints.append("Web browser window detected")
            suggested.append("Inspect active page text or console error")
        elif win.title:
            ui_hints.append(f"Active window: {win.title}")

        if detected_errors:
            suggested.insert(0, "Explain detected error & propose step-by-step fix")

        summary = ""
        if self._analyzer is not None:
            try:
                summary = self._analyzer(img_bytes, win, user_question)
            except Exception as exc:
                summary = f"Local window analysis (cloud vision unavailable: {exc})"

        if not summary:
            summary = (
                f"پنجرهٔ فعال: «{win.title or 'نامشخص'}»"
                + (f" | خطای مشاهده‌شده: {', '.join(detected_errors)}" if detected_errors else "")
            )

        self._audit.record(
            "vision",
            "analyzed",
            {"window": win.title, "captured": did_capture, "errors": len(detected_errors)},
            ok=True,
        )
        return VisionAnalysisResult(
            authorized=True,
            summary=summary,
            window=win,
            detected_errors=detected_errors,
            ui_hints=ui_hints,
            suggested_actions=suggested,
            screenshot_captured=did_capture,
        )
