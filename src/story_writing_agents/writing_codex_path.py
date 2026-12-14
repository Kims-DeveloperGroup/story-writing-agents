"""Resolve the Codex executable outside Story workspace directories."""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from .git.session_contracts import GIT_SESSION_WORKTREE_SIBLING_SUFFIX


WRITING_CODEX_VERSION = "0.172.0"


@dataclass(frozen=True)
class LocalPathIdentity:
    path: Path
    device: int
    inode: int

    @classmethod
    def capture(cls, path: Path, *, directory: bool) -> LocalPathIdentity:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
        check_type = stat.S_ISDIR if directory else stat.S_ISREG
        if not check_type(status.st_mode):
            raise ValueError("Invalid local Codex path.")
        return cls(resolved, status.st_dev, status.st_ino)

    def current(self) -> bool:
        try:
            if self.path.resolve(strict=True) != self.path:
                return False
            status = self.path.lstat()
            return (status.st_dev, status.st_ino) == (self.device, self.inode)
        except (OSError, RuntimeError, ValueError):
            return False


def _directory_key(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_dev, status.st_ino


def find_codex_executable(excluded: tuple[Path, ...]) -> LocalPathIdentity | None:
    """Find an installed Codex outside the supplied workspace directories."""
    # A checkout may contain a launcher named codex. Compare its physical
    # ancestors too, since APFS may accept a different spelling of a path.
    excluded_ids = set()
    for path in excluded:
        try:
            excluded_ids.add(_directory_key(path))
        except OSError:
            continue

    def in_workspace(path: Path) -> bool:
        return any(path.is_relative_to(root) for root in excluded) or any(
            _directory_key(ancestor) in excluded_ids for ancestor in (path, *path.parents)
        )

    for entry in os.get_exec_path():
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        try:
            if in_workspace(directory.resolve(strict=True)):
                continue
            candidate = shutil.which("codex", path=entry)
            if candidate is not None:
                executable = LocalPathIdentity.capture(Path(candidate), directory=False)
                if not in_workspace(executable.path):
                    return executable
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def find_story_codex(root: Path) -> LocalPathIdentity | None:
    """Exclude a Story workspace and its sibling session worktrees."""
    if not root.name:  # Filesystem roots have no sibling path.
        return find_codex_executable(())
    parent = root.parent
    if parent.name.endswith(GIT_SESSION_WORKTREE_SIBLING_SUFFIX):
        workspace_name = parent.name.removesuffix(GIT_SESSION_WORKTREE_SIBLING_SUFFIX)
        if workspace_name:
            return find_codex_executable((parent.with_name(workspace_name), parent))
    sibling = root.with_name(f"{root.name}{GIT_SESSION_WORKTREE_SIBLING_SUFFIX}")
    return find_codex_executable((root, sibling))
