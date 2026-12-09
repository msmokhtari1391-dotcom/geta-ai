# -*- coding: utf-8 -*-
"""
Modular Geta 2.0 Web & Mobile Companion HTTP API Router (/api/v2/*, /mobile, /v2).
Preserves existing main.py routes untouched while providing unified identity, cross-device sync,
persistent memory, and agent orchestration across Web and Mobile.
"""

from dataclasses import asdict
import os
import re

from geta_core.agent import AgentMode, GetaAgentEngine
from geta_core.intelligence import GetaIntelligenceCore
from geta_core.logging_setup import AuditLogger
from geta_core.memory import GetaMemoryStore, MemoryScope
from geta_core.permissions import PermissionCenter
from geta_core.registry import GetaToolRegistry
from geta_core.sync import GetaIdentityManager, GetaSyncEngine


class GetaWebV2Backend:
    """Shared backend container for /api/v2/* endpoints."""

    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.audit = AuditLogger(os.path.join(data_dir, "v2_audit.jsonl"))
        self.permissions = PermissionCenter(store_path=os.path.join(data_dir, "v2_permissions.json"), audit_logger=self.audit)
        self.registry = GetaToolRegistry(permission_center=self.permissions, audit_logger=self.audit)
        self.memory = GetaMemoryStore(store_path=os.path.join(data_dir, "v2_memory.json"), permission_center=self.permissions, audit_logger=self.audit)
        self.core = GetaIntelligenceCore(registry=self.registry, audit_logger=self.audit)
        self.agent = GetaAgentEngine(core=self.core, registry=self.registry, memory=self.memory, audit_logger=self.audit)
        self.identity = GetaIdentityManager(store_path=os.path.join(data_dir, "v2_identity.json"), audit_logger=self.audit)
        self.sync = GetaSyncEngine(store_path=os.path.join(data_dir, "v2_sync.json"), permission_center=self.permissions, audit_logger=self.audit)

    def handle_get(self, path: str, user_id: str, user_email: str = "", user_name: str = "Guest", plan: str = "free") -> tuple[int, dict] | None:
        self.identity.ensure_identity(user_id, email=user_email, display_name=user_name, plan=plan)

        if path == "/api/v2/status":
            return 200, {
                "ok": True,
                "version": "2.0.0",
                "user": {"user_id": user_id, "display_name": user_name, "plan": plan},
                "sync": self.sync.status(),
                "devices_count": len(self.identity.list_devices(user_id)),
                "memories_count": len(self.memory.list_memories()),
                "tools_count": len(self.registry.list_tools()),
            }

        if path == "/api/v2/memory":
            items = [asdict(e) for e in self.memory.list_memories()]
            return 200, {"ok": True, "items": items}

        if path == "/api/v2/sync":
            return 200, {"ok": True, "status": self.sync.status(), "records": self.sync.pull()}

        if path == "/api/v2/devices":
            return 200, {"ok": True, "devices": self.identity.list_devices(user_id)}

        return None

    def handle_post(self, path: str, body: dict, user_id: str, user_email: str = "", user_name: str = "Guest", plan: str = "free") -> tuple[int, dict] | None:
        self.identity.ensure_identity(user_id, email=user_email, display_name=user_name, plan=plan)

        if path == "/api/v2/agent/run":
            q = (body.get("query") or "").strip()
            if not q:
                return 400, {"ok": False, "error": "Empty query"}
            mode_str = str(body.get("mode") or "chat").lower()
            if mode_str not in ("chat", "assist", "agent"):
                mode_str = "chat"
            report = self.agent.run(
                goal=q,
                mode=AgentMode(mode_str),
                explicit_approved=bool(body.get("explicit_approved", False)),
            )
            return 200, {
                "ok": True,
                "plan_id": report.plan_id,
                "mode": report.mode.value,
                "status": report.status,
                "summary": report.summary,
                "reply": report.summary,
                "verified_all": report.verified_all,
                "steps": [
                    {"step_id": s.step_id, "description": s.description, "tool_id": s.tool_id, "status": s.status, "verified": s.verified}
                    for s in report.steps
                ],
            }

        if path == "/api/v2/memory":
            act = (body.get("action") or "add").lower()
            if act == "add":
                try:
                    e = self.memory.add(
                        content=str(body.get("content") or ""),
                        scope=MemoryScope(str(body.get("scope") or "personal").lower()),
                        project_id=str(body.get("project_id") or ""),
                        cloud_sync_enabled=bool(body.get("cloud_sync_enabled", False)),
                    )
                    return 200, {"ok": True, "entry": asdict(e)}
                except ValueError as exc:
                    return 400, {"ok": False, "error": str(exc)}
            if act == "delete":
                ok = self.memory.delete(str(body.get("entry_id") or ""))
                return 200, {"ok": ok}
            if act == "search":
                hits = self.memory.search(str(body.get("query") or ""))
                return 200, {"ok": True, "items": [{"score": s, **asdict(e)} for e, s in hits]}
            return 400, {"ok": False, "error": "Unknown memory action"}

        if path == "/api/v2/devices":
            act = (body.get("action") or "").lower()
            if act == "create_pairing_code":
                code = self.identity.create_pairing_code(user_id)
                return 200, {"ok": True, "pairing_code": code}
            if act == "pair":
                sess = self.identity.pair_device(
                    str(body.get("code") or ""),
                    str(body.get("device_name") or "Device"),
                    str(body.get("platform") or "mobile"),
                )
                if not sess:
                    return 400, {"ok": False, "error": "Invalid or expired pairing code"}
                return 200, {"ok": True, "device": asdict(sess)}
            if act == "revoke":
                ok = self.identity.revoke_device_session(user_id, str(body.get("device_id") or ""))
                return 200, {"ok": ok}
            if act == "set_remote_permission":
                ok = self.identity.set_device_remote_permission(
                    user_id,
                    str(body.get("device_id") or ""),
                    bool(body.get("allow_remote_control", False)),
                )
                return 200, {"ok": ok}
            return 400, {"ok": False, "error": "Unknown devices action"}

        if path == "/api/v2/sync":
            act = (body.get("action") or "push").lower()
            if act == "flush":
                res = self.sync.reconnect_and_flush(explicit_approved=bool(body.get("explicit_approved", False)))
                return 200, {"ok": True, **res}
            ok, msg = self.sync.push_record(
                record_id=str(body.get("record_id") or "rec_default"),
                category=str(body.get("category") or "preferences"),
                payload=dict(body.get("payload") or {}),
                version=int(body.get("version", 1)),
                source_device=str(body.get("source_device") or "web"),
                explicit_approved=bool(body.get("explicit_approved", False)),
            )
            return (200 if ok else 403), {"ok": ok, "message": msg}

        return None
