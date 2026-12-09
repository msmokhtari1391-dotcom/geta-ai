# -*- coding: utf-8 -*-
"""Automated test & evaluation suite for Geta 2.0 Phase 2 (Memory, Agent, Vision, Voice 2.0, Autopilot, Live Context)."""

import os
import sys
import tempfile
import unittest
import numpy as np

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DESKTOP_DIR = os.path.join(ROOT_DIR, "desktop_app")
for p in (ROOT_DIR, DESKTOP_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from geta_core import (
    AgentMode,
    GetaAgentEngine,
    GetaAutopilot,
    GetaIntelligenceCore,
    GetaLiveContext,
    GetaMemoryStore,
    GetaToolRegistry,
    GetaVisionEngine,
    MemoryScope,
    PermissionCenter,
    PermissionScope,
    SpeechBoundaryDetector,
    ToolSpec,
    VoiceEvalSuite,
    VoicePipeline2,
    WakeWordGate,
    WindowContext,
)


class TestGetaMemory(unittest.TestCase):
    def test_scopes_semantic_search_edit_delete_and_secret_guard(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "memory.json")
            perms = PermissionCenter(initial_policies={"cloud_sync": "ask"})
            mem = GetaMemoryStore(store_path=p, permission_center=perms)

            # Secret guard blocks accidental token storage
            with self.assertRaises(ValueError):
                mem.add("my api_key=AIzaSySecretTokenValue1234567890", scope=MemoryScope.PERSONAL)

            e1 = mem.add("پروژه تدوین ویدیوی تبلیغاتی گتا در پریمیر ۲۰۲۵", scope=MemoryScope.PROJECT, project_id="promo", tags=["premiere"], cloud_sync_enabled=True)
            e2 = mem.add("User prefers dark crimson UI and fast concise Persian replies", scope=MemoryScope.PERSONAL, pinned=True)

            # Bilingual semantic search
            hits_fa = mem.search("تدوین پریمیر گتا", scope=MemoryScope.PROJECT, project_id="promo")
            self.assertEqual(len(hits_fa), 1)
            self.assertEqual(hits_fa[0][0].entry_id, e1.entry_id)

            # Edit & summary
            edited = mem.edit(e1.entry_id, content="پروژه تدوین تیزر ۳ دقیقه‌ای گتا در پریمیر")
            self.assertIn("۳ دقیقه‌ای", edited.content)
            self.assertIn("پروژه", mem.summarize_scope(MemoryScope.PROJECT, project_id="promo"))

            # User-controlled cloud sync requires authorization
            with self.assertRaises(PermissionError):
                mem.export_for_cloud_sync(explicit_approved=False)
            exported = mem.export_for_cloud_sync(explicit_approved=True)
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["entry_id"], e1.entry_id)

            # Persistence & Delete
            mem2 = GetaMemoryStore(store_path=p, permission_center=perms)
            self.assertEqual(len(mem2.list_memories()), 2)
            self.assertTrue(mem2.delete(e2.entry_id))
            self.assertEqual(len(mem2.list_memories()), 1)


class TestGetaAgentEngine(unittest.TestCase):
    def test_modes_retries_verification_and_cancel(self):
        perms = PermissionCenter(initial_policies={"applications": "allow"})
        reg = GetaToolRegistry(permission_center=perms)
        attempts = {"n": 0}

        def _flaky_handler(args):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("transient glitch")
            return {"ok": True, "step": args["name"]}

        reg.register(ToolSpec(
            tool_id="test.step",
            name="Test Step",
            description="Test step",
            input_schema={"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
            output_schema={"type": "object", "required": ["ok"]},
            required_permissions=[PermissionScope.APPLICATIONS],
            handler=_flaky_handler,
        ))
        core = GetaIntelligenceCore(registry=reg)
        agent = GetaAgentEngine(core=core, registry=reg)

        # ASSIST mode pauses for approval when tools are involved
        rep_assist = agent.run(
            "run step alpha",
            mode=AgentMode.ASSIST,
            explicit_approved=False,
            explicit_steps=[{"tool_id": "test.step", "arguments": {"name": "alpha"}}],
        )
        self.assertEqual(rep_assist.status, "awaiting_approval")
        self.assertFalse(rep_assist.verified_all)

        # AGENT mode retries transient failure & verifies completion
        rep_agent = agent.run(
            "run multi-step",
            mode=AgentMode.AGENT,
            explicit_approved=True,
            explicit_steps=[{"tool_id": "test.step", "arguments": {"name": "alpha"}, "max_retries": 1}],
        )
        self.assertEqual(rep_agent.status, "completed")
        self.assertTrue(rep_agent.verified_all)
        self.assertEqual(attempts["n"], 2)
        self.assertGreaterEqual(len(agent.history()), 2)


class TestVisionLiveContextAutopilot(unittest.TestCase):
    def test_vision_and_live_context_require_explicit_permission(self):
        perms = PermissionCenter(initial_policies={"screen_capture": "ask"})
        vis = GetaVisionEngine(permission_center=perms)
        lc = GetaLiveContext(permission_center=perms, window_reader=lambda: WindowContext(title="Adobe Premiere Pro 2025"))

        self.assertFalse(lc.is_enabled)
        self.assertFalse(lc.enable(explicit_approved=False))
        self.assertTrue(lc.enable(explicit_approved=True))
        snap = lc.get_snapshot()
        self.assertTrue(snap.enabled)
        self.assertIn("Premiere", snap.active_window.title)
        lc.disable()
        self.assertFalse(lc.get_snapshot().enabled)

        denied = vis.analyze_screen("explain this error", explicit_approved=False)
        self.assertFalse(denied.authorized)

        ok = vis.analyze_screen(
            "Traceback ImportError in main.py",
            explicit_approved=True,
            window_reader=lambda: WindowContext(title="VS Code - main.py"),
        )
        self.assertTrue(ok.authorized)
        self.assertTrue(any("Traceback" in e or "ImportError" in e for e in ok.detected_errors))

    def test_autopilot_file_organization_and_var_integration(self):
        with tempfile.TemporaryDirectory() as td:
            f_img = os.path.join(td, "shot.png")
            f_doc = os.path.join(td, "notes.pdf")
            with open(f_img, "wb") as f:
                f.write(b"pngdata")
            with open(f_doc, "wb") as f:
                f.write(b"pdfdata")

            perms = PermissionCenter(initial_policies={"files": "ask", "automation": "ask"})
            ap = GetaAutopilot(permission_center=perms, var_replay_fn=lambda rid: (True, f"replayed {rid}"))

            plan = ap.plan_organize_files(td)
            self.assertEqual(len(plan.steps), 2)

            # Denied without explicit approval
            denied = ap.execute_plan(plan, explicit_approved=False)
            self.assertEqual(denied.status, "denied")
            self.assertTrue(os.path.isfile(f_img))

            # Verified file moves on explicit approval
            done = ap.execute_plan(plan, explicit_approved=True)
            self.assertEqual(done.status, "completed")
            self.assertTrue(done.verified)
            self.assertTrue(os.path.isfile(os.path.join(td, "Images", "shot.png")))
            self.assertTrue(os.path.isfile(os.path.join(td, "Documents", "notes.pdf")))

            var_plan = ap.plan_var_workflow("var_5", label="Telegram Workflow")
            var_rep = ap.execute_plan(var_plan, explicit_approved=True)
            self.assertTrue(var_rep.verified)


class TestVoice2PipelineAndEval(unittest.TestCase):
    def test_vad_interruption_and_eval_benchmark(self):
        # VAD trimming removes leading/trailing silence accurately
        vad = SpeechBoundaryDetector(rms_threshold=0.02, hangover_frames=2)
        sr = 16000
        sil = np.zeros(3200, dtype=np.float32)
        speech = 0.15 * np.sin(2 * np.pi * 440.0 * np.arange(6400, dtype=np.float32) / sr)
        trimmed, has_voice = vad.trim_silence(np.concatenate([sil, speech, sil]))
        self.assertTrue(has_voice)
        self.assertLess(len(trimmed), len(sil) * 2 + len(speech))

        perms = PermissionCenter(initial_policies={"microphone": "allow", "applications": "allow"})
        reg = GetaToolRegistry(permission_center=perms)
        core = GetaIntelligenceCore(registry=reg, llm_provider=lambda req, ms, ctx: f"OK[{ms.tier}]")
        gate = WakeWordGate(permission_center=perms)
        pipe = VoicePipeline2(core=core, wake_gate=gate, tts_fn=lambda txt: b"RIFF_DUMMY_WAV")

        stop_res = pipe.process_turn(text_override="توقف", execute_tools=False)
        self.assertEqual(stop_res.state, "interrupted")

        report = VoiceEvalSuite().run_benchmark(pipe)
        print(
            f"\n[Voice2 Eval] wake_acc={report.wake_accuracy} false_act={report.false_activation_rate} "
            f"stt_acc={report.stt_accuracy} ttfr={report.avg_ttfr_ms}ms total={report.avg_total_ms}ms "
            f"correct={report.correctness_rate} net_rec={report.network_recovery_ok} mem={report.peak_mem_kb}KB"
        )
        self.assertEqual(report.wake_accuracy, 1.0)
        self.assertEqual(report.false_activation_rate, 0.0)
        self.assertEqual(report.correctness_rate, 1.0)
        self.assertTrue(report.network_recovery_ok)

    def test_desktop_phase2_runtime_factory(self):
        import jarvis_actions as ja
        rt = ja.get_phase2_runtime()
        for key in ("permissions", "registry", "core", "memory", "agent", "vision", "live_context", "autopilot", "voice2"):
            self.assertIn(key, rt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
