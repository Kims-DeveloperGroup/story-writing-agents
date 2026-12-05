"""Privileged canonical conversation archive transfer for filesystem storage."""

from __future__ import annotations

import copy
import json
import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..conversations import (
    CollaborationEvent,
    ConversationMetadata,
    encode_collaboration_event,
)
from ..errors import ManuscriptExistsError
from ..workspace.core import Workspace
from .filesystem import (
    FilesystemCollaborationEventStore,
    FilesystemConversationCatalog,
)
from .archive import (
    CONVERSATION_ARCHIVE_MAX_EVENTS,
    ConversationArchive,
    ConversationArchiveBoundsError,
    ConversationArchiveConflictError,
    ConversationArchiveConversation,
    ConversationArchiveDestinationChangedError,
    ConversationArchiveDestinationError,
    ConversationArchiveError,
    ConversationArchiveFormatError,
    ConversationArchiveSourceChangedError,
    ConversationArchiveSourceError,
    deserialize_conversation_archive,
    serialize_conversation_archive,
)
from .filesystem_archive_inventory import (
    FilesystemArchiveInventory, FilesystemInventoryLimits, history_relative, metadata_relative,
    _InventorySnapshot, _StoredConversation,
    _COLLABORATION_HISTORY, _CONVERSATIONS, _DISCUSSION_LOGS, _INTERACTIVE,
    _MAX_INCLUDED_FILE_BYTES, _MAX_INCLUDED_TOTAL_BYTES, _MAX_INVENTORY_ENTRIES, _METADATA,
)
from .contracts import (
    ConversationArchiveImportReceipt,
    ConversationArchiveImportStatus,
    ConversationArchiveSink,
    ConversationArchiveSource,
    ConversationStorageCoordinationError,
    ConversationStorageMutationLease,
)


@dataclass(frozen=True, slots=True)
class _ArchiveWorkspaceTopology:
    """One construction-pinned root and already-authorized workspace lease."""

    root: Path
    _workspace_lease: Workspace = field(repr=False, compare=False)

    @classmethod
    def capture(
        cls,
        workspace: Workspace | str | os.PathLike[str],
    ) -> _ArchiveWorkspaceTopology:
        captured = (
            workspace if isinstance(workspace, Workspace) else Workspace(workspace)
        )
        captured.require_ready()
        root = Path(os.fspath(captured.root))
        if not root.is_absolute():
            root = Path(os.path.abspath(root))
        lease = copy.copy(captured)
        lease.root = root
        return cls(root=root, _workspace_lease=lease)

    @property
    def workspace_key(self) -> str:
        return os.fspath(self.root)

    def operation(self) -> _ArchiveOperation:
        workspace = copy.copy(self._workspace_lease)
        workspace.root = self.root
        catalog = FilesystemConversationCatalog(workspace)
        return _ArchiveOperation(
            workspace=workspace,
            catalog=catalog,
            event_store=FilesystemCollaborationEventStore(
                workspace,
                catalog=catalog,
            ),
        )


@dataclass(frozen=True, slots=True)
class _ArchiveOperation:
    """Unreachable operation-local public filesystem collaborators."""

    workspace: Workspace
    catalog: FilesystemConversationCatalog
    event_store: FilesystemCollaborationEventStore

    def stat(self, relative: Path) -> os.stat_result:
        return os.stat(self.workspace.path(relative), follow_symlinks=False)

    @contextmanager
    def entries(self, relative: Path) -> Iterator[Iterator[str]]:
        with os.scandir(self.workspace.path(relative)) as entries:
            yield (entry.name for entry in entries)

    def read_metadata(self, session_id: str, conversation_id: str) -> ConversationMetadata:
        return self.catalog.get(session_id, conversation_id)

    def read_history(self, session_id: str, conversation_id: str) -> tuple[CollaborationEvent, ...]:
        return self.event_store.read(session_id, conversation_id)


@dataclass(frozen=True, slots=True)
class _PlannedFile:
    relative: Path
    text: str
    encoded: bytes


@dataclass(frozen=True, slots=True)
class _InstallPlan:
    value: ConversationArchiveConversation
    metadata: _PlannedFile | None
    history: _PlannedFile | None


class FilesystemConversationArchiveAdapter(
    FilesystemArchiveInventory,
    ConversationArchiveSource[ConversationArchive],
    ConversationArchiveSink[ConversationArchive],
):
    """Export or import exact filesystem conversations under a caller lease.

    Export requires the caller to keep the filesystem conversation source
    stable and quiesced for the operation. Two complete identical scans detect
    ordinary source changes but do not make concurrent ordinary writers
    linearizable. Import validates the complete destination before creating any
    file, never overwrites or deletes, and may leave only an exact resumable
    metadata-first prefix after an operational failure.
    """

    __slots__ = ("_topology",)
    _topology: _ArchiveWorkspaceTopology

    def _inventory_limits(self) -> FilesystemInventoryLimits:
        return FilesystemInventoryLimits(
            _MAX_INVENTORY_ENTRIES, _MAX_INCLUDED_FILE_BYTES, _MAX_INCLUDED_TOTAL_BYTES,
        )

    def __init__(
        self,
        workspace: Workspace | str | os.PathLike[str],
    ) -> None:
        object.__setattr__(
            self,
            "_topology",
            _ArchiveWorkspaceTopology.capture(workspace),
        )

    def __setattr__(self, _name: str, _value: object) -> None:
        raise AttributeError("archive adapter topology is immutable")

    def __delattr__(self, _name: str) -> None:
        raise AttributeError("archive adapter topology is immutable")

    def export_archive(
        self,
        lease: ConversationStorageMutationLease,
    ) -> ConversationArchive:
        """Return one stable double-scanned authoritative filesystem archive."""

        def validate_lease() -> None:
            self._validate_lease(lease)

        validate_lease()
        try:
            operation = self._topology.operation()
        except Exception:
            raise ConversationArchiveSourceError() from None
        first = self._scan_source(operation, validate_lease)
        first_wire = serialize_conversation_archive(first)
        validate_lease()
        try:
            second = self._scan_source(operation, validate_lease)
            second_wire = serialize_conversation_archive(second)
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveError:
            raise ConversationArchiveSourceChangedError() from None
        validate_lease()
        if first_wire != second_wire:
            raise ConversationArchiveSourceChangedError()
        validate_lease()
        return first

    def import_archive(
        self,
        lease: ConversationStorageMutationLease,
        payload: ConversationArchive,
        *,
        on_conversation_completed: Callable[[str, str], None] | None = None,
    ) -> ConversationArchiveImportReceipt:
        """Create missing exact files or accept an identical destination."""

        if on_conversation_completed is not None and not callable(
            on_conversation_completed
        ):
            raise TypeError("conversation completion callback must be callable")
        canonical = deserialize_conversation_archive(
            serialize_conversation_archive(payload)
        )

        def validate_lease() -> None:
            self._validate_lease(lease)

        resumable_identities = frozenset(
            (session.session_id, conversation.conversation_id)
            for session in canonical.sessions
            for conversation in session.conversations
        )
        validate_lease()
        try:
            operation = self._topology.operation()
        except Exception:
            raise ConversationArchiveDestinationError() from None
        before = self._scan_destination(
            operation,
            validate_lease,
            resumable_identities=resumable_identities,
        )
        plans = self._classify_import(canonical, before.as_dict())
        expected_after = self._preflight_import(
            operation,
            validate_lease=validate_lease,
            canonical=canonical,
            before=before,
            plans=plans,
        )

        created = False
        for plan in plans:
            if plan.metadata is not None:
                created = (
                    self._install_metadata(
                        operation,
                        plan,
                        validate_lease=validate_lease,
                    )
                    or created
                )
            if plan.history is not None:
                created = (
                    self._install_history(
                        operation,
                        plan,
                        validate_lease=validate_lease,
                    )
                    or created
                )
            if on_conversation_completed is not None:
                self._validate_completed_plan(
                    operation,
                    plan,
                    validate_lease=validate_lease,
                )
                validate_lease()
                on_conversation_completed(
                    plan.value.session_id,
                    plan.value.conversation_id,
                )
                validate_lease()

        validate_lease()
        try:
            after = self._scan_destination(
                operation,
                validate_lease,
                resumable_identities=resumable_identities,
            )
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveError:
            raise ConversationArchiveDestinationChangedError() from None
        if after.records != tuple(sorted(expected_after.items())):
            raise ConversationArchiveDestinationChangedError()
        validate_lease()
        return ConversationArchiveImportReceipt(
            status=(
                ConversationArchiveImportStatus.IMPORTED
                if created
                else ConversationArchiveImportStatus.UNCHANGED
            )
        )

    def _validate_completed_plan(
        self,
        operation: _ArchiveOperation,
        plan: _InstallPlan,
        *,
        validate_lease: Callable[[], None],
    ) -> None:
        """Require one durable exact conversation before progress publication."""

        validate_lease()
        if not self._metadata_collision_is_exact(
            operation,
            plan.value,
            validate_lease=validate_lease,
        ):
            raise ConversationArchiveDestinationChangedError()
        if plan.value.events:
            if not self._history_collision_is_exact(
                operation,
                plan.value,
                validate_lease=validate_lease,
            ):
                raise ConversationArchiveDestinationChangedError()
        else:
            try:
                history = operation.workspace.path(
                    history_relative(
                        plan.value.session_id,
                        plan.value.conversation_id,
                    )
                )
                if os.path.lexists(history):
                    raise ConversationArchiveDestinationChangedError()
            except ConversationArchiveError:
                raise
            except Exception:
                raise ConversationArchiveDestinationChangedError() from None
        validate_lease()

    def _validate_lease(self, lease: ConversationStorageMutationLease) -> None:
        validator = getattr(lease, "validate", None)
        if not callable(validator):
            raise ConversationStorageCoordinationError()
        try:
            validator(workspace_key=self._topology.workspace_key)
        except ConversationStorageCoordinationError:
            raise
        except Exception:
            raise ConversationStorageCoordinationError() from None

    def _scan_source(
        self,
        operation: _ArchiveOperation,
        validate_lease: Callable[[], None],
    ) -> ConversationArchive:
        try:
            inventory = self._scan_inventory(
                operation,
                validate_lease=validate_lease,
                allow_missing_root=False,
            )
            return self._archive_from_inventory(inventory.as_dict())
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveBoundsError:
            raise
        except Exception:
            raise ConversationArchiveSourceError() from None

    def _scan_destination(
        self,
        operation: _ArchiveOperation,
        validate_lease: Callable[[], None],
        *,
        resumable_identities: frozenset[tuple[str, str]],
    ) -> _InventorySnapshot:
        try:
            return self._scan_inventory(
                operation,
                validate_lease=validate_lease,
                allow_missing_root=True,
                resumable_identities=resumable_identities,
            )
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveBoundsError:
            raise
        except Exception:
            raise ConversationArchiveDestinationError() from None

    @staticmethod
    def _classify_import(
        archive: ConversationArchive,
        inventory: Mapping[tuple[str, str], _StoredConversation],
    ) -> tuple[_InstallPlan, ...]:
        plans: list[_InstallPlan] = []
        for session in archive.sessions:
            for conversation in session.conversations:
                stored = inventory.get(
                    (session.session_id, conversation.conversation_id)
                )
                if stored is None:
                    plans.append(
                        _InstallPlan(
                            value=conversation,
                            metadata=_planned_file(
                                metadata_relative(
                                    conversation.session_id,
                                    conversation.conversation_id,
                                ),
                                _metadata_text(conversation),
                            ),
                            history=(
                                _planned_file(
                                    history_relative(
                                        conversation.session_id,
                                        conversation.conversation_id,
                                    ),
                                    _history_text(conversation),
                                )
                                if conversation.events
                                else None
                            ),
                        )
                    )
                    continue
                if not _metadata_equal(stored.value, conversation):
                    raise ConversationArchiveConflictError()
                if stored.history_present:
                    if stored.value.events != conversation.events:
                        raise ConversationArchiveConflictError()
                    plans.append(_InstallPlan(conversation, None, None))
                    continue
                if stored.value.events:
                    raise ConversationArchiveDestinationError()
                plans.append(
                    _InstallPlan(
                        value=conversation,
                        metadata=None,
                        history=(
                            _planned_file(
                                history_relative(
                                    conversation.session_id,
                                    conversation.conversation_id,
                                ),
                                _history_text(conversation),
                            )
                            if conversation.events
                            else None
                        ),
                    )
                )
        return tuple(plans)

    def _preflight_import(
        self,
        operation: _ArchiveOperation,
        *,
        validate_lease: Callable[[], None],
        canonical: ConversationArchive,
        before: _InventorySnapshot,
        plans: tuple[_InstallPlan, ...],
    ) -> dict[tuple[str, str], _StoredConversation]:
        expected_after = before.as_dict()
        for session in canonical.sessions:
            for conversation in session.conversations:
                expected_after[(session.session_id, conversation.conversation_id)] = (
                    _StoredConversation(
                        value=conversation,
                        history_present=bool(conversation.events),
                    )
                )

        planned_files = tuple(
            planned
            for plan in plans
            for planned in (plan.metadata, plan.history)
            if planned is not None
        )
        missing_paths: set[Path] = set()
        projected_included_bytes = before.included_bytes
        for planned in planned_files:
            projected_included_bytes += len(planned.encoded)
            if projected_included_bytes > _MAX_INCLUDED_TOTAL_BYTES:
                raise ConversationArchiveBoundsError()
            for relative in _archive_descendants(planned.relative):
                if relative not in before.paths:
                    missing_paths.add(relative)
        if before.entry_count + len(missing_paths) > _MAX_INVENTORY_ENTRIES:
            raise ConversationArchiveBoundsError()

        expected_archive = self._archive_from_inventory(expected_after)
        serialize_conversation_archive(expected_archive)

        for planned in planned_files:
            validate_lease()
            try:
                self._validate_install_path(
                    operation,
                    planned.relative,
                    validate_lease=validate_lease,
                )
            except ConversationStorageCoordinationError:
                raise
            except ConversationArchiveError:
                raise
            except Exception:
                raise ConversationArchiveDestinationChangedError() from None
        validate_lease()
        return expected_after

    def _install_metadata(
        self,
        operation: _ArchiveOperation,
        plan: _InstallPlan,
        *,
        validate_lease: Callable[[], None],
    ) -> bool:
        planned = plan.metadata
        if planned is None:
            raise ConversationArchiveDestinationError()
        validate_lease()
        try:
            self._validate_install_path(
                operation,
                planned.relative,
                validate_lease=validate_lease,
            )
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveError:
            raise
        except Exception:
            raise ConversationArchiveDestinationChangedError() from None
        try:
            operation.workspace.write_text(
                planned.relative,
                planned.text,
                overwrite=False,
            )
        except ManuscriptExistsError:
            if self._metadata_collision_is_exact(
                operation,
                plan.value,
                validate_lease=validate_lease,
            ):
                validate_lease()
                return False
            raise ConversationArchiveDestinationChangedError() from None
        except Exception:
            if self._target_exists_or_is_unsafe(operation, planned.relative):
                raise ConversationArchiveDestinationChangedError() from None
            raise ConversationArchiveDestinationError() from None
        validate_lease()
        return True

    def _install_history(
        self,
        operation: _ArchiveOperation,
        plan: _InstallPlan,
        *,
        validate_lease: Callable[[], None],
    ) -> bool:
        planned = plan.history
        if planned is None or not plan.value.events:
            raise ConversationArchiveDestinationError()
        validate_lease()
        try:
            self._validate_install_path(
                operation,
                planned.relative,
                validate_lease=validate_lease,
            )
        except ConversationStorageCoordinationError:
            raise
        except ConversationArchiveError:
            raise
        except Exception:
            raise ConversationArchiveDestinationChangedError() from None
        try:
            operation.workspace.write_text(
                planned.relative,
                planned.text,
                overwrite=False,
            )
        except ManuscriptExistsError:
            if self._history_collision_is_exact(
                operation,
                plan.value,
                validate_lease=validate_lease,
            ):
                validate_lease()
                return False
            raise ConversationArchiveDestinationChangedError() from None
        except Exception:
            if self._target_exists_or_is_unsafe(operation, planned.relative):
                raise ConversationArchiveDestinationChangedError() from None
            raise ConversationArchiveDestinationError() from None
        validate_lease()
        return True

    @staticmethod
    def _validate_install_path(
        operation: _ArchiveOperation,
        relative: Path,
        *,
        validate_lease: Callable[[], None],
    ) -> None:
        validate_lease()
        target = operation.workspace.path(relative)
        parents = tuple(reversed(relative.parents))
        for parent_relative in parents:
            if parent_relative == Path("."):
                continue
            validate_lease()
            parent = operation.workspace.path(parent_relative)
            try:
                metadata = os.stat(parent, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(metadata.st_mode):
                raise ConversationArchiveDestinationChangedError()
        validate_lease()
        try:
            metadata = os.stat(target, follow_symlinks=False)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ConversationArchiveDestinationChangedError()

    @staticmethod
    def _target_exists_or_is_unsafe(
        operation: _ArchiveOperation,
        relative: Path,
    ) -> bool:
        try:
            target = operation.workspace.path(relative)
            return os.path.lexists(target)
        except Exception:
            return True

    def _metadata_collision_is_exact(
        self,
        operation: _ArchiveOperation,
        conversation: ConversationArchiveConversation,
        *,
        validate_lease: Callable[[], None],
    ) -> bool:
        try:
            validate_lease()
            self._bounded_regular_size(
                operation,
                metadata_relative(
                    conversation.session_id,
                    conversation.conversation_id,
                ),
            )
            metadata = operation.catalog.get(
                conversation.session_id,
                conversation.conversation_id,
            )
            validate_lease()
            return _metadata_matches(metadata, conversation)
        except ConversationStorageCoordinationError:
            raise
        except Exception:
            return False

    def _history_collision_is_exact(
        self,
        operation: _ArchiveOperation,
        conversation: ConversationArchiveConversation,
        *,
        validate_lease: Callable[[], None],
    ) -> bool:
        try:
            validate_lease()
            self._bounded_regular_size(
                operation,
                metadata_relative(
                    conversation.session_id,
                    conversation.conversation_id,
                ),
            )
            self._bounded_regular_size(
                operation,
                history_relative(
                    conversation.session_id,
                    conversation.conversation_id,
                ),
            )
            events = operation.event_store.read(
                conversation.session_id,
                conversation.conversation_id,
            )
            if (
                type(events) is not tuple
                or len(events) > CONVERSATION_ARCHIVE_MAX_EVENTS
            ):
                return False
            if len(events) != len(conversation.events):
                return False
            exact = all(
                type(event) is CollaborationEvent and event == expected
                for event, expected in zip(events, conversation.events, strict=True)
            )
            validate_lease()
            return exact
        except ConversationStorageCoordinationError:
            raise
        except Exception:
            return False


def _metadata_equal(
    left: ConversationArchiveConversation,
    right: ConversationArchiveConversation,
) -> bool:
    return (
        left.schema_version,
        left.session_id,
        left.conversation_id,
        left.subject,
        left.subject_revision,
        left.status,
        left.created_at,
        left.updated_at,
    ) == (
        right.schema_version,
        right.session_id,
        right.conversation_id,
        right.subject,
        right.subject_revision,
        right.status,
        right.created_at,
        right.updated_at,
    )


def _metadata_matches(
    metadata: ConversationMetadata,
    conversation: ConversationArchiveConversation,
) -> bool:
    return metadata == _domain_metadata(conversation)


def _domain_metadata(
    conversation: ConversationArchiveConversation,
) -> ConversationMetadata:
    return ConversationMetadata(
        schema_version=conversation.schema_version,
        session_id=conversation.session_id,
        conversation_id=conversation.conversation_id,
        subject=conversation.subject,
        subject_revision=conversation.subject_revision,
        status=conversation.status,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _metadata_text(conversation: ConversationArchiveConversation) -> str:
    try:
        return (
            json.dumps(
                _domain_metadata(conversation).to_dict(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
    except (TypeError, ValueError):
        raise ConversationArchiveFormatError() from None


def _history_text(conversation: ConversationArchiveConversation) -> str:
    return "".join(
        encode_collaboration_event(event).decode("utf-8", errors="strict") + "\n"
        for event in conversation.events
    )


def _planned_file(relative: Path, text: str) -> _PlannedFile:
    try:
        encoded = text.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ConversationArchiveFormatError() from None
    if len(encoded) > _MAX_INCLUDED_FILE_BYTES:
        raise ConversationArchiveBoundsError()
    return _PlannedFile(relative=relative, text=text, encoded=encoded)


def _archive_descendants(relative: Path) -> tuple[Path, ...]:
    if not relative.parts or relative.parts[0] != _DISCUSSION_LOGS.name:
        raise ConversationArchiveDestinationError()
    current = _DISCUSSION_LOGS
    descendants: list[Path] = []
    for part in relative.parts[1:]:
        current /= part
        descendants.append(current)
    return tuple(descendants)


def compose_filesystem_conversation_archive(
    workspace: Workspace | str | os.PathLike[str],
    /,
) -> FilesystemConversationArchiveAdapter:
    """Compose the explicit filesystem archive adapter without scanning it."""

    return FilesystemConversationArchiveAdapter(workspace)


__all__ = [
    "FilesystemConversationArchiveAdapter",
    "compose_filesystem_conversation_archive",
]
