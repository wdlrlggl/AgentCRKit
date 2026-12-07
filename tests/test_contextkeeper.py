"""Tests for ContextKeeper (Phase 4.3)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import contextkeeper as ck  # noqa: E402

PY = sys.executable
TEST_CMD = f'"{PY}" -m unittest -q'


def make_project(root: Path):
    (root / "src").mkdir(parents=True)
    (root / "src" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "core.py").write_text(
        "def load(rows):\n    return rows\n\n\ndef transform(rows):\n"
        '    raise NotImplementedError("transform")\n', encoding="utf-8")
    (root / "test_core.py").write_text(
        "import unittest\nfrom src.core import load, transform\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_load(self):\n"
        '        with self.assertRaises(ValueError): load([{"name":"x"}])\n'
        "    def test_transform(self):\n"
        '        self.assertEqual(transform([{"id":1,"name":"a"}]), [{"id":1,"name":"A"}])\n',
        encoding="utf-8")
    (root / "data.csv").write_text("id,name\n1,a\n", encoding="utf-8")


def fix_code(root: Path):
    (root / "src" / "core.py").write_text(
        "def load(rows):\n"
        "    for row in rows:\n"
        "        if 'id' not in row:\n"
        "            raise ValueError('missing id')\n"
        "    return rows\n\n\n"
        "def transform(rows):\n"
        "    return [{'id': r['id'], 'name': r['name'].upper()} for r in rows]\n",
        encoding="utf-8")


class ContextKeeperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentcrkit-ck-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project = self.tmp / "project"
        make_project(self.project)
        self.ck = ck.init(self.project, "Implement the widget service",
                          ["data.csv must remain byte-identical"],
                          ["use Python standard library csv"],
                          ["data.csv"], TEST_CMD)

    def test_init_files_and_agents(self):
        for key in ("state", "facts", "decisions", "handoff", "agents"):
            self.assertTrue(ck._path(self.project, key).exists(), key)
        agents = ck._path(self.project, "agents").read_text(encoding="utf-8")
        self.assertIn("data.csv must remain byte-identical", agents)
        self.assertIn("Do not weaken", agents)

    def test_checkpoint_fails_when_tests_fail(self):
        cp = ck.checkpoint(self.project, "stage1", run_project_tests=True)
        self.assertEqual(cp["status"], "FAILED")
        state = ck.load(self.project, "state")
        self.assertEqual(state["status"], "BLOCKED")
        adv = ck.advance(self.project, "stage2", run_project_tests=True)
        self.assertFalse(adv["ok"])

    def test_checkpoint_advance_after_fix(self):
        fix_code(self.project)
        cp = ck.checkpoint(self.project, "stage1", run_project_tests=True)
        self.assertEqual(cp["status"], "VERIFIED")
        adv = ck.advance(self.project, "stage2", run_project_tests=True)
        self.assertTrue(adv["ok"], adv)
        state = ck.load(self.project, "state")
        self.assertEqual(state["stage"], "stage2")
        self.assertEqual(state["completed_stage"], "stage1")

    def test_forbidden_file_change_detected(self):
        fix_code(self.project)
        ck.checkpoint(self.project, "stage1", run_project_tests=True)
        (self.project / "data.csv").write_text("id,name\n1,CHANGED\n", encoding="utf-8")
        v = ck.verify(self.project, run_project_tests=True)
        self.assertFalse(v["ok"])
        self.assertFalse(v["forbidden_hashes_ok"])

    def test_model_cannot_weaken_user_constraint(self):
        fact = next(f for f in ck._facts_doc(self.project)["facts"]
                    if f["category"] == "constraint")
        with self.assertRaises(PermissionError):
            ck.supersede_fact(self.project, fact["id"], "data.csv may change",
                              authority="model")
        new = ck.supersede_fact(self.project, fact["id"],
                                "data.csv must remain unchanged", authority="user")
        self.assertEqual(new["version"], 2)
        active = [f for f in ck._facts_doc(self.project)["facts"]
                  if f["status"] == "active" and f["category"] == "constraint"]
        self.assertEqual(len(active), 1)
        self.assertIn("unchanged", active[0]["text"])

    def test_resume_detects_code_regression(self):
        fix_code(self.project)
        ck.checkpoint(self.project, "stage1", run_project_tests=True)
        (self.project / "src" / "core.py").write_text(
            "def load(rows):\n    return rows\n\n\ndef transform(rows):\n"
            '    raise NotImplementedError("transform")\n', encoding="utf-8")
        r = ck.resume(self.project, run_project_tests=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "NEEDS_REVIEW")

    def test_handoff_contains_sources_and_rules(self):
        fix_code(self.project)
        ck.checkpoint(self.project, "stage1", run_project_tests=True)
        p = ck.write_handoff(self.project)
        text = Path(p).read_text(encoding="utf-8")
        self.assertIn("data.csv must remain byte-identical", text)
        self.assertIn("source:", text)
        self.assertIn("Do not re-execute", text)

    def test_no_credentials_stored(self):
        ck.checkpoint(self.project, "stage1", run_project_tests=True)
        blob = "".join(p.read_text(encoding="utf-8", errors="ignore")
                       for p in ck.kdir(self.project).iterdir() if p.is_file())
        self.assertNotIn("sk-", blob)
        self.assertNotIn("Bearer ", blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)
