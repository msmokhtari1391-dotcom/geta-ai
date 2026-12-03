# -*- coding: utf-8 -*-
"""Gemini-style native PyQt6 Chat UI synced with Geta KataBump backend."""

import os
import time
import uuid
from typing import Callable, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QPainter, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from api_client import GetaApiClient, encode_image_attachment

MODEL_TIERS = ["Auto", "Neon", "Hydrogen", "Argon", "Carbon"]
CHAT_MODES = [
    ("normal", "عادی"),
    ("coder", "کدنویسی"),
    ("scenario", "سناریو / کارآگاه"),
    ("evil", "وحشی 🔥"),
]


class _StreamChatWorker(QThread):
    delta_received = pyqtSignal(str)
    finished_text = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, api: GetaApiClient, messages: list, tier: str, mode_key: str):
        super().__init__()
        self.api = api
        self.messages = messages
        self.tier = tier
        self.mode_key = mode_key
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            full = self.api.stream_chat(
                self.messages,
                tier=self.tier,
                mode_key=self.mode_key,
                on_delta=lambda d: self.delta_received.emit(d),
                cancel_check=lambda: self._cancelled,
            )
            self.finished_text.emit(full)
        except Exception as e:
            self.failed.emit(str(e))


class _SessionSyncWorker(QThread):
    loaded = pyqtSignal(list)

    def __init__(self, fn: Callable[[], list]):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            res = self._fn()
            if isinstance(res, list):
                self.loaded.emit(res)
        except Exception:
            pass


class _ComposerInput(QPlainTextEdit):
    submit_requested = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setPlaceholderText("هر چی می‌خوای از گتا بپرس... (Enter برای ارسال، Shift+Enter خط جدید)")
        self.setMaximumHeight(120)
        self.setMinimumHeight(44)
        self.setObjectName("ComposerEdit")

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            event.accept()
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class _MessageBubble(QFrame):
    def __init__(self, role: str, text: str, attachments: Optional[list] = None):
        super().__init__()
        self.role = role
        self._raw_text = text or ""
        is_user = role == "user"

        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        card = QFrame()
        card.setObjectName("UserBubble" if is_user else "AiBubble")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(6)

        hdr = QHBoxLayout()
        sender = QLabel("شما" if is_user else "✦ Geta AI")
        sender.setStyleSheet(
            "font-weight:700; font-size:12px; color:#93c5fd;" if is_user
            else "font-weight:700; font-size:12px; color:#c084fc;"
        )
        hdr.addWidget(sender)
        hdr.addStretch()

        if not is_user:
            btn_copy = QPushButton("کپی")
            btn_copy.setObjectName("MiniCopyBtn")
            btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self._raw_text))
            hdr.addWidget(btn_copy)

        cl.addLayout(hdr)

        if attachments:
            att_names = ", ".join(a.get("name", "فایل") for a in attachments)
            att_lbl = QLabel(f"📎 پیوست: {att_names}")
            att_lbl.setStyleSheet("color:#94a3b8; font-size:11px;")
            cl.addWidget(att_lbl)

        self.lbl_body = QLabel(self._raw_text)
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_body.setStyleSheet("color:#f1f3f4; font-size:13.5px; line-height:1.55;")
        cl.addWidget(self.lbl_body)

        if is_user:
            outer.addStretch(1)
            card.setMaximumWidth(620)
            outer.addWidget(card)
        else:
            card.setMaximumWidth(760)
            outer.addWidget(card, 1)
            outer.addStretch(0)

    def append_text(self, delta: str):
        self._raw_text += delta
        self.lbl_body.setText(self._raw_text)

    def set_text(self, full: str):
        self._raw_text = full
        self.lbl_body.setText(full)


class GeminiChatView(QWidget):
    """Gemini-inspired native desktop chat workspace."""

    open_account_requested = pyqtSignal()

    def __init__(self, api: GetaApiClient, get_cfg: Callable[[], dict], save_cfg: Callable[[dict], None]):
        super().__init__()
        self.api = api
        self.get_cfg = get_cfg
        self.save_cfg = save_cfg

        self._sessions: list[dict] = []
        self._active_session_id: Optional[str] = None
        self._pending_attachments: list[dict] = []
        self._stream_worker: Optional[_StreamChatWorker] = None
        self._active_ai_bubble: Optional[_MessageBubble] = None
        self._sidebar_visible = True

        self._build_ui()
        self._create_new_session(sync_remote=False)
        self.refresh_auth_banner()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rg = QRadialGradient(self.width() * 0.55, self.height() * 0.98, max(self.width(), self.height()) * 0.65)
        rg.setColorAt(0.0, QColor(42, 84, 175, 58))
        rg.setColorAt(0.45, QColor(98, 56, 155, 24))
        rg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), rg)

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left Sessions Sidebar
        self.sidebar = QFrame()
        self.sidebar.setObjectName("ChatSidebar")
        self.sidebar.setFixedWidth(238)
        sl = QVBoxLayout(self.sidebar)
        sl.setContentsMargins(12, 14, 12, 14)
        sl.setSpacing(10)

        btn_new = QPushButton("＋  گفتگوی جدید")
        btn_new.setObjectName("PrimaryBtn")
        btn_new.setMinimumHeight(38)
        btn_new.clicked.connect(lambda: self._create_new_session(sync_remote=False))
        sl.addWidget(btn_new)

        lbl_hist = QLabel("تاریخچه چت‌ها")
        lbl_hist.setStyleSheet("color:#9aa0a6; font-size:11.5px; font-weight:600; padding-top:4px;")
        sl.addWidget(lbl_hist)

        self.lst_sessions = QListWidget()
        self.lst_sessions.setObjectName("ModernList")
        self.lst_sessions.itemClicked.connect(self._on_session_clicked)
        sl.addWidget(self.lst_sessions, 1)

        btn_sync = QPushButton("↻ همگام‌سازی با سرور")
        btn_sync.setObjectName("SecondaryBtn")
        btn_sync.clicked.connect(self.load_remote_sessions)
        sl.addWidget(btn_sync)

        root.addWidget(self.sidebar)

        # Right Main Chat Area
        main_col = QWidget()
        ml = QVBoxLayout(main_col)
        ml.setContentsMargins(20, 14, 20, 18)
        ml.setSpacing(12)

        # Top Gemini Header Pill Bar
        top_bar = QHBoxLayout()
        btn_toggle_sb = QPushButton("☰")
        btn_toggle_sb.setObjectName("IconBtn")
        btn_toggle_sb.setFixedSize(36, 36)
        btn_toggle_sb.clicked.connect(self._toggle_sidebar)

        brand = QLabel("✦ Geta")
        brand.setStyleSheet("font-size:18px; font-weight:700; color:#f1f3f4; padding:0 6px;")

        self.cmb_tier = QComboBox()
        self.cmb_tier.addItems(MODEL_TIERS)
        self.cmb_tier.setCurrentText(self.get_cfg().get("selected_tier", "Auto"))
        self.cmb_tier.currentTextChanged.connect(self._save_tier_mode)

        self.cmb_mode = QComboBox()
        for key, label in CHAT_MODES:
            self.cmb_mode.addItem(label, key)
        saved_mode = self.get_cfg().get("selected_mode", "normal")
        idx_m = max(0, self.cmb_mode.findData(saved_mode))
        self.cmb_mode.setCurrentIndex(idx_m)
        self.cmb_mode.currentIndexChanged.connect(self._save_tier_mode)

        self.btn_account_pill = QPushButton("اتصال اکانت کتاپامپ")
        self.btn_account_pill.setObjectName("SecondaryBtn")
        self.btn_account_pill.clicked.connect(self.open_account_requested.emit)

        top_bar.addWidget(btn_toggle_sb)
        top_bar.addWidget(brand)
        top_bar.addWidget(self.cmb_tier)
        top_bar.addWidget(self.cmb_mode)
        top_bar.addStretch()
        top_bar.addWidget(self.btn_account_pill)
        ml.addLayout(top_bar)

        # Scroll area for messages OR Hero screen
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("background:transparent;")

        self.chat_container = QWidget()
        self.chat_container.setStyleSheet("background:transparent;")
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(12, 10, 12, 10)
        self.chat_layout.setSpacing(10)

        # Hero widget inside chat_container
        self.hero_widget = self._build_hero()
        self.chat_layout.addWidget(self.hero_widget)
        self.chat_layout.addStretch(1)

        self.scroll.setWidget(self.chat_container)
        ml.addWidget(self.scroll, 1)

        # Attachment strip
        self.lbl_attach = QLabel("")
        self.lbl_attach.setVisible(False)
        self.lbl_attach.setStyleSheet("color:#93c5fd; font-size:12px; padding:0 12px;")
        ml.addWidget(self.lbl_attach)

        # Floating Gemini-style Pill Composer
        composer = QFrame()
        composer.setObjectName("ComposerPill")
        cl = QHBoxLayout(composer)
        cl.setContentsMargins(14, 8, 12, 8)
        cl.setSpacing(10)

        btn_attach = QPushButton("📎")
        btn_attach.setObjectName("IconBtn")
        btn_attach.setFixedSize(36, 36)
        btn_attach.setToolTip("پیوست عکس")
        btn_attach.clicked.connect(self._pick_attachment)

        self.txt_input = _ComposerInput()
        self.txt_input.submit_requested.connect(self._send_message)

        self.btn_send = QPushButton("ارسال ➤")
        self.btn_send.setObjectName("GeminiSendBtn")
        self.btn_send.setMinimumHeight(38)
        self.btn_send.clicked.connect(self._on_send_or_stop)

        cl.addWidget(btn_attach)
        cl.addWidget(self.txt_input, 1)
        cl.addWidget(self.btn_send)
        ml.addWidget(composer)

        root.addWidget(main_col, 1)

    def _build_hero(self) -> QWidget:
        hero = QWidget()
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(20, 48, 20, 20)
        hl.setSpacing(14)
        hl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_hero_title = QLabel("✦ سلام رفیق")
        self.lbl_hero_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_hero_title.setStyleSheet("font-size:32px; font-weight:700; color:#8ab4f8;")

        sub = QLabel("نسخه دسکتاپ گتا — متصل به سرور کتاپامپ و هماهنگ با ربات بله")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet("font-size:14px; color:#9aa0a6;")

        hl.addWidget(self.lbl_hero_title)
        hl.addWidget(sub)

        grid = QGridLayout()
        grid.setSpacing(10)
        suggestions = [
            "💵 قیمت لحظه‌ای دلار، طلا و بیت‌کوین چنده؟",
            "💻 یه اسکریپت پایتون خفن برام بنویس",
            "🕵️ بیا یه سناریوی معمایی کارآگاهی بازی کنیم",
            "⚡ یه ایده خلاقانه برای پروژه‌م بده",
        ]
        for idx, s in enumerate(suggestions):
            b = QPushButton(s)
            b.setObjectName("SuggestionChip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, txt=s: self._use_suggestion(txt))
            grid.addWidget(b, idx // 2, idx % 2)
        hl.addLayout(grid)
        return hero

    def _use_suggestion(self, txt: str):
        self.txt_input.setPlainText(txt)
        self._send_message()

    def _toggle_sidebar(self):
        self._sidebar_visible = not self._sidebar_visible
        self.sidebar.setVisible(self._sidebar_visible)

    def _save_tier_mode(self):
        cfg = self.get_cfg()
        cfg["selected_tier"] = self.cmb_tier.currentText()
        cfg["selected_mode"] = self.cmb_mode.currentData() or "normal"
        self.save_cfg(cfg)

    def refresh_auth_banner(self):
        cfg = self.get_cfg()
        u = cfg.get("user")
        if u and cfg.get("auth_token"):
            name = u.get("name") or u.get("username") or "رفیق"
            self.btn_account_pill.setText(f"● {name}")
            self.lbl_hero_title.setText(f"✦ سلام {name}")
        else:
            self.btn_account_pill.setText("ورود / تنظیم کتاپامپ")
            self.lbl_hero_title.setText("✦ سلام رفیق")

    def _active_session(self) -> dict:
        for s in self._sessions:
            if s["id"] == self._active_session_id:
                return s
        return self._create_new_session(sync_remote=False)

    def _create_new_session(self, sync_remote: bool = False) -> dict:
        sess = {
            "id": "desk_" + uuid.uuid4().hex[:10],
            "title": "گفتگوی جدید",
            "updatedAt": int(time.time() * 1000),
            "messages": [],
        }
        self._sessions.insert(0, sess)
        self._active_session_id = sess["id"]
        self._refresh_session_list()
        self._render_messages()
        return sess

    def _refresh_session_list(self):
        self.lst_sessions.clear()
        for s in self._sessions:
            title = s.get("title") or "گفتگو"
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, s.get("id"))
            self.lst_sessions.addItem(item)
            if s.get("id") == self._active_session_id:
                self.lst_sessions.setCurrentItem(item)

    def _on_session_clicked(self, item: QListWidgetItem):
        sid = item.data(Qt.ItemDataRole.UserRole)
        if sid:
            self._active_session_id = sid
            self._render_messages()

    def load_remote_sessions(self):
        if not self.api.auth_token or not self.api.server_url:
            return
        w = _SessionSyncWorker(self.api.get_sessions)
        w.loaded.connect(self._on_remote_sessions_loaded)
        self._sync_worker = w
        w.start()

    def _on_remote_sessions_loaded(self, remote: list):
        if remote:
            self._sessions = remote
            self._active_session_id = remote[0].get("id")
            self._refresh_session_list()
            self._render_messages()

    def _clear_chat_layout(self):
        while self.chat_layout.count() > 0:
            item = self.chat_layout.takeAt(0)
            w = item.widget()
            if w and w is not self.hero_widget:
                w.deleteLater()

    def _render_messages(self):
        self._clear_chat_layout()
        sess = self._active_session()
        msgs = sess.get("messages") or []
        if not msgs:
            self.hero_widget.setVisible(True)
            self.chat_layout.addWidget(self.hero_widget)
            self.chat_layout.addStretch(1)
            return

        self.hero_widget.setVisible(False)
        for m in msgs:
            b = _MessageBubble(m.get("role", "user"), m.get("text", ""), m.get("attachments"))
            self.chat_layout.addWidget(b)
        self.chat_layout.addStretch(1)
        QTimer.singleShot(30, self._scroll_bottom)

    def _scroll_bottom(self):
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _pick_attachment(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "انتخاب تصویر برای ارسال به گتا",
            "",
            "Images (*.png *.jpg *.jpeg *.webp)",
        )
        if not path:
            return
        try:
            att = encode_image_attachment(path)
            self._pending_attachments.append(att)
            self.lbl_attach.setText(f"📎 آماده ارسال: {', '.join(a['name'] for a in self._pending_attachments)}")
            self.lbl_attach.setVisible(True)
        except Exception:
            pass

    def _on_send_or_stop(self):
        if self._stream_worker and self._stream_worker.isRunning():
            self._stream_worker.cancel()
            self.btn_send.setText("ارسال ➤")
            return
        self._send_message()

    def _send_message(self):
        if self._stream_worker and self._stream_worker.isRunning():
            return
        text = self.txt_input.toPlainText().strip()
        if not text and not self._pending_attachments:
            return

        if not self.api.server_url or not self.api.auth_token:
            self._show_inline_notice("برای چت با هوش مصنوعی، ابتدا در تب «اتصال کتاپامپ» آدرس سرور را تنظیم و وارد حساب کاربری شوید.")
            return

        sess = self._active_session()
        user_msg = {
            "role": "user",
            "text": text,
            "attachments": list(self._pending_attachments),
        }
        sess.setdefault("messages", []).append(user_msg)
        if sess.get("title") == "گفتگوی جدید" and text:
            sess["title"] = text[:34] + ("..." if len(text) > 34 else "")
            self._refresh_session_list()

        self.txt_input.clear()
        self._pending_attachments.clear()
        self.lbl_attach.setVisible(False)
        self.hero_widget.setVisible(False)

        # Insert user bubble + empty streaming AI bubble before stretch
        insert_pos = max(0, self.chat_layout.count() - 1)
        u_bub = _MessageBubble("user", user_msg["text"], user_msg["attachments"])
        self.chat_layout.insertWidget(insert_pos, u_bub)

        ai_bub = _MessageBubble("assistant", "...")
        self.chat_layout.insertWidget(insert_pos + 1, ai_bub)
        self._active_ai_bubble = ai_bub
        self._first_delta = True
        self._scroll_bottom()

        self.btn_send.setText("توقف ■")
        tier = self.cmb_tier.currentText()
        mode_key = self.cmb_mode.currentData() or "normal"
        self._stream_worker = _StreamChatWorker(self.api, sess["messages"], tier, mode_key)
        self._stream_worker.delta_received.connect(self._on_delta)
        self._stream_worker.finished_text.connect(lambda full: self._on_stream_done(sess, full))
        self._stream_worker.failed.connect(self._on_stream_err)
        self._stream_worker.start()

    def _show_inline_notice(self, msg: str):
        self.hero_widget.setVisible(False)
        insert_pos = max(0, self.chat_layout.count() - 1)
        b = _MessageBubble("assistant", msg)
        self.chat_layout.insertWidget(insert_pos, b)
        self._scroll_bottom()

    def _on_delta(self, delta: str):
        if not self._active_ai_bubble:
            return
        if self._first_delta:
            self._first_delta = False
            self._active_ai_bubble.set_text(delta)
        else:
            self._active_ai_bubble.append_text(delta)
        self._scroll_bottom()

    def _on_stream_done(self, sess: dict, full: str):
        self.btn_send.setText("ارسال ➤")
        if full:
            sess["messages"].append({"role": "assistant", "text": full})
            sess["updatedAt"] = int(time.time() * 1000)
            w = _SessionSyncWorker(lambda: (self.api.save_sessions(self._sessions), [])[1])
            self._save_sess_worker = w
            w.start()
        elif self._active_ai_bubble and self._first_delta:
            self._active_ai_bubble.set_text("پاسخی دریافت نشد.")

    def _on_stream_err(self, err: str):
        self.btn_send.setText("ارسال ➤")
        if self._active_ai_bubble:
            self._active_ai_bubble.set_text(f"✕ خطا در ارتباط با سرور گتا: {err}")
