# -*- coding: utf-8 -*-
"""Generate obfuscated assets/relay.bin from parent .env for standalone Geta.exe builds."""

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from cloud_relay import _read_env_dict, encode_relay_blob


def main():
    env_d = _read_env_dict(os.path.abspath(os.path.join(APP_DIR, "..", ".env")))
    gemini_keys = [k for k in (env_d.get("GEMINI_KEY", ""), env_d.get("GEMINI_KEY_2", "")) if k]
    groq_key = env_d.get("GROQ_KEY", "")
    if groq_key.startswith("Gsk_"):
        groq_key = "gsk_" + groq_key[4:]
    or_keys = [k for k in (env_d.get("OR_KEY_1", ""), env_d.get("OR_KEY_2", "")) if k]

    out_path = os.path.join(APP_DIR, "assets", "relay.bin")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    blob = encode_relay_blob({
        "gemini_keys": gemini_keys,
        "groq_key": groq_key,
        "or_keys": or_keys,
    })
    with open(out_path, "wb") as f:
        f.write(blob)
    print(f"Built {out_path} ({len(blob)} bytes, gem={len(gemini_keys)}, groq={bool(groq_key)}, or={len(or_keys)})")


if __name__ == "__main__":
    main()
