# -*- coding: utf-8 -*-
"""Native Windows Edge WebView2 host for Geta AI with prioritized Vercel -> Cloudflare failover."""

import os
import socket
import threading
import time
from typing import Callable
from urllib.parse import urlparse

import requests
import webview

from config import (
    CLOUDFLARE_GETA_URL,
    DEFAULT_GETA_URL,
    VERCEL_GETA_URL,
    get_app_data_dir,
    get_ordered_server_urls,
    load_config,
)

MAX_ATTEMPTS_PER_DOMAIN = 10
MAX_SECONDS_PER_DOMAIN = 120.0
RETRY_INTERVAL_SECONDS = 8.0
CHECK_TIMEOUT_SECONDS = 4.0

INJECT_DESKTOP_PILL_JS = r"""
(function() {
  var tries = 0;
  function ensureDesktopButtons() {
    if (document.getElementById('getaDesktopPill')) return;
    var topRight = document.querySelector('.top-right');
    tries++;
    if (!topRight && tries < 3) return;

    var btn = document.createElement('button');
    btn.id = 'getaDesktopPill';
    btn.title = 'Open Geta Desktop Studio (Alt+D)';
    btn.innerHTML = '✦ Desktop';
    btn.style.cssText = [
      'height:34px',
      'padding:0 13px',
      'border-radius:999px',
      'border:1px solid rgba(76,141,246,0.45)',
      'background:rgba(24,29,42,0.9)',
      'color:#cfe2ff',
      'font-size:12px',
      'font-weight:600',
      'cursor:pointer',
      'display:inline-flex',
      'align-items:center',
      'gap:5px',
      'backdrop-filter:blur(10px)',
      'transition:all 0.18s ease'
    ].join(';');
    btn.onmouseenter = function() { btn.style.background = 'rgba(76,141,246,0.32)'; };
    btn.onmouseleave = function() { btn.style.background = 'rgba(24,29,42,0.9)'; };
    btn.onclick = function() {
      if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.open_tools === 'function') {
        window.pywebview.api.open_tools('widgets');
      }
    };
    if (topRight) {
      btn.style.marginRight = '6px';
      topRight.insertBefore(btn, topRight.firstChild);
    } else if (document.body) {
      btn.style.position = 'fixed';
      btn.style.top = '14px';
      btn.style.right = '16px';
      btn.style.zIndex = '99999';
      document.body.appendChild(btn);
    }
  }

  function syncAuthToken() {
    try {
      var tok = localStorage.getItem('geta_auth_token') || '';
      if (tok && tok !== window.__lastSyncedGetaTok && window.pywebview && window.pywebview.api && typeof window.pywebview.api.sync_auth_token === 'function') {
        window.__lastSyncedGetaTok = tok;
        window.pywebview.api.sync_auth_token(tok);
      }
    } catch (e) {}
  }

  ensureDesktopButtons();
  syncAuthToken();
  setInterval(function() { ensureDesktopButtons(); syncAuthToken(); }, 1200);
})();
"""

OFFLINE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<style>
  * { box-sizing:border-box; margin:0; padding:0; }
  html, body {
    height:100%; background:#000000; color:#f1f3f4;
    font-family:'Segoe UI', system-ui, sans-serif;
    display:flex; align-items:center; justify-content:center;
    overflow:hidden;
  }
  .glow {
    position:fixed; inset:0; pointer-events:none;
    background:radial-gradient(ellipse at 50% 100%, rgba(28,56,115,0.42) 0%, rgba(12,20,44,0.18) 48%, transparent 78%);
  }
  .card {
    position:relative; z-index:1; text-align:center;
    background:rgba(18,20,27,0.88); border:1px solid rgba(255,255,255,0.12);
    border-radius:26px; padding:38px 42px; max-width:500px; width:92%;
    backdrop-filter:blur(20px);
  }
  .badge {
    display:inline-flex; align-items:center; gap:7px; padding:5px 13px; border-radius:999px;
    font-size:12px; font-weight:700; margin-bottom:16px;
    background:rgba(66,133,244,0.16); color:#93c5fd; border:1px solid rgba(66,133,244,0.38);
  }
  .badge.offline {
    background:rgba(239,68,68,0.16); color:#fca5a5; border-color:rgba(239,68,68,0.35);
  }
  .dot {
    width:7px; height:7px; border-radius:999px; background:#60a5fa;
    animation:pulse 1.2s ease-in-out infinite;
  }
  .badge.offline .dot { background:#f87171; animation:none; }
  @keyframes pulse { 0%,100%{opacity:.35;transform:scale(.85)} 50%{opacity:1;transform:scale(1.15)} }
  h1 { font-size:23px; font-weight:700; margin-bottom:10px; }
  p { font-size:13.5px; color:#9aa0a6; line-height:1.6; margin-bottom:18px; }
  .status-box {
    background:rgba(255,255,255,0.04); border:1px solid rgba(255,255,255,0.09);
    border-radius:14px; padding:12px 14px; margin-bottom:20px; text-align:left;
  }
  .status-top {
    display:flex; justify-content:space-between; align-items:center; gap:8px;
    font-size:12.5px; font-weight:600; color:#e2e8f0; margin-bottom:6px;
  }
  .status-sub { font-size:11.5px; color:#94a3b8; margin-bottom:9px; }
  .bar-bg { width:100%; height:6px; border-radius:999px; background:rgba(255,255,255,0.08); overflow:hidden; }
  .bar-fill {
    height:100%; width:10%; border-radius:999px; transition:width 0.3s ease;
    background:linear-gradient(90deg, #4285f4, #9b72cb, #d96570);
  }
  .btns { display:flex; gap:10px; justify-content:center; flex-wrap:wrap; }
  .btn-primary {
    border:none; border-radius:999px; padding:11px 20px; font-size:13px; font-weight:700; cursor:pointer;
    color:#fff; background:linear-gradient(135deg, #4285f4 0%, #9b72cb 50%, #d96570 100%);
  }
  .btn-sec {
    border:1px solid rgba(255,255,255,0.16); border-radius:999px; padding:11px 16px; font-size:13px; font-weight:600;
    cursor:pointer; color:#e2e8f0; background:rgba(255,255,255,0.06);
  }
  .btn-sec:hover { background:rgba(255,255,255,0.11); }
</style>
</head>
<body>
<div class="glow"></div>
<div class="card">
  <div class="badge" id="badge"><span class="dot"></span><span id="badgeTxt">CONNECTING</span></div>
  <h1 id="titleTxt">Connecting to Geta Cloud...</h1>
  <p>Trying Vercel first, then falling back to Cloudflare after 10 checks or 2 minutes. Desktop Studio (Widgets, Wallpapers &amp; Power Tools) works 100% offline anytime.</p>
  <div class="status-box">
    <div class="status-top">
      <span id="hostTxt">Vercel · ai-geta.vercel.app</span>
      <span id="metaTxt">Attempt 1 / 10</span>
    </div>
    <div class="status-sub" id="subTxt">Checking reachability...</div>
    <div class="bar-bg"><div class="bar-fill" id="barFill"></div></div>
  </div>
  <div class="btns">
    <button class="btn-primary" onclick="if(window.pywebview&&window.pywebview.api&&window.pywebview.api.open_tools)window.pywebview.api.open_tools('widgets')">✦ Open Desktop Studio</button>
    <button class="btn-sec" id="btnRetry" onclick="retryNow()">↻ Retry Now</button>
    <button class="btn-sec" id="btnNext" onclick="nextDomain()">⏭ Next Domain</button>
  </div>
</div>
<script>
function fmtSec(s) {
  s = Math.max(0, Math.floor(s || 0));
  var m = Math.floor(s / 60), sec = s % 60;
  return (m < 10 ? '0' : '') + m + ':' + (sec < 10 ? '0' : '') + sec;
}
function applyStatus(st) {
  if (!st) return;
  var badge = document.getElementById('badge');
  var badgeTxt = document.getElementById('badgeTxt');
  var titleTxt = document.getElementById('titleTxt');
  var hostTxt = document.getElementById('hostTxt');
  var metaTxt = document.getElementById('metaTxt');
  var subTxt = document.getElementById('subTxt');
  var barFill = document.getElementById('barFill');
  var btnNext = document.getElementById('btnNext');

  if (st.phase === 'offline') {
    badge.className = 'badge offline';
    badgeTxt.textContent = 'OFFLINE';
    titleTxt.textContent = "You're currently offline";
    hostTxt.textContent = 'All Geta Cloud domains unreachable';
    metaTxt.textContent = 'Offline mode';
    subTxt.textContent = st.detail || 'Checked Vercel & Cloudflare. Click Retry Now to try again.';
    barFill.style.width = '100%';
    btnNext.style.display = 'none';
  } else {
    badge.className = 'badge';
    badgeTxt.textContent = st.phase === 'connected' ? 'CONNECTED' : 'CONNECTING';
    titleTxt.textContent = st.phase === 'connected' ? 'Connected! Loading Geta AI...' : 'Connecting to Geta Cloud...';
    hostTxt.textContent = (st.domain_index || 1) + '/' + (st.domain_total || 2) + ' · ' + (st.label || 'Geta Cloud');
    metaTxt.textContent = 'Attempt ' + (st.attempt || 1) + '/' + (st.max_attempts || 10) + ' · ' + fmtSec(st.elapsed || 0) + ' / ' + fmtSec(st.max_seconds || 120);
    subTxt.textContent = st.detail || ('Checking ' + (st.endpoint || ''));
    var pct = Math.min(100, Math.max(8, Math.round(((st.attempt || 1) / (st.max_attempts || 10)) * 100)));
    barFill.style.width = pct + '%';
    btnNext.style.display = (st.domain_total || 1) > 1 ? 'inline-block' : 'none';
  }
}
function pollStatus() {
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.get_status === 'function') {
    window.pywebview.api.get_status().then(applyStatus).catch(function(){});
  }
}
function retryNow() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.retry_connect) {
    window.pywebview.api.retry_connect().then(applyStatus);
  }
}
function nextDomain() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.next_domain) {
    window.pywebview.api.next_domain().then(applyStatus);
  }
}
setInterval(pollStatus, 400);
window.addEventListener('pywebviewready', pollStatus);
</script>
</body>
</html>"""


def _endpoint_label(url: str) -> str:
    host = (urlparse(url).hostname or url).lower()
    if url.rstrip("/") == VERCEL_GETA_URL or "vercel.app" in host:
        return f"Vercel · {host}"
    if url.rstrip("/") == CLOUDFLARE_GETA_URL or "workers.dev" in host:
        return f"Cloudflare · {host}"
    return f"Custom · {host}"


def _is_server_reachable(url: str, timeout: float = CHECK_TIMEOUT_SECONDS) -> bool:
    try:
        r = requests.get(url.rstrip("/") + "/api/health", timeout=max(0.5, float(timeout)))
        return r.status_code < 500
    except Exception:
        return False


def run_failover_sequence(
    endpoints: list[str],
    check_fn: Callable[[str, float], bool] = _is_server_reachable,
    max_attempts: int = MAX_ATTEMPTS_PER_DOMAIN,
    max_seconds: float = MAX_SECONDS_PER_DOMAIN,
    retry_interval: float = RETRY_INTERVAL_SECONDS,
    check_timeout: float = CHECK_TIMEOUT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    wait_fn: Callable[[float], None] | None = None,
    on_progress: Callable[[dict], None] | None = None,
    stop_event: threading.Event | None = None,
    skip_event: threading.Event | None = None,
    wake_event: threading.Event | None = None,
    initial_first_failed: bool = False,
    initial_first_elapsed: float = 0.0,
) -> str | None:
    """Try each endpoint up to max_attempts OR max_seconds (whichever comes first) before falling back."""
    if not endpoints:
        return None

    total_domains = len(endpoints)

    def _emit(payload: dict):
        if on_progress:
            try:
                on_progress(payload)
            except Exception:
                pass

    def _interruptible_wait(seconds: float):
        if seconds <= 0:
            return
        if wait_fn is not None:
            wait_fn(seconds)
            return
        deadline = clock() + seconds
        while clock() < deadline:
            if (stop_event and stop_event.is_set()) or (skip_event and skip_event.is_set()):
                break
            if wake_event and wake_event.is_set():
                wake_event.clear()
                break
            time.sleep(min(0.25, max(0.02, deadline - clock())))

    for idx, endpoint in enumerate(endpoints):
        if stop_event and stop_event.is_set():
            return None
        if skip_event:
            skip_event.clear()
        if wake_event:
            wake_event.clear()

        domain_start = clock() - (initial_first_elapsed if (idx == 0 and initial_first_failed) else 0.0)
        start_attempt = 2 if (idx == 0 and initial_first_failed) else 1
        label = _endpoint_label(endpoint)

        if idx == 0 and initial_first_failed:
            # Wait briefly after initial startup failure before Attempt 2 (respecting remaining 2-min budget)
            elapsed = clock() - domain_start
            rem = max_seconds - elapsed
            if rem > 0 and max_attempts >= 2:
                _emit({
                    "phase": "connecting",
                    "domain_index": idx + 1,
                    "domain_total": total_domains,
                    "endpoint": endpoint,
                    "label": label,
                    "attempt": 1,
                    "max_attempts": max_attempts,
                    "elapsed": elapsed,
                    "max_seconds": max_seconds,
                    "detail": f"Initial check failed on {label}. Retrying automatically...",
                })
                _interruptible_wait(min(retry_interval, rem))

        for attempt in range(start_attempt, max_attempts + 1):
            if stop_event and stop_event.is_set():
                return None
            if skip_event and skip_event.is_set():
                break

            elapsed = clock() - domain_start
            remaining = max_seconds - elapsed
            if remaining <= 0:
                break

            _emit({
                "phase": "connecting",
                "domain_index": idx + 1,
                "domain_total": total_domains,
                "endpoint": endpoint,
                "label": label,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "elapsed": elapsed,
                "max_seconds": max_seconds,
                "detail": f"Checking {endpoint}/api/health ...",
            })

            req_timeout = min(check_timeout, max(0.8, remaining))
            if check_fn(endpoint, req_timeout):
                _emit({
                    "phase": "connected",
                    "domain_index": idx + 1,
                    "domain_total": total_domains,
                    "endpoint": endpoint,
                    "label": label,
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "elapsed": clock() - domain_start,
                    "max_seconds": max_seconds,
                    "detail": f"Connected via {label}",
                })
                return endpoint

            elapsed = clock() - domain_start
            remaining = max_seconds - elapsed
            if attempt >= max_attempts or remaining <= 0 or (skip_event and skip_event.is_set()):
                break

            next_label = _endpoint_label(endpoints[idx + 1]) if idx + 1 < total_domains else "Offline mode"
            _emit({
                "phase": "connecting",
                "domain_index": idx + 1,
                "domain_total": total_domains,
                "endpoint": endpoint,
                "label": label,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "elapsed": elapsed,
                "max_seconds": max_seconds,
                "detail": f"Attempt {attempt}/{max_attempts} timed out. Next fallback: {next_label}",
            })
            _interruptible_wait(min(retry_interval, remaining))

    _emit({
        "phase": "offline",
        "domain_index": total_domains,
        "domain_total": total_domains,
        "endpoint": "",
        "label": "Offline",
        "attempt": max_attempts,
        "max_attempts": max_attempts,
        "elapsed": max_seconds,
        "max_seconds": max_seconds,
        "detail": "Vercel & Cloudflare did not respond. Desktop Studio works 100% offline.",
    })
    return None


class DesktopBridgeApi:
    def __init__(self, ipc_port: int, endpoints: list[str], initial_failed: bool = False, initial_elapsed: float = 0.0):
        self._ipc_port = ipc_port
        self._endpoints = endpoints or [DEFAULT_GETA_URL]
        self._win = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._skip_event = threading.Event()
        self._wake_event = threading.Event()
        self._worker_running = False
        self._status = {
            "phase": "connecting" if initial_failed else "connected",
            "domain_index": 1,
            "domain_total": len(self._endpoints),
            "endpoint": self._endpoints[0],
            "label": _endpoint_label(self._endpoints[0]),
            "attempt": 1,
            "max_attempts": MAX_ATTEMPTS_PER_DOMAIN,
            "elapsed": initial_elapsed,
            "max_seconds": MAX_SECONDS_PER_DOMAIN,
            "detail": f"Checking {self._endpoints[0]}/api/health ...",
        }

    def attach_window(self, win):
        self._win = win

    def get_status(self) -> dict:
        with self._lock:
            return dict(self._status)

    def _set_status(self, payload: dict):
        with self._lock:
            self._status = dict(payload)

    def start_failover_worker(self, initial_first_failed: bool = True, initial_first_elapsed: float = 0.0):
        with self._lock:
            if self._worker_running or self._stop_event.is_set():
                return
            self._worker_running = True

        def _run():
            try:
                found = run_failover_sequence(
                    self._endpoints,
                    on_progress=self._set_status,
                    stop_event=self._stop_event,
                    skip_event=self._skip_event,
                    wake_event=self._wake_event,
                    initial_first_failed=initial_first_failed,
                    initial_first_elapsed=initial_first_elapsed,
                )
                if found and self._win and not self._stop_event.is_set():
                    try:
                        self._win.load_url(found)
                    except Exception:
                        pass
            finally:
                with self._lock:
                    self._worker_running = False

        threading.Thread(target=_run, daemon=True).start()

    def stop(self):
        self._stop_event.set()
        self._skip_event.set()
        self._wake_event.set()

    def open_tools(self, tab: str = "widgets"):
        if not self._ipc_port:
            return False
        try:
            with socket.create_connection(("127.0.0.1", self._ipc_port), timeout=1.5) as s:
                s.sendall(f"OPEN_TOOLS:{tab}\n".encode("utf-8"))
            return True
        except Exception:
            return False

    def sync_auth_token(self, token: str = ""):
        tok = (token or "").strip()
        if not tok:
            return False
        try:
            from config import save_config
            cfg = load_config()
            if cfg.get("auth_token") != tok:
                cfg["auth_token"] = tok
                save_config(cfg)
                if self._ipc_port:
                    with socket.create_connection(("127.0.0.1", self._ipc_port), timeout=1.2) as s:
                        s.sendall(b"RELOAD_CONFIG\n")
            return True
        except Exception:
            return False

    def retry_connect(self):
        if self._worker_running:
            self._wake_event.set()
            return self.get_status()
        # Try immediate single check on endpoints first, then restart failover loop if still unreachable
        for ep in self._endpoints:
            if _is_server_reachable(ep, timeout=2.5):
                self._set_status({
                    "phase": "connected",
                    "domain_index": 1,
                    "domain_total": len(self._endpoints),
                    "endpoint": ep,
                    "label": _endpoint_label(ep),
                    "attempt": 1,
                    "max_attempts": MAX_ATTEMPTS_PER_DOMAIN,
                    "elapsed": 0,
                    "max_seconds": MAX_SECONDS_PER_DOMAIN,
                    "detail": f"Connected via {_endpoint_label(ep)}",
                })
                if self._win:
                    self._win.load_url(ep)
                return self.get_status()
        self.start_failover_worker(initial_first_failed=False, initial_first_elapsed=0.0)
        return self.get_status()

    def next_domain(self):
        if self._worker_running:
            self._skip_event.set()
        return self.get_status()


def run_webview_window(ipc_port: int = 0, icon_path: str = ""):
    from prereqs import ensure_webview2_installed
    ensure_webview2_installed()
    cfg = load_config()
    endpoints = get_ordered_server_urls(cfg)
    primary = endpoints[0] if endpoints else DEFAULT_GETA_URL

    profile_dir = os.path.join(get_app_data_dir(), "webview_profile")
    os.makedirs(profile_dir, exist_ok=True)
    os.environ.setdefault("WEBVIEW2_USER_DATA_FOLDER", profile_dir)

    t0 = time.monotonic()
    online = _is_server_reachable(primary, timeout=2.5)
    initial_elapsed = time.monotonic() - t0

    api = DesktopBridgeApi(
        ipc_port=ipc_port,
        endpoints=endpoints,
        initial_failed=not online,
        initial_elapsed=initial_elapsed,
    )

    win = webview.create_window(
        title="Geta AI",
        url=primary if online else None,
        html=None if online else OFFLINE_HTML,
        js_api=api,
        width=1260,
        height=820,
        min_size=(860, 560),
        background_color="#000000",
        text_select=True,
    )
    api.attach_window(win)

    def _on_loaded():
        try:
            cur_url = win.get_current_url() or ""
            if cur_url.startswith("http"):
                win.evaluate_js(INJECT_DESKTOP_PILL_JS)
        except Exception:
            pass

    def _on_closed():
        api.stop()

    win.events.loaded += _on_loaded
    win.events.closed += _on_closed

    if not online:
        api.start_failover_worker(initial_first_failed=True, initial_first_elapsed=initial_elapsed)

    start_kwargs = {
        "gui": "edgechromium",
        "private_mode": False,
        "storage_path": profile_dir,
    }
    if icon_path and os.path.exists(icon_path):
        start_kwargs["icon"] = icon_path

    webview.start(**start_kwargs)
