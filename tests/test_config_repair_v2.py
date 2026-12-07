"""Fault-injection tests for CodexConfigVault V2 (T01-T14).

T15 (real third-party call) and T12 (real OpenAI call) are opt-in via
AGENTCRKIT_REAL_CALLS=1; the non-network invariants are tested here.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import config_repair_v2 as v  # noqa: E402

LIVE = Path.home() / ".codex"
FIXTURES = HERE / "fixtures"


def sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentcrkit-vault-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(v, "doctor_config_parse",
                          return_value={"ok": True, "parse": "ok", "provider": "magpie"}).start()
        # Unit tests must not inherit whatever Codex version happens to be
        # installed (or absent) on the machine running them.
        mock.patch.object(v, "codex_version", return_value="0.174.0").start()
        shutil.copy2(FIXTURES / "config.toml", self.home / "config.toml")
        catalog = FIXTURES / "magpie-desktop-models.json"
        self.catalog = self.home / "magpie-desktop-models.json"
        shutil.copy2(catalog, self.catalog)
        self.lkg = v.create_lkg(self.home)
        self.addCleanup(lambda: None)

    def config(self):
        return self.home / "config.toml"

    def lines(self):
        return v.read_lines(self.config())[0]

    def write_lines(self, lines):
        _, eol = v.read_lines(self.config())
        self.config().write_text("\n".join(lines) + eol, encoding="utf-8")

    def test_good_diagnosis(self):
        d = v.diagnose(self.home)
        self.assertTrue(d["ok"], d["issues"])
        self.assertTrue(d["catalog"]["valid_json"])
        self.assertTrue(d["catalog"]["model_match"])

    def test_gateway_openai_mode_preserved(self):
        lines = ['model_provider = "openai"' if l.startswith("model_provider") else l
                 for l in self.lines()]
        self.write_lines(lines)
        d = v.diagnose(self.home)
        self.assertTrue(d["ok"], d["issues"])
        self.assertEqual(d["mode"], "gateway-openai")
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        out = self.lines()
        self.assertIn('model_provider = "openai"', out)
        self.assertIn('model_catalog_json = "magpie-desktop-models.json"', out)

    def test_t01_line_missing(self):
        self.write_lines([l for l in self.lines() if not l.startswith("model_catalog_json")])
        self.assertFalse(v.diagnose(self.home)["ok"])
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertTrue(any(l.startswith("model_catalog_json") for l in self.lines()))
        self.assertTrue(self.catalog.is_file())

    def test_t02_file_missing(self):
        self.catalog.unlink()
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertTrue(self.catalog.is_file())

    def test_t03_both_missing(self):
        self.catalog.unlink()
        self.write_lines([l for l in self.lines() if not l.startswith("model_catalog_json")])
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertTrue(self.catalog.is_file())
        self.assertTrue(any(l.startswith("model_catalog_json") for l in self.lines()))

    def test_t04_corrupt_catalog(self):
        self.catalog.write_text("{broken", encoding="utf-8")
        self.assertFalse(v.diagnose(self.home)["ok"])
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        json.loads(self.catalog.read_text(encoding="utf-8"))

    def test_t05_wrong_path(self):
        lines = self.lines()
        lines = ['model_catalog_json = "wrong.json"' if l.startswith("model_catalog_json") else l
                 for l in lines]
        self.write_lines(lines)
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertTrue(any(l == 'model_catalog_json = "magpie-desktop-models.json"'
                            for l in self.lines()))

    def test_t06_compaction_lost(self):
        lines = [l for l in self.lines()
                 if l.strip() != 'remote_compaction = "unsupported"']
        self.write_lines(lines)
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertIn('remote_compaction = "unsupported"', self.lines())

    def test_t07_config_and_catalog(self):
        self.catalog.write_text("{broken", encoding="utf-8")
        lines = [l for l in self.lines()
                 if l.strip() != 'remote_compaction = "unsupported"']
        self.write_lines(lines)
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        json.loads(self.catalog.read_text(encoding="utf-8"))
        self.assertIn('remote_compaction = "unsupported"', self.lines())

    def test_t08_concurrent_write_aborts(self):
        before = sha(self.config())
        with self.assertRaises(RuntimeError):
            v.apply_repair(self.home, simulate_concurrent_write=True)
        self.assertNotEqual(before, sha(self.config()))

    def test_concurrent_write_during_validation_aborts(self):
        before = sha(self.config())

        def racing(_home, _text, _catalog):
            self.config().write_text(self.config().read_text(encoding="utf-8")
                                     + "\n# concurrent during validation\n", encoding="utf-8")
            return {"ok": True, "parse": "ok", "provider": "magpie"}

        with mock.patch.object(v, "doctor_config_parse", side_effect=racing):
            with self.assertRaises(RuntimeError) as ctx:
                v.apply_repair(self.home)
        self.assertIn("concurrent", str(ctx.exception).lower())
        self.assertNotEqual(before, sha(self.config()))
        self.assertIn("concurrent during validation",
                      self.config().read_text(encoding="utf-8"))

    def test_t09_no_backup(self):
        shutil.rmtree(self.home / v.BACKUP_DIR)
        self.catalog.unlink()
        self.write_lines([l for l in self.lines() if not l.startswith("model_catalog_json")])
        with self.assertRaises(ValueError):
            v.apply_repair(self.home)

    def test_t10_incompatible_backup(self):
        man = Path(self.lkg["path"]) / "manifest.json"
        m = json.loads(man.read_text(encoding="utf-8"))
        m["codexVersion"] = "0.1.0"
        man.write_text(json.dumps(m), encoding="utf-8")
        self.catalog.unlink()
        with self.assertRaises(ValueError):
            v.apply_repair(self.home)

    def test_t11_postcheck_failure_rolls_back(self):
        before = sha(self.config())
        with self.assertRaises(RuntimeError):
            v.apply_repair(self.home, simulate_postcheck_failure=True)
        self.assertEqual(before, sha(self.config()))

    def test_t12_openai_provider_preserved(self):
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        text = self.config().read_text(encoding="utf-8")
        self.assertIn('openai_base_url = "http://127.0.0.1:3425/backend-api/codex"', text)
        self.assertNotIn('model_provider = "openai"', text)

    def test_t13_idempotent(self):
        r1 = v.apply_repair(self.home)
        h1 = sha(self.config())
        r2 = v.apply_repair(self.home)
        self.assertEqual(h1, sha(self.config()))
        self.assertEqual(r1["afterSha256"], r2["afterSha256"])

    def test_t14_unrelated_config_preserved(self):
        lines = self.lines() + ['custom_keep_me = "yes"']
        self.write_lines(lines)
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        self.assertIn('custom_keep_me = "yes"', self.lines())

    def test_backup_contains_no_auth(self):
        names = [p.name for p in Path(self.lkg["path"]).iterdir()]
        self.assertNotIn("auth.json", names)

    @unittest.skipUnless(os.environ.get("AGENTCRKIT_REAL_CALLS") == "1",
                         "set AGENTCRKIT_REAL_CALLS=1 for real calls")
    def test_t15_real_third_party_call(self):
        shutil.copy2(LIVE / "auth.json", self.home / "auth.json")
        r = v.apply_repair(self.home)
        self.assertTrue(r["ok"])
        env = dict(os.environ)
        env["CODEX_HOME"] = str(self.home)
        codex = shutil.which("codex") or "codex"
        proc = __import__("subprocess").run(
            [codex, "exec", "--ephemeral", "--skip-git-repo-check",
             "Reply with exactly VAULT_T15_OK"],
            capture_output=True, text=True, timeout=300, env=env,
            encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        self.assertIn("VAULT_T15_OK", proc.stdout)

    @unittest.skipUnless(os.environ.get("AGENTCRKIT_REAL_CALLS") == "1",
                         "set AGENTCRKIT_REAL_CALLS=1 for real calls")
    def test_t12_real_openai_call(self):
        shutil.copy2(LIVE / "auth.json", self.home / "auth.json")
        env = dict(os.environ)
        env["CODEX_HOME"] = str(self.home)
        codex = shutil.which("codex") or "codex"
        proc = __import__("subprocess").run(
            [codex, "exec", "--ephemeral", "--skip-git-repo-check",
             "-c", "model_provider=openai", "-c", "model=gpt-6.2-sol",
             "Reply with exactly VAULT_OPENAI_OK"],
            capture_output=True, text=True, timeout=300, env=env,
            encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        self.assertIn("VAULT_OPENAI_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
