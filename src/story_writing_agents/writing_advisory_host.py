"""Run an admitted Story advice request outside the command session lock."""

from __future__ import annotations

from asyncio import CancelledError
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from logging import getLogger
from pathlib import Path
from threading import RLock

from .advisory_provider import (
    AdvisoryProviderAuthenticationRequired, AdvisorySourceBinding, BrowserAuthenticationProvider,
)
from .advisory_provider_selection import resolve_advisory_provider
from .agents import LEAD_ORCHESTRATOR
from .errors import AdvisoryResponseTimeout
from .provider_adapter import AgentExecutionProfile
from .workspace.session_artifact_binding import SessionArtifactBinding
from .writing_advice_availability import AvailabilityDecision
from .writing_advice import (
    AdviceFailure,
    AdviceMessage,
    AdviceProviderBinding,
    AdvicePurpose,
    AdviceSelectionUnavailable,
    AdviceSourceFailure,
    AdviceStale,
    AdviceUnavailable,
    WritingAdviceService,
)
from .writing_advisory_continuation import WritingAdvisoryContinuation, WritingAdvisoryTurn
from .writing_advisory_history import AdvisoryConversationStore, AdvisoryHistoryError, AdvisoryHistoryTurn, AdvisoryPendingTurn
from .writing_artifacts.references import ArtifactContentSnapshot, ArtifactLineRange
from .writing_codex_path import find_story_antigravity
from .writing_document_host import open_session_writing_documents
from .writing_history import HistoryDisposition, HistoryRecording, HistoryWarning, WritingHistoryStore
from .writing_response_metadata import ResponseMetadata
from .writing_request_progress import without_request_acceptance
from .writing_request_auth import (
    open_login_browser, request_authentication_cancelled, request_browser_authentication, request_browser_code,
    run_request_authentication_work,
)
from .writing_commands import (
    AdvisoryClaim,
    AdvisoryJob,
    AskSpecialist,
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
ResumeAdviceGuard = Callable[[str, AdviceProviderBinding], None]
_DISCOVER_ANTIGRAVITY = object()
_request_resume_guard: ContextVar[ResumeAdviceGuard | None] = ContextVar("advice_resume_guard", default=None)


@contextmanager
def observe_advice_resume_guard(guard: ResumeAdviceGuard) -> Iterator[None]:
    """Bind a file command's resume guard to its own asynchronous task."""
    token = _request_resume_guard.set(guard)
    try:
        yield
    finally:
        _request_resume_guard.reset(token)


class _AdviceResumeStale(AdviceStale):
    """The original authorization changed while a login was pending."""


ADVICE_CLEANUP_WARNING = "이전 에이전트 연결 정리가 아직 완료되지 않았습니다."


class AdviceCleanupPending(OSError):
    """An old provider connection still needs cleanup on its owner thread."""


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
        resume_guard: ResumeAdviceGuard | None = None,
    ) -> None:
        self._commands = commands
        self._service = service
        self._binding = binding
        self._history = history
        self._trace_history = trace_history
        self._trace_profiles = trace_profiles or {}
        self._resume_guard = resume_guard
        self._connection = WritingAdvisoryContinuation()
        self._retired_connections: list[WritingAdvisoryContinuation] = []
        self._cleanup_guard = RLock()
        self._closed = False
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
        language_by_agent: Mapping[str, str],
        timeout_seconds: float,
        availability: Mapping[str, AvailabilityDecision] | None = None,
        provider_executables: Mapping[str, Path | None] | None = None,
        on_opened: Callable[[str, DocumentRevision], None] | None = None,
        on_saved: Callable[[str, DocumentRevision], str | None] | None = None,
        history: AdvisoryConversationStore | None = None,
        trace_history: WritingHistoryStore | None = None,
        acknowledgements: WritingWarningAcknowledgements | None = None,
        antigravity_executable: Path | None | object = _DISCOVER_ANTIGRAVITY,
        resume_guard: ResumeAdviceGuard | None = None,
    ) -> WritingAdvisoryHost:
        """Use the workspace's resolved provider choices for explicit advice."""
        available = availability or {}
        if antigravity_executable is not _DISCOVER_ANTIGRAVITY and antigravity_executable is not None:
            if not isinstance(antigravity_executable, Path) or not antigravity_executable.is_absolute():
                raise ValueError("The Antigravity executable must be an absolute path.")
        if provider_executables is None:
            if antigravity_executable is _DISCOVER_ANTIGRAVITY:
                agy = (
                    find_story_antigravity(binding.resources.identity.main_root)
                    if any(profile.provider == "antigravity" for profile in profiles.values()) else None
                )
                antigravity_executable = agy.path if agy and agy.current() else None
            provider_executables = {"codex": codex_executable, "antigravity": antigravity_executable}
        elif antigravity_executable is not _DISCOVER_ANTIGRAVITY:
            if antigravity_executable != provider_executables.get("antigravity"):
                raise ValueError("The Antigravity executable does not match the admitted provider scope.")
        bindings = {
            agent_id: AdviceProviderBinding(
                provider=profile.provider,
                executable=provider_executables.get(profile.provider),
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
            commands, WritingAdviceService(_SessionAdviceSources(binding), bindings=bindings, availability=available),
            binding=binding, history=history, trace_history=trace_history, trace_profiles=bindings,
            resume_guard=resume_guard,
        )

    def adopt_execution(self, prepared: WritingAdvisoryHost) -> None:
        """Install prepared provider values when no command is executing.

        The original host retains warning decisions and command acknowledgements.
        A new provider connection uses the new settings on its next request.
        """
        with self._cleanup_guard:
            previous = self._connection
            if all(connection is not previous for connection in self._retired_connections):
                self._retired_connections.append(previous)
            self._service = prepared._service
            self._trace_profiles = prepared._trace_profiles
            self._resume_guard = prepared._resume_guard
            self._connection = WritingAdvisoryContinuation()
            self._conversation_id = None
        self.retry_cleanup()

    @property
    def cleanup_pending(self) -> bool:
        with self._cleanup_guard:
            return bool(self._retired_connections)

    def retry_cleanup(self) -> None:
        """Retain connections until cleanup succeeds on their owning thread."""
        with self._cleanup_guard:
            for connection in tuple(self._retired_connections):
                if connection is self._connection and not self._closed:
                    continue
                try:
                    connection.close()
                except Exception as error:
                    try:
                        getLogger(__name__).warning("Previous Advice connection cleanup is still pending (%s).",
                                                    type(error).__name__)
                    except Exception:
                        pass
                else:
                    self._retired_connections.remove(connection)

    def has_pending(self) -> bool:
        """Keep the command owner's pending decision with this execution."""
        return self._commands.has_pending()

    async def submit(
        self, arguments: WritingArguments, *, run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        return await self._resolve(self._commands.begin(arguments), run_advice)

    async def submit_in_conversation(
        self,
        arguments: AskSpecialist | ReviewDocument,
        request: AdvisoryConversationRequest,
        *,
        run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        if self._history is None or not isinstance(arguments, (AskSpecialist, ReviewDocument)):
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

    async def decide(self, decision: CommandDecision, *, allow_advisory: bool = True) -> AdvisoryCommandOutcome:
        prepared = (self._commands.begin_decision(decision) if allow_advisory else
                    self._commands.begin_decision(decision, allow_advisory=False))
        request = None
        pending = self._pending_conversation
        if (
            pending is not None
            and type(decision) is CommandDecision
            and decision.pending_id == pending[0]
            and (isinstance(prepared, AdvisoryJob) or prepared.status not in
                 (CommandStatus.NEEDS_INPUT, CommandStatus.AWAITING_DECISION))
        ):
            request = pending[1]
            self._pending_conversation = None
        lead = self._pending_lead
        command_id = prepared.command.request_id if isinstance(prepared, AdvisoryJob) else prepared.request_id
        consumed = (
            lead is not None and type(decision) is CommandDecision and lead[0] == decision.pending_id
            and lead[1] == command_id and (isinstance(prepared, AdvisoryJob) or prepared.status not in
                                           (CommandStatus.NEEDS_INPUT, CommandStatus.AWAITING_DECISION))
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
        with self._cleanup_guard:
            self._closed = True
            if all(connection is not self._connection for connection in self._retired_connections):
                self._retired_connections.append(self._connection)
        self.retry_cleanup()
        if lead is not None:
            self._lead_disposition(lead[2], "detach", "detached", "closed")
        if self.cleanup_pending:
            raise AdviceCleanupPending(ADVICE_CLEANUP_WARNING)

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
            except AdviceSelectionUnavailable as error:
                record_error = type(error).__name__
                outcome = self._fail(job, str(error))
                if outcome.result.status is CommandStatus.AWAITING_DECISION:
                    result = outcome.result
                    outcome = replace(outcome, result=replace(
                        result, message="\n".join(filter(None, (result.message, str(error)))),
                    ))
            except AdviceUnavailable as error:
                record_error = type(error).__name__
                message = (
                    str(error) if error.provider == "antigravity"
                    else "The selected provider cannot verify delivery of the required sources."
                )
                outcome = self._fail(job, message)
                if outcome.result.status is CommandStatus.AWAITING_DECISION:
                    outcome = replace(outcome, result=replace(
                        outcome.result, message=f"{outcome.result.message} {message}",
                    ))
            except _AdviceResumeStale as error:
                record_error = type(error).__name__
                if job.pending_id is not None:
                    result = self._commands.cancel_advisory(job)
                else:
                    result = self._commands.finish_advisory(job, stale=True)
                outcome = AdvisoryCommandOutcome(replace(
                    result, status=CommandStatus.STALE,
                    message="로그인 중 요청이나 저장 상태가 변경되었습니다. 현재 상태에서 다시 요청하세요.",
                ))
            except AdviceStale as error:
                record_error = type(error).__name__
                outcome = AdvisoryCommandOutcome(self._commands.finish_advisory(job, stale=True))
            except AdviceSourceFailure as error:
                record_error = type(error).__name__
                message = (
                    "Antigravity requested a read outside the approved scope." if error.denied
                    else "The advice request could not be completed with verified sources."
                )
                outcome = self._fail(job, message)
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

    async def _invoke_with_authentication(
        self, job: AdvisoryJob, agent: str,
        invoke: Callable[[tuple[AdvisorySourceBinding, ...] | None, Callable[[], None] | None], Awaitable[AdviceMessage]],
        submitted: Callable[[], bool], attempted: Callable[[], bool],
    ) -> AdviceMessage:
        """Resume only this claimed request after an explicit pre-submit login."""
        binding = self._trace_profiles.get(agent)
        resume_guard = self._resume_guard or _request_resume_guard.get()
        resuming = False
        initial_submit_checked = False

        def require_current() -> None:
            if request_authentication_cancelled():
                raise CancelledError
            if binding is None or resume_guard is None:
                raise _AdviceResumeStale("현재 요청의 로그인 상태를 확인할 수 없습니다.")
            if attempted() or not self._commands.claimed_advisory_current(job):
                raise _AdviceResumeStale("로그인 중 요청이나 저장 상태가 변경되었습니다. 다시 요청하세요.")
            try:
                resume_guard(agent, binding)
            except AdviceStale as failure:
                raise _AdviceResumeStale(str(failure)) from None
            if request_authentication_cancelled():
                raise CancelledError

        def before_submit() -> None:
            nonlocal initial_submit_checked
            if request_authentication_cancelled():
                raise CancelledError
            if not self._commands.has_claimed_advisory(job):
                raise AdviceStale("The writing session is no longer attached.")
            if resuming:
                require_current()
            else:
                # Even a failed write after this callback has uncertain delivery.
                initial_submit_checked = True

        guarded_submit = (before_submit if binding is not None and binding.provider == "antigravity"
                          and resume_guard is not None else None)
        try:
            return await invoke(None, guarded_submit)
        except AdvisoryProviderAuthenticationRequired as error:
            proof = error.approved_sources
            if binding is None or binding.provider != "antigravity":
                raise
            if (error.before_submit is not True or proof is None or submitted() or initial_submit_checked
                    or (job.pending_id is not None and proof)):
                raise AdviceUnavailable("요청 전송 상태를 확인할 수 없어 자동 재개하지 않았습니다. 이력을 확인하세요.",
                                        provider="antigravity") from None
            if binding.executable is None or resume_guard is None:
                raise AdviceUnavailable("AGY 로그인이 필요합니다. 현재 요청을 다시 확인하세요.",
                                        provider="antigravity") from None
            adapter = resolve_advisory_provider(binding.provider)
            if not isinstance(adapter, BrowserAuthenticationProvider):
                raise AdviceUnavailable("AGY Google 로그인을 사용할 수 없습니다.", provider="antigravity") from None

            require_current()

            async def start_login() -> None:
                require_current()
                await run_request_authentication_work(
                    lambda: adapter.browser_login(
                        binding.executable, open_browser=open_login_browser, request_code=request_browser_code,
                    ),
                )

            try:
                resumed = await request_browser_authentication(binding.provider, start_login)
            except AdviceStale:
                raise
            except (OSError, RuntimeError, ValueError):
                raise AdviceUnavailable("Google 로그인을 완료하지 못했습니다. 다시 요청하세요.",
                                        provider="antigravity") from None
            if not resumed:
                raise AdviceUnavailable("AGY 로그인이 필요합니다. 현재 요청을 다시 확인하세요.",
                                        provider="antigravity") from None
            require_current()
            resuming = True
            try:
                return await invoke(proof, guarded_submit)
            except AdvisoryProviderAuthenticationRequired:
                raise AdviceUnavailable("AGY 로그인 상태를 확인하지 못했습니다. 다시 요청하세요.",
                                        provider="antigravity") from None
            except AdviceStale as failure:
                raise _AdviceResumeStale(str(failure)) from None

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
            tracked_agent = LEAD_ORCHESTRATOR if job.pending_id is not None else arguments.agent_id
            profile = self._trace_profiles.get(tracked_agent)
            options, submitted = _tracked_observer_options(
                recording, enabled=(self._resume_guard or _request_resume_guard.get()) is not None and profile is not None
                and profile.provider == "antigravity",
            )
            if job.pending_id is not None:
                with without_request_acceptance():
                    return await self._invoke_with_authentication(
                        job, LEAD_ORCHESTRATOR,
                        lambda _, guard: self._service.explain(
                            job.warnings, **options, **({"before_submit": guard} if guard is not None else {}),
                        ), submitted, submitted,
                    )
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            return await self._invoke_with_authentication(
                job, arguments.agent_id,
                lambda proof, guard: self._service.advise(
                    arguments, **options, **({"expected_sources": proof} if proof is not None else {}),
                    **({"before_submit": guard} if guard is not None else {}),
                ), submitted, submitted,
            )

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
                profile = self._trace_profiles.get(arguments.agent_id)
                acp = profile is not None and profile.provider == "antigravity"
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
                        options, observed_submission = _tracked_observer_options(
                            recording, enabled=(self._resume_guard or _request_resume_guard.get()) is not None and acp,
                        )
                        return await self._invoke_with_authentication(
                            job, arguments.agent_id,
                            lambda proof, guard: self._service.advise(
                                arguments, turn=turn, **options,
                                **({"expected_sources": proof} if proof is not None else {}),
                                **({"before_submit": guard} if guard is not None else {}),
                            ),
                            lambda: submitted or observed_submission(),
                            observed_submission,
                        )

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
                    except AdviceFailure:
                        if submitted and acp:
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
                        record = claim.finish(payload, _advisory_response(
                            advice, history_record_id=recording.record_id if recording is not None else None,
                        ))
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


def _tracked_observer_options(
    recording: HistoryRecording | None, *, enabled: bool,
) -> tuple[dict[str, object], Callable[[], bool]]:
    if not enabled:
        return _observer_options(recording), lambda: False
    attempted = False

    def observe(kind: str, content: dict[str, object]) -> None:
        nonlocal attempted
        if kind == "turn_submit_attempt":
            attempted = True
        if recording is not None:
            recording.observe(kind, content)

    return {"observer": observe}, lambda: attempted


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


def _advisory_response(advice: AdviceMessage, *, history_record_id: str | None = None) -> dict[str, object]:
    return {
        **({"history_record_id": history_record_id} if history_record_id is not None else {}),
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
                "read_id": read.read_id, "execution_id": read.execution_id,
                "selected_sha256": read.selected_sha256, "cited": read in advice.cited_sources,
                **({"evidence": "acp_same_turn"} if read.evidence == "acp_same_turn" else {}),
            }
            for read in advice.read_sources
        ],
    }


def _line_span(span: ArtifactLineRange | None) -> list[int] | None:
    return [span.start, span.end] if span is not None else None
