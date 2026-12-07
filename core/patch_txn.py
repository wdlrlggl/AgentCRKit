"""Transactional file helpers for the vault.

Design rules:
  - only files the current transaction actually wrote are ever restored;
  - a file changed by someone else after our write is never overwritten;
  - every restore is verified against the expected bytes;
  - snapshot directories are unique (no same-second collisions);
  - untrusted manifest paths are rejected unless they stay inside the home.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def sha_bytes(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str | None:
    try:
        return sha_bytes(path.read_bytes())
    except FileNotFoundError:
        return None


def read_opt(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def atomic_write(path: Path, data: bytes):
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def unique_dir(parent: Path, prefix: str, suffix: str = "") -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for attempt in range(1000):
        candidate = parent / f"{prefix}-{stamp}-{time.time_ns()}-{attempt}{suffix}"
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError(f"could not create a unique {prefix} directory")


def inside(base: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_manifest_name(value, home: Path) -> Path:
    """Accept only a plain file name that resolves directly inside home."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("manifest catalog name is missing")
    name = Path(value)
    if name.is_absolute() or name.name != value or ".." in name.parts:
        raise ValueError(f"unsafe catalog name in manifest: {value!r}")
    target = home / name
    if target.parent.resolve() != home.resolve():
        raise ValueError(f"catalog escapes home: {value!r}")
    return target


@dataclass
class TxnFile:
    path: Path
    before: bytes | None
    after: bytes | None = None
    existed: bool = field(init=False)

    def __post_init__(self):
        self.existed = self.before is not None

    @property
    def before_sha(self):
        return sha_bytes(self.before)

    @property
    def after_sha(self):
        return sha_bytes(self.after)


def restore_owned(txn: list[TxnFile], writer=None) -> dict:
    """Undo only what this transaction wrote, and only if nothing else touched it.

    Returns {ok, restored, skipped, conflicts, errors}. Never raises for a
    conflict; callers must treat conflicts as partial recovery.
    """
    restored, skipped, conflicts, errors = [], [], [], []
    write = writer or atomic_write
    for item in reversed(txn):
        if item.after is None:
            continue  # we never wrote this file
        current = sha_file(item.path)
        # Something other than us changed it after our write: do not touch it.
        if current != item.after_sha:
            conflicts.append({
                "path": str(item.path),
                "reason": "changed by another writer after this transaction wrote it",
                "expected": item.after_sha,
                "found": current,
            })
            continue
        if not item.existed:
            # We created it and nobody else touched it: safe to remove.
            try:
                item.path.unlink()
                restored.append({"path": str(item.path), "action": "removed"})
            except FileNotFoundError:
                restored.append({"path": str(item.path), "action": "already-absent"})
            except OSError as exc:
                errors.append({"path": str(item.path), "error": str(exc)})
            continue
        try:
            write(item.path, item.before)
            if sha_file(item.path) != item.before_sha:
                errors.append({"path": str(item.path),
                               "error": "restored bytes do not match the snapshot"})
                skipped.append(str(item.path))
            else:
                restored.append({"path": str(item.path), "action": "restored"})
        except OSError as exc:
            errors.append({"path": str(item.path), "error": str(exc)})
    ok = not conflicts and not errors and not skipped
    return {"ok": ok, "restored": restored, "skipped": skipped,
            "conflicts": conflicts, "errors": errors}


def dump_manifest(path: Path, data: dict):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
