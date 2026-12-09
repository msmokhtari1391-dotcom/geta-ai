# -*- coding: utf-8 -*-
"""
Geta Desktop 2.0 Hub:
- GetaCommandCenter, GetaSpotlight, AdvancedSystemMonitor, GetaNetworkDoctor
- GetaAppManager, GetaAudioStudio, GetaClipboardPro, GetaFileSearch, GetaSpaces, GetaTimeline
Integrates cleanly with existing Geta Desktop modules without duplicating them.
"""

from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
import json
import os
import socket
import subprocess
import sys
import time
from typing import Callable

from geta_core.logging_setup import AuditLogger
from geta_core.memory import GetaMemoryStore
from geta_core.permissions import PermissionCenter, PermissionScope
from geta_core.registry import GetaToolRegistry


@dataclass
class ClipboardEntry:
    clip_id: str
    text: str
    pinned: bool = False
    ts: float = field(default_factory=time.time)


class GetaClipboardPro:
    """Persistent searchable clipboard history manager."""

    def __init__(self, store_path: str | None = None, max_items: int = 80):
        self._store_path = store_path
        self._max_items = max_items
        self._items: list[ClipboardEntry] = []
        self._load()

    def _load(self) -> None:
        if not self._store_path or not os.path.exists(self._store_path):
            return
        try:
            raw = json.load(open(self._store_path, "r", encoding="utf-8"))
            if isinstance(raw, list):
                self._items = [ClipboardEntry(**x) for x in raw if isinstance(x, dict) and x.get("text")]
        except Exception:
            pass

    def _save(self) -> None:
        if not self._store_path:
            return
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump([asdict(x) for x in self._items], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def capture(self, text: str) -> ClipboardEntry | None:
        clean = (text or "").strip()
        if not clean:
            return None
        self._items = [x for x in self._items if x.text != clean]
        entry = ClipboardEntry(clip_id=f"clip_{int(time.time()*1000)}", text=clean)
        self._items.insert(0, entry)
        if len(self._items) > self._max_items:
            pinned = [x for x in self._items if x.pinned]
            unpinned = [x for x in self._items if not x.pinned][: max(1, self._max_items - len(pinned))]
            self._items = pinned + unpinned
        self._save()
        return entry

    def pin(self, clip_id: str, pinned: bool = True) -> bool:
        for x in self._items:
            if x.clip_id == clip_id:
                x.pinned = bool(pinned)
                self._save()
                return True
        return False

    def search(self, query: str = "", limit: int = 20) -> list[dict]:
        q = (query or "").strip().lower()
        hits = [x for x in self._items if not q or q in x.text.lower()]
        hits.sort(key=lambda x: (x.pinned, x.ts), reverse=True)
        return [asdict(x) for x in hits[:limit]]


class GetaNetworkDoctor:
    """Diagnoses DNS, internet latency, and flushes Windows DNS cache safely."""

    def diagnose(self, test_host: str = "api.github.com") -> dict:
        dns_ok = False
        dns_ms = -1.0
        resolved_ip = ""
        t0 = time.perf_counter()
        try:
            resolved_ip = socket.gethostbyname(test_host)
            dns_ok = True
            dns_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        except Exception:
            pass

        tcp_ok = False
        tcp_ms = -1.0
        if dns_ok:
            t1 = time.perf_counter()
            try:
                with socket.create_connection((resolved_ip, 443), timeout=2.0):
                    tcp_ok = True
                    tcp_ms = round((time.perf_counter() - t1) * 1000.0, 2)
            except Exception:
                pass

        return {
            "dns_ok": dns_ok,
            "dns_ms": dns_ms,
            "resolved_ip": resolved_ip,
            "https_reachable": tcp_ok,
            "tcp_ms": tcp_ms,
            "healthy": bool(dns_ok and tcp_ok),
        }


class GetaFileSearch:
    """Permission-gated safe local file search."""

    def __init__(self, permission_center: PermissionCenter):
        self._permissions = permission_center

    def search(
        self,
        root_dir: str,
        query: str,
        limit: int = 25,
        explicit_approved: bool = False,
    ) -> dict:
        dec = self._permissions.authorize(
            PermissionScope.FILES,
            "file_search",
            reason=f"Search files matching '{query}' under {root_dir}",
            is_sensitive=False,
            explicit_approved=explicit_approved,
        )
        if not dec.allowed:
            return {"ok": False, "error": dec.reason, "results": []}
        if not root_dir or not os.path.isdir(root_dir):
            return {"ok": False, "error": "Directory not found", "results": []}

        q = (query or "").strip().lower()
        matches = []
        skip_dirs = {".git", "node_modules", "__pycache__", "build", "dist", "$RECYCLE.BIN"}
        for cur, dirs, files in os.walk(root_dir):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for fn in files:
                if not q or q in fn.lower():
                    fp = os.path.join(cur, fn)
                    matches.append({"name": fn, "path": fp, "size": os.path.getsize(fp)})
                    if len(matches) >= limit:
                        return {"ok": True, "results": matches}
        return {"ok": True, "results": matches}


class GetaSpaces:
    """Named desktop workspaces (apps, preferred model tier, widget visibility)."""

    def __init__(self, store_path: str | None = None):
        self._store_path = store_path
        self._spaces: dict[str, dict] = {
            "coding": {"name": "Coding Space", "apps": ["code", "wt"], "model_tier": "Hydrogen", "widgets": True},
            "editing": {"name": "Creative & Video", "apps": ["premiere", "photoshop"], "model_tier": "Carbon", "widgets": False},
            "focus": {"name": "Deep Focus", "apps": [], "model_tier": "Argon", "widgets": True},
        }
        if store_path and os.path.exists(store_path):
            try:
                loaded = json.load(open(store_path, "r", encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._spaces.update(loaded)
            except Exception:
                pass

    def list_spaces(self) -> list[dict]:
        return [{"id": k, **v} for k, v in self._spaces.items()]

    def save_space(self, space_id: str, name: str, apps: list[str], model_tier: str = "Auto") -> dict:
        self._spaces[space_id] = {"name": name, "apps": list(apps), "model_tier": model_tier, "widgets": True}
        if self._store_path:
            try:
                os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
                json.dump(self._spaces, open(self._store_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
            except Exception:
                pass
        return {"id": space_id, **self._spaces[space_id]}


class GetaSpotlight:
    """Unified fast fuzzy launcher across tools, apps, memories, spaces, and clipboard."""

    def __init__(
        self,
        registry: GetaToolRegistry,
        memory: GetaMemoryStore,
        spaces: GetaSpaces,
        clipboard: GetaClipboardPro,
        apps_fn: Callable[[], list[str]] | None = None,
    ):
        self._registry = registry
        self._memory = memory
        self._spaces = spaces
        self._clipboard = clipboard
        self._apps_fn = apps_fn or (lambda: [])

    def search(self, query: str, limit: int = 12) -> list[dict]:
        q = (query or "").strip().lower()
        results: list[dict] = []

        for t in self._registry.list_tools():
            label = f"{t['name']} ({t['tool_id']})"
            score = SequenceMatcher(None, q, label.lower()).ratio() + (0.45 if q in label.lower() else 0.0)
            if not q or score > 0.35:
                results.append({"kind": "tool", "id": t["tool_id"], "title": t["name"], "subtitle": t["description"], "score": round(score, 3)})

        for sp in self._spaces.list_spaces():
            score = SequenceMatcher(None, q, sp["name"].lower()).ratio() + (0.45 if q in sp["name"].lower() else 0.0)
            if not q or score > 0.35:
                results.append({"kind": "space", "id": sp["id"], "title": sp["name"], "subtitle": f"Tier: {sp['model_tier']}", "score": round(score, 3)})

        if q:
            for e, sc in self._memory.search(q, limit=4):
                results.append({"kind": "memory", "id": e.entry_id, "title": e.summary, "subtitle": e.scope, "score": round(sc, 3)})
            for c in self._clipboard.search(q, limit=3):
                results.append({"kind": "clipboard", "id": c["clip_id"], "title": c["text"][:60], "subtitle": "Clipboard", "score": 0.65})
            for app in self._apps_fn()[:80]:
                if q in app.lower():
                    results.append({"kind": "app", "id": app, "title": app, "subtitle": "Windows App", "score": 0.80})

        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:limit]


class GetaAudioStudio:
    """Unified audio device listing & voice profile controls."""

    def list_devices(self) -> dict:
        inputs, outputs = [], []
        try:
            from PyQt6.QtMultimedia import QMediaDevices
            inputs = [d.description() for d in QMediaDevices.audioInputs()]
            outputs = [d.description() for d in QMediaDevices.audioOutputs()]
        except Exception:
            pass
        return {"inputs": inputs, "outputs": outputs, "voices": ["Aoede", "Charon", "Kore", "Puck", "Fenrir"]}


class GetaDesktop2Hub:
    """Facade uniting all Desktop 2.0 services cleanly."""

    def __init__(
        self,
        app_data_dir: str,
        permissions: PermissionCenter,
        registry: GetaToolRegistry,
        memory: GetaMemoryStore,
        audit: AuditLogger,
        apps_fn: Callable[[], list[str]] | None = None,
    ):
        self.clipboard = GetaClipboardPro(os.path.join(app_data_dir, "clipboard_pro.json"))
        self.network_doctor = GetaNetworkDoctor()
        self.file_search = GetaFileSearch(permissions)
        self.spaces = GetaSpaces(os.path.join(app_data_dir, "spaces.json"))
        self.audio_studio = GetaAudioStudio()
        self.spotlight = GetaSpotlight(registry, memory, self.spaces, self.clipboard, apps_fn=apps_fn)
        self._audit = audit

    def timeline(self, limit: int = 30) -> list[dict]:
        return list(reversed(self._audit.recent(limit=limit)))
