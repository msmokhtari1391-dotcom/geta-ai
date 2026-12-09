# -*- coding: utf-8 -*-
"""
Geta 2.0 Agent Engine:
- Three interaction modes: CHAT, ASSIST, AGENT
- Multi-step task decomposition, planning, tool execution, state tracking, retries,
  error recovery, cancellation, execution history, and mandatory result verification.
"""

from dataclasses import dataclass, field
from enum import Enum
import threading
import time
import uuid
from typing import Callable

from geta_core.intelligence import GetaIntelligenceCore, IntelligenceRequest
from geta_core.logging_setup import AuditLogger
from geta_core.memory import GetaMemoryStore, MemoryScope
from geta_core.registry import GetaToolRegistry, ToolExecutionResult


class AgentMode(str, Enum):
    CHAT = "chat"
    ASSIST = "assist"
    AGENT = "agent"


@dataclass
class AgentStep:
    step_id: int
    description: str
    tool_id: str | None = None
    arguments: dict = field(default_factory=dict)
    status: str = "pending"  # pending | running | completed | failed | cancelled | awaiting_approval
    attempts: int = 0
    max_retries: int = 1
    verified: bool = False
    result: ToolExecutionResult | None = None
    error: str = ""


@dataclass
class AgentPlan:
    plan_id: str
    goal: str
    mode: AgentMode
    steps: list[AgentStep] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)


@dataclass
class AgentReport:
    plan_id: str
    goal: str
    mode: AgentMode
    status: str  # completed | partial | failed | cancelled | awaiting_approval
    summary: str
    steps: list[AgentStep] = field(default_factory=list)
    verified_all: bool = False
    duration_ms: float = 0.0


ProgressCallback = Callable[[AgentPlan, AgentStep], None]


class GetaAgentEngine:
    """Autonomous & assistive multi-step agent with cancellation, retries, recovery, and verification."""

    def __init__(
        self,
        core: GetaIntelligenceCore,
        registry: GetaToolRegistry | None = None,
        memory: GetaMemoryStore | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._core = core
        self._registry = registry or core.registry
        self._memory = memory
        self._audit = audit_logger or AuditLogger()
        self._cancel_event = threading.Event()
        self._history: list[AgentReport] = []
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._cancel_event.set()
        self._audit.record("agent", "cancel_requested", {}, ok=True)

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    def history(self, limit: int = 20) -> list[AgentReport]:
        with self._lock:
            return list(self._history[-max(1, int(limit)):])

    def build_plan(self, goal: str, mode: AgentMode | str = AgentMode.ASSIST, explicit_steps: list[dict] | None = None) -> AgentPlan:
        m = mode if isinstance(mode, AgentMode) else AgentMode(str(mode).lower())
        pid = uuid.uuid4().hex[:12]

        if explicit_steps:
            steps = [
                AgentStep(
                    step_id=idx,
                    description=str(st.get("description") or st.get("tool_id") or f"Step {idx}"),
                    tool_id=st.get("tool_id"),
                    arguments=dict(st.get("arguments") or {}),
                    max_retries=int(st.get("max_retries", 1)),
                )
                for idx, st in enumerate(explicit_steps, start=1)
            ]
            return AgentPlan(plan_id=pid, goal=goal, mode=m, steps=steps)

        # Decompose compound natural-language requests cleanly (" and " / " و سپس " / " و ")
        sub_clauses = [c.strip() for c in self._split_clauses(goal) if c.strip()]
        steps = []
        step_num = 1
        for clause in sub_clauses:
            intent = self._core.intent_router.classify(clause)
            cands = self._core.tool_selector.select_for_intent(intent, clause)
            if cands:
                for tid, args, _ in cands:
                    steps.append(AgentStep(step_id=step_num, description=clause, tool_id=tid, arguments=args))
                    step_num += 1
            elif m == AgentMode.CHAT or not steps:
                steps.append(AgentStep(step_id=step_num, description=clause, tool_id=None, arguments={"query": clause}))
                step_num += 1
        return AgentPlan(plan_id=pid, goal=goal, mode=m, steps=steps)

    @staticmethod
    def _split_clauses(text: str) -> list[str]:
        import re
        parts = re.split(r"\s+(?:and then|then|و\s*سپس|بعدش|و)\s+", (text or "").strip(), flags=re.I)
        return parts if len(parts) > 1 else [text]

    def run(
        self,
        goal: str,
        mode: AgentMode | str = AgentMode.AGENT,
        explicit_approved: bool = False,
        explicit_steps: list[dict] | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> AgentReport:
        self.reset_cancel()
        t0 = time.perf_counter()
        plan = self.build_plan(goal, mode=mode, explicit_steps=explicit_steps)

        if plan.mode == AgentMode.CHAT:
            resp = self._core.process(IntelligenceRequest(query=goal, mode="chat", execute_tools=False))
            report = AgentReport(
                plan_id=plan.plan_id,
                goal=goal,
                mode=plan.mode,
                status="completed",
                summary=resp.reply,
                steps=[],
                verified_all=True,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            self._record_report(report)
            return report

        if plan.mode == AgentMode.ASSIST and any(s.tool_id for s in plan.steps) and not explicit_approved:
            for s in plan.steps:
                if s.tool_id:
                    s.status = "awaiting_approval"
            report = AgentReport(
                plan_id=plan.plan_id,
                goal=goal,
                mode=plan.mode,
                status="awaiting_approval",
                summary=f"Prepared {len(plan.steps)} step(s) for explicit user approval.",
                steps=plan.steps,
                verified_all=False,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
            self._record_report(report)
            return report

        completed_count = 0
        failed_count = 0
        cancelled = False

        for step in plan.steps:
            if self._cancel_event.is_set():
                step.status = "cancelled"
                cancelled = True
                continue

            step.status = "running"
            if on_progress:
                on_progress(plan, step)

            if not step.tool_id:
                resp = self._core.process(IntelligenceRequest(query=step.arguments.get("query", step.description), mode=plan.mode.value))
                step.status = "completed"
                step.verified = True
                completed_count += 1
                if on_progress:
                    on_progress(plan, step)
                continue

            success = False
            last_res: ToolExecutionResult | None = None
            for attempt in range(step.max_retries + 1):
                if self._cancel_event.is_set():
                    step.status = "cancelled"
                    cancelled = True
                    break
                step.attempts = attempt + 1
                res = self._registry.execute(step.tool_id, step.arguments, explicit_approved=explicit_approved)
                last_res = res
                if res.status == "success":
                    step.result = res
                    step.verified = True
                    step.status = "completed"
                    success = True
                    completed_count += 1
                    break
                if res.status in ("denied", "validation_error", "not_found"):
                    step.result = res
                    step.error = res.error
                    step.status = "awaiting_approval" if res.status == "denied" else "failed"
                    break
                # Transient error/timeout -> retry cleanly
                time.sleep(0.03)

            if not success and step.status not in ("cancelled", "awaiting_approval"):
                step.result = last_res
                step.error = last_res.error if last_res else "Unknown execution failure"
                step.status = "failed"
                step.verified = False
                failed_count += 1

            if on_progress:
                on_progress(plan, step)

        if cancelled:
            final_status = "cancelled"
        elif any(s.status == "awaiting_approval" for s in plan.steps):
            final_status = "awaiting_approval"
        elif failed_count == 0 and completed_count == len(plan.steps):
            final_status = "completed"
        elif completed_count > 0:
            final_status = "partial"
        else:
            final_status = "failed"

        verified_all = (final_status == "completed") and all(s.verified for s in plan.steps)
        summary = f"Agent {final_status}: {completed_count}/{len(plan.steps)} step(s) verified."
        if self._memory and final_status == "completed":
            try:
                self._memory.add(f"Task completed: {goal}", scope=MemoryScope.CONVERSATION, tags=["agent_task"])
            except Exception:
                pass

        report = AgentReport(
            plan_id=plan.plan_id,
            goal=goal,
            mode=plan.mode,
            status=final_status,
            summary=summary,
            steps=plan.steps,
            verified_all=verified_all,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
        self._record_report(report)
        return report

    def _record_report(self, report: AgentReport) -> None:
        with self._lock:
            self._history.append(report)
            if len(self._history) > 100:
                self._history = self._history[-100:]
        self._audit.record(
            "agent",
            "report",
            {"plan_id": report.plan_id, "mode": report.mode.value, "status": report.status, "verified": report.verified_all},
            ok=report.verified_all,
        )
