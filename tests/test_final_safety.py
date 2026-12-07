"""Phase 0.10.2 regression tests using only synthetic configurations."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_hotfix_rollback import Base, FIXTURES, txn, v

import build_handoff
import contextkeeper
import model_switch

ROOT = FIXTURES.parents[1]
EXTERNAL_CONFIG = b'# change from external config writer\n'
EXTERNAL_CATALOG = b'{"models": [], "comment": "external writer"}\n'


class FinalVaultSafetyTests(Base):
    def test_r2_p0_01_external_edit_after_rollback_write_survives(self):
        self.config.write_bytes(b"# before rollback\n")
        real = txn.atomic_write

        def write(path, data):
            real(path, data)
            if path == self.config:
                path.write_bytes(EXTERNAL_CONFIG)

        with mock.patch.object(txn, "atomic_write", side_effect=write):
            with self.assertRaisesRegex(RuntimeError, "partial"):
                v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), EXTERNAL_CONFIG)

    def test_r2_p0_02_both_external_edits_after_catalog_creation_survive(self):
        self.catalog.unlink()
        real = v._write_atomic

        def write(path, data):
            real(path, data)
            if path == self.catalog:
                self.catalog.write_bytes(EXTERNAL_CATALOG)
                self.config.write_bytes(EXTERNAL_CONFIG)

        with mock.patch.object(v, "_write_atomic", side_effect=write):
            with self.assertRaisesRegex(RuntimeError, "partial"):
                v.apply_repair(self.home)
        self.assertEqual(self.config.read_bytes(), EXTERNAL_CONFIG)
        self.assertEqual(self.catalog.read_bytes(), EXTERNAL_CATALOG)

    def test_prior_p0_catalog_cleanup_preserves_external_config(self):
        self.catalog.unlink()
        real = v._write_atomic

        def write(path, data):
            real(path, data)
            if path == self.catalog:
                self.config.write_bytes(EXTERNAL_CONFIG)

        with mock.patch.object(v, "_write_atomic", side_effect=write):
            with self.assertRaisesRegex(RuntimeError, "concurrent"):
                v.apply_repair(self.home)
        self.assertEqual(self.config.read_bytes(), EXTERNAL_CONFIG)
        self.assertFalse(self.catalog.exists())

    def test_r2_p0_03_manifest_cannot_alias_protected_or_arbitrary_files(self):
        auth = self.home / "auth.json"
        auth.write_bytes(b"synthetic credential sentinel")
        before = self.config.read_bytes()
        manifest_path = self.backup / "manifest.json"
        original = json.loads(manifest_path.read_bytes())
        fake = (self.backup / self.catalog.name).read_bytes()
        for name in ("auth.json", "AUTH.JSON", "config.toml", "manifest.json",
                     "other.json", "./" + self.catalog.name, "x/../" + self.catalog.name,
                     self.catalog.name.upper(), self.catalog.name + ":stream",
                     self.catalog.name + ".", str(self.catalog)):
            with self.subTest(name=name):
                manifest = dict(original, catalog={"name": name, "sha256": txn.sha_bytes(fake),
                                                  "size": len(fake)})
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaises(ValueError):
                    v.rollback(self.home, self.backup)
                self.assertEqual(v.find_lkg(self.home), [])
                self.assertEqual(auth.read_bytes(), b"synthetic credential sentinel")
                self.assertEqual(self.config.read_bytes(), before)

    def test_r2_p0_03_backup_config_reference_must_match_manifest(self):
        manifest_path = self.backup / "manifest.json"
        source = self.backup / "config.toml"
        payload = source.read_bytes().replace(self.catalog.name.encode(), b"auth.json")
        source.write_bytes(payload)
        manifest = json.loads(manifest_path.read_bytes())
        manifest.update(configSha256=txn.sha_bytes(payload), configSize=len(payload))
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        self.assertEqual(v.find_lkg(self.home), [])
        self.config.write_bytes(payload)
        with self.assertRaises(ValueError):
            v.create_lkg(self.home)

    def test_r2_p0_03_hardlink_cannot_alias_catalog_to_protected_file(self):
        auth = self.home / "auth.json"
        auth.write_bytes(b"synthetic protected bytes")
        self.catalog.unlink()
        try:
            os.link(auth, self.catalog)
        except (NotImplementedError, OSError):
            self.skipTest("filesystem does not allow hard links")
        for action in (lambda: v.rollback(self.home, self.backup),
                       lambda: v.create_lkg(self.home),
                       lambda: v.apply_repair(self.home)):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(auth.read_bytes(), b"synthetic protected bytes")

    def test_r2_p0_03_rejects_linked_backup_directory(self):
        rotated = self.backup.with_name("private-test-target")
        self.backup.rename(rotated)
        try:
            self.backup.symlink_to(rotated, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("filesystem does not allow symlinks")
            command = [os.environ["COMSPEC"], "/d", "/c", "mklink", "/J",
                       str(self.backup), str(rotated)]
            proc = subprocess.run(command, capture_output=True)
            if proc.returncode:
                self.skipTest("filesystem does not allow junctions")
            self.addCleanup(os.rmdir, self.backup)
        with self.assertRaisesRegex(ValueError, "links and reparse points"):
            v.rollback(self.home, self.backup)
        self.assertEqual(v.find_lkg(self.home), [])

    def test_r2_p0_03_restore_uses_exact_prevalidated_payload(self):
        self.config.write_bytes(b"# before rollback\n")
        source = self.backup / "config.toml"
        original = source.read_bytes()
        read = v._read_backup_payload

        def swap_source(directory, name, digest, size):
            payload = read(directory, name, digest, size)
            if directory == self.backup and name == "config.toml":
                source.write_bytes(EXTERNAL_CONFIG)
            return payload

        with mock.patch.object(v, "_read_backup_payload", side_effect=swap_source):
            self.assertTrue(v.rollback(self.home, self.backup)["ok"])
        self.assertEqual(self.config.read_bytes(), original)

    def test_r2_p0_04_external_write_after_snapshot_is_preserved(self):
        real = v._snapshot
        old_catalog = self.catalog.read_bytes() + b"\n"
        self.catalog.write_bytes(old_catalog)

        def snapshot(*args):
            result = real(*args)
            self.config.write_bytes(EXTERNAL_CONFIG)
            return result

        with mock.patch.object(v, "_snapshot", side_effect=snapshot):
            with self.assertRaisesRegex(RuntimeError, "concurrent"):
                v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), EXTERNAL_CONFIG)
        self.assertEqual(self.catalog.read_bytes(), old_catalog)

    def test_r2_p0_04_target_rechecked_between_catalog_and_config_writes(self):
        self.config.write_bytes(b"# before rollback\n")
        old_catalog = self.catalog.read_bytes() + b"\n"
        self.catalog.write_bytes(old_catalog)
        real = txn.atomic_write

        def write(path, data):
            real(path, data)
            if path == self.catalog:
                self.config.write_bytes(EXTERNAL_CONFIG)

        with mock.patch.object(txn, "atomic_write", side_effect=write):
            with self.assertRaisesRegex(RuntimeError, "concurrent"):
                v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), EXTERNAL_CONFIG)
        self.assertEqual(self.catalog.read_bytes(), old_catalog)

    def test_repair_does_not_read_or_modify_protected_old_catalog_reference(self):
        auth = self.home / "auth.json"
        auth.write_bytes(b"synthetic protected bytes")
        self.config.write_bytes(self.config.read_bytes().replace(self.catalog.name.encode(), b"auth.json"))
        self.assertTrue(v.apply_repair(self.home)["ok"])
        self.assertEqual(auth.read_bytes(), b"synthetic protected bytes")
        self.assertEqual(v.catalog_reference(self.config.read_bytes()), self.catalog.name)

    def test_permission_denied_on_second_replace_recovers_only_catalog(self):
        before_catalog = self.catalog.read_bytes() + b"\n"
        self.catalog.write_bytes(before_catalog)
        self.config.write_bytes(b"# current config\n")
        real = txn.atomic_write

        def write(path, data):
            if path == self.config:
                raise PermissionError("synthetic write permission denied")
            real(path, data)

        with mock.patch.object(txn, "atomic_write", side_effect=write):
            with self.assertRaises(PermissionError):
                v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), b"# current config\n")
        self.assertEqual(self.catalog.read_bytes(), before_catalog)

    def test_tampered_safety_snapshot_blocks_automated_recovery(self):
        before = self.config.read_bytes()
        self.config.write_bytes(before.replace(b'remote_compaction = "unsupported"',
                                               b'remote_compaction = "v2"'))
        real = v._write_atomic

        def write(path, payload):
            real(path, payload)
            if path == self.config:
                snapshot = next(v.lkg_root(self.home).glob("fault_state-*"))
                (snapshot / "config.toml").write_bytes(EXTERNAL_CONFIG)

        with mock.patch.object(v, "_write_atomic", side_effect=write):
            with self.assertRaisesRegex(RuntimeError, "snapshot failed integrity"):
                v.apply_repair(self.home, simulate_postcheck_failure=True)
        self.assertNotEqual(self.config.read_bytes(), EXTERNAL_CONFIG)


class AuthorizationTests(Base):
    def test_absolute_catalog_role_restores_exact_config_and_rejects_aliases(self):
        original = self.config.read_bytes()
        quoted = json.dumps(self.catalog.as_posix()).encode()
        absolute = original.replace(b'"magpie-desktop-models.json"', quoted)
        self.config.write_bytes(absolute)
        result = v.create_lkg(self.home)
        self.config.write_bytes(original)
        v.rollback(self.home, Path(result["path"]))
        self.assertEqual(self.config.read_bytes(), absolute)
        self.assertTrue(v.diagnose(self.home)["catalog"]["model_match"])
        for path in (self.home / "auth.json", self.tmp / self.catalog.name,
                     str(self.home) + "/child/../" + self.catalog.name):
            with self.subTest(path=path):
                self.config.write_bytes(original.replace(b'"magpie-desktop-models.json"',
                                                         json.dumps(str(path)).encode()))
                with self.assertRaises(ValueError):
                    v.create_lkg(self.home)

    def test_switch_preview_and_unapproved_cli_never_run_a_probe_or_write(self):
        argv = ["--home", str(self.home), "--target", "gpt"]
        before = self.config.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
             mock.patch.object(model_switch, "probe_route") as probe:
            self.assertEqual(model_switch.main(argv), 0)
            for args in (["--apply"], ["--probe"], ["--probe", "--yes"]):
                with self.assertRaises(SystemExit) as exc:
                    model_switch.main(argv + args)
                self.assertEqual(exc.exception.code, 2)
        probe.assert_not_called()
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.home / "model-switch-ledger.jsonl").exists())

    def test_report_output_cannot_overwrite_config_or_existing_report(self):
        config = self.config.read_bytes()
        with self.assertRaises(ValueError):
            v.write_report(self.config, self.home, "report")
        report = self.tmp / "report.json"
        report.write_text("existing", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            v.write_report(report, self.home, "report")
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(report.read_text(encoding="utf-8"), "existing")

    def test_contextkeeper_never_runs_saved_command_without_opt_in(self):
        project = self.tmp / "project"
        project.mkdir()
        contextkeeper.init(project, "synthetic goal", ["preserve fixture"], test_command="exit 9")
        with mock.patch.object(contextkeeper, "run_tests") as execute:
            self.assertFalse(contextkeeper.verify(project)["ok"])
            self.assertFalse(contextkeeper.resume(project)["ok"])
            self.assertTrue(contextkeeper.verify(project, require_tests=False,
                                                  run_project_tests=True)["ok"])
            self.assertEqual(contextkeeper.checkpoint(project, "stage")["status"], "FAILED")
        execute.assert_not_called()

    def test_handoff_cli_refuses_existing_output_without_reading_session(self):
        output = self.tmp / "handoff"
        output.mkdir()
        sentinel = output / "SESSION_HANDOFF.md"
        sentinel.write_text("existing output", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()), \
             mock.patch.object(build_handoff, "find_rollouts") as lookup:
            with self.assertRaises(SystemExit):
                build_handoff.main(["--session", "synthetic", "--out", str(output)])
        lookup.assert_not_called()
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing output")


WINDOWS_PS = Path(os.environ.get("SystemRoot", "")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


@unittest.skipUnless(os.name == "nt" and WINDOWS_PS.is_file(), "requires Windows PowerShell 5.1")
class PowerShellSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="safety-powershell-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "isolated-home"
        self.home.mkdir()
        self.config = self.home / "config.toml"
        cfg = (FIXTURES / "config.toml").read_bytes()
        self.config.write_bytes(cfg.replace(b'remote_compaction = "unsupported"',
                                            b'remote_compaction = "v2"'))
        shutil.copyfile(FIXTURES / txn.CATALOG_NAME, self.home / txn.CATALOG_NAME)
        self.counter = self.root / "doctor-count"
        fake = self.root / "doctor.py"
        fake.write_text(
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "assert sys.argv[1:] == ['doctor', '--json']\n"
            "p = Path(os.environ['TEST_DOCTOR_COUNTER'])\n"
            "count = int(p.read_text()) + 1 if p.exists() else 1\n"
            "p.write_text(str(count))\n"
            "if count == int(os.environ.get('TEST_DOCTOR_EDIT_CALL', '0')):\n"
            "    Path(os.environ['TEST_LIVE_CONFIG']).write_bytes(b'# external PS writer\\n')\n"
            "parse = 'error' if count == int(os.environ.get('TEST_DOCTOR_FAIL_CALL', '0')) else 'ok'\n"
            "print(json.dumps({'checks': {'config.load': {'details': {'config.toml parse': parse}}}}))\n",
            encoding="utf-8")
        (self.root / "codex.cmd").write_text(f'@"{sys.executable}" "{fake}" %*\n',
                                               encoding="utf-8")
        self.env = dict(os.environ, PATH=os.pathsep.join((str(self.root), str(Path(sys.executable).parent),
                                                         str(WINDOWS_PS.parents[2]))),
                        CODEX_HOME=str(self.home), TEST_LIVE_CONFIG=str(self.config),
                        TEST_DOCTOR_COUNTER=str(self.counter), AGENTCRKIT_REAL_CALLS="0")

    def command(self, *args, script="CodexCompatibilityRepair.ps1", **env):
        return subprocess.run([str(WINDOWS_PS), "-NoProfile", "-ExecutionPolicy", "Bypass",
                               "-File", str(ROOT / script), "-CodexHome", str(self.home),
                               *map(str, args)], cwd=self.root, env=dict(self.env, **env),
                              capture_output=True, text=True, timeout=30)

    def test_ps_51_preview_and_rollback_authorization(self):
        version = subprocess.run([str(WINDOWS_PS), "-NoProfile", "-Command",
                                  "$PSVersionTable.PSVersion.ToString()"],
                                 capture_output=True, text=True, check=True, timeout=15)
        self.assertTrue(version.stdout.strip().startswith("5.1."), version.stdout)
        before = self.config.read_bytes()
        result = self.command("-WaitSeconds", 0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["preview"])
        for args in (("-Apply",), ("-RollbackBackup", self.root)):
            self.assertNotEqual(self.command(*args).returncode, 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.home / v.BACKUP_DIR).exists())

    def test_ps_proposal_stale_preserves_external_update(self):
        result = self.command("-Apply", "-Yes", "-WaitSeconds", 0, TEST_DOCTOR_EDIT_CALL="1")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("concurrent", result.stderr)
        self.assertEqual(self.config.read_bytes(), b"# external PS writer\n")

    def test_ps_post_write_external_update_is_never_claimed(self):
        result = self.command("-Apply", "-Yes", "-WaitSeconds", 0, TEST_DOCTOR_EDIT_CALL="2")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("partial", result.stderr)
        self.assertEqual(self.config.read_bytes(), b"# external PS writer\n")

    def test_ps_post_check_failure_restores_owned_payload(self):
        before = self.config.read_bytes()
        result = self.command("-Apply", "-Yes", "-WaitSeconds", 0, TEST_DOCTOR_FAIL_CALL="2")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(list(self.home.glob(".config.toml.tmp-*")))

    def test_ps_rollback_external_edit_and_tampered_backup(self):
        result = self.command("-Apply", "-Yes", "-WaitSeconds", 0)
        self.assertEqual(result.returncode, 0, result.stderr)
        backup = Path(json.loads(result.stdout)["backup"])
        current = self.config.read_bytes()
        source = backup / "config.toml"
        original = source.read_bytes()
        source.write_bytes(b"# tampered\n")
        result = self.command("-RollbackBackup", backup, "-Yes", "-WaitSeconds", 0)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("does not match", result.stderr)
        self.assertEqual(self.config.read_bytes(), current)
        source.write_bytes(original)
        result = self.command("-RollbackBackup", backup, "-Yes", "-WaitSeconds", 0,
                              TEST_DOCTOR_EDIT_CALL="3")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("partial", result.stderr)
        self.assertEqual(self.config.read_bytes(), b"# external PS writer\n")

    def test_ps_switch_wrapper_defaults_to_preview_and_rejects_probe(self):
        before = self.config.read_bytes()
        result = self.command("-Target", "gpt", script="SwitchModel.ps1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["dryRun"])
        for args in (("-Apply",), ("-Probe", "-Yes")):
            result = self.command("-Target", "gpt", *args, script="SwitchModel.ps1")
            self.assertNotEqual(result.returncode, 0)
        result = self.command("-Target", "gpt", "-Probe", "-Apply", "-Yes", script="SwitchModel.ps1")
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["upstreamRouteStatus"], "BLOCKED")
        self.assertFalse(report["modelRequestSent"])
        self.assertFalse(report["configApplied"])
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.home / "model-switch-ledger.jsonl").exists())
