# -*- coding: utf-8 -*-
"""
Geta 2.0 Live Context:
- Strictly opt-in (disabled by default!) contextual assistant helper
- Observes active application/project ONLY when user explicitly enables live context AND PermissionCenter grants access
- Provides clear status indicator state and instant disable toggle.
"""

from dataclasses import dataclass, field
import time
from typing import Callable

from geta_core.logging_setup import AuditLogger
from geta_core.memory import GetaMemoryStore, MemoryScope
from geta_core.permissions import PermissionCenter, PermissionScope
from geta_core.vision import WindowContext, read_foreground_window


@dataclass
class LiveContextSnapshot:
    enabled: bool
    visible_indicator: str
    active_window: WindowContext = field(default_factory=WindowContext)
    relevant_memories: list[str] = field(default_factory=list)
    captured_at: float = field(default_factory=time.time)


class GetaLiveContext:
    """Opt-in foreground context provider that never monitors silently."""

    def __init__(
        self,
        permission_center: PermissionCenter | None = None,
        memory_store: GetaMemoryStore | None = None,
        audit_logger: AuditLogger | None = None,
        window_reader: Callable[[], WindowContext] | None = None,
    ):
        self._enabled: bool = False  # Strictly opt-in!
        self._permissions = permission_center or PermissionCenter()
        self._memory = memory_store
        self._audit = audit_logger or AuditLogger()
        self._window_reader = window_reader or read_foreground_window

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    def enable(self, explicit_approved: bool = False) -> bool:
        dec = self._permissions.authorize(
            PermissionScope.SCREEN_CAPTURE,
            "live_context_enable",
            reason="Enable opt-in Live Context assistance for active window",
            is_sensitive=True,
            explicit_approved=explicit_approved,
        )
        if not dec.allowed:
            self._enabled = False
            self._audit.record("live_context", "enable_denied", {"reason": dec.reason}, ok=False)
            return False
        self._enabled = True
        self._audit.record("live_context", "enabled", {}, ok=True)
        return True

    def disable(self) -> None:
        self._enabled = False
        self._audit.record("live_context", "disabled", {}, ok=True)

    def get_snapshot(self) -> LiveContextSnapshot:
        if not self._enabled:
            return LiveContextSnapshot(enabled=False, visible_indicator="LIVE_CONTEXT_OFF")
        win = self._window_reader()
        mems: list[str] = []
        if self._memory and win.title:
            for entry, _ in self._memory.search(win.title, scope=MemoryScope.PROJECT, limit=3):
                mems.append(entry.summary or entry.content)
        return LiveContextSnapshot(
            enabled=True,
            visible_indicator=f"LIVE_CONTEXT_ACTIVE: {win.title or 'Desktop'}",
            active_window=win,
            relevant_memories=mems,
        )
