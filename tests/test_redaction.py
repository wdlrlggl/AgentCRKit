"""P1: synthetic credentials must not leak from previews or reports."""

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

SYNTHETIC = {
    "sk-": "sk-" + "A" * 32,
    "bearer": "Bearer " + "B" * 32,
    "gh": "ghp_" + "C" * 30,
}


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="redact-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        for name in ("config.toml", "magpie-desktop-models.json"):
            shutil.copy(HERE / "fixtures" / name, self.home / name)
        p = mock.patch.object(v, "doctor_config_parse",
                              return_value={"ok": True, "parse": "ok", "provider": "magpie"})
        p.start()
        self.addCleanup(p.stop)
        cp = mock.patch.object(v, "codex_version", return_value="0.174.0")
        cp.start()
        self.addCleanup(cp.stop)

    def test_redact_removes_synthetic_credentials(self):
        for kind, value in SYNTHETIC.items():
            with self.subTest(kind=kind):
                self.assertNotIn(value, v.redact(f"x = {value}"))

    def test_preview_report_contains_no_secret(self):
        cfg = self.home / "config.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8") +
                       f'\nhttp_headers = {{ "authorization" = "{SYNTHETIC["bearer"]}" }}\n',
                       encoding="utf-8")
        proposal = v.build_proposal(self.home)
        public = v.redact(proposal["text"])
        self.assertNotIn(SYNTHETIC["bearer"], public)
        self.assertIn("<redacted:", public)

    def test_snapshot_manifest_states_sensitive(self):
        fault, manifest = v._snapshot(self.home, [self.home / "config.toml"], "FAULT_STATE")
        self.assertIn("private", manifest["note"].lower())
        self.assertTrue((fault / "config.toml").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
