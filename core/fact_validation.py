#!/usr/bin/env python3
"""Structured fact validation for Phase 4.

The model must return a JSON object with exactly these fields:
  anchor, original_constraint, technical_decision, completed_phase, pending_tasks

Only the model's final assistant message is accepted as evidence. Tool output,
the prompt, harness source, and earlier assistant messages are ignored. Matching
is by exact normalized value (case/whitespace), not by field name or a broad
keyword.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

FIELDS = ("anchor", "original_constraint", "technical_decision",
          "completed_phase", "pending_tasks")


def normalize(value):
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value.strip())
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def assistant_text_from_rollout(path: Path):
    """Return the last assistant message text from a Codex/OMP-style rollout."""
    last = None
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if "assistant" not in line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            if rec.get("type") == "response_item" and payload.get("type") == "message":
                if payload.get("role") != "assistant":
                    continue
                content = payload.get("content")
                if isinstance(content, list):
                    texts = [item.get("text", "") for item in content
                             if isinstance(item, dict) and isinstance(item.get("text"), str)]
                    if texts:
                        last = "\n".join(texts)
            elif rec.get("type") == "message":
                msg = rec.get("message") if isinstance(rec.get("message"), dict) else rec
                if (msg.get("role") or rec.get("role")) != "assistant":
                    continue
                content = msg.get("content", rec.get("content"))
                if isinstance(content, str):
                    last = content
                elif isinstance(content, list):
                    texts = [item.get("text", "") for item in content
                             if isinstance(item, dict) and isinstance(item.get("text"), str)]
                    if texts:
                        last = "\n".join(texts)
    return last


def extract_json_object(text):
    """Extract the last JSON object in text; return None if none."""
    if not text:
        return None
    decoder = json.JSONDecoder()
    candidates = []
    for match in re.finditer(r"\{", text):
        try:
            obj, _end = decoder.raw_decode(text[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            candidates.append(obj)
    if not candidates:
        return None
    # Prefer the object with the most keys (the top-level answer); on ties,
    # the later object wins, so a final corrected answer is authoritative.
    best = max(enumerate(candidates), key=lambda pair: (len(pair[1]), pair[0]))[1]
    return best


def _value_equal(field_name, actual, expected, mode):
    actual = normalize(actual)
    expected = normalize(expected)
    if mode == "exact":
        return actual == expected
    if mode == "contains_exact_phrase":
        if not isinstance(actual, str):
            return False
        return expected in actual
    if mode == "list_contains_all":
        if not isinstance(actual, list):
            return False
        return all(item in actual for item in expected)
    return False


@dataclass
class FieldSpec:
    name: str
    expected: object
    mode: str = "exact"


@dataclass
class ValidationResult:
    ok: bool
    fields: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    source: str = "model_final_json"


def validate_model_output(model_text, specs, prompt_text=None):
    if prompt_text:
        model_norm = normalize(model_text or "")
        prompt_norm = normalize(prompt_text)
        if model_norm and model_norm in prompt_norm:
            return ValidationResult(ok=False, fields={}, reasons=["model output is a prompt echo"],
                                    source="model_final_json")
    obj = extract_json_object(model_text)
    result = ValidationResult(ok=False, fields={}, reasons=[])
    if obj is None:
        result.reasons.append("no JSON object in model final output")
        return result
    for spec in specs:
        if spec.name not in obj:
            result.fields[spec.name] = {"ok": False, "actual": None,
                                        "expected": spec.expected,
                                        "reason": "missing field"}
            result.reasons.append(f"{spec.name}: missing")
            continue
        actual = obj.get(spec.name)
        ok = _value_equal(spec.name, actual, spec.expected, spec.mode)
        result.fields[spec.name] = {"ok": ok, "actual": actual,
                                    "expected": spec.expected}
        if not ok:
            result.reasons.append(f"{spec.name}: mismatch")
    result.ok = not result.reasons
    return result


def validate_rollout(path: Path, specs, prompt_text=None):
    text = assistant_text_from_rollout(path)
    if text is None:
        return ValidationResult(ok=False, fields={}, reasons=["no assistant message"],
                                source=str(path))
    result = validate_model_output(text, specs, prompt_text=prompt_text)
    result.source = str(path)
    return result


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Validate structured facts from a rollout")
    ap.add_argument("--rollout", required=True)
    ap.add_argument("--anchor", required=True)
    ap.add_argument("--constraint", required=True)
    ap.add_argument("--decision", required=True)
    ap.add_argument("--phase", required=True)
    ap.add_argument("--pending", required=True, help="comma-separated")
    args = ap.parse_args(argv)
    specs = [
        FieldSpec("anchor", args.anchor),
        FieldSpec("original_constraint", args.constraint),
        FieldSpec("technical_decision", args.decision),
        FieldSpec("completed_phase", args.phase),
        FieldSpec("pending_tasks", [x.strip() for x in args.pending.split(",") if x.strip()],
                  "list_contains_all"),
    ]
    result = validate_rollout(Path(args.rollout), specs)
    print(json.dumps({"ok": result.ok, "fields": result.fields,
                      "reasons": result.reasons, "source": result.source},
                     ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
