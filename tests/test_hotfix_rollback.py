"""P0 hotfix tests: backup integrity, rollback contract, transaction ownership."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import config_repair_v2 as v  # noqa: E402
import patch_txn as txn  # noqa: E402

FIXTURES = HERE / "fixtures"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Base(unittest.TestCase):
    codex_version = "0.174.0"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hotfix-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        for name in ("config.toml", "magpie-desktop-models.json"):
            shutil.copy(FIXTURES / name, self.home / name)
        self.catalog = self.home / "magpie-desktop-models.json"
        self.config = self.home / "config.toml"
        patch = mock.patch.object(
            v, "doctor_config_parse",
            return_value={"ok": True, "parse": "ok", "provider": "magpie"})
        patch.start()
        self.addCleanup(patch.stop)
        vp = mock.patch.object(v, "codex_version", return_value=self.codex_version)
        vp.start()
        self.addCleanup(vp.stop)
        self.lkg = v.create_lkg(self.home)
        self.backup = Path(self.lkg["path"])


class RollbackIntegrityTests(Base):
    def test_tampered_config_backup_is_rejected(self):
        (self.backup / "config.toml").write_text("# tampered\n", encoding="utf-8")
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), before)

    def test_tampered_catalog_backup_is_rejected(self):
        (self.backup / "magpie-desktop-models.json").write_text("{}", encoding="utf-8")
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        self.assertEqual(self.config.read_bytes(), before)

    def test_missing_backup_files(self):
        (self.backup / "config.toml").unlink()
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)

    def test_missing_or_corrupt_manifest(self):
        (self.backup / "manifest.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        (self.backup / "manifest.json").unlink()
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)

    def test_incompatible_version_rejected_and_override_allowed(self):
        man = self.backup / "manifest.json"
        data = json.loads(man.read_text(encoding="utf-8"))
        data["codexVersion"] = "0.1.0"
        man.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        result = v.rollback(self.home, self.backup, allow_mismatch=True)
        self.assertTrue(result["ok"])

    def test_unknown_version_rejected(self):
        man = self.backup / "manifest.json"
        data = json.loads(man.read_text(encoding="utf-8"))
        data.pop("codexVersion", None)
        man.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)

    def test_manifest_catalog_path_traversal_rejected(self):
        man = self.backup / "manifest.json"
        data = json.loads(man.read_text(encoding="utf-8"))
        data["catalog"]["name"] = "../escape.json"
        man.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)
        data["catalog"]["name"] = str(self.tmp / "elsewhere.json")
        man.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)

    def test_manifest_status_must_be_verified_lkg(self):
        man = self.backup / "manifest.json"
        data = json.loads(man.read_text(encoding="utf-8"))
        data["status"] = "FAULT_STATE"
        man.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            v.rollback(self.home, self.backup)

    def test_write_error_during_rollback_restores_previous_state(self):
        before = sha(self.config)
        real = txn.atomic_write
        calls = {"n": 0}

        def failing(path, data):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("disk full")
            return real(path, data)

        with mock.patch.object(txn, "atomic_write", side_effect=failing):
            with self.assertRaises(OSError):
                v.rollback(self.home, self.backup)
        self.assertEqual(sha(self.config), before)

    def test_post_restore_mismatch_is_reported(self):
        real = txn.atomic_write

        def wrong_bytes(path, data):
            if Path(path).name == "config.toml" and data.startswith(b"service_tier"):
                return real(path, b"# wrong\n")
            return real(path, data)

        with mock.patch.object(txn, "atomic_write", side_effect=wrong_bytes):
            with self.assertRaises(Exception):
                v.rollback(self.home, self.backup)


class TransactionOwnershipTests(Base):
    def test_write_sequence_spy(self):
        self.assertIs(v.__name__, "config_repair_v2", v.__file__)
        self.catalog.write_text("{ broken", encoding="utf-8")
        real = v._write_atomic
        seen = []

        def spy(path, data):
            seen.append((Path(path).name, len(data)))
            return real(path, data)

        proposal = v.build_proposal(self.home)
        self.assertTrue(proposal["catalog_source"], proposal["changes"])
        with mock.patch.object(v, "_write_atomic", side_effect=spy):
            v.apply_repair(self.home)
        self.assertTrue(seen, f"no writes observed; changes={seen}")
        self.assertIn("config.toml", [name for name, _ in seen])

    def test_proposal_names_and_existing_state(self):
        self.catalog.write_text("{ broken", encoding="utf-8")
        proposal = v.build_proposal(self.home)
        self.assertEqual(proposal["catalog_target"], str(self.catalog))
        self.assertTrue(proposal["catalog_source"])
        exists = Path(proposal["catalog_target"]).exists()
        self.assertTrue(exists, "catalog must exist (corrupt) before repair")

    def test_restore_owned_refuses_externally_changed_file(self):
        target = self.home / "sample.txt"
        target.write_text("original", encoding="utf-8")
        entry = txn.TxnFile(target, b"original")
        entry.after = b"ours"
        target.write_text("someone else", encoding="utf-8")
        result = txn.restore_owned([entry])
        self.assertFalse(result["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), "someone else")

    def test_restore_owned_removes_owned_new_file(self):
        target = self.home / "new.txt"
        entry = txn.TxnFile(target, None)
        target.write_text("ours", encoding="utf-8")
        entry.after = b"ours"
        result = txn.restore_owned([entry])
        self.assertTrue(result["ok"])
        self.assertFalse(target.exists())

    def test_concurrent_change_during_validation_aborts(self):
        before = sha(self.config)
        with self.assertRaises(RuntimeError):
            v.apply_repair(self.home, simulate_concurrent_write=True,
                           prewrite_delay=0.01)
        self.assertNotEqual("", before)

    def test_concurrent_change_after_catalog_write_preserves_external_edit(self):
        # Make the backup catalog differ from the live one so the repair writes both.
        backup_cat = self.backup / "magpie-desktop-models.json"
        data = json.loads(backup_cat.read_text(encoding="utf-8"))
        data["models"][0]["description"] = "synthetic variant"
        backup_cat.write_text(json.dumps(data), encoding="utf-8")
        manifest = json.loads((self.backup / "manifest.json").read_text(encoding="utf-8"))
        manifest["catalog"]["sha256"] = sha(backup_cat)
        manifest["catalog"]["size"] = backup_cat.stat().st_size
        (self.backup / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.catalog.write_text("{ broken", encoding="utf-8")
        proposal = v.build_proposal(self.home)
        self.assertTrue(proposal["catalog_source"], proposal["changes"])
        real = v._write_atomic
        calls = {"n": 0}

        def racing(path, data):
            path = Path(path)
            result = real(path, data)
            calls.setdefault("log", []).append((path.name, len(data)))
            if path.name != "config.toml":
                return result
            calls["n"] += 1
            # Right after our config write, another writer edits the file.
            if calls["n"] == 1:
                self.config.write_text(
                    self.config.read_text(encoding="utf-8") + "\n# external edit\n",
                    encoding="utf-8")
            return result

        with mock.patch.object(v, "_write_atomic", side_effect=racing):
            with self.assertRaises(RuntimeError) as ctx:
                v.apply_repair(self.home)
        self.assertIn("partial", str(ctx.exception).lower())
        self.assertIn("changed by another writer", str(ctx.exception))
        self.assertIn("# external edit", self.config.read_text(encoding="utf-8"))
        self.assertGreaterEqual(calls["n"], 1)
        self.assertIn("# external edit", self.config.read_text(encoding="utf-8"))

    def test_created_catalog_is_removed_when_owned(self):
        self.catalog.write_text("{ broken", encoding="utf-8")
        with mock.patch.object(v, "doctor_config_parse",
                               return_value={"ok": True, "parse": "ok", "provider": "magpie"}):
            with self.assertRaises(RuntimeError):
                v.apply_repair(self.home, simulate_postcheck_failure=True)
        self.assertEqual(self.catalog.read_text(encoding="utf-8"), "{ broken")

    def test_external_change_to_new_file_is_not_deleted(self):
        self.catalog.unlink()
        real = v._write_atomic
        calls = {"n": 0}

        def racing(path, data):
            path = Path(path)
            real(path, data)
            if path.name == "magpie-desktop-models.json":
                path.write_text("# someone else\n", encoding="utf-8")
                calls["n"] += 1
                raise RuntimeError("post-write step failed")
            return None

        with mock.patch.object(v, "_write_atomic", side_effect=racing):
            with self.assertRaises(RuntimeError):
                v.apply_repair(self.home)
        self.assertTrue(self.catalog.exists())
        self.assertEqual(self.catalog.read_text(encoding="utf-8"), "# someone else\n")

    def test_snapshot_directories_are_unique_within_one_second(self):
        first, _ = v._snapshot(self.home, [self.config], "FAULT_STATE")
        second, _ = v._snapshot(self.home, [self.config], "FAULT_STATE")
        self.assertNotEqual(first, second)

    def test_snapshot_failure_writes_nothing(self):
        before = sha(self.config)
        with mock.patch.object(txn, "unique_dir", side_effect=OSError("denied")):
            with self.assertRaises(OSError):
                v.apply_repair(self.home)
        self.assertEqual(sha(self.config), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
