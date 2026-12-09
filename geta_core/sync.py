# -*- coding: utf-8 -*-
"""
Geta 2.0 Unified Identity & Cross-Device Sync Engine:
- Consistent account identity across Desktop, Mobile, and Web
- Independent per-device permissions (cloud-paired devices NEVER get automatic control over another device)
- Secure device pairing, revocable sessions, conflict resolution, offline queues, reconnection & version tracking.
"""

from dataclasses import asdict, dataclass, field
import json
import os
import secrets
import threading
import time
import uuid
from typing import Callable

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope

SYNC_CATEGORIES = (
    "conversations",
    "projects",
    "preferences",
    "memory",
    "tasks",
    "selected_files",
)


@dataclass
class DeviceSession:
    device_id: str
    device_name: str
    platform: str  # desktop | mobile | web
    session_token: str
    paired_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    revoked: bool = False
    allow_remote_control: bool = False  # Independent per-device opt-in; default False!
    device_permissions: dict[str, str] = field(default_factory=lambda: {"remote_devices": "deny"})


@dataclass
class UnifiedIdentity:
    user_id: str
    email: str
    display_name: str
    plan: str = "free"
    devices: dict[str, DeviceSession] = field(default_factory=dict)


@dataclass
class SyncRecord:
    record_id: str
    category: str
    payload: dict
    version: int = 1
    updated_at: float = field(default_factory=time.time)
    source_device: str = ""


class GetaIdentityManager:
    """Manages unified Geta user identity and independent per-device sessions."""

    def __init__(self, store_path: str | None = None, audit_logger: AuditLogger | None = None):
        self._lock = threading.Lock()
        self._store_path = store_path
        self._audit = audit_logger or AuditLogger()
        self._identities: dict[str, UnifiedIdentity] = {}
        self._pairing_codes: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self._store_path or not os.path.exists(self._store_path):
            return
        try:
            with open(self._store_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for uid, idata in raw.items():
                    devs = {
                        did: DeviceSession(**d)
                        for did, d in (idata.get("devices") or {}).items()
                        if isinstance(d, dict)
                    }
                    self._identities[uid] = UnifiedIdentity(
                        user_id=uid,
                        email=idata.get("email", ""),
                        display_name=idata.get("display_name", "Geta User"),
                        plan=idata.get("plan", "free"),
                        devices=devs,
                    )
        except Exception:
            pass

    def _save(self) -> None:
        if not self._store_path:
            return
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            data = {}
            for uid, ident in self._identities.items():
                data[uid] = {
                    "user_id": ident.user_id,
                    "email": ident.email,
                    "display_name": ident.display_name,
                    "plan": ident.plan,
                    "devices": {did: asdict(dev) for did, dev in ident.devices.items()},
                }
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def ensure_identity(self, user_id: str, email: str = "", display_name: str = "Geta User", plan: str = "free") -> UnifiedIdentity:
        with self._lock:
            if user_id not in self._identities:
                self._identities[user_id] = UnifiedIdentity(user_id=user_id, email=email, display_name=display_name, plan=plan)
                self._save()
            return self._identities[user_id]

    def create_pairing_code(self, user_id: str, ttl_sec: float = 300.0) -> str:
        code = f"GETA-{secrets.randbelow(900000) + 100000}"
        with self._lock:
            self._pairing_codes[code] = {"user_id": user_id, "expires_at": time.time() + ttl_sec}
        self._audit.record("identity", "pairing_code_created", {"user_id": user_id}, ok=True)
        return code

    def pair_device(self, code: str, device_name: str, platform: str = "mobile") -> DeviceSession | None:
        with self._lock:
            rec = self._pairing_codes.pop((code or "").strip(), None)
            if not rec or time.time() > rec["expires_at"]:
                return None
            uid = rec["user_id"]
            ident = self._identities.get(uid)
            if not ident:
                return None
            did = f"dev_{uuid.uuid4().hex[:10]}"
            sess = DeviceSession(
                device_id=did,
                device_name=(device_name or platform).strip()[:64],
                platform=platform if platform in ("desktop", "mobile", "web") else "web",
                session_token=secrets.token_urlsafe(24),
                allow_remote_control=False,  # Never assume cloud-connected device can control another device!
            )
            ident.devices[did] = sess
            self._save()
        self._audit.record("identity", "device_paired", {"user_id": uid, "device_id": did, "platform": sess.platform}, ok=True)
        return sess

    def set_device_remote_permission(self, user_id: str, device_id: str, allow_remote_control: bool) -> bool:
        with self._lock:
            ident = self._identities.get(user_id)
            if not ident or device_id not in ident.devices:
                return False
            dev = ident.devices[device_id]
            dev.allow_remote_control = bool(allow_remote_control)
            dev.device_permissions["remote_devices"] = "allow" if allow_remote_control else "deny"
            self._save()
        self._audit.record("identity", "device_permission_updated", {"device_id": device_id, "allow_remote": allow_remote_control}, ok=True)
        return True

    def can_control_device(self, user_id: str, target_device_id: str) -> bool:
        with self._lock:
            ident = self._identities.get(user_id)
            if not ident:
                return False
            dev = ident.devices.get(target_device_id)
            if not dev or dev.revoked:
                return False
            return bool(dev.allow_remote_control)

    def revoke_device_session(self, user_id: str, device_id: str) -> bool:
        with self._lock:
            ident = self._identities.get(user_id)
            if not ident or device_id not in ident.devices:
                return False
            ident.devices[device_id].revoked = True
            ident.devices[device_id].allow_remote_control = False
            self._save()
        self._audit.record("identity", "device_revoked", {"user_id": user_id, "device_id": device_id}, ok=True)
        return True

    def list_devices(self, user_id: str) -> list[dict]:
        with self._lock:
            ident = self._identities.get(user_id)
            if not ident:
                return []
            return [
                {
                    "device_id": d.device_id,
                    "device_name": d.device_name,
                    "platform": d.platform,
                    "paired_at": d.paired_at,
                    "last_seen": d.last_seen,
                    "revoked": d.revoked,
                    "allow_remote_control": d.allow_remote_control,
                }
                for d in ident.devices.values()
            ]


class GetaSyncEngine:
    """Permission-gated cross-device sync with conflict resolution, offline queue & versioning."""

    def __init__(
        self,
        store_path: str | None = None,
        permission_center: PermissionCenter | None = None,
        audit_logger: AuditLogger | None = None,
        authorized_categories: list[str] | None = None,
    ):
        self._lock = threading.Lock()
        self._store_path = store_path
        self._permissions = permission_center or PermissionCenter()
        self._audit = audit_logger or AuditLogger()
        self._authorized_cats: set[str] = set(authorized_categories or ["conversations", "projects", "preferences", "memory", "tasks"])
        self._records: dict[str, SyncRecord] = {}
        self._offline_queue: list[SyncRecord] = []
        self._conflicts: list[dict] = []
        self._online: bool = True
        self._load()

    def _load(self) -> None:
        if not self._store_path or not os.path.exists(self._store_path):
            return
        try:
            with open(self._store_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self._records = {k: SyncRecord(**v) for k, v in (raw.get("records") or {}).items()}
                self._offline_queue = [SyncRecord(**q) for q in (raw.get("offline_queue") or [])]
                self._conflicts = list(raw.get("conflicts") or [])
        except Exception:
            pass

    def _save(self) -> None:
        if not self._store_path:
            return
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "records": {k: asdict(v) for k, v in self._records.items()},
                        "offline_queue": [asdict(q) for q in self._offline_queue],
                        "conflicts": self._conflicts[-50:],
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception:
            pass

    def set_online(self, online: bool) -> None:
        self._online = bool(online)

    def set_authorized_categories(self, categories: list[str]) -> None:
        with self._lock:
            self._authorized_cats = {c for c in categories if c in SYNC_CATEGORIES}

    def push_record(
        self,
        record_id: str,
        category: str,
        payload: dict,
        version: int = 1,
        source_device: str = "desktop",
        explicit_approved: bool = False,
        conflict_strategy: str = "latest_timestamp",
        updated_at: float | None = None,
    ) -> tuple[bool, str]:
        if category not in SYNC_CATEGORIES:
            return False, f"Unsupported sync category: {category}"
        if category not in self._authorized_cats:
            return False, f"Category '{category}' is not authorized by user for sync"

        dec = self._permissions.authorize(
            PermissionScope.CLOUD_SYNC,
            f"sync_push:{category}",
            reason=f"Synchronize {category} across authorized devices",
            is_sensitive=True,
            explicit_approved=explicit_approved,
        )
        if not dec.allowed:
            return False, dec.reason

        rec = SyncRecord(
            record_id=record_id,
            category=category,
            payload=dict(payload),
            version=int(version),
            updated_at=updated_at if updated_at is not None else time.time(),
            source_device=source_device,
        )

        with self._lock:
            if not self._online:
                self._offline_queue.append(rec)
                self._save()
                self._audit.record("sync", "queued_offline", {"record_id": record_id, "category": category}, ok=True)
                return True, "queued_offline"

            ok, msg = self._apply_with_conflict_resolution(rec, strategy=conflict_strategy)
            self._save()
            return ok, msg

    def _apply_with_conflict_resolution(self, incoming: SyncRecord, strategy: str = "latest_timestamp") -> tuple[bool, str]:
        existing = self._records.get(incoming.record_id)
        if existing is None:
            self._records[incoming.record_id] = incoming
            return True, "created"

        if incoming.version < existing.version and strategy == "latest_timestamp":
            # Version mismatch conflict resolved deterministically by timestamp
            self._conflicts.append({
                "record_id": incoming.record_id,
                "existing_v": existing.version,
                "incoming_v": incoming.version,
                "winner": "incoming" if incoming.updated_at >= existing.updated_at else "existing",
                "ts": time.time(),
            })
            if incoming.updated_at < existing.updated_at:
                return True, "conflict_kept_existing"

        incoming.version = max(existing.version + 1, incoming.version)
        self._records[incoming.record_id] = incoming
        return True, "updated"

    def reconnect_and_flush(self, explicit_approved: bool = False) -> dict:
        self._online = True
        with self._lock:
            queued = list(self._offline_queue)
            self._offline_queue.clear()
        applied = 0
        for rec in queued:
            ok, _ = self.push_record(
                rec.record_id,
                rec.category,
                rec.payload,
                version=rec.version,
                source_device=rec.source_device,
                explicit_approved=explicit_approved,
                updated_at=rec.updated_at,
            )
            if ok:
                applied += 1
        self._audit.record("sync", "reconnected_flushed", {"flushed": applied}, ok=True)
        return {"online": True, "flushed": applied, "total_records": len(self._records)}

    def pull(self, category: str | None = None) -> list[dict]:
        with self._lock:
            items = list(self._records.values())
        if category:
            items = [r for r in items if r.category == category]
        return [asdict(r) for r in sorted(items, key=lambda r: r.updated_at, reverse=True)]

    def status(self) -> dict:
        with self._lock:
            return {
                "online": self._online,
                "authorized_categories": sorted(self._authorized_cats),
                "total_records": len(self._records),
                "offline_queued": len(self._offline_queue),
                "conflicts_logged": len(self._conflicts),
            }
