"""
Windows One-Click Geta Sync & Bundle Tool
-----------------------------------------
1. Pulls the latest live database snapshot (users, chats, books, bale_bot/data.json)
   from the private Telegram DB channel into D:\\Geta\\data\\.
2. Packages ALL latest Geta code + .env + synced data/ into Geta_KataBump_FULL.zip
   and Geta_KataBump_server_update.zip so you can upload cleanly to KataBump
   with zero conflicts or lost messages.
"""

import os
import sys
import zipfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
ENV_PATH = os.path.join(BASE_DIR, ".env")

if os.path.isfile(ENV_PATH):
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import tg_db


def main():
    print("==========================================")
    print("  GETA ONE-CLICK SYNC & BUNDLE BUILDER")
    print("==========================================")

    print("\n[1/3] Pulling latest live database from Telegram channel...")
    pull_res = tg_db.pull_latest_snapshot(DATA_DIR, force=True)
    print(" -> Pull result:", pull_res)

    print("\n[2/3] Building Geta_KataBump_FULL.zip (Code + .env + Synced Data)...")
    full_zip = os.path.join(BASE_DIR, "Geta_KataBump_FULL.zip")
    core_files = [
        "app.py",
        "main.py",
        "tg_db.py",
        "requirements.txt",
        ".env",
        "public/index.html",
    ]
    for fn in sorted(os.listdir(os.path.join(BASE_DIR, "bale_bot"))):
        fp = os.path.join(BASE_DIR, "bale_bot", fn)
        if os.path.isfile(fp) and not fn.endswith(".pyc"):
            core_files.append(f"bale_bot/{fn}")

    data_files = []
    if os.path.isdir(DATA_DIR):
        for root, _, files in os.walk(DATA_DIR):
            for fn in sorted(files):
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, BASE_DIR).replace("\\", "/")
                if "/media/" in rel or rel.endswith(".tmp"):
                    continue
                data_files.append(rel)

    with zipfile.ZipFile(full_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in core_files + data_files:
            full_p = os.path.join(BASE_DIR, rel)
            if os.path.isfile(full_p):
                zf.write(full_p, arcname=rel)

    print(f" -> Created: {full_zip} ({len(core_files)} code files + {len(data_files)} data files)")

    print("\n[3/3] Building Geta_KataBump_server_update.zip (Code only)...")
    upd_zip = os.path.join(BASE_DIR, "Geta_KataBump_server_update.zip")
    with zipfile.ZipFile(upd_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in core_files:
            if rel == ".env":
                continue
            full_p = os.path.join(BASE_DIR, rel)
            if os.path.isfile(full_p):
                zf.write(full_p, arcname=rel)
    print(f" -> Created: {upd_zip}")
    print("\nDONE! Ready to upload Geta_KataBump_FULL.zip to KataBump.")


if __name__ == "__main__":
    main()
