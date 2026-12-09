# -*- coding: utf-8 -*-
"""Comprehensive QA, Security, Extension Sandbox, Recovery, and Release Suite (Phase 4)."""

import hashlib
import json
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
    CrashReporter,
    DiagnosticsRunner,
    ExtensionRegistry,
    ExtensionValidator,
    PermissionCenter,
    SecurityAuditor,
    UpdateManager,
    VersionManager,
    is_safe_subpath,
    protect_local_secret,
    unprotect_local_secret,
)


class TestGetaExtensionsAndSandbox(unittest.TestCase):
    def test_sample_extension_install_execute_and_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            audit = AuditLogger(os.path.join(td, "audit.jsonl"))
            perms = PermissionCenter(audit_logger=audit)
            reg = ExtensionRegistry(os.path.join(td, "exts"), permission_center=perms, audit_logger=audit)
            sample_dir = os.path.join(ROOT_DIR, "examples", "sample_extension")
            ok, msg, man = reg.install(sample_dir)
            self.assertTrue(ok, msg)
            self.assertEqual(man.ext_id, "com.geta.text_metrics")

            res = reg.execute("com.geta.text_metrics", {"text": "Geta 2.0 Developer Platform\nLine 2"})
            self.assertTrue(res["ok"])
            self.assertEqual(res["output"]["words"], 6)
            self.assertEqual(res["output"]["lines"], 2)

            self.assertTrue(reg.uninstall("com.geta.text_metrics"))
            self.assertEqual(len(reg.list_extensions()), 0)
            audit.close()

    def test_extension_compatibility_permissions_and_sandbox_escape_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            # Incompatible core version rejected
            ok_v, msg_v, _ = ExtensionValidator.validate_manifest({
                "ext_id": "com.test.future",
                "name": "Future",
                "version": "1.0.0",
                "min_core_version": "9.9.0",
            })
            self.assertFalse(ok_v)
            self.assertIn(">=", msg_v)

            # Malicious plugin attempting __import__('os') inside sandbox MUST fail
            bad_src = os.path.join(td, "evil_src")
            os.makedirs(bad_src)
            with open(os.path.join(bad_src, "manifest.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "ext_id": "com.test.evil_sandbox",
                    "name": "Evil Sandbox Test",
                    "version": "1.0.0",
                    "min_core_version": "2.0.0",
                    "declared_permissions": ["files"],
                }, f)
            with open(os.path.join(bad_src, "plugin.py"), "w", encoding="utf-8") as f:
                f.write("def run(p):\n    return __import__('os').getcwd()\n")

            audit = AuditLogger(os.path.join(td, "audit.jsonl"))
            perms = PermissionCenter(initial_policies={"files": "ask"}, audit_logger=audit)
            reg = ExtensionRegistry(os.path.join(td, "exts"), permission_center=perms, audit_logger=audit)
            ok, _, _ = reg.install(bad_src)
            self.assertTrue(ok)

            # Blocked first by PermissionCenter (files=ask, explicit_approved=False)
            denied = reg.execute("com.test.evil_sandbox", {}, explicit_approved=False)
            self.assertEqual(denied["status"], "denied")

            # Even if permission granted, sandbox blocks __import__
            blocked = reg.execute("com.test.evil_sandbox", {}, explicit_approved=True)
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["status"], "error")
            audit.close()


class TestSecurityAndReleaseInfra(unittest.TestCase):
    def test_dpapi_vault_traversal_and_security_audit(self):
        secret = "geta_super_secret_session_12345"
        enc = protect_local_secret(secret)
        self.assertNotEqual(enc, secret)
        self.assertEqual(unprotect_local_secret(enc), secret)

        self.assertTrue(is_safe_subpath(r"d:\Geta", r"d:\Geta\geta_core\security.py"))
        self.assertFalse(is_safe_subpath(r"d:\Geta\data", r"d:\Geta\.env"))

        perms = PermissionCenter()
        rep = SecurityAuditor().run_audit(perms)
        self.assertTrue(rep["secure"], rep["findings"])

    def test_update_sha256_rollback_crash_reporter_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as td:
            app_dir = os.path.join(td, "app")
            bk_dir = os.path.join(td, "backups")
            stage_dir = os.path.join(td, "stage")
            os.makedirs(app_dir)
            os.makedirs(stage_dir)

            target_f = os.path.join(app_dir, "module.txt")
            with open(target_f, "wb") as f:
                f.write(b"v2.0.0-stable")

            new_src = os.path.join(stage_dir, "module.txt")
            with open(new_src, "wb") as f:
                f.write(b"v2.0.1-updated")
            good_hash = hashlib.sha256(b"v2.0.1-updated").hexdigest()

            um = UpdateManager(app_dir, bk_dir)
            self.assertTrue(VersionManager.is_newer("2.0.1", "2.0.0"))

            # Tampered hash triggers automatic rollback preserving original file
            bad_res = um.apply_staged_update({"module.txt": (new_src, "0" * 64)}, "2.0.1")
            self.assertFalse(bad_res["ok"])
            self.assertTrue(bad_res["rolled_back"])
            with open(target_f, "rb") as f:
                self.assertEqual(f.read(), b"v2.0.0-stable")

            # Valid hash applies update cleanly and manual rollback restores v2.0.0
            ok_res = um.apply_staged_update({"module.txt": (new_src, good_hash)}, "2.0.1")
            self.assertTrue(ok_res["ok"])
            with open(target_f, "rb") as f:
                self.assertEqual(f.read(), b"v2.0.1-updated")
            self.assertTrue(um.rollback(ok_res["backup_dir"]))
            with open(target_f, "rb") as f:
                self.assertEqual(f.read(), b"v2.0.0-stable")

            # Opt-in crash reporter scrubs secrets & respects consent=False
            cr_no = CrashReporter(os.path.join(td, "crashes"), user_consent=False)
            self.assertIsNone(cr_no.report("Error with AIzaSySecret1234567890"))
            cr_yes = CrashReporter(os.path.join(td, "crashes"), user_consent=True)
            cpath = cr_yes.report("Failure token=Bearer abcdefgh12345 key=AIzaSySecret1234567890")
            self.assertIsNotNone(cpath)
            with open(cpath, "r", encoding="utf-8") as f:
                txt = f.read()
            self.assertNotIn("AIzaSySecret", txt)
            self.assertIn("[REDACTED]", txt)

            diag = DiagnosticsRunner().collect(PermissionCenter().get_all_policies())
            self.assertEqual(diag["core_version"], "2.0.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
