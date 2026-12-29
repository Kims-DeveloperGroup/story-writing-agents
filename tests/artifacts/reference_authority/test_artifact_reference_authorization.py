"""Provider-free contracts for explicit writing-artifact authorization."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pickle
import threading
import unittest
from contextlib import contextmanager
from dataclasses import FrozenInstanceError, fields, replace
from pathlib import Path
from unittest import mock

import story_writing_agents
from story_writing_agents.advisory_native_read import (
    AntigravityNativeReadStream,
    CodexNativeReadStream,
    NativeReadInvocation,
    NativeReadReceipt,
    NativeReadRequest,
)
from story_writing_agents.advisory_native_read._codex_app_server import _AppServer, _prompt
from story_writing_agents.advisory_native_read._codex_executor import CodexReadExecutor, CodexVirtualRead
from story_writing_agents.agents import EXECUTION_SPECIALIST
from story_writing_agents.writing_artifacts import (
    MAX_REFERENCE_TOTAL_BYTES,
    MAX_REFERENCE_UTF8_BYTES,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactContentSnapshot,
    ArtifactKind,
    ArtifactLineRange,
    ArtifactReference,
    ArtifactReferenceBatch,
    ArtifactSourceIdentity,
    AuthorizedArtifactReference,
    ReferenceAuthorizationError,
    ReferenceAuthorizationErrorCode,
    ReferenceEvidence,
    ReferenceInvocationCorrelation,
    ReferenceInvocationState,
    ReferenceOperationHistory,
    ReferenceOperationManifest,
    ReferenceOperationState,
)
from story_writing_agents import writing_artifacts as artifact_facade
from story_writing_agents.writing_artifacts._storage import SecureWorkspaceStorage
from story_writing_agents.writing_artifacts.authorization import (
    ReadCapability,
    ReferenceAuthorization,
    build_authorized_references,
    select_reference_bytes,
)
from story_writing_agents.writing_artifacts import references as reference_values
from story_writing_agents.writing_artifacts import runtime_references as reference_runtime
from story_writing_agents.writing_artifacts.repository import (
    WritingArtifactRepository,
)

from tests.helpers import pristine_initialized_workspace


_CORE_PATH = "core_documents/global_outline.md"
_MANUSCRIPT_PATH = "manuscript/part-01/seed.md"
_STATE = Path("agent_states/orchestrator_state/writing_artifacts")
_SNAPSHOTS = _STATE / "input_snapshots"
_AGY_CONVERSATION = "12345678-1234-1234-1234-1234567890ab"
_AGY_STEP = 7
_AGY_STARTUP = {"cwd": "/advisory-snapshot", "model": "gemini-fixture"}
_AGY_COMMAND_OUTPUT = "Command exited with code 0.\n\nCommand output:\n"
_CODEX_THREAD = "advisory-thread"
_CODEX_TURN = "advisory-turn"
_CODEX_EXECUTION = "advisory-execution"
_ERROR_MESSAGES = {
    ReferenceAuthorizationErrorCode.INVALID_IDENTITY: "reference authorization identity is invalid",
    ReferenceAuthorizationErrorCode.NOT_FOUND: "referenced artifact is unavailable",
    ReferenceAuthorizationErrorCode.INELIGIBLE: "referenced artifact is not eligible",
    ReferenceAuthorizationErrorCode.DRIFT: "referenced artifact changed during the operation",
    ReferenceAuthorizationErrorCode.INVALID_UTF8: "referenced artifact is not strict UTF-8",
    ReferenceAuthorizationErrorCode.NUL_CONTENT: "referenced artifact contains NUL",
    ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS: "reference range is outside the artifact",
    ReferenceAuthorizationErrorCode.READ_LIMIT_EXCEEDED: "one reference exceeds the read limit",
    ReferenceAuthorizationErrorCode.TOTAL_LIMIT_EXCEEDED: "reference batch exceeds the read limit",
    ReferenceAuthorizationErrorCode.CAPABILITY_CONSUMED: "reference read capability was already consumed",
    ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH: "reference invocation correlation does not match",
    ReferenceAuthorizationErrorCode.INVALID_TRANSITION: "reference authorization transition is invalid",
    ReferenceAuthorizationErrorCode.EVIDENCE_CORRUPT: "reference authorization evidence is corrupt",
    ReferenceAuthorizationErrorCode.CLOSED: "reference authorization is closed",
    ReferenceAuthorizationErrorCode.CANCELLED: "reference operation was cancelled",
    ReferenceAuthorizationErrorCode.PROVIDER_FAILURE: "reference provider invocation failed",
    ReferenceAuthorizationErrorCode.WORKFLOW_FAILURE: "reference workflow failed",
}


@contextmanager
def _expect_error(
    case: unittest.TestCase,
    code: ReferenceAuthorizationErrorCode,
):
    with case.assertRaises(ReferenceAuthorizationError) as raised:
        yield
    case.assertIs(raised.exception.code, code)
    case.assertEqual(str(raised.exception), _ERROR_MESSAGES[code])


def _reference_batch(
    *references: ArtifactReference,
    source_text: str = "reference request",
) -> ArtifactReferenceBatch:
    return ArtifactReferenceBatch(source_text, source_text, references)


def _correlation(
    operation_id: str,
    invocation_id: str,
    ordinal: int,
    *,
    agent_id: str = "lead",
    phase: str = "draft",
    round_number: int | None = None,
    attempt: int = 1,
) -> ReferenceInvocationCorrelation:
    return ReferenceInvocationCorrelation(
        operation_id=operation_id,
        invocation_id=invocation_id,
        invocation_ordinal=ordinal,
        agent_id=agent_id,
        phase=phase,
        round_number=round_number,
        attempt=attempt,
    )


def _snapshot(
    path: str,
    content: bytes,
    *,
    identity: int = 1,
) -> ArtifactContentSnapshot:
    source = ArtifactSourceIdentity(
        path=path,
        kind=(
            ArtifactKind.CORE_DOCUMENT
            if path.startswith("core_documents/")
            else ArtifactKind.MANUSCRIPT
        ),
        source_sha256=hashlib.sha256(content).hexdigest(),
        source_utf8_bytes=len(content),
        device_id=1,
        inode=identity,
        modified_ns=identity,
        changed_ns=identity,
    )
    return ArtifactContentSnapshot(source, content)


class ReferenceRepositoryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = pristine_initialized_workspace(self).root
        self.repository = WritingArtifactRepository(self.root)
        self.manuscript_bytes = b"alpha\r\nbeta\ngamma\rfour\xe2\x80\xa8five"
        self.core_bytes = b"core-one\ncore-two\n"
        self.repository.commit_consensus(
            output_path="part-01/seed.md",
            candidate=self.manuscript_bytes.decode("utf-8"),
            core_updates={"global_outline.md": self.core_bytes.decode("utf-8")},
            session_id="session",
            debate_id="seed",
            revision_id="r0",
            candidate_author_agent_id=EXECUTION_SPECIALIST,
        )

    def capture(
        self,
        operation_id: str,
        references: tuple[ArtifactReference, ...] | None = None,
    ) -> ReferenceAuthorization:
        selected = (
            (ArtifactReference(_MANUSCRIPT_PATH),) if references is None else references
        )
        authorization = self.repository.capture_reference_authorization(
            operation_id=operation_id,
            batch=_reference_batch(*selected),
        )
        self.assertIsInstance(authorization, ReferenceAuthorization)
        assert authorization is not None
        return authorization

    def authorize(
        self,
        authorization: ReferenceAuthorization,
        invocation_id: str,
        ordinal: int,
        *,
        attempt: int = 1,
    ) -> ReadCapability:
        return self.repository.authorize_reference_invocation(
            authorization,
            _correlation(
                authorization.manifest.operation_id,
                invocation_id,
                ordinal,
                attempt=attempt,
            ),
        )

    def accept_invocation(
        self,
        capability: ReadCapability,
        requested: tuple[ArtifactReference, ...],
    ) -> tuple[bytes, ...]:
        delivery = self.repository.deliver_authorized_references(
            capability,
            requested,
        )
        contents = delivery.contents
        delivery.close()
        self.repository.record_reference_result_received(capability)
        self.repository.accept_reference_invocation(capability)
        return contents


class ReferenceAuthorizationValueTests(unittest.TestCase):
    def test_error_codes_messages_and_facade_are_exact_and_content_free(self) -> None:
        self.assertEqual(
            tuple(code.value for code in ReferenceAuthorizationErrorCode),
            tuple(code.value for code in _ERROR_MESSAGES),
        )
        for code, message in _ERROR_MESSAGES.items():
            with self.subTest(code=code):
                error = ReferenceAuthorizationError(code)
                self.assertIs(error.code, code)
                self.assertEqual(str(error), message)
                self.assertNotIn("artifact bytes", str(error))
        with self.assertRaisesRegex(
            TypeError,
            "code must be a ReferenceAuthorizationErrorCode",
        ):
            ReferenceAuthorizationError("drift")  # type: ignore[arg-type]

        supported = {
            "ArtifactContentSnapshot",
            "ArtifactSourceIdentity",
            "AuthorizedArtifactReference",
            "ReferenceAuthorizationError",
            "ArtifactReferenceSelection",
            "ArtifactSelectionAccess",
            "ArtifactSelectionCapture",
            "ArtifactSelectionStatus",
            "ReferenceAuthorizationErrorCode",
            "ReferenceEvidence",
            "ReferenceInvocationCorrelation",
            "ReferenceInvocationState",
            "ReferenceOperationHistory",
            "ReferenceOperationManifest",
            "ReferenceOperationState",
        }
        transient = {
            "ArtifactReferenceDelivery",
            "ReadCapability",
            "ReferenceAuthorization",
        }
        self.assertTrue(supported.issubset(artifact_facade.__all__))
        self.assertTrue(transient.isdisjoint(artifact_facade.__all__))
        self.assertNotIn("CanonicalArtifactFilesystem", artifact_facade.__all__)
        self.assertEqual(len(artifact_facade.__all__), 84)
        self.assertTrue(
            (supported | transient).isdisjoint(story_writing_agents.__all__)
        )
        self.assertEqual(len(story_writing_agents.__all__), 107)

    def test_correlation_requires_safe_ids_positive_ordinals_and_attempts(self) -> None:
        valid = _correlation(
            "o" * 128,
            "invocation_1",
            1,
            agent_id="agent-1",
            phase="audit_phase",
            round_number=0,
            attempt=2,
        )
        self.assertEqual(valid.round_number, 0)
        self.assertEqual(valid.attempt, 2)
        for field_name in ("operation_id", "invocation_id", "agent_id", "phase"):
            for invalid in ("", "-bad", "bad/path", "a" * 129, True):
                with self.subTest(field=field_name, invalid=invalid):
                    values = {
                        "operation_id": "operation",
                        "invocation_id": "invocation",
                        "invocation_ordinal": 1,
                        "agent_id": "agent",
                        "phase": "phase",
                        "round_number": None,
                        "attempt": 1,
                    }
                    values[field_name] = invalid
                    with _expect_error(
                        self,
                        ReferenceAuthorizationErrorCode.INVALID_IDENTITY,
                    ):
                        ReferenceInvocationCorrelation(**values)  # type: ignore[arg-type]
        for name, value, message in (
            ("invocation_ordinal", 0, "invocation_ordinal must be a positive integer"),
            (
                "invocation_ordinal",
                True,
                "invocation_ordinal must be a positive integer",
            ),
            ("attempt", 0, "attempt must be a positive integer"),
            ("attempt", True, "attempt must be a positive integer"),
            ("round_number", -1, "round_number must be None or a nonnegative integer"),
            (
                "round_number",
                True,
                "round_number must be None or a nonnegative integer",
            ),
        ):
            with self.subTest(name=name, value=value):
                values = {
                    "operation_id": "operation",
                    "invocation_id": "invocation",
                    "invocation_ordinal": 1,
                    "agent_id": "agent",
                    "phase": "phase",
                    "round_number": None,
                    "attempt": 1,
                }
                values[name] = value
                with self.assertRaisesRegex(ValueError, message):
                    ReferenceInvocationCorrelation(**values)  # type: ignore[arg-type]

    def test_public_values_are_frozen_slotted_hash_safe_and_content_free(self) -> None:
        content = b"line\n"
        reference = ArtifactReference(_CORE_PATH, ArtifactLineRange(1, 1))
        snapshot = _snapshot(_CORE_PATH, content)
        authorized = AuthorizedArtifactReference(
            ordinal=1,
            reference=reference,
            source=snapshot.source,
            selected_sha256=hashlib.sha256(content).hexdigest(),
            selected_utf8_bytes=len(content),
            source_line_count=1,
        )
        manifest = ReferenceOperationManifest("operation", (reference,))
        correlation = _correlation("operation", "invocation", 1)
        evidence = ReferenceEvidence(
            sequence=1,
            operation_id="operation",
            operation_state=ReferenceOperationState.CAPTURED,
            invocation_state=None,
            correlation=None,
            references=(authorized,),
        )
        history = ReferenceOperationHistory(manifest, (evidence,), ())
        for value in (
            snapshot.source,
            authorized,
            manifest,
            correlation,
            evidence,
            history,
        ):
            with self.subTest(value=type(value).__name__):
                hash(value)
                self.assertFalse(hasattr(value, "__dict__"))
                self.assertNotIn(content.decode(), repr(value))
                with self.assertRaises(FrozenInstanceError):
                    setattr(value, fields(value)[0].name, None)
        self.assertEqual(authorized.ordinal, 1)
        self.assertEqual(
            tuple(field.name for field in fields(ArtifactSourceIdentity)),
            (
                "path",
                "kind",
                "source_sha256",
                "source_utf8_bytes",
                "device_id",
                "inode",
                "modified_ns",
                "changed_ns",
            ),
        )
        self.assertEqual(
            tuple(field.name for field in fields(AuthorizedArtifactReference)),
            (
                "ordinal",
                "reference",
                "source",
                "selected_sha256",
                "selected_utf8_bytes",
                "source_line_count",
            ),
        )
        self.assertFalse(hasattr(authorized, "catalog_entry"))
        self.assertEqual(
            tuple(field.name for field in fields(ReferenceInvocationCorrelation)),
            (
                "operation_id",
                "invocation_id",
                "invocation_ordinal",
                "agent_id",
                "phase",
                "round_number",
                "attempt",
            ),
        )
        self.assertNotIn("capability_id", {field.name for field in fields(correlation)})
        self.assertNotIn("capability_id", {field.name for field in fields(evidence)})


class UniversalNewlineAndLimitTests(unittest.TestCase):
    def test_universal_newlines_preserve_terminators_and_unicode_is_content(
        self,
    ) -> None:
        source = b"one\r\ntwo\nthree\rfour\xe2\x80\xa8five"
        expected = (
            (ArtifactLineRange(1, 1), b"one\r\n"),
            (ArtifactLineRange(2, 2), b"two\n"),
            (ArtifactLineRange(3, 3), b"three\r"),
            (ArtifactLineRange(4, 4), b"four\xe2\x80\xa8five"),
            (ArtifactLineRange(2, 4), b"two\nthree\rfour\xe2\x80\xa8five"),
        )
        whole, line_count = select_reference_bytes(source, None)
        self.assertEqual((whole, line_count), (source, 4))
        for line_range, selected in expected:
            with self.subTest(line_range=line_range):
                self.assertEqual(
                    select_reference_bytes(source, line_range),
                    (selected, 4),
                )

    def test_empty_trailing_terminator_final_fragment_and_bounds_are_exact(
        self,
    ) -> None:
        self.assertEqual(select_reference_bytes(b"", None), (b"", 0))
        with _expect_error(self, ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS):
            select_reference_bytes(b"", ArtifactLineRange(1, 1))
        self.assertEqual(
            select_reference_bytes(b"one\n", ArtifactLineRange(1, 1)),
            (b"one\n", 1),
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS):
            select_reference_bytes(b"one\n", ArtifactLineRange(2, 2))
        self.assertEqual(
            select_reference_bytes(b"one\ntwo", ArtifactLineRange(2, 2)),
            (b"two", 2),
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS):
            select_reference_bytes(b"one\ntwo", ArtifactLineRange(2, 3))

    def test_full_source_utf8_and_nul_validation_precedes_range_selection(self) -> None:
        for source, code in (
            (b"safe\ninvalid\xff", ReferenceAuthorizationErrorCode.INVALID_UTF8),
            (b"safe\ncontains\x00nul", ReferenceAuthorizationErrorCode.NUL_CONTENT),
        ):
            with self.subTest(code=code), _expect_error(self, code):
                select_reference_bytes(source, ArtifactLineRange(1, 1))
        with self.assertRaisesRegex(TypeError, "reference source must be bytes"):
            select_reference_bytes("text", None)  # type: ignore[arg-type]

    def test_per_read_and_aggregate_limits_are_inclusive_and_exact(self) -> None:
        exact = b"x" * MAX_REFERENCE_UTF8_BYTES
        self.assertEqual(select_reference_bytes(exact, None), (exact, 1))
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.READ_LIMIT_EXCEEDED,
        ):
            select_reference_bytes(exact + b"x", None)

        large_source = b"selected\n" + b"z" * (MAX_REFERENCE_UTF8_BYTES + 1)
        self.assertEqual(
            select_reference_bytes(large_source, ArtifactLineRange(1, 1))[0],
            b"selected\n",
        )

        paths = (
            "manuscript/part-01/a.md",
            "manuscript/part-01/b.md",
            "manuscript/part-01/c.md",
        )
        contents = (exact, exact, b"z")
        references = tuple(ArtifactReference(path) for path in paths)
        snapshots = tuple(
            _snapshot(path, content, identity=index)
            for index, (path, content) in enumerate(
                zip(paths, contents),
                start=1,
            )
        )
        proofs, captured = build_authorized_references(
            _reference_batch(*references[:2]),
            snapshots[:2],
        )
        self.assertEqual(
            sum(item.selected_utf8_bytes for item in proofs), MAX_REFERENCE_TOTAL_BYTES
        )
        self.assertEqual(len(captured), 2)
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.TOTAL_LIMIT_EXCEEDED,
        ):
            build_authorized_references(
                _reference_batch(*references),
                snapshots,
            )


class ReferenceCaptureAndEligibilityTests(ReferenceRepositoryTestCase):
    def test_no_reference_returns_before_lock_storage_or_history(self) -> None:
        empty = ArtifactReferenceBatch("plain", "plain", ())
        with (
            mock.patch.object(
                self.repository,
                "_locked_repository",
                side_effect=AssertionError("lock must not run"),
            ) as locked,
            mock.patch.object(
                self.repository._reference_evidence,
                "begin_operation",
                side_effect=AssertionError("history must not run"),
            ) as began,
            mock.patch.object(
                self.repository._storage,
                "read_snapshot",
                side_effect=AssertionError("storage must not run"),
            ) as read,
        ):
            self.assertIsNone(
                self.repository.capture_reference_authorization(
                    operation_id="unused",
                    batch=empty,
                )
            )
        locked.assert_not_called()
        began.assert_not_called()
        read.assert_not_called()

    def test_selective_baseline_reads_never_create_or_satisfy_evidence(self) -> None:
        snapshots = self.repository.read_current((_CORE_PATH,))
        self.assertEqual(tuple(item.path for item in snapshots), (_CORE_PATH,))
        self.assertIsNone(self.repository.inspect_reference_operation("baseline"))
        snapshot_root = self.root / _SNAPSHOTS
        self.assertEqual(tuple(snapshot_root.iterdir()), ())

        authorization = self.capture(
            "explicit",
            (ArtifactReference(_CORE_PATH),),
        )
        self.assertIsNotNone(self.repository.inspect_reference_operation("explicit"))
        authorization.close()

    def test_same_path_multiple_ranges_read_source_once_and_keep_request_order(
        self,
    ) -> None:
        references = (
            ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(3, 3)),
            ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(1, 1)),
            ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(4, 4)),
        )
        calls = 0
        original = SecureWorkspaceStorage.read_snapshot

        def observed(storage, path, *args, **kwargs):
            nonlocal calls
            if storage is self.repository._storage and path == _MANUSCRIPT_PATH:
                calls += 1
            return original(storage, path, *args, **kwargs)

        with mock.patch.object(
            SecureWorkspaceStorage,
            "read_snapshot",
            new=observed,
        ):
            authorization = self.capture("ranges", references)
        self.assertEqual(calls, 1)
        self.assertEqual(
            tuple(item.reference for item in authorization.authorized_references),
            references,
        )
        self.assertEqual(
            tuple(item.ordinal for item in authorization.authorized_references),
            (1, 2, 3),
        )
        batch, indices = reference_values.coalesce_reference_aliases(references)
        self.assertEqual((batch.references, indices), (references, (0, 1, 2)))
        self.assertEqual(
            (batch.source_text, batch.provider_text),
            (" ".join(item.token for item in references),) * 2,
        )
        self.assertEqual(
            authorization.project_alias_proofs(references), authorization.authorized_references,
        )
        physical = self.root.stat()
        identity = (physical.st_dev, physical.st_ino)
        captured_batch = _reference_batch(*references)
        pin = os.open(self.root, os.O_RDONLY)
        captured_operation = None
        try:
            captured_operation = reference_runtime.RuntimeReferenceOperation(
                self.repository, session_id='session', batch=captured_batch,
                source_text=captured_batch.source_text, provider_text=captured_batch.provider_text,
                operation_id=authorization.manifest.operation_id, authorization=authorization,
                physical_workspace_identity=identity, physical_workspace_pin=pin)
            with _expect_error(self, ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH):
                captured_operation.project_alias_proofs(())
            self.assertTrue(captured_operation.defer_if_workspace_replaced(
                (identity[0], identity[1] + 1)))
            self.assertFalse(captured_operation.finished)
            self.assertTrue(captured_operation.cleanup_is_pending)
            with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
                captured_operation.project_alias_proofs(())
        finally:
            if captured_operation is None:
                os.close(pin)
            else:
                captured_operation.failure(
                    ReferenceAuthorizationError(ReferenceAuthorizationErrorCode.CANCELLED))
        authorization.close()
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            authorization.project_alias_proofs(references)
        batch, indices = reference_values.coalesce_reference_aliases(())
        self.assertEqual((batch.references, indices), ((), ()))
        self.assertEqual(reference_runtime.reference_alias_source_text(()), "")
        class _EmptyAliases(tuple):
            pass
        for terminal in ('finish', 'failure'):
            empty_operation = reference_runtime.prepare_runtime_reference_operation(
                self.repository, session_id='session', text='plain')
            self.assertFalse(empty_operation.finished)
            self.assertEqual(empty_operation.project_alias_proofs(()), ())
            for aliases in (None, False, 0, '', [], {}, set(), _EmptyAliases(),
                            (references[0].token,)):
                with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
                    empty_operation.project_alias_proofs(aliases)
            self.assertFalse(empty_operation.finished)
            self.assertEqual(empty_operation.project_alias_proofs(()), ())
            if terminal == 'finish':
                self.assertIsNone(empty_operation.finish())
            else:
                self.assertIsNone(empty_operation.failure(RuntimeError('fixture complete')))
            self.assertTrue(empty_operation.finished)
            with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
                empty_operation.project_alias_proofs(())
        lines_by_path = {
            _MANUSCRIPT_PATH: ("頭🙂\n".encode(), "한\r\n".encode(), "β\r".encode(),
                               b"four\n", b"gap\n", b"last"),
            _CORE_PATH: tuple(self.core_bytes.splitlines(keepends=True)),
        }
        (self.root / _MANUSCRIPT_PATH).write_bytes(b"".join(lines_by_path[_MANUSCRIPT_PATH]))
        whole, core = ArtifactReference(_MANUSCRIPT_PATH), ArtifactReference(_CORE_PATH)

        def ranged(first, last):
            return ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(first, last))

        cases = (
            ((ranged(3, 3), core, whole, whole, ranged(1, 6)),
             (whole, core), (0, 1, 0, 0, 0)),
            ((ranged(6, 6), ranged(3, 4), ranged(2, 3), ranged(3, 3), ranged(6, 6)),
             (ranged(6, 6), ranged(2, 4)), (0, 1, 1, 1, 0)),
        )
        directive_error = reference_values.ArtifactReferenceDirectiveError
        for index, (aliases, canonical, expected_indices) in enumerate(cases):
            batch, indices = reference_values.coalesce_reference_aliases(aliases)
            self.assertEqual((batch.references, indices), (canonical, expected_indices))
            self.assertEqual(batch.source_text, " ".join(item.token for item in canonical))
            with self.capture(f"aliases-{index}", batch.references) as authorization:
                operation_id = authorization.manifest.operation_id
                history = self.repository.inspect_reference_operation(operation_id)
                with mock.patch.object(
                    SecureWorkspaceStorage, "read_snapshot", side_effect=AssertionError,
                ):
                    proofs = authorization.project_alias_proofs(aliases)
                self.assertEqual(
                    self.repository.inspect_reference_operation(operation_id),
                    history,
                )
                captured = authorization.authorized_references
                for ordinal, (alias, proof) in enumerate(zip(aliases, proofs, strict=True), 1):
                    source_lines = lines_by_path[alias.path]
                    selection = alias.line_range
                    selected = b"".join(source_lines if selection is None else
                                        source_lines[selection.start - 1:selection.end])
                    self.assertEqual(
                        (proof.ordinal, proof.reference, proof.reference.token, proof.source,
                         proof.source_line_count, proof.source.source_sha256,
                         proof.source.source_utf8_bytes, proof.selected_utf8_bytes,
                         proof.selected_sha256),
                        (ordinal, alias, alias.token, captured[indices[ordinal - 1]].source,
                         len(source_lines), hashlib.sha256(b"".join(source_lines)).hexdigest(),
                         sum(map(len, source_lines)), len(selected),
                         hashlib.sha256(selected).hexdigest()),
                    )
                if index == 0:
                    first_proofs = proofs
                    limit_aliases = (whole,) * (reference_values.MAX_REFERENCE_COUNT - 1) + (core,)
                    self.assertEqual(
                        len(authorization.project_alias_proofs(limit_aliases)),
                        reference_values.MAX_REFERENCE_COUNT,
                    )
                    with self.assertRaises(directive_error) as raised:
                        authorization.project_alias_proofs(limit_aliases + (whole,))
                    self.assertEqual(
                        str(raised.exception), "reference input exceeds the directive limit",
                    )
                    for mismatch in ((core, whole), (ranged(1, 1), core)):
                        with _expect_error(
                            self, ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
                        ):
                            authorization.project_alias_proofs(mismatch)
        locators = tuple(item.token for item in cases[0][0])
        source_text = reference_runtime.reference_alias_source_text(locators)
        self.assertEqual(source_text, " ".join(item.token for item in cases[0][1]))
        operation = reference_runtime.prepare_runtime_reference_operation(
            self.repository, session_id="session", text=source_text,
        )
        try:
            history = self.repository.inspect_reference_operation(operation.operation_id)
            self.assertEqual(history.invocation_events, ())
            self.assertEqual(operation.project_alias_proofs(locators), first_proofs)
            self.assertEqual(
                tuple(item.reference for item in operation.reference_proofs), cases[0][1],
            )
            self.assertEqual(
                self.repository.inspect_reference_operation(operation.operation_id), history,
            )
        finally:
            operation.failure(
                ReferenceAuthorizationError(ReferenceAuthorizationErrorCode.CANCELLED),
            )
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            operation.project_alias_proofs(locators)
        for locator in ("prefix " + whole.token, whole.token + " " + core.token):
            with self.assertRaises(directive_error) as raised:
                reference_runtime.reference_alias_source_text((locator,))
            self.assertEqual(str(raised.exception), "reference alias must be one exact directive")
        (self.root / _MANUSCRIPT_PATH).write_bytes(b"\n" + b"x" * (MAX_REFERENCE_UTF8_BYTES - 1))
        with self.capture("alias-byte-limit") as authorization:
            proofs = authorization.project_alias_proofs((whole,) * 2)
            self.assertEqual(
                sum(item.selected_utf8_bytes for item in proofs),
                MAX_REFERENCE_TOTAL_BYTES,
            )
            with _expect_error(self, ReferenceAuthorizationErrorCode.TOTAL_LIMIT_EXCEEDED):
                authorization.project_alias_proofs((whole, whole, ranged(1, 1)))

        self._exercise_saved_reference_selections()

    def _exercise_saved_reference_selections(self) -> None:
        from story_writing_agents.writing_artifacts import ArtifactReferenceSelection, ArtifactSelectionAccess

        full = ArtifactReference(_CORE_PATH)
        first = ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(1, 1))
        third = ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(3, 3))
        original = b"one\ntwo\nthree\nfour\n"
        snapshots = {_MANUSCRIPT_PATH: _snapshot(_MANUSCRIPT_PATH, original),
                     _CORE_PATH: _snapshot(_CORE_PATH, b"saved outline\n")}
        reads = []

        def read(paths):
            reads.append(paths)
            return tuple(snapshots[path] for path in paths if path in snapshots)

        access = ArtifactSelectionAccess(read)
        selected = access.replace((), (full, first, third, first))
        self.assertEqual(tuple(item.reference for item in selected), (full, first, third))
        self.assertEqual(reads, [(_CORE_PATH, _MANUSCRIPT_PATH)])
        self.assertEqual(selected[1].range_sha256, hashlib.sha256(b"one\n").hexdigest())
        self.assertEqual(selected[2].range_sha256, hashlib.sha256(b"three\n").hexdigest())
        self.assertIsNone(selected[0].range_sha256)
        self.assertTrue(all(item.status.status == "ready" for item in access.capture(selected)))

        # Outside-range edits update the source version without changing the
        # approved coordinates. Whole document choices follow the current version.
        snapshots[_MANUSCRIPT_PATH] = _snapshot(_MANUSCRIPT_PATH, original.replace(b"two", b"changed"))
        snapshots[_CORE_PATH] = _snapshot(_CORE_PATH, b"latest saved outline\n")
        captures = access.capture(selected)
        self.assertEqual(tuple(item.status.status for item in captures), ("ready",) * 3)
        self.assertTrue(all(item.status.previous_sha256 == old.source_sha256
                            for item, old in zip(captures, selected)))
        self.assertEqual(captures[0].snapshot.content, b"latest saved outline\n")
        selected = tuple(item.status.selection for item in captures)

        # A moved or changed range requires the writer to choose again. Adding
        # another choice does not authorize different bytes at prior coordinates.
        snapshots[_MANUSCRIPT_PATH] = _snapshot(_MANUSCRIPT_PATH, b"added\n" + original)
        captures = access.capture(selected)
        self.assertEqual(tuple(item.status.status for item in captures), ("ready", "reselect", "reselect"))
        self.assertTrue(all(item.snapshot is None for item in captures[1:]))
        self.assertEqual(access.replace(selected, (full, first, third)), selected)
        renewed = access.replace(selected, (full, first, third), reselect=(first,))
        self.assertEqual(tuple(item.status.status for item in access.capture(renewed)),
                         ("ready", "ready", "reselect"))
        self.assertNotEqual(selected[1].range_sha256, renewed[1].range_sha256)
        unknown = ArtifactReferenceSelection(first, renewed[1].source_sha256)
        self.assertEqual(access.capture((unknown,))[0].status.status, "reselect")
        del snapshots[_MANUSCRIPT_PATH]
        self.assertEqual(tuple(item.status.status for item in access.capture(renewed)),
                         ("ready", "unavailable", "unavailable"))
        self.assertTrue(all(item.snapshot is None for item in access.capture(renewed)[1:]))
        self.assertEqual(access.replace(renewed, (full,)), renewed[:1])
        self.assertEqual(access.replace(renewed, ()), ())
        with self.assertRaises(ValueError):
            access.replace((), (first,))
        snapshots[_CORE_PATH] = _snapshot(_CORE_PATH, b"")
        empty = access.replace((), (full,))
        self.assertEqual(access.capture(empty)[0].snapshot.content, b"")

    def test_manual_empty_missing_invalid_and_nul_sources_are_coded_exactly(
        self,
    ) -> None:
        manual_path = "manuscript/manual older 世界.md"
        manual_target = self.root / manual_path
        manual_target.parent.mkdir(parents=True, exist_ok=True)
        manual_target.write_bytes(b"manual")
        manual = self.repository.capture_reference_authorization(
            operation_id="manual",
            batch=_reference_batch(ArtifactReference(manual_path)),
        )
        assert manual is not None
        self.assertEqual(
            manual.delivery_snapshot(self.repository._reference_authorization_owner)[1],
            (b"manual",),
        )
        manual_history = self.repository.inspect_reference_operation("manual")
        assert manual_history is not None
        self.assertEqual(
            tuple(event.operation_state for event in manual_history.operation_events),
            (ReferenceOperationState.REQUESTED, ReferenceOperationState.CAPTURED),
        )
        manual.close()

        empty_path = "manuscript/empty.md"
        (self.root / empty_path).write_bytes(b"")
        empty = self.repository.capture_reference_authorization(
            operation_id="empty",
            batch=_reference_batch(ArtifactReference(empty_path)),
        )
        assert empty is not None
        proof = empty.authorized_references[0]
        self.assertEqual(
            (proof.selected_utf8_bytes, proof.source_line_count),
            (0, 0),
        )
        empty.close()
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS,
        ):
            self.repository.capture_reference_authorization(
                operation_id="empty_range",
                batch=_reference_batch(
                    ArtifactReference(empty_path, ArtifactLineRange(1, 1))
                ),
            )

        missing_path = "manuscript/missing draft.md"
        with _expect_error(self, ReferenceAuthorizationErrorCode.NOT_FOUND):
            self.repository.capture_reference_authorization(
                operation_id="missing",
                batch=_reference_batch(ArtifactReference(missing_path)),
            )

        for label, content, code in (
            (
                "invalid",
                b"safe\ninvalid\xff",
                ReferenceAuthorizationErrorCode.INVALID_UTF8,
            ),
            ("nul", b"safe\x00nul", ReferenceAuthorizationErrorCode.NUL_CONTENT),
        ):
            with self.subTest(label=label):
                path = f"manuscript/{label} older.md"
                (self.root / path).write_bytes(content)
                with _expect_error(self, code):
                    self.repository.capture_reference_authorization(
                        operation_id=label,
                        batch=_reference_batch(ArtifactReference(path)),
                    )

    def test_symlink_hardlink_and_fifo_fail_without_content_in_errors(self) -> None:
        scenarios: list[tuple[str, callable]] = []
        target = self.root / _MANUSCRIPT_PATH
        original = target.read_bytes()
        outside = self.root / "outside.md"
        outside.write_bytes(original)

        def symlink() -> None:
            target.unlink()
            target.symlink_to(outside)

        extra = self.root / "extra-link.md"

        def hardlink() -> None:
            os.link(target, extra)

        def fifo() -> None:
            target.unlink()
            os.mkfifo(target)

        scenarios.extend(
            (
                ("symlink", symlink),
                ("hardlink", hardlink),
                ("fifo", fifo),
            )
        )
        for label, mutate in scenarios:
            with self.subTest(label=label):
                if target.exists() or target.is_symlink():
                    target.unlink()
                target.write_bytes(original)
                if extra.exists():
                    extra.unlink()
                mutate()
                with _expect_error(
                    self,
                    ReferenceAuthorizationErrorCode.INELIGIBLE,
                ):
                    self.repository.capture_reference_authorization(
                        operation_id=f"unsafe_{label}",
                        batch=_reference_batch(ArtifactReference(_MANUSCRIPT_PATH)),
                    )


class ReferenceInvocationLifecycleTests(ReferenceRepositoryTestCase):
    @staticmethod
    def _observe_completed_native_read(
        stream: CodexNativeReadStream,
        request: NativeReadRequest,
        output: str,
        *,
        exit_code: object = 0,
    ) -> None:
        item = {
            "type": "command_execution",
            "id": "item_1",
            "command": f"/bin/zsh -c '{request.command}'",
        }
        events = (
            {"type": "turn.started"},
            {
                "type": "item.started",
                "item": {**item, "status": "in_progress", "exit_code": None},
            },
            {
                "type": "item.completed",
                "item": {
                    **item,
                    "status": "completed",
                    "exit_code": exit_code,
                    "aggregated_output": output,
                },
            },
            {"type": "turn.completed"},
        )
        for event in events:
            stream.observe_line(json.dumps(event).encode("utf-8") + b"\n")

    @staticmethod
    def _observe_completed_antigravity_read(
        stream: AntigravityNativeReadStream,
        request: NativeReadRequest,
        output: str,
        *,
        completion_request: NativeReadRequest | None = None,
    ) -> None:
        correlation = {"conversation_id": _AGY_CONVERSATION}
        step = {**correlation, "step_index": _AGY_STEP, "step_type": "tool", "tool_name": "run_command"}
        active_tool = {"name": "run_command", "parameters": {"CommandLine": request.command}}
        completed_tool = {
            **active_tool,
            "parameters": {"CommandLine": (completion_request or request).command},
            "output": output,
        }
        events = (
            {"event": "init", **correlation, "init": {**_AGY_STARTUP, "permission_mode": "request-review"}},
            {"event": "step_update", "step_update": {**step, "state": "ACTIVE", "tool_info": active_tool}},
            {"event": "step_update", "step_update": {**step, "state": "DONE", "tool_info": completed_tool}},
            {"event": "result", "result": {**correlation, "status": "SUCCESS"}},
        )
        for event in events:
            stream.observe_line(json.dumps(event).encode("utf-8") + b"\n")

    @staticmethod
    def _codex_read_rpc(executor: CodexReadExecutor, request: NativeReadRequest) -> dict:
        return {
            "cwd": f"file://{executor.cwd}",
            "argv": ["/bin/zsh", "-c", request.command],
            "processId": "advisory-read",
            "metadata": {"threadId": _CODEX_THREAD, "toolCallId": _CODEX_EXECUTION},
        }

    async def _read_advisory_stdio(
        self,
        invocation: NativeReadInvocation,
        executor: CodexReadExecutor,
        read: CodexVirtualRead,
        *,
        model_output: str | None,
        model_call_id: str = "model-call",
        response_id: str | None = "followup-response",
        process=None, connection: _AppServer | None = None, sequence: int = 1,
        effort: str | None = None,
        observer=None, raw_answer: str | None = None, tool_input: object = None, reused_thread: bool = False,
        progress=None,
        before_ack=(), after_ack=(), extra_completions=(), model_frames=None, completion_overrides=None,
        usage_pair=None,
        response_schema=None, final_answer=None, prompt_text: str | None = None,
    ) -> None:
        turn_id = _CODEX_TURN if connection is None else f"{_CODEX_TURN}-{sequence}"
        correlation = {"threadId": _CODEX_THREAD, "turnId": turn_id}
        model_call = {"name": "exec", "type": "custom_tool_call", "call_id": "model-call",
                      "input": read.request.command if tool_input is None else tool_input}
        completion = {
            "type": "commandExecution",
            "id": read.execution_id,
            "cwd": executor.cwd,
            "command": f"/bin/zsh -c '{read.request.command}'",
            "status": "completed",
            "exitCode": 0,
            "aggregatedOutput": read.stdout,
        }
        completion.update(completion_overrides or {})
        model_witness = {
            "type": "custom_tool_call_output",
            "call_id": model_call_id,
            "output": (model_frames if model_frames is not None else
                       [] if model_output is None else [{"type": "input_text", "text": model_output}]),
        }
        answer = {"message": "Check the saved outline."} if final_answer is None else final_answer
        tool_usage, final_usage = (), ()
        response_done = {"method": "rawResponse/completed", "params": {**correlation, "responseId": response_id}}
        if usage_pair is not None:
            tool_usage = ({"method": "rawResponse/completed", "params": {
                **correlation, "responseId": "tool-step-response", "usage": usage_pair[0],
            }},)
            response_done["params"]["usage"] = usage_pair[1]
            final_usage = (response_done,)
        events = (
            *before_ack,
            {"id": sequence, "result": {"turn": {"id": turn_id}}},
            *after_ack,
            {"method": "rawResponseItem/completed", "params": {**correlation, "item": model_call}},
            *tool_usage,
            {"method": "item/completed", "params": {**correlation, "item": completion}},
            *({"method": "item/completed", "params": {**correlation, "item": item}}
              for item in extra_completions),
            {"method": "rawResponseItem/completed", "params": {**correlation, "item": model_witness}},
            *((response_done,) if usage_pair is None else ()),
            {
                "method": "item/completed",
                "params": {**correlation, "item": {"type": "agentMessage", "text": json.dumps(answer) if raw_answer is None else raw_answer}},
            },
            *final_usage,
            {
                "method": "turn/completed",
                "params": {**correlation, "turn": {"id": turn_id, "status": "completed"}},
            },
        )
        if process is None:
            process = mock.Mock()
            process.stdin.drain = mock.AsyncMock()
            process.stdin.is_closing.return_value = False

        def wire_events():
            acknowledged = len(before_ack) + 1 + len(after_ack)
            if progress is not None:
                self.assertFalse(progress.accepted)
            yield from events[:acknowledged]
            if progress is not None:
                self.assertTrue(progress.accepted)
                previous_summary = "" if reused_thread else "Public pre-ack summary"
                observed_before = not reused_thread
                self.assertEqual(progress.snapshot()["reasoning_summary"], previous_summary)
                item = {"type": "reasoning", "id": "reasoning-item", "summary": [],
                        "content": ["private-reasoning"], "encryptedContent": "private-encrypted"}
                for params in (
                    {**correlation, "threadId": "foreign-thread", "item": item},
                    {**correlation, "turnId": "foreign-turn", "item": item},
                    {**correlation, "item": {**item, "id": "invalid item"}},
                    {**correlation, "item": {**item, "id": None}},
                    {**correlation, "item": {**item, "type": "agentMessage"}},
                ):
                    yield {"method": "item/started", "params": params}
                    self.assertEqual(progress.snapshot()["reasoning_observed"], observed_before)
                yield {"method": "item/reasoning/textDelta", "params": {
                    **correlation, "itemId": item["id"], "delta": "private-delta",
                }}
                self.assertEqual(progress.snapshot()["reasoning_observed"], observed_before)

                def delta(value, index=0, **overrides):
                    return {"method": "item/reasoning/summaryTextDelta", "params": {
                        **correlation, "itemId": item["id"], "summaryIndex": index,
                        "delta": value, **overrides,
                    }}

                # A delta requires an observed reasoning item from this turn.
                yield delta("foreign-before-start")
                self.assertEqual(progress.snapshot()["reasoning_summary"], previous_summary)
                if not reused_thread:
                    yield {"method": "item/started", "params": {**correlation, "item": item}}
                    self.assertTrue(progress.snapshot()["reasoning_observed"])
                    self.assertEqual(progress.snapshot()["activity"], "Reasoning observed")
                    yield {"method": "item/started", "params": {**correlation, "item": item}}
                    for update in (
                        delta("foreign-thread", threadId="foreign-thread"),
                        delta("foreign-turn", turnId="foreign-turn"),
                        delta("foreign-item", itemId="other-reasoning"),
                        delta("invalid-index", index=-1),
                        delta("skipped-index", index=3),
                        delta({"invalid": True}),
                    ):
                        yield update
                        self.assertEqual(progress.snapshot()["reasoning_summary"], previous_summary)
                    yield delta("Public summary")
                    yield delta("", index=1)
                    yield delta(" fragment")
                    yield delta("")
                    prefix = previous_summary + "\n\nPublic summary fragment"
                    self.assertEqual(progress.snapshot()["reasoning_summary"], prefix)
                    yield {"method": "item/reasoning/summaryPartAdded", "params": {
                        **correlation, "itemId": item["id"], "summaryIndex": 1,
                    }}
                    yield delta("Second paragraph", index=1)
                    self.assertEqual(progress.snapshot()["reasoning_summary"], prefix + "\n\nSecond paragraph")
                    yield {"method": "item/completed", "params": {**correlation, "item": {
                        **item, "summary": ["Public summary fragment", "Second paragraph corrected"],
                    }}}
                    self.assertEqual(progress.snapshot()["reasoning_summary"], prefix + "\n\nSecond paragraph corrected")
                    yield {"method": "item/started", "params": {**correlation, "item": item}}
                    yield delta("late-fragment", index=1)
                    self.assertEqual(progress.snapshot()["reasoning_summary"], prefix + "\n\nSecond paragraph corrected")
            for event in events[acknowledged:]:
                yield event
                if progress is not None:
                    method = event["method"]
                    item_type = event["params"].get("item", {}).get("type")
                    if method == "item/completed" and item_type == "commandExecution":
                        self.assertEqual(progress.snapshot()["activity"], "Source read")
                    elif method == "rawResponse/completed" and event["params"]["responseId"] == response_id:
                        self.assertEqual(progress.snapshot()["activity"], "Source delivered")
                    elif method == "item/completed" and item_type == "agentMessage":
                        self.assertEqual(progress.snapshot()["activity"], "Response received")

        process.stdout.readline = mock.AsyncMock(
            side_effect=(json.dumps(event).encode("utf-8") + b"\n"
                         for event in (events if progress is None else wire_events())),
        )
        schema = response_schema if response_schema is not None else {
            "type": "object",
            "properties": {"message": {"type": "string"}},
            "required": ["message"],
            "additionalProperties": False,
        }
        server = connection if connection is not None else _AppServer(process)
        prompt = prompt_text
        if prompt is None:
            prompt = "Review outline." if connection is None else read.request.read_id
        result = await server.turn(
            _CODEX_THREAD, prompt, schema, invocation, executor, use_current_environment=connection is not None,
            effort=effort, observer=observer, reused_thread=reused_thread,
        )
        self.assertEqual(result, answer)
        sent = json.loads(process.stdin.write.call_args.args[0])
        self.assertEqual((sent["method"], sent["params"]["outputSchema"]), ("turn/start", schema))
        self.assertEqual(sent["params"]["input"], [{"type": "text", "text": prompt}])
        self.assertEqual(sent["params"]["summary"], "auto")
        if effort is None:
            self.assertNotIn("effort", sent["params"])
        else:
            self.assertEqual(sent["params"]["effort"], effort)
        if connection is not None:
            self.assertEqual(sent["params"]["environments"][0]["cwd"], executor.cwd)

    @staticmethod
    def _codex_final_answer_frames(raw_answer: str) -> tuple[bytes, ...]:
        correlation = {"threadId": _CODEX_THREAD, "turnId": _CODEX_TURN}
        frames = (
            {"id": 1, "result": {"turn": {"id": _CODEX_TURN}}},
            {"method": "item/completed", "params": {
                **correlation, "item": {"type": "agentMessage", "id": "strict-answer", "text": raw_answer},
            }},
            {"method": "turn/completed", "params": {
                **correlation, "turn": {"id": _CODEX_TURN, "status": "completed"},
            }},
        )
        return tuple(json.dumps(frame).encode() + b"\n" for frame in frames)

    async def _exercise_codex_advice_schema(self) -> None:
        from story_writing_agents.structured_output_validation import diagnose_value
        from story_writing_agents.writing_advice import AdvicePurpose, _response_schema

        text = "response_text"
        citations = "cited_read_ids"
        lead = {text: "\U0001f318" * 500}
        specialist = {text: "\U0001f318" * 2000, citations: ["r01"] * 16}
        extra = "$: contains 1 unexpected properties"
        missing = "required property is missing"
        specialist_references = (ArtifactReference(_CORE_PATH),)
        invalid_specialist = (
            ({**specialist, text: "\U0001f318" * 2001}, "$.response_text: expected at most 2000 characters, got 2001"),
            ({**specialist, "extra": True}, extra),
            ({**specialist, citations: ["r17"]}, "$.cited_read_ids[0]: expected one of"),
            ({**specialist, citations: ["r01"] * 17}, "$.cited_read_ids: expected at most 16 items, got 17"),
            ({citations: specialist[citations]}, f"$.{text}: {missing}"),
            ({text: specialist[text]}, f"$.{citations}: {missing}"),
            ({**specialist, citations: "r01"}, "$.cited_read_ids: expected array, got string"),
            ({**specialist, citations: [1]}, "$.cited_read_ids[0]: expected string, got integer"),
        )
        for purpose, approved, valid, invalid in (
            (AdvicePurpose.WORKFLOW_ADVICE, (), lead, (
                ({text: "\U0001f318" * 501}, "$.response_text: expected at most 500 characters, got 501"),
                ({**lead, citations: ["r01"]}, extra),
                ({}, f"$.{text}: {missing}"),
            )),
            (AdvicePurpose.SPECIALIST_ANSWER, specialist_references, specialist, invalid_specialist),
            (AdvicePurpose.SPECIALIST_REVIEW, specialist_references, specialist, invalid_specialist),
        ):
            invalid_text = (
                ({**valid, text: value}, "$.response_text: expected pattern")
                for value in (" \t\n", "\u00a0", "\u3000", "앞\x00뒤")
            )
            cases = ((valid, None), *invalid, *invalid_text,
                     ({**valid, text: 1}, "$.response_text: expected string, got integer"))
            for reply, problem in cases:
                raw = json.dumps(reply, ensure_ascii=False)
                process = mock.Mock()
                process.stdin.drain = mock.AsyncMock()
                process.stdin.is_closing.return_value = False
                process.stdout.readline = mock.AsyncMock(side_effect=self._codex_final_answer_frames(raw))
                invocation = NativeReadInvocation.capture(self.repository, approved, max_output_utf8_bytes=1024)
                schema = _response_schema(purpose, invocation.read_ids)
                events = []
                with invocation:
                    invocation._bind_stream()
                    executor = CodexReadExecutor(invocation)
                    executor.bind_thread(_CODEX_THREAD)
                    call = _AppServer(process).turn(
                        _CODEX_THREAD, "Check the writing advice.", schema, invocation, executor,
                        observer=lambda kind, data: events.append((kind, data)),
                    )
                    if problem is None:
                        self.assertEqual(await call, reply)
                        self.assertEqual(events[-1], ("outcome", {"status": "completed", "stage": "turn"}))
                    else:
                        with self.assertRaisesRegex(RuntimeError, "Codex advisory response violates its schema"):
                            await call
                        self.assertEqual(events[-1], ("outcome", {
                            "status": "failed", "stage": "response_validation", "error": "RuntimeError",
                        }))
                sent = json.loads(process.stdin.write.call_args.args[0])
                wire_schema = sent["params"]["outputSchema"]
                self.assertEqual((sent["method"], wire_schema), ("turn/start", schema))
                self.assertEqual([data["text"] for kind, data in events if kind == "raw_response"], [raw])
                issues = diagnose_value(json.loads(raw), wire_schema)
                if problem is None:
                    self.assertEqual(issues, ())
                else:
                    issue, = issues
                    self.assertTrue(issue.startswith(problem), (purpose, problem, issue))

    def test_complete_lifecycle_records_exact_states_and_closes_authorization(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("complete", requested)
        capability = self.authorize(authorization, "invoke", 1)
        self.assertEqual(
            self.accept_invocation(capability, requested), (self.manuscript_bytes,)
        )
        self.repository.revalidate_reference_operation(
            authorization,
            checkpoint="before_finish",
        )
        self.repository.finish_reference_operation(authorization, outcome=None)

        history = self.repository.inspect_reference_operation("complete")
        assert history is not None
        self.assertEqual(
            tuple(event.operation_state for event in history.operation_events),
            (
                ReferenceOperationState.REQUESTED,
                ReferenceOperationState.CAPTURED,
                ReferenceOperationState.REVALIDATED,
                ReferenceOperationState.ACCEPTED,
            ),
        )
        self.assertEqual(
            tuple(event.invocation_state for event in history.invocation_events[0]),
            (
                ReferenceInvocationState.AUTHORIZED,
                ReferenceInvocationState.DELIVERED,
                ReferenceInvocationState.RESULT_RECEIVED,
                ReferenceInvocationState.ACCEPTED,
            ),
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            authorization.authorized_references

        approved = (ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(2, 4)),)
        selected_range = ArtifactLineRange(3, 4)
        request = NativeReadRequest("r01", "s01", selected_range)
        expected_bytes = b"gamma\rfour\xe2\x80\xa8five"
        with NativeReadInvocation.capture(
            self.repository, approved, max_output_utf8_bytes=1024
        ) as native:
            self.assertEqual(
                tuple(source.describe() for source in native.approved_sources),
                (
                    {"source_id": "s01", "path": _MANUSCRIPT_PATH, "range": {"start": 2, "end": 4}},
                ),
            )
            stream = CodexNativeReadStream(native)
            full_output = native.serve(request)
            self.assertEqual(full_output.split("\n", 1)[1].encode("utf-8"), expected_bytes)
            self._observe_completed_native_read(stream, request, full_output)
            stream.observe_model_delivery(
                call_id=native.call_id,
                execution_id="item_1",
                output_utf8=full_output.encode("utf-8"),
            )
            stream.finish(0)
            with self.assertRaisesRegex(RuntimeError, "still provisional"):
                native.receipts
        self.assertEqual(
            native.receipts,
            (
                NativeReadReceipt(
                    call_id=native.call_id,
                    read_id="r01",
                    path=_MANUSCRIPT_PATH,
                    line_range=selected_range,
                    whole=False,
                    source_sha256=hashlib.sha256(self.manuscript_bytes).hexdigest(),
                    selected_sha256=hashlib.sha256(expected_bytes).hexdigest(),
                    selected_utf8_bytes=len(expected_bytes),
                    execution_id="item_1",
                ),
            ),
        )

        with NativeReadInvocation.capture(
            self.repository, approved, max_output_utf8_bytes=1024
        ) as agy_native:
            agy = AntigravityNativeReadStream(agy_native, **_AGY_STARTUP)
            armored = agy.serve(request)
            label, encoded = armored.split(" ", 1)
            self.assertEqual(label, "STORY-READ-V1")
            self.assertEqual(armored.count("\n"), 1)
            self.assertEqual(json.loads(encoded).split("\n", 1)[1].encode("utf-8"), expected_bytes)
            tool_output = _AGY_COMMAND_OUTPUT + armored
            self._observe_completed_antigravity_read(agy, request, tool_output[:-1] + "\r\n")
            agy.observe_model_delivery(
                call_id=agy_native.call_id,
                conversation_id=_AGY_CONVERSATION,
                step_index=_AGY_STEP,
                output=tool_output,
            )
            agy.finish(0)
            with self.assertRaisesRegex(RuntimeError, "still provisional"):
                agy_native.receipts
        expected_agy_receipt = replace(
            native.receipts[0],
            call_id=agy_native.call_id,
            execution_id=f"{_AGY_CONVERSATION}:{_AGY_STEP}",
        )
        self.assertEqual(agy_native.receipts, (expected_agy_receipt,))
        self._exercise_acp_same_turn(
            ArtifactReference(_MANUSCRIPT_PATH, selected_range), expected_agy_receipt,
        )
        asyncio.run(self._exercise_acp_transport(ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(3, 3))))

        # The Plot bridge uses a host-provided revision of the unsaved draft,
        # with a logical path and range rather than repository file authority.
        from story_writing_agents.advisory_native_read._snapshot import NativeVirtualSnapshot

        old_draft = b"Private lead-in.\nOld motivation.\nUnapproved ending.\n"
        new_draft = old_draft.replace(b"Old motivation.", b"New motivation.")
        observed = []
        with NativeReadInvocation.capture_virtual(
            (NativeVirtualSnapshot("outline/draft", old_draft, 2, 2),),
            max_output_utf8_bytes=1024, observer=lambda kind, value: observed.append((kind, value)),
        ) as virtual:
            self.assertTrue(virtual.is_virtual)
            metadata, = virtual.approved_sources
            self.assertEqual(metadata.describe(), {
                "source_id": metadata.source_id, "path": "outline/draft",
                "range": {"start": 2, "end": 2}, "kind": "virtual_outline",
                "sha256": hashlib.sha256(old_draft).hexdigest(),
            })
            self.assertEqual([kind for kind, _ in observed], ["host_snapshot"])
            self.assertNotIn("Old motivation.", repr(observed))
            forbidden = NativeReadRequest(virtual.read_ids[0], metadata.source_id, ArtifactLineRange(1, 1))
            with self.assertRaises(ValueError):
                virtual.serve(forbidden)
            selected = NativeReadRequest(virtual.read_ids[1], metadata.source_id, ArtifactLineRange(2, 2))
            virtual_stream = CodexNativeReadStream(virtual)
            returned = virtual.serve(selected)
            self.assertEqual(returned.split("\n", 1)[1], "Old motivation.\n")
            self._observe_completed_native_read(virtual_stream, selected, returned)
            virtual_stream.observe_model_delivery(
                call_id=virtual.call_id, execution_id="item_1", output_utf8=returned.encode(),
            )
            virtual_stream.finish(0)
        receipt, = virtual.receipts
        self.assertEqual((receipt.path, receipt.source_sha256, receipt.line_range),
                         ("outline/draft", hashlib.sha256(old_draft).hexdigest(), ArtifactLineRange(2, 2)))
        self.assertEqual(receipt.selected_sha256, hashlib.sha256(b"Old motivation.\n").hexdigest())

        with NativeReadInvocation.capture_virtual(
            (NativeVirtualSnapshot("outline/draft", new_draft, 2, 2),), max_output_utf8_bytes=1024,
        ) as updated:
            self.assertFalse(set(updated.read_ids) & set(virtual.read_ids))
            with self.assertRaises(ValueError):
                updated.serve(selected)
            with self.assertRaises(ValueError):
                updated.serve(NativeReadRequest(updated.read_ids[0], metadata.source_id, ArtifactLineRange(2, 2)))
            current = NativeReadRequest(updated.read_ids[1], updated.approved_sources[0].source_id, ArtifactLineRange(2, 2))
            stream = CodexNativeReadStream(updated)
            returned = updated.serve(current)
            self.assertEqual(returned.split("\n", 1)[1], "New motivation.\n")
            self._observe_completed_native_read(stream, current, returned)
            stream.finish(0)
        self.assertEqual(updated.receipts, ())
        for invalid_snapshot in (
            NativeVirtualSnapshot("../other-session/history", b"secret"),
            NativeVirtualSnapshot("/tmp/other-session/history", b"secret"),
        ):
            with self.assertRaises(ValueError):
                NativeReadInvocation.capture_virtual((invalid_snapshot,), max_output_utf8_bytes=1024)
        with _expect_error(self, ReferenceAuthorizationErrorCode.RANGE_OUT_OF_BOUNDS):
            NativeReadInvocation.capture_virtual(
                (NativeVirtualSnapshot("outline/draft", new_draft, 9, 9),), max_output_utf8_bytes=1024,
            )

        self._exercise_virtual_paging()

        (self.root / _CORE_PATH).write_bytes(b"x" * 1100 + b"\n")
        async def consecutive_turns():
            from story_writing_agents.writing_request_progress import RequestProgress

            process = mock.Mock()
            process.stdin.drain = mock.AsyncMock()
            process.stdin.is_closing.return_value = False
            connection = _AppServer(process)
            history = []

            def observe(kind, content):
                history.append((kind, content))
                if kind == "tool_result":
                    raise OSError("Fixture recorder unavailable")

            for sequence in (1, 2):
                with NativeReadInvocation.capture(
                    self.repository, (*approved, ArtifactReference(_CORE_PATH)),
                    max_output_utf8_bytes=1024, unique_ids=True, observer=observe,
                ) as current:
                    current._bind_stream()
                    executor = CodexReadExecutor(current, observer=observe)
                    snapshots = [data for kind, data in history if kind == "host_snapshot"]
                    self.assertEqual({item["path"] for item in snapshots}, {_MANUSCRIPT_PATH, _CORE_PATH})
                    self.assertTrue(all("output" not in item and "text" not in item for item in snapshots))
                    self.assertFalse({"tool_return", "source_read", "source_delivery"} & {kind for kind, _ in history})
                    if sequence == 1:
                        handshake = {"platformOs": "macos", "userAgent": "story_advisory/0.177.4 (Mac OS)"}
                        rejected = _AppServer(process)
                        process.stdout.readline = mock.AsyncMock(return_value=json.dumps({
                            "id": 1, "result": {**handshake, "platformOs": "linux"},
                        }).encode() + b"\n")
                        with self.assertRaisesRegex(RuntimeError, "Unsupported Codex native advisory protocol"):
                            await rejected.open(executor, ("http://fixture", "fixture-token"), "Review.", None)
                        replies = (
                            handshake, {"config": {}}, {},
                            {"thread": {"id": _CODEX_THREAD}, "cwd": executor.cwd, "approvalPolicy": "never",
                             "model": "reported-default", "modelProvider": "reported-provider", "reasoningEffort": None},
                            {"data": [], "nextCursor": None},
                        )
                        process.stdout.readline = mock.AsyncMock(side_effect=[
                            json.dumps({"id": i, "result": result}).encode() + b"\n"
                            for i, result in enumerate(replies, 1)
                        ])
                        self.assertEqual(
                            await connection.open(executor, ("http://fixture", "fixture-token"), "Review.", None, observer=observe),
                            _CODEX_THREAD,
                        )
                        opened = next(json.loads(call.args[0]) for call in process.stdin.write.call_args_list
                                      if json.loads(call.args[0]).get("method") == "thread/start")
                        instructions = next(content for kind, content in history if kind == "instructions")
                        self.assertEqual(instructions["text"], opened["params"]["developerInstructions"])
                        self.assertNotIn("model", opened["params"])
                    else:
                        process.stdout.readline = mock.AsyncMock(side_effect=[
                            json.dumps({"id": i, "result": result}).encode() + b"\n"
                            for i, result in ((7, {}), (8, {"data": [], "nextCursor": None}))
                        ])
                        await connection.rebind(_CODEX_THREAD, executor, ("http://fixture", "fixture-token"), observer=observe)
                    sources = current.approved_sources
                    denied = NativeReadRequest(current.read_ids[1], sources[1].source_id, ArtifactLineRange(1, 1))
                    if sequence == 2:
                        denied = first_request
                    rpc = self._codex_read_rpc(executor, denied)
                    rpc["metadata"]["toolCallId"] = "denied-read"
                    self.assertEqual(executor._dispatch("process/start", rpc, initializing=False), (None, None))
                    self.assertIsNone(executor.admitted_read("denied-read"))
                    scoped = NativeReadRequest(current.read_ids[0], sources[0].source_id, request.line_range)
                    if sequence == 1:
                        first_request = scoped
                    start = self._codex_read_rpc(executor, scoped)
                    transport = mock.MagicMock()
                    transport.__aiter__.return_value = [json.dumps(message) for message in (
                        {"id": 1, "method": "initialize"}, {"method": "initialized"},
                        {"id": 2, "method": "process/start", "params": rpc},
                        {"id": 3, "method": "process/start", "params": start},
                    )]
                    transport.send = mock.AsyncMock()
                    await executor._exchange(transport)
                    response = json.loads(transport.send.await_args_list[2].args[0])["result"]
                    read = executor.admitted_read(_CODEX_EXECUTION)
                    self.assertIsNotNone(read)
                    self.assertEqual(response, {"processId": start["processId"]})
                    self.assertEqual(read.stdout.split("\n", 1)[1].encode("utf-8"), expected_bytes)
                    denied_return, accepted_return = (item for kind, item in history if kind == "tool_return")
                    self.assertEqual(denied_return["status"], "denied")
                    self.assertNotIn("output", denied_return)
                    self.assertEqual((accepted_return["status"], accepted_return["output"]), ("returned", read.stdout))
                    self.assertNotIn("source_delivery", [kind for kind, _ in history])
                    wrapped = json.dumps({"status": "fulfilled", "value": {
                        "chunk_id": "df3a2b", "wall_time_seconds": 0.000007875,
                        "exit_code": 0, "original_token_count": 47, "output": read.stdout,
                    }})
                    turn_sequence = 6 if sequence == 1 else 9
                    turn_id = f"{_CODEX_TURN}-{turn_sequence}"
                    correlation = {"threadId": _CODEX_THREAD, "turnId": turn_id}
                    setting = {"method": "thread/settings/updated", "params": {
                        "threadId": _CODEX_THREAD, "threadSettings": {"model": "reported-update", "effort": "medium"},
                    }}
                    reroute = {"method": "model/rerouted", "params": {
                        **correlation, "fromModel": "reported-default", "toModel": "reported-fallback", "reason": "fixture",
                    }}
                    foreign_setting = {"method": setting["method"], "params": {**setting["params"], "threadId": "foreign-thread"}}
                    foreign_reroutes = tuple({"method": "model/rerouted", "params": {**reroute["params"], **foreign}}
                                             for foreign in ({"threadId": "foreign-thread"}, {"turnId": "foreign-turn"}))
                    activity = []
                    progress = RequestProgress(lambda: activity.append("reasoning_activity"))
                    with progress.observe():
                        await self._read_advisory_stdio(
                            current, executor, read, model_output=read.stdout if sequence == 1 else wrapped,
                            process=process, connection=connection, sequence=turn_sequence, effort="high", observer=observe,
                            reused_thread=sequence == 2, progress=progress,
                            usage_pair=({"inputTokens": 45, "outputTokens": 4} if sequence == 1 else {"inputTokens": 50},
                                        {"inputTokens": 100, "outputTokens": 7}),
                            before_ack=(reroute, {
                                "method": "item/started", "params": {**correlation, "item": {
                                    "type": "reasoning", "id": "preack-reasoning", "summary": [], "content": [],
                                }},
                            }, {
                                "method": "item/reasoning/summaryTextDelta", "params": {
                                    **correlation, "itemId": "preack-reasoning", "summaryIndex": 0,
                                    "delta": "Public pre-ack summary",
                                },
                            }, {
                                "method": "item/completed", "params": {**correlation, "item": {
                                    "type": "reasoning", "id": "preack-reasoning", "summary": ["Public pre-ack summary"],
                                }},
                            }) if sequence == 1 else (),
                            after_ack=(*foreign_reroutes, setting, foreign_setting) if sequence == 1 else foreign_reroutes,
                        )
                    self.assertEqual(activity, ["reasoning_activity"] if sequence == 1 else [])
                    self.assertTrue(progress.accepted)
                    self.assertEqual(progress.snapshot()["reasoning_observed"], sequence == 1)
                    self.assertEqual((progress.snapshot()["activity"], progress.snapshot()["reasoning_summary"]), (None, ""))
                    self.assertNotIn("private-", json.dumps(history, ensure_ascii=False))
                    self.assertNotIn("Public summary", json.dumps(history, ensure_ascii=False))
                    self.assertNotIn("Public pre-ack summary", json.dumps(history, ensure_ascii=False))
                    self.assertNotIn("Second paragraph", json.dumps(history, ensure_ascii=False))
                    initial = {"source": "thread/start", "thread_id": _CODEX_THREAD, "model_provider": "reported-provider"}
                    update = {"source": "thread/settings/updated", "thread_id": _CODEX_THREAD,
                              "model": "reported-update", "effort": "medium"}
                    execution_events = [(kind, data) for kind, data in history
                                        if kind in {"thread_configuration", "model_rerouted"}]
                    if sequence == 1:
                        self.assertEqual(execution_events, [
                            ("thread_configuration", {**initial, "model": "reported-default", "effort": None}),
                            ("model_rerouted", {"source": "model/rerouted", "thread_id": _CODEX_THREAD, "turn_id": turn_id,
                                               "from_model": "reported-default", "to_model": "reported-fallback", "reason": "fixture"}),
                            ("thread_configuration", update),
                        ])
                    else:
                        self.assertEqual(execution_events, [
                            ("thread_configuration", {**initial, "inherited": True}),
                            ("thread_configuration", {**update, "inherited": True}),
                        ])
                    # Match the exact Story-visible native text and tool output, independently of receipts.
                    sent_prompt = json.loads(process.stdin.write.call_args.args[0])["params"]["input"][0]["text"]
                    prompt = next(data for kind, data in history if kind == "prompt")
                    self.assertEqual(prompt["text"], sent_prompt)
                    self.assertEqual((prompt["provider"], prompt["effort"]), ("codex", "high"))
                    self.assertEqual(prompt["reused_thread"], sequence == 2)
                    self.assertEqual([kind for kind, _ in history if kind in {"turn_submit_attempt", "prompt", "turn_started"}],
                                     ["turn_submit_attempt", "prompt", "turn_started"])
                    tool_call = next(data for kind, data in history if kind == "tool_call")
                    tool_result = next(data for kind, data in history if kind == "tool_result")
                    self.assertEqual(tool_call["input"], read.request.command)
                    self.assertEqual(tool_result["call_id"], tool_call["call_id"])
                    self.assertEqual(tool_result["output"], [{"type": "input_text", "text": read.stdout if sequence == 1 else wrapped}])
                    source = next(data for kind, data in history if kind == "source_read")
                    self.assertEqual(source["output"], read.stdout)
                    self.assertEqual(source["read_id"], read.request.read_id)
                    self.assertEqual(source["path"], sources[0].reference.path)
                    self.assertEqual(source["sha256"], current.source_proofs[0].source_sha256)
                    self.assertEqual(source["line_range"], [scoped.line_range.start, scoped.line_range.end])
                    delivered = next(data for kind, data in history if kind == "source_delivery")
                    self.assertEqual((delivered["read_id"], delivered["line_range"], delivered["selected_sha256"]),
                                     (read.request.read_id, source["line_range"], hashlib.sha256(expected_bytes).hexdigest()))
                    raw = next(data for kind, data in history if kind == "raw_response")
                    self.assertEqual(raw["text"], json.dumps({"message": "Check the saved outline."}))
                    usage, = (facts for kind, facts in history if kind == "response_usage")
                    self.assertEqual((usage["input_tokens"], usage["output_tokens"]),
                                     (145, 11) if sequence == 1 else (150, None))
                    self.assertNotIn("fixture-token", json.dumps(history, ensure_ascii=False))
                    self.assertNotIn("http://fixture", json.dumps(history, ensure_ascii=False))
                    history.clear()
                    current._record_native_outcome(success=True)
                    with self.assertRaisesRegex(RuntimeError, "still provisional"):
                        current.receipts
                self.assertEqual(current.receipts, (replace(
                    native.receipts[0], call_id=current.call_id, read_id=scoped.read_id,
                    execution_id=_CODEX_EXECUTION,
                ),))
        asyncio.run(consecutive_turns())

        async def indexed_wrapper_delivery():
            labels = {"zero": 0, "negative": -1, "string": "source-label", "null": None,
                      "object": {"source": "untrusted"}, "bool": True, "array": [1], "float": 1.5}
            pilot_path = "saved/manuscript/part-01/pilot.md"
            pilot = (
                b"The harbor was empty at dawn.\nMina counted the mooring ropes.\n"
                b"A letter waited beneath the door.\nShe recognized its blue seal.\n"
                b"The tide crossed the lowest step.\nMina folded the letter twice.\n"
                b"A bell sounded beyond the mist.\nShe chose to leave the lantern lit.\n"
                b"The quay grew quiet again.\nA boat appeared on the horizon.\n"
                b"Its sail was bright against the clouds.\nMina waited until it reached shore.\n"
            )
            rule_line = "관측소가 조수가 바뀌기 전에 희미한 신호를 기록한다. 감각 묘사는 한 문장에 한 가지를 둔다."
            headings = ("Point Of View", "Tone", "Expression", "Narration", "Exceptions", "Evidence")
            rules = ("\n\n".join(f"## {heading}\n\n{rule_line}" for heading in headings) + "\n").encode()
            plot_batch = (
                NativeVirtualSnapshot(pilot_path, pilot, 5, 6, writer_selected=True),
                NativeVirtualSnapshot(pilot_path, pilot, 8, 8, writer_selected=True),
                NativeVirtualSnapshot(
                    "outline/draft", b"Mina brings the sealed note to the old harbor. She has to decide who gets to see it.",
                ),
                NativeVirtualSnapshot("saved/core_documents/narrative_rules.md", rules, 7, 7, writer_selected=True),
            )
            modes = (
                "complete", "same-label", "rejected", "host-failure", "unrelated", "consumed-errors",
                "errors-only", "errors-missing-response", *labels, "flat", "flat-same-index",
                "flat-rejected", "flat-invalid-index", "flat-altered", "flat-extra", "flat-duplicate",
                "plot-batch",
            )
            for mode in modes:
                history = []
                is_plot_batch = mode == "plot-batch"
                if is_plot_batch:
                    capture = NativeReadInvocation.capture_virtual(plot_batch, max_output_utf8_bytes=1024)
                elif mode in ("host-failure", "consumed-errors", "errors-only", "errors-missing-response"):
                    capture = NativeReadInvocation.capture_virtual((NativeVirtualSnapshot(
                        "outline/draft", b"First line.\nSecond line.\n", 1, 2),), max_output_utf8_bytes=1024)
                else:
                    capture = NativeReadInvocation.capture(self.repository, approved, max_output_utf8_bytes=1024)
                with capture as current:
                    current._bind_stream()
                    executor = CodexReadExecutor(current)
                    executor.bind_thread(_CODEX_THREAD)
                    reads = []
                    proofs = (current.source_proofs if is_plot_batch else
                              (current.source_proofs[0],) * (3 if mode == "consumed-errors" else 2))
                    for index, proof in enumerate(proofs):
                        request = NativeReadRequest(current.read_ids[0 if mode == "consumed-errors" else index], proof.source.source_id,
                                                    ArtifactLineRange(99, 99) if (mode == "host-failure" and index == 1) or mode.startswith("errors-")
                                                    else proof.line_range)
                        rpc = self._codex_read_rpc(executor, request)
                        rpc["metadata"]["toolCallId"] = f"indexed-execution-{index}"
                        rpc["processId"] = f"indexed-process-{index}"
                        _, read = executor._dispatch("process/start", rpc, initializing=False)
                        self.assertIsNotNone(read)
                        reads.append(read)
                    if mode.startswith("errors-"):
                        self.assertTrue(all(read.error_code is not None for read in reads))
                    else:
                        self.assertIsNone(reads[0].error_code)
                    if mode == "host-failure":
                        self.assertIsNotNone(reads[1].error_code)
                    if mode == "consumed-errors":
                        self.assertEqual([read.error_code for read in reads[1:]], ["read_id_consumed"] * 2)
                        self.assertEqual(reads[1].stdout, reads[2].stdout)
                    frames = []
                    for index, read in reversed(tuple(enumerate(reads))):
                        settled = {
                            "status": "rejected" if index == 0 and mode in {"rejected", "flat-rejected"} else "fulfilled",
                            "value": {
                                "chunk_id": "df3a2b", "wall_time_seconds": 0.01, "exit_code": 0,
                                "original_token_count": 47, "output": read.stdout,
                            },
                        }
                        if index == 0 and mode == "flat-altered":
                            settled["value"]["output"] = read.stdout[:-1]
                        if is_plot_batch:
                            wrapper = settled["value"]
                        elif mode.startswith("flat"):
                            label = 0 if mode == "flat-same-index" else index
                            if index == 0 and mode == "flat-invalid-index":
                                label = True
                            wrapper = {"i": label, **settled}
                            if index == 0 and mode == "flat-extra":
                                wrapper["extra"] = None
                        else:
                            wrapper = {"read": labels[mode] if mode in labels else 1 if mode == "same-label" else index + 1,
                                       "result": settled}
                        frames.append({"type": "input_text", "text": json.dumps(wrapper)})
                    if mode == "flat-duplicate":
                        frames.append(frames[0])
                    if mode == "unrelated":
                        frames.insert(1, {"type": "input_text", "text": json.dumps({"read": 3, "result": {
                            "status": "fulfilled", "value": {"chunk_id": "df3a2b", "wall_time_seconds": 0.01,
                            "exit_code": 0, "original_token_count": 1, "output": "Unrelated stdout"}}})})
                    commands = [read.request.command for read in reads]
                    tool_input = "; ".join(commands)
                    prompt = None
                    if is_plot_batch:
                        excluded = NativeReadRequest(current.read_ids[4], proofs[0].source.source_id, ArtifactLineRange(7, 7))
                        with self.assertRaisesRegex(ValueError, "outside the approved source range"):
                            current.serve(excluded)
                        prompt = _prompt("Compare the draft, the saved narrative rule and both approved Pilot ranges.", current)
                        calls = ", ".join(
                            "(async()=>text(await tools.exec_command("
                            + json.dumps({"cmd": command, "max_output_tokens": 12000}) + ")))()"
                            for command in commands
                        )
                        tool_input = f"await Promise.all([{calls}]);"
                    exchange = self._read_advisory_stdio(current, executor, reads[0], model_output=None,
                        response_id=None if mode == "errors-missing-response" else "followup-response",
                        tool_input=tool_input, model_frames=frames, prompt_text=prompt,
                        extra_completions=({"type": "commandExecution", "id": extra.execution_id,
                            "cwd": executor.cwd, "command": f"/bin/zsh -c '{extra.request.command}'",
                            "status": "completed", "exitCode": 0, "aggregatedOutput": extra.stdout} for extra in reads[1:]),
                        observer=lambda kind, data: history.append((kind, data)))
                    if mode == "errors-missing-response":
                        with self.assertRaisesRegex(RuntimeError, "response identity is invalid"):
                            await exchange
                    elif mode == "flat-duplicate":
                        with self.assertRaisesRegex(RuntimeError, "repeated a read frame"):
                            await exchange
                        self.assertNotIn("source_delivery", [kind for kind, _ in history])
                    else:
                        await exchange
                        current._record_native_outcome(success=True)
                    if mode.startswith("errors-"):
                        self.assertNotIn("source_read", [kind for kind, _ in history])
                        self.assertNotIn("source_delivery", [kind for kind, _ in history])
                if mode.startswith("errors-") or mode == "flat-duplicate":
                    expected = []
                elif mode in {"rejected", "flat-rejected", "flat-invalid-index", "flat-altered", "flat-extra"}:
                    expected = reads[1:]
                elif mode in {"host-failure", "consumed-errors"}:
                    expected = reads[:1]
                else:
                    expected = reads
                self.assertEqual({receipt.read_id for receipt in current.receipts},
                                 {read.request.read_id for read in expected})
                delivered = [data for kind, data in history if kind == "source_delivery"]
                self.assertEqual(len(current.receipts), len(expected))
                self.assertEqual(len(delivered), len(expected))
                self.assertEqual({(item.read_id, item.execution_id) for item in current.receipts},
                                 {(read.request.read_id, read.execution_id) for read in expected})
                self.assertEqual({(data["read_id"], data["execution_id"]) for data in delivered},
                                 {(read.request.read_id, read.execution_id) for read in expected})
                self.assertEqual({data["read_id"] for data in delivered}, {read.request.read_id for read in expected})
                self.assertTrue(all(receipt.call_id == current.call_id for receipt in current.receipts))
                self.assertTrue(all(data["response_id"] == "followup-response" for data in delivered))
                if is_plot_batch:
                    tool_call, = [data for kind, data in history if kind == "tool_call"]
                    self.assertTrue(tool_call["admitted"])
                    self.assertEqual(tool_call["input"].count("./story-read "), 4)
                    self.assertNotIn(pilot.splitlines()[6].decode(), json.dumps(history, ensure_ascii=False))
                    for source, span, size, receipt in zip(
                        plot_batch, ((5, 6), (8, 8), (1, 1), (7, 7)), (64, 36, 84, 127), current.receipts, strict=True,
                    ):
                        first, last = span
                        selected = b"".join(source.content.splitlines(keepends=True)[first - 1:last])
                        self.assertEqual((receipt.path, receipt.line_range), (source.path, ArtifactLineRange(first, last)))
                        self.assertEqual((receipt.source_sha256, receipt.selected_sha256, receipt.selected_utf8_bytes),
                                         (hashlib.sha256(source.content).hexdigest(), hashlib.sha256(selected).hexdigest(), size))
                by_id = {receipt.read_id: receipt for receipt in current.receipts}
                for data in delivered:
                    receipt = by_id[data["read_id"]]
                    span = receipt.line_range
                    self.assertEqual(data["line_range"], [span.start, span.end] if span is not None else None)
                    self.assertEqual((data["sha256"], data["selected_sha256"], data["selected_utf8_bytes"]),
                                     (receipt.source_sha256, receipt.selected_sha256, receipt.selected_utf8_bytes))

            from story_writing_agents.structured_output_validation import diagnose_value
            from story_writing_agents.writing_history import HistoryDetail, HistoryEntry, HistoryEvent
            from story_writing_agents.writing_history_presentation import detail_payload
            from story_writing_agents.writing_outline._plot import guide_request, inspect_outline

            def frame(method, **params):
                return {"method": method, "params": {"threadId": _CODEX_THREAD, "turnId": _CODEX_TURN, **params}}

            def outputs(batch):
                return [{"type": "input_text", "text": json.dumps({
                    "chunk_id": "df3a2b", "wall_time_seconds": 0.01, "exit_code": 0,
                    "original_token_count": 47, "output": read.stdout,
                })} for read in batch]

            def tool_exchange(executor, batch, call_id, response_id, tool_input):
                return (
                    frame("rawResponseItem/completed", item={
                        "type": "custom_tool_call", "name": "exec", "call_id": call_id,
                        "input": tool_input,
                    }),
                    *(frame("item/completed", item={
                        "type": "commandExecution", "id": read.execution_id, "cwd": executor.cwd,
                        "command": f"/bin/zsh -c '{read.request.command}'", "status": "completed",
                        "exitCode": 0, "aggregatedOutput": read.stdout,
                    }) for read in batch),
                    frame("rawResponseItem/completed", item={
                        "type": "custom_tool_call_output", "call_id": call_id, "output": outputs(batch),
                    }),
                    frame("rawResponse/completed", responseId=response_id),
                )

            # A later exec can recover within the same accepted Plot turn.
            history = []
            with NativeReadInvocation.capture_virtual(plot_batch, max_output_utf8_bytes=1024) as current:
                def record(kind, data):
                    history.append((kind, data))

                current._bind_stream()
                executor = CodexReadExecutor(current, observer=record)
                executor.bind_thread(_CODEX_THREAD)
                pilot_first, pilot_last, draft, narrative_rules = plot_batch
                requests = (
                    (current.source_proofs[0], ArtifactLineRange(5, 6)),
                    (current.source_proofs[3], ArtifactLineRange(7, 7)),
                    (current.source_proofs[0], ArtifactLineRange(7, 7)),
                    (current.source_proofs[1], ArtifactLineRange(8, 8)),
                )
                reads = []
                for index, (proof, span) in enumerate(requests):
                    request = NativeReadRequest(current.read_ids[index], proof.source.source_id, span)
                    rpc = self._codex_read_rpc(executor, request)
                    rpc["metadata"]["toolCallId"] = f"recovery-execution-{index}"
                    rpc["processId"] = f"recovery-process-{index}"
                    _, read = executor._dispatch("process/start", rpc, initializing=False)
                    self.assertIsNotNone(read)
                    reads.append(read)
                first, rules_read, denied, corrected = reads

                def observe(kind, data):
                    record(kind, data)
                    if kind == "tool_call":
                        batch = reads[:3] if data["call_id"] == "mixed-reads" else (corrected,)
                        for read in batch:
                            executor._observe_tool_return(read, "process/output")

                first_exchange = tool_exchange(
                    executor, reads[:3], "mixed-reads", "mixed-response",
                    "; ".join(read.request.command for read in reads[:3]),
                )
                text = draft.content.decode()
                question = "Compare the two authorized Pilot passages with the narrative rule."
                schema = guide_request(inspect_outline(text), text, (), None, (), answer=question).output_schema
                answer = {
                    "message": "The letter and the lantern give two separate images. Pilot line 7 was unavailable.",
                    "todo_dispositions": {}, "new_todos": [], "scope_assessments": [], "recommendation": None,
                    "question": None, "continuity_basis": {"scopes": [], "ideas": [], "references": [], "unavailable": []},
                    "focus": None, "detail": None, "suggested_preset": None, "switch": None, "proposal": None,
                    "context_updates": {"intent": None, "ideas": [], "existing_ideas": {}, "open_questions": [],
                                        "next_direction": None},
                    "affected_scopes": [], "review_recommendation": None,
                    "evaluation_request": {"kind": "none", "author_evidence": ""}, "work_transition": None,
                    "author_scope": None, "dependencies": [],
                }
                self.assertEqual(diagnose_value(answer, schema), ())
                await self._read_advisory_stdio(
                    current, executor, corrected, model_output=None, model_frames=outputs((corrected,)),
                    after_ack=first_exchange, response_id="corrected-response", response_schema=schema,
                    prompt_text=_prompt(question, current), final_answer=answer, observer=observe,
                )
                current._record_native_outcome(success=True)

            returns = [data for kind, data in history if kind == "tool_return"]
            self.assertEqual([data["status"] for data in returns], ["returned", "returned", "denied", "returned"])
            denial = returns[2]
            self.assertEqual((denial["path"], denial["requested_range"], denial["error"]["code"]),
                             (pilot_first.path, [7, 7], "range_not_approved"))
            denied_frame = json.loads(denied.stdout)
            self.assertEqual((denied_frame["status"], denied_frame["error_code"]), ("error", "range_not_approved"))
            self.assertNotIn(pilot.splitlines()[6].decode(), json.dumps(history, ensure_ascii=False))
            witnesses = [data for kind, data in history if kind == "source_read"]
            self.assertEqual([data["read_id"] for data in witnesses],
                             [read.request.read_id for read in (first, rules_read, corrected)])
            deliveries = [(index, data) for index, (kind, data) in enumerate(history) if kind == "source_delivery"]
            self.assertEqual([data["response_id"] for _, data in deliveries],
                             ["mixed-response", "mixed-response", "corrected-response"])
            self.assertLess(history.index(("tool_return", denial)), deliveries[-1][0])
            expected_reads = ((first, pilot_first, 5, 6), (rules_read, narrative_rules, 7, 7),
                              (corrected, pilot_last, 8, 8))
            for (_, delivery), receipt, (read, source, start, end) in zip(
                deliveries, current.receipts, expected_reads, strict=True,
            ):
                selected = b"".join(source.content.splitlines(keepends=True)[start - 1:end])
                self.assertEqual((delivery["read_id"], delivery["call_id"], receipt.read_id, receipt.call_id),
                                 (read.request.read_id, current.call_id, read.request.read_id, current.call_id))
                self.assertEqual((delivery["path"], delivery["line_range"]), (source.path, [start, end]))
                self.assertEqual((delivery["sha256"], delivery["selected_sha256"], delivery["selected_utf8_bytes"]),
                                 (hashlib.sha256(source.content).hexdigest(), hashlib.sha256(selected).hexdigest(),
                                  len(selected)))

            entry = HistoryEntry(
                record_id="a" * 32, sequence=1, started_at=None, agent_id="plot_architect",
                activity="outline_guide", title="Plot recovery", conversation_id=None,
                group_id=None, group_title=None, command_id=None, request_id=current.call_id,
                status="completed", has_exchange=True, recording_complete=True, provider="codex",
            )
            detail = HistoryDetail(entry, None, answer, tuple(
                HistoryEvent(kind, data, ordinal) for ordinal, (kind, data) in enumerate(history)
                if kind != "response_usage"
            ))
            references = detail_payload(detail)["reference_evidence"]
            denied_row, = [row for row in references if row["path"] == pilot_first.path and row["line_range"] == [7, 7]]
            recovered_row, = [row for row in references if row["ordinal"] == deliveries[-1][0]]
            self.assertEqual((denied_row["label"], denied_row["evidence"]), ("도구 반환 · 거부됨", "unverified"))
            self.assertEqual((recovered_row["line_range"], recovered_row["evidence"]), ([8, 8], "model_delivery"))

            # Use the same 10 KiB per-return bound as Plot and exceed the
            # 256 KiB aggregate with a subsequent whole-line request.
            history.clear()
            lines = tuple(bytes([65 + index]) * 9800 + b"\n" for index in range(26))
            snapshot = NativeVirtualSnapshot(pilot_path, b"".join(lines), writer_selected=True)
            return_limit = 10 * 1024
            with NativeReadInvocation.capture_virtual((snapshot,), max_output_utf8_bytes=return_limit) as current:
                current._bind_stream()
                executor = CodexReadExecutor(current, observer=record)
                executor.bind_thread(_CODEX_THREAD)
                approved_source, = current.approved_sources
                reads = []
                for index, read_id in enumerate(current.read_ids[:len(lines)], start=1):
                    request = NativeReadRequest(read_id, approved_source.source_id, ArtifactLineRange(index, index))
                    rpc = self._codex_read_rpc(executor, request)
                    rpc["metadata"]["toolCallId"] = f"aggregate-execution-{index}"
                    rpc["processId"] = f"aggregate-process-{index}"
                    _, read = executor._dispatch("process/start", rpc, initializing=False)
                    self.assertIsNotNone(read)
                    reads.append(read)
                accepted, denied = reads[:-1], reads[-1]
                frame_lengths = [len(read.stdout.encode()) for read in accepted]
                for read, frame_bytes, line in zip(accepted, frame_lengths, lines[:-1], strict=True):
                    self.assertIsNone(read.error_code)
                    self.assertLessEqual(frame_bytes, return_limit)
                    self.assertEqual(read.stdout.split("\n", 1)[1].encode(), line)
                remaining = MAX_REFERENCE_TOTAL_BYTES - sum(frame_lengths)
                self.assertLess(0, remaining)
                self.assertLess(remaining, len(lines[-1]))
                self.assertEqual(denied.error_code, "aggregate_byte_limit")

                def page_input(read):
                    options = {"cmd": read.request.command, "max_output_tokens": 12000}
                    return f"text(await tools.exec_command({json.dumps(options)}));"

                calls = {f"aggregate-read-{index}": read for index, read in enumerate(accepted, start=1)}
                earlier_exchanges = tuple(
                    event
                    for index, (call_id, read) in enumerate(calls.items(), start=1)
                    for event in tool_exchange(
                        executor, (read,), call_id, f"aggregate-delivered-{index}", page_input(read),
                    )
                )

                def observe_aggregate(kind, data):
                    record(kind, data)
                    if kind == "tool_call":
                        read = denied if data["call_id"] == "model-call" else calls[data["call_id"]]
                        executor._observe_tool_return(read, "process/output")

                await self._read_advisory_stdio(
                    current, executor, denied, model_output=None, model_frames=outputs((denied,)),
                    after_ack=earlier_exchanges, tool_input=page_input(denied),
                    response_id="aggregate-denied", observer=observe_aggregate,
                    response_schema=schema, final_answer={**answer, "message": "The first 25 lines were available."},
                    prompt_text=_prompt("Read each approved line separately and report any blocked return.", current),
                )
                current._record_native_outcome(success=True)

            failure, = [data for kind, data in history if kind == "tool_return" and data["status"] == "denied"]
            self.assertEqual((failure["error"]["code"], failure["requested_range"]), ("aggregate_byte_limit", [26, 26]))
            error_output, = [data for kind, data in history if kind == "tool_result" and data["call_id"] == "model-call"]
            returned_error = json.loads(error_output["output"][0]["text"])["output"]
            self.assertEqual(returned_error, denied.stdout)
            header = json.loads(returned_error)
            self.assertEqual((header["status"], header["error_code"], header["requested_range"]),
                             ("error", "aggregate_byte_limit", [26, 26]))
            self.assertNotIn(lines[-1].decode().rstrip(), json.dumps(history))
            witnessed = [data for kind, data in history if kind == "source_read"]
            deliveries = [data for kind, data in history if kind == "source_delivery"]
            self.assertEqual([item["read_id"] for item in witnessed], [read.request.read_id for read in accepted])
            self.assertLess(history.index(("source_delivery", deliveries[-1])), history.index(("tool_return", failure)))
            for index, (delivery, receipt, read, line) in enumerate(
                zip(deliveries, current.receipts, accepted, lines[:-1], strict=True), start=1,
            ):
                self.assertEqual((delivery["read_id"], receipt.read_id),
                                 (read.request.read_id, read.request.read_id))
                self.assertEqual((delivery["line_range"], delivery["selected_utf8_bytes"], delivery["selected_sha256"]),
                                 ([index, index], len(line), hashlib.sha256(line).hexdigest()))
                self.assertEqual(delivery["response_id"], f"aggregate-delivered-{index}")
        asyncio.run(indexed_wrapper_delivery())

        originator_override = "CODEX_INTERNAL_ORIGINATOR_OVERRIDE"
        inherited_environment = {originator_override: "fixture-originator", "CODEX_HOME": "/fixture/codex-home"}

        def assert_launch_environment(launch, parent_environment):
            expected = parent_environment.copy()
            del expected[originator_override]
            self.assertTrue(launch.await_args.kwargs["env"] == expected, "Unexpected Codex child environment")
            self.assertTrue(os.environ == parent_environment, "Codex launch changed the parent environment")

        async def virtual_thread_scope():
            from tempfile import TemporaryDirectory
            from story_writing_agents.advisory_native_read import _codex_app_server as native_server
            transport = mock.Mock(get_returncode=mock.Mock(return_value=None), _wait=mock.AsyncMock(return_value=0))
            connection = mock.Mock(
                open=mock.AsyncMock(return_value=_CODEX_THREAD), rebind=mock.AsyncMock(),
                turn=mock.AsyncMock(return_value={"message": "Consider a motivation."}),
            )
            listener = mock.MagicMock()
            listener.__aenter__.return_value = ("http://fixture", "fixture-token")
            host = native_server.CodexNativeAdviceThread(virtual_sources_only=True)
            args = {"executable": Path("/fixture/codex"), "model": None, "user_request": "Check motivation",
                    "instructions": "Use authorized sources.", "output_schema": {"type": "object"},
                    "timeout_seconds": 30}
            with (
                mock.patch.dict(os.environ, inherited_environment),
                mock.patch.object(native_server, "_validate_launch", return_value=args["executable"]),
                mock.patch.object(native_server, "TemporaryDirectory", side_effect=lambda **_: TemporaryDirectory()),
                mock.patch.object(asyncio.get_running_loop(), "subprocess_exec",
                                  new=mock.AsyncMock(return_value=(transport, mock.Mock()))) as launch,
                mock.patch.object(native_server, "_AppServer", return_value=connection),
                mock.patch.object(CodexReadExecutor, "listen", return_value=listener),
            ):
                parent_environment = os.environ.copy()
                try:
                    for content in (old_draft, new_draft):
                        current = NativeReadInvocation.capture_virtual(
                            (NativeVirtualSnapshot("outline/draft", content, 2, 2),), max_output_utf8_bytes=1024,
                        )
                        result = await host.run(current, **args)
                        self.assertEqual(result.receipts, ())
                        prompt = connection.turn.await_args.args[1]
                        self.assertNotIn("motivation.", prompt)
                        self.assertIn(hashlib.sha256(content).hexdigest(), prompt)
                    launch.assert_awaited_once()
                    assert_launch_environment(launch, parent_environment)
                    connection.open.assert_awaited_once()
                    connection.rebind.assert_awaited_once()
                    self.assertEqual([call.kwargs["reused_thread"] for call in connection.turn.await_args_list], [False, True])
                    wrong = NativeReadInvocation.capture(
                        self.repository, approved, max_output_utf8_bytes=1024, unique_ids=True,
                    )
                    with self.assertRaisesRegex(ValueError, "source policy"):
                        await host.run(wrong, **args)
                    self.assertFalse(host.is_open)
                    self.assertEqual(connection.turn.await_count, 2)
                    from story_writing_agents.advisory_native_read.codex import CodexAdvisoryProvider
                    from story_writing_agents.advisory_native_read._wire import decode_evidence_line

                    adapter = CodexAdvisoryProvider()
                    for raw in (b'{"message":"\\ud800"}\n', b'{"number":1e400}\n'):
                        before_launches = launch.await_count
                        poisoned = adapter.open_thread(virtual_sources_only=True)
                        current = NativeReadInvocation.capture_virtual((
                            NativeVirtualSnapshot("outline/draft", new_draft, 2, 2),
                        ), max_output_utf8_bytes=1024)
                        connection.turn.side_effect = lambda *_args, **_kwargs: decode_evidence_line(raw, 4096)
                        with self.assertRaises(ValueError):
                            await poisoned.run(current, **args)
                        self.assertFalse(poisoned.is_open)
                        self.assertEqual(current.receipts, ())
                        self.assertEqual(launch.await_count, before_launches + 1)
                        connection.turn.side_effect = None
                        recovered = adapter.open_thread(virtual_sources_only=True)
                        try:
                            current = NativeReadInvocation.capture_virtual((
                                NativeVirtualSnapshot("outline/draft", new_draft, 2, 2),
                            ), max_output_utf8_bytes=1024)
                            result = await recovered.run(current, **args)
                            self.assertEqual(result.response, {"message": "Consider a motivation."})
                            self.assertEqual(launch.await_count, before_launches + 2)
                            self.assertIsNot(recovered, poisoned)
                        finally:
                            await recovered.aclose()
                finally:
                    await host.aclose()

        asyncio.run(virtual_thread_scope())

        async def whole_review_stream():
            from story_writing_agents.advisory_native_read import _codex_app_server as native_server

            correlation = {"threadId": _CODEX_THREAD, "turnId": _CODEX_TURN}
            answer = {"message": "가" * (native_server._MAX_EVENTS + 24)}
            raw = json.dumps(answer, ensure_ascii=False)
            chunks = [{"method": "item/agentMessage/delta", "params": {
                **correlation, "itemId": "review-answer", "delta": part,
            }} for part in raw]
            replies = [
                {"id": 1, "result": {"turn": {"id": _CODEX_TURN}}}, *chunks,
                {"method": "item/completed", "params": {**correlation, "item": {
                    "type": "agentMessage", "id": "review-answer", "text": raw,
                }}},
                {"method": "turn/completed", "params": {
                    **correlation, "turn": {"id": _CODEX_TURN, "status": "completed"},
                }},
            ]
            for whole_review, reject_schema in ((False, False), (True, False), (True, True)):
                events = []
                process = mock.Mock()
                process.stdin.drain = mock.AsyncMock()
                process.stdin.is_closing.return_value = False
                incoming = [replies[0], *replies[-2:]] if reject_schema else replies
                process.stdout.readline = mock.AsyncMock(side_effect=[
                    json.dumps(event).encode() + b"\n" for event in incoming
                ])
                invocation = NativeReadInvocation.capture_virtual(
                    (NativeVirtualSnapshot("outline/draft", new_draft, 2, 2),), max_output_utf8_bytes=1024,
                )
                with invocation, native_server._review_observation(
                    invocation, lambda kind, data: events.append((kind, data)), whole_review,
                ) as observer:
                    invocation._bind_stream()
                    executor = CodexReadExecutor(invocation, observer=observer)
                    executor.bind_thread(_CODEX_THREAD)
                    server = _AppServer(process)
                    schema = {"type": "object"}
                    if reject_schema:
                        schema.update(properties={"message": {"type": "integer"}}, required=["message"], additionalProperties=False)
                    call = server.turn(_CODEX_THREAD, "Review.", schema, invocation, executor,
                                       observer=observer, whole_review=whole_review)
                    if reject_schema:
                        with self.assertRaises(native_server.CodexNativeReviewSchemaError) as rejected:
                            await call
                        self.assertEqual(rejected.exception.candidate, answer)
                        self.assertEqual(events[-1][1]["stage"], "response_validation")
                        continue
                    if not whole_review:
                        with self.assertRaisesRegex(RuntimeError, "event limit exceeded"):
                            await call
                        continue
                    self.assertEqual(await call, answer)
                    server.reset_event_budget()
                    self.assertEqual((server._received_events, server._received_review_deltas), (0, 0))
                deltas = [content for kind, content in events if kind == "agent_message_delta"]
                self.assertLess(len(deltas), 16)
                self.assertEqual("".join(item["text"] for item in deltas), raw)
                self.assertTrue(all(item["item_id"] == "review-answer" and item["partial"] for item in deltas))
                self.assertEqual(events[-1], ("outcome", {"status": "completed", "stage": "turn"}))

            foreign = {"method": "item/agentMessage/delta", "params": {
                **correlation, "turnId": "foreign", "itemId": "review-answer", "delta": "x",
            }}
            server.reset_event_budget()
            process.stdout.readline = mock.AsyncMock(return_value=json.dumps(foreign).encode() + b"\n")
            with mock.patch.object(native_server, "_MAX_EVENTS", 2):
                for _ in range(2):
                    await server._receive(thread_id=_CODEX_THREAD, turn_id=_CODEX_TURN, whole_review=True)
                with self.assertRaisesRegex(RuntimeError, "event limit exceeded"):
                    await server._receive(thread_id=_CODEX_THREAD, turn_id=_CODEX_TURN, whole_review=True)

        asyncio.run(whole_review_stream())

        async def strict_raw_responses():
            from story_writing_agents.advisory_native_read._wire import decode_evidence_line
            from story_writing_agents.writing_outline._assembly import source_units
            from story_writing_agents.writing_outline._plot import edit_request

            units = source_units("# 전체 개요\n\n- 기본 조합: 에세이\n\n## 경험 또는 관찰\n\n관찰입니다.\n", sentences=False)
            source_id = next(unit.id for unit in units if unit.kind != "heading")
            edit_schema = edit_request(units, "관찰을 다듬어 주세요.").output_schema
            edit_cases = []
            for replacement in ("", "한글 🙂\n原文。", "앞\x00뒤"):
                reply = {"message": "원문을 확인합니다.", "edit": {"source_id": source_id, "replacement": replacement}}
                edit_cases.append((json.dumps(reply).encode(), reply))

            from story_writing_agents.advisory_native_read._codex_witness import _exec_output_text

            for malformed in ('{"output":"\\ud800"}', '{"duration":1e400}', '{"output":1,"output":2}'):
                with self.assertRaises(ValueError):
                    _exec_output_text(malformed)
            for incomplete in ('not JSON', '{"output":', '{"output":"clipped'):
                self.assertIsNone(_exec_output_text(incomplete))

            positive = (
                (b'{"value":"\\ud83d\\ude42","number":1e3}', {"value": "🙂", "number": 1000.0}),
                ('{"value":"한글\u00a0문장\\n둘째 줄","number":-2.5e-3}'.encode(),
                 {"value": "한글\u00a0문장\n둘째 줄", "number": -0.0025}),
            )
            negative = (
                b'{"value":"\\ud800"}', b'{"value":"\\udfff"}',
                b'{"nested":[{"\\ud800":"value"}]}',
                b'{"nested":[{"value":"\\udfff"}]}',
                b'{"number":1e400}', b'{"nested":[-1e400]}',
                b'{"number":NaN}', b'{"number":Infinity}', b'{"number":-Infinity}',
                b'{"value":1,"value":2}', b'{"value":',
            )
            for raw, expected in positive:
                self.assertEqual(decode_evidence_line(raw + b"\n", 4096), expected)
            for raw in (*negative, b'{"value":"\xff"}'):
                with self.assertRaises(ValueError):
                    decode_evidence_line(raw + b"\n", 4096)

            # Exercise both strict parsing points independently: unused RPC
            # envelope fields and the JSON text of the correlated final answer.
            for inner in (False, True):
                for raw, expected in (*positive, *edit_cases, *((raw, None) for raw in negative)):
                    process = mock.Mock()
                    process.stdin.drain = mock.AsyncMock()
                    process.stdin.is_closing.return_value = False
                    acknowledgement = {"id": 1, "result": {"turn": {"id": _CODEX_TURN}}}
                    if inner:
                        incoming = self._codex_final_answer_frames(raw.decode())
                    else:
                        incoming = [json.dumps(acknowledgement).encode()[:-1] + b',"untrusted":' + raw + b'}\n']
                    process.stdout.readline = mock.AsyncMock(side_effect=incoming)
                    invocation = NativeReadInvocation.capture_virtual((
                        NativeVirtualSnapshot("outline/draft", b"Private draft.\n"),
                    ), max_output_utf8_bytes=1024)
                    events = []
                    with invocation:
                        invocation._bind_stream()
                        executor = CodexReadExecutor(invocation)
                        executor.bind_thread(_CODEX_THREAD)
                        server = _AppServer(process)
                        if not inner and expected is not None:
                            observed = await server._receive()
                            self.assertEqual(observed["untrusted"], expected)
                            continue
                        schema = edit_schema if expected is not None and "edit" in expected else {"type": "object"}
                        invalid_edit = schema is edit_schema and "\x00" in expected["edit"]["replacement"]
                        call = server.turn(_CODEX_THREAD, "Strict raw result.", schema,
                                           invocation, executor, observer=lambda kind, data: events.append((kind, data)))
                        if expected is None or invalid_edit:
                            with self.assertRaises(RuntimeError if invalid_edit else ValueError):
                                await call
                            self.assertEqual(events[-1][0], "outcome")
                            self.assertEqual(events[-1][1]["status"], "failed")
                            self.assertEqual(events[-1][1]["stage"], "response_validation" if invalid_edit
                                             else "response" if inner else "submit")
                            with self.assertRaises(RuntimeError):
                                invocation.receipts
                        else:
                            self.assertEqual(await call, expected)
                        sent = json.loads(process.stdin.write.call_args.args[0])
                        self.assertEqual(sent["params"]["outputSchema"], schema)

        async def exact_response_usage():
            from story_writing_agents.advisory_native_read._codex_witness import _CodexResponseUsage
            incomplete = _CodexResponseUsage()
            incomplete.tool()
            incomplete.tool()
            incomplete.complete({"inputTokens": 50, "outputTokens": 4})
            incomplete.answer()
            incomplete.complete({"inputTokens": 100, "outputTokens": 7})
            self.assertEqual(incomplete.counters(), (None, None))
            final_frames = [json.loads(frame) for frame in self._codex_final_answer_frames('{"message":"Done"}')]
            exact = {"threadId": _CODEX_THREAD, "turnId": _CODEX_TURN, "responseId": "final-response",
                     "usage": {"inputTokens": 120, "outputTokens": 20, "cachedInputTokens": 100}}
            totals = {"method": "thread/tokenUsage/updated", "params": {
                "threadId": _CODEX_THREAD, "turnId": _CODEX_TURN,
                "tokenUsage": {"total": {"inputTokens": 9500, "outputTokens": 1800}},
            }}
            for completion, repeated_answer, expected in (
                (exact, False, [(120, 20)]),
                (exact, True, []),
                ({**exact, "usage": {"inputTokens": True, "outputTokens": 0}}, False, [(None, 0)]),
                ({**exact, "turnId": "foreign-turn"}, False, []),
            ):
                process = mock.Mock()
                process.stdin.drain = mock.AsyncMock()
                native = {"method": "rawResponse/completed", "params": completion}
                final_answer = final_frames[-2]
                repeats = (final_answer,) if repeated_answer else ()
                frames = ((native, *final_frames[:-1], totals, final_frames[-1]) if completion["turnId"] != _CODEX_TURN
                          else (*final_frames[:-1], *repeats, totals, native, final_frames[-1]))
                process.stdout.readline = mock.AsyncMock(
                    side_effect=[json.dumps(frame).encode() + b"\n" for frame in frames],
                )
                observed = []
                with NativeReadInvocation.capture_virtual((
                    NativeVirtualSnapshot("outline/draft", b"Private draft.\n"),
                ), max_output_utf8_bytes=1024) as invocation:
                    invocation._bind_stream()
                    executor = CodexReadExecutor(invocation)
                    executor.bind_thread(_CODEX_THREAD)
                    response = await _AppServer(process).turn(
                        _CODEX_THREAD, "Current response.", {"type": "object"}, invocation, executor,
                        observer=lambda kind, data: observed.append((kind, data)),
                    )
                    self.assertEqual(response, {"message": "Done"})
                    usage = [data for kind, data in observed if kind == "response_usage"
                             and (data.get("input_tokens") is not None or data.get("output_tokens") is not None)]
                    self.assertEqual([(data["input_tokens"], data["output_tokens"]) for data in usage], expected)
                    for data in usage:
                        self.assertEqual((data["provider"], data["call_id"], data["thread_id"], data["turn_id"]),
                                         ("codex", invocation.call_id, _CODEX_THREAD, _CODEX_TURN))

        asyncio.run(strict_raw_responses())
        asyncio.run(exact_response_usage())
        asyncio.run(self._exercise_codex_advice_schema())

        async def submission_boundaries():
            from story_writing_agents.structured_output_validation import diagnose_value
            from story_writing_agents.writing_advice import AdvicePurpose, _response_schema

            cases = (
                ("before", RuntimeError, []),
                ("write", OSError, ["turn_submit_attempt"]),
                ("closing before write", OSError, ["turn_submit_attempt"]),
                ("fatal during write", OSError, ["turn_submit_attempt"]),
                ("drain", OSError, ["turn_submit_attempt", "prompt"]),
                ("rpc error", RuntimeError, ["turn_submit_attempt", "prompt"]),
                ("native error", RuntimeError, ["turn_submit_attempt", "prompt", "turn_started"]),
                ("provider failed", RuntimeError, ["turn_submit_attempt", "prompt", "turn_started", "raw_response"]),
                ("provider interrupted", RuntimeError, ["turn_submit_attempt", "prompt", "turn_started"]),
                ("accepted", ValueError, ["turn_submit_attempt", "prompt", "turn_started", "agent_message_delta"]),
            )
            for failure, error, expected_kinds in cases:
                with NativeReadInvocation.capture(self.repository, approved, max_output_utf8_bytes=1024) as current:
                    current._bind_stream()
                    schema = _response_schema(AdvicePurpose.SPECIALIST_REVIEW, current.read_ids)
                    provisional = {"response_text": "Review candidate", "cited_read_ids": [current.read_ids[0]]}
                    raw = json.dumps(provisional)
                    executor = CodexReadExecutor(current)
                    executor.bind_thread(_CODEX_THREAD)
                    process = mock.Mock()
                    process.stdin.drain = mock.AsyncMock()
                    process.stdin.is_closing.return_value = False
                    ack = {"id": 1, "result": {"turn": {"id": _CODEX_TURN}}}
                    correlation = {"threadId": _CODEX_THREAD, "turnId": _CODEX_TURN}
                    if failure == "rpc error":
                        replies = [{"id": 1, "error": {"code": -32001, "message": "opaque fixture credential"}}]
                    elif failure == "native error":
                        replies = [ack, {"method": "error", "params": {**correlation, "message": "opaque fixture credential"}}]
                    elif failure.startswith("provider "):
                        replies = [ack, {"method": "turn/completed", "params": {
                            **correlation, "turn": {"id": _CODEX_TURN, "status": failure.split()[1]},
                        }}]
                        if failure == "provider failed":
                            replies.insert(1, {"method": "item/completed", "params": {
                                **correlation, "item": {"type": "agentMessage", "id": "agent-item", "text": raw},
                            }})
                    else:
                        replies = [ack,
                            {"method": "item/agentMessage/delta", "params": {"threadId": _CODEX_THREAD,
                                "turnId": "foreign-turn", "itemId": "agent-item", "delta": "Foreign fragment"}},
                            {"method": "item/agentMessage/delta", "params": {**correlation,
                                "itemId": "agent-item", "delta": "Observed fragment"}},
                        ]
                    process.stdout.readline = mock.AsyncMock(side_effect=[
                        json.dumps(event).encode() + b"\n" for event in replies
                    ] + [b""])
                    on_submit = mock.Mock()
                    if failure == "before":
                        on_submit.side_effect = RuntimeError("Fixture pre-send guard")
                    elif failure == "write":
                        process.stdin.write.side_effect = OSError("Fixture write failed")
                    elif failure == "drain":
                        process.stdin.drain.side_effect = OSError("Fixture drain failed")
                    elif failure in ("closing before write", "fatal during write"):
                        process.stdin.is_closing.side_effect = [failure == "closing before write", True]
                        process.stdin.drain.side_effect = OSError("Fixture transport closing")
                    events = []
                    from story_writing_agents.writing_request_progress import RequestProgress
                    progress = RequestProgress()
                    with progress.observe(), self.assertRaises(error):
                        await _AppServer(process).turn(
                            _CODEX_THREAD, "Submitted question", schema, current, executor,
                            on_submit=on_submit, observer=lambda kind, data: events.append((kind, data)),
                        )
                    self.assertEqual([kind for kind, _ in events if kind != "outcome"], expected_kinds, failure)
                    self.assertEqual(progress.accepted, "turn_started" in expected_kinds, failure)
                    self.assertEqual(process.stdin.write.call_count, int(failure != "before"))
                    self.assertEqual([data["text"] for kind, data in events if kind == "prompt"],
                                     ["Submitted question"] if "prompt" in expected_kinds else [])
                    if failure == "accepted":
                        self.assertEqual([data for kind, data in events if kind == "agent_message_delta"], [
                            {"item_id": "agent-item", "text": "Observed fragment", "partial": True},
                        ])
                        self.assertNotIn("raw_response", [kind for kind, _ in events])
                    provider_outcomes = [data for kind, data in events if kind == "outcome" and data["stage"].startswith("provider_")]
                    if failure.startswith("provider "):
                        self.assertEqual(provider_outcomes, [{"status": failure.split()[1], "stage": "provider_turn", "turn_id": _CODEX_TURN}])
                        if failure == "provider failed":
                            sent = json.loads(process.stdin.write.call_args.args[0])
                            self.assertEqual(diagnose_value(provisional, sent["params"]["outputSchema"]), ())
                            self.assertEqual([data["text"] for kind, data in events if kind == "raw_response"], [raw])
                            self.assertEqual(events[-1], ("outcome", {
                                "status": "failed", "stage": "receive", "error": "RuntimeError",
                            }))
                            with self.assertRaises(RuntimeError):
                                current.receipts
                    elif failure == "rpc error":
                        self.assertEqual(provider_outcomes, [{"status": "failed", "stage": "provider_rpc", "method": "turn/start", "code": -32001}])
                    elif failure == "native error":
                        self.assertEqual(provider_outcomes, [{"status": "failed", "stage": "provider_notification", "turn_id": _CODEX_TURN}])
                    self.assertNotIn("opaque fixture credential", json.dumps(events))
        asyncio.run(submission_boundaries())

        async def previous_output_is_not_a_current_result():
            from story_writing_agents.writing_advice import AdvicePurpose, _response_schema

            previous = {"response_text": "Complete the missing heading."}
            old_frames = self._codex_final_answer_frames(json.dumps(previous))
            new_turn = "same-question-next-turn"
            new_ack = {"id": 2, "result": {"turn": {"id": new_turn}}}
            new_end = {"method": "turn/completed", "params": {
                "threadId": _CODEX_THREAD, "turn": {"id": new_turn, "status": "completed"},
            }}
            process = mock.Mock()
            process.stdin.drain = mock.AsyncMock()
            process.stdin.is_closing.return_value = False
            process.stdout.readline = mock.AsyncMock(side_effect=[
                *old_frames, json.dumps(new_ack).encode() + b"\n", old_frames[1], json.dumps(new_end).encode() + b"\n",
            ])
            server = _AppServer(process)
            prompt = "Which heading is missing?"
            observations = []
            previous_call_id = None
            for replay in (False, True):
                with NativeReadInvocation.capture(
                    self.repository, (), max_output_utf8_bytes=1024, unique_ids=True,
                ) as current:
                    current._bind_stream()
                    executor = CodexReadExecutor(current)
                    executor.bind_thread(_CODEX_THREAD)
                    schema = _response_schema(AdvicePurpose.WORKFLOW_ADVICE, current.read_ids)
                    call = server.turn(_CODEX_THREAD, prompt, schema, current, executor, reused_thread=replay,
                                       observer=lambda kind, data: observations.append((kind, data)))
                    if replay:
                        self.assertNotEqual(current.call_id, previous_call_id)
                        with self.assertRaisesRegex(RuntimeError, "invalid turn binding"):
                            await call
                    else:
                        self.assertEqual(await call, previous)
                        previous_call_id = current.call_id
                        observations.clear()
                self.assertEqual(current.receipts, ())
            sent = [json.loads(call.args[0])["params"] for call in process.stdin.write.call_args_list]
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0], sent[1])
            self.assertIn(("turn_started", {"thread_id": _CODEX_THREAD, "turn_id": new_turn}), observations)
            self.assertNotIn("raw_response", [kind for kind, _ in observations])
            self.assertEqual(observations[-1], ("outcome", {
                "status": "failed", "stage": "receive", "error": "RuntimeError",
            }))
        asyncio.run(previous_output_is_not_a_current_result())

        async def deadline_boundaries():
            from tempfile import TemporaryDirectory
            from story_writing_agents.advisory_native_read import _codex_app_server as native
            from story_writing_agents.errors import AdvisoryResponseTimeout
            from story_writing_agents.advisory_native_read.codex import CodexAdvisoryProvider

            real_timeout = asyncio.timeout
            deadlines = []
            shutdown_deadlines = []

            def deadline(seconds):
                self.assertIn(seconds, (300, 3))
                timer = real_timeout(seconds)
                (deadlines if seconds == 300 else shutdown_deadlines).append(timer)
                return timer

            async def run(failure, continued):
                async def turn(*_args, **_kwargs):
                    if failure in ("deadline", "late", "deadline cleanup"):
                        deadlines[-1].reschedule(asyncio.get_running_loop().time())
                        try:
                            await asyncio.sleep(0)
                        except asyncio.CancelledError:
                            if failure != "late":
                                raise
                    if failure in ("cancel", "cancel cleanup"):
                        asyncio.current_task().cancel()
                        await asyncio.sleep(0)
                    if failure == "provider":
                        raise TimeoutError("Fixture provider timeout")
                    if failure == "shutdown" or (continued and failure == "cleanup"):
                        deadlines[-1].reschedule(asyncio.get_running_loop().time())
                    return {"message": "Completed"}

                async def close_listener(*_args):
                    if continued and failure in ("cleanup", "deadline cleanup", "cancel cleanup"):
                        await asyncio.sleep(0)
                        raise TimeoutError("Fixture cleanup timeout")

                async def wait_for_shutdown():
                    if failure == "shutdown":
                        await asyncio.sleep(0)
                        raise TimeoutError("Fixture shutdown timeout")
                    return 0

                process = mock.Mock(wait=mock.AsyncMock(side_effect=wait_for_shutdown))
                connection = mock.Mock(open=mock.AsyncMock(return_value=_CODEX_THREAD),
                                       turn=turn, close_input=mock.AsyncMock())
                # Both source policies cross the real port implementation; only
                # process/RPC resources below the native implementation are faked.
                virtual = failure == "late"
                adapter = CodexAdvisoryProvider()
                retained = adapter.open_thread(virtual_sources_only=virtual)
                thread = retained._thread
                invocation = (NativeReadInvocation.capture_virtual((
                    NativeVirtualSnapshot("outline/draft", b"Private outline.\n", 1, 1),
                ), max_output_utf8_bytes=1024) if virtual else
                    NativeReadInvocation.capture(self.repository, approved,
                        max_output_utf8_bytes=1024, unique_ids=continued))
                listener = mock.MagicMock()
                listener.__aenter__.return_value = ("http://fixture", "fixture-token")
                listener.__aexit__.side_effect = close_listener
                with (
                    mock.patch.dict(os.environ, inherited_environment),
                    mock.patch.object(native, "_validate_launch", return_value=Path("/fixture/codex")),
                    mock.patch.object(native, "TemporaryDirectory", side_effect=lambda **_: TemporaryDirectory()),
                    mock.patch.object(CodexReadExecutor, "listen", return_value=listener),
                    mock.patch.object(asyncio, "create_subprocess_exec",
                                      new=mock.AsyncMock(return_value=process)) as launch,
                    mock.patch.object(native, "_AppServer", return_value=connection),
                    mock.patch.object(thread, "_open_turn", return_value=(connection, _CODEX_THREAD)),
                    mock.patch.object(thread, "_require_open"),
                    mock.patch.object(native, "stop_process", new=mock.AsyncMock(
                        side_effect=TimeoutError("Fixture cleanup timeout") if failure in ("cleanup", "deadline cleanup", "cancel cleanup") else None)) as stop,
                    mock.patch.object(asyncio, "timeout", side_effect=deadline),
                ):
                    parent_environment = os.environ.copy()
                    entry = retained.run if continued else adapter.run_once
                    try:
                        return await entry(invocation, executable=Path("/fixture/codex"), model=None,
                            user_request="Deadline probe", instructions="Respond.",
                            output_schema={"type": "object"}, timeout_seconds=300)
                    finally:
                        listener.__aexit__.assert_awaited_once()
                        if not continued:
                            launch.assert_awaited_once()
                            assert_launch_environment(launch, parent_environment)
                            stop.assert_awaited_once_with(process)

            for continued in (False, True):
                for failure in ("deadline", "late"):
                    with self.assertRaises(AdvisoryResponseTimeout) as expired:
                        await run(failure, continued)
                    self.assertEqual(expired.exception.timeout_seconds, 300)
                    self.assertEqual(str(expired.exception), "Agent response timed out after 300 seconds.")
                    self.assertTrue(deadlines[-1].expired())
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.create_task(run("cancel", continued))
                self.assertFalse(deadlines[-1].expired())
                with self.assertRaisesRegex(TimeoutError, "Fixture provider timeout") as failed:
                    await run("provider", continued)
                self.assertIs(type(failed.exception), TimeoutError)
                self.assertFalse(deadlines[-1].expired())
            for continued in (False, True):
                cleanup_owner = "executor" if continued else "process"
                cleanup_note = f"Codex advisory {cleanup_owner} cleanup failed: TimeoutError"
                with self.assertRaisesRegex(TimeoutError, "Fixture cleanup timeout") as cleanup:
                    await run("cleanup", continued)
                self.assertIs(type(cleanup.exception), TimeoutError)
                self.assertFalse(deadlines[-1].expired())
                with self.assertRaises(AdvisoryResponseTimeout) as expired:
                    await run("deadline cleanup", continued)
                self.assertEqual(expired.exception.timeout_seconds, 300)
                self.assertTrue(deadlines[-1].expired())
                self.assertIn(cleanup_note, expired.exception.__notes__)
                with self.assertRaises(asyncio.CancelledError) as cancelled:
                    await asyncio.create_task(run("cancel cleanup", continued))
                self.assertFalse(deadlines[-1].expired())
                self.assertIn(cleanup_note, cancelled.exception.__notes__)
            shutdown_count = len(shutdown_deadlines)
            with self.assertRaisesRegex(TimeoutError, "Fixture shutdown timeout") as shutdown:
                await run("shutdown", False)
            self.assertIs(type(shutdown.exception), TimeoutError)
            self.assertFalse(deadlines[-1].expired())
            self.assertEqual(len(shutdown_deadlines), shutdown_count + 1)

        asyncio.run(deadline_boundaries())

        empty_document = self.root / _CORE_PATH
        empty_document.write_bytes(b"")
        empty_approval = (ArtifactReference(_CORE_PATH),)
        empty_request = NativeReadRequest("r01", "s01")
        with NativeReadInvocation.capture(
            self.repository, empty_approval, max_output_utf8_bytes=1024,
        ) as empty_native:
            empty_native._bind_stream()
            executor = CodexReadExecutor(empty_native)
            executor.bind_thread(_CODEX_THREAD)
            denied = self._codex_read_rpc(executor, NativeReadRequest("r02", "s01", ArtifactLineRange(1, 1)))
            denied["metadata"]["toolCallId"] = "denied-empty-line"
            self.assertEqual(executor._dispatch("process/start", denied, initializing=False), (None, None))
            self.assertIsNone(executor.admitted_read("denied-empty-line"))

            _, read = executor._dispatch("process/start", self._codex_read_rpc(executor, empty_request), initializing=False)
            assert read is not None
            self.assertEqual(read.stdout.partition("\n")[2], "NO CONTENT\n")
            asyncio.run(self._read_advisory_stdio(empty_native, executor, read, model_output=read.stdout))
            empty_native._record_native_outcome(success=True)
        empty_sha = hashlib.sha256(b"").hexdigest()
        expected_empty_receipt = NativeReadReceipt(
            empty_native.call_id, "r01", _CORE_PATH, line_range=None, whole=True,
            source_sha256=empty_sha, selected_sha256=empty_sha, selected_utf8_bytes=0,
            execution_id=_CODEX_EXECUTION,
        )
        self.assertEqual(empty_native.receipts, (expected_empty_receipt,))
        self.assertEqual(empty_document.read_bytes(), b"")
        with NativeReadInvocation.capture(
            self.repository, empty_approval, max_output_utf8_bytes=len(read.stdout.encode("utf-8")) - 1,
        ) as limited_native:
            with self.assertRaisesRegex(ValueError, "native read exceeds its output limit"):
                limited_native.serve(empty_request)

        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult
        from story_writing_agents.writing_advice import (
            AdviceProviderBinding,
            AdviceSourceFailure,
            AdviceStale,
            AdviceUnavailable,
            WritingAdviceService,
        )
        from story_writing_agents.writing_commands import AskSpecialist, ReviewDocument

        core = "core_documents/narrative_rules.md"
        core_body = b"Private pacing fixture\n"
        (self.root / core).write_bytes(core_body)
        target = ArtifactReference(_MANUSCRIPT_PATH, selected_range)
        review = ReviewDocument(
            EXECUTION_SPECIALIST, target, hashlib.sha256(self.manuscript_bytes).hexdigest(),
            (ArtifactReference(_MANUSCRIPT_PATH),),
        )
        bindings = {
            EXECUTION_SPECIALIST: AdviceProviderBinding("codex", Path("/fixture/codex"), model="gpt-example", effort="medium"),
        }
        service = WritingAdviceService(self.repository, bindings=bindings)
        observed_reads = ()

        async def deliver(invocation, *, user_request, **options):
            nonlocal observed_reads
            self.assertNotIn("Private pacing fixture", user_request)
            self.assertNotIn("gamma", user_request)
            self.assertEqual((options["model"], options["effort"]), ("gpt-example", "medium"))
            scopes = (target, ArtifactReference(core))
            self.assertEqual(tuple(proof.source.reference for proof in invocation.source_proofs), scopes)
            self.assertEqual(set(options["output_schema"]["required"]), {"response_text", "cited_read_ids"})
            observed_reads = tuple(
                NativeReadReceipt(
                    invocation.call_id, "r01" if proof.source.reference == target else "r02",
                    proof.source.reference.path, proof.line_range, proof.source.reference != target,
                    proof.source_sha256, hashlib.sha256(expected_bytes).hexdigest(), len(expected_bytes),
                    proof.source.source_id,
                )
                for proof in invocation.source_proofs
            )
            (self.root / _MANUSCRIPT_PATH).write_bytes(b"Saved after the invocation\n")
            return CodexNativeAdviceResult({"response_text": "Consider pacing.", "cited_read_ids": ["r01"]}, observed_reads)

        boundary = "story_writing_agents.advisory_native_read.codex.run_codex_native_advice"
        with mock.patch(boundary, side_effect=deliver) as api:
            answer = asyncio.run(service.advise(review))
            self.assertEqual(answer.read_sources, observed_reads)
            self.assertEqual(answer.cited_sources, observed_reads[:1])
            self.assertTrue(answer.previous_revision)
            with self.assertRaises(AdviceStale):
                asyncio.run(service.advise(review))
            self.assertEqual(api.await_count, 1)
        (self.root / _MANUSCRIPT_PATH).write_bytes(self.manuscript_bytes)
        optional = ArtifactReference("core_documents/character_sheets.md")
        (self.root / optional.path).write_bytes(b"Optional character fixture\n")
        ask = AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing.", (optional,))
        uncited_reply = {"response_text": "Keep the exchange short.", "cited_read_ids": []}
        with mock.patch(boundary, return_value=CodexNativeAdviceResult(uncited_reply, ())):
            for arguments in (ask, review):
                with self.assertRaisesRegex(AdviceSourceFailure, "required saved source range did not reach the provider"):
                    asyncio.run(service.advise(arguments))
        missing_source_reply = {"response_text": "Required source unavailable.", "cited_read_ids": []}
        with mock.patch(boundary, return_value=CodexNativeAdviceResult(missing_source_reply, ())):
            with self.assertRaisesRegex(AdviceSourceFailure, "required saved source range did not reach the provider"):
                asyncio.run(service.advise(ask))

        async def answer_without_citations(invocation, *, user_request, **options):
            self.assertEqual(json.loads(user_request)["purpose"], "specialist_answer")
            proofs = {proof.source.reference.path: proof for proof in invocation.source_proofs}
            self.assertEqual(set(proofs), {core, optional.path})
            self.assertEqual(proofs[optional.path].source.reference, optional)
            proof = proofs[core]
            read_id = invocation.read_ids[0]
            digest = hashlib.sha256(core_body).hexdigest()
            self.assertEqual(proof.source_sha256, digest)
            receipt = NativeReadReceipt(
                invocation.call_id, read_id, core, proof.line_range, True, digest, digest,
                len(core_body), _CODEX_EXECUTION,
            )
            return CodexNativeAdviceResult(uncited_reply, (receipt,))

        with mock.patch(boundary, side_effect=answer_without_citations):
            answer = asyncio.run(service.advise(ask))
            self.assertEqual((answer.response_text, answer.cited_sources), (uncited_reply["response_text"], ()))
            read, = answer.read_sources
            self.assertEqual((read.path, read.selected_utf8_bytes, read.evidence),
                             (core, len(core_body), "model_delivery"))
        disabled = WritingAdviceService(self.repository, bindings={
            EXECUTION_SPECIALIST: AdviceProviderBinding("antigravity"),
        })
        with mock.patch(boundary) as api, self.assertRaises(AdviceUnavailable):
            asyncio.run(disabled.advise(review))
        api.assert_not_called()
        asyncio.run(self._exercise_codex_review_source_failures(core))

    async def _exercise_codex_review_source_failures(self, core: str) -> None:
        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult
        from story_writing_agents.writing_advice import (
            AdviceFailure, AdviceProviderBinding, AdvicePurpose, AdviceSourceFailure, WritingAdviceService,
            _response_schema,
        )
        from story_writing_agents.writing_commands import ReviewDocument

        pilot = "manuscript/part-01/pilot.md"
        marker = "Pilot line five: the bell remains unanswered."
        content = ("\n".join([*(f"Line {line}" for line in range(1, 5)), marker,
                              "Line six", "Line seven", "Line eight", "Line nine"]) + "\n").encode()
        (self.root / pilot).write_bytes(content)
        target = ArtifactReference(pilot, ArtifactLineRange(5, 8))
        required_core = (core, None)
        full_target = (pilot, target.line_range)
        optional = ArtifactReference("core_documents/character_sheets.md")
        read_failure = "required saved source range did not reach the provider"
        review = ReviewDocument(EXECUTION_SPECIALIST, target, hashlib.sha256(content).hexdigest(), (optional,))
        service = WritingAdviceService(self.repository, bindings={
            EXECUTION_SPECIALIST: AdviceProviderBinding("codex", Path("/fixture/codex")),
        })

        async def complete(invocation, ranges, answer, schema, prompt):
            proofs = {proof.source.reference.path: proof for proof in invocation.source_proofs}
            with invocation:
                invocation._bind_stream()
                executor = CodexReadExecutor(invocation)
                executor.bind_thread(_CODEX_THREAD)
                sources = {source.reference.path: source.source_id for source in invocation.approved_sources}
                reads = []
                for index, (path, span) in enumerate(ranges):
                    request = NativeReadRequest(invocation.read_ids[index], sources[path], span)
                    rpc = self._codex_read_rpc(executor, request)
                    rpc["metadata"]["toolCallId"] = f"review-execution-{index}"
                    rpc["processId"] = f"review-process-{index}"
                    _, read = executor._dispatch("process/start", rpc, initializing=False)
                    self.assertIsNotNone(read)
                    self.assertIsNone(read.error_code)
                    reads.append(read)
                extra = ({
                    "type": "commandExecution", "id": read.execution_id, "cwd": executor.cwd,
                    "command": f"/bin/zsh -c '{read.request.command}'", "status": "completed",
                    "exitCode": 0, "aggregatedOutput": read.stdout,
                } for read in reads[1:])
                frames = [{"type": "input_text", "text": json.dumps({
                    "i": index, "status": "fulfilled", "value": {
                        "chunk_id": f"{index:06x}", "wall_time_seconds": 0.01, "exit_code": 0,
                        "original_token_count": 47, "output": read.stdout,
                    },
                })} for index, read in enumerate(reads)]
                await self._read_advisory_stdio(
                    invocation, executor, reads[0], model_output=None, extra_completions=extra,
                    tool_input="; ".join(item.request.command for item in reads),
                    model_frames=frames,
                    final_answer=answer, response_schema=schema, prompt_text=prompt,
                )
                invocation._record_native_outcome(success=True)
            self.assertEqual(
                [(receipt.path, receipt.line_range, receipt.source_sha256) for receipt in invocation.receipts],
                [(path, span or proofs[path].line_range, proofs[path].source_sha256) for path, span in ranges],
            )
            return CodexNativeAdviceResult(answer, invocation.receipts)

        prior = NativeReadInvocation.capture(self.repository, (target,), max_output_utf8_bytes=1024, unique_ids=True)
        prior_id = prior.read_ids[0]
        prior_response = {"response_text": "Earlier review.", "cited_read_ids": [prior_id]}
        await complete(prior, (full_target,), prior_response,
                       _response_schema(AdvicePurpose.SPECIALIST_REVIEW, prior.read_ids), "Earlier review.")

        for label, ranges, citation, message, failure in (
            ("complete", (full_target, required_core), "current", "Current review.", None),
            ("missing line 7", ((pilot, ArtifactLineRange(5, 6)), (pilot, ArtifactLineRange(8, 8)), required_core),
             "current", "Current review.", read_failure),
            ("marker only", (required_core,), "current", marker, read_failure),
            ("previous read ID", (full_target, required_core), "prior", "Earlier review.",
             "Codex writing advice could not be completed"),
            ("unread optional", (full_target, required_core), "optional", "I read the character notes.",
             "cites a source the provider did not receive"),
            ("empty citations with full delivery", (full_target, required_core), None, "Current review.",
             "review requires at least one verified citation"),
        ):
            async def deliver(invocation, *, user_request, output_schema, **_):
                self.assertEqual({proof.source.reference.path for proof in invocation.source_proofs},
                                 {pilot, core, optional.path})
                self.assertNotIn(prior_id, invocation.read_ids)
                ids = {"current": invocation.read_ids[0], "optional": invocation.read_ids[-1], "prior": prior_id}
                answer = {"response_text": message, "cited_read_ids": [ids[citation]] if citation else []}
                if citation == "prior":
                    with self.assertRaisesRegex(RuntimeError, "Codex advisory response violates its schema") as rejected:
                        await complete(invocation, ranges, answer, output_schema, user_request)
                    self.assertEqual(invocation.receipts, ())
                    raise rejected.exception
                return await complete(invocation, ranges, answer, output_schema, user_request)

            boundary = "story_writing_agents.advisory_native_read.codex.run_codex_native_advice"
            with mock.patch(boundary, side_effect=deliver):
                if failure is None:
                    result = await service.advise(review)
                    cited, = result.cited_sources
                    self.assertEqual((cited.path, cited.line_range), (pilot, target.line_range))
                else:
                    error = AdviceFailure if label == "previous read ID" else AdviceSourceFailure
                    with self.assertRaisesRegex(error, failure, msg=label):
                        await service.advise(review)

    def _exercise_acp_same_turn(self, target: ArtifactReference, expected_receipt: NativeReadReceipt) -> None:
        from tempfile import TemporaryDirectory

        from story_writing_agents.advisory_native_read._antigravity_acp_witness import (
            AntigravityAcpError,
            AntigravityAcpWitness,
            stage_approved_reads,
        )

        def exercise(invocation, cwd, required, fault=None, citation_ids=None):
            invocation._bind_stream()
            reads = stage_approved_reads(invocation, cwd, required)
            witness = AntigravityAcpWitness(invocation, _AGY_CONVERSATION, 8, reads, None)
            response = {
                "response_text": "Consider pacing.",
                "cited_read_ids": [reads[0].request.read_id] if citation_ids is None else citation_ids,
            }
            response_text = json.dumps(response)
            answer = {
                "sessionUpdate": "agent_message_chunk", "messageId": "step-3",
                "content": {"type": "text", "text": response_text},
            }
            if fault is None:
                witness.consume_update({**answer, "messageId": "progress",
                                        "content": {"type": "text", "text": "Checking the approved excerpt."}})
            if fault == "premature":
                witness.consume_update(answer)
            elif fault == "abandoned_prefix":
                witness.consume_update({**answer, "messageId": "abandoned",
                                        "content": {"type": "text", "text": '{"response_text":'}})
            elif fault == "spanning_response":
                witness.consume_update({**answer, "content": {"type": "text", "text": response_text[:12]}})
            for ordinal, read in enumerate(reads):
                if not read.required:
                    continue
                call = {
                    "sessionUpdate": "tool_call", "toolCallId": f"call-{ordinal}",
                    "status": "in_progress", "name": "read_file", "kind": "read",
                    "rawInput": {"Path": str(read.path)},
                }
                if fault == "foreign_path":
                    call["rawInput"] = {"Path": str(cwd / "unapproved.txt")}
                if fault == "extra_input":
                    call["rawInput"]["StartLine"] = 2
                witness.consume_update(call)
                options = [
                    {"kind": "allow_always", "optionId": "always"},
                    {"kind": "allow_once", "optionId": "once"},
                ]
                permission = {"toolCall": {**call, "status": "pending"}, "options": options}
                if fault == "unbound_permission":
                    permission["toolCall"]["toolCallId"] = "foreign-call"
                if fault != "unapproved":
                    self.assertEqual(witness.permission(permission), {
                        "outcome": {"outcome": "selected", "optionId": "once"},
                    })
                if fault == "response_while_reading":
                    early = json.dumps({**response, "response_text": "An early assessment."})
                    for fragment in (early[:12], early[12:]):
                        witness.consume_update({**answer, "messageId": "early-answer",
                                                "content": {"type": "text", "text": fragment}})
                output = "Showing lines 1-1 of 1\n1: " + read.path.read_text().removesuffix("\n")
                update = {**call, "sessionUpdate": "tool_call_update", "status": "completed",
                          "rawOutput": output}
                if fault == "truncated":
                    update["rawOutput"] = output[:-1]
                if fault == "extra_output":
                    update["rawOutput"] = output + "\n"
                if fault == "foreign_completion":
                    update["toolCallId"] = "foreign-call"
                witness.consume_update(update)
            if fault == "spanning_response":
                witness.consume_update({**answer, "content": {"type": "text", "text": response_text[12:]}})
                answer = {**answer, "messageId": "step-4"}
            if fault != "premature":
                witness.consume_update(answer)
            if fault == "second_response":
                witness.consume_update({**answer, "messageId": "step-4"})
            result = witness.complete({"stopReason": "cancelled" if fault == "cancelled" else "end_turn"})
            witness.qualify_reads()
            invocation._record_native_outcome(success=True)
            return json.loads(result)

        for fault in (
            None, "foreign_path", "extra_input", "unbound_permission", "unapproved",
            "truncated", "extra_output", "foreign_completion", "premature", "spanning_response",
            "response_while_reading", "abandoned_prefix", "second_response", "cancelled",
        ):
            with TemporaryDirectory() as folder:
                invocation = NativeReadInvocation.capture(self.repository, (target,), max_output_utf8_bytes=1024)
                if fault is None:
                    with invocation:
                        self.assertEqual(
                            exercise(invocation, Path(folder), (target,)),
                            {"response_text": "Consider pacing.", "cited_read_ids": ["r01"]},
                        )
                    self.assertEqual(invocation.receipts, (
                        replace(expected_receipt, call_id=invocation.call_id, execution_id="call-0",
                                evidence="acp_same_turn"),
                    ))
                else:
                    with self.assertRaises(AntigravityAcpError, msg=fault) as raised, invocation:
                        exercise(invocation, Path(folder), (target,), fault)
                    if fault in ("spanning_response", "response_while_reading", "abandoned_prefix"):
                        self.assertEqual(raised.exception.code, "read_output")
                    if fault == "spanning_response":
                        self.assertIn("complete advisory response before finishing its reads", str(raised.exception))
                    if fault == "abandoned_prefix":
                        self.assertIn("began its advisory response before finishing its reads", str(raised.exception))
                    self.assertEqual(invocation.receipts, (), fault)

        from story_writing_agents.advisory_native_read import CodexNativeAdviceResult
        from story_writing_agents.writing_advice import (
            AdviceProviderBinding, AdviceSourceFailure, WritingAdviceService,
        )
        from story_writing_agents.writing_commands import AskSpecialist, ReviewDocument

        required_role_source = ArtifactReference("core_documents/narrative_rules.md")
        optional_source = ArtifactReference(_CORE_PATH)
        (self.root / required_role_source.path).write_bytes(b"Private pacing fixture\n")
        service = WritingAdviceService(self.repository, bindings={
            EXECUTION_SPECIALIST: AdviceProviderBinding(
                "antigravity", Path("/fixture/agy"), model="gemini-4-hydrogen", effort="low",
            ),
        })
        review = ReviewDocument(
            EXECUTION_SPECIALIST, target, expected_receipt.source_sha256, (optional_source,),
        )
        required = (target, required_role_source)
        require_citations = True

        async def deliver(invocation, *, user_request, required_sources, **options):
            self.assertNotIn("Private pacing fixture", user_request)
            self.assertNotIn("gamma", user_request)
            self.assertEqual((options["model"], options["effort"]), ("gemini-4-hydrogen", "low"))
            self.assertEqual(required_sources, required)
            self.assertIs(options.get("require_citations", True), require_citations)
            self.assertFalse(options["output_schema"]["additionalProperties"])
            self.assertEqual(options["output_schema"]["properties"]["response_text"]["maxLength"], 2000)
            with TemporaryDirectory() as folder, invocation:
                selected = [invocation.read_ids[index] for index in cited_indexes]
                response = exercise(invocation, Path(folder), required_sources, citation_ids=selected)
            return CodexNativeAdviceResult(response, invocation.receipts)

        boundary = "story_writing_agents.advisory_native_read.antigravity.run_antigravity_acp_advice"
        cited_indexes = (1, 1)
        with mock.patch(boundary, side_effect=deliver) as api:
            result = asyncio.run(service.advise(review))
            self.assertEqual(result.response_text, "Consider pacing.")
            self.assertEqual(tuple(read.path for read in result.cited_sources), (required_role_source.path,))
            self.assertEqual({read.evidence for read in result.read_sources}, {"acp_same_turn"})
            self.assertEqual(tuple(read.path for read in result.read_sources), (target.path, required_role_source.path))
            for cited_indexes in ((), (2,)):
                with self.assertRaises(AdviceSourceFailure):
                    asyncio.run(service.advise(review))
            whole = ArtifactReference(target.path)
            required = (whole, required_role_source)
            cited_indexes = (0, 1)
            with mock.patch(
                "story_writing_agents.advisory_native_read._antigravity_acp_witness._PAGE_BODY_BYTES", 24,
            ):
                result = asyncio.run(service.advise(replace(review, target=whole, sources=())))
            pages = tuple(read for read in result.read_sources if read.path == whole.path)
            self.assertEqual(result.cited_sources, pages)
            self.assertEqual(
                tuple((read.line_range, read.selected_sha256, read.source_sha256, read.evidence) for read in pages),
                tuple(
                    (span, hashlib.sha256(content).hexdigest(), expected_receipt.source_sha256, "acp_same_turn")
                    for span, content in (
                        (ArtifactLineRange(1, 3), b"alpha\r\nbeta\ngamma\r"),
                        (ArtifactLineRange(4, 4), "four\u2028five".encode()),
                    )
                ),
            )
            required = (required_role_source,)
            require_citations = False
            cited_indexes = ()
            asked = asyncio.run(service.advise(AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing.")))
            self.assertEqual((asked.response_text, asked.cited_sources), ("Consider pacing.", ()))
            self.assertEqual(tuple((read.path, read.evidence) for read in asked.read_sources),
                             ((required_role_source.path, "acp_same_turn"),))
            self.assertEqual(api.await_count, 5)

    async def _exercise_acp_transport(self, target: ArtifactReference) -> None:
        from contextlib import asynccontextmanager, nullcontext
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace

        from story_writing_agents import WritingSession, initialize_writing_workspace, writing_advisory_host
        from story_writing_agents.advisory_native_read import run_antigravity_acp_advice
        from story_writing_agents.advisory_native_read._antigravity_acp import _AcpClient
        from story_writing_agents.advisory_native_read.antigravity_capabilities import observe_antigravity_capabilities
        from story_writing_agents.advisory_native_read._antigravity_acp_witness import AntigravityAcpError
        from story_writing_agents.advisory_provider import (
            AdvisoryProviderAuthenticationRequired, AdvisorySourceBinding,
        )
        from story_writing_agents.agents import LEAD_ORCHESTRATOR
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents.provider_adapter import AgentExecutionProfile, ExecutionValueSource
        from story_writing_agents.structured_output_validation import diagnose_value
        from story_writing_agents.writing_advice import (
            AdviceFailure, AdviceProviderBinding, AdvicePurpose, AdviceSourceFailure, AdviceStale, WritingAdviceService,
            _response_schema,
        )
        from story_writing_agents.writing_artifacts.repository import ManualDocumentAction, ManualDocumentEdit
        from story_writing_agents.writing_commands import AskSpecialist, ReviewDocument, WarningCode, WritingWarning
        from story_writing_agents.writing_history import HistoryDetail, HistoryEntry, HistoryEvent
        from story_writing_agents.writing_history_presentation import detail_payload, event_payload
        from story_writing_agents.writing_response_metadata import ResponseObservations
        from story_writing_agents.workspace.session_resources import require_ready_session_resources
        from tests.helpers import workspace_git_identity

        large_source = ArtifactReference("manuscript/part-01/native-large.md")
        large_lines = tuple(f"Private page line {line}: {'x' * 4500}\r\n".encode() for line in range(1, 11))
        large_content = b"".join(large_lines)
        large_sha256 = hashlib.sha256(large_content).hexdigest()
        unreadable_source = ArtifactReference("manuscript/part-01/native-unreadable.md")
        role_path = "core_documents/narrative_rules.md"
        retired_outputs = {fault: asyncio.StreamReader() for fault in ("cancel_after_read", "timeout_after_read")}
        retired_events = {}
        retired_completion = None
        invalid_schema_fields = {
            "schema-whitespace": "$.response_text: expected pattern",
            "schema-overlength": "$.response_text: expected at most 2000 characters, got 2001",
            "schema-extra": "$: contains 1 unexpected properties",
            "schema-unlisted": "$.cited_read_ids[1]: expected one of",
        }

        async def exercise(cwd, fault):
            observing = fault is not None and fault.startswith("observe-")
            omitted_model = fault in ("observe-omission", "observe-partial-model")
            selecting_observed_model = observing and not omitted_model and fault not in ("observe-alias", "observe-timeout")
            checking_suffix = fault in ("model-suffix", "model-suffix-conflict")
            missing_effort_rejected = fault in ("no-effort-explicit", "no-effort-suffix")
            without_effort = missing_effort_rejected or fault in (
                "observe-no-effort", "observe-category-effort", "no-effort", "late-effort",
            )
            public = fault in ("public_warning", "public_tool")
            auth = fault == "authentication"
            unreadable = fault in ("repeated_denied_page", "unclosed_denied_page")
            optional_large = fault in ("large_optional", "citation_overflow")
            early_source_failure = fault == "early_source_failure"
            lazy = unreadable or optional_large or early_source_failure or fault in ("large_whole", "large_truncated")
            stale = fault == "stale_before_submit"
            duplicated = fault == "duplicate_terminal"
            invocation = None
            if not (public or auth or lazy or stale or observing or checking_suffix or duplicated):
                invocation = NativeReadInvocation.capture(
                    self.repository, (target, ArtifactReference(_CORE_PATH)), max_output_utf8_bytes=1024,
                )
            process = mock.Mock(returncode=None)
            process.stdin.is_closing.return_value = False
            process.stdin.drain = mock.AsyncMock()
            process.wait = mock.AsyncMock()
            sent = []
            terminal_output = asyncio.StreamReader()
            invalid_wire = []
            submissions = []
            resuming = False
            opening_resumed_session, allow_resumed_session = asyncio.Event(), asyncio.Event()
            observer = mock.Mock()
            choices = {"mode": "plan", "model": "gemini-4-hydrogen", "thought_level": "low"}
            options = [
                {"id": key, "currentValue": value, "options": [{"value": value}]}
                for key, value in choices.items()
            ]
            opened = {"sessionId": _AGY_CONVERSATION, "configOptions": options}
            configure_defaults = checking_suffix or without_effort or fault in (
                "default-profile", "default-effort", "configuration-effort", "malformed-model-ack",
            )
            rejected_profile = {
                "configuration": "model_unavailable",
                "configuration-effort": "effort_unavailable",
                "no-effort-explicit": "effort_unavailable",
                "no-effort-suffix": "effort_unavailable",
                "malformed-effort": "configuration",
                "partial-model": "configuration",
                "malformed-model-ack": "configuration",
            }.get(fault)
            if fault in ("configuration", "partial-model"):
                options[1].update(currentValue="gemini-4-neon", options=[{"value": "gemini-4-neon"}])
            if fault == "partial-model":
                opened["_meta"] = {"hasMore": True}
            if fault == "malformed-effort":
                options[-1]["currentValue"] = "high"

            def read_events(tool, raw_output, *, reject=False):
                permission_id = tool["toolCallId"] + "-permission"
                decision = "reject_once" if reject else "allow_once"
                yield {"method": "session/update", "params": {
                    "sessionId": _AGY_CONVERSATION,
                    "update": {**tool, "sessionUpdate": "tool_call", "status": "in_progress"},
                }}
                yield {"method": "session/request_permission", "id": permission_id, "params": {
                    "sessionId": _AGY_CONVERSATION, "toolCall": {**tool, "status": "pending"},
                    "options": [{"kind": decision, "optionId": "once"}],
                }}
                self.assertEqual(sent[-1], {
                    "jsonrpc": "2.0", "id": permission_id,
                    "result": {"outcome": {"outcome": "selected", "optionId": "once"}},
                })
                if raw_output is not None:
                    yield {"method": "session/update", "params": {
                        "sessionId": _AGY_CONVERSATION,
                        "update": {**tool, "sessionUpdate": "tool_call_update",
                                   "status": "failed" if reject else "completed", "rawOutput": raw_output()},
                    }}

            def answer_chunk(text, *, message_id="step-3", kind="agent_message_chunk"):
                return {"method": "session/update", "params": {
                    "sessionId": _AGY_CONVERSATION, "update": {
                        "sessionUpdate": kind, "messageId": message_id,
                        "content": {"type": "text", "text": text},
                    },
                }}

            def answer(response):
                return answer_chunk(json.dumps(response))

            def wire(event):
                return json.dumps({"jsonrpc": "2.0", **event}).encode("utf-8") + b"\n"

            async def replies():
                nonlocal retired_completion
                yield {"id": 1, "result": {"protocolVersion": 1}}
                if auth and not resuming:
                    yield {"id": 2, "error": {"code": -32000, "message": "sign in required"}}
                    return
                if resuming:
                    self.assertEqual(sent[-1]["method"], "session/new")
                    opening_resumed_session.set()
                    await allow_resumed_session.wait()
                if fault == "observe-timeout":
                    await asyncio.Event().wait()
                if observing:
                    plan, model, effort = options
                    neon = {"value": "gemini-4-neon", "name": "Neon"}
                    models = [neon] if omitted_model else [neon, {"value": choices["model"], "name": "Hydrogen"}]
                    selected = {**model, "currentValue": neon["value"], "options": models}
                    unselected_effort = {**effort, "currentValue": "medium", "options": [{"value": "medium"}]}
                    initial_mode = {**plan, "currentValue": "fast", "options": [*plan["options"], {"value": "fast"}]}
                    yield {"id": 2, "result": {**opened, "configOptions": [initial_mode, selected, unselected_effort]}}
                    mode_result = {"configOptions": [plan, selected, unselected_effort]}
                    if fault == "observe-partial-model":
                        mode_result["_meta"] = {"hasMore": True}
                    yield {"id": 3, "result": mode_result}
                    if selecting_observed_model:
                        levels = {**effort, "currentValue": "high", "options": [*effort["options"], {"value": "high"}]}
                        selected_options = [plan, {**selected, "currentValue": choices["model"]}]
                        if not without_effort:
                            selected_options.append(levels)
                        if fault == "observe-category-effort":
                            selected_options.append({**levels, "id": "reasoning", "category": "thought_level"})
                        if fault == "observe-partial-group":
                            levels["options"] = [{"options": levels["options"], "_meta": {"hasMore": True}}]
                        if fault == "observe-duplicate-effort":
                            selected_options.append(levels)
                        if fault == "observe-invalid-effort":
                            levels["currentValue"] = "unoffered"
                        selected_result = {"configOptions": selected_options}
                        if fault == "observe-partial-effort":
                            selected_result["_meta"] = {"hasMore": True}
                        yield {"id": 4, "result": selected_result}
                    return
                if configure_defaults:
                    plan, model, effort = options
                    fast = {**plan, "currentValue": "fast", "options": [*plan["options"], {"value": "fast"}]}
                    neon = {**model, "currentValue": "gemini-4-neon",
                            "options": [*model["options"], {"value": "gemini-4-neon"}]}
                    medium = {**effort, "currentValue": "medium", "options": [{"value": "medium"}]}
                    initial_model = neon if fault == "malformed-model-ack" else model
                    yield {"id": 2, "result": {**opened, "configOptions": [fast, initial_model, effort]}}
                    yield {"id": 3, "result": {"configOptions": [plan, neon, medium]}}
                    if fault != "default-profile":
                        chosen = {**neon, "currentValue": choices["model"]}
                        if fault == "malformed-model-ack":
                            chosen["options"] = [{"value": neon["currentValue"]}]
                        high = {**effort, "currentValue": "high", "options": [*effort["options"], {"value": "high"}]}
                        chosen_options = [plan, chosen] if without_effort else [plan, chosen, high]
                        yield {"id": 4, "result": {"configOptions": chosen_options}}
                        if fault == "model-suffix":
                            yield {"id": 5, "result": {"configOptions": [plan, chosen, {**high, "currentValue": "low"}]}}
                else:
                    yield {"id": 2, "result": opened}
                prompt = sent[-1]
                self.assertEqual(prompt["method"], "session/prompt")
                self.assertEqual(prompt["params"]["sessionId"], _AGY_CONVERSATION)
                self.assertEqual(submissions, [] if public or lazy or duplicated else [True])
                if lazy:
                    text = prompt["params"]["prompt"][0]["text"]
                    self.assertNotIn("Private page line", text)
                    manifest = json.loads(text.split("Approved source manifest: ", 1)[1].split("\n\n", 1)[0])
                    schema = json.loads(text.rsplit("Expected response schema: ", 1)[1])
                    citations = schema["properties"]["cited_read_ids"]
                    addresses = citations["items"]["enum"]
                    self.assertEqual((len(addresses), citations["maxItems"]), (64, 16))
                    self.assertEqual(citations["minItems"], 0)
                    self.assertIn("A review must cite at least one delivered read.", text)
                    self.assertIn("report the source problem with an empty cited_read_ids array.", text)
                    read_ids = iter(addresses)
                    source = unreadable_source if unreadable else large_source
                    self.assertEqual({entry["path"]: entry["required"] for entry in manifest},
                                     {source.path: not unreadable and not optional_large, role_path: True})
                    large_entry = next(entry for entry in manifest if entry["path"] == source.path)
                    self.assertEqual(large_entry["page_count"], 1 if unreadable else 5)
                    self.assertIs(large_entry["has_unreadable_pages"], unreadable)
                    if early_source_failure:
                        yield answer({"response_text": "Required source unavailable.", "cited_read_ids": []})
                        yield {"id": prompt["id"], "result": {"stopReason": "end_turn"}}
                        return
                    if unreadable:
                        template = large_entry["read_path_template"]
                        read_id = next(read_ids)
                        tool = {"toolCallId": "call-" + read_id, "name": "read_file", "rawInput": {
                            "Path": template.replace("{read_id}", read_id), "StartLine": 1, "EndLine": 1,
                        }}
                        repeated = fault == "repeated_denied_page"
                        for event in read_events(tool, (lambda: None) if repeated else None, reject=True):
                            yield event
                        if repeated:
                            fresh_id = next(read_ids)
                            retry = {**tool, "toolCallId": "call-" + fresh_id, "rawInput": {
                                **tool["rawInput"], "Path": template.replace("{read_id}", fresh_id),
                            }}
                            yield {"method": "session/update", "params": {
                                "sessionId": _AGY_CONVERSATION,
                                "update": {**retry, "sessionUpdate": "tool_call", "status": "in_progress"},
                            }}
                    cited = []
                    for entry in manifest:
                        if not entry["required"]:
                            continue
                        for page in range(1, entry["page_count"] + 1):
                            read_id = next(read_ids)
                            frame = Path(entry["read_path_template"].replace("{read_id}", read_id))
                            self.assertEqual(frame.parent, cwd)
                            page_line = frame.read_text(encoding="utf-8").splitlines()[page - 1]
                            if entry is large_entry:
                                self.assertEqual(json.loads(page_line), {
                                    "start_line": 2 * page - 1, "end_line": 2 * page,
                                    "content": b"".join(large_lines[2 * page - 2:2 * page]).decode(),
                                })
                                cited.append(read_id)
                                if fault == "large_truncated" and page == 2:
                                    page_line = page_line[:-1]
                            tool = {"toolCallId": "call-" + read_id, "name": "read_file", "rawInput": {
                                "Path": str(frame), "StartLine": page, "EndLine": page,
                            }}
                            for event in read_events(
                                tool, lambda: f"Showing lines {page}-{page} of {entry['page_count']}\n{page}: " + page_line,
                            ):
                                yield event
                    if fault == "citation_overflow":
                        cited = ["r01"] * 17
                    elif fault == "large_whole":
                        cited.extend([cited[0]] * (16 - len(cited)))
                    if not unreadable:
                        yield answer({"response_text": "Consider pacing.", "cited_read_ids": cited})
                    yield {"id": prompt["id"], "result": {"stopReason": "end_turn"}}
                    return
                if public:
                    text = prompt["params"]["prompt"][0]["text"]
                    self.assertIn("Approved source manifest: []", text)
                    self.assertIn("No files, source tools, or citations are authorized.", text)
                    self.assertNotIn("Private pacing fixture", text)
                    self.assertNotIn("cited_read_ids", text)
                    self.assertEqual(tuple(cwd.iterdir()), ())
                    if fault == "public_warning":
                        yield answer({"response_text": "Consider pacing."})
                        yield {"id": prompt["id"], "result": {"stopReason": "end_turn"}}
                        return
                self.assertNotIn("gamma", prompt["params"]["prompt"][0]["text"])
                if fault == "timeout":
                    await asyncio.Event().wait()
                if fault in (None, "profile_drift"):
                    reported = [
                        {**option, "currentValue": "high", "options": [*option["options"], {"value": "high"}]}
                        if fault == "profile_drift" and option["id"] == "thought_level" else option
                        for option in options
                    ]
                    yield {"method": "session/update", "params": {
                        "sessionId": _AGY_CONVERSATION,
                        "update": {"sessionUpdate": "config_option_update", "configOptions": reported},
                    }}
                if fault == "late-effort":
                    for level in ("medium", "medium", "high"):
                        reported = [*options[:2], {
                            "id": "thought_level", "currentValue": level,
                            "options": [{"value": "medium"}, {"value": "high"}],
                        }]
                        yield {"method": "session/update", "params": {
                            "sessionId": _AGY_CONVERSATION,
                            "update": {"sessionUpdate": "config_option_update", "configOptions": reported},
                        }}
                    yield {"method": "session/update", "params": {
                        "sessionId": _AGY_CONVERSATION,
                        "update": {"sessionUpdate": "config_option_update", "configOptions": options[:2]},
                    }}
                if fault is None:
                    yield {"method": "session/update", "params": {
                        "sessionId": _AGY_CONVERSATION, "update": {
                            "sessionUpdate": "usage_update", "used": 10_000, "size": 100_000,
                            "inputTokens": 9500, "outputTokens": 500,
                        },
                    }}
                if duplicated:
                    text = prompt["params"]["prompt"][0]["text"]
                    approved, = json.loads(text.split("Approved source manifest: ", 1)[1].split("\n\n", 1)[0])
                    self.assertEqual((approved["path"], approved["required"]), (role_path, True))
                    frame = Path(approved["read_path"])
                else:
                    frame = cwd / "r01.txt"
                if fault is None:
                    self.assertEqual(set(retired_events), set(retired_outputs))
                    for reason, output in retired_outputs.items():
                        output.feed_data(retired_events[reason])
                        output.feed_eof()
                    yield answer_chunk("Reading the approved excerpt.", message_id="progress")
                if fault == "response_before_reading":
                    early = json.dumps({"response_text": "An early assessment.", "cited_read_ids": [frame.stem]})
                    for fragment in (early[:12], early[12:]):
                        yield {"method": "session/update", "params": {
                            "sessionId": _AGY_CONVERSATION, "update": {
                                "sessionUpdate": "agent_message_chunk", "messageId": "early-answer",
                                "content": {"type": "text", "text": fragment},
                            },
                        }}
                tool_id = "retired-call" if fault == "cancel_after_read" else "call-0"
                tool = {"toolCallId": tool_id, "name": "read_file", "rawInput": {"Path": str(frame)}}

                def returned_frame():
                    output = "Showing lines 1-1 of 1\n1: " + frame.read_text().removesuffix("\n")
                    if fault == "changed_output":
                        changed = output.replace("gamma", "delta", 1)
                        self.assertNotEqual(changed, output)
                        self.assertEqual(len(changed.encode("utf-8")), len(output.encode("utf-8")))
                        return changed
                    return output

                for event in read_events(tool, returned_frame):
                    update = event["params"].get("update", {})
                    if update.get("status") == "completed":
                        if fault == "cancel_after_read":
                            retired_completion = event
                        if fault == "foreign_session":
                            event["params"]["sessionId"] = "foreign-session"
                        if fault == "previous_tool_completion":
                            self.assertIsNotNone(retired_completion)
                            yield retired_completion
                    yield event

                response = {"response_text": "Consider pacing.", "cited_read_ids": [frame.stem, frame.stem]}
                if fault in invalid_schema_fields:
                    supplied = json.loads(prompt["params"]["prompt"][0]["text"].rsplit("Expected response schema: ", 1)[1])
                    self.assertEqual(diagnose_value(response, supplied), ())
                    response.update({
                        "schema-whitespace": {"response_text": "\u00a0\u3000"},
                        "schema-overlength": {"response_text": "가" * 2001},
                        "schema-extra": {"unauthorized_action": True},
                        "schema-unlisted": {"cited_read_ids": [frame.stem, "r99"]},
                    }[fault])
                    issue, = diagnose_value(response, supplied)
                    self.assertTrue(issue.startswith(invalid_schema_fields[fault]), (fault, issue))
                    invalid_wire.append(response)
                terminal = {"id": prompt["id"], "result": {"stopReason": "end_turn"}}
                if fault in retired_outputs:
                    retired_events[fault] = wire(answer({**response, "response_text": "Retired advice."})) + wire(terminal)
                    return
                if fault is None:
                    payload = json.dumps(response)
                    for fragment in (payload[:12], payload[12:31], payload[31:]):
                        yield answer_chunk(fragment)
                elif fault == "progress_only":
                    yield answer_chunk("Checking the excerpt.", kind="agent_thought_chunk")
                else:
                    yield answer(response)
                if fault == "uncorrelated_prompt":
                    yield {**terminal, "id": prompt["id"] - 1}
                if fault == "missing_terminal":
                    await asyncio.Event().wait()
                if duplicated:
                    terminal_output.feed_data(wire(terminal) * 2)
                    terminal_output.feed_eof()
                else:
                    yield terminal

            events = replies()

            async def readline():
                event = await anext(events, None)
                if event is None and fault in retired_outputs:
                    if fault == "cancel_after_read":
                        asyncio.current_task().cancel()
                    return await retired_outputs[fault].readline()
                if event is None and duplicated:
                    return await terminal_output.readline()
                return b"" if event is None else wire(event)

            async def wait():
                process.returncode = 0
                return 0

            def on_write(raw):
                sent.append(json.loads(raw))

            process.wait.side_effect = wait
            process.stdin.write.side_effect = on_write
            process.stdout.readline = mock.AsyncMock(side_effect=readline)
            if checking_suffix:
                client = _AcpClient(process)
                model = choices["model"] + "-low"
                expected = [("mode", "plan")]
                if fault == "model-suffix-conflict":
                    with self.assertRaisesRegex(AntigravityAcpError, "model and effort settings disagree") as raised:
                        await client.configure(cwd, model, "high")
                    self.assertEqual(raised.exception.code, "configuration")
                else:
                    self.assertEqual(await client.configure(cwd, model, None), (choices["model"], "low"))
                    expected += [("model", choices["model"]), ("thought_level", "low")]
                self.assertEqual([request["method"] for request in sent],
                                 ["initialize", "session/new", *(["session/set_config_option"] * len(expected))])
                self.assertEqual([(item["params"]["configId"], item["params"]["value"]) for item in sent[2:]], expected)
                return
            executable = Path("/fixture/agy")
            launch = SimpleNamespace(cwd=cwd, command=(str(executable), "acp"), environment={},
                                     authorization_generation="a" * 64)
            owner = "story_writing_agents.advisory_native_read._antigravity_acp"
            deadline = {"timeout": 0.01, "missing_terminal": 0.01, "timeout_after_read": 0.15}.get(fault, 5)
            expected = {
                "cancel_after_read": asyncio.CancelledError,
                "timeout_after_read": AdvisoryResponseTimeout,
                "missing_terminal": AdvisoryResponseTimeout,
                "timeout": AdvisoryResponseTimeout,
            }.get(fault, AntigravityAcpError)

            @contextmanager
            def prepare(_executable, *, on_authorization_generation=None):
                yield launch
                if on_authorization_generation is not None:
                    on_authorization_generation(launch.authorization_generation)

            @asynccontextmanager
            async def prepare_request(_executable, *, public_no_tools=False):
                yield launch

            with mock.patch(owner + ".prepare_acp_launch", side_effect=prepare) as catalog_launch, mock.patch(
                owner + ".prepare_requested_acp_launch", side_effect=prepare_request,
            ) as request_launch, mock.patch(
                owner + ".catalog_probe", return_value=nullcontext(SimpleNamespace(request_waiting=lambda: False)),
            ), mock.patch(
                owner + ".asyncio.create_subprocess_exec", new=mock.AsyncMock(return_value=process),
            ), mock.patch(owner + ".stop_process", new_callable=mock.AsyncMock) as stop:
                if observing:
                    stop.side_effect = lambda process: setattr(process, "returncode", 0)
                    timeout = 0.01 if fault == "observe-timeout" else 5
                    observed_model = choices["model"] + "-low" if fault == "observe-alias" else choices["model"]
                    call = observe_antigravity_capabilities(executable, selected_model=observed_model, timeout_seconds=timeout)
                    with mock.patch.object(NativeReadInvocation, "capture") as capture, mock.patch.object(
                        NativeReadInvocation, "capture_virtual",
                    ) as capture_virtual:
                        if fault == "observe-timeout":
                            with self.assertRaises(TimeoutError):
                                await call
                        elif fault in ("observe-duplicate-effort", "observe-invalid-effort"):
                            with self.assertRaises(AntigravityAcpError) as raised:
                                await call
                            self.assertEqual(raised.exception.code, "configuration")
                        else:
                            observation = await call
                            self.assertEqual(observation.authorization_generation, launch.authorization_generation)
                            self.assertEqual(observation.catalog.provider, "antigravity")
                            self.assertEqual(observation.catalog.models[0].efforts, ())
                            self.assertEqual(observation.unavailable_model,
                                             choices["model"] if fault == "observe-omission" else None)
                            self.assertEqual(observation.effort_options_complete,
                                             selecting_observed_model and fault not in
                                             ("observe-partial-effort", "observe-category-effort", "observe-partial-group"))
                            if selecting_observed_model:
                                model = observation.catalog.model_for(choices["model"])
                                self.assertIsNotNone(model)
                                self.assertEqual(observation.effort_model, choices["model"])
                                if without_effort:
                                    self.assertEqual((model.default_effort, model.efforts), (None, ()))
                                else:
                                    self.assertEqual(model.default_effort, "high")
                                    self.assertEqual(tuple(level.identity for level in model.efforts), ("low", "high"))
                            else:
                                self.assertIsNone(observation.effort_model)
                                self.assertIsNone(observation.catalog.model_for(observed_model))
                    capture.assert_not_called()
                    capture_virtual.assert_not_called()
                    methods = ["initialize", "session/new"]
                    self.assertEqual(sent[0]["params"]["clientCapabilities"], {})
                    self.assertEqual(sent[1]["params"], {"cwd": str(cwd), "mcpServers": []})
                    if fault != "observe-timeout":
                        methods.append("session/set_config_option")
                        self.assertEqual(sent[2]["params"], {"sessionId": _AGY_CONVERSATION, "configId": "mode", "value": "plan"})
                    if selecting_observed_model:
                        methods.append("session/set_config_option")
                        self.assertEqual(sent[3]["params"], {"sessionId": _AGY_CONVERSATION,
                                                             "configId": "model", "value": choices["model"]})
                    self.assertEqual([request["method"] for request in sent], methods)
                    self.assertEqual(tuple(cwd.iterdir()), ())
                    catalog_launch.assert_called_once()
                    request_launch.assert_not_called()
                    stop.assert_awaited_once_with(process)
                    return

                if lazy or public or auth or stale:
                    binding = AdviceProviderBinding(
                        "antigravity", executable, model=choices["model"], effort=choices["thought_level"],
                    )
                    service = WritingAdviceService(self.repository, bindings={
                        LEAD_ORCHESTRATOR if public else EXECUTION_SPECIALIST: binding,
                    })
                    if stale:
                        observer = mock.Mock()
                        guard = mock.Mock(side_effect=AdviceStale("Advice was retired before submission."))
                        with self.assertRaises(AdviceStale):
                            await service.advise(
                                AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing."),
                                observer=observer, before_submit=guard,
                            )
                        guard.assert_called_once_with()
                        self.assertEqual([message["method"] for message in sent], ["initialize", "session/new"])
                        observed = {event.args[0] for event in observer.call_args_list}
                        self.assertIn("thread_configuration", observed)
                        self.assertFalse({"turn_submit_attempt", "prompt", "turn_started", "source_read"} & observed)
                        stop.assert_awaited_once_with(process)
                    elif lazy:
                        observer = mock.Mock()
                        if unreadable:
                            ask = AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing.", (unreadable_source,))
                            with self.assertRaises(AdviceSourceFailure) as failed:
                                await service.advise(ask, observer=observer)
                            self.assertIs(failed.exception.denied, fault == "repeated_denied_page")
                            self.assertNotIn("source_read", [event.args[0] for event in observer.call_args_list])
                            stop.assert_awaited_once_with(process)
                            return
                        if optional_large:
                            ask = AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing.", (large_source,))
                            if fault == "citation_overflow":
                                with self.assertRaises(AdviceFailure):
                                    await service.advise(ask, observer=observer)
                                failure, = (event.args[1] for event in observer.call_args_list
                                            if event.args[0] == "outcome" and event.args[1]["status"] == "failed")
                                self.assertEqual(failure["error"]["code"], "response")
                                self.assertNotIn("source_read", [event.args[0] for event in observer.call_args_list])
                                stop.assert_awaited_once_with(process)
                                return
                            result = await service.advise(ask, observer=observer)
                            self.assertEqual(tuple(read.path for read in result.read_sources), (role_path,))
                            self.assertEqual(result.cited_sources, ())
                        else:
                            review = ReviewDocument(EXECUTION_SPECIALIST, large_source, large_sha256)
                            if early_source_failure or fault == "large_truncated":
                                with self.assertRaises(AdviceSourceFailure) as failure:
                                    await service.advise(review, observer=observer)
                                self.assertFalse(failure.exception.denied)
                                self.assertNotIn("source_read", [event.args[0] for event in observer.call_args_list])
                                stop.assert_awaited_once_with(process)
                                return
                            result = await service.advise(review, observer=observer)
                            pages = tuple(read for read in result.read_sources if read.path == large_source.path)
                            self.assertEqual(result.cited_sources, pages)
                            self.assertEqual(
                                tuple((read.line_range, read.selected_sha256, read.source_sha256, read.evidence)
                                      for read in pages),
                                tuple((ArtifactLineRange(first + 1, first + 2),
                                       hashlib.sha256(b"".join(large_lines[first:first + 2])).hexdigest(),
                                       large_sha256, "acp_same_turn") for first in range(0, len(large_lines), 2)),
                            )
                        self.assertEqual(result.response_text, "Consider pacing.")
                        request_launch.assert_called_once_with(executable)
                        stop.assert_not_awaited()
                    elif public:
                        warning = WritingWarning(WarningCode.MISSING_SECTION, _CORE_PATH, None, "Ending")
                        if fault == "public_tool":
                            with self.assertRaises(AdviceSourceFailure) as denied:
                                await service.explain((warning,))
                            self.assertTrue(denied.exception.denied)
                            stop.assert_awaited_once_with(process)
                        else:
                            result = await service.explain((warning,))
                            self.assertEqual((result.agent_id, result.purpose, result.response_text),
                                             (LEAD_ORCHESTRATOR, AdvicePurpose.WORKFLOW_ADVICE, "Consider pacing."))
                            self.assertEqual((result.read_sources, result.cited_sources), ((), ()))
                            stop.assert_not_awaited()
                        request_launch.assert_called_once_with(executable, public_no_tools=True)
                    else:
                        ask = AskSpecialist(EXECUTION_SPECIALIST, "Consider pacing.")
                        with self.assertRaises(AdvisoryProviderAuthenticationRequired) as needed:
                            await service.advise(ask)
                        sources = needed.exception.approved_sources
                        self.assertTrue(needed.exception.before_submit)
                        original = (self.root / role_path).read_bytes()
                        self.assertEqual(sources, (AdvisorySourceBinding(
                            role_path, None, None, hashlib.sha256(original).hexdigest(),
                        ),))
                        self.assertEqual([message["method"] for message in sent], ["initialize", "session/new"])
                        self.assertEqual(tuple(cwd.iterdir()), ())
                        changed = original + b"Saved while opening the authenticated ACP session.\n"

                        def save_role(content, previous):
                            edit = ManualDocumentEdit(ManualDocumentAction.SAVE, role_path,
                                                      hashlib.sha256(previous).hexdigest(), content)
                            observed = self.repository.inspect_manual_documents((role_path,), edit)
                            self.repository.apply_manual_document((role_path,), edit, expected_fingerprint=observed.fingerprint)

                        save_role(changed, original)
                        try:
                            with self.assertRaises(AdviceStale):
                                await service.advise(ask, expected_sources=sources)
                        finally:
                            save_role(original, changed)
                        request_launch.assert_called_once_with(executable)
                        stop.assert_awaited_once_with(process)

                        resuming = True
                        events = replies()
                        observer = mock.Mock()
                        task = asyncio.create_task(service.advise(ask, expected_sources=sources, observer=observer))
                        try:
                            await asyncio.wait_for(opening_resumed_session.wait(), 5)
                            snapshot, = (event.args[1] for event in observer.call_args_list if event.args[0] == "host_snapshot")
                            self.assertEqual((snapshot["path"], snapshot["sha256"]),
                                             (role_path, hashlib.sha256(original).hexdigest()))
                            save_role(changed, original)
                            allow_resumed_session.set()
                            with self.assertRaises(AdviceStale):
                                await asyncio.wait_for(task, 5)
                            self.assertEqual((self.root / role_path).read_bytes(), changed)
                        finally:
                            if not task.done():
                                task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                            if (self.root / role_path).read_bytes() == changed:
                                save_role(original, changed)
                        self.assertEqual([message["method"] for message in sent], ["initialize", "session/new"] * 2)
                        observed = {event.args[0] for event in observer.call_args_list}
                        self.assertIn("thread_configuration", observed)
                        self.assertFalse({"turn_submit_attempt", "prompt", "turn_started", "source_read"} & observed)
                        self.assertEqual(request_launch.call_args_list, [mock.call(executable)] * 2)
                        self.assertEqual(stop.await_args_list, [mock.call(process)] * 2)
                    return

                if duplicated:
                    root = Path(self.enterContext(TemporaryDirectory())) / "workspace"
                    selection = ExecutionValueSource.LAUNCH_OVERRIDE
                    profile = AgentExecutionProfile(
                        EXECUTION_SPECIALIST, "antigravity", selection,
                        choices["model"], selection, choices["thought_level"], selection,
                    )
                    with workspace_git_identity():
                        initialize_writing_workspace(root)
                        with mock.patch.object(writing_advisory_host, "find_story_antigravity",
                                               return_value=SimpleNamespace(path=executable, current=lambda: True)):
                            session = WritingSession.create(root, "proof", profiles={profile.agent_id: profile})
                    with session:
                        worktree = require_ready_session_resources(root, "proof").identity.worktree_root
                        core_file = worktree / role_path
                        rules = b"Private pacing fixture\n"
                        core_file.write_bytes(rules)
                        conversation = session.create_advisory_conversation(profile.agent_id, "Duplicate ACP reply")
                        key = conversation.conversation_id
                        request_id = "d" * 32
                        ask = AskSpecialist(profile.agent_id, "Consider pacing.")
                        finished = await session.submit_advisory_turn(key, ask, request_id=request_id)
                        self.assertEqual(finished.result.status.value, "completed", finished.result)
                        self.assertEqual(finished.advice.response_text, "Consider pacing.")
                        replay = await session.submit_advisory_turn(key, ask, request_id=request_id)
                        _, (turn,), pending = session.read_advisory_conversation(key)
                        self.assertIsNone(pending)
                        self.assertEqual((turn.request_id, turn.advice["text"]), (request_id, "Consider pacing."))
                        self.assertEqual(replay.recorded_advice, turn)
                        entry, = session.list_history(conversation_id=key).entries
                        self.assertEqual((entry.request_id, entry.status, entry.record_id),
                                         (request_id, "completed", finished.history_record_id))
                        detail = session.read_history(entry.record_id)
                        observed = [event for event in detail.events if event.kind in ("raw_response", "source_read", "outcome")]
                        self.assertEqual([(event.kind, event.content.get("stage")) for event in observed],
                                         [("raw_response", None), ("source_read", None), ("outcome", "turn"), ("outcome", None)])
                        self.assertEqual(observed[1].content["path"], role_path)
                        self.assertEqual(core_file.read_bytes(), rules)
                    prompt, = (request for request in sent if request.get("method") == "session/prompt")
                    self.assertEqual(await terminal_output.read(), wire({
                        "id": prompt["id"], "result": {"stopReason": "end_turn"},
                    }))
                    request_launch.assert_called_once()
                    process.stdin.close.assert_called_once_with()
                    process.wait.assert_awaited_once_with()
                    stop.assert_not_awaited()
                    return

                assert invocation is not None
                schema = _response_schema(AdvicePurpose.SPECIALIST_REVIEW, invocation.read_ids)

                def run():
                    model = None if fault == "default-profile" else choices["model"]
                    if fault == "no-effort-suffix":
                        model = choices["model"] + "-low"
                    effort = None
                    if fault == "configuration-effort":
                        effort = "medium"
                    elif not configure_defaults or fault == "no-effort-explicit":
                        effort = choices["thought_level"]
                    return run_antigravity_acp_advice(
                        invocation, executable=executable, model=model, effort=effort,
                        timeout_seconds=deadline, instructions="Review the excerpt.",
                        user_request="{}", output_schema=schema, required_sources=(target,),
                        on_submit=lambda: submissions.append(True), observer=observer,
                    )

                if fault in (None, "default-profile", "default-effort", "no-effort", "late-effort"):
                    result = await run()
                    self.assertEqual(result.response, {"response_text": "Consider pacing.", "cited_read_ids": ["r01", "r01"]})
                    usage, = (call.args[1] for call in observer.call_args_list if call.args[0] == "response_usage")
                    self.assertEqual(usage, {"provider": "antigravity", "call_id": invocation.call_id,
                                             "thread_id": _AGY_CONVERSATION, "turn_id": None,
                                             "input_tokens": None, "output_tokens": None})
                    receipt, = result.receipts
                    self.assertEqual((receipt.line_range, receipt.evidence), (target.line_range, "acp_same_turn"))
                    stop.assert_not_awaited()
                    if fault is None:
                        published = [(kind, body) for kind, body in (call.args for call in observer.call_args_list)
                                     if kind in ("raw_response", "source_read", "outcome")]
                        self.assertEqual([kind for kind, _ in published], ["raw_response", "source_read", "outcome"])
                        self.assertEqual(json.loads(published[0][1]["text"]), result.response)
                        source = published[1][1]
                        prompt = next(request for request in sent if request.get("method") == "session/prompt")
                        recorded, = (call.args[1] for call in observer.call_args_list if call.args[0] == "prompt")
                        self.assertEqual(set(prompt["params"]), {"sessionId", "prompt"})
                        supplied = json.loads(prompt["params"]["prompt"][0]["text"].rsplit("Expected response schema: ", 1)[1])
                        self.assertEqual((recorded["schema_mode"], recorded["schema"], supplied), ("host_validated", schema, schema))
                        self.assertEqual((source["session_id"], source["prompt_rpc_id"], source["message_id"],
                                          source["execution_id"], source["call_id"]),
                                         (_AGY_CONVERSATION, prompt["id"], "step-3", "call-0", invocation.call_id))
                        self.assertEqual(published[2][1]["status"], "completed")
                    if fault is None:
                        for reason, output in retired_outputs.items():
                            self.assertEqual(await output.read(), retired_events[reason])
                    profile, = (call.args[1] for call in observer.call_args_list
                                if call.args[0] == "thread_configuration" and call.args[1]["source"] != "session/update")
                    self.assertEqual(profile["source"], "session/set_config_option" if configure_defaults else "session/new")
                    if without_effort:
                        self.assertEqual(profile["model"], choices["model"])
                        self.assertNotIn("effort", profile)
                        self.assertEqual(sum(request.get("method") == "session/prompt" for request in sent), 1)
                    elif configure_defaults:
                        expected_profile = (("gemini-4-neon", "medium") if fault == "default-profile"
                                            else (choices["model"], "high"))
                        self.assertEqual((profile["model"], profile["effort"]), expected_profile)
                    if fault == "late-effort":
                        events = tuple(HistoryEvent(*call.args, ordinal=index)
                                       for index, call in enumerate(observer.call_args_list)
                                       if call.args[0] != "response_usage")
                        updates = [event for event in events if event.kind == "thread_configuration"
                                   and event.content.get("source") == "session/update"]
                        self.assertEqual([(event.content["effort_selector"], event.content.get("effort")) for event in updates],
                                         [("present", "medium"), ("present", "high"), ("absent", None)])
                        prompt, = (request for request in sent if request.get("method") == "session/prompt")
                        for event in updates:
                            self.assertEqual(
                                (event.content["session_id"], event.content["prompt_rpc_id"], event.content["call_id"]),
                                (_AGY_CONVERSATION, prompt["id"], invocation.call_id),
                            )
                        submitted = next(event for event in events if event.kind == "turn_submit_attempt")
                        final = next(event for event in events if event.kind == "raw_response")
                        self.assertLess(submitted.ordinal, updates[0].ordinal)
                        self.assertLess(updates[-1].ordinal, final.ordinal)
                        self.assertNotIn("effort", submitted.content)
                        observations = ResponseObservations(choices["model"], None)
                        for event in events:
                            observations.observe(event.kind, event.content)
                        self.assertIsNone(observations.finish(None).effort)
                        entry = HistoryEntry("record", 1, None, EXECUTION_SPECIALIST, "review", "", None,
                                             None, None, None, None, "completed", True, True, provider="antigravity")
                        detail = HistoryDetail(entry, None, None, events)
                        projection = detail_payload(detail)
                        metadata = {row["label"]: row["value"] for row in projection["execution_metadata"]}
                        self.assertEqual(metadata["마지막으로 보고된 스레드 추론 수준"],
                                         "추론 수준 선택 항목 없음 (session/update, 전송 후 관찰)")
                        page = event_payload(detail, updates[0].ordinal)
                        self.assertEqual((page["label"], page["content"]["effort"]), ("전송 후 관찰한 ACP 설정", "medium"))
                else:
                    with self.assertRaises(expected, msg=fault) as raised:
                        if fault == "cancel_after_read":
                            await asyncio.create_task(run())
                        else:
                            await run()
                    if rejected_profile:
                        self.assertEqual(raised.exception.code, rejected_profile)
                        self.assertNotIn("session/prompt", [request.get("method") for request in sent])
                        self.assertEqual(tuple(cwd.iterdir()), ())
                    if fault == "profile_drift":
                        self.assertEqual(raised.exception.code, "configuration")
                        self.assertFalse(any("result" in message for message in sent))
                        drift, = (call.args[1] for call in observer.call_args_list if call.args[0] == "thread_configuration"
                                  and call.args[1].get("source") == "session/update")
                        self.assertEqual((drift["session_id"], drift["effort"]), (_AGY_CONVERSATION, "high"))
                        self.assertEqual(observer.call_args.args[0], "outcome")
                    if fault == "response_before_reading":
                        self.assertEqual(raised.exception.code, "read_output")
                    if fault == "timeout_after_read":
                        self.assertEqual(raised.exception.timeout_seconds, deadline)
                        self.assertTrue(retired_events[fault])
                    boundary_failures = {
                        "changed_output": ("read_output", "AGY changed or truncated an approved source frame"),
                        "foreign_session": ("protocol", "AGY reported an unexpected ACP session"),
                        "previous_tool_completion": ("read_denied", "AGY updated an unbound or completed read"),
                        "uncorrelated_prompt": ("protocol", "AGY returned an unrelated ACP response"),
                        "progress_only": ("response", "AGY did not answer after completing the source reads"),
                    }
                    if fault in boundary_failures:
                        self.assertEqual((raised.exception.code, str(raised.exception)), boundary_failures[fault])
                    if fault in invalid_schema_fields:
                        self.assertEqual((raised.exception.code, str(raised.exception)),
                                         ("response", "AGY advisory response violates the Story schema"))
                        raw = [json.loads(body["text"]) for kind, body in (call.args for call in observer.call_args_list)
                               if kind == "raw_response"]
                        self.assertEqual(raw, invalid_wire)
                    stop.assert_awaited_once_with(process)
                    self.assertEqual(invocation.receipts, (), fault)
                    self.assertFalse(any(
                        kind == "source_read" or (kind == "raw_response" and fault not in invalid_schema_fields)
                        or (kind == "outcome" and body["status"] == "completed")
                        for kind, body in (call.args for call in observer.call_args_list)
                    ), fault)
            if configure_defaults:
                selected = [(request["params"]["configId"], request["params"]["value"]) for request in sent
                            if request.get("method") == "session/set_config_option"]
                expected_selections = [("mode", "plan")]
                if fault != "default-profile":
                    expected_selections.append(("model", choices["model"]))
                self.assertEqual(selected, expected_selections)
            self.assertEqual(submissions, [] if rejected_profile else [True], fault)

        large_path = self.root / large_source.path
        unreadable_path = self.root / unreadable_source.path
        large_path.write_bytes(large_content)
        unreadable_path.write_bytes(b"z" * 12_000 + b"\n")
        try:
            for fault in ("cancel_after_read", "timeout_after_read", None, "changed_output", "configuration", "profile_drift", "foreign_session",
                          "previous_tool_completion", "uncorrelated_prompt", "progress_only", "missing_terminal", "duplicate_terminal",
                          *invalid_schema_fields,
                          "response_before_reading", "timeout", "public_warning", "public_tool", "authentication",
                          "large_optional", "large_whole", "large_truncated", "early_source_failure",
                          "citation_overflow", "stale_before_submit",
                          "repeated_denied_page", "unclosed_denied_page", "default-profile", "default-effort",
                          "configuration-effort", "observe-options", "observe-no-effort", "observe-partial-effort", "observe-category-effort",
                           "observe-partial-group", "observe-duplicate-effort",
                          "observe-invalid-effort", "observe-omission", "observe-partial-model", "observe-alias",
                          "observe-timeout", "model-suffix",
                          "model-suffix-conflict", "no-effort", "late-effort", "no-effort-explicit", "no-effort-suffix",
                           "malformed-effort", "partial-model", "malformed-model-ack"):
                with TemporaryDirectory() as folder:
                    await exercise(Path(folder), fault)
        finally:
            large_path.unlink()
            unreadable_path.unlink()

    def _exercise_virtual_paging(self) -> None:
        from story_writing_agents.advisory_native_read import NativeVirtualSnapshot

        # Each physical line retains its terminator and UTF-8 bytes. The same
        # invocation can read several independent documents and disjoint ranges.
        first = "가나다".encode() * 40 + b"\r\n"
        middle = b"PRIVATE-GAP\n"
        third = b"third\n"
        saved_path = "saved/" + _MANUSCRIPT_PATH
        content = first + middle + third
        pages = first * 3 + third
        with NativeReadInvocation.capture_virtual((
            NativeVirtualSnapshot(saved_path, content, 1, 1, writer_selected=True),
            NativeVirtualSnapshot(saved_path, content, 3, 3, writer_selected=True),
            NativeVirtualSnapshot("outline/draft", pages),
            NativeVirtualSnapshot("outline/rules", b"rule one\n"),
        ), max_output_utf8_bytes=850) as native:
            sources = native.approved_sources
            self.assertEqual([item.reference.path for item in sources],
                             [saved_path, saved_path, "outline/draft", "outline/rules"])
            self.assertEqual(len(native.read_ids), 64)
            requests = iter(native.read_ids)

            def serve(source, span=None):
                request = NativeReadRequest(next(requests), source.source_id, span)
                header, body = native.serve(request).split("\n", 1)
                return request, json.loads(header), body.encode()

            with self.assertRaisesRegex(ValueError, "approved source range"):
                serve(sources[0], ArtifactLineRange(1, 3))
            _, first_header, first_body = serve(sources[0])
            _, third_header, third_body = serve(sources[1], ArtifactLineRange(3, 3))
            _, rule_header, rule_body = serve(sources[3])
            self.assertEqual((first_body, third_body, rule_body), (first, third, b"rule one\n"))
            self.assertNotIn(middle, first_body + third_body)
            self.assertEqual((first_header["start"], third_header["start"]), (1, 3))
            self.assertEqual(first_header["sha256"], third_header["sha256"])
            self.assertNotEqual(first_header["sha256"], rule_header["sha256"])
            request, header, body = serve(sources[2], ArtifactLineRange(1, 4))
            self.assertEqual(header["status"], "partial")
            self.assertEqual((header["requested_start"], header["requested_end"]), (1, 4))
            self.assertEqual((header["start"], header["end"], header["next_line"]), (1, 1, 2))
            self.assertEqual(header["limit_reason"], "return_byte_limit")
            self.assertEqual(body, first)
            self.assertEqual(header["sha256"], hashlib.sha256(pages).hexdigest())
            all_bytes = body
            next_line = header["next_line"]
            while next_line is not None:
                _, header, body = serve(sources[2], ArtifactLineRange(next_line, 4))
                self.assertEqual(header["sha256"], hashlib.sha256(pages).hexdigest())
                all_bytes += body
                next_line = header["next_line"]
            self.assertEqual(all_bytes, pages)
            self.assertEqual(header["status"], "complete")
            with self.assertRaisesRegex(ValueError, "already consumed"):
                native.serve(request)

        with NativeReadInvocation.capture_virtual((
            NativeVirtualSnapshot("outline/draft", b"x" * 1000 + b"\n"),
        ), max_output_utf8_bytes=850) as native:
            with self.assertRaisesRegex(ValueError, "complete original line"):
                native.serve(NativeReadRequest(native.read_ids[0], native.approved_sources[0].source_id))

        # Exhaust the *aggregate* transport bound without assuming how much
        # metadata fits per page. Previously completed body bytes remain exact.
        large = (b"a" * 40000 + b"\n") * 6
        with NativeReadInvocation.capture_virtual((
            NativeVirtualSnapshot("outline/draft", large),
        ), max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES) as native:
            source, = native.approved_sources
            for index, read_id in enumerate(native.read_ids[:3]):
                value = native.serve(NativeReadRequest(read_id, source.source_id, ArtifactLineRange(1, 2)))
                self.assertEqual(value.split("\n", 1)[1].encode(), large[:80002])
            with self.assertRaisesRegex(ValueError, "aggregate output limit"):
                native.serve(NativeReadRequest(native.read_ids[3], source.source_id, ArtifactLineRange(3, 3)))

    def test_exact_request_is_one_use_even_when_delivery_validation_fails(self) -> None:
        references = (
            ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(1, 1)),
            ArtifactReference(_CORE_PATH),
        )
        invalid_requests = (
            tuple(reversed(references)),
            references[:1],
            references + (references[-1],),
            references
            + (ArtifactReference(_MANUSCRIPT_PATH, ArtifactLineRange(2, 2)),),
        )
        authorization = self.capture("request_shapes", references)
        for ordinal, requested in enumerate(invalid_requests, start=1):
            capability = self.authorize(
                authorization,
                f"bad_{ordinal}",
                ordinal,
            )
            with _expect_error(
                self,
                ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
            ):
                self.repository.deliver_authorized_references(capability, requested)
            with _expect_error(
                self,
                ReferenceAuthorizationErrorCode.CAPABILITY_CONSUMED,
            ):
                self.repository.deliver_authorized_references(capability, references)
        history = self.repository.inspect_reference_operation("request_shapes")
        assert history is not None
        self.assertEqual(
            tuple(
                tuple(event.invocation_state for event in events)
                for events in history.invocation_events
            ),
            (
                (
                    ReferenceInvocationState.AUTHORIZED,
                    ReferenceInvocationState.TERMINATED,
                ),
            )
            * len(invalid_requests),
        )
        self.assertTrue(
            all(
                events[-1].outcome
                is ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH
                for events in history.invocation_events
            )
        )
        self.repository.finish_reference_operation(
            authorization,
            outcome=ReferenceAuthorizationErrorCode.WORKFLOW_FAILURE,
        )

    def test_cross_operation_repository_forged_and_closed_handles_fail_coded(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("owners", requested)
        other_repository = WritingArtifactRepository(self.root)
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
        ):
            other_repository.authorize_reference_invocation(
                authorization,
                _correlation("owners", "other", 1),
            )
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
        ):
            self.repository.authorize_reference_invocation(
                authorization,
                _correlation("different", "wrong_operation", 1),
            )

        forged = ReadCapability(
            authorization,
            _correlation("owners", "forged", 1),
            capability_id="f" * 32,
            authorized_references=authorization.authorized_references,
            owner=object(),
        )
        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.CORRELATION_MISMATCH,
        ):
            self.repository.deliver_authorized_references(forged, requested)

        capability = self.authorize(authorization, "closed", 1)
        authorization.close()
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            self.repository.deliver_authorized_references(capability, requested)

        request = NativeReadRequest("r01", "s01", ArtifactLineRange(2, 2))
        for scenario in (
            "stdout-only", "truncated", "foreign", "different-stdout", "duplicate", "malformed-exit"
        ):
            with NativeReadInvocation.capture(
                self.repository, requested, max_output_utf8_bytes=1024
            ) as native:
                stream = CodexNativeReadStream(native)
                full_output = native.serve(request)
                self._observe_completed_native_read(
                    stream,
                    request,
                    full_output[:-1] if scenario == "different-stdout" else full_output,
                    exit_code=False if scenario == "malformed-exit" else 0,
                )
                if scenario != "stdout-only":
                    witness_call_id = "0" * 32 if scenario == "foreign" else native.call_id
                    witness_output = full_output[:-1] if scenario == "truncated" else full_output
                    for _ in range(2 if scenario == "duplicate" else 1):
                        stream.observe_model_delivery(
                            call_id=witness_call_id,
                            execution_id="item_1",
                            output_utf8=witness_output.encode("utf-8"),
                        )
                stream.finish(0)
            self.assertEqual(native.receipts, (), scenario)

        for scenario in (
            "stdout-only", "truncated-terminal", "truncated-witness", "different-witness",
            "foreign-conversation", "wrong-step", "command-mismatch",
        ):
            with NativeReadInvocation.capture(
                self.repository, requested, max_output_utf8_bytes=1024
            ) as native:
                agy = AntigravityNativeReadStream(native, **_AGY_STARTUP)
                tool_output = _AGY_COMMAND_OUTPUT + agy.serve(request)
                completion_request = (
                    replace(request, line_range=ArtifactLineRange(1, 1))
                    if scenario == "command-mismatch" else request
                )
                self._observe_completed_antigravity_read(
                    agy,
                    request,
                    tool_output[:-1] if scenario == "truncated-terminal" else tool_output,
                    completion_request=completion_request,
                )
                if scenario != "stdout-only":
                    agy.observe_model_delivery(
                        call_id=native.call_id,
                        conversation_id="foreign" if scenario == "foreign-conversation" else _AGY_CONVERSATION,
                        step_index=_AGY_STEP + 1 if scenario == "wrong-step" else _AGY_STEP,
                        output={
                            "truncated-witness": tool_output[:-1],
                            "different-witness": tool_output.replace("beta", "BETA", 1),
                        }.get(scenario, tool_output),
                    )
                agy.finish(0)
            self.assertEqual(native.receipts, (), f"Antigravity {scenario}")

        for scenario in (
            "stdout-only", "truncated-witness", "wrong-model-call", "missing-response-id",
            "wrapped-truncated", "wrapped-extra-key", "wrapped-duplicate", "wrapped-rejected",
            "wrapped-surrogate", "wrapped-overflow", "wrapped-nonjson",
            "indexed-extra", "indexed-nested", "indexed-rejected", "indexed-label-unmatched", "indexed-truncated", "indexed-forged", "indexed-missing-response",
            "indexed-duplicate-output", "indexed-foreign-call", "indexed-unfinished",
        ):
            with NativeReadInvocation.capture(
                self.repository, requested, max_output_utf8_bytes=1024
            ) as app_native:
                app_native._bind_stream()
                executor = CodexReadExecutor(app_native)
                executor.bind_thread(_CODEX_THREAD)
                start = self._codex_read_rpc(executor, request)
                uri = start["cwd"]
                folder, no_read = executor._dispatch("fs/readDirectory", {"path": uri}, initializing=False)
                self.assertEqual((folder, no_read), ({"entries": []}, None))
                denied_rpc = (
                    ("fs/getMetadata", {"path": str(self.root)}),
                    ("fs/readDirectory", {"path": f"{uri}/manuscript"}),
                    ("fs/readFile", {"path": f"{uri}/seed.md"}),
                    ("fs/writeFile", {"path": f"{uri}/seed.md"}),
                    ("process/start", {**start, "cwd": str(self.root)}),
                    ("process/start", {**start, "argv": ["/bin/zsh", "-c", "printf fixture"]}),
                    ("process/start", {**start, "argv": [*start["argv"], "extra"]}),
                    ("process/start", {**start, "metadata": {**start["metadata"], "threadId": "other-thread"}}),
                    ("process/start", {**start, "argv": ["/bin/zsh", "-c", "./story-read r02 s02"]}),
                    ("process/start", {**start, "argv": ["/bin/zsh", "-c", "./story-read r03 s01 99 99"]}),
                )
                for method, params in denied_rpc:
                    self.assertEqual(executor._dispatch(method, params, initializing=False), (None, None), method)
                self.assertIsNone(executor.admitted_read(_CODEX_EXECUTION))
                _, read = executor._dispatch("process/start", start, initializing=False)
                assert read is not None
                model_output = {"stdout-only": None, "truncated-witness": read.stdout[:-1]}.get(scenario, read.stdout)
                if scenario.startswith(("wrapped-", "indexed-")):
                    envelope = {
                        "chunk_id": "df3a2b", "wall_time_seconds": 0.000007875,
                        "exit_code": 0, "original_token_count": 47,
                        "output": read.stdout[:-1] if scenario == "wrapped-truncated" else read.stdout,
                    }
                    if scenario == "wrapped-extra-key":
                        envelope["truncated"] = True
                    model_output = json.dumps(envelope)
                    if scenario == "wrapped-duplicate":
                        model_output = '{"output":"other",' + model_output[1:]
                    elif scenario == "wrapped-surrogate":
                        model_output = '{"output":"\\ud800"}'
                    elif scenario == "wrapped-overflow":
                        model_output = '{"wall_time_seconds":1e400}'
                    elif scenario == "wrapped-nonjson":
                        model_output = "clipped/non-JSON exec result"
                    elif scenario == "wrapped-rejected":
                        model_output = json.dumps({"status": "rejected", "value": envelope})
                if scenario.startswith("indexed-"):
                    wrapper = {"read": 1, "result": {"status": "fulfilled", "value": envelope}}
                    if scenario == "indexed-extra":
                        wrapper["extra"] = True
                    elif scenario == "indexed-nested":
                        wrapper["result"] = {"status": "fulfilled", "value": wrapper["result"]}
                    elif scenario == "indexed-rejected":
                        wrapper["result"]["status"] = "rejected"
                    elif scenario == "indexed-truncated":
                        envelope["output"] = read.stdout[:-1]
                    if scenario == "indexed-forged":
                        envelope["output"] = read.stdout + "Forged appended content"
                    model_output = json.dumps(wrapper)
                observed_history = []
                witness = self._read_advisory_stdio(
                    app_native,
                    executor,
                    read,
                    model_output=model_output,
                    model_call_id="other-model-call" if scenario in ("wrong-model-call", "indexed-foreign-call") else "model-call",
                    response_id=None if scenario in ("missing-response-id", "indexed-missing-response") else "followup-response",
                    observer=lambda kind, content: observed_history.append((kind, content)),
                    completion_overrides={"status": "inProgress", "exitCode": None} if scenario == "indexed-unfinished" else None,
                    model_frames=([{"type": "input_text", "text": json.dumps({"read": label, "result": {
                        "status": "fulfilled", "value": {**envelope, "output": "No matching complete host stdout"}}})}
                        for label in (0, -1, "source-label", None, {"source": "untrusted"}, True, [1], 1.5)]
                        if scenario == "indexed-label-unmatched" else [{ "type": "input_text", "text": model_output},
                                   {"type": "input_text", "text": json.dumps({**wrapper, "read": 2})
                                    if scenario == "indexed-duplicate-output" else model_output}]
                                  if scenario == "indexed-duplicate-output" else None),
                )
                if scenario == "indexed-duplicate-output":
                    with self.assertRaises(RuntimeError):
                        asyncio.run(witness)
                elif scenario == "indexed-unfinished":
                    with self.assertRaisesRegex(RuntimeError, "completion evidence did not match"):
                        asyncio.run(witness)
                elif scenario in ("wrong-model-call", "indexed-foreign-call"):
                    with self.assertRaisesRegex(RuntimeError, "no matching call"):
                        asyncio.run(witness)
                elif scenario in ("wrapped-duplicate", "wrapped-surrogate", "wrapped-overflow"):
                    with self.assertRaises(ValueError):
                        asyncio.run(witness)
                    self.assertEqual(observed_history[-1][1]["status"], "failed")
                elif scenario in ("missing-response-id", "indexed-missing-response"):
                    with self.assertRaisesRegex(RuntimeError, "response identity is invalid"):
                        asyncio.run(witness)
                else:
                    asyncio.run(witness)
                    app_native._record_native_outcome(success=True)
                if scenario not in ("missing-response-id", "indexed-missing-response", "indexed-duplicate-output"):
                    self.assertNotIn("source_read", [kind for kind, _ in observed_history], scenario)
                if scenario != "indexed-duplicate-output":
                    self.assertNotIn("source_delivery", [kind for kind, _ in observed_history], scenario)
            self.assertEqual(app_native.receipts, (), scenario)

        # The exact model answer survives rejection by the existing native response validator.
        with NativeReadInvocation.capture(self.repository, requested, max_output_utf8_bytes=1024) as invalid_answer:
            invalid_answer._bind_stream()
            executor = CodexReadExecutor(invalid_answer)
            executor.bind_thread(_CODEX_THREAD)
            _, read = executor._dispatch("process/start", self._codex_read_rpc(executor, request), initializing=False)
            assert read is not None
            events = []
            raw = '{ "message": 42 }'
            nested_input = "fixture"
            for _ in range(550):
                nested_input = [nested_input]
            with self.assertRaisesRegex(RuntimeError, "violates its schema"):
                asyncio.run(self._read_advisory_stdio(
                    invalid_answer, executor, read, model_output=read.stdout, raw_answer=raw,
                    tool_input=nested_input,
                    observer=lambda kind, content: events.append((kind, content)),
                ))
            tool_call, = (content for kind, content in events if kind == "tool_call")
            self.assertEqual(json.dumps(tool_call["input"]), json.dumps(nested_input))
            self.assertEqual([value["text"] for kind, value in events if kind == "raw_response"], [raw])
            self.assertEqual([value for kind, value in events if kind == "outcome" and value["stage"] == "response_validation"], [{
                "status": "failed", "stage": "response_validation", "error": "RuntimeError",
            }])
        self.assertEqual(invalid_answer.receipts, ())

    def test_retry_uses_new_capability_and_same_captured_snapshot(self) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("retry", requested)
        first = self.authorize(authorization, "z_retry", 1, attempt=1)
        first_delivery = self.repository.deliver_authorized_references(first, requested)
        first_contents = first_delivery.contents
        first_delivery.close()
        self.repository.terminate_reference_invocation(
            first,
            ReferenceAuthorizationErrorCode.PROVIDER_FAILURE,
        )

        second = self.authorize(authorization, "a_retry", 2, attempt=2)
        second_contents = self.accept_invocation(second, requested)
        self.assertNotEqual(first.capability_id, second.capability_id)
        self.assertRegex(first.capability_id, r"[0-9a-f]{32}")
        self.assertRegex(second.capability_id, r"[0-9a-f]{32}")
        self.assertEqual(first_contents, second_contents)
        self.repository.finish_reference_operation(authorization, outcome=None)

        history = self.repository.inspect_reference_operation("retry")
        assert history is not None
        self.assertEqual(
            tuple(
                events[0].correlation.invocation_id
                for events in history.invocation_events
                if events[0].correlation is not None
            ),
            ("z_retry", "a_retry"),
        )
        self.assertNotIn(first.capability_id, repr(history))
        self.assertNotIn(second.capability_id, repr(history))

    def test_gap_duplicate_and_illegal_transitions_fail_without_acceptance(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        premature = self.capture("premature", requested)
        with _expect_error(self, ReferenceAuthorizationErrorCode.INVALID_TRANSITION):
            self.repository.finish_reference_operation(premature, outcome=None)
        premature_history = self.repository.inspect_reference_operation("premature")
        assert premature_history is not None
        self.assertIs(
            premature_history.operation_events[-1].outcome,
            ReferenceAuthorizationErrorCode.INVALID_TRANSITION,
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            premature.authorized_references

        authorization = self.capture("illegal", requested)
        first = self.authorize(authorization, "first", 1)
        with _expect_error(self, ReferenceAuthorizationErrorCode.INVALID_TRANSITION):
            self.authorize(authorization, "gap", 3)
        with _expect_error(self, ReferenceAuthorizationErrorCode.INVALID_TRANSITION):
            self.repository.record_reference_result_received(first)
        self.repository.terminate_reference_invocation(
            first,
            ReferenceAuthorizationErrorCode.CANCELLED,
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.INVALID_TRANSITION):
            self.repository.terminate_reference_invocation(
                first,
                ReferenceAuthorizationErrorCode.CANCELLED,
            )
        with _expect_error(self, ReferenceAuthorizationErrorCode.EVIDENCE_CORRUPT):
            self.authorize(authorization, "first", 2)
        self.repository.finish_reference_operation(
            authorization,
            outcome=ReferenceAuthorizationErrorCode.CANCELLED,
        )


class ReferenceDriftAndLifetimeTests(ReferenceRepositoryTestCase):
    def test_source_only_hash_replacement_and_deletion_drift_fail_closed(
        self,
    ) -> None:
        path = "manuscript/older draft 世界.md"
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        original = b"source-only marker\n"
        target.write_bytes(original)
        requested = (ArtifactReference(path),)

        changed = self.capture("source_only_hash_drift", requested)
        changed_capability = self.authorize(changed, "invoke", 1)
        target.write_bytes(b"changed source-only marker\n")
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.deliver_authorized_references(
                changed_capability,
                requested,
            )
        self.repository.finish_reference_operation(
            changed,
            outcome=ReferenceAuthorizationErrorCode.DRIFT,
        )

        target.write_bytes(original)
        replaced = self.capture("source_only_replacement_drift", requested)
        replaced_capability = self.authorize(replaced, "invoke", 1)
        replacement = target.with_name("replacement.md")
        replacement.write_bytes(original)
        os.replace(replacement, target)
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.deliver_authorized_references(
                replaced_capability,
                requested,
            )
        self.repository.finish_reference_operation(
            replaced,
            outcome=ReferenceAuthorizationErrorCode.DRIFT,
        )

        deleted = self.capture("source_only_deletion_drift", requested)
        target.unlink()
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.revalidate_reference_operation(
                deleted,
                checkpoint="before_provider",
            )

    def test_drift_before_delivery_terminates_invocation_without_refresh(self) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("delivery_drift", requested)
        capability = self.authorize(authorization, "invoke", 1)
        (self.root / _MANUSCRIPT_PATH).write_bytes(b"changed")
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.deliver_authorized_references(capability, requested)
        history = self.repository.inspect_reference_operation("delivery_drift")
        assert history is not None
        self.assertEqual(
            history.invocation_events[0][-1].invocation_state,
            ReferenceInvocationState.TERMINATED,
        )
        self.assertIs(
            history.invocation_events[0][-1].outcome,
            ReferenceAuthorizationErrorCode.DRIFT,
        )

    def test_same_bytes_physical_replacement_and_hardlink_are_drift(self) -> None:
        requested = (ArtifactReference(_CORE_PATH),)
        authorization = self.capture("replacement_drift", requested)
        capability = self.authorize(authorization, "invoke", 1)
        target = self.root / _CORE_PATH
        replacement = target.with_name("replacement.md")
        replacement.write_bytes(self.core_bytes)
        os.replace(replacement, target)
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.deliver_authorized_references(capability, requested)

        hardlink_authorization = self.capture("hardlink_drift", requested)
        hardlink_capability = self.authorize(
            hardlink_authorization,
            "invoke",
            1,
        )
        os.link(target, target.with_name("additional-link.md"))
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.deliver_authorized_references(
                hardlink_capability,
                requested,
            )

    def test_drift_at_invocation_acceptance_and_final_acceptance_fails_closed(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("accept_drift", requested)
        capability = self.authorize(authorization, "invoke", 1)
        delivery = self.repository.deliver_authorized_references(capability, requested)
        self.assertEqual(delivery.contents, (self.manuscript_bytes,))
        delivery.close()
        self.repository.record_reference_result_received(capability)
        (self.root / _MANUSCRIPT_PATH).write_bytes(b"changed")
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.accept_reference_invocation(capability)
        self.repository.finish_reference_operation(
            authorization,
            outcome=ReferenceAuthorizationErrorCode.WORKFLOW_FAILURE,
        )
        history = self.repository.inspect_reference_operation("accept_drift")
        assert history is not None
        self.assertIs(
            history.operation_events[-1].operation_state,
            ReferenceOperationState.TERMINATED,
        )

        second = pristine_initialized_workspace(self).root
        repository = WritingArtifactRepository(second)
        repository.commit_consensus(
            output_path="part-01/seed.md",
            candidate="stable",
            core_updates={},
            session_id="session",
            debate_id="seed",
            revision_id="r0",
            candidate_author_agent_id=EXECUTION_SPECIALIST,
        )
        ref = ArtifactReference(_MANUSCRIPT_PATH)
        auth = repository.capture_reference_authorization(
            operation_id="final_drift",
            batch=_reference_batch(ref),
        )
        assert auth is not None
        cap = repository.authorize_reference_invocation(
            auth,
            _correlation("final_drift", "invoke", 1),
        )
        delivered = repository.deliver_authorized_references(cap, (ref,))
        delivered.close()
        repository.record_reference_result_received(cap)
        repository.accept_reference_invocation(cap)
        (second / _MANUSCRIPT_PATH).write_bytes(b"changed")
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            repository.finish_reference_operation(auth, outcome=None)
        final_history = repository.inspect_reference_operation("final_drift")
        assert final_history is not None
        self.assertIs(
            final_history.operation_events[-1].outcome,
            ReferenceAuthorizationErrorCode.DRIFT,
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            auth.authorized_references

    def test_operation_checkpoint_drift_terminates_and_closes(self) -> None:
        authorization = self.capture("checkpoint")
        (self.root / _MANUSCRIPT_PATH).unlink()
        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.revalidate_reference_operation(
                authorization,
                checkpoint="before_provider",
            )
        history = self.repository.inspect_reference_operation("checkpoint")
        assert history is not None
        self.assertIs(
            history.operation_events[-1].outcome,
            ReferenceAuthorizationErrorCode.DRIFT,
        )
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            authorization.authorized_references

    def test_growth_past_default_limit_is_drift_and_new_capture_is_coded(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("oversize_growth", requested)
        os.truncate(
            self.root / _MANUSCRIPT_PATH,
            MAX_VIEWER_UTF8_BYTES + 1,
        )

        with _expect_error(self, ReferenceAuthorizationErrorCode.DRIFT):
            self.repository.revalidate_reference_operation(
                authorization,
                checkpoint="before_provider",
            )
        growth_history = self.repository.inspect_reference_operation("oversize_growth")
        assert growth_history is not None
        self.assertEqual(
            tuple(event.operation_state for event in growth_history.operation_events),
            (
                ReferenceOperationState.REQUESTED,
                ReferenceOperationState.CAPTURED,
                ReferenceOperationState.TERMINATED,
            ),
        )
        self.assertIs(
            growth_history.operation_events[-1].outcome,
            ReferenceAuthorizationErrorCode.DRIFT,
        )

        with _expect_error(
            self,
            ReferenceAuthorizationErrorCode.READ_LIMIT_EXCEEDED,
        ):
            self.repository.capture_reference_authorization(
                operation_id="oversize_capture",
                batch=_reference_batch(*requested),
            )
        capture_history = self.repository.inspect_reference_operation(
            "oversize_capture"
        )
        assert capture_history is not None
        self.assertEqual(
            tuple(event.operation_state for event in capture_history.operation_events),
            (
                ReferenceOperationState.REQUESTED,
                ReferenceOperationState.TERMINATED,
            ),
        )
        self.assertIs(
            capture_history.operation_events[-1].outcome,
            ReferenceAuthorizationErrorCode.READ_LIMIT_EXCEEDED,
        )

    def test_delivery_and_authorization_hide_serialize_close_and_race_atomically(
        self,
    ) -> None:
        requested = (ArtifactReference(_MANUSCRIPT_PATH),)
        authorization = self.capture("lifetime", requested)
        capability = self.authorize(authorization, "invoke", 1)
        delivery = self.repository.deliver_authorized_references(capability, requested)
        self.assertEqual(
            repr(authorization), "ReferenceAuthorization(<content hidden>)"
        )
        self.assertEqual(repr(capability), "ReadCapability(<content hidden>)")
        self.assertEqual(repr(delivery), "ArtifactReferenceDelivery(<content hidden>)")
        for value, message in (
            (authorization, "ReferenceAuthorization cannot be serialized"),
            (capability, "ReadCapability cannot be serialized"),
            (delivery, "ArtifactReferenceDelivery cannot be serialized"),
        ):
            with self.subTest(value=type(value).__name__):
                with self.assertRaisesRegex(TypeError, message):
                    pickle.dumps(value)
        with delivery:
            self.assertEqual(delivery.contents, (self.manuscript_bytes,))
        delivery.close()
        with _expect_error(self, ReferenceAuthorizationErrorCode.CLOSED):
            delivery.contents

        outcomes: list[object] = []
        for index in range(24):
            auth = self.capture(f"race_{index}")
            barrier = threading.Barrier(2)

            def read_snapshot() -> None:
                barrier.wait()
                try:
                    outcomes.append(
                        auth.delivery_snapshot(
                            self.repository._reference_authorization_owner
                        )[1]
                    )
                except ReferenceAuthorizationError as exc:
                    outcomes.append(exc.code)

            thread = threading.Thread(target=read_snapshot)
            thread.start()
            barrier.wait()
            auth.close()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        self.assertTrue(outcomes)
        self.assertTrue(
            all(
                outcome == (self.manuscript_bytes,)
                or outcome is ReferenceAuthorizationErrorCode.CLOSED
                for outcome in outcomes
            )
        )


class ReferenceConcurrencyTests(ReferenceRepositoryTestCase):
    def test_duplicate_operation_and_invocation_serialize_without_deadlock(
        self,
    ) -> None:
        batch = _reference_batch(ArtifactReference(_MANUSCRIPT_PATH))
        repositories = (
            WritingArtifactRepository(self.root),
            WritingArtifactRepository(self.root),
        )
        barrier = threading.Barrier(2)
        results: list[object] = []

        def capture(repository: WritingArtifactRepository) -> None:
            barrier.wait()
            try:
                results.append(
                    repository.capture_reference_authorization(
                        operation_id="concurrent",
                        batch=batch,
                    )
                )
            except ReferenceAuthorizationError as exc:
                results.append(exc.code)

        threads = [
            threading.Thread(target=capture, args=(repo,)) for repo in repositories
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(
            sum(type(result) is ReferenceAuthorization for result in results),
            1,
        )
        self.assertEqual(
            results.count(ReferenceAuthorizationErrorCode.EVIDENCE_CORRUPT),
            1,
        )
        for result in results:
            if type(result) is ReferenceAuthorization:
                result.close()

        authorization = self.capture("invocation_race")
        correlation = _correlation("invocation_race", "same", 1)
        barrier = threading.Barrier(2)
        invocation_results: list[object] = []

        def authorize() -> None:
            barrier.wait()
            try:
                invocation_results.append(
                    self.repository.authorize_reference_invocation(
                        authorization,
                        correlation,
                    )
                )
            except ReferenceAuthorizationError as exc:
                invocation_results.append(exc.code)

        threads = [threading.Thread(target=authorize) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(
            sum(type(result) is ReadCapability for result in invocation_results),
            1,
        )
        self.assertEqual(
            invocation_results.count(
                ReferenceAuthorizationErrorCode.INVALID_TRANSITION
            ),
            1,
        )
        for result in invocation_results:
            if type(result) is ReadCapability:
                self.repository.terminate_reference_invocation(
                    result,
                    ReferenceAuthorizationErrorCode.CANCELLED,
                )
        self.repository.finish_reference_operation(
            authorization,
            outcome=ReferenceAuthorizationErrorCode.CANCELLED,
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
