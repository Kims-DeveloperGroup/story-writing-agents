"""Durable provenance for exact, user-published canonical documents."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from ..errors import WorkspaceSecurityError
from ._manual_custody_log import (
    MAX_RECORD_BYTES, DocumentMutationIntent, FileProof, ManualCustodyLog,
)
from ._storage import SecureFileSnapshot, SecureWorkspaceStorage
from .catalog import canonical_artifact_kind
from .outline_review import OUTLINE_REVIEW_PATH


class ManualDocumentConflict(RuntimeError):
    """A saved-document precondition changed."""


@dataclass(frozen=True, slots=True)
class SavedDocumentChange:
    """A currently saved change whose exact revision has user custody."""

    path: str
    before_sha256: str | None
    after_sha256: str | None
    content: bytes | None = field(repr=False)
    receipt_id: str
    rename_group: tuple[str, ...]


_RecordMutation = Callable[[SecureFileSnapshot | None, SecureFileSnapshot | None, str | None], None]


class ManualDocumentCustody:
    """Record publication intents and project committed receipts without replay."""

    def __init__(
        self, storage: SecureWorkspaceStorage, path: str, staging: str, *,
        max_bytes: int, max_paths: int, max_state_bytes: int,
        review_only: bool = False,
    ) -> None:
        self._storage = storage
        self._path = path
        self._log = ManualCustodyLog(staging, review_only=review_only)
        self._review_only = review_only
        self._max_bytes = max_bytes
        self._max_paths = max_paths
        self._max_state_bytes = max_state_bytes

    @contextmanager
    def mutation(
        self, action: str, path: str, destination: str | None
    ) -> Iterator[_RecordMutation]:
        with self._storage.open_manual_custody_log(self._path, write=True) as log:
            assert log is not None
            _, pending, valid_end = self._log.read(log)
            if log.tell() != valid_end:
                # An interrupted append can only leave an incomplete final record.
                log.truncate(valid_end)
            if pending is not None:
                self._log.finish(log, pending, committed=self._classify(pending))
            current: DocumentMutationIntent | None = None

            def record(
                before: SecureFileSnapshot | None,
                after: SecureFileSnapshot | None,
                retired: str | None = None,
            ) -> None:
                nonlocal current
                if current is not None:
                    raise WorkspaceSecurityError("manual document intent already recorded")
                current = DocumentMutationIntent(
                    uuid4().hex, action, path, destination,
                    _proof(before), _proof(after), retired,
                )
                self._log.append(log, current.encode(), reserve=MAX_RECORD_BYTES)

            yield record
            if current is None or not self._classify(current):
                raise WorkspaceSecurityError("manual document publication cannot be verified")
            self._log.finish(log, current, committed=True)

    def _accepts_path(self, path: str) -> bool:
        if self._review_only:
            return type(path) is str and path == OUTLINE_REVIEW_PATH
        return canonical_artifact_kind(path) is not None

    def capture(
        self, base_documents: Mapping[str, bytes], selected_paths: tuple[str, ...] | None
    ) -> tuple[SavedDocumentChange, ...]:
        if len(base_documents) > self._max_paths:
            raise ValueError("expected the canonical base document tree")
        base_size = 0
        base: dict[str, str] = {}
        for path, content in base_documents.items():
            if (
                not self._accepts_path(path) or type(content) is not bytes
                or len(content) > self._max_bytes
            ):
                raise ValueError("expected the canonical base document tree")
            base_size += len(content)
            if base_size > self._max_state_bytes:
                raise ValueError("the canonical base document tree is too large")
            base[path] = hashlib.sha256(content).hexdigest()
        if selected_paths is not None and (
            type(selected_paths) is not tuple
            or any(not self._accepts_path(path) for path in selected_paths)
            or len(set(selected_paths)) != len(selected_paths)
        ):
            raise ValueError("expected distinct canonical selected paths")
        with self._storage.open_manual_custody_log(self._path, write=False) as log:
            receipts, pending, _ = self._log.read(log)
            if pending is not None and self._classify(pending):
                receipts.append(pending)
        return self._project(receipts, base, selected_paths)

    def _project(
        self,
        receipts: list[DocumentMutationIntent],
        base: Mapping[str, str],
        selected: tuple[str, ...] | None,
    ) -> tuple[SavedDocumentChange, ...]:
        latest: dict[str, tuple[DocumentMutationIntent, FileProof | None, str]] = {}
        rename_lineages: dict[str, set[str]] = {}
        for receipt in receipts:
            before = latest.get(receipt.path)
            lineage = receipt.ticket
            if receipt.before is not None and before is not None and before[1] is not None:
                lineage = before[2]
            latest[receipt.path] = (receipt, None if receipt.destination else receipt.after, lineage)
            if receipt.destination is not None:
                latest[receipt.destination] = (receipt, receipt.after, lineage)
                rename_lineages.setdefault(lineage, set()).update((receipt.path, receipt.destination))
        changed = {
            path for path, (_, proof, _) in latest.items()
            if base.get(path) != (None if proof is None else proof[0])
        }
        links: dict[str, set[str]] = {}
        for lineage, paths in rename_lineages.items():
            endpoints = [
                path for path in paths
                if (path in changed and (path in base or latest[path][2] == lineage))
                or (path in base and latest[path][1] is not None and latest[path][2] == lineage)
            ]
            if len(endpoints) > 1:
                first, *others = endpoints
                links.setdefault(first, set()).update(others)
                for other in others:
                    links.setdefault(other, set()).add(first)
        if selected is not None and set(selected) - changed:
            raise ManualDocumentConflict("a selected document has no current saved change")
        pending = set(changed if selected is None else selected)
        result: list[SavedDocumentChange] = []
        result_size = 0
        while pending:
            group = {pending.pop()}
            frontier = list(group)
            while frontier:
                for neighbor in links.get(frontier.pop(), ()):
                    if neighbor not in group:
                        group.add(neighbor)
                        frontier.append(neighbor)
            endpoints = tuple(sorted(group & changed))
            pending.difference_update(endpoints)
            group_changes: list[SavedDocumentChange] = []
            group_size = 0
            for path in sorted(group):
                intent, proof, _ = latest[path]
                snapshot = self._snapshot(path)
                if _proof(snapshot) != proof:
                    if selected is not None:
                        raise ManualDocumentConflict("the selected saved revision changed")
                    break
                if path not in changed:
                    continue
                group_size += len(snapshot.content) if snapshot is not None else 0
                if result_size + group_size > self._max_state_bytes:
                    raise WorkspaceSecurityError("selected saved changes exceed the document budget")
                group_changes.append(SavedDocumentChange(
                    path, base.get(path), None if proof is None else proof[0],
                    None if snapshot is None else snapshot.content, intent.ticket, endpoints,
                ))
            else:
                result.extend(group_changes)
                result_size += group_size
                if len(result) > self._max_paths:
                    raise WorkspaceSecurityError("too many selected saved changes")
        return tuple(sorted(result, key=lambda item: item.path))

    def _snapshot(self, path: str) -> SecureFileSnapshot | None:
        try:
            return self._storage.read_snapshot(path, max_bytes=self._max_bytes)
        except FileNotFoundError:
            return None

    def _classify(self, intent: DocumentMutationIntent) -> bool:
        source = _proof(self._snapshot(intent.path))
        destination = _proof(self._snapshot(intent.destination)) if intent.destination else None
        retired = _proof(self._snapshot(intent.retired)) if intent.retired else None
        if intent.action == "save" and source == intent.after:
            return True
        if intent.action == "rename" and source is None and destination == intent.after:
            return True
        if intent.action == "delete" and source is None and retired == intent.before:
            return True
        if source == intent.before and destination is None and retired is None:
            return False
        raise WorkspaceSecurityError("manual document publication requires recovery")



def _proof(snapshot: SecureFileSnapshot | None) -> FileProof | None:
    if snapshot is None:
        return None
    identity = snapshot.identity
    return (
        hashlib.sha256(snapshot.content).hexdigest(),
        identity.device_id, identity.inode, identity.modified_ns, identity.size,
    )
