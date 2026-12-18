"""Read-only Git tree and identity facts shared by story commit paths."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

from ..writing_artifacts import canonical_artifact_kind
from ..writing_artifacts.outline_review import MAX_OUTLINE_REVIEW_BYTES, OUTLINE_REVIEW_PATH
from .contracts import GitEffectiveIdentity, GitIdentity
from .process import GitProcessFailure, GitProcessProfile, GitProcessResult, GitProcessRunner


_OBJECT_ID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_MAX_ENTRIES = 65_536
_MAX_CONTENT_BYTES = 64 * 1024 * 1024


class StoryGitFactFailure(StrEnum):
    GIT_FAILED = "git_failed"
    INVALID_REQUEST = "invalid_request"
    CANDIDATE_DRIFT = "candidate_drift"


class StoryGitIdentitySource(StrEnum):
    ENVIRONMENT = "environment"
    REPOSITORY = "repository"
    GLOBAL = "global"
    SYSTEM = "system"


class StoryGitFactError(RuntimeError):
    """An exact lower Git fact was unavailable."""

    def __init__(self, code: StoryGitFactFailure) -> None:
        self.code = code
        super().__init__(code.value)


def read_story_tree(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    commit: str,
) -> dict[str, tuple[str, str]]:
    output = _required(
        runner,
        identity,
        ("ls-tree", "-r", "-z", "--full-tree", commit, "--"),
    ).stdout
    result: dict[str, tuple[str, str]] = {}
    for row in output.split(b"\x00"):
        if not row:
            continue
        try:
            header, raw_path = row.split(b"\t", 1)
            mode, kind, raw_oid = header.split(b" ")
            path = raw_path.decode("utf-8", errors="strict")
            oid = raw_oid.decode("ascii")
            mode_text = mode.decode("ascii")
        except (UnicodeError, ValueError):
            raise _error(StoryGitFactFailure.GIT_FAILED) from None
        if kind != b"blob" or _OBJECT_ID.fullmatch(raw_oid) is None or path in result:
            raise _error(StoryGitFactFailure.GIT_FAILED)
        result[path] = (mode_text, oid)
        if len(result) > _MAX_ENTRIES:
            raise _error(StoryGitFactFailure.GIT_FAILED)
    return result


def read_canonical_story_blobs(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    entries: dict[str, tuple[str, str]],
) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    total = 0
    for path, (mode, oid) in entries.items():
        if canonical_artifact_kind(path) is None:
            continue
        if mode != "100644":
            raise _error(StoryGitFactFailure.CANDIDATE_DRIFT)
        content = _required(runner, identity, ("cat-file", "blob", oid)).stdout
        total += len(content)
        if total > _MAX_CONTENT_BYTES:
            raise _error(StoryGitFactFailure.INVALID_REQUEST)
        try:
            content.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise _error(StoryGitFactFailure.CANDIDATE_DRIFT) from None
        result[path] = content
    return result



def read_selected_review_blob(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    entries: dict[str, tuple[str, str]],
) -> bytes | None:
    """Read only previewable review bytes; oversized/binary bases remain opaque."""
    entry = entries.get(OUTLINE_REVIEW_PATH)
    if entry is None:
        return None
    mode, oid = entry
    if mode != "100644":
        raise _error(StoryGitFactFailure.CANDIDATE_DRIFT)
    raw_size = _required(runner, identity, ("cat-file", "-s", oid)).stdout.strip()
    if not raw_size.isdigit() or len(raw_size) > 19:
        raise _error(StoryGitFactFailure.GIT_FAILED)
    size = int(raw_size)
    if size > MAX_OUTLINE_REVIEW_BYTES:
        return None
    content = _required(runner, identity, ("cat-file", "blob", oid)).stdout
    if len(content) != size:
        raise _error(StoryGitFactFailure.GIT_FAILED)
    if b"\x00" in content:
        return None
    try:
        content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    return content


def read_story_identity(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    root: Path,
) -> tuple[GitEffectiveIdentity, StoryGitIdentitySource, StoryGitIdentitySource]:
    author = _identity_line(
        _required(runner, identity, ("var", "GIT_AUTHOR_IDENT")).stdout
    )
    committer = _identity_line(
        _required(runner, identity, ("var", "GIT_COMMITTER_IDENT")).stdout
    )
    author_source = _environment_identity_source("GIT_AUTHOR")
    committer_source = _environment_identity_source("GIT_COMMITTER")
    if author_source is None or committer_source is None:
        config_source = _config_source(runner, identity, root)
        author_source = author_source or config_source
        committer_source = committer_source or config_source
    return (
        GitEffectiveIdentity(author=author, committer=committer),
        author_source,
        committer_source,
    )


def _config_source(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    root: Path,
) -> StoryGitIdentitySource:
    origins: list[str] = []
    for key in ("user.name", "user.email"):
        value = _required(runner, identity, ("config", "--show-origin", "--get", key))
        try:
            origins.append(
                value.stdout.split(b"\t", 1)[0].decode("utf-8", errors="strict")
            )
        except UnicodeError:
            raise _error(StoryGitFactFailure.GIT_FAILED) from None
    categories: list[StoryGitIdentitySource] = []
    for origin in origins:
        category = StoryGitIdentitySource.GLOBAL
        if origin.startswith("file:"):
            path = origin[5:]
            config_path = Path(path)
            if path.startswith(os.fspath(root / ".git")) or (
                config_path.name in {"config", "config.worktree"}
                and (
                    config_path.parent.name == ".git"
                    or config_path.parent.parent.name == "worktrees"
                )
            ):
                category = StoryGitIdentitySource.REPOSITORY
            elif path.startswith("/etc/") or path.startswith("/usr/"):
                category = StoryGitIdentitySource.SYSTEM
        categories.append(category)
    if categories[0] is not categories[1]:
        raise _error(StoryGitFactFailure.GIT_FAILED)
    return categories[0]


def _environment_identity_source(
    prefix: str,
) -> StoryGitIdentitySource | None:
    present = (f"{prefix}_NAME" in os.environ, f"{prefix}_EMAIL" in os.environ)
    if present == (False, False):
        return None
    if present != (True, True):
        raise _error(StoryGitFactFailure.GIT_FAILED)
    return StoryGitIdentitySource.ENVIRONMENT


def _identity_line(value: bytes) -> GitIdentity:
    try:
        prefix, _, suffix = value.rstrip(b"\n").rpartition(b" <")
        email, separator, _tail = suffix.partition(b">")
        if not prefix or not separator:
            raise ValueError
        return GitIdentity(
            prefix.decode("utf-8", errors="strict"),
            email.decode("utf-8", errors="strict"),
        )
    except (UnicodeError, ValueError, RuntimeError):
        raise _error(StoryGitFactFailure.GIT_FAILED) from None


def derive_story_tree(
    entries: dict[str, tuple[str, str]],
    algorithm: str,
    *,
    write_tree: Callable[[bytes], str] | None = None,
) -> str:
    root: dict[str, object] = {}
    for path, (mode, oid) in entries.items():
        parts = path.split("/")
        node = root
        for part in parts[:-1]:
            child = node.setdefault(part, {})
            if type(child) is not dict:
                raise _error(StoryGitFactFailure.GIT_FAILED)
            node = child
        if parts[-1] in node:
            raise _error(StoryGitFactFailure.GIT_FAILED)
        node[parts[-1]] = (mode, oid)

    def encode(node: dict[str, object]) -> str:
        items: list[tuple[bytes, bool, str, str]] = []
        for name, value in node.items():
            raw_name = name.encode("utf-8")
            if type(value) is dict:
                items.append((raw_name, True, "40000", encode(value)))
            else:
                mode, oid = value  # type: ignore[misc]
                items.append((raw_name, False, mode, oid))
        items.sort(key=lambda item: item[0] + (b"/" if item[1] else b"\x00"))
        payload = b"".join(
            mode.encode("ascii") + b" " + name + b"\x00" + bytes.fromhex(oid)
            for name, _directory, mode, oid in items
        )
        return story_object_id("tree", payload, algorithm) if write_tree is None else write_tree(payload)

    return encode(root)


def story_object_id(kind: str, payload: bytes, algorithm: str) -> str:
    data = f"{kind} {len(payload)}\0".encode("ascii") + payload
    return (
        hashlib.sha1(data) if algorithm == "sha1" else hashlib.sha256(data)
    ).hexdigest()


def _required(
    runner: GitProcessRunner,
    identity: tuple[int, int],
    arguments: tuple[str, ...],
) -> GitProcessResult:
    try:
        result = runner.run(arguments, expected_identity=identity, profile=GitProcessProfile.READ_ONLY)
    except GitProcessFailure:
        raise _error(StoryGitFactFailure.GIT_FAILED) from None
    if result.returncode != 0:
        raise _error(StoryGitFactFailure.GIT_FAILED)
    return result


def _error(code: StoryGitFactFailure) -> StoryGitFactError:
    return StoryGitFactError(code)
