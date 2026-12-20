"""Read and atomically replace private preferences in a verified main Git directory."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .errors import WorkspaceFormatError
from .workspace.initialization import WRITING_WORKSPACE_LAYOUT, inspect_workspace_root
from .workspace.root_contracts import WorkspaceRootRole, WorkspaceRootState
from .workspace.root_filesystem import lexical_absolute, open_directory, open_existing_root


_NAME = "story-advice-settings.json"
_MAX_BYTES = 64 * 1024


@contextmanager
def _git_directory(root: Path) -> Iterator[int]:
    lexical = lexical_absolute(root)
    physical = lexical.parent.resolve() / lexical.name
    inspection = inspect_workspace_root(physical, layout=WRITING_WORKSPACE_LAYOUT)
    if inspection.state is not WorkspaceRootState.READY or inspection.main_root is None:
        raise WorkspaceFormatError("The v3 writing workspace is not ready.")
    main = inspection.main_root
    if main != physical:
        inspection = inspect_workspace_root(main, layout=WRITING_WORKSPACE_LAYOUT)
    if (inspection.state is not WorkspaceRootState.READY or inspection.role is not WorkspaceRootRole.MAIN
            or inspection.main_root != main or inspection.identity is None):
        raise WorkspaceFormatError("The main writing workspace is not ready.")
    descriptor = open_existing_root(main, inspection.identity)
    try:
        git = open_directory(descriptor, ".git", create=False)
        try:
            yield git
        finally:
            os.close(git)
    finally:
        os.close(descriptor)


def load_preferences(root: Path) -> dict[str, object]:
    """Missing, unreadable or malformed preference files have no effective overrides."""
    try:
        with _git_directory(root) as directory:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(_NAME, flags, dir_fd=directory), "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    return {}
                payload = stream.read(_MAX_BYTES + 1)
        if len(payload) > _MAX_BYTES:
            return {}
        value = json.loads(payload)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
        return {}
    return value


def save_preferences(root: Path, value: dict[str, object]) -> None:
    """Publish a complete preference snapshot only after its bytes are flushed."""
    payload = json.dumps({"version": 1, **value}, ensure_ascii=True).encode("ascii")
    if len(payload) > _MAX_BYTES:
        raise ValueError("The advice settings exceed the local preference capacity.")
    try:
        with _git_directory(root) as directory:
            pending = f".{_NAME}-{uuid4().hex}"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            fd = os.open(pending, flags, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(pending, _NAME, src_dir_fd=directory, dst_dir_fd=directory)
            except BaseException:
                try:
                    os.unlink(pending, dir_fd=directory)
                except FileNotFoundError:
                    pass
                raise
    except OSError as error:
        raise OSError("Advice settings could not be saved. Previous settings retained.") from error
