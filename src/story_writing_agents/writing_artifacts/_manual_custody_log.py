"""Exact encoding and bounds for the manual document custody log."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import BinaryIO

from ..errors import WorkspaceSecurityError
from .catalog import ArtifactKind, canonical_artifact_kind
from .outline_review import OUTLINE_REVIEW_PATH


_MAX_LOG_BYTES = 16 * 1024 * 1024
MAX_RECORD_BYTES = 16 * 1024
_ID = re.compile(r"[a-f0-9]{32}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_RETIRED_NAME = re.compile(r"\.artifacts-[a-f0-9]{32}-[0-9]{1,3}\.completed")
FileProof = tuple[str, int, int, int, int]


@dataclass(frozen=True, slots=True)
class DocumentMutationIntent:
    ticket: str
    action: str
    path: str
    destination: str | None
    before: FileProof | None
    after: FileProof | None
    retired: str | None

    def encode(self) -> dict[str, object]:
        return {
            "id": self.ticket, "action": self.action, "path": self.path,
            "destination": self.destination, "before": self.before, "after": self.after,
            "retired": self.retired,
        }


class ManualCustodyLog:
    """Decode complete intent/decision pairs and durably append one bounded record."""

    def __init__(self, staging: str, *, review_only: bool = False) -> None:
        self.staging_prefix = f"{staging}/"
        self._review_only = review_only

    def read(self, log: BinaryIO | None) -> tuple[list[DocumentMutationIntent], DocumentMutationIntent | None, int]:
        if log is None:
            return [], None, 0
        before = os.fstat(log.fileno())
        if before.st_size > _MAX_LOG_BYTES:
            raise WorkspaceSecurityError("manual document custody limit exceeded")
        records: list[DocumentMutationIntent] = []
        seen: set[str] = set()
        pending = None
        valid_end = 0
        while line := log.readline(MAX_RECORD_BYTES + 1):
            if len(line) > MAX_RECORD_BYTES:
                raise WorkspaceSecurityError("manual document custody record too large")
            if not line.endswith(b"\n"):
                break
            valid_end = log.tell()
            try:
                row = json.loads(line, object_pairs_hook=_unique_fields)
                if type(row) is not dict:
                    raise ValueError
                if pending is None:
                    pending = self._intent(row)
                    if pending.ticket in seen:
                        raise ValueError
                    seen.add(pending.ticket)
                elif (
                    row.keys() == {"id", "committed"} and row["id"] == pending.ticket
                    and type(row["committed"]) is bool
                ):
                    if row["committed"]:
                        records.append(pending)
                    pending = None
                else:
                    raise ValueError
            except (UnicodeError, ValueError, TypeError, KeyError, RecursionError) as error:
                raise WorkspaceSecurityError("manual document custody is invalid") from error
        after = os.fstat(log.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            raise WorkspaceSecurityError("manual document custody changed while reading")
        return records, pending, valid_end

    def _intent(self, row: dict[str, object]) -> DocumentMutationIntent:
        if row.keys() != {"id", "action", "path", "destination", "before", "after", "retired"}:
            raise ValueError
        ticket, action, path = row["id"], row["action"], row["path"]
        destination, retired = row["destination"], row["retired"]
        before, after = _decode_proof(row["before"]), _decode_proof(row["after"])
        if (
            type(ticket) is not str or _ID.fullmatch(ticket) is None or type(action) is not str
            or type(path) is not str
            or not self._accepts_operation(path, action)
            or (destination is not None and type(destination) is not str)
            or (retired is not None and type(retired) is not str)
        ):
            raise ValueError
        if action == "save":
            valid = after is not None and destination is None and retired is None and before != after
        elif action == "rename":
            valid = (
                canonical_artifact_kind(path) is ArtifactKind.MANUSCRIPT
                and canonical_artifact_kind(destination) is ArtifactKind.MANUSCRIPT
                and path != destination and before is not None and before == after and retired is None
            )
        elif action == "delete":
            valid = (
                canonical_artifact_kind(path) is ArtifactKind.MANUSCRIPT
                and before is not None and after is None and destination is None
                and retired is not None and retired.startswith(self.staging_prefix)
                and _RETIRED_NAME.fullmatch(retired[len(self.staging_prefix):]) is not None
            )
        else:
            raise ValueError
        if not valid:
            raise ValueError
        return DocumentMutationIntent(ticket, action, path, destination, before, after, retired)

    def _accepts_operation(self, path: str, action: str) -> bool:
        if self._review_only:
            return path == OUTLINE_REVIEW_PATH and action == "save"
        return canonical_artifact_kind(path) is not None

    def finish(self, log: BinaryIO, intent: DocumentMutationIntent, *, committed: bool) -> None:
        self.append(log, {"id": intent.ticket, "committed": committed})

    @staticmethod
    def append(log: BinaryIO, value: dict[str, object], *, reserve: int = 0) -> None:
        data = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"
        offset = log.seek(0, os.SEEK_END)
        if len(data) > MAX_RECORD_BYTES or offset + len(data) + reserve > _MAX_LOG_BYTES:
            raise WorkspaceSecurityError("manual document custody limit exceeded")
        if log.write(data) != len(data):
            raise OSError("manual document custody write was incomplete")
        log.flush()
        os.fsync(log.fileno())


def _decode_proof(value: object) -> FileProof | None:
    if value is None:
        return None
    if (
        type(value) is not list or len(value) != 5
        or type(value[0]) is not str or _DIGEST.fullmatch(value[0]) is None
        or any(type(number) is not int for number in value[1:])
        or value[1] <= 0 or value[2] <= 0 or value[4] < 0
    ):
        raise ValueError
    return value[0], value[1], value[2], value[3], value[4]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate manual document custody fields")
    return value
