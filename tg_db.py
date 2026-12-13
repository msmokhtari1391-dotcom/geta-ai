"""
Geta Central Telegram Database & Sync Engine (tg_db.py)
-------------------------------------------------------
Keeps KataBump, Vercel, and local Windows backups 100% in sync using a private
Telegram channel as the single source of truth (pinned snapshot ZIP + smart merge).

Features:
- Smart merge for users.json, user_chats.json, verify_codes.json, chat_jobs.json,
  books/, and bale_bot/data.json so concurrent writes on KataBump & Vercel never
  overwrite each other's newer users or messages.
- Automatic startup restore from Telegram's pinned snapshot.
- Debounced background sync on KataBump + on-demand sync on Vercel writes.
- Auto-discovers private channel chat_id (-100...) from channel_post / my_chat_member
  or explicit TELEGRAM_DB_CHAT_ID.
- 4-day KataBump server renew reminder (https://dashboard.katabump.com/servers/edit?id=422547).
"""

import io
import json
import os
import threading
import time
import zipfile
from datetime import datetime, timezone

import requests

_LOCK = threading.RLock()
_LAST_PUSH_TS = 0.0
_LAST_PULL_TS = 0.0
_LAST_SEEN_PIN_TS = 0.0
_LAST_DATA_HASH = ""
_CONFIG_FILE = "tg_db_config.json"
_RENEW_STATE_FILE = "katabump_renew_state.json"

DEFAULT_TG_TOKEN = "9164977698:AAENHPItXdAhaVwj6zdydEm2de-R6L7MGkE"
DEFAULT_DB_CHAT_ID = "-1006098385225"
DEFAULT_ALERT_CHAT_ID = "7268518424"
DEFAULT_CHANNEL_INVITE = "https://t.me/+8qu8UDIlCrEwZGY0"
KATABUMP_SERVER_URL = "https://dashboard.katabump.com/servers/edit?id=422547"


def get_token() -> str:
    return (
        os.environ.get("TELEGRAM_DATA_BOT_TOKEN")
        or os.environ.get("TELEGRAM_BOT_TOKEN")
        or DEFAULT_TG_TOKEN
    ).strip()


def _cfg_path(data_dir: str) -> str:
    return os.path.join(data_dir, _CONFIG_FILE)


def _load_cfg(data_dir: str) -> dict:
    p = _cfg_path(data_dir)
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
                if isinstance(d, dict):
                    return d
        except Exception:
            pass
    return {}


def _save_cfg(data_dir: str, cfg: dict) -> None:
    os.makedirs(data_dir, exist_ok=True)
    p = _cfg_path(data_dir)
    tmp = p + f".tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def get_db_chat_id(data_dir: str) -> str:
    env_cid = (
        os.environ.get("TELEGRAM_DB_CHAT_ID")
        or os.environ.get("TELEGRAM_BACKUP_CHAT_ID")
        or ""
    ).strip()
    if env_cid:
        return env_cid
    cfg = _load_cfg(data_dir)
    return str(cfg.get("db_chat_id") or DEFAULT_DB_CHAT_ID).strip()


def get_alert_chat_id(data_dir: str) -> str:
    env_aid = (os.environ.get("TELEGRAM_ALERT_CHAT_ID") or "").strip()
    if env_aid:
        return env_aid
    cfg = _load_cfg(data_dir)
    return str(cfg.get("alert_chat_id") or DEFAULT_ALERT_CHAT_ID).strip()


def set_alert_chat_id(data_dir: str, chat_id) -> None:
    cid = str(chat_id).strip()
    if not cid:
        return
    cfg = _load_cfg(data_dir)
    cfg["alert_chat_id"] = cid
    cfg["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_cfg(data_dir, cfg)


def set_db_chat_id(data_dir: str, chat_id) -> None:
    cid = str(chat_id).strip()
    if not cid:
        return
    cfg = _load_cfg(data_dir)
    cfg["db_chat_id"] = cid
    cfg["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save_cfg(data_dir, cfg)


def _tg_call(method: str, timeout: int = 25, **kwargs):
    tok = get_token()
    if not tok:
        raise RuntimeError("Missing Telegram bot token")
    url = f"https://api.telegram.org/bot{tok}/{method}"
    return requests.post(url, timeout=timeout, **kwargs)


def _tg_download(file_id: str) -> bytes:
    tok = get_token()
    r = _tg_call("getFile", timeout=25, json={"file_id": file_id})
    info = r.json()
    if not r.ok or not info.get("ok"):
        raise RuntimeError(f"getFile failed: {info}")
    fpath = info["result"]["file_path"]
    dl = requests.get(f"https://api.telegram.org/file/bot{tok}/{fpath}", timeout=60)
    dl.raise_for_status()
    return dl.content


def _read_json_safe(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json_atomic(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _merge_users(local_u: dict, remote_u: dict) -> dict:
    if not isinstance(local_u, dict):
        local_u = {}
    if not isinstance(remote_u, dict):
        remote_u = {}
    merged = dict(remote_u)
    for k, lv in local_u.items():
        if k not in merged:
            merged[k] = lv
        elif isinstance(lv, dict) and isinstance(merged[k], dict):
            lt = float(lv.get("updated_at") or lv.get("created_at") or 0)
            rt = float(merged[k].get("updated_at") or merged[k].get("created_at") or 0)
            if lt >= rt:
                # Preserve bale_uid/telegram_uid and union of active login tokens so sync never logs user out!
                combined = dict(merged[k])
                combined.update(lv)
            else:
                combined = dict(lv)
                combined.update(merged[k])
            if not combined.get("bale_uid") and merged[k].get("bale_uid"):
                combined["bale_uid"] = merged[k]["bale_uid"]
            if not combined.get("telegram_uid") and merged[k].get("telegram_uid"):
                combined["telegram_uid"] = merged[k]["telegram_uid"]
            t_remote = merged[k].get("tokens") or []
            t_local = lv.get("tokens") or []
            seen_tok = []
            for tk in (t_remote + t_local):
                if tk and tk not in seen_tok:
                    seen_tok.append(tk)
            combined["tokens"] = seen_tok[-25:]
            merged[k] = combined
    return merged


def _merge_user_chats(local_c: dict, remote_c: dict) -> dict:
    if not isinstance(local_c, dict):
        local_c = {}
    if not isinstance(remote_c, dict):
        remote_c = {}
    merged = {}
    all_users = set(local_c.keys()) | set(remote_c.keys())
    for u in all_users:
        l_list = local_c.get(u) if isinstance(local_c.get(u), list) else []
        r_list = remote_c.get(u) if isinstance(remote_c.get(u), list) else []
        by_id = {}
        for c in r_list + l_list:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            if not cid:
                continue
            prev = by_id.get(cid)
            if prev is None:
                by_id[cid] = c
            else:
                p_msgs = len(prev.get("messages") or [])
                c_msgs = len(c.get("messages") or [])
                p_ts = float(prev.get("updatedAt") or prev.get("updated_at") or 0)
                c_ts = float(c.get("updatedAt") or c.get("updated_at") or 0)
                if (c_ts > p_ts) or (c_ts == p_ts and c_msgs >= p_msgs):
                    by_id[cid] = c
        merged[u] = sorted(
            by_id.values(),
            key=lambda x: float(x.get("updatedAt") or x.get("updated_at") or 0),
            reverse=True,
        )
    return merged


def _merge_dict_latest(local_d: dict, remote_d: dict) -> dict:
    if not isinstance(local_d, dict):
        local_d = {}
    if not isinstance(remote_d, dict):
        remote_d = {}
    merged = dict(remote_d)
    for k, v in local_d.items():
        if k not in merged:
            merged[k] = v
        elif isinstance(v, dict) and isinstance(merged[k], dict):
            lt = float(v.get("ts") or v.get("updated_at") or 0)
            rt = float(merged[k].get("ts") or merged[k].get("updated_at") or 0)
            if lt >= rt:
                merged[k] = v
        else:
            merged[k] = v
    return merged


def build_snapshot_zip(data_dir: str, source: str = "katabump") -> tuple[bytes, dict]:
    """Create a deterministic ZIP of all Geta data files & books."""
    os.makedirs(data_dir, exist_ok=True)
    buf = io.BytesIO()
    included = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in sorted(os.listdir(data_dir)):
            fpath = os.path.join(data_dir, fname)
            if os.path.isfile(fpath) and fname.lower().endswith(".json"):
                if fname in (_CONFIG_FILE, _RENEW_STATE_FILE):
                    continue
                zf.write(fpath, arcname=f"data/{fname}")
                included.append(f"data/{fname}")

        books_dir = os.path.join(data_dir, "books")
        if os.path.isdir(books_dir):
            for root, _, files in os.walk(books_dir):
                for fn in sorted(files):
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, data_dir).replace("\\", "/")
                    zf.write(fp, arcname=f"data/{rel}")
                    included.append(f"data/{rel}")

        base_dir = os.path.dirname(os.path.abspath(__file__))
        bale_data = os.path.join(base_dir, "bale_bot", "data.json")
        if os.path.isfile(bale_data):
            zf.write(bale_data, arcname="bale_bot/data.json")
            included.append("bale_bot/data.json")

        manifest = {
            "geta_db": 1,
            "ts": round(time.time(), 3),
            "utc": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "files": included,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue(), manifest


def apply_snapshot_zip(zip_bytes: bytes, data_dir: str, merge: bool = True) -> dict:
    """Extract & merge a snapshot ZIP into data_dir + bale_bot/data.json."""
    os.makedirs(data_dir, exist_ok=True)
    restored = []
    base_dir = os.path.dirname(os.path.abspath(__file__))
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for member in zf.namelist():
            norm = member.replace("\\", "/").lstrip("/")
            if ".." in norm or norm.endswith("/"):
                continue
            if norm == "manifest.json":
                continue

            raw = zf.read(member)
            if norm.startswith("data/"):
                rel = norm[len("data/"):]
                dest = os.path.join(data_dir, rel)
                if merge and rel == "users.json":
                    merged = _merge_users(_read_json_safe(dest, {}), json.loads(raw.decode("utf-8")))
                    _write_json_atomic(dest, merged)
                elif merge and rel == "user_chats.json":
                    merged = _merge_user_chats(_read_json_safe(dest, {}), json.loads(raw.decode("utf-8")))
                    _write_json_atomic(dest, merged)
                elif merge and rel in ("chat_jobs.json", "verify_codes.json"):
                    merged = _merge_dict_latest(_read_json_safe(dest, {}), json.loads(raw.decode("utf-8")))
                    _write_json_atomic(dest, merged)
                else:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    tmp = dest + f".tmp.{os.getpid()}"
                    with open(tmp, "wb") as f:
                        f.write(raw)
                    os.replace(tmp, dest)
                restored.append(norm)
            elif norm == "bale_bot/data.json":
                bale_dest = os.path.join(base_dir, "bale_bot", "data.json")
                if os.path.isdir(os.path.dirname(bale_dest)):
                    os.makedirs(os.path.dirname(bale_dest), exist_ok=True)
                    try:
                        json.loads(raw.decode("utf-8"))
                        tmp = bale_dest + f".tmp.{os.getpid()}"
                        with open(tmp, "wb") as f:
                            f.write(raw)
                        os.replace(tmp, bale_dest)
                        restored.append(norm)
                    except Exception:
                        pass
    return {"ok": True, "restored": restored}


def push_snapshot(data_dir: str, source: str = "katabump", reason: str = "auto") -> dict:
    """Upload current DB snapshot to Telegram channel and pin it as single source of truth."""
    global _LAST_PUSH_TS, _LAST_SEEN_PIN_TS
    with _LOCK:
        chat_id = get_db_chat_id(data_dir)
        if not chat_id:
            return {"ok": False, "error": "TELEGRAM_DB_CHAT_ID not configured yet (send any message in the DB channel)"}

        raw, manifest = build_snapshot_zip(data_dir, source=source)
        ts_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = f"geta_db_{source}_{ts_str}.zip"
        caption = json.dumps(
            {
                "geta_db": 1,
                "ts": manifest["ts"],
                "utc": manifest["utc"],
                "source": source,
                "reason": reason,
                "kb": round(len(raw) / 1024, 1),
            },
            ensure_ascii=False,
        )
        try:
            r = _tg_call(
                "sendDocument",
                timeout=60,
                data={"chat_id": chat_id, "caption": caption},
                files={"document": (fname, raw, "application/zip")},
            )
            res = r.json()
            if not r.ok or not res.get("ok"):
                return {"ok": False, "error": str(res)}

            msg_id = res["result"]["message_id"]
            try:
                _tg_call(
                    "pinChatMessage",
                    timeout=15,
                    json={"chat_id": chat_id, "message_id": msg_id, "disable_notification": True},
                )
            except Exception:
                pass
            _LAST_PUSH_TS = time.time()
            _LAST_SEEN_PIN_TS = float(manifest["ts"])
            return {"ok": True, "message_id": msg_id, "ts": manifest["ts"], "size_kb": round(len(raw) / 1024, 1)}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def pull_latest_snapshot(data_dir: str, force: bool = False) -> dict:
    """Fetch pinned snapshot from Telegram channel and merge into local data_dir."""
    global _LAST_PULL_TS, _LAST_SEEN_PIN_TS
    with _LOCK:
        chat_id = get_db_chat_id(data_dir)
        if not chat_id:
            return {"ok": False, "error": "TELEGRAM_DB_CHAT_ID not configured yet"}
        try:
            r = _tg_call("getChat", timeout=20, json={"chat_id": chat_id})
            info = r.json()
            if not r.ok or not info.get("ok"):
                return {"ok": False, "error": str(info)}
            pin = info.get("result", {}).get("pinned_message") or {}
            doc = pin.get("document") or {}
            file_id = doc.get("file_id")
            if not file_id:
                _LAST_PULL_TS = time.time()
                return {"ok": True, "status": "empty_channel_no_pinned_db"}

            pin_ts = 0.0
            try:
                meta = json.loads(pin.get("caption") or "{}")
                pin_ts = float(meta.get("ts") or 0)
            except Exception:
                pin_ts = float(pin.get("date") or 0)

            users_missing = not os.path.exists(os.path.join(data_dir, "users.json"))
            if not force and not users_missing and pin_ts > 0 and pin_ts <= _LAST_SEEN_PIN_TS:
                _LAST_PULL_TS = time.time()
                return {"ok": True, "status": "already_up_to_date", "ts": pin_ts}

            raw = _tg_download(file_id)
            res = apply_snapshot_zip(raw, data_dir, merge=True)
            _LAST_SEEN_PIN_TS = pin_ts or time.time()
            _LAST_PULL_TS = time.time()
            return {"ok": True, "status": "synced", "ts": _LAST_SEEN_PIN_TS, "files": res.get("restored", [])}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def ensure_fresh_local_db(data_dir: str, max_age_sec: int = 20) -> dict:
    """Used by Vercel serverless handlers so reads/writes always see latest Telegram DB."""
    if (time.time() - _LAST_PULL_TS) < max_age_sec and os.path.exists(os.path.join(data_dir, "users.json")):
        return {"ok": True, "status": "cached"}
    return pull_latest_snapshot(data_dir, force=False)


def handle_telegram_update(upd: dict, data_dir: str) -> dict:
    """Process channel_post / my_chat_member / messages for DB auto-discovery & commands."""
    # 1. Auto-discover private channel ID when bot is added or a message is posted in channel
    for key in ("channel_post", "edited_channel_post", "my_chat_member"):
        obj = upd.get(key)
        if obj and isinstance(obj.get("chat"), dict):
            chat = obj["chat"]
            cid = str(chat.get("id") or "")
            if cid and (chat.get("type") == "channel" or cid.startswith("-100")):
                set_db_chat_id(data_dir, cid)
                text = (obj.get("text") or "").strip()
                if text in ("/ping", "/db", "/sync"):
                    _tg_call(
                        "sendMessage",
                        json={
                            "chat_id": cid,
                            "text": f"✅ چنل دیتابیس گتا متصل شد!\nChat ID: `{cid}`\nالان هم کتاپامپ و هم ورسل با همین چنل سینک می‌شن.",
                            "parse_mode": "Markdown",
                        },
                    )
                return {"ok": True, "channel_registered": cid}

    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return {"ok": True, "ignored": True}
    chat_id = msg.get("chat", {}).get("id")
    if not chat_id:
        return {"ok": True, "ignored": True}

    if msg.get("chat", {}).get("type") == "private":
        set_alert_chat_id(data_dir, chat_id)

    text = (msg.get("text") or "").strip()
    if text.startswith("/start") or text.startswith("/help"):
        cur_db = get_db_chat_id(data_dir)
        _tg_call(
            "sendMessage",
            json={
                "chat_id": chat_id,
                "text": (
                    "سلام! بات دیتابیس و همگام‌سازی گتا آماده است 🤖\n\n"
                    f"• چنل دیتابیس فعلی: {cur_db or 'هنوز ثبت نشده (کافیه توی چنل خصوصی یک پیام مثل /db بفرستی)'}\n"
                    "• دستور /sync : سینک فوری دیتابیس\n"
                    "• دستور /renew : لینک تمدید سرور کتابامپ"
                ),
            },
        )
        return {"ok": True}

    if text.startswith("/sync"):
        res = push_snapshot(data_dir, source="manual", reason="telegram_cmd")
        _tg_call("sendMessage", json={"chat_id": chat_id, "text": f"🔄 نتیجه سینک: {json.dumps(res, ensure_ascii=False)}"})
        return {"ok": True}

    if text.startswith("/renew"):
        _tg_call(
            "sendMessage",
            json={
                "chat_id": chat_id,
                "text": f"🔁 لینک تمدید ۴ روزه سرور کتابامپ:\n{KATABUMP_SERVER_URL}",
            },
        )
        return {"ok": True}

    return {"ok": True}


def check_and_send_renew_reminder(data_dir: str, force: bool = False) -> dict:
    """
    KataBump dashboard login uses Cloudflare Turnstile (anti-bot), so a serverless script
    cannot bypass Turnstile to click Renew automatically. Instead, this sends a reliable
    every-4-days Telegram alert directly to the user's private DM (alert_chat_id) with
    the direct Renew link.
    """
    chat_id = get_alert_chat_id(data_dir)
    if not chat_id:
        return {"ok": False, "error": "No alert_chat_id registered"}

    state_path = os.path.join(data_dir, _RENEW_STATE_FILE)
    state = _read_json_safe(state_path, {})
    now = time.time()
    last_sent = float(state.get("last_reminder_ts") or 0)
    # Earliest renew date shown in user's dashboard screenshot: 2026-12-13
    earliest_ts = datetime(2026, 12, 13, 0, 0, 0, tzinfo=timezone.utc).timestamp()

    if not force:
        if now < earliest_ts:
            return {"ok": True, "status": "waiting_for_dec_13"}
        if last_sent and (now - last_sent) < (3.5 * 86400):
            return {"ok": True, "status": "already_reminded_recently"}

    msg = (
        "⏰ **یادآوری تمدید ۴ روزه سرور کتابامپ (KataBump)**\n\n"
        "الان وقت زدن دکمه **Renew** سرور گتاست تا سرور خاموش نشه!\n"
        f"🔗 لینک مستقیم تمدید:\n{KATABUMP_SERVER_URL}\n\n"
        "💡 تا وقتی تمدید کنی، حتی اگر سرور لحظه‌ای بخوابه، سایت روی ورسل با دیتابیس تلگرام بالا می‌مونه."
    )
    try:
        r = _tg_call("sendMessage", json={"chat_id": chat_id, "text": msg, "parse_mode": "Markdown"})
        if r.ok:
            state["last_reminder_ts"] = now
            state["last_reminder_utc"] = datetime.now(timezone.utc).isoformat()
            _write_json_atomic(state_path, state)
            return {"ok": True, "sent": True}
        return {"ok": False, "error": r.text}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def upload_media_file(raw_bytes: bytes, filename: str, mime: str, data_dir: str = "/tmp/geta_data") -> str:
    """Store audio/image permanently in the muted Telegram DB channel and return its file_id."""
    chat_id = get_db_chat_id(data_dir)
    if not chat_id:
        return ""
    try:
        r = _tg_call(
            "sendDocument",
            timeout=30,
            data={"chat_id": chat_id, "disable_notification": True, "caption": f"media:{filename}"},
            files={"document": (filename, raw_bytes, mime)},
        )
        res = r.json()
        if r.ok and res.get("ok"):
            doc = (res.get("result") or {}).get("document") or {}
            return str(doc.get("file_id") or "")
    except Exception as e:
        print("[GetaSync] upload_media_file err:", e, flush=True)
    return ""


def download_media_file(file_id: str) -> bytes:
    return _tg_download(file_id)


def _compute_data_sig(data_dir: str) -> str:
    parts = []
    if os.path.isdir(data_dir):
        for fn in sorted(os.listdir(data_dir)):
            if fn.endswith(".json") and fn not in (_CONFIG_FILE, _RENEW_STATE_FILE):
                fp = os.path.join(data_dir, fn)
                try:
                    st = os.stat(fp)
                    parts.append(f"{fn}:{int(st.st_mtime_ns)}:{st.st_size}")
                except Exception:
                    pass
    return "|".join(parts)


_DAEMON_STARTED = False
_DAEMON_LOCK = threading.Lock()


def start_katabump_sync_daemon(data_dir: str) -> None:
    """Startup restore + continuous change-watcher + hourly Telegram snapshot."""
    global _DAEMON_STARTED, _LAST_DATA_HASH
    with _DAEMON_LOCK:
        if _DAEMON_STARTED:
            return
        _DAEMON_STARTED = True

    try:
        res = pull_latest_snapshot(data_dir, force=True)
        print(f"[GetaSync] Startup restore: {res}", flush=True)
        # Immediately push local KataBump DB to Telegram if we have users/chats so Vercel sees them right away
        local_users = _read_json_safe(os.path.join(data_dir, "users.json"), {})
        local_chats = _read_json_safe(os.path.join(data_dir, "user_chats.json"), {})
        if local_users or local_chats:
            push_res = push_snapshot(data_dir, source="katabump", reason="startup_sync")
            print(f"[GetaSync] Startup push: {push_res}", flush=True)
    except Exception as e:
        print(f"[GetaSync] Startup restore skipped: {e}", flush=True)

    _LAST_DATA_HASH = _compute_data_sig(data_dir)

    def _loop():
        global _LAST_DATA_HASH
        last_change_ts = 0.0
        dirty = False
        last_hourly_ts = time.time()
        while True:
            time.sleep(10)
            try:
                cur_sig = _compute_data_sig(data_dir)
                if cur_sig != _LAST_DATA_HASH:
                    _LAST_DATA_HASH = cur_sig
                    last_change_ts = time.time()
                    dirty = True

                # Debounce 20s after last write, or force at least once per hour
                if dirty and (time.time() - last_change_ts) >= 20:
                    r = push_snapshot(data_dir, source="katabump", reason="auto_write")
                    print(f"[GetaSync] Pushed update: {r}", flush=True)
                    dirty = False
                    last_hourly_ts = time.time()
                elif (time.time() - last_hourly_ts) >= 3600:
                    r = push_snapshot(data_dir, source="katabump", reason="hourly")
                    print(f"[GetaSync] Hourly snapshot: {r}", flush=True)
                    last_hourly_ts = time.time()
            except Exception as e:
                print(f"[GetaSync] loop error: {e}", flush=True)

    threading.Thread(target=_loop, name="GetaTelegramDBSync", daemon=True).start()
