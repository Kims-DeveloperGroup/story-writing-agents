"""Run an admitted Story advice request outside the command session lock."""

from __future__ import annotations

from asyncio import CancelledError
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .agents import LEAD_ORCHESTRATOR
from .provider_adapter import AgentExecutionProfile
from .workspace.session_artifact_binding import SessionArtifactBinding
from .writing_advice import (
    AdviceMessage,
    AdviceProviderBinding,
    AdviceSourceFailure,
    AdviceStale,
    AdviceUnavailable,
    WritingAdviceService,
)
from .writing_artifacts.references import ArtifactContentSnapshot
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


@dataclass(frozen=True, slots=True)
class _SessionAdviceSources:
    """Read an exact saved snapshot while the bound repository lease is active."""

    binding: SessionArtifactBinding

    def read_current(self, paths: tuple[str, ...]) -> tuple[ArtifactContentSnapshot, ...]:
        with self.binding.open_ready_resources() as access:
            return access.repository.read_current(paths)


class WritingAdvisoryHost:
    """Explicit v3 composition for synchronous preflight and asynchronous advice."""

    def __init__(self, commands: WritingCommandSession, service: WritingAdviceService) -> None:
        self._commands = commands
        self._service = service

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
    ) -> WritingAdvisoryHost:
        """Use the workspace's resolved provider choices for explicit advice."""
        bindings = {
            agent_id: AdviceProviderBinding(
                provider=profile.provider,
                executable=codex_executable if profile.provider == "codex" else None,
                model=profile.model,
                timeout_seconds=timeout_seconds,
                language=language_by_agent.get(agent_id),
            )
            for agent_id, profile in profiles.items()
        }
        commands = open_session_writing_documents(binding, allow_advice=True, on_opened=on_opened)
        return cls(commands, WritingAdviceService(_SessionAdviceSources(binding), bindings=bindings))

    async def submit(
        self, arguments: WritingArguments, *, run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        return await self._resolve(self._commands.begin(arguments), run_advice)

    async def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        return await self._resolve(self._commands.begin_decision(decision))

    def close(self) -> None:
        self._commands.close()

    async def _resolve(
        self, prepared: CommandResult | AdvisoryJob, run_advice: RunWritingAdvice | None = None,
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
                operation = self._service.explain(job.warnings)
                agent = LEAD_ORCHESTRATOR
            else:
                arguments = job.command.arguments
                assert isinstance(arguments, (AskSpecialist, ReviewDocument))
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

    def _fail(self, job: AdvisoryJob, message: str) -> AdvisoryCommandOutcome:
        result = self._commands.finish_advisory(job)
        if result.status is CommandStatus.FAILED:
            result = replace(result, message=message)
        return AdvisoryCommandOutcome(result)
