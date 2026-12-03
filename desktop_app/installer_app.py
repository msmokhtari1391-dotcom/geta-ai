# -*- coding: utf-8 -*-
"""Self-contained Windows Installer wizard (GetaSetup.exe) with custom install path & Gemini Glass UI."""

import os
import shutil
import subprocess
import sys
import winreg

from PyQt6.QtCore import QPointF, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def _find_payload_exe() -> str:
    for p in (
        os.path.join(RESOURCE_DIR, "payload", "Geta.exe"),
        os.path.join(APP_DIR, "dist", "Geta.exe"),
    ):
        if os.path.exists(p):
            return p
    return ""


def _find_asset(name: str) -> str:
    for p in (
        os.path.join(RESOURCE_DIR, "assets", name),
        os.path.join(APP_DIR, "assets", name),
    ):
        if os.path.exists(p):
            return p
    return ""


def _create_shortcut(lnk_path: str, target_exe: str, work_dir: str, icon_path: str):
    os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
    ps_script = (
        f'$s=(New-Object -COM WScript.Shell).CreateShortcut("{lnk_path}");'
        f'$s.TargetPath="{target_exe}";'
        f'$s.WorkingDirectory="{work_dir}";'
        f'$s.IconLocation="{icon_path},0";'
        f'$s.Save()'
    )
    subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script], capture_output=True)


class _InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    done = pyqtSignal(bool, str, str)

    def __init__(self, install_dir: str, desktop_shortcut: bool, autorun: bool):
        super().__init__()
        self.install_dir = install_dir
        self.desktop_shortcut = desktop_shortcut
        self.autorun = autorun

    def run(self):
        try:
            src_exe = _find_payload_exe()
            if not src_exe:
                self.done.emit(False, "Payload Geta.exe not found inside installer.", "")
                return

            install_dir = os.path.abspath(self.install_dir)
            os.makedirs(install_dir, exist_ok=True)
            dst_exe = os.path.join(install_dir, "Geta.exe")

            self.progress.emit(12, "Checking Windows WebView2 Runtime...")
            from prereqs import ensure_webview2_installed
            ensure_webview2_installed(status_cb=lambda msg: self.progress.emit(24, msg))

            self.progress.emit(34, "Stopping running instances...")
            subprocess.run(["taskkill", "/F", "/IM", "Geta.exe"], capture_output=True)

            self.progress.emit(55, "Installing Geta AI...")
            shutil.copy2(src_exe, dst_exe)

            self.progress.emit(75, "Creating shortcuts...")
            start_lnk = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs", "Geta AI.lnk")
            _create_shortcut(start_lnk, dst_exe, install_dir, dst_exe)
            if self.desktop_shortcut:
                desk_lnk = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop", "Geta AI.lnk")
                _create_shortcut(desk_lnk, dst_exe, install_dir, dst_exe)

            self.progress.emit(90, "Registering Windows configuration...")
            run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
            if self.autorun:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, "GetaDesktop", 0, winreg.REG_SZ, f'"{dst_exe}" --tray')
            else:
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as k:
                        winreg.DeleteValue(k, "GetaDesktop")
                except FileNotFoundError:
                    pass

            uninst_key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\GetaAI"
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, uninst_key) as uk:
                winreg.SetValueEx(uk, "DisplayName", 0, winreg.REG_SZ, "Geta AI Desktop Suite")
                winreg.SetValueEx(uk, "DisplayVersion", 0, winreg.REG_SZ, "1.3.0")
                winreg.SetValueEx(uk, "Publisher", 0, winreg.REG_SZ, "Geta Suite")
                winreg.SetValueEx(uk, "DisplayIcon", 0, winreg.REG_SZ, dst_exe)
                winreg.SetValueEx(uk, "InstallLocation", 0, winreg.REG_SZ, install_dir)
                winreg.SetValueEx(uk, "UninstallString", 0, winreg.REG_SZ, f'"{dst_exe}" --uninstall')

            self.progress.emit(100, "Installation complete!")
            self.done.emit(True, "Geta AI installed successfully!", dst_exe)
        except Exception as e:
            self.done.emit(False, str(e), "")


class InstallerWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Geta AI Setup")
        ico = _find_asset("geta.ico")
        if ico:
            self.setWindowIcon(QIcon(ico))
        self.setFixedSize(560, 470)
        self._worker = None
        self._installed = False
        self._installed_exe = ""

        self.setStyleSheet("""
            QWidget {
                background-color: #000000;
                color: #f1f3f4;
                font-family: 'Segoe UI', sans-serif;
            }
            #GlassPanel {
                background-color: rgba(16, 18, 25, 0.92);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 22px;
            }
            QLabel {
                background: transparent;
                border: none;
            }
            QCheckBox {
                background: transparent;
                border: none;
                font-size: 13px;
                color: #cbd5e1;
                spacing: 9px;
                padding: 2px 0;
            }
            QCheckBox::indicator {
                width: 17px;
                height: 17px;
                border-radius: 5px;
                border: 1px solid rgba(255, 255, 255, 0.28);
                background: #141720;
            }
            QCheckBox::indicator:checked {
                background: #4c8df6;
                border-color: #60a5fa;
            }
            QLineEdit {
                background-color: #0e1016;
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 11px;
                padding: 9px 12px;
                font-size: 12.5px;
            }
            QLineEdit:focus {
                border: 1px solid #4c8df6;
            }
            QProgressBar {
                background: #12151e;
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 8px;
                text-align: center;
                height: 16px;
                color: #ffffff;
                font-size: 10.5px;
                font-weight: 700;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4285f4, stop:0.5 #9b72cb, stop:1 #d96570);
                border-radius: 7px;
            }
            #PrimaryBtn {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4285f4, stop:0.55 #7c5dfa, stop:1 #c0588e);
                color: #ffffff;
                border: none;
                border-radius: 12px;
                padding: 11px 24px;
                font-weight: 700;
                font-size: 13.5px;
            }
            #PrimaryBtn:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #5a98ff, stop:0.55 #8f72ff, stop:1 #d46ba0);
            }
            #SecondaryBtn {
                background-color: #161923;
                color: #e2e8f0;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 11px;
                padding: 9px 16px;
                font-weight: 600;
                font-size: 12.5px;
            }
            #SecondaryBtn:hover {
                background-color: #202534;
            }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)

        panel = QFrame()
        panel.setObjectName("GlassPanel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(26, 24, 26, 22)
        pl.setSpacing(14)

        # Header with rounded Geta logo
        hdr = QHBoxLayout()
        hdr.setSpacing(14)
        logo_lbl = QLabel()
        logo_path = _find_asset("geta_logo.png")
        if logo_path:
            pix = QPixmap(logo_path).scaled(56, 56, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            logo_lbl.setPixmap(pix)
        logo_lbl.setFixedSize(56, 56)

        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        title = QLabel("Geta AI Desktop Suite")
        title.setStyleSheet("font-size:20px; font-weight:800; color:#f8fafc;")
        sub = QLabel("Standalone Windows Installer · Liquid Glass Widgets, Wallpaper 7×5 & Geta Cloud")
        sub.setStyleSheet("font-size:12px; color:#9aa0a6;")
        sub.setWordWrap(True)
        t_col.addWidget(title)
        t_col.addWidget(sub)
        hdr.addWidget(logo_lbl)
        hdr.addLayout(t_col, 1)
        pl.addLayout(hdr)

        # Install location selector
        loc_lbl = QLabel("Install Location")
        loc_lbl.setStyleSheet("font-size:12.5px; font-weight:700; color:#cbd5e1; margin-top:4px;")
        pl.addWidget(loc_lbl)

        default_dir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Programs", "GetaAI")
        loc_row = QHBoxLayout()
        loc_row.setSpacing(8)
        self.inp_dir = QLineEdit(default_dir)
        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.setObjectName("SecondaryBtn")
        self.btn_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse.clicked.connect(self._browse_dir)
        loc_row.addWidget(self.inp_dir, 1)
        loc_row.addWidget(self.btn_browse)
        pl.addLayout(loc_row)

        # Options
        self.chk_desk = QCheckBox("Create a Desktop shortcut")
        self.chk_desk.setChecked(True)
        self.chk_auto = QCheckBox("Launch widgets and wallpaper automatically on Windows startup")
        self.chk_auto.setChecked(True)
        self.chk_launch = QCheckBox("Launch Geta AI immediately after installation")
        self.chk_launch.setChecked(True)
        pl.addWidget(self.chk_desk)
        pl.addWidget(self.chk_auto)
        pl.addWidget(self.chk_launch)

        # Progress & Status
        self.pbar = QProgressBar()
        self.pbar.setValue(0)
        self.pbar.setVisible(False)
        self.lbl_status = QLabel("Ready to install.")
        self.lbl_status.setStyleSheet("font-size:12px; color:#93c5fd;")
        pl.addWidget(self.pbar)
        pl.addWidget(self.lbl_status)
        pl.addStretch()

        # Footer Buttons
        btn_row = QHBoxLayout()
        self.btn_close = QPushButton("Cancel")
        self.btn_close.setObjectName("SecondaryBtn")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)

        self.btn_install = QPushButton("Install Now")
        self.btn_install.setObjectName("PrimaryBtn")
        self.btn_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_install.clicked.connect(self._on_action)

        btn_row.addWidget(self.btn_close)
        btn_row.addStretch()
        btn_row.addWidget(self.btn_install)
        pl.addLayout(btn_row)

        outer.addWidget(panel)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rg = QRadialGradient(QPointF(self.width() * 0.5, self.height() * 1.05), self.width() * 0.72)
        rg.setColorAt(0.0, QColor(42, 84, 175, 85))
        rg.setColorAt(0.45, QColor(98, 56, 155, 35))
        rg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), rg)

    def _browse_dir(self):
        chosen = QFileDialog.getExistingDirectory(self, "Choose Install Folder", self.inp_dir.text().strip())
        if chosen:
            if os.path.basename(chosen).lower() != "getaai":
                chosen = os.path.join(chosen, "GetaAI")
            self.inp_dir.setText(chosen)

    def _on_action(self):
        if self._installed:
            if self.chk_launch.isChecked() and self._installed_exe:
                subprocess.Popen([self._installed_exe])
            self.close()
            return

        target_dir = self.inp_dir.text().strip()
        if not target_dir:
            self.lbl_status.setText("Please select a valid install folder.")
            return

        self.btn_install.setEnabled(False)
        self.btn_browse.setEnabled(False)
        self.inp_dir.setEnabled(False)
        self.chk_desk.setEnabled(False)
        self.chk_auto.setEnabled(False)
        self.pbar.setVisible(True)

        self._worker = _InstallWorker(target_dir, self.chk_desk.isChecked(), self.chk_auto.isChecked())
        self._worker.progress.connect(lambda v, msg: (self.pbar.setValue(v), self.lbl_status.setText(msg)))
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, ok: bool, msg: str, exe_path: str):
        self.btn_install.setEnabled(True)
        self.lbl_status.setText(("✓ " if ok else "✕ ") + msg)
        if ok:
            self._installed = True
            self._installed_exe = exe_path
            self.btn_close.setVisible(False)
            self.btn_install.setText("Finish")
        else:
            self.btn_browse.setEnabled(True)
            self.inp_dir.setEnabled(True)
            self.chk_desk.setEnabled(True)
            self.chk_auto.setEnabled(True)


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    win = InstallerWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
