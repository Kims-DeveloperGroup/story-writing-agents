"""Physical admission and initialization for a user-led schema-v3 workspace."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..errors import WorkspaceFormatError, WorkspaceSecurityError
from .initialization import (
    WRITING_WORKSPACE_LAYOUT,
    initialize_workspace_root,
    inspect_workspace_root,
)
from .policy_scaffold import MUTABLE_CONFIGURATION_PATHS, persona_exists
from .root_contracts import WorkspaceRootInspection, WorkspaceRootState
from .root_filesystem import (
    meaningful_directory_identity,
    open_existing_root,
    read_relative_regular,
    verify_named_identity,
)
from .schema import (
    WORKSPACE_MARKER_PATH,
    decode_writing_workspace_marker,
    validate_workspace_template_name,
    workspace_marker_version,
)


@dataclass(frozen=True, slots=True)
class WritingWorkspace:
    """One verified schema-v3 root, with only read-only configuration access."""

    root: Path
    main_root: Path
    session_id: str | None
    _identity: tuple[int, int]

    def read_json(self, relative: str | os.PathLike[str]) -> object:
        """Read one of the app's two recognized configuration documents."""

        name = os.fspath(relative)
        if name not in MUTABLE_CONFIGURATION_PATHS:
            raise WorkspaceSecurityError("The requested path is not writing configuration.")
        try:
            with self._open_bound_root() as descriptor:
                return json.loads(read_relative_regular(descriptor, name).decode("utf-8"))
        except (OSError, ValueError):
            raise WorkspaceFormatError("Writing workspace configuration cannot be read.") from None

    @staticmethod
    def validate_template_name(value: str) -> str:
        return validate_workspace_template_name(value)

    def persona_exists(self, name: str) -> bool:
        self.validate_template_name(name)
        with self._open_bound_root() as descriptor:
            return persona_exists(descriptor, name)

    @contextmanager
    def _open_bound_root(self) -> Iterator[int]:
        descriptor = open_existing_root(self.root, self._identity)
        try:
            decode_writing_workspace_marker(read_relative_regular(descriptor, WORKSPACE_MARKER_PATH))
            yield descriptor
            verify_named_identity(self.root, descriptor, self._identity)
        finally:
            os.close(descriptor)


def initialize_writing_workspace(root: Path) -> WritingWorkspace:
    """Create or restart only an exact v3 initialization, leaving older roots alone."""

    path = _physical_name(root)
    inspection = inspect_workspace_root(path, layout=WRITING_WORKSPACE_LAYOUT)
    ready = initialize_workspace_root(path, inspection, layout=WRITING_WORKSPACE_LAYOUT)
    return _workspace(path, ready)


def require_writing_workspace(root: Path) -> WritingWorkspace:
    """Admit only an exact ready v3 root without initializing or migrating it."""

    path = _physical_name(root)
    return _workspace(path, inspect_workspace_root(path, layout=WRITING_WORKSPACE_LAYOUT))


def workspace_format(root: Path) -> int | None:
    """Read only an exact physical marker, without requiring a ready session."""

    path = _physical_name(root)
    try:
        observed = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError:
        raise WorkspaceSecurityError("The workspace root cannot be inspected.") from None
    identity = meaningful_directory_identity(observed)
    if identity is None:
        raise WorkspaceSecurityError("Writing workspace root is not a safe directory.")
    descriptor = open_existing_root(path, identity)
    try:
        try:
            marker = read_relative_regular(descriptor, WORKSPACE_MARKER_PATH)
        except FileNotFoundError:
            verify_named_identity(path, descriptor, identity)
            return None
        except OSError:
            raise WorkspaceFormatError("The workspace marker cannot be read.") from None
        version = workspace_marker_version(marker)
        verify_named_identity(path, descriptor, identity)
        return version
    finally:
        os.close(descriptor)


def _workspace(path: Path, inspection: WorkspaceRootInspection) -> WritingWorkspace:
    if (
        inspection.state is not WorkspaceRootState.READY
        or inspection.identity is None
        or inspection.main_root is None
    ):
        raise WorkspaceFormatError("The v3 writing workspace is not ready.")
    return WritingWorkspace(path, inspection.main_root, inspection.session_id, inspection.identity)


def _physical_name(root: Path) -> Path:
    lexical = Path(os.path.abspath(os.fspath(root.expanduser())))
    # Keep the final lexical name for no-follow admission of the named root.
    return Path(os.path.realpath(lexical.parent)) / lexical.name


__all__ = ["WritingWorkspace", "initialize_writing_workspace", "require_writing_workspace", "workspace_format"]
