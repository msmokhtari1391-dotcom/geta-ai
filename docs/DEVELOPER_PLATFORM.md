# Geta 2.0 Developer Platform

## 1. Architecture Overview
Geta 2.0 exposes a modular, permission-governed core (`geta_core`) shared across Desktop, Web, and Mobile:
- **Geta Intelligence (`geta_core.intelligence`)**: `IntentRouter`, `ModelRouter`, `TaskPlanner`, `GetaIntelligenceCore`.
- **Geta Tool Registry (`geta_core.registry`)**: Standardized tool schemas (`ToolSpec`), timeout isolation, and audit logging.
- **Geta Permission Center (`geta_core.permissions`)**: Explicit 9-scope authorization (`files`, `applications`, `microphone`, `camera`, `screen_capture`, `system_settings`, `automation`, `remote_devices`, `cloud_sync`).
- **Geta Extensions (`geta_core.extensions`)**: Sandboxed third-party plugin runtime.

---

## 2. Extension Manifest Schema (`manifest.json`)
```json
{
  "ext_id": "com.example.wordcounter",
  "name": "Text Metrics Tool",
  "version": "1.0.0",
  "min_core_version": "2.0.0",
  "entry_file": "plugin.py",
  "handler_name": "run",
  "declared_permissions": [],
  "timeout_sec": 5.0,
  "description": "Counts words and characters in provided input."
}
```

### Compatibility & Validation Rules
1. `ext_id`: lowercase alphanumeric, `.`, `_`, `-` (3–64 chars).
2. `version` and `min_core_version`: strict `MAJOR.MINOR.PATCH` semantic versioning (`parse_semver`).
3. `declared_permissions`: must only contain valid `PermissionScope` values (`files`, `applications`, `microphone`, `camera`, `screen_capture`, `system_settings`, `automation`, `remote_devices`, `cloud_sync`).
4. Extensions cannot access unrestricted OS builtins (`open`, `eval`, `exec`, `__import__`) inside the sandbox (`_SAFE_BUILTINS`).

---

## 3. Tool Development Guide
Custom tools register with `GetaToolRegistry.register(ToolSpec(...))`:
- Provide strict `input_schema` and `output_schema`.
- Declare exact `required_permissions` and set `is_sensitive=True` for destructive or privacy-sensitive operations.
- Handle errors cleanly by raising descriptive exceptions or returning structured dicts matching `output_schema`.

---

## 4. Validating & Running the Example Extension
See `examples/sample_extension/`:
```python
from geta_core import ExtensionRegistry, PermissionCenter

perms = PermissionCenter()
reg = ExtensionRegistry("path/to/ext_store", permission_center=perms)
ok, msg, manifest = reg.install("examples/sample_extension")
res = reg.execute("com.geta.text_metrics", {"text": "Geta 2.0 Developer Platform"})
```
