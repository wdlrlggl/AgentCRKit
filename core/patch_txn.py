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
import stat
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

CATALOG_NAME = "magpie-desktop-models.json"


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
    path = check_path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        check_path(path)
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


def check_path(path: Path, *, directory: bool = False) -> Path:
    """Check the lexical path without following a link in any component."""
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("parent traversal is not allowed")
    if os.name == "nt" and any(":" in part or part.endswith((" ", "."))
                               for part in path.parts[1:]):
        raise ValueError("Windows stream and trailing-dot/space aliases are not allowed")
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError(f"links and reparse points are not allowed: {component}")
        if component != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"expected directory: {component}")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"expected an unaliased regular file: {component}")
    return path


def safe_manifest_name(value, home: Path) -> Path:
    if value != CATALOG_NAME:
        raise ValueError("unsupported catalog file role; expected " + CATALOG_NAME)
    return check_path(home / CATALOG_NAME)


def config_catalog_path(value: str, home: Path) -> Path:
    """Accept only the authorized file, as its basename or exact absolute path."""
    target = safe_manifest_name(CATALOG_NAME, home)
    if value == CATALOG_NAME:
        return target
    if not isinstance(value, str):
        raise ValueError("catalog reference must be a non-empty string")
    lexical = value.replace("\\", "/") if os.name == "nt" else value
    if lexical != target.as_posix():
        raise ValueError(f"catalog reference must be {CATALOG_NAME} or its exact path inside Codex home")
    return target


@dataclass
class TxnFile:
    path: Path
    before: bytes | None
    after: bytes | None = None
    uncertain: bool = field(default=False, init=False)
    existed: bool = field(init=False)

    def __post_init__(self):
        self.existed = self.before is not None

    @property
    def before_sha(self):
        return sha_bytes(self.before)

    @property
    def after_sha(self):
        return sha_bytes(self.after)

    def check(self):
        check_path(self.path)
        expected = self.before_sha if self.after is None else self.after_sha
        if sha_file(self.path) != expected:
            raise RuntimeError(f"{self.path.name} changed by another writer; concurrent write conflict")

    def write(self, payload: bytes, writer=None):
        self.check()
        self.uncertain = True
        (writer or atomic_write)(self.path, payload)
        self.uncertain = False
        self.after = payload
        self.check()


def restore_owned(txn: list[TxnFile], writer=None) -> dict:
    """Undo only what this transaction wrote, and only if nothing else touched it.

    Returns {ok, restored, skipped, conflicts, errors}. Never raises for a
    conflict; callers must treat conflicts as partial recovery.
    """
    restored, skipped, conflicts, errors = [], [], [], []
    write = writer or atomic_write
    for item in reversed(txn):
        if item.after is None and not item.uncertain:
            continue  # we never wrote this file
        try:
            check_path(item.path)
            current = sha_file(item.path)
        except (ValueError, OSError) as exc:
            errors.append({"path": str(item.path), "error": str(exc)})
            continue
        if item.uncertain:
            if current != item.before_sha:
                conflicts.append({"path": str(item.path), "reason": "write outcome uncertain"})
            continue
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
                if sha_file(item.path) is None:
                    restored.append({"path": str(item.path), "action": "removed"})
                else:
                    conflicts.append({"path": str(item.path), "reason": "file recreated during recovery"})
            except FileNotFoundError:
                restored.append({"path": str(item.path), "action": "already-absent"})
            except OSError as exc:
                errors.append({"path": str(item.path), "error": str(exc)})
            continue
        try:
            item.check()
            write(item.path, item.before)
            if sha_file(item.path) != item.before_sha:
                errors.append({"path": str(item.path),
                               "error": "restored bytes do not match the snapshot"})
                skipped.append(str(item.path))
            else:
                restored.append({"path": str(item.path), "action": "restored"})
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append({"path": str(item.path), "error": str(exc)})
    ok = not conflicts and not errors and not skipped
    return {"ok": ok, "restored": restored, "skipped": skipped,
            "conflicts": conflicts, "errors": errors}


def dump_manifest(path: Path, data: dict):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
