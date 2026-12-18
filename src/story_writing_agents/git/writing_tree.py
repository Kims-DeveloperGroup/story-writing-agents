"""Policy for the committed tree of a v3 main or session-start commit."""

from __future__ import annotations

import os
from pathlib import PurePosixPath

from ..writing_artifacts import (
    CORE_ARTIFACT_PATHS,
    MAX_RELATIONSHIP_ARTIFACTS,
    MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES,
    MAX_RELATIONSHIP_STATE_UTF8_BYTES,
    canonical_artifact_kind,
)
from ..writing_artifacts.outline_review import OUTLINE_REVIEW_PATH
from .adapter_contracts import AdapterFailure
from .contracts import GitBaselineManifest, GitExternalOperationKind
from .external_operation_inspection import inspect_external_operation
from .session_contracts import (
    GitSessionFailureCode,
    GitSessionOperationKind,
    GitSessionRecoveryAction,
    GitSessionResourceError,
    GitSessionResourceState,
)
from .session_resource_files import open_directory
from .session_resource_repository import SessionResourceRepository
from .session_resource_values import decode_lines, parse_object_id, resource_error


def require_unmodified_ancestry(repository: SessionResourceRepository) -> None:
    """Exclude local ancestry overlays, including when Git uses packed refs."""
    def require_absent(parent: int, name: str) -> None:
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        raise ValueError("Git ancestry override")

    def require_info_absent(parent: int, *names: str) -> None:
        try:
            info = open_directory(parent, "info")
        except FileNotFoundError:
            return
        try:
            for name in names:
                require_absent(info, name)
        finally:
            os.close(info)

    try:
        require_absent(repository.common_descriptor, "shallow")
        require_info_absent(repository.common_descriptor, "grafts")
        objects = open_directory(repository.common_descriptor, "objects")
        try:
            require_info_absent(objects, "alternates", "http-alternates")
        finally:
            os.close(objects)
        if inspect_external_operation(repository.main_root).kind is not GitExternalOperationKind.NONE:
            raise ValueError("external Git operation")
    except (OSError, ValueError, AdapterFailure):
        raise writing_tree_failure() from None


def root_commit(repository: SessionResourceRepository, commit: str) -> str:
    roots = decode_lines(repository.required(
        ("rev-list", "--max-parents=0", commit), read_only=True,
    ).stdout)
    if len(roots) != 1:
        raise writing_tree_failure()
    return parse_object_id(roots[0])


class WritingTreeValidation:
    """Qualify one bounded tree without reading optional review contents."""

    def __init__(self, manifest: GitBaselineManifest) -> None:
        self._expected = {entry.path: entry.content_digest for entry in manifest.entries}
        self._case_paths: dict[str, str] = {}
        self._count = 0
        self._total = 0

    def require_path(self, path: str) -> None:
        if path not in self._expected and path != OUTLINE_REVIEW_PATH and canonical_artifact_kind(path) is None:
            raise ValueError("unexpected tracked path")
        relative = PurePosixPath(path)
        for component in (relative, *relative.parents):
            name = component.as_posix()
            if self._case_paths.setdefault(name.casefold(), name) != name:
                raise ValueError("case collision")

    def validate_content(self, path: str, content: memoryview) -> None:
        if canonical_artifact_kind(path) is None:
            return
        self._count += 1
        self._total += len(content)
        if (
            self._count > MAX_RELATIONSHIP_ARTIFACTS
            or len(content) > MAX_RELATIONSHIP_ARTIFACT_UTF8_BYTES
            or self._total > MAX_RELATIONSHIP_STATE_UTF8_BYTES
        ):
            raise ValueError("writing tree exceeds its limits")
        data = bytes(content)
        if b"\x00" in data:
            raise ValueError("invalid writing content")
        data.decode("utf-8", errors="strict")

    def require_digests(self, tree: dict[str, str]) -> None:
        if not (set(self._expected) | set(CORE_ARTIFACT_PATHS)).issubset(tree):
            raise writing_tree_failure()
        if any(
            tree[path] != digest
            for path, digest in self._expected.items()
            if path not in CORE_ARTIFACT_PATHS
        ):
            raise writing_tree_failure()


def writing_tree_failure() -> GitSessionResourceError:
    return resource_error(
        GitSessionFailureCode.RECOVERY_REQUIRED,
        GitSessionOperationKind.INSPECT,
        GitSessionResourceState.RECOVERY_REQUIRED,
        GitSessionRecoveryAction.OPERATOR_RECOVERY,
    )
