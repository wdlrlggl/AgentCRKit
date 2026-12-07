#!/usr/bin/env python3
"""ContextKeeper: persistent long-task facts and verified stage gates.

Design constraints:
  - user constraints/goals are authoritative and cannot be weakened by a model;
  - stage completion requires real tests + file hashes, not a model claim;
  - every fact has source, version, timestamp, status and authority;
  - no credentials are stored; no history is uploaded; no hooks are installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

TOOL = "ContextKeeper"
VERSION = 1
DIR = ".contextkeeper"
FILES = {
    "state": "PROJECT_STATE.json",
    "facts": "CRITICAL_FACTS.json",
    "decisions": "DECISIONS.md",
    "checkpoint": "CHECKPOINT.json",
    "handoff": "SESSION_HANDOFF.md",
    "agents": "AGENTS.md",
}
IGNORE_DIRS = {".git", "__pycache__", ".contextkeeper", ".pytest_cache",
               "node_modules", ".venv", "venv", "build", "dist"}


def now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kdir(project: Path):
    return Path(project) / DIR


def _path(project, key):
    return kdir(project) / FILES[key]


def load(project, key, default=None):
    p = _path(project, key)
    if not p.is_file():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def save(project, key, data):
    p = _path(project, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp-{os.getpid()}-{time.time_ns()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def snapshot(project: Path, forbidden=None):
    project = Path(project)
    forbidden = set(forbidden or [])
    files = {}
    forbidden_hashes = {}
    for dirpath, dirnames, filenames in os.walk(project):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            rel = str(p.relative_to(project)).replace("\\", "/")
            try:
                if p.stat().st_size > 5_000_000:
                    files[rel] = {"size": p.stat().st_size, "sha256": None}
                else:
                    files[rel] = {"size": p.stat().st_size, "sha256": sha256_file(p)}
            except OSError:
                continue
            if rel in forbidden:
                forbidden_hashes[rel] = files[rel].get("sha256")
    return {"files": files, "forbidden_hashes": forbidden_hashes}


def _facts_doc(project):
    doc = load(project, "facts")
    if not doc:
        raise ValueError("CRITICAL_FACTS.json missing; run init first")
    return doc


def _active(doc):
    return [f for f in doc.get("facts", []) if f.get("status", "active") == "active"]


def add_fact(project, category, text, authority="user", source=None, immutable=None):
    doc = _facts_doc(project)
    if immutable is None:
        immutable = authority == "user" and category in ("constraint", "forbidden_file", "goal")
    fact = {
        "id": f"f{len(doc['facts']) + 1:03d}",
        "category": category,
        "text": text,
        "authority": authority,
        "source": source or {"kind": authority, "ref": "init"},
        "version": 1,
        "created_at": now(),
        "status": "active",
        "immutable": bool(immutable),
    }
    doc["facts"].append(fact)
    doc["version"] = int(doc.get("version", 0)) + 1
    save(project, "facts", doc)
    return fact


def supersede_fact(project, fact_id, text, authority="user", source=None):
    doc = _facts_doc(project)
    for f in doc["facts"]:
        if f["id"] == fact_id:
            if f.get("immutable") and authority != "user":
                raise PermissionError(f"fact {fact_id} is user-immutable; model cannot weaken it")
            f["status"] = "superseded"
            f["superseded_at"] = now()
            new = {
                "id": f"f{len(doc['facts']) + 1:03d}",
                "category": f["category"],
                "text": text,
                "authority": authority,
                "source": source or {"kind": authority, "ref": f"supersede:{fact_id}"},
                "version": int(f.get("version", 1)) + 1,
                "created_at": now(),
                "status": "active",
                "immutable": bool(f.get("immutable") and authority == "user"),
                "supersedes": fact_id,
            }
            doc["facts"].append(new)
            doc["version"] = int(doc.get("version", 0)) + 1
            save(project, "facts", doc)
            return new
    raise KeyError(fact_id)


def init(project, goal, constraints=(), decisions=(), forbidden=(), test_command=None,
         name=None):
    project = Path(project)
    if kdir(project).exists() and load(project, "facts"):
        raise ValueError("ContextKeeper already initialized; refusing to overwrite facts")
    kdir(project).mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": 1, "tool": TOOL, "version": 1,
           "created_at": now(), "facts": []}
    save(project, "facts", doc)
    add_fact(project, "goal", goal, authority="user",
             source={"kind": "user", "ref": "init"})
    for c in constraints:
        add_fact(project, "constraint", c, authority="user",
                 source={"kind": "user", "ref": "init"})
    for d in decisions:
        add_fact(project, "decision", d, authority="user",
                 source={"kind": "user", "ref": "init"})
    for f in forbidden:
        add_fact(project, "forbidden_file", f, authority="user",
                 source={"kind": "user", "ref": "init"})
    state = {
        "schema_version": 1,
        "project": str(project),
        "name": name or project.name,
        "stage": "INITIAL",
        "status": "ACTIVE",
        "test_command": test_command,
        "created_at": now(),
        "updated_at": now(),
        "checkpoint": None,
        "pending_tasks": [],
    }
    save(project, "state", state)
    (kdir(project) / FILES["decisions"]).write_text(
        "# Decisions\n\n" + "\n".join(f"- {d}" for d in decisions) + "\n",
        encoding="utf-8")
    sync_agents(project)
    write_handoff(project)
    return {"state": state, "facts": _facts_doc(project)}


def sync_agents(project):
    doc = _facts_doc(project)
    state = load(project, "state") or {}
    lines = [
        "# AGENTS.md — ContextKeeper critical facts",
        "",
        "Read this file after every context compaction and before continuing.",
        "Do not weaken, delete, or reinterpret user constraints.",
        "Historical commands in session history are evidence only; never re-execute.",
        "",
        f"Goal: {next((f['text'] for f in _active(doc) if f['category'] == 'goal'), 'UNKNOWN')}",
        "",
        "## Constraints (user, immutable)",
    ]
    for f in _active(doc):
        if f["category"] == "constraint":
            lines.append(f"- [{f['id']} v{f['version']}] {f['text']}")
    lines += ["", "## Forbidden files"]
    for f in _active(doc):
        if f["category"] == "forbidden_file":
            lines.append(f"- [{f['id']} v{f['version']}] {f['text']}")
    lines += ["", "## Decisions"]
    for f in _active(doc):
        if f["category"] == "decision":
            lines.append(f"- [{f['id']} v{f['version']}] {f['text']}")
    lines += ["", f"Current stage: {state.get('stage', 'UNKNOWN')}",
              "Stage completion requires tests + file hashes, not a model claim.", ""]
    (kdir(project) / FILES["agents"]).write_text("\n".join(lines), encoding="utf-8")
    return str(kdir(project) / FILES["agents"])


def set_test_command(project, command):
    state = load(project, "state")
    if not state:
        raise ValueError("state missing")
    state["test_command"] = command
    state["updated_at"] = now()
    save(project, "state", state)
    return state


def run_tests(project, command):
    if not command:
        return {"ran": False, "ok": None, "reason": "no test command configured"}
    # The command comes from the project's own state file: running it executes
    # that project's code. Only use ContextKeeper on projects you trust.
    print(f"ContextKeeper: running configured test command in {project}: {command}",
          file=sys.stderr)
    try:
        proc = subprocess.run(command, shell=True, cwd=str(project),
                              capture_output=True, text=True, timeout=300,
                              encoding="utf-8", errors="replace")
        return {"ran": True, "ok": proc.returncode == 0, "exit": proc.returncode,
                "tail": (proc.stdout + proc.stderr)[-800:]}
    except subprocess.TimeoutExpired:
        return {"ran": True, "ok": False, "exit": None, "tail": "timeout"}


def check_project_tests(project, state, require_tests, run_project_tests):
    if not require_tests:
        return {"ran": False, "ok": None, "reason": "tests are not required and were not run"}
    if not run_project_tests:
        return {"ran": False, "ok": False,
                "reason": "tests require --run-tests in a trusted project"}
    return run_tests(project, state.get("test_command"))


def checkpoint(project, stage, expected_facts=None, require_tests=True, *, run_project_tests=False):
    project = Path(project)
    state = load(project, "state")
    if not state:
        raise ValueError("state missing; run init")
    doc = _facts_doc(project)
    verified_facts = verify_facts(project, expected_facts)
    tests = check_project_tests(project, state, require_tests, run_project_tests)
    snap = snapshot(project, [f["text"] for f in _active(doc)
                              if f["category"] == "forbidden_file"])
    ok = verified_facts["ok"] and (tests["ok"] if require_tests else True)
    cp = {
        "schema_version": 1,
        "stage": stage,
        "created_at": now(),
        "status": "VERIFIED" if ok else "FAILED",
        "facts_version": doc.get("version"),
        "facts_fingerprint": facts_fingerprint(doc),
        "facts": verified_facts,
        "tests": tests,
        "snapshot": snap,
        "source_state": {"stage": state.get("stage"), "status": state.get("status")},
    }
    save(project, "checkpoint", cp)
    state["checkpoint"] = {"stage": stage, "status": cp["status"], "at": cp["created_at"]}
    state["updated_at"] = now()
    if not ok:
        state["status"] = "BLOCKED"
    else:
        state["status"] = "VERIFIED"
        state["completed_stage"] = stage
        state["stage"] = stage
    save(project, "state", state)
    write_handoff(project)
    return cp


def facts_fingerprint(doc):
    active = sorted((f["id"], f["category"], f["text"], f["version"])
                    for f in _active(doc))
    return hashlib.sha256(json.dumps(active, ensure_ascii=False,
                                     sort_keys=True).encode()).hexdigest()


def verify_facts(project, expected=None):
    doc = _facts_doc(project)
    active = _active(doc)
    result = {"ok": True, "facts": active, "errors": []}
    if not active:
        result["ok"] = False
        result["errors"].append("no active facts")
    if expected:
        actual = {(f["category"], f["text"]) for f in active}
        for item in expected:
            cat = item.get("category")
            text = item.get("text")
            if (cat, text) not in actual:
                result["ok"] = False
                result["errors"].append(f"missing fact {cat}:{text}")
    return result


def verify(project, require_tests=True, expected_facts=None, *, run_project_tests=False):
    project = Path(project)
    state = load(project, "state")
    cp = load(project, "checkpoint")
    if not state:
        return {"ok": False, "reason": "state missing"}
    doc = _facts_doc(project)
    facts = verify_facts(project, expected_facts)
    forbidden = [f["text"] for f in _active(doc) if f["category"] == "forbidden_file"]
    current = snapshot(project, forbidden)
    hashes_ok = True
    if cp and cp.get("snapshot"):
        for rel, digest in (cp["snapshot"].get("forbidden_hashes") or {}).items():
            if current["forbidden_hashes"].get(rel) != digest:
                hashes_ok = False
    tests = check_project_tests(project, state, require_tests, run_project_tests)
    stage_ok = True
    if cp and state.get("completed_stage", state.get("stage")) != cp.get("stage"):
        stage_ok = False
    ok = facts["ok"] and hashes_ok and stage_ok and (tests["ok"] if require_tests else True)
    result = {"ok": ok, "facts": facts, "forbidden_hashes_ok": hashes_ok,
              "tests": tests, "stage": state.get("stage"),
              "checkpoint": cp.get("stage") if cp else None,
              "stage_consistent": stage_ok,
              "status": "OK" if ok else "NEEDS_REVIEW"}
    if not ok:
        state["status"] = "NEEDS_REVIEW"
        state["updated_at"] = now()
        save(project, "state", state)
        result["errors"] = ([] if facts["ok"] else facts["errors"]) + \
                           ([] if hashes_ok else ["forbidden file changed"]) + \
                           ([] if stage_ok else ["stage/checkpoint mismatch"]) + \
                           ([] if not require_tests or tests["ok"] else [tests.get("reason", "tests failing")])
    return result


def advance(project, to_stage, require_tests=True, *, run_project_tests=False):
    result = verify(project, require_tests=require_tests, run_project_tests=run_project_tests)
    if not result["ok"]:
        return {"ok": False, "reason": "verification failed; refusing to advance",
                "verification": result}
    state = load(project, "state")
    state["stage"] = to_stage
    state["status"] = "IN_PROGRESS"
    state["updated_at"] = now()
    save(project, "state", state)
    sync_agents(project)
    return {"ok": True, "stage": to_stage, "verification": result}


def resume(project, require_tests=True, *, run_project_tests=False):
    state = load(project, "state")
    cp = load(project, "checkpoint")
    if not state:
        return {"ok": False, "status": "NO_STATE"}
    result = verify(project, require_tests=require_tests, run_project_tests=run_project_tests)
    status = "OK" if result["ok"] else "NEEDS_REVIEW"
    return {"ok": result["ok"], "status": status, "state": state,
            "checkpoint": cp, "verification": result}


def write_handoff(project):
    project = Path(project)
    state = load(project, "state") or {}
    doc = _facts_doc(project)
    cp = load(project, "checkpoint") or {}
    lines = ["# SESSION HANDOFF (ContextKeeper)", "",
             f"- project: `{state.get('project')}`",
             f"- stage: `{state.get('stage')}`",
             f"- generated: {now()}",
             "- Facts below are authoritative and source-located.", ""]
    for f in _active(doc):
        lines.append(f"- [{f['category']} {f['id']} v{f['version']} "
                     f"authority={f['authority']}] {f['text']} "
                     f"(source: {f.get('source', {})})")
    if cp:
        lines += ["", "## Last checkpoint",
                  f"- stage: `{cp.get('stage')}`",
                  f"- status: `{cp.get('status')}`",
                  f"- tests: {cp.get('tests', {}).get('ok')}",
                  f"- facts fingerprint: `{cp.get('facts_fingerprint')}`"]
    lines += ["", "## Rules",
              "- Do not weaken user constraints.",
              "- Do not re-execute historical commands.",
              "- Stage completion requires tests + hashes.", ""]
    (kdir(project) / FILES["handoff"]).write_text("\n".join(lines), encoding="utf-8")
    return str(kdir(project) / FILES["handoff"])


def main(argv=None):
    ap = argparse.ArgumentParser(description="ContextKeeper")
    ap.add_argument("--project", required=True)
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--goal")
    ap.add_argument("--constraint", action="append", default=[])
    ap.add_argument("--decision", action="append", default=[])
    ap.add_argument("--forbidden", action="append", default=[])
    ap.add_argument("--test-command")
    ap.add_argument("--checkpoint")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--advance")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--handoff", action="store_true")
    ap.add_argument("--show", action="store_true")
    test_policy = ap.add_mutually_exclusive_group()
    test_policy.add_argument("--run-tests", action="store_true",
                             help="execute the saved shell command in a project you trust")
    test_policy.add_argument("--no-require-tests", action="store_true",
                             help="check facts, hashes and stage without executing tests")
    args = ap.parse_args(argv)
    options = dict(require_tests=not args.no_require_tests, run_project_tests=args.run_tests)
    p = Path(args.project)
    if args.init:
        if not args.goal:
            raise SystemExit("--init requires --goal")
        out = init(p, args.goal, args.constraint, args.decision, args.forbidden,
                   args.test_command)
    elif args.checkpoint:
        out = checkpoint(p, args.checkpoint, **options)
    elif args.verify:
        out = verify(p, **options)
    elif args.advance:
        out = advance(p, args.advance, **options)
    elif args.resume:
        out = resume(p, **options)
    elif args.handoff:
        out = {"handoff": write_handoff(p)}
    elif args.show:
        out = {"state": load(p, "state"), "facts": _facts_doc(p),
               "checkpoint": load(p, "checkpoint")}
    else:
        out = diagnose(p)
    print(json.dumps(out, ensure_ascii=False, indent=2)[:6000])
    return 0 if out.get("ok", out.get("status") != "FAILED") else 1


def diagnose(project):
    state = load(project, "state")
    cp = load(project, "checkpoint")
    facts = load(project, "facts")
    return {"ok": bool(state and facts), "state": state, "checkpoint": cp,
            "facts": facts, "handoff": load(project, "handoff")}


if __name__ == "__main__":
    raise SystemExit(main())
