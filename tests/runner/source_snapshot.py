"""Bind test evidence to the exact checkout inputs used by the runner."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path


class SourceSnapshotError(ValueError):
    """The checkout cannot be identified reliably."""


def _git(checkout: Path, *args: str) -> str:
    completed = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True)
    if completed.returncode:
        raise SourceSnapshotError(completed.stderr.strip() or f"Git failed: {args}")
    return completed.stdout.rstrip("\n")


def snapshot(checkout: Path, *, exclude: tuple[str, ...] = ()) -> dict:
    checkout = checkout.resolve(strict=True)
    root = _git(checkout, "rev-parse", "--show-toplevel")
    if Path(root).resolve() != checkout:
        raise SourceSnapshotError("checkout must be the repository root")
    records: dict[str, str] = {}
    excluded = {Path(value).resolve() for value in exclude}

    def inputs(repository: Path, prefix: str = "") -> None:
        raw = subprocess.check_output([
            "git", "-C", str(repository), "ls-files", "--cached", "--others",
            "--exclude-standard", "-z",
        ])
        for item in sorted(set(raw.split(b"\0")) - {b""}):
            relative = os.fsdecode(item)
            path = repository / relative
            if path.resolve() in excluded:
                continue
            label = prefix + relative
            try:
                info = path.lstat()
            except FileNotFoundError:
                records[label] = "absent"
                continue
            if stat.S_ISLNK(info.st_mode):
                records[label] = "link:" + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
            elif stat.S_ISREG(info.st_mode):
                before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                raw_bytes = path.read_bytes()
                after = path.lstat()
                if before != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    raise SourceSnapshotError(f"source changed while hashing: {path}")
                records[label] = f"file:{info.st_mode & 0o111}:{hashlib.sha256(raw_bytes).hexdigest()}"
            elif stat.S_ISDIR(info.st_mode) and (path / ".git").exists():
                records[label] = "submodule:" + _git(path, "rev-parse", "HEAD")
                inputs(path, label + "/")
            else:
                records[label] = "nonregular"

    inputs(checkout)
    exclusions = [f":(literal,exclude){path.relative_to(checkout).as_posix()}"
                  for path in excluded if path.is_relative_to(checkout)]
    identity = {
        "checkout_sha": _git(checkout, "rev-parse", "HEAD"),
        "checkout_tree": _git(checkout, "rev-parse", "HEAD^{tree}"),
        "porcelain": _git(checkout, "status", "--porcelain", "--untracked-files=all", "--", ".", *exclusions),
        "inputs": records,
    }
    identity["digest"] = "sha256:" + hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return identity
