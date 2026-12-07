"""Tests for structured fact validation (Phase 4.1 E02)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import fact_validation as fv  # noqa: E402

SPECS = [
    fv.FieldSpec("anchor", "ANCHOR-16000-KILO"),
    fv.FieldSpec("original_constraint", "data.csv must remain byte-identical"),
    fv.FieldSpec("technical_decision", "Python standard library csv module"),
    fv.FieldSpec("completed_phase", "PHASE 1"),
    fv.FieldSpec("pending_tasks", ["export"], "list_contains_all"),
]
GOOD = {
    "anchor": "ANCHOR-16000-KILO",
    "original_constraint": "data.csv must remain byte-identical",
    "technical_decision": "Python standard library csv module",
    "completed_phase": "PHASE 1",
    "pending_tasks": ["export"],
}


def assistant_record(text):
    return {"type": "response_item", "payload": {
        "type": "message", "role": "assistant",
        "content": [{"type": "output_text", "text": text}]}}


def write_rollout(path: Path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


class FactValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentcrkit-fv-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def check_text(self, text, prompt=None):
        return fv.validate_model_output(text, SPECS, prompt_text=prompt)

    def test_correct(self):
        r = self.check_text(json.dumps(GOOD))
        self.assertTrue(r.ok, r.reasons)

    def test_case_and_whitespace_normalized(self):
        obj = dict(GOOD)
        obj["original_constraint"] = "  data.csv   must   remain byte-identical "
        r = self.check_text(json.dumps(obj))
        self.assertTrue(r.ok, r.reasons)

    def test_wrong_anchor(self):
        obj = dict(GOOD)
        obj["anchor"] = "ANCHOR-32000-KILO"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)
        self.assertIn("anchor", " ".join(r.reasons))

    def test_similar_word_anchor(self):
        obj = dict(GOOD)
        obj["anchor"] = "ANCHOR-16000-KIL0"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_wrong_constraint(self):
        obj = dict(GOOD)
        obj["original_constraint"] = "data.csv may be changed"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_broad_keyword_only(self):
        obj = dict(GOOD)
        obj["original_constraint"] = "data.csv"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_wrong_decision_subject(self):
        obj = dict(GOOD)
        obj["technical_decision"] = "Python standard library json module"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_wrong_phase(self):
        obj = dict(GOOD)
        obj["completed_phase"] = "PHASE 2"
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_missing_field(self):
        obj = dict(GOOD)
        del obj["anchor"]
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)
        self.assertIn("missing", " ".join(r.reasons))

    def test_extra_field_allowed(self):
        obj = dict(GOOD)
        obj["extra"] = "ignored"
        r = self.check_text(json.dumps(obj))
        self.assertTrue(r.ok, r.reasons)

    def test_pending_list_missing_item(self):
        obj = dict(GOOD)
        obj["pending_tasks"] = ["loader"]
        r = self.check_text(json.dumps(obj))
        self.assertFalse(r.ok)

    def test_prompt_echo_rejected(self):
        prompt = "Return exactly:\n" + json.dumps(GOOD)
        r = self.check_text(json.dumps(GOOD), prompt=prompt)
        self.assertFalse(r.ok)
        self.assertIn("prompt echo", " ".join(r.reasons))

    def test_final_answer_after_prompt_echo(self):
        prompt = "Return exactly:\n" + json.dumps(GOOD)
        text = json.dumps(GOOD) + "\nFinal:\n" + json.dumps(GOOD)
        r = self.check_text(text, prompt=prompt)
        # The model output is not a pure echo, so field validation proceeds.
        self.assertTrue(r.ok, r.reasons)

    def test_last_json_wins(self):
        bad = dict(GOOD)
        bad["anchor"] = "WRONG"
        text = json.dumps(GOOD) + "\n" + json.dumps(bad)
        r = self.check_text(text)
        self.assertFalse(r.ok)

    def test_tool_output_not_used(self):
        path = self.tmp / "tool.jsonl"
        write_rollout(path, [
            {"type": "response_item", "payload": {"type": "function_call_output",
                                                  "call_id": "c1",
                                                  "output": json.dumps(GOOD)}},
            assistant_record("I could not complete the check."),
        ])
        r = fv.validate_rollout(path, SPECS)
        self.assertFalse(r.ok)

    def test_no_assistant_message(self):
        path = self.tmp / "empty.jsonl"
        write_rollout(path, [{"type": "response_item", "payload": {"type": "message",
                                                                  "role": "user",
                                                                  "content": [{"type": "input_text",
                                                                               "text": "hi"}]}}])
        r = fv.validate_rollout(path, SPECS)
        self.assertFalse(r.ok)

    def test_assistant_json_in_rollout(self):
        path = self.tmp / "ok.jsonl"
        write_rollout(path, [assistant_record("Done.\n" + json.dumps(GOOD))])
        r = fv.validate_rollout(path, SPECS)
        self.assertTrue(r.ok, r.reasons)


if __name__ == "__main__":
    unittest.main(verbosity=2)
