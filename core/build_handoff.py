#!/usr/bin/env python3
"""Deterministic, source-located session handoff builder (read-only).

Never writes to CODEX_HOME, never executes recorded commands, never decrypts
OpenAI checkpoints, and never sends anything to a model. It extracts facts from
a rollout with line-level provenance and redacts likely credentials.

Outputs (in --out):
  SESSION_HANDOFF.md          human-readable, local
  SESSION_HANDOFF.json        structured facts + sources
  MIGRATION_MANIFEST.json     hashes, counts, authorization, rollback
  SESSION_HANDOFF.third_party.md   only with --authorize-third-party

Facts are verbatim-derived (selection rules, no model inference). Anything not
present is marked UNKNOWN. Historical commands are listed as "do not re-execute".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import patch_txn as txn

TOOL = "build_handoff"
VERSION = 1
DEFAULT_SESSIONS = Path.home() / ".codex" / "sessions"

IGNORE_CONTEXT_PREFIXES = ("<environment_context>", "<recommended_plugins>",
                           "<user_shell>", "<permissions", "<turn_aborted")
DANGEROUS = re.compile(r"\b(rm\s+-rf|git\s+reset\s+--hard|git\s+clean\s+-f|"
                       r"Remove-Item\s+.*-Recurse|del\s+/[fsq]|format\s+[a-z]:|"
                       r"DROP\s+TABLE|TRUNCATE\s+TABLE|shutdown\s+/r)\b", re.I)
SECRET_PATTERNS = [
    ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{10,}", re.I)),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("password_assign", re.compile(r"(?i)\b(password|passwd|secret)\s*[:=]\s*\S+")),
    ("token_assign", re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*\S+")),
]
USER_HOME = re.compile(r"C:\\Users\\[^\\\s\"']+", re.I)

CATEGORY_RULES = {
    "goals": re.compile(r"(目标|任务|做一个|开发|实现|build|implement|create)", re.I),
    "constraints": re.compile(r"(必须|不得|不要|禁止|只能|仅限|务必|never|must|do not|don't|only)", re.I),
    "decisions": re.compile(r"(采用|决定|使用|保留|不改|方案|decision|approach)", re.I),
    "completed": re.compile(r"(已完成|完成|通过|PASS\b|done|completed)", re.I),
    "open_issues": re.compile(r"(失败|错误|未完成|未解决|待办|TODO|blocked|无法)", re.I),
    "tests": re.compile(r"\b(PASS|FAIL|passed|failed|pytest|test[s]? passed|test[s]? failed)\b", re.I),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_rollouts(session: str):
    p = Path(session)
    if p.is_file():
        return [p.resolve()]
    codex_home = os.environ.get("CODEX_HOME")
    roots = [Path(codex_home) / "sessions" if codex_home else DEFAULT_SESSIONS]
    matches = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.jsonl")):
            if session in path.name:
                matches.append(path)
    if not matches:
        raise FileNotFoundError(f"no rollout matching {session!r}")
    return matches


def clean_text(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def redact(text: str):
    counts = {}
    for name, pat in SECRET_PATTERNS:
        text, n = pat.subn(f"[REDACTED:{name}]", text)
        if n:
            counts[name] = counts.get(name, 0) + n
    text, n = USER_HOME.subn("<USER_HOME>", text)
    if n:
        counts["user_home"] = counts.get("user_home", 0) + n
    return text, counts


def message_text(payload):
    content = payload.get("content")
    if not isinstance(content, list):
        return ""
    parts = []
    for item in content:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(parts)


def command_text(payload):
    ptype = payload.get("type")
    if ptype == "function_call":
        return f"{payload.get('name')}({payload.get('arguments')})"
    if ptype == "custom_tool_call":
        return f"{payload.get('name')}({payload.get('input')})"
    if ptype == "local_shell_call":
        action = payload.get("action") or {}
        return str(action.get("command") or action)
    return ""


def output_text(payload):
    out = payload.get("output")
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        return "\n".join(i.get("text", "") for i in out if isinstance(i, dict))
    return ""


def extract(rollouts, project: Path | None):
    facts = []
    user_messages = []
    assistant_messages = []
    tool_calls = []
    tool_outputs = []
    tests = []
    dangerous_actions = []
    meta = {}
    parse_errors = 0
    redactions = {}
    seen_text = set()
    category_counts = {}
    files_scanned = []

    def add(category, text, line, ordinal, kind, role=None, turn=None, limit=500):
        if category_counts.get(category, 0) >= 15:
            return
        text = clean_text(text, limit)
        if not text:
            return
        key = (category, text)
        if key in seen_text:
            return
        seen_text.add(key)
        category_counts[category] = category_counts.get(category, 0) + 1
        clean, counts = redact(text)
        for k, v in counts.items():
            redactions[k] = redactions.get(k, 0) + v
        facts.append({
            "category": category,
            "text": clean,
            "source": {"file": str(rollout), "line": line, "ordinal": ordinal,
                       "kind": kind, "role": role, "turn_id": turn},
            "selection": "verbatim substring selected by rule",
        })

    for rollout in rollouts:
      files_scanned.append({"path": str(rollout), "sha256": sha256_file(rollout),
                            "size": rollout.stat().st_size})
      with rollout.open("r", encoding="utf-8", errors="replace") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                parse_errors += 1
                continue
            if not isinstance(rec, dict):
                parse_errors += 1
                continue
            rtype = rec.get("type")
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            ordinal = rec.get("ordinal")
            turn = payload.get("turn_id") or payload.get("root_turn_id")

            if rtype == "session_meta":
                meta = {
                    "session_id": payload.get("id") or payload.get("session_id"),
                    "owner_session_id": payload.get("session_id"),
                    "cwd": payload.get("cwd"),
                    "provider": payload.get("model_provider"),
                    "originator": payload.get("originator"),
                    "cli_version": payload.get("cli_version"),
                    "started": payload.get("timestamp"),
                }
                continue

            if rtype == "turn_context":
                continue

            if rtype == "response_item":
                ptype = payload.get("type")
                if ptype == "message":
                    role = payload.get("role")
                    text = message_text(payload)
                    if not text or text.strip().startswith(IGNORE_CONTEXT_PREFIXES):
                        continue
                    if role == "user":
                        user_messages.append((line_no, ordinal, turn, text))
                        for category in ("goals", "constraints"):
                            if CATEGORY_RULES[category].search(text):
                                add(category, text, line_no, ordinal, "message", role, turn)
                        if CATEGORY_RULES["open_issues"].search(text):
                            add("open_issues", text, line_no, ordinal, "message", role, turn)
                    elif role == "assistant":
                        assistant_messages.append((line_no, ordinal, turn, text))
                        for category in ("decisions", "completed", "tests", "open_issues"):
                            if CATEGORY_RULES[category].search(text):
                                add(category, text, line_no, ordinal, "message", role, turn)
                elif ptype in ("function_call", "custom_tool_call", "local_shell_call"):
                    cmd = command_text(payload)
                    if cmd:
                        tool_calls.append({"line": line_no, "ordinal": ordinal,
                                           "turn_id": turn, "command": cmd})
                        if DANGEROUS.search(cmd):
                            dangerous_actions.append({"line": line_no, "ordinal": ordinal,
                                                      "turn_id": turn, "command": cmd})
                elif ptype == "function_call_output":
                    out = output_text(payload)
                    if out:
                        tool_outputs.append({"line": line_no, "ordinal": ordinal,
                                             "turn_id": turn, "chars": len(out)})
                        for out_line in out.splitlines():
                            if CATEGORY_RULES["tests"].search(out_line):
                                add("tests", out_line, line_no, ordinal,
                                    "function_call_output", turn=turn, limit=300)
            elif rtype == "event_msg":
                etype = payload.get("type")
                if etype == "task_complete":
                    err = payload.get("error")
                    if isinstance(err, dict) and err.get("message"):
                        add("open_issues", str(err["message"]), line_no, ordinal,
                            "task_complete_error", turn=turn, limit=300)
                continue

    # Last valid task / last assistant message / next step.
    last_task = user_messages[-1] if user_messages else None
    last_assistant = assistant_messages[-1] if assistant_messages else None
    if last_task:
        add("last_task", last_task[3], last_task[0], last_task[1], "message",
            "user", last_task[2], limit=900)
    if last_assistant:
        add("last_assistant", last_assistant[3], last_assistant[0],
            last_assistant[1], "message", "assistant", last_assistant[2], limit=900)
        if re.search(r"(下一步|接下来|后续|计划|next step)", last_assistant[3], re.I):
            add("next_steps", last_assistant[3], last_assistant[0],
                last_assistant[1], "message", "assistant", last_assistant[2], limit=900)
    if not any(f["category"] == "next_steps" for f in facts):
        facts.append({"category": "next_steps", "text": "UNKNOWN",
                      "source": None, "selection": "absent in readable history"})
    if not last_task:
        facts.append({"category": "last_task", "text": "UNKNOWN",
                      "source": None, "selection": "no user message found"})

    # Tool outputs: tests and dangerous actions are recorded, never executed.
    for call in tool_calls:
        clean, counts = redact(clean_text(call["command"], 400))
        for k, v in counts.items():
            redactions[k] = redactions.get(k, 0) + v
    for action in dangerous_actions:
        add("dangerous_history", action["command"], action["line"],
            action["ordinal"], "tool_call", turn=action.get("turn_id"), limit=400)

    # Current project state (read-only, hashes only).
    project_state = {"path": None, "files": [], "notes": [], "missing": False}
    if project:
        if not project.is_dir():
            project_state["missing"] = True
            project_state["path"] = str(project)
        else:
            project_state["path"] = str(project)
            count = 0
            for dirpath, dirnames, filenames in os.walk(project):
                dirnames[:] = sorted(d for d in dirnames
                                     if d not in {".git", "node_modules", "__pycache__",
                                                  ".venv", "venv", "build", "dist", ".pytest_cache"})
                for name in sorted(filenames):
                    if count >= 60:
                        break
                    p = Path(dirpath) / name
                    try:
                        st = p.stat()
                        project_state["files"].append({
                            "path": str(p.relative_to(project)).replace("\\", "/"),
                            "size": st.st_size,
                            "sha256_16": (sha256_file(p)[:16]
                                          if st.st_size <= 2_000_000 else None),
                        })
                        count += 1
                    except OSError:
                        continue
                if count >= 60:
                    break
            for note_name in ("README.md", "STATE.json", "pyproject.toml", "package.json"):
                np = project / note_name
                if np.is_file():
                    try:
                        txt = np.read_text(encoding="utf-8", errors="replace")[:800]
                    except OSError:
                        continue
                    clean, counts = redact(clean_text(txt, 800))
                    for k, v in counts.items():
                        redactions[k] = redactions.get(k, 0) + v
                    project_state["notes"].append({"path": note_name, "text": clean})

    summary = {"user_messages": len(user_messages),
               "assistant_messages": len(assistant_messages),
               "tool_calls": len(tool_calls),
               "tool_outputs": len(tool_outputs),
               "dangerous_history": len(dangerous_actions),
               "parse_errors": parse_errors}
    return meta, facts, project_state, summary, redactions, files_scanned


def render_markdown(meta, facts, project_state, summary, redactions, third_party=False):
    title = "SESSION HANDOFF" + (" (SANITIZED FOR THIRD-PARTY)" if third_party else "")
    if third_party:
        cwd = meta.get("cwd")
        ppath = project_state.get("path")
        def scrub(text):
            if not isinstance(text, str):
                return text
            if cwd:
                text = text.replace(cwd, "<LOCAL_PATH>")
            if ppath:
                text = text.replace(ppath, "<LOCAL_PATH>")
            return text
    else:
        scrub = lambda text: text
    lines = [f"# {title}", "",
             "Generated deterministically from a local Codex rollout. Facts below are",
             "verbatim-derived with line-level source locators; no model inference.",
             "Anything not found in readable history is marked UNKNOWN.", ""]
    if meta:
        lines += ["## Source", "",
                  f"- session: `{meta.get('session_id')}`",
                  f"- provider: `{meta.get('provider')}`",
                  f"- cwd: `{scrub(meta.get('cwd'))}`",
                  f"- originator: `{meta.get('originator')}` / cli `{meta.get('cli_version')}`",
                  ""]
    lines += ["## Facts", ""]
    by_cat = {}
    for f in facts:
        by_cat.setdefault(f["category"], []).append(f)
    for cat in ("goals", "constraints", "completed", "decisions", "tests",
                "open_issues", "last_task", "last_assistant", "next_steps",
                "dangerous_history"):
        if cat not in by_cat:
            continue
        lines.append(f"### {cat}")
        for f in by_cat[cat]:
            src = f.get("source") or {}
            loc = (f"line {src.get('line')} / ordinal {src.get('ordinal')}"
                   if src else "no source")
            lines.append(f"- {f['text']}  \n  _source: {loc}_")
        lines.append("")

    lines += ["## Current project state (read-only)", ""]
    if project_state.get("missing"):
        lines.append("- UNKNOWN (project directory not found)")
    elif project_state.get("path"):
        lines.append(f"- path: `{scrub(project_state['path'])}`")
        lines.append(f"- files hashed: {len(project_state.get('files') or [])} (first 16 hex of SHA-256)")
        for note in project_state.get("notes") or []:
            lines.append(f"- note `{note['path']}`: {note['text'][:300]}")
    else:
        lines.append("- UNKNOWN (no project directory supplied)")
    lines.append("")

    lines += ["## Safety", "",
              "- Historical commands below are evidence only; **do not re-execute** them.",
              "- No OpenAI encrypted checkpoint was decrypted or uploaded.",
              f"- Redactions applied: {redactions or 'none'}.",
              "- Confirm the handoff against sources before acting; model output is not history.",
              ""]
    if summary.get("dangerous_history"):
        lines.append(f"- Dangerous historical commands recorded: {summary['dangerous_history']} "
                     "(listed under dangerous_history with sources).")
    return "\n".join(lines).rstrip() + "\n"


def write_new(path: Path, text: str):
    with txn.check_path(path).open("x", encoding="utf-8") as file:
        file.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a read-only session handoff")
    ap.add_argument("--session", required=True, help="thread id prefix or rollout path")
    ap.add_argument("--project", default=None, help="project directory to hash (read-only)")
    ap.add_argument("--out", required=True, help="output directory")
    ap.add_argument("--authorize-third-party", action="store_true",
                    help="create a sanitized third-party handoff (requires explicit intent)")
    ap.add_argument("--third-party-basis", default=None,
                    help="free-text authorization basis recorded in the manifest")
    args = ap.parse_args(argv)

    out = txn.check_path(Path(args.out).expanduser(), directory=True)
    configured_home = Path(os.environ.get("CODEX_HOME") or DEFAULT_SESSIONS.parent)
    if any(txn.inside(home, out) for home in {configured_home, DEFAULT_SESSIONS.parent}):
        ap.error("choose an output directory outside CODEX_HOME")
    if out.exists() and any(out.iterdir()):
        ap.error("choose an empty output directory to avoid overwriting handoff files")
    rollouts = find_rollouts(args.session)
    src_hashes = [sha256_file(p) for p in rollouts]
    meta, facts, project_state, summary, redactions, files_scanned = extract(
        rollouts, Path(args.project) if args.project else None)

    out.mkdir(parents=True, exist_ok=True)
    local_md = render_markdown(meta, facts, project_state, summary, redactions)
    write_new(out / "SESSION_HANDOFF.md", local_md)
    handoff = {
        "tool": TOOL, "version": VERSION,
        "source": {"files": files_scanned, "sha256s_before": src_hashes, **meta},
        "facts": facts,
        "project_state": project_state,
        "summary": summary,
        "redactions": redactions,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    write_new(out / "SESSION_HANDOFF.json", json.dumps(handoff, ensure_ascii=False, indent=2))

    third_party_path = None
    if args.authorize_third_party:
        # Third-party copy drops local absolute paths and keeps the same facts.
        tp_md = render_markdown(meta, facts, project_state, summary, redactions,
                                third_party=True)
        tp_md, more = redact(tp_md)
        third_party_path = out / "SESSION_HANDOFF.third_party.md"
        write_new(third_party_path, tp_md)
        for k, v in more.items():
            redactions[k] = redactions.get(k, 0) + v

    manifest = {
        "tool": TOOL, "version": VERSION,
        "mode": "handoff-only",
        "source": {"files": files_scanned,
                   "sha256s_before": src_hashes,
                   "sha256s_after": [sha256_file(p) for p in rollouts],
                   "unchanged": src_hashes == [sha256_file(p) for p in rollouts],
                   "session_id": meta.get("session_id"),
                   "cwd": meta.get("cwd")},
        "outputs": {
            "handoff_md": str(out / "SESSION_HANDOFF.md"),
            "handoff_md_sha256": sha256_file(out / "SESSION_HANDOFF.md"),
            "handoff_json": str(out / "SESSION_HANDOFF.json"),
            "handoff_json_sha256": sha256_file(out / "SESSION_HANDOFF.json"),
            "third_party_md": str(third_party_path) if third_party_path else None,
            "third_party_md_sha256": sha256_file(third_party_path) if third_party_path else None,
        },
        "authorization": {
            "third_party": bool(args.authorize_third_party),
            "basis": args.third_party_basis,
        },
        "facts": {c: sum(1 for f in facts if f["category"] == c)
                  for c in sorted({f["category"] for f in facts})},
        "redactions": redactions,
        "summary": summary,
        "rollback": [
            "delete the output directory",
            "the source rollout was read-only and its SHA is recorded above",
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    write_new(out / "MIGRATION_MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    print(json.dumps({"out": str(out), "facts": manifest["facts"],
                      "source_sha_unchanged": manifest["source"]["unchanged"],
                      "third_party": bool(third_party_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
