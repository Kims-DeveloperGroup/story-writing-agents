"""Session-owned, nonblocking advisory requests for the two writing interfaces."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from logging import getLogger
from threading import Event, RLock, Thread
from typing import Literal
from uuid import uuid4

from .agents import LEAD_ORCHESTRATOR
from .writing_advice import AdvicePurpose
from .writing_advisory_host import AdvisoryCommandOutcome, AdvisoryConversationRequest, WritingAdvisoryHost
from .writing_commands import AskSpecialist, CommandDecision, CommandResult, CommandStatus, DecisionChoice, ReviewDocument
from .writing_request_progress import RequestProgress
from .writing_request_auth import RequestAuthentication
from .writing_response_metadata import ResponseMetadata


AdviceRequestState = Literal["sending", "waiting", "awaiting_decision", "completed", "failed", "cancelled"]
AdviceArguments = AskSpecialist | ReviewDocument
_Lane = tuple[str, ...]
_HostFactory = Callable[[], WritingAdvisoryHost]


@dataclass(frozen=True, slots=True)
class LeadExplanation:
    """A completed Lead response retained without its warning decision capability."""

    response_text: str = field(repr=False)
    response_metadata: ResponseMetadata | None = None


@dataclass(frozen=True, slots=True)
class AdviceAuthenticationSnapshot:
    """The public, credential-free status of one request's login."""

    provider: str
    status: str


@dataclass(frozen=True, slots=True)
class AdviceRequestSnapshot:
    """An immutable presentation of one request in its original conversation."""

    request_id: str
    document_path: str
    agent_id: str
    conversation_id: str | None
    arguments: AdviceArguments
    state: AdviceRequestState
    elapsed_seconds: int
    reasoning_observed: bool
    accepted: bool
    outcome: AdvisoryCommandOutcome | None
    error: str | None
    activity: str | None = None
    reasoning_summary: str = ""
    lead_explanation: LeadExplanation | None = None
    authentication: AdviceAuthenticationSnapshot | None = None


@dataclass(slots=True)
class _Request:
    request_id: str
    lane: _Lane
    document_path: str
    arguments: AdviceArguments
    conversation: AdvisoryConversationRequest | None
    configuration: object
    factory: _HostFactory | None
    progress: RequestProgress = field(default_factory=RequestProgress)
    authentication: RequestAuthentication = field(default_factory=RequestAuthentication)
    state: AdviceRequestState = "sending"
    outcome: AdvisoryCommandOutcome | None = None
    error: str | None = None
    task: asyncio.Task[None] | None = None
    cancellation_requested: bool = False
    lead_explanation: LeadExplanation | None = None

    def snapshot(self) -> AdviceRequestSnapshot:
        progress = self.progress.snapshot()
        authentication = self.authentication.snapshot()
        accepted = self.progress.accepted or bool(
            self.outcome is not None and self.outcome.result.status is CommandStatus.COMPLETED
            and (self.outcome.advice is not None or self.outcome.recorded_advice is not None)
        )
        state = "waiting" if self.state == "sending" and accepted else self.state
        return AdviceRequestSnapshot(
            self.request_id, self.document_path, self.arguments.agent_id,
            self.conversation.conversation_id if self.conversation is not None else None,
            self.arguments, state, progress["elapsed_seconds"], progress["reasoning_observed"], accepted,
            self.outcome, self.error, progress["activity"], progress["reasoning_summary"], self.lead_explanation,
            (AdviceAuthenticationSnapshot(authentication["provider"], authentication["status"])
             if authentication is not None else None),
        )


class WritingAdviceRequests:
    """Keep advice off the UI thread while each lane owns its command and decision authority."""

    def __init__(self) -> None:
        self._guard = RLock()
        self._requests: dict[str, _Request] = {}
        self._busy: dict[_Lane, str] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._ready = Event()
        self._retiring = False
        # Accessed only by the owning worker loop.
        self._hosts: dict[_Lane, tuple[object, WritingAdvisoryHost]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    def start(
        self, arguments: AdviceArguments, document_path: str, conversation: AdvisoryConversationRequest | None,
        configuration: object, factory: _HostFactory,
    ) -> AdviceRequestSnapshot:
        lane = (("conversation", conversation.conversation_id) if conversation is not None
                else ("document", document_path, arguments.agent_id))
        with self._guard:
            if self._retiring:
                raise ValueError("The writing session is changing.")
            if lane in self._busy:
                raise ValueError("Wait for the current request in this conversation.")
            loop = self._start_worker()
            request = _Request(uuid4().hex, lane, document_path, arguments, conversation, configuration, factory)
            self._requests[request.request_id] = request
            self._busy[lane] = request.request_id
            loop.call_soon_threadsafe(self._launch, request, None)
            return request.snapshot()

    def poll(self, request_id: str) -> AdviceRequestSnapshot:
        with self._guard:
            return self._get(request_id).snapshot()

    def snapshots(self) -> tuple[AdviceRequestSnapshot, ...]:
        with self._guard:
            return tuple(request.snapshot() for request in self._requests.values())

    def decide(self, request_id: str, decision: CommandDecision) -> AdviceRequestSnapshot:
        with self._guard:
            request = self._get(request_id)
            self._begin_decision(request, decision)
            return request.snapshot()

    def cancel(self, request_id: str) -> AdviceRequestSnapshot:
        with self._guard:
            request = self._get(request_id)
            if request.state == "awaiting_decision":
                assert request.outcome is not None and request.outcome.result.pending_id is not None
                self._begin_decision(request, CommandDecision(request.outcome.result.pending_id, DecisionChoice.CANCEL))
            elif request.state == "sending":
                request.cancellation_requested = True
                request.authentication.cancel()
                assert self._loop is not None
                self._loop.call_soon_threadsafe(self._cancel_active, request)
            return request.snapshot()

    def begin_authentication(self, request_id: str) -> AdviceRequestSnapshot:
        """Start Google login only for the current, unsubmitted request."""
        with self._guard:
            request = self._get(request_id)
            if self._retiring or request.state != "sending" or request.cancellation_requested:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
            try:
                started = request.authentication.begin()
            except RuntimeError:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.") from None
            if not started:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
            return request.snapshot()

    def provide_authentication_code(self, request_id: str, code: str) -> AdviceRequestSnapshot:
        """Forward one validated authorization code without recording it."""
        if type(code) is not str or re.fullmatch(r"[A-Za-z0-9_./=+~-]{1,2048}", code) is None:
            raise ValueError("Google에서 발급한 인증 코드를 확인하세요.")
        with self._guard:
            request = self._get(request_id)
            if self._retiring or request.state != "sending" or request.cancellation_requested:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
            try:
                accepted = request.authentication.provide_code(code)
            except RuntimeError:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.") from None
            if not accepted:
                raise ValueError("이 요청의 로그인 안내가 변경되었습니다.")
            return request.snapshot()

    def retire(self) -> None:
        """Retire executing hosts on their loop before a detach or binding replacement."""
        with self._guard:
            if self._thread is None:
                return
            self._retiring = True
            loop, thread = self._loop, self._thread
            assert loop is not None
            for request in self._requests.values():
                if request.state == "sending":
                    request.cancellation_requested = True
                    request.authentication.cancel()
                    loop.call_soon_threadsafe(self._cancel_active, request)
            settlement = asyncio.run_coroutine_threadsafe(self._shutdown(), loop)
        try:
            settlement.result()
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            with self._guard:
                self._loop = self._thread = None
                self._retiring = False

    def _get(self, request_id: str) -> _Request:
        request = self._requests.get(request_id)
        if request is None:
            raise ValueError("This advice request is no longer available.")
        return request

    def _start_worker(self) -> asyncio.AbstractEventLoop:
        if self._thread is None:
            self._ready.clear()
            self._thread = Thread(target=self._run_loop, name="story-advice-requests")
            self._thread.start()
            self._ready.wait()
        if self._loop is None:
            raise RuntimeError("The advice request worker could not start.")
        return self._loop

    def _run_loop(self) -> None:
        try:
            with asyncio.Runner() as runner:
                loop = self._loop = runner.get_loop()
                self._ready.set()
                loop.run_forever()
        finally:
            self._ready.set()

    def _begin_decision(self, request: _Request, decision: CommandDecision) -> None:
        if (
            self._retiring or request.state != "awaiting_decision" or request.outcome is None
            or request.outcome.result.pending_id != decision.pending_id
        ):
            raise ValueError("This advice decision is no longer current.")
        request.progress = RequestProgress()
        request.state = "sending"
        request.outcome = None
        request.error = None
        assert self._loop is not None
        self._loop.call_soon_threadsafe(self._launch, request, decision)

    def _launch(self, request: _Request, decision: CommandDecision | None) -> None:
        task = asyncio.create_task(self._execute(request, decision))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _host(self, request: _Request) -> WritingAdvisoryHost:
        existing = self._hosts.get(request.lane)
        assert request.factory is not None
        if existing is None:
            host = request.factory()
        elif existing[0] != request.configuration:
            host = existing[1]
            prepared = request.factory()
            try:
                host.adopt_execution(prepared)
            finally:
                self._close_host(prepared)
        else:
            host = existing[1]
        self._hosts[request.lane] = request.configuration, host
        return host

    async def _execute(self, request: _Request, decision: CommandDecision | None) -> None:
        with self._guard:
            request.task = asyncio.current_task()
            cancelled = request.cancellation_requested
        try:
            with request.progress.observe(), request.authentication.observe():
                if cancelled:
                    raise asyncio.CancelledError
                host = self._host(request)
                if decision is not None:
                    outcome = await host.decide(decision)
                elif request.conversation is not None:
                    outcome = await host.submit_in_conversation(request.arguments, request.conversation)
                else:
                    outcome = await host.submit(request.arguments)
                with self._guard:
                    cancelled = request.cancellation_requested
                    advice = outcome.advice
                    if (
                        outcome.result.status is CommandStatus.AWAITING_DECISION and advice is not None
                        and advice.agent_id == LEAD_ORCHESTRATOR and advice.purpose is AdvicePurpose.WORKFLOW_ADVICE
                        and advice.response_text == outcome.result.advisory_text
                    ):
                        request.lead_explanation = LeadExplanation(advice.response_text, outcome.response_metadata)
                if cancelled and outcome.result.status is CommandStatus.AWAITING_DECISION:
                    assert outcome.result.pending_id is not None
                    outcome = await host.decide(CommandDecision(outcome.result.pending_id, DecisionChoice.CANCEL))
            self._settle(request, outcome)
        except asyncio.CancelledError:
            self._settle(request, AdvisoryCommandOutcome(CommandResult(
                CommandStatus.CANCELLED, message="Advice request interrupted.",
            )))
            # Cancellation may occur before consuming an outstanding warning.
            self._retire_host(request.lane)
        except Exception as error:
            getLogger(__name__).debug("Advice worker failed", exc_info=True)
            self._settle(request, AdvisoryCommandOutcome(CommandResult(
                CommandStatus.FAILED, message=str(error) or "The advice request could not be completed.",
            )))
            self._retire_host(request.lane)

    def _settle(self, request: _Request, outcome: AdvisoryCommandOutcome) -> None:
        with self._guard:
            request.progress.close()
            request.task = None
            request.cancellation_requested = False
            request.outcome = outcome
            if outcome.result.status is CommandStatus.AWAITING_DECISION:
                request.state = "awaiting_decision"
                return
            if outcome.result.status is CommandStatus.COMPLETED:
                request.state = "completed"
            elif outcome.result.status is CommandStatus.CANCELLED:
                request.state = "cancelled"
                request.error = outcome.result.message
            else:
                request.state = "failed"
                request.error = outcome.result.message or "The advice request could not be completed."
            self._busy.pop(request.lane, None)
            request.factory = None
            request.configuration = None

    def _cancel_active(self, request: _Request) -> None:
        with self._guard:
            if request.task is not None:
                request.task.cancel()

    async def _shutdown(self) -> None:
        # The loop has already created every task admitted before retirement.
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        for lane in tuple(self._hosts):
            self._retire_host(lane)
        with self._guard:
            for request_id in tuple(self._busy.values()):
                self._settle(self._requests[request_id], AdvisoryCommandOutcome(CommandResult(
                    CommandStatus.CANCELLED, message="Advice request interrupted.",
                )))

    def _retire_host(self, lane: _Lane) -> None:
        previous = self._hosts.pop(lane, None)
        if previous is not None:
            self._close_host(previous[1])

    @staticmethod
    def _close_host(host: WritingAdvisoryHost) -> None:
        try:
            host.close()
        except Exception:
            getLogger(__name__).debug("Advice worker cleanup failed", exc_info=True)
