"""Shared physical artifact state used by explicit Save and historical Apply."""

from __future__ import annotations

from ..errors import WorkspaceFormatError
from ..runtime_state_paths import WRITING_ARTIFACT_DIRECTORY
from ._storage import SecureWorkspaceStorage
from .catalog import CORE_ARTIFACT_PATHS, MAX_ARTIFACT_PATH_BYTES, ArtifactKind, canonical_artifact_kind
from .relationship_policy import (
    MAX_RELATIONSHIP_ARTIFACTS,
    MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
    MAX_RELATIONSHIP_STATE_UTF8_BYTES,
)


ARTIFACT_STATE_DIRECTORY = WRITING_ARTIFACT_DIRECTORY
ARTIFACT_CATALOG_PATH = f"{ARTIFACT_STATE_DIRECTORY}/catalog.json"
ARTIFACT_APPLICATIONS_DIRECTORY = f"{ARTIFACT_STATE_DIRECTORY}/applications"
ARTIFACT_TRANSACTIONS_DIRECTORY = f"{ARTIFACT_STATE_DIRECTORY}/transactions"
ARTIFACT_SNAPSHOTS_DIRECTORY = f"{ARTIFACT_STATE_DIRECTORY}/input_snapshots"
ARTIFACT_STAGING_DIRECTORY = f"{ARTIFACT_STATE_DIRECTORY}/staging"
ARTIFACT_LOCK_PATH = f"{ARTIFACT_STATE_DIRECTORY}/.artifacts.lock"
ARTIFACT_RECOVERY_BLOCK_PATH = f"{ARTIFACT_STATE_DIRECTORY}/recovery_blocked.json"
ARTIFACT_LEGACY_COMMITS_DIRECTORY = f"{ARTIFACT_STATE_DIRECTORY}/commits"

_LEGACY_STATE_NAMES = frozenset(path.rsplit("/", maxsplit=1)[-1] for path in (
    ARTIFACT_CATALOG_PATH,
    ARTIFACT_APPLICATIONS_DIRECTORY,
    ARTIFACT_TRANSACTIONS_DIRECTORY,
    ARTIFACT_SNAPSHOTS_DIRECTORY,
    ARTIFACT_RECOVERY_BLOCK_PATH,
    ARTIFACT_LEGACY_COMMITS_DIRECTORY,
))


def read_canonical_artifact_state(storage: SecureWorkspaceStorage) -> dict[str, bytes]:
    """Read one complete bounded canonical artifact state under the lease."""

    state: dict[str, bytes] = {}
    total_bytes = 0
    for path in CORE_ARTIFACT_PATHS:
        content = storage.read_bytes_if_exists(
            path,
            max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
        )
        if content is not None:
            _require_utf8(content)
            total_bytes += len(content)
            if total_bytes > MAX_RELATIONSHIP_STATE_UTF8_BYTES:
                raise WorkspaceFormatError(
                    "canonical artifact state exceeds its total byte limit"
                )
            state[path] = content
    try:
        manuscript = storage.list_regular_files(
            "manuscript",
            max_path_bytes=MAX_ARTIFACT_PATH_BYTES,
        )
    except FileNotFoundError:
        manuscript = ()
    for path, _identity in manuscript:
        if canonical_artifact_kind(path) is not ArtifactKind.MANUSCRIPT:
            continue
        if len(state) >= MAX_RELATIONSHIP_ARTIFACTS:
            raise WorkspaceFormatError(
                "canonical artifact state exceeds its artifact limit"
            )
        content = storage.read_bytes(
            path,
            max_bytes=MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
        )
        _require_utf8(content)
        total_bytes += len(content)
        if total_bytes > MAX_RELATIONSHIP_STATE_UTF8_BYTES:
            raise WorkspaceFormatError(
                "canonical artifact state exceeds its total byte limit"
            )
        state[path] = content
    return dict(sorted(state.items(), key=lambda item: item[0].encode("utf-8")))

def require_no_legacy_artifact_state(storage: SecureWorkspaceStorage) -> None:
    """Refuse retired writer/evidence state without repairing or adopting it."""

    for name in storage.list_names(ARTIFACT_STATE_DIRECTORY):
        if name.casefold() in _LEGACY_STATE_NAMES:
            raise WorkspaceFormatError("The writing worktree contains legacy artifact application state.")


def _require_utf8(content: bytes) -> None:
    try:
        content.decode("utf-8", errors="strict")
    except UnicodeDecodeError as failure:
        raise WorkspaceFormatError("artifact content is not strict UTF-8") from failure
    if b"\x00" in content:
        raise WorkspaceFormatError("artifact content contains NUL")
