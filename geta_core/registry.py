# -*- coding: utf-8 -*-
"""Unified Geta 2.0 Tool Registry with schema validation, permission checks, timeouts, and audit logging."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
import time
from typing import Any, Callable
import uuid

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope

_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


def validate_schema(data: Any, schema: dict | None, label: str = "input") -> tuple[bool, str]:
    """Validate structured tool input or output against a lightweight JSON-Schema subset."""
    if not schema:
        return True, ""
    if not isinstance(data, dict):
        if schema.get("type") and schema.get("type") != "object":
            exp = _TYPE_MAP.get(schema["type"])
            if exp and not isinstance(data, exp):
                return False, f"{label} expected {schema['type']}"
            return True, ""
        return False, f"{label} must be a dict/object"

    req = schema.get("required") or []
    for k in req:
        if k not in data or data[k] is None:
            return False, f"Missing required field in {label}: '{k}'"

    props = schema.get("properties") or {}
    for k, val in data.items():
        if k not in props or val is None:
            continue
        spec = props[k]
        tname = spec.get("type")
        if tname in _TYPE_MAP:
            exp = _TYPE_MAP[tname]
            if tname == "integer" and isinstance(val, bool):
                return False, f"Field '{k}' in {label} must be integer, not bool"
            if not isinstance(val, exp):
                return False, f"Field '{k}' in {label} expected {tname}, got {type(val).__name__}"
        enum_vals = spec.get("enum")
        if enum_vals is not None and val not in enum_vals:
            return False, f"Field '{k}' in {label} must be one of {enum_vals}"
    return True, ""


@dataclass
class ToolSpec:
    tool_id: str
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    required_permissions: list[PermissionScope] = field(default_factory=list)
    is_sensitive: bool = False
    timeout_sec: float = 15.0
    handler: Callable[[dict], Any] | None = None
    enabled: bool = True


@dataclass
class ToolExecutionResult:
    tool_id: str
    status: str  # success | denied | validation_error | timeout | error | not_found
    output: Any = None
    error: str = ""
    duration_ms: float = 0.0
    audit_id: str = ""


class GetaToolRegistry:
    """Central registry for all Geta Desktop, Web, and Intelligence tools."""

    def __init__(self, permission_center: PermissionCenter | None = None, audit_logger: AuditLogger | None = None):
        self._tools: dict[str, ToolSpec] = {}
        self._permissions = permission_center or PermissionCenter()
        self._audit = audit_logger or AuditLogger()
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="geta_tool")

    @property
    def permission_center(self) -> PermissionCenter:
        return self._permissions

    def register(self, spec: ToolSpec) -> None:
        if not spec.tool_id or not spec.name:
            raise ValueError("ToolSpec requires non-empty tool_id and name")
        self._tools[spec.tool_id] = spec

    def unregister(self, tool_id: str) -> bool:
        return self._tools.pop(tool_id, None) is not None

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._tools.get(tool_id)

    def list_tools(self, include_disabled: bool = False) -> list[dict]:
        out = []
        for spec in self._tools.values():
            if not include_disabled and not spec.enabled:
                continue
            out.append({
                "tool_id": spec.tool_id,
                "name": spec.name,
                "description": spec.description,
                "input_schema": spec.input_schema,
                "output_schema": spec.output_schema,
                "required_permissions": [p.value for p in spec.required_permissions],
                "is_sensitive": spec.is_sensitive,
                "timeout_sec": spec.timeout_sec,
                "enabled": spec.enabled,
            })
        return out

    def execute(
        self,
        tool_id: str,
        arguments: dict | None = None,
        explicit_approved: bool = False,
        timeout_override: float | None = None,
    ) -> ToolExecutionResult:
        audit_id = uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        args = dict(arguments or {})

        spec = self._tools.get(tool_id)
        if spec is None or not spec.enabled or spec.handler is None:
            res = ToolExecutionResult(
                tool_id=tool_id,
                status="not_found",
                error=f"Tool '{tool_id}' is not registered or disabled",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                audit_id=audit_id,
            )
            self._audit.record("tool", "not_found", {"audit_id": audit_id, "tool_id": tool_id}, ok=False)
            return res

        # 1) Input Schema Validation
        ok_in, err_in = validate_schema(args, spec.input_schema, label=f"{tool_id}.input")
        if not ok_in:
            res = ToolExecutionResult(
                tool_id=tool_id,
                status="validation_error",
                error=err_in,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                audit_id=audit_id,
            )
            self._audit.record("tool", "validation_error", {"audit_id": audit_id, "tool_id": tool_id, "error": err_in}, ok=False)
            return res

        # 2) Permission Center Enforcement
        for scope in spec.required_permissions:
            dec = self._permissions.authorize(
                scope=scope,
                operation=tool_id,
                reason=spec.description,
                is_sensitive=spec.is_sensitive,
                explicit_approved=explicit_approved,
                context={"arguments": args},
            )
            if not dec.allowed:
                res = ToolExecutionResult(
                    tool_id=tool_id,
                    status="denied",
                    error=dec.reason,
                    duration_ms=(time.perf_counter() - t0) * 1000.0,
                    audit_id=audit_id,
                )
                self._audit.record("tool", "permission_denied", {"audit_id": audit_id, "tool_id": tool_id, "scope": scope.value}, ok=False)
                return res

        # 3) Timeout-guarded Execution
        t_limit = max(0.05, float(timeout_override if timeout_override is not None else spec.timeout_sec))
        fut = self._pool.submit(spec.handler, args)
        try:
            raw_out = fut.result(timeout=t_limit)
        except FutureTimeoutError:
            fut.cancel()
            res = ToolExecutionResult(
                tool_id=tool_id,
                status="timeout",
                error=f"Tool '{tool_id}' exceeded timeout ({t_limit:.2f}s)",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                audit_id=audit_id,
            )
            self._audit.record("tool", "timeout", {"audit_id": audit_id, "tool_id": tool_id, "timeout_sec": t_limit}, ok=False)
            return res
        except Exception as exc:
            res = ToolExecutionResult(
                tool_id=tool_id,
                status="error",
                error=str(exc),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                audit_id=audit_id,
            )
            self._audit.record("tool", "error", {"audit_id": audit_id, "tool_id": tool_id, "error": str(exc)}, ok=False)
            return res

        # 4) Output Schema Validation
        ok_out, err_out = validate_schema(raw_out, spec.output_schema, label=f"{tool_id}.output")
        if not ok_out:
            res = ToolExecutionResult(
                tool_id=tool_id,
                status="error",
                output=raw_out,
                error=f"Output contract mismatch: {err_out}",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                audit_id=audit_id,
            )
            self._audit.record("tool", "output_contract_error", {"audit_id": audit_id, "tool_id": tool_id, "error": err_out}, ok=False)
            return res

        dur = (time.perf_counter() - t0) * 1000.0
        self._audit.record("tool", "success", {"audit_id": audit_id, "tool_id": tool_id, "duration_ms": round(dur, 2)}, ok=True)
        return ToolExecutionResult(
            tool_id=tool_id,
            status="success",
            output=raw_out,
            duration_ms=dur,
            audit_id=audit_id,
        )


def register_builtin_desktop_tools(registry: GetaToolRegistry, action_executor: Callable[[list[dict], bool], list[str]]) -> None:
    """Register standard Geta Desktop tools into GetaToolRegistry using an action executor adapter."""

    def _wrap_single(cmd_name: str, arg_builder: Callable[[dict], dict], allow_dangerous: bool = False):
        def _run(args: dict) -> dict:
            act = {"cmd": cmd_name}
            act.update(arg_builder(args))
            logs = action_executor([act], allow_dangerous)
            ok = bool(logs and any(line.startswith("✓") for line in logs))
            return {"ok": ok, "logs": logs}
        return _run

    std_out = {
        "type": "object",
        "required": ["ok", "logs"],
        "properties": {"ok": {"type": "boolean"}, "logs": {"type": "array"}},
    }

    specs = [
        ToolSpec(
            tool_id="desktop.open_app",
            name="Open Windows Application",
            description="Launch an installed Windows application by English or Persian name.",
            input_schema={"type": "object", "required": ["app"], "properties": {"app": {"type": "string"}}},
            output_schema=std_out,
            required_permissions=[PermissionScope.APPLICATIONS],
            handler=_wrap_single("open_app", lambda a: {"app": a["app"]}),
        ),
        ToolSpec(
            tool_id="desktop.close_app",
            name="Close Windows Application",
            description="Terminate a running Windows application cleanly.",
            input_schema={"type": "object", "required": ["app"], "properties": {"app": {"type": "string"}}},
            output_schema=std_out,
            required_permissions=[PermissionScope.APPLICATIONS],
            is_sensitive=True,
            handler=_wrap_single("close_app", lambda a: {"app": a["app"]}),
        ),
        ToolSpec(
            tool_id="desktop.dictate",
            name="Word / Notepad Dictation",
            description="Connect to or type text directly inside Microsoft Word or Notepad.",
            input_schema={
                "type": "object",
                "required": ["mode"],
                "properties": {
                    "mode": {"type": "string", "enum": ["connect", "text", "disconnect"]},
                    "target": {"type": "string", "enum": ["word", "notepad", "active"]},
                    "text": {"type": "string"},
                },
            },
            output_schema=std_out,
            required_permissions=[PermissionScope.APPLICATIONS, PermissionScope.AUTOMATION],
            handler=lambda a: (
                _wrap_single(
                    "dictate_connect" if a["mode"] == "connect" else ("dictate_disconnect" if a["mode"] == "disconnect" else "dictate_text"),
                    lambda x: {"target": x.get("target", "notepad"), "text": x.get("text", "")},
                )(a)
            ),
        ),
        ToolSpec(
            tool_id="desktop.open_file",
            name="Open Local File",
            description="Open an authorized local document, media file, or project path.",
            input_schema={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}},
            output_schema=std_out,
            required_permissions=[PermissionScope.FILES],
            handler=_wrap_single("open_file", lambda a: {"path": a["path"]}),
        ),
        ToolSpec(
            tool_id="desktop.quick_action",
            name="Windows Power & System Action",
            description="Execute Windows quick power, lock, DNS, temp clean, or system controls.",
            input_schema={"type": "object", "required": ["action"], "properties": {"action": {"type": "string"}}},
            output_schema=std_out,
            required_permissions=[PermissionScope.SYSTEM_SETTINGS],
            is_sensitive=True,
            handler=_wrap_single("quick_action", lambda a: {"action": a["action"]}, allow_dangerous=True),
        ),
        ToolSpec(
            tool_id="desktop.open_url",
            name="Open Web URL",
            description="Open a web URL in the default browser.",
            input_schema={"type": "object", "required": ["url"], "properties": {"url": {"type": "string"}}},
            output_schema=std_out,
            required_permissions=[PermissionScope.APPLICATIONS],
            handler=_wrap_single("open_url", lambda a: {"url": a["url"]}),
        ),
    ]
    for s in specs:
        registry.register(s)
