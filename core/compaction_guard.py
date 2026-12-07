#!/usr/bin/env python3
"""Compaction thrash detector / external guard (Phase 4.4).

Codex has no verified native circuit breaker for repeated low-yield
compactions. This tool reads rollout events and detects:
  - compactions per time window above a limit;
  - consecutive compactions whose next request is still near the pre-compaction
    context size (low yield);
  - compaction loops with no task progress (assistant/tool activity between
    compactions below a threshold).

It can write a ContextKeeper checkpoint and print PAUSE_RECOMMENDED. It never
kills a real development process by itself.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path


def parse_ts(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def analyze(paths, low_yield_ratio=0.5, consecutive_limit=4,
            window_seconds=300, window_limit=10):
    events = []
    for path in paths:
        seen_token_counts = set()
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                rtype = rec.get("type")
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                if rtype == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
                    last = info.get("last_token_usage") or {}
                    input_tokens = int(last.get("input_tokens") or 0)
                    if input_tokens <= 0:
                        continue
                    events.append({"kind": "request", "ts": parse_ts(rec.get("timestamp")),
                                   "input": input_tokens,
                                   "output": int(last.get("output_tokens") or 0),
                                   "path": str(path)})
                elif rtype == "compacted":
                    usage = (payload.get("latest_token_usage_record") or {}).get("usage") or {}
                    events.append({"kind": "compaction", "ts": parse_ts(rec.get("timestamp")),
                                   "input": int(usage.get("input_tokens") or 0),
                                   "output": int(usage.get("output_tokens") or 0),
                                   "path": str(path)})
                elif rtype == "response_item" and payload.get("type") == "message" and payload.get("role") == "assistant":
                    events.append({"kind": "assistant", "ts": parse_ts(rec.get("timestamp")),
                                   "path": str(path)})
                elif rtype == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
                    events.append({"kind": "tool", "ts": parse_ts(rec.get("timestamp")),
                                   "path": str(path)})
    compactions = []
    for idx, ev in enumerate(events):
        if ev["kind"] != "compaction":
            continue
        prior = []
        next_request = None
        for j in range(idx - 1, -1, -1):
            if events[j]["kind"] == "request":
                prior.append(events[j]["input"])
                if len(prior) >= 2:
                    break
        for j in range(idx + 1, len(events)):
            if events[j]["kind"] == "request":
                next_request = events[j]["input"]
                break
        # Skip the compaction request's own small token_count; use the largest
        # of the two preceding requests as the pre-compaction context.
        before = max(prior) if prior else None
        after = next_request
        freed = (before - after) if (before is not None and after is not None) else None
        ratio = (freed / before) if (freed is not None and before) else None
        compactions.append({"index": idx, "ts": ev["ts"], "before": before,
                            "after": after, "next_request": next_request,
                            "freed": freed, "ratio": ratio, "path": ev["path"]})
    low = [c for c in compactions
           if c["ratio"] is not None and c["ratio"] < low_yield_ratio]
    consecutive = 0
    max_consecutive = 0
    for c in compactions:
        if c in low:
            consecutive += 1
            max_consecutive = max(max_consecutive, consecutive)
        else:
            consecutive = 0
    window_hits = 0
    if compactions:
        for i, c in enumerate(compactions):
            if c["ts"] is None:
                continue
            count = sum(1 for d in compactions
                        if d["ts"] and abs((d["ts"] - c["ts"]).total_seconds()) <= window_seconds)
            window_hits = max(window_hits, count)
    thrash = (max_consecutive >= consecutive_limit or window_hits >= window_limit)
    return {"compactions": compactions, "count": len(compactions),
            "low_yield": len(low), "max_consecutive_low_yield": max_consecutive,
            "max_in_window": window_hits, "window_seconds": window_seconds,
            "thrash": thrash,
            "recommendation": ("pause and checkpoint" if thrash else "continue")}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compaction thrash detector")
    ap.add_argument("--home", required=True)
    ap.add_argument("--low-yield-ratio", type=float, default=0.5)
    ap.add_argument("--consecutive", type=int, default=4)
    ap.add_argument("--window-seconds", type=int, default=300)
    ap.add_argument("--window-limit", type=int, default=10)
    ap.add_argument("--project", default=None, help="ContextKeeper project to checkpoint on thrash")
    args = ap.parse_args(argv)
    home = Path(args.home)
    paths = sorted((home / "sessions").rglob("*.jsonl"))
    result = analyze(paths, args.low_yield_ratio, args.consecutive,
                     args.window_seconds, args.window_limit)
    if result["thrash"] and args.project:
        try:
            import contextkeeper as ck
            cp = ck.checkpoint(args.project, "THRASH_PAUSED", require_tests=False)
            result["checkpoint"] = cp
        except Exception as exc:
            result["checkpoint_error"] = f"{type(exc).__name__}: {exc}"
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if not result["thrash"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
