# -*- coding: utf-8 -*-
"""Automated test suite for Geta 2.0 Phase 3 (Sync, Unified Identity, Desktop 2.0, Web 2.0 & Mobile)."""

import os
import sys
import tempfile
import unittest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DESKTOP_DIR = os.path.join(ROOT_DIR, "desktop_app")
for p in (ROOT_DIR, DESKTOP_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from geta_core import (
    AuditLogger,
    GetaDesktop2Hub,
    GetaIdentityManager,
    GetaMemoryStore,
    GetaSyncEngine,
    GetaToolRegistry,
    GetaWebV2Backend,
    PermissionCenter,
    PermissionScope,
    ToolSpec,
)


class TestUnifiedIdentityAndSync(unittest.TestCase):
    def test_device_pairing_independent_permissions_and_revocation(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = GetaIdentityManager(os.path.join(td, "id.json"))
            mgr.ensure_identity("u1", email="u1@geta.ai", display_name="Sadra", plan="ultra")
            code = mgr.create_pairing_code("u1")
            sess = mgr.pair_device(code, "Pixel 9", platform="mobile")
            self.assertIsNotNone(sess)
            # Paired device MUST NOT automatically have remote control
            self.assertFalse(mgr.can_control_device("u1", sess.device_id))

            # Explicit grant enables, revocation revokes cleanly
            self.assertTrue(mgr.set_device_remote_permission("u1", sess.device_id, True))
            self.assertTrue(mgr.can_control_device("u1", sess.device_id))
            self.assertTrue(mgr.revoke_device_session("u1", sess.device_id))
            self.assertFalse(mgr.can_control_device("u1", sess.device_id))

    def test_sync_offline_queue_conflicts_and_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            perms = PermissionCenter(initial_policies={"cloud_sync": "ask"})
            sync = GetaSyncEngine(os.path.join(td, "sync.json"), permission_center=perms)

            # Unauthorized category blocked
            ok, msg = sync.push_record("r0", "selected_files", {"file": "a.txt"}, explicit_approved=True)
            self.assertFalse(ok)
            self.assertIn("not authorized", msg)

            # PermissionCenter enforced
            ok_deny, _ = sync.push_record("r1", "memory", {"k": "v"}, explicit_approved=False)
            self.assertFalse(ok_deny)

            # Offline queue + reconnect flush
            sync.set_online(False)
            ok_q, msg_q = sync.push_record("r1", "memory", {"k": "offline_v1"}, version=1, explicit_approved=True)
            self.assertTrue(ok_q)
            self.assertEqual(msg_q, "queued_offline")
            self.assertEqual(sync.status()["offline_queued"], 1)

            flushed = sync.reconnect_and_flush(explicit_approved=True)
            self.assertEqual(flushed["flushed"], 1)
            self.assertEqual(flushed["total_records"], 1)

            # Conflict resolution
            sync.push_record("r1", "memory", {"k": "v2"}, version=2, explicit_approved=True, updated_at=2000.0)
            ok_c, msg_c = sync.push_record("r1", "memory", {"k": "stale"}, version=1, explicit_approved=True, updated_at=1000.0)
            self.assertTrue(ok_c)
            self.assertEqual(msg_c, "conflict_kept_existing")
            self.assertGreaterEqual(sync.status()["conflicts_logged"], 1)


class TestDesktop2AndEcosystem(unittest.TestCase):
    def test_desktop2_hub_and_studio_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            sample_file = os.path.join(td, "promo_draft.txt")
            with open(sample_file, "w", encoding="utf-8") as f:
                f.write("geta promo")

            perms = PermissionCenter(initial_policies={"files": "ask", "applications": "allow"})
            audit = AuditLogger(os.path.join(td, "audit.jsonl"))
            reg = GetaToolRegistry(permission_center=perms, audit_logger=audit)
            reg.register(ToolSpec("desktop.open_app", "Open App", "Launch app", {}, {}, [PermissionScope.APPLICATIONS], handler=lambda a: {"ok": True}))
            mem = GetaMemoryStore(os.path.join(td, "mem.json"), permission_center=perms, audit_logger=audit)
            mem.add("Geta Studio dark red glass theme", scope="personal")

            hub = GetaDesktop2Hub(td, perms, reg, mem, audit, apps_fn=lambda: ["Adobe Premiere Pro 2025", "Telegram"])
            hub.clipboard.capture("https://github.com/msmokhtari1391-dotcom/geta-ai")
            self.assertEqual(len(hub.clipboard.search("geta-ai")), 1)

            spot = hub.spotlight.search("Open")
            self.assertTrue(any(r["kind"] == "tool" for r in spot))

            # File search requires permission
            self.assertFalse(hub.file_search.search(td, "promo", explicit_approved=False)["ok"])
            ok_fs = hub.file_search.search(td, "promo", explicit_approved=True)
            self.assertTrue(ok_fs["ok"])
            self.assertEqual(len(ok_fs["results"]), 1)

            self.assertGreaterEqual(len(hub.spaces.list_spaces()), 3)
            self.assertIn("voices", hub.audio_studio.list_devices())

    def test_web_v2_backend_and_mobile_pwa_assets(self):
        self.assertTrue(os.path.isfile(os.path.join(ROOT_DIR, "public", "v2.html")))
        self.assertTrue(os.path.isfile(os.path.join(ROOT_DIR, "mobile", "index.html")))
        self.assertTrue(os.path.isfile(os.path.join(ROOT_DIR, "mobile", "manifest.json")))

        with tempfile.TemporaryDirectory() as td:
            be = GetaWebV2Backend(td)
            code, st = be.handle_get("/api/v2/status", "u_test", "u@test.com", "Sadra", "ultra")
            self.assertEqual(code, 200)
            self.assertEqual(st["version"], "2.0.0")

            code_m, res_m = be.handle_post("/api/v2/memory", {"action": "add", "content": "Mobile sync test", "scope": "personal"}, "u_test")
            self.assertEqual(code_m, 200)
            self.assertTrue(res_m["ok"])

            code_p, res_p = be.handle_post("/api/v2/devices", {"action": "create_pairing_code"}, "u_test")
            self.assertEqual(code_p, 200)
            pair_code = res_p["pairing_code"]

            code_pair, res_pair = be.handle_post("/api/v2/devices", {"action": "pair", "code": pair_code, "device_name": "Android", "platform": "mobile"}, "u_test")
            self.assertEqual(code_pair, 200)
            self.assertFalse(res_pair["device"]["allow_remote_control"])
            be.audit.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
