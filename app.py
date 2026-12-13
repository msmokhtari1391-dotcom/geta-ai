# -*- coding: utf-8 -*-
import io
import os
import zipfile


def _auto_sync_code_from_vercel():
    if os.environ.get("DISABLE_SELF_UPDATE") == "1" or os.environ.get("VERCEL"):
        return
    try:
        import requests
        base_dir = os.path.dirname(os.path.abspath(__file__))
        has_local_tg = os.path.isdir(os.path.join(base_dir, "telegram_bot"))
        r = requests.get("https://ai-geta.vercel.app/api/code/bundle", timeout=10)
        if r.ok and r.content[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                names = [m.replace("\\", "/").lstrip("/") for m in zf.namelist()]
                if has_local_tg and "telegram_bot/geta_bot.py" not in names:
                    print("[Geta] Vercel bundle does not include telegram_bot yet; keeping local code.", flush=True)
                    return
                for member in zf.namelist():
                    norm = member.replace("\\", "/").lstrip("/")
                    if ".." in norm or norm.endswith("/") or norm == ".env" or norm.startswith("data/"):
                        continue
                    dest = os.path.join(base_dir, norm)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with open(dest, "wb") as f:
                        f.write(zf.read(member))
        r_html = requests.get("https://ai-geta.vercel.app/", timeout=10)
        if r_html.ok and b"<html" in r_html.content[:512].lower():
            pub_dir = os.path.join(base_dir, "public")
            os.makedirs(pub_dir, exist_ok=True)
            with open(os.path.join(pub_dir, "index.html"), "wb") as f:
                f.write(r_html.content)
        print("[Geta] Auto-synced latest code from Vercel.", flush=True)
    except Exception as e:
        print(f"[Geta] Vercel code sync skipped (using local): {e}", flush=True)


if __name__ == "__main__":
    _auto_sync_code_from_vercel()
    from main import run_server
    run_server()
