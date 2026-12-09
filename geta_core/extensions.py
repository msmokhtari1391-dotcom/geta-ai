# -*- coding: utf-8 -*-
"""
Geta 2.0 Controlled Extension & Plugin Architecture:
- ExtensionManifest, ExtensionValidator, ExtensionRegistry
- Permission declarations enforced via PermissionCenter
- Version compatibility checking
- Sandboxed execution restricting dangerous builtins/imports & enforcing timeouts.
"""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import asdict, dataclass, field
import json
import os
import re
import shutil
import time

from geta_core.logging_setup import AuditLogger
from geta_core.permissions import PermissionCenter, PermissionScope

CORE_VERSION = "2.0.0"
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def parse_semver(ver: str) -> tuple[int, int, int]:
    clean = (ver or "0.0.0").split("-", 1)[0].strip()
    if not _SEMVER_RE.match(clean):
        raise ValueError(f"Invalid semantic version: '{ver}'")
    a, b, c = clean.split(".")
    return int(a), int(b), int(c)


@dataclass
class ExtensionManifest:
    ext_id: str
    name: str
    version: str
    min_core_version: str = "2.0.0"
    entry_file: str = "plugin.py"
    handler_name: str = "run"
    declared_permissions: list[str] = field(default_factory=list)
    description: str = ""
    timeout_sec: float = 5.0
    enabled: bool = True


class ExtensionValidator:
    """Validates plugin manifests, semver compatibility, and declared permission scopes."""

    _SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")

    @classmethod
    def validate_manifest(cls, data: dict, ext_dir: str | None = None, core_version: str = CORE_VERSION) -> tuple[bool, str, ExtensionManifest | None]:
        if not isinstance(data, dict):
            return False, "Manifest must be a JSON object", None
        ext_id = str(data.get("ext_id") or "").strip()
        name = str(data.get("name") or "").strip()
        version = str(data.get("version") or "").strip()
        min_core = str(data.get("min_core_version") or "2.0.0").strip()
        entry_file = str(data.get("entry_file") or "plugin.py").strip()
        handler_name = str(data.get("handler_name") or "run").strip()
        perms = data.get("declared_permissions") or []

        if not cls._SAFE_ID_RE.match(ext_id):
            return False, f"Invalid ext_id '{ext_id}'", None
        if not name:
            return False, "Missing extension name", None
        try:
            parse_semver(version)
            min_t = parse_semver(min_core)
            cur_t = parse_semver(core_version)
        except ValueError as exc:
            return False, str(exc), None
        if cur_t < min_t:
            return False, f"Extension requires core >= {min_core}, current is {core_version}", None

        valid_scopes = {s.value for s in PermissionScope}
        if not isinstance(perms, list):
            return False, "declared_permissions must be a list", None
        for p in perms:
            if p not in valid_scopes:
                return False, f"Unknown permission scope '{p}'", None

        if ext_dir:
            ep = os.path.abspath(os.path.join(ext_dir, entry_file))
            if not ep.startswith(os.path.abspath(ext_dir) + os.sep) or not os.path.isfile(ep):
                return False, f"Entry file '{entry_file}' not found cleanly inside extension directory", None

        manifest = ExtensionManifest(
            ext_id=ext_id,
            name=name,
            version=version,
            min_core_version=min_core,
            entry_file=entry_file,
            handler_name=handler_name,
            declared_permissions=list(perms),
            description=str(data.get("description") or ""),
            timeout_sec=float(data.get("timeout_sec", 5.0)),
            enabled=bool(data.get("enabled", True)),
        )
        return True, "valid", manifest


# Restricted builtins for sandboxed plugin execution (blocks eval, exec, open, __import__, compile)
_SAFE_BUILTINS = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
}


class ExtensionRegistry:
    """Installs, manages, validates, and executes extensions in a permission-checked sandbox."""

    def __init__(
        self,
        extensions_dir: str,
        permission_center: PermissionCenter | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self._dir = os.path.abspath(extensions_dir)
        os.makedirs(self._dir, exist_ok=True)
        self._permissions = permission_center or PermissionCenter()
        self._audit = audit_logger or AuditLogger()
        self._installed: dict[str, tuple[ExtensionManifest, str]] = {}
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="geta_ext")
        self._scan_installed()

    def _scan_installed(self) -> None:
        self._installed.clear()
        if not os.path.isdir(self._dir):
            return
        for name in sorted(os.listdir(self._dir)):
            sub = os.path.join(self._dir, name)
            mpath = os.path.join(sub, "manifest.json")
            if os.path.isdir(sub) and os.path.isfile(mpath):
                try:
                    raw = json.load(open(mpath, "r", encoding="utf-8"))
                    ok, _, man = ExtensionValidator.validate_manifest(raw, ext_dir=sub)
                    if ok and man:
                        self._installed[man.ext_id] = (man, sub)
                except Exception:
                    pass

    def install(self, source_dir: str) -> tuple[bool, str, ExtensionManifest | None]:
        mpath = os.path.join(source_dir, "manifest.json")
        if not os.path.isfile(mpath):
            return False, "manifest.json not found", None
        try:
            with open(mpath, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception as exc:
            return False, f"Invalid manifest JSON: {exc}", None

        ok, msg, man = ExtensionValidator.validate_manifest(raw, ext_dir=source_dir)
        if not ok or not man:
            self._audit.record("extension", "install_rejected", {"reason": msg}, ok=False)
            return False, msg, None

        dest = os.path.join(self._dir, man.ext_id)
        if os.path.exists(dest):
            shutil.rmtree(dest)
        shutil.copytree(source_dir, dest)
        self._installed[man.ext_id] = (man, dest)
        self._audit.record("extension", "installed", {"ext_id": man.ext_id, "version": man.version}, ok=True)
        return True, "installed", man

    def uninstall(self, ext_id: str) -> bool:
        item = self._installed.pop(ext_id, None)
        if not item:
            return False
        _, path = item
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        self._audit.record("extension", "uninstalled", {"ext_id": ext_id}, ok=True)
        return True

    def list_extensions(self) -> list[dict]:
        return [asdict(man) for man, _ in self._installed.values()]

    def execute(self, ext_id: str, payload: dict | None = None, explicit_approved: bool = False) -> dict:
        item = self._installed.get(ext_id)
        if not item:
            return {"ok": False, "status": "not_found", "error": f"Extension '{ext_id}' not installed"}
        man, ext_dir = item
        if not man.enabled:
            return {"ok": False, "status": "disabled", "error": f"Extension '{ext_id}' is disabled"}

        # Enforce every declared permission scope via PermissionCenter
        for sc in man.declared_permissions:
            dec = self._permissions.authorize(
                scope=sc,
                operation=f"extension:{ext_id}",
                reason=f"Run extension '{man.name}'",
                is_sensitive=True,
                explicit_approved=explicit_approved,
            )
            if not dec.allowed:
                return {"ok": False, "status": "denied", "error": dec.reason}

        entry_path = os.path.join(ext_dir, man.entry_file)
        try:
            with open(entry_path, "r", encoding="utf-8") as f:
                src = f.read()
        except Exception as exc:
            return {"ok": False, "status": "error", "error": str(exc)}

        def _sandbox_run():
            sandbox_globals = {"__builtins__": dict(_SAFE_BUILTINS)}
            code_obj = compile(src, entry_path, "exec")
            exec(code_obj, sandbox_globals, sandbox_globals)
            fn = sandbox_globals.get(man.handler_name)
            if not callable(fn):
                raise RuntimeError(f"Handler '{man.handler_name}' not callable")
            return fn(dict(payload or {}))

        fut = self._pool.submit(_sandbox_run)
        try:
            res = fut.result(timeout=max(0.1, man.timeout_sec))
            self._audit.record("extension", "executed", {"ext_id": ext_id}, ok=True)
            return {"ok": True, "status": "success", "output": res}
        except FutureTimeoutError:
            fut.cancel()
            return {"ok": False, "status": "timeout", "error": f"Extension '{ext_id}' timed out"}
        except Exception as exc:
            self._audit.record("extension", "sandbox_error", {"ext_id": ext_id, "error": str(exc)}, ok=False)
            return {"ok": False, "status": "error", "error": str(exc)}
