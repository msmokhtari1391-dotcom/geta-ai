# -*- coding: utf-8 -*-
"""KataBump SFTP Deployment Script using paramiko (uploads project files to / replacing old files)."""

import argparse
import io
import json
import os
import posixpath
import socket
import ssl
import stat
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile

import paramiko

SFTP_HOST = "fr-node-52.katabump.fr"
SFTP_PORT = 2022
SFTP_USER = "e1b4239c7bacdc8.71826997"
DEFAULT_PASSWORD_PLACEHOLDER = "پسورد_پنل_شما"
DEFAULT_PASSWORD = "6a28e6bda179"
PANEL_URL = "https://control.katabump.com"
SERVER_ID = "71826997"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

EXCLUDE_DIRS = {
    "venv",
    ".venv",
    "__pycache__",
    ".git",
    ".github",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "desktop_app",
    "dist",
    "build",
    "build_setup",
    "data",
}

EXCLUDE_EXTS = {
    ".pyc",
    ".pyo",
    ".exe",
    ".zip",
    ".spec",
    ".log",
    ".tmp",
}

EXCLUDE_FILES = {
    "deploy.py",
    ".deploy.env",
}


def _load_env_var(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    for fname in (".deploy.env", ".env"):
        env_path = os.path.join(BASE_DIR, fname)
        if os.path.exists(env_path):
            try:
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        s = line.strip()
                        if s and not s.startswith("#") and s.startswith(f"{name}="):
                            return s.split("=", 1)[1].strip()
            except Exception:
                pass
    return default


def _load_env_password() -> str:
    return _load_env_var("KATABUMP_PASSWORD", DEFAULT_PASSWORD)


def _resolve_sftp_candidates(host: str) -> list[str]:
    """Return host plus real A-record IP via DoH if system DNS returns VPN FakeIP (198.18.x.x)."""
    candidates: list[str] = []
    try:
        ip = socket.gethostbyname(host)
        if ip and not ip.startswith("198.18."):
            candidates.append(host)
    except Exception:
        pass
    try:
        req = urllib.request.Request(
            f"https://cloudflare-dns.com/dns-query?name={host}&type=A",
            headers={"Accept": "application/dns-json"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        for ans in data.get("Answer", []):
            real_ip = str(ans.get("data", "")).strip()
            if real_ip and real_ip not in candidates:
                candidates.append(real_ip)
    except Exception:
        pass
    if host not in candidates:
        candidates.append(host)
    return candidates


def _panel_request(panel_url: str, api_key: str, path: str, method: str = "GET", payload: dict | None = None) -> dict:
    url = f"{panel_url.rstrip('/')}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8", "ignore").strip()
        return json.loads(raw) if raw else {"ok": True}


def _get_power_state(panel_url: str, server_id: str, api_key: str) -> str:
    res = _panel_request(panel_url, api_key, f"/api/client/servers/{server_id}/resources")
    return str(res.get("attributes", {}).get("current_state", "")).lower()


def _send_power_signal(panel_url: str, server_id: str, api_key: str, signal: str, wait_state: str = "") -> bool:
    print(f"[Geta Deploy] Sending '{signal}' to {panel_url}/server/{server_id}...")
    _panel_request(panel_url, api_key, f"/api/client/servers/{server_id}/power", method="POST", payload={"signal": signal})
    if not wait_state:
        return True
    for _ in range(30):
        time.sleep(2)
        try:
            st = _get_power_state(panel_url, server_id, api_key)
            if st == wait_state:
                print(f"[Geta Deploy] Server state is now '{st}'.")
                return True
        except Exception:
            pass
    print(f"[Geta Deploy] Warning: timed out waiting for server state '{wait_state}'.")
    return False


def collect_project_files(root_dir: str = BASE_DIR) -> list[tuple[str, str]]:
    """Collect (local_path, remote_rel_posix_path) excluding ignored folders/extensions."""
    out: list[tuple[str, str]] = []
    for cur_dir, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS and not d.startswith(".git"))
        for fn in sorted(filenames):
            if fn in EXCLUDE_FILES:
                continue
            _, ext = os.path.splitext(fn)
            if ext.lower() in EXCLUDE_EXTS:
                continue
            local_path = os.path.join(cur_dir, fn)
            rel_path = os.path.relpath(local_path, root_dir).replace("\\", "/")
            out.append((local_path, rel_path))
    return out


def _ensure_remote_dir(sftp: paramiko.SFTPClient, remote_dir: str, cache: set[str]):
    remote_dir = posixpath.normpath(remote_dir)
    if remote_dir in ("", "/", ".") or remote_dir in cache:
        return
    parts = [p for p in remote_dir.split("/") if p]
    cur = ""
    for part in parts:
        cur = f"{cur}/{part}"
        if cur in cache:
            continue
        try:
            st = sftp.stat(cur)
            if not stat.S_ISDIR(st.st_mode):
                raise RuntimeError(f"Remote path exists and is not a directory: {cur}")
        except IOError:
            sftp.mkdir(cur)
        cache.add(cur)


def _build_bundle_bytes(files: list[tuple[str, str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for local_path, rel in files:
            zf.write(local_path, arcname=rel)
    return buf.getvalue()


def _upload_multipart(upload_url: str, filename: str, payload: bytes, insecure: bool = False) -> None:
    boundary = f"----GetaDeploy{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="files"; filename="{filename}"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode("utf-8") + payload + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        upload_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
    )
    ctx = ssl._create_unverified_context() if insecure else None
    with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
        if resp.status not in (200, 204):
            raise RuntimeError(f"Panel upload failed with HTTP {resp.status}")


def _panel_deploy(files: list[tuple[str, str]], panel_url: str, server_id: str, api_key: str, remote_root: str = "/", insecure: bool = False) -> int:
    """Stop -> upload zip over HTTPS (443/8443) -> decompress -> cleanup -> start."""
    cur_state = _get_power_state(panel_url, server_id, api_key)
    print(f"[Geta Deploy] Panel API connected. Current server state: {cur_state}")
    if cur_state not in ("offline", "stopping"):
        _send_power_signal(panel_url, server_id, api_key, "stop", wait_state="offline")

    bundle_name = "_geta_deploy_bundle.zip"
    zip_bytes = _build_bundle_bytes(files)
    print(f"[Geta Deploy] Built in-memory archive ({len(zip_bytes)/1024:.1f} KB, {len(files)} files). Requesting HTTPS upload URL...")
    signed = _panel_request(panel_url, api_key, f"/api/client/servers/{server_id}/files/upload")
    upload_url = signed.get("attributes", {}).get("url", "")
    if not upload_url:
        raise RuntimeError(f"Panel did not return signed upload URL: {signed}")
    sep = "&" if "?" in upload_url else "?"
    target_dir = remote_root if remote_root.startswith("/") else f"/{remote_root}"
    full_upload_url = f"{upload_url}{sep}directory={urllib.request.quote(target_dir)}"

    try:
        _upload_multipart(full_upload_url, bundle_name, zip_bytes, insecure=insecure)
    except urllib.error.URLError as e:
        if not insecure and "certificate has expired" in str(e).lower():
            print("[Geta Deploy] Note: system clock ahead of Wings TLS cert; retrying Wings upload with clock-skew bypass...")
            _upload_multipart(full_upload_url, bundle_name, zip_bytes, insecure=True)
        else:
            raise

    print(f"[Geta Deploy] Extracting {bundle_name} to {target_dir} (replacing old files)...")
    _panel_request(
        panel_url,
        api_key,
        f"/api/client/servers/{server_id}/files/decompress",
        method="POST",
        payload={"root": target_dir, "file": bundle_name},
    )
    try:
        _panel_request(
            panel_url,
            api_key,
            f"/api/client/servers/{server_id}/files/delete",
            method="POST",
            payload={"root": target_dir, "files": [bundle_name]},
        )
    except Exception:
        pass

    _send_power_signal(panel_url, server_id, api_key, "start", wait_state="running")
    print(f"[Geta Deploy] SUCCESS: Deployed {len(files)} files via HTTPS Panel API and restarted server {server_id}.")
    return 0


def deploy(
    host: str,
    port: int,
    username: str,
    password: str,
    remote_root: str = "/",
    dry_run: bool = False,
    api_key: str = "",
    panel_url: str = PANEL_URL,
    server_id: str = SERVER_ID,
    force_sftp: bool = False,
    insecure: bool = False,
) -> int:
    files = collect_project_files(BASE_DIR)
    print(f"[Geta Deploy] Found {len(files)} project file(s) ready for {host}:{port} -> {remote_root}")

    if dry_run:
        for _, rel in files:
            rpath = posixpath.join(remote_root, rel)
            print(f"  [DRY-RUN] {rel} -> {rpath}")
        return 0

    if api_key and not force_sftp:
        return _panel_deploy(files, panel_url, server_id, api_key, remote_root=remote_root, insecure=insecure)

    if not password or password == DEFAULT_PASSWORD_PLACEHOLDER:
        print(
            "[Geta Deploy] ERROR: SFTP password is not set.\n"
            "Set KATABUMP_PASSWORD in .env/.deploy.env, pass --password <pw>, "
            "or set KATABUMP_API_KEY to deploy over HTTPS (443/8443).",
            file=sys.stderr,
        )
        return 2

    stopped_by_api = False
    if api_key:
        try:
            cur_state = _get_power_state(panel_url, server_id, api_key)
            print(f"[Geta Deploy] Current panel server state: {cur_state}")
            if cur_state not in ("offline", "stopping"):
                _send_power_signal(panel_url, server_id, api_key, "stop", wait_state="offline")
            stopped_by_api = True
        except Exception as e:
            print(f"[Geta Deploy] Warning: could not stop server via panel API: {e}")

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    candidates = _resolve_sftp_candidates(host)
    last_err: Exception | None = None
    connected_host = ""
    try:
        for cand in candidates:
            try:
                print(f"[Geta Deploy] Connecting to {cand}:{port} as {username}...")
                ssh.connect(hostname=cand, port=port, username=username, password=password, timeout=20, allow_agent=False, look_for_keys=False)
                connected_host = cand
                break
            except Exception as e:
                last_err = e
                print(f"[Geta Deploy] Connect failed via {cand}:{port} -> {e}")
        if not connected_host:
            print(
                f"[Geta Deploy] ERROR: Could not connect to {host}:{port} (candidates: {', '.join(candidates)}). "
                f"Last error: {last_err}\n"
                "VPN blocks SFTP port 2022? Set KATABUMP_API_KEY (ptlc_...) in .deploy.env or --api-key to upload & Stop/Start over HTTPS (ports 443/8443) instead!",
                file=sys.stderr,
            )
            return 1

        sftp = ssh.open_sftp()
        dir_cache: set[str] = {"/"}
        _ensure_remote_dir(sftp, remote_root, dir_cache)

        uploaded = 0
        for idx, (local_path, rel) in enumerate(files, 1):
            remote_path = posixpath.join(remote_root, rel)
            remote_dir = posixpath.dirname(remote_path)
            _ensure_remote_dir(sftp, remote_dir, dir_cache)
            size_kb = os.path.getsize(local_path) / 1024.0
            print(f"  [{idx}/{len(files)}] Uploading {rel} ({size_kb:.1f} KB) -> {remote_path}")
            sftp.put(local_path, remote_path)
            uploaded += 1

        sftp.close()
        print(f"[Geta Deploy] SUCCESS: Uploaded/replaced {uploaded} files on {connected_host} ({remote_root}).")
        if api_key:
            try:
                _send_power_signal(panel_url, server_id, api_key, "start" if stopped_by_api else "restart", wait_state="running")
            except Exception as e:
                print(f"[Geta Deploy] Warning: upload succeeded, but start/restart via panel API failed: {e}")
        return 0
    finally:
        ssh.close()


def main():
    parser = argparse.ArgumentParser(description="Deploy Geta project files to KataBump via HTTPS Panel API or SFTP.")
    parser.add_argument("--host", default=SFTP_HOST)
    parser.add_argument("--port", type=int, default=SFTP_PORT)
    parser.add_argument("--user", default=SFTP_USER)
    parser.add_argument("--password", default=_load_env_password())
    parser.add_argument("--api-key", default=_load_env_var("KATABUMP_API_KEY", ""))
    parser.add_argument("--panel-url", default=_load_env_var("KATABUMP_PANEL_URL", PANEL_URL))
    parser.add_argument("--server-id", default=_load_env_var("KATABUMP_SERVER_ID", SERVER_ID))
    parser.add_argument("--remote", default="/")
    parser.add_argument("--sftp", action="store_true", help="Force SFTP (port 2022) even when KATABUMP_API_KEY is set")
    parser.add_argument("--insecure", action="store_true", help="Skip TLS cert verification on Wings upload")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    sys.exit(
        deploy(
            args.host,
            args.port,
            args.user,
            args.password,
            args.remote,
            dry_run=args.dry_run,
            api_key=args.api_key,
            panel_url=args.panel_url,
            server_id=args.server_id,
            force_sftp=args.sftp,
            insecure=args.insecure,
        )
    )


if __name__ == "__main__":
    main()
