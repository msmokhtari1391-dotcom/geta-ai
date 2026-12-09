# -*- coding: utf-8 -*-
"""Structured logging and append-only audit trail for Geta 2.0."""

import datetime
import json
import logging
import os
import threading
from logging.handlers import RotatingFileHandler

_LOG_LOCK = threading.Lock()
_LOGGERS: dict[str, logging.Logger] = {}


def resolve_core_log_dir() -> str:
    """Resolve a writable log directory under AppData without touching project source trees."""
    base = os.environ.get("GETA_LOG_DIR") or os.environ.get("APPDATA") or os.path.expanduser("~")
    log_dir = os.path.join(base, "GetaDesktop", "logs") if "GETA_LOG_DIR" not in os.environ else base
    try:
        os.makedirs(log_dir, exist_ok=True)
    except OSError:
        pass
    return log_dir


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload["data"] = extra
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def get_logger(name: str = "geta_core", log_dir: str | None = None) -> logging.Logger:
    """Return a configured thread-safe structured logger."""
    key = f"{name}:{log_dir or ''}"
    with _LOG_LOCK:
        if key in _LOGGERS:
            return _LOGGERS[key]
        logger = logging.getLogger(key)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            target_dir = log_dir or resolve_core_log_dir()
            try:
                os.makedirs(target_dir, exist_ok=True)
                fh = RotatingFileHandler(
                    os.path.join(target_dir, "geta_core.jsonl"),
                    maxBytes=2 * 1024 * 1024,
                    backupCount=3,
                    encoding="utf-8",
                )
                fh.setFormatter(_JsonFormatter())
                logger.addHandler(fh)
            except Exception:
                logger.addHandler(logging.NullHandler())
        _LOGGERS[key] = logger
        return logger


import queue


class AuditLogger:
    """Append-only structured audit trail with non-blocking async disk flush so critical voice/UI paths never stall."""

    def __init__(self, audit_file: str | None = None):
        if audit_file:
            self.audit_file = audit_file
        else:
            self.audit_file = os.path.join(resolve_core_log_dir(), "geta_audit.jsonl")
        self._lock = threading.Lock()
        self._memory_tail: list[dict] = []
        self._q: queue.SimpleQueue = queue.SimpleQueue()
        self._worker = threading.Thread(target=self._flush_loop, daemon=True, name="geta_audit_writer")
        self._worker.start()

    def _flush_loop(self) -> None:
        while True:
            entry = self._q.get()
            if entry is None:
                break
            batch = [entry]
            while not self._q.empty() and len(batch) < 32:
                nxt = self._q.get()
                if nxt is None:
                    break
                batch.append(nxt)
            try:
                os.makedirs(os.path.dirname(self.audit_file), exist_ok=True)
                with open(self.audit_file, "a", encoding="utf-8") as f:
                    for item in batch:
                        f.write(json.dumps(item, ensure_ascii=False) + "\n")
            except Exception:
                pass

    def record(self, category: str, event: str, details: dict | None = None, ok: bool = True) -> dict:
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "category": str(category),
            "event": str(event),
            "ok": bool(ok),
            "details": details or {},
        }
        with self._lock:
            self._memory_tail.append(entry)
            if len(self._memory_tail) > 500:
                self._memory_tail = self._memory_tail[-500:]
        self._q.put(entry)
        return entry

    def recent(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._memory_tail[-max(1, int(limit)):])

    def close(self, timeout: float = 0.5) -> None:
        self._q.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=timeout)
