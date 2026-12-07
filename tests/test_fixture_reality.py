"""Integration checks against a real ``codex`` binary, using isolated homes.

Skipped when ``codex`` is not on PATH. These do not call a model; they only
validate configuration loading through ``codex doctor``.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
import config_repair_v2 as vault  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
CODEX = shutil.which("codex")


@unittest.skipUnless(CODEX, "codex CLI not installed")
class RealDoctorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentcrkit-real-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()

    def copy_fixture(self, config=None, catalog=True):
        (self.home / "config.toml").write_text(
            config if config is not None else (FIXTURES / "config.toml").read_text(encoding="utf-8"),
            encoding="utf-8")
        if catalog:
            shutil.copy2(FIXTURES / "magpie-desktop-models.json",
                         self.home / "magpie-desktop-models.json")

    def test_fixture_passes_real_validation(self):
        self.copy_fixture()
        result = vault.doctor_config_parse(
            self.home, (self.home / "config.toml").read_text(encoding="utf-8"),
            self.home / "magpie-desktop-models.json")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("provider"), "magpie")

    def test_create_lkg_with_real_codex(self):
        self.copy_fixture()
        lkg = vault.create_lkg(self.home)
        manifest = json.loads((Path(lkg["path"]) / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "VERIFIED_LKG")
        self.assertNotIn("auth.json", [p.name for p in Path(lkg["path"]).iterdir()])

    def test_provider_without_name_is_rejected(self):
        text = (FIXTURES / "config.toml").read_text(encoding="utf-8")
        text = text.replace('name = "magpie"\n', "", 1)
        self.copy_fixture(config=text)
        result = vault.doctor_config_parse(
            self.home, text, self.home / "magpie-desktop-models.json")
        self.assertFalse(result.get("ok"), result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
