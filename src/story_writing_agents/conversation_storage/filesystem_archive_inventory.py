"""Bounded filesystem archive inventory shared by historical import and read-only export."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import ContextManager, Protocol

from ..conversations import CollaborationEvent, ConversationMetadata, encode_collaboration_event
from ..workspace.schema import validate_workspace_identifier
from .archive import (
    CONVERSATION_ARCHIVE_MAX_AGGREGATE_UTF8_BYTES,
    CONVERSATION_ARCHIVE_MAX_CONVERSATIONS,
    CONVERSATION_ARCHIVE_MAX_EVENTS,
    CONVERSATION_ARCHIVE_MAX_SESSIONS,
    CONVERSATION_ARCHIVE_SCHEMA_VERSION,
    ConversationArchive,
    ConversationArchiveBoundsError,
    ConversationArchiveConversation,
    ConversationArchiveFormatError,
    ConversationArchiveSession,
)


_DISCUSSION_LOGS = Path("discussion_logs")
_INTERACTIVE = "interactive"
_CONVERSATIONS = "conversations"
_METADATA = "metadata.json"
_COLLABORATION_HISTORY = "collaboration-history.jsonl"
_COLLABORATION_LOCK = ".collaboration-history.lock"
_LEGACY_TRANSCRIPT = "transcript.jsonl"
_MAX_INVENTORY_ENTRIES = 1_000_000
_MAX_INCLUDED_FILE_BYTES = 67_108_864
_MAX_INCLUDED_TOTAL_BYTES = 134_217_728


def metadata_relative(session_id: str, conversation_id: str) -> Path:
    return (
        _DISCUSSION_LOGS
        / session_id
        / _INTERACTIVE
        / _CONVERSATIONS
        / conversation_id
        / _METADATA
    )


def history_relative(session_id: str, conversation_id: str) -> Path:
    return metadata_relative(session_id, conversation_id).with_name(
        _COLLABORATION_HISTORY
    )


@dataclass(frozen=True, slots=True)
class FilesystemInventoryLimits:
    entries: int = _MAX_INVENTORY_ENTRIES
    file_bytes: int = _MAX_INCLUDED_FILE_BYTES
    total_bytes: int = _MAX_INCLUDED_TOTAL_BYTES


@dataclass(frozen=True, slots=True)
class _StoredConversation:
    value: ConversationArchiveConversation
    history_present: bool


@dataclass(frozen=True, slots=True)
class _InventorySnapshot:
    records: tuple[
        tuple[tuple[str, str], _StoredConversation],
        ...,
    ]
    paths: frozenset[Path]
    included_sizes: tuple[tuple[Path, int], ...]
    entry_count: int
    included_bytes: int

    def as_dict(self) -> dict[tuple[str, str], _StoredConversation]:
        return dict(self.records)


class _InventoryBudget:
    """Own bounded per-scan filesystem and logical accounting."""

    __slots__ = (
        "_contributing_sessions",
        "_conversations",
        "_entries",
        "_events",
        "_included_bytes",
        "_included_sizes",
        "_logical_remaining",
        "_limits",
        "_paths",
    )

    def __init__(self, limits: FilesystemInventoryLimits) -> None:
        self._limits = limits
        self._entries = 0
        self._contributing_sessions = 0
        self._conversations = 0
        self._events = 0
        self._included_bytes = 0
        self._included_sizes: dict[Path, int] = {}
        self._logical_remaining = CONVERSATION_ARCHIVE_MAX_AGGREGATE_UTF8_BYTES
        self._paths: set[Path] = set()

    def charge_entry(self, relative: Path) -> None:
        entries = self._entries + 1
        if entries > self._limits.entries:
            raise ConversationArchiveBoundsError()
        self._entries = entries
        self._paths.add(relative)

    def charge_conversation(self) -> None:
        conversations = self._conversations + 1
        if conversations > CONVERSATION_ARCHIVE_MAX_CONVERSATIONS:
            raise ConversationArchiveBoundsError()
        self._conversations = conversations

    def charge_contributing_session(self) -> None:
        sessions = self._contributing_sessions + 1
        if sessions > CONVERSATION_ARCHIVE_MAX_SESSIONS:
            raise ConversationArchiveBoundsError()
        self._contributing_sessions = sessions

    def charge_events(self, count: int) -> None:
        events = self._events + count
        if events > CONVERSATION_ARCHIVE_MAX_EVENTS:
            raise ConversationArchiveBoundsError()
        self._events = events

    def charge_included_file(self, relative: Path, size: int) -> None:
        previous = self._included_sizes.get(relative, 0)
        retained_size = max(previous, size)
        included_bytes = self._included_bytes - previous + retained_size
        if included_bytes > self._limits.total_bytes:
            raise ConversationArchiveBoundsError()
        self._included_sizes[relative] = retained_size
        self._included_bytes = included_bytes

    def consume_text(self, value: object) -> None:
        if type(value) is not str:
            raise ConversationArchiveFormatError()
        try:
            size = len(value.encode("utf-8", errors="strict"))
        except UnicodeEncodeError:
            raise ConversationArchiveFormatError() from None
        if size > self._logical_remaining:
            raise ConversationArchiveBoundsError()
        self._logical_remaining -= size

    def snapshot(
        self,
        records: Mapping[tuple[str, str], _StoredConversation],
    ) -> _InventorySnapshot:
        return _InventorySnapshot(
            records=tuple(sorted(records.items())),
            paths=frozenset(self._paths),
            included_sizes=tuple(sorted(self._included_sizes.items())),
            entry_count=self._entries,
            included_bytes=self._included_bytes,
        )


class FilesystemArchiveInput(Protocol):
    def stat(self, relative: Path) -> os.stat_result: ...
    def entries(self, relative: Path) -> ContextManager[Iterator[str]]: ...
    def read_metadata(self, session_id: str, conversation_id: str) -> ConversationMetadata: ...
    def read_history(self, session_id: str, conversation_id: str) -> tuple[CollaborationEvent, ...]: ...


class FilesystemArchiveInventory:
    """Validate exact archive-shaped contents without owning filesystem mutation."""

    __slots__ = ()

    def _inventory_limits(self) -> FilesystemInventoryLimits:
        return FilesystemInventoryLimits()

    def collect_archive(self, operation: FilesystemArchiveInput, recheck: Callable[[], None]) -> ConversationArchive:
        return self._archive_from_inventory(
            self._scan_inventory(operation, validate_lease=recheck, allow_missing_root=False).as_dict()
        )

    def _scan_inventory(
        self,
        operation: FilesystemArchiveInput,
        *,
        validate_lease: Callable[[], None],
        allow_missing_root: bool,
        resumable_identities: frozenset[tuple[str, str]] = frozenset(),
    ) -> _InventorySnapshot:
        budget = _InventoryBudget(self._inventory_limits())
        validate_lease()
        root_entries = self._directory_entries(
            operation,
            budget,
            validate_lease,
            _DISCUSSION_LOGS,
            allow_missing=allow_missing_root,
        )
        if root_entries is None:
            return budget.snapshot({})
        if ".gitkeep" in root_entries:
            validate_lease()
            self._require_empty_sentinel(
                operation,
                _DISCUSSION_LOGS / ".gitkeep",
            )
            validate_lease()

        session_ids: list[str] = []
        for name, metadata in sorted(root_entries.items()):
            if name == ".gitkeep":
                continue
            if not stat.S_ISDIR(metadata.st_mode):
                self._require_excluded_regular(metadata)
                continue
            session = validate_workspace_identifier(name)
            self._require_directory(operation, _DISCUSSION_LOGS / session)
            session_ids.append(session)

        inventory: dict[tuple[str, str], _StoredConversation] = {}
        resumable_sessions = frozenset(
            session_id for session_id, _conversation_id in resumable_identities
        )
        for session_id in sorted(session_ids):
            validate_lease()
            session_is_resumable = session_id in resumable_sessions
            session_relative = _DISCUSSION_LOGS / session_id
            session_entries = self._directory_entries(
                operation,
                budget,
                validate_lease,
                session_relative,
            )
            if session_entries is None:
                raise ValueError("missing conversation session")
            for name, metadata in sorted(session_entries.items()):
                if name == _INTERACTIVE:
                    if not stat.S_ISDIR(metadata.st_mode):
                        raise ValueError("invalid interactive conversation layout")
                    continue
                self._require_excluded_regular(metadata)
            if _INTERACTIVE not in session_entries:
                continue
            interactive_relative = session_relative / _INTERACTIVE
            self._require_directory(operation, interactive_relative)
            interactive_entries = self._directory_entries(
                operation,
                budget,
                validate_lease,
                interactive_relative,
            )
            if session_is_resumable and not interactive_entries:
                continue
            if interactive_entries is None or set(interactive_entries) != {
                _CONVERSATIONS
            }:
                raise ValueError("invalid interactive conversation layout")
            catalog_relative = interactive_relative / _CONVERSATIONS
            self._require_directory(operation, catalog_relative)
            catalog_entries = self._directory_entries(
                operation,
                budget,
                validate_lease,
                catalog_relative,
            )
            if session_is_resumable and not catalog_entries:
                continue
            if not catalog_entries:
                raise ValueError("empty conversation session layout")

            conversation_ids: list[str] = []
            history_presence: dict[str, bool] = {}
            for name in sorted(catalog_entries):
                budget.charge_conversation()
                conversation_id = validate_workspace_identifier(
                    name,
                    label="conversation ID",
                )
                conversation_relative = catalog_relative / conversation_id
                self._require_directory(operation, conversation_relative)
                entries = self._directory_entries(
                    operation,
                    budget,
                    validate_lease,
                    conversation_relative,
                )
                if (
                    not entries
                    and (session_id, conversation_id) in resumable_identities
                ):
                    continue
                if (
                    entries is None
                    or _METADATA not in entries
                    or _LEGACY_TRANSCRIPT in entries
                    or not set(entries).issubset(
                        {_METADATA, _COLLABORATION_HISTORY, _COLLABORATION_LOCK}
                    )
                ):
                    raise ValueError("invalid conversation artifact layout")
                if _COLLABORATION_LOCK in entries:
                    self._require_excluded_regular(entries[_COLLABORATION_LOCK])
                history_present = _COLLABORATION_HISTORY in entries
                conversation_ids.append(conversation_id)
                history_presence[conversation_id] = history_present

            if conversation_ids:
                budget.charge_contributing_session()
            for conversation_id in sorted(conversation_ids):
                validate_lease()
                metadata_path = metadata_relative(session_id, conversation_id)
                history_path = history_relative(
                    session_id,
                    conversation_id,
                )
                self._require_included_file(
                    operation,
                    budget,
                    validate_lease,
                    metadata_path,
                )
                stored_metadata = operation.read_metadata(
                    session_id,
                    conversation_id,
                )
                if (
                    stored_metadata.session_id != session_id
                    or stored_metadata.conversation_id != conversation_id
                ):
                    raise ValueError("conversation catalog identity mismatch")

                present = history_presence[conversation_id]
                self._require_included_file(
                    operation,
                    budget,
                    validate_lease,
                    metadata_path,
                )
                if present:
                    self._require_included_file(
                        operation,
                        budget,
                        validate_lease,
                        history_path,
                    )
                events = operation.read_history(session_id, conversation_id)
                if type(events) is not tuple:
                    raise ConversationArchiveFormatError()
                budget.charge_events(len(events))
                if any(type(event) is not CollaborationEvent for event in events):
                    raise ConversationArchiveFormatError()
                if present and not events:
                    raise ValueError("empty collaboration history artifact")
                budget.consume_text(stored_metadata.subject)
                for event in events:
                    budget.consume_text(
                        encode_collaboration_event(event).decode(
                            "utf-8",
                            errors="strict",
                        )
                    )
                value = self._archive_conversation(
                    stored_metadata,
                    events,
                )
                inventory[(session_id, conversation_id)] = _StoredConversation(
                    value=value,
                    history_present=present,
                )
        validate_lease()
        return budget.snapshot(inventory)

    def _directory_entries(
        self,
        operation: FilesystemArchiveInput,
        budget: _InventoryBudget,
        validate_lease: Callable[[], None],
        relative: Path,
        *,
        allow_missing: bool = False,
    ) -> dict[str, os.stat_result] | None:
        validate_lease()
        try:
            metadata = operation.stat(relative)
        except FileNotFoundError:
            if allow_missing:
                return None
            raise
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("expected directory")
        entries: dict[str, os.stat_result] = {}
        with operation.entries(relative) as iterator:
            for name in iterator:
                validate_lease()
                child = relative / name
                budget.charge_entry(child)
                entries[name] = operation.stat(child)
        validate_lease()
        return entries

    @staticmethod
    def _require_directory(operation: FilesystemArchiveInput, relative: Path) -> None:
        metadata = operation.stat(relative)
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("expected directory")

    def _bounded_regular_size(
        self,
        operation: FilesystemArchiveInput,
        relative: Path,
    ) -> int:
        metadata = operation.stat(relative)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("expected singly linked regular file")
        if metadata.st_size < 0:
            raise ValueError("invalid regular file size")
        if metadata.st_size > self._inventory_limits().file_bytes:
            raise ConversationArchiveBoundsError()
        return metadata.st_size

    def _require_included_file(
        self,
        operation: FilesystemArchiveInput,
        budget: _InventoryBudget,
        validate_lease: Callable[[], None],
        relative: Path,
    ) -> None:
        validate_lease()
        size = self._bounded_regular_size(operation, relative)
        budget.charge_included_file(relative, size)
        validate_lease()

    @staticmethod
    def _require_empty_sentinel(
        operation: FilesystemArchiveInput,
        relative: Path,
    ) -> None:
        metadata = operation.stat(relative)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_size != 0
        ):
            raise ValueError("invalid discussion log sentinel")

    @staticmethod
    def _require_excluded_regular(metadata: os.stat_result) -> None:
        """Fail closed unless one excluded entry is a safe regular file."""

        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("unsafe excluded conversation artifact")

    @staticmethod
    def _archive_conversation(
        metadata: ConversationMetadata,
        events: tuple[CollaborationEvent, ...],
    ) -> ConversationArchiveConversation:
        if type(metadata) is not ConversationMetadata or type(events) is not tuple:
            raise ConversationArchiveFormatError()
        return ConversationArchiveConversation(
            schema_version=metadata.schema_version,
            session_id=metadata.session_id,
            conversation_id=metadata.conversation_id,
            subject=metadata.subject,
            subject_revision=metadata.subject_revision,
            status=metadata.status,
            created_at=metadata.created_at,
            updated_at=metadata.updated_at,
            events=events,
        )

    @staticmethod
    def _archive_from_inventory(
        inventory: Mapping[tuple[str, str], _StoredConversation],
    ) -> ConversationArchive:
        grouped: dict[str, list[ConversationArchiveConversation]] = {}
        for (session_id, _conversation_id), stored in inventory.items():
            grouped.setdefault(session_id, []).append(stored.value)
        return ConversationArchive(
            schema_version=CONVERSATION_ARCHIVE_SCHEMA_VERSION,
            sessions=tuple(
                ConversationArchiveSession(
                    session_id=session_id,
                    conversations=tuple(grouped[session_id]),
                )
                for session_id in sorted(grouped)
            ),
        )
