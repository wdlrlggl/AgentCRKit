#!/usr/bin/env python3
"""Select a gateway model in Codex using a guarded, local configuration transaction."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config_repair_v2 as vault  # noqa: E402
import patch_txn as txn  # noqa: E402

TOOL = "AgentCRKit-ModelSwitch"
VERSION = "1.1.0"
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


file_sha_opt = txn.sha_file


def write_checked(path: Path, data: bytes, expected_sha: str | None):
    current = txn.read_opt(txn.check_path(path))
    entry = txn.TxnFile(path, current)
    if entry.before_sha != expected_sha:
        raise ConcurrentWriteError(f"{path.name} changed by another writer")
    entry.write(data, vault._write_atomic)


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


def catalog_models(path: Path | bytes) -> list[str]:
    try:
        data = json.loads(path if isinstance(path, bytes) else txn.check_path(path).read_bytes())
    except (OSError, ValueError) as exc:
        raise SwitchError(f"model catalog unreadable: {type(exc).__name__}: {exc}")
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list) or not models:
        raise SwitchError("model catalog has no models list")
    slugs = [item["slug"] for item in models
             if isinstance(item, dict) and isinstance(item.get("slug"), str)]
    if not slugs:
        raise SwitchError("model catalog has no model identifiers")
    return slugs


def catalog_has_model(slugs: list[str], model: str) -> bool:
    return model in slugs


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


def build_switch(home, entries, provider, model):
    catalog, config = entries
    lines, eol = vault.split_config(config.before)
    model = model or vault.get_value(lines, "model")
    if not model or provider not in ("openai", "magpie"):
        raise SwitchError("select a model and a supported provider")
    ref = vault.catalog_reference(config.before)
    if ref is not None:
        txn.config_catalog_path(ref, home)
    changes = []
    for key, value in (("model", model), ("model_provider", provider),
                       ("model_catalog_json", txn.CATALOG_NAME)):
        if vault.get_value(lines, key) != value:
            vault._set_top(lines, key, value)
            if key == "model_catalog_json":
                changes.append("use relative model_catalog_json" if ref else "add model_catalog_json")
            else:
                changes.append(f"set {key}")
    if provider == "magpie":
        ensure_unsupported_capability(lines, provider, changes)
    text = eol.join(lines) + eol
    doc = tomllib.loads(text)
    if (doc.get("model") != model or doc.get("model_provider") != provider
            or doc.get("model_catalog_json") != txn.CATALOG_NAME):
        raise SwitchError("could not safely rewrite the top-level model settings")
    cat_payload = catalog.before
    try:
        slugs = catalog_models(cat_payload or b"")
    except SwitchError:
        for record in vault.find_lkg(home):
            _, _, cat_payload = vault._load_backup(Path(record["path"]), home, False)
            if cat_payload is not None:
                break
        if cat_payload is None or cat_payload == catalog.before:
            raise SwitchError("model Catalog is missing or invalid and no verified LKG Catalog is available; run Vault diagnosis")
        slugs = catalog_models(cat_payload)
        changes.append(f"restore {txn.CATALOG_NAME} from LKG")
    if not catalog_has_model(slugs, model):
        raise SwitchError("model catalog does not contain the exact target model")
    return text, cat_payload, changes, model, doc


def switch_entries(home):
    config = txn.check_path(home / "config.toml")
    catalog = txn.safe_manifest_name(txn.CATALOG_NAME, home)
    return [txn.TxnFile(catalog, txn.read_opt(catalog)), txn.TxnFile(config, config.read_bytes())]


def normalize_config(home: Path, provider: str = "openai", model: str | None = None,
                     validator=None, expected_sha: str | None = None, *, entries=None):
    """Validate and apply a deterministic gateway configuration in one transaction."""
    entries = switch_entries(home) if entries is None else entries
    catalog, config = entries
    if expected_sha is not None and config.before_sha != expected_sha:
        raise ConcurrentWriteError("config changed by another writer")
    text, cat_payload, changes, model, _ = build_switch(home, entries, provider, model)
    validate = validator or vault.doctor_config_parse
    parse = validate(home, text, cat_payload)
    if not parse.get("ok"):
        raise SwitchError("proposed config failed validation")
    safety, journal = vault.checked_snapshot(home, entries, "pre-model-switch")
    try:
        if cat_payload != catalog.before:
            catalog.write(cat_payload, vault._write_atomic)
        config.write(text.encode("utf-8"), vault._write_atomic)
        for entry in entries:
            entry.check()
    except Exception as exc:
        outcome = vault.recover(entries, safety, journal, vault._write_atomic)
        if not outcome["ok"] or outcome.get("journalError"):
            raise SwitchRecoveryError(str(exc), outcome) from exc
        raise
    return {"changes": changes, "catalog": str(catalog.path), "parse": parse,
            "model": model, "provider": provider, "configSha256": config.after_sha,
            "snapshot": safety, "journal": journal}


class SwitchRecoveryError(SwitchError):
    def __init__(self, message, outcome):
        super().__init__(f"{message}; recovery was partial")
        self.outcome = outcome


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


def find_usage(session_id: str | None, since: float, timeout: float = 8.0,
               response_id: str | None = None) -> dict | None:
    """Return the one codex usage record for this exact session, created after ``since``.

    Magpie's live rows carry ``response_id`` and ``route_id``; they do not carry
    a ``rid`` field. When ``response_id`` is given it must match exactly, and a
    second candidate row makes the evidence ambiguous: return None instead of
    guessing. No session id means no reliable association.
    """
    if not session_id:
        return None
    data = magpie_data_dir()
    if not data:
        return None
    path = data / "usage.jsonl"
    deadline = time.time() + timeout
    while True:
        matches = []
        for record in _recent_usage_lines(path):
            if record.get("agent") != "codex" or record.get("session") != session_id:
                continue
            stamp = usage_timestamp(record)
            if stamp is None or stamp < since:
                continue
            if response_id is not None and record.get("response_id") != response_id:
                continue
            matches.append(record)
        if len(matches) > 1:
            return None
        if matches:
            return matches[0]
        if time.time() >= deadline:
            return None
        time.sleep(0.25)


def served_matches(served: str | None, model: str) -> bool:
    """Whether Magpie's ``served`` names exactly the requested route model.

    Magpie records the vendor's model identity in ``served`` and the full route
    slug, provider prefix included, in ``req``. For a provider-prefixed target
    the only accepted ``served`` values are the full slug or that slug with
    this model's own provider prefix removed. Nothing looser: no substring,
    no suffix, no unrelated prefix and no cross-provider match.
    """
    if not isinstance(served, str) or not served or not model:
        return False
    if served == model:
        return True
    provider = provider_for_model(model)
    if not provider or not model.startswith(provider + "/"):
        return False
    tail = model[len(provider) + 1:]
    return bool(tail) and served == tail


def probe_route(model: str, *, response_ok: bool | None = None,
                session_id: str | None = None, response_id: str | None = None,
                started: float | None = None, usage: dict | None = None) -> dict:
    """Classify trusted gateway evidence from a bounded request, without sending one.

    The shipped CLI supplies no evidence because it has no transport with
    verified upstream request and cost limits. A future bounded transport
    must get request/session identifiers and the served model from trusted
    response metadata or a gateway-generated record, never model text.

    Correlation is strict. A record must be a codex row for the same session,
    created at or after the request start, with HTTP 200, and it must carry the
    exact ``response_id`` the caller observed. The requested route must match
    ``req`` exactly, the provider must match exactly, and ``served`` must name
    the same model under :func:`served_matches`. A lone timestamp window is
    never enough.
    """
    expected_provider = provider_for_model(model)
    report = {
        "ok": False, "requestedModel": model, "reportedModel": None,
        "expectedProvider": expected_provider, "reportedProvider": None,
        "gateway": "Magpie", "responseVerified": response_ok is True,
        "routeVerified": False, "evidenceRecord": None,
    }
    if response_ok is None:
        return dict(report, status="BLOCKED", reason="No verified upstream request and cost limits")
    if not response_ok:
        return dict(report, status="FAILED", reason="Verified response was not successful")
    observed_at = usage_timestamp(usage) if usage else None
    if (not session_id or not response_id or started is None or observed_at is None
            or observed_at < started or usage.get("agent") != "codex"
            or usage.get("session") != session_id
            or usage.get("response_id") != response_id
            or usage.get("status") != 200):
        return dict(report, status="RESPONSE_VERIFIED_ROUTE_UNVERIFIED",
                    reason="No successful gateway record matched the session and response id")
    # 'req' is the requested route slug. 'served' is the vendor-reported model.
    provider = usage.get("provider")
    served = usage.get("served")
    report.update(reportedProvider=provider if isinstance(provider, str) else None,
                  reportedModel=served if isinstance(served, str) else None,
                  evidenceRecord={
                      "responseId": response_id,
                      "routeId": usage.get("route_id"),
                      "session": session_id,
                      "provider": provider,
                      "requested": usage.get("req"),
                      "served": served,
                      "status": usage.get("status"),
                      "inputTokens": usage.get("in"),
                      "outputTokens": usage.get("out"),
                      "cacheRead": usage.get("cache_read"),
                      "reasoningTokens": usage.get("reasoning"),
                  })
    if usage.get("req") != model:
        return dict(report, status="RESPONSE_VERIFIED_ROUTE_UNVERIFIED",
                    reason="Gateway requested route did not exactly match the test target")
    if not expected_provider or provider != expected_provider:
        return dict(report, status="RESPONSE_VERIFIED_ROUTE_UNVERIFIED",
                    reason="Gateway provider did not exactly match the requested route")
    if not served_matches(served, model):
        return dict(report, status="RESPONSE_VERIFIED_ROUTE_UNVERIFIED",
                    reason="Gateway served model did not exactly match the requested route")
    return dict(report, ok=True, status="REAL_MODEL_VERIFIED", routeVerified=True)


def ensure_lkg(home: Path, entries) -> str:
    expected = {entry.path: entry.after_sha if entry.after is not None else entry.before_sha
                for entry in entries}
    return vault.create_lkg(home, expected=expected)["path"]


def append_ledger(home: Path, record: dict) -> str:
    path = txn.check_path(home / "model-switch-ledger.jsonl")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(vault.report_value(record), ensure_ascii=False, sort_keys=True) + "\n")
    return str(path)


def gateway_endpoint(proposed, provider):
    gateway = (proposed.get("openai_base_url") if provider == "openai"
               else proposed["model_providers"][provider].get("base_url"))
    try:
        route = urlsplit(gateway or "")
        if (route.scheme == "http" and route.hostname in ("127.0.0.1", "localhost")
                and route.username is None and route.password is None
                and not route.query and not route.fragment and route.port):
            return route.hostname, route.port
    except (ValueError, TypeError):
        pass
    raise SwitchError("configure a local Magpie HTTP gateway with an explicit port before switching")


def preview_switch(home, model, provider, validator=None):
    report = {"ok": False, "previewCompleted": True, "dryRun": True, "target": model,
              "plannedProvider": provider, "catalogTargetVerified": False,
              "localConfigValidated": False, "gatewayReachable": None,
              "readyToApplyLocally": False, "upstreamRouteStatus": "NOT_VERIFIED", "probe": False}
    try:
        entries = switch_entries(home)
        before = tomllib.loads(entries[1].before.decode("utf-8-sig"))
        report.update(currentModel=before.get("model"),
                      currentProvider=before.get("model_provider", "openai"))
        text, catalog, changes, _, proposed = build_switch(home, entries, provider, model)
    except FileNotFoundError:
        return dict(report, error="config.toml is missing; run the health check first")
    except (ValueError, OSError, SwitchError) as exc:
        return dict(report, error=str(exc))
    report.update(ok=True, catalogTargetVerified=True, changes=changes)
    issues = []
    try:
        gateway = gateway_endpoint(proposed, provider)
        report["gatewayReachable"] = gateway_listening(*gateway)
        if not report["gatewayReachable"]:
            issues.append("configured local Magpie gateway is not listening")
    except SwitchError as exc:
        issues.append(str(exc))
    try:
        parsed = (validator or vault.doctor_config_parse)(home, text, catalog)
        report["localConfigValidated"] = parsed.get("ok") is True
        if not report["localConfigValidated"]:
            issues.append(parsed.get("reason") or "installed Codex rejected the proposed configuration")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        issues.append(f"local Codex validation could not finish: {type(exc).__name__}")
    report.update(readyToApplyLocally=not issues, issues=issues)
    return report


def perform_switch(home: Path, target: str, provider_mode: str = "auto", probe: bool = False,
                   dry_run: bool = False, runner=None, validator=None) -> dict:
    model = resolve_target(target)
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", model):
        raise SwitchError("unsupported characters in target model")
    if provider_mode not in PROVIDER_MODES:
        raise SwitchError(f"provider mode must be one of {PROVIDER_MODES}")
    provider = "openai" if provider_mode in ("auto", "openai") else "magpie"
    if probe:
        evidence = probe_route(model)
        return {"ok": False, "error": evidence["reason"], "probe": evidence,
                "upstreamRouteStatus": evidence["status"], "configApplied": False,
                "modelRequestSent": False}
    if dry_run:
        return preview_switch(home, model, provider, validator)
    entries = switch_entries(home)
    catalog, config = entries
    _, _, _, _, proposed = build_switch(home, entries, provider, model)
    if not gateway_listening(*gateway_endpoint(proposed, provider)):
        raise SwitchError("configured local Magpie gateway is not listening")

    before_threads = thread_snapshot(home)
    record = {"schemaVersion": 1, "tool": TOOL, "version": VERSION, "at": utcnow(),
              "model": model, "providerMode": provider_mode,
              "configBeforeSha256": config.before_sha}
    normalized = None
    try:
        if runner is not None:
            runner(model)
        for entry in entries:
            entry.check()
        normalized = normalize_config(home, provider, model, validator=validator, entries=entries)
        lkg = ensure_lkg(home, entries)
        for entry in entries:
            entry.check()
        record.update({
            "ok": True, "configAfterSha256": config.after_sha,
            "modelAfter": model, "providerAfter": provider, "changes": normalized["changes"],
            "configParse": normalized["parse"], "catalogSha256": txn.sha_file(catalog.path),
            "threadMigrations": thread_migrations(before_threads, thread_snapshot(home)),
            "lkg": lkg, "probe": None,
            "upstreamRouteStatus": "NOT_VERIFIED",
        })
        record["ledger"] = append_ledger(home, record)
        return record
    except Exception as exc:
        if isinstance(exc, SwitchRecoveryError):
            outcome = exc.outcome
        elif normalized is not None:
            outcome = vault.recover(entries, normalized["snapshot"], normalized["journal"],
                                    vault._write_atomic)
        else:
            outcome = {"ok": True, "errors": [], "conflicts": []}
        for entry in entries:
            if entry.after is not None or entry.uncertain:
                continue
            try:
                entry.check()
            except (ValueError, OSError, RuntimeError) as conflict:
                outcome["conflicts"].append({"path": entry.path.name, "reason": str(conflict)})
                outcome["ok"] = False
        errors = outcome.get("errors", []) + outcome.get("conflicts", [])
        if outcome.get("journalError"):
            errors.append({"reason": outcome["journalError"]})
        record.update({"ok": False, "rollbackOk": outcome["ok"] and not errors,
                       "error": str(exc), "concurrentWriteSuspected": bool(outcome.get("conflicts")),
                       "rollback": outcome, "rollbackErrors": errors})
        try:
            record["ledger"] = append_ledger(home, record)
        except (ValueError, OSError) as exc:
            record["ledgerError"] = str(exc)
        return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="AgentCRKit guarded Codex model switch")
    ap.add_argument("--target", required=True, help="gpt, deepseek, or provider/model")
    ap.add_argument("--home", default=os.environ.get("CODEX_HOME") or str(Path.home() / ".codex"))
    ap.add_argument("--provider", choices=PROVIDER_MODES, default="auto")
    ap.add_argument("--probe", action="store_true", help="request upstream verification (blocked until a bounded transport is available)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    if args.apply and (args.dry_run or not args.yes):
        ap.error("--apply requires --yes and cannot be combined with --dry-run")
    if args.probe and not (args.apply and args.yes):
        ap.error("--probe requires separate --probe opt-in together with --apply --yes")
    home = Path(args.home).expanduser()
    try:
        report = perform_switch(home, args.target, provider_mode=args.provider,
                                probe=args.probe, dry_run=not args.apply)
    except Exception as exc:
        report = {"ok": False, "error": vault.redact(f"{type(exc).__name__}: {exc}")}
    if args.json_out:
        try:
            vault.write_report(args.json_out, home,
                               json.dumps(vault.report_value(report), ensure_ascii=False, indent=2))
        except (ValueError, OSError) as exc:
            report["reportWriteError"] = str(exc)
    print(json.dumps(vault.report_value(report), indent=2))
    return 0 if report.get("ok") and not report.get("reportWriteError") else 2


if __name__ == "__main__":
    raise SystemExit(main())
