"""
Vercel Serverless Entrypoint for Geta Backend (api/index.py)
------------------------------------------------------------
Runs full Geta HTTP API on Vercel using /tmp/geta_data synced with the
private Telegram channel database (tg_db.py). If KataBump ever sleeps or
goes down, ai-geta.vercel.app continues serving all Geta features seamlessly.
"""

import os
import sys

# Must be set BEFORE importing web_auth_bridge or main
os.environ["DATA_DIR"] = "/tmp/geta_data"
os.environ["TG_DB_FILE"] = "/tmp/geta_data/data_tg.json"
os.environ["VERCEL"] = "1"
os.environ["DISABLE_TUNNEL"] = "1"
os.environ["DISABLE_BALE_BOT"] = "1"

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
_BALE_DIR = os.path.join(_ROOT, "bale_bot")
if _BALE_DIR not in sys.path:
    sys.path.insert(0, _BALE_DIR)

import main as _geta_main
import tg_db as _tg_db

_MUTATING_PATHS = (
    "/api/auth/login",
    "/api/auth/register",
    "/api/auth/bale/complete",
    "/api/auth/bale/reset",
    "/api/sessions",
    "/api/chats",
    "/api/books",
    "/api/chat",
    "/api/preferences",
    "/api/account/update",
    "/api/plan/upgrade",
    "/api/auth/forgot/complete",
)


class handler(_geta_main.GetaHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/api/auth/me", "/api/sessions", "/api/books", "/api/auth/bale/status"):
            try:
                _tg_db.ensure_fresh_local_db(_geta_main.DATA_DIR, max_age_sec=60)
            except Exception:
                pass
        return super().do_GET()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/market", "/api/tts", "/api/image", "/api/pixel_draw"):
            try:
                _tg_db.ensure_fresh_local_db(_geta_main.DATA_DIR, max_age_sec=60)
            except Exception:
                pass
        res = super().do_POST()
        if any(path.startswith(p) for p in _MUTATING_PATHS):
            try:
                _tg_db.push_snapshot(_geta_main.DATA_DIR, source="vercel", reason=path)
            except Exception:
                pass
        return res
