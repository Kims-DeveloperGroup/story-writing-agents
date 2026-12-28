"""Public application boundary for one attached v3 writing session."""

from __future__ import annotations

from asyncio import Runner
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import replace
from logging import getLogger
from os.path import abspath
from pathlib import Path
from threading import RLock
from types import MappingProxyType
from typing import TYPE_CHECKING
from uuid import uuid4

from .advisory_provider import AdvisoryProviderAuthenticationRequired, BrowserAuthenticationProvider
from .advisory_provider_selection import resolve_advisory_provider
from .agents import LEAD_ORCHESTRATOR, PLOT_ARCHITECT, ROSTER
from .config import ConfigManager
from .errors import StoryWritingAgentsError, WorkspaceFormatError, WorkspaceSecurityError
from .git.selected_story_commits import SelectedCommitPathSummary, SelectedCommitPreview, SelectedCommitResult
from .git.session_contracts import GitSessionResourceInventory, GitSessionResourceState
from .interactive_terminal import InteractiveTerminal, MenuTheme
from .provider_adapter import AgentExecutionProfile, ExecutionValueSource
from .provider_execution_profiles import resolve_execution_profiles
from .workspace.root_contracts import WorkspaceRootRole, workspace_root_role
from .workspace.schema import WRITING_WORKSPACE_SCHEMA_VERSION
from .workspace.session_artifact_binding import (
    SessionArtifactBinding, SessionArtifactBindingError, SessionArtifactGenerationPin,
    compose_session_artifact_binding,
)
from .workspace.session_resources import list_session_resources, provision_session_resources
from .workspace.writing_workspace import WritingWorkspace, require_writing_workspace, workspace_format
from .writing_advisory_history import (
    AdvisoryConversation,
    AdvisoryConversationStore,
    AdvisoryHistoryTurn,
    AdvisoryPendingTurn,
)
from .writing_advisory_host import (
    AdvisoryCommandOutcome,
    AdvisoryConversationRequest,
    RunWritingAdvice,
    ResumeAdviceGuard,
    WritingAdvisoryHost,
    observe_advice_resume_guard,
)
from .writing_advice import AdviceProviderBinding, AdviceStale
from .writing_advice_requests import AdviceRequestSnapshot, WritingAdviceRequests
from .writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
from .writing_artifacts import (ArtifactContentSnapshot, ArtifactReference, ArtifactSelectionAccess, canonical_artifact_kind)
from .writing_artifacts.outline_review import SavedOutlineReviewSnapshot
from .writing_commands import (
    AuthoringTarget,
    AskSpecialist,
    CommandDecision,
    CommandResult,
    CommandStatus,
    CreateManuscript,
    DecisionChoice,
    DocumentRevision,
    OpenDocument,
    ReviewDocument,
    WritingArguments,
    WritingWarningAcknowledgements,
)
from .writing_codex_path import LocalPathIdentity, find_story_antigravity, find_story_codex
from .writing_commit_host import WritingCommitHost, inspect_writing_commit
from .writing_commit_view import open_selected_commit
from .writing_document_host import load_session_writing_document
from .writing_editor import WritingEditor
from .writing_editor_session import SessionEditorWorkspace
from .writing_history import HistoryDetail, HistoryPage, HistoryRecording, HistoryWarning, WritingHistoryStore
from .writing_request_auth import open_login_browser, request_browser_authentication, request_browser_code
from .writing_response_metadata import ResponseMetadata
from .writing_lobby_view import WritingWaitScreen, run_writing_wait
from .writing_outline import (
    OutlineBusy, OutlineError, OutlineHelp, OutlineProviderResult, OutlineRequest, OutlineUnavailable,
)
from .writing_outline.transport import PlotConversation, run_plot_outline
from .writing_outline_session_state import OutlineGuidePersistence, OutlineSessionState

if TYPE_CHECKING:
    from .writing_editor_view import WritingEditorView

__all__ = ["WritingSession"]


class WritingSession:
    """Attach to a v3 Git session without starting or authenticating a provider."""

    def __init__(
        self,
        root: Path,
        session_id: str,
        *,
        profiles: Mapping[str, AgentExecutionProfile] | None = None,
        codex_model_override: str | None = None,
        codex_executable: Path | None = None,
        language_by_agent: Mapping[str, str] | None = None,
        timeout_seconds: float = 60.0,
        refresh_profiles: Callable[[], Mapping[str, AgentExecutionProfile] | None] | None = None,
    ) -> None:
        workspace = require_writing_workspace(root)
        if workspace.session_id is not None and workspace.session_id != session_id:
            raise WorkspaceFormatError("The workspace belongs to a different writing session.")
        self._profiles, self._languages = resolve_writing_advice_profiles(
            workspace, profiles, language_by_agent, codex_model_override=codex_model_override,
        )
        if codex_executable is not None and not codex_executable.is_absolute():
            raise ValueError("The configured Codex executable requires an absolute path.")
        self._explicit_codex_executable = codex_executable
        self._timeout_seconds = timeout_seconds
        self._refresh_profiles = refresh_profiles
        self._binding = compose_session_artifact_binding(workspace.main_root, session_id)
        self._advisory_history = self._open_advisory_history()
        self._history = self._open_history()
        self._workspace = SessionEditorWorkspace(self._binding)
        self._outline_state = OutlineSessionState(self._binding)
        self._warning_acknowledgements = WritingWarningAcknowledgements()
        self._commands = self._open_commands()
        self._advice_guard = RLock()
        self._advice_generation = 0
        self._advice_requests = WritingAdviceRequests()
        self._command_users: dict[WritingAdvisoryHost, int] = {}
        self._active_command_calls = 0
        self._outline_help: OutlineHelp | None = None
        self._plot_conversation = PlotConversation()
        self._commit_host: WritingCommitHost | None = None
        self._editor: WritingEditor | None = None
        self._editor_runner: Runner | None = None
        self._pending_create: tuple[str, str] | None = None
        self._new_manuscripts: set[str] = set()
        self._rebind_after_commit = False
        self._closed = False

    @classmethod
    def create(
        cls,
        root: Path,
        session_id: str,
        *,
        profiles: Mapping[str, AgentExecutionProfile] | None = None,
        codex_model_override: str | None = None,
        codex_executable: Path | None = None,
        language_by_agent: Mapping[str, str] | None = None,
        timeout_seconds: float = 60.0,
        refresh_profiles: Callable[[], Mapping[str, AgentExecutionProfile] | None] | None = None,
    ) -> WritingSession:
        """Provision the branch, worktree and internal anchor from a v3 main root."""
        workspace = require_writing_workspace(root)
        if workspace.session_id is not None:
            raise WorkspaceFormatError("Create a writing session from the main workspace.")
        resources = provision_session_resources(workspace.main_root, session_id)
        if resources.state is not GitSessionResourceState.READY:
            raise WorkspaceFormatError("The writing session requires recovery before attachment.")
        return cls(
            workspace.main_root,
            session_id,
            profiles=profiles,
            codex_model_override=codex_model_override,
            codex_executable=codex_executable,
            language_by_agent=language_by_agent,
            timeout_seconds=timeout_seconds, refresh_profiles=refresh_profiles,
        )

    @staticmethod
    def list(root: Path) -> GitSessionResourceInventory:
        """List v3 session resources and expose readiness without changing state."""
        return list_session_resources(require_writing_workspace(root).main_root)

    @staticmethod
    def inspect_commit(root: Path, session_id: str) -> SelectedCommitResult | None:
        """Inspect the recorded outcome from the v3 main root without attaching."""
        lexical = Path(abspath(root.expanduser()))
        physical = lexical.parent.resolve() / lexical.name
        role, _, main_root = workspace_root_role(physical)
        if role is not WorkspaceRootRole.MAIN or workspace_format(physical) != WRITING_WORKSPACE_SCHEMA_VERSION:
            raise WorkspaceFormatError("Inspect Commit recovery from the main writing workspace.")
        return inspect_writing_commit(main_root, session_id)

    @property
    def root(self) -> Path:
        return self._binding.resources.identity.main_root

    @property
    def session_id(self) -> str:
        return self._binding.resources.identity.session_id

    def __enter__(self) -> WritingSession:
        self._require_open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Retire pending decisions and in-memory editor state."""
        # Revoke Plot admission before waiting for settings or History I/O.
        self._plot_conversation.stop_admissions()
        with self._advice_guard:
            if self._closed:
                return
            self._closed = True
        try:
            try:
                self._advice_requests.retire()
            finally:
                self._close_commands()
        finally:
            try:
                close_editor = getattr(self._editor, "close", None)
                if callable(close_editor):
                    close_editor()
                if self._outline_help is not None:
                    self._outline_help.close()
                    self._outline_help = None
            finally:
                try:
                    self._plot_conversation.close()
                finally:
                    self._outline_state.close()
        if self._commit_host is not None:
            self._commit_host.close()
        if self._editor_runner is not None:
            self._editor_runner.close()
        self._pending_create = None
        self._new_manuscripts.clear()
        self._editor = None

    def open_outline_help(
        self, buffer: str, *, path: str = AuthoringTarget.GLOBAL_OUTLINE.value,
    ) -> OutlineHelp:
        """Start Plot assistance for the current, potentially unsaved outline buffer."""
        self._ensure_binding()
        if path != AuthoringTarget.GLOBAL_OUTLINE.value:
            raise OutlineError("Outline help is available for the overall outline.")
        if self._outline_help is not None and not self._outline_help.closed:
            raise OutlineBusy("An outline help session is already open.")
        history = self._history
        restore, persistence = self._outline_state.open(history)
        group_id = restore.history_group_id
        explicit_executable = self._explicit_codex_executable
        root = self.root
        current_call: ContextVar[_OutlineCallRecording | None] = ContextVar("outline_call", default=None)
        execution_snapshot: ContextVar[tuple[Mapping[str, AgentExecutionProfile], str | None, float] | None] = (
            ContextVar("outline_execution_snapshot", default=None)
        )

        @contextmanager
        def capture_execution():
            # Freeze request values before waiting for an earlier host turn.
            with self._advice_guard:
                if self._closed:
                    raise OutlineUnavailable("The outline help session is no longer attached.")
                self._plot_conversation.require_admissions()
                self._refresh_advice_profiles()
                profiles = MappingProxyType(dict(self._profiles))
                snapshot = (profiles, self._languages.get(PLOT_ARCHITECT), self._timeout_seconds)
            token = execution_snapshot.set(snapshot)
            try:
                yield
            finally:
                execution_snapshot.reset(token)

        @contextmanager
        def current_session():
            with self._advice_guard:
                if self._closed:
                    raise OutlineUnavailable("The outline help session is no longer attached.")
                self._plot_conversation.require_admissions()
                yield

        def require_current(call: _OutlineCallRecording) -> None:
            try:
                call.require_current()
            except BaseException as error:
                try:
                    self._plot_conversation.invalidate()
                except Exception as cleanup:
                    error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
                raise

        @contextmanager
        def record_call(request: OutlineRequest):
            snapshot = execution_snapshot.get()
            if snapshot is None:
                raise OutlineUnavailable("The outline request has no active session.")
            profiles, language, timeout = snapshot
            profile = profiles[PLOT_ARCHITECT]
            with ExitStack() as resources:
                # Admission and History creation are synchronized with session
                # close. No lock or repository access crosses the await below.
                with self._advice_guard:
                    if self._closed:
                        raise OutlineUnavailable("The outline help session is no longer attached.")
                    self._plot_conversation.require_admissions()
                    try:
                        binding = persistence.operation_binding()
                        with binding.open_ready_resources():
                            pass
                        pin = binding.acquire_generation_pin()
                        resources.callback(pin.close)
                        persistence.require_active()
                        binding.require_generation_pin(pin)
                    except SessionArtifactBindingError as error:
                        try:
                            self._plot_conversation.invalidate()
                        except Exception as cleanup:
                            error.add_note(f"Plot conversation cleanup failed: {type(cleanup).__name__}")
                        unavailable = OutlineUnavailable("The outline worktree is no longer available.")
                        for note in getattr(error, "__notes__", ()):
                            unavailable.add_note(note)
                        raise unavailable from None
                    task = request.writer_task
                    phase_label = {
                        "guide": "개요 안내", "review": "개요 평가", "placement": "개요 배치",
                        "edit": "개요 편집", "transform": "개요 변환",
                    }[request.phase.value]
                    title = str(task.get("answer") or task.get("directive") or phase_label)
                    sources = [{
                        "path": reference.path, "sha256": reference.sha256,
                        "kind": "virtual_outline", "line_range": [reference.start_line, reference.last_line],
                        "writer_selected": reference.writer_selected,
                        "source": "saved" if reference.writer_selected else "outline",
                    } for reference in request.references]
                    recording = resources.enter_context(history.record(
                        agent_id=PLOT_ARCHITECT, activity="outline_" + request.phase.value, title=title,
                        request={**task, "purpose": request.phase.value, "sources": sources},
                        group_id=group_id, group_title="Outline Help",
                        provider=profile.provider, model=profile.model, effort=profile.effort, language=language,
                        timeout_seconds=timeout,
                    ))
                    call = _OutlineCallRecording(
                        recording, persistence, binding, pin, profile=profile,
                        executable=_plot_executable(profile.provider, explicit_executable, profiles, root),
                        language=language, timeout_seconds=timeout, current_session=current_session,
                    )
                    require_current(call)
                token = current_call.set(call)
                try:
                    yield call
                finally:
                    current_call.reset(token)

        async def request_outline(
            request: OutlineRequest, *, observer: Callable[[str, dict[str, object]], None] | None = None,
        ) -> OutlineProviderResult:
            # The call's recording context owns this worker's generation pin.
            call = current_call.get()
            if call is None:
                raise OutlineUnavailable("The outline request has no active session.")
            require_current(call)
            work_id = request.writer_task.get("work_id")
            scope = (group_id, work_id, call.generation_provenance()) if type(work_id) is str and work_id else ()

            async def run() -> OutlineProviderResult:
                return await run_plot_outline(
                    request,
                    provider=call.profile.provider,
                    executable=call.executable,
                    model=call.profile.model,
                    effort=call.profile.effort,
                    language=call.language,
                    timeout_seconds=call.timeout_seconds,
                    conversation=self._plot_conversation,
                    scope=scope,
                    **({"observer": observer} if observer is not None else {}),
                )

            try:
                response = await run()
            except AdvisoryProviderAuthenticationRequired as error:
                adapter = resolve_advisory_provider(call.profile.provider)
                executable = call.executable
                outline = self._outline_help
                if not isinstance(adapter, BrowserAuthenticationProvider) or executable is None or outline is None:
                    raise OutlineUnavailable(str(error)) from None
                view = outline.view()
                expected = (view.revision, view.state_revision, view.draft_sha256)
                try:
                    resumed = await request_browser_authentication(
                        call.profile.provider,
                        lambda: adapter.browser_login(
                            executable, open_browser=open_login_browser, request_code=request_browser_code,
                        ),
                    )
                except (OSError, RuntimeError) as failure:
                    messages = {
                        "google_denied": "Google 인증이 취소되거나 거절되었습니다.",
                        "token_exchange": "Google 승인으로 AGY 자격을 발급받지 못했습니다.",
                        "credential_write": "AGY가 비공개 로그인 자격을 저장하지 못했습니다.",
                        "account_access": "Google 계정의 AGY 이용 권한을 확인하지 못했습니다.",
                        "invalid_callback": "브라우저에서 유효한 인증 결과가 돌아오지 않았습니다.",
                        "network": "Google 인증 서버에 연결하지 못했습니다.",
                        "restricted_operation": "격리된 로그인 프로세스가 인증 작업을 완료하지 못했습니다.",
                        "additional_interaction": "Google 로그인에 추가 확인이 필요합니다.",
                        "browser_open": "Google 로그인 페이지를 열지 못했습니다.",
                        "missing_credential": "Google 인증 뒤 AGY 자격 파일이 만들어지지 않았습니다.",
                        "local_storage": "AGY의 비공개 로그인 저장소를 사용할 수 없습니다.",
                        "timeout": "Google 로그인 대기 시간이 끝났습니다.",
                    }
                    code = getattr(failure, "code", "")
                    code = code if type(code) is str and code in messages else "native_exit"
                    call.observe("outcome", {"status": "failed", "stage": "provider_authentication", "reason": code})
                    notice = messages.get(code, "Google 로그인을 완료하지 못했습니다.")
                    raise OutlineUnavailable(notice + " 기존 개요를 보존했습니다.") from None
                if not resumed:
                    raise OutlineUnavailable(str(error)) from None
                require_current(call)
                view = outline.view()
                with self._advice_guard:
                    self._refresh_advice_profiles()
                    current_profile = self._profiles[PLOT_ARCHITECT]
                    current_language = self._languages.get(PLOT_ARCHITECT)
                    unchanged = (
                        current_profile == call.profile
                        and current_language == call.language
                        and self._timeout_seconds == call.timeout_seconds
                        and _plot_executable(current_profile.provider, explicit_executable, self._profiles, root) == executable
                    )
                if not unchanged or (view.revision, view.state_revision, view.draft_sha256) != expected or any(
                    (metadata := outline.reference_source_metadata(source.path.removeprefix("saved/"))) is None
                    or metadata[0] != source.sha256
                    for source in request.references if source.writer_selected
                ):
                    raise OutlineUnavailable("로그인 중 개요나 설정이 변경되었습니다. 현재 상태에서 다시 요청하세요.")
                try:
                    response = await run()
                except AdvisoryProviderAuthenticationRequired as retry_error:
                    raise OutlineUnavailable(str(retry_error)) from None
            require_current(call)
            return response

        def read_selected_sources(paths: tuple[str, ...]) -> tuple[ArtifactContentSnapshot, ...]:
            binding = persistence.operation_binding()
            with binding.open_ready_resources() as access:
                snapshots: list[ArtifactContentSnapshot] = []
                for path in paths:
                    try:
                        snapshots.extend(access.repository.read_current((path,)))
                    except (OSError, WorkspaceFormatError, WorkspaceSecurityError):
                        # A saved selection may disappear, become inaccessible
                        # or contain unsupported bytes. Keep other selections
                        # readable; the binding itself still postvalidates.
                        continue
            return tuple(snapshots)

        self._outline_help = OutlineHelp(
            buffer, request_outline, record_call=record_call,
            reference_access=ArtifactSelectionAccess(read_selected_sources),
            take_history_warnings=lambda: history.take_warnings(group_id=group_id),
            restore=restore, persistence=persistence,
            invalidate_provider=self._plot_conversation.invalidate,
            provider_lease=self._plot_conversation.host_turn,
            capture_execution=capture_execution,
            host_commit=current_session,
        )
        return self._outline_help

    def list_history(
        self, *, conversation_id: str | None = None, agent_id: str | None = None,
        activity: str | None = None, limit: int = 50, before: str | None = None,
    ) -> HistoryPage:
        """Read one page of passive activity in this physical writing session."""
        self._ensure_binding()
        pin = self._binding.acquire_generation_pin()
        try:
            page = self._history.list(conversation_id=conversation_id, agent_id=agent_id, activity=activity,
                                      limit=limit, before=before)
            self._binding.require_generation_pin(pin)
            return page
        finally:
            pin.close()

    def read_history(self, record_id: str) -> HistoryDetail:
        """Read the saved transcript and observed exchange without invoking a provider."""
        self._ensure_binding()
        pin = self._binding.acquire_generation_pin()
        try:
            detail = self._history.read(record_id)
            self._binding.require_generation_pin(pin)
            return detail
        finally:
            pin.close()

    def take_history_warnings(
        self, *, command_id: str | None = None, group_id: str | None = None,
    ) -> tuple[HistoryWarning, ...]:
        """Consume recording warnings from this attachment without executing an operation."""
        return self._history.take_warnings(command_id=command_id, group_id=group_id)

    async def submit(
        self, arguments: WritingArguments, *, run_advice: RunWritingAdvice | None = None,
        interactive_authentication: bool = False,
        expected_advice_generation: int | None = None,
    ) -> AdvisoryCommandOutcome:
        """Admit one explicit file or advisory command in the current binding."""
        self._ensure_binding()
        with self._command_admission() as commands:
            if commands is None:
                return self._busy_command()
            with self._advice_guard:
                if (expected_advice_generation is not None
                        and expected_advice_generation != self._advice_generation):
                    return AdvisoryCommandOutcome(CommandResult(
                        CommandStatus.NEEDS_INPUT, message="설정이 변경되었습니다. 현재 상태에서 다시 요청하세요.",
                    ))
                guard = (self._advice_auth_snapshot(
                    self._binding, dict(self._profiles), dict(self._languages), self._timeout_seconds,
                )[3] if interactive_authentication else None)
            if interactive_authentication:
                assert guard is not None
                with observe_advice_resume_guard(guard):
                    outcome = await commands.submit(arguments, run_advice=run_advice)
            else:
                outcome = await commands.submit(arguments, run_advice=run_advice)
            if isinstance(arguments, CreateManuscript):
                result = outcome.result
                if result.status is CommandStatus.COMPLETED:
                    self._new_manuscripts.add(arguments.path)
                elif result.status is CommandStatus.AWAITING_DECISION and result.pending_id is not None:
                    self._pending_create = result.pending_id, arguments.path
            return outcome

    def file_command_route(self) -> tuple[bool, int]:
        """Capture the Lead route and its generation without starting provider work."""
        with self._advice_guard:
            self._ensure_binding()
            self._refresh_advice_profiles()
            profile = self._profiles.get(LEAD_ORCHESTRATOR)
            return profile is not None and profile.provider == "antigravity", self._advice_generation

    async def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        """Consume one current advisory/file warning decision for its exact command."""
        self._ensure_binding()
        with self._command_admission(deciding=True) as commands:
            assert commands is not None
            outcome = await commands.decide(decision)
            pending = self._pending_create
            if pending is not None and pending[0] == decision.pending_id:
                self._pending_create = None
                if decision.choice is DecisionChoice.IGNORE and outcome.result.status is CommandStatus.COMPLETED:
                    self._new_manuscripts.add(pending[1])
            return outcome

    def create_advisory_conversation(self, agent_id: str, title: str) -> AdvisoryConversation:
        """Start an empty specialist conversation without invoking the provider."""
        self._ensure_binding()
        return self._advisory_history.create(agent_id, title)

    def list_advisory_conversations(self) -> tuple[AdvisoryConversation, ...]:
        """List the conversations in this Git working session."""
        self._ensure_binding()
        return self._advisory_history.list()

    def read_advisory_conversation(
        self, conversation_id: str,
    ) -> tuple[AdvisoryConversation, tuple[AdvisoryHistoryTurn, ...], AdvisoryPendingTurn | None]:
        """Open recorded discussion without opening a Codex thread."""
        self._ensure_binding()
        conversation = self._advisory_history.get(conversation_id)
        turns = self._advisory_history.history(conversation_id)
        metadata = self._history.advisory_response_metadata(
            conversation_id, conversation.agent_id, turns,
        )
        return (
            conversation,
            tuple(replace(turn, response_metadata=metadata.get(turn.request_id)) for turn in turns),
            self._advisory_history.pending(conversation_id),
        )

    async def submit_advisory_turn(
        self,
        conversation_id: str,
        arguments: AskSpecialist | ReviewDocument,
        *,
        request_id: str | None = None,
        prior_review_id: str | None = None,
        retry_of_request_id: str | None = None,
        run_advice: RunWritingAdvice | None = None,
    ) -> AdvisoryCommandOutcome:
        """Submit an explicit request in a selected specialist conversation."""
        self._ensure_binding()
        with self._command_admission() as commands:
            if commands is None:
                return self._busy_command()
            return await commands.submit_in_conversation(
                arguments, AdvisoryConversationRequest(conversation_id, request_id, prior_review_id, retry_of_request_id),
                run_advice=run_advice,
            )

    def _advice_auth_snapshot(
        self, binding: SessionArtifactBinding, profiles: dict[str, AgentExecutionProfile],
        languages: dict[str, str], timeout: float,
    ) -> tuple[LocalPathIdentity | None, tuple[int, int, int, int] | None, Path | None, ResumeAdviceGuard]:
        """Capture the session and executable once for a request-bound login."""
        agy = (find_story_antigravity(self.root)
               if any(profile.provider == "antigravity" for profile in profiles.values()) else None)

        def executable_stamp() -> tuple[int, int, int, int] | None:
            if agy is None or not agy.current():
                return None
            try:
                status = agy.path.lstat()
                if (status.st_dev, status.st_ino) != (agy.device, agy.inode):
                    return None
                return status.st_mode, status.st_size, status.st_mtime_ns, status.st_ctime_ns
            except OSError:
                return None

        agy_stamp = executable_stamp()
        agy_executable = agy.path if agy is not None and agy_stamp is not None else None
        generation = self._advice_generation

        def require_resume_current(agent: str, selected: AdviceProviderBinding) -> None:
            # Commit/detach may wait for a worker while holding this guard.
            if not self._advice_guard.acquire(blocking=False):
                raise AdviceStale("세션 상태를 확인한 뒤 다시 요청하세요.")
            try:
                if (self._closed or self._rebind_after_commit or self._binding is not binding
                        or self._advice_generation != generation or self._profiles != profiles
                        or self._languages != languages or self._timeout_seconds != timeout
                        or agent not in profiles or profiles[agent].provider != selected.provider
                        or profiles[agent].model != selected.model or profiles[agent].effort != selected.effort
                        or selected.language != languages.get(agent) or selected.timeout_seconds != timeout
                        or agy is None or agy_stamp is None or selected.executable != agy_executable
                        or find_story_antigravity(self.root) != agy or executable_stamp() != agy_stamp):
                    raise AdviceStale("로그인 중 요청이나 설정이 변경되었습니다. 다시 요청하세요.")
                try:
                    current = binding.transfer_to_current_thread()
                    pin = current.acquire_generation_pin()
                    try:
                        current.require_generation_pin(pin)
                    finally:
                        pin.close()
                except (SessionArtifactBindingError, OSError, ValueError):
                    raise AdviceStale("로그인 중 세션이 변경되었습니다. 다시 요청하세요.") from None
            finally:
                self._advice_guard.release()

        return agy, agy_stamp, agy_executable, require_resume_current

    def start_advice_request(
        self, arguments: AskSpecialist | ReviewDocument, *, document_path: str,
        conversation_id: str | None = None, prior_review_id: str | None = None,
        retry_of_request_id: str | None = None,
    ) -> AdviceRequestSnapshot:
        """Admit one independent editor request without blocking the presenting interface."""
        if not isinstance(arguments, (AskSpecialist, ReviewDocument)):
            raise ValueError("Choose a specialist advisory request.")
        if canonical_artifact_kind(document_path) is None:
            raise ValueError("Choose a writing document.")
        if isinstance(arguments, ReviewDocument) and document_path != arguments.target.path:
            raise ValueError("Choose the document targeted by this review.")
        with self._advice_guard:
            self._ensure_binding()
            self._refresh_advice_profiles()
            conversation = None
            if conversation_id is not None:
                selected = self._advisory_history.get(conversation_id)
                if arguments.agent_id != selected.agent_id:
                    raise ValueError("Choose the specialist assigned to the conversation.")
                conversation = AdvisoryConversationRequest(
                    conversation_id, prior_review_id=prior_review_id, retry_of_request_id=retry_of_request_id,
                )
            elif prior_review_id is not None or retry_of_request_id is not None:
                raise ValueError("Choose the conversation containing the earlier request.")

            binding, history, trace = self._binding, self._advisory_history, self._history
            acknowledgements = self._warning_acknowledgements
            profiles, languages = dict(self._profiles), dict(self._languages)
            timeout = self._timeout_seconds
            executable = _codex_path(self._explicit_codex_executable, profiles, self.root)
            agy_active = any(profile.provider == "antigravity" for profile in profiles.values())
            agy, agy_stamp, agy_executable, require_resume_current = self._advice_auth_snapshot(
                binding, profiles, languages, timeout,
            )
            generation = self._advice_generation

            def open_host() -> WritingAdvisoryHost:
                return WritingAdvisoryHost.open_session(
                    binding.transfer_to_current_thread(), profiles, codex_executable=executable,
                    language_by_agent=languages, timeout_seconds=timeout, history=history, trace_history=trace,
                    acknowledgements=acknowledgements,
                    **({"antigravity_executable": agy_executable, "resume_guard": require_resume_current}
                       if agy_active else {}),
                )

            configuration = (profiles, languages, timeout, executable)
            if agy_active:
                configuration = (*configuration, agy, agy_stamp, generation)
            return self._advice_requests.start(
                arguments, document_path, conversation, configuration, open_host,
            )

    def poll_advice_request(self, request_id: str) -> AdviceRequestSnapshot:
        """Read one independent request by its attachment-local identity."""
        self._require_open()
        return self._advice_requests.poll(request_id)

    def list_advice_requests(self) -> tuple[AdviceRequestSnapshot, ...]:
        """Return the chronological requests retained by the attached editor."""
        self._require_open()
        return self._advice_requests.snapshots()

    def decide_advice_request(self, request_id: str, decision: CommandDecision) -> AdviceRequestSnapshot:
        """Resume or cancel only the exact warning belonging to this request."""
        self._require_open()
        return self._advice_requests.decide(request_id, decision)

    def cancel_advice_request(self, request_id: str) -> AdviceRequestSnapshot:
        """Request interruption and retain the operation until the owning task settles."""
        self._require_open()
        return self._advice_requests.cancel(request_id)

    def begin_advice_authentication(self, request_id: str) -> AdviceRequestSnapshot:
        """Start the provider login bound to this still-current Advice request."""
        self._require_open()
        return self._advice_requests.begin_authentication(request_id)

    def provide_advice_authentication_code(self, request_id: str, code: str) -> AdviceRequestSnapshot:
        """Forward the one-time login code only to its originating request."""
        self._require_open()
        return self._advice_requests.provide_authentication_code(request_id, code)

    def load_document(self, path: str) -> DocumentRevision:
        """Inspect one guarded saved revision without initiating an advisory call."""
        self._ensure_binding()
        return load_session_writing_document(self._binding, path)

    def read_saved_outline_review(self) -> SavedOutlineReviewSnapshot:
        """Read the dedicated review state from this session's guarded worktree."""
        self._ensure_binding()
        with self._binding.open_ready_resources() as access:
            return access.repository.read_saved_outline_review()

    def save_outline_review(
        self, payload: bytes, *, expected_outline_sha256: str, expected_review_sha256: str | None,
    ) -> SavedOutlineReviewSnapshot:
        """Save only review bytes bound to the current saved outline and review."""
        self._ensure_binding()
        with self._binding.open_ready_resources() as access:
            return access.repository.save_outline_review(
                payload, expected_outline_sha256=expected_outline_sha256,
                expected_review_sha256=expected_review_sha256,
            )

    def opened_document(self, request_id: str) -> DocumentRevision | None:
        """Return the exact saved bytes presented by a completed Open command."""
        self._ensure_binding()
        return self._workspace.opened_document(request_id)

    def manuscripts(self) -> tuple[str, ...]:
        """List currently saved manuscripts in the attached v3 session."""
        self._ensure_binding()
        return self._workspace.manuscripts()

    def available_references(self) -> tuple[ArtifactReference, ...]:
        """List eligible saved references without starting an advisory request."""
        self._ensure_binding()
        return self._workspace.available_references()

    def has_unsaved_changes(self, path: str) -> bool:
        """Report whether the retained editor holds changes for this path."""
        return self._editor is not None and self._editor.has_unsaved_changes(path)

    def _prepare_editor(self, initial: OpenDocument) -> WritingEditor:
        self._ensure_binding()
        draft = None
        if initial.mode is AuthoringTarget.MANUSCRIPT and initial.document_path in self._new_manuscripts:
            revision = self.load_document(initial.document_path)
            if revision.sha256 is None:
                draft = revision
            else:
                self._new_manuscripts.discard(initial.document_path)
        if self._editor is None:
            self._editor_runner = Runner()
            commands = _EditorCommands(self, self._editor_runner)
            self._editor = WritingEditor(commands, self._workspace, initial, conversations=commands)
        self._editor.select_document(initial, draft=draft)
        return self._editor

    def editor(
        self, terminal: InteractiveTerminal, initial: OpenDocument, *, theme: MenuTheme | None = None,
        navigate: Callable[[str], bool | MenuTheme] | None = None,
        advice_auth: Callable[[WritingEditorView], bool] | None = None,
        retained: WritingWaitScreen | None = None,
    ) -> WritingEditor:
        """Borrow the terminal and retain this session's editor across exits."""
        if theme is None:
            editor = self._prepare_editor(initial)
        else:
            if retained is None:
                retained = WritingWaitScreen(self.root.name)
            editor = run_writing_wait(
                terminal, theme, "Preparing editor…", self.session_id, lambda: self._prepare_editor(initial),
                fallback_notice=False, retained=retained,
            )

        def open_commit() -> None:
            result = self.commit(terminal, theme=theme)
            if result is not None and result.status is CommandStatus.COMPLETED:
                self._ensure_binding()

        def navigate_editor(action: str) -> bool | MenuTheme:
            nonlocal theme
            assert navigate is not None
            result = navigate(action)
            if isinstance(result, MenuTheme):
                theme = result
            return result

        editor.open(
            terminal, theme=theme, commit=open_commit, navigate=navigate_editor if navigate else None,
            workspace_name=self.root.name, session_name=self.session_id, advice_auth=advice_auth, retained=retained,
        )
        return editor

    def commit(
        self, terminal: InteractiveTerminal, *, theme: MenuTheme | None = None,
    ) -> CommandResult | None:
        """Select saved revisions, preview and explicitly confirm Commit in the terminal."""
        return self._after_commit(open_selected_commit(self._commits(), terminal, theme=theme))

    def commit_candidates(self) -> tuple[SelectedCommitPathSummary, ...]:
        """List exact saved revisions eligible for a local Commit."""
        return self._commits().candidates()

    def prepare_commit(self, selected_paths: tuple[str, ...], message: str) -> SelectedCommitPreview:
        """Prepare the selected path and message preview without writing Git history."""
        return self._commits().prepare(selected_paths, message)

    def confirm_commit(self, preview_id: str) -> CommandResult:
        """Explicitly confirm the exact current preview from the user interface."""
        result = self._commits().confirm(preview_id)
        self._after_commit(result)
        return result

    def decide_commit(self, decision: CommandDecision) -> CommandResult:
        """Resolve a confirmed Commit's separate warning decision."""
        result = self._commits().decide(decision)
        self._after_commit(result)
        return result

    def finish_commit_confirmation(self, final_id: str, *, approved: bool) -> CommandResult:
        """Approve or cancel the one-use Commit confirmation after warnings."""
        result = self._commits().finish_confirmation(final_id, approved=approved)
        self._after_commit(result)
        return result

    def _commits(self) -> WritingCommitHost:
        self._ensure_binding()
        if self._commit_host is None:
            self._commit_host = WritingCommitHost(self._binding)
        return self._commit_host

    def _after_commit(self, result: CommandResult | None) -> CommandResult | None:
        if result is not None and result.status is CommandStatus.COMPLETED:
            with self._advice_guard:
                self._require_open()
                self._advice_requests.retire()
                self._close_commands()
                self._pending_create = None
                self._rebind_after_commit = True
                # An open guide can continue directly after a review-only Commit.
                # Refresh its exact session binding without changing the Commit result.
                try:
                    self._ensure_binding()
                except (StoryWritingAgentsError, OSError, ValueError):
                    pass
        return result

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("The writing session is closed.")

    def _ensure_binding(self) -> None:
        with self._advice_guard:
            self._require_open()
            if workspace_format(self.root) != WRITING_WORKSPACE_SCHEMA_VERSION:
                raise WorkspaceFormatError("The writing workspace format changed. Reopen the session.")
            if self._rebind_after_commit:
                binding = compose_session_artifact_binding(self.root, self.session_id)
                self._plot_conversation.invalidate()
                self._outline_state.rebind(binding)
                self._binding = binding
                self._workspace.bind(self._binding)
                self._advisory_history = self._open_advisory_history()
                self._history = self._open_history()
                commands = self._open_commands()
                self._commands.close()
                self._commands = commands
                self._rebind_after_commit = False

    def update_advice_settings(
        self, profiles: Mapping[str, AgentExecutionProfile] | None,
        language_by_agent: Mapping[str, str] | None,
        *,
        codex_model_override: str | None = None,
        timeout_seconds: float | None = None,
        persist: Callable[[], None] | None = None,
        refresh_profiles: Callable[[], Mapping[str, AgentExecutionProfile] | None] | None = None,
    ) -> None:
        """Prepare new request settings and persist before publishing the replacement."""
        with self._advice_guard:
            self._ensure_binding()
            workspace = require_writing_workspace(self.root)
            resolved, languages = resolve_writing_advice_profiles(
                workspace, profiles, language_by_agent, codex_model_override=codex_model_override,
            )
            timeout = self._timeout_seconds if timeout_seconds is None else timeout_seconds
            replacement = self._open_commands_with(resolved, languages, timeout_seconds=timeout)
            try:
                if persist is not None:
                    persist()
                self._require_open()
            except BaseException:
                self._retire_commands(replacement)
                raise
            previous = self._commands
            self._profiles, self._languages, self._timeout_seconds = resolved, languages, timeout
            self._advice_generation += 1
            self._refresh_profiles = refresh_profiles
            if previous in self._command_users:
                self._commands = replacement
            else:
                self._install_execution(previous, replacement)

    def _refresh_advice_profiles(self) -> None:
        """Consume the existing startup catalog result at request admission."""
        if self._refresh_profiles is not None:
            profiles = self._refresh_profiles()
            if profiles is not None:
                if profiles != self._profiles:
                    self.update_advice_settings(profiles, self._languages)
                self._refresh_profiles = None

    def _install_execution(self, commands: WritingAdvisoryHost, prepared: WritingAdvisoryHost) -> None:
        try:
            commands.adopt_execution(prepared)
        except Exception:
            getLogger(__name__).debug("Previous Advice connection cleanup failed.", exc_info=True)
        finally:
            self._retire_commands(prepared)

    def _close_commands(self) -> None:
        """Revoke every admitted host when session command authority ends."""
        with self._advice_guard:
            previous = tuple(commands for commands in self._command_users if commands is not self._commands)
            # Revoked admissions can still unwind, but must not retire the same host again.
            self._command_users.clear()
            try:
                self._commands.close()
            finally:
                for commands in previous:
                    self._retire_commands(commands)
                self._warning_acknowledgements.clear()

    @staticmethod
    def _retire_commands(commands: WritingAdvisoryHost) -> None:
        # Host close revokes its command authority before closing the provider
        # connection. Cleanup cannot invalidate a committed settings update or
        # replace the outcome of a request that has already unwound.
        try:
            commands.close()
        except Exception:
            getLogger(__name__).debug("Replaced Advice host cleanup failed.", exc_info=True)

    @staticmethod
    def _busy_command() -> AdvisoryCommandOutcome:
        return AdvisoryCommandOutcome(CommandResult(
            CommandStatus.NEEDS_INPUT, uuid4().hex,
            message="Finish or cancel the active advisory request first.",
        ))

    @contextmanager
    def _command_admission(self, *, deciding: bool = False) -> Iterator[WritingAdvisoryHost | None]:
        """Keep one command authority across settings generations until it unwinds."""
        with self._advice_guard:
            self._require_open()
            if self._active_command_calls:
                # Decisions retain their exact active owner, including Lead cancellation.
                # New commands wait even when a revoked or cancelled provider is unwinding.
                commands = next(iter(self._command_users), self._commands) if deciding else None
            else:
                self._refresh_advice_profiles()
                commands = self._commands
            if commands is not None:
                self._active_command_calls += 1
                self._command_users[commands] = self._command_users.get(commands, 0) + 1
        try:
            yield commands
        finally:
            if commands is not None:
                with self._advice_guard:
                    self._active_command_calls -= 1
                    users = self._command_users.get(commands, 0)
                    if users > 1:
                        self._command_users[commands] = users - 1
                    elif users == 1:
                        del self._command_users[commands]
                        if commands is not self._commands:
                            prepared, self._commands = self._commands, commands
                            self._install_execution(commands, prepared)

    def _open_commands(self) -> WritingAdvisoryHost:
        return self._open_commands_with(self._profiles, self._languages, timeout_seconds=self._timeout_seconds)

    def _open_advisory_history(self) -> AdvisoryConversationStore:
        return AdvisoryConversationStore(
            self.root, self.session_id, generation=self._binding.generation_provenance(),
        )

    def _open_history(self) -> WritingHistoryStore:
        return WritingHistoryStore(
            self.root, self.session_id, generation=self._binding.generation_provenance(), advisory=self._advisory_history,
        )

    def _open_commands_with(
        self, profiles: Mapping[str, AgentExecutionProfile], languages: Mapping[str, str], *, timeout_seconds: float,
    ) -> WritingAdvisoryHost:
        return WritingAdvisoryHost.open_session(
            self._binding,
            profiles,
            codex_executable=_codex_path(self._explicit_codex_executable, profiles, self.root),
            language_by_agent=languages,
            timeout_seconds=timeout_seconds,
            on_opened=self._workspace.remember_opened,
            on_saved=self._outline_state.saved,
            history=self._advisory_history, trace_history=self._history,
            acknowledgements=self._warning_acknowledgements,
        )


class _OutlineCallRecording:
    """History observer and worker-local generation check for one Plot call."""

    def __init__(
        self, recording: HistoryRecording, persistence: OutlineGuidePersistence,
        binding: SessionArtifactBinding, pin: SessionArtifactGenerationPin, *,
        profile: AgentExecutionProfile, executable: Path | None, language: str | None, timeout_seconds: float,
        current_session: Callable[[], AbstractContextManager[None]],
    ) -> None:
        self._recording, self._persistence = recording, persistence
        self._binding, self._pin = binding, pin
        self._current_session = current_session
        self.profile, self.executable = profile, executable
        self.language, self.timeout_seconds = language, timeout_seconds

    @property
    def record_id(self) -> str | None:
        return self._recording.record_id

    @property
    def response_metadata(self) -> ResponseMetadata | None:
        return self._recording.response_metadata

    def observe(self, kind: str, content: dict[str, object]) -> None:
        self._recording.observe(kind, content)

    def finish(self, status: str, *, response: dict[str, object] | None = None) -> None:
        self._recording.finish(status, response=response)

    def require_current(self) -> None:
        with self._current_session():
            self._persistence.require_active()
            try:
                self._binding.require_generation_pin(self._pin)
            except SessionArtifactBindingError:
                raise OutlineUnavailable("The outline worktree generation changed.") from None

    def generation_provenance(self) -> str:
        return self._binding.generation_provenance()


class _EditorCommands:
    def __init__(self, session: WritingSession, runner: Runner) -> None:
        self._session = session
        self._runner = runner
        self._file_requests = WritingCommandRequests(runner)

    def file_command_route(self) -> tuple[bool, int]:
        return self._session.file_command_route()

    def submit_file_command(
        self, arguments: WritingArguments, generation: int,
        present: Callable[[WritingCommandRequests, WritingCommandRequestSnapshot], AdvisoryCommandOutcome],
    ) -> AdvisoryCommandOutcome:
        snapshot = self._file_requests.start(lambda: self._session.submit(
            arguments, interactive_authentication=True, expected_advice_generation=generation,
        ))
        return present(self._file_requests, snapshot)

    def submit_file_command_without_authentication(
        self, arguments: WritingArguments, generation: int,
    ) -> AdvisoryCommandOutcome:
        return self._runner.run(self._session.submit(
            arguments, expected_advice_generation=generation,
        ), context=copy_context())

    def open_outline_help(self, buffer: str, *, path: str) -> OutlineHelp:
        return self._session.open_outline_help(buffer, path=path)


    def submit(self, arguments: WritingArguments) -> AdvisoryCommandOutcome:
        return self._runner.run(self._session.submit(arguments), context=copy_context())

    def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        return self._runner.run(self._session.decide(decision), context=copy_context())

    def create_advisory_conversation(self, agent_id: str, title: str) -> AdvisoryConversation:
        return self._session.create_advisory_conversation(agent_id, title)

    def list_advisory_conversations(self) -> tuple[AdvisoryConversation, ...]:
        return self._session.list_advisory_conversations()

    def read_advisory_conversation(
        self, conversation_id: str,
    ) -> tuple[AdvisoryConversation, tuple[AdvisoryHistoryTurn, ...], AdvisoryPendingTurn | None]:
        return self._session.read_advisory_conversation(conversation_id)

    def load_document(self, path: str) -> DocumentRevision:
        return self._session.load_document(path)

    def submit_advisory_turn(
        self, conversation_id: str, arguments: AskSpecialist | ReviewDocument, *, prior_review_id: str | None = None,
        retry_of_request_id: str | None = None,
    ) -> AdvisoryCommandOutcome:
        return self._runner.run(
            self._session.submit_advisory_turn(conversation_id, arguments, prior_review_id=prior_review_id,
                                               retry_of_request_id=retry_of_request_id),
            context=copy_context(),
        )

    def start_advice_request(
        self, arguments: AskSpecialist | ReviewDocument, *, document_path: str,
        conversation_id: str | None = None, prior_review_id: str | None = None,
        retry_of_request_id: str | None = None,
    ) -> AdviceRequestSnapshot:
        return self._session.start_advice_request(
            arguments, document_path=document_path, conversation_id=conversation_id,
            prior_review_id=prior_review_id, retry_of_request_id=retry_of_request_id,
        )

    def poll_advice_request(self, request_id: str) -> AdviceRequestSnapshot:
        return self._session.poll_advice_request(request_id)

    def list_advice_requests(self) -> tuple[AdviceRequestSnapshot, ...]:
        return self._session.list_advice_requests()

    def decide_advice_request(self, request_id: str, decision: CommandDecision) -> AdviceRequestSnapshot:
        return self._session.decide_advice_request(request_id, decision)

    def cancel_advice_request(self, request_id: str) -> AdviceRequestSnapshot:
        return self._session.cancel_advice_request(request_id)

    def begin_advice_authentication(self, request_id: str) -> AdviceRequestSnapshot:
        return self._session.begin_advice_authentication(request_id)

    def provide_advice_authentication_code(self, request_id: str, code: str) -> AdviceRequestSnapshot:
        return self._session.provide_advice_authentication_code(request_id, code)

    def list_history(
        self, *, conversation_id: str | None = None, agent_id: str | None = None,
        activity: str | None = None, limit: int = 50, before: str | None = None,
    ) -> HistoryPage:
        return self._session.list_history(conversation_id=conversation_id, agent_id=agent_id,
                                          activity=activity, limit=limit, before=before)

    def read_history(self, record_id: str) -> HistoryDetail:
        return self._session.read_history(record_id)

    def take_history_warnings(self) -> tuple[HistoryWarning, ...]:
        return self._session.take_history_warnings()


def resolve_writing_advice_profiles(
    workspace: WritingWorkspace,
    profiles: Mapping[str, AgentExecutionProfile] | None,
    languages: Mapping[str, str] | None,
    *,
    codex_model_override: str | None = None,
    backend_overrides: Mapping[str, str] | None = None,
) -> tuple[dict[str, AgentExecutionProfile], dict[str, str]]:
    """Resolve effective advice values without starting a provider or writing configuration."""
    manager = ConfigManager(workspace)
    snapshot = manager.validate_configuration(
        workspace.read_json("config/system_defaults.json"),
        workspace.read_json("config/agent_configs.json"),
    )
    resolved = dict(resolve_execution_profiles(
        workspace, snapshot, backend_overrides=backend_overrides or {}, explicit_model=None,
        explicit_antigravity_model=None, explicit_antigravity_effort=None,
    ))
    if profiles is not None:
        for agent_id, profile in profiles.items():
            if agent_id not in ROSTER or type(profile) is not AgentExecutionProfile or profile.agent_id != agent_id:
                raise ValueError("The execution profile does not match a writing agent.")
            resolved[agent_id] = profile
    if codex_model_override is not None:
        model = ConfigManager.validate_codex_model(codex_model_override)
        for agent_id, profile in resolved.items():
            if profile.provider == "codex":
                if model != profile.model:
                    profile = replace(profile, effort=None, effort_source=ExecutionValueSource.PROVIDER_DEFAULT)
                resolved[agent_id] = replace(profile, model=model, model_source=ExecutionValueSource.LAUNCH_OVERRIDE)
    configured_languages = {
        agent_id: manager.resolve_from_snapshot(snapshot, agent_id).language
        for agent_id in ROSTER
    }
    if languages is not None:
        for agent_id, language in languages.items():
            if agent_id not in ROSTER:
                raise ValueError("The language does not match a writing agent.")
            configured_languages[agent_id] = ConfigManager.validate_language(language)
    return resolved, configured_languages


def _codex_path(
    explicit: Path | None, profiles: Mapping[str, AgentExecutionProfile], root: Path,
) -> Path | None:
    if explicit is not None:
        return explicit
    executable = find_story_codex(root) if any(profile.provider == "codex" for profile in profiles.values()) else None
    return None if executable is None or not executable.current() else executable.path


def _plot_executable(
    provider: str, explicit_codex: Path | None, profiles: Mapping[str, AgentExecutionProfile], root: Path,
) -> Path | None:
    if provider == "codex":
        return _codex_path(explicit_codex, profiles, root)
    if provider == "antigravity":
        executable = find_story_antigravity(root)
        if executable is not None and executable.current():
            return executable.path
    return None
