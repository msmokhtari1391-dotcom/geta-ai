# -*- coding: utf-8 -*-
"""Native PyQt6 panels: Widgets control, 7x5 Wallpaper Scheduler, Downloader, and KataBump Settings."""

import datetime
import os
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QThread, QTime, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from api_client import GetaApiClient
from config import DEFAULT_DAYS, is_windows_autorun_enabled, set_windows_autorun
from wallpaper_engine import apply_wallpaper
from widgets import CLOCK_THEMES


class _AsyncWorker(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            res = self._fn()
            self.finished_ok.emit(res)
        except Exception as e:
            self.failed.emit(str(e))


def _card_frame() -> QFrame:
    f = QFrame()
    f.setObjectName("GlassCard")
    return f


class WidgetsPanel(QWidget):
    """Control center for glassmorphic Clock & Live Market desktop widgets."""

    config_updated = pyqtSignal()
    reset_positions_requested = pyqtSignal()
    refresh_market_requested = pyqtSignal()

    def __init__(self, get_cfg: Callable[[], dict], save_cfg: Callable[[dict], None]):
        super().__init__()
        self.get_cfg = get_cfg
        self.save_cfg = save_cfg
        self._theme_buttons = {}
        self._build_ui()
        self.sync_from_config()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)

        title = QLabel("ویجت‌های شیشه‌ای دسکتاپ")
        title.setObjectName("PageTitle")
        sub = QLabel("ویجت‌ها همیشه به‌صورت شیشه‌ای روی دسکتاپ قرار می‌گیرند. با کلیک راست روی هر ویجت هم می‌توانید تم یا پین را عوض کنید.")
        sub.setObjectName("PageSub")
        sub.setWordWrap(True)
        outer.addWidget(title)
        outer.addWidget(sub)

        # Clock card
        clock_card = _card_frame()
        cl = QVBoxLayout(clock_card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(12)

        row_top = QHBoxLayout()
        lbl_c = QLabel("⏰ ویجت ساعت تم‌دار")
        lbl_c.setObjectName("CardTitle")
        self.chk_clock = QCheckBox("نمایش روی دسکتاپ")
        self.chk_clock.toggled.connect(self._save_widget_prefs)
        row_top.addWidget(lbl_c)
        row_top.addStretch()
        row_top.addWidget(self.chk_clock)
        cl.addLayout(row_top)

        # Theme cards row
        themes_row = QHBoxLayout()
        themes_row.setSpacing(10)
        theme_meta = [
            ("breaking_bad", "Breaking Bad", "برکینگ بد • سبز شیمیایی", "#22C55E", "#0A1A12"),
            ("stranger_things", "Stranger Things", "استرنجر تینگز • نئون قرمز", "#FF3B56", "#160914"),
            ("the_mentalist", "The Mentalist", "د منتالیست • طلایی و CBI", "#F5C451", "#0C1220"),
        ]
        for key, en, fa, accent, bg in theme_meta:
            btn = QPushButton(f"{en}\n{fa}")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(64)
            btn.setProperty("accent", accent)
            btn.setProperty("bg", bg)
            btn.clicked.connect(lambda checked=False, k=key: self._pick_theme(k))
            self._theme_buttons[key] = btn
            themes_row.addWidget(btn)
        cl.addLayout(themes_row)

        opts_row = QHBoxLayout()
        self.chk_clock_top = QCheckBox("همیشه روی پنجره‌ها")
        self.chk_clock_top.toggled.connect(self._save_widget_prefs)
        self.chk_clock_24h = QCheckBox("ساعت ۲۴ ساعته")
        self.chk_clock_24h.toggled.connect(self._save_widget_prefs)
        opts_row.addWidget(self.chk_clock_top)
        opts_row.addWidget(self.chk_clock_24h)
        opts_row.addStretch()

        op_lbl = QLabel("شفافیت:")
        self.sld_clock_op = QSlider(Qt.Orientation.Horizontal)
        self.sld_clock_op.setRange(50, 100)
        self.sld_clock_op.setFixedWidth(130)
        self.sld_clock_op.valueChanged.connect(self._save_widget_prefs)
        opts_row.addWidget(op_lbl)
        opts_row.addWidget(self.sld_clock_op)
        cl.addLayout(opts_row)
        outer.addWidget(clock_card)

        # Market card
        mkt_card = _card_frame()
        ml = QVBoxLayout(mkt_card)
        ml.setContentsMargins(18, 16, 18, 16)
        ml.setSpacing(12)

        m_top = QHBoxLayout()
        lbl_m = QLabel("💎 ویجت نرخ لحظه‌ای دلار، تتر، طلا و بیت‌کوین")
        lbl_m.setObjectName("CardTitle")
        self.chk_market = QCheckBox("نمایش روی دسکتاپ")
        self.chk_market.toggled.connect(self._save_widget_prefs)
        m_top.addWidget(lbl_m)
        m_top.addStretch()
        m_top.addWidget(self.chk_market)
        ml.addLayout(m_top)

        m_opts = QHBoxLayout()
        self.chk_market_top = QCheckBox("همیشه روی پنجره‌ها")
        self.chk_market_top.toggled.connect(self._save_widget_prefs)
        m_opts.addWidget(self.chk_market_top)
        m_opts.addStretch()

        m_opts.addWidget(QLabel("بروزرسانی هر (ثانیه):"))
        self.spn_refresh = QSpinBox()
        self.spn_refresh.setRange(15, 600)
        self.spn_refresh.setSingleStep(15)
        self.spn_refresh.valueChanged.connect(self._save_widget_prefs)
        m_opts.addWidget(self.spn_refresh)

        btn_ref = QPushButton("↻ بروزرسانی الان")
        btn_ref.setObjectName("SecondaryBtn")
        btn_ref.clicked.connect(self.refresh_market_requested.emit)
        m_opts.addWidget(btn_ref)
        ml.addLayout(m_opts)
        outer.addWidget(mkt_card)

        # Actions footer
        foot = QHBoxLayout()
        btn_reset = QPushButton("بازنشانی مکان ویجت‌ها روی دسکتاپ")
        btn_reset.setObjectName("SecondaryBtn")
        btn_reset.clicked.connect(self.reset_positions_requested.emit)
        foot.addWidget(btn_reset)
        foot.addStretch()
        outer.addLayout(foot)
        outer.addStretch()

    def _style_theme_buttons(self, selected: str):
        for k, btn in self._theme_buttons.items():
            accent = btn.property("accent")
            bg = btn.property("bg")
            is_sel = (k == selected)
            btn.setChecked(is_sel)
            border = f"2px solid {accent}" if is_sel else "1px solid rgba(255,255,255,0.12)"
            btn.setStyleSheet(
                f"QPushButton {{ background:{bg}; color:#f8fafc; border:{border}; border-radius:14px; "
                f"padding:10px; font-weight:{'700' if is_sel else '500'}; text-align:center; }}"
                f"QPushButton:hover {{ border: 1.5px solid {accent}; }}"
            )

    def _pick_theme(self, key: str):
        cfg = self.get_cfg()
        cfg["widgets"]["clock_theme"] = key
        self.save_cfg(cfg)
        self._style_theme_buttons(key)
        self.config_updated.emit()

    def sync_from_config(self):
        self._loading = True
        w = self.get_cfg().get("widgets", {})
        self.chk_clock.setChecked(bool(w.get("clock_enabled", True)))
        self.chk_clock_top.setChecked(bool(w.get("clock_on_top", False)))
        self.chk_clock_24h.setChecked(bool(w.get("clock_24h", True)))
        self.sld_clock_op.setValue(int(round(float(w.get("clock_opacity", 0.90)) * 100)))
        self._style_theme_buttons(w.get("clock_theme", "breaking_bad"))

        self.chk_market.setChecked(bool(w.get("market_enabled", True)))
        self.chk_market_top.setChecked(bool(w.get("market_on_top", False)))
        self.spn_refresh.setValue(int(w.get("market_refresh_sec", 45)))
        self._loading = False

    def _save_widget_prefs(self):
        if getattr(self, "_loading", False):
            return
        cfg = self.get_cfg()
        w = cfg["widgets"]
        w["clock_enabled"] = self.chk_clock.isChecked()
        w["clock_on_top"] = self.chk_clock_top.isChecked()
        w["clock_24h"] = self.chk_clock_24h.isChecked()
        w["clock_opacity"] = self.sld_clock_op.value() / 100.0
        w["market_enabled"] = self.chk_market.isChecked()
        w["market_on_top"] = self.chk_market_top.isChecked()
        w["market_refresh_sec"] = self.spn_refresh.value()
        self.save_cfg(cfg)
        self.config_updated.emit()


class WallpaperPanel(QWidget):
    """7 days x 5 time-slots automatic Windows desktop wallpaper scheduler."""

    schedule_changed = pyqtSignal()

    def __init__(self, get_cfg: Callable[[], dict], save_cfg: Callable[[dict], None]):
        super().__init__()
        self.get_cfg = get_cfg
        self.save_cfg = save_cfg
        self._slot_widgets = {}
        self._build_ui()
        self.sync_from_config()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(14)

        top = QHBoxLayout()
        tbox = QVBoxLayout()
        title = QLabel("زمان‌بند هوشمند والپیپر ویندوز (۷ روز × ۵ اسلات)")
        title.setObjectName("PageTitle")
        sub = QLabel("برای هر روز هفته تا ۵ ساعت مختلف تعریف کنید و عکس انتخاب کنید؛ سر ساعت تعیین‌شده بک‌گراند لپ‌تاپ خودکار عوض می‌شود.")
        sub.setObjectName("PageSub")
        sub.setWordWrap(True)
        tbox.addWidget(title)
        tbox.addWidget(sub)
        top.addLayout(tbox, 1)

        self.chk_enabled = QCheckBox("زمان‌بند خودکار فعال باشد")
        self.chk_enabled.setStyleSheet("font-weight: 700; font-size: 13px; color: #4ade80;")
        self.chk_enabled.toggled.connect(self._on_master_toggle)
        top.addWidget(self.chk_enabled)
        outer.addLayout(top)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("DayTabs")
        for day_key, day_fa in DEFAULT_DAYS:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(8, 12, 8, 8)
            pl.setSpacing(10)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            container = QWidget()
            cl = QVBoxLayout(container)
            cl.setSpacing(10)

            self._slot_widgets[day_key] = []
            for idx in range(5):
                row_ui = self._make_slot_row(day_key, idx)
                cl.addWidget(row_ui["frame"])
                self._slot_widgets[day_key].append(row_ui)
            cl.addStretch()
            scroll.setWidget(container)
            pl.addWidget(scroll)
            self.tabs.addTab(page, day_fa)

        outer.addWidget(self.tabs, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("StatusBanner")
        outer.addWidget(self.lbl_status)

    def _make_slot_row(self, day_key: str, idx: int) -> dict:
        card = _card_frame()
        hl = QHBoxLayout(card)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(12)

        chk = QCheckBox(f"اسلات {idx + 1}")
        chk.setMinimumWidth(84)
        chk.toggled.connect(lambda _=False, dk=day_key, i=idx: self._save_slot(dk, i))

        ted = QTimeEdit()
        ted.setDisplayFormat("HH:mm")
        ted.setFixedWidth(84)
        ted.timeChanged.connect(lambda _t=None, dk=day_key, i=idx: self._save_slot(dk, i))

        thumb = QLabel("بدون عکس")
        thumb.setFixedSize(72, 42)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setStyleSheet("background:rgba(255,255,255,0.05); border:1px solid rgba(255,255,255,0.12); border-radius:8px; color:#6e737a; font-size:10px;")

        path_lbl = QLabel("عکسی انتخاب نشده")
        path_lbl.setStyleSheet("color:#9aa0a6; font-size:12px;")
        path_lbl.setWordWrap(False)

        btn_pick = QPushButton("انتخاب عکس")
        btn_pick.setObjectName("SecondaryBtn")
        btn_pick.clicked.connect(lambda _=False, dk=day_key, i=idx: self._pick_image(dk, i))

        btn_test = QPushButton("اعمال الان")
        btn_test.setObjectName("PrimaryBtn")
        btn_test.clicked.connect(lambda _=False, dk=day_key, i=idx: self._test_slot(dk, i))

        btn_clr = QPushButton("✕")
        btn_clr.setObjectName("IconBtn")
        btn_clr.setFixedWidth(32)
        btn_clr.setToolTip("پاک کردن عکس")
        btn_clr.clicked.connect(lambda _=False, dk=day_key, i=idx: self._clear_slot(dk, i))

        hl.addWidget(chk)
        hl.addWidget(ted)
        hl.addWidget(thumb)
        hl.addWidget(path_lbl, 1)
        hl.addWidget(btn_pick)
        hl.addWidget(btn_test)
        hl.addWidget(btn_clr)

        return {
            "frame": card,
            "chk": chk,
            "time": ted,
            "thumb": thumb,
            "path_lbl": path_lbl,
            "image_path": "",
        }

    def _set_thumb(self, ui: dict, img_path: str):
        ui["image_path"] = img_path
        if img_path and os.path.isfile(img_path):
            pix = QPixmap(img_path)
            if not pix.isNull():
                ui["thumb"].setPixmap(pix.scaled(72, 42, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
                ui["path_lbl"].setText(os.path.basename(img_path))
                ui["path_lbl"].setToolTip(img_path)
                return
        ui["thumb"].setPixmap(QPixmap())
        ui["thumb"].setText("بدون عکس")
        ui["path_lbl"].setText("عکسی انتخاب نشده" if not img_path else f"یافت نشد: {os.path.basename(img_path)}")

    def sync_from_config(self):
        self._loading = True
        wp = self.get_cfg().get("wallpaper", {})
        self.chk_enabled.setChecked(bool(wp.get("enabled", False)))
        sched = wp.get("schedule", {})
        for day_key, _ in DEFAULT_DAYS:
            slots = sched.get(day_key, [])
            for idx, ui in enumerate(self._slot_widgets[day_key]):
                s = slots[idx] if idx < len(slots) else {}
                ui["chk"].setChecked(bool(s.get("enabled", False)))
                hh, mm = (s.get("time") or "08:00").split(":")[:2]
                ui["time"].setTime(QTime(int(hh), int(mm)))
                self._set_thumb(ui, s.get("image") or "")
        self._loading = False

    def _on_master_toggle(self, checked: bool):
        if getattr(self, "_loading", False):
            return
        cfg = self.get_cfg()
        cfg["wallpaper"]["enabled"] = checked
        cfg["wallpaper"]["last_applied_key"] = ""
        self.save_cfg(cfg)
        self.lbl_status.setText("زمان‌بند والپیپر فعال شد." if checked else "زمان‌بند والپیپر متوقف شد.")
        self.schedule_changed.emit()

    def _save_slot(self, day_key: str, idx: int):
        if getattr(self, "_loading", False):
            return
        ui = self._slot_widgets[day_key][idx]
        cfg = self.get_cfg()
        cfg["wallpaper"]["schedule"][day_key][idx] = {
            "enabled": ui["chk"].isChecked(),
            "time": ui["time"].time().toString("HH:mm"),
            "image": ui["image_path"],
        }
        cfg["wallpaper"]["last_applied_key"] = ""
        self.save_cfg(cfg)
        self.schedule_changed.emit()

    def _pick_image(self, day_key: str, idx: int):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "انتخاب تصویر والپیپر",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not path:
            return
        ui = self._slot_widgets[day_key][idx]
        self._set_thumb(ui, path)
        ui["chk"].setChecked(True)
        self._save_slot(day_key, idx)

    def _clear_slot(self, day_key: str, idx: int):
        ui = self._slot_widgets[day_key][idx]
        self._set_thumb(ui, "")
        ui["chk"].setChecked(False)
        self._save_slot(day_key, idx)

    def _test_slot(self, day_key: str, idx: int):
        ui = self._slot_widgets[day_key][idx]
        ok, msg = apply_wallpaper(ui["image_path"])
        self.lbl_status.setText(("✓ " if ok else "✕ ") + msg)


class DownloaderPanel(QWidget):
    """Telegram / KataBump Downloader hub inside Geta Desktop."""

    open_settings_requested = pyqtSignal()

    def __init__(self, api: GetaApiClient, get_cfg: Callable[[], dict], save_cfg: Callable[[dict], None]):
        super().__init__()
        self.api = api
        self.get_cfg = get_cfg
        self.save_cfg = save_cfg
        self._worker: Optional[_AsyncWorker] = None
        self._build_ui()
        self.sync_from_config()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)

        title = QLabel("دانلودر ابری گتا (متصل به سرور تلگرام کتاپامپ)")
        title.setObjectName("PageTitle")
        sub = QLabel("لینک یوتیوب، اینستاگرام یا فایل دلخواه رو بفرست تا سرور دانلودر کتاپامپ پردازشش کنه.")
        sub.setObjectName("PageSub")
        outer.addWidget(title)
        outer.addWidget(sub)

        conn_card = _card_frame()
        cl = QHBoxLayout(conn_card)
        cl.setContentsMargins(16, 12, 16, 12)
        self.lbl_conn = QLabel("وضعیت سرور دانلودر: تنظیم نشده")
        self.lbl_conn.setStyleSheet("color:#fbbf24; font-weight:600;")
        btn_test = QPushButton("تست اتصال دانلودر")
        btn_test.setObjectName("SecondaryBtn")
        btn_test.clicked.connect(self._test_conn)
        btn_cfg = QPushButton("تنظیم آدرس سرور")
        btn_cfg.setObjectName("SecondaryBtn")
        btn_cfg.clicked.connect(self.open_settings_requested.emit)
        cl.addWidget(self.lbl_conn, 1)
        cl.addWidget(btn_test)
        cl.addWidget(btn_cfg)
        outer.addWidget(conn_card)

        form_card = _card_frame()
        fl = QVBoxLayout(form_card)
        fl.setContentsMargins(18, 16, 18, 16)
        fl.setSpacing(12)

        row = QHBoxLayout()
        self.inp_url = QLineEdit()
        self.inp_url.setPlaceholderText("لینک دانلود (YouTube, Instagram, SoundCloud, Direct URL)...")
        self.cmb_fmt = QComboBox()
        self.cmb_fmt.addItems(["best (بهترین کیفیت ویدیو)", "audio (فقط صوت MP3)", "direct (فایل مستقیم)"])
        self.btn_send = QPushButton("ارسال به دانلودر")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.clicked.connect(self._submit)
        row.addWidget(self.inp_url, 1)
        row.addWidget(self.cmb_fmt)
        row.addWidget(self.btn_send)
        fl.addLayout(row)

        self.lbl_msg = QLabel("")
        self.lbl_msg.setObjectName("StatusBanner")
        self.lbl_msg.setWordWrap(True)
        fl.addWidget(self.lbl_msg)
        outer.addWidget(form_card)

        hist_lbl = QLabel("تاریخچه درخواست‌های دانلود")
        hist_lbl.setObjectName("CardTitle")
        outer.addWidget(hist_lbl)

        self.lst_hist = QListWidget()
        self.lst_hist.setObjectName("ModernList")
        outer.addWidget(self.lst_hist, 1)

    def sync_from_config(self):
        cfg = self.get_cfg()
        durl = (cfg.get("downloader_url") or "").strip()
        if durl:
            self.lbl_conn.setText(f"سرور دانلودر: {durl}")
            self.lbl_conn.setStyleSheet("color:#93c5fd; font-weight:600;")
        else:
            self.lbl_conn.setText("وضعیت: آدرس سرور دانلودر کتاپامپ هنوز وارد نشده")
            self.lbl_conn.setStyleSheet("color:#fbbf24; font-weight:600;")

        self.lst_hist.clear()
        for item in reversed(cfg.get("downloader_history") or []):
            ts = item.get("ts", "")
            u = item.get("url", "")
            st = item.get("status", "")
            self.lst_hist.addItem(QListWidgetItem(f"[{ts}]  {st}  —  {u}"))

    def _test_conn(self):
        self.lbl_msg.setText("در حال بررسی سرور دانلودر...")
        self._worker = _AsyncWorker(self.api.downloader_health)
        self._worker.finished_ok.connect(lambda res: self.lbl_msg.setText(f"✓ سرور دانلودر پاسخ داد (HTTP {res.get('status')})."))
        self._worker.failed.connect(lambda err: self.lbl_msg.setText(f"✕ {err}"))
        self._worker.start()

    def _submit(self):
        url = self.inp_url.text().strip()
        if not url:
            self.lbl_msg.setText("لطفاً یک لینک معتبر وارد کنید.")
            return
        fmt_txt = self.cmb_fmt.currentText().split(" ")[0]
        self.btn_send.setEnabled(False)
        self.lbl_msg.setText("در حال ارسال درخواست به سرور کتاپامپ...")

        def _job():
            return self.api.submit_download(url, fmt_txt)

        self._worker = _AsyncWorker(_job)
        self._worker.finished_ok.connect(lambda res: self._on_submitted(url, "ارسال شد", res))
        self._worker.failed.connect(lambda err: self._on_failed(url, err))
        self._worker.start()

    def _on_submitted(self, url: str, status: str, res: dict):
        self.btn_send.setEnabled(True)
        self.inp_url.clear()
        self.lbl_msg.setText(f"✓ با موفقیت ارسال شد: {res}")
        self._append_history(url, status)

    def _on_failed(self, url: str, err: str):
        self.btn_send.setEnabled(True)
        self.lbl_msg.setText(f"✕ {err}")
        self._append_history(url, f"خطا: {err[:40]}")

    def _append_history(self, url: str, status: str):
        cfg = self.get_cfg()
        hist = cfg.setdefault("downloader_history", [])
        hist.append({
            "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "url": url,
            "status": status,
        })
        cfg["downloader_history"] = hist[-30:]
        self.save_cfg(cfg)
        self.sync_from_config()


class ServerAccountPanel(QWidget):
    """KataBump server connection, user account login (Password / Bale Bot), and Windows Autorun."""

    connection_updated = pyqtSignal()
    auth_changed = pyqtSignal()

    def __init__(self, api: GetaApiClient, get_cfg: Callable[[], dict], save_cfg: Callable[[dict], None]):
        super().__init__()
        self.api = api
        self.get_cfg = get_cfg
        self.save_cfg = save_cfg
        self._worker: Optional[_AsyncWorker] = None
        self._bale_req_id = ""
        self._bale_timer = QTimer(self)
        self._bale_timer.timeout.connect(self._poll_bale)
        self._build_ui()
        self.sync_from_config()

    def _build_ui(self):
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.addWidget(scroll)

        inner = QWidget()
        outer = QVBoxLayout(inner)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)
        scroll.setWidget(inner)

        title = QLabel("اتصال به سرورهای KataBump و حساب کاربری")
        title.setObjectName("PageTitle")
        outer.addWidget(title)

        # Server URLs card
        srv = _card_frame()
        sl = QVBoxLayout(srv)
        sl.setContentsMargins(18, 16, 18, 16)
        sl.setSpacing(10)
        sl.addWidget(QLabel("🌐 آدرس سرور اصلی گتا (پیش‌فرض متصل به https://ai-geta.foxi.workers.dev):"))
        r1 = QHBoxLayout()
        self.inp_srv = QLineEdit()
        self.inp_srv.setPlaceholderText("https://ai-geta.foxi.workers.dev")
        btn_test = QPushButton("تست اتصال")
        btn_test.setObjectName("SecondaryBtn")
        btn_test.clicked.connect(self._test_server)
        r1.addWidget(self.inp_srv, 1)
        r1.addWidget(btn_test)
        sl.addLayout(r1)

        sl.addWidget(QLabel("📥 آدرس سرور دانلودر تلگرام روی KataBump (اختیاری):"))
        r2 = QHBoxLayout()
        self.inp_dl = QLineEdit()
        self.inp_dl.setPlaceholderText("مثلاً https://geta-dl.katabump.com")
        self.inp_dl_tok = QLineEdit()
        self.inp_dl_tok.setPlaceholderText("کلید API دانلودر (اگر دارد)")
        self.inp_dl_tok.setEchoMode(QLineEdit.EchoMode.Password)
        r2.addWidget(self.inp_dl, 2)
        r2.addWidget(self.inp_dl_tok, 1)
        sl.addLayout(r2)

        btn_save_srv = QPushButton("ذخیره و اعمال آدرس سرورها")
        btn_save_srv.setObjectName("PrimaryBtn")
        btn_save_srv.clicked.connect(self._save_servers)
        self.lbl_srv_status = QLabel("")
        self.lbl_srv_status.setObjectName("StatusBanner")
        r3 = QHBoxLayout()
        r3.addWidget(btn_save_srv)
        r3.addWidget(self.lbl_srv_status, 1)
        sl.addLayout(r3)
        outer.addWidget(srv)

        # Account card
        acc = _card_frame()
        al = QVBoxLayout(acc)
        al.setContentsMargins(18, 16, 18, 16)
        al.setSpacing(10)
        lbl_acc = QLabel("👤 حساب کاربری گتا (سینک چت‌ها با سایت و ربات بله)")
        lbl_acc.setObjectName("CardTitle")
        al.addWidget(lbl_acc)

        self.lbl_user_box = QLabel("وارد حساب کاربری نشده‌اید.")
        self.lbl_user_box.setStyleSheet("padding:10px; border-radius:10px; background:rgba(255,255,255,0.04); color:#cbd5e1;")
        al.addWidget(self.lbl_user_box)

        login_row = QHBoxLayout()
        self.inp_user = QLineEdit()
        self.inp_user.setPlaceholderText("نام کاربری یا ایمیل")
        self.inp_pass = QLineEdit()
        self.inp_pass.setPlaceholderText("رمز عبور")
        self.inp_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.btn_login = QPushButton("ورود")
        self.btn_login.setObjectName("PrimaryBtn")
        self.btn_login.clicked.connect(self._do_login)
        self.btn_logout = QPushButton("خروج از حساب")
        self.btn_logout.setObjectName("SecondaryBtn")
        self.btn_logout.clicked.connect(self._do_logout)
        login_row.addWidget(self.inp_user, 1)
        login_row.addWidget(self.inp_pass, 1)
        login_row.addWidget(self.btn_login)
        login_row.addWidget(self.btn_logout)
        al.addLayout(login_row)

        bale_row = QHBoxLayout()
        self.btn_bale = QPushButton("ورود یا ساخت اکانت با کد ۶ رقمی ربات بله")
        self.btn_bale.setObjectName("SecondaryBtn")
        self.btn_bale.clicked.connect(self._start_bale_auth)
        self.lbl_bale_code = QLabel("")
        self.lbl_bale_code.setStyleSheet("color:#4ade80; font-weight:700; font-size:14px;")
        bale_row.addWidget(self.btn_bale)
        bale_row.addWidget(self.lbl_bale_code, 1)
        al.addLayout(bale_row)
        outer.addWidget(acc)

        # Windows Startup & Tray card
        win_card = _card_frame()
        wl = QVBoxLayout(win_card)
        wl.setContentsMargins(18, 16, 18, 16)
        wl.setSpacing(10)
        lbl_w = QLabel("⚙️ تنظیمات ویندوز و اجرا در پس‌زمینه")
        lbl_w.setObjectName("CardTitle")
        wl.addWidget(lbl_w)

        self.chk_autorun = QCheckBox("اجرای خودکار گتا همزمان با روشن شدن ویندوز (Autorun)")
        self.chk_autorun.toggled.connect(self._toggle_autorun)
        self.chk_tray = QCheckBox("با بستن پنجره اصلی، برنامه توی System Tray باز بماند (برای ویجت‌ها و والپیپر)")
        self.chk_tray.toggled.connect(self._toggle_tray)
        wl.addWidget(self.chk_autorun)
        wl.addWidget(self.chk_tray)
        outer.addWidget(win_card)
        outer.addStretch()

    def sync_from_config(self):
        self._loading = True
        cfg = self.get_cfg()
        self.inp_srv.setText(cfg.get("server_url", ""))
        self.inp_dl.setText(cfg.get("downloader_url", ""))
        self.inp_dl_tok.setText(cfg.get("downloader_token", ""))
        self.chk_tray.setChecked(bool(cfg.get("minimize_to_tray", True)))
        self.chk_autorun.setChecked(is_windows_autorun_enabled() or bool(cfg.get("autorun", False)))

        u = cfg.get("user")
        if u and cfg.get("auth_token"):
            name = u.get("name") or u.get("username") or "کاربر گتا"
            plan = (u.get("plan") or "free").upper()
            bale_un = u.get("bale_username") or "متصل"
            self.lbl_user_box.setText(f"✓ وارد شده‌اید: {name}  |  پلن: {plan}  |  بله: {bale_un}")
            self.btn_logout.setVisible(True)
        else:
            self.lbl_user_box.setText("وارد حساب کاربری نشده‌اید (برای چت با هوش مصنوعی و سینک سشن‌ها وارد شوید).")
            self.btn_logout.setVisible(False)
        self._loading = False

    def _save_servers(self):
        cfg = self.get_cfg()
        cfg["server_url"] = self.inp_srv.text().strip().rstrip("/")
        cfg["downloader_url"] = self.inp_dl.text().strip().rstrip("/")
        cfg["downloader_token"] = self.inp_dl_tok.text().strip()
        self.save_cfg(cfg)
        self.api.update_connection(
            cfg["server_url"],
            cfg.get("auth_token", ""),
            cfg["downloader_url"],
            cfg["downloader_token"],
        )
        self.lbl_srv_status.setText("✓ ذخیره شد.")
        self.connection_updated.emit()

    def _test_server(self):
        self._save_servers()
        self.lbl_srv_status.setText("در حال بررسی...")
        self._worker = _AsyncWorker(self.api.check_health)
        self._worker.finished_ok.connect(lambda d: self.lbl_srv_status.setText(f"✓ متصل شد: {d.get('service', 'Geta Server')}"))
        self._worker.failed.connect(lambda e: self.lbl_srv_status.setText(f"✕ خطا: {e}"))
        self._worker.start()

    def _do_login(self):
        self._save_servers()
        u = self.inp_user.text().strip()
        p = self.inp_pass.text()
        if not u or not p:
            self.lbl_user_box.setText("نام کاربری و رمز را وارد کنید.")
            return
        self.btn_login.setEnabled(False)
        self._worker = _AsyncWorker(lambda: self.api.login(u, p))
        self._worker.finished_ok.connect(self._on_login_ok)
        self._worker.failed.connect(self._on_login_err)
        self._worker.start()

    def _on_login_ok(self, res: dict):
        self.btn_login.setEnabled(True)
        cfg = self.get_cfg()
        cfg["auth_token"] = res.get("token", "")
        cfg["user"] = res.get("user")
        self.save_cfg(cfg)
        self.inp_pass.clear()
        self.sync_from_config()
        self.auth_changed.emit()

    def _on_login_err(self, err: str):
        self.btn_login.setEnabled(True)
        self.lbl_user_box.setText(f"✕ خطای ورود: {err}")

    def _do_logout(self):
        cfg = self.get_cfg()
        cfg["auth_token"] = ""
        cfg["user"] = None
        self.save_cfg(cfg)
        self.api.auth_token = ""
        self.sync_from_config()
        self.auth_changed.emit()

    def _start_bale_auth(self):
        self._save_servers()
        self.btn_bale.setEnabled(False)
        self.lbl_bale_code.setText("در حال دریافت کد از سرور...")
        self._worker = _AsyncWorker(self.api.request_bale_code)
        self._worker.finished_ok.connect(self._on_bale_code)
        self._worker.failed.connect(lambda e: (self.btn_bale.setEnabled(True), self.lbl_bale_code.setText(f"✕ {e}")))
        self._worker.start()

    def _on_bale_code(self, data: dict):
        self.btn_bale.setEnabled(True)
        self._bale_req_id = data.get("req_id", "")
        code = data.get("code", "")
        self.lbl_bale_code.setText(f"کد تایید شما: {code}  — این کد را در ربات بله بفرستید...")
        self._bale_timer.start(2500)

    def _poll_bale(self):
        if not self._bale_req_id:
            self._bale_timer.stop()
            return
        if getattr(self, "_bale_polling", False):
            return
        self._bale_polling = True
        req_id = self._bale_req_id

        def _check():
            st = self.api.poll_bale_status(req_id)
            if st.get("status") == "verified":
                res = self.api.complete_bale_login(req_id)
                return ("verified", res)
            return (st.get("status"), None)

        w = _AsyncWorker(_check)
        w.finished_ok.connect(self._on_bale_poll_result)
        w.failed.connect(lambda _e: setattr(self, "_bale_polling", False))
        self._bale_poll_worker = w
        w.start()

    def _on_bale_poll_result(self, payload: tuple):
        self._bale_polling = False
        status, res = payload
        if status == "verified" and res:
            self._bale_timer.stop()
            self._on_login_ok(res)
            self.lbl_bale_code.setText("✓ تایید بله انجام شد و وارد شدید!")
        elif status == "expired":
            self._bale_timer.stop()
            self.lbl_bale_code.setText("کد منقضی شد؛ دوباره امتحان کنید.")

    def _toggle_autorun(self, checked: bool):
        if getattr(self, "_loading", False):
            return
        ok, msg = set_windows_autorun(checked)
        cfg = self.get_cfg()
        cfg["autorun"] = checked if ok else False
        self.save_cfg(cfg)
        self.lbl_srv_status.setText(("✓ " if ok else "✕ ") + msg)

    def _toggle_tray(self, checked: bool):
        if getattr(self, "_loading", False):
            return
        cfg = self.get_cfg()
        cfg["minimize_to_tray"] = checked
        self.save_cfg(cfg)
