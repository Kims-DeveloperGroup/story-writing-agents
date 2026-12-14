"""Run an admitted Story advice request outside the command session lock."""

from __future__ import annotations

from asyncio import CancelledError
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path

from .agents import LEAD_ORCHESTRATOR
from .provider_adapter import AgentExecutionProfile
from .workspace.session_artifact_binding import SessionArtifactBinding
from .writing_advice import (
    AdviceMessage,
    AdviceProviderBinding,
    AdvicePurpose,
    AdviceSourceFailure,
    AdviceStale,
    AdviceUnavailable,
    WritingAdviceService,
)
from .writing_advisory_continuation import WritingAdvisoryContinuation, WritingAdvisoryTurn
from .writing_advisory_history import AdvisoryConversationStore, AdvisoryHistoryError, AdvisoryHistoryTurn
from .writing_artifacts.references import ArtifactContentSnapshot, ArtifactLineRange
from .writing_document_host import open_session_writing_documents
from .writing_commands import (
    AdvisoryClaim,
    AdvisoryJob,
    AskSpecialist,
    CommandDecision,
    CommandResult,
    CommandStatus,
    DocumentRevision,
    ReviewDocument,
    WritingArguments,
    WritingCommandSession,
)


RunWritingAdvice = Callable[[Awaitable[AdviceMessage], str], Awaitable[AdviceMessage]]


@dataclass(frozen=True, slots=True)
class AdvisoryCommandOutcome:
    """A command outcome and its passive response, scoped to the resulting request ID."""

    result: CommandResult
    advice: AdviceMessage | None = None
    recorded_advice: AdvisoryHistoryTurn | None = None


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


class WritingAdvisoryHost:
    """Explicit v3 composition for synchronous preflight and asynchronous advice."""

    def __init__(
        self,
        commands: WritingCommandSession,
        service: WritingAdviceService,
        *,
        binding: SessionArtifactBinding | None = None,
        history: AdvisoryConversationStore | None = None,
    ) -> None:
        self._commands = commands
        self._service = service
        self._binding = binding
        self._history = history
        self._connection = WritingAdvisoryContinuation()
        self._conversation_id: str | None = None
        self._pending_conversation: tuple[str, AdvisoryConversationRequest] | None = None

    @classmethod
    def open_session(
        cls,
        binding: SessionArtifactBinding,
        profiles: Mapping[str, AgentExecutionProfile],
        *,
        codex_executable: Path | None,
        language_by_agent: Mapping[str, str],
        timeout_seconds: float,
        on_opened: Callable[[str, DocumentRevision], None] | None = None,
        history: AdvisoryConversationStore | None = None,
    ) -> WritingAdvisoryHost:
        """Use the workspace's resolved provider choices for explicit advice."""
        bindings = {
            agent_id: AdviceProviderBinding(
                provider=profile.provider,
                executable=codex_executable if profile.provider == "codex" else None,
                model=profile.model,
                timeout_seconds=timeout_seconds,
                language=language_by_agent.get(agent_id),
                effort=profile.effort,
            )
            for agent_id, profile in profiles.items()
        }
        commands = open_session_writing_documents(binding, allow_advice=True, on_opened=on_opened)
        return cls(
            commands, WritingAdviceService(_SessionAdviceSources(binding), bindings=bindings),
            binding=binding, history=history,
        )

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
        return await self._resolve(prepared, conversation=request)

    def close(self) -> None:
        self._pending_conversation = None
        self._commands.close()
        self._connection.close()

    async def _resolve(
        self, prepared: CommandResult | AdvisoryJob, run_advice: RunWritingAdvice | None = None,
        conversation: AdvisoryConversationRequest | None = None,
    ) -> AdvisoryCommandOutcome:
        if isinstance(prepared, CommandResult):
            return AdvisoryCommandOutcome(prepared)

        job = prepared
        claim = self._commands.claim_advisory(job)
        if claim is not AdvisoryClaim.CLAIMED:
            return AdvisoryCommandOutcome(CommandResult(
                CommandStatus.STALE, job.command.request_id,
                message="This writing advice request is no longer available.",
            ))

        try:
            if job.pending_id is not None:
                if conversation is not None:
                    self._pending_conversation = (job.pending_id, conversation)
                operation = self._service.explain(job.warnings)
                agent = LEAD_ORCHESTRATOR
            else:
                arguments = job.command.arguments
                assert isinstance(arguments, (AskSpecialist, ReviewDocument))
                if conversation is not None:
                    return await self._run_conversation(job, arguments, conversation, run_advice)
                operation = self._service.advise(arguments)
                agent = arguments.agent_id
            advice = await (operation if run_advice is None else run_advice(operation, agent))
        except CancelledError:
            self._commands.cancel_advisory(job)
            raise
        except AdviceUnavailable as error:
            provider = "Antigravity" if error.provider == "antigravity" else "The selected provider"
            return self._fail(job, f"{provider} cannot verify delivery of the required sources.")
        except AdviceStale:
            return AdvisoryCommandOutcome(self._commands.finish_advisory(job, stale=True))
        except AdviceSourceFailure:
            return self._fail(job, "The advice request could not be completed with verified sources.")
        except Exception:
            return self._fail(job, "The advice request could not be completed.")

        result = self._commands.finish_advisory(job, text=advice.response_text)
        if result.status not in (CommandStatus.AWAITING_DECISION, CommandStatus.COMPLETED):
            return AdvisoryCommandOutcome(result)
        return AdvisoryCommandOutcome(result, advice)

    async def _run_conversation(
        self,
        job: AdvisoryJob,
        arguments: AskSpecialist | ReviewDocument,
        request: AdvisoryConversationRequest,
        run_advice: RunWritingAdvice | None,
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
                    return AdvisoryCommandOutcome(
                        replace(result, request_id=request_id), recorded_advice=claim.previous,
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

                    async def execute() -> AdviceMessage:
                        require_active()
                        return await self._service.advise(arguments, turn=turn)

                    operation = execute()
                    try:
                        advice = await (operation if run_advice is None else run_advice(operation, arguments.agent_id))
                    except AdviceSourceFailure:
                        if submitted:
                            claim.mark_failed()
                        raise
                    self._binding.require_generation_pin(pin)
                    result = self._commands.finish_advisory(job, text=advice.response_text)
                    if result.status is not CommandStatus.COMPLETED:
                        self._connection.close()
                        return AdvisoryCommandOutcome(result)
                    try:
                        record = claim.finish(payload, _advisory_response(advice))
                    except (AdvisoryHistoryError, OSError):
                        self._connection.close()
                        return AdvisoryCommandOutcome(CommandResult(
                            CommandStatus.RECOVERY_REQUIRED, request_id,
                            message="The advice result could not be confirmed in conversation history.",
                        ))
                    self._connection.published(request_id)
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
