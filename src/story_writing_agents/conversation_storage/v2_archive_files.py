"""Descriptor-scoped reads of existing v2 archive sources, with no source writes."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO

from ..conversations import CollaborationEvent, ConversationMetadata
from ..workspace.root_filesystem import (
    lexical_absolute,
    meaningful_directory_identity,
    open_existing_root,
    verify_named_identity,
    walk_directories,
)
from .archive import (
    ConversationArchiveBoundsError, ConversationArchiveSourceChangedError, ConversationArchiveSourceError,
)
from .filesystem_archive_inventory import history_relative, metadata_relative
from .filesystem_history_codec import decode_collaboration_history
from .filesystem_metadata_codec import decode_conversation_metadata


RECORD_BYTES = 67_108_864
_READ_CHUNK = 1024 * 1024
_READ_ONLY = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


@contextmanager
def open_v2_source(root: str | os.PathLike[str]) -> Iterator[V2ArchiveFiles]:
    """Pin one explicit physical directory for the whole read."""
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ConversationArchiveSourceError()
    path = lexical_absolute(Path(root))
    identity = meaningful_directory_identity(os.stat(path, follow_symlinks=False))
    if identity is None:
        raise ConversationArchiveSourceChangedError()
    descriptor = open_existing_root(path, identity)
    try:
        source = V2ArchiveFiles(path, descriptor, identity)
        yield source
        source.verify_root()
    finally:
        os.close(descriptor)


class V2ArchiveFiles:
    """Read and compare names, physical files, and their exact bytes through a pinned root."""

    def __init__(self, root: Path, descriptor: int, identity: tuple[int, int]) -> None:
        self._root = root
        self._descriptor = descriptor
        self._identity = identity
        self.observations: dict[Path, tuple[tuple[int, ...], str] | None] = {}

    def verify_root(self) -> None:
        verify_named_identity(self._root, self._descriptor, self._identity)

    def detached_copy_parent(self) -> Path:
        self.verify_root()
        parent = Path("/tmp").resolve(strict=True)
        if parent.is_relative_to(self._root.resolve(strict=True)):
            raise ConversationArchiveSourceError()
        return parent

    @contextmanager
    def _directory(self, parts: tuple[str, ...]) -> Iterator[int]:
        if any(part in {"", ".", "..", "/"} for part in parts):
            raise ValueError("invalid archive source path")
        descriptor = walk_directories(self._descriptor, parts, create=False)
        try:
            yield descriptor
        finally:
            os.close(descriptor)

    def stat(self, relative: Path) -> os.stat_result:
        with self._directory(relative.parts[:-1]) as parent:
            return os.stat(relative.name, dir_fd=parent, follow_symlinks=False)

    @contextmanager
    def entries(self, relative: Path) -> Iterator[Iterator[str]]:
        with self._directory(relative.parts) as directory, os.scandir(directory) as entries:
            before = _stamp(os.fstat(directory))
            yield (entry.name for entry in entries)
            after = _stamp(os.fstat(directory))
            if before != after or after != _stamp(self.stat(relative)):
                raise ConversationArchiveSourceChangedError()
            self.observations[relative] = (after, "")

    def read_metadata(self, session_id: str, conversation_id: str) -> ConversationMetadata:
        data = self.read(metadata_relative(session_id, conversation_id), limit=RECORD_BYTES)
        return decode_conversation_metadata(
            data.decode("utf-8"), expected_session_id=session_id, expected_conversation_id=conversation_id,
        )

    def read_history(self, session_id: str, conversation_id: str) -> tuple[CollaborationEvent, ...]:
        path = history_relative(session_id, conversation_id)
        data = self.read_optional(path, limit=RECORD_BYTES)
        if data is None:
            return ()
        return decode_collaboration_history(
            data, session_id=session_id, conversation_id=conversation_id, logical_artifact=str(path),
        )

    def read_optional(self, relative: Path, *, limit: int) -> bytes | None:
        try:
            return self.read(relative, limit=limit)
        except FileNotFoundError:
            self.observations[relative] = None
            return None

    def read(self, relative: Path, *, limit: int) -> bytes:
        data = self._read(relative, limit=limit, capture=True, copy_to=None)
        assert data is not None
        return data

    def verify_or_copy(self, relative: Path, *, limit: int, copy_to: BinaryIO | None = None) -> None:
        self._read(relative, limit=limit, capture=False, copy_to=copy_to)

    def _read(
        self, relative: Path, *, limit: int, capture: bool, copy_to: BinaryIO | None
    ) -> bytes | None:
        with self._directory(relative.parts[:-1]) as parent:
            descriptor = os.open(relative.name, _READ_ONLY, dir_fd=parent)
            with os.fdopen(descriptor, "rb") as file:
                metadata = os.fstat(file.fileno())
                before = _stamp(metadata)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    raise ConversationArchiveSourceChangedError()
                if metadata.st_size > limit:
                    raise ConversationArchiveBoundsError()
                count = 0
                digest = sha256()
                saved = bytearray() if capture else None
                while chunk := file.read(_READ_CHUNK):
                    count += len(chunk)
                    if count > limit:
                        raise ConversationArchiveBoundsError()
                    digest.update(chunk)
                    if saved is not None:
                        saved.extend(chunk)
                    if copy_to is not None:
                        copy_to.write(chunk)
                if count != metadata.st_size or before != _stamp(os.fstat(file.fileno())):
                    raise ConversationArchiveSourceChangedError()
            if before != _stamp(os.stat(relative.name, dir_fd=parent, follow_symlinks=False)):
                raise ConversationArchiveSourceChangedError()
        if before != _stamp(self.stat(relative)):
            raise ConversationArchiveSourceChangedError()
        self.observations[relative] = (before, digest.hexdigest())
        return None if saved is None else bytes(saved)


def _stamp(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev, value.st_ino, value.st_mode, value.st_nlink, value.st_size,
        value.st_mtime_ns, value.st_ctime_ns,
    )
