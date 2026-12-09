# -*- coding: utf-8 -*-
"""
Geta 2.0 Autopilot:
- High-level task automation with explicit plan presentation, PermissionCenter gating,
  real file-organization / VAR Replay integration, interruption support, and result verification.
"""

from dataclasses import dataclass, field
import os
import shutil
import threading
import time
import uuid
from typing import Callable

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope

_EXT_CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"},
    "Videos": {".mp4", ".mov", ".mkv", ".avi", ".webm"},
    "Documents": {".pdf", ".docx", ".doc", ".txt", ".md", ".xlsx", ".pptx", ".csv"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".iss", ".ps1"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
}


@dataclass
class AutopilotStep:
    step_id: int
    action: str  # move_file | var_replay
    description: str
    source: str = ""
    destination: str = ""
    status: str = "pending"  # pending | completed | failed | cancelled
    verified: bool = False
    error: str = ""


@dataclass
class AutopilotPlan:
    plan_id: str
    goal: str
    target_dir: str = ""
    steps: list[AutopilotStep] = field(default_factory=list)
    required_scopes: list[PermissionScope] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)


@dataclass
class AutopilotReport:
    plan_id: str
    status: str  # completed | denied | cancelled | partial | failed
    summary: str
    steps_completed: int = 0
    steps_total: int = 0
    verified: bool = False
    error: str = ""


class GetaAutopilot:
    """Safe, interruptible, permission-gated workflow automation & VAR Replay bridge."""

    def __init__(
        self,
        permission_center: PermissionCenter | None = None,
        var_replay_fn: Callable[[str], tuple[bool, str]] | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._permissions = permission_center or PermissionCenter()
        self._var_replay_fn = var_replay_fn
        self._audit = audit_logger or AuditLogger()
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self._audit.record("autopilot", "cancelled", {}, ok=True)

    def plan_organize_files(self, folder_path: str, selected_files: list[str] | None = None) -> AutopilotPlan:
        """Build an explicit, inspectable file organization plan without modifying disk yet."""
        steps: list[AutopilotStep] = []
        if selected_files:
            candidates = [f for f in selected_files if os.path.isfile(f)]
        elif folder_path and os.path.isdir(folder_path):
            candidates = [
                os.path.join(folder_path, name)
                for name in sorted(os.listdir(folder_path))
                if os.path.isfile(os.path.join(folder_path, name))
            ]
        else:
            candidates = []

        for idx, src in enumerate(candidates, start=1):
            base_dir = folder_path or os.path.dirname(src)
            ext = os.path.splitext(src)[1].lower()
            cat = "Other"
            for cname, exts in _EXT_CATEGORIES.items():
                if ext in exts:
                    cat = cname
                    break
            dst = os.path.join(base_dir, cat, os.path.basename(src))
            steps.append(
                AutopilotStep(
                    step_id=idx,
                    action="move_file",
                    description=f"Move {os.path.basename(src)} -> {cat}/",
                    source=src,
                    destination=dst,
                )
            )
        return AutopilotPlan(
            plan_id=uuid.uuid4().hex[:12],
            goal=f"Organize {len(steps)} file(s) by category",
            target_dir=folder_path,
            steps=steps,
            required_scopes=[PermissionScope.FILES, PermissionScope.AUTOMATION],
        )

    def plan_var_workflow(self, recording_id: str, label: str = "") -> AutopilotPlan:
        """Build an explicit plan delegating exact GUI macro replay to VAR Replay."""
        step = AutopilotStep(
            step_id=1,
            action="var_replay",
            description=f"Replay VAR workflow '{label or recording_id}'",
            source=recording_id,
        )
        return AutopilotPlan(
            plan_id=uuid.uuid4().hex[:12],
            goal=step.description,
            steps=[step],
            required_scopes=[PermissionScope.AUTOMATION],
        )

    def execute_plan(self, plan: AutopilotPlan, explicit_approved: bool = False) -> AutopilotReport:
        self._cancel_event.clear()

        for scope in plan.required_scopes:
            dec = self._permissions.authorize(
                scope=scope,
                operation=f"autopilot:{plan.plan_id}",
                reason=plan.goal,
                is_sensitive=True,
                explicit_approved=explicit_approved,
            )
            if not dec.allowed:
                self._audit.record("autopilot", "denied", {"plan_id": plan.plan_id, "scope": scope.value}, ok=False)
                return AutopilotReport(
                    plan_id=plan.plan_id,
                    status="denied",
                    summary="Autopilot blocked pending explicit authorization.",
                    steps_total=len(plan.steps),
                    error=dec.reason,
                )

        completed = 0
        for st in plan.steps:
            if self._cancel_event.is_set():
                st.status = "cancelled"
                return AutopilotReport(
                    plan_id=plan.plan_id,
                    status="cancelled",
                    summary=f"Autopilot cancelled after {completed}/{len(plan.steps)} step(s).",
                    steps_completed=completed,
                    steps_total=len(plan.steps),
                    verified=False,
                )
            try:
                if st.action == "move_file":
                    os.makedirs(os.path.dirname(st.destination), exist_ok=True)
                    shutil.move(st.source, st.destination)
                    # Verify real filesystem outcome before marking verified
                    if os.path.isfile(st.destination) and not os.path.exists(st.source):
                        st.status = "completed"
                        st.verified = True
                        completed += 1
                    else:
                        st.status = "failed"
                        st.error = "File verification failed after move"
                elif st.action == "var_replay":
                    if not self._var_replay_fn:
                        st.status = "failed"
                        st.error = "VAR Replay engine not attached"
                    else:
                        ok, msg = self._var_replay_fn(st.source)
                        if ok:
                            st.status = "completed"
                            st.verified = True
                            completed += 1
                        else:
                            st.status = "failed"
                            st.error = msg
            except Exception as exc:
                st.status = "failed"
                st.error = str(exc)

        all_ok = (completed == len(plan.steps)) and all(s.verified for s in plan.steps)
        status = "completed" if all_ok else ("partial" if completed > 0 else "failed")
        self._audit.record("autopilot", status, {"plan_id": plan.plan_id, "completed": completed, "total": len(plan.steps)}, ok=all_ok)
        return AutopilotReport(
            plan_id=plan.plan_id,
            status=status,
            summary=f"Autopilot {status}: {completed}/{len(plan.steps)} verified.",
            steps_completed=completed,
            steps_total=len(plan.steps),
            verified=all_ok,
        )
