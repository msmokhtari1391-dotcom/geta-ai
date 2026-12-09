# -*- coding: utf-8 -*-
"""Official Geta 2.0 Sandboxed Example Extension."""


def run(payload):
    text = str(payload.get("text") or "")
    words = [w for w in text.split() if w]
    lines = text.splitlines() if text else []
    return {
        "characters": len(text),
        "words": len(words),
        "lines": len(lines),
    }
