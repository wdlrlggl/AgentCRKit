#!/usr/bin/env python3
"""Codex config persistence repair V2 (LKG backups + model catalog recovery).

Default mode is read-only diagnosis. -Repair is a preview; -Repair -Apply -Yes
performs safe writes. Backups contain config.toml + the model catalog only;
snapshots can retain inline credentials and must stay private.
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
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patch_txn as txn  # noqa: E402

TOOL = "CodexConfigVault"
VERSION = 2
BACKUP_DIR = "config-backups"

SECRET_PATTERNS = [
    ("openai_key", r"\bsk-[A-Za-z0-9_-]{16,}"),
    ("github_token", r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    ("slack_token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    ("aws_key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("bearer", r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{10,}"),
    ("private_key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("token_assign", r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|"
                     r"experimental_bearer_token)\s*=\s*\"[^\"]*\""),
]


def redact(text: str) -> str:
    """Redact likely secrets from anything printed or written as a report."""
    for name, pattern in SECRET_PATTERNS:
        text = re.sub(pattern, f"<redacted:{name}>", text)
    # Inline header tables: keep the name, hide the value.
    text = re.sub(
        r'(?i)(http_headers\s*=\s*\{)([^}]*)\}',
        lambda m: (m.group(1)
                   + re.sub(r'("[^"]+")(\s*=\s*)"[^"]*"',
                            r'\1\2"<redacted:header>"', m.group(2))
                   + "}"),
        text)
    return text


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def read_lines(path: Path):
    return split_config(path.read_bytes())


def split_config(payload: bytes):
    raw = payload.decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    return lines, eol


def get_value(lines, key):
    pat = re.compile(r'^\s*' + re.escape(key) + r'\s*=\s*"([^"]*)"')
    for line in lines:
        if line.lstrip().startswith("["):
            break
        m = pat.match(line)
        if m:
            return m.group(1)
    return None


def provider_info(lines, provider):
    section = False
    found_section = False
    cap = None
    cap_section = False
    has_base = False
    for line in lines:
        if re.match(r'^\s*\[model_providers\.' + re.escape(provider) + r'\]\s*$', line):
            section = True
            found_section = True
            continue
        if re.match(r'^\s*\[model_providers\.' + re.escape(provider) + r'\.capabilities\]\s*$', line):
            cap_section = True
            continue
        if line.strip().startswith("["):
            section = False
            cap_section = False
        if section and re.match(r'^\s*base_url\s*=', line):
            has_base = True
        if cap_section and re.match(r'^\s*remote_compaction\s*=\s*"([^"]*)"', line):
            cap = re.match(r'^\s*remote_compaction\s*=\s*"([^"]*)"', line).group(1)
    return {"exists": found_section, "has_base_url": has_base, "capability": cap}


def catalog_info(home: Path, reference, model=None):
    info = {"configured": reference is not None, "exists": False,
            "valid_json": None, "model_match": None, "models": None, "error": None}
    try:
        if reference is None:
            fallback = txn.safe_manifest_name(txn.CATALOG_NAME, home)
            info["fallback_exists"] = fallback.is_file()
            return info
        path = txn.config_catalog_path(reference, home)
    except ValueError:
        info["unsupportedRole"] = True
        return info
    info["exists"] = path.is_file()
    if not info["exists"]:
        return info
    try:
        data = json.loads(path.read_bytes())
        models = data.get("models") if isinstance(data, dict) else None
        info["valid_json"] = True
        info["valid_shape"] = isinstance(models, list)
        if isinstance(models, list):
            info["models"] = len(models)
            if model:
                info["model_match"] = any(isinstance(item, dict) and item.get("slug") == model
                                          for item in models)
    except (OSError, ValueError):
        info["valid_json"] = False
        info["error"] = "Could not read the file as JSON"
    return info


def codex_version():
    for name in ("codex",):
        path = shutil.which(name)
        if not path:
            continue
        try:
            out = subprocess.run([path, "--version"], capture_output=True, text=True,
                                 timeout=30, encoding="utf-8", errors="replace")
            m = re.search(r"(\d+\.\d+\.\d+(?:[-+][\w.]+)?)", out.stdout + out.stderr)
            return m.group(1) if m else None
        except OSError:
            return None
    return None


def magpie_version():
    path = shutil.which("magpie")
    if not path:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "magpie" / "magpie.exe"
        if candidate.is_file():
            path = str(candidate)
    if not path:
        return None
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True,
                             timeout=30, encoding="utf-8", errors="replace")
        return (out.stdout + out.stderr).strip().splitlines()[0] if (out.stdout + out.stderr).strip() else None
    except OSError:
        return None


def doctor_config_parse(home: Path, config_text=None, catalog_src: Path | bytes | None = None):
    """Run the local parser using a private staging directory and exact payloads."""
    exe = shutil.which("codex")
    if not exe:
        return {"ok": False, "reason": "codex not found", "parse": None}
    config = txn.check_path(home / "config.toml")
    payload = config.read_bytes() if config_text is None else config_text
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    reference = catalog_reference(payload)
    source = None
    if reference is not None:
        try:
            source = txn.config_catalog_path(reference, home)
        except ValueError:
            return {"ok": False, "reason": "catalog reference is outside the authorized file role",
                    "parse": None}
        if reference != txn.CATALOG_NAME:
            # Redirect only the staged config. Validate the Catalog bytes in
            # isolation without following the live absolute reference.
            lines, eol = split_config(payload)
            _set_top(lines, "model_catalog_json", txn.CATALOG_NAME)
            staged = eol.join(lines) + eol
            expected = tomllib.loads(payload.decode("utf-8-sig"))
            expected["model_catalog_json"] = txn.CATALOG_NAME
            if tomllib.loads(staged) != expected:
                raise ValueError("use a top-level relative model_catalog_json assignment")
            payload = staged.encode("utf-8")
    with tempfile.TemporaryDirectory(prefix="codex-vault-validate-") as directory:
        temp = Path(directory)
        txn.atomic_write(temp / "config.toml", payload)
        if source is not None:
            if isinstance(catalog_src, Path):
                catalog_src = txn.check_path(catalog_src).read_bytes()
            if catalog_src is None:
                catalog_src = txn.read_opt(source)
            if catalog_src is not None:
                txn.atomic_write(temp / txn.CATALOG_NAME, catalog_src)
        env = dict(os.environ, CODEX_HOME=str(temp))
        proc = subprocess.run([exe, "doctor", "--json"], capture_output=True, text=True,
                              timeout=120, env=env, encoding="utf-8", errors="replace")
        if proc.returncode > 1 or not proc.stdout.strip().startswith("{"):
            return {"ok": False, "reason": "doctor failed", "parse": None}
        doc = json.loads(proc.stdout)
        details = doc.get("checks", {}).get("config.load", {}).get("details", {})
        parse = details.get("config.toml parse")
        provider = details.get("model provider")
        return {"ok": parse == "ok", "parse": parse, "provider": provider}


def lkg_root(home: Path):
    return txn.check_path(home / BACKUP_DIR, directory=True)


def catalog_reference(payload: bytes):
    document = tomllib.loads(payload.decode("utf-8-sig"))
    ref = document.get("model_catalog_json")
    if ref is not None and (not isinstance(ref, str) or not ref):
        raise ValueError("config catalog reference must be a non-empty string")
    return ref


def check_catalog_payload(payload: bytes):
    document = json.loads(payload)
    if not isinstance(document, dict) or not isinstance(document.get("models"), list):
        raise ValueError("catalog must be a JSON object with a models list")


def create_lkg(home: Path, allow_mismatch=False, *, expected=None):
    config = txn.check_path(home / "config.toml")
    cfg = config.read_bytes()
    ref = catalog_reference(cfg)
    cat = txn.config_catalog_path(ref, home) if ref is not None else None
    catalog = cat.read_bytes() if cat else None
    if catalog is not None:
        check_catalog_payload(catalog)
    entries = [txn.TxnFile(config, cfg)]
    if cat:
        entries.append(txn.TxnFile(cat, catalog))
    if expected is not None and any(expected.get(entry.path) != entry.before_sha for entry in entries):
        raise RuntimeError("configuration changed before LKG creation; conflict")
    parse = doctor_config_parse(home, cfg, catalog)
    if not parse.get("ok"):
        raise ValueError(f"config validation failed: {parse}")
    for entry in entries:
        entry.check()
    dest = txn.unique_dir(lkg_root(home), "lkg")
    cfg_hash = txn.sha_bytes(cfg)
    txn.atomic_write(dest / "config.toml", cfg)
    catalog_meta = None
    if cat:
        txn.atomic_write(dest / cat.name, catalog)
        catalog_meta = {"name": cat.name, "sha256": txn.sha_bytes(catalog), "size": len(catalog)}
    for entry in entries:
        if txn.sha_file(dest / entry.path.name) != entry.before_sha:
            raise OSError("LKG copy verification failed")
        entry.check()
    lines, _ = split_config(cfg)
    manifest = {
        "schemaVersion": 1, "tool": TOOL, "status": "VERIFIED_LKG", "createdAt": now(),
        "codexVersion": codex_version(), "magpieVersion": magpie_version(),
        "configSha256": cfg_hash, "configSize": len(cfg), "catalog": catalog_meta,
        "validation": parse, "model": get_value(lines, "model"),
        "provider": get_value(lines, "model_provider"),
        "note": "Private local snapshot. Config and catalog may contain inline credentials.",
    }
    txn.dump_manifest(dest / "manifest.json", manifest)
    return {"path": str(dest), "manifest": manifest}


def find_lkg(home: Path, allow_mismatch=False):
    root = lkg_root(home)
    if not root.is_dir():
        return []
    valid = []
    current = codex_version() if not allow_mismatch else None
    for directory in sorted(root.glob("lkg-*"), reverse=True):
        try:
            manifest, _, _ = _load_backup(directory, home, allow_mismatch, current=current)
        except (ValueError, OSError):
            continue
        valid.append({"path": str(directory), "manifest": manifest})
    return valid


def diagnose(home: Path, allow_mismatch=False):
    config = txn.check_path(home / "config.toml")
    checks = {"home": str(home), "configExists": config.is_file()}
    if not config.is_file():
        checks["config"] = {"ok": False, "reason": "config.toml missing"}
        checks["lkg"] = {"ok": False, "reason": "no config"}
        return checks
    payload = config.read_bytes()
    try:
        document = tomllib.loads(payload.decode("utf-8-sig"))
    except (UnicodeError, ValueError):
        checks.update({"ok": False, "issues": ["config.toml is invalid TOML"],
                       "lkg": [item["path"] for item in find_lkg(home, allow_mismatch)]})
        return checks
    lines, _ = split_config(payload)
    model = get_value(lines, "model")
    provider = get_value(lines, "model_provider")
    # Magpie 0.1.5847+ gateway mode: model_provider is omitted (or explicitly
    # openai) and requests are routed by the provider/model prefix through
    # openai_base_url. Do not demand a custom magpie provider in that mode.
    gateway = provider in (None, "openai")
    p = provider_info(lines, provider or "")
    ref = document.get("model_catalog_json")
    cat = catalog_info(home, ref, model)
    checks.update({
        "model": model, "provider": provider,
        "mode": "gateway-openai" if gateway else "custom-provider",
        "providerInfo": p,
        "catalog": cat,
        "configParse": doctor_config_parse(home, payload),
    })
    issues = []
    if checks["configParse"].get("ok") is not True:
        issues.append("installed Codex did not validate the configuration")
    if gateway:
        if not get_value(lines, "openai_base_url"):
            issues.append("openai_base_url missing for gateway mode")
    else:
        if not p["exists"]:
            issues.append("provider section missing")
        if not p["has_base_url"]:
            issues.append("provider base_url missing")
        if p["capability"] != "unsupported":
            issues.append("remote_compaction is not unsupported")
    if not cat["configured"]:
        issues.append("model_catalog_json missing")
    if cat.get("fallback_exists") and not cat["configured"]:
        issues.append("catalog file exists but is not referenced")
    if cat.get("unsupportedRole"):
        issues.append("unsupported Catalog path; use magpie-desktop-models.json within Codex home")
    elif cat["configured"] and not cat["exists"]:
        issues.append("model catalog file missing")
    if cat.get("valid_json") is False:
        issues.append("model catalog JSON corrupt")
    if cat.get("valid_shape") is False:
        issues.append("model catalog has no models list")
    if cat.get("model_match") is False:
        issues.append("model catalog does not contain current model")
    lkg = find_lkg(home, allow_mismatch)
    if not lkg:
        issues.append("no compatible verified LKG backup")
    checks["issues"] = issues
    checks["lkg"] = [x["path"] for x in lkg]
    checks["ok"] = not issues
    return checks


def _set_top(lines, key, value):
    pat = re.compile(r'^\s*' + re.escape(key) + r'\s*=')
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            break
        if pat.match(line):
            lines[i] = f'{key} = "{value}"'
            return
    # insert after top-level model
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            break
        if re.match(r'^\s*model\s*=', line):
            lines.insert(i + 1, f'{key} = "{value}"')
            return
    lines.insert(0, f'{key} = "{value}"')


def build_proposal(home: Path, allow_mismatch=False, *, baseline=None, catalog_baseline=None):
    config = txn.check_path(home / "config.toml")
    lines, eol = split_config(config.read_bytes() if baseline is None else baseline)
    provider = get_value(lines, "model_provider") or "openai"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", provider):
        raise ValueError("unsupported provider identifier")
    gateway = provider == "openai"
    info = provider_info(lines, provider)
    if not gateway and not info["exists"]:
        raise ValueError(f"provider {provider!r} section missing; refusing to invent it")
    changes = []
    catalog_source = None

    _set_top(lines, "model_provider", provider)
    if gateway:
        changes.append("keep model_provider=openai (Magpie gateway mode)")
    else:
        # capabilities
        cap_idx = None
        for i, line in enumerate(lines):
            if re.match(r'^\s*\[model_providers\.' + re.escape(provider) + r'\.capabilities\]\s*$', line):
                cap_idx = i
                break
        if cap_idx is None:
            lines += ["", f"[model_providers.{provider}.capabilities]",
                      'remote_compaction = "unsupported"']
            changes.append(f"add model_providers.{provider}.capabilities.remote_compaction")
        else:
            replaced = False
            for i in range(cap_idx + 1, len(lines)):
                if lines[i].strip().startswith("["):
                    break
                if re.match(r'^\s*remote_compaction\s*=', lines[i]):
                    if "unsupported" not in lines[i]:
                        lines[i] = 'remote_compaction = "unsupported"'
                        changes.append("set remote_compaction=unsupported")
                    replaced = True
                    break
            if not replaced:
                lines.insert(cap_idx + 1, 'remote_compaction = "unsupported"')
                changes.append("add remote_compaction=unsupported")

    # Only the supported role can be a write target. Repair may replace
    # a stale reference without opening or modifying the referenced file.
    target = txn.safe_manifest_name(txn.CATALOG_NAME, home)
    live_catalog = txn.read_opt(target) if baseline is None else catalog_baseline
    try:
        if live_catalog is None:
            raise ValueError("catalog missing")
        check_catalog_payload(live_catalog)
    except ValueError:
        for item in find_lkg(home, allow_mismatch):
            backup = Path(item["path"])
            _, _, catalog_bytes = _load_backup(backup, home, allow_mismatch)
            if catalog_bytes is not None:
                catalog_source = backup / target.name
                break
        if catalog_source is None:
            raise ValueError("no verified LKG catalog available")
        changes.append("restore model catalog file")
    else:
        catalog_bytes = live_catalog
    if get_value(lines, "model_catalog_json") != target.name:
        _set_top(lines, "model_catalog_json", target.name)
        changes.append("use the supported in-home model catalog")

    text = eol.join(lines) + eol
    if catalog_reference(text.encode("utf-8")) != target.name:
        raise ValueError("proposal does not reference the supported catalog")
    return {"lines": lines, "eol": eol, "text": text, "changes": changes,
            "catalog_source": str(catalog_source) if catalog_source else None,
            "catalog_payload": catalog_bytes, "catalog_target": str(target)}


def _write_atomic(path: Path, data: bytes):
    """Single atomic writer for the whole engine (also used by tests to inject)."""
    txn.atomic_write(path, data)


def _validate_status(expected: str, manifest: dict):
    if not isinstance(manifest, dict):
        raise ValueError("manifest is not a JSON object")
    if manifest.get("status") != expected:
        raise ValueError(f"manifest status {manifest.get('status')!r} != {expected!r}")
    if type(manifest.get("schemaVersion")) is not int or manifest["schemaVersion"] != 1:
        raise ValueError(f"unsupported manifest schemaVersion {manifest.get('schemaVersion')!r}")


def _snapshot(home: Path, paths, status: str, extra: dict | None = None):
    """Keep a private, unique byte snapshot before any live write."""
    fault = txn.unique_dir(lkg_root(home), status.lower())
    entries = []
    for path in paths:
        if path is None:
            continue
        path = txn.check_path(path)
        data = txn.read_opt(path)
        if data is None:
            entries.append({"name": path.name, "present": False})
            continue
        txn.atomic_write(fault / path.name, data)
        entries.append({"name": path.name, "present": True,
                        "sha256": txn.sha_bytes(data), "size": len(data)})
    manifest = {
        "schemaVersion": 1, "status": status, "createdAt": now(),
        "files": entries, "note": "Local and private. May contain inline secrets.",
    }
    if extra:
        manifest.update(extra)
    txn.dump_manifest(fault / "manifest.json", manifest)
    return fault, manifest


def checked_snapshot(home, entries, reason):
    safety, manifest = _snapshot(home, [entry.path for entry in entries], "FAULT_STATE",
                                 {"reason": reason})
    verify_snapshot(safety, entries)
    return safety, manifest


def verify_snapshot(safety, entries):
    for entry in entries:
        copy = txn.check_path(safety / entry.path.name)
        if txn.sha_file(copy) != entry.before_sha:
            raise RuntimeError("safety snapshot differs from the original baseline; concurrent write conflict")
        entry.check()


def recover(entries, snapshot, manifest, writer=None):
    eligible = []
    errors = []
    for entry in entries:
        try:
            if txn.sha_file(txn.check_path(snapshot / entry.path.name)) != entry.before_sha:
                raise ValueError("private safety snapshot failed integrity verification")
        except (OSError, ValueError) as exc:
            errors.append({"path": entry.path.name, "error": str(exc)})
        else:
            eligible.append(entry)
    outcome = txn.restore_owned(eligible, writer)
    outcome["errors"].extend(errors)
    outcome["ok"] = outcome["ok"] and not errors
    manifest["recovery"] = outcome
    try:
        txn.dump_manifest(txn.check_path(snapshot / "manifest.json"), manifest)
    except (OSError, ValueError) as exc:
        outcome["journalError"] = str(exc)
    return outcome


def apply_repair(home: Path, allow_mismatch=False, prewrite_delay=0.0,
                 simulate_concurrent_write=False, simulate_postcheck_failure=False):
    config = txn.check_path(home / "config.toml")
    catalog = txn.safe_manifest_name(txn.CATALOG_NAME, home)
    cfg_entry = txn.TxnFile(config, config.read_bytes())
    cat_entry = txn.TxnFile(catalog, txn.read_opt(catalog))
    entries = [cat_entry, cfg_entry]
    proposal = build_proposal(home, allow_mismatch, baseline=cfg_entry.before,
                              catalog_baseline=cat_entry.before)
    if prewrite_delay:
        time.sleep(prewrite_delay)
    if simulate_concurrent_write:
        config.write_bytes(cfg_entry.before + b"\n# concurrent write\n")
    for entry in entries:
        entry.check()
    payload = proposal["text"].encode("utf-8")
    catalog_payload = proposal["catalog_payload"]
    parse = doctor_config_parse(home, proposal["text"], catalog_payload)
    if not parse.get("ok"):
        raise RuntimeError(f"proposed config failed validation: {parse}")
    fault, manifest = checked_snapshot(home, entries, "pre-repair")
    try:
        if proposal["catalog_source"]:
            cat_entry.write(catalog_payload, _write_atomic)
        cfg_entry.write(payload, _write_atomic)
        if simulate_postcheck_failure:
            raise RuntimeError("simulated post-check failure")
        post = doctor_config_parse(home, proposal["text"], catalog_payload)
        if not post.get("ok"):
            raise RuntimeError(f"post-check failed: {post}")
        expected = {entry.path: entry.after_sha if entry.after is not None else entry.before_sha
                    for entry in entries}
        lkg = create_lkg(home, allow_mismatch=allow_mismatch, expected=expected)
        for entry in entries:
            entry.check()
        return {"ok": True, "changes": proposal["changes"], "faultBackup": str(fault),
                "lkg": lkg, "beforeSha256": cfg_entry.before_sha,
                "afterSha256": cfg_entry.after_sha, "postCheck": post,
                "changedFiles": [str(entry.path) for entry in entries if entry.after is not None]}
    except Exception as exc:
        outcome = recover(entries, fault, manifest, _write_atomic)
        if not outcome["ok"] or outcome.get("journalError"):
            raise RuntimeError(f"repair failed: {exc}; recovery was partial: {outcome}") from exc
        raise


def _read_backup_payload(directory, name, digest, size):
    path = txn.check_path(directory / name)
    payload = txn.read_opt(path)
    if (payload is None or type(size) is not int or len(payload) != size
            or txn.sha_bytes(payload) != digest):
        raise ValueError(f"backup {name} missing or does not match its manifest")
    return payload


_UNSET = object()


def read_manifest(path):
    def unique_fields(pairs):
        document = {}
        for key, value in pairs:
            if key in document:
                raise ValueError("duplicate backup manifest field")
            document[key] = value
        return document

    try:
        return json.loads(txn.check_path(path).read_bytes(), object_pairs_hook=unique_fields)
    except (ValueError, OSError) as exc:
        raise ValueError(f"backup manifest unreadable: {type(exc).__name__}") from exc


def _load_backup(backup_dir: Path, home: Path, allow_mismatch: bool, *, current=_UNSET):
    """Read each payload once. Return only the bytes matched to the manifest."""
    txn.check_path(home / "config.toml")
    backup_dir = txn.check_path(backup_dir, directory=True)
    if backup_dir.parent != lkg_root(home) or not backup_dir.name.startswith("lkg-"):
        raise ValueError("expected an LKG directory directly inside the Codex backup area")
    manifest = read_manifest(backup_dir / "manifest.json")
    _validate_status("VERIFIED_LKG", manifest)
    if (manifest.get("tool") != TOOL or "catalog" not in manifest or
            not isinstance(manifest.get("validation"), dict) or
            manifest["validation"].get("ok") is not True):
        raise ValueError("LKG manifest is missing required validation metadata")
    config = _read_backup_payload(backup_dir, "config.toml",
                                  manifest.get("configSha256"), manifest.get("configSize"))
    ref = catalog_reference(config)
    meta = manifest["catalog"]
    cat = None
    if ref is not None:
        dst = txn.config_catalog_path(ref, home)
        if not isinstance(meta, dict) or meta.get("name") != dst.name:
            raise ValueError("manifest catalog role differs from the backed-up config reference")
        cat = _read_backup_payload(backup_dir, dst.name, meta.get("sha256"), meta.get("size"))
        check_catalog_payload(cat)
    elif meta is not None:
        raise ValueError("manifest catalog role is absent from the backed-up config")
    if not allow_mismatch:
        backup_version = manifest.get("codexVersion")
        current = codex_version() if current is _UNSET else current
        version = r"\d+\.\d+\.\d+(?:[-+][\w.+-]+)?"
        if not all(isinstance(v, str) and re.fullmatch(version, v) for v in (backup_version, current)):
            raise ValueError("Codex version unknown; use AllowVersionMismatch only after checking compatibility")
        if re.split(r"[-+]", backup_version)[0] != re.split(r"[-+]", current)[0]:
            raise ValueError(f"backup Codex version {backup_version} incompatible with {current}")
    return manifest, config, cat


def rollback(home: Path, backup_dir: Path, allow_mismatch: bool = False):
    """Restore a VERIFIED_LKG after proving it is intact and compatible."""
    manifest, payload, cat_payload = _load_backup(Path(backup_dir), home, allow_mismatch)
    config = txn.check_path(home / "config.toml")
    config_entry = txn.TxnFile(config, txn.read_opt(config))
    writes = []
    if cat_payload is not None:
        cat = txn.safe_manifest_name(manifest["catalog"]["name"], home)
        writes.append((txn.TxnFile(cat, txn.read_opt(cat)), cat_payload))
    writes.append((config_entry, payload))
    entries = [entry for entry, _ in writes]
    safety, journal = checked_snapshot(home, entries, "pre-rollback")
    try:
        for entry, content in writes:
            entry.write(content)
        for entry in entries:
            entry.check()
    except Exception as exc:
        outcome = recover(entries, safety, journal, _write_atomic)
        if not outcome["ok"] or outcome.get("journalError"):
            raise RuntimeError(f"rollback failed: {exc}; recovery was partial: {outcome}") from exc
        raise
    return {"ok": True, "restoredConfigSha256": config_entry.after_sha,
            "restoredCatalogSha256": txn.sha_bytes(cat_payload),
            "safetyCopy": str(safety), "from": str(backup_dir)}


def compatibility(home, provider, *, apply=False, backup=None, wait=0):
    """Config-only provider repair and rollback for the PowerShell entry point."""
    config = txn.check_path(home / "config.toml")
    entry = txn.TxnFile(config, txn.read_opt(config))
    if backup is not None:
        source = txn.check_path(backup, directory=True)
        if source.parent != lkg_root(home) or not source.name.startswith("compatibility_backup-"):
            raise ValueError("use a compatibility backup directory from this Codex home")
        manifest = read_manifest(source / "manifest.json")
        _validate_status("COMPATIBILITY_BACKUP", manifest)
        files = manifest.get("files")
        if (not isinstance(files, list) or len(files) not in (1, 2) or
                not all(isinstance(item, dict) for item in files) or
                [item.get("name") for item in files] not in
                (["config.toml"], ["config.toml", txn.CATALOG_NAME]) or
                not all(item.get("present") is True for item in files)):
            raise ValueError("invalid compatibility backup file roles")
        cfg_meta = files[0]
        payload = _read_backup_payload(source, "config.toml", cfg_meta.get("sha256"),
                                       cfg_meta.get("size"))
        ref = catalog_reference(payload)
        if (ref is None) != (len(files) == 1):
            raise ValueError("compatibility backup catalog reference does not match manifest")
        if ref is not None:
            cat = txn.config_catalog_path(ref, home)
            cat_meta = files[1]
            catalog = _read_backup_payload(source, cat.name, cat_meta.get("sha256"),
                                           cat_meta.get("size"))
            check_catalog_payload(catalog)
            cat_entry = txn.TxnFile(cat, catalog)
        else:
            cat_entry = None
    else:
        if entry.before is None:
            raise ValueError("config.toml not found")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", provider) or provider.lower() == "openai":
            raise ValueError("select an existing custom provider")
        previous = tomllib.loads(entry.before.decode("utf-8-sig"))
        providers = previous.get("model_providers", {})
        if provider not in providers:
            raise ValueError("custom provider does not exist in config")
        current_cap = providers[provider].get("capabilities", {}).get("remote_compaction")
        already = previous.get("model_provider") == provider and current_cap == "unsupported"
        changes = [] if already else [
            f'Set model_provider to "{provider}"',
            f'Set {provider}.capabilities.remote_compaction to "unsupported"',
        ]
        if not apply or already:
            return {"ok": True, "applied": False, "preview": not apply, "changes": changes}
        ref = catalog_reference(entry.before)
        cat_entry = None
        if ref is not None:
            cat = txn.config_catalog_path(ref, home)
            catalog = cat.read_bytes()
            check_catalog_payload(catalog)
            cat_entry = txn.TxnFile(cat, catalog)
        lines, eol = split_config(entry.before)
        from model_switch import ensure_unsupported_capability
        _set_top(lines, "model_provider", provider)
        ensure_unsupported_capability(lines, provider, [])
        payload = (eol.join(lines) + eol).encode("utf-8")
        proposed = tomllib.loads(payload.decode("utf-8"))
        if proposed.get("model_provider") != provider or catalog_reference(payload) != ref:
            raise ValueError("could not safely rewrite the top-level provider setting")
        checked = doctor_config_parse(home, payload, cat_entry.before if cat_entry else None)
        if not checked.get("ok"):
            raise ValueError("proposed config failed Codex validation")
    entries = [entry, cat_entry] if cat_entry else [entry]
    if backup is None:
        for item in entries:
            item.check()
        safety, journal = _snapshot(home, [item.path for item in entries], "COMPATIBILITY_BACKUP",
                                    {"reason": "pre-compatibility-repair"})
        verify_snapshot(safety, entries)
    else:
        safety, journal = checked_snapshot(home, entries, "pre-compatibility-rollback")
    try:
        entry.write(payload, _write_atomic)
        if wait:
            time.sleep(wait)
        post = doctor_config_parse(home, payload, cat_entry.before if cat_entry else None)
        if not post.get("ok"):
            raise RuntimeError("configuration failed post-write Codex validation")
        for item in entries:
            item.check()
    except Exception as exc:
        outcome = recover(entries, safety, journal, _write_atomic)
        if not outcome["ok"] or outcome.get("journalError"):
            raise RuntimeError(f"compatibility operation failed: {exc}; recovery was partial: {outcome}") from exc
        raise
    return {"ok": True, "applied": backup is None, "rollback": backup is not None,
            "backup": str(safety), "configSha256": entry.after_sha,
            "note": "The backup is private and may contain inline credentials."}


def require_live_test_authorization(home: Path, token: str, *, authorized=False,
                                    gateway_cost_bound=False):
    """Refuse a paid integration test before any credentials or model call."""
    if not authorized:
        raise ValueError("explicit live-test authorization is missing")
    if not gateway_cost_bound:
        raise ValueError("an independently enforced gateway cost bound is required")
    if not isinstance(token, str) or not token:
        raise ValueError("isolated test credential token is missing")
    if (home / "auth.json").exists():
        raise ValueError("refusing to use a copied production auth.json")


def report_value(value):
    """Redact strings before JSON encoding so escapes cannot hide key assignments."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: report_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [report_value(item) for item in value]
    return value


def write_report(destination, home, text):
    dst = txn.check_path(Path(destination).expanduser())
    if (txn.inside(home, dst) or dst.name.lower() in
            {"auth.json", "config.toml", "manifest.json", txn.CATALOG_NAME}):
        raise ValueError("report output must be outside Codex home and use a report filename")
    with dst.open("x", encoding="utf-8") as output:
        output.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Codex config persistence repair V2")
    ap.add_argument("--home", default=os.environ.get("CODEX_HOME") or str(Path.home() / ".codex"))
    ap.add_argument("--diagnose", action="store_true")
    ap.add_argument("--create-lkg", action="store_true")
    ap.add_argument("--repair", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--rollback", default=None)
    ap.add_argument("--allow-version-mismatch", action="store_true")
    ap.add_argument("--prewrite-delay", type=float, default=0.0)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--compatibility-provider")
    ap.add_argument("--compatibility-backup")
    ap.add_argument("--compatibility-wait", type=int, default=0)
    args = ap.parse_args(argv)
    home = Path(args.home).expanduser()

    try:
        if args.compatibility_provider or args.compatibility_backup:
            if (args.apply or args.compatibility_backup) and not args.yes:
                raise ValueError("compatibility apply and rollback require --yes")
            if args.apply and args.compatibility_backup:
                raise ValueError("choose either compatibility apply or rollback")
            if args.json_out and (args.apply or args.compatibility_backup):
                raise ValueError("preview output is only available in preview mode")
            report = compatibility(home, args.compatibility_provider, apply=args.apply,
                                   backup=Path(args.compatibility_backup) if args.compatibility_backup else None,
                                   wait=max(0, args.compatibility_wait))
        elif args.rollback:
            if not args.yes:
                raise SystemExit("--rollback requires --yes")
            report = rollback(home, Path(args.rollback), args.allow_version_mismatch)
        elif args.create_lkg:
            report = create_lkg(home, args.allow_version_mismatch)
        elif args.apply:
            if not args.yes:
                raise SystemExit("--apply requires --yes")
            report = apply_repair(home, args.allow_version_mismatch, args.prewrite_delay)
        elif args.repair:
            proposal = build_proposal(home, args.allow_version_mismatch)
            report = {"ok": True, "preview": True, "changes": proposal["changes"],
                      "catalogSource": proposal["catalog_source"],
                      "note": "Redaction is heuristic. Keep raw snapshots private and review before sharing."}
        else:
            report = diagnose(home, args.allow_version_mismatch)
    except Exception as exc:
        report = {"ok": False, "error": redact(f"{type(exc).__name__}: {exc}")}
        print(json.dumps(report, indent=2), file=sys.stderr)
        return 2
    if args.json_out:
        try:
            write_report(args.json_out, home, json.dumps(report_value(report), ensure_ascii=False, indent=2))
        except (ValueError, OSError) as exc:
            report["reportWriteError"] = str(exc)
    print(json.dumps(report_value(report), indent=2))
    if report.get("reportWriteError"):
        return 2
    return 0 if report.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
