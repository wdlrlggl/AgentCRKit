"""Packaging invariants: entry points, branding, and no personal data."""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINTS = [
    "CodexHealthCheck.ps1", "CodexConfigVault.ps1", "CodexCompatibilityRepair.ps1",
    "ContextKeeper.ps1", "SessionMigrator.ps1", "SwitchModel.ps1",
    "HealthCheck.bat", "QuickStart.bat",
    "VaultDiagnose.bat", "RepairPreview.bat",
]
TEXT_SUFFIXES = {".py", ".ps1", ".bat", ".json", ".md", ".toml", ".yml", ".yaml"}


def shipped_text_files():
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if path.parent.name == "tests" or "tests" in path.parts:
            continue
        yield path


class ReleaseLayoutTests(unittest.TestCase):
    def test_required_fixtures_are_tracked_by_git(self):
        # .gitignore must not silently drop synthetic fixtures; a clean clone
        # without them produced 21 test errors during a clean-install run.
        required = ["tests/fixtures/config.toml",
                    "tests/fixtures/magpie-desktop-models.json",
                    "examples/config.toml.example"]
        try:
            tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files"],
                                     capture_output=True, text=True, check=True,
                                     timeout=30).stdout.split()
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git not available")
        if not tracked:
            self.skipTest("not a git checkout (release folder copied without .git)")
        for name in required:
            with self.subTest(file=name):
                self.assertIn(name, tracked)

    def test_entry_points_exist(self):
        for name in ENTRY_POINTS:
            with self.subTest(entry=name):
                self.assertTrue((ROOT / name).is_file(), name)

    def test_batch_entries_pass_switches_outside_path(self):
        for name in ("VaultDiagnose.bat", "RepairPreview.bat", "HealthCheck.bat"):
            with self.subTest(entry=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertNotRegex(text, r'"%~dp0[^"]*\s-')

    def test_no_personal_paths_or_session_ids(self):
        # Real absolute paths have a concrete user segment; the redaction regex
        # in build_handoff.py ("C:\\Users\\[^...]") is not a personal path.
        forbidden = re.compile(r"C:\\\\?Users\\\\?(?![\[\^])[A-Za-z0-9._-]+"
                               r"|rollout-\d{4}-\d{2}-\d{2}T"
                               r"|019[0-9a-f]{6}-[0-9a-f]{4}-", re.I)
        for path in shipped_text_files():
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertIsNone(forbidden.search(path.read_text(encoding="utf-8", errors="replace")))

    def test_no_legacy_brand_in_code_or_entry_points(self):
        # The historical codename may appear in CHANGELOG/VERSION for provenance,
        # but not in shipped code, entry points, or configuration templates.
        for path in shipped_text_files():
            if path.name in ("CHANGELOG.md", "VERSION.json") or path.suffix == ".md":
                continue
            with self.subTest(file=str(path.relative_to(ROOT))):
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("coma2", text.lower().replace("changelog", ""))

    def test_no_secret_literals(self):
        patterns = [re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
                    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"),
                    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
                    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")]
        for path in shipped_text_files():
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in patterns:
                with self.subTest(file=str(path.relative_to(ROOT)), pattern=pattern.pattern):
                    self.assertIsNone(pattern.search(text))

    def test_catalogs_contain_no_vendor_prose(self):
        # Phase 0 shipped a catalogue copied from the live one, including ~92 KB
        # of Codex system-prompt text. Catalogue text fields must stay authored.
        import json
        catalogs = [ROOT / "tests" / "fixtures" / "magpie-desktop-models.json",
                    ROOT / "examples" / "magpie-desktop-models.example.json"]
        # Assembled at runtime so this guard file itself contains no vendor
        # phrasing that a history scanner would flag.
        banned = ("You are " + "Codex", "GPT" + "-6", "Open" + "AI",
                  "Anthro" + "pic", "Deep" + "Seek", "Your job " + "is to",
                  "instructions" + "_template")
        for path in catalogs:
            with self.subTest(file=str(path.relative_to(ROOT))):
                text = path.read_text(encoding="utf-8")
                for marker in banned:
                    self.assertNotIn(marker, text)
                data = json.loads(text)
                for model in data["models"]:
                    self.assertEqual(model.get("base_instructions"), "")
                    self.assertEqual(model.get("model_messages"), {})
                    for key, value in model.items():
                        if isinstance(value, str):
                            self.assertLess(len(value), 120, key)

    def test_catalog_text_values_are_known_vocabulary(self):
        import json
        allowed = {
            "codex/gpt-6.2-sol", "commandcode/deepseek/deepseek-v4.1-flash-fast",
            "Example GPT (synthetic)", "Example third-party model (synthetic)",
            "Synthetic model entry for AgentCRKit tests.", "Example tier",
            "synthetic", "0.0.0", "priority", "Fast",
        }
        enums = {
            "text", "image", "audio", "video", "low", "medium", "high", "xhigh",
            "max", "ultra", "minimal", "auto", "none", "default", "standard",
            "daybreak_blue", "daybreak_red", "unavailable_for_model", "list",
            "hidden", "freeform", "shell_command", "unified_exec", "code_mode_only",
            "text_and_image", "tokens", "bytes", "v1", "v2",
        }
        path = ROOT / "tests" / "fixtures" / "magpie-desktop-models.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        values = []

        def walk(value):
            if isinstance(value, dict):
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
            elif isinstance(value, str) and value:
                values.append(value)

        walk(data)
        for value in values:
            with self.subTest(value=value):
                self.assertTrue(value in allowed or value in enums,
                                f"unexpected catalog string: {value!r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
