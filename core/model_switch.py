#!/usr/bin/env python3
"""AgentCRKit guarded model switch.

Switches Codex's model through Magpie, restores the config keys Magpie drops
(``model_provider`` / ``model_catalog_json``), validates the result, optionally
probes the real upstream route, and records a secret-free switch ledger.

Default mode changes config and the model. The probe is opt-in because it makes
one small real model call.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config_repair_v2 as vault  # noqa: E402

TOOL = "AgentCRKit-ModelSwitch"
VERSION = "1.1.0"
PROBE_TEXT = "AGENTCRKIT-SWITCH-PROBE-OK"
PROBE_PROMPT = f"Reply with exactly {PROBE_TEXT} and nothing else. Do not run commands."
DEFAULT_CATALOG = "magpie-desktop-models.json"
PROVIDER_MODES = ("auto", "openai", "magpie")

# Provider-prefixed slugs are what Magpie's gateway routes on. The bare alias is
# resolved here so the caller never has to remember the full id.
ALIASES = {
    "gpt": "codex/gpt-6.2-sol",
    "deepseek": "commandcode/deepseek/deepseek-v4.1-flash-fast",
}


class SwitchError(RuntimeError):
    pass


class ConcurrentWriteError(SwitchError):
    """Another writer changed a file between our read and our write."""


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def data_sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def file_sha_opt(path: Path) -> str | None:
    try:
        return data_sha(path.read_bytes())
    except FileNotFoundError:
        return None


def write_checked(path: Path, data: bytes, expected_sha: str | None):
    """Write only if the file still matches expected_sha (None = must be absent)."""
    current = path.read_bytes() if path.is_file() else None
    current_sha = data_sha(current)
    if current_sha != expected_sha:
        raise ConcurrentWriteError(
            f"{path.name} changed by another writer (expected "
            f"{expected_sha[:8] if expected_sha else 'absent'}, found "
            f"{current_sha[:8] if current_sha else 'absent'})")
    vault._write_atomic(path, data)
    actual = file_sha_opt(path)
    wanted = data_sha(data)
    if actual != wanted:
        raise SwitchError(f"{path.name} verification failed after write "
                          f"(expected {wanted[:8] if wanted else 'absent'}, found "
                          f"{actual[:8] if actual else 'absent'})")


def resolve_target(target: str) -> str:
    value = (target or "").strip()
    if not value:
        raise SwitchError("target model is empty")
    alias = ALIASES.get(value.lower())
    if alias:
        return alias
    if "/" in value:
        return value
    raise SwitchError(f"unknown target {value!r}; use gpt, deepseek, or a provider/model id")


def provider_for_model(model: str) -> str | None:
    prefix = model.split("/", 1)[0] if "/" in model else ""
    return prefix or None


def served_for_model(model: str) -> str:
    return model.split("/", 1)[1] if "/" in model else model


def wait_config_stable(home: Path, timeout: float = 2.5, interval: float = 0.15) -> str:
    """Wait until config.toml stops changing (Magpie may rewrite after the CLI returns)."""
    config = home / "config.toml"
    deadline = time.time() + timeout
    last = None
    same = 0
    while time.time() < deadline:
        try:
            digest = vault.sha256(config)
        except OSError:
            time.sleep(interval)
            continue
        if digest == last:
            same += 1
            if same >= 2:
                return digest
        else:
            last = digest
            same = 0
        time.sleep(interval)
    if last is None:
        raise SwitchError("config.toml is unreadable")
    return last


def catalog_models(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SwitchError(f"model catalog unreadable: {type(exc).__name__}: {exc}")
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list) or not models:
        raise SwitchError("model catalog has no models list")
    slugs = []
    for item in models:
        if not isinstance(item, dict):
            continue
        for key in ("slug", "id", "model", "name"):
            value = item.get(key)
            if isinstance(value, str):
                slugs.append(value)
    if not slugs:
        raise SwitchError("model catalog has no model identifiers")
    return slugs


def catalog_has_model(slugs: list[str], model: str) -> bool:
    if model in slugs:
        return True
    return any(model in slug or slug in model for slug in slugs)


def _lkg_catalog(home: Path) -> Path | None:
    for item in vault.find_lkg(home):
        meta = item["manifest"].get("catalog") or {}
        name = meta.get("name")
        if not name:
            continue
        src = Path(item["path"]) / name
        if src.is_file():
            return src
    return None


def ensure_catalog(home: Path, lines, model: str, changes: list[str],
                   write_log: list[dict] | None = None) -> Path:
    """Ensure the referenced catalog exists, is valid JSON, and lists the target model."""
    rel = vault.get_value(lines, "model_catalog_json")
    target = vault.catalog_path(home, rel) if rel else home / DEFAULT_CATALOG
    if target is None:
        target = home / DEFAULT_CATALOG
    need = not target.is_file()
    if not need:
        try:
            slugs = catalog_models(target)
        except SwitchError:
            need = True
            slugs = []
    if need:
        src = _lkg_catalog(home)
        if src is None:
            raise SwitchError("model catalog is missing and no verified LKG catalog is available")
        before = file_sha_opt(target)
        payload = src.read_bytes()
        write_checked(target, payload, before)
        if write_log is not None:
            write_log.append({"path": str(target), "beforeSha256": before,
                              "afterSha256": data_sha(payload)})
        changes.append(f"restore model catalog {target.name} from LKG")
        slugs = catalog_models(target)
    if not rel:
        vault._set_top(lines, "model_catalog_json", target.name if target.parent == home else str(target))
        changes.append("add model_catalog_json")
    if not catalog_has_model(slugs, model):
        raise SwitchError(f"model catalog {target.name} does not contain {model}")
    return target


def ensure_unsupported_capability(lines, provider: str, changes: list[str]):
    info = vault.provider_info(lines, provider)
    if not info["exists"]:
        raise SwitchError(f"provider section [model_providers.{provider}] is missing; refusing to invent it")
    marker = f"[model_providers.{provider}.capabilities]"
    idx = None
    for i, line in enumerate(lines):
        if line.strip() == marker:
            idx = i
            break
    if idx is None:
        lines += ["", marker, 'remote_compaction = "unsupported"']
        changes.append(f"add {provider}.capabilities.remote_compaction=unsupported")
        return
    for i in range(idx + 1, len(lines)):
        if lines[i].strip().startswith("["):
            break
        if re.match(r"^\s*remote_compaction\s*=", lines[i]):
            if "unsupported" not in lines[i]:
                lines[i] = 'remote_compaction = "unsupported"'
                changes.append(f"set {provider}.remote_compaction=unsupported")
            return
    lines.insert(idx + 1, 'remote_compaction = "unsupported"')
    changes.append(f"add {provider}.remote_compaction=unsupported")


def normalize_config(home: Path, provider: str = "openai", model: str | None = None,
                     validator=None, expected_sha: str | None = None,
                     write_log: list[dict] | None = None) -> dict:
    """Restore the keys Magpie drops and validate the config before writing it."""
    config = home / "config.toml"
    if not config.is_file():
        raise SwitchError("config.toml is missing")
    if expected_sha is None:
        expected_sha = file_sha_opt(config)
    lines, eol = vault.read_lines(config)
    model = model or vault.get_value(lines, "model")
    if not model:
        raise SwitchError("config.toml has no model")
    if provider not in ("openai", "magpie"):
        raise SwitchError(f"unsupported provider mode {provider!r}")
    changes: list[str] = []

    current = vault.get_value(lines, "model_provider")
    if current != provider:
        vault._set_top(lines, "model_provider", provider)
        changes.append(f"model_provider {current or '(default)'} -> {provider}")
    if provider == "magpie":
        ensure_unsupported_capability(lines, provider, changes)

    catalog = ensure_catalog(home, lines, model, changes, write_log)

    text = "\n".join(lines) + eol
    validate = validator or vault.doctor_config_parse
    parse = validate(home, text, catalog)
    if not parse.get("ok"):
        raise SwitchError(f"proposed config failed validation: {parse}")
    payload = text.encode("utf-8")
    write_checked(config, payload, expected_sha)
    after_sha = data_sha(payload)
    if write_log is not None:
        write_log.append({"path": str(config), "beforeSha256": expected_sha,
                          "afterSha256": after_sha})
    return {"changes": changes, "catalog": str(catalog), "parse": parse,
            "model": model, "provider": provider, "text": text,
            "configSha256": after_sha}


def run_magpie(model: str, timeout: int = 60) -> dict:
    exe = shutil.which("magpie")
    if not exe:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "magpie" / "magpie.exe"
        if candidate.is_file():
            exe = str(candidate)
    if not exe:
        raise SwitchError("magpie CLI not found in PATH")
    proc = subprocess.run([exe, "codex", "model", model], capture_output=True, text=True,
                          timeout=timeout, encoding="utf-8", errors="replace")
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        raise SwitchError(f"magpie switch failed (exit {proc.returncode}): {output[:500]}")
    return {"command": [exe, "codex", "model", model], "output": output}


def gateway_listening(host: str = "127.0.0.1", port: int = 3425, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def thread_snapshot(home: Path) -> dict | None:
    db = home / "state_5.sqlite"
    if not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            rows = list(con.execute("select id, model_provider from threads"))
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    providers = {row[0]: row[1] for row in rows}
    counts: dict[str, int] = {}
    for value in providers.values():
        key = value or "(null)"
        counts[key] = counts.get(key, 0) + 1
    return {"count": len(providers), "counts": counts, "threads": providers}


def thread_migrations(before: dict | None, after: dict | None) -> list[dict]:
    if not before or not after or "threads" not in before or "threads" not in after:
        return []
    old, new = before["threads"], after["threads"]
    changed = []
    for thread_id, provider in old.items():
        if thread_id in new and new[thread_id] != provider:
            changed.append({"id": thread_id, "from": provider, "to": new[thread_id]})
    return changed


def magpie_data_dir() -> Path | None:
    exe = shutil.which("magpie")
    if exe:
        try:
            proc = subprocess.run([exe, "data"], capture_output=True, text=True, timeout=20,
                                  encoding="utf-8", errors="replace")
            match = re.search(r"^files:\s*(.+)$", proc.stdout, re.MULTILINE)
            if match:
                return Path(match.group(1).strip())
        except (OSError, subprocess.SubprocessError):
            pass
    fallback = Path.home() / ".config" / "magpie"
    return fallback if fallback.is_dir() else None


def _recent_usage_lines(path: Path, limit: int = 400) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def usage_timestamp(record: dict) -> float | None:
    value = record.get("t")
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def find_usage(session_id: str | None, since: float, timeout: float = 8.0) -> dict | None:
    """Return a codex usage record for this exact session, created after ``since``.

    No session id means no reliable association: return None instead of guessing
    from the tail of the log.
    """
    if not session_id:
        return None
    data = magpie_data_dir()
    if not data:
        return None
    path = data / "usage.jsonl"
    deadline = time.time() + timeout
    while True:
        for record in reversed(_recent_usage_lines(path)):
            if record.get("agent") != "codex" or record.get("session") != session_id:
                continue
            stamp = usage_timestamp(record)
            if stamp is None or stamp < since:
                continue
            return record
        if time.time() >= deadline:
            return None
        time.sleep(0.25)


def probe_route(home: Path, model: str, timeout: int = 180) -> dict:
    codex = shutil.which("codex")
    if not codex:
        return {"ok": False, "reason": "codex CLI not found"}
    temp = Path(tempfile.mkdtemp(prefix="agentcrkit-switch-probe-"))
    out = temp / "last.txt"
    events = temp / "events.jsonl"
    started = time.time()
    cmd = [codex, "exec", "--ephemeral", "-C", str(temp), "--skip-git-repo-check", "--json",
           "-c", "model_reasoning_effort=low", "-c", "approval_policy=never",
           "-o", str(out), PROBE_PROMPT]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
        events.write_text(proc.stdout or "", encoding="utf-8")
        last = out.read_text(encoding="utf-8").strip() if out.is_file() else ""
        session_id = None
        for line in (proc.stdout or "").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "thread.started":
                session_id = event.get("thread_id")
                break
        usage = find_usage(session_id, started)
        expected = provider_for_model(model)
        served = served_for_model(model)
        actual_provider = usage.get("provider") if usage else None
        actual_model = (usage.get("served") or usage.get("model")) if usage else None
        reasons = []
        if not session_id:
            reasons.append("probe did not report a session id")
        if not usage:
            reasons.append("no matching codex usage record after probe start")
        if usage and usage.get("status") != 200:
            reasons.append(f"usage status {usage.get('status')!r}")
        if usage and not actual_model:
            reasons.append("usage record has no model")
        if expected and actual_provider != expected:
            reasons.append(f"provider {actual_provider!r} != {expected!r}")
        if actual_model and not (served in actual_model or actual_model in served):
            reasons.append(f"model {actual_model!r} != {served!r}")
        route_ok = bool(session_id and usage and not reasons)
        return {
            "ok": proc.returncode == 0 and last == PROBE_TEXT and route_ok,
            "exit": proc.returncode, "lastMessage": last, "session": session_id,
            "expectedProvider": expected, "actualProvider": actual_provider,
            "expectedModel": served, "actualModel": actual_model,
            "status": usage.get("status") if usage else None,
            "routeVerified": route_ok, "failureReason": "; ".join(reasons) or None,
            "stderr": (proc.stderr or "")[-500:],
        }
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def matching_lkg(home: Path, config_sha: str, catalog_sha: str | None) -> str | None:
    for item in vault.find_lkg(home):
        meta = item["manifest"]
        if meta.get("configSha256") != config_sha:
            continue
        cat = meta.get("catalog") or {}
        if catalog_sha and cat.get("sha256") != catalog_sha:
            continue
        return item["path"]
    return None


def ensure_lkg(home: Path, config_sha: str, catalog: Path) -> str:
    catalog_sha = vault.sha256(catalog)
    existing = matching_lkg(home, config_sha, catalog_sha)
    if existing:
        return existing
    return vault.create_lkg(home)["path"]


def append_ledger(home: Path, record: dict) -> str:
    path = home / "model-switch-ledger.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return str(path)


def restore_after_failure(config: Path, before_config: bytes,
                          before_catalogs: dict[Path, bytes | None],
                          expected_config_sha: str | None,
                          catalog_writes: list[dict]) -> dict:
    """Restore pre-switch files and verify the result; never hide a failure."""
    errors = []
    target_config_sha = data_sha(before_config)
    current = file_sha_opt(config)
    config_result = {"path": str(config), "expectedSha256": target_config_sha,
                     "foundSha256": current, "ok": False}
    if current == target_config_sha:
        config_result.update({"ok": True, "alreadyRestored": True})
    elif expected_config_sha is None:
        errors.append({"path": str(config), "kind": "concurrent-writer",
                       "message": "config changed but this switch did not observe/write it; restore skipped",
                       "foundSha256": current})
        config_result["error"] = "unknown writer; restore skipped"
    elif current != expected_config_sha:
        errors.append({"path": str(config), "kind": "concurrent-writer",
                       "message": "config changed by another writer; restore skipped",
                       "expectedSha256": expected_config_sha, "foundSha256": current})
        config_result["error"] = "concurrent writer; restore skipped"
    else:
        expected = expected_config_sha if expected_config_sha is not None else current
        try:
            write_checked(config, before_config, expected)
            config_result.update({"ok": True, "restoredSha256": file_sha_opt(config)})
        except Exception as exc:  # reported, not swallowed
            errors.append({"path": str(config), "kind": type(exc).__name__,
                           "message": str(exc)})
            config_result["error"] = f"{type(exc).__name__}: {exc}"
        if config_result.get("ok") and file_sha_opt(config) != target_config_sha:
            errors.append({"path": str(config), "kind": "verification-failed",
                           "message": "restored config hash does not match pre-switch bytes"})
            config_result["ok"] = False
            config_result["error"] = "restored hash mismatch"

    writes = {entry.get("path"): entry for entry in catalog_writes}
    catalog_results = []
    for path, original in before_catalogs.items():
        target_sha = data_sha(original)
        current = file_sha_opt(path)
        item = {"path": str(path), "expectedSha256": target_sha,
                "foundSha256": current, "ok": False}
        if current == target_sha:
            item.update({"ok": True, "alreadyRestored": True})
        else:
            log = writes.get(str(path))
            if log is None:
                errors.append({"path": str(path), "kind": "concurrent-writer",
                               "message": "catalog changed but was not written by this switch; restore skipped",
                               "foundSha256": current})
                item["error"] = "not written by this switch; restore skipped"
            elif current != log.get("afterSha256"):
                errors.append({"path": str(path), "kind": "concurrent-writer",
                               "message": "catalog changed by another writer; restore skipped",
                               "expectedSha256": log.get("afterSha256"),
                               "foundSha256": current})
                item["error"] = "concurrent writer; restore skipped"
            else:
                try:
                    if original is None:
                        path.unlink()
                    else:
                        write_checked(path, original, log.get("afterSha256"))
                    if file_sha_opt(path) != target_sha:
                        raise SwitchError("restored catalog hash mismatch")
                    item.update({"ok": True, "restoredSha256": file_sha_opt(path)})
                except Exception as exc:  # reported, not swallowed
                    errors.append({"path": str(path), "kind": type(exc).__name__,
                                   "message": str(exc)})
                    item["error"] = f"{type(exc).__name__}: {exc}"
        catalog_results.append(item)

    ok = not errors and config_result.get("ok", False) and all(
        item.get("ok", False) for item in catalog_results)
    return {"ok": ok, "config": config_result, "catalogs": catalog_results,
            "errors": errors}


def perform_switch(home: Path, target: str, provider_mode: str = "auto", probe: bool = False,
                   dry_run: bool = False, runner=None, validator=None) -> dict:
    model = resolve_target(target)
    if provider_mode not in PROVIDER_MODES:
        raise SwitchError(f"provider mode must be one of {PROVIDER_MODES}")
    provider = "openai" if provider_mode in ("auto", "openai") else "magpie"
    config = home / "config.toml"
    if not config.is_file():
        raise SwitchError("config.toml is missing")
    before_sha = vault.sha256(config)

    if dry_run:
        lines, _ = vault.read_lines(config)
        return {"ok": True, "dryRun": True, "target": model,
                "currentModel": vault.get_value(lines, "model"),
                "currentProvider": vault.get_value(lines, "model_provider") or "openai",
                "plannedProvider": provider, "probe": probe,
                "gatewayListening": gateway_listening()}

    if not gateway_listening():
        raise SwitchError("Magpie gateway is not listening on 127.0.0.1:3425; start Magpie first")

    before_threads = thread_snapshot(home)
    before_config = config.read_bytes()
    lines, _ = vault.read_lines(config)
    before_model = vault.get_value(lines, "model")
    catalog_paths = {home / DEFAULT_CATALOG}
    rel = vault.get_value(lines, "model_catalog_json")
    if rel:
        catalog_paths.add(vault.catalog_path(home, rel))
    before_catalogs = {path: (path.read_bytes() if path.is_file() else None)
                       for path in catalog_paths if path is not None}

    record = {
        "schemaVersion": 1, "tool": TOOL, "version": VERSION, "at": utcnow(),
        "target": target, "model": model, "providerMode": provider_mode,
        "configBeforeSha256": before_sha, "modelBefore": before_model,
        "threadsBefore": (before_threads or {}).get("counts"),
    }
    catalog_writes: list[dict] = []
    expected_config_sha = None

    try:
        try:
            switch = (runner or run_magpie)(model)
        finally:
            observed = file_sha_opt(config)
            if observed != before_sha:
                expected_config_sha = observed
        after_switch_sha = wait_config_stable(home)
        expected_config_sha = after_switch_sha
        normalized = normalize_config(home, provider, model, validator=validator,
                                      expected_sha=after_switch_sha,
                                      write_log=catalog_writes)
        expected_config_sha = normalized["configSha256"]
        config_sha = wait_config_stable(home)
        post_lines, _ = vault.read_lines(config)
        post_model = vault.get_value(post_lines, "model")
        post_provider = vault.get_value(post_lines, "model_provider")
        post_catalog = vault.get_value(post_lines, "model_catalog_json")
        if (config_sha != expected_config_sha or post_model != model
                or post_provider != provider or not post_catalog):
            raise ConcurrentWriteError(
                "config was rewritten after normalization; refusing to fight another writer")
        after_threads = thread_snapshot(home)
        catalog = Path(normalized["catalog"])
        catalog_sha = vault.sha256(catalog)
        migrations = thread_migrations(before_threads, after_threads)

        probe_result = None
        if probe:
            probe_result = probe_route(home, model)
            if not probe_result.get("ok"):
                raise SwitchError(f"route probe failed: {json.dumps(probe_result, ensure_ascii=False)[:500]}")

        lkg = ensure_lkg(home, config_sha, catalog)
        record.update({
            "ok": True, "rollbackOk": True, "configAfterSha256": config_sha,
            "modelAfter": normalized["model"], "providerAfter": normalized["provider"],
            "magpieOutput": switch.get("output", "")[:300],
            "changes": normalized["changes"], "configParse": normalized["parse"],
            "catalog": {"path": str(catalog), "sha256": catalog_sha,
                        "size": catalog.stat().st_size},
            "threadsAfter": (after_threads or {}).get("counts"),
            "threadMigrations": migrations, "lkg": lkg, "probe": probe_result,
            "resumeNote": ("Provider mode 'magpie' changes the thread provider; Codex blocks "
                           "resuming an openai-provider thread under magpie. Start a new session "
                           "or use ContextKeeper handoff." if provider == "magpie" else None),
        })
        record["ledger"] = append_ledger(home, record)
        return record
    except Exception as exc:
        # Attribute only files this switch observed/wrote; never clobber a later writer.
        for entry in catalog_writes:
            if entry.get("path") == str(config):
                expected_config_sha = entry.get("afterSha256")
        rollback = restore_after_failure(config, before_config, before_catalogs,
                                         expected_config_sha, catalog_writes)
        record.update({"ok": False, "rollbackOk": rollback["ok"],
                       "error": f"{type(exc).__name__}: {exc}",
                       "concurrentWriteSuspected": isinstance(exc, ConcurrentWriteError),
                       "rollback": rollback})
        if not rollback["ok"]:
            record["rollbackErrors"] = rollback["errors"]
        record["ledger"] = append_ledger(home, record)
        return record

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="AgentCRKit guarded Codex model switch")
    ap.add_argument("--target", required=True, help="gpt, deepseek, or provider/model")
    ap.add_argument("--home", default=str(Path.home() / ".codex"))
    ap.add_argument("--provider", choices=PROVIDER_MODES, default="auto")
    ap.add_argument("--probe", action="store_true", help="make one small real call and verify the route")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    try:
        report = perform_switch(Path(args.home).expanduser(), args.target,
                                provider_mode=args.provider, probe=args.probe,
                                dry_run=args.dry_run)
        code = 0 if report.get("ok") else 2
    except Exception as exc:
        report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        code = 2
    if report.get("rollbackOk") is False:
        errors = (report.get("rollback") or {}).get("errors", [])
        print("ROLLBACK FAILED: " + json.dumps(errors, ensure_ascii=False), file=sys.stderr)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(text, encoding="utf-8")
    print(text[:6000])
    return code


if __name__ == "__main__":
    raise SystemExit(main())
