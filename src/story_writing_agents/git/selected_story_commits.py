"""Prepare and execute an exact user-selected local story commit."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from difflib import unified_diff
from types import MappingProxyType
from uuid import uuid4

from ..writing_artifacts.outline_review import (
    OUTLINE_REVIEW_PATH, OutlineReviewError, is_selected_commit_path, validate_outline_review,
)
from ._selected_commit_storage import (
    SelectedCommitReceipt,
    encode_index,
    index_lock_facts,
    install_owned_index,
    open_administrative_directory,
    prepare_index_lock,
    publish_receipt,
    read_live_index,
    read_receipt,
)
from .contracts import GitEffectiveIdentity
from .process import GitProcessFailure, GitProcessProfile, GitProcessRunner
from .repository_lock import GitRepositoryLease
from .selected_commit_recovery import (
    SelectedCommitError,
    SelectedCommitResult,
    SelectedCommitState,
    decode_oid,
    digest,
    head_facts,
    inspect_selected_commit_recovery as inspect_selected_commit_recovery,
    read_git,
    reconcile_selected_commit as reconcile_selected_commit,
    recover_generation,
    recovery_state,
    require_no_external_operation,
    validate_receipt,
)
from .session_contracts import GitSessionResourceInspection, GitSessionResourceState
from .session_generation import (
    GitSessionGenerationIdentity,
    capture_locked_git_session_generation,
)
from .story_commit_data import (
    StoryGitFactError,
    derive_story_tree,
    read_canonical_story_blobs,
    read_selected_review_blob,
    read_story_identity,
    read_story_tree,
    story_object_id,
)


__all__ = [
    "SelectedCommitError", "SelectedCommitPath", "SelectedCommitPathSummary",
    "SelectedCommitPreview", "SelectedCommitResult", "SelectedCommitState", "SelectedStoryCommit",
    "inspect_selected_commit_recovery", "reconcile_selected_commit",
]


_MAX_MESSAGE_BYTES = 8 * 1024
_MAX_DIFF_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class SelectedCommitPath:
    """One exact user-saved revision, including any inseparable rename group."""

    path: str
    before_sha256: str | None
    after_sha256: str | None
    content: bytes | None = field(repr=False)
    receipt_id: str
    rename_group: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SelectedCommitPathSummary:
    path: str
    before_sha256: str | None
    after_sha256: str | None
    receipt_id: str
    rename_group: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SelectedCommitPreview:
    """Exact display and preconditions for one selection and one local branch."""

    preview_id: str
    branch: str
    base_head: str
    base_tree: str
    predicted_tree: str
    index_sha256: str
    paths: tuple[SelectedCommitPathSummary, ...]
    message: str
    identity: GitEffectiveIdentity
    diff: str = field(repr=False)
    projected_documents: Mapping[str, bytes] = field(repr=False)
    _administrative_identity: tuple[int, int] = field(repr=False)
    projected_review_sha256: str | None = None


SelectionReader = Callable[
    [Mapping[str, bytes], tuple[str, ...] | None], tuple[SelectedCommitPath, ...]
]


@dataclass(frozen=True, slots=True)
class _Observed:
    generation: GitSessionGenerationIdentity
    runner: GitProcessRunner
    base_head: str
    base_tree: str
    entries: dict[str, tuple[str, str]]
    base_documents: Mapping[str, bytes]
    index: bytes = field(repr=False)
    identity: GitEffectiveIdentity

    @property
    def algorithm(self) -> str:
        return "sha1" if len(self.base_head) == 40 else "sha256"


class SelectedStoryCommit:
    """Git owner for the exact linked worktree, under a caller-owned repository lease."""

    def __init__(
        self, resources: GitSessionResourceInspection, worktree_identity: tuple[int, int],
        *, allow_outline_review: bool = False,
    ) -> None:
        if (
            type(resources) is not GitSessionResourceInspection
            or resources.state is not GitSessionResourceState.READY
            or type(allow_outline_review) is not bool
        ):
            raise SelectedCommitError("A READY writing worktree is required.")
        self._resources = resources
        self._worktree_identity = worktree_identity
        self._allow_outline_review = allow_outline_review
        self._prepared: SelectedCommitPreview | None = None
        self._selection: tuple[str, ...] = ()

    def candidates(
        self, lease: GitRepositoryLease, *, read_selection: SelectionReader
    ) -> tuple[SelectedCommitPathSummary, ...]:
        """Return only verified changed documents offered by the save owner."""

        observed = self._observe(lease)
        selected = read_selection(observed.base_documents, None)
        if not selected:
            return ()
        if type(selected) is not tuple or any(type(change) is not SelectedCommitPath for change in selected):
            raise SelectedCommitError("The saved-document selection could not be verified.")
        if (
            self._allow_outline_review and OUTLINE_REVIEW_PATH in observed.entries
            and OUTLINE_REVIEW_PATH not in observed.base_documents
        ):
            selected = tuple(change for change in selected if change.path != OUTLINE_REVIEW_PATH)
        if not selected:
            return ()
        _validate_selection(
            selected, tuple(change.path for change in selected), observed.base_documents,
            allow_outline_review=self._allow_outline_review,
        )
        return tuple(_summary(change) for change in selected)

    def prepare(
        self,
        lease: GitRepositoryLease,
        *,
        selected_paths: tuple[str, ...],
        message: str,
        read_selection: SelectionReader,
    ) -> SelectedCommitPreview:
        """Read the exact Git/host selection and project the tree without writing Git."""

        if (
            type(selected_paths) is not tuple or not selected_paths
            or any(
                not is_selected_commit_path(path)
                or (path == OUTLINE_REVIEW_PATH and not self._allow_outline_review)
                for path in selected_paths
            )
            or len(set(selected_paths)) != len(selected_paths)
        ):
            raise SelectedCommitError("Select distinct saved writing documents.")
        _validate_message(message)
        observed = self._observe(lease)
        preview, _ = self._project(
            observed, selected_paths, message, read_selection, preview_id=uuid4().hex,
        )
        self._prepared = preview
        self._selection = selected_paths
        return preview

    def validate(
        self, lease: GitRepositoryLease, preview: SelectedCommitPreview, *, read_selection: SelectionReader,
    ) -> bool:
        """Recheck a registered preview without generating authority or changing state."""

        if self._prepared is not preview:
            return False
        try:
            observed = self._observe(lease)
            checked, _ = self._project(
                observed, self._selection, preview.message, read_selection, preview_id=preview.preview_id,
            )
        except SelectedCommitError:
            return False
        return checked == preview

    def commit(
        self,
        lease: GitRepositoryLease,
        preview: SelectedCommitPreview,
        *,
        confirmed_preview_id: str,
        read_selection: SelectionReader,
        on_commit_expected: Callable[[str], None],
    ) -> SelectedCommitResult:
        """Consume an explicit exact confirmation and attempt one local ref CAS."""

        if (
            self._prepared is None or self._prepared is not preview
            or type(confirmed_preview_id) is not str or confirmed_preview_id != preview.preview_id
        ):
            raise SelectedCommitError("Confirm the current commit preview explicitly.")
        self._prepared = None
        observed = self._observe(lease)
        checked, selected = self._project(
            observed, self._selection, preview.message, read_selection, preview_id=preview.preview_id,
        )
        if checked != preview:
            raise SelectedCommitError("The commit selection changed. Prepare a new preview.")
        entries = _selected_entries(observed, selected)
        index = encode_index(entries, observed.algorithm)
        commit_id = self._write_objects(observed, preview, entries, selected)
        with open_administrative_directory(observed.generation) as directory:
            with prepare_index_lock(directory, index) as locked_index:
                if read_live_index(directory) != observed.index:
                    raise SelectedCommitError("The writing index changed. Prepare a new preview.")
                if selected != read_selection(observed.base_documents, self._selection):
                    raise SelectedCommitError("The saved selection changed. Prepare a new preview.")
                require_no_external_operation(observed.generation)
                if head_facts(observed.runner, self._worktree_identity, preview.branch) != (
                    preview.base_head, preview.base_tree,
                ):
                    raise SelectedCommitError("The writing branch changed. Prepare a new preview.")
                receipt = SelectedCommitReceipt(
                    preview.preview_id, preview.branch, preview.base_head, preview.base_tree,
                    preview.predicted_tree, commit_id, preview.index_sha256, digest(index),
                    observed.generation.worktree_identity, observed.generation.administrative_identity,
                    locked_index.identity, None,
                )
                locked_index.retained = True
                try:
                    publish_receipt(directory, receipt)
                    on_commit_expected(commit_id)
                    if self._generation(lease) != observed.generation:
                        raise SelectedCommitError("The writing worktree changed before the commit.")
                    self._mutate(
                        observed, ("update-ref", f"refs/heads/{preview.branch}", commit_id, preview.base_head),
                    )
                    install_owned_index(directory, receipt)
                    state = recovery_state(observed.generation, directory, receipt)
                    if state is not SelectedCommitState.COMMITTED:
                        return SelectedCommitResult(
                            SelectedCommitState.RECOVERY_REQUIRED, preview.preview_id, settlement_required=True,
                        )
                    publish_receipt(directory, replace(receipt, outcome=state.value))
                    return SelectedCommitResult(state, preview.preview_id, commit_id)
                except (OSError, ValueError, RuntimeError):
                    return SelectedCommitResult(
                        SelectedCommitState.RECOVERY_REQUIRED, preview.preview_id, settlement_required=True,
                    )

    def inspect_recovery(self, lease: GitRepositoryLease) -> SelectedCommitResult | None:
        """Classify the durable intent without modifying Git or accepting old authority."""

        return recover_generation(self._generation(lease), repair=False)

    def recover(self, lease: GitRepositoryLease) -> SelectedCommitResult | None:
        """Reconcile only the exact known outcome, without performing another commit."""

        return recover_generation(self._generation(lease), repair=True)

    def _generation(self, lease: GitRepositoryLease) -> GitSessionGenerationIdentity:
        return capture_locked_git_session_generation(
            lease, self._resources, expected_worktree_identity=self._worktree_identity,
        )

    def _write_objects(
        self,
        observed: _Observed,
        preview: SelectedCommitPreview,
        entries: dict[str, tuple[str, str]],
        selected: tuple[SelectedCommitPath, ...],
    ) -> str:
        for change in selected:
            if change.content is not None:
                blob = decode_oid(self._mutate(observed, ("hash-object", "-w", "--stdin"), data=change.content))
                if blob != entries[change.path][1]:
                    raise SelectedCommitError("Git did not write the confirmed saved bytes.")

        def write_tree(data: bytes) -> str:
            tree = decode_oid(self._mutate(observed, ("hash-object", "-w", "-t", "tree", "--stdin"), data=data))
            if tree != story_object_id("tree", data, observed.algorithm):
                raise SelectedCommitError("Git did not write the confirmed tree.")
            return tree

        tree = derive_story_tree(entries, observed.algorithm, write_tree=write_tree)
        if tree != preview.predicted_tree:
            raise SelectedCommitError("Git did not write the confirmed tree.")
        message = preview.message if preview.message.endswith("\n") else preview.message + "\n"
        return decode_oid(self._mutate(
            observed, ("commit-tree", tree, "-p", preview.base_head),
            data=message.encode("utf-8"), use_identity=True,
        ))

    def _mutate(
        self, observed: _Observed, arguments: tuple[str, ...], *, data: bytes = b"", use_identity: bool = False,
    ) -> bytes:
        try:
            result = observed.runner.run(
                arguments, expected_identity=self._worktree_identity, stdin=data,
                profile=GitProcessProfile.IDENTITY_MUTATION if use_identity else GitProcessProfile.MUTATION,
                effective_identity=observed.identity if use_identity else None,
            )
        except GitProcessFailure:
            raise SelectedCommitError("Git could not complete the selected commit operation.") from None
        if result.returncode != 0:
            raise SelectedCommitError("Git could not complete the selected commit operation.")
        return result.stdout

    def _observe(self, lease: GitRepositoryLease) -> _Observed:
        generation = self._generation(lease)
        require_no_external_operation(generation)
        root = generation.session.worktree_root
        runner = GitProcessRunner(root)
        identity = self._worktree_identity
        head, tree = head_facts(runner, identity, generation.session.branch)
        if head != self._resources.current_branch_tip:
            raise SelectedCommitError("The writing branch changed. Prepare a new preview.")
        with open_administrative_directory(generation) as directory:
            if index_lock_facts(directory) is not None:
                raise SelectedCommitError("The writing index is locked. Check commit recovery before continuing.")
            try:
                receipt = read_receipt(directory)
                if receipt is not None:
                    validate_receipt(receipt, generation)
            except (OSError, TypeError, ValueError):
                raise SelectedCommitError("The selected commit recovery record could not be verified.") from None
            if receipt is not None and receipt.outcome is None:
                raise SelectedCommitError("An earlier selected commit requires recovery.")
            index = read_live_index(directory)
        read_git(runner, identity, ("diff-index", "--cached", "--quiet", head, "--"))
        try:
            entries = read_story_tree(runner, identity, head)
            base = read_canonical_story_blobs(runner, identity, entries)
            if self._allow_outline_review:
                review = read_selected_review_blob(runner, identity, entries)
                if review is not None:
                    base[OUTLINE_REVIEW_PATH] = review
            effective, _, _ = read_story_identity(runner, identity, generation.session.main_root)
            derived = derive_story_tree(entries, "sha1" if len(head) == 40 else "sha256")
        except StoryGitFactError:
            raise SelectedCommitError("The saved Git tree or user identity could not be verified.") from None
        if derived != tree:
            raise SelectedCommitError("The Git tree contains unsupported managed entries.")
        with open_administrative_directory(generation) as directory:
            if not _index_is_exact(runner, identity, entries) or read_live_index(directory) != index:
                raise SelectedCommitError("The writing index is not clean at the selected base.")
        return _Observed(
            generation, runner, head, tree, entries, MappingProxyType(base), index, effective,
        )

    def _project(
        self,
        observed: _Observed,
        paths: tuple[str, ...],
        message: str,
        read_selection: SelectionReader,
        *,
        preview_id: str,
    ) -> tuple[SelectedCommitPreview, tuple[SelectedCommitPath, ...]]:
        if (
            OUTLINE_REVIEW_PATH in paths and OUTLINE_REVIEW_PATH in observed.entries
            and OUTLINE_REVIEW_PATH not in observed.base_documents
        ):
            raise SelectedCommitError("The committed outline review cannot be previewed.")
        selected = read_selection(observed.base_documents, paths)
        _validate_selection(
            selected, paths, observed.base_documents,
            allow_outline_review=self._allow_outline_review,
        )
        entries = _selected_entries(observed, selected)
        documents = dict(observed.base_documents)
        differences = []
        diff_bytes = 0
        for change in selected:
            before = observed.base_documents.get(change.path)
            if change.content is None:
                documents.pop(change.path, None)
            else:
                documents[change.path] = change.content
            difference = _unified_diff(change.path, before, change.content)
            diff_bytes += len(difference.encode("utf-8"))
            if diff_bytes > _MAX_DIFF_BYTES:
                raise SelectedCommitError("This selection is too large to show an exact preview.")
            differences.append(difference)
        try:
            predicted = derive_story_tree(entries, observed.algorithm)
        except StoryGitFactError:
            raise SelectedCommitError("The selected documents do not form a valid Git tree.") from None
        review = documents.pop(OUTLINE_REVIEW_PATH, None)
        review_sha256 = digest(review) if review is not None and OUTLINE_REVIEW_PATH in paths else None
        preview = SelectedCommitPreview(
            preview_id, observed.generation.session.branch, observed.base_head, observed.base_tree,
            predicted, digest(observed.index),
            tuple(_summary(change) for change in selected),
            message, observed.identity, "".join(differences), MappingProxyType(documents),
            observed.generation.administrative_identity,
            review_sha256,
        )
        return preview, selected


def _validate_message(message: str) -> None:
    if type(message) is not str or not message.strip() or "\x00" in message or "\r" in message:
        raise SelectedCommitError("Enter a nonblank Git commit message.")
    try:
        size = len(message.encode("utf-8"))
    except UnicodeEncodeError:
        raise SelectedCommitError("Enter a UTF-8 Git commit message.") from None
    if size > _MAX_MESSAGE_BYTES:
        raise SelectedCommitError("The Git commit message is too long.")


def _validate_selection(
    selected: tuple[SelectedCommitPath, ...], paths: tuple[str, ...], base: Mapping[str, bytes],
    *, allow_outline_review: bool = False,
) -> None:
    if (
        type(selected) is not tuple or not selected
        or any(type(change) is not SelectedCommitPath for change in selected)
        or len({change.path for change in selected}) != len(selected)
        or not set(paths).issubset(change.path for change in selected)
    ):
        raise SelectedCommitError("The selected saved-document revisions could not be verified.")
    chosen = set(paths)
    by_path = {change.path: change for change in selected}
    for change in selected:
        before = base.get(change.path)
        if (
            not is_selected_commit_path(change.path)
            or (change.path == OUTLINE_REVIEW_PATH and not allow_outline_review)
            or type(change.receipt_id) is not str or not change.receipt_id
            or type(change.rename_group) is not tuple or not change.rename_group
            or any(type(path) is not str for path in change.rename_group)
            or len(set(change.rename_group)) != len(change.rename_group)
            or change.path not in change.rename_group
            or not chosen.intersection(change.rename_group)
            or any(path not in by_path or by_path[path].rename_group != change.rename_group
                   for path in change.rename_group)
            or (change.content is not None and type(change.content) is not bytes)
            or change.before_sha256 != (None if before is None else digest(before))
            or change.after_sha256 != (None if change.content is None else digest(change.content))
            or change.before_sha256 == change.after_sha256
        ):
            raise SelectedCommitError("The selected saved-document revisions changed.")
        if change.path == OUTLINE_REVIEW_PATH:
            if change.rename_group != (OUTLINE_REVIEW_PATH,) or change.content is None:
                raise SelectedCommitError("The saved outline review requires an exact Save.")
            try:
                validate_outline_review(change.content)
            except OutlineReviewError:
                raise SelectedCommitError("The saved outline review is invalid.") from None


def _summary(change: SelectedCommitPath) -> SelectedCommitPathSummary:
    return SelectedCommitPathSummary(
        change.path, change.before_sha256, change.after_sha256, change.receipt_id, change.rename_group,
    )


def _selected_entries(
    observed: _Observed, selected: tuple[SelectedCommitPath, ...],
) -> dict[str, tuple[str, str]]:
    entries = dict(observed.entries)
    for change in selected:
        if change.content is None:
            del entries[change.path]
        else:
            entries[change.path] = ("100644", story_object_id("blob", change.content, observed.algorithm))
    return entries


def _index_is_exact(
    runner: GitProcessRunner, identity: tuple[int, int], entries: dict[str, tuple[str, str]]
) -> bool:
    if read_git(runner, identity, ("rev-parse", "--shared-index-path")).strip():
        return False
    if read_git(runner, identity, ("ls-files", "--resolve-undo", "-z")):
        return False
    flags = read_git(runner, identity, ("ls-files", "-v", "-z")).split(b"\x00")
    if any(not row.startswith(b"H ") for row in flags[:-1]):
        return False
    staged = read_git(runner, identity, ("ls-files", "--stage", "-z")).split(b"\x00")
    want = sorted(
        f"{mode} {oid} 0\t{path}".encode("utf-8") for path, (mode, oid) in entries.items()
    )
    return sorted(staged[:-1]) == want


def _unified_diff(path: str, before: bytes | None, after: bytes | None) -> str:
    try:
        old = () if before is None else _git_lines(before.decode("utf-8"))
        new = () if after is None else _git_lines(after.decode("utf-8"))
    except UnicodeDecodeError:
        raise SelectedCommitError("Only UTF-8 saved documents can be previewed.") from None
    source = "/dev/null" if before is None else f"a/{path}"
    target = "/dev/null" if after is None else f"b/{path}"
    output = []
    for line in unified_diff(old, new, fromfile=source, tofile=target):
        output.append(line)
        if not line.endswith("\n"):
            output.append("\n\\ No newline at end of file\n")
    return "".join(output) or f"--- {source}\n+++ {target}\n"


def _git_lines(text: str) -> tuple[str, ...]:
    lines = text.split("\n")
    terminated = tuple(line + "\n" for line in lines[:-1])
    return terminated + ((lines[-1],) if lines[-1] else ())
