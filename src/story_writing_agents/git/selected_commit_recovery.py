"""Verify and settle the durable result of a confirmed selected story commit."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from enum import StrEnum

from ._selected_commit_storage import (
    SelectedCommitReceipt,
    cleanup_owned_index_lock,
    index_lock_facts,
    install_owned_index,
    open_administrative_directory,
    publish_receipt,
    read_live_index,
    read_receipt,
)
from .adapter import GitRepositoryAdapter
from .contracts import GitExternalOperationKind
from .process import GitProcessFailure, GitProcessProfile, GitProcessRunner
from .repository_lock import GitRepositoryLease
from .session_contracts import GitSessionIdentity
from .session_generation import GitSessionGenerationIdentity, capture_locked_git_session_recovery_generation


_OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class SelectedCommitError(RuntimeError):
    """A user-selected Git commit could not be safely prepared or applied."""

class SelectedCommitState(StrEnum):
    COMMITTED = "committed"
    NOT_COMMITTED = "not_committed"
    RECOVERY_REQUIRED = "recovery_required"

@dataclass(frozen=True, slots=True)
class SelectedCommitResult:
    state: SelectedCommitState
    preview_id: str
    commit_id: str | None = None
    settlement_required: bool = False

def head_facts(runner: GitProcessRunner, identity: tuple[int, int], branch: str) -> tuple[str, str]:
    ref = f"refs/heads/{branch}"
    if read_git(runner, identity, ("symbolic-ref", "--quiet", "HEAD")).rstrip(b"\n") != ref.encode():
        raise SelectedCommitError("Attach the exact writing branch before committing.")
    return (
        decode_oid(read_git(runner, identity, ("rev-parse", "--verify", "HEAD"))),
        decode_oid(read_git(runner, identity, ("rev-parse", "--verify", "HEAD^{tree}"))),
    )

def require_no_external_operation(generation: GitSessionGenerationIdentity) -> None:
    operation = GitRepositoryAdapter(generation.session.worktree_root).inspect_external_operation()
    if operation.kind is not GitExternalOperationKind.NONE:
        raise SelectedCommitError("Finish the existing Git operation before using a selected commit.")

def inspect_selected_commit_recovery(
    lease: GitRepositoryLease, session_id: str
) -> SelectedCommitResult | None:
    """Read a session's exact selected-commit outcome without requiring a ready index."""

    generation = capture_locked_git_session_recovery_generation(
        lease, GitSessionIdentity(lease.main_root, session_id),
    )
    return recover_generation(generation, repair=False)

def reconcile_selected_commit(
    lease: GitRepositoryLease, session_id: str
) -> SelectedCommitResult | None:
    """Settle only a known interrupted local outcome, without a second Git commit."""

    generation = capture_locked_git_session_recovery_generation(
        lease, GitSessionIdentity(lease.main_root, session_id),
    )
    return recover_generation(generation, repair=True)

def validate_receipt(receipt: SelectedCommitReceipt, generation: GitSessionGenerationIdentity) -> None:
    ids = (receipt.base_head, receipt.base_tree, receipt.predicted_tree, receipt.commit_id)
    if (
        type(receipt.schema_version) is not int or receipt.schema_version != 1
        or receipt.branch != generation.session.branch
        or receipt.worktree_identity != generation.worktree_identity
        or receipt.administrative_identity != generation.administrative_identity
        or type(receipt.preview_id) is not str or re.fullmatch(r"[0-9a-f]{32}", receipt.preview_id) is None
        or any(type(oid) is not str or _OBJECT_ID.fullmatch(oid) is None for oid in ids)
        or len({len(oid) for oid in ids}) != 1
        or any(type(value) is not str or _DIGEST.fullmatch(value) is None
               for value in (receipt.prior_index_sha256, receipt.proposed_index_sha256))
        or len(receipt.lock_identity) != 2
        or any(type(value) is not int or value < 1 for value in receipt.lock_identity)
        or receipt.outcome not in (None, SelectedCommitState.NOT_COMMITTED.value, SelectedCommitState.COMMITTED.value)
    ):
        raise SelectedCommitError("The selected commit recovery record could not be verified.")

def recover_generation(
    generation: GitSessionGenerationIdentity, *, repair: bool
) -> SelectedCommitResult | None:
    with open_administrative_directory(generation) as directory:
        try:
            receipt = read_receipt(directory)
            if receipt is None:
                if index_lock_facts(directory) is None:
                    return None
                return SelectedCommitResult(SelectedCommitState.RECOVERY_REQUIRED, "", settlement_required=True)
            validate_receipt(receipt, generation)
        except (OSError, TypeError, ValueError, SelectedCommitError):
            return SelectedCommitResult(SelectedCommitState.RECOVERY_REQUIRED, "", settlement_required=True)
        settlement_required = receipt.outcome is None
        if not settlement_required:
            assert receipt.outcome is not None
            state = SelectedCommitState(receipt.outcome)
        else:
            try:
                state = recovery_state(generation, directory, receipt)
                if repair and state is not SelectedCommitState.RECOVERY_REQUIRED:
                    facts = index_lock_facts(directory)
                    if facts == (receipt.proposed_index_sha256, receipt.lock_identity):
                        if state is SelectedCommitState.COMMITTED and (
                            digest(read_live_index(directory)) == receipt.prior_index_sha256
                        ):
                            install_owned_index(directory, receipt)
                        else:
                            cleanup_owned_index_lock(directory, receipt.lock_identity)
                    publish_receipt(directory, replace(receipt, outcome=state.value))
                    settlement_required = False
            except (OSError, ValueError, RuntimeError):
                state = SelectedCommitState.RECOVERY_REQUIRED
        return SelectedCommitResult(
            state, receipt.preview_id, receipt.commit_id if state is SelectedCommitState.COMMITTED else None,
            settlement_required,
        )

def recovery_state(
    generation: GitSessionGenerationIdentity, directory: int, receipt: SelectedCommitReceipt,
) -> SelectedCommitState:
    runner = GitProcessRunner(generation.session.worktree_root)
    identity = generation.worktree_identity
    require_no_external_operation(generation)
    head, tree = head_facts(runner, identity, receipt.branch)
    index_fingerprint = digest(read_live_index(directory))
    expected_lock = receipt.proposed_index_sha256, receipt.lock_identity
    lock = index_lock_facts(directory)
    if head == receipt.base_head and tree == receipt.base_tree and index_fingerprint == receipt.prior_index_sha256:
        if lock in (None, expected_lock):
            return SelectedCommitState.NOT_COMMITTED
    if head == receipt.commit_id and tree == receipt.predicted_tree:
        parent = decode_oid(read_git(runner, identity, ("rev-parse", "--verify", "HEAD^")))
        if parent == receipt.base_head and (
            (index_fingerprint == receipt.proposed_index_sha256 and lock in (None, expected_lock))
            or (index_fingerprint == receipt.prior_index_sha256 and lock == expected_lock)
        ):
            return SelectedCommitState.COMMITTED
    return SelectedCommitState.RECOVERY_REQUIRED

def read_git(runner: GitProcessRunner, identity: tuple[int, int], arguments: tuple[str, ...]) -> bytes:
    try:
        result = runner.run(arguments, expected_identity=identity, profile=GitProcessProfile.READ_ONLY)
    except GitProcessFailure:
        raise SelectedCommitError("The selected Git state could not be verified.") from None
    if result.returncode != 0:
        raise SelectedCommitError("The selected Git state or clean index could not be verified.")
    return result.stdout

def decode_oid(value: bytes) -> str:
    encoded = value.strip()
    if not encoded.isascii() or _OBJECT_ID.fullmatch(encoded.decode("ascii")) is None:
        raise SelectedCommitError("Git did not return one exact object identity.")
    return encoded.decode("ascii")

def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()
