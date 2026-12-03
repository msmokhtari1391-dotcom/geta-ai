# -*- coding: utf-8 -*-
"""iPhone-style Liquid Glass Desktop Widgets: 3x3 Artwork Clocks, Bull/Bear Market Widget & System Monitor."""

import ctypes
import datetime
import math
import os
import sys
from typing import Callable, Optional

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QMenu, QWidget

from sys_tools import SystemMetricsReader
from api_client import _load_market_cache

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def _asset_path(*parts) -> str:
    for base in (RESOURCE_DIR, APP_DIR):
        p = os.path.join(base, "assets", *parts)
        if os.path.exists(p):
            return p
    return ""


CLOCK_STYLES = {
    "style1": {"name": "Classic Glass Card", "fa": "کلاسیک شیشه‌ای", "size": (392, 274)},
    "style2": {"name": "Wide Banner", "fa": "بنر عریض", "size": (472, 190)},
    "style3": {"name": "Square Showcase", "fa": "مربعی کلکسیونی", "size": (364, 308)},
}

CLOCK_THEMES = {
    "breaking_bad": {
        "name": "Breaking Bad",
        "fa_name": "برکینگ بد",
        "font_clock": "Bahnschrift",
        "font_date": "Segoe UI",
        "border": QColor(145, 245, 195, 190),
        "glow": QColor(34, 197, 94, 95),
        "accent": QColor(74, 222, 128),
        "text": QColor(242, 253, 246),
        "subtext": QColor(180, 245, 212),
    },
    "stranger_things": {
        "name": "Stranger Things",
        "fa_name": "استرنجر تینگز",
        "font_clock": "Georgia",
        "font_date": "Segoe UI",
        "border": QColor(255, 130, 150, 195),
        "glow": QColor(255, 42, 75, 115),
        "accent": QColor(255, 75, 100),
        "text": QColor(255, 242, 244),
        "subtext": QColor(254, 205, 211),
    },
    "the_mentalist": {
        "name": "The Mentalist",
        "fa_name": "د منتالیست",
        "font_clock": "Palatino Linotype",
        "font_date": "Segoe UI",
        "border": QColor(255, 232, 130, 190),
        "glow": QColor(234, 179, 8, 65),
        "accent": QColor(220, 38, 38),
        "text": QColor(250, 247, 240),
        "subtext": QColor(231, 217, 190),
    },
}


def _find_desktop_shell_hwnd() -> int:
    """Locate the Windows desktop shell window (WorkerW or Progman hosting SHELLDLL_DefView)."""
    if sys.platform != "win32":
        return 0
    try:
        u32 = ctypes.windll.user32
        progman = u32.FindWindowW("Progman", None)
        if progman and u32.FindWindowExW(progman, 0, "SHELLDLL_DefView", None):
            return progman
        worker = 0
        while True:
            worker = u32.FindWindowExW(0, worker, "WorkerW", None)
            if not worker:
                break
            if u32.FindWindowExW(worker, 0, "SHELLDLL_DefView", None):
                return worker
        return progman or 0
    except Exception:
        return 0


def _is_hwnd_behind(hwnd: int, target_hwnd: int) -> bool:
    """Return True if target_hwnd is currently above hwnd in Z-order."""
    if not hwnd or not target_hwnd or sys.platform != "win32":
        return False
    try:
        u32 = ctypes.windll.user32
        GW_HWNDPREV = 3
        cur = u32.GetWindow(ctypes.c_void_p(hwnd), GW_HWNDPREV)
        steps = 0
        while cur and steps < 200:
            if int(cur) == int(target_hwnd):
                return True
            cur = u32.GetWindow(ctypes.c_void_p(cur), GW_HWNDPREV)
            steps += 1
    except Exception:
        pass
    return False


def _configure_frameless_desktop_hwnd(
    hwnd: int,
    w: int = 0,
    h: int = 0,
    radius: float = 22.0,
    dpr: float = 1.0,
    pop_top: float = 0.0,
    pop_img: Optional[QImage] = None,
):
    """Strip all Windows 11 DWM non-client borders/frames and clip HWND region cleanly to card + pop-out."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwm = ctypes.windll.dwmapi
        nc_disabled = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 2, ctypes.byref(nc_disabled), ctypes.sizeof(nc_disabled))
        no_round = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(no_round), ctypes.sizeof(no_round))
        no_border = ctypes.c_uint(0xFFFFFFFE)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34, ctypes.byref(no_border), ctypes.sizeof(no_border))
    except Exception:
        pass
    try:
        u32 = ctypes.windll.user32
        gdi = ctypes.windll.gdi32
        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_BORDER = 0x00800000
        WS_DLGFRAME = 0x00400000
        WS_THICKFRAME = 0x00040000
        WS_MINIMIZEBOX = 0x00020000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        st = u32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_STYLE)
        u32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_STYLE, st & ~(WS_BORDER | WS_DLGFRAME | WS_THICKFRAME | WS_MINIMIZEBOX))
        ex = u32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
        u32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        u32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        if w > 0 and h > 0:
            pw = max(1, int(round(w * dpr)))
            ph = max(1, int(round(h * dpr)))
            pr = max(4, int(round(radius * 2.0 * dpr)))
            pop_py = max(0, min(ph - 2, int(round(pop_top * dpr))))
            rgn = gdi.CreateRoundRectRgn(0, pop_py, pw + 1, ph + 1, pr, pr)
            if rgn and pop_py > 0 and pop_img is not None and not pop_img.isNull():
                img_rgba = pop_img.convertToFormat(QImage.Format.Format_RGBA8888)
                iw, ih = img_rgba.width(), img_rgba.height()
                scan_rows = min(pop_py + 4, ih)
                RGN_OR = 2
                for py in range(scan_rows):
                    # Find left/right opaque span on this scanline (works cleanly for contiguous pop-outs)
                    x_min = -1
                    x_max = -1
                    for px in range(iw):
                        if img_rgba.pixelColor(px, py).alpha() > 14:
                            if x_min < 0:
                                x_min = px
                            x_max = px
                    if x_min >= 0 and x_max >= x_min:
                        row_rgn = gdi.CreateRectRgn(x_min, py, x_max + 2, py + 2)
                        if row_rgn:
                            gdi.CombineRgn(ctypes.c_void_p(rgn), ctypes.c_void_p(rgn), ctypes.c_void_p(row_rgn), RGN_OR)
                            gdi.DeleteObject(ctypes.c_void_p(row_rgn))
            if rgn:
                u32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(rgn), True)
    except Exception:
        pass


class BaseGlassWidget(QWidget):
    """Frameless, iOS-Liquid-Glass desktop widget that survives Show Desktop & window minimizing."""

    position_changed = pyqtSignal(int, int)

    def __init__(self, base_w: int, base_h: int, on_top: bool = False, opacity: float = 0.94, liquid: float = 0.95, scale: float = 1.0):
        super().__init__()
        self._base_w = base_w
        self._base_h = base_h
        self._pop_top = 0.0
        self._card_radius = 22.0
        self._scale = max(0.65, min(1.6, float(scale)))
        self._liquid = max(0.15, min(1.25, float(liquid)))
        self._drag_offset: Optional[QPoint] = None
        self._hover_pt: Optional[QPointF] = None
        self._on_top = on_top
        self._opacity = max(0.45, min(1.0, opacity))
        self._desktop_enabled = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self._apply_window_flags()
        self._apply_scaled_size()

        self._stay_timer = QTimer(self)
        self._stay_timer.timeout.connect(self._guard_desktop_stay)
        self._stay_timer.start(220)

    def _region_qimage(self, pw: int, ph: int) -> Optional[QImage]:
        return None

    def _refresh_hwnd_region(self):
        if self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            dpr = self.devicePixelRatioF()
            w, h = self.width(), self.height()
            pw = max(1, int(round(w * dpr)))
            ph = max(1, int(round(h * dpr)))
            pop_px = self._pop_top * self._scale
            pop_img = self._region_qimage(pw, ph) if pop_px > 0 else None
            _configure_frameless_desktop_hwnd(
                int(self.winId()), w, h, self._card_radius * self._scale, dpr, pop_px, pop_img
            )

    def _apply_scaled_size(self):
        w = max(120, int(round(self._base_w * self._scale)))
        h = max(80, int(round(self._base_h * self._scale)))
        self.setFixedSize(w, h)
        self._refresh_hwnd_region()

    def set_widget_scale(self, scale: float):
        s = max(0.65, min(1.6, float(scale)))
        if abs(s - self._scale) > 0.005:
            self._scale = s
            self._apply_scaled_size()
            self.update()

    def set_liquid_intensity(self, val: float):
        self._liquid = max(0.15, min(1.25, float(val)))
        self.update()

    def _apply_window_flags(self):
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if self._on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        self.setWindowOpacity(self._opacity)
        if was_visible or self._desktop_enabled:
            self.show()
        self._refresh_hwnd_region()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh_hwnd_region()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self._desktop_enabled:
            if self.isMinimized():
                QTimer.singleShot(25, self._restore_on_desktop)

    def set_desktop_enabled(self, enabled: bool):
        self._desktop_enabled = bool(enabled)
        if enabled:
            self._restore_on_desktop()
        else:
            self.hide()

    def _restore_on_desktop(self):
        if not self._desktop_enabled:
            return
        if self.isMinimized():
            self.setWindowState(Qt.WindowState.WindowNoState)
        if not self.isVisible():
            self.show()
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                u32 = ctypes.windll.user32
                SW_SHOWNA = 8
                u32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNA)
                SWP_NOSIZE = 0x0001
                SWP_NOMOVE = 0x0002
                SWP_NOACTIVATE = 0x0010
                SWP_SHOWWINDOW = 0x0040
                if self._on_top:
                    HWND_TOPMOST = ctypes.c_void_p(-1)
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
                else:
                    # Place widget immediately ABOVE desktop wallpaper (never HWND_BOTTOM which hides behind WorkerW on Show Desktop!)
                    desktop_hwnd = _find_desktop_shell_hwnd()
                    GW_HWNDPREV = 3
                    insert_after = u32.GetWindow(ctypes.c_void_p(desktop_hwnd), GW_HWNDPREV) if desktop_hwnd else 0
                    if not insert_after or int(insert_after) == hwnd:
                        insert_after = 0  # HWND_TOP (top of non-topmost desktop view)
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(insert_after), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            except Exception:
                pass

    def _guard_desktop_stay(self):
        if not self._desktop_enabled:
            return
        if not self.isVisible() or self.isMinimized():
            self._restore_on_desktop()
            return
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                u32 = ctypes.windll.user32
                if not u32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                    self._restore_on_desktop()
                    return
                if not self._on_top:
                    desktop_hwnd = _find_desktop_shell_hwnd()
                    if desktop_hwnd and _is_hwnd_behind(hwnd, desktop_hwnd):
                        self._restore_on_desktop()
            except Exception:
                pass

    def set_on_top(self, on_top: bool):
        if self._on_top != on_top:
            self._on_top = on_top
            self._apply_window_flags()

    def set_glass_opacity(self, opacity: float):
        self._opacity = max(0.45, min(1.0, opacity))
        self.setWindowOpacity(self._opacity)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._open_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event):
        self._hover_pt = QPointF(event.position().x() / self._scale, event.position().y() / self._scale)
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            self.update()

    def leaveEvent(self, event):
        self._hover_pt = None
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag_offset is not None:
            self._drag_offset = None
            pos = self.pos()
            self.position_changed.emit(pos.x(), pos.y())
            event.accept()

    def _open_context_menu(self, global_pos: QPoint):
        pass

    def _paint_iphone_liquid_glass(self, p: QPainter, rect: QRectF, tint: QColor, radius: float, intensity: float = 0.85, phase: float = 0.0):
        """Authentic iOS 26 / iPhone Liquid Glass optics: curved meniscus, caustic bevel, chromatic edge & hover refraction."""
        k = max(0.15, min(1.25, intensity))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        p.save()
        p.setClipPath(path)

        # 1) Subtle frosted crystal veil across surface
        veil = QLinearGradient(rect.topLeft(), rect.bottomRight())
        veil.setColorAt(0.0, QColor(255, 255, 255, int(30 * k)))
        veil.setColorAt(0.45, QColor(220, 235, 255, int(6 * k)))
        veil.setColorAt(1.0, QColor(255, 255, 255, int(20 * k)))
        p.fillPath(path, QBrush(veil))

        # 2) Top curved liquid meniscus (bright glossy arc along top edge)
        meniscus = QPainterPath()
        meniscus.moveTo(rect.left(), rect.top() + rect.height() * 0.24)
        meniscus.cubicTo(
            rect.left() + rect.width() * 0.30, rect.top() + rect.height() * 0.05,
            rect.left() + rect.width() * 0.70, rect.top() + rect.height() * 0.09,
            rect.right(), rect.top() + rect.height() * 0.02,
        )
        meniscus.lineTo(rect.right(), rect.top())
        meniscus.lineTo(rect.left(), rect.top())
        meniscus.closeSubpath()
        mg = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.24))
        mg.setColorAt(0.0, QColor(255, 255, 255, int(68 * k)))
        mg.setColorAt(0.45, QColor(235, 245, 255, int(18 * k)))
        mg.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(meniscus, QBrush(mg))

        # 3) Diagonal refractive glass sweep
        sweep = QLinearGradient(
            QPointF(rect.left() + rect.width() * 0.08, rect.top()),
            QPointF(rect.left() + rect.width() * 0.56, rect.top() + rect.height() * 0.68),
        )
        sweep.setColorAt(0.0, QColor(255, 255, 255, int(44 * k)))
        sweep.setColorAt(0.42, QColor(255, 255, 255, int(10 * k)))
        sweep.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(sweep))

        # 4) Bottom caustic light bounce (characteristic thick glass lens edge at bottom)
        bot = QLinearGradient(QPointF(rect.left(), rect.bottom() - 24), rect.bottomLeft())
        bot.setColorAt(0.0, QColor(255, 255, 255, 0))
        bot.setColorAt(0.7, QColor(210, 235, 255, int(16 * k)))
        bot.setColorAt(1.0, QColor(255, 255, 255, int(42 * k)))
        p.fillPath(path, QBrush(bot))

        # 5) Interactive hover orb or gentle breathing caustic reflection
        orb_pt = self._hover_pt if self._hover_pt is not None else QPointF(
            rect.center().x() + math.cos(phase) * (rect.width() * 0.26),
            rect.top() + rect.height() * 0.22 + math.sin(phase) * 10.0,
        )
        orb = QRadialGradient(orb_pt, rect.width() * 0.42)
        alpha_orb = int((68 if self._hover_pt is not None else 24) * k)
        orb.setColorAt(0.0, QColor(255, 255, 255, alpha_orb))
        orb.setColorAt(0.55, QColor(220, 240, 255, int(alpha_orb * 0.35)))
        orb.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(orb))

        # 6) Thick inner glass bevel ring (3px soft refractive inner border)
        p.setBrush(Qt.BrushStyle.NoBrush)
        bevel_grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bevel_grad.setColorAt(0.0, QColor(255, 255, 255, int(115 * k)))
        bevel_grad.setColorAt(0.32, QColor(205, 232, 255, int(22 * k)))
        bevel_grad.setColorAt(0.68, QColor(255, 225, 240, int(18 * k)))
        bevel_grad.setColorAt(1.0, QColor(255, 255, 255, int(88 * k)))
        p.setPen(QPen(QBrush(bevel_grad), 3.2))
        p.drawPath(path)
        p.restore()

        # 7) Crisp directional specular outer rim (bright iPhone glass highlight on opposite corners)
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        outer_rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        outer_rim.setColorAt(0.0, QColor(255, 255, 255, int(215 * min(1.0, k))))
        outer_rim.setColorAt(0.28, QColor(tint.red(), tint.green(), tint.blue(), int(110 * min(1.0, k))))
        outer_rim.setColorAt(0.52, QColor(255, 255, 255, int(35 * min(1.0, k))))
        outer_rim.setColorAt(0.78, QColor(tint.red(), tint.green(), tint.blue(), int(100 * min(1.0, k))))
        outer_rim.setColorAt(1.0, QColor(255, 255, 255, int(190 * min(1.0, k))))
        p.setPen(QPen(QBrush(outer_rim), 1.35))
        p.drawPath(path)
        p.restore()

    def _paint_glass_card(self, p: QPainter, rect: QRectF, bg_top: QColor, bg_bottom: QColor, tint: QColor, glow: QColor, radius: float = 22.0, phase: float = 0.0):
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, bg_top)
        grad.setColorAt(1.0, bg_bottom)
        p.fillPath(path, QBrush(grad))
        rg = QRadialGradient(QPointF(rect.width() * 0.22, rect.height() * 0.15), rect.width() * 0.78)
        rg.setColorAt(0.0, glow)
        rg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillPath(path, QBrush(rg))
        self._paint_iphone_liquid_glass(p, rect, tint, radius, intensity=self._liquid, phase=phase)


class ClockGlassWidget(BaseGlassWidget):
    """iPhone Liquid Glass Clock Widget using the 3x3 custom cropped artworks + matched fonts."""

    theme_changed = pyqtSignal(str)
    style_changed = pyqtSignal(str)
    hide_requested = pyqtSignal()
    pin_toggled = pyqtSignal(bool)
    tools_requested = pyqtSignal()

    def __init__(self, style: str = "style1", theme: str = "breaking_bad", on_top: bool = False, use_24h: bool = False, opacity: float = 0.94, liquid: float = 0.85, scale: float = 1.0):
        st = style if style in CLOCK_STYLES else "style1"
        bw, bh = CLOCK_STYLES[st]["size"]
        super().__init__(bw, bh, on_top=on_top, opacity=opacity, liquid=liquid, scale=scale)
        self.style_key = st
        self.theme_key = theme if theme in CLOCK_THEMES else "breaking_bad"
        self.use_24h = use_24h
        self._phase = 0.0
        self._bg_pixmap = QPixmap()
        self._apply_size_and_bg()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(220)

    def _apply_size_and_bg(self):
        bw, bh = CLOCK_STYLES[self.style_key]["size"]
        self._base_w, self._base_h = bw, bh
        self._apply_scaled_size()
        bg_path = _asset_path("clock_bgs", f"{self.style_key}_{self.theme_key}.png")
        self._bg_pixmap = QPixmap(bg_path) if bg_path else QPixmap()
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.05) % (math.pi * 2)
        self.update()

    def set_theme(self, theme: str):
        if theme in CLOCK_THEMES and theme != self.theme_key:
            self.theme_key = theme
            self._apply_size_and_bg()

    def set_style(self, style: str):
        if style in CLOCK_STYLES and style != self.style_key:
            self.style_key = style
            self._apply_size_and_bg()

    def set_liquid_intensity(self, val: float):
        self._liquid = max(0.15, min(1.25, val))
        self.update()

    def set_24h(self, use_24h: bool):
        self.use_24h = use_24h
        self.update()

    def _open_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background:#0c0f16; color:#f1f5f9; border:1px solid rgba(255,255,255,0.16); border-radius:12px; padding:6px; }"
            "QMenu::item { padding:6px 14px; border-radius:7px; }"
            "QMenu::item:selected { background:rgba(76,141,246,0.28); }"
        )
        style_menu = menu.addMenu("Card Style")
        for sk, sd in CLOCK_STYLES.items():
            a = style_menu.addAction(f"{'✓ ' if sk == self.style_key else '   '}{sd['name']}")
            a.triggered.connect(lambda _=False, k=sk: self._select_style(k))

        theme_menu = menu.addMenu("Series Theme")
        for key, td in CLOCK_THEMES.items():
            act = theme_menu.addAction(f"{'✓ ' if key == self.theme_key else '   '}{td['name']}")
            act.triggered.connect(lambda _=False, k=key: self._select_theme(k))

        menu.addSeparator()
        pin_act = menu.addAction(f"{'✓ ' if self._on_top else '   '}Always on Top")
        pin_act.triggered.connect(self._toggle_pin)
        tools_act = menu.addAction("✦ Open Desktop Studio")
        tools_act.triggered.connect(self.tools_requested.emit)
        hide_act = menu.addAction("Hide Clock Widget")
        hide_act.triggered.connect(self.hide_requested.emit)
        menu.exec(global_pos)

    def _select_theme(self, key: str):
        self.set_theme(key)
        self.theme_changed.emit(key)

    def _select_style(self, key: str):
        self.set_style(key)
        self.style_changed.emit(key)

    def _toggle_pin(self):
        self.set_on_top(not self._on_top)
        self.pin_toggled.emit(self._on_top)

    def _draw_glow_text(self, p: QPainter, rect: QRectF, flags: int, text: str, font: QFont, fg: QColor, glow: Optional[QColor] = None):
        p.setFont(font)
        if glow is not None:
            p.setPen(glow)
            p.drawText(rect.translated(1.2, 1.2), flags, text)
        p.setPen(fg)
        p.drawText(rect, flags, text)

    def paintEvent(self, event):
        t = CLOCK_THEMES[self.theme_key]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.scale(self._scale, self._scale)

        # Edge-to-edge card (eliminates Windows outer gap completely)
        card = QRectF(0.75, 0.75, self._base_w - 1.5, self._base_h - 1.5)
        radius = 22.0
        clip = QPainterPath()
        clip.addRoundedRect(card, radius, radius)

        p.save()
        p.setClipPath(clip)
        # Slightly translucent artwork so underlying wallpaper bleeds subtly like real iOS Liquid Glass
        p.setOpacity(0.86)
        if not self._bg_pixmap.isNull():
            p.drawPixmap(card.toRect(), self._bg_pixmap)
        else:
            p.fillPath(clip, QColor(12, 16, 22, 225))
        p.restore()

        now = datetime.datetime.now()
        date_en = now.strftime("%a, %b %d")
        day_only = now.strftime("%A")
        if self.use_24h:
            hm = now.strftime("%H:%M")
            ampm = ""
        else:
            hm = now.strftime("%I:%M").lstrip("0") or "12:00"
            ampm = now.strftime("%p")
        sec = now.strftime("%S")

        if self.style_key == "style1":
            self._paint_style1_clock(p, t, hm, sec, ampm, date_en, day_only)
        elif self.style_key == "style2":
            self._paint_style2_clock(p, t, hm, sec, ampm, date_en, day_only)
        else:
            self._paint_style3_clock(p, t, hm, sec, ampm, date_en, day_only)

        self._paint_iphone_liquid_glass(p, card, t["border"], radius, intensity=self._liquid, phase=self._phase)

    def _paint_style1_clock(self, p: QPainter, t: dict, hm: str, sec: str, ampm: str, date_en: str, day_only: str):
        panel = QRectF(16, 132, 178, 122)
        pp = QPainterPath()
        pp.addRoundedRect(panel, 16, 16)
        p.save()
        p.fillPath(pp, QColor(12, 14, 20, 118))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 64), 1.0))
        p.drawPath(pp)
        p.restore()

        f_clk = QFont(t["font_clock"], 28, QFont.Weight.Bold if self.theme_key != "the_mentalist" else QFont.Weight.Normal)
        self._draw_glow_text(p, QRectF(26, 138, 118, 44), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hm, f_clk, t["text"], t["glow"])

        f_sec = QFont("Consolas", 11, QFont.Weight.Bold)
        p.setFont(f_sec)
        p.setPen(t["accent"])
        p.drawText(QRectF(144, 144, 44, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{ampm}\n:{sec}" if ampm else f":{sec}")

        f_dt = QFont(t["font_date"], 9, QFont.Weight.DemiBold)
        p.setFont(f_dt)
        p.setPen(t["subtext"])
        p.drawText(QRectF(26, 192, 158, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, date_en)
        p.setPen(t["text"])
        p.drawText(QRectF(26, 216, 158, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, day_only)

    def _paint_style2_clock(self, p: QPainter, t: dict, hm: str, sec: str, ampm: str, date_en: str, day_only: str):
        is_light = self.theme_key == "the_mentalist"
        ink_main = QColor(24, 20, 18) if is_light else t["text"]
        ink_sub = QColor(72, 62, 54) if is_light else t["subtext"]
        ink_acc = QColor(185, 28, 28) if is_light else t["accent"]
        glow = None if is_light else t["glow"]
        div_col = QColor(40, 32, 28, 70) if is_light else QColor(255, 255, 255, 65)

        p.setPen(QPen(div_col, 1.2))
        p.drawLine(274, 28, 274, 130)

        f_clk = QFont(t["font_clock"], 28, QFont.Weight.Bold if self.theme_key != "the_mentalist" else QFont.Weight.Normal)
        self._draw_glow_text(p, QRectF(288, 26, 130, 44), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hm, f_clk, ink_main, glow)

        p.setPen(ink_acc)
        p.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        p.drawText(QRectF(412, 32, 52, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{ampm} :{sec}".strip())

        p.setPen(ink_sub)
        p.setFont(QFont(t["font_date"], 9, QFont.Weight.DemiBold))
        p.drawText(QRectF(288, 76, 166, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, date_en)
        p.setPen(ink_main)
        p.drawText(QRectF(288, 98, 166, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, day_only)

    def _paint_style3_clock(self, p: QPainter, t: dict, hm: str, sec: str, ampm: str, date_en: str, day_only: str):
        is_light = self.theme_key == "the_mentalist"
        ink_main = QColor(28, 22, 20) if is_light else t["text"]
        ink_sub = QColor(86, 72, 62) if is_light else t["subtext"]
        ink_acc = QColor(185, 28, 28) if is_light else t["accent"]
        glow = None if is_light else t["glow"]

        f_clk = QFont(t["font_clock"], 29, QFont.Weight.Normal if self.theme_key == "the_mentalist" else QFont.Weight.Bold)
        self._draw_glow_text(p, QRectF(176, 26, 136, 46), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, hm, f_clk, ink_main, glow)

        p.setPen(ink_acc)
        p.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        p.drawText(QRectF(316, 36, 38, 30), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ampm or f":{sec}")

        p.setPen(ink_sub)
        p.setFont(QFont(t["font_date"], 9, QFont.Weight.DemiBold))
        p.drawText(QRectF(184, 74, 164, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, date_en)
        p.setPen(ink_main)
        p.drawText(QRectF(184, 96, 164, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, day_only)


class _MarketFetchThread(QThread):
    fetched = pyqtSignal(dict)

    def __init__(self, fetch_fn: Callable[[], dict]):
        super().__init__()
        self._fetch_fn = fetch_fn

    def run(self):
        try:
            data = self._fetch_fn()
            if isinstance(data, dict):
                self.fetched.emit(data)
        except Exception:
            self.fetched.emit({"offline": True, "assets": []})


MARKET_THEMES = {
    "bull_bear": {
        "name": "Bull vs Bear",
        "fa_name": "گاو و خرس",
        "asset": ("market_bg.png",),
        "card_size": (576, 222),
        "pop_top": 0,
        "radius": 22.0,
        "show_mini_clock": True,
        "border": QColor(165, 235, 200, 175),
        "clip_to_card": True,
        "row_x": 310,
        "row_right": 556,
        "badge_x": 324,
        "text_x": 342,
        "price_x": 404,
        "pct_x": 494,
        "row_y0": 40.0,
        "row_step": 43.0,
    },
    "breaking_bad": {
        "name": "Breaking Bad",
        "fa_name": "برکینگ بد",
        "asset": ("market_bgs", "breaking_bad.png"),
        "overlay_asset": ("market_bgs", "breaking_bad_hat.png"),
        "card_size": (576, 214),
        "pop_top": 24,
        "radius": 22.0,
        "show_mini_clock": False,
        "border": QColor(145, 245, 195, 185),
        "clip_to_card": False,
        "row_x": 248,
        "row_right": 524,
        "badge_x": 266,
        "text_x": 286,
        "price_x": 356,
        "pct_x": 454,
        "row_y0": 38.0,
        "row_step": 41.0,
    },
    "stranger_things": {
        "name": "Stranger Things",
        "fa_name": "استرنجر تینگز",
        "asset": ("market_bgs", "stranger_things.png"),
        "card_size": (540, 244),
        "pop_top": 0,
        "radius": 23.0,
        "show_mini_clock": False,
        "border": QColor(255, 120, 140, 185),
        "clip_to_card": False,
        "row_x": 226,
        "row_right": 522,
        "badge_x": 246,
        "text_x": 266,
        "price_x": 344,
        "pct_x": 448,
        "row_y0": 42.0,
        "row_step": 46.0,
    },
    "the_mentalist": {
        "name": "The Mentalist",
        "fa_name": "د منتالیست",
        "asset": ("market_bgs", "the_mentalist.png"),
        "card_size": (540, 244),
        "pop_top": 0,
        "radius": 23.0,
        "show_mini_clock": False,
        "border": QColor(255, 130, 120, 180),
        "clip_to_card": False,
        "row_x": 226,
        "row_right": 522,
        "badge_x": 246,
        "text_x": 266,
        "price_x": 344,
        "pct_x": 448,
        "row_y0": 42.0,
        "row_step": 46.0,
    },
}


_BADGE_THEME_PALETTES = {
    "breaking_bad": {
        "disc_top": QColor(12, 26, 18),
        "disc_bot": QColor(5, 11, 8),
        "rim1": QColor(110, 245, 175, 225),
        "rim2": QColor(234, 179, 8, 210),
        "glow": QColor(34, 197, 94, 72),
        "usd1": QColor(187, 247, 208),
        "usd2": QColor(34, 197, 94),
        "usdt1": QColor(52, 211, 153),
        "usdt2": QColor(4, 120, 87),
        "gold_hi": QColor(254, 249, 195),
        "gold_mid": QColor(245, 158, 11),
        "gold_lo": QColor(146, 64, 14),
        "btc_hi": QColor(253, 224, 71),
        "btc_lo": QColor(202, 138, 4),
    },
    "stranger_things": {
        "disc_top": QColor(28, 10, 15),
        "disc_bot": QColor(11, 4, 7),
        "rim1": QColor(255, 70, 98, 235),
        "rim2": QColor(251, 146, 60, 200),
        "glow": QColor(239, 68, 68, 82),
        "usd1": QColor(254, 205, 211),
        "usd2": QColor(244, 63, 94),
        "usdt1": QColor(45, 212, 191),
        "usdt2": QColor(15, 118, 110),
        "gold_hi": QColor(254, 240, 138),
        "gold_mid": QColor(249, 115, 22),
        "gold_lo": QColor(154, 52, 18),
        "btc_hi": QColor(251, 191, 36),
        "btc_lo": QColor(220, 38, 38),
    },
    "the_mentalist": {
        "disc_top": QColor(28, 22, 19),
        "disc_bot": QColor(12, 10, 11),
        "rim1": QColor(253, 230, 138, 225),
        "rim2": QColor(220, 38, 38, 205),
        "glow": QColor(245, 158, 11, 64),
        "usd1": QColor(248, 250, 252),
        "usd2": QColor(251, 191, 36),
        "usdt1": QColor(52, 211, 153),
        "usdt2": QColor(6, 95, 70),
        "gold_hi": QColor(254, 243, 199),
        "gold_mid": QColor(217, 119, 6),
        "gold_lo": QColor(120, 53, 15),
        "btc_hi": QColor(252, 211, 77),
        "btc_lo": QColor(180, 83, 9),
    },
    "bull_bear": {
        "disc_top": QColor(15, 22, 34),
        "disc_bot": QColor(7, 10, 16),
        "rim1": QColor(52, 211, 153, 225),
        "rim2": QColor(248, 113, 113, 215),
        "glow": QColor(59, 130, 246, 70),
        "usd1": QColor(147, 197, 253),
        "usd2": QColor(37, 99, 235),
        "usdt1": QColor(52, 211, 153),
        "usdt2": QColor(5, 150, 105),
        "gold_hi": QColor(254, 249, 195),
        "gold_mid": QColor(245, 158, 11),
        "gold_lo": QColor(146, 64, 14),
        "btc_hi": QColor(253, 224, 71),
        "btc_lo": QColor(217, 119, 6),
    },
}


class MarketGlassWidget(BaseGlassWidget):
    """iPhone Liquid Glass Market Widget with 4 themes (incl. 3D pop-out cards) & offline cache."""

    hide_requested = pyqtSignal()
    pin_toggled = pyqtSignal(bool)
    theme_changed = pyqtSignal(str)
    tools_requested = pyqtSignal()

    def __init__(
        self,
        fetch_fn: Callable[[], dict],
        theme: str = "bull_bear",
        refresh_sec: int = 45,
        on_top: bool = False,
        opacity: float = 0.94,
        liquid: float = 0.95,
        scale: float = 1.0,
    ):
        self.theme_key = theme if theme in MARKET_THEMES else "bull_bear"
        th = MARKET_THEMES[self.theme_key]
        cw, ch = th["card_size"]
        pop = th["pop_top"]
        super().__init__(cw, ch + pop, on_top=on_top, opacity=opacity, liquid=liquid, scale=scale)
        self._fetch_fn = fetch_fn
        cached = _load_market_cache()
        self._assets = (cached.get("assets") or [])[:4]
        self._offline = bool(self._assets)
        self._usd_sources = int(cached.get("usd_sources") or 0)
        self._phase = 0.0
        self._worker: Optional[_MarketFetchThread] = None
        self._bg_pixmap = QPixmap()
        self._overlay_pixmap = QPixmap()
        self._apply_theme_layout()

        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_ui)
        self._clock_timer.start(1000)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_now)
        self._timer.start(max(15, refresh_sec) * 1000)
        QTimer.singleShot(250, self.refresh_now)

    def _apply_theme_layout(self):
        th = MARKET_THEMES[self.theme_key]
        cw, ch = th["card_size"]
        pop = th["pop_top"]
        self._base_w = cw
        self._base_h = ch + pop
        self._pop_top = float(pop)
        self._card_radius = float(th["radius"])
        bg_path = _asset_path(*th["asset"])
        self._bg_pixmap = QPixmap(bg_path) if bg_path else QPixmap()
        ov_tuple = th.get("overlay_asset")
        ov_path = _asset_path(*ov_tuple) if ov_tuple else ""
        self._overlay_pixmap = QPixmap(ov_path) if ov_path else QPixmap()
        self._apply_scaled_size()
        self.update()

    def set_theme(self, theme: str):
        if theme in MARKET_THEMES and theme != self.theme_key:
            self.theme_key = theme
            self._apply_theme_layout()

    def _region_qimage(self, pw: int, ph: int) -> Optional[QImage]:
        if self._pop_top <= 0 or self._bg_pixmap.isNull():
            return None
        return self._bg_pixmap.toImage().scaled(
            pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )

    def _tick_ui(self):
        self._phase = (self._phase + 0.15) % (math.pi * 2)
        self.update()

    def set_refresh_interval(self, sec: int):
        self._timer.setInterval(max(15, sec) * 1000)

    def refresh_now(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = _MarketFetchThread(self._fetch_fn)
        self._worker.fetched.connect(self._on_data)
        self._worker.start()

    def _on_data(self, data: dict):
        is_off = bool(data.get("offline"))
        assets = data.get("assets") or []
        if assets:
            self._assets = assets[:4]
            self._offline = is_off
            self._usd_sources = int(data.get("usd_sources") or 0)
        elif is_off:
            self._offline = True
        # Fast post-boot retry if offline (e.g. Wi-Fi connecting right after Windows startup)
        if self._offline:
            QTimer.singleShot(6000, self.refresh_now)
        self.update()

    def _select_theme(self, key: str):
        self.set_theme(key)
        self.theme_changed.emit(key)

    def _open_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background:#0c0f16; color:#f1f5f9; border:1px solid rgba(255,255,255,0.16); border-radius:12px; padding:6px; }"
            "QMenu::item { padding:6px 14px; border-radius:7px; }"
            "QMenu::item:selected { background:rgba(76,141,246,0.28); }"
        )
        theme_menu = menu.addMenu("Card Theme")
        for key, td in MARKET_THEMES.items():
            act = theme_menu.addAction(f"{'✓ ' if key == self.theme_key else '   '}{td['name']}")
            act.triggered.connect(lambda _=False, k=key: self._select_theme(k))

        ref = menu.addAction("↻ Refresh Live Prices")
        ref.triggered.connect(self.refresh_now)
        pin_act = menu.addAction(f"{'✓ ' if self._on_top else '   '}Always on Top")
        pin_act.triggered.connect(self._toggle_pin)
        tools_act = menu.addAction("✦ Open Desktop Studio")
        tools_act.triggered.connect(self.tools_requested.emit)
        menu.addSeparator()
        hide_act = menu.addAction("Hide Market Widget")
        hide_act.triggered.connect(self.hide_requested.emit)
        menu.exec(global_pos)

    def _toggle_pin(self):
        self.set_on_top(not self._on_top)
        self.pin_toggled.emit(self._on_top)

    def _draw_asset_badge(self, p: QPainter, cx: float, cy: float, aid: str):
        pal = _BADGE_THEME_PALETTES.get(self.theme_key, _BADGE_THEME_PALETTES["bull_bear"])
        r = 12.2
        p.save()

        # Subtle theme aura halo behind medallion
        aura = QRadialGradient(QPointF(cx, cy), r + 4.5)
        aura.setColorAt(0.35, pal["glow"])
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(aura)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), r + 4.5, r + 4.5)

        # Smoked obsidian Liquid Glass medallion base + theme-matched chrome rim
        disc_grad = QLinearGradient(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        disc_grad.setColorAt(0.0, pal["disc_top"])
        disc_grad.setColorAt(1.0, pal["disc_bot"])
        rim_grad = QLinearGradient(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
        rim_grad.setColorAt(0.0, pal["rim1"])
        rim_grad.setColorAt(0.5, QColor(255, 255, 255, 110))
        rim_grad.setColorAt(1.0, pal["rim2"])
        p.setBrush(QBrush(disc_grad))
        p.setPen(QPen(QBrush(rim_grad), 1.35))
        p.drawEllipse(QPointF(cx, cy), r, r)

        if aid == "usd":
            # Inner currency seal ring + metallic $ crest
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(pal["usd1"].red(), pal["usd1"].green(), pal["usd1"].blue(), 75), 0.9, Qt.PenStyle.DashLine))
            p.drawEllipse(QPointF(cx, cy), r - 2.6, r - 2.6)
            fg = QLinearGradient(QPointF(cx, cy - 8), QPointF(cx, cy + 8))
            fg.setColorAt(0.0, pal["usd1"])
            fg.setColorAt(1.0, pal["usd2"])
            p.setPen(QPen(QBrush(fg), 1.0))
            p.setFont(QFont("Bahnschrift", 11, QFont.Weight.Bold))
            p.drawText(QRectF(cx - r, cy - r + 0.5, r * 2, r * 2), Qt.AlignmentFlag.AlignCenter, "$")

        elif aid == "gold18":
            # 3D Stacked Gold Bullion Ingots (two bottom bars + top crown bar)
            def _draw_ingot(bx: float, by: float, bw: float, bh: float):
                # Trapezoidal 3D ingot body
                body = QPainterPath()
                body.moveTo(bx + bw * 0.16, by)
                body.lineTo(bx + bw * 0.84, by)
                body.lineTo(bx + bw, by + bh)
                body.lineTo(bx, by + bh)
                body.closeSubpath()
                bg_g = QLinearGradient(QPointF(bx, by), QPointF(bx + bw, by + bh))
                bg_g.setColorAt(0.0, pal["gold_hi"])
                bg_g.setColorAt(0.45, pal["gold_mid"])
                bg_g.setColorAt(1.0, pal["gold_lo"])
                p.setBrush(QBrush(bg_g))
                p.setPen(QPen(QColor(255, 250, 220, 145), 0.65))
                p.drawPath(body)
                # Specular top bevel highlight
                p.setPen(QPen(QColor(255, 255, 240, 200), 0.85))
                p.drawLine(QPointF(bx + bw * 0.22, by + 1.0), QPointF(bx + bw * 0.78, by + 1.0))

            _draw_ingot(cx - 7.4, cy + 0.8, 6.8, 4.3)
            _draw_ingot(cx + 0.6, cy + 0.8, 6.8, 4.3)
            _draw_ingot(cx - 3.6, cy - 4.4, 7.2, 4.5)

        elif aid == "usdt":
            # Faceted Hexagonal Crystal Shield + crisp Tether glyph
            hr = 8.4
            hex_p = QPainterPath()
            for k in range(6):
                ang = math.radians(60 * k - 30)
                px = cx + hr * math.cos(ang)
                py = cy + hr * math.sin(ang)
                if k == 0:
                    hex_p.moveTo(px, py)
                else:
                    hex_p.lineTo(px, py)
            hex_p.closeSubpath()
            hg = QLinearGradient(QPointF(cx - hr, cy - hr), QPointF(cx + hr, cy + hr))
            hg.setColorAt(0.0, pal["usdt1"])
            hg.setColorAt(1.0, pal["usdt2"])
            p.setBrush(QBrush(hg))
            p.setPen(QPen(QColor(220, 255, 245, 165), 0.85))
            p.drawPath(hex_p)
            p.setPen(QColor(245, 255, 252))
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            p.drawText(QRectF(cx - hr, cy - hr + 0.4, hr * 2, hr * 2), Qt.AlignmentFlag.AlignCenter, "₮")

        else:
            # Tilted Coined Bitcoin Medallion with beveled inner rim
            cr = 8.3
            cg = QLinearGradient(QPointF(cx - cr, cy - cr), QPointF(cx + cr, cy + cr))
            cg.setColorAt(0.0, pal["btc_hi"])
            cg.setColorAt(1.0, pal["btc_lo"])
            p.setBrush(QBrush(cg))
            p.setPen(QPen(QColor(255, 248, 210, 175), 0.9))
            p.drawEllipse(QPointF(cx, cy), cr, cr)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(90, 45, 5, 95), 0.7))
            p.drawEllipse(QPointF(cx, cy), cr - 2.0, cr - 2.0)
            p.save()
            p.translate(cx, cy)
            p.rotate(-10.0)
            p.setPen(QColor(255, 253, 242))
            p.setFont(QFont("Segoe UI", 10, QFont.Weight.ExtraBold))
            p.drawText(QRectF(-cr, -cr, cr * 2, cr * 2), Qt.AlignmentFlag.AlignCenter, "₿")
            p.restore()

        # Glossy top iPhone Liquid Glass lens arc over badge
        gl_clip = QPainterPath()
        gl_clip.addEllipse(QPointF(cx, cy), r - 0.6, r - 0.6)
        p.setClipPath(gl_clip)
        gl = QLinearGradient(QPointF(cx, cy - r), QPointF(cx, cy))
        gl.setColorAt(0.0, QColor(255, 255, 255, 92))
        gl.setColorAt(0.65, QColor(255, 255, 255, 16))
        gl.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(gl))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy - r * 0.45), r * 0.88, r * 0.56)

        p.restore()

    def paintEvent(self, event):
        th = MARKET_THEMES[self.theme_key]
        cw, ch = th["card_size"]
        pop = float(th["pop_top"])
        radius = float(th["radius"])
        card = QRectF(0.75, pop + 0.75, cw - 1.5, ch - 1.5)
        clip = QPainterPath()
        clip.addRoundedRect(card, radius, radius)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.scale(self._scale, self._scale)

        p.save()
        if th["clip_to_card"]:
            p.setClipPath(clip)
            p.setOpacity(0.88)
            if not self._bg_pixmap.isNull():
                p.drawPixmap(card.toRect(), self._bg_pixmap)
            else:
                p.fillPath(clip, QColor(12, 14, 18, 225))
        else:
            p.setOpacity(0.99)
            if not self._bg_pixmap.isNull():
                p.drawPixmap(QRectF(0, 0, self._base_w, self._base_h).toRect(), self._bg_pixmap)
            else:
                p.fillPath(clip, QColor(12, 14, 18, 225))
        p.restore()

        tint = QColor(248, 113, 113, 170) if self._offline else th["border"]
        self._paint_iphone_liquid_glass(p, card, tint, radius, intensity=self._liquid, phase=self._phase)

        # Draw seamless full-hat overlay (crown + brim) after glass veil so dark hat color is 100% uniform
        if not self._overlay_pixmap.isNull():
            p.save()
            p.setOpacity(1.0)
            p.drawPixmap(QRectF(0, 0, self._base_w, self._base_h).toRect(), self._overlay_pixmap)
            p.restore()
        elif pop > 0 and not self._bg_pixmap.isNull():
            p.save()
            p.setOpacity(0.99)
            src_h = (pop + 2.5) / self._base_h * self._bg_pixmap.height()
            p.drawPixmap(
                QRectF(0, 0, self._base_w, pop + 2.5),
                self._bg_pixmap,
                QRectF(0, 0, float(self._bg_pixmap.width()), src_h),
            )
            p.restore()

        if th["show_mini_clock"]:
            now = datetime.datetime.now()
            hm = now.strftime("%I:%M").lstrip("0") or "12:00"
            ampm = now.strftime("%p")
            date_en = now.strftime("%a, %b %d")

            f_hm = QFont("Segoe UI", 22, QFont.Weight.Light)
            p.setPen(QColor(236, 253, 245))
            p.setFont(f_hm)
            p.drawText(QRectF(22, pop + 14, 108, 36), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hm)
            hm_w = p.fontMetrics().horizontalAdvance(hm)
            p.setPen(QColor(167, 243, 208))
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            p.drawText(QRectF(22 + hm_w + 5, pop + 20, 34, 26), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ampm)
            p.setPen(QColor(180, 210, 195))
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
            p.drawText(QRectF(24, pop + 50, 140, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, date_en)

        # Top-right status inside card: OFFLINE badge vs Live multi-source bars
        p.save()
        if self._offline:
            badge_r = QRectF(cw - 152, pop + 11, 134, 20)
            bp = QPainterPath()
            bp.addRoundedRect(badge_r, 10.0, 10.0)
            p.fillPath(bp, QColor(185, 28, 28, 175))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(252, 165, 165, 180), 1.0))
            p.drawPath(bp)
            p.setPen(QColor(254, 226, 226))
            p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
            p.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, "OFFLINE • LAST PRICE")
        else:
            if self._usd_sources > 0:
                p.setPen(QColor(148, 163, 184))
                p.setFont(QFont("Consolas", 7, QFont.Weight.Bold))
                p.drawText(QRectF(cw - 130, pop + 11, 78, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{self._usd_sources} SRC")
            bar_col = QColor(134, 239, 172, 200) if self._assets else QColor(148, 163, 184, 160)
            p.setBrush(bar_col)
            p.setPen(Qt.PenStyle.NoPen)
            for bi in range(4):
                bh = 5 + bi * 3.5
                p.drawRoundedRect(QRectF(cw - 46 + bi * 5.5, pop + 27 - bh, 3.2, bh), 1.5, 1.5)
        p.restore()

        if not self._assets:
            p.setPen(QColor(200, 210, 225))
            p.setFont(QFont("Segoe UI", 10))
            msg = "Offline — No cached prices yet" if self._offline else "Checking live markets..."
            p.drawText(QRectF(th["row_x"], pop + 42, th["row_right"] - th["row_x"], ch - 62), Qt.AlignmentFlag.AlignCenter, msg)
        else:
            y = pop + th["row_y0"]
            for idx, a in enumerate(self._assets):
                if idx > 0:
                    p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
                    p.drawLine(int(th["row_x"]), int(y - 3), int(th["row_right"]), int(y - 3))

                aid = a.get("id", "usd")
                self._draw_asset_badge(p, th["badge_x"], y + 19, aid)

                p.setPen(QColor(248, 250, 252))
                p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                p.drawText(QRectF(th["text_x"], y + 2, 70, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, a.get("code", ""))

                p.setPen(QColor(166, 173, 186))
                p.setFont(QFont("Segoe UI", 8))
                p.drawText(QRectF(th["text_x"], y + 19, 72, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, a.get("sub", ""))

                price_val = int(round(float(a.get("price") or 0)))
                unit = a.get("unit", "T")
                price_str = f"{price_val:,} $" if unit == "$" else f"{price_val:,}"
                p.setPen(QColor(250, 250, 252))
                p.setFont(QFont("Bahnschrift", 11, QFont.Weight.DemiBold))
                p.drawText(QRectF(th["price_x"], y + 6, 94, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, price_str)

                ch_pct = float(a.get("change_pct") or 0.0)
                is_up = ch_pct >= 0
                ch_col = QColor(74, 222, 128) if is_up else QColor(248, 113, 113)
                arrow = "▲" if is_up else "▼"
                sign = "+" if ch_pct > 0 else ""
                p.setPen(ch_col)
                p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                p.drawText(QRectF(th["pct_x"], y + 6, th["row_right"] - th["pct_x"] + 2, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{arrow} {sign}{ch_pct:.2f}%")

                y += th["row_step"]


class SystemMonitorGlassWidget(BaseGlassWidget):
    """iPhone Liquid Glass Desktop System Monitor (CPU, RAM, Disk, Network speed)."""

    hide_requested = pyqtSignal()
    pin_toggled = pyqtSignal(bool)
    tools_requested = pyqtSignal()

    def __init__(self, on_top: bool = False, opacity: float = 0.92, liquid: float = 0.95, scale: float = 1.0):
        super().__init__(268, 182, on_top=on_top, opacity=opacity, liquid=liquid, scale=scale)
        self._reader = SystemMetricsReader()
        self._metrics = self._reader.sample()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sample)
        self._timer.start(1500)

    def _sample(self):
        self._metrics = self._reader.sample()
        self.update()

    def _open_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background:#0c0f16; color:#f1f5f9; border:1px solid rgba(255,255,255,0.16); border-radius:12px; padding:6px; }"
            "QMenu::item { padding:6px 14px; border-radius:7px; }"
            "QMenu::item:selected { background:rgba(76,141,246,0.28); }"
        )
        pin_act = menu.addAction(f"{'✓ ' if self._on_top else '   '}Always on Top")
        pin_act.triggered.connect(self._toggle_pin)
        tools_act = menu.addAction("✦ Open Desktop Studio")
        tools_act.triggered.connect(self.tools_requested.emit)
        menu.addSeparator()
        hide_act = menu.addAction("Hide System Monitor")
        hide_act.triggered.connect(self.hide_requested.emit)
        menu.exec(global_pos)

    def _toggle_pin(self):
        self.set_on_top(not self._on_top)
        self.pin_toggled.emit(self._on_top)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(self._scale, self._scale)

        card = QRectF(0.75, 0.75, self._base_w - 1.5, self._base_h - 1.5)
        self._paint_glass_card(
            p,
            card,
            QColor(18, 20, 32, 208),
            QColor(10, 12, 20, 224),
            QColor(185, 130, 255, 165),
            QColor(139, 92, 246, 65),
            radius=22.0,
        )

        p.setPen(QColor(241, 245, 249))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        p.drawText(QRectF(18, 12, 145, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "System Monitor")

        m = self._metrics
        dn = f"{m['down_kbps']/1024:.1f} MB/s" if m["down_kbps"] >= 1024 else f"{m['down_kbps']:.0f} KB/s"
        up = f"{m['up_kbps']/1024:.1f} MB/s" if m["up_kbps"] >= 1024 else f"{m['up_kbps']:.0f} KB/s"
        p.setPen(QColor(164, 178, 198))
        p.setFont(QFont("Consolas", 8))
        p.drawText(QRectF(138, 12, 112, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"↓{dn}")

        bars = [
            ("CPU", m["cpu_pct"], f"{m['cpu_pct']:.0f}%", QColor(96, 165, 250)),
            ("RAM", m["ram_pct"], f"{m['ram_used_gb']}/{m['ram_total_gb']} GB", QColor(192, 132, 252)),
            ("DISK C:", m["disk_pct"], f"{m['disk_free_gb']} GB Free", QColor(52, 211, 153)),
        ]
        y = 44.0
        for label, pct, right_txt, col in bars:
            p.setPen(QColor(226, 232, 240))
            p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            p.drawText(QRectF(18, y, 80, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            p.setPen(QColor(164, 178, 198))
            p.drawText(QRectF(94, y, 154, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, right_txt)

            track = QRectF(18, y + 18, self._base_w - 36, 7)
            tp = QPainterPath()
            tp.addRoundedRect(track, 3.5, 3.5)
            p.fillPath(tp, QColor(255, 255, 255, 26))

            fill_w = max(4.0, track.width() * min(1.0, max(0.0, pct / 100.0)))
            fp = QPainterPath()
            fp.addRoundedRect(QRectF(track.left(), track.top(), fill_w, track.height()), 3.5, 3.5)
            p.fillPath(fp, col)
            y += 34.0

        p.setPen(QColor(164, 178, 198))
        p.setFont(QFont("Consolas", 8))
        p.drawText(QRectF(18, 146, self._base_w - 36, 18), Qt.AlignmentFlag.AlignCenter, f"NET   ↓ {dn}   |   ↑ {up}")
