"""Public read-only v2 archive commands for the v3 application."""

from __future__ import annotations

import os
import stat
from hashlib import sha256
from pathlib import Path

from .conversation_storage.v2_archive_files import open_v2_source
from .conversation_storage.v2_archive_reader import export_v2_archive_bytes, read_v2_archive
from .conversations.readable_context import project_collaboration_readable_history
from .conversations.views.readable_records import CollaborationReadableRecord
from .workspace.root_filesystem import (
    meaningful_directory_identity,
    open_existing_root,
    require_lexical_root,
    verify_named_identity,
    write_create_only,
)
from .workspace.schema import WORKSPACE_MARKER_PATH, decode_workspace_marker
from .writing_artifacts.catalog import CORE_ARTIFACT_PATHS, canonical_artifact_kind, validate_artifact_path_syntax
from .writing_artifacts.relationship_policy import MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES
from .writing_commands import DocumentRevision, SaveDocument


_MAX_MARKDOWN_INVENTORY_ENTRIES = 8_192


def archive_overview(root: Path) -> dict[str, object]:
    """List original sessions and conversations without attaching either store."""
    archive = read_v2_archive(root)
    return {
        "schema_version": 2,
        "read_only": True,
        "sessions": [
            {
                "id": session.session_id,
                "conversations": [
                    {"id": record.conversation_id, "subject": record.subject, "status": record.status.value,
                     "event_count": len(record.events)}
                    for record in session.conversations
                ],
            }
            for session in archive.sessions
        ],
    }


def archive_record(record: CollaborationReadableRecord) -> dict[str, object]:
    """Project one historical event with its original identifiers and readable fields."""
    return {
        "session": record.session_id,
        "conversation": record.conversation_id,
        "sequence": record.sequence,
        "event_id": record.event_id,
        "batch_id": record.batch_id,
        "batch_digest": record.batch_digest,
        "batch_ordinal": record.batch_ordinal,
        "batch_size": record.batch_size,
        "turn_id": record.turn_id,
        "step_id": record.step_id,
        "timestamp": record.timestamp,
        "kind": record.kind.value,
        "sender": {"kind": record.sender.kind.value, "agent": record.sender.agent_id},
        "recipient": {"kind": record.recipient.kind.value, "agent": record.recipient.agent_id},
        "direction": record.direction.value,
        "requires_inspection": any(
            field.key.value.endswith((".state", ".outcome")) and field.text in {"outcome_unknown", "recovery_required"}
            for field in record.fields
        ),
        "fields": [
            {"key": field.key.value, "text": field.text, "assignment": field.assignment_ordinal,
             "input": field.input_ordinal}
            for field in record.fields
        ],
    }


def search_archive(root: Path, query: str, *, limit: int = 50) -> tuple[dict[str, object], ...]:
    """Search historical readable fields without rebuilding a source index."""
    if not query.strip() or not 1 <= limit <= 200:
        raise ValueError("Enter search text and a result limit between 1 and 200.")
    archive = read_v2_archive(root)
    needle = query.casefold()
    matches = []
    for session in archive.sessions:
        for conversation in session.conversations:
            for record in project_collaboration_readable_history(conversation.events):
                if any(needle in field.text.casefold() for field in record.fields):
                    matches.append(archive_record(record))
                    if len(matches) == limit:
                        return tuple(matches)
    return tuple(matches)


def export_archive(root: Path, destination: Path) -> dict[str, object]:
    """Publish an exact archive at a new file outside its source workspace."""
    source = require_lexical_root(root.absolute()).resolve(strict=True)
    if not destination.name or destination.name in {".", ".."}:
        raise ValueError("Choose a destination file outside the archived workspace.")
    output_parent = destination.absolute().parent.resolve(strict=True)
    if output_parent.is_relative_to(source):
        raise ValueError("Choose a destination file outside the archived workspace.")
    identity = meaningful_directory_identity(os.stat(output_parent, follow_symlinks=False))
    if identity is None:
        raise ValueError("Use an existing physical destination directory.")
    payload = export_v2_archive_bytes(source)
    directory = open_existing_root(output_parent, identity)
    try:
        verify_named_identity(output_parent, directory, identity)
        try:
            os.stat(destination.name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            write_create_only(directory, destination.name, payload)
        else:
            raise FileExistsError("The archive destination already exists.")
        verify_named_identity(output_parent, directory, identity)
    finally:
        os.close(directory)
    return {"path": str(output_parent / destination.name), "sha256": sha256(payload).hexdigest(),
            "bytes": len(payload)}


def archive_markdown_paths(root: Path) -> tuple[str, ...]:
    """List the canonical saved paths through the read-only archive descriptor."""
    with open_v2_source(root) as source:
        decode_workspace_marker(source.read(Path(WORKSPACE_MARKER_PATH), limit=64 * 1024))
        paths: list[str] = []
        for path in CORE_ARTIFACT_PATHS:
            try:
                current = source.stat(Path(path))
            except FileNotFoundError:
                continue
            if stat.S_ISREG(current.st_mode):
                paths.append(path)
        directories = [Path("manuscript")]
        visited = 0
        while directories:
            directory = directories.pop()
            try:
                current = source.stat(directory)
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(current.st_mode):
                continue
            with source.entries(directory) as entries:
                for name in entries:
                    visited += 1
                    if visited > _MAX_MARKDOWN_INVENTORY_ENTRIES:
                        raise ValueError("The archived manuscript list exceeds its browsing limit.")
                    child = directory / name
                    text = child.as_posix()
                    try:
                        validate_artifact_path_syntax(text)
                    except ValueError:
                        continue
                    entry = source.stat(child)
                    if stat.S_ISDIR(entry.st_mode):
                        directories.append(child)
                    elif stat.S_ISREG(entry.st_mode) and canonical_artifact_kind(text) is not None:
                        paths.append(text)
        return tuple(sorted(paths))


def read_archive_markdown(root: Path, path: str) -> str:
    """Read one user-selected canonical Markdown path with its exact line endings."""
    if canonical_artifact_kind(path) is None:
        raise ValueError("Choose a canonical core document or manuscript path.")
    with open_v2_source(root) as source:
        decode_workspace_marker(source.read(Path(WORKSPACE_MARKER_PATH), limit=64 * 1024))
        payload = source.read(Path(path), limit=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES)
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("The selected Markdown is not valid UTF-8.") from error
    if "\x00" in text:
        raise ValueError("The selected Markdown contains a null character.")
    return text


def prepare_archive_copy(current: DocumentRevision, content: str) -> SaveDocument:
    """Bind the copy to an absent manuscript or empty core revision."""
    if current.text is not None and (current.text or current.path not in CORE_ARTIFACT_PATHS):
        raise ValueError("Choose a new manuscript or an empty core document in the v3 session.")
    return SaveDocument(current.path, current.sha256, content)
