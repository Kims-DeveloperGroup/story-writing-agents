"""Validate and retain locations explicitly inspected in the graphical workspace."""

from __future__ import annotations

from dataclasses import dataclass
from os.path import abspath
from pathlib import Path

from .errors import StoryWritingAgentsError
from .git.session_contracts import GitSessionResourceState
from .workspace.initialization import (
    WRITING_WORKSPACE_LAYOUT,
    initialize_workspace_root,
    inspect_workspace_root,
)
from .workspace.root_contracts import WorkspaceRootInspection, WorkspaceRootState
from .workspace.root_filesystem import meaningful_directory_identity, require_lexical_root
from .workspace.session_resources import list_session_resources
from .workspace.writing_workspace import workspace_format


def desktop_path(value: object) -> Path:
    """Admit an absolute picker path while retaining final-component no-follow checks."""
    if not isinstance(value, str) or not 0 < len(value) <= 4096 or "\x00" in value:
        raise ValueError("Choose an absolute local path.")
    path = require_lexical_root(Path(value))
    return path.parent.resolve() / path.name


def directory_identity(path: Path) -> tuple[int, int]:
    """Return the identity of one exact physical directory, excluding symbolic links."""
    fact = meaningful_directory_identity(path.stat(follow_symlinks=False))
    if fact is None:
        raise ValueError("Choose a physical local directory.")
    return fact


@dataclass(frozen=True, slots=True)
class DesktopLocation:
    """The optional session identity belongs to the exact selected root."""

    path: Path
    kind: str
    main_root: Path | None = None
    session: str | None = None
    identity: tuple[int, int] | None = None
    main_identity: tuple[int, int] | None = None
    error: str | None = None
    initialization: WorkspaceRootInspection | None = None
    ancestor: tuple[Path, tuple[int, int]] | None = None

    def summary(self) -> dict[str, object]:
        return {"path": str(self.path), "name": self.path.name or str(self.path), "kind": self.kind}

    def describe(self) -> dict[str, object]:
        return {**self.summary(), "session": self.session, "error": self.error,
                "eligible": self.initialization is not None}

    def writing_root(self) -> Path:
        """Keep inspection and attachment tied to the admitted physical main root."""
        if (self.kind != "writing" or self.main_root is None
                or directory_identity(self.main_root) != self.main_identity):
            raise ValueError("The selected writing workspace changed. Open it again.")
        return self.main_root


def _existing_ancestor(path: Path) -> tuple[Path, tuple[int, int]]:
    for ancestor in path.parents:
        try:
            return ancestor, directory_identity(ancestor)
        except FileNotFoundError:
            continue
    raise ValueError("No local parent directory could be inspected.")


def inspect_location(path: Path) -> DesktopLocation:
    """Read one admitted location without traversing its manuscript or archive inventory."""
    try:
        version = workspace_format(path)
        if version == 2:
            identity = directory_identity(path)
            if workspace_format(path) != 2 or directory_identity(path) != identity:
                raise ValueError("The archive folder changed during inspection.")
            return DesktopLocation(path, "archive", identity=identity)
        inspection = inspect_workspace_root(path, layout=WRITING_WORKSPACE_LAYOUT)
        if inspection.state is WorkspaceRootState.READY:
            assert inspection.main_root is not None
            main_identity = directory_identity(inspection.main_root)
            if directory_identity(path) != inspection.identity:
                raise ValueError("The writing workspace changed during inspection.")
            return DesktopLocation(path, "writing", inspection.main_root, inspection.session_id,
                                   inspection.identity, main_identity)
        if inspection.state in (WorkspaceRootState.EMPTY, WorkspaceRootState.MISSING):
            return DesktopLocation(path, "uninitialized", identity=inspection.identity,
                                   initialization=inspection, ancestor=_existing_ancestor(path))
        raise ValueError("This folder has an unfinished workspace initialization.")
    except (StoryWritingAgentsError, OSError, ValueError) as error:
        return DesktopLocation(path, "unavailable", error=str(error))


def session_rows(location: DesktopLocation, selected: str | None = None) -> list[dict[str, object]]:
    """Use the canonical inventory and retain any selected session-root identity."""
    return [
        {"name": entry.identity.session_id, "state": entry.state.value,
         "ready": entry.state is GitSessionResourceState.READY}
        for entry in list_session_resources(location.writing_root()).sessions
        if selected is None or entry.identity.session_id == selected
    ]


class DesktopLocations:
    """Record only the startup location and paths the user explicitly inspects."""

    def __init__(self, root: Path) -> None:
        self._locations: dict[Path, DesktopLocation] = {}
        self.active = self.probe(abspath(root.expanduser()))
        self.return_path = self.active.path if self.active.kind == "writing" else None

    def probe(self, value: object) -> DesktopLocation:
        location = inspect_location(desktop_path(value))
        self._locations.pop(location.path, None)
        self._locations[location.path] = location
        if len(self._locations) > 32:
            del self._locations[next(iter(self._locations))]
        return location

    def initialize(self, value: object) -> DesktopLocation:
        path = desktop_path(value)
        confirmed = self._locations.get(path)
        if confirmed is None or confirmed.initialization is None:
            raise ValueError("Inspect an empty or new folder before confirming initialization.")
        if inspect_location(path) != confirmed:
            self._locations.pop(path)
            raise ValueError("The folder changed after inspection. Inspect it again before initializing.")
        # The domain initializer checks the exact inspection again before writing.
        initialize_workspace_root(path, confirmed.initialization, layout=WRITING_WORKSPACE_LAYOUT)
        location = self.probe(str(path))
        if location.kind != "writing" or location.session is not None:
            raise ValueError("The initialized writing folder could not be opened.")
        return location

    def activate(self, location: DesktopLocation) -> None:
        self.active = location
        if location.kind == "writing":
            self.return_path = location.path

    def state(self) -> dict[str, object]:
        root = self.active.main_root or self.active.path
        return {
            **self.active.summary(),
            "name": root.name or str(root),
            "returnPath": None if self.return_path is None else str(self.return_path),
            "locations": [location.summary() for location in self._locations.values()],
        }
