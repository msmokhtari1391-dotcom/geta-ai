# -*- coding: utf-8 -*-
# بکاپ data.json روی یه شاخه‌ی جدا توی گیت‌هاب + برگردوندنش وقتی سرور از نو بالا اومد.
# اگه GITHUB_TOKEN یا GITHUB_REPO تنظیم نباشه، همه‌چیز خاموشه و به بقیه‌ی بات کاری نداره.
import base64
import hashlib
import json
import os
import threading
import time

import requests

from .config import GITHUB_TOKEN, GITHUB_REPO, BACKUP_BRANCH, BACKUP_EVERY, DB_FILE

API = "https://api.github.com/repos/" + GITHUB_REPO
PATH = os.path.basename(DB_FILE)
_state = {"sha": None, "last": None, "ok": False, "blocked": False}
_lk = threading.Lock()


def enabled():
    return bool(GITHUB_TOKEN and GITHUB_REPO)


def _h(raw=False):
    return {"Authorization": "Bearer " + GITHUB_TOKEN, "X-GitHub-Api-Version": "2022-11-28",
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}


def _ensure_branch():
    """شاخه‌ی بکاپ رو (اگه نبود) از شاخه‌ی پیش‌فرض می‌سازه."""
    r = requests.get(API + "/branches/" + BACKUP_BRANCH, headers=_h(), timeout=20)
    if r.status_code == 200:
        return True
    if r.status_code != 404:
        print("backup: branch check failed", r.status_code, r.text[:150])
        return False
    info = requests.get(API, headers=_h(), timeout=20)
    if info.status_code != 200:
        print("backup: repo not reachable", info.status_code, info.text[:150])
        return False
    default = info.json().get("default_branch", "main")
    ref = requests.get(API + "/git/ref/heads/" + default, headers=_h(), timeout=20)
    if ref.status_code != 200:
        print("backup: default branch ref failed", ref.status_code, ref.text[:150])
        return False
    sha = ref.json()["object"]["sha"]
    cr = requests.post(API + "/git/refs", headers=_h(), timeout=20,
                       json={"ref": "refs/heads/" + BACKUP_BRANCH, "sha": sha})
    if cr.status_code in (200, 201):
        print("backup: created branch", BACKUP_BRANCH)
        return True
    print("backup: create branch failed", cr.status_code, cr.text[:150])
    return False


def _remote_meta():
    """(sha فایل روی گیت‌هاب یا None اگه نیست، موفق بودن درخواست)"""
    r = requests.get(API + "/contents/" + PATH, headers=_h(), params={"ref": BACKUP_BRANCH}, timeout=20)
    if r.status_code == 200:
        return r.json().get("sha"), True
    if r.status_code == 404:
        return None, True
    print("backup: meta failed", r.status_code, r.text[:150])
    return None, False


def restore():
    """اگه data.json روی دیسک نیست، آخرین بکاپ رو از گیت‌هاب میاره. True یعنی وضعیت روشنه
    (یا بکاپی نیست یا برگشت)؛ False یعنی نتونستیم بفهمیم و نباید چیزی رو بکاپ کنیم."""
    if not enabled():
        return False
    for attempt in range(5):
        try:
            r = requests.get(API + "/contents/" + PATH, headers=_h(raw=True), params={"ref": BACKUP_BRANCH}, timeout=30)
            if r.status_code == 200:
                data = r.content
                json.loads(data.decode("utf-8"))   # سالم بودنش رو چک کن
                if not os.path.exists(DB_FILE):
                    with open(DB_FILE, "wb") as f:
                        f.write(data)
                    print("backup: restored", len(data), "bytes from GitHub")
                _state["last"] = hashlib.sha256(data).hexdigest()
                _state["ok"] = True
                return True
            if r.status_code == 404:
                print("backup: no backup on GitHub yet")
                _state["ok"] = True
                return True
            print("backup: restore try", attempt + 1, "status", r.status_code, r.text[:120])
        except Exception as e:
            print("backup: restore try", attempt + 1, "error", e)
        time.sleep(4 * (attempt + 1))
    print("backup: !!! couldn't read GitHub; pushing is DISABLED this run so the old backup isn't overwritten")
    _state["blocked"] = True
    return False


def push(force=False):
    """اگه data.json از آخرین بکاپ عوض شده، می‌فرستدش گیت‌هاب."""
    if not enabled() or _state["blocked"] or not _state["ok"]:
        return False
    with _lk:
        try:
            if not os.path.exists(DB_FILE):
                return False
            with open(DB_FILE, "rb") as f:
                data = f.read()
            if not data.strip() or data.strip() in (b"{}", b"null"):
                return False        # دیتای خالی هیچ‌وقت روی بکاپ نمی‌شینه
            h = hashlib.sha256(data).hexdigest()
            if h == _state["last"] and not force:
                return False
            json.loads(data.decode("utf-8"))
            if not _ensure_branch():
                return False
            sha, ok = _remote_meta()
            if not ok:
                return False
            body = {"message": "backup " + time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + " UTC",
                    "content": base64.b64encode(data).decode(), "branch": BACKUP_BRANCH}
            if sha:
                body["sha"] = sha
            r = requests.put(API + "/contents/" + PATH, headers=_h(), json=body, timeout=40)
            if r.status_code in (200, 201):
                _state["last"] = h
                print("backup: pushed", len(data), "bytes")
                return True
            print("backup: push failed", r.status_code, r.text[:200])
        except Exception as e:
            print("backup: push error", e)
    return False


def _loop():
    while True:
        time.sleep(max(30, BACKUP_EVERY))
        push()


def start():
    if not enabled():
        print("backup: GITHUB_TOKEN/GITHUB_REPO not set -> GitHub backup is OFF")
        return
    if not _state["ok"] and not _state["blocked"]:
        restore()
    threading.Thread(target=_loop, daemon=True).start()
    print("backup: ON ->", GITHUB_REPO, "branch", BACKUP_BRANCH, "every", BACKUP_EVERY, "s")
