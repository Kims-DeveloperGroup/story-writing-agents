"""Source-only access to exact historical schema-v2 conversations and archive bytes."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..conversations import CollaborationReadableRecord, project_collaboration_readable_history
from ..errors import ConversationNotFoundError, WorkspaceVersionUnsupportedError
from ..workspace.schema import (
    WORKSPACE_INITIALIZATION_JOURNAL_PATH,
    WORKSPACE_MARKER_PATH,
    decode_workspace_marker,
    validate_workspace_identifier,
)
from .archive import (
    ConversationArchive,
    ConversationArchiveError,
    ConversationArchiveSourceChangedError,
    ConversationArchiveSourceError,
    serialize_conversation_archive,
)
from .contracts import ConversationStorageBackend
from .filesystem_archive_inventory import FilesystemArchiveInventory
from .sqlite import read_detached_sqlite_conversation_archive
from .sqlite_database import SQLITE_DATABASE_PATH
from .storage_activation_codec import CONVERSATION_STORAGE_ACTIVATION_STATE_PATH, decode_storage_activation
from .v2_archive_files import V2ArchiveFiles, open_v2_source


__all__ = ["read_v2_archive", "export_v2_archive_bytes", "read_v2_history"]
_MARKER_BYTES = 64 * 1024
_SQLITE_ARCHIVE_COPY_BYTES = 256 * 1024 * 1024
_SIDECARS = ("-journal", "-wal", "-shm")


def read_v2_archive(root: str | os.PathLike[str]) -> ConversationArchive:
    """Read one validated v2 archive from the existing physical root and selected store."""
    try:
        with open_v2_source(root) as source:
            if _backend(source) is ConversationStorageBackend.SQLITE:
                return _read_sqlite(source)
            return _read_filesystem(source)
    except (ConversationArchiveError, WorkspaceVersionUnsupportedError):
        raise
    except Exception:
        raise ConversationArchiveSourceError() from None


def export_v2_archive_bytes(root: str | os.PathLike[str]) -> bytes:
    """Return canonical v2 JSON and its existing SHA-256 digest without a destination write."""
    return serialize_conversation_archive(read_v2_archive(root))


def read_v2_history(
    root: str | os.PathLike[str], session_id: str, conversation_id: str
) -> tuple[CollaborationReadableRecord, ...]:
    """Return original typed history in order without attaching or resuming a session."""
    validate_workspace_identifier(session_id)
    validate_workspace_identifier(conversation_id, label="conversation ID")
    archive = read_v2_archive(root)
    for session in archive.sessions:
        if session.session_id != session_id:
            continue
        for conversation in session.conversations:
            if conversation.conversation_id == conversation_id:
                return project_collaboration_readable_history(conversation.events)
    raise ConversationNotFoundError("No archived conversation has that session and conversation ID.")


def _backend(source: V2ArchiveFiles) -> ConversationStorageBackend:
    journal = source.read_optional(Path(WORKSPACE_INITIALIZATION_JOURNAL_PATH), limit=_MARKER_BYTES)
    if journal is not None:
        raise ConversationArchiveSourceError()
    marker = source.read(Path(WORKSPACE_MARKER_PATH), limit=_MARKER_BYTES)
    decode_workspace_marker(marker)
    selected = source.read_optional(Path(CONVERSATION_STORAGE_ACTIVATION_STATE_PATH), limit=_MARKER_BYTES)
    if selected is None:
        return ConversationStorageBackend.FILESYSTEM
    return decode_storage_activation(selected.decode("utf-8")).backend


def _read_filesystem(source: V2ArchiveFiles) -> ConversationArchive:
    inventory = FilesystemArchiveInventory()
    first = inventory.collect_archive(source, source.verify_root)
    facts = dict(source.observations)
    first_wire = serialize_conversation_archive(first)
    source.observations.clear()
    try:
        if _backend(source) is not ConversationStorageBackend.FILESYSTEM:
            raise ConversationArchiveSourceChangedError()
        second = inventory.collect_archive(source, source.verify_root)
        if facts != source.observations or first_wire != serialize_conversation_archive(second):
            raise ConversationArchiveSourceChangedError()
    except Exception:
        raise ConversationArchiveSourceChangedError() from None
    return first


def _read_sqlite(source: V2ArchiveFiles) -> ConversationArchive:
    # Open only a private copy with SQLite. Even a database header change cannot
    # make the library open WAL, SHM, or rollback files beside the original.
    original = Path(SQLITE_DATABASE_PATH)
    _require_no_sidecars(source, original)
    with TemporaryDirectory(prefix="story-v2-archive-", dir=source.detached_copy_parent()) as directory:
        snapshot = Path(directory) / original.name
        with snapshot.open("xb") as copy:
            source.verify_or_copy(original, limit=_SQLITE_ARCHIVE_COPY_BYTES, copy_to=copy)
        _require_no_sidecars(source, original)
        facts = dict(source.observations)
        source.observations.clear()
        _recheck_sqlite(source, original, facts)
        archive = read_detached_sqlite_conversation_archive(snapshot)
        source.observations.clear()
        _recheck_sqlite(source, original, facts)
        return archive


def _require_no_sidecars(source: V2ArchiveFiles, database: Path) -> None:
    for suffix in _SIDECARS:
        try:
            source.stat(database.with_name(database.name + suffix))
        except FileNotFoundError:
            continue
        raise ConversationArchiveSourceChangedError()


def _recheck_sqlite(
    source: V2ArchiveFiles, path: Path, facts: dict[Path, tuple[tuple[int, ...], str] | None]
) -> None:
    try:
        if _backend(source) is not ConversationStorageBackend.SQLITE:
            raise ConversationArchiveSourceChangedError()
        _require_no_sidecars(source, path)
        source.verify_or_copy(path, limit=_SQLITE_ARCHIVE_COPY_BYTES)
        _require_no_sidecars(source, path)
        if facts != source.observations:
            raise ConversationArchiveSourceChangedError()
    except Exception:
        raise ConversationArchiveSourceChangedError() from None
