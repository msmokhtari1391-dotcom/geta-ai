# -*- coding: utf-8 -*-
"""Centralized Geta 2.0 configuration schema & backward-compatible merger."""

import copy

DEFAULT_PERMISSIONS_CONFIG: dict = {
    "files": "ask",
    "applications": "allow",
    "microphone": "ask",
    "camera": "ask",
    "screen_capture": "ask",
    "system_settings": "ask",
    "automation": "ask",
    "remote_devices": "deny",
    "cloud_sync": "ask",
}

DEFAULT_INTELLIGENCE_CONFIG: dict = {
    "default_tier": "Auto",
    "preserve_quality_over_latency": True,
    "allow_tool_execution": True,
    "default_tool_timeout_sec": 15.0,
    "max_history_turns": 16,
}


def build_default_core_config() -> dict:
    """Return fresh deep copy of Geta 2.0 core config blocks."""
    return {
        "permissions": copy.deepcopy(DEFAULT_PERMISSIONS_CONFIG),
        "intelligence": copy.deepcopy(DEFAULT_INTELLIGENCE_CONFIG),
    }


def merge_core_config(existing: dict | None) -> dict:
    """Safely merge Geta 2.0 core config blocks into an existing config dict without clobbering user data."""
    base = dict(existing or {})
    defaults = build_default_core_config()
    for block_key, block_defaults in defaults.items():
        cur = base.get(block_key)
        if not isinstance(cur, dict):
            base[block_key] = copy.deepcopy(block_defaults)
        else:
            merged = copy.deepcopy(block_defaults)
            merged.update(cur)
            base[block_key] = merged
    return base
