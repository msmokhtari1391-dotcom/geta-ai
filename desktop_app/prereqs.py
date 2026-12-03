# -*- coding: utf-8 -*-
"""Automatic Windows runtime prerequisite checker & silent installer (Edge WebView2, etc.)."""

import os
import subprocess
import sys
import tempfile
from typing import Callable

import requests

WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_FWLINK = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def is_webview2_installed() -> bool:
    """Return True if Microsoft Edge WebView2 Evergreen Runtime is present on this Windows PC."""
    if sys.platform != "win32":
        return True
    try:
        import winreg

        paths = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
            (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
        ]
        for hive, sub in paths:
            try:
                with winreg.OpenKey(hive, sub) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and str(pv).strip() not in ("", "0.0.0.0"):
                        return True
            except OSError:
                pass
    except Exception:
        pass

    # Fallback filesystem check
    for base in (
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("LOCALAPPDATA", ""),
    ):
        if not base:
            continue
        wv_dir = os.path.join(base, "Microsoft", "EdgeWebView", "Application")
        if os.path.isdir(wv_dir):
            try:
                for root, _, files in os.walk(wv_dir):
                    if "msedgewebview2.exe" in (f.lower() for f in files):
                        return True
            except Exception:
                pass
    return False


def _find_bundled_webview2_setup() -> str:
    for base in (RESOURCE_DIR, APP_DIR):
        p = os.path.join(base, "assets", "MicrosoftEdgeWebview2Setup.exe")
        if os.path.exists(p):
            return p
    return ""


def ensure_webview2_installed(status_cb: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """Ensure Edge WebView2 Runtime is installed; silently bootstrap it if missing."""
    if is_webview2_installed():
        return True, "Microsoft Edge WebView2 Runtime ready"

    if status_cb:
        status_cb("Installing Microsoft Edge WebView2 Runtime...")

    setup_exe = _find_bundled_webview2_setup()
    temp_downloaded = ""
    if not setup_exe:
        try:
            temp_downloaded = os.path.join(tempfile.gettempdir(), "Geta_WebView2Setup.exe")
            r = requests.get(WEBVIEW2_FWLINK, allow_redirects=True, timeout=30)
            r.raise_for_status()
            with open(temp_downloaded, "wb") as f:
                f.write(r.content)
            setup_exe = temp_downloaded
        except Exception as e:
            return False, f"WebView2 missing and download failed: {e}"

    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        subprocess.run(
            [setup_exe, "/silent", "/install"],
            timeout=180,
            startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        return False, f"WebView2 setup error: {e}"
    finally:
        if temp_downloaded and os.path.exists(temp_downloaded):
            try:
                os.remove(temp_downloaded)
            except Exception:
                pass

    if is_webview2_installed():
        return True, "Microsoft Edge WebView2 Runtime installed"
    return False, "WebView2 installation did not complete"
