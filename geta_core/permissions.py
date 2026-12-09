# -*- coding: utf-8 -*-
"""Centralized Geta 2.0 Permission Center controlling sensitive device, file, and system access."""

from dataclasses import dataclass, field
from enum import Enum
import json
import os
import threading
import time
from typing import Callable

from geta_core.config_schema import DEFAULT_PERMISSIONS_CONFIG
from geta_core.logging_setup import AuditLogger


class PermissionScope(str, Enum):
    FILES = "files"
    APPLICATIONS = "applications"
    MICROPHONE = "microphone"
    CAMERA = "camera"
    SCREEN_CAPTURE = "screen_capture"
    SYSTEM_SETTINGS = "system_settings"
    AUTOMATION = "automation"
    REMOTE_DEVICES = "remote_devices"
    CLOUD_SYNC = "cloud_sync"


class PermissionLevel(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass
class PermissionDecision:
    allowed: bool
    scope: PermissionScope
    level: PermissionLevel
    operation: str
    reason: str
    explicit_auth_used: bool = False
    timestamp: float = field(default_factory=time.time)


AuthorizerCallback = Callable[[PermissionScope, str, str, dict], bool]


class PermissionCenter:
    """
    Centralized authorization engine for all 9 Geta 2.0 permission scopes.
    Sensitive operations always require explicit authorization unless a scoped
    session/persistent grant was explicitly authorized by the user.
    """

    def __init__(
        self,
        store_path: str | None = None,
        initial_policies: dict[str, str] | None = None,
        authorizer: AuthorizerCallback | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._lock = threading.Lock()
        self._store_path = store_path
        self._authorizer = authorizer
        self._audit = audit_logger or AuditLogger()
        self._session_grants: set[tuple[str, str]] = set()
        self._policies: dict[PermissionScope, PermissionLevel] = {}

        raw_defaults = dict(DEFAULT_PERMISSIONS_CONFIG)
        if store_path and os.path.exists(store_path):
            try:
                with open(store_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    raw_defaults.update(loaded)
            except Exception:
                pass
        if isinstance(initial_policies, dict):
            raw_defaults.update(initial_policies)

        for scope in PermissionScope:
            raw_lvl = str(raw_defaults.get(scope.value, PermissionLevel.ASK.value)).strip().lower()
            try:
                self._policies[scope] = PermissionLevel(raw_lvl)
            except ValueError:
                self._policies[scope] = PermissionLevel.ASK

    def set_authorizer(self, callback: AuthorizerCallback | None) -> None:
        with self._lock:
            self._authorizer = callback

    def _persist(self) -> None:
        if not self._store_path:
            return
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            data = {s.value: lvl.value for s, lvl in self._policies.items()}
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get_policy(self, scope: PermissionScope | str) -> PermissionLevel:
        sc = PermissionScope(scope)
        with self._lock:
            return self._policies.get(sc, PermissionLevel.ASK)

    def get_all_policies(self) -> dict[str, str]:
        with self._lock:
            return {s.value: lvl.value for s, lvl in self._policies.items()}

    def set_policy(self, scope: PermissionScope | str, level: PermissionLevel | str, persist: bool = True) -> None:
        sc = scope if isinstance(scope, PermissionScope) else PermissionScope(str(scope).lower())
        lvl = level if isinstance(level, PermissionLevel) else PermissionLevel(str(level).lower())
        with self._lock:
            self._policies[sc] = lvl
            if lvl == PermissionLevel.DENY:
                self._session_grants = {g for g in self._session_grants if g[0] != sc.value}
            if persist:
                self._persist()
        self._audit.record("permission", "policy_updated", {"scope": sc.value, "level": lvl.value}, ok=True)

    def grant_session(self, scope: PermissionScope | str, operation: str = "*") -> None:
        sc = PermissionScope(scope)
        with self._lock:
            self._session_grants.add((sc.value, operation))
        self._audit.record("permission", "session_granted", {"scope": sc.value, "operation": operation}, ok=True)

    def revoke_session(self, scope: PermissionScope | str | None = None) -> None:
        with self._lock:
            if scope is None:
                self._session_grants.clear()
            else:
                sc = PermissionScope(scope)
                self._session_grants = {g for g in self._session_grants if g[0] != sc.value}
        self._audit.record("permission", "session_revoked", {"scope": str(scope) if scope else "all"}, ok=True)

    def authorize(
        self,
        scope: PermissionScope | str,
        operation: str,
        reason: str = "",
        is_sensitive: bool = False,
        explicit_approved: bool = False,
        context: dict | None = None,
    ) -> PermissionDecision:
        sc = PermissionScope(scope)
        op = (operation or "default").strip()
        with self._lock:
            lvl = self._policies.get(sc, PermissionLevel.ASK)
            has_session = (sc.value, op) in self._session_grants or (sc.value, "*") in self._session_grants
            cb = self._authorizer

        if lvl == PermissionLevel.DENY:
            dec = PermissionDecision(False, sc, lvl, op, "Blocked by Permission Center policy (DENY)")
            self._audit.record("permission", "denied", {"scope": sc.value, "operation": op, "reason": dec.reason}, ok=False)
            return dec

        if explicit_approved:
            dec = PermissionDecision(True, sc, lvl, op, "Explicitly authorized by user", explicit_auth_used=True)
            self._audit.record("permission", "allowed_explicit", {"scope": sc.value, "operation": op}, ok=True)
            return dec

        # Sensitive operations require explicit confirmation when policy is ASK (or even ALLOW unless session-granted)
        if lvl == PermissionLevel.ALLOW and not is_sensitive:
            dec = PermissionDecision(True, sc, lvl, op, "Permitted by scope policy (ALLOW)")
            self._audit.record("permission", "allowed_policy", {"scope": sc.value, "operation": op}, ok=True)
            return dec

        if has_session and not is_sensitive:
            dec = PermissionDecision(True, sc, lvl, op, "Permitted by active session grant", explicit_auth_used=True)
            self._audit.record("permission", "allowed_session", {"scope": sc.value, "operation": op}, ok=True)
            return dec

        if cb is not None:
            try:
                approved = bool(cb(sc, op, reason or op, context or {}))
            except Exception as exc:
                dec = PermissionDecision(False, sc, lvl, op, f"Authorizer callback error: {exc}")
                self._audit.record("permission", "authorizer_error", {"scope": sc.value, "operation": op, "error": str(exc)}, ok=False)
                return dec
            if approved:
                dec = PermissionDecision(True, sc, lvl, op, "Approved via interactive authorizer", explicit_auth_used=True)
                self._audit.record("permission", "allowed_interactive", {"scope": sc.value, "operation": op}, ok=True)
                return dec
            dec = PermissionDecision(False, sc, lvl, op, "Rejected by user during authorization prompt")
            self._audit.record("permission", "rejected_interactive", {"scope": sc.value, "operation": op}, ok=False)
            return dec

        if lvl == PermissionLevel.ALLOW and has_session:
            dec = PermissionDecision(True, sc, lvl, op, "Sensitive operation permitted via session grant", explicit_auth_used=True)
            self._audit.record("permission", "allowed_sensitive_session", {"scope": sc.value, "operation": op}, ok=True)
            return dec

        dec = PermissionDecision(
            False,
            sc,
            lvl,
            op,
            f"Explicit authorization required for {sc.value}:{op}",
        )
        self._audit.record("permission", "auth_required", {"scope": sc.value, "operation": op, "sensitive": is_sensitive}, ok=False)
        return dec
