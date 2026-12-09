# -*- coding: utf-8 -*-
"""
Geta 2.0 Intelligence Core:
- IntentRouter (natural language + complexity + ambiguity detection)
- ModelRouter (preserves Auto, Neon, Hydrogen, Argon, Carbon; never sacrifices quality for latency)
- ContextBuilder (sanitized structured context)
- TaskPlanner & ReasoningController (multi-step planning + clarity checks)
- ToolSelectionEngine & ResponseEngine (standardized execution + response envelope)
"""

from dataclasses import dataclass, field
import re
from typing import Any, Callable

from geta_core.logging_setup import AuditLogger
from geta_core.registry import GetaToolRegistry, ToolExecutionResult

# Preserves existing Geta tier routing while adding complexity-aware upgrades (never downgrades!)
TIER_PROFILES: dict[str, dict] = {
    "Auto": {
        "gemini": ["gemini-flash-lite-latest", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-lite"],
        "openrouter": ["google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free", "openrouter/free"],
        "think": False,
        "temp": 0.70,
        "max_tokens": 8192,
    },
    "Neon": {
        "gemini": ["gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"],
        "openrouter": ["google/gemma-4-26b-a4b-it:free", "google/gemma-4-31b-it:free", "openrouter/free"],
        "think": False,
        "temp": 0.65,
        "max_tokens": 8192,
    },
    "Hydrogen": {
        "gemini": ["gemini-3.5-flash", "gemini-3-flash-preview", "gemini-flash-latest"],
        "openrouter": ["nvidia/nemotron-3-ultra-550b-a55b:free", "google/gemma-4-31b-it:free", "openrouter/free"],
        "think": False,
        "temp": 0.45,
        "max_tokens": 32768,
    },
    "Argon": {
        "gemini": ["gemini-3.1-pro-preview", "gemini-pro-latest", "gemini-3-flash-preview", "gemini-3.5-flash"],
        "openrouter": ["nvidia/nemotron-3-ultra-550b-a55b:free", "google/gemma-4-31b-it:free", "openrouter/free"],
        "think": True,
        "temp": 0.55,
        "max_tokens": 32768,
    },
    "Carbon": {
        "gemini": ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-flash-latest"],
        "openrouter": ["google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-super-vl:free", "openrouter/free"],
        "think": False,
        "temp": 0.85,
        "max_tokens": 16384,
    },
}


@dataclass
class IntentClassification:
    intent_type: str  # conversation | coding_debug | deep_reasoning | app_control | dictation | system_action | market_query | vision_screen | creative_media
    complexity: str   # simple | moderate | complex
    language: str     # fa | en
    confidence: float
    requires_tools: bool = False
    is_ambiguous: bool = False
    ambiguity_reason: str = ""
    extracted_entities: dict = field(default_factory=dict)


@dataclass
class ModelSelection:
    tier: str
    gemini_candidates: list[str]
    openrouter_candidates: list[str]
    thinking_enabled: bool
    temperature: float
    max_tokens: int
    reason: str


@dataclass
class PlanStep:
    step_id: int
    description: str
    tool_id: str | None = None
    arguments: dict = field(default_factory=dict)
    requires_confirmation: bool = False


@dataclass
class IntelligenceRequest:
    query: str
    requested_tier: str = "Auto"
    persona: str = "normal"
    mode: str = "chat"  # chat | assist | agent
    user_name: str = "User"
    history: list[dict] = field(default_factory=list)
    system_state: dict = field(default_factory=dict)
    installed_apps: list[str] = field(default_factory=list)
    explicit_approved: bool = False
    execute_tools: bool = False


@dataclass
class IntelligenceResponse:
    reply: str
    intent: IntentClassification
    model_selection: ModelSelection
    context_packet: dict
    plan: list[PlanStep] = field(default_factory=list)
    tool_results: list[ToolExecutionResult] = field(default_factory=list)
    needs_clarification: bool = False
    provider_used: str = "local_planner"


class IntentRouter:
    """Routes bilingual (Persian/English) user queries to structured intents without brittle phrase traps."""

    _CODING_RE = re.compile(
        r"\b(python|javascript|typescript|c\+\+|html|css|sql|bug|debug|traceback|exception|refactor|api|function|class|regex|git|docker)\b"
        r"|(?:کد|برنامه\s*نویسی|دیباگ|خطا|ارور|باگ|اسکریپت|الگوریتم)",
        re.I,
    )
    _REASONING_RE = re.compile(
        r"\b(analyze|compare|architect|strategy|proof|math|derive|multi-step|tradeoff|explain why)\b"
        r"|(?:تحلیل|مقایسه|استدلال|معماری|راهکار|چرا|بررسی\s+کن|جمع\s*بندی)",
        re.I,
    )
    _MARKET_RE = re.compile(
        r"\b(usd|usdt|btc|bitcoin|ethereum|gold|coin|market|price)\b"
        r"|(?:دلار|تتر|طلا|سکه|بیت\s*کوین|اتریوم|ارز|قیمت\s+لحظه|بازار)",
        re.I,
    )
    _VISION_RE = re.compile(
        r"\b(screen|screenshot|window|on my screen|what is this error)\b"
        r"|(?:روی\s+صفحه|اسکرین|پنجره\s+فعال|این\s+خطا\s+چیه)",
        re.I,
    )
    _DICTATION_RE = re.compile(
        r"\b(word|notepad|dictate|type in)\b|(?:تایپ|بنویس|ورد|وورد|نوت\s*پد|نوت‌پد)",
        re.I,
    )
    _OPEN_CLOSE_RE = re.compile(
        r"^(?:please\s+|لطفاً\s+|لطفا\s+)?(?:open|launch|start|close|kill|quit|باز\s*کن|اجرا\s*کن|ببند)\s+(.+)$",
        re.I,
    )
    _SYS_POWER_RE = re.compile(
        r"\b(lock|sleep|shutdown|restart|flush dns|clean temp|ram|cpu|task manager)\b"
        r"|(?:قفل|اسلیپ|خاموش|ریستارت|مصرف\s+رم|پردازنده)",
        re.I,
    )
    _AMBIGUOUS_RE = re.compile(
        r"^(?:do it|fix it|open it|that thing|continue|انجامش\s+بده|بازش\s+کن|درستش\s+کن|همون)$",
        re.I,
    )

    def classify(self, query: str) -> IntentClassification:
        q = (query or "").strip()
        is_fa = bool(re.search(r"[\u0600-\u06FF]", q))
        lang = "fa" if is_fa else "en"

        if not q:
            return IntentClassification("conversation", "simple", lang, 1.0, is_ambiguous=True, ambiguity_reason="Empty request")

        if self._AMBIGUOUS_RE.match(q):
            return IntentClassification(
                "conversation",
                "simple",
                lang,
                0.45,
                is_ambiguous=True,
                ambiguity_reason="Reference is ambiguous without prior target ('it' / 'همون').",
            )

        words = len(q.split())
        m_app = self._OPEN_CLOSE_RE.match(q)
        if m_app:
            target = m_app.group(1).strip()
            cmd = "close" if re.search(r"^(close|kill|quit|ببند)", q, re.I) else "open"
            return IntentClassification(
                "app_control",
                "simple",
                lang,
                0.92,
                requires_tools=True,
                extracted_entities={"action": cmd, "app": target},
            )

        if self._DICTATION_RE.search(q) and any(k in q.lower() for k in ("word", "notepad", "ورد", "وورد", "نوت")):
            return IntentClassification("dictation", "simple", lang, 0.90, requires_tools=True)

        if self._SYS_POWER_RE.search(q) and words <= 9:
            return IntentClassification("system_action", "moderate", lang, 0.85, requires_tools=True)

        if self._VISION_RE.search(q):
            return IntentClassification("vision_screen", "moderate", lang, 0.85, requires_tools=False)

        if self._CODING_RE.search(q):
            comp = "complex" if (words > 18 or "architect" in q.lower() or "معماری" in q or "refactor" in q.lower()) else "moderate"
            return IntentClassification("coding_debug", comp, lang, 0.92)

        if self._REASONING_RE.search(q) or words > 35:
            return IntentClassification("deep_reasoning", "complex", lang, 0.86)

        if self._MARKET_RE.search(q):
            return IntentClassification("market_query", "simple", lang, 0.88)

        comp = "moderate" if words > 16 else "simple"
        return IntentClassification("conversation", comp, lang, 0.80)


class ModelRouter:
    """
    Selects model tier & parameters according to user selection + task complexity.
    Strictly preserves Auto/Neon/Hydrogen/Argon/Carbon and NEVER downgrades complex tasks.
    """

    def select(self, requested_tier: str, intent: IntentClassification, preserve_quality: bool = True) -> ModelSelection:
        tier = requested_tier if requested_tier in TIER_PROFILES else "Auto"
        reason = f"Requested tier '{tier}' for {intent.intent_type} ({intent.complexity})"

        if preserve_quality:
            # Never keep complex coding or deep reasoning trapped on lightweight Neon/Auto
            if intent.intent_type == "coding_debug" and tier in ("Auto", "Neon"):
                tier = "Hydrogen"
                reason = "Upgraded to Hydrogen for coding/debugging accuracy"
            elif intent.intent_type == "deep_reasoning" and intent.complexity == "complex" and tier in ("Auto", "Neon"):
                tier = "Argon"
                reason = "Upgraded to Argon for complex multi-step reasoning"

        prof = TIER_PROFILES[tier]
        return ModelSelection(
            tier=tier,
            gemini_candidates=list(prof["gemini"]),
            openrouter_candidates=list(prof["openrouter"]),
            thinking_enabled=bool(prof["think"]),
            temperature=float(prof["temp"]),
            max_tokens=int(prof["max_tokens"]),
            reason=reason,
        )


class ContextBuilder:
    """Constructs normalized, bounded context packets for intelligence & tool orchestration."""

    def build(self, req: IntelligenceRequest, max_history: int = 16) -> dict:
        hist = [
            {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))[:2000]}
            for m in (req.history or [])[-max_history:]
            if isinstance(m, dict)
        ]
        return {
            "user_name": req.user_name or "User",
            "persona": req.persona or "normal",
            "mode": req.mode or "chat",
            "system_state": dict(req.system_state or {}),
            "installed_apps_count": len(req.installed_apps or []),
            "history": hist,
        }


class ToolSelectionEngine:
    """Maps classified intents & entities to registered GetaToolRegistry tool specs."""

    def __init__(self, registry: GetaToolRegistry):
        self._registry = registry

    def select_for_intent(self, intent: IntentClassification, query: str) -> list[tuple[str, dict, bool]]:
        selected: list[tuple[str, dict, bool]] = []
        if intent.intent_type == "app_control":
            act = intent.extracted_entities.get("action", "open")
            app = intent.extracted_entities.get("app", "").strip()
            if app:
                tid = "desktop.close_app" if act == "close" else "desktop.open_app"
                if self._registry.get(tid):
                    selected.append((tid, {"app": app}, act == "close"))
        elif intent.intent_type == "dictation":
            ql = query.lower()
            tgt = "word" if ("word" in ql or "ورد" in ql or "وورد" in ql) else "notepad"
            if self._registry.get("desktop.dictate"):
                if re.search(r"^(?:توی|در|داخل|تو|write|type)", ql):
                    body = re.sub(r"^.*?(?:بنویس|write|type)\s*[:\s]*", "", query, flags=re.I).strip()
                    selected.append(("desktop.dictate", {"mode": "text", "target": tgt, "text": body or query}, False))
                else:
                    selected.append(("desktop.dictate", {"mode": "connect", "target": tgt}, False))
        elif intent.intent_type == "system_action":
            ql = query.lower()
            if self._registry.get("desktop.quick_action"):
                for kw, ak, sens in (
                    ("lock", "lock", False),
                    ("قفل", "lock", False),
                    ("sleep", "sleep", True),
                    ("اسلیپ", "sleep", True),
                    ("shutdown", "shutdown_now", True),
                    ("خاموش", "shutdown_now", True),
                    ("restart", "restart_now", True),
                    ("ریستارت", "restart_now", True),
                    ("flush dns", "flush_dns", False),
                    ("task manager", "taskmgr", False),
                ):
                    if kw in ql:
                        selected.append(("desktop.quick_action", {"action": ak}, sens))
                        break
        return selected


class TaskPlanner:
    """Creates ordered, inspectable execution plans from intents and selected tools."""

    def build_plan(self, intent: IntentClassification, tool_candidates: list[tuple[str, dict, bool]]) -> list[PlanStep]:
        if intent.is_ambiguous:
            return []
        steps: list[PlanStep] = []
        for idx, (tid, args, req_conf) in enumerate(tool_candidates, start=1):
            steps.append(
                PlanStep(
                    step_id=idx,
                    description=f"Execute {tid}",
                    tool_id=tid,
                    arguments=args,
                    requires_confirmation=req_conf,
                )
            )
        return steps


class ReasoningController:
    """Coordinates clarity checks, safety policies, and optional LLM completion hooks."""

    def evaluate(self, req: IntelligenceRequest, intent: IntentClassification, plan: list[PlanStep]) -> tuple[bool, str]:
        if intent.is_ambiguous:
            msg = (
                "منظورتان دقیق مشخص نیست؛ لطفاً بفرمایید دقیقاً کدام فایل، برنامه یا کار را انجام دهم؟"
                if intent.language == "fa"
                else "Your request is ambiguous. Could you clarify which specific file, app, or task you mean?"
            )
            return True, msg
        if req.mode == "chat" and plan and not req.execute_tools:
            return False, ""
        return False, ""


class ResponseEngine:
    """Formats consistent IntelligenceResponse envelopes across local & cloud providers."""

    def synthesize_offline_reply(
        self,
        intent: IntentClassification,
        plan: list[PlanStep],
        tool_results: list[ToolExecutionResult],
        clarification_msg: str = "",
    ) -> str:
        if clarification_msg:
            return clarification_msg
        if tool_results:
            ok_msgs = []
            err_msgs = []
            for tr in tool_results:
                if tr.status == "success":
                    ok_msgs.append(f"{tr.tool_id}: ok")
                elif tr.status == "denied":
                    err_msgs.append(f"{tr.tool_id}: نیاز به مجوز دارد ({tr.error})" if intent.language == "fa" else f"{tr.tool_id}: authorization required ({tr.error})")
                else:
                    err_msgs.append(f"{tr.tool_id}: {tr.error}")
            return " | ".join(ok_msgs + err_msgs)
        if plan:
            return (
                f"برنامهٔ اجرا با {len(plan)} مرحله آماده شد."
                if intent.language == "fa"
                else f"Execution plan prepared with {len(plan)} step(s)."
            )
        return (
            "درخواست تحلیل و به هستهٔ هوش مصنوعی آمادهٔ ارسال شد."
            if intent.language == "fa"
            else "Request classified and routed for intelligence processing."
        )


class GetaIntelligenceCore:
    """Unified Phase-1 Orchestrator connecting IntentRouter, ModelRouter, Planner, ToolRegistry, and PermissionCenter."""

    def __init__(
        self,
        registry: GetaToolRegistry | None = None,
        llm_provider: Callable[[IntelligenceRequest, ModelSelection, dict], str] | None = None,
        audit_logger: AuditLogger | None = None,
        preserve_quality: bool = True,
    ):
        self.audit = audit_logger or AuditLogger()
        self.registry = registry or GetaToolRegistry(audit_logger=self.audit)
        self.intent_router = IntentRouter()
        self.model_router = ModelRouter()
        self.context_builder = ContextBuilder()
        self.tool_selector = ToolSelectionEngine(self.registry)
        self.planner = TaskPlanner()
        self.reasoning = ReasoningController()
        self.responder = ResponseEngine()
        self._llm_provider = llm_provider
        self._preserve_quality = preserve_quality

    def process(self, req: IntelligenceRequest) -> IntelligenceResponse:
        intent = self.intent_router.classify(req.query)
        model_sel = self.model_router.select(req.requested_tier, intent, preserve_quality=self._preserve_quality)
        ctx = self.context_builder.build(req)
        tool_cands = self.tool_selector.select_for_intent(intent, req.query)
        plan = self.planner.build_plan(intent, tool_cands)

        needs_clarification, clar_msg = self.reasoning.evaluate(req, intent, plan)
        results: list[ToolExecutionResult] = []
        provider_used = "local_planner"

        if not needs_clarification and req.execute_tools and plan:
            for step in plan:
                if step.tool_id:
                    res = self.registry.execute(
                        step.tool_id,
                        step.arguments,
                        explicit_approved=req.explicit_approved,
                    )
                    results.append(res)
            provider_used = "tool_registry"

        if not needs_clarification and not results and self._llm_provider is not None:
            reply = self._llm_provider(req, model_sel, ctx)
            provider_used = f"llm:{model_sel.tier}"
        else:
            reply = self.responder.synthesize_offline_reply(intent, plan, results, clar_msg)

        self.audit.record(
            "intelligence",
            "processed",
            {
                "intent": intent.intent_type,
                "complexity": intent.complexity,
                "tier": model_sel.tier,
                "steps": len(plan),
                "tools_executed": len(results),
                "needs_clarification": needs_clarification,
            },
            ok=True,
        )
        return IntelligenceResponse(
            reply=reply,
            intent=intent,
            model_selection=model_sel,
            context_packet=ctx,
            plan=plan,
            tool_results=results,
            needs_clarification=needs_clarification,
            provider_used=provider_used,
        )
