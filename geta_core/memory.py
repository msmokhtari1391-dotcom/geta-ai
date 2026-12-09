# -*- coding: utf-8 -*-
"""
Geta 2.0 Memory System:
- Personal Memory, Project Memory, Conversation Memory
- Bilingual (Persian/English) hybrid semantic search (char 3-gram + word cosine similarity)
- Memory summarization, editing, deletion, and user-controlled cloud sync export
- Built-in sensitive-secret guard so tokens/passwords are never silently stored.
"""

from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import Enum
import json
import math
import os
import re
import threading
import time
import uuid

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope


class MemoryScope(str, Enum):
    PERSONAL = "personal"
    PROJECT = "project"
    CONVERSATION = "conversation"


_SECRET_PATTERNS = (
    re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{20,}|gsk_[0-9A-Za-z]{16,}|sk-[0-9A-Za-z\-_]{16,}|ghp_[0-9A-Za-z]{20,})\b"),
    re.compile(r"(?:password|passwd|secret|api_key|token|رمز\s*عبور|پسورد)\s*[:=]\s*\S{4,}", re.I),
)


def contains_sensitive_secret(text: str) -> bool:
    t = text or ""
    return any(p.search(t) for p in _SECRET_PATTERNS)


def _normalize_text(text: str) -> str:
    s = (text or "").replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def _text_vector(text: str) -> Counter:
    norm = _normalize_text(text)
    vec: Counter = Counter()
    for w in re.findall(r"[\w\u0600-\u06FF]+", norm):
        vec[f"w:{w}"] += 2.0
        padded = f"^{w}$"
        for i in range(max(0, len(padded) - 2)):
            vec[f"g:{padded[i:i + 3]}"] += 1.0
    return vec


def _cosine_sim(v1: Counter, v2: Counter) -> float:
    if not v1 or not v2:
        return 0.0
    dot = sum(val * v2[k] for k, val in v1.items() if k in v2)
    if dot <= 0.0:
        return 0.0
    n1 = math.sqrt(sum(val * val for val in v1.values()))
    n2 = math.sqrt(sum(val * val for val in v2.values()))
    if n1 <= 0.0 or n2 <= 0.0:
        return 0.0
    return dot / (n1 * n2)


@dataclass
class MemoryEntry:
    entry_id: str
    scope: str
    content: str
    project_id: str = ""
    tags: list[str] = field(default_factory=list)
    summary: str = ""
    cloud_sync_enabled: bool = False
    pinned: bool = False
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class GetaMemoryStore:
    """User-controlled persistent memory with semantic search, summarization & cloud-sync opt-in."""

    def __init__(
        self,
        store_path: str | None = None,
        permission_center: PermissionCenter | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._lock = threading.Lock()
        self._store_path = store_path
        self._permissions = permission_center
        self._audit = audit_logger or AuditLogger()
        self._entries: dict[str, MemoryEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self._store_path or not os.path.exists(self._store_path):
            return
        try:
            with open(self._store_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("entry_id") and item.get("content"):
                        e = MemoryEntry(**item)
                        self._entries[e.entry_id] = e
        except Exception:
            pass

    def _save(self) -> None:
        if not self._store_path:
            return
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump([asdict(e) for e in self._entries.values()], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    @staticmethod
    def summarize_text(content: str, max_len: int = 140) -> str:
        clean = re.sub(r"\s+", " ", (content or "").strip())
        if len(clean) <= max_len:
            return clean
        return clean[: max_len - 1].rstrip() + "…"

    def add(
        self,
        content: str,
        scope: MemoryScope | str = MemoryScope.PERSONAL,
        project_id: str = "",
        tags: list[str] | None = None,
        cloud_sync_enabled: bool = False,
        pinned: bool = False,
        allow_sensitive: bool = False,
    ) -> MemoryEntry:
        txt = (content or "").strip()
        if not txt:
            raise ValueError("Memory content cannot be empty")
        if contains_sensitive_secret(txt) and not allow_sensitive:
            self._audit.record("memory", "blocked_secret", {"scope": str(scope)}, ok=False)
            raise ValueError("Refused to store sensitive credential/secret in memory")

        sc = scope.value if isinstance(scope, MemoryScope) else MemoryScope(str(scope).lower()).value
        now = time.time()
        entry = MemoryEntry(
            entry_id=uuid.uuid4().hex[:12],
            scope=sc,
            content=txt,
            project_id=project_id or "",
            tags=list(tags or []),
            summary=self.summarize_text(txt),
            cloud_sync_enabled=bool(cloud_sync_enabled),
            pinned=bool(pinned),
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._entries[entry.entry_id] = entry
            self._save()
        self._audit.record("memory", "added", {"entry_id": entry.entry_id, "scope": sc}, ok=True)
        return entry

    def edit(
        self,
        entry_id: str,
        content: str | None = None,
        tags: list[str] | None = None,
        cloud_sync_enabled: bool | None = None,
        pinned: bool | None = None,
    ) -> MemoryEntry | None:
        with self._lock:
            entry = self._entries.get(entry_id)
            if not entry:
                return None
            if content is not None:
                txt = content.strip()
                if not txt:
                    raise ValueError("Memory content cannot be empty")
                if contains_sensitive_secret(txt):
                    raise ValueError("Refused to store sensitive credential/secret in memory")
                entry.content = txt
                entry.summary = self.summarize_text(txt)
            if tags is not None:
                entry.tags = list(tags)
            if cloud_sync_enabled is not None:
                entry.cloud_sync_enabled = bool(cloud_sync_enabled)
            if pinned is not None:
                entry.pinned = bool(pinned)
            entry.updated_at = time.time()
            self._save()
        self._audit.record("memory", "edited", {"entry_id": entry_id}, ok=True)
        return entry

    def delete(self, entry_id: str) -> bool:
        with self._lock:
            existed = self._entries.pop(entry_id, None) is not None
            if existed:
                self._save()
        self._audit.record("memory", "deleted", {"entry_id": entry_id, "existed": existed}, ok=existed)
        return existed

    def list_memories(self, scope: MemoryScope | str | None = None, project_id: str = "") -> list[MemoryEntry]:
        sc = (scope.value if isinstance(scope, MemoryScope) else str(scope).lower()) if scope else None
        with self._lock:
            items = list(self._entries.values())
        if sc:
            items = [e for e in items if e.scope == sc]
        if project_id:
            items = [e for e in items if e.project_id == project_id]
        return sorted(items, key=lambda e: (e.pinned, e.updated_at), reverse=True)

    def search(
        self,
        query: str,
        scope: MemoryScope | str | None = None,
        project_id: str = "",
        limit: int = 5,
        min_score: float = 0.08,
    ) -> list[tuple[MemoryEntry, float]]:
        qv = _text_vector(query)
        items = self.list_memories(scope=scope, project_id=project_id)
        scored: list[tuple[MemoryEntry, float]] = []
        q_norm = _normalize_text(query)
        for e in items:
            ev = _text_vector(f"{e.content} {' '.join(e.tags)}")
            sim = _cosine_sim(qv, ev)
            if q_norm and q_norm in _normalize_text(e.content):
                sim = min(1.0, sim + 0.35)
            if e.pinned:
                sim = min(1.0, sim + 0.05)
            if sim >= min_score:
                scored.append((e, round(sim, 4)))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[: max(1, int(limit))]

    def summarize_scope(self, scope: MemoryScope | str = MemoryScope.PROJECT, project_id: str = "", max_items: int = 6) -> str:
        items = self.list_memories(scope=scope, project_id=project_id)[:max_items]
        if not items:
            return ""
        return " | ".join(e.summary or self.summarize_text(e.content, 90) for e in items)

    def export_for_cloud_sync(self, explicit_approved: bool = False) -> list[dict]:
        """Export ONLY memories where user enabled cloud_sync_enabled AND PermissionCenter allows cloud_sync."""
        if self._permissions is not None:
            dec = self._permissions.authorize(
                PermissionScope.CLOUD_SYNC,
                "memory_sync_export",
                reason="Sync user-selected memories to Geta Cloud",
                is_sensitive=True,
                explicit_approved=explicit_approved,
            )
            if not dec.allowed:
                raise PermissionError(dec.reason)
        with self._lock:
            return [asdict(e) for e in self._entries.values() if e.cloud_sync_enabled]
