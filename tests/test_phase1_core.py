# -*- coding: utf-8 -*-
"""Automated test suite for Geta 2.0 Phase 1 (Intelligence Core, Tool Registry, Permission Center, Adapters)."""

import os
import sys
import tempfile
import time
import unittest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DESKTOP_DIR = os.path.join(ROOT_DIR, "desktop_app")
for p in (ROOT_DIR, DESKTOP_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from geta_core import (
    AuditLogger,
    GetaIntelligenceCore,
    GetaToolRegistry,
    IntelligenceRequest,
    IntentRouter,
    ModelRouter,
    PermissionCenter,
    PermissionLevel,
    PermissionScope,
    ToolSpec,
    merge_core_config,
)


class TestPermissionCenter(unittest.TestCase):
    def test_all_nine_scopes_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            store = os.path.join(td, "permissions.json")
            audit = AuditLogger(os.path.join(td, "audit.jsonl"))
            pc = PermissionCenter(store_path=store, audit_logger=audit)

            self.assertEqual(len(pc.get_all_policies()), 9)
            for scope in PermissionScope:
                self.assertIn(scope.value, pc.get_all_policies())

            # Default remote_devices policy is DENY
            dec = pc.authorize(PermissionScope.REMOTE_DEVICES, "pair_phone")
            self.assertFalse(dec.allowed)
            self.assertEqual(dec.level, PermissionLevel.DENY)

            # Sensitive operation under ASK requires explicit authorization
            dec_sens = pc.authorize(PermissionScope.FILES, "delete_file", is_sensitive=True)
            self.assertFalse(dec_sens.allowed)

            # Explicit approval works & updates audit log
            dec_ok = pc.authorize(PermissionScope.FILES, "delete_file", is_sensitive=True, explicit_approved=True)
            self.assertTrue(dec_ok.allowed)
            self.assertTrue(dec_ok.explicit_auth_used)

            # Policy update persists across reload
            pc.set_policy(PermissionScope.MICROPHONE, PermissionLevel.ALLOW, persist=True)
            pc2 = PermissionCenter(store_path=store, audit_logger=audit)
            self.assertEqual(pc2.get_policy(PermissionScope.MICROPHONE), PermissionLevel.ALLOW)
            self.assertGreaterEqual(len(audit.recent()), 4)

    def test_interactive_authorizer_and_session_grants(self):
        prompts = []
        def _ask(scope, op, reason, ctx):
            prompts.append((scope.value, op))
            return op == "safe_op"

        pc = PermissionCenter(authorizer=_ask)
        self.assertTrue(pc.authorize(PermissionScope.AUTOMATION, "safe_op", is_sensitive=True).allowed)
        self.assertFalse(pc.authorize(PermissionScope.AUTOMATION, "risky_op", is_sensitive=True).allowed)
        self.assertEqual(len(prompts), 2)

        pc.grant_session(PermissionScope.CAMERA, "preview")
        pc.set_authorizer(None)
        self.assertTrue(pc.authorize(PermissionScope.CAMERA, "preview", is_sensitive=False).allowed)
        pc.revoke_session(PermissionScope.CAMERA)
        self.assertFalse(pc.authorize(PermissionScope.CAMERA, "preview", is_sensitive=False).allowed)


class TestToolRegistry(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.audit = AuditLogger(os.path.join(self.td.name, "audit.jsonl"))
        self.perms = PermissionCenter(
            initial_policies={"applications": "allow", "files": "deny"},
            audit_logger=self.audit,
        )
        self.reg = GetaToolRegistry(permission_center=self.perms, audit_logger=self.audit)

    def tearDown(self):
        self.audit.close()
        self.td.cleanup()

    def test_schema_validation_and_execution(self):
        self.reg.register(
            ToolSpec(
                tool_id="test.echo",
                name="Echo",
                description="Echo text",
                input_schema={"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}},
                output_schema={"type": "object", "required": ["echoed"], "properties": {"echoed": {"type": "string"}}},
                required_permissions=[PermissionScope.APPLICATIONS],
                handler=lambda a: {"echoed": a["text"].upper()},
            )
        )
        bad = self.reg.execute("test.echo", {"text": 123})
        self.assertEqual(bad.status, "validation_error")

        ok = self.reg.execute("test.echo", {"text": "geta"})
        self.assertEqual(ok.status, "success")
        self.assertEqual(ok.output["echoed"], "GETA")

    def test_permission_denial_and_timeout(self):
        self.reg.register(
            ToolSpec(
                tool_id="test.read_file",
                name="Read File",
                description="Read file",
                input_schema={"type": "object", "required": ["path"], "properties": {"path": {"type": "string"}}},
                output_schema={},
                required_permissions=[PermissionScope.FILES],
                handler=lambda a: {"ok": True},
            )
        )
        denied = self.reg.execute("test.read_file", {"path": "x.txt"}, explicit_approved=True)
        self.assertEqual(denied.status, "denied")

        self.reg.register(
            ToolSpec(
                tool_id="test.slow",
                name="Slow Tool",
                description="Sleeps past timeout",
                input_schema={},
                output_schema={},
                timeout_sec=0.1,
                handler=lambda a: (time.sleep(0.4), {"ok": True})[1],
            )
        )
        timed_out = self.reg.execute("test.slow", {})
        self.assertEqual(timed_out.status, "timeout")


class TestIntelligenceCore(unittest.TestCase):
    def test_intent_and_model_quality_preservation(self):
        ir = IntentRouter()
        mr = ModelRouter()

        c_intent = ir.classify("Please debug this Python traceback and refactor the API class architecture")
        self.assertEqual(c_intent.intent_type, "coding_debug")
        # Even if user had Neon selected, complex coding upgrades to Hydrogen (never downgrades!)
        m_sel = mr.select("Neon", c_intent, preserve_quality=True)
        self.assertEqual(m_sel.tier, "Hydrogen")

        r_intent = ir.classify("لطفاً معماری این سیستم را تحلیل کن و یک راهکار چندمرحله‌ای ارائه بده")
        self.assertEqual(r_intent.intent_type, "deep_reasoning")
        self.assertEqual(r_intent.complexity, "complex")
        r_sel = mr.select("Auto", r_intent, preserve_quality=True)
        self.assertEqual(r_sel.tier, "Argon")
        self.assertTrue(r_sel.thinking_enabled)

        amb = ir.classify("انجامش بده")
        self.assertTrue(amb.is_ambiguous)

    def test_orchestrator_end_to_end_and_clarification(self):
        perms = PermissionCenter(initial_policies={"applications": "allow"})
        reg = GetaToolRegistry(permission_center=perms)
        reg.register(
            ToolSpec(
                tool_id="desktop.open_app",
                name="Open App",
                description="Open app",
                input_schema={"type": "object", "required": ["app"], "properties": {"app": {"type": "string"}}},
                output_schema={"type": "object", "required": ["ok"]},
                required_permissions=[PermissionScope.APPLICATIONS],
                handler=lambda a: {"ok": True, "app": a["app"]},
            )
        )
        core = GetaIntelligenceCore(
            registry=reg,
            llm_provider=lambda req, ms, ctx: f"LLM[{ms.tier}]: {req.query}",
        )

        # Ambiguous request asks clarification instead of guessing
        r_amb = core.process(IntelligenceRequest(query="do it", execute_tools=True))
        self.assertTrue(r_amb.needs_clarification)
        self.assertEqual(len(r_amb.tool_results), 0)

        # Tool request executes cleanly through Registry
        r_tool = core.process(IntelligenceRequest(query="open telegram", mode="assist", execute_tools=True))
        self.assertFalse(r_tool.needs_clarification)
        self.assertEqual(len(r_tool.tool_results), 1)
        self.assertEqual(r_tool.tool_results[0].status, "success")
        self.assertEqual(r_tool.tool_results[0].output["app"], "telegram")

        # Reasoning request preserves model quality via LLM hook
        r_llm = core.process(IntelligenceRequest(query="Refactor this Python module cleanly", requested_tier="Neon"))
        self.assertIn("LLM[Hydrogen]", r_llm.reply)


class TestExistingDesktopIntegration(unittest.TestCase):
    def test_desktop_config_and_runtime_adapter(self):
        import config as desktop_cfg
        import jarvis_actions as ja

        d = desktop_cfg.default_config()
        self.assertIn("permissions", d)
        self.assertIn("intelligence", d)
        self.assertEqual(len(d["permissions"]), 9)

        # Deep merge preserves existing user values
        merged = merge_core_config({"permissions": {"files": "allow"}, "custom_user_key": 42})
        self.assertEqual(merged["permissions"]["files"], "allow")
        self.assertEqual(merged["custom_user_key"], 42)
        self.assertIn("remote_devices", merged["permissions"])

        perms, reg, core = ja.get_core_runtime()
        self.assertIsNotNone(reg.get("desktop.open_app"))
        self.assertIsNotNone(reg.get("desktop.dictate"))
        self.assertIsNotNone(reg.get("desktop.quick_action"))
        self.assertIsInstance(core, GetaIntelligenceCore)


if __name__ == "__main__":
    unittest.main(verbosity=2)
