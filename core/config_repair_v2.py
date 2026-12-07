#!/usr/bin/env python3
"""Codex config persistence repair V2 (LKG backups + model catalog recovery).

Default mode is read-only diagnosis. -Repair is a preview; -Repair -Apply -Yes
performs safe writes. Backups contain config.toml + the model catalog only;
auth.json and credentials are never copied.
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
    raw = path.read_text(encoding="utf-8")
    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines()
    return lines, eol


def get_value(lines, key):
    pat = re.compile(r'^\s*' + re.escape(key) + r'\s*=\s*"([^"]*)"')
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1)
    return None


def provider_info(lines, provider):
    section = False
    cap = None
    cap_section = False
    has_base = False
    for line in lines:
        if re.match(r'^\s*\[model_providers\.' + re.escape(provider) + r'\]\s*$', line):
            section = True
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
    return {"exists": section or cap_section, "has_base_url": has_base, "capability": cap}


def catalog_path(home: Path, rel):
    if not rel:
        return None
    p = Path(rel)
    return p if p.is_absolute() else home / p


def catalog_info(home: Path, lines, model=None):
    rel = get_value(lines, "model_catalog_json")
    path = catalog_path(home, rel)
    info = {"configured": bool(rel), "rel": rel, "path": str(path) if path else None,
            "exists": bool(path and path.is_file()), "valid_json": None,
            "model_match": None, "models": None, "error": None}
    if not path:
        # A catalog file may exist without being referenced.
        fallback = home / "magpie-desktop-models.json"
        info["fallback_exists"] = fallback.is_file()
        return info
    if not path.is_file():
        return info
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        info["valid_json"] = True
        models = data.get("models") if isinstance(data, dict) else None
        if isinstance(models, list):
            info["models"] = len(models)
            slugs = []
            for m in models:
                if isinstance(m, dict):
                    for key in ("slug", "id", "model", "name"):
                        if isinstance(m.get(key), str):
                            slugs.append(m[key])
            info["model_match"] = (model in slugs or
                                   any(model and model in s for s in slugs)) if model else None
        else:
            info["model_match"] = None
    except (OSError, json.JSONDecodeError) as exc:
        info["valid_json"] = False
        info["error"] = f"{type(exc).__name__}: {exc}"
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


def doctor_config_parse(home: Path, config_text=None, catalog_src: Path | None = None):
    """Validate a proposed config using the installed Codex in a temp home."""
    temp = Path(os.environ.get("TEMP", ".")) / f"codex-vault-validate-{os.getpid()}-{time.time_ns()}"
    temp.mkdir(parents=True, exist_ok=True)
    try:
        if config_text is not None:
            (temp / "config.toml").write_text(config_text, encoding="utf-8")
        else:
            shutil.copy(home / "config.toml", temp / "config.toml")
        src = catalog_src or (home / "magpie-desktop-models.json")
        if src and src.is_file():
            shutil.copy(src, temp / src.name)
        exe = shutil.which("codex")
        if not exe:
            return {"ok": False, "reason": "codex not found", "parse": None}
        env = dict(os.environ)
        env["CODEX_HOME"] = str(temp)
        proc = subprocess.run([exe, "doctor", "--json"], capture_output=True, text=True,
                              timeout=120, env=env, encoding="utf-8", errors="replace")
        if proc.returncode > 1 or not proc.stdout.strip().startswith("{"):
            return {"ok": False, "reason": "doctor failed", "parse": None,
                    "stderr": proc.stderr[:300]}
        doc = json.loads(proc.stdout)
        parse = doc.get("checks", {}).get("config.load", {}).get("details", {}).get("config.toml parse")
        provider = doc.get("checks", {}).get("config.load", {}).get("details", {}).get("model provider")
        return {"ok": parse == "ok", "parse": parse, "provider": provider}
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def lkg_root(home: Path):
    return home / BACKUP_DIR


def create_lkg(home: Path, allow_mismatch=False):
    config = home / "config.toml"
    if not config.is_file():
        raise ValueError("config.toml not found")
    lines, _ = read_lines(config)
    rel = get_value(lines, "model_catalog_json")
    cat = catalog_path(home, rel)
    if cat and not cat.is_file():
        raise ValueError("model catalog missing; cannot create LKG")
    parse = doctor_config_parse(home, config.read_text(encoding="utf-8"), cat)
    if not parse.get("ok"):
        raise ValueError(f"config validation failed: {parse}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    cfg_hash = sha256(config)
    dest = lkg_root(home) / f"lkg-{stamp}-{cfg_hash[:8]}"
    if dest.exists():
        dest = lkg_root(home) / f"lkg-{stamp}-{time.time_ns()}"
    dest.mkdir(parents=True, exist_ok=False)
    shutil.copy2(config, dest / "config.toml")
    catalog_meta = None
    if cat and cat.is_file():
        shutil.copy2(cat, dest / cat.name)
        catalog_meta = {"name": cat.name, "sha256": sha256(cat), "size": cat.stat().st_size,
                        "source": str(cat)}
    manifest = {
        "schemaVersion": 1,
        "tool": TOOL,
        "status": "VERIFIED_LKG",
        "createdAt": now(),
        "codexVersion": codex_version(),
        "magpieVersion": magpie_version(),
        "configSha256": cfg_hash,
        "configSize": config.stat().st_size,
        "catalog": catalog_meta,
        "validation": parse,
        "model": get_value(lines, "model"),
        "provider": get_value(lines, "model_provider"),
        "note": "auth.json is intentionally excluded",
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    return {"path": str(dest), "manifest": manifest}


def find_lkg(home: Path, allow_mismatch=False):
    root = lkg_root(home)
    if not root.is_dir():
        return []
    current = codex_version()
    valid = []
    for d in sorted(root.glob("lkg-*"), key=lambda p: p.stat().st_mtime, reverse=True):
        man = d / "manifest.json"
        if not man.is_file():
            continue
        try:
            m = json.loads(man.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(m, dict):
            continue
        if m.get("status") != "VERIFIED_LKG":
            continue
        cfg = d / "config.toml"
        if not cfg.is_file() or sha256(cfg) != m.get("configSha256"):
            continue
        cat = m.get("catalog")
        if cat:
            try:
                cp = d / txn.safe_manifest_name(cat.get("name"), d)
            except ValueError:
                continue
            if not cp.is_file() or sha256(cp) != cat.get("sha256"):
                continue
        if not allow_mismatch and current and m.get("codexVersion"):
            if m["codexVersion"].split("-")[0] != current.split("-")[0]:
                continue
        valid.append({"path": str(d), "manifest": m})
    return valid


def diagnose(home: Path, allow_mismatch=False):
    config = home / "config.toml"
    checks = {"home": str(home), "configExists": config.is_file()}
    if not config.is_file():
        checks["config"] = {"ok": False, "reason": "config.toml missing"}
        checks["lkg"] = {"ok": False, "reason": "no config"}
        return checks
    lines, _ = read_lines(config)
    model = get_value(lines, "model")
    provider = get_value(lines, "model_provider")
    # Magpie 0.1.5847+ gateway mode: model_provider is omitted (or explicitly
    # openai) and requests are routed by the provider/model prefix through
    # openai_base_url. Do not demand a custom magpie provider in that mode.
    gateway = provider in (None, "openai")
    p = provider_info(lines, provider or "")
    cat = catalog_info(home, lines, model)
    checks.update({
        "model": model, "provider": provider,
        "mode": "gateway-openai" if gateway else "custom-provider",
        "providerInfo": p,
        "catalog": cat,
        "configParse": doctor_config_parse(home, config.read_text(encoding="utf-8"),
                                            catalog_path(home, cat.get("rel"))),
    })
    issues = []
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
    if cat["configured"] and not cat["exists"]:
        issues.append("model catalog file missing")
    if cat.get("valid_json") is False:
        issues.append("model catalog JSON corrupt")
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
        if pat.match(line):
            lines[i] = f'{key} = "{value}"'
            return
    # insert after top-level model
    for i, line in enumerate(lines):
        if re.match(r'^\s*model\s*=', line):
            lines.insert(i + 1, f'{key} = "{value}"')
            return
    lines.insert(0, f'{key} = "{value}"')


def build_proposal(home: Path, allow_mismatch=False):
    config = home / "config.toml"
    lines, eol = read_lines(config)
    model = get_value(lines, "model")
    provider = get_value(lines, "model_provider") or "openai"
    gateway = provider == "openai"
    info = provider_info(lines, provider)
    if not gateway and not info["exists"]:
        raise ValueError(f"provider {provider!r} section missing; refusing to invent it")
    cat = catalog_info(home, lines, model)
    lkg = find_lkg(home, allow_mismatch)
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

    # catalog
    rel = get_value(lines, "model_catalog_json")
    target = catalog_path(home, rel) if rel else None
    need_catalog = False
    if not rel:
        need_catalog = True
        target = home / "magpie-desktop-models.json"
        changes.append("add model_catalog_json")
    elif not target or not target.is_file() or not catalog_info(home, lines, model).get("valid_json"):
        need_catalog = True
        standard = home / "magpie-desktop-models.json"
        if target and target.parent != home:
            target = standard
            changes.append(f"replace invalid catalog path with {target.name}")
        elif target and target.name != "magpie-desktop-models.json":
            target = standard
            changes.append("replace non-standard catalog path with magpie-desktop-models.json")
        else:
            changes.append("restore model catalog file")
    if need_catalog:
        for item in lkg:
            cat_meta = item["manifest"].get("catalog")
            if not cat_meta:
                continue
            src = Path(item["path"]) / cat_meta["name"]
            if src.is_file():
                catalog_source = src
                break
        if catalog_source is None:
            raise ValueError("no verified LKG catalog available")
        _set_top(lines, "model_catalog_json", target.name if target.parent == home else str(target))

    text = "\n".join(lines) + eol
    return {"lines": lines, "eol": eol, "text": text, "changes": changes,
            "catalog_source": str(catalog_source) if catalog_source else None,
            "catalog_target": str(target) if need_catalog else (str(target) if target else None)}


def _write_atomic(path: Path, data: bytes):
    """Single atomic writer for the whole engine (also used by tests to inject)."""
    txn.atomic_write(path, data)


def _validate_status(expected: str, manifest: dict):
    if not isinstance(manifest, dict):
        raise ValueError("manifest is not a JSON object")
    if manifest.get("status") != expected:
        raise ValueError(f"manifest status {manifest.get('status')!r} != {expected!r}")
    if manifest.get("schemaVersion") != 1:
        raise ValueError(f"unsupported manifest schemaVersion {manifest.get('schemaVersion')!r}")


def _snapshot(home: Path, paths, status: str, extra: dict | None = None):
    """Write a unique snapshot of the given files before any write happens."""
    fault = txn.unique_dir(lkg_root(home), status.lower())
    entries = []
    for path in paths:
        if path is None:
            continue
        data = txn.read_opt(path)
        if data is None:
            entries.append({"name": path.name, "present": False})
            continue
        (fault / path.name).write_bytes(data)
        entries.append({"name": path.name, "present": True,
                        "sha256": txn.sha_bytes(data), "size": len(data)})
    manifest = {
        "schemaVersion": 1, "status": status, "createdAt": now(),
        "files": entries, "note": "local, private; may contain inline secrets",
    }
    if extra:
        manifest.update(extra)
    txn.dump_manifest(fault / "manifest.json", manifest)
    return fault, manifest


def apply_repair(home: Path, allow_mismatch=False, prewrite_delay=0.0,
                 simulate_concurrent_write=False, simulate_postcheck_failure=False):
    config = home / "config.toml"
    before_hash = sha256(config)
    proposal = build_proposal(home, allow_mismatch)
    if prewrite_delay:
        time.sleep(prewrite_delay)
    if simulate_concurrent_write:
        config.write_text(config.read_text(encoding="utf-8") + "\n# concurrent write\n",
                          encoding="utf-8")
    if sha256(config) != before_hash:
        raise RuntimeError("config changed during repair (concurrent writer); aborted")
    parse = doctor_config_parse(home, proposal["text"],
                                Path(proposal["catalog_source"]) if proposal["catalog_source"] else None)
    if not parse.get("ok"):
        raise RuntimeError(f"proposed config failed validation: {parse}")
    if sha256(config) != before_hash:
        raise RuntimeError("config changed during repair validation (concurrent writer); aborted")

    cat_rel = get_value(read_lines(config)[0], "model_catalog_json")
    old_cat = catalog_path(home, cat_rel)
    new_cat = Path(proposal["catalog_target"]) if proposal["catalog_source"] else None
    targets = [p for p in {config, old_cat, new_cat} if p is not None]
    if any(not txn.inside(home, p) for p in targets):
        raise ValueError("refusing to write outside the Codex home")

    fault, fault_manifest = _snapshot(home, targets, "FAULT_STATE",
                                      {"reason": "pre-repair"})
    owned: list[txn.TxnFile] = []
    changed_files = []
    try:
        if proposal["catalog_source"]:
            src = Path(proposal["catalog_source"])
            dst = Path(proposal["catalog_target"])
            entry = txn.TxnFile(dst, txn.read_opt(dst))
            _write_atomic(dst, src.read_bytes())
            entry.after = txn.read_opt(dst)
            owned.append(entry)
            changed_files.append(str(dst))
        if sha256(config) != before_hash:
            raise RuntimeError("config changed before write (concurrent writer); aborted")
        entry = txn.TxnFile(config, txn.read_opt(config))
        # Last-moment check: shrink the TOCTOU window as far as practical.
        last_seen = entry.before_sha
        if txn.sha_file(config) != last_seen:
            raise RuntimeError("config changed immediately before write "
                               "(concurrent writer); aborted")
        _write_atomic(config, proposal["text"].encode("utf-8"))
        entry.after = proposal["text"].encode("utf-8")
        owned.append(entry)
        changed_files.append(str(config))
        # If someone else wrote between our replace and this check, their bytes
        # are present. Do not adopt them as ours: surface it and leave them.
        if txn.sha_file(config) != entry.after_sha:
            raise RuntimeError("config changed immediately after write "
                               "(concurrent writer); leaving their bytes in place")
        if simulate_postcheck_failure:
            raise RuntimeError("simulated post-check failure")
        post = doctor_config_parse(home, config.read_text(encoding="utf-8"),
                                   new_cat)
        if not post.get("ok"):
            raise RuntimeError(f"post-check failed: {post}")
        lkg = create_lkg(home, allow_mismatch=allow_mismatch)
        return {"ok": True, "changes": proposal["changes"], "faultBackup": str(fault),
                "lkg": lkg, "beforeSha256": before_hash,
                "afterSha256": sha256(config), "postCheck": post,
                "changedFiles": changed_files}
    except Exception:
        outcome = txn.restore_owned(owned, _write_atomic)
        # Record what happened next to the snapshot, without changing success/failure.
        fault_manifest["recovery"] = outcome
        try:
            txn.dump_manifest(fault / "manifest.json", fault_manifest)
        except OSError:
            pass
        if not outcome["ok"]:
            raise RuntimeError(
                "repair failed and recovery was partial; refusing to report success. "
                f"conflicts={outcome['conflicts']} errors={outcome['errors']}") from None
        raise


def _load_backup(backup_dir: Path, home: Path, allow_mismatch: bool):
    """Validate a backup before any target is touched."""
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("backup manifest missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"backup manifest unreadable: {type(exc).__name__}") from None
    _validate_status("VERIFIED_LKG", manifest)
    cfg = backup_dir / "config.toml"
    if not cfg.is_file():
        raise ValueError("backup config.toml missing")
    expected = manifest.get("configSha256")
    if not isinstance(expected, str) or sha256(cfg) != expected:
        raise ValueError("backup config.toml does not match its manifest (tampered or corrupt)")
    catalog = manifest.get("catalog")
    cat_src = None
    if catalog:
        if not isinstance(catalog, dict):
            raise ValueError("manifest catalog entry is malformed")
        cat_src = backup_dir / txn.safe_manifest_name(catalog.get("name"), backup_dir)
        if not cat_src.is_file():
            raise ValueError("backup catalog missing")
        if sha256(cat_src) != catalog.get("sha256"):
            raise ValueError("backup catalog does not match its manifest (tampered or corrupt)")
    backup_version = manifest.get("codexVersion")
    current = codex_version()
    if not allow_mismatch:
        if not backup_version:
            raise ValueError("backup Codex version unknown; pass -AllowVersionMismatch to override")
        if not current:
            raise ValueError("current Codex version unknown; cannot prove compatibility")
        if backup_version.split("-")[0] != current.split("-")[0]:
            raise ValueError(
                f"backup Codex version {backup_version} incompatible with {current}")
    return manifest, cfg, cat_src


def rollback(home: Path, backup_dir: Path, allow_mismatch: bool = False):
    """Restore a VERIFIED_LKG after proving it is intact and compatible."""
    backup_dir = Path(backup_dir)
    manifest, cfg_src, cat_src = _load_backup(backup_dir, home, allow_mismatch)
    if not txn.inside(lkg_root(home), backup_dir):
        raise ValueError("backup directory is outside the Codex home backup area")
    config = home / "config.toml"
    payload = cfg_src.read_bytes()
    cat_payload = cat_src.read_bytes() if cat_src else None
    cat_dst = txn.safe_manifest_name(manifest["catalog"]["name"], home) if cat_src else None

    safety, _ = _snapshot(home, [config, cat_dst], "FAULT_STATE",
                          {"reason": "pre-rollback"})
    owned: list[txn.TxnFile] = []
    try:
        if cat_src:
            entry = txn.TxnFile(cat_dst, txn.read_opt(cat_dst))
            txn.atomic_write(cat_dst, cat_payload)
            entry.after = txn.read_opt(cat_dst)
            owned.append(entry)
        entry = txn.TxnFile(config, txn.read_opt(config))
        txn.atomic_write(config, payload)
        entry.after = txn.read_opt(config)
        owned.append(entry)
        if sha256(config) != manifest["configSha256"]:
            raise RuntimeError("restored config hash does not match the backup")
        if cat_src and sha256(cat_dst) != manifest["catalog"]["sha256"]:
            raise RuntimeError("restored catalog hash does not match the backup")
    except Exception:
        outcome = txn.restore_owned(owned, _write_atomic)
        if not outcome["ok"]:
            raise RuntimeError(
                "rollback failed and recovery was partial. "
                f"conflicts={outcome['conflicts']} errors={outcome['errors']}") from None
        raise
    return {"ok": True, "restoredConfigSha256": sha256(config),
            "restoredCatalogSha256": sha256(cat_dst) if cat_src else None,
            "safetyCopy": str(safety), "from": str(backup_dir)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Codex config persistence repair V2")
    ap.add_argument("--home", default=str(Path.home() / ".codex"))
    ap.add_argument("--diagnose", action="store_true")
    ap.add_argument("--create-lkg", action="store_true")
    ap.add_argument("--repair", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--rollback", default=None)
    ap.add_argument("--allow-version-mismatch", action="store_true")
    ap.add_argument("--prewrite-delay", type=float, default=0.0)
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    home = Path(args.home).expanduser()

    try:
        if args.rollback:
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
                      "proposedConfig": redact(proposal["text"]),
                      "note": "secrets are redacted here; the on-disk snapshot keeps raw bytes"}
        else:
            report = diagnose(home, args.allow_version_mismatch)
    except Exception as exc:
        report = {"ok": False, "error": redact(f"{type(exc).__name__}: {exc}")}
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        print(redact(json.dumps(report, ensure_ascii=False, indent=2)), file=sys.stderr)
        return 2
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(redact(json.dumps(report, ensure_ascii=False, indent=2))[:6000])
    return 0 if report.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
