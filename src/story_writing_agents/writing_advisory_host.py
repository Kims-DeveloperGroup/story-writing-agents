"""Run an admitted Story advice request outside the command session lock."""

from __future__ import annotations

from asyncio import CancelledError
from collections.abc import Awaitable, Callable, Mapping
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path

from .agents import LEAD_ORCHESTRATOR
from .errors import AdvisoryResponseTimeout
from .provider_adapter import AgentExecutionProfile
from .workspace.session_artifact_binding import SessionArtifactBinding
from .writing_advice import (
    AdviceEvidenceFailure,
    AdviceFeatureUnavailable,
    AdviceMessage,
    AdviceProviderBinding,
    AdviceProviderRejection,
    AdvicePurpose,
    AdviceRuntimeUnavailable,
    AdviceSourceFailure,
    AdviceStale,
    AdviceUnavailable,
    WritingAdviceService,
)
from .writing_advisory_continuation import WritingAdvisoryContinuation, WritingAdvisoryTurn
from .writing_advisory_history import AdvisoryConversationStore, AdvisoryHistoryError, AdvisoryHistoryTurn, AdvisoryPendingTurn
from .writing_artifacts.references import ArtifactContentSnapshot, ArtifactLineRange
from .writing_document_host import open_session_writing_documents
from .writing_history import HistoryDisposition, HistoryRecording, HistoryWarning, WritingHistoryStore
from .writing_response_metadata import ResponseMetadata
from .writing_request_progress import without_request_acceptance
from .writing_commands import (
    AdvisoryClaim,
    AdvisoryJob,
    AskSpecialist,
    AskTextSpecialist,
    CommandDecision,
    CommandResult,
    CommandStatus,
    DecisionChoice,
    DocumentRevision,
    ReviewDocument,
    WritingArguments,
    WritingCommandSession,
    WritingWarningAcknowledgements,
)


RunWritingAdvice = Callable[[Awaitable[AdviceMessage], str], Awaitable[AdviceMessage]]


@dataclass(frozen=True, slots=True)
class AdvisoryCommandOutcome:
    """A command outcome and its passive response, scoped to the resulting request ID."""

    result: CommandResult
    advice: AdviceMessage | None = None
    recorded_advice: AdvisoryHistoryTurn | None = None
    history_warnings: tuple[HistoryWarning, ...] = ()
    history_record_id: str | None = None
    history_started: bool = False
    response_metadata: ResponseMetadata | None = None


@dataclass(frozen=True, slots=True)
class _SessionAdviceSources:
    """Read an exact saved snapshot while the bound repository lease is active."""

    binding: SessionArtifactBinding

    def read_current(self, paths: tuple[str, ...]) -> tuple[ArtifactContentSnapshot, ...]:
        with self.binding.open_ready_resources() as access:
            return access.repository.read_current(paths)


@dataclass(frozen=True, slots=True)
class AdvisoryConversationRequest:
    conversation_id: str
    request_id: str | None = None
    prior_review_id: str | None = None
    retry_of_request_id: str | None = None


class WritingAdvisoryHost:
    """Explicit v3 composition for synchronous preflight and asynchronous advice."""

    def __init__(
        self,
        commands: WritingCommandSession,
        service: WritingAdviceService,
        *,
        binding: SessionArtifactBinding | None = None,
        history: AdvisoryConversationStore | None = None,
        trace_history: WritingHistoryStore | None = None,
        trace_profiles: Mapping[str, AdviceProviderBinding] | None = None,
    ) -> None:
        self._commands = commands
        self._service = service
        self._binding = binding
        self._history = history
        self._trace_history = trace_history
        self._trace_profiles = trace_profiles or {}
        self._connection = WritingAdvisoryContinuation()
        self._conversation_id: str | None = None
        self._pending_conversation: tuple[str, AdvisoryConversationRequest] | None = None
        self._pending_lead: tuple[str, str, HistoryRecording] | None = None

    @classmethod
    def open_session(
        cls,
        binding: SessionArtifactBinding,
        profiles: Mapping[str, AgentExecutionProfile],
        *,
        codex_executable: Path | None,
        antigravity_executable: Path | None = None,
        language_by_agent: Mapping[str, str],
        timeout_seconds: float,
        on_opened: Callable[[str, DocumentRevision], None] | None = None,
        on_saved: Callable[[str, DocumentRevision], str | None] | None = None,
        history: AdvisoryConversationStore | None = None,
        trace_history: WritingHistoryStore | None = None,
        acknowledgements: WritingWarningAcknowledgements | None = None,
    ) -> WritingAdvisoryHost:
        """Use the workspace's resolved provider choices for explicit advice."""
        bindings = {
            agent_id: AdviceProviderBinding(
                provider=profile.provider,
                executable=(codex_executable if profile.provider == "codex" else
                            antigravity_executable if profile.provider == "antigravity" else None),
                model=profile.model,
                timeout_seconds=timeout_seconds,
                language=language_by_agent.get(agent_id),
                effort=profile.effort,
            )
            for agent_id, profile in profiles.items()
        }
        commands = open_session_writing_documents(
            binding, allow_advice=True, on_opened=on_opened, on_saved=on_saved,
            acknowledgements=acknowledgements,
        )
        return cls(
            commands, WritingAdviceService(_SessionAdviceSources(binding), bindings=bindings),
            binding=binding, history=history, trace_history=trace_history, trace_profiles=bindings,
        )

    def adopt_execution(self, prepared: WritingAdvisoryHost) -> None:
        """Install prepared provider values when no command is executing.

        The original host retains warning decisions and command acknowledgements.
        A new provider connection uses the new settings on its next request.
        """
        self._service = prepared._service
        self._trace_profiles = prepared._trace_profiles
        previous = self._connection
        self._connection = WritingAdvisoryContinuation()
        self._conversation_id = None
        previous.close()

    async def submit(
        self, arguments: WritingArguments, *, run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        blocked = self._admission_block(arguments)
        if blocked is not None:
            return AdvisoryCommandOutcome(blocked)
        return await self._resolve(self._commands.begin(arguments), run_advice)

    def _admission_block(self, arguments: WritingArguments) -> CommandResult | None:
        if type(arguments) is AskTextSpecialist and arguments.sources:
            return CommandResult(
                CommandStatus.NEEDS_INPUT,
                message="참조 없는 질문을 사용하려면 선택한 참조를 먼저 해제하세요.",
            )
        if isinstance(arguments, (AskSpecialist, ReviewDocument)):
            profile = self._trace_profiles.get(arguments.agent_id)
            provider_for = getattr(self._service, "provider_for", None)
            provider = provider_for(arguments.agent_id) if callable(provider_for) else None
            if type(provider) is not str:
                provider = profile.provider if profile is not None else None
            if provider == "antigravity":
                return CommandResult(
                    CommandStatus.NEEDS_INPUT,
                    message="AGY는 원고 기반 질문, 검토 또는 이어 묻기를 지원하지 않습니다. "
                            "참조 없는 별도 질문을 사용하거나 공급자를 직접 변경하세요.",
                )
        return None

    async def submit_in_conversation(
        self,
        arguments: AskSpecialist | ReviewDocument,
        request: AdvisoryConversationRequest,
        *,
        run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        if not isinstance(arguments, (AskSpecialist, ReviewDocument)):
            raise ValueError("Choose a specialist advisory request in an open writing session.")
        blocked = self._admission_block(arguments)
        if blocked is not None:
            return AdvisoryCommandOutcome(blocked)
        if self._history is None:
            raise ValueError("Choose a specialist advisory request in an open writing session.")
        if request.prior_review_id is not None and not isinstance(arguments, ReviewDocument):
            raise ValueError("Choose a saved review to reassess.")
        try:
            conversation = self._history.get(request.conversation_id)
            if conversation.agent_id != arguments.agent_id:
                raise AdvisoryHistoryError("Choose the specialist assigned to the conversation.")
        except AdvisoryHistoryError as error:
            return AdvisoryCommandOutcome(CommandResult(CommandStatus.NEEDS_INPUT, message=str(error)))
        if request.retry_of_request_id is not None:
            try:
                retry = next((item for item in self._history.recorded_turns(request.conversation_id)
                              if item.request_id == request.retry_of_request_id), None)
            except AdvisoryHistoryError:
                retry = None
            if not isinstance(retry, AdvisoryPendingTurn) or retry.state not in {"failed", "interrupted", "unsent"}:
                request = replace(request, retry_of_request_id=None)
        return await self._resolve(self._commands.begin(arguments), run_advice, request)

    async def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        prepared = self._commands.begin_decision(decision)
        request = None
        pending = self._pending_conversation
        if (
            pending is not None
            and type(decision) is CommandDecision
            and decision.pending_id == pending[0]
            and (isinstance(prepared, AdvisoryJob) or prepared.status is not CommandStatus.NEEDS_INPUT)
        ):
            request = pending[1]
            self._pending_conversation = None
        lead = self._pending_lead
        command_id = prepared.command.request_id if isinstance(prepared, AdvisoryJob) else prepared.request_id
        consumed = (
            lead is not None and type(decision) is CommandDecision and lead[0] == decision.pending_id
            and lead[1] == command_id and (isinstance(prepared, AdvisoryJob) or prepared.status is not CommandStatus.NEEDS_INPUT)
        )
        if consumed:
            self._pending_lead = None
        related_recording = None

        def started(recording: HistoryRecording) -> None:
            nonlocal related_recording
            related_recording = recording

        try:
            outcome = await self._resolve(prepared, conversation=request, on_record=started)
        except CancelledError:
            if consumed:
                self._lead_disposition(
                    lead[2], decision.choice, "followup_started" if related_recording is not None else "failed",
                    CommandStatus.CANCELLED.value, related_recording.record_id if related_recording is not None else None,
                )
            raise
        if consumed:
            if decision.choice is DecisionChoice.CANCEL:
                disposition = "cancelled"
            elif outcome.history_started:
                disposition = "followup_started"
            elif outcome.recorded_advice is not None:
                disposition = "reused"
            elif outcome.result.status is CommandStatus.COMPLETED:
                disposition = "local_completed"
            elif outcome.result.status is CommandStatus.STALE:
                disposition = "blocked"
            else:
                disposition = "failed"
            self._lead_disposition(lead[2], decision.choice, disposition, outcome.result.status.value, outcome.history_record_id)
        return self._with_history_warnings(outcome, command_id)

    def _lead_disposition(self, recording: HistoryRecording, choice: DecisionChoice | str,
                          outcome: str, status: str, related: str | None = None) -> None:
        if self._trace_history is not None:
            self._trace_history.record_disposition(recording, HistoryDisposition(str(choice), outcome, status, related))

    def close(self) -> None:
        self._pending_conversation = None
        lead, self._pending_lead = self._pending_lead, None
        self._commands.close()
        self._connection.close()
        if lead is not None:
            self._lead_disposition(lead[2], "detach", "detached", "closed")

    def _with_history_warnings(self, outcome: AdvisoryCommandOutcome, command_id: str | None) -> AdvisoryCommandOutcome:
        if self._trace_history is None or command_id is None:
            return outcome
        warnings = self._trace_history.take_warnings(command_id=command_id)
        return replace(outcome, history_warnings=outcome.history_warnings + warnings) if warnings else outcome

    async def _resolve(
        self, prepared: CommandResult | AdvisoryJob, run_advice: RunWritingAdvice | None = None,
        conversation: AdvisoryConversationRequest | None = None,
        on_record: Callable[[HistoryRecording], None] | None = None,
    ) -> AdvisoryCommandOutcome:
        if isinstance(prepared, CommandResult):
            return self._with_history_warnings(AdvisoryCommandOutcome(prepared), prepared.request_id)

        job = prepared
        claim = self._commands.claim_advisory(job)
        if claim is not AdvisoryClaim.CLAIMED:
            return AdvisoryCommandOutcome(CommandResult(
                CommandStatus.STALE, job.command.request_id,
                message="This writing advice request is no longer available.",
            ))

        recording = None
        record_error = None
        with ExitStack() as active:
            def start_recording(previous_request_id: str | None = None) -> HistoryRecording | None:
                nonlocal recording
                recording = active.enter_context(self._record(job, conversation, previous_request_id))
                if recording is not None and on_record is not None:
                    on_record(recording)
                if job.pending_id is not None and recording is not None:
                    self._pending_lead = (job.pending_id, job.command.request_id, recording)
                return recording

            try:
                outcome = await self._run_admitted(job, conversation, run_advice, start_recording)
            except CancelledError:
                self._commands.cancel_advisory(job)
                if self._pending_lead is not None and self._pending_lead[0] == job.pending_id:
                    self._pending_lead = None
                raise
            except AdvisoryResponseTimeout as error:
                outcome = self._fail(job, str(error))
                if outcome.result.status is CommandStatus.AWAITING_DECISION:
                    result = outcome.result
                    outcome = replace(outcome, result=replace(result, message=f"{result.message} {error}"))
                if recording is not None:
                    recording.finish_timeout(error)
            except (AdviceEvidenceFailure, AdviceFeatureUnavailable, AdviceProviderRejection, AdviceRuntimeUnavailable) as error:
                record_error = type(error).__name__
                outcome = self._fail(job, str(error))
                if outcome.result.status is CommandStatus.AWAITING_DECISION:
                    outcome = replace(outcome, result=replace(outcome.result, message=str(error)))
            except AdviceUnavailable as error:
                record_error = type(error).__name__
                provider = "Antigravity" if error.provider == "antigravity" else "The selected provider"
                outcome = self._fail(job, f"{provider} cannot verify delivery of the required sources.")
            except AdviceStale as error:
                record_error = type(error).__name__
                outcome = AdvisoryCommandOutcome(self._commands.finish_advisory(job, stale=True))
            except AdviceSourceFailure as error:
                record_error = type(error).__name__
                outcome = self._fail(job, "The advice request could not be completed with verified sources.")
            except Exception as error:
                record_error = type(error).__name__
                outcome = self._fail(job, "The advice request could not be completed.")
            if recording is not None and not recording.finished:
                recording.finish("failed", error=record_error or outcome.result.status.value)
            if job.pending_id is not None and outcome.result.status is not CommandStatus.AWAITING_DECISION:
                if self._pending_lead is not None and self._pending_lead[0] == job.pending_id:
                    self._pending_lead = None
        if recording is not None:
            metadata = recording.response_metadata if outcome.advice is not None else None
            saved = outcome.recorded_advice
            outcome = replace(
                outcome, history_record_id=recording.record_id, history_started=True, response_metadata=metadata,
                recorded_advice=replace(saved, response_metadata=metadata) if saved is not None else None,
            )
        return self._with_history_warnings(outcome, job.command.request_id)

    async def _run_admitted(
        self, job: AdvisoryJob, conversation: AdvisoryConversationRequest | None,
        run_advice: RunWritingAdvice | None, start_recording: Callable[[str | None], HistoryRecording | None],
    ) -> AdvisoryCommandOutcome:
        arguments = job.command.arguments
        if job.pending_id is None and conversation is not None:
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            return await self._run_conversation(job, arguments, conversation, run_advice, start_recording)
        if job.pending_id is not None and conversation is not None:
            self._pending_conversation = (job.pending_id, conversation)
        recording = None

        async def execute() -> AdviceMessage:
            nonlocal recording
            if not self._commands.has_claimed_advisory(job):
                raise AdviceStale("The writing session is no longer attached.")
            recording = start_recording(None)
            options = _observer_options(recording)
            if job.pending_id is not None:
                with without_request_acceptance():
                    return await self._service.explain(job.warnings, **options)
            if type(arguments) is AskTextSpecialist:
                return await self._service.advise_text_only(arguments, **options)
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            return await self._service.advise(arguments, **options)

        agent = LEAD_ORCHESTRATOR if job.pending_id is not None else arguments.agent_id
        operation = execute()
        try:
            advice = await (operation if run_advice is None else run_advice(operation, agent))
        finally:
            operation.close()
        result = self._commands.finish_advisory(job, text=advice.response_text)
        _finish_recording(recording, result, advice)
        if result.status not in (CommandStatus.AWAITING_DECISION, CommandStatus.COMPLETED):
            return AdvisoryCommandOutcome(result)
        return AdvisoryCommandOutcome(result, advice)

    def _record(self, job: AdvisoryJob, conversation: AdvisoryConversationRequest | None, previous_request_id: str | None):
        if self._trace_history is None:
            return nullcontext(None)
        arguments = job.command.arguments
        conversation_id = conversation.conversation_id if conversation is not None else None
        group_title = None
        if self._history is not None and conversation_id is not None:
            try:
                group_title = self._history.get(conversation_id).title
            except AdvisoryHistoryError:
                pass  # Passive capture must not alter the admitted operation.
        if job.pending_id is not None:
            activity, agent_id, title = "workflow_advice", LEAD_ORCHESTRATOR, "Workflow warning"
            request = {"purpose": "workflow_advice", "writer_task": {"command": job.command.name}, "warnings": [
                {"code": item.code.value, "path": item.path, "source_sha256": item.source_sha256,
                 "heading": item.heading, "line": item.line, "related_path": item.related_path}
                for item in job.warnings
            ]}
        elif type(arguments) is AskTextSpecialist:
            activity, agent_id, title = "ask", arguments.agent_id, f"문구 전용 · {arguments.question}"
            request = {"purpose": AdvicePurpose.TEXT_ONLY_ANSWER.value, "question": arguments.question}
        else:
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            request = _advisory_request(arguments, conversation.prior_review_id if conversation else None)
            activity = "ask" if isinstance(arguments, AskSpecialist) else "review"
            agent_id = arguments.agent_id
            title = arguments.question if isinstance(arguments, AskSpecialist) else arguments.target.path
        profile = self._trace_profiles.get(agent_id)
        return self._trace_history.record(
            agent_id=agent_id, activity=activity, title=title, request=request,
            conversation_id=conversation_id, group_title=group_title,
            command_id=job.command.request_id, request_id=conversation.request_id if conversation is not None else None,
            provider=profile.provider if profile else None, model=profile.model if profile else None,
            effort=profile.effort if profile else None, language=profile.language if profile else None,
            timeout_seconds=profile.timeout_seconds if profile else None,
            previous_request_id=previous_request_id,
            retry_of_request_id=conversation.retry_of_request_id if conversation is not None and job.pending_id is None else None,
            prior_review_id=conversation.prior_review_id if conversation is not None and job.pending_id is None else None,
        )

    async def _run_conversation(
        self,
        job: AdvisoryJob,
        arguments: AskSpecialist | ReviewDocument,
        request: AdvisoryConversationRequest,
        run_advice: RunWritingAdvice | None,
        start_recording: Callable[[str | None], HistoryRecording | None],
    ) -> AdvisoryCommandOutcome:
        assert self._history is not None and self._binding is not None
        request_id = request.request_id if request.request_id is not None else job.command.request_id
        payload = _advisory_request(arguments, request.prior_review_id)
        fingerprint = sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        try:
            with self._history.claim(
                request.conversation_id, arguments.agent_id, request_id, fingerprint, request=payload,
            ) as claim:
                if claim.previous is not None:
                    text = claim.previous.advice.get("text")
                    if not isinstance(text, str):
                        raise AdvisoryHistoryError("The saved advice is invalid.")
                    result = self._commands.finish_advisory(job, text=text)
                    previous = claim.previous
                    if self._trace_history is not None:
                        execution = self._trace_history.advisory_response_metadata(
                            request.conversation_id, arguments.agent_id, (previous,),
                        ).get(request_id)
                        previous = replace(previous, response_metadata=execution)
                    return AdvisoryCommandOutcome(
                        replace(result, request_id=request_id), recorded_advice=previous,
                        response_metadata=previous.response_metadata,
                    )
                history = self._history.history(request.conversation_id)
                prior = next((turn for turn in history if turn.request_id == request.prior_review_id), None)
                if request.prior_review_id is not None and (
                    prior is None or prior.request.get("purpose") != AdvicePurpose.SPECIALIST_REVIEW.value
                    or not isinstance(arguments, ReviewDocument)
                    or prior.request.get("target_path") != arguments.target.path
                ):
                    raise AdvisoryHistoryError("Choose an earlier review of this document in the same conversation.")
                pin = self._binding.acquire_generation_pin()
                try:
                    if self._conversation_id != request.conversation_id:
                        self._connection.close()
                        self._conversation_id = request.conversation_id
                    submitted = False

                    def require_active() -> None:
                        if not self._commands.has_claimed_advisory(job):
                            raise AdviceStale("The writing session is no longer attached.")
                        self._binding.require_generation_pin(pin)

                    def mark_submitted() -> None:
                        nonlocal submitted
                        require_active()
                        claim.mark_submitted()
                        submitted = True

                    turn = WritingAdvisoryTurn(self._connection, history, prior, mark_submitted)

                    recording = None

                    async def execute() -> AdviceMessage:
                        nonlocal recording
                        require_active()
                        recording = start_recording(history[-1].request_id if history else None)
                        return await self._service.advise(arguments, turn=turn, **_observer_options(recording))

                    operation = execute()
                    try:
                        advice = await (operation if run_advice is None else run_advice(operation, arguments.agent_id))
                    except AdvisoryResponseTimeout as error:
                        if submitted:
                            try:
                                claim.mark_failed()
                            except (AdvisoryHistoryError, OSError) as storage_error:
                                error.add_note(f"Conversation outcome recording failed: {type(storage_error).__name__}")
                                if recording is not None:
                                    recording.observe("recording_error", {"error": type(storage_error).__name__})
                        raise
                    except AdviceSourceFailure:
                        if submitted:
                            claim.mark_failed()
                        raise
                    finally:
                        operation.close()
                    self._binding.require_generation_pin(pin)
                    result = self._commands.finish_advisory(job, text=advice.response_text)
                    if result.status is not CommandStatus.COMPLETED:
                        _finish_recording(recording, result, advice)
                        self._connection.close()
                        return AdvisoryCommandOutcome(result)
                    try:
                        record = claim.finish(payload, _advisory_response(advice))
                    except (AdvisoryHistoryError, OSError):
                        self._connection.close()
                        result = CommandResult(
                            CommandStatus.RECOVERY_REQUIRED, request_id,
                            message="The advice result could not be confirmed in conversation history.",
                        )
                        _finish_recording(recording, result, advice)
                        return AdvisoryCommandOutcome(result)
                    self._connection.published(request_id)
                    _finish_recording(recording, result, advice)
                    return AdvisoryCommandOutcome(replace(result, request_id=request_id), advice, record)
                except BaseException:
                    self._connection.close()
                    raise
                finally:
                    pin.close()
        except AdvisoryHistoryError as error:
            return self._fail(job, str(error))

    def _fail(self, job: AdvisoryJob, message: str) -> AdvisoryCommandOutcome:
        result = self._commands.finish_advisory(job)
        if result.status is CommandStatus.FAILED:
            result = replace(result, message=message)
        return AdvisoryCommandOutcome(result)


def _observer_options(recording: HistoryRecording | None) -> dict[str, object]:
    return {"observer": recording.observe} if recording is not None else {}


def _finish_recording(recording: HistoryRecording | None, result: CommandResult, advice: AdviceMessage) -> None:
    if recording is None:
        return
    success = result.status in (CommandStatus.COMPLETED, CommandStatus.AWAITING_DECISION)
    recording.finish(
        "completed" if success else "failed", response=_advisory_response(advice) if success else None,
        error=None if success else result.status.value,
    )


def _advisory_request(
    arguments: AskSpecialist | ReviewDocument, prior_review_id: str | None,
) -> dict[str, object]:
    references = [
        {"path": source.path, "line_range": _line_span(source.line_range)}
        for source in arguments.sources
    ]
    if isinstance(arguments, AskSpecialist):
        return {
            "purpose": AdvicePurpose.SPECIALIST_ANSWER.value, "question": arguments.question,
            "mode": arguments.mode.value if arguments.mode is not None else None,
            "sources": references,
        }
    return {
        "purpose": AdvicePurpose.SPECIALIST_REVIEW.value, "target_path": arguments.target.path,
        "target_range": _line_span(arguments.target.line_range),
        "expected_sha256": arguments.expected_sha256, "sources": references,
        "prior_review_id": prior_review_id,
    }


def _advisory_response(advice: AdviceMessage) -> dict[str, object]:
    return {
        "text": advice.response_text,
        "source_scope": advice.source_scope,
        "source_permissions": [
            {"path": source.path, "line_range": _line_span(source.line_range)}
            for source in advice.source_permissions
        ],
        "previous_revision": advice.previous_revision,
        "read_sources": [
            {
                "path": read.path, "line_range": _line_span(read.line_range), "sha256": read.source_sha256,
                "cited": read in advice.cited_sources,
            }
            for read in advice.read_sources
        ],
    }


def _line_span(span: ArtifactLineRange | None) -> list[int] | None:
    return [span.start, span.end] if span is not None else None
