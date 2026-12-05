"""Own the linked worktree's conventional index lock and exact commit receipt."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import struct
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Iterator
from uuid import uuid4

from .session_generation import GitSessionGenerationIdentity


_INDEX_MAX_BYTES = 64 * 1024 * 1024
_RECEIPT = "story-selected-commit.json"
_INDEX = "index"
_INDEX_LOCK = "index.lock"


@dataclass(frozen=True, slots=True)
class SelectedCommitReceipt:
    preview_id: str
    branch: str
    base_head: str
    base_tree: str
    predicted_tree: str
    commit_id: str
    prior_index_sha256: str
    proposed_index_sha256: str
    worktree_identity: tuple[int, int]
    administrative_identity: tuple[int, int]
    lock_identity: tuple[int, int]
    outcome: str | None
    schema_version: int = 1


@contextmanager
def open_administrative_directory(generation: GitSessionGenerationIdentity) -> Iterator[int]:
    """Open the exact physical linked-worktree Git administration directory."""
    path = generation.administrative_root
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if (
            (opened.st_dev, opened.st_ino) != generation.administrative_identity
            or (opened.st_dev, opened.st_ino) != _identity(os.lstat(path))
        ):
            raise OSError("Git administration directory changed")
        yield fd
        if _identity(os.lstat(path)) != generation.administrative_identity:
            raise OSError("Git administration directory changed")
    finally:
        os.close(fd)


def _identity(observed: os.stat_result) -> tuple[int, int]:
    return observed.st_dev, observed.st_ino


def _read(directory: int, name: str, limit: int) -> tuple[bytes, tuple[int, int]]:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as file:
        original = os.fstat(file.fileno())
        if not stat.S_ISREG(original.st_mode) or original.st_nlink != 1 or original.st_size > limit:
            raise OSError("Git administration file is unsafe or oversized")
        data = file.read(limit + 1)
        final = os.fstat(file.fileno())
    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if len(data) > limit or _identity(original) != _identity(current) or (
        original.st_size, original.st_mtime_ns, original.st_ctime_ns
    ) != (final.st_size, final.st_mtime_ns, final.st_ctime_ns):
        raise OSError("Git administration file changed")
    return data, _identity(original)


def read_live_index(directory: int) -> bytes:
    return _read(directory, _INDEX, _INDEX_MAX_BYTES)[0]


def index_lock_facts(directory: int) -> tuple[str, tuple[int, int]] | None:
    try:
        data, identity = _read(directory, _INDEX_LOCK, _INDEX_MAX_BYTES)
    except FileNotFoundError:
        return None
    return hashlib.sha256(data).hexdigest(), identity


def read_receipt(directory: int) -> SelectedCommitReceipt | None:
    try:
        data, _ = _read(directory, _RECEIPT, 4096)
    except FileNotFoundError:
        return None
    value = json.loads(data)
    identities = ("worktree_identity", "administrative_identity", "lock_identity")
    if type(value) is not dict or any(type(value.get(key)) is not list for key in identities):
        raise ValueError("invalid selected commit receipt")
    for key in identities:
        value[key] = tuple(value[key])
    receipt = SelectedCommitReceipt(**value)
    if _receipt_bytes(receipt) != data:
        raise ValueError("invalid selected commit receipt")
    return receipt


def publish_receipt(directory: int, receipt: SelectedCommitReceipt) -> None:
    created = f".story-selected-commit-{uuid4().hex}.tmp"
    fd = os.open(created, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        _write(fd, _receipt_bytes(receipt))
        os.replace(created, _RECEIPT, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(fd)
        try:
            os.unlink(created, dir_fd=directory)
        except FileNotFoundError:
            pass


def _receipt_bytes(receipt: SelectedCommitReceipt) -> bytes:
    return (json.dumps(asdict(receipt), sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


@dataclass(slots=True)
class SelectedIndexLock:
    directory: int
    identity: tuple[int, int]
    retained: bool = False


@contextmanager
def prepare_index_lock(directory: int, contents: bytes) -> Iterator[SelectedIndexLock]:
    mode = stat.S_IMODE(os.stat(_INDEX, dir_fd=directory, follow_symlinks=False).st_mode) & 0o666
    fd = os.open(
        _INDEX_LOCK, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=directory,
    )
    lock = SelectedIndexLock(directory, _identity(os.fstat(fd)))
    try:
        _write(fd, contents)
        yield lock
    finally:
        os.close(fd)
        if not lock.retained:
            cleanup_owned_index_lock(directory, lock.identity)


def _write(fd: int, data: bytes) -> None:
    cursor = 0
    while cursor < len(data):
        cursor += os.write(fd, data[cursor:])
    os.fsync(fd)


def cleanup_owned_index_lock(directory: int, expected: tuple[int, int]) -> None:
    try:
        observed = os.stat(_INDEX_LOCK, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    if _identity(observed) != expected:
        raise OSError("Git index lock ownership changed")
    os.unlink(_INDEX_LOCK, dir_fd=directory)
    os.fsync(directory)


def install_owned_index(directory: int, receipt: SelectedCommitReceipt) -> None:
    if index_lock_facts(directory) != (receipt.proposed_index_sha256, receipt.lock_identity):
        raise OSError("Git index lock no longer has the confirmed bytes")
    if hashlib.sha256(read_live_index(directory)).hexdigest() != receipt.prior_index_sha256:
        raise OSError("Git index changed")
    os.replace(_INDEX_LOCK, _INDEX, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


def encode_index(entries: dict[str, tuple[str, str]], algorithm: str) -> bytes:
    """Encode Git index v2 entries with untrusted stat cache fields deliberately empty."""
    chunks = [struct.pack(">4sII", b"DIRC", 2, len(entries))]
    for path, (mode, oid) in sorted(entries.items(), key=lambda item: item[0].encode("utf-8")):
        name = path.encode("utf-8")
        stat_fields = (0, 0, 0, 0, 0, 0, int(mode, 8), 0, 0, 0)
        entry = struct.pack(">10I", *stat_fields) + bytes.fromhex(oid)
        entry += struct.pack(">H", min(0xFFF, len(name))) + name + b"\0"
        chunks.append(entry + b"\0" * (-len(entry) % 8))
    data = b"".join(chunks)
    return data + hashlib.new(algorithm, data).digest()
