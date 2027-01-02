"""Public import, durable inspection, and command-line behavior tests."""

from __future__ import annotations

from story_writing_agents import lead_exploration as exploration

import contextlib
import errno
from hashlib import sha256
import io
import inspect
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Awaitable, Callable
from dataclasses import MISSING, FrozenInstanceError, fields, replace
from pathlib import Path
from unittest import mock

import story_writing_agents
from story_writing_agents import _legacy_cli as cli_module
from story_writing_agents.workspace import core as workspace_module
from story_writing_agents.workspace import (
    initialization as workspace_initialization_module,
)
from story_writing_agents.conversation_storage import (
    selection as storage_selection_module,
)
from story_writing_agents import (
    DebateContextMode,
    DebateContextRequest,
    DebateFailureKind,
    DebateMessage,
    DebateProgressEvent,
    DebateProgressPhase,
    InputKind,
    PLOT_ARCHITECT,
    ProgressObserverError,
    ReplyTrace,
    ReplyTraceOrigin,
)
from story_writing_agents._legacy_cli import build_parser, main as legacy_main
from story_writing_agents.backend import AgentBackend
from story_writing_agents.cli_context import CliContext
from story_writing_agents.debug_log import WorkspaceDebugLog
from story_writing_agents.conversation_storage import (
    CONVERSATION_STORAGE_ACTIVATION_STATE_PATH,
    WorkspaceConversationStorageMutationCoordinator,
    compose_filesystem_conversation_archive,
    serialize_conversation_archive,
    ConversationStorageBackend,
    ConversationStorageCapability,
    ConversationStoragePreflight,
    ConversationStorageServices,
    load_conversation_storage_activation_state,
)
from story_writing_agents.conversations import project_collaboration_readable_history
from story_writing_agents.conversation_storage.selection import (
    ConversationStorageStartup,
)
from story_writing_agents.errors import (
    BackendProtocolError,
    ConfigurationError,
    SessionIdError,
    WorkspaceFormatError,
    WorkspaceSecurityError,
)
from story_writing_agents.interactive_terminal import (
    INTERACTIVE_ERROR_SPECS,
    InteractiveErrorCode,
    InteractiveTerminal,
)
from story_writing_agents import interactive_terminal as terminal_module
from story_writing_agents.interactive_terminal._render import render_plain
from story_writing_agents.interactive_auth import (
    InteractiveAuthResult,
    InteractiveAuthResultKind,
)
from story_writing_agents.interactive_settings import (
    SettingsError,
    SettingsErrorKind,
)
from story_writing_agents.orchestrator import RuntimeSession, StoryRuntime
from story_writing_agents.workspace.core import Workspace
from story_writing_agents.provider_auth import (
    ProviderAuthSnapshot,
    ProviderAuthState,
    ProviderAuthStatus,
)
from tests.helpers import (
    initialized_workspace,
    pristine_initialized_workspace,
    workspace_git_identity,
)
from tests.plot_fixture import plot_fixture_payload, plot_fixture_result
from tests.sqlite_conversation_storage_fixture import database_path, provision


from tests.cli.operations.test_smoke_cli import editorial_action, editorial_fixture
from tests.conversation_archive_fixture import representative_archive, workspace_snapshot

_LEGACY_CLI_ENTRY = "from story_writing_agents._legacy_cli import main; raise SystemExit(main())"

_WRITING_ENTRY = """
import importlib
import sys

module, function = sys.argv[1].split(":")
sys.argv[:] = ["story", *sys.argv[2:]]
try:
    raise SystemExit(getattr(importlib.import_module(module), function)())
finally:
    forbidden = {
        "story_writing_agents._legacy_cli",
        "story_writing_agents.orchestrator",
        "story_writing_agents.interactive_controller",
        "story_writing_agents.lead_provider_contracts",
        "story_writing_agents.agent_context.invocation.context_execution",
        "story_writing_agents.lead_preparation.recommendation_requests",
        "story_writing_agents.writing_artifacts._application_store",
        "story_writing_agents.writing_cli_terminal",
        "story_writing_agents.writing_desktop",
    }
    if sys.argv[1:2] != ["session"]:
        forbidden.add("story_writing_agents.writing_session")
    imported = forbidden & sys.modules.keys()
    if imported:
        raise AssertionError(f"Unexpected modules loaded by the public entry: {sorted(imported)}")
"""


def _writing_entry(cwd: Path, *arguments: str, module: bool = False) -> subprocess.CompletedProcess[str]:
    root = Path(__file__).resolve().parents[3]
    if module:
        entry = ["-m", "story_writing_agents"]
    else:
        metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        entry = ["-c", _WRITING_ENTRY, metadata["project"]["scripts"]["story"]]
    return subprocess.run(
        [sys.executable, *entry, *arguments],
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, check=False,
    )



def _cli_new_patch(attribute, value):
    return mock.patch.object(cli_module, attribute, value)


def _cli_object_effect_patch(target, attribute, value):
    return mock.patch.object(target, attribute, side_effect=value)


def _fresh_construction_seam_patch(module, attribute):
    return mock.patch.object(
        module,
        attribute,
    )

def _resolved_workspace_patch(workspace):
    return mock.patch.object(cli_module, "resolve_workspace", return_value=workspace)


def _fresh_cli_value_patch(attribute, value):
    return mock.patch.object(
        cli_module,
        attribute,
        return_value=value,
    )

def _object_options_patch(target, attribute, **options):
    return mock.patch.object(target, attribute, **options)


def _fresh_cli_effect_patch(attribute, effect):
    return mock.patch.object(cli_module, attribute, side_effect=effect)

def _fresh_terminal_builder_patch(terminal):
    return mock.patch.object(
        cli_module,
        "build_stream_terminal",
        return_value=terminal,
    )


def _fresh_logger_failure_patch(control_type):
    return mock.patch.object(
        cli_module,
        "WorkspaceDebugLog",
        side_effect=control_type("logger acquisition"),
    )



def _fresh_auth_service_patch():
    return mock.patch.object(
        cli_module,
        "ProviderAuthService",
        return_value=object(),
    )

def _fresh_empty_terminal_patch():
    terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
    return _fresh_terminal_builder_patch(terminal)

def _fresh_empty_cli_context_patch():
    context = CliContext()
    return _fresh_captured_cli_context_patch(context)



def _fresh_cli_context_failure_patch(failure):
    return mock.patch.object(
        cli_module,
        "load_cli_context",
        side_effect=failure,
    )



def _fresh_recording_cli_context_patch(events):
    return mock.patch.object(
        cli_module,
        "load_cli_context",
        side_effect=lambda current: (
            events.append(("context", None)) or CliContext()
        ),
    )

def _fresh_default_backend_attempt_patch(argument):
    return mock.patch.object(
        cli_module,
        'establish_default_backend',
        side_effect=argument,
    )

def _fresh_workspace_resolution_failure_patch(argument):
    return mock.patch.object(
        cli_module,
        'resolve_workspace',
        side_effect=argument,
    )

def _fresh_captured_cli_context_patch(argument):
    return mock.patch.object(
        cli_module,
        'load_cli_context',
        return_value=argument,
    )


def _fresh_workspace_mkdir_callback_patch(argument):
    return mock.patch.object(
        workspace_module.os,
        'mkdir',
        side_effect=argument,
    )

def _fresh_stream_terminal_failure_patch(argument):
    return mock.patch.object(
        cli_module,
        "build_stream_terminal",
        side_effect=argument,
    )

def _fresh_cli_output_streams():
    stdout = io.StringIO()
    stderr = io.StringIO()
    return stdout, stderr


class TtyStringIO(io.StringIO):
    """In-memory stream with observable terminal capability and input reads."""

    def __init__(self, *, is_terminal: bool, value: str = "") -> None:
        super().__init__(value)
        self.is_terminal = is_terminal
        self.readline_calls = 0

    def isatty(self) -> bool:
        """Return the configured terminal capability without other effects."""

        return self.is_terminal

    def readline(self, *args, **kwargs) -> str:
        """Record any attempted input read before delegating to StringIO."""

        self.readline_calls += 1
        return super().readline(*args, **kwargs)


def authenticated_provider_snapshot() -> ProviderAuthSnapshot:
    """Return a deterministic two-provider authorization fixture."""

    return ProviderAuthSnapshot(
        (
            ProviderAuthStatus("codex", ProviderAuthState.AUTHENTICATED),
            ProviderAuthStatus(
                "antigravity",
                ProviderAuthState.AUTHENTICATED,
            ),
        )
    )


def provider_snapshot(
    codex: ProviderAuthState,
    antigravity: ProviderAuthState,
) -> ProviderAuthSnapshot:
    """Return one ordered snapshot for CLI gate matrices."""

    return ProviderAuthSnapshot(
        (
            ProviderAuthStatus("codex", codex),
            ProviderAuthStatus("antigravity", antigravity),
        )
    )


def provider_result(
    current: ProviderAuthSnapshot,
    provider: str,
) -> InteractiveAuthResult:
    """Return a correlated provider result from one typed snapshot."""

    selected = current.status_for(provider)
    return InteractiveAuthResult(
        (
            InteractiveAuthResultKind.AUTHENTICATED
            if selected.authenticated
            else InteractiveAuthResultKind.NOT_AUTHENTICATED
        ),
        current,
        provider=provider,
        status=selected,
    )


class FailClosedCliAuthService:
    """Prevent every unit CLI test from reaching an installed executable."""

    def __init__(self, workspace_root: Path, **kwargs: object) -> None:
        self.workspace_root = workspace_root
        self.kwargs = kwargs

    def probe(self, provider: str) -> ProviderAuthStatus:
        raise AssertionError(f"CLI fixture made an unexpected native probe: {provider}")

    def probe_all(self) -> ProviderAuthSnapshot:
        raise AssertionError("CLI fixture made an unexpected native aggregate probe")

    def login(self, provider: str) -> object:
        raise AssertionError(f"CLI fixture made an unexpected native login: {provider}")


class AuthenticatedCliCoordinator:
    """Authorize startup deterministically without I/O, sleeps, or subprocesses."""

    def __init__(self, auth_service: object, terminal: object) -> None:
        if not isinstance(auth_service, FailClosedCliAuthService):
            raise AssertionError("CLI auth fixture received an unknown service")
        self.auth_service = auth_service
        self.terminal = terminal
        self.snapshot = authenticated_provider_snapshot()
        self.events: list[str] = []

    def show_welcome(self) -> None:
        self.events.append("welcome")

    def probe_all(self) -> ProviderAuthSnapshot:
        self.events.append("probe_all")
        return self.snapshot

    def run(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("fully authenticated CLI fixture opened the auth picker")

    def select_default(
        self,
        current: ProviderAuthSnapshot,
        *,
        selected_provider: str | None = None,
    ) -> InteractiveAuthResult:
        self.events.append("select_default")
        if current is not self.snapshot or selected_provider != "codex":
            raise AssertionError("unexpected default-provider recommendation")
        return provider_result(current, "codex")


class ScriptedCliCoordinator:
    """Supply exact startup snapshots/results while recording gate order."""

    def __init__(
        self,
        events: list[tuple[str, object | None]],
        *,
        snapshots: tuple[object, ...],
        results: tuple[object, ...] = (),
        default_results: tuple[object, ...] = (),
    ) -> None:
        self.events = events
        self.snapshots = list(snapshots)
        self.results = list(results)
        self.default_results = list(default_results)

    def show_welcome(self) -> None:
        self.events.append(("welcome", None))

    def probe_all(self) -> ProviderAuthSnapshot:
        self.events.append(("probe_all", None))
        if not self.snapshots:
            raise AssertionError("unexpected CLI auth probe")
        value = self.snapshots.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value  # type: ignore[return-value]

    def run(
        self,
        current: ProviderAuthSnapshot,
        *,
        selected_provider: str | None = None,
    ) -> InteractiveAuthResult:
        self.events.append(("run", selected_provider))
        if not self.results:
            raise AssertionError("unexpected CLI auth picker")
        value = self.results.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value  # type: ignore[return-value]

    def select_default(
        self,
        current: ProviderAuthSnapshot,
        *,
        selected_provider: str | None = None,
    ) -> InteractiveAuthResult:
        self.events.append(("select_default", selected_provider))
        if not self.default_results:
            raise AssertionError("unexpected CLI default-provider picker")
        value = self.default_results.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value  # type: ignore[return-value]


def expected_interactive_error(
    code: InteractiveErrorCode,
    *,
    debug_log_available: bool = False,
    summary: str | None = None,
    hint: str | None = None,
) -> str:
    """Return the exact callback-profile semantic startup error record."""

    spec = INTERACTIVE_ERROR_SPECS[code]
    notices = [
        terminal_module.Notice(
            spec.summary if summary is None else summary,
            label=f"error {code.value}",
            role=terminal_module.SemanticRole.ERROR,
            state=terminal_module.ViewState.ERROR,
        ),
        terminal_module.Notice(spec.hint if hint is None else hint, label="hint"),
    ]
    if debug_log_available:
        notices.append(
            terminal_module.Notice(
                "If available, workspace-relative: debug_logs/runtime.jsonl",
                label="debug log",
            )
        )
    component = terminal_module.Panel(
        "Interactive error",
        tuple(notices),
        state=terminal_module.ViewState.ERROR,
    )
    return f"{render_plain(component, width=80).text}\n"


class PackagingTests(unittest.TestCase):
    def test_console_script_aliases_map_to_the_same_exact_main_function(
        self,
    ) -> None:
        repository_root = Path(__file__).resolve().parents[3]
        with (repository_root / "pyproject.toml").open("rb") as handle:
            project = tomllib.load(handle)["project"]

        scripts = project["scripts"]
        expected_target = "story_writing_agents.cli:main"
        self.assertIn("story-writing-agents", scripts)
        self.assertIn("story", scripts)
        self.assertEqual(scripts["story-writing-agents"], expected_target)
        self.assertEqual(scripts["story"], expected_target)
        self.assertEqual(
            scripts["story"],
            scripts["story-writing-agents"],
        )


class PublicApiTests(unittest.TestCase):
    def test_all_declared_public_imports_exist_and_runtime_aliases_are_absent(
        self,
    ) -> None:
        from story_writing_agents.conversation_storage import v2_archive_reader
        from story_writing_agents import writing_session
        from story_writing_agents.workspace import writing_workspace

        owners = {
            writing_workspace: ("WritingWorkspace", "initialize_writing_workspace", "require_writing_workspace"),
            writing_session: ("WritingSession",),
            v2_archive_reader: ("read_v2_archive", "read_v2_history", "export_v2_archive_bytes"),
        }
        active = {name for names in owners.values() for name in names}
        self.assertEqual(len(story_writing_agents.__all__), 107)
        self.assertTrue(active.issubset(story_writing_agents.__all__))
        for owner, names in owners.items():
            for name in names:
                self.assertIs(getattr(story_writing_agents, name), getattr(owner, name))
        for name in story_writing_agents.__all__:
            if name not in active:
                with self.subTest(name=name):
                    self.assertTrue(hasattr(story_writing_agents, name))
        for removed_name in (
            "Runtime", "Session", "Workspace", "initialize_workspace", "AgentBackend",
            "BoundAgent", "StoryRuntime", "RuntimeSession",
        ):
            self.assertNotIn(removed_name, story_writing_agents.__all__)
            self.assertFalse(hasattr(story_writing_agents, removed_name))
        for removed in (
            "Session" + "LeaseState",
            "Session" + "Summary",
            "Session" + "InUseError",
        ):
            self.assertNotIn(removed, story_writing_agents.__all__)
            self.assertFalse(hasattr(story_writing_agents, removed))

        for lifecycle_name in (
            "SessionDurableState",
            "SessionAccessState",
            "SessionLifecycleState",
            "provider_work_is_ready",
            "SessionExistsError",
            "SessionNotFoundError",
            "SessionPausedError",
            "SessionAccessBlockedError",
            "SessionOwnershipUnknownError",
            "WorkspaceVersionUnsupportedError",
        ):
            self.assertIn(lifecycle_name, story_writing_agents.__all__)
            self.assertTrue(hasattr(story_writing_agents, lifecycle_name))
        for facade in (StoryRuntime.lead_turn, RuntimeSession.lead_turn):
            parameters = inspect.signature(facade).parameters
            self.assertEqual(tuple((parameters[key].kind, parameters[key].default) for key in ("interaction_mode", "adoption")), ((inspect.Parameter.KEYWORD_ONLY, exploration.LeadInteractionMode.ORCHESTRATION), (inspect.Parameter.KEYWORD_ONLY, None)))

    def test_top_level_exports_include_models_directives_and_public_errors(
        self,
    ) -> None:
        required = {
            "AgentDefinition",
            "AgentReply",
            "AgentRequest",
            "AgentStateEntry",
            "ConversationReply",
            "ConversationRequest",
            "ConversationResult",
            "DirectiveKind",
            "PromptFileReference",
            "ReplyTrace",
            "ReplyTraceOrigin",
            "StoryWritingAgentsError",
            "WorkspaceSecurityError",
            "WorkspaceFormatError",
            "ConfigurationError",
            "DirectiveError",
            "SessionIdError",
            "ManuscriptExistsError",
            "BackendProtocolError",
            "DebateExistsError",
        }
        self.assertTrue(required.issubset(set(story_writing_agents.__all__)))
        for name in required:
            with self.subTest(name=name):
                self.assertIsNotNone(getattr(story_writing_agents, name))
        from story_writing_agents import models

        for name in (
            "ConversationRequest",
            "ConversationReply",
            "ConversationResult",
        ):
            self.assertIs(
                getattr(story_writing_agents, name),
                getattr(models, name),
            )
        base_error = story_writing_agents.StoryWritingAgentsError
        for name in required.difference(
            {
                "AgentDefinition",
                "AgentReply",
                "AgentRequest",
                "AgentStateEntry",
                "ConversationReply",
                "ConversationRequest",
                "ConversationResult",
                "DirectiveKind",
                "PromptFileReference",
                "ReplyTrace",
                "ReplyTraceOrigin",
                "StoryWritingAgentsError",
            }
        ):
            with self.subTest(error=name):
                self.assertTrue(issubclass(getattr(story_writing_agents, name), base_error))
        from story_writing_agents.consensus import AuthoringIntent
        from story_writing_agents.specialist_routing import AuthoringIntent as intent_owner
        self.assertIs(AuthoringIntent, intent_owner)
        self.assertNotIn("AuthoringIntent", story_writing_agents.__all__)

    def test_agent_backend_signature_and_configuration_exports_are_exact(
        self,
    ) -> None:
        signature = inspect.signature(AgentBackend)
        self.assertEqual(
            tuple(signature.parameters),
            (
                "workspace",
                "executable",
                "model",
                "timeout_seconds",
                "backend_overrides",
                "antigravity_executable",
                "antigravity_model",
                "antigravity_effort",
            ),
        )
        self.assertIs(
            signature.parameters["workspace"].kind,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
        for name in (
            "executable",
            "model",
            "timeout_seconds",
            "backend_overrides",
            "antigravity_executable",
            "antigravity_model",
            "antigravity_effort",
        ):
            with self.subTest(parameter=name):
                self.assertIs(
                    signature.parameters[name].kind,
                    inspect.Parameter.KEYWORD_ONLY,
                )
        self.assertEqual(signature.parameters["executable"].default, "codex")
        self.assertIsNone(signature.parameters["model"].default)
        self.assertEqual(signature.parameters["timeout_seconds"].default, 900)
        self.assertIsNone(signature.parameters["backend_overrides"].default)
        self.assertEqual(
            signature.parameters["antigravity_executable"].default,
            "agy",
        )
        self.assertIsNone(signature.parameters["antigravity_model"].default)
        self.assertIsNone(signature.parameters["antigravity_effort"].default)
        for internal in ("ConfigManager", "SystemDefaults"):
            with self.subTest(internal=internal):
                self.assertNotIn(internal, story_writing_agents.__all__)
                self.assertFalse(hasattr(story_writing_agents, internal))

    def test_uninitialized_direct_constructors_reject_without_artifacts(
        self,
    ) -> None:
        """Require strict v2 readiness before direct runtime activation."""

        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "uninitialized"
            for factory in (StoryRuntime, AgentBackend):
                with self.subTest(factory=factory.__name__):
                    with self.assertRaisesRegex(
                        WorkspaceFormatError,
                        "workspace is not ready",
                    ) as caught:
                        factory(target)
                    self.assertIsNone(caught.exception.__cause__)
                    self.assertFalse(target.exists())

    def test_debate_context_and_progress_public_models_are_exact(self) -> None:
        required = {
            "DebateContextMode",
            "DebateContextRequest",
            "DebateFailureKind",
            "DebateProgressEvent",
            "DebateProgressPhase",
            "DebateProgressSink",
            "ProgressObserverError",
        }
        self.assertTrue(required.issubset(story_writing_agents.__all__))
        self.assertEqual(
            tuple((member.name, member.value) for member in DebateContextMode),
            (("INCLUDED", "included"), ("FRESH", "fresh")),
        )
        self.assertEqual(
            tuple((member.name, member.value) for member in DebateProgressPhase),
            (
                ("STARTED", "started"),
                ("DRAFTED", "drafted"),
                ("AUDIT_STARTED", "audit_started"),
                ("AUDIT_COMPLETED", "audit_completed"),
                ("SYNTHESIZED", "synthesized"),
                ("ARTIFACTS_COMMITTED", "artifacts_committed"),
                ("CONSENSUS", "consensus"),
                ("DEADLOCK", "deadlock"),
                ("FAILED", "failed"),
                ("INTERRUPTED", "interrupted"),
            ),
        )
        self.assertEqual(
            tuple((member.name, member.value) for member in DebateFailureKind),
            (
                ("PREFLIGHT", "preflight"),
                ("PROTOCOL", "protocol"),
                ("CONTEXT", "context"),
                ("WORKSPACE", "workspace"),
                ("ARTIFACT_CONFLICT", "artifact_conflict"),
                ("ARTIFACT_FAILURE", "artifact_failure"),
                ("INTERNAL", "internal"),
            ),
        )

        context_fields = fields(DebateContextRequest)
        self.assertEqual(
            tuple(field.name for field in context_fields),
            ("conversation_id", "mode"),
        )
        self.assertTrue(all(field.default is MISSING for field in context_fields))
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in inspect.signature(
                    DebateContextRequest
                ).parameters.values()
            )
        )
        request = DebateContextRequest(
            conversation_id="conversation_a",
            mode=DebateContextMode.INCLUDED,
        )
        self.assertFalse(hasattr(request, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            request.mode = DebateContextMode.FRESH  # type: ignore[misc]
        with self.assertRaises(TypeError):
            DebateContextRequest(  # type: ignore[misc]
                "conversation_a",
                DebateContextMode.INCLUDED,
            )

        progress_fields = fields(DebateProgressEvent)
        self.assertEqual(
            tuple(field.name for field in progress_fields),
            (
                "session_id",
                "debate_id",
                "input_kind",
                "phase",
                "revision_id",
                "round_number",
                "context_mode",
                "context_event_count",
                "context_omitted_turns",
                "conflicting_agents",
                "manuscript_path",
                "core_updates",
                "failure_kind",
            ),
        )
        self.assertEqual(
            tuple(field.default for field in progress_fields),
            (
                MISSING,
                MISSING,
                MISSING,
                MISSING,
                None,
                0,
                None,
                0,
                0,
                (),
                None,
                (),
                None,
            ),
        )
        self.assertTrue(
            all(
                parameter.kind is inspect.Parameter.KEYWORD_ONLY
                for parameter in inspect.signature(
                    DebateProgressEvent
                ).parameters.values()
            )
        )
        event = DebateProgressEvent(
            session_id="session_a",
            debate_id="debate_a",
            input_kind=InputKind.PROMPT,
            phase=DebateProgressPhase.STARTED,
        )
        self.assertFalse(hasattr(event, "__dict__"))
        with self.assertRaises(FrozenInstanceError):
            event.phase = DebateProgressPhase.DRAFTED  # type: ignore[misc]
        self.assertEqual(tuple(inspect.signature(ProgressObserverError).parameters), ())
        observer_error = ProgressObserverError()
        self.assertEqual(str(observer_error), "debate progress observer failed")
        self.assertFalse(hasattr(observer_error, "cause"))
        self.assertIsNone(observer_error.__cause__)
        self.assertNotIn("private observer prose", str(observer_error))
        with self.assertRaises(TypeError):
            ProgressObserverError(RuntimeError("private observer prose"))

    def test_debate_progress_phase_invariants_are_exhaustive(self) -> None:
        common = {
            "session_id": "session_a",
            "debate_id": "debate_a",
            "input_kind": InputKind.PROMPT,
        }
        valid = (
            {"phase": DebateProgressPhase.STARTED},
            {
                "phase": DebateProgressPhase.STARTED,
                "context_mode": DebateContextMode.INCLUDED,
                "context_event_count": 2,
                "context_omitted_turns": 3,
            },
            {
                "phase": DebateProgressPhase.DRAFTED,
                "revision_id": "r0",
            },
            {
                "phase": DebateProgressPhase.AUDIT_STARTED,
                "revision_id": "r0",
            },
            {
                "phase": DebateProgressPhase.AUDIT_COMPLETED,
                "revision_id": "r0",
                "conflicting_agents": ("plot_architect",),
            },
            {
                "phase": DebateProgressPhase.SYNTHESIZED,
                "revision_id": "r1",
                "round_number": 1,
            },
            {
                "phase": DebateProgressPhase.ARTIFACTS_COMMITTED,
                "revision_id": "r1",
                "round_number": 1,
                "manuscript_path": "manuscript/part-01/chapter.md",
                "core_updates": ("global_outline.md",),
            },
            {
                "phase": DebateProgressPhase.CONSENSUS,
                "revision_id": "r1",
                "round_number": 1,
            },
            {
                "phase": DebateProgressPhase.DEADLOCK,
                "revision_id": "r1",
                "round_number": 1,
            },
            {
                "phase": DebateProgressPhase.FAILED,
                "revision_id": None,
                "round_number": 2,
                "failure_kind": DebateFailureKind.INTERNAL,
            },
            {"phase": DebateProgressPhase.INTERRUPTED},
        )
        for values in valid:
            with self.subTest(valid=values["phase"]):
                self.assertIsInstance(
                    DebateProgressEvent(**common, **values),  # type: ignore[arg-type]
                    DebateProgressEvent,
                )

        invalid = (
            {"phase": DebateProgressPhase.STARTED, "revision_id": "r0"},
            {"phase": DebateProgressPhase.STARTED, "context_event_count": 1},
            {
                "phase": DebateProgressPhase.STARTED,
                "context_mode": DebateContextMode.FRESH,
                "context_omitted_turns": 1,
            },
            {"phase": DebateProgressPhase.DRAFTED, "revision_id": "r1"},
            {
                "phase": DebateProgressPhase.AUDIT_STARTED,
                "revision_id": "r0",
                "conflicting_agents": ("plot_architect",),
            },
            {
                "phase": DebateProgressPhase.AUDIT_COMPLETED,
                "revision_id": "r0",
                "conflicting_agents": ("execution_specialist", "plot_architect"),
            },
            {
                "phase": DebateProgressPhase.SYNTHESIZED,
                "revision_id": "r1",
            },
            {
                "phase": DebateProgressPhase.ARTIFACTS_COMMITTED,
                "revision_id": "r0",
            },
            {
                "phase": DebateProgressPhase.CONSENSUS,
                "revision_id": None,
            },
            {
                "phase": DebateProgressPhase.DEADLOCK,
                "revision_id": "r0",
                "context_mode": DebateContextMode.FRESH,
            },
            {"phase": DebateProgressPhase.FAILED},
            {
                "phase": DebateProgressPhase.INTERRUPTED,
                "failure_kind": DebateFailureKind.INTERNAL,
            },
        )
        for values in invalid:
            with self.subTest(invalid=values):
                with self.assertRaises((TypeError, ValueError)):
                    DebateProgressEvent(**common, **values)  # type: ignore[arg-type]

    def test_interactive_parser_exports_use_the_supported_package_facade(
        self,
    ) -> None:
        from story_writing_agents import interactive_commands

        required = {
            "ActionKind",
            "InteractiveAction",
            "CommandSpec",
            "COMMANDS",
            "parse_interactive_line",
        }
        self.assertTrue(required.issubset(story_writing_agents.__all__))
        for name in required:
            with self.subTest(name=name):
                self.assertIs(
                    getattr(story_writing_agents, name),
                    getattr(interactive_commands, name),
                )

    def test_conversation_search_exports_use_the_supported_package_facade(
        self,
    ) -> None:
        from story_writing_agents import conversation_search

        direct_only = {
            "COLLABORATION_READABLE_SOURCE_SCHEMA_ID",
            "CollaborationHistoryCitation",
            "CollaborationHistoryPage",
            "CollaborationHistoryPageCursor",
            "CollaborationHistorySearchHit",
            "CollaborationHistorySearchQuery",
            "CollaborationHistorySearchResult",
            "CollaborationHistorySearch",
            "CollaborationHistorySearchScope",
            "CollaborationHistoryService",
            "ReferenceCollaborationHistorySearch",
            "collaboration_readable_document_id",
            "continue_collaboration_history",
            "page_collaboration_history",
            "resolve_collaboration_citation",
            "search_collaboration_history",
        }
        required = set(conversation_search.__all__).difference(direct_only)
        self.assertTrue(required.issubset(story_writing_agents.__all__))
        self.assertTrue(direct_only.isdisjoint(story_writing_agents.__all__))
        for name in required:
            with self.subTest(name=name):
                self.assertIs(
                    getattr(story_writing_agents, name),
                    getattr(conversation_search, name),
                )


class PersistenceValidationTests(unittest.TestCase):
    @staticmethod
    def _message(*, trace: ReplyTrace | None = None) -> DebateMessage:
        return DebateMessage(
            sender="plot_architect",
            phase="audit",
            round=1,
            revision="r0",
            kind="approval",
            content="Visible assessment.",
            timestamp="2026-01-01T00:00:00+00:00",
            trace=trace,
        )

    def test_persisted_debate_log_reopens_traced_and_untraced_messages_exactly(
        self,
    ) -> None:
        workspace = pristine_initialized_workspace(self)
        trace = ReplyTrace(
            role="plot_architect",
            action="audit",
            context_sources=("current_input", "read:writing_artifact"),
            recovered_fields=("structured_reply",),
            origin=ReplyTraceOrigin.RECOVERED,
        )
        untraced = self._message()
        traced = self._message(trace=trace)
        workspace.append_debate_message("session_a", "debate_a", untraced)
        workspace.append_debate_message("session_a", "debate_a", traced)

        restored = workspace.read_debate_messages("session_a", "debate_a")
        self.assertEqual(restored, (untraced, traced))
        self.assertIsNone(restored[0].trace)
        self.assertIs(type(restored[1].trace), ReplyTrace)
        self.assertEqual(restored[1].trace, trace)
        self.assertEqual(
            workspace.read_debate_messages("session_a", "debate_a"),
            restored,
        )

        raw = tuple(
            json.loads(line)
            for line in workspace.read_text(
                "discussion_logs/session_a/debate_a.jsonl"
            ).splitlines()
        )
        base_fields = {
            "sender",
            "phase",
            "round",
            "revision",
            "kind",
            "content",
            "timestamp",
        }
        self.assertEqual(set(raw[0]), base_fields)
        self.assertNotIn("trace", raw[0])
        self.assertEqual(set(raw[1]), {*base_fields, "trace"})
        self.assertEqual(raw[1]["trace"], trace.to_dict())

    def test_persisted_debate_log_reopens_validation_details_with_optional_trace(
        self,
    ) -> None:
        workspace = pristine_initialized_workspace(self)
        relative = "discussion_logs/session_a/debate_a.jsonl"
        detail = "Original response:\n$.action.result: expected object, got array"
        trace = ReplyTrace(
            role="plot_architect",
            action="audit",
            context_sources=("current_input",),
            recovered_fields=("structured_reply",),
            origin=ReplyTraceOrigin.RECOVERED,
        )
        legacy = self._message()
        untraced = replace(legacy, validation_details=(detail,))
        traced = replace(self._message(trace=trace), validation_details=(detail,))
        for message in (legacy, untraced, traced):
            workspace.append_debate_message("session_a", "debate_a", message)

        self.assertEqual(
            workspace.read_debate_messages("session_a", "debate_a"),
            (legacy, untraced, traced),
        )
        raw = tuple(json.loads(line) for line in workspace.read_text(relative).splitlines())
        self.assertNotIn("validation_details", raw[0])
        self.assertNotIn("trace", raw[1])
        self.assertEqual(raw[1]["validation_details"], [detail])
        self.assertEqual(raw[2]["validation_details"], [detail])
        self.assertEqual(raw[2]["trace"], trace.to_dict())

        workspace.write_text(
            relative,
            workspace.read_text(relative)
            + json.dumps({**raw[2], "unknown": "not a valid extension"}) + "\n",
        )
        with self.assertRaisesRegex(
            WorkspaceFormatError, r"^invalid debate log entry at line 4$",
        ):
            workspace.read_debate_messages("session_a", "debate_a")

    def test_persisted_debate_log_rejects_noncanonical_fields_values_and_rounds(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        relative = "discussion_logs/session_a/debate_a.jsonl"
        base = self._message().to_dict()
        valid_trace = ReplyTrace(
            role="plot_architect",
            action="audit",
            context_sources=("current_input",),
        ).to_dict()
        invalid_trace = dict(valid_trace)
        invalid_trace["origin"] = "unknown"
        missing_trace_field = dict(valid_trace)
        missing_trace_field.pop("action")
        extra_trace_field = {**valid_trace, "message": "must not be persisted"}

        invalid = [
            ("unknown base field", {**base, "unknown": True}),
            (
                "unknown traced field",
                {**base, "trace": valid_trace, "unknown": True},
            ),
            ("missing base field", {key: value for key, value in base.items() if key != "kind"}),
            ("null trace", {**base, "trace": None}),
            ("trace scalar", {**base, "trace": "invalid"}),
            ("trace list", {**base, "trace": []}),
            ("missing trace field", {**base, "trace": missing_trace_field}),
            ("extra trace field", {**base, "trace": extra_trace_field}),
            ("invalid trace origin", {**base, "trace": invalid_trace}),
            *(
                (
                    f"non-string {field}",
                    {**base, field: None},
                )
                for field in (
                    "sender",
                    "phase",
                    "revision",
                    "kind",
                    "content",
                    "timestamp",
                )
            ),
            ("boolean round", {**base, "round": True}),
            ("negative round", {**base, "round": -1}),
            ("string round", {**base, "round": "1"}),
            ("float round", {**base, "round": 1.0}),
        ]
        valid_prefix = json.dumps(base, sort_keys=True) + "\n"
        for label, value in invalid:
            with self.subTest(label=label):
                workspace.write_text(
                    relative,
                    valid_prefix + json.dumps(value, sort_keys=True) + "\n",
                )
                with self.assertRaisesRegex(
                    WorkspaceFormatError,
                    r"^invalid debate log entry at line 2$",
                ):
                    workspace.read_debate_messages("session_a", "debate_a")

        dataset, captures, packet_dir = editorial_fixture(self)
        raw = (captures / "captures.json").read_bytes()
        mutations = (
            lambda data: data.update(format_version=True),
            lambda data: data.update(seed=-1),
            lambda data: data.update(treatment="é" * 2049),
            lambda data: data.update(unknown_field=0),
            lambda data: data["arms"].append(data["arms"][0]),
            lambda data: data.update(dataset_sha256="0" * 64),
            lambda data: data["cases"][0]["runs"]["fixture-before"]["output"].update(path="../output-a.txt"),
            lambda data: data["cases"][0]["runs"]["fixture-before"]["output"].update(sha256="0" * 64),
            lambda data: data["cases"][0]["runs"]["fixture-before"]["costs"].update(submitted_calls=True),
        )
        for index, mutate in enumerate(mutations):
            data = json.loads(raw)
            mutate(data)
            changed = captures / "changed.json"
            changed.write_text(json.dumps(data), encoding="utf-8")
            output = packet_dir.parent / f"invalid-{index}"
            invalid = editorial_action('prepare', dataset, changed, output=output)
            self.assertEqual(invalid.returncode, 2, invalid.stderr)
            self.assertFalse(output.exists())
        binding_mutations = (
            lambda data: data.update(seed=data["seed"] + 1),
            lambda data: data["cases"][0]["runs"]["fixture-before"]["conditions"].update(provider="Hidden metadata mutation"),
            lambda data: None,
        )
        for index, mutate in enumerate(binding_mutations):
            data = json.loads(raw)
            mutate(data)
            changed.write_text(json.dumps(data, indent=2), encoding="utf-8")
            stale = editorial_action('compare', dataset, changed, packet=packet_dir / 'review-packet.json', reviews=captures / 'reviews.json', output=packet_dir.parent / f'stale-{index}')
            self.assertEqual(stale.returncode, 2, stale.stderr)
        reviews = json.loads((captures / "reviews.json").read_bytes())
        reviews["reviews"][0]["evidence_kind"] = "human_blinded"
        changed_reviews = captures / "human-without-context.json"
        changed_reviews.write_text(json.dumps(reviews), encoding="utf-8")
        unsupported = editorial_action('compare', dataset, captures / 'captures.json', packet=packet_dir / 'review-packet.json', reviews=changed_reviews, output=packet_dir.parent / 'unbacked-human')
        self.assertEqual(unsupported.returncode, 2, unsupported.stderr)


class CliTests(unittest.TestCase):
    """Verify public v3 entry paths and direct private v2 fixture paths."""
    def setUp(self) -> None:
        """Install fail-closed native-auth doubles before every CLI invocation."""

        self.provider_auth_factory = mock.Mock(
            side_effect=FailClosedCliAuthService,
        )
        self.auth_coordinator_factory = mock.Mock(
            side_effect=AuthenticatedCliCoordinator,
        )
        self.auth_service_patcher = mock.patch.object(
            cli_module,
            "ProviderAuthService",
            self.provider_auth_factory,
        )
        self.auth_coordinator_patcher = mock.patch.object(
            cli_module,
            "InteractiveAuthCoordinator",
            self.auth_coordinator_factory,
        )
        self.auth_service_patcher.start()
        self.auth_coordinator_patcher.start()
        self.enterContext(workspace_git_identity())
        self.addCleanup(self.auth_coordinator_patcher.stop)
        self.addCleanup(self.auth_service_patcher.stop)

    def test_module_help_lists_public_commands(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            console = _writing_entry(root, "--help")
            module = _writing_entry(root, "--help", module=True)
            self.assertEqual((console.returncode, module.returncode), (0, 0), console.stderr + module.stderr)
            self.assertEqual(console.stdout, module.stdout)
            self.assertEqual((console.stderr, module.stderr), ("", ""))
            for label in ("{chat,gui,init,inspect,session,archive}", "--terminal", "사용법:", "이 도움말을 표시하고 종료합니다."):
                self.assertIn(label, console.stdout)
            archive = _writing_entry(root, "archive", "--help")
            self.assertEqual(archive.returncode, 0, archive.stderr)
            self.assertIn("{list,read,search,export,copy}", archive.stdout)
            self.assertIn("사용법:", archive.stdout)
            self.assertEqual(tuple(root.iterdir()), ())

        repository_root = Path(__file__).resolve().parents[3]
        environment = os.environ.copy()
        existing_pythonpath = environment.get("PYTHONPATH")
        source_path = str(repository_root / "src")
        environment["PYTHONPATH"] = (
            source_path
            if not existing_pythonpath
            else os.pathsep.join((source_path, existing_pythonpath))
        )
        completed = subprocess.run(
            [sys.executable, "-c", _LEGACY_CLI_ENTRY, "--help"],
            cwd=repository_root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("story-writing-agents", completed.stdout)
        for command in (
            "chat",
            "init",
            "directive",
            "inspect",
            "rag",
            "session",
            "storage",
            "smoke",
        ):
            with self.subTest(command=command):
                self.assertIn(command, completed.stdout)
        self.assertNotIn("{run,", completed.stdout)
        self.assertNotIn("\n    run ", completed.stdout)

    def test_removed_run_exits_two_before_workspace_provider_storage_or_artifacts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("run", "directive", "storage", "rag", "smoke"):
                result = _writing_entry(root, name, "--workspace", "missing")
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn(f"잘못된 선택: '{name}'", result.stderr)
            self.assertEqual(tuple(root.iterdir()), ())

        parser = build_parser()
        choices = next(
            action.choices
            for action in parser._actions
            if getattr(action, "dest", None) == "command"
        )
        self.assertNotIn("run", choices)
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            mock.patch.object(cli_module, "resolve_workspace") as workspace,
            mock.patch.object(cli_module, "AgentBackend") as backend,
            _fresh_construction_seam_patch(cli_module, "activate_configured_conversation_storage") as storage,
            mock.patch.object(cli_module, "InteractiveController") as controller,
            self.assertRaises(SystemExit) as raised,
        ):
            legacy_main(
                [
                    "run",
                    "--workspace",
                    "/private/workspace",
                    "--prompt",
                    "private prompt",
                    "--output",
                    "part-01/private.md",
                ]
            )
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("invalid choice: 'run'", stderr.getvalue())
        for collaborator in (workspace, backend, storage, controller):
            collaborator.assert_not_called()
        self.provider_auth_factory.assert_not_called()
        self.auth_coordinator_factory.assert_not_called()

    def test_bare_chat_and_lifecycle_parser_shapes_have_help(self) -> None:
        parser = build_parser()
        self.assertEqual(vars(parser.parse_args([])), {"command": None})
        parsed = parser.parse_args(
            [
                "chat",
                "chapter_one",
                "--workspace",
                "/stories/example",
                "--backend",
                "lead_orchestrator=codex",
                "--codex-model",
                "model-name",
                "--antigravity-executable",
                "agy-private",
                "--antigravity-model",
                "agy-model",
                "--antigravity-effort",
                "high",
                "--codex-timeout",
                "12.5",
            ]
        )
        self.assertEqual(
            vars(parsed),
            {
                "command": "chat",
                "session_name": "chapter_one",
                "workspace": "/stories/example",
                "backend": ["lead_orchestrator=codex"],
                "codex_model": "model-name",
                "antigravity_executable": "agy-private",
                "antigravity_model": "agy-model",
                "antigravity_effort": "high",
                "codex_timeout": "12.5",
            },
        )
        for arguments in (["chat", "--codex-reasoning-effort", "high"],):
            stderr = io.StringIO()
            with (
                self.subTest(arguments=arguments),
                contextlib.redirect_stderr(stderr),
                self.assertRaises(SystemExit) as raised,
            ):
                parser.parse_args(arguments)
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("unrecognized arguments", stderr.getvalue())

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                parser.parse_args(["--workspace", "/not-a-bare-option"])
        self.assertEqual(raised.exception.code, 2)

        repository_root = Path(__file__).resolve().parents[3]
        environment = os.environ.copy()
        source_path = str(repository_root / "src")
        environment["PYTHONPATH"] = source_path
        for arguments in (
            ["--help"],
            ["chat", "--help"],
            ["rag", "--help"],
            ["rag", "status", "--help"],
            ["rag", "enable", "--help"],
            ["rag", "rebuild", "--help"],
            ["rag", "search", "--help"],
            ["rag", "disable", "--help"],
            ["rag", "purge", "--help"],
            ["session", "create", "--help"],
            ["session", "reopen", "--help"],
            ["session", "pause", "--help"],
            ["storage", "--help"],
            ["storage", "transfer", "--help"],
            ["storage", "verify", "--help"],
            ["storage", "use", "--help"],
        ):
            with self.subTest(arguments=arguments):
                completed = subprocess.run(
                    [sys.executable, "-c", _LEGACY_CLI_ENTRY, *arguments],
                    cwd=repository_root,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn("usage:", completed.stdout)
                self.assertNotIn(
                    "--codex-reasoning-effort",
                    completed.stdout,
                )
                if arguments[:1] == ["chat"]:
                    for option in (
                        "--antigravity-executable",
                        "--antigravity-model",
                        "--antigravity-effort",
                    ):
                        self.assertIn(option, completed.stdout)

        storage_help = subprocess.run(
            [sys.executable, "-c", _LEGACY_CLI_ENTRY, "storage", "--help"],
            cwd=repository_root,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(storage_help.returncode, 0, storage_help.stderr)
        self.assertIn("transfer", storage_help.stdout)
        self.assertNotIn("migrate", storage_help.stdout)

    def test_non_tty_guard_precedes_input_options_workspace_and_backend(self) -> None:
        cases = (
            ([], False, True),
            (["chat", "--codex-timeout", "not-a-number"], True, False),
            (
                [
                    "chat",
                    "target",
                    "--workspace",
                    "/missing",
                    "--backend",
                    "unsafe override",
                ],
                False,
                False,
            ),
        )
        for arguments, stdin_tty, stdout_tty in cases:
            with self.subTest(arguments=arguments):
                stdin = TtyStringIO(is_terminal=stdin_tty, value="/quit\n")
                stdout = TtyStringIO(is_terminal=stdout_tty)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _fresh_cli_effect_patch("_parse_backend_overrides", AssertionError("parsed overrides before TTY")) as parse_overrides,
                    _fresh_workspace_resolution_failure_patch(AssertionError("resolved workspace before TTY")) as resolve_workspace,
                    _fresh_cli_context_failure_patch(AssertionError("loaded context before TTY")) as load_context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                    _fresh_construction_seam_patch(cli_module, "build_stream_terminal") as terminal_factory,
                    _fresh_construction_seam_patch(cli_module, 'InteractiveController') as controller,
                ):
                    exit_code = legacy_main(arguments)
                self.assertEqual(exit_code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(InteractiveErrorCode.TTY_REQUIRED),
                )
                self.assertEqual(stdin.readline_calls, 0)
                parse_overrides.assert_not_called()
                resolve_workspace.assert_not_called()
                load_context.assert_not_called()
                backend.assert_not_called()
                terminal_factory.assert_not_called()
                controller.assert_not_called()

    def test_noninteractive_pre_workspace_failures_are_exact_and_log_free(
        self,
    ) -> None:
        """Keep discovery, initialization, and argparse failures pre-log."""

        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "missing"
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                exit_code = legacy_main(
                    [
                        "inspect",
                        "--workspace",
                        str(target),
                        "--session",
                        "pre_workspace",
                    ]
                )
            self.assertEqual(exit_code, 2)
            self.assertEqual(
                stderr.getvalue(),
                "WorkspaceFormatError: workspace is not ready\n",
            )
            self.assertNotIn("debug_logs/runtime.jsonl", stderr.getvalue())
            self.assertFalse(target.exists())

            stderr = io.StringIO()
            failure = WorkspaceFormatError("initialization failed")
            with (
                _fresh_cli_effect_patch('initialize_workspace', failure) as initialize,
                mock.patch.object(cli_module, "_run_interactive_cli") as shell,
                contextlib.redirect_stderr(stderr),
            ):
                self.assertEqual(legacy_main(["init", str(target)]), 2)
            shell.assert_not_called()
            self.assertEqual(stderr.getvalue(), 'WorkspaceFormatError: initialization failed\n')
            self.assertNotIn("debug_logs/runtime.jsonl", stderr.getvalue())
            initialize.assert_called_once_with(str(target))
            self.assertFalse(target.exists())

            stderr = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr),
                self.assertRaises(SystemExit) as raised,
            ):
                legacy_main(["inspect", "--unknown-option"])
            self.assertEqual(raised.exception.code, 2)
            self.assertTrue(
                stderr.getvalue().endswith(
                    "story-writing-agents: error: unrecognized arguments: "
                    "--unknown-option\n"
                )
            )
            self.assertNotIn("debug_logs/runtime.jsonl", stderr.getvalue())
            self.assertFalse(target.exists())

    def test_real_init_symlink_race_is_hint_free_and_never_touches_external(
        self,
    ) -> None:
        """Exercise the real CLI/workspace boundary through a no-follow race."""

        if os.rename not in getattr(
            os, "supports_dir_fd", ()
        ) or os.symlink not in getattr(os, "supports_dir_fd", ()):
            self.skipTest("descriptor-relative rename/symlink is unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "pending_cli_workspace"
            parked = parent / ".parked-pending-cli-workspace"
            external = parent / "external"
            external.mkdir()
            (external / "sentinel.bin").write_bytes(b"external bytes\x00")
            external_before = {
                path.relative_to(external).as_posix(): (
                    None if path.is_dir() else path.read_bytes()
                )
                for path in sorted(external.rglob("*"))
            }
            real_mkdir = os.mkdir
            substituted = False

            def substitute_final_root(
                path: object,
                mode: int = 0o777,
                *,
                dir_fd: int | None = None,
            ) -> None:
                nonlocal substituted
                real_mkdir(path, mode, dir_fd=dir_fd)
                if path != root.name or substituted:
                    return
                substituted = True
                os.rename(
                    root.name,
                    parked.name,
                    src_dir_fd=dir_fd,
                    dst_dir_fd=dir_fd,
                )
                os.symlink(
                    external,
                    root.name,
                    target_is_directory=True,
                    dir_fd=dir_fd,
                )

            stdout, stderr = _fresh_cli_output_streams()
            with (
                _fresh_construction_seam_patch(workspace_initialization_module, '_require_initialization_operations'),
                _fresh_workspace_mkdir_callback_patch(substitute_final_root),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                exit_code = legacy_main(["init", str(root)])

            self.assertEqual(exit_code, 2)
            self.assertTrue(substituted)
            self.assertEqual(stdout.getvalue(), "")
            self.assertTrue(stderr.getvalue().startswith(('NotADirectoryError: ', 'OSError: ')))
            self.assertNotIn('"workspace"', stdout.getvalue())
            self.assertNotIn("debug_logs/runtime.jsonl", stderr.getvalue())
            self.assertTrue(root.is_symlink())
            self.assertTrue(parked.is_dir())
            self.assertEqual(
                {
                    path.relative_to(external).as_posix(): (
                        None if path.is_dir() else path.read_bytes()
                    )
                    for path in sorted(external.rglob("*"))
                },
                external_before,
            )
            self.assertFalse(external.joinpath("debug_logs").exists())

    def test_init_root_failures_keep_codes_and_process_control_semantics(
        self,
    ) -> None:
        """Keep ordinary status two while propagating fatal controls unchanged."""

        failures: tuple[BaseException, ...] = (
            OSError(errno.EIO, "pending root creation failed"),
            KeyboardInterrupt("pending root creation interrupted"),
            SystemExit("pending root creation terminated"),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                temporary = tempfile.TemporaryDirectory()
                self.addCleanup(temporary.cleanup)
                parent = Path(temporary.name)
                root = parent / "pending_cli_workspace"
                real_mkdir = os.mkdir

                def fail_final_creation(
                    path: object,
                    mode: int = 0o777,
                    *,
                    dir_fd: int | None = None,
                ) -> None:
                    if path == root.name:
                        raise failure
                    real_mkdir(path, mode, dir_fd=dir_fd)

                stdout, stderr = _fresh_cli_output_streams()
                with (
                    _fresh_construction_seam_patch(workspace_initialization_module, '_require_initialization_operations'),
                    _fresh_workspace_mkdir_callback_patch(fail_final_creation),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    if isinstance(failure, Exception):
                        exit_code = legacy_main(["init", str(root)])
                    else:
                        try:
                            legacy_main(["init", str(root)])
                        except type(failure) as caught:
                            self.assertIs(caught, failure)
                        else:
                            self.fail(f"{type(failure).__name__} did not propagate")
                        exit_code = None

                if isinstance(failure, Exception):
                    self.assertEqual(exit_code, 2)
                    self.assertEqual(
                        stderr.getvalue(),
                        "OSError: [Errno 5] pending root creation failed\n",
                    )
                else:
                    self.assertIsNone(exit_code)
                    self.assertEqual(stderr.getvalue(), "")
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("debug_logs/runtime.jsonl", stderr.getvalue())
                self.assertFalse(root.exists())

    def test_module_non_tty_entry_is_exact_and_does_not_touch_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for arguments in ((), ("chat", "--workspace", "missing")):
                for module in (True, False):
                    result = _writing_entry(root, *arguments, module=module)
                    self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                    self.assertEqual(
                        result.stderr,
                        "Story에는 대화형 터미널이 필요합니다. 다른 명령은 story --help로 확인하세요.\n",
                    )
            self.assertEqual(tuple(root.iterdir()), ())

        repository_root = Path(__file__).resolve().parents[3]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(repository_root / "src")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        invocations = (
            [],
            [
                "chat",
                "target",
                "--workspace",
                "missing",
                "--backend",
                "invalid",
                "--codex-timeout",
                "invalid",
            ],
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for arguments in invocations:
                with self.subTest(arguments=arguments):
                    before = tuple(root.iterdir())
                    completed = subprocess.run(
                        [
                            sys.executable,
                            "-c", _LEGACY_CLI_ENTRY,
                            *arguments,
                        ],
                        cwd=root,
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(completed.returncode, 2)
                    self.assertEqual(completed.stdout, "")
                    self.assertEqual(
                        completed.stderr,
                        expected_interactive_error(InteractiveErrorCode.TTY_REQUIRED),
                    )
                    self.assertEqual(tuple(root.iterdir()), before)

    def test_interactive_adapter_passes_exact_chat_and_bare_configuration(self) -> None:
        workspace = initialized_workspace(self)
        contexts = (
            (
                [
                    "chat",
                    "chapter_one",
                    "--workspace",
                    str(workspace.root),
                    "--backend",
                    "lead_orchestrator=codex",
                    "--codex-model",
                    "model-name",
                    "--codex-timeout",
                    "12.5",
                ],
                "chapter_one",
                "model-name",
                12.5,
                {"lead_orchestrator": "codex"},
                "agy",
                None,
                None,
            ),
            (
                [
                    "chat",
                    "antigravity-session",
                    "--workspace",
                    str(workspace.root),
                    "--backend",
                    "plot_architect=antigravity",
                    "--antigravity-executable",
                    "private-agy",
                    "--antigravity-model",
                    "agy-model",
                    "--antigravity-effort",
                    "medium",
                ],
                "antigravity-session",
                None,
                900.0,
                {"plot_architect": "antigravity"},
                "private-agy",
                "agy-model",
                "medium",
            ),
            ([], None, None, 900.0, {}, "agy", None, None),
        )
        for (
            arguments,
            requested,
            model,
            timeout,
            overrides,
            antigravity_executable,
            antigravity_model,
            antigravity_effort,
        ) in contexts:
            with self.subTest(arguments=arguments):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                cli_context = CliContext(default_session_id="saved")
                backend_value = mock.Mock()
                catalog_value = mock.Mock()
                controller_value = mock.Mock()
                controller_value.run_session_lobby.return_value = 7
                main_reader = mock.Mock(return_value="/status")
                terminal_value = InteractiveTerminal(
                    lambda prompt: "unused",
                    lambda text: None,
                    main_read_line=main_reader,
                )
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace) as resolve_workspace,
                    _fresh_captured_cli_context_patch(cli_context) as load_context,
                    _fresh_cli_value_patch('AgentBackend', backend_value) as backend_factory,
                    _fresh_cli_value_patch('ProviderCatalogService', catalog_value) as catalog_factory,
                    _fresh_terminal_builder_patch(terminal_value) as terminal_factory,
                    _fresh_cli_value_patch('InteractiveController', controller_value) as controller_factory,
                ):
                    self.assertEqual(legacy_main(arguments), 7)

                expected_workspace_option = str(workspace.root) if arguments else None
                resolve_workspace.assert_called_once_with(expected_workspace_option)
                load_context.assert_called_once_with(workspace)
                backend_factory.assert_called_once_with(
                    workspace,
                    model=model,
                    timeout_seconds=timeout,
                    backend_overrides=overrides,
                    antigravity_executable=antigravity_executable,
                    antigravity_model=antigravity_model,
                    antigravity_effort=antigravity_effort,
                )
                catalog_factory.assert_called_once_with(
                    workspace.root,
                    antigravity_executable=antigravity_executable,
                )
                terminal_factory.assert_called_once_with(input, stdin, stdout)
                controller_args = controller_factory.call_args.args
                self.assertEqual(
                    controller_args[:3],
                    (workspace, cli_context, backend_value),
                )
                self.assertIsInstance(
                    controller_factory.call_args.kwargs[
                        "conversation_storage_services"
                    ],
                    ConversationStorageServices,
                )
                terminal = controller_args[3]
                self.assertIsInstance(terminal, InteractiveTerminal)
                self.assertIs(
                    controller_factory.call_args.kwargs["provider_catalog"],
                    catalog_value,
                )
                action = terminal.read_main()
                self.assertEqual((action.kind.value, action.text), ("line", "/status"))
                main_reader.assert_called_once_with("story[lobby]> ")
                self.assertEqual(stdin.readline_calls, 0)
                controller_value.run_session_lobby.assert_called_once_with(
                    requested_session=requested
                )
                backend_value.close.assert_not_called()
                catalog_value.discover.assert_not_called()
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(stderr.getvalue(), "")
                self.assertEqual(
                    workspace.read_json("config/system_defaults.json")[
                        "default_backend"
                    ],
                    "codex",
                )
                self.assertTrue(
                    all(
                        agent["backend"] is None
                        for agent in workspace.read_json(
                            "config/agent_configs.json"
                        ).values()
                    )
                )

    def test_interactive_startup_orders_every_gate_before_runtime_artifacts(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        events: list[tuple[str, object | None]] = []
        both = authenticated_provider_snapshot()
        coordinator = ScriptedCliCoordinator(
            events,
            snapshots=(both, both),
            default_results=(provider_result(both, "codex"),),
        )
        auth_service = object()
        catalog_service = object()
        terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)

        async def observe_startup_progress(
            operation: Awaitable[object],
        ) -> object:
            """Record both startup progress spans around their real work."""

            events.append(("progress_start", None))
            try:
                return await operation
            finally:
                events.append(("progress_end", None))

        terminal._advisory_progress = observe_startup_progress
        backend = mock.Mock()
        controller = mock.Mock()
        controller.run_session_lobby.return_value = 7
        stdin = TtyStringIO(is_terminal=True)
        stdout = TtyStringIO(is_terminal=True)
        stderr = io.StringIO()

        original_validate_executable = cli_module._validate_antigravity_executable
        original_select_default = cli_module.select_default_provider
        original_load_snapshot = cli_module.ConfigManager.load_configuration_snapshot
        original_routes = cli_module._effective_interactive_providers
        original_establish_default = cli_module.establish_default_backend
        original_activate = cli_module.activate_configured_conversation_storage
        storage_startups: list[ConversationStorageStartup] = []

        def validate_executable(value: object) -> str:
            events.append(("validation", value))
            return original_validate_executable(value)

        def select_default(*args: object, **kwargs: object) -> str | None:
            selected = original_select_default(*args, **kwargs)  # type: ignore[arg-type]
            events.append(("default", selected))
            return selected

        def load_snapshot(manager: object) -> object:
            events.append(("snapshot", None))
            return original_load_snapshot(manager)  # type: ignore[arg-type]

        def routes(*args: object, **kwargs: object) -> tuple[str, ...]:
            events.append(("routes", None))
            return original_routes(*args, **kwargs)  # type: ignore[arg-type]

        def establish_default(*args: object, **kwargs: object) -> bool:
            events.append(("persist_default", args[1]))
            return original_establish_default(*args, **kwargs)  # type: ignore[arg-type]

        def activate(current_workspace: Workspace) -> ConversationStorageStartup:
            events.append(("storage", None))
            startup = original_activate(current_workspace)
            storage_startups.append(startup)
            return startup

        def controller_factory(*args: object, **kwargs: object) -> object:
            events.append(("controller", None))
            self.assertIs(kwargs["auth_coordinator"], coordinator)
            self.assertIs(
                kwargs["conversation_storage_services"],
                storage_startups[0].services,
            )
            self.assertIs(kwargs["provider_catalog"], catalog_service)
            return controller

        def run_lobby(*, requested_session: str | None = None) -> int:
            events.append(("lobby", requested_session))
            return 7

        controller.run_session_lobby.side_effect = run_lobby

        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", stderr),
            _fresh_cli_effect_patch('_validate_antigravity_executable', validate_executable),
            _fresh_workspace_resolution_failure_patch(lambda option: (
                    events.append(("workspace", option)) or workspace
                )),
            _fresh_cli_effect_patch('activate_configured_conversation_storage', activate),
            _fresh_stream_terminal_failure_patch(lambda *args: (
                    events.append(("terminal", None)) or terminal
                )),
            _fresh_cli_effect_patch(
                'ProviderAuthService',
                lambda *args, **kwargs: events.append(('auth_service', args[0])) or auth_service,
            ),
            _fresh_cli_effect_patch('ProviderCatalogService', lambda *args, **kwargs: (
                self.assertEqual(args, (workspace.root,)) or self.assertEqual(kwargs, {'antigravity_executable': 'agy'})
                or events.append(('catalog_service', args[0])) or catalog_service
            )),
            _fresh_cli_effect_patch('InteractiveAuthCoordinator', lambda service, current_terminal: (
                self.assertIs(service, auth_service) or self.assertIs(current_terminal, terminal)
                or events.append(('auth_coordinator', None)) or coordinator
            )),
            _fresh_cli_effect_patch('select_default_provider', select_default),
            _object_options_patch(cli_module.ConfigManager, 'load_configuration_snapshot',
                                  autospec=True, side_effect=load_snapshot),
            _fresh_default_backend_attempt_patch(establish_default),
            _fresh_cli_effect_patch('_effective_interactive_providers', routes),
            _fresh_recording_cli_context_patch(events),
            _fresh_cli_effect_patch(
                'AgentBackend',
                lambda *args, **kwargs: events.append(('backend', None)) or backend,
            ),
            _fresh_cli_effect_patch('InteractiveController', controller_factory),
        ):
            self.assertEqual(
                legacy_main(
                    [
                        "chat",
                        "chapter_one",
                        "--workspace",
                        str(workspace.root),
                    ]
                ),
                7,
            )

        self.assertEqual(
            [name for name, _value in events],
            [
                "validation",
                "workspace",
                "terminal",
                "progress_start",
                "storage",
                "snapshot",
                "snapshot",
                "progress_end",
                "auth_service",
                "catalog_service",
                "auth_coordinator",
                "welcome",
                "probe_all",
                "default",
                "snapshot",
                "select_default",
                "persist_default",
                "snapshot",
                "routes",
                "probe_all",
                "progress_start",
                "context",
                "backend",
                "controller",
                "progress_end",
                "lobby",
            ],
        )
        self.assertEqual(events[8][1], workspace.root)
        self.assertEqual(events[9][1], workspace.root)
        self.assertEqual(
            workspace.read_json("config/system_defaults.json")["default_backend"],
            "codex",
        )
        backend.close.assert_not_called()
        self.assertEqual(stderr.getvalue(), "")

    def test_desired_sqlite_startup_failures_are_provider_free_and_preserving(
        self,
    ) -> None:
        custom_summary = "Conversation storage activation could not be completed."
        custom_hint = (
            "Run story storage use, transfer, or verify as appropriate, then "
            "retry after concurrent workspace storage work finishes."
        )
        cases = (
            (
                "missing_database",
                False,
                False,
                InteractiveErrorCode.CONFIGURATION_INVALID,
                True,
            ),
            (
                "runtime_unavailable",
                False,
                True,
                InteractiveErrorCode.CONFIGURATION_INVALID,
                True,
            ),
            (
                "invalid_database",
                True,
                False,
                InteractiveErrorCode.WORKSPACE_INVALID,
                False,
            ),
        )
        for (
            name,
            invalid_database,
            runtime_unavailable,
            expected_code,
            custom_copy,
        ) in cases:
            with self.subTest(case=name):
                workspace = initialized_workspace(self)
                database = database_path(workspace)
                if invalid_database:
                    database.write_bytes(b"invalid-database-private-secret")
                system = workspace.read_json("config/system_defaults.json")
                system["conversation_storage_backend"] = "sqlite"
                workspace.write_json("config/system_defaults.json", system)

                configuration_paths = (
                    workspace.path("config/system_defaults.json"),
                    workspace.path("config/agent_configs.json"),
                )
                configuration_before = tuple(
                    path.read_bytes() for path in configuration_paths
                )
                database_before = database.read_bytes() if database.exists() else None
                activation_path = workspace.path(
                    CONVERSATION_STORAGE_ACTIVATION_STATE_PATH
                )
                activation_before = (
                    activation_path.read_bytes() if activation_path.exists() else None
                )

                unavailable_preflight = ConversationStoragePreflight(
                    ConversationStorageBackend.SQLITE,
                    ConversationStorageCapability.UNAVAILABLE,
                )
                runtime_probe_context = (
                    _object_options_patch(storage_selection_module, 'probe_sqlite_conversation_storage_runtime',
                                          return_value=unavailable_preflight)
                    if runtime_unavailable
                    else contextlib.nullcontext(None)
                )
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                terminal = InteractiveTerminal(
                    lambda _prompt: "",
                    lambda _text: None,
                )
                self.provider_auth_factory.reset_mock()
                self.auth_coordinator_factory.reset_mock()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    runtime_probe_context as runtime_probe,
                    _fresh_terminal_builder_patch(terminal) as terminal_factory,
                    mock.patch.object(cli_module, "load_cli_context") as context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                    _fresh_construction_seam_patch(cli_module, 'InteractiveController') as controller,
                ):
                    self.assertEqual(
                        legacy_main(["chat", "--workspace", str(workspace.root)]),
                        2,
                    )

                if runtime_probe is not None:
                    runtime_probe.assert_called_once_with()
                terminal_factory.assert_called_once_with(input, stdin, stdout)
                self.provider_auth_factory.assert_not_called()
                self.auth_coordinator_factory.assert_not_called()
                context.assert_not_called()
                backend.assert_not_called()
                controller.assert_not_called()
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(
                        expected_code,
                        debug_log_available=True,
                        summary=custom_summary if custom_copy else None,
                        hint=custom_hint if custom_copy else None,
                    ),
                )
                self.assertNotIn("private-secret", stderr.getvalue())
                self.assertEqual(
                    tuple(path.read_bytes() for path in configuration_paths),
                    configuration_before,
                )
                self.assertEqual(
                    database.read_bytes() if database.exists() else None,
                    database_before,
                )
                self.assertEqual(
                    activation_path.read_bytes() if activation_path.exists() else None,
                    activation_before,
                )
                self.assertEqual(
                    workspace.read_json("config/system_defaults.json")[
                        "conversation_storage_backend"
                    ],
                    "sqlite",
                )

    def test_startup_indicator_failures_use_the_internal_error_path(self) -> None:
        """Keep terminal-only startup failures distinct from domain failures."""

        workspace = initialized_workspace(self)
        for failing_span in (1, 2):
            with self.subTest(failing_span=failing_span):
                calls = 0

                def run_progress(
                    terminal: InteractiveTerminal,
                    operation: Callable[[], object],
                ) -> object:
                    nonlocal calls
                    self.assertIsInstance(terminal, InteractiveTerminal)
                    calls += 1
                    if calls == failing_span:
                        raise cli_module.AdvisoryProgressError("progress-secret")
                    return operation()

                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_cli_effect_patch('_run_interactive_startup_progress', run_progress),
                    mock.patch.object(cli_module, "load_cli_context") as context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                    _fresh_construction_seam_patch(cli_module, 'InteractiveController') as controller,
                ):
                    self.assertEqual(legacy_main(["chat"]), 2)

                self.assertEqual(calls, failing_span)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(
                        InteractiveErrorCode.INTERNAL_ERROR,
                        debug_log_available=True,
                    ),
                )
                self.assertNotIn("progress-secret", stderr.getvalue())
                context.assert_not_called()
                backend.assert_not_called()
                controller.assert_not_called()

    def test_every_interactive_argument_failure_precedes_workspace_and_auth(
        self,
    ) -> None:
        cases = (
            ["chat", "--backend", "invalid-secret"],
            ["chat", "--codex-timeout", "0"],
            ["chat", "bad/name"],
            ["chat", "--codex-model", "bad\x00model"],
            ["chat", "--antigravity-executable", ""],
            ["chat", "--antigravity-model", "bad\x00model"],
            ["chat", "--antigravity-effort", "xhigh"],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    mock.patch.object(cli_module, "resolve_workspace") as resolve,
                    mock.patch.object(cli_module, "ProviderAuthService") as auth,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                ):
                    self.assertEqual(legacy_main(arguments), 2)
                resolve.assert_not_called()
                auth.assert_not_called()
                backend.assert_not_called()
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("secret", stderr.getvalue())

    def test_auth_controls_exit_without_context_backend_or_session_artifacts(
        self,
    ) -> None:
        for kind in (
            InteractiveAuthResultKind.INTERRUPT,
            InteractiveAuthResultKind.EOF,
        ):
            with self.subTest(kind=kind):
                workspace = initialized_workspace(self)
                system_before = workspace.path(
                    "config/system_defaults.json"
                ).read_bytes()
                agent_before = workspace.path("config/agent_configs.json").read_bytes()
                none = provider_snapshot(
                    ProviderAuthState.UNAUTHENTICATED,
                    ProviderAuthState.UNAVAILABLE,
                )
                events: list[tuple[str, object | None]] = []
                coordinator = ScriptedCliCoordinator(
                    events,
                    snapshots=(none,),
                    results=(InteractiveAuthResult(kind, none),),
                )
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_terminal_builder_patch(terminal),
                    _fresh_auth_service_patch(),
                    _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
                    mock.patch.object(cli_module, "load_cli_context") as context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                    _fresh_construction_seam_patch(cli_module, 'InteractiveController') as controller,
                ):
                    self.assertEqual((legacy_main(["chat"]), stderr.getvalue()), (0, ""))
                context.assert_not_called()
                backend.assert_not_called()
                controller.assert_not_called()
                self.assertEqual(
                    workspace.path("config/system_defaults.json").read_bytes(),
                    system_before,
                )
                self.assertEqual(
                    workspace.path("config/agent_configs.json").read_bytes(),
                    agent_before,
                )
                self.assertFalse(
                    tuple(
                        workspace.path(
                            "agent_states/orchestrator_state/provider_sessions"
                        ).glob("*.json")
                    )
                )
                self.assertEqual(
                    [name for name, _value in events],
                    ["welcome", "probe_all", "run"],
                )

    def test_missing_default_retries_and_persists_only_authenticated_choice(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        codex_only = provider_snapshot(
            ProviderAuthState.AUTHENTICATED,
            ProviderAuthState.UNAUTHENTICATED,
        )
        both = authenticated_provider_snapshot()
        events: list[tuple[str, object | None]] = []
        coordinator = ScriptedCliCoordinator(
            events,
            snapshots=(codex_only, both),
            default_results=(
                provider_result(codex_only, "antigravity"),
                provider_result(both, "antigravity"),
            ),
        )
        terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
        backend = mock.Mock()
        controller = mock.Mock()
        controller.run_session_lobby.return_value = 0
        stdin = TtyStringIO(is_terminal=True)
        stdout = TtyStringIO(is_terminal=True)
        stderr = io.StringIO()

        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", stderr),
            mock.patch.object(cli_module, "resolve_workspace", return_value=workspace),
            _fresh_terminal_builder_patch(terminal),
            mock.patch.object(cli_module, "ProviderAuthService", return_value=object()),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            _object_options_patch(cli_module, 'establish_default_backend',
                                  wraps=cli_module.establish_default_backend) as establish,
            _fresh_cli_value_patch('AgentBackend', backend) as backend_factory,
            _fresh_cli_value_patch('InteractiveController', controller),
        ):
            self.assertEqual(legacy_main(["chat", "--workspace", str(workspace.root)]), 0)

        self.assertEqual(
            [event for event in events if event[0] in {"select_default", "probe_all"}],
            [
                ("probe_all", None),
                ("select_default", "codex"),
                ("select_default", "antigravity"),
                ("probe_all", None),
            ],
        )
        establish.assert_called_once_with(workspace, "antigravity")
        self.assertEqual(
            workspace.read_json("config/system_defaults.json")["default_backend"],
            "antigravity",
        )
        self.assertEqual(backend_factory.call_args.kwargs["backend_overrides"], {})
        self.assertEqual(stderr.getvalue(), "")

    def test_concurrent_default_winner_is_reloaded_and_remains_authoritative(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        both = authenticated_provider_snapshot()
        coordinator = ScriptedCliCoordinator(
            [],
            snapshots=(both, both),
            default_results=(provider_result(both, "codex"),),
        )
        terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
        controller = mock.Mock()
        controller.run_session_lobby.return_value = 0

        def concurrent_winner(current: Workspace, proposed: str) -> None:
            self.assertIs(current, workspace)
            self.assertEqual(proposed, "codex")
            system = current.read_json("config/system_defaults.json")
            system["default_backend"] = "antigravity"
            current.write_json("config/system_defaults.json", system)
            raise SettingsError(SettingsErrorKind.CONFLICT)

        with (
            mock.patch.object(sys, "stdin", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stdout", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stderr", io.StringIO()),
            mock.patch.object(cli_module, "resolve_workspace", return_value=workspace),
            _fresh_terminal_builder_patch(terminal),
            mock.patch.object(cli_module, "ProviderAuthService", return_value=object()),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            _fresh_default_backend_attempt_patch(concurrent_winner) as establish,
            _object_options_patch(cli_module, '_effective_interactive_providers',
                                  wraps=cli_module._effective_interactive_providers) as routes,
            mock.patch.object(cli_module, "AgentBackend", return_value=mock.Mock()) as backend,
            _fresh_cli_value_patch('InteractiveController', controller),
        ):
            self.assertEqual(legacy_main(["chat", "--workspace", str(workspace.root)]), 0)

        establish.assert_called_once_with(workspace, "codex")
        self.assertEqual(
            routes.call_args.args[1].system_defaults.default_backend,
            "antigravity",
        )
        self.assertEqual(
            workspace.read_json("config/system_defaults.json")["default_backend"],
            "antigravity",
        )
        self.assertEqual(backend.call_args.kwargs["backend_overrides"], {})

    def test_missing_default_controls_and_write_failure_precede_runtime_setup(
        self,
    ) -> None:
        both = authenticated_provider_snapshot()
        for kind in (
            InteractiveAuthResultKind.CANCEL,
            InteractiveAuthResultKind.INTERRUPT,
            InteractiveAuthResultKind.EOF,
        ):
            with self.subTest(kind=kind):
                workspace = initialized_workspace(self)
                before = workspace.path("config/system_defaults.json").read_bytes()
                coordinator = ScriptedCliCoordinator(
                    [],
                    snapshots=(both,),
                    default_results=(InteractiveAuthResult(kind, both),),
                )
                with (
                    mock.patch.object(sys, "stdin", TtyStringIO(is_terminal=True)),
                    mock.patch.object(sys, "stdout", TtyStringIO(is_terminal=True)),
                    mock.patch.object(sys, "stderr", io.StringIO()),
                    _resolved_workspace_patch(workspace),
                    _fresh_empty_terminal_patch(),
                    _fresh_auth_service_patch(),
                    _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
                    mock.patch.object(cli_module, "establish_default_backend") as establish,
                    mock.patch.object(cli_module, "load_cli_context") as context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                    mock.patch.object(cli_module, "InteractiveController") as controller,
                ):
                    self.assertEqual(legacy_main(["chat"]), 0)
                establish.assert_not_called()
                context.assert_not_called()
                backend.assert_not_called()
                controller.assert_not_called()
                self.assertEqual(
                    workspace.path("config/system_defaults.json").read_bytes(),
                    before,
                )

        workspace = initialized_workspace(self)
        before = workspace.path("config/system_defaults.json").read_bytes()
        coordinator = ScriptedCliCoordinator(
            [],
            snapshots=(both,),
            default_results=(provider_result(both, "codex"),),
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stdout", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stderr", stderr),
            mock.patch.object(cli_module, "resolve_workspace", return_value=workspace),
            _fresh_empty_terminal_patch(),
            mock.patch.object(cli_module, "ProviderAuthService", return_value=object()),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            _fresh_default_backend_attempt_patch(OSError("persistence-secret")),
            mock.patch.object(cli_module, "load_cli_context") as context,
            mock.patch.object(cli_module, "AgentBackend") as backend,
            mock.patch.object(cli_module, "InteractiveController") as controller,
        ):
            self.assertEqual(legacy_main(["chat"]), 2)
        self.assertEqual(
            stderr.getvalue(),
            expected_interactive_error(
                InteractiveErrorCode.WORKSPACE_INVALID,
                debug_log_available=True,
            ),
        )
        self.assertNotIn("persistence-secret", stderr.getvalue())
        context.assert_not_called()
        backend.assert_not_called()
        controller.assert_not_called()
        self.assertEqual(
            workspace.path("config/system_defaults.json").read_bytes(),
            before,
        )

        workspace = initialized_workspace(self)
        system_before = workspace.path("config/system_defaults.json").read_bytes()
        agents_before = workspace.path("config/agent_configs.json").read_bytes()
        coordinator = ScriptedCliCoordinator(
            [],
            snapshots=(both,),
            default_results=(provider_result(both, "codex"),),
        )
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stdout", TtyStringIO(is_terminal=True)),
            mock.patch.object(sys, "stderr", stderr),
            mock.patch.object(cli_module, "resolve_workspace", return_value=workspace),
            _fresh_empty_terminal_patch(),
            mock.patch.object(cli_module, "ProviderAuthService", return_value=object()),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            _fresh_default_backend_attempt_patch(SettingsError(SettingsErrorKind.CONFLICT)),
            mock.patch.object(cli_module, "load_cli_context") as context,
            mock.patch.object(cli_module, "AgentBackend") as backend,
            mock.patch.object(cli_module, "InteractiveController") as controller,
        ):
            self.assertEqual(legacy_main(["chat"]), 2)
        self.assertEqual(
            stderr.getvalue(),
            expected_interactive_error(
                InteractiveErrorCode.CONFIGURATION_INVALID,
                debug_log_available=True,
            ),
        )
        context.assert_not_called()
        backend.assert_not_called()
        controller.assert_not_called()
        self.assertEqual(
            workspace.path("config/system_defaults.json").read_bytes(),
            system_before,
        )
        self.assertEqual(
            workspace.path("config/agent_configs.json").read_bytes(),
            agents_before,
        )
        self.assertFalse(
            tuple(
                workspace.path(
                    "agent_states/orchestrator_state/provider_sessions"
                ).glob("*.json")
            )
        )

    def test_storage_activation_cas_remains_after_later_provider_interrupt(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        provision(workspace)
        system = workspace.read_json("config/system_defaults.json")
        system["conversation_storage_backend"] = "sqlite"
        workspace.write_json("config/system_defaults.json", system)
        marker = workspace.path(CONVERSATION_STORAGE_ACTIVATION_STATE_PATH)
        self.assertFalse(marker.exists())
        none = provider_snapshot(
            ProviderAuthState.UNAUTHENTICATED,
            ProviderAuthState.UNAVAILABLE,
        )
        coordinator = ScriptedCliCoordinator(
            [],
            snapshots=(none,),
            results=(
                InteractiveAuthResult(
                    InteractiveAuthResultKind.INTERRUPT,
                    none,
                ),
            ),
        )
        stdin = TtyStringIO(is_terminal=True)
        stdout = TtyStringIO(is_terminal=True)
        stderr = io.StringIO()
        terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", stderr),
            _resolved_workspace_patch(workspace),
            _fresh_terminal_builder_patch(terminal),
            _fresh_auth_service_patch(),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            mock.patch.object(cli_module, "AgentBackend") as backend,
            mock.patch.object(cli_module, "InteractiveController") as controller,
        ):
            self.assertEqual(
                legacy_main(["chat", "--workspace", str(workspace.root)]),
                0,
            )
        backend.assert_not_called()
        controller.assert_not_called()
        activation = load_conversation_storage_activation_state(workspace)
        self.assertIs(activation.backend, ConversationStorageBackend.SQLITE)
        self.assertEqual(activation.generation, 1)
        self.assertTrue(marker.is_file())

    def test_mixed_effective_routes_are_freshly_gated_once_before_backend(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        system = workspace.read_json("config/system_defaults.json")
        system["default_backend"] = "codex"
        workspace.write_json("config/system_defaults.json", system)
        agents = workspace.read_json("config/agent_configs.json")
        agents[PLOT_ARCHITECT]["backend"] = "antigravity"
        workspace.write_json("config/agent_configs.json", agents)
        both = authenticated_provider_snapshot()
        codex_only = provider_snapshot(
            ProviderAuthState.AUTHENTICATED,
            ProviderAuthState.UNAUTHENTICATED,
        )
        events: list[tuple[str, object | None]] = []
        coordinator = ScriptedCliCoordinator(
            events,
            snapshots=(both, codex_only, both),
            results=(provider_result(both, "antigravity"),),
        )
        controller = mock.Mock()
        controller.run_session_lobby.return_value = 0
        terminal = InteractiveTerminal(lambda _prompt: "", lambda _text: None)
        stdin = TtyStringIO(is_terminal=True)
        stdout = TtyStringIO(is_terminal=True)
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(cli_module, "resolve_workspace", return_value=workspace),
            _fresh_terminal_builder_patch(terminal),
            mock.patch.object(cli_module, "ProviderAuthService", return_value=object()),
            _fresh_cli_value_patch('InteractiveAuthCoordinator', coordinator),
            mock.patch.object(cli_module, "establish_default_backend") as establish,
            _fresh_recording_cli_context_patch(events),
            _fresh_cli_effect_patch(
                'AgentBackend',
                lambda *args, **kwargs: events.append(('backend', None)) or mock.Mock(),
            ),
            _fresh_cli_value_patch('InteractiveController', controller),
        ):
            self.assertEqual(legacy_main(["chat", "--workspace", str(workspace.root)]), 0)
        self.assertEqual(
            events,
            [
                ("welcome", None),
                ("probe_all", None),
                ("probe_all", None),
                ("run", "antigravity"),
                ("probe_all", None),
                ("context", None),
                ("backend", None),
            ],
        )
        establish.assert_not_called()
        self.assertNotIn("select_default", [name for name, _value in events])

    def test_noninteractive_and_non_tty_forms_never_construct_auth(self) -> None:
        provider_catalog_factory = mock.Mock()
        provider_catalog_patcher = _cli_new_patch("ProviderCatalogService", provider_catalog_factory)
        provider_catalog_patcher.start()
        self.addCleanup(provider_catalog_patcher.stop)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace_path = root / "workspace"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(legacy_main(["init", str(workspace_path)]), 0)
            self.provider_auth_factory.assert_not_called()
            self.auth_coordinator_factory.assert_not_called()
            provider_catalog_factory.assert_not_called()

            with (
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as raised,
            ):
                legacy_main(["run", "--workspace", str(workspace_path)])
            self.assertEqual(raised.exception.code, 2)
            self.provider_auth_factory.assert_not_called()
            self.auth_coordinator_factory.assert_not_called()
            provider_catalog_factory.assert_not_called()

        stdin = TtyStringIO(is_terminal=False)
        stdout = TtyStringIO(is_terminal=True)
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", stderr),
        ):
            self.assertEqual(legacy_main([]), 2)
        self.provider_auth_factory.assert_not_called()
        provider_catalog_factory.assert_not_called()
        self.auth_coordinator_factory.assert_not_called()

    def test_backend_cleanup_ownership_transfers_only_when_run_begins(self) -> None:
        workspace = initialized_workspace(self)
        context = CliContext()

        def invoke_with(
            backend_value: mock.Mock,
            controller_factory: mock.Mock,
        ) -> tuple[int, str]:
            """Invoke a TTY chat with supplied backend/controller doubles."""

            stdin = TtyStringIO(is_terminal=True)
            stdout = TtyStringIO(is_terminal=True)
            stderr = io.StringIO()
            with (
                mock.patch.object(sys, "stdin", stdin),
                mock.patch.object(sys, "stdout", stdout),
                mock.patch.object(sys, "stderr", stderr),
                _resolved_workspace_patch(workspace),
                _fresh_captured_cli_context_patch(context),
                _fresh_cli_value_patch('AgentBackend', backend_value),
                _cli_new_patch("InteractiveController", controller_factory),
            ):
                return legacy_main(["chat"]), stderr.getvalue()

        unstarted_backend = mock.Mock()
        constructor_failure = mock.Mock(side_effect=RuntimeError("constructor-secret"))
        exit_code, stderr = invoke_with(
            unstarted_backend,
            constructor_failure,
        )
        self.assertEqual(exit_code, 2)
        self.assertEqual(
            stderr,
            expected_interactive_error(
                InteractiveErrorCode.INTERNAL_ERROR,
                debug_log_available=True,
            ),
        )
        self.assertNotIn("constructor-secret", stderr)
        unstarted_backend.close.assert_called_once_with()

        transferred_backend = mock.Mock()
        running_controller = mock.Mock()
        running_controller.run_session_lobby.side_effect = RuntimeError(
            "controller-secret"
        )
        exit_code, stderr = invoke_with(
            transferred_backend,
            mock.Mock(return_value=running_controller),
        )
        self.assertEqual(exit_code, 2)
        self.assertEqual(
            stderr,
            expected_interactive_error(
                InteractiveErrorCode.INTERNAL_ERROR,
                debug_log_available=True,
            ),
        )
        self.assertNotIn("controller-secret", stderr)
        transferred_backend.close.assert_not_called()

    def test_setup_failures_are_phase_typed_and_never_expose_prose(self) -> None:
        workspace = initialized_workspace(self)
        workspace_cases = (
            (
                ConfigurationError("workspace-secret"),
                InteractiveErrorCode.WORKSPACE_NOT_INITIALIZED,
            ),
            (
                WorkspaceSecurityError("workspace-secret"),
                InteractiveErrorCode.WORKSPACE_UNSAFE,
            ),
            (
                WorkspaceFormatError("workspace-secret"),
                InteractiveErrorCode.WORKSPACE_INVALID,
            ),
            (OSError("workspace-secret"), InteractiveErrorCode.WORKSPACE_INVALID),
            (RuntimeError("workspace-secret"), InteractiveErrorCode.INTERNAL_ERROR),
        )
        for failure, code in workspace_cases:
            with self.subTest(phase="workspace", failure=type(failure).__name__):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _fresh_workspace_resolution_failure_patch(failure),
                ):
                    self.assertEqual(legacy_main(["chat"]), 2)
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(code),
                )
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("workspace-secret", stderr.getvalue())

        context_cases = (
            (ConfigurationError, InteractiveErrorCode.CONFIGURATION_INVALID),
            (SessionIdError, InteractiveErrorCode.CONFIGURATION_INVALID),
            (BackendProtocolError, InteractiveErrorCode.CONFIGURATION_INVALID),
            (WorkspaceSecurityError, InteractiveErrorCode.WORKSPACE_UNSAFE),
            (WorkspaceFormatError, InteractiveErrorCode.WORKSPACE_INVALID),
            (OSError, InteractiveErrorCode.WORKSPACE_INVALID),
            (RuntimeError, InteractiveErrorCode.INTERNAL_ERROR),
        )
        for failure_type, code in context_cases:
            with self.subTest(phase="context", failure=failure_type.__name__):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_cli_context_failure_patch(failure_type("context-secret")),
                ):
                    self.assertEqual(legacy_main(["chat"]), 2)
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(code, debug_log_available=True),
                )
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("context-secret", stderr.getvalue())

        stdin = TtyStringIO(is_terminal=True)
        stdout = TtyStringIO(is_terminal=True)
        stderr = io.StringIO()
        with (
            mock.patch.object(sys, "stdin", stdin),
            mock.patch.object(sys, "stdout", stdout),
            mock.patch.object(sys, "stderr", stderr),
            _resolved_workspace_patch(workspace),
            _fresh_empty_cli_context_patch(),
            _fresh_stream_terminal_failure_patch(RuntimeError("terminal-constructor-secret")),
            mock.patch.object(cli_module, "AgentBackend") as backend,
        ):
            self.assertEqual(legacy_main(["chat"]), 2)
        self.assertEqual(
            stderr.getvalue(),
            expected_interactive_error(
                InteractiveErrorCode.INTERNAL_ERROR,
                debug_log_available=True,
            ),
        )
        self.assertEqual(stdout.getvalue(), "")
        self.assertNotIn("terminal-constructor-secret", stderr.getvalue())
        backend.assert_not_called()

        backend_cases = (
            (ConfigurationError, InteractiveErrorCode.CONFIGURATION_INVALID),
            (WorkspaceSecurityError, InteractiveErrorCode.WORKSPACE_UNSAFE),
            (OSError, InteractiveErrorCode.WORKSPACE_INVALID),
            (RuntimeError, InteractiveErrorCode.INTERNAL_ERROR),
        )
        for failure_type, code in backend_cases:
            with self.subTest(phase="backend", failure=failure_type.__name__):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_empty_cli_context_patch(),
                    _fresh_cli_effect_patch("AgentBackend", failure_type("backend-secret")),
                ):
                    self.assertEqual(legacy_main(["chat"]), 2)
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(code, debug_log_available=True),
                )
                self.assertEqual(stdout.getvalue(), "")
                self.assertNotIn("backend-secret", stderr.getvalue())

        for arguments in (
            ["chat", "--backend", "invalid-secret"],
            ["chat", "--codex-timeout", "nan-secret"],
        ):
            with self.subTest(phase="options", arguments=arguments):
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _fresh_construction_seam_patch(cli_module, "resolve_workspace") as resolve_workspace,
                ):
                    self.assertEqual(legacy_main(arguments), 2)
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(
                        InteractiveErrorCode.CONFIGURATION_INVALID
                    ),
                )
                self.assertEqual(stdout.getvalue(), "")
                resolve_workspace.assert_not_called()

    def test_changed_cli_callables_have_specification_docstrings(self) -> None:
        from story_writing_agents.cli_parser import build_parser as owned_build_parser

        self.assertIs(cli_module.build_parser, owned_build_parser)
        names = (
            "build_parser",
            "_parse_backend_overrides",
            "_parse_positive_timeout_seconds",
            "_interactive_streams_are_terminals",
            "_reject_unexpected_startup_input",
            "_write_interactive_cli_error",
            "_classify_workspace_entry_failure",
            "_classify_interactive_configuration_failure",
            "_close_unstarted_interactive_backend",
            "_run_interactive_startup_progress",
            "_run_interactive_cli",
            "main",
        )
        for name in names:
            with self.subTest(callable=name):
                value = getattr(cli_module, name)
                self.assertTrue(inspect.getdoc(value))

    def test_interactive_logger_acquisition_controls_are_optional(self) -> None:
        """Continue TTY setup and retain post-workspace hints without a logger."""

        for control_type in (KeyboardInterrupt, SystemExit):
            with self.subTest(control=control_type.__name__, outcome="success"):
                workspace = initialized_workspace(self)
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                backend = mock.Mock()
                controller = mock.Mock()
                controller.run_session_lobby.return_value = 0
                terminal = InteractiveTerminal(
                    lambda _prompt: "",
                    lambda _text: None,
                )
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_logger_failure_patch(control_type) as logger,
                    _fresh_empty_cli_context_patch() as load_context,
                    _fresh_terminal_builder_patch(terminal) as build_terminal,
                    _fresh_cli_value_patch('AgentBackend', backend) as backend_factory,
                    _fresh_cli_value_patch('InteractiveController', controller) as controller_factory,
                ):
                    exit_code = legacy_main(["chat"])

                self.assertEqual(exit_code, 0)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(stderr.getvalue(), "")
                logger.assert_called_once_with(
                    workspace,
                    defer_until_session=True,
                )
                load_context.assert_called_once_with(workspace)
                build_terminal.assert_called_once_with(input, stdin, stdout)
                backend_factory.assert_called_once()
                controller_factory.assert_called_once()
                controller.run_session_lobby.assert_called_once_with(
                    requested_session=None
                )
                backend.close.assert_not_called()

            with self.subTest(control=control_type.__name__, outcome="failure"):
                workspace = initialized_workspace(self)
                stdin = TtyStringIO(is_terminal=True)
                stdout = TtyStringIO(is_terminal=True)
                stderr = io.StringIO()
                failure = ConfigurationError("PRIVATE_POST_WORKSPACE_FAILURE")
                with (
                    mock.patch.object(sys, "stdin", stdin),
                    mock.patch.object(sys, "stdout", stdout),
                    mock.patch.object(sys, "stderr", stderr),
                    _resolved_workspace_patch(workspace),
                    _fresh_logger_failure_patch(control_type) as logger,
                    _fresh_cli_context_failure_patch(failure) as load_context,
                    mock.patch.object(cli_module, "AgentBackend") as backend,
                ):
                    exit_code = legacy_main(["chat"])

                self.assertEqual(exit_code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    stderr.getvalue(),
                    expected_interactive_error(
                        InteractiveErrorCode.CONFIGURATION_INVALID,
                        debug_log_available=True,
                    ),
                )
                self.assertNotIn(str(failure), stderr.getvalue())
                logger.assert_called_once_with(
                    workspace,
                    defer_until_session=True,
                )
                load_context.assert_called_once_with(workspace)
                backend.assert_not_called()

    def test_init_never_constructs_a_post_baseline_logger(self) -> None:
        """Initialization leaves no diagnostic residue after the baseline."""

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "workspace"
            stdout, stderr = _fresh_cli_output_streams()
            with (
                mock.patch.object(cli_module, "WorkspaceDebugLog") as logger,
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                exit_code = legacy_main(["init", str(root)])

            self.assertEqual(exit_code, 0)
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(
                stdout.getvalue(),
                json.dumps({"workspace": str(root.resolve())}, indent=2) + "\n",
            )
            logger.assert_not_called()
            self.assertFalse(root.joinpath("debug_logs/runtime.jsonl").exists())

    def test_ordinary_logger_acquisition_controls_preserve_output_and_hint(
        self,
    ) -> None:
        """Keep ordinary success and fixed later-failure output without a logger."""

        for control_type in (KeyboardInterrupt, SystemExit):
            with self.subTest(control=control_type.__name__, outcome="success"):
                workspace = initialized_workspace(self)
                stdout, stderr = _fresh_cli_output_streams()
                expected = {
                    "debates": [],
                    "overrides": {"agents": {}, "language": None},
                    "session_id": "logger_optional",
                }
                with (
                    _resolved_workspace_patch(workspace),
                    _fresh_logger_failure_patch(control_type) as logger,
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    exit_code = legacy_main(
                        [
                            "inspect",
                            "--workspace",
                            str(workspace.root),
                            "--session",
                            "logger_optional",
                        ]
                    )

                self.assertEqual(exit_code, 0)
                self.assertEqual(stderr.getvalue(), "")
                self.assertEqual(
                    stdout.getvalue(),
                    json.dumps(
                        expected,
                        ensure_ascii=False,
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                )
                logger.assert_called_once_with(
                    workspace,
                    defer_until_session=False,
                )

            with self.subTest(control=control_type.__name__, outcome="failure"):
                workspace = initialized_workspace(self)
                stdout, stderr = _fresh_cli_output_streams()
                failure = ConfigurationError("PRIVATE_POST_WORKSPACE_FAILURE")
                with (
                    _resolved_workspace_patch(workspace),
                    _fresh_logger_failure_patch(control_type) as logger,
                    _fresh_cli_context_failure_patch(failure) as load_context,
                    mock.patch.object(cli_module, "StoryRuntime") as runtime,
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    exit_code = legacy_main(
                        [
                            "inspect",
                            "--workspace",
                            str(workspace.root),
                            "--session",
                            "logger_optional",
                        ]
                    )

                self.assertEqual(exit_code, 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(
                    stderr.getvalue(),
                    "ConfigurationError: PRIVATE_POST_WORKSPACE_FAILURE\n"
                    "Debug log (if available, workspace-relative): "
                    "debug_logs/runtime.jsonl\n",
                )
                logger.assert_called_once_with(
                    workspace,
                    defer_until_session=False,
                )
                load_context.assert_called_once_with(workspace)
                runtime.assert_not_called()

    def test_diagnostic_failure_preserves_noninteractive_exit_and_output(
        self,
    ) -> None:
        workspace = initialized_workspace(self)
        stderr = io.StringIO()
        with (
            _resolved_workspace_patch(workspace),
            _cli_object_effect_patch(cli_module.WorkspaceDebugLog, "error", SystemExit("diagnostic failure")) as debug_error,
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = legacy_main(
                [
                    "directive",
                    "--workspace",
                    str(workspace.root),
                    "--session",
                    "cli_session",
                    "not a directive",
                ]
            )

        self.assertEqual(exit_code, 2)
        self.assertEqual(
            stderr.getvalue(),
            "DirectiveError: message is not an exact standalone directive\n"
            "Debug log (if available, workspace-relative): "
            "debug_logs/runtime.jsonl\n",
        )
        self.assertTrue(debug_error.called)

    def test_trace_failure_preserves_noninteractive_success_output_and_exit(
        self,
    ) -> None:
        """Keep a valid read-only command independent of its trace sink."""

        workspace = initialized_workspace(self)
        stdout, stderr = _fresh_cli_output_streams()
        with (
            _resolved_workspace_patch(workspace),
            _cli_object_effect_patch(WorkspaceDebugLog, "trace", SystemExit("diagnostic trace failure")) as trace,
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = legacy_main(
                [
                    "inspect",
                    "--workspace",
                    str(workspace.root),
                    "--session",
                    "trace_success",
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(
            json.loads(stdout.getvalue()),
            {
                "debates": [],
                "overrides": {"agents": {}, "language": None},
                "session_id": "trace_success",
            },
        )
        self.assertGreater(trace.call_count, 0)

    def test_noninteractive_success_records_fixed_cli_and_runtime_operations(
        self,
    ) -> None:
        """Persist the exact post-workspace CLI and inspection correlation flow."""

        workspace = initialized_workspace(self)
        stdout, stderr = _fresh_cli_output_streams()
        with (
            _resolved_workspace_patch(workspace),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = legacy_main(
                [
                    "inspect",
                    "--workspace",
                    str(workspace.root),
                    "--session",
                    "record_success",
                ]
            )

        self.assertEqual(exit_code, 0)
        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(json.loads(stdout.getvalue())["session_id"], "record_success")
        records = [
            json.loads(line)
            for line in workspace.path("debug_logs/runtime.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        projected = [
            (
                record["component"],
                record["operation"],
                record["phase"],
                record.get("outcome"),
                record.get("session_id"),
            )
            for record in records
        ]
        self.assertEqual(
            projected,
            [
                ("cli", "workspace_discovery", "succeeded", "ready", None),
                ("cli", "cli_command", "started", None, None),
                ("cli", "cli_context", "succeeded", "completed", None),
                (
                    "runtime",
                    "inspection",
                    "observed",
                    "completed",
                    "record_success",
                ),
                (
                    "cli",
                    "cli_command",
                    "succeeded",
                    "completed",
                    "record_success",
                ),
            ],
        )

    def _assert_writing_advice_catalog(self, root: Path, worktree: Path) -> None:
        from threading import Event
        from time import monotonic, sleep
        from story_writing_agents import initialize_writing_workspace
        from story_writing_agents import provider_catalog as catalog_module
        from story_writing_agents import writing_advice_catalog as advice_catalog
        from story_writing_agents import writing_advice_preferences, writing_desktop as desktop
        from story_writing_agents.agents import CHARACTER_CUSTODIAN, LEAD_ORCHESTRATOR
        from story_writing_agents.interactive_terminal import MenuTheme
        from story_writing_agents.writing_cli_settings import AdviceSettings
        from story_writing_agents.writing_cli_terminal import _WritingMenu
        from story_writing_agents.provider_catalog import (
            ProviderCatalog, ProviderCatalogDiscovery, ProviderCatalogState, ProviderEffort, ProviderModel,
        )

        # Isolate migration/CAS inputs from the graphical scenario below.
        from tempfile import TemporaryDirectory
        from story_writing_agents import writing_cli_settings as settings_module
        from story_writing_agents.writing_codex_path import LocalPathIdentity
        from story_writing_agents.writing_advice_catalog import catalog_executable_digest

        def await_snapshot(read_snapshot) -> ProviderCatalogDiscovery:
            deadline = monotonic() + 5
            while (snapshot := read_snapshot()) is None and monotonic() < deadline:
                sleep(0.001)
            self.assertIsNotNone(snapshot)
            return snapshot

        def request(lobby, action="advice-settings", /, *, ok=True, **data):
            body = json.dumps({"id": action, "action": action, "data": data}).encode()
            reply = lobby.receive(body)
            self.assertEqual((reply["id"], reply["ok"]), (action, ok), reply)
            return reply.get("result", reply.get("error"))

        with TemporaryDirectory() as temporary:
            isolated = Path(temporary) / "preferences"
            initialize_writing_workspace(isolated)
            legacy = isolated / ".git" / "story-advice-settings.json"
            current = isolated / ".git" / "story-advice-settings-v2.json"
            choices = {
                PLOT_ARCHITECT: {"provider": "codex", "providers": {
                    "codex": {"model": "saved-C", "effort": "xhigh", "effort_model": "saved-C"},
                    "antigravity": {"model": "saved-A", "effort": "low", "effort_model": "saved-A"},
                }},
                CHARACTER_CUSTODIAN: {"provider": "antigravity", "providers": {
                    "codex": {"model": "other-C", "effort": "high", "effort_model": "other-C"},
                    "antigravity": {"model": "other-A", "effort": "max", "effort_model": "other-A"},
                }},
            }
            tail = json.dumps({"version": 2, "agents": choices})[1:]
            current.write_text('{"timeout_seconds":137,' + tail)
            intact = AdviceSettings(None).for_workspace(isolated)
            self.assertEqual(intact.timeout_seconds, 137)
            from story_writing_agents.advisory_native_read import antigravity_capabilities as capabilities
            from story_writing_agents.advisory_provider import AdvisoryProviderAuthenticationRequired
            from story_writing_agents.writing_advice_availability import (
                AvailabilityEvidence, AvailabilitySource, AvailabilityState, decide_availability,
            )

            agy_binary = Path(temporary) / "agy-fixture"
            agy_binary.write_bytes(b"fixture AGY executable")
            agy_identity = LocalPathIdentity.capture(agy_binary, directory=False)
            self.assertIsNotNone(agy_identity)
            selected = ProviderModel("other-A", "Saved AGY", None, "max", (ProviderEffort("max", "Max"),))
            alternative = ProviderModel("new-A", "New AGY", None, None, ())
            observed = capabilities.AntigravityAcpConfiguration(
                ProviderCatalog("antigravity", (selected, alternative)), selected.identity, "a" * 64,
            )
            omitted = capabilities.AntigravityAcpConfiguration(
                ProviderCatalog("antigravity", (alternative,)), None, "b" * 64,
            )
            confirmed_bytes = current.read_bytes()
            with (
                mock.patch.object(advice_catalog, "find_story_codex", return_value=None),
                mock.patch.object(advice_catalog, "find_story_antigravity", return_value=agy_identity),
                mock.patch.object(settings_module, "find_story_antigravity", return_value=agy_identity),
                mock.patch.object(capabilities, "current_antigravity_authorization_generation",
                                  return_value=observed.authorization_generation) as generation,
                mock.patch.object(capabilities, "observe_antigravity_capabilities",
                                  side_effect=(observed, omitted, replace(omitted, unavailable_model=selected.identity),
                                               AdvisoryProviderAuthenticationRequired("Sign in"))) as observe,
                contextlib.closing(desktop._DesktopLobby(isolated, None)) as lobby,
            ):
                observe.assert_not_awaited()
                request(lobby)
                read_agy = lambda: lobby._catalog.antigravity_snapshot(lobby.root, selected.identity)
                self.assertTrue(await_snapshot(read_agy).ready)
                initial = request(lobby)
                row = next(item for item in initial["agents"] if item["agent"] == CHARACTER_CUSTODIAN)
                self.assertEqual((row["provider"], row["modelOverride"], row["effortOverride"]),
                                 ("antigravity", "other-A", "max"))
                self.assertEqual(set(initial["catalogsByAgent"]), {CHARACTER_CUSTODIAN})
                offered = initial["catalogsByAgent"][CHARACTER_CUSTODIAN]
                self.assertEqual((offered["state"], offered["availability"]), ("ready", "supported"))
                self.assertEqual([model["efforts"] for model in offered["models"]],
                                 [[{"identity": "max", "label": "Max"}], []])
                discovery = read_agy()
                scope = advice_catalog.current_antigravity_scope(discovery, agy_identity)
                self.assertIsNotNone(scope)
                profile = intact.profiles(isolated)[CHARACTER_CUSTODIAN]
                rejection = AvailabilityEvidence(scope, profile.model, profile.effort,
                                                 AvailabilityState.UNAVAILABLE, AvailabilitySource.PROVIDER_REJECTION)
                decision = decide_availability(profile, scope, (rejection,))
                self.assertTrue(decision.blocks(profile, agy_identity.path))
                recovered = intact.with_availability(scope, (rejection,)).for_catalog(discovery)
                self.assertIs(recovered.availability_for(
                    {CHARACTER_CUSTODIAN: profile}, current_scopes={"antigravity": scope},
                    executables={"antigravity": agy_identity.path},
                )[CHARACTER_CUSTODIAN].state, AvailabilityState.SUPPORTED)
                snapshot = lobby._catalog.antigravity_snapshot

                def revoke_after_discovery(*args, **kwargs):
                    discovered = snapshot(*args, **kwargs)
                    self.assertIs(discovered, discovery)
                    generation.return_value = omitted.authorization_generation
                    return discovered

                with mock.patch.object(lobby._catalog, "antigravity_snapshot", side_effect=revoke_after_discovery):
                    raced = request(lobby)
                self.assertEqual(raced["agents"], initial["agents"])
                raced_catalog = raced["catalogsByAgent"][CHARACTER_CUSTODIAN]
                self.assertEqual((raced_catalog["availability"], raced_catalog["models"], raced_catalog["effortModel"]),
                                 ("unknown", [], None))
                self.assertNotEqual(raced_catalog["state"], "ready")
                self.assertEqual(current.read_bytes(), confirmed_bytes)
                self.assertFalse(decision.blocks(profile, agy_identity.path))
                stale = request(lobby)
                self.assertEqual(stale["agents"], initial["agents"])
                stale_catalog = stale["catalogsByAgent"][CHARACTER_CUSTODIAN]
                self.assertEqual((stale_catalog["availability"], stale_catalog["models"]), ("unknown", []))
                observe.assert_awaited_once()
                request(lobby, recheck=True)
                self.assertTrue(await_snapshot(read_agy).ready)
                refreshed = request(lobby)
                self.assertEqual(refreshed["agents"], initial["agents"])
                refreshed_catalog = refreshed["catalogsByAgent"][CHARACTER_CUSTODIAN]
                self.assertEqual((refreshed_catalog["state"], refreshed_catalog["availability"]), ("ready", "unknown"))
                self.assertEqual([model["identity"] for model in refreshed_catalog["models"]], [alternative.identity])
                terminal = mock.Mock()
                terminal.choose.return_value = "back"
                menu = _WritingMenu(isolated, terminal, intact, preference=isolated / "theme",
                                    theme=MenuTheme.LIGHT, catalog=lobby._catalog)

                def terminal_choices(field):
                    menu._show_agent_values(CHARACTER_CUSTODIAN, field)
                    return {choice.identity: (choice.label, choice.enabled) for choice in terminal.choose.call_args.args[1]}

                self.assertEqual(terminal_choices("model")["value:other-A"], ("other-A (지원 여부 미확인)", False))
                revision = read_agy()
                request(lobby, recheck=True)
                self.assertIsNot(await_snapshot(read_agy), revision)
                denied = request(lobby)
                self.assertEqual(denied["agents"], initial["agents"])
                self.assertEqual(denied["catalogsByAgent"][CHARACTER_CUSTODIAN]["availability"], "unavailable")
                denied_choices = terminal_choices("model")
                self.assertEqual(denied_choices["value:other-A"], ("other-A (저장값)", False))
                self.assertEqual(denied_choices["unavailable"], ("현재 사용 불가 (기본값 선택)", False))
                self.assertEqual(denied_choices["default"], ("기본값", True))
                self.assertEqual(denied_choices["value:new-A"], ("New AGY", True))
                qualified_denial = read_agy()
                unqualified_model = replace(selected, default_effort=None, efforts=())
                later_offer = replace(qualified_denial, unavailable_model=None, effort_model=alternative.identity,
                                      catalog=ProviderCatalog("antigravity", (unqualified_model, alternative)))
                for snapshots in ((qualified_denial, later_offer), (later_offer, qualified_denial)):
                    _, decisions, _ = intact.execution_with_qualified_catalogs(isolated, snapshots)
                    self.assertIs(decisions[CHARACTER_CUSTODIAN].state, AvailabilityState.UNKNOWN)
                qualified_effort = replace(
                    qualified_denial, unavailable_model=None, effort_model=selected.identity,
                    effort_options_complete=True, catalog=later_offer.catalog,
                )
                with mock.patch.object(lobby._catalog, "antigravity_snapshot", return_value=qualified_effort):
                    effort_choices = terminal_choices("effort")
                    self.assertEqual(effort_choices["value:max"], ("max (저장값)", False))
                    self.assertEqual(effort_choices["default"], ("기본값", True))
                generation.return_value = None
                request(lobby, recheck=True)
                self.assertIs(await_snapshot(read_agy).state, ProviderCatalogState.AUTHENTICATION_REQUIRED)
                signed_out = request(lobby)
                self.assertEqual(signed_out["agents"], initial["agents"])
                self.assertEqual(signed_out["catalogsByAgent"][CHARACTER_CUSTODIAN]["state"], "authentication_required")
                self.assertEqual(terminal_choices("model")["unavailable"], ("AGY Google 로그인 필요", False))
                self.assertEqual([call.args for call in observe.await_args_list], [(agy_identity.path,)] * 4)
                self.assertEqual([call.kwargs["selected_model"] for call in observe.await_args_list], ["other-A"] * 4)
                self.assertTrue(all(0 < call.kwargs["timeout_seconds"] <= 10 for call in observe.await_args_list))
                self.assertEqual(current.read_bytes(), confirmed_bytes)

            from story_writing_agents import writing_advisory_host, writing_session

            switch_root = Path(temporary) / "provider-switch"
            initialize_writing_workspace(switch_root)
            preference = switch_root / ".git" / "story-advice-settings-v2.json"
            codex_choice = choices[PLOT_ARCHITECT]["providers"]["codex"]
            preference.write_text(json.dumps({"version": 2, "agents": {
                **choices, PLOT_ARCHITECT: {"provider": "codex", "providers": {"codex": codex_choice}},
            }}))
            codex_binary = Path(temporary) / "codex-fixture"
            codex_binary.write_bytes(b"fixture Codex executable")
            codex_identity = LocalPathIdentity.capture(codex_binary, directory=False)
            plot_model = ProviderModel("selected-A", "Selected AGY", None, "low", (ProviderEffort("low", "Low"),))
            compatible_agy = replace(plot_model, identity="compatible-A", label="Compatible AGY")
            partial_agy = replace(selected, identity="partial-A", label="Incomplete AGY options")
            unavailable_agy = replace(selected, identity="unavailable-A", label="Unavailable AGY options")
            stale_agy = replace(plot_model, identity="stale-A", label="Stale AGY authorization generation")
            agy_models = (selected, plot_model, compatible_agy, partial_agy, unavailable_agy, stale_agy)
            authorization = observed.authorization_generation
            observed_models = []

            async def observe_switch(executable, *, selected_model, timeout_seconds):
                self.assertEqual(executable, agy_identity.path)
                observed_models.append(selected_model)
                if selected_model == unavailable_agy.identity:
                    raise AdvisoryProviderAuthenticationRequired("Fixture target authorization unavailable")
                catalog = ProviderCatalog("antigravity", tuple(
                    model if model.identity == selected_model else replace(model, default_effort=None, efforts=())
                    for model in agy_models
                ))
                effort_model = selected_model if catalog.model_for(selected_model) else None
                return capabilities.AntigravityAcpConfiguration(
                    catalog, effort_model, omitted.authorization_generation if selected_model == stale_agy.identity else authorization,
                    effort_options_complete=effort_model is not None and selected_model not in (
                        compatible_agy.identity, partial_agy.identity,
                    ),
                )

            def choose_plot(lobby, field, value, *, ok=True):
                return request(lobby, "advice-setting", ok=ok, agent=PLOT_ARCHITECT, field=field, value=value)

            def stored_plot():
                return json.loads(preference.read_bytes())["agents"][PLOT_ARCHITECT]

            def check_plot(lobby, identity, provider, model, effort):
                rows = {item["agent"]: item for item in request(lobby)["agents"]}
                plot = rows.pop(PLOT_ARCHITECT)
                self.assertEqual(rows, other_roles)
                self.assertEqual((plot["provider"], plot["modelOverride"], plot["effortOverride"]),
                                 (provider, model, effort))
                bindings = lobby._session._commands._service._bindings
                self.assertEqual({agent: value for agent, value in bindings.items() if agent != PLOT_ARCHITECT},
                                 other_bindings)
                binding = bindings[PLOT_ARCHITECT]
                self.assertEqual((binding.executable, binding.provider, binding.model, binding.effort),
                                 (identity.path, provider, model, effort))

            with (
                mock.patch.object(advice_catalog, "find_story_codex", return_value=None),
                mock.patch.object(writing_session, "find_story_codex", return_value=codex_identity),
                mock.patch.object(advice_catalog, "find_story_antigravity", return_value=agy_identity),
                mock.patch.object(settings_module, "find_story_antigravity", return_value=agy_identity),
                mock.patch.object(writing_advisory_host, "find_story_antigravity", return_value=agy_identity),
                mock.patch.object(capabilities, "current_antigravity_authorization_generation", return_value=authorization),
                mock.patch.object(capabilities, "hold_antigravity_authorization_generation",
                                  side_effect=lambda _: contextlib.nullcontext()) as hold_generation,
                mock.patch.object(capabilities, "observe_antigravity_capabilities", side_effect=observe_switch),
            ):
                with contextlib.closing(desktop._DesktopLobby(switch_root, None)) as lobby:
                    request(lobby, "create-session", name="provider-switch")
                    other_roles = {item["agent"]: item for item in request(lobby)["agents"]
                                   if item["agent"] != PLOT_ARCHITECT}
                    other_bindings = {agent: value for agent, value in lobby._session._commands._service._bindings.items()
                                      if agent != PLOT_ARCHITECT}
                    self.assertEqual(other_roles[LEAD_ORCHESTRATOR]["provider"], "codex")
                    self.assertEqual(request(lobby, "advice-provider", agent=PLOT_ARCHITECT), {"provider": "codex"})
                    check_plot(lobby, codex_identity, "codex", "saved-C", "xhigh")
                    choose_plot(lobby, "provider", "antigravity")
                    self.assertEqual(request(lobby, "advice-provider", agent=PLOT_ARCHITECT),
                                     {"provider": "antigravity"})
                    self.assertEqual(request(lobby, "advice-provider", agent=LEAD_ORCHESTRATOR), {"provider": "codex"})
                    unqualified = await_snapshot(lambda: lobby._catalog.antigravity_snapshot(switch_root))
                    self.assertIsNone(unqualified.effort_model)
                    choose_plot(lobby, "model", plot_model.identity)
                    qualified = await_snapshot(lambda: lobby._catalog.antigravity_snapshot(switch_root, plot_model.identity))
                    self.assertEqual(qualified.effort_model, plot_model.identity)
                    choose_plot(lobby, "effort", "low")
                    check_plot(lobby, agy_identity, "antigravity", plot_model.identity, "low")
                    choose_plot(lobby, "provider", "codex")
                    check_plot(lobby, codex_identity, "codex", "saved-C", "xhigh")
                    choose_plot(lobby, "provider", "antigravity")
                    check_plot(lobby, agy_identity, "antigravity", plot_model.identity, "low")
                    self.assertEqual(hold_generation.call_args_list, [mock.call(authorization)] * 2)
                    self.assertIs(await_snapshot(lobby._catalog.snapshot).state, ProviderCatalogState.UNAVAILABLE)
                    request(lobby, "advice-setting", agent=CHARACTER_CUSTODIAN, field="effort", value=None)
                    other_roles[CHARACTER_CUSTODIAN].update(effort=None, effortOverride=None)
                    other_bindings[CHARACTER_CUSTODIAN] = replace(other_bindings[CHARACTER_CUSTODIAN], effort=None)
                    check_plot(lobby, agy_identity, "antigravity", plot_model.identity, "low")
                saved = preference.read_bytes()
                retained_agents = json.loads(saved)["agents"]
                retained = retained_agents.pop(PLOT_ARCHITECT)
                character_choice = choices[CHARACTER_CUSTODIAN]
                self.assertEqual(retained_agents, {CHARACTER_CUSTODIAN: {**character_choice, "providers": {
                    **character_choice["providers"],
                    "antigravity": {"model": selected.identity, "effort": None, "effort_model": None},
                }}})
                self.assertEqual(retained["providers"], {"codex": codex_choice, "antigravity": {
                    "model": plot_model.identity, "effort": "low", "effort_model": plot_model.identity,
                }})
                with contextlib.closing(desktop._DesktopLobby(switch_root, None)) as reopened:
                    request(reopened, "open-session", name="provider-switch")
                    self.assertIs(await_snapshot(reopened._catalog.snapshot).state, ProviderCatalogState.UNAVAILABLE)
                    check_plot(reopened, agy_identity, "antigravity", plot_model.identity, "low")
                    choose_plot(reopened, "provider", "codex")
                    check_plot(reopened, codex_identity, "codex", "saved-C", "xhigh")
                    choose_plot(reopened, "provider", "antigravity")
                    check_plot(reopened, agy_identity, "antigravity", plot_model.identity, "low")
                self.assertEqual(json.loads(preference.read_bytes()), json.loads(saved))

                compatible_codex = "compatible-C"
                listed_models = catalog_module._parse_codex_models(json.dumps({"models": [{
                    "slug": identity, "visibility": visibility, "display_name": identity,
                    "default_reasoning_level": "xhigh", "supported_reasoning_levels": [{"effort": "xhigh"}],
                } for identity, visibility in ((codex_choice["model"], "hidden"), (compatible_codex, "list"))]}).encode())
                codex_catalog = ProviderCatalogDiscovery("codex", ProviderCatalogState.READY,
                                                         ProviderCatalog("codex", listed_models))
                with (
                    mock.patch.object(advice_catalog, "find_story_codex", return_value=codex_identity),
                    mock.patch.object(settings_module, "find_story_codex", return_value=codex_identity),
                    mock.patch.object(advice_catalog.ProviderCatalogService, "discover", return_value=codex_catalog),
                ):
                    with contextlib.closing(desktop._DesktopLobby(switch_root, None)) as lobby:
                        request(lobby, "open-session", name="provider-switch")
                        await_snapshot(lobby._catalog.snapshot)
                        choose_plot(lobby, "provider", None)
                        check_plot(lobby, codex_identity, "codex", "saved-C", "xhigh")
                        self.assertIsNone(stored_plot().get("provider"))
                        self.assertEqual(stored_plot()["providers"], retained["providers"])
                        hidden_selection = preference.read_bytes()
                        projection = request(lobby, "advice-settings", recheck=True)
                        self.assertEqual(projection["catalogState"], "ready")
                        self.assertEqual([row["identity"] for row in projection["models"]], [compatible_codex])
                        availability = lobby._advice.availability(switch_root)[PLOT_ARCHITECT]
                        self.assertIs(availability.state, AvailabilityState.UNKNOWN)
                        self.assertFalse(availability.blocks(availability.profile, codex_identity.path))
                        choose_plot(lobby, "model", codex_choice["model"])
                        self.assertEqual(preference.read_bytes(), hidden_selection)
                        choose_plot(lobby, "model", compatible_codex)
                        check_plot(lobby, codex_identity, "codex", compatible_codex, "xhigh")
                        compatible = {**codex_choice, "model": compatible_codex, "effort_model": compatible_codex}
                        self.assertEqual(stored_plot()["providers"], {**retained["providers"], "codex": compatible})
                        choose_plot(lobby, "model", None)
                        check_plot(lobby, codex_identity, "codex", None, None)
                        self.assertEqual(stored_plot()["providers"], {
                            **retained["providers"], "codex": {**compatible, "model": None},
                        })
                        choose_plot(lobby, "model", compatible_codex)
                        check_plot(lobby, codex_identity, "codex", compatible_codex, "xhigh")

                        choose_plot(lobby, "provider", "antigravity")
                        await_snapshot(lambda: lobby._catalog.antigravity_snapshot(switch_root, plot_model.identity))
                        accepted = preference.read_bytes()
                        self.assertIn("AGY 모델 목록", choose_plot(lobby, "model", "unlisted-A", ok=False))
                        self.assertIn("추론 수준", choose_plot(lobby, "effort", "high", ok=False))
                        self.assertEqual(preference.read_bytes(), accepted)
                        check_plot(lobby, agy_identity, "antigravity", plot_model.identity, "low")

                        prior_binding = lobby._session._commands._service._bindings[PLOT_ARCHITECT]
                        for unqualified_target in (partial_agy, unavailable_agy, stale_agy):
                            observed_start = len(observed_models)
                            error = choose_plot(lobby, "model", unqualified_target.identity, ok=False)
                            self.assertIn("이전 설정을 유지했습니다", error)
                            self.assertIn(unqualified_target.identity, observed_models[observed_start:])
                            self.assertEqual(preference.read_bytes(), accepted)
                            self.assertIs(lobby._session._commands._service._bindings[PLOT_ARCHITECT], prior_binding)
                            check_plot(lobby, agy_identity, "antigravity", plot_model.identity, "low")

                        observed_start = len(observed_models)
                        choose_plot(lobby, "model", compatible_agy.identity)
                        self.assertIn(compatible_agy.identity, observed_models[observed_start:])
                        check_plot(lobby, agy_identity, "antigravity", compatible_agy.identity, "low")
                        self.assertEqual(stored_plot()["providers"], {
                            "codex": compatible,
                            "antigravity": {"model": compatible_agy.identity, "effort": "low", "effort_model": compatible_agy.identity},
                        })
                        choose_plot(lobby, "model", None)
                        check_plot(lobby, agy_identity, "antigravity", None, None)
                        self.assertEqual(stored_plot()["providers"], {
                            "codex": compatible,
                            "antigravity": {"model": None, "effort": "low", "effort_model": compatible_agy.identity},
                        })
                        reopened = AdviceSettings(None).for_workspace(switch_root)
                        decision = reopened.availability(switch_root)[PLOT_ARCHITECT]
                        self.assertEqual((decision.profile.model, decision.profile.effort), (None, None))
                        self.assertEqual(decision.saved_default_effort_model, compatible_agy.identity)
                        self.assertFalse(decision.exact_choice_safe)
                        await_snapshot(lambda: lobby._catalog.antigravity_snapshot(switch_root))
                        choose_plot(lobby, "model", compatible_agy.identity)
                        check_plot(lobby, agy_identity, "antigravity", compatible_agy.identity, "low")
                        observed_start = len(observed_models)
                        choose_plot(lobby, "model", selected.identity)
                        self.assertIn(selected.identity, observed_models[observed_start:])
                        check_plot(lobby, agy_identity, "antigravity", selected.identity, None)
                        self.assertEqual(stored_plot()["providers"], {
                            "codex": compatible,
                            "antigravity": {"model": selected.identity, "effort": None, "effort_model": None},
                        })
                        await_snapshot(lambda: lobby._catalog.antigravity_snapshot(switch_root, selected.identity))
                        choose_plot(lobby, "effort", "max")
                        check_plot(lobby, agy_identity, "antigravity", selected.identity, "max")
                        choose_plot(lobby, "effort", None)
                        choose_plot(lobby, "provider", "codex")
                        check_plot(lobby, codex_identity, "codex", compatible_codex, "xhigh")
                        choose_plot(lobby, "provider", "antigravity")
                        check_plot(lobby, agy_identity, "antigravity", selected.identity, None)
                        choose_plot(lobby, "model", None)
                        self.assertEqual(stored_plot()["providers"], {"codex": compatible})
                        accepted = preference.read_bytes()
                        original = request(lobby)["agents"]
                        binding = lobby._session._commands._service._bindings[PLOT_ARCHITECT]
                        with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=OSError("Fixture save unavailable")):
                            error = choose_plot(lobby, "provider", "codex", ok=False)
                        self.assertIn("이전 설정을 유지했습니다", error)
                        self.assertEqual(preference.read_bytes(), accepted)
                        self.assertEqual(request(lobby)["agents"], original)
                        self.assertEqual(lobby._session._commands._service._bindings[PLOT_ARCHITECT], binding)
                    with contextlib.closing(desktop._DesktopLobby(switch_root, None)) as lobby:
                        request(lobby, "open-session", name="provider-switch")
                        self.assertEqual(request(lobby)["agents"], original)
                        self.assertEqual(lobby._session._commands._service._bindings[PLOT_ARCHITECT], binding)
                        self.assertEqual(preference.read_bytes(), accepted)
                    with (
                        contextlib.closing(desktop._DesktopLobby(switch_root, None)) as winner,
                        contextlib.closing(desktop._DesktopLobby(switch_root, None)) as stale,
                    ):
                        request(winner, "open-session", name="provider-switch")
                        request(stale, "create-session", name="provider-rival")
                        self.assertEqual(winner._advice._revision, stale._advice._revision)
                        self.assertEqual(request(stale)["agents"], original)
                        await_snapshot(stale._catalog.snapshot)
                        default_model = winner._session._profiles[PLOT_ARCHITECT].model
                        await_snapshot(lambda: winner._catalog.antigravity_snapshot(switch_root, default_model))
                        choose_plot(winner, "model", plot_model.identity)
                        winning_bytes = preference.read_bytes()
                        self.assertNotEqual(winning_bytes, accepted)
                        self.assertEqual(stored_plot()["providers"]["antigravity"]["model"], plot_model.identity)
                        error = request(stale, "advice-setting", ok=False, agent=LEAD_ORCHESTRATOR,
                                        field="model", value=compatible_codex)
                        self.assertIn("이전 설정을 유지했습니다", error)
                        self.assertEqual(preference.read_bytes(), winning_bytes)
                        self.assertEqual(stored_plot()["providers"]["codex"], compatible)
                        self.assertEqual(request(stale)["agents"], original)
                        self.assertEqual(request(stale, recheck=True)["agents"], request(winner)["agents"])

            self._assert_catalog_yields_to_review(Path(temporary), agy_identity, request)

            for numeric_token in ("1e1000", "9" * 5000):
                raw = ('{"timeout_seconds":' + numeric_token + ',' + tail).encode()
                current.write_bytes(raw)
                recovered = AdviceSettings(None).for_workspace(isolated)
                self.assertEqual(recovered.timeout_seconds, 60)
                self.assertEqual(recovered._agents, intact._agents)
                self.assertEqual(recovered._options(PLOT_ARCHITECT).provider, "codex")
                self.assertEqual(recovered._options(CHARACTER_CUSTODIAN).provider, "antigravity")
                self.assertTrue(writing_advice_preferences.load_preferences_snapshot(isolated).writable)
                self.assertEqual(current.read_bytes(), raw)
            current.unlink()
            # Ambiguous/non-JSON numeric fields permit read-only salvage, never
            # silently publishing v2 over the damaged original.
            legacy_choices = {agent: {"provider": "codex", **row["providers"]["codex"]}
                              for agent, row in choices.items()}
            for version, selected_file, rows in ((1, legacy, legacy_choices), (2, current, choices)):
                selected_file.write_text(json.dumps({"version": version, "agents": rows, "timeout_seconds": 137}))
                expected = AdviceSettings(None).for_workspace(isolated)
                for token in ("NaN", "Infinity", "-Infinity", '137,"timeout_seconds":173'):
                    raw = ('{"version":' + str(version) + ',"timeout_seconds":' + token
                           + ',"agents":' + json.dumps(rows) + '}').encode()
                    selected_file.write_bytes(raw)
                    snapshot = writing_advice_preferences.load_preferences_snapshot(isolated)
                    self.assertFalse(snapshot.writable)
                    self.assertEqual(snapshot.legacy, version == 1)
                    recovered = AdviceSettings(None).for_workspace(isolated)
                    self.assertEqual(recovered._agents, expected._agents)
                    self.assertEqual(recovered.timeout_seconds, 60)
                    with self.assertRaises(OSError):
                        recovered.update_timeout("173").save(isolated)
                    self.assertEqual(selected_file.read_bytes(), raw)
                    if version == 1:
                        self.assertFalse(current.exists())
                for provider in (("codex",) if version == 1 else ("codex", "antigravity")):
                    for field in ("model", "effort", "effort_model"):
                        for token, protected in (("1e1000", False), ("9" * 5000, False),
                                                 ("NaN", True), ("Infinity", True), ("-Infinity", True)):
                            damaged_rows = json.loads(json.dumps(rows))
                            target = (damaged_rows[PLOT_ARCHITECT] if version == 1 else
                                      damaged_rows[PLOT_ARCHITECT]["providers"][provider])
                            target[field] = "RAW-NUMERIC-PLACEHOLDER"
                            raw = json.dumps({"version": version, "agents": damaged_rows, "timeout_seconds": 137})
                            raw = raw.replace('"RAW-NUMERIC-PLACEHOLDER"', token).encode()
                            selected_file.write_bytes(raw)
                            snapshot = writing_advice_preferences.load_preferences_snapshot(isolated)
                            public = writing_advice_preferences.load_preferences(isolated)
                            self.assertEqual(json.loads(json.dumps(snapshot.value, allow_nan=False)), snapshot.value)
                            self.assertEqual(json.loads(json.dumps(public, allow_nan=False)), public)
                            recovered = AdviceSettings(None).for_workspace(isolated)
                            choice = recovered._options(PLOT_ARCHITECT).for_provider(provider)
                            self.assertIsNone(choice.effort)
                            self.assertIsNone(choice.effort_model)
                            if field == "model":
                                self.assertIsNone(choice.model)
                            else:
                                self.assertEqual(choice.model, expected._options(PLOT_ARCHITECT).for_provider(provider).model)
                            self.assertEqual(recovered._options(CHARACTER_CUSTODIAN), expected._options(CHARACTER_CUSTODIAN))
                            if version == 2:
                                other = "antigravity" if provider == "codex" else "codex"
                                self.assertEqual(recovered._options(PLOT_ARCHITECT).for_provider(other),
                                                 expected._options(PLOT_ARCHITECT).for_provider(other))
                            if protected:
                                with self.assertRaises(OSError):
                                    writing_advice_preferences.save_preferences(isolated, public, revision=snapshot.revision)
                                self.assertFalse(snapshot.writable)
                                with self.assertRaises(OSError):
                                    recovered.save(isolated)
                                if version == 1:
                                    self.assertFalse(current.exists())
                            self.assertEqual(selected_file.read_bytes(), raw)
                selected_file.unlink()
            # Two invalid locations must receive independent JSON-compatible
            # arrays, and the raw read API must obey the same save/CAS contract.
            for numeric_token, protected in (("1e1000", False), ("NaN", True)):
                raw = ('{"version":2,"timeout_seconds":' + numeric_token
                       + ',"agents":' + json.dumps(choices).replace('"effort": "xhigh"',
                           '"effort":' + numeric_token, 1) + '}').encode()
                current.write_bytes(raw)
                snapshot = writing_advice_preferences.load_preferences_snapshot(isolated)
                timeout_invalid = snapshot.value["timeout_seconds"]
                effort_invalid = snapshot.value["agents"][PLOT_ARCHITECT]["providers"]["codex"]["effort"]
                self.assertEqual((timeout_invalid, effort_invalid), ([], []))
                self.assertIsNot(timeout_invalid, effort_invalid)
                timeout_invalid.append("mutation is local")
                self.assertEqual(effort_invalid, [])
                public = writing_advice_preferences.load_preferences(isolated)
                self.assertEqual(public["timeout_seconds"], [])
                self.assertEqual(json.loads(json.dumps(public, allow_nan=False)), public)
                if protected:
                    self.assertFalse(snapshot.writable)
                    with self.assertRaises(OSError):
                        writing_advice_preferences.save_preferences(isolated, public, revision=snapshot.revision)
                    self.assertEqual(current.read_bytes(), raw)
                else:
                    self.assertTrue(snapshot.writable)
                    revision = writing_advice_preferences.save_preferences(isolated, public, revision=snapshot.revision)
                    self.assertEqual(writing_advice_preferences.load_preferences_snapshot(isolated).revision, revision)
                    self.assertEqual(writing_advice_preferences.load_preferences(isolated), public)
                    with self.assertRaises(OSError):
                        writing_advice_preferences.save_preferences(isolated, public, revision=snapshot.revision)
            current.unlink()
            nested = json.dumps({"version": 2, "agents": choices, "timeout_seconds": 137})
            raw = nested.replace('"model": "saved-C"', '"model":"saved-C","model":"ambiguous-C"', 1).encode()
            current.write_bytes(raw)
            recovered = AdviceSettings(None).for_workspace(isolated)
            self.assertEqual(recovered._options(PLOT_ARCHITECT).antigravity, intact._options(PLOT_ARCHITECT).antigravity)
            self.assertEqual(recovered._options(CHARACTER_CUSTODIAN), intact._options(CHARACTER_CUSTODIAN))
            self.assertFalse(writing_advice_preferences.load_preferences_snapshot(isolated).writable)
            with self.assertRaises(OSError):
                recovered.save(isolated)
            self.assertEqual(current.read_bytes(), raw)
            for raw in (b'{"version":2,"version":2,"agents":{}}',
                        ('{"version":2,"agents":' + json.dumps(choices) + ',"agents":{}}').encode()):
                current.write_bytes(raw)
                recovered = AdviceSettings(None).for_workspace(isolated)
                self.assertEqual(recovered._agents, ())
                self.assertFalse(writing_advice_preferences.load_preferences_snapshot(isolated).writable)
                with self.assertRaises(OSError):
                    recovered.save(isolated)
                self.assertEqual(current.read_bytes(), raw)
            current.unlink()
            legacy_bytes = json.dumps({"version": 1, "timeout_seconds": 137, "agents": {
                PLOT_ARCHITECT: {"provider": "codex", "model": "safe-unlisted", "effort": "xhigh", "effort_model": "safe-unlisted"},
                CHARACTER_CUSTODIAN: {"provider": "codex", "model": None, "effort": "max", "effort_model": "default-fixture"},
            }}).encode()
            legacy.write_bytes(legacy_bytes)
            restored = AdviceSettings(None).for_workspace(isolated)
            self.assertEqual(restored._options(PLOT_ARCHITECT).codex.model, "safe-unlisted")
            self.assertEqual(restored._options(PLOT_ARCHITECT).codex.effort, "xhigh")
            self.assertEqual(restored._options(CHARACTER_CUSTODIAN).codex.effort, "max")
            config_path = isolated / "config" / "agent_configs.json"
            config = json.loads(config_path.read_text())
            config[CHARACTER_CUSTODIAN]["codex_model"] = "default-fixture"
            config_path.write_text(json.dumps(config))
            admitted_profiles = restored.profiles(isolated)
            admitted_availability = restored.availability_for(admitted_profiles)
            self.assertTrue(admitted_availability[CHARACTER_CUSTODIAN].exact_choice_safe)
            self.assertIsNone(restored.execution_after_catalog(isolated, lambda: None))
            config[CHARACTER_CUSTODIAN]["codex_model"] = "changed-default"
            config_path.write_text(json.dumps(config))
            failed_lookup = ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED)
            refreshed_profiles, refreshed_availability = restored.execution_after_catalog(isolated, lambda: failed_lookup)
            self.assertFalse(refreshed_availability[CHARACTER_CUSTODIAN].exact_choice_safe)
            self.assertEqual(admitted_profiles[CHARACTER_CUSTODIAN].model, "default-fixture")
            self.assertTrue(admitted_availability[CHARACTER_CUSTODIAN].exact_choice_safe)

            first = restored.save(isolated)
            self.assertEqual(legacy.read_bytes(), legacy_bytes)
            self.assertEqual(current.stat().st_mode & 0o777, 0o600)
            accepted = current.read_bytes()
            with self.assertRaises(OSError):
                restored.update_timeout("173").save(isolated)
            self.assertEqual(current.read_bytes(), accepted)
            with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=OSError("atomic failure")):
                with self.assertRaises(OSError):
                    first.update_timeout("173").save(isolated)
            self.assertEqual(current.read_bytes(), accepted)
            self.assertFalse(list(current.parent.glob(".story-advice-settings-v2.json-*")))
            executable = Path(temporary) / "provider"
            executable.write_bytes(b"fixture identity")
            identity = LocalPathIdentity.capture(executable, directory=False)
            discovery = ProviderCatalogDiscovery("codex", ProviderCatalogState.READY, ProviderCatalog("codex", (
                ProviderModel("verified-model", "Verified", None, "low", (ProviderEffort("low", "Low"),)),
                ProviderModel("unselected-model", "Unselected", None, "low", (ProviderEffort("low", "Low"),)),
            )), executable_identity=(identity.path, identity.device, identity.inode),
                    executable_digest=catalog_executable_digest(identity))
            with mock.patch.object(settings_module, "_selected_executable", return_value=identity):
                selected = first.update_agent(isolated, PLOT_ARCHITECT, "model", "verified-model", discovery)
                self.assertEqual(selected._options(PLOT_ARCHITECT).codex.model, "verified-model")
                with self.assertRaises(ValueError):
                    first.update_agent(isolated, PLOT_ARCHITECT, "effort", "unverified", discovery)
                from story_writing_agents.writing_advice_selection import AgentSelection, ProviderSelection
                launch = AdviceSettings("codex-launch", launch_antigravity_model="agy-launch", _agents=(
                    AgentSelection(PLOT_ARCHITECT, "codex", ProviderSelection("confirmed-codex")),
                    AgentSelection(CHARACTER_CUSTODIAN, "antigravity"),
                ))
                launch_profiles = launch.profiles(isolated)
                self.assertEqual((launch_profiles[PLOT_ARCHITECT].provider, launch_profiles[PLOT_ARCHITECT].model),
                                 ("codex", "confirmed-codex"))
                self.assertEqual((launch_profiles[CHARACTER_CUSTODIAN].provider, launch_profiles[CHARACTER_CUSTODIAN].model),
                                 ("antigravity", "agy-launch"))
                self.assertEqual(current.read_bytes(), accepted)
                from story_writing_agents.writing_advice_availability import (
                    AvailabilityDecision, AvailabilityState, ProviderObservationScope,
                )
                from story_writing_agents.writing_advice import (
                    AdviceProviderBinding, AdviceSelectionUnavailable, AdviceSourceFailure, WritingAdviceService,
                )
                scope = ProviderObservationScope("codex", identity.path, identity.device, identity.inode, "controlled-generation")
                profile = selected.profiles(isolated)[PLOT_ARCHITECT]
                for decision in (AvailabilityDecision(profile, None, AvailabilityState.UNKNOWN, exact_choice_safe=False),
                                 AvailabilityDecision(profile, scope, AvailabilityState.UNAVAILABLE)):
                    repository = mock.Mock()
                    service = WritingAdviceService(repository, bindings={PLOT_ARCHITECT: AdviceProviderBinding(
                        "codex", identity.path, profile.model, effort=profile.effort)}, availability={PLOT_ARCHITECT: decision})
                    with self.assertRaises(AdviceSelectionUnavailable) as blocked:
                        service._binding(PLOT_ARCHITECT)
                    self.assertNotIsInstance(blocked.exception, AdviceSourceFailure)
                    self.assertEqual(repository.mock_calls, [])
                from dataclasses import replace as replace_profile
                from story_writing_agents.writing_session import _matching_availability
                from story_writing_agents.provider_adapter import ExecutionValueSource
                for source in ExecutionValueSource:
                    relabelled = replace_profile(profile, model_source=source, effort_source=source)
                    for original in (AvailabilityDecision(profile, None, AvailabilityState.UNKNOWN, exact_choice_safe=False),
                                     AvailabilityDecision(profile, scope, AvailabilityState.UNAVAILABLE)):
                        rebound = _matching_availability({PLOT_ARCHITECT: relabelled}, {PLOT_ARCHITECT: original})
                        self.assertIn(PLOT_ARCHITECT, rebound)
                        self.assertTrue(rebound[PLOT_ARCHITECT].blocks(relabelled, identity.path))
                self.assertTrue(decision.blocks(profile, identity.path))
                self.assertFalse(decision.blocks(profile, identity.path.with_name("different-provider")))
                before_change = executable.stat()
                executable.write_bytes(b"changed contents, same inode")
                self.assertEqual(executable.stat().st_ino, before_change.st_ino)
                self.assertIs(selected.update_agent(isolated, PLOT_ARCHITECT, "model", "verified-model", discovery), selected)
                with self.assertRaises(ValueError):
                    selected.update_agent(isolated, PLOT_ARCHITECT, "model", "unselected-model", discovery)
                self.assertEqual(selected._options(PLOT_ARCHITECT).codex.model, "verified-model")
                from threading import Event as CancelEvent
                cancelled_digest = CancelEvent()
                cancelled_digest.set()
                self.assertIsNone(advice_catalog.catalog_executable_digest(identity, cancel=cancelled_digest))
                with mock.patch.object(advice_catalog, "monotonic", side_effect=(0.0, 6.0)):
                    self.assertIsNone(advice_catalog.catalog_executable_digest(identity))
                with mock.patch.object(advice_catalog.os, "open", side_effect=OSError("digest unavailable")):
                    self.assertIsNone(advice_catalog.catalog_executable_digest(identity))
                startup = object.__new__(advice_catalog.WritingAdviceCatalog)
                startup._cancel = CancelEvent()
                def changed_during_lookup(_provider):
                    executable.write_bytes(b"modified while catalog lookup was pending")
                    return discovery
                with mock.patch.object(advice_catalog, "find_story_codex", return_value=identity), mock.patch.object(
                    advice_catalog.ProviderCatalogService, "discover", side_effect=changed_during_lookup,
                ):
                    uncertain_catalog = startup._discover(isolated)
                self.assertIs(uncertain_catalog.state, ProviderCatalogState.UNAVAILABLE)
                self.assertIsNone(uncertain_catalog.executable_identity)
                self.assertIsNone(uncertain_catalog.executable_digest)
                replacement = executable.with_name("replacement")
                replacement.write_bytes(b"different inode")
                replacement.replace(executable)
                self.assertIs(selected.update_agent(isolated, PLOT_ARCHITECT, "model", "verified-model", discovery), selected)
                with self.assertRaises(ValueError):
                    selected.update_agent(isolated, PLOT_ARCHITECT, "model", "unselected-model", discovery)
                self.assertEqual(selected._options(PLOT_ARCHITECT).codex.model, "verified-model")
            from contextlib import contextmanager
            real_git_directory = writing_advice_preferences._git_directory

            @contextmanager
            def committed_close_failure(directory):
                with real_git_directory(directory) as descriptor:
                    yield descriptor
                raise OSError("fixture post-commit close failure")

            with mock.patch.object(writing_advice_preferences, "_git_directory", committed_close_failure):
                with self.assertLogs(writing_advice_preferences.__name__, level="WARNING") as diagnostics:
                    committed = first.update_timeout("173").save(isolated)
            self.assertEqual(committed.timeout_seconds, 173)
            self.assertEqual(AdviceSettings(None).for_workspace(isolated).timeout_seconds, 173)
            self.assertNotEqual(current.read_bytes(), accepted)
            self.assertEqual(legacy.read_bytes(), legacy_bytes)
            self.assertTrue(any("committed" in message for message in diagnostics.output))
            real_replace = writing_advice_preferences.os.replace
            def replaced_then_failed(*args, **kwargs):
                real_replace(*args, **kwargs)
                raise OSError("ambiguous replacement acknowledgement")
            with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=replaced_then_failed):
                reconciled = committed.update_timeout("174").save(isolated)
            self.assertEqual(AdviceSettings(None).for_workspace(isolated).timeout_seconds, 174)
            self.assertEqual(reconciled.timeout_seconds, 174)
            real_snapshot = writing_advice_preferences._snapshot
            snapshots = []
            def unreadable_after_replace(directory):
                snapshots.append(True)
                if len(snapshots) > 1:
                    raise OSError("post-replace reread unavailable")
                return real_snapshot(directory)
            with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=replaced_then_failed), mock.patch.object(
                writing_advice_preferences, "_snapshot", side_effect=unreadable_after_replace,
            ):
                with self.assertRaisesRegex(OSError, "저장 여부를 확인할 수 없습니다"):
                    reconciled.update_timeout("175").save(isolated)
            self.assertEqual(AdviceSettings(None).for_workspace(isolated).timeout_seconds, 175)

            from story_writing_agents.writing_cli_settings import AdviceSettingsUpdate
            from story_writing_agents.writing_advice_preferences import PreferenceCommitState
            import asyncio
            for after_replace, error_type in ((False, OSError), (True, OSError),
                                               (False, KeyboardInterrupt), (True, KeyboardInterrupt),
                                               (True, InterruptedError), (True, asyncio.CancelledError)):
                previous = AdviceSettings(None).for_workspace(isolated)
                before_bytes = current.read_bytes()
                update = AdviceSettingsUpdate.begin(isolated, previous, previous.update_timeout("181"))
                def interrupted_replace(*args, **kwargs):
                    if after_replace:
                        real_replace(*args, **kwargs)
                    raise error_type("fixture replacement interruption")
                with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=interrupted_replace):
                    if after_replace and error_type is OSError:
                        saved = update.save()
                        self.assertEqual(saved.timeout_seconds, 181)
                    else:
                        with self.assertRaises(error_type):
                            update.save()
                expected_state = PreferenceCommitState.COMMITTED if after_replace else PreferenceCommitState.PREVIOUS
                self.assertIs(update.ticket.observation[0], expected_state)
                confirmed = update.reconcile()
                self.assertIsNotNone(confirmed)
                self.assertEqual(confirmed.timeout_seconds, 181 if after_replace else previous.timeout_seconds)
                self.assertEqual(confirmed._agents, previous._agents)
                if not after_replace:
                    self.assertEqual(current.read_bytes(), before_bytes)
                self.assertEqual(legacy.read_bytes(), legacy_bytes)
                update.ticket.settle()
                self.assertFalse(update.ticket.pending)
                # Ensure the next case has a genuinely different candidate revision.
                baseline = AdviceSettings(None).for_workspace(isolated)
                baseline.update_timeout("180").save(isolated)
            previous = AdviceSettings(None).for_workspace(isolated)
            uncertain_update = AdviceSettingsUpdate.begin(isolated, previous, previous.update_timeout("182"))
            snapshots.clear()
            with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=replaced_then_failed), mock.patch.object(
                writing_advice_preferences, "_snapshot", side_effect=unreadable_after_replace,
            ):
                with self.assertRaises(OSError):
                    uncertain_update.save()
            self.assertTrue(uncertain_update.ticket.pending)
            current_snapshot = AdviceSettings(None).for_workspace(isolated)
            current_snapshot.update_timeout("183").save(isolated)
            third_bytes = current.read_bytes()
            self.assertIsNone(uncertain_update.reconcile())
            self.assertEqual(current.read_bytes(), third_bytes)
            accepted_current = uncertain_update.reconcile(accept_current=True)
            self.assertIsNotNone(accepted_current)
            self.assertEqual(accepted_current.timeout_seconds, 183)
            self.assertEqual(accepted_current._agents, previous._agents)
            self.assertEqual(current.read_bytes(), third_bytes)
            uncertain_update.ticket.settle()

            def assert_terminal_snapshot(actual, expected):
                for field in ("_agents", "_revision", "timeout_seconds", "launch_model", "model_override",
                              "language_override", "launch_antigravity_model"):
                    self.assertEqual(getattr(actual, field), getattr(expected, field), field)

            from story_writing_agents.writing_cli_terminal import _WritingMenu
            for interface, conflicting in (("desktop", False), ("terminal", False),
                                           ("desktop", True), ("terminal", True)):
                before_ui = AdviceSettings(None).for_workspace(isolated)
                pending_ui = AdviceSettingsUpdate.begin(isolated, before_ui, before_ui.update_timeout("184"))
                if conflicting:
                    # Two genuine snapshots of R0: the winner publishes R1,
                    # then the losing UI attempts its stale write.
                    winner = AdviceSettings(None).for_workspace(isolated)
                    winner.update_timeout("185").save(isolated)
                    with self.assertRaises(OSError):
                        pending_ui.save()
                else:
                    write_owner = object()
                    pending_ui.ticket.begin_write(write_owner)
                    self.assertIsNone(pending_ui.reconcile(accept_current=True))
                    pending_ui.ticket.before_replace(before_ui._revision, "a" * 64)
                    pending_ui.ticket.finish_write(write_owner, failed=True)
                    before_ui.update_timeout("185").save(isolated)
                third_revision_bytes = current.read_bytes()
                if interface == "desktop":
                    with mock.patch.object(advice_catalog, "find_story_codex", return_value=None), contextlib.closing(
                        desktop._DesktopLobby(isolated, None)
                    ) as lobby:
                        lobby._advice = before_ui
                        lobby._settings_updates[isolated] = pending_ui
                        reply = lobby.receive(json.dumps({"id": "automatic", "action": "advice-settings", "data": {}}).encode())
                        self.assertIs(reply["ok"], conflicting, reply)
                        assert_terminal_snapshot(lobby._advice, before_ui)
                        self.assertIs(pending_ui.ticket.pending, not conflicting)
                        if conflicting:
                            self.assertEqual(reply["result"]["timeoutSeconds"], before_ui.timeout_seconds)
                        reply = lobby.receive(json.dumps({"id": "explicit", "action": "advice-settings", "data": {"recheck": True}}).encode())
                        self.assertTrue(reply["ok"], reply)
                        self.assertEqual(reply["result"]["timeoutSeconds"], 185)
                else:
                    menu = _WritingMenu(isolated, mock.Mock(), before_ui, preference=isolated.parent / "appearance",
                        theme=mock.Mock(), catalog=mock.Mock(), settings_updates={isolated: pending_ui})
                    assert_terminal_snapshot(menu.settings, before_ui)
                    self.assertIs(pending_ui.ticket.pending, not conflicting)
                    self.assertIs(menu._reconcile_settings(), conflicting)
                    assert_terminal_snapshot(menu.settings, before_ui)
                    self.assertIs(pending_ui.ticket.pending, not conflicting)
                    self.assertTrue(menu._reconcile_settings(accept_current=True))
                    self.assertTrue(menu._refresh_settings())
                    self.assertEqual(menu.settings.timeout_seconds, 185)
                self.assertFalse(pending_ui.ticket.pending)
                self.assertEqual(current.read_bytes(), third_revision_bytes)
                self.assertEqual(legacy.read_bytes(), legacy_bytes)
                # Restore a different previous revision for the next UI instance.
                AdviceSettings(None).for_workspace(isolated).update_timeout("183").save(isolated)

            confirmed_bytes = current.read_bytes()
            def damage_saved_selection(kind):
                if kind in ("deleted", "legacy-ambiguous"):
                    current.unlink()
                elif kind == "malformed":
                    current.write_bytes(b'{"version":2,"agents":')
                else:
                    current.write_bytes(b'{"version":999,"agents":{}}')
                if kind == "legacy-ambiguous":
                    legacy.write_bytes(b'{"version":1,"timeout_seconds":137,"timeout_seconds":173}')
            for interface in ("desktop", "terminal"):
                for damage in ("deleted", "malformed", "future", "legacy-ambiguous"):
                    current.write_bytes(confirmed_bytes)
                    legacy.write_bytes(legacy_bytes)
                    previous = AdviceSettings(None).for_workspace(isolated)
                    try:
                        if interface == "desktop":
                            with mock.patch.object(advice_catalog, "find_story_codex", return_value=None), contextlib.closing(
                                desktop._DesktopLobby(isolated, None)
                            ) as lobby:
                                lobby._advice = previous
                                damage_saved_selection(damage)
                                observed_current = current.read_bytes() if current.exists() else None
                                observed_legacy = legacy.read_bytes()
                                reply = lobby.receive(json.dumps({"id": "damaged-recheck", "action": "advice-settings",
                                                                  "data": {"recheck": True}}).encode())
                                self.assertTrue(reply["ok"], reply)
                                self.assertIsNotNone(reply["result"]["refreshWarning"])
                                self.assertIs(lobby._advice, previous)
                                self.assertEqual(reply["result"]["timeoutSeconds"], previous.timeout_seconds)
                        else:
                            menu = _WritingMenu(isolated, mock.Mock(), previous, preference=isolated.parent / "appearance",
                                theme=mock.Mock(), catalog=mock.Mock())
                            damage_saved_selection(damage)
                            observed_current = current.read_bytes() if current.exists() else None
                            observed_legacy = legacy.read_bytes()
                            self.assertFalse(menu._refresh_settings())
                            assert_terminal_snapshot(menu.settings, previous)
                        self.assertEqual(current.read_bytes() if current.exists() else None, observed_current)
                        self.assertEqual(legacy.read_bytes(), observed_legacy)
                    finally:
                        current.write_bytes(confirmed_bytes)
                        legacy.write_bytes(legacy_bytes)

            for interface in ("desktop", "terminal"):
                for damage in ("deleted", "malformed", "future", "legacy-ambiguous"):
                    current.write_bytes(confirmed_bytes)
                    legacy.write_bytes(legacy_bytes)
                    previous = AdviceSettings(None).for_workspace(isolated)
                    uncertain = AdviceSettingsUpdate.begin(isolated, previous, previous.update_timeout("191"))
                    attempt_owner = object()
                    uncertain.ticket.begin_write(attempt_owner)
                    uncertain.ticket.before_replace(previous._revision, "b" * 64)
                    uncertain.ticket.finish_write(attempt_owner, failed=True)
                    updates = {isolated: uncertain}
                    try:
                        if interface == "desktop":
                            with mock.patch.object(advice_catalog, "find_story_codex", return_value=None), contextlib.closing(
                                desktop._DesktopLobby(isolated, None)
                            ) as lobby:
                                lobby._advice = previous
                                lobby._settings_updates.update(updates)
                                damage_saved_selection(damage)
                                reply = lobby.receive(json.dumps({"id": "uncertain-recheck", "action": "advice-settings",
                                                                  "data": {"recheck": True}}).encode())
                                self.assertFalse(reply["ok"], reply)
                                self.assertIs(lobby._advice, previous)
                                self.assertIs(lobby._settings_updates[isolated], uncertain)
                                other_workspace = isolated.parent / "ticket-independent-workspace"
                                if not other_workspace.exists():
                                    initialize_writing_workspace(other_workspace)
                                moved = lobby.receive(json.dumps({"id": "move-away", "action": "workspace-open",
                                                                  "data": {"path": str(other_workspace)}}).encode())
                                self.assertTrue(moved["ok"], moved)
                                self.assertIs(lobby._settings_updates[isolated], uncertain)
                                returned = lobby.receive(json.dumps({"id": "return-pending", "action": "workspace-open",
                                                                     "data": {"path": str(isolated)}}).encode())
                                self.assertTrue(returned["ok"], returned)
                                self.assertEqual(lobby.root, isolated)
                                self.assertEqual(lobby._advice._agents, previous._agents)
                                self.assertEqual(lobby._advice.timeout_seconds, previous.timeout_seconds)
                                self.assertIs(lobby._settings_updates[isolated], uncertain)
                                blocked = lobby.receive(json.dumps({"id": "pending-read", "action": "advice-settings", "data": {}}).encode())
                                self.assertFalse(blocked["ok"], blocked)
                                self.assertTrue(uncertain.ticket.pending)

                        else:
                            damage_saved_selection(damage)
                            for _reentry in range(2):
                                menu = _WritingMenu(isolated, mock.Mock(), previous, preference=isolated.parent / "appearance",
                                    theme=mock.Mock(), catalog=mock.Mock(), settings_updates=updates)
                                self.assertFalse(menu._reconcile_settings(accept_current=True))
                                assert_terminal_snapshot(menu.settings, previous)
                                self.assertIs(updates[isolated], uncertain)
                            if damage == "deleted":
                                from story_writing_agents import writing_cli_terminal as terminal_module
                                from story_writing_agents.writing_lobby_view import LobbySelection
                                from story_writing_agents.writing_recent_workspaces import RecentWorkspaces
                                from story_writing_agents.writing_commands import AskSpecialist
                                other_workspace = isolated.parent / "ticket-independent-workspace"
                                if not other_workspace.exists():
                                    initialize_writing_workspace(other_workspace)
                                recent = RecentWorkspaces(isolated.parent / "ticket-terminal-recent.json")
                                recent.record(isolated)
                                recent.record(other_workspace)
                                menu._recent = recent
                                menu.catalog.snapshot.return_value = None
                                visited = []
                                selections = iter((
                                    LobbySelection("open-recent", workspace_path=other_workspace),
                                    LobbySelection("open-recent", workspace_path=isolated),
                                    LobbySelection("quit"),
                                ))

                                def select_workspace(*args, **kwargs):
                                    visited.append(kwargs["root"])
                                    return next(selections)

                                def render_wait(_terminal, _theme, _title, _detail, operation, **kwargs):
                                    return operation()

                                with mock.patch.object(terminal_module, "run_lobby", side_effect=select_workspace), mock.patch.object(
                                    terminal_module, "run_writing_wait", side_effect=render_wait,
                                ), mock.patch.object(terminal_module, "confirm_story_quit", return_value=True):
                                    self.assertTrue(menu._run_lobby())
                                self.assertEqual(visited, [isolated, other_workspace, isolated])
                                self.assertEqual(menu.root, isolated)
                                assert_terminal_snapshot(menu.settings, previous)
                                self.assertIs(updates[isolated], uncertain)
                                attached = menu._attach_session("ticket-return", create=True)
                                try:
                                    self.assertIs(attached._settings_ticket, uncertain.ticket)
                                    with self.assertRaisesRegex(ValueError, "설정.*다시 확인"):
                                        attached.start_advice_request(AskSpecialist("plot_architect", "확인해 주세요"),
                                            document_path="core_documents/global_outline.md")
                                    self.assertIsNone(attached._advice_requests._thread)
                                    self.assertTrue(uncertain.ticket.pending)
                                finally:
                                    menu._replace_session(None)
                        self.assertTrue(uncertain.ticket.pending)
                        self.assertEqual(current.read_bytes() if current.exists() else None,
                            None if damage in ("deleted", "legacy-ambiguous") else
                            b'{"version":2,"agents":' if damage == "malformed" else b'{"version":999,"agents":{}}')
                        self.assertEqual(legacy.read_bytes(), b'{"version":1,"timeout_seconds":137,"timeout_seconds":173}'
                                         if damage == "legacy-ambiguous" else legacy_bytes)
                    finally:
                        current.write_bytes(confirmed_bytes)
                        legacy.write_bytes(legacy_bytes)

            safe_memory = AdviceSettings(None).for_workspace(isolated)
            for damaged_bytes in (b'{"version":999}', b'{"version":2,"agents":'):
                current.write_bytes(damaged_bytes)
                failed_before_replace = AdviceSettingsUpdate.begin(isolated, safe_memory, safe_memory.update_timeout("190"))
                with self.assertRaises(OSError):
                    failed_before_replace.save()
                self.assertIs(failed_before_replace.ticket.observation[0], PreferenceCommitState.NOT_PUBLISHED)
                self.assertIs(failed_before_replace.reconcile(), safe_memory)
                self.assertEqual(current.read_bytes(), damaged_bytes)
                failed_before_replace.ticket.settle()

            current.write_text('{"version":999}', encoding="utf-8")
            future = AdviceSettings(None).for_workspace(isolated)
            with self.assertRaises(OSError):
                future.update_timeout("173").save(isolated)
            self.assertEqual(current.read_text(), '{"version":999}')

        models = (
            ProviderModel("fixture-story", "Story fixture", None, "low", (ProviderEffort("low", "Low"),)),
            ProviderModel("fixture-other", "Other fixture", None, "high", (ProviderEffort("high", "High"),)),
        )
        binary = root.parent / "catalog-fixture-binary"
        binary.write_bytes(b"controlled executable identity")
        binary_identity = LocalPathIdentity.capture(binary, directory=False)
        selected_binary = mock.patch.object(settings_module, "_selected_executable", return_value=binary_identity)
        selected_binary.start()
        self.addCleanup(selected_binary.stop)
        ready = ProviderCatalogDiscovery("codex", ProviderCatalogState.READY, ProviderCatalog("codex", models),
            executable_identity=(binary_identity.path, binary_identity.device, binary_identity.inode),
            executable_digest=advice_catalog.catalog_executable_digest(binary_identity))
        started, release = Event(), Event()

        def load(provider: str) -> ProviderCatalogDiscovery:
            self.assertEqual(provider, "codex")
            started.set()
            self.assertTrue(release.wait(5))
            return ready

        def choose(lobby, field, value, *, ok=True):
            return request(lobby, "advice-setting", ok=ok, agent=PLOT_ARCHITECT, field=field, value=value)

        executable = binary_identity
        with (
            mock.patch.object(advice_catalog, "find_story_codex", return_value=executable) as find,
            mock.patch.object(advice_catalog.ProviderCatalogService, "discover", side_effect=load) as discover,
            mock.patch.object(advice_catalog, "ProviderCatalogService", wraps=advice_catalog.ProviderCatalogService) as service,
        ):
            with contextlib.closing(desktop._DesktopLobby(root, None)) as lobby:
                try:
                    self.assertTrue(started.wait(5))
                    loading = request(lobby)
                    self.assertEqual((loading["catalogState"], loading["models"]), ("loading", []))
                    self.assertEqual(loading["timeoutSeconds"], 173)
                    self.assertEqual(request(lobby), loading)
                    request(lobby, "timeout", value="300")
                    self.assertEqual(request(lobby), {**loading, "timeoutSeconds": 300})
                finally:
                    release.set()
                self.assertEqual(await_snapshot(lobby._catalog.snapshot), ready)
                self.assertEqual(lobby._catalog.snapshot(), ready)
                defaults = request(lobby)
                self.assertEqual(defaults["catalogState"], "ready")
                self.assertEqual(defaults["timeoutSeconds"], 300)
                self.assertEqual([model["identity"] for model in defaults["models"]], [model.identity for model in models])
                choose(lobby, "provider", "codex")
                choose(lobby, "model", "fixture-story")
                choose(lobby, "effort", "low")
                choose(lobby, "provider", "antigravity")
                choose(lobby, "provider", "codex")
                self.assertEqual(choose(lobby, "effort", "high", ok=False), "이 Codex 모델이 지원하는 추론 수준을 선택하세요.")
                selected = {row["agent"]: row for row in request(lobby)["agents"]}
                chosen = selected.pop(PLOT_ARCHITECT)
                self.assertEqual((chosen["provider"], chosen["model"], chosen["effort"]), ("codex", "fixture-story", "low"))
                self.assertEqual(selected, {row["agent"]: row for row in defaults["agents"] if row["agent"] != PLOT_ARCHITECT})
                choose(lobby, "model", "fixture-other")
                changed = next(row for row in request(lobby)["agents"] if row["agent"] == PLOT_ARCHITECT)
                self.assertEqual((changed["model"], changed["effort"]), ("fixture-other", None))
                choose(lobby, "model", None)
                choose(lobby, "provider", None)
                self.assertEqual(request(lobby), defaults)
                request(lobby, "workspace-open", path=str(worktree))
                self.assertEqual(request(lobby), defaults)
                attached = lobby._session
                self.assertIsNotNone(attached)
                self.assertEqual({binding.timeout_seconds for binding in attached._commands._service._bindings.values()}, {300})
                request(lobby, "timeout", value="137")
                self.assertIs(lobby._session, attached)
                self.assertEqual(request(lobby)["timeoutSeconds"], 137)
                self.assertEqual({binding.timeout_seconds for binding in attached._commands._service._bindings.values()}, {137})
                host = attached._commands
                for invalid in ("", "0", "-1", "1.5", "abc", "9007199254740992", "9" * 400, True):
                    self.assertTrue(request(lobby, "timeout", value=invalid, ok=False))
                    self.assertEqual(request(lobby), {**defaults, "timeoutSeconds": 137})
                    self.assertIs(attached._commands, host)
                request(lobby, "timeout", value="180")
                request(lobby, "back")
                request(lobby, "create-session", name="timeout-proof")
                self.assertEqual(lobby._session.session_id, "timeout-proof")
                self.assertEqual(request(lobby)["timeoutSeconds"], 180)
                self.assertEqual({binding.timeout_seconds for binding in lobby._session._commands._service._bindings.values()}, {180})
                request(lobby, "timeout", value="137")
                choose(lobby, "provider", "codex")
                choose(lobby, "model", "fixture-story")
                choose(lobby, "effort", "low")
                saved = request(lobby)
                binding = lobby._session._commands._service._bindings[PLOT_ARCHITECT]
                self.assertEqual((binding.provider, binding.model, binding.effort, binding.timeout_seconds),
                                 ("codex", "fixture-story", "low", 137))
                preference = root / ".git" / "story-advice-settings-v2.json"
                accepted_bytes = preference.read_bytes()
                self.assertEqual(preference.stat().st_mode & 0o777, 0o600)
                host = lobby._session._commands
                with mock.patch.object(writing_advice_preferences.os, "replace", side_effect=OSError("Fixture save unavailable")) as replace_file:
                    self.assertIn("에이전트 설정을 저장할 수 없습니다. 이전 설정을 유지했습니다.", request(lobby, "timeout", value="300", ok=False))
                    self.assertIn("에이전트 설정을 저장할 수 없습니다. 이전 설정을 유지했습니다.", choose(lobby, "model", "fixture-other", ok=False))
                self.assertEqual([call.args[1] for call in replace_file.call_args_list], [preference.name] * 2)
                self.assertFalse(list(preference.parent.glob(".story-advice-settings-v2.json-*")))
                self.assertEqual(request(lobby), saved)
                self.assertIs(lobby._session._commands, host)
                self.assertEqual(preference.read_bytes(), accepted_bytes)
                request(lobby, "model", value="fixture-launch")
                request(lobby, "language", value="ko")
                self.assertEqual(preference.read_bytes(), accepted_bytes)
                request(lobby, "model", value="default")
                request(lobby, "language", value="default")
                self.assertEqual(request(lobby), saved)

                other = root.parent / "Independent preferences"
                initialize_writing_workspace(other)
                request(lobby, "workspace-open", path=str(other))
                independent = request(lobby)
                self.assertEqual((independent["agents"], independent["timeoutSeconds"]), (defaults["agents"], 60))
                request(lobby, "timeout", value="300")
                request(lobby, "workspace-open", path=str(worktree))
                self.assertEqual(request(lobby), saved)
                binding = lobby._session._commands._service._bindings[PLOT_ARCHITECT]
                self.assertEqual((binding.provider, binding.model, binding.effort, binding.timeout_seconds),
                                 ("codex", "fixture-story", "low", 137))
                request(lobby, "workspace-open", path=str(other))
                self.assertEqual(request(lobby), {**independent, "timeoutSeconds": 300})
                default_rows = {row["agent"]: row for row in defaults["agents"]}
                invalid = json.loads(accepted_bytes)
                invalid["agents"][LEAD_ORCHESTRATOR] = {"provider": "codex", "providers": {"codex": {
                    "provider": "codex", "model": "fixture-other", "effort": "high", "effort_model": "fixture-other",
                }}}
                try:
                    for invalid_model, invalid_effort in (("fixture-unlisted", "high"), ([], "invalid effort")):
                        invalid["agents"][PLOT_ARCHITECT]["providers"]["codex"]["effort"] = invalid_effort
                        invalid["agents"][CHARACTER_CUSTODIAN] = {"provider": "codex", "providers": {"codex": {
                            "provider": "codex", "model": invalid_model, "effort": "low", "effort_model": invalid_model,
                        }}}
                        preference.write_text(json.dumps(invalid), encoding="utf-8")
                        request(lobby, "workspace-open", path=str(worktree))
                        bindings = lobby._session._commands._service._bindings
                        rows = {row["agent"]: row for row in request(lobby)["agents"]}
                        expected = {
                            PLOT_ARCHITECT: ("fixture-story", invalid_effort if invalid_effort == "high" else None,
                                             "fixture-story", invalid_effort if invalid_effort == "high" else None),
                            CHARACTER_CUSTODIAN: ((invalid_model, "low", invalid_model, "low") if isinstance(invalid_model, str) else
                                (default_rows[CHARACTER_CUSTODIAN]["model"], default_rows[CHARACTER_CUSTODIAN]["effort"], None, None)),
                            LEAD_ORCHESTRATOR: ("fixture-other", "high", "fixture-other", "high"),
                        }
                        for agent, (model, effort, model_override, effort_override) in expected.items():
                            binding, row = bindings[agent], rows[agent]
                            self.assertEqual((binding.provider, binding.model, binding.effort, binding.timeout_seconds),
                                             ("codex", model, effort, 137))
                            self.assertEqual((row["provider"], row["model"], row["effort"], row["modelOverride"], row["effortOverride"]),
                                             ("codex", model, effort, model_override, effort_override))
                        request(lobby, "workspace-open", path=str(other))
                finally:
                    preference.write_bytes(accepted_bytes)
                self.assertNotIn("required_codex_version", service.call_args.kwargs)
                discover.assert_called_once_with("codex")
                find.assert_called_once_with(root)
            discover.side_effect = OSError("private discovery details")
            with contextlib.closing(desktop._DesktopLobby(root, None)) as lobby:
                failure = await_snapshot(lobby._catalog.snapshot)
                self.assertEqual(failure, ProviderCatalogDiscovery("codex", ProviderCatalogState.FAILED))
                self.assertIs(lobby._catalog.snapshot(), failure)
                failed = request(lobby)
                before_selection = preference.read_bytes()
                before_inode = preference.stat().st_ino
                choose(lobby, "model", "fixture-story")
                self.assertEqual(choose(lobby, 'model', 'fixture-unlisted', ok=False), 'Codex 모델 목록에서 모델을 선택하세요.')
                self.assertEqual(request(lobby), failed)
                self.assertEqual(preference.read_bytes(), before_selection)
                self.assertEqual(preference.stat().st_ino, before_inode)
                self.assertEqual((failed["catalogState"], failed["models"], failed["agents"]), ("failed", [], saved["agents"]))
                self.assertEqual(failed["timeoutSeconds"], 137)
                request(lobby, "timeout", value="9007199254740991")
                self.assertEqual(request(lobby), {**failed, "timeoutSeconds": 9007199254740991})
                request(lobby, "timeout", value="173")
                self.assertEqual(request(lobby), {**failed, "timeoutSeconds": 173})
                choose(lobby, "effort", None)
                cleared = next(row for row in request(lobby)["agents"] if row["agent"] == PLOT_ARCHITECT)
                self.assertEqual((cleared["modelOverride"], cleared["effortOverride"]), ("fixture-story", None))
                choose(lobby, "model", None)
                choose(lobby, "provider", None)
                self.assertEqual(request(lobby)["agents"], defaults["agents"])
                cleared = preference.read_bytes()
                try:
                    restored = AdviceSettings(None).for_workspace(root)
                    self.assertEqual((restored.agent_choices(root), restored.timeout_seconds),
                                     (defaults["agents"], 173))
                    invalid = json.loads(accepted_bytes)
                    invalid["timeout_seconds"] = 0
                    invalid["agents"][PLOT_ARCHITECT]["providers"]["codex"]["effort"] = "invalid effort"
                    preference.write_text(json.dumps(invalid), encoding="utf-8")
                    partial = AdviceSettings(None).for_workspace(root)
                    self.assertEqual(partial.timeout_seconds, 60)
                    expected = tuple(row if row["agent"] != PLOT_ARCHITECT else
                                     {**row, "effort": None, "effortOverride": None} for row in saved["agents"])
                    self.assertEqual(partial.agent_choices(root), expected)
                    invalid["timeout_seconds"] = 300
                    invalid["agents"][PLOT_ARCHITECT]["providers"]["codex"]["model"] = []
                    preference.write_text(json.dumps(invalid), encoding="utf-8")
                    partial = AdviceSettings(None).for_workspace(root)
                    self.assertEqual(partial.timeout_seconds, 300)
                    expected = tuple(row if row["agent"] != PLOT_ARCHITECT else
                                     {**row, "providerOverride": "codex"} for row in defaults["agents"])
                    self.assertEqual(partial.agent_choices(root), expected)
                    preference.write_bytes(b"invalid JSON")
                    restored = AdviceSettings(None).for_workspace(root)
                    self.assertEqual((restored.agent_choices(root), restored.timeout_seconds), (defaults['agents'], 60))
                finally:
                    preference.write_bytes(cleared)
                self.assertEqual(discover.call_args_list, [mock.call("codex")] * 2)

    def _assert_catalog_yields_to_review(self, temporary, identity, request):
        import asyncio
        from threading import Event
        from time import monotonic, sleep
        from types import SimpleNamespace

        from story_writing_agents import initialize_writing_workspace, writing_advice_catalog, writing_advisory_host
        from story_writing_agents import writing_cli_settings, writing_desktop, writing_session
        from story_writing_agents.advisory_native_read import _antigravity_acp as acp
        from story_writing_agents.advisory_native_read import _antigravity_acp_credentials as credentials
        from story_writing_agents.advisory_native_read import _antigravity_acp_launch as launcher
        from story_writing_agents.agents import EXECUTION_SPECIALIST

        root, home = temporary / "probe-handoff", temporary / "probe-home"
        initialize_writing_workspace(root)
        home.mkdir(mode=0o700)
        model, path = "gemini-4-hydrogen", "core_documents/global_outline.md"
        replacement_model = "gemini-4-neon"
        preference = root / ".git" / "story-advice-settings-v2.json"
        preference.write_text(json.dumps({"version": 2, "timeout_seconds": 60, "agents": {
            PLOT_ARCHITECT: {"provider": "antigravity", "providers": {
                "antigravity": {"model": model, "effort": "low", "effort_model": model},
            }},
            EXECUTION_SPECIALIST: {"provider": "codex", "providers": {
                "codex": {"model": "fixture-codex", "effort": "high", "effort_model": "fixture-codex"},
            }},
        }}))
        stored = preference.read_bytes()
        probe_started, probe_stopped, release_probe = Event(), Event(), Event()
        wait_for_deadline, deadline_submitted, advance_deadline = Event(), Event(), Event()
        deadline_loop = []
        processes, prompts, refused_settings = [], [], []
        requested_configurations = []
        configure, exchange = acp._AcpClient.configure, acp._AcpClient.request
        selection_fault = None
        replacement_available = False

        async def observe_configuration(client, cwd, model, effort):
            requested_configurations.append((model, effort))
            return await configure(client, cwd, model, effort)

        def launch(directory, executable, _arguments):
            cwd = directory / "work"
            cwd.mkdir(mode=0o700)
            return SimpleNamespace(cwd=cwd, command=(str(executable),), environment={})

        async def spawn(*_args, **_kwargs):
            if processes:
                self.assertTrue(probe_stopped.is_set())
            process = mock.Mock(returncode=None)

            async def stop():
                process.returncode = 0
                if process is processes[0]:
                    probe_stopped.set()
                return 0

            process.wait = mock.AsyncMock(side_effect=stop)
            processes.append(process)
            return process

        def configuration(active_model, active_effort):
            options = [
                {"id": key, "currentValue": value, "options": [{"value": value}]}
                for key, value in (("mode", "plan"), ("model", active_model), ("thought_level", active_effort))
            ]
            if selection_fault == "refused-setting":
                options[-1]["options"].append({"value": "low"})
            return {"sessionId": "handoff-fixture", "configOptions": options}

        async def rpc(client, identifier, method, params, *, witness=None, on_submit=None, **_):
            if method == "initialize":
                return {"protocolVersion": 1}
            if method == "session/new":
                if client._input is processes[0].stdin:
                    probe_started.set()
                    while not release_probe.is_set():
                        await asyncio.sleep(0.01)
                active_model = replacement_model if selection_fault == "model" or replacement_available else model
                active_effort = "high" if selection_fault in ("effort", "refused-setting") or replacement_available else "low"
                opened = configuration(active_model, active_effort)
                if selection_fault == "malformed":
                    opened["configOptions"][-1]["currentValue"] = "high"
                return opened
            if method == "session/set_config_option":
                self.assertEqual(selection_fault, "refused-setting")
                client._input.is_closing.return_value = False
                client._input.drain = mock.AsyncMock()
                client._output.readline = mock.AsyncMock(return_value=(json.dumps({
                    "jsonrpc": "2.0", "id": identifier, "result": configuration(model, "high"),
                }) + "\n").encode())
                result = await exchange(client, identifier, method, params)
                client._input.write.assert_called_once()
                refused_settings.append(json.loads(client._input.write.call_args.args[0]))
                return result
            self.assertEqual(method, "session/prompt")
            self.assertTrue(probe_stopped.is_set())
            prompts.append(method)
            if on_submit is not None:
                on_submit()
            if wait_for_deadline.is_set():
                loop = asyncio.get_running_loop()
                clock = loop.time
                with mock.patch.object(loop, "time", side_effect=lambda: clock() + (61 if advance_deadline.is_set() else 0)):
                    deadline_loop.append(loop)
                    deadline_submitted.set()
                    await asyncio.Future()
            text = params["prompt"][0]["text"]
            approved = json.loads(text.split("Approved source manifest: ", 1)[1].split("\n\n", 1)[0])
            cited = []
            for read in (item for item in approved if item["required"]):
                tool = {"toolCallId": read["read_id"], "name": "read_file", "rawInput": {"Path": read["read_path"]}}
                witness.consume_update({**tool, "sessionUpdate": "tool_call", "status": "in_progress"})
                witness.permission({"toolCall": tool, "options": [{"kind": "allow_once", "optionId": "once"}]})
                payload = Path(read["read_path"]).read_text(encoding="utf-8").removesuffix("\n")
                witness.consume_update({**tool, "sessionUpdate": "tool_call_update", "status": "completed",
                                        "rawOutput": "Showing lines 1-1 of 1\n1: " + payload})
                cited.append(read["read_id"])
            witness.consume_update({"sessionUpdate": "agent_message_chunk", "messageId": "review", "content": {
                "type": "text", "text": json.dumps({"response_text": "Fixture review completed.", "cited_read_ids": cited}),
            }})
            return {"stopReason": "end_turn"}

        async def stop_process(process):
            await process.wait()

        with (
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.object(credentials, "sys", SimpleNamespace(platform="darwin")),
            mock.patch.object(launcher, "_native_executable", return_value=identity.path),
            mock.patch.object(launcher, "_launch", side_effect=launch),
            mock.patch.object(writing_advice_catalog, "find_story_codex", return_value=None),
            mock.patch.object(writing_advice_catalog, "find_story_antigravity", return_value=identity),
            mock.patch.object(writing_advisory_host, "find_story_antigravity", return_value=identity),
            mock.patch.object(writing_cli_settings, "find_story_antigravity", return_value=identity),
            mock.patch.object(writing_session, "find_story_antigravity", return_value=identity),
            mock.patch.object(acp.asyncio, "create_subprocess_exec", side_effect=spawn),
            mock.patch.object(acp._AcpClient, "request", rpc),
            mock.patch.object(acp._AcpClient, "configure", observe_configuration),
            mock.patch.object(acp, "stop_process", side_effect=stop_process),
        ):
            with credentials.credential_lease() as lease:
                token = lease.directory / "antigravity-oauth-token"
                token.write_bytes(b"synthetic authorization")
                token.chmod(0o600)
            with contextlib.closing(writing_desktop._DesktopLobby(root, None)) as lobby:
                with mock.patch.object(lobby._catalog, "antigravity_snapshot",
                                       wraps=lobby._catalog.antigravity_snapshot) as observe:
                    request(lobby, "create-session", name="probe-handoff")
                    observe.assert_not_called()
                original = request(lobby, "editor-open", mode=path, path=None)["document"]
                outline = "\n".join(f"# {heading}\nReady.\n" for heading in (
                    "Plot Progression", "Conflict", "Ending", "Required Setup", "Evidence",
                ))
                saved = request(lobby, "editor-save", path=path, expected_sha256=original["sha256"], buffer=outline)
                self.assertEqual(saved["status"], "completed")

                def start_review(attached):
                    return request(attached, "editor-advice-start", action="editor-review", document_path=path, arguments={
                        "agent_id": PLOT_ARCHITECT, "path": path, "expected_sha256": saved["document"]["sha256"],
                        "sources": [], "line_range": {"start": 1, "end": 2},
                    })["request_id"]

                def finish_review(attached, request_id):
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        settled = request(attached, "editor-advice-poll", request_id=request_id)
                        self.assertNotIn("authentication", settled)
                        if settled["state"] in {"completed", "failed", "cancelled", "awaiting_decision"}:
                            return settled
                        sleep(0.01)
                    self.fail(f"Review did not settle: {settled}")

                def review(attached=lobby):
                    return finish_review(attached, start_review(attached))

                def await_offers(selected_model):
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        observed = lobby._catalog.antigravity_snapshot(root, selected_model)
                        if observed is not None and observed.ready:
                            return observed
                        sleep(0.01)
                    self.fail(f"AGY choices for {selected_model} did not become ready")

                try:
                    request(lobby)
                    self.assertTrue(probe_started.wait(5))
                    with credentials.request_owner():
                        blocked = review()
                    self.assertEqual(blocked["state"], "failed", blocked)
                    self.assertEqual((len(processes), prompts), (1, []))
                    self.assertFalse(probe_stopped.is_set())
                    profiles = dict(lobby._session._profiles)
                    plot = profiles[PLOT_ARCHITECT]
                    self.assertEqual((plot.provider, plot.model, plot.effort), ("antigravity", model, "low"))
                    settings_notice = "선택한 모델 또는 추론 수준을 사용할 수 없습니다"

                    selection_fault = "model"
                    missing = review()
                    self.assertEqual(missing["state"], "failed", missing)
                    self.assertIn(settings_notice, missing["outcome"]["message"])
                    self.assertTrue(probe_stopped.is_set())
                    self.assertEqual((len(processes), prompts), (2, []))
                    request(lobby, "advice-settings", recheck=True)
                    self.assertIsNone(await_offers(model).catalog.model_for(model))
                    self.assertEqual((prompts, preference.read_bytes()), ([], stored))

                    selection_fault = None
                    request(lobby, "advice-settings", recheck=True)
                    offered = await_offers(model).catalog.model_for(model)
                    self.assertIsNotNone(offered)
                    self.assertEqual(tuple(effort.identity for effort in offered.efforts), ("low",))
                    available = request(lobby)["catalogsByAgent"][PLOT_ARCHITECT]
                    self.assertEqual((available["state"], available["availability"]), ("ready", "supported"))
                    self.assertEqual((prompts, preference.read_bytes()), ([], stored))
                    configuration_start = len(requested_configurations)
                    settled = review()
                    self.assertEqual(settled["state"], "completed", settled)
                    self.assertEqual(len({settled["request_id"], missing["request_id"], blocked["request_id"]}), 3)
                    self.assertEqual(settled["outcome"]["advice"]["response_text"], "Fixture review completed.")
                    self.assertEqual(requested_configurations[configuration_start:], [(model, "low")])
                    self.assertEqual(prompts, ["session/prompt"])
                    self.assertEqual(lobby._session.load_document(path).text, outline)

                    refused = []
                    for selection_fault, notice in (
                        ("malformed", "AGY가 선택한 모델과 추론 수준을 확인하지 못했습니다."),
                        ("refused-setting", "AGY가 선택한 모델과 추론 수준을 확인하지 못했습니다."),
                        ("effort", settings_notice),
                    ):
                        configuration_start = len(requested_configurations)
                        failure = review()
                        self.assertEqual(failure["state"], "failed", failure)
                        refused.append(failure["request_id"])
                        self.assertIn(notice, failure["outcome"]["message"])
                        self.assertEqual(requested_configurations[configuration_start:], [(model, "low")])
                        self.assertEqual(prompts, ["session/prompt"])
                        self.assertEqual(lobby._session._profiles, profiles)
                        self.assertEqual(preference.read_bytes(), stored)
                    self.assertEqual(refused_settings, [{
                        "jsonrpc": "2.0", "id": 5, "method": "session/set_config_option",
                        "params": {"sessionId": "handoff-fixture", "configId": "thought_level", "value": "low"},
                    }])
                    request(lobby, "advice-settings", recheck=True)
                    offered = await_offers(model).catalog.model_for(model)
                    self.assertIsNotNone(offered)
                    self.assertEqual(tuple(effort.identity for effort in offered.efforts), ("high",))
                    self.assertEqual((prompts, preference.read_bytes()), (["session/prompt"], stored))
                    request(lobby, "advice-setting", agent=PLOT_ARCHITECT, field="effort", value="high")
                    corrected = json.loads(stored)
                    corrected["agents"][PLOT_ARCHITECT]["providers"]["antigravity"]["effort"] = "high"
                    self.assertEqual(json.loads(preference.read_bytes()), corrected)
                    self.assertEqual(prompts, ["session/prompt"])
                    configuration_start = len(requested_configurations)
                    recovered = review()
                    self.assertEqual(recovered["state"], "completed", recovered)
                    self.assertEqual(len(set((*refused, settled["request_id"], recovered["request_id"]))), 5)
                    self.assertEqual(requested_configurations[configuration_start:], [(model, "high")])
                    self.assertEqual(prompts, ["session/prompt"] * 2)
                    self.assertEqual(lobby._session._profiles, {**profiles, PLOT_ARCHITECT: replace(plot, effort="high")})
                    self.assertEqual(lobby._session.load_document(path).text, outline)

                    selection_fault = None
                    request(lobby, "advice-settings", recheck=True)
                    await_offers(model)
                    request(lobby, "advice-setting", agent=PLOT_ARCHITECT, field="effort", value="low")
                    self.assertEqual(lobby._session._profiles, profiles)
                    self.assertEqual(json.loads(preference.read_bytes()), json.loads(stored))

                    replacement_available = True
                    denied = review()
                    self.assertEqual(denied["state"], "failed", denied)
                    self.assertIn(settings_notice, denied["outcome"]["message"])
                    self.assertEqual(prompts, ["session/prompt"] * 2)

                    request(lobby, "advice-settings", recheck=True)
                    choices = await_offers(model)
                    self.assertIsNone(choices.catalog.model_for(model))
                    self.assertIsNotNone(choices.catalog.model_for(replacement_model))
                    request(lobby, "advice-setting", agent=PLOT_ARCHITECT, field="model", value=replacement_model)
                    self.assertEqual(await_offers(replacement_model).effort_model, replacement_model)
                    request(lobby, "advice-setting", agent=PLOT_ARCHITECT, field="effort", value="high")
                    replacement = lobby._session._profiles[PLOT_ARCHITECT]
                    self.assertEqual((replacement.provider, replacement.model, replacement.effort),
                                     ("antigravity", replacement_model, "high"))
                    self.assertEqual(prompts, ["session/prompt"] * 2)
                    configuration_start = len(requested_configurations)
                    accepted = review()
                    self.assertEqual(accepted["state"], "completed", accepted)
                    self.assertNotEqual(accepted["request_id"], denied["request_id"])
                    self.assertEqual(prompts, ["session/prompt"] * 3)
                    self.assertEqual(requested_configurations[configuration_start:], [(replacement_model, "high")])

                    wait_for_deadline.set()
                    timed_request = start_review(lobby)
                    self.assertTrue(deadline_submitted.wait(5))
                    request(lobby, "timeout", value="180")
                    self.assertEqual(request(lobby)["timeoutSeconds"], 180)
                    self.assertEqual(request(lobby, "editor-advice-poll", request_id=timed_request)["request_id"], timed_request)
                    deadline_loop[0].call_soon_threadsafe(advance_deadline.set)
                    timed_out = finish_review(lobby, timed_request)
                    wait_for_deadline.clear()
                    self.assertEqual(timed_out["state"], "failed", timed_out)
                    self.assertIn("60", timed_out["outcome"]["message"])
                    self.assertEqual(lobby._session.load_document(path).text, outline)
                    history = request(lobby, "editor-history-list", conversation_id=None, agent_id=PLOT_ARCHITECT,
                                      activity=None, limit=50, before=None)["entries"]
                    timeout_events = []
                    for entry in history:
                        if entry["status"] == "failed":
                            detail = request(lobby, "editor-history-read", record_id=entry["record_id"])
                            for event in detail["events"]:
                                if event["label"] == "응답 시간 초과":
                                    timeout_events.append(request(lobby, "editor-history-event", record_id=entry["record_id"],
                                                                  event_index=event["ordinal"])["content"])
                    self.assertEqual([event["timeout_seconds"] for event in timeout_events], [60])
                    recovered = review()
                    self.assertEqual(recovered["state"], "completed", recovered)
                    self.assertNotEqual(recovered["request_id"], timed_request)
                    self.assertEqual(prompts, ["session/prompt"] * 5)
                    confirmed = preference.read_bytes()
                    request(lobby, "back")
                    with contextlib.closing(writing_desktop._DesktopLobby(root, None)) as reopened:
                        request(reopened, "open-session", name="probe-handoff")
                        self.assertEqual(reopened._session._profiles, {**profiles, PLOT_ARCHITECT: replacement})
                        self.assertEqual(preference.read_bytes(), confirmed)
                        self.assertEqual(prompts, ["session/prompt"] * 5)
                    try:
                        for damage, expected in (
                            ({"effort_model": model}, (replacement_model, None)),
                            ({"provider": "codex"}, (None, None)),
                        ):
                            damaged = json.loads(confirmed)
                            damaged["agents"][PLOT_ARCHITECT]["providers"]["antigravity"].update(damage)
                            raw = json.dumps(damaged).encode()
                            preference.write_bytes(raw)
                            with contextlib.closing(writing_desktop._DesktopLobby(root, None)) as reopened:
                                request(reopened, "open-session", name="probe-handoff")
                                request(reopened, "editor-open", mode=path, path=None)
                                current_profiles = dict(reopened._session._profiles)
                                damaged_plot = current_profiles.pop(PLOT_ARCHITECT)
                                self.assertEqual(current_profiles, {role: profile for role, profile in profiles.items()
                                                                   if role != PLOT_ARCHITECT})
                                self.assertEqual((damaged_plot.provider, damaged_plot.model, damaged_plot.effort),
                                                 ("antigravity", *expected))
                                configuration_start, prompt_start = len(requested_configurations), len(prompts)
                                accepted = review(reopened)
                                self.assertEqual(accepted["state"], "completed", accepted)
                                self.assertEqual(requested_configurations[configuration_start:], [expected])
                                self.assertEqual(prompts[prompt_start:], ["session/prompt"])
                                self.assertEqual(preference.read_bytes(), raw)
                    finally:
                        preference.write_bytes(confirmed)
                finally:
                    release_probe.set()
                    if probe_started.is_set():
                        self.assertTrue(probe_stopped.wait(5))

    def _assert_recent_workspaces(self, root: Path, archive: Path) -> None:
        from story_writing_agents import writing_desktop as desktop, writing_desktop_workspace
        from story_writing_agents.writing_recent_workspaces import RecentWorkspaces, recent_workspaces_path
        from story_writing_agents.workspace.session_resources import require_ready_session_resources

        config = root.parent / "recent-desktop-config"
        other = root.parent / "another-story" / root.name
        other.parent.mkdir()
        unopened = root.parent / "recent-unselected"
        worktree = require_ready_session_resources(root, "proof").identity.worktree_root

        def invoke(lobby, action="state", *, ok=True, **data):
            reply = lobby.receive(json.dumps({"id": action, "action": action, "data": data}).encode())
            self.assertEqual((reply["id"], reply["ok"]), (action, ok), reply)
            if not ok:
                self.assertTrue(reply["error"])
            return reply["state"]

        def assert_recent(state, paths, *, current):
            self.assertEqual(state["workspace"]["recentWorkspaces"], [
                {"path": str(path), "name": path.name, "current": path == current} for path in paths
            ])

        with (
            mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}),
            mock.patch("story_writing_agents.writing_advice_catalog.find_story_codex", return_value=None),
            mock.patch("story_writing_agents.writing_desktop_auth._find_codex", return_value=None),
            workspace_git_identity(),
        ):
            history_file = recent_workspaces_path()
            self.assertEqual(history_file, config / "story-writing-agents" / "recent-workspaces.json")
            with contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby:
                assert_recent(invoke(lobby), (), current=None)
                self.assertFalse(history_file.exists())
                assert_recent(invoke(lobby, "workspace-probe", path=str(root)), (), current=None)
                assert_recent(invoke(lobby, "workspace-open", ok=False, path=str(unopened)), (), current=None)
                invoke(lobby, "workspace-probe", path=str(other))
                initialized = invoke(lobby, "workspace-initialize", path=str(other))
                assert_recent(initialized, (other,), current=other)
                self.assertIsNone(initialized["session"])
                self.assertEqual(initialized["sessions"], [])
                before = history_file.read_bytes()
                assert_recent(invoke(lobby, "workspace-open-recent", path=str(other)), (other,), current=other)
                self.assertEqual(history_file.read_bytes(), before)
                opened = invoke(lobby, "workspace-open", path=str(root))
                assert_recent(opened, (root, other), current=root)
                self.assertCountEqual([session["name"] for session in opened["sessions"]], ["proof", "timeout-proof"])
                self.assertIsNone(opened["session"])
                before = history_file.read_bytes()
                before_archive = workspace_snapshot(archive)
                self.assertFalse((root / history_file.name).exists())
                self.assertFalse((other / history_file.name).exists())
                invoke(lobby, "workspace-probe", path=str(worktree))
                invoke(lobby, "workspace-probe", path=str(archive))
                archived = invoke(lobby, "workspace-open", path=str(archive))
                assert_recent(archived, (root, other), current=None)
                invoke(lobby, "archive-copy-sessions", path=str(other))
                self.assertEqual(workspace_snapshot(archive), before_archive)
                self.assertEqual(history_file.read_bytes(), before)
                self.assertEqual(_writing_entry(unopened.parent, "inspect", "--workspace", str(other)).returncode, 0)
                self.assertEqual(history_file.read_bytes(), before)

            for name in ("proof", "timeout-proof"):
                session_root = require_ready_session_resources(root, name).identity.worktree_root
                with contextlib.closing(desktop._DesktopLobby(session_root, None)) as direct:
                    entered = invoke(direct)
                    self.assertEqual(entered["session"], name)
                    assert_recent(entered, (root, other), current=root)
                    invoke(direct, "back")
                    self.assertEqual(history_file.read_bytes(), before)

            moved = other.with_name("previous-workspace")
            other.rename(moved)
            try:
                with contextlib.closing(desktop._DesktopLobby(root, None)) as lobby:
                    assert_recent(invoke(lobby), (root, other), current=root)
                    for empty in (False, True):
                        if empty:
                            other.mkdir()
                        failed = invoke(lobby, "workspace-open-recent", ok=False, path=str(other))
                        self.assertEqual(lobby.root, root)
                        self.assertIsNone(failed["session"])
                        assert_recent(failed, (root, other), current=root)
                        self.assertEqual(history_file.read_bytes(), before)
                    other.rmdir()
                    moved.rename(other)
                    returned = invoke(lobby, "workspace-open-recent", path=str(other))
                    self.assertEqual(lobby.root, other)
                    self.assertIsNone(returned["session"])
                    assert_recent(returned, (other, root), current=other)
            finally:
                if moved.exists():
                    if other.exists():
                        other.rmdir()
                    moved.rename(other)

            with contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby:
                assert_recent(invoke(lobby), (other, root), current=None)
                reopened = invoke(lobby, "workspace-open-recent", path=str(root))
                assert_recent(reopened, (root, other), current=root)
                self.assertIsNone(reopened["session"])
                self.assertCountEqual([session["name"] for session in reopened["sessions"]], ["proof", "timeout-proof"])

            history = RecentWorkspaces(history_file)
            history.record(archive)
            history.record(worktree)
            invalid_targets = (worktree, archive, root, other)
            with contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby:
                assert_recent(invoke(lobby), invalid_targets, current=None)
                for target in (worktree, archive):
                    assert_recent(invoke(lobby, "workspace-open-recent", ok=False, path=str(target)),
                                  invalid_targets, current=None)
                    self.assertEqual(lobby.root, unopened)
            paths = tuple(root.parent / f"record-{index}" for index in range(11))
            for path in paths:
                history.record(path)
            self.assertEqual(history.entries, tuple(reversed(paths[1:])))
            history.record(paths[1])
            expected = (paths[1], *reversed(paths[2:]))
            self.assertEqual(RecentWorkspaces(history_file).entries, expected)
            self.assertEqual(json.loads(history_file.read_bytes()), {"version": 1, "paths": list(map(str, expected))})
            self.assertEqual(history_file.stat().st_mode & 0o777, 0o600)
            with (
                mock.patch.object(writing_desktop_workspace, "inspect_location",
                                  wraps=writing_desktop_workspace.inspect_location) as probe,
                contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby,
            ):
                assert_recent(invoke(lobby), expected, current=None)
                probe.assert_called_once_with(unopened)
            history_file.write_text(json.dumps({"version": 1, "paths": [None, "relative", str(root), str(root), str(other)]}))
            self.assertEqual(RecentWorkspaces(history_file).entries, (root, other))
            history_file.write_bytes(b"malformed")
            with contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby:
                assert_recent(invoke(lobby), (), current=None)
                assert_recent(invoke(lobby, "workspace-open", path=str(root)), (root,), current=root)
            history_file.unlink()
            history_file.mkdir()
            with contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby:
                assert_recent(invoke(lobby), (), current=None)
                admitted = invoke(lobby, "workspace-open", path=str(root))
                self.assertEqual(lobby.root, root)
                self.assertCountEqual([session["name"] for session in admitted["sessions"]], ["proof", "timeout-proof"])
                self.assertEqual(invoke(lobby, "open-session", name="proof")["session"], "proof")

    def _assert_graphical_editor_bridge(self, root: Path) -> None:
        from story_writing_agents import writing_desktop as desktop
        from story_writing_agents.advisory_native_read import codex as advice_codex
        from story_writing_agents.workspace.session_resources import require_ready_session_resources

        def frame(identifier: str, bridge_action: str, /, **data: object) -> bytes:
            return (json.dumps({"id": identifier, "action": bridge_action, "data": data}, ensure_ascii=False)
                    + "\n").encode("utf-8")

        def exchange(*requests: bytes):
            output = io.BytesIO()
            desktop._serve(lobby, io.BytesIO(b"".join(requests)), output)
            return [json.loads(line) for line in output.getvalue().splitlines()]

        def request(bridge_action: str, /, **data: object):
            reply, = exchange(frame(bridge_action, bridge_action, **data))
            self.assertEqual((reply["id"], reply["ok"]), (bridge_action, True), reply)
            return reply["result"]

        worktree = require_ready_session_resources(root, "proof").identity.worktree_root

        def git(*args: str) -> bytes:
            return subprocess.check_output(("git", "-C", str(worktree), *args))

        path = "core_documents/global_outline.md"
        document = worktree / path
        index = worktree / os.fsdecode(git("rev-parse", "--git-path", "index").rstrip(b"\n"))
        head_before, index_before = git("rev-parse", "HEAD"), index.read_bytes()
        content = "".join(f"장면 {number} 글쓰기\r\n중간\rDraft {number}\n" for number in range(600))
        payload = content.encode("utf-8")
        saved_sha, saved_snapshot = sha256(payload).hexdigest(), (head_before, index_before, payload)
        unopened = root.parent / "unselected-for-timeout"
        with (
            mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(root.parent / "desktop-config")}),
            mock.patch("story_writing_agents.writing_desktop_auth._find_codex", return_value=None) as find_codex,
            mock.patch("story_writing_agents.writing_advice_catalog.find_story_codex", return_value=None),
            contextlib.closing(desktop._DesktopLobby(unopened, None)) as lobby,
            mock.patch.object(advice_codex, "run_codex_native_advice") as provider,
        ):
            initial, = exchange(frame("initial", "state"))
            self.assertEqual((initial["state"]["workspace"]["kind"], initial["state"]["timeoutSeconds"]),
                             ("uninitialized", 60))
            selected, = exchange(frame("lobby-timeout", "timeout", value="137"))
            self.assertEqual((selected["ok"], selected["state"]["timeoutSeconds"]), (True, 137))
            invalid, = exchange(frame("invalid-lobby-timeout", "timeout", value="9007199254740992"))
            self.assertEqual((invalid["ok"], invalid["state"]["timeoutSeconds"]), (False, 137))
            self.assertTrue(invalid["error"])
            self.assertFalse(unopened.exists())
            request("workspace-open", path=str(root))
            recent_file = root.parent / "desktop-config" / "story-writing-agents" / "recent-workspaces.json"
            recent_before = recent_file.read_bytes()
            self.assertEqual(request("auth")["status"], "indeterminate")
            self._assert_graphical_provider_auth(request, exchange, frame)
            self.assertEqual(request("advice-settings")["timeoutSeconds"], 60)
            self.assertEqual(exchange(frame("workspace-timeout", "timeout", value="137"))[0]["state"]["timeoutSeconds"], 137)
            attached, = exchange(frame("attach", "open-session", name="proof"))
            self.assertEqual((attached["id"], attached["ok"], attached["state"]["session"], lobby.root), ("attach", True, "proof", root))
            self.assertEqual(attached["state"]["timeoutSeconds"], 137)
            self.assertEqual(request("advice-settings")["timeoutSeconds"], 137)
            updated, = exchange(frame("timeout", "timeout", value="173"))
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["state"]["timeoutSeconds"], 173)
            self.assertEqual(request("advice-settings")["timeoutSeconds"], 173)
            opened = request("editor-open", mode=path, path=None)
            self.assertEqual(opened["status"], "completed", opened)
            original = opened["document"]
            self.assertEqual(original["path"], path)
            self.assertEqual(document.read_bytes(), original["text"].encode("utf-8"))
            old_sha = original["sha256"]
            save = frame("long-save", "editor-save", path=path, expected_sha256=old_sha, buffer=content)
            self.assertGreater(len(save), 4096)
            saved, = exchange(save)
            self.assertEqual((saved["id"], saved["ok"], saved["result"]["status"]), ("long-save", True, "completed"))
            self.assertEqual(recent_file.read_bytes(), recent_before)
            reopened = request("editor-open", mode=path, path=None)
            exact_document = {"mode": path, "path": path, "text": content, "sha256": saved_sha}
            self.assertEqual((saved["result"]["document"], reopened["document"]), (exact_document,) * 2)
            self.assertEqual(request("editor-conversations"), {"conversations": []})
            conversation = request("editor-conversation-new", agent_id=PLOT_ARCHITECT, title="Pacing")["conversation"]
            self.assertEqual((conversation["agent_id"], conversation["title"]), (PLOT_ARCHITECT, "Pacing"))
            self.assertEqual(request("editor-conversations"), {"conversations": [conversation]})
            self.assertEqual(request("editor-conversation-read", conversation_id=conversation["id"]),
                             {"conversation": conversation, "turns": [], "pending": None})
            self.assertEqual(request("editor-conversation-revision", path=path), {"sha256": saved_sha, "lines": 1800})
            def history(**filters):
                return request("editor-history-list", **({"conversation_id": None, "agent_id": None,
                               "activity": None, "limit": 50, "before": None} | filters))

            self.assertEqual((history()["entries"], history()["has_records"]), ([], False))

            stale = request("editor-save", path=path, expected_sha256=old_sha, buffer="stale replacement")
            self.assertEqual((stale["status"], stale["document"]), ("stale", exact_document), stale)
            for action, context in (
                ("editor-review", {}),
                ("editor-conversation-review", {"conversation_id": conversation["id"], "prior_review_id": "a" * 32}),
            ):
                review = request(action, agent_id=PLOT_ARCHITECT, path=path, expected_sha256=old_sha,
                                 sources=[], line_range={"start": 1, "end": 2}, **context)
                self.assertEqual((review["status"], review["advice"], review["document"]), ("stale", None, None), review)
            with mock.patch.object(desktop, "_REQUEST_LIMIT", 512):
                oversized = frame("oversize", "editor-save", path=path, expected_sha256=saved_sha,
                                  buffer="x" * (desktop._DRAIN_CHUNK + 1024))
                rejected, following = exchange(oversized, frame("follow", "state"))
            self.assertEqual(rejected, {"id": "oversize", "ok": False,
                                       "error": "데스크톱 요청이 메시지 크기 제한을 초과했습니다."})
            self.assertEqual((following["id"], following["ok"], following["state"]["session"]), ("follow", True, "proof"))
            self.assertEqual((git("rev-parse", "HEAD"), index.read_bytes(), document.read_bytes()), saved_snapshot)

            self._assert_graphical_outline_help(request, exchange, frame, path, worktree)
            self.assertEqual((git("rev-parse", "HEAD"), index.read_bytes(), document.read_bytes()), saved_snapshot)
            outline_entries = history(agent_id=PLOT_ARCHITECT, limit=200)["entries"]
            self.assertEqual({entry["activity"] for entry in outline_entries},
                             {"outline_guide", "outline_review", "outline_placement", "outline_edit",
                              "outline_transform", "outline_applied-review"})
            guide = next(entry for entry in reversed(outline_entries) if entry["activity"] == "outline_guide")
            detail = request("editor-history-read", record_id=guide["record_id"])
            self.assertIn("다음에는 어떤 장면을 보았나요?", json.dumps(detail["transcript"], ensure_ascii=False))
            self.assertEqual(guide["timeout_seconds"], 173)
            self.assertGreaterEqual(guide["elapsed_seconds"], 0)
            self.assertTrue(all(row["group_id"] == guide["group_id"] for row in
                                history(conversation_id=guide["group_id"])["entries"]))
            remembered = self._assert_graphical_session_history(lobby._session, request, exchange, frame, history,
                                                                conversation["id"], path, saved_sha)

            preview = request("commit-preview", paths=[path], message="Save the outline")
            self.assertEqual([item["path"] for item in preview["paths"]], [path])
            self.assertEqual(preview["paths"][0]["after_sha256"], saved_sha)
            diff = preview["diff"]
            self.assertTrue(diff.startswith(f"--- a/{path}\n+++ b/{path}\n"))
            added_text = "".join(line[1:] + "\n" for line in diff.split("\n")[2:] if line.startswith("+"))
            self.assertEqual(added_text, content)
            confirmed = request("commit-confirm", preview_id=preview["preview_id"])
            self.assertEqual(confirmed["status"], "awaiting_decision", confirmed)
            self.assertTrue(confirmed["warnings"])
            final = request("commit-decide", pending_id=confirmed["pending_id"], choice="ignore")
            self.assertEqual((final["status"], final["request_id"]),
                             ("awaiting_commit_confirmation", confirmed["request_id"]), final)
            self.assertNotEqual(final["pending_id"], confirmed["pending_id"])
            self.assertEqual((git("rev-parse", "HEAD"), index.read_bytes(), document.read_bytes()), saved_snapshot)
            for old_action, arguments in (
                ("commit-confirm", {"preview_id": preview["preview_id"]}),
                ("commit-decide", {"pending_id": confirmed["pending_id"], "choice": "ignore"}),
            ):
                self.assertEqual(request(old_action, **arguments)["status"], "stale")
            cancelled = request("commit-finish-confirmation", pending_id=final["pending_id"], approved=False)
            self.assertEqual(cancelled["status"], "cancelled", cancelled)
            replay = request("commit-finish-confirmation", pending_id=final["pending_id"], approved=True)
            self.assertEqual(replay["status"], "stale", replay)
            self.assertEqual((git("rev-parse", "HEAD"), index.read_bytes(), document.read_bytes()), saved_snapshot)
            waiting_ids = self._assert_graphical_advice_waiting(request, exchange, frame, path)
            detached, = exchange(frame("detach", "back"))
            self.assertEqual((detached["ok"], detached["state"]["session"]), (True, None))
            with contextlib.closing(desktop._DesktopLobby(worktree, None)) as lobby:
                attached, = exchange(frame("linked-start", "state"))
                self.assertEqual((attached["ok"], attached["state"]["session"]), (True, "proof"))
                self.assertEqual(attached["state"]["timeoutSeconds"], 173)
                self.assertEqual(request("advice-settings")["timeoutSeconds"], 173)
                self.assertEqual(request("editor-open", mode=path, path=None)["document"], exact_document)
                self.assertEqual(request("editor-advice-list"), {"requests": []})
                old, = exchange(frame("old-advice-request", "editor-advice-poll", request_id=waiting_ids[0]))
                self.assertFalse(old["ok"], old)
                self.assertEqual(request("editor-history-read", record_id=remembered["entry"]["record_id"]), remembered)
                legacy = next(entry for entry in history(conversation_id=conversation["id"])["entries"]
                              if entry["sequence"] is None)
                historical = request("editor-history-read", record_id=legacy["record_id"])
                metadata = {row["label"]: row["value"] for row in historical["execution_metadata"]}
                for label in ("요청한 제공자(Story)", "요청한 모델", "요청한 추론 수준", "응답 제한 시간", "로컬 소요 시간(호출)"):
                    self.assertEqual(metadata[label], "미확인")
                self._assert_graphical_file_authentication(lobby._session, worktree, request, exchange, frame, history)
                self._assert_graphical_advice_authentication(lobby._session, document, path, exchange, frame, history)
            self.assertEqual((provider.call_count, find_codex.call_count), (0, 0))
            self._assert_writing_advice_catalog(root, worktree)

    def _assert_graphical_file_authentication(self, session, worktree, request, exchange, frame, history):
        from threading import Event, get_ident
        from time import monotonic, sleep

        from story_writing_agents import writing_advisory_host, writing_session
        from story_writing_agents.advisory_native_read import antigravity
        from story_writing_agents.advisory_provider import AdvisoryProviderAuthenticationRequired
        from story_writing_agents.agents import LEAD_ORCHESTRATOR
        from story_writing_agents.writing_codex_path import LocalPathIdentity

        owner = get_ident()
        completed_login, login_closed = Event(), Event()
        attempts, submissions, browser_threads, replies = [], [], [], []
        code = "synthetic-file-login-code"
        path, body = "manuscript/part-01/file-login.md", "Saved after a fresh warning.\n"
        target = worktree / path

        async def explain(invocation, *, user_request, on_submit, observer, **options):
            self.assertEqual(get_ident(), owner)
            self.assertEqual((options["model"], options["effort"]), ("gemini-4-hydrogen", "low"))
            self.assertTrue(options["public_no_tools"])
            attempts.append(user_request)
            if not completed_login.is_set():
                raise AdvisoryProviderAuthenticationRequired("Synthetic Google sign-in", before_submit=True)
            with invocation:
                invocation._bind_stream()
                on_submit()
                observer("turn_submit_attempt", {})
                observer("prompt", {"text": user_request})
                observer("turn_started", {"turn_id": "file-lead-fixture"})
                submissions.append(user_request)
                invocation._record_native_outcome(success=True)
            return antigravity.AntigravityAcpAdviceResult({"response_text": "Check the prerequisites."}, ())

        async def google_login(executable, *, open_browser, request_code):
            self.assertEqual(executable, location.path)
            browser_threads.append(get_ident())
            try:
                self.assertEqual(await request_code(), code)
                completed_login.set()
            finally:
                login_closed.set()

        def dispatch(action, *, ok=True, **data):
            reply, = exchange(frame(action, action, **data))
            replies.append(reply)
            self.assertIs(reply["ok"], ok, reply)
            return reply.get("result")

        def poll(operation, state="running", status=None):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                result = dispatch("editor-command-poll", operation_id=operation)
                if result["state"] == state and result.get("authentication", {}).get("status") == status:
                    return result
                sleep(0.01)
            self.fail(f"File request did not reach {state}/{status}: {result}")

        profiles, languages = session._profiles, session._languages
        lead = replace(profiles[LEAD_ORCHESTRATOR], provider="antigravity", model="gemini-4-hydrogen", effort="low")
        with tempfile.NamedTemporaryFile() as executable:
            location = LocalPathIdentity.capture(Path(executable.name), directory=False)
            with (
                mock.patch.object(writing_session, "find_story_antigravity", return_value=location),
                mock.patch.object(writing_advisory_host, "find_story_antigravity", return_value=location),
                mock.patch.object(antigravity, "run_antigravity_acp_advice", side_effect=explain),
                mock.patch.object(antigravity, "run_antigravity_browser_login", side_effect=google_login),
            ):
                session.update_advice_settings({**profiles, LEAD_ORCHESTRATOR: lead}, languages)
                try:
                    opened = dispatch("editor-save", path=path, expected_sha256=None, buffer=body)
                    self.assertEqual((opened["status"], opened["state"]), ("command_pending", "running"))
                    operation = opened["operation_id"]
                    self.assertEqual(poll(operation, status="required")["authentication"]["provider"], "antigravity")
                    dispatch("editor-save", ok=False, path=path, expected_sha256=None, buffer="Duplicate")
                    self.assertEqual((len(attempts), browser_threads, submissions), (1, [], []))
                    self.assertFalse(target.exists())
                    dispatch("editor-command-sign-in", operation_id=operation)
                    poll(operation, status="code_required")
                    dispatch("editor-command-sign-in-code", operation_id=operation, code=code)
                    finished = poll(operation, state="settled", status="authenticated")
                    self.assertEqual(dispatch("editor-command-poll", operation_id=operation), finished)
                    warning = finished["result"]
                    self.assertEqual((warning["status"], warning["advisory_text"]),
                                     ("awaiting_decision", "Check the prerequisites."))
                    self.assertTrue(warning["warnings"])
                    self.assertFalse(target.exists())
                    self.assertEqual(attempts, submissions * 2)
                    self.assertEqual(len(submissions), 1)
                    pending = warning["pending_id"]
                    saved = request("editor-decide", pending_id=pending, choice="ignore")
                    self.assertEqual((saved["status"], saved["request_id"]), ("completed", warning["request_id"]))
                    self.assertEqual(target.read_bytes(), body.encode())
                    self.assertEqual(request("editor-decide", pending_id=pending, choice="ignore")["status"], "stale")
                    log = history(activity="workflow_advice", limit=1)["entries"][0]
                    self.assertEqual(log["command_id"], warning["request_id"])
                    detail = request("editor-history-read", record_id=log["record_id"])
                    self.assertNotIn(code, json.dumps((replies, detail, attempts)))

                    completed_login.clear()
                    login_closed.clear()
                    second = dispatch("editor-save", path=path, expected_sha256=sha256(body.encode()).hexdigest(),
                                      buffer="Cancelled replacement")["operation_id"]
                    self.assertNotEqual(second, operation)
                    poll(second, status="required")
                    dispatch("editor-command-sign-in", operation_id=second)
                    poll(second, status="code_required")
                    dispatch("editor-command-cancel", operation_id=second)
                    cancelled = poll(second, state="cancelled", status="stopped")
                    self.assertEqual(cancelled["result"]["status"], "cancelled")
                    self.assertTrue(login_closed.is_set())
                    dispatch("editor-command-sign-in-code", ok=False, operation_id=second, code=code)
                    self.assertEqual((len(attempts), len(submissions), len(browser_threads)), (3, 1, 2))
                    self.assertTrue(all(thread != owner for thread in browser_threads))
                    self.assertEqual(target.read_bytes(), body.encode())
                    self.assertNotIn(code, json.dumps(replies))
                finally:
                    session.update_advice_settings(profiles, languages)

    def _assert_graphical_advice_authentication(self, session, document, path, exchange, frame, history):
        import asyncio
        from threading import Event
        from time import monotonic, sleep

        from story_writing_agents import writing_advisory_host, writing_session
        from story_writing_agents.advisory_native_read import antigravity
        from story_writing_agents.advisory_provider import AdvisoryProviderAuthenticationRequired
        from story_writing_agents.writing_codex_path import LocalPathIdentity

        approval_received, finish_login = Event(), Event()
        late_approval = Event()
        attempts, writes, replies = [], [], []
        code = "synthetic-advice-login-code"
        held_question, uncertain_question = "Advice held during sign-in", "Advice with uncertain delivery"
        saved = document.read_bytes()

        async def advise(_invocation, *, user_request, on_submit, **options):
            question = json.loads(user_request)["question"]
            attempts.append((question, options["model"], options["effort"]))
            if question == uncertain_question:
                on_submit()
                writes.append(question)
            raise AdvisoryProviderAuthenticationRequired("Synthetic sign-in request", before_submit=True)

        async def google_login(_executable, *, open_browser, request_code):
            self.assertEqual(await request_code(), code)
            approval_received.set()
            try:
                while not finish_login.is_set():
                    await asyncio.sleep(0.01)
            except asyncio.CancelledError:
                # An external approval can arrive after the client withdrew this request.
                late_approval.set()

        def dispatch(action, /, *, ok=True, **data):
            reply, = exchange(frame(action, action, **data))
            replies.append(reply)
            self.assertIs(reply["ok"], ok, reply)
            return reply.get("result")

        def start(question):
            return dispatch("editor-advice-start", action="editor-ask", document_path=path, arguments={
                "agent_id": PLOT_ARCHITECT, "question": question, "sources": [], "mode": None,
            })["request_id"]

        def poll(request_id, *, state="sending", authentication=None):
            deadline = monotonic() + 5
            while monotonic() < deadline:
                result = dispatch("editor-advice-poll", request_id=request_id)
                if result["state"] == state and (
                    result.get("authentication", {}).get("status") == authentication
                ):
                    return result
                if result["state"] in {"completed", "failed", "cancelled"}:
                    break
                sleep(0.01)
            self.fail(f"Advice did not reach {state}/{authentication}: {result}")

        def hold_for_google(question):
            approval_received.clear()
            finish_login.clear()
            request_id = start(question)
            self.assertFalse(poll(request_id, authentication="required")["accepted"])
            dispatch("editor-advice-sign-in", request_id=request_id)
            poll(request_id, authentication="code_required")
            dispatch("editor-advice-sign-in-code", request_id=request_id, code=code)
            self.assertTrue(approval_received.wait(5))
            return request_id

        profiles, languages = session._profiles, session._languages
        model = "gemini-4-hydrogen"
        plot = replace(profiles[PLOT_ARCHITECT], provider="antigravity", model=model, effort="low")
        with tempfile.NamedTemporaryFile() as executable:
            location = LocalPathIdentity.capture(Path(executable.name), directory=False)
            with (
                mock.patch.object(writing_session, "find_story_antigravity", return_value=location),
                mock.patch.object(writing_advisory_host, "find_story_antigravity", return_value=location),
                mock.patch.object(antigravity, "run_antigravity_acp_advice", side_effect=advise),
                mock.patch.object(antigravity, "run_antigravity_browser_login", side_effect=google_login) as login,
            ):
                session.update_advice_settings({**profiles, PLOT_ARCHITECT: plot}, languages)
                try:
                    held = hold_for_google(held_question)
                    session.update_advice_settings({**profiles, PLOT_ARCHITECT: replace(plot, effort="high")}, languages)
                    finish_login.set()
                    stale = poll(held, state="failed", authentication="authenticated")
                    self.assertEqual((stale["outcome"]["status"], stale["outcome"]["advice"]), ("stale", None))
                    self.assertEqual((attempts, writes), ([(held_question, model, "low")], []))
                    self.assertEqual(document.read_bytes(), saved)

                    uncertain = start(uncertain_question)
                    failed = poll(uncertain, state="failed")
                    self.assertFalse(failed["accepted"])
                    self.assertIsNone(failed["outcome"]["advice"])
                    self.assertIn("자동 재개하지 않았습니다", failed["outcome"]["message"])
                    dispatch("editor-advice-sign-in", ok=False, request_id=uncertain)
                    self.assertEqual(poll(uncertain, state="failed")["outcome"], failed["outcome"])
                    self.assertEqual(attempts, [(held_question, model, "low"), (uncertain_question, model, "high")])
                    self.assertEqual(writes, [uncertain_question])
                    login.assert_awaited_once()
                    self.assertEqual(document.read_bytes(), saved)
                    entries = history(activity="ask", limit=2)["entries"]
                    self.assertEqual({entry["display_title"] for entry in entries}, {held_question, uncertain_question})
                    details = [dispatch("editor-history-read", record_id=entry["record_id"]) for entry in entries]

                    cancelled_question = "Withdraw the request before Google responds"
                    cancelled = hold_for_google(cancelled_question)
                    dispatch("editor-advice-cancel", request_id=cancelled)
                    cancelled_result = poll(cancelled, state="cancelled", authentication="stopped")
                    self.assertTrue(late_approval.is_set())
                    self.assertIsNone(cancelled_result["outcome"]["advice"])
                    dispatch("editor-advice-sign-in-code", ok=False, request_id=cancelled, code=code)

                    replacement_question = "A different request after withdrawal"
                    replacement = hold_for_google(replacement_question)
                    self.assertNotEqual(replacement, cancelled)
                    late_approval.clear()
                    detached, = exchange(frame("leave-advice", "back"))
                    self.assertEqual((detached["ok"], detached["state"]["session"]), (True, None))
                    self.assertTrue(late_approval.is_set())
                    dispatch("editor-advice-sign-in-code", ok=False, request_id=replacement, code=code)
                    reopened, = exchange(frame("reopen-advice", "open-session", name=session.session_id))
                    self.assertEqual((reopened["ok"], reopened["state"]["session"]), (True, session.session_id))
                    self.assertEqual(dispatch("editor-advice-list"), {"requests": []})
                    self.assertEqual(attempts[-2:], [(cancelled_question, model, "high"),
                                                     (replacement_question, model, "high")])
                    self.assertEqual((len(attempts), writes, login.await_count), (4, [uncertain_question], 3))
                    self.assertEqual(document.read_bytes(), saved)
                    retired = history(activity="ask", limit=2)["entries"]
                    self.assertEqual({entry["display_title"] for entry in retired},
                                     {cancelled_question, replacement_question})
                    self.assertEqual({entry["status"] for entry in retired}, {"cancelled"})
                    details.extend(dispatch("editor-history-read", record_id=entry["record_id"]) for entry in retired)
                    self.assertNotIn(code, json.dumps((replies, details, attempts)))
                finally:
                    finish_login.set()

    def _assert_graphical_provider_auth(self, request, exchange, frame):
        from time import monotonic, sleep
        from story_writing_agents import writing_desktop_auth
        from story_writing_agents.writing_codex_path import LocalPathIdentity

        provider = {"provider": "antigravity"}
        identity = LocalPathIdentity.capture(Path(sys.executable).resolve(), directory=False)
        calls = []

        class GoogleLogin:
            async def browser_login(self, executable, *, open_browser, request_code):
                calls.append(executable)
                open_browser("https://accounts.google.com/")
                calls.append(await request_code())

        def until_status(expected, *, selected_provider="antigravity"):
            deadline = monotonic() + 5
            while (result := request("provider-auth", provider=selected_provider))["status"] != expected:
                if monotonic() >= deadline:
                    self.fail(f"Expected {expected}: {result}")
                sleep(0.01)
            return result

        with (
            mock.patch.object(writing_desktop_auth, "_find_antigravity", return_value=identity),
            mock.patch.object(writing_desktop_auth, "resolve_advisory_provider", return_value=GoogleLogin()),
            mock.patch.object(writing_desktop_auth, "open_login_browser") as browser,
            mock.patch.object(writing_desktop_auth, "_antigravity_status",
                              side_effect=[("unauthenticated", None), ("authenticated", "fixture-generation")]) as status,
            mock.patch.object(writing_desktop_auth, "_antigravity_generation", return_value="fixture-generation") as generation,
        ):
            request("provider-auth-refresh", **provider)
            self.assertIsNone(until_status("unauthenticated")["pending"])
            browser.assert_not_called()
            request("provider-auth-start", **provider)
            attempt = until_status("code_required")["pending"]
            rejected, = exchange(frame("wrong-token", "provider-auth-code",
                                       **provider, token="expired", code="fixture-code"))
            self.assertEqual(set(rejected), {"id", "ok", "error"})
            self.assertFalse(rejected["ok"])
            self.assertNotIn("fixture-code", rejected["error"])
            request("provider-auth-cancel", **provider, token=attempt)
            cancelled = until_status("cancelled")
            self.assertEqual((cancelled["pending"], cancelled["attempt"]), (None, attempt))
            self.assertEqual(calls, [identity.path])
            request("provider-auth-start", **provider)
            next_attempt = until_status("code_required")["pending"]
            self.assertNotEqual(next_attempt, attempt)
            request("provider-auth-code", **provider, token=next_attempt, code="fixture-code")
            connected = until_status("authenticated")
            self.assertEqual((connected["pending"], connected["attempt"]), (None, next_attempt))
            self.assertEqual(calls, [identity.path, identity.path, "fixture-code"])
            self.assertEqual((browser.call_count, status.await_count), (2, 2))
            generation.return_value = "changed-generation"
            self.assertEqual(request("provider-auth", **provider)["status"], "indeterminate")
            self.assertEqual(status.await_count, 2)
            self.assertEqual(request("provider-auth", provider="codex")["status"], "indeterminate")

        with mock.patch.object(writing_desktop_auth, "_auth_worker", return_value=ProviderAuthState.AUTHENTICATED):
            first = request("provider-auth-start", provider="codex")["attempt"]
            connected = until_status("authenticated", selected_provider="codex")
            self.assertEqual((connected["pending"], connected["attempt"]), (None, first))
            second = request("auth-start")["pending"]
            self.assertNotEqual(second, first)
            connected = until_status("authenticated", selected_provider="codex")
            self.assertEqual((connected["pending"], connected["attempt"]), (None, second))
            lobby_status = request("auth")
            self.assertNotIn("attempt", lobby_status)

    def _assert_graphical_session_history(self, session, request, exchange, frame, history, conversation, path, digest):
        from asyncio import CancelledError
        from story_writing_agents.advisory_native_read import NativeReadReceipt
        from story_writing_agents.writing_advice import AdviceMessage, AdvicePurpose, WritingAdviceService
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents import writing_history
        from story_writing_agents.writing_artifacts import ArtifactLineRange
        from story_writing_agents.writing_request_progress import reasoning_activity_observer, request_progress_observer

        prior = {"purpose": "specialist_answer", "question": "Earlier question", "mode": None, "sources": []}
        fingerprint = sha256(json.dumps(prior, sort_keys=True).encode("utf-8")).hexdigest()
        with session._advisory_history.claim(conversation, PLOT_ARCHITECT, "a" * 32, fingerprint, request=prior) as claim:
            claim.mark_submitted()
            claim.finish(prior, {"text": "Earlier answer", "read_sources": []})
        legacy, = history(conversation_id=conversation)["entries"]
        self.assertEqual((legacy["started_label"], legacy["recording_label"], legacy["has_exchange"]),
                         ("시간 알 수 없음", "이전 형식의 세부 정보 없음", False))
        legacy_detail = request("editor-history-read", record_id=legacy["record_id"])
        self.assertFalse(legacy_detail["events"])
        self.assertEqual((legacy_detail["model_exchanges"], legacy_detail["execution_events"]), ([], []))
        legacy_metadata = {row["label"]: row["value"] for row in legacy_detail["execution_metadata"]}
        older, = request("editor-conversation-read", conversation_id=conversation)["turns"]
        unknown = dict.fromkeys(("model", "effort", "elapsed", "input_tokens", "output_tokens"), "미확인")
        self.assertEqual((older['response_text'], older['response_metadata']), ('Earlier answer', unknown))
        self.assertEqual([section for section in legacy_detail["transcript"] if "response_metadata" in section],
                         [{"label": "표시된 응답", "text": "Earlier answer", "response_metadata": unknown}])
        for label in ("요청한 제공자(Story)", "요청한 모델", "요청한 추론 수준", "응답 제한 시간", "로컬 소요 시간(호출)", "마지막으로 보고된 스레드 모델"):
            self.assertEqual(legacy_metadata[label], "미확인")
        no_match = history(conversation_id=conversation, activity="review")
        self.assertEqual((no_match["entries"], no_match["has_records"]), ([], True))

        raw = "<script>alert('literal')</script>\n한글"
        request_body = '{"task":["한글",{"action":"review"}],"draft":"[1,2]"}'
        prompt = json.dumps({"user_request": request_body, "approved_sources": [], "read_ids": []}, ensure_ascii=False)
        schema = {"type": "object", "properties": {"answer": {"type": "array"}}}
        completed = '{"message":"Completed fixture title","answer":["한글",{"number":12345678901234567890}]}'
        fragments = ('{"message":"Completed fixture title","answer":', '["한글",{"number":12345678901234567890}]}')
        partial_fragments = ('{"message":"Partial fixture title","pending":[1,{"message":"한글 ', r'\"unfinished')
        deep_array = "[" * 100 + ",".join(["0"] * 1000) + "]" * 100
        selected = {"path": path, "sha256": digest, "line_range": [1, 1], "selected_sha256": "e" * 64,
                    "execution_id": "fixture-execution", "read_id": "fixture-read"}
        receipt = NativeReadReceipt("fixture-call", "fixture-read", path, ArtifactLineRange(1, 1), False,
                                    digest, "e" * 64, 5, "fixture-execution")
        lost = True
        retired_observer = None
        retired_progress = None

        async def advise(_service, arguments, *, turn=None, observer=None):
            nonlocal lost, retired_observer, retired_progress
            limit = _service._bindings[arguments.agent_id].timeout_seconds
            if arguments.question == "Deadline" and limit == 300:
                if observer is not None:
                    observer("prompt", {"text": arguments.question})
                if turn is not None:
                    turn.on_submit()
                raise AdvisoryResponseTimeout(limit)
            self.assertEqual(limit, 173)
            if arguments.question == "Selected only":
                raise OSError("Fixture before provider")
            if turn is not None:
                turn.on_submit()
            if observer is not None:
                if arguments.question == "Retry this" and not lost:
                    observer("instructions", {"text": "Role instructions supplied", "inherited": False})
                elif arguments.question == "Healthy":
                    observer("instructions", {"text": "Existing role instructions", "inherited": True})
                    observer("instructions", {"text": "Unconfirmed instruction provenance"})
                observer("turn_submit_attempt", {"thread_id": "fixture-thread", "call_id": "fixture-answer-call"})
                if arguments.question == "Retry this" and not lost:
                    observer("prompt", {"text": prompt, "schema": schema})
                elif arguments.question == "Healthy":
                    observer("prompt", {"text": '{"user_request":"{invalid"}'})
                else:
                    observer("prompt", {"text": arguments.question})
            if arguments.question == "Retry this" and lost:
                lost = False
                retired_observer = reasoning_activity_observer()
                self.assertIsNotNone(retired_observer)
                retired_observer()
                retired_progress = request_progress_observer()
                retired_progress.append_reasoning_summary("Transient fixture summary")
                raise RuntimeError("Fixture connection loss")
            if arguments.question == "Retry this":
                retired_observer()
                self.assertFalse(retired_progress.append_reasoning_summary("Late stale summary"))
            if arguments.question in {"Incomplete", "Interrupt", "Timed out"}:
                activity = reasoning_activity_observer()
                self.assertIsNotNone(activity)
                activity()
                activity()
                request_progress_observer().append_reasoning_summary("Transient fixture summary")
                if arguments.question == "Timed out":
                    raise TimeoutError("Fixture provider timeout")
            if observer is not None:
                observer("turn_started", {"thread_id": "fixture-thread", "turn_id": "fixture-turn"})
                observer("thread_configuration", {"source": "thread/start", "thread_id": "fixture-thread",
                                                  "model": "reported-model", "model_provider": "reported-provider", "effort": None})
                observer("model_rerouted", {"source": "model/rerouted", "thread_id": "fixture-thread", "turn_id": "fixture-turn",
                                           "from_model": "reported-model", "to_model": "fallback-model"})
                observer("host_snapshot", {"path": path, "sha256": digest, "line_range": [1, 1]})
                observer("tool_return", {**selected, "status": "returned", "output": "Observed source"})
                observer("tool_return", {**selected, "read_id": "other-read", "status": "returned", "output": "Undelivered"})
                observer("source_delivery", {**selected, "response_id": "fixture-delivery"})
                observer("raw_response", {"text": raw})
                if arguments.question == "Retry this":
                    observer("response_usage", {"provider": "codex", "call_id": "fixture-answer-call",
                             "thread_id": "fixture-thread", "turn_id": "fixture-turn",
                             "input_tokens": 124_560, "output_tokens": 0})
                    observer("agent_message_delta", {"item_id": "answer", "text": fragments[0], "partial": True})
                    observer("agent_message_delta", {"item_id": "partial", "text": partial_fragments[0], "partial": True})
                    observer("tool_call", {"name": "fixture-read", "call_id": "fixture-tool", "arguments": '[{"action":"read"}]'})
                    observer("tool_result", {"call_id": "fixture-tool", "output": '{"result":"Observed"}'})
                    observer("agent_message_delta", {"item_id": "answer", "text": fragments[1], "partial": True})
                    observer("agent_message_delta", {"item_id": "partial", "text": partial_fragments[1], "partial": True})
                    observer("agent_message_delta", {"item_id": "invalid-partial", "text": '[1,2]{"pending":', "partial": True})
                    observer("agent_message_delta", {"item_id": "invalid-closing", "text": '{"answer":1]],"score":2e', "partial": True})
                    observer("raw_response", {"item_id": "answer", "text": completed})
                    observer("agent_message", {"item_id": "commentary", "text": '{"unfinished":', "phase": "commentary"})
                    observer("agent_message", {"item_id": "array", "text": r'[1.2300e+04,-0,{"value":"\uD55C"}]', "phase": "commentary"})
                    observer("agent_message_delta", {"item_id": "bad id", "text": "a", "partial": True})
                    observer("agent_message_delta", {"item_id": "bad id", "text": "b", "partial": True})
                    observer("agent_message", {"item_id": "bad id", "text": "ab"})
                    observer("agent_message_delta", {"item_id": "ambiguous", "text": "part", "partial": True})
                    observer("agent_message", {"item_id": "ambiguous", "text": "first\n\x1b" + "x" * 200})
                    observer("agent_message", {"item_id": "ambiguous", "text": "second"})
                    observer("agent_message_delta", {"text": "unidentified\n\x1b" + "x" * 200, "partial": True})
                    observer("outcome", {"stage": "provider_turn", "status": "completed"})
                    observer("outcome", {"stage": "turn", "status": "completed"})
                if arguments.question == "Healthy":
                    observer("agent_message_delta", {"item_id": "crossed", "text": "before", "partial": True})
                    observer("turn_started", {"turn_id": "fixture-second"})
                    observer("agent_message_delta", {"item_id": "crossed", "text": "after", "partial": True})
                    observer("raw_response", {"item_id": "crossed", "text": "complete"})
                    observer("agent_message", {"item_id": "expanded", "text": deep_array})
                    observer("outcome", {"stage": "turn", "status": "failed"})
                if arguments.question in {"Incomplete", "Interrupt"}:
                    observer("recording_error", {"stage": "copy", "kind": "tool_result"})
            if arguments.question == "Interrupt":
                raise CancelledError
            if arguments.question == "Retry this":
                return AdviceMessage(PLOT_ARCHITECT, AdvicePurpose.SPECIALIST_ANSWER, raw, (receipt,), (receipt,))
            return AdviceMessage(PLOT_ARCHITECT, AdvicePurpose.SPECIALIST_ANSWER, raw)

        def ask(question, *, observed=False, **fields):
            action = "editor-conversation-ask" if "conversation_id" in fields else "editor-ask"
            identifier = f"advice-{question}" + ("-retry" if "retry_of_request_id" in fields else "")
            replies = exchange(frame(identifier, action, agent_id=PLOT_ARCHITECT, question=question,
                                     sources=[path], mode=None, **fields), frame("after-advice", "state"))
            *progress, reply, following = replies
            self.assertEqual(len(progress), 2 if observed else 0)
            if observed:
                self.assertEqual([(value["id"], value["progress"]) for value in progress],
                                 [(identifier, "request_progress")] * 2)
                self.assertEqual([value["snapshot"]["reasoning_summary"] for value in progress],
                                 ["", "Transient fixture summary"])
                for value in progress:
                    self.assertEqual(value["snapshot"]["activity"], "Reasoning observed")
                    self.assertTrue(value["snapshot"]["reasoning_observed"])
                    self.assertGreaterEqual(value["snapshot"]["elapsed_seconds"], 0)
            self.assertEqual((reply["id"], reply["ok"], following["id"], following["ok"]),
                             (identifier, True, "after-advice", True))
            self.assertNotIn("progress", reply)
            self.assertNotIn("progress", following)
            return reply["result"]

        async def explain(_service, _warnings, *, observer=None):
            from story_writing_agents.agents import LEAD_ORCHESTRATOR
            self.assertEqual(_service._bindings[LEAD_ORCHESTRATOR].timeout_seconds, 173)
            if observer is not None:
                observer("thread_configuration", {"source": "thread/start", "thread_id": "lead-thread",
                                                  "model": "lead-model", "effort": "medium"})
                observer("turn_submit_attempt", {"thread_id": "lead-thread", "call_id": "fixture-lead-call"})
                observer("turn_started", {"thread_id": "lead-thread", "turn_id": "lead-turn"})
                observer("response_usage", {"provider": "codex", "call_id": "fixture-lead-call",
                         "thread_id": "lead-thread", "turn_id": "lead-turn", "input_tokens": 1_000_999})
                observer("recording_error", {"stage": "copy", "kind": "tool_result"})
            return AdviceMessage(LEAD_ORCHESTRATOR, AdvicePurpose.WORKFLOW_ADVICE, "Review missing sections.")

        with (mock.patch.object(WritingAdviceService, "explain", explain),
              mock.patch.object(writing_history, "monotonic", side_effect=[20.0, 20.0])):
            warning = request("editor-open", mode="core_documents/part_outlines.md", path=None)
            self.assertEqual((warning["status"], warning["history_warnings"][0]["code"]), ("awaiting_decision", "incomplete"))
            lead_metadata = {"model": "lead-model", "effort": "medium", "elapsed": "0초",
                             "input_tokens": "1.000M", "output_tokens": "미확인"}
            self.assertEqual(warning["advice"]["response_metadata"], lead_metadata)
            lead, = history(activity="workflow_advice")["entries"]
            self.assertEqual(lead["activity_label"], "총괄 경고")
            self.assertEqual(lead["timeout_seconds"], 173)
            self.assertGreaterEqual(lead["elapsed_seconds"], 0)
            cancelled = request("editor-decide", pending_id=warning["pending_id"], choice="cancel")
            self.assertEqual((cancelled["status"], cancelled["history_warnings"]), ("cancelled", []))
            self.assertIsNone(cancelled["advice"])
            lead_detail = request("editor-history-read", record_id=lead["record_id"])
            self.assertEqual([section["response_metadata"] for section in lead_detail["transcript"]
                              if "response_metadata" in section], [lead_metadata])
            decision = lead_detail["disposition"]
            self.assertEqual((decision["choice"], decision["command_status"]), ("cancel", "cancelled"))

        with mock.patch.object(WritingAdviceService, "advise", advise):
            failed = ask("Selected only")
            self.assertEqual((failed["status"], failed["advice"]), ("failed", None))
            entry, = history(activity="ask", limit=1)["entries"]
            detail = request("editor-history-read", record_id=entry["record_id"])
            self.assertFalse(any("response_metadata" in section for section in detail["transcript"]))
            self.assertFalse(detail["model_exchanges"])
            self.assertEqual(detail["execution_events"], detail["events"])
            self.assertEqual([item["label"] for item in detail["reference_evidence"]], ["선택한 참고 자료"])
            self.assertEqual((entry["transmission_label"], entry["acceptance_label"]), ("미전송", "해당 없음"))
            missing = {row["label"]: row["value"] for row in detail["execution_metadata"]}
            self.assertEqual(missing["요청한 모델"], "제공자 기본값(요청됨)")
            for label in ("마지막으로 보고된 스레드 모델", "마지막으로 보고된 스레드 모델 제공자", "마지막으로 보고된 스레드 추론 수준"):
                self.assertEqual(missing[label], "미확인")
            self.assertEqual(ask("Retry this", observed=True, conversation_id=conversation)["status"], "failed")
            pending = request("editor-conversation-read", conversation_id=conversation)["pending"]
            self.assertTrue(pending["request_id"])
            with mock.patch.object(writing_history, "monotonic", side_effect=[10.0, 18.43]):
                retried = ask("Retry this", conversation_id=conversation, retry_of_request_id=pending["request_id"])
            self.assertEqual((retried["status"], retried["history_warnings"]), ("completed", []))
            metadata = {"model": "fallback-model", "effort": "미확인", "elapsed": "8.4초",
                        "input_tokens": "124,560", "output_tokens": "0"}
            self.assertEqual(retried["advice"]["response_metadata"], metadata)
            self.assertEqual(retried["recorded_advice"]["response_metadata"], metadata)
            receipt_scope = {"request_id": retried["recorded_advice"]["request_id"],
                             "conversation_id": conversation, "agent_id": PLOT_ARCHITECT}
            with mock.patch.object(session, "read_history", wraps=session.read_history) as read_history:
                restored = request("editor-conversation-read", conversation_id=conversation)["turns"]
                read_history.assert_not_called()
                rejected, = exchange(frame("other-role-evidence", "editor-advice-evidence",
                                            **(receipt_scope | {"agent_id": "other-role"})))
                self.assertFalse(rejected["ok"])
                read_history.assert_not_called()
                evidence = request("editor-advice-evidence", **receipt_scope)
                read_history.assert_called_once()
            retry_turn, = [turn for turn in restored if turn["request_id"] == receipt_scope["request_id"]]
            self.assertEqual((retry_turn["response_text"], retry_turn["response_metadata"]), (raw, metadata))
            source = {"path": path, "line_range": {"start": 1, "end": 1}, "source_sha256": digest}
            self.assertEqual(retry_turn["cited_sources"], [source])
            self.assertEqual(evidence, {"read_sources": [source | {"evidence": "model_delivery"}],
                                        "cited_sources": [source | {"evidence": "model_delivery"}]})
            entry, = history(conversation_id=conversation, limit=1)["entries"]
            self.assertEqual(entry["retry_of_request_id"], pending["request_id"])
            remembered = request("editor-history-read", record_id=entry["record_id"])
            self.assertNotIn("response_metadata", entry)
            self.assertEqual([section for section in remembered["transcript"] if "response_metadata" in section],
                             [{"label": "표시된 응답", "text": raw, "response_metadata": metadata}])
            self.assertFalse(any("response_metadata" in exchange for exchange in remembered["model_exchanges"]))
            self.assertEqual(entry["display_title"], "Retry this")
            self.assertEqual(remembered["entry"]["display_title"], entry["display_title"])
            self.assertIn(pending["request_id"], {item["request_id"] for item in remembered["related_entries"]})
            self.assertEqual([item["label"] for item in remembered["reference_evidence"]], [
                "선택한 참고 자료", "호스트 읽기 스냅샷", "도구 반환 확인: 전달 확인",
                "도구 반환 확인: 전달 미확인", "자료 전달 확인", "인용한 자료",
            ])
            self.assertEqual([item["evidence"] for item in remembered["reference_evidence"]], [
                "unverified", "unverified", "model_delivery", "unverified", "model_delivery", "model_delivery",
            ])
            self._assert_history_read_evidence_scope(session.read_history(entry["record_id"]), selected)
            from story_writing_agents.writing_history_terminal import HistoryBrowser, _reference_stage
            history_view = mock.Mock()
            history_view.choose.return_value = None
            HistoryBrowser._references(history_view, None, remembered)
            compact = history_view.choose.call_args.kwargs["compact_labels"]
            self.assertTrue(compact["2"].startswith("전달 확인: 도구 반환: "))
            self.assertTrue(compact["3"].startswith("전달 미확인: 도구 반환: "))
            self.assertEqual(_reference_stage("도구 반환 확인 · 전달 확인"), "전달 확인: 도구 반환")
            self.assertEqual(_reference_stage("도구 반환 확인 · 전달 미확인"), "전달 미확인: 도구 반환")
            self.assertEqual(_reference_stage("일치한 자료 프레임: 전달 확인"), "전달 확인: 자료 일치")
            self.assertEqual(_reference_stage("일치한 자료 프레임: 전달 미확인"), "전달 미확인: 자료 일치")
            events = remembered["events"]
            metadata = {row["label"]: row["value"] for row in remembered["execution_metadata"]}
            self.assertEqual(metadata["요청한 제공자(Story)"], "codex")
            self.assertEqual((metadata["요청한 모델"], metadata["요청한 추론 수준"]), ("제공자 기본값(요청됨)",) * 2)
            self.assertEqual(float(metadata["응답 제한 시간"].removesuffix(" s")), 173)
            self.assertGreaterEqual(entry["elapsed_seconds"], 0)
            self.assertNotEqual(metadata["로컬 소요 시간(호출)"], "미확인")
            self.assertEqual(metadata["마지막으로 보고된 스레드 모델 제공자"], "reported-provider (thread/start)")
            self.assertEqual(metadata["마지막으로 보고된 스레드 모델"], "reported-model (thread/start)")
            self.assertEqual(metadata["마지막으로 보고된 스레드 추론 수준"], "미지정(보고된 null, thread/start)")
            self.assertEqual(metadata["마지막으로 보고된 모델 전환"], "reported-model → fallback-model (model/rerouted)")
            self.assertEqual(metadata["상위 모델 및 추론 수준"], "미확인")
            configuration, reroute = [event for event in events if event["kind"] in {"thread_configuration", "model_rerouted"}]
            self.assertEqual(request("editor-history-event", record_id=entry["record_id"],
                                     event_index=configuration["ordinal"])["content"]["model"], "reported-model")
            self.assertEqual(request("editor-history-event", record_id=entry["record_id"],
                                     event_index=reroute["ordinal"])["content"]["to_model"], "fallback-model")
            raw_event = next(event for event in events if event["kind"] == "raw_response")
            ordinal = raw_event["ordinal"]
            self.assertEqual(request("editor-history-event", record_id=entry["record_id"], event_index=ordinal)["content"], {"text": raw})
            self._assert_history_response_projection(session, request, entry["record_id"], remembered, prompt, schema,
                                                     completed, fragments, partial_fragments)
            transcript = {item["label"]: item["text"] for item in remembered["transcript"]}
            self.assertEqual(transcript["표시된 응답"], raw)
            self.assertIn("질문\nRetry this", transcript["제출된 요청"])
            self.assertEqual((entry["transmission_label"], entry["acceptance_label"]), ("전송 계층에 전달됨", "제공자가 접수함"))
            self.assertEqual(ask("Incomplete", observed=True)["history_warnings"][0]["code"], "incomplete")
            activity, summary, interrupted = exchange(frame("interrupted", "editor-ask", agent_id=PLOT_ARCHITECT,
                                                             question="Interrupt", sources=[path], mode=None))
            self.assertEqual((activity["id"], activity["progress"], summary["id"], summary["progress"]),
                             ("interrupted", "request_progress", "interrupted", "request_progress"))
            self.assertEqual(summary["snapshot"]["reasoning_summary"], "Transient fixture summary")
            self.assertEqual((interrupted["ok"], interrupted["error"], interrupted["history_warnings"][0]["code"]),
                             (False, "에이전트 요청이 중단되었습니다.", "incomplete"))
            self.assertNotIn("progress", interrupted)
            self.assertEqual(ask("Timed out", observed=True)["status"], "failed")
            with mock.patch.object(writing_history, "_next_sequence", side_effect=OSError("Fixture disk full")):
                unavailable = ask("Unavailable")
            self.assertEqual((unavailable["status"], unavailable["history_warning"]),
                             ("completed", "이력 기록을 사용할 수 없습니다."))
            healthy = ask("Healthy")
            self.assertEqual((healthy["status"], healthy["history_warning"], healthy["history_warnings"]), ("completed", "", []))
            healthy_entry, = history(activity="ask", limit=1)["entries"]
            healthy_record = healthy_entry["record_id"]
            durable = session.read_history(healthy_record)
            projected = request("editor-history-read", record_id=healthy_record)
            self.assertEqual({row["ordinal"] for row in projected["events"]}, {event.ordinal for event in durable.events})
            self.assertEqual([(row["kind"], row["direction"]) for row in projected["model_exchanges"]],
                             [("prompt", "input"), ("raw_response", "output"), ("raw_response", "output"), ("agent_message", "output")])
            model_ordinals = {row["ordinal"] for row in projected["model_exchanges"]}
            self.assertEqual(projected["execution_events"], [row for row in projected["events"] if row["ordinal"] not in model_ordinals])
            for event in durable.events:
                if event.content.get("item_id") == "crossed":
                    self.assertIsNone(request("editor-history-event", record_id=healthy_record, event_index=event.ordinal)["message"])
                if event.kind == "prompt":
                    invalid = request("editor-history-event", record_id=healthy_record, event_index=event.ordinal)
                    self.assertEqual(json.loads(invalid["text"]), {"user_request": "{invalid"})
                if event.kind == "outcome" and event.content.get("status") == "failed":
                    failed = next(row for row in projected["events"] if row["ordinal"] == event.ordinal)
                    self.assertIn("실패", failed["title"])
                if event.content.get("item_id") == "expanded":
                    large = request("editor-history-event", record_id=healthy_record, event_index=event.ordinal)
                    self.assertEqual(large["content"]["text"], deep_array)
                    self.assertLess(len(large["text"]), 64 * 1024)
                    self.assertEqual(large["text"], deep_array)

            deadline_conversation = request("editor-conversation-new", agent_id=PLOT_ARCHITECT, title="Deadline")["conversation"]["id"]
            updated, = exchange(frame("deadline-timeout", "timeout", value="300"))
            self.assertEqual(updated["state"]["timeoutSeconds"], 300)
            expired = ask("Deadline", conversation_id=deadline_conversation)
            self.assertEqual((expired["status"], expired["message"], expired["advice"]),
                             ("failed", "에이전트 응답 시간 초과 (300초).", None))
            failed, = history(conversation_id=deadline_conversation, limit=1)["entries"]
            pending = request("editor-conversation-read", conversation_id=deadline_conversation)["pending"]
            updated, = exchange(frame("restore-timeout", "timeout", value="173"))
            self.assertEqual(updated["state"]["timeoutSeconds"], 173)
            detail = request("editor-history-read", record_id=failed["record_id"])
            self.assertIn({"label": "기록된 결과", "text": "Agent response timed out after 300 seconds."}, detail["transcript"])
            self.assertFalse(any("response_metadata" in section for section in detail["transcript"]))
            outcome = next(event for event in detail["events"] if event["kind"] == "outcome")
            self.assertEqual([(event["kind"], event["direction"]) for event in detail["model_exchanges"]], [("prompt", "input")])
            self.assertIn(outcome, detail["execution_events"])
            self.assertEqual(outcome["label"], "응답 시간 초과")
            result = request("editor-history-event", record_id=failed["record_id"], event_index=outcome["ordinal"])
            self.assertEqual(result["content"]["timeout_seconds"], 300)
            retry = ask("Deadline", conversation_id=deadline_conversation, retry_of_request_id=pending["request_id"])
            self.assertEqual(retry["status"], "completed")

        first = history(limit=2)
        self.assertEqual(first["entries"] + history(before=first["next_cursor"], limit=200)["entries"], history(limit=200)["entries"])
        record_dir = session.root / ".git" / "story-agent-history-v1" / session.session_id / session._history._generation / entry["record_id"]
        event_path = record_dir / "00001.json"
        original = event_path.read_bytes()
        try:
            event_path.write_bytes(b"invalid event")
            partial = request("editor-history-read", record_id=entry["record_id"])
            self.assertTrue(partial["read_issues"])
            self.assertNotIn(1, {event["ordinal"] for rows in (partial["events"], partial["model_exchanges"], partial["execution_events"])
                                 for event in rows})
            self.assertEqual(request("editor-history-event", record_id=entry["record_id"], event_index=ordinal)["content"], {"text": raw})
            rejected, = exchange(frame("missing-event", "editor-history-event", record_id=entry["record_id"], event_index=1))
            self.assertFalse(rejected["ok"], rejected)
        finally:
            event_path.write_bytes(original)
        header = record_dir / "header.json"
        original = header.read_bytes()
        # A partial pre-FR-09 header can omit requested model and effort entirely.
        old_header = json.loads(original)
        self.assertEqual((old_header["entry"]["model"], old_header["entry"]["effort"]), (None, None))
        old_fields = ("record_id", "sequence", "started_at", "agent_id", "activity", "title", "conversation_id",
                      "group_id", "group_title", "command_id", "request_id", "status", "has_exchange",
                      "recording_complete", "provider", "language", "transmission", "acceptance",
                      "previous_request_id", "retry_of_request_id", "prior_review_id")
        old_header["entry"] = {key: old_header["entry"][key] for key in old_fields}
        outcome_path = record_dir / f'{events[-1]["ordinal"]:05d}.json'
        outcome_bytes = outcome_path.read_bytes()
        old_outcome = json.loads(outcome_bytes)
        old_outcome["content"]["content"].pop("elapsed_seconds")
        try:
            header.write_bytes(writing_history.encode_json(old_header, ascii_only=True))
            outcome_path.write_bytes(writing_history.encode_json(old_outcome, ascii_only=True))
            older = request("editor-history-read", record_id=entry["record_id"])
            self.assertEqual((older["entry"]["timeout_seconds"], older["entry"]["elapsed_seconds"]), (None, None))
            self.assertFalse(older["read_issues"])
            older_metadata = {row["label"]: row["value"] for row in older["execution_metadata"]}
            self.assertEqual(older_metadata["요청한 제공자(Story)"], "codex")
            self.assertEqual((older_metadata["요청한 모델"], older_metadata["요청한 추론 수준"]), ("미확인", "미확인"))
        finally:
            header.write_bytes(original)
            outcome_path.write_bytes(outcome_bytes)
        try:
            header.write_bytes(b"invalid header")
            partial = history()
            self.assertIn(entry["record_id"], {item["record_id"] for item in partial["read_issues"]})
            self.assertTrue(partial["entries"])
        finally:
            header.write_bytes(original)
        scope = record_dir.parent
        try:
            scope.chmod(0o755)
            rejected, = exchange(frame("unreadable-history", "editor-history-list", conversation_id=None,
                                       agent_id=None, activity=None, limit=50, before=None))
            self.assertFalse(rejected["ok"], rejected)
        finally:
            scope.chmod(0o700)
        return remembered

    def _assert_history_read_evidence_scope(self, detail, selected):
        from story_writing_agents.writing_history import HistoryEvent
        from story_writing_agents.writing_history_presentation import advisory_read_evidence, detail_payload, recorded_read_identity

        entry = detail.entry
        identity = recorded_read_identity(selected)

        def evidence(record, *, request_id=entry.request_id, conversation_id=entry.conversation_id):
            return advisory_read_evidence(lambda _: record, entry.record_id, request_id, entry.agent_id,
                                          conversation_id=conversation_id)

        self.assertEqual(evidence(detail), {identity: "model_delivery"})
        self.assertEqual(evidence(detail, request_id="different-request"), {})
        self.assertEqual(evidence(detail, conversation_id="different-conversation"), {})
        self.assertEqual(evidence(replace(detail, entry=replace(entry, recording_complete=False))), {})
        failed = replace(detail, entry=replace(entry, status="failed"))
        self.assertEqual(evidence(failed), {})
        self.assertIn("model_delivery", [row["evidence"] for row in detail_payload(failed)["reference_evidence"]])
        agy = replace(detail, entry=replace(entry, provider="antigravity"))
        self.assertEqual(evidence(agy), {})
        marker = {"evidence": "acp_same_turn", "prompt_rpc_id": 7, "session_id": "fixture-session",
                  "message_id": "fixture-message"}
        witness = HistoryEvent("source_read", {**selected, **marker}, 1)
        self.assertEqual(evidence(replace(agy, events=(witness,))), {identity: "acp_same_turn"})
        missing_message = replace(witness, content={**witness.content, "message_id": None})
        self.assertEqual(evidence(replace(agy, events=(missing_message,))), {})
        wrong_range = replace(witness, content={**witness.content, "line_range": [2, 2]})
        self.assertNotIn(identity, evidence(replace(agy, events=(wrong_range,))))

    def _assert_history_response_projection(self, session, request, record_id, payload, prompt, schema, completed, fragments,
                                            partial_fragments):
        events = payload["events"]
        model_exchanges, execution_events = payload["model_exchanges"], payload["execution_events"]
        self.assertEqual([(row["kind"], row["direction"]) for row in model_exchanges], [
            ("instructions", "input"), ("prompt", "input"), ("raw_response", "output"),
            ("agent_message_delta", "output"), ("tool_call", "output"), ("tool_result", "input"),
            ("agent_message_delta", "output"), ("agent_message_delta", "output"), ("raw_response", "output"),
            ("agent_message", "output"), ("agent_message", "output"), ("agent_message", "output"),
            ("agent_message", "output"), ("agent_message", "output"),
        ])
        model_ordinals = {row["ordinal"] for row in model_exchanges}
        self.assertEqual([{key: value for key, value in row.items() if key != "direction"} for row in model_exchanges],
                         [row for row in events if row["ordinal"] in model_ordinals])
        self.assertEqual(execution_events, [row for row in events if row["ordinal"] not in model_ordinals])
        stored = session.read_history(record_id).events
        by_ordinal = {event.ordinal: event for event in stored}
        rows_by_ordinal = {row["ordinal"]: row for row in events}
        self.assertTrue(all(0 < len(row["title"]) <= 80 and row["title"].isprintable() for row in events))
        def inspect(ordinal):
            projected = request("editor-history-event", record_id=record_id, event_index=ordinal)
            self.assertEqual(projected["content"], by_ordinal[ordinal].content)
            self.assertEqual(projected["ordinal"], ordinal)
            if ordinal in rows_by_ordinal:
                self.assertEqual(projected["title"], rows_by_ordinal[ordinal]["title"])
            return projected

        directory = session.root / ".git" / "story-agent-history-v1" / session.session_id / session._history._generation / record_id
        before = {path.name: path.read_bytes() for path in directory.glob("*.json")}
        expected_prompt = next(event for event in stored if event.kind == "prompt" and event.content["text"] == prompt)
        detail = inspect(expected_prompt.ordinal)
        self.assertIn("Retry this", detail["title"])
        expected = json.loads(prompt)
        expected["user_request"] = json.loads(expected["user_request"])
        self.assertTrue(detail["is_json"])
        self.assertEqual(json.loads(detail["text"]), {"text": expected, "schema": schema})
        self.assertEqual(json.loads(detail["original_text"]), expected_prompt.content)
        tool = next(event for event in stored if event.kind == "tool_call")
        tool_detail = inspect(tool.ordinal)
        self.assertIn("fixture-read", tool_detail["title"])
        self.assertEqual(json.loads(tool_detail["text"])["arguments"], [{"action": "read"}])
        snapshot = next(event for event in stored if event.kind == "host_snapshot")
        self.assertIn(snapshot.content["path"].rsplit("/", 1)[-1], inspect(snapshot.ordinal)["title"])
        for stage, name in (("provider_turn", "제공자 대화"), ("turn", "네이티브 대화")):
            outcome = next(event for event in stored if event.kind == "outcome" and event.content.get("stage") == stage)
            title = inspect(outcome.ordinal)["title"]
            self.assertIn(name, title)
            self.assertIn("완료", title)

        primary = next(event for event in stored if event.kind == "raw_response" and event.content.get("item_id") == "answer")
        detail = inspect(primary.ordinal)
        self.assertEqual(detail["title"], "Completed fixture title")
        self.assertTrue(detail["message"]["is_json"])
        self.assertEqual(detail["message"]["text"], json.dumps(json.loads(completed), ensure_ascii=False, indent=2))
        self.assertEqual(detail["message"]["original_text"], completed)
        complete_rows = detail["message"]["fragments"]
        self.assertEqual([inspect(row["ordinal"])["content"]["text"] for row in complete_rows], list(fragments))
        self.assertTrue(all(inspect(row["ordinal"])["message"] is None for row in complete_rows))

        partial = next(row for row in events if row["label"] == "부분 응답")
        partial_detail = inspect(partial["ordinal"])
        self.assertIn("Partial fixture title", partial_detail["title"])
        self.assertTrue(partial_detail["message"]["is_json"])
        self.assertEqual(partial_detail["message"]["text"],
                         '{\n  "message": "Partial fixture title",\n  "pending": [\n    1,\n    {\n      "message": "한글 \\"unfinished')
        self.assertEqual(partial_detail["message"]["original_text"], "".join(partial_fragments))
        partial_rows = partial_detail["message"]["fragments"]
        self.assertEqual([inspect(row["ordinal"])["content"]["text"] for row in partial_rows], list(partial_fragments))
        for item_id in ("invalid-partial", "invalid-closing"):
            malformed = next(event for event in stored if event.content.get("item_id") == item_id)
            malformed_message = inspect(malformed.ordinal)["message"]
            self.assertFalse(malformed_message["is_json"])
            self.assertEqual(malformed_message["text"], malformed.content["text"])
            self.assertEqual(malformed_message["original_text"], malformed.content["text"])

        visible_ordinals = {row["ordinal"] for row in events}
        hidden = {row["ordinal"] for row in complete_rows + partial_rows} - {partial["ordinal"]}
        self.assertEqual(visible_ordinals, set(by_ordinal) - hidden)
        self.assertEqual([row["ordinal"] for row in events], sorted(visible_ordinals))
        commentary = next(event for event in stored if event.content.get("item_id") == "commentary")
        invalid = inspect(commentary.ordinal)
        self.assertFalse(invalid["is_json"])
        self.assertEqual(invalid["text"], '{"unfinished":')
        self.assertEqual(json.loads(invalid["original_text"]), commentary.content)
        array = next(event for event in stored if event.content.get("item_id") == "array")
        projected = inspect(array.ordinal)
        self.assertRegex(projected["text"], r'1\.2300e\+04,\n\s*-0,')
        self.assertIn(r'"value": "\uD55C"', projected["text"])
        self.assertEqual(json.loads(projected["original_text"]), array.content)
        for event in stored:
            if event.content.get("item_id") in ("ambiguous", "bad id") or str(event.content.get("text")).startswith("unidentified"):
                self.assertIn(event.ordinal, visible_ordinals)
                self.assertIsNone(inspect(event.ordinal)["message"])

        self.assertEqual({path.name: path.read_bytes() for path in directory.glob("*.json")}, before)
        fragment_file = directory / f'{complete_rows[0]["ordinal"]:05d}.json'
        try:
            fragment_file.write_bytes(b"invalid event")
            damaged = request("editor-history-read", record_id=record_id)
            self.assertTrue(damaged["read_issues"])
            self.assertIn(primary.ordinal, {row["ordinal"] for row in damaged["events"]})
            after_damage = inspect(primary.ordinal)
            self.assertEqual(after_damage["message"]["fragments"], complete_rows[1:])
            self.assertEqual(after_damage["message"]["text"], detail["message"]["text"])
            self.assertEqual(after_damage["message"]["original_text"], completed)
        finally:
            fragment_file.write_bytes(before[fragment_file.name])

    def _assert_graphical_advice_waiting(self, request, exchange, frame, path):
        import asyncio
        from threading import Event
        from time import monotonic, sleep
        from story_writing_agents.agents import CHARACTER_CUSTODIAN, LEAD_ORCHESTRATOR
        from story_writing_agents.writing_advice import AdviceMessage, AdvicePurpose, WritingAdviceService
        from story_writing_agents.writing_commands import ReviewDocument
        from story_writing_agents.writing_request_progress import mark_request_accepted, reasoning_activity_observer, request_progress_observer

        entered, accepted, release = Event(), Event(), Event()
        named_entered, named_release = Event(), Event()
        part = "core_documents/part_outlines.md"
        conversation = request("editor-conversation-new", agent_id=PLOT_ARCHITECT, title="Waiting fixture")["conversation"]["id"]

        async def hold(gate):
            while not gate.is_set():
                await asyncio.sleep(0.01)

        async def advise(_service, arguments, *, turn=None, observer=None):
            if isinstance(arguments, ReviewDocument):
                mark_request_accepted()
                return AdviceMessage(arguments.agent_id, AdvicePurpose.SPECIALIST_REVIEW, "Fixture saved review.")
            question = arguments.question
            if question == "First waiting request":
                entered.set()
                await hold(accepted)
            if question == "Unsent request":
                raise OSError("Fixture before send")
            if turn is not None:
                turn.on_submit()
            mark_request_accepted()
            if observer is not None:
                observer("turn_submit_attempt", {})
                observer("prompt", {"text": question})
                observer("turn_started", {"turn_id": "waiting-fixture"})
            if question == "First waiting request":
                reasoning_activity_observer()()
                request_progress_observer().append_reasoning_summary("Advice waiting summary")
                request_progress_observer().mark_activity("Source read")
                await hold(release)
            elif question == "Named waiting request":
                named_entered.set()
                await hold(named_release)
            return AdviceMessage(arguments.agent_id, AdvicePurpose.SPECIALIST_ANSWER, "Fixture reply: " + question)

        async def explain(_service, _warnings, **_):
            mark_request_accepted()
            return AdviceMessage(LEAD_ORCHESTRATOR, AdvicePurpose.WORKFLOW_ADVICE, "Check the prerequisites.")

        def start(question, document=path, agent=PLOT_ARCHITECT, *, named=False, mode=None):
            action = "editor-conversation-ask" if named else "editor-ask"
            arguments = {"agent_id": agent, "question": question, "sources": [], "mode": mode}
            if named:
                arguments.update(conversation_id=conversation, retry_of_request_id=None)
            return request("editor-advice-start", action=action, arguments=arguments, document_path=document)

        def poll(snapshot, state, predicate=lambda value: True):
            deadline = monotonic() + 10
            while monotonic() < deadline:
                current = request("editor-advice-poll", request_id=snapshot["request_id"])
                if current["state"] == state and predicate(current):
                    return current
                if current["state"] in {"completed", "failed", "cancelled"}:
                    break
                sleep(0.01)
            self.fail(f"Expected {state}, observed {current['state']}: {current.get('error')}")

        with mock.patch.object(WritingAdviceService, "advise", advise), mock.patch.object(WritingAdviceService, "explain", explain):
            self.assertEqual(request("editor-advice-list"), {"requests": []})
            first = start("First waiting request")
            try:
                self.assertTrue(entered.wait(5))
                sending = poll(first, "sending")
                self.assertFalse(sending["accepted"])
                self.assertEqual((sending["activity"], sending["reasoning_summary"]), (None, ""))
                self.assertEqual((sending["document_path"], sending["agent_id"], sending["question"], sending["conversation_id"]),
                                 (path, PLOT_ARCHITECT, "First waiting request", None))
                duplicate, = exchange(frame(
                    "waiting-duplicate", "editor-advice-start", action="editor-ask",
                    arguments={"agent_id": PLOT_ARCHITECT, "question": "Duplicate", "sources": [], "mode": None},
                    document_path=path,
                ))
                self.assertFalse(duplicate["ok"])
                accepted.set()
                waiting = poll(first, "waiting", lambda value: value["activity"] == "Source read")
                self.assertIsNone(waiting["outcome"])
                self.assertTrue(waiting["accepted"])
                self.assertTrue(waiting["reasoning_observed"])
                self.assertEqual(waiting["reasoning_summary"], "Advice waiting summary")
                self.assertGreaterEqual(waiting["elapsed_seconds"], sending["elapsed_seconds"])
                other_document = start("Other document", part)
                other_agent = start("Other specialist", agent=CHARACTER_CUSTODIAN)
                named = start("Named waiting request", named=True)
                self.assertTrue(named_entered.wait(5))
                named_waiting = poll(named, "waiting")
                self.assertEqual(named_waiting["conversation_id"], conversation)
                self.assertFalse(named_waiting["reasoning_observed"])
                self.assertEqual((named_waiting["activity"], named_waiting["reasoning_summary"]), (None, ""))
                for independent in (other_document, other_agent):
                    completed = poll(independent, "completed")
                    self.assertTrue(completed["accepted"])
                    self.assertEqual(completed["question"], independent["question"])
                    self.assertEqual(completed["outcome"]["status"], "completed")
                # Switching or reopening a document does not retire another conversation.
                self.assertEqual(request("editor-open", mode=path, path=None)["status"], "completed")
                listed = request("editor-advice-list")["requests"]
                self.assertEqual([item["request_id"] for item in listed],
                                 [item["request_id"] for item in (first, other_document, other_agent, named)])
                self.assertEqual(listed[0]["state"], "waiting")
                request("editor-advice-cancel", request_id=named["request_id"])
                self.assertEqual(poll(named, "cancelled")["conversation_id"], conversation)
                self.assertEqual(request("editor-advice-poll", request_id=first["request_id"])["state"], "waiting")
            finally:
                accepted.set()
                release.set()
                named_release.set()
            completed = poll(first, "completed")
            self.assertEqual(completed["question"], "First waiting request")
            self.assertEqual((completed["activity"], completed["reasoning_summary"]), (None, ""))
            self.assertEqual(completed["outcome"]["advice"]["response_text"], "Fixture reply: First waiting request")
            self.assertNotIn("Advice waiting summary", repr(completed["outcome"]["advice"]["response_metadata"]))
            failed = poll(start("Unsent request"), "failed")
            self.assertFalse(failed["accepted"])
            self.assertTrue(failed["error"])
            warning = poll(start("Warning cancelled", part, mode=part), "awaiting_decision")
            self.assertFalse(warning["accepted"])
            request("editor-advice-decide", request_id=warning["request_id"],
                    pending_id=warning["outcome"]["pending_id"], choice="cancel")
            cancelled = poll(warning, "cancelled")
            self.assertFalse(cancelled["accepted"])
            self.assertIsNone(cancelled["outcome"]["advice"])
            explanation = warning["outcome"]["advice"]
            self.assertEqual(cancelled["lead_explanation"],
                             {key: explanation[key] for key in ("response_text", "response_metadata")})
            warning = poll(start("Warning ignored", part, mode=part), "awaiting_decision")
            request("editor-advice-decide", request_id=warning["request_id"],
                    pending_id=warning["outcome"]["pending_id"], choice="ignore")
            self.assertTrue(poll(warning, "completed")["accepted"])
            saved = request("editor-conversation-revision", path=path)["sha256"]
            review = request("editor-advice-start", action="editor-review", document_path=path, arguments={
                "agent_id": PLOT_ARCHITECT, "path": path, "expected_sha256": saved, "sources": [],
                "line_range": {"start": 1, "end": 2},
            })
            self.assertTrue(review["review"])
            self.assertIsNone(review["question"])
            self.assertEqual(review["review_target"], {
                "path": path, "line_range": {"start": 1, "end": 2}, "expected_sha256": saved,
            })
            review_warning = poll(review, "awaiting_decision")
            self.assertFalse(review_warning["accepted"])
            review_pending = review_warning["outcome"]["pending_id"]
            self.assertNotEqual(review_pending, warning["outcome"]["pending_id"])
            request("editor-advice-decide", request_id=review["request_id"], pending_id=review_pending, choice="ignore")
            reviewed = poll(review, "completed")
            self.assertTrue(reviewed["accepted"])
            self.assertEqual(reviewed["outcome"]["advice"]["response_text"], "Fixture saved review.")
        return first["request_id"], named["request_id"]

    def _assert_graphical_outline_help(self, request, exchange, frame, path: str, worktree: Path) -> None:
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from time import monotonic, sleep
        from story_writing_agents import writing_history
        from story_writing_agents.advisory_provider import AdvisoryProviderSelectionUnavailable
        from story_writing_agents.errors import AdvisoryResponseTimeout
        from story_writing_agents.writing_desktop_outline import _PlotJob
        from story_writing_agents.writing_outline import OutlineHelp, inspect_outline
        from story_writing_agents.writing_outline._document import substantive_evidence
        from story_writing_agents.writing_request_progress import reasoning_activity_observer, request_progress_observer

        from story_writing_agents.writing_request_auth import RequestAuthentication, request_browser_authentication

        async def check_authentication_lifetime():
            browser = mock.AsyncMock()
            self.assertFalse(await request_browser_authentication("antigravity", browser))
            browser.assert_not_awaited()
            authorization = RequestAuthentication()
            self.assertFalse(authorization.begin())
            with authorization.observe():
                cancelled = asyncio.create_task(request_browser_authentication("antigravity", browser))
                await asyncio.sleep(0)
                self.assertEqual(authorization.snapshot(), {"provider": "antigravity", "status": "required"})
                browser.assert_not_awaited()
                cancelled.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await cancelled
                self.assertFalse(authorization.begin())
                self.assertFalse(await request_browser_authentication("antigravity", browser))
            browser.assert_not_awaited()
            authorization = RequestAuthentication()
            browser.side_effect = RuntimeError("Synthetic login failed before provider submission")
            with authorization.observe():
                failed = asyncio.create_task(request_browser_authentication("antigravity", browser))
                await asyncio.sleep(0)
                self.assertTrue(authorization.begin())
                self.assertFalse(authorization.begin())
                with self.assertRaisesRegex(RuntimeError, "Synthetic login failed"):
                    await failed
                self.assertFalse(await request_browser_authentication("antigravity", browser))
                self.assertFalse(authorization.begin())
            browser.assert_awaited_once()
            browser.reset_mock(side_effect=True)
            authorization = RequestAuthentication()
            submissions = []

            async def submit_once():
                self.assertTrue(await request_browser_authentication("antigravity", browser))
                submissions.append("submitted")
                raise RuntimeError("Synthetic failure after submission")

            with authorization.observe():
                failed = asyncio.create_task(submit_once())
                await asyncio.sleep(0)
                self.assertTrue(authorization.begin())
                with self.assertRaisesRegex(RuntimeError, "after submission"):
                    await failed
                self.assertFalse(authorization.begin())
                self.assertFalse(await request_browser_authentication("antigravity", browser))
            self.assertEqual(submissions, ["submitted"])
            browser.assert_awaited_once()

            plot_session = mock.Mock()
            plot_session.capture_plot_responses.return_value = contextlib.nullcontext()
            plot_session.capture_retry_job.return_value = contextlib.nullcontext()
            external_started = Event()

            async def late_browser():
                external_started.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    return

            async def interrupted_plot():
                await request_browser_authentication("antigravity", late_browser)
                self.fail("An interrupted Plot request resumed after Google approval.")

            with ThreadPoolExecutor(max_workers=1) as worker:
                job = _PlotJob(plot_session, "guide", worker, interrupted_plot, evaluating=False,
                               execution_context=contextlib.nullcontext)
                try:
                    deadline = monotonic() + 5
                    while job.authentication.status != "required" and monotonic() < deadline:
                        await asyncio.sleep(0.01)
                    self.assertTrue(job.authentication.begin())
                    self.assertTrue(external_started.wait(5))
                finally:
                    job.retire()
                with self.assertRaises(asyncio.CancelledError):
                    job.future.result(timeout=5)
                self.assertEqual(job.authentication.status, "stopped")

        asyncio.run(check_authentication_lifetime())
        browser_started, browser_release = Event(), Event()
        authentication_needed = True
        authentication_requests = []

        async def browser_login():
            browser_started.set()
            while not browser_release.is_set():
                await asyncio.sleep(0.01)

        ready, release = Event(), Event()
        placement_observer = None
        placement_fails = False
        transform_fails = False
        whole_review_fails = False
        proposal_fails = False
        retry_author = "장터에서 만난 사람의 말을 떠올렸습니다."
        retry_author_fails = False
        retry_author_calls = []
        feedback_failed = False
        item_review_calls = []
        item_review_failed = False
        answer = "저녁 풍경을 관찰했습니다.\n그날의 문장을 유지합니다."
        additional_answer = "밤에 들은 소리도 적었습니다."
        replacement = "밤이 되기 직전의 풍경을 보았습니다."
        direction = "공원 개방 시간을 늘리자는 논평입니다."
        unrecorded_directive = "제안 없이 현재 문안을 유지해 주세요."
        edit_models = {"지금 문안을 유지해 주세요.": "plot-model", "문안을 계속 유지해 주세요.": "plot-live",
                       "이번에도 문안을 유지해 주세요.": "plot-partial", unrecorded_directive: "plot-retry"}
        semantic_text = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n\n"
            "## 주제 및 기획 의도\n\n산책의 의미.\n\n"
            "## 경험 또는 관찰\n\n빵 냄새.\n\n"
            "## 성찰\n\n새로운 관점.\n"
        )
        semantic_answer = "Fixture active proposal"
        semantic_review_reason = "Verified."
        natural_review = "Please reevaluate the whole outline now."
        selection_question = "Fixture unavailable Plot model"
        reflection_route = "Switch to reflection now."
        reflection_topic = "Discuss how the walk changes the visitor's attitude."
        reflection_input = f"{reflection_route} {reflection_topic}"
        reflection_return = "Return to the experience."
        routing_message = "Intermediate routing must be hidden."
        destination_message = "The attitude changes because the baker accepts help."
        outline_phases = []
        reference_turns = []
        reference_topic = "Fixture reference comparison"
        reference_pending = "Fixture reference pending"
        semantic_evidence = [{"section": "intent", "quote": "산책의 의미."},
                             {"section": "reflection", "quote": "새로운 관점."}]
        structured_text = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n- 개요 형식: 구조화 1\n\n"
            "## 주제 및 창작 의도\n\n- 핵심 주제: 주의 깊은 삶\n\n"
            "## 경험 및 관찰\n\n### 산책\n\n- 대상 및 상황: 아침 산책.\n- 주목한 내용: 빵 냄새.\n\n"
            "## 사유 및 성찰\n\n- 중심 생각: 새로운 관점.\n- 경험·관찰과의 연결: 일상의 감각을 발견한다.\n"
        )
        structured_scope = "intent/f:intention"
        structured_value = "산책에서 얻은 통찰을 기록한다."
        policy_scope = "experience/r:observation:산책/f:observation"
        policy_excerpt = "동작의 상세 순서를 정리한다."
        policy_text = structured_text.replace("- 핵심 주제: 주의 깊은 삶", "- 핵심 주제: 주의 깊은 삶\n- 창작 의도: " + structured_value).replace("빵 냄새.", "빵 냄새. " + policy_excerpt)
        auto_quotes = {
            "intent": "Trace how the shopkeeper builds trust.",
            "experience": "A customer leaves an empty jar.",
            "reflection": "Returning a jar makes cooperation visible.",
        }
        auto_text = ("# 전체 개요\n\n- 기본 조합: 에세이\n\n"
                     f'## 주제 및 기획 의도\n\n{auto_quotes["intent"]}\n\n'
                     f'## 경험 또는 관찰\n\n{auto_quotes["experience"]}\n\n'
                     f'## 성찰\n\n{auto_quotes["reflection"]}\n')
        auto_replacement = "She notices who brings a jar back."
        auto_tasks = {
            "first.intent": ("intent", "Explain how the shopkeeper recognizes trust."),
            "other.reflection": ("reflection", "Explain why the return matters."),
            "next.experience": ("experience", "Describe the return of the jar."),
        }
        auto_calls = []
        auto_review_fails = False
        auto_guide_mode = "succeed"
        auto_whole_mode = None
        auto_review_resolves_first = False
        auto_resolving_answer = "The shopkeeper knows that a returning customer is willing to help."
        auto_ready, auto_release = Event(), Event()
        auto_question = "What does the customer do when the shopkeeper accepts the jar?"
        late_question = "This delayed question belongs to the retired task."
        first_draft_request = "창작 의도를 써 주세요."
        second_draft_request = "전달 메시지도 써 주세요."
        third_draft_request = "독자 경험도 써 주세요."
        routed_draft_request = "창작 의도 항목으로 이동해 주세요."
        withdraw_message = "전달 메시지 문안 요청은 취소할게요."
        first_draft_proposal = {"operation": "set_field", "target": structured_scope,
                                "value": structured_value, "reason": "Draft the author's requested intention."}
        routed_work = f"scope:{structured_scope}"
        second_scope, second_draft = "intent/f:message", "도움은 작은 인사에서 시작한다."
        revised_second_draft = "이웃에게 건네는 작은 인사가 도움의 시작이다."
        misrouted_revision = "전달 메시지를 이웃의 인사가 강조되도록 고쳐 주세요."
        replace_second_request = f"전달 메시지를 ‘{revised_second_draft}’로 고쳐 주세요."
        conflicted_revision = f"{withdraw_message} 아니, {replace_second_request}"
        third_scope, third_draft = "intent/f:reader_experience", "독자는 익숙한 골목을 다시 살펴보게 된다."
        draft_values = {structured_scope: structured_value, second_scope: second_draft, third_scope: third_draft}
        draft_labels = {structured_scope: "창작 의도", second_scope: "전달 메시지", third_scope: "독자 경험"}
        writer_reply = "적용한 부분을 바탕으로 예시를 더 생각하겠습니다."
        focused_review_ready, focused_review_release, focused_review_stopped = Event(), Event(), Event()
        focused_review_committed = Event()
        continuation_ready, continuation_release = Event(), Event()
        review_applied_edit = OutlineHelp.review_applied_edit
        hold_focused_review = hold_continuation = False
        continuity_turns, applied_review_inputs = [], []

        async def observe_committed_review(help_session, *args, **kwargs):
            reviewed = await review_applied_edit(help_session, *args, **kwargs)
            focused_review_committed.set()
            return reviewed

        async def plot(turn, *, timeout_seconds, observer=None, **_):
            nonlocal placement_observer, feedback_failed, item_review_failed
            nonlocal authentication_needed, auto_review_fails
            if authentication_needed:
                authentication_requests.append(turn)
                self.assertTrue(await request_browser_authentication("antigravity", browser_login))
                authentication_needed = False
            if timeout_seconds == 300:
                self.assertTrue(turn.payload["reevaluate"])
                raise AdvisoryResponseTimeout(timeout_seconds)
            self.assertEqual(timeout_seconds, 173)
            if turn.phase == "applied-review":
                action = turn.payload["action"]
                self.assertEqual(action["kind"], "review_applied")
                scopes = tuple(action["scopes"])
                self.assertIsNone(turn.payload["author_input"])
                draft = plot_fixture_payload(turn)["draft"]
                for scope in scopes:
                    self.assertIn(draft_values[scope], draft)
                if scopes == (structured_scope,):
                    self.assertNotIn(second_draft, draft)
                applications = json.loads(json.dumps(action["applications"]))
                applied_review_inputs.append((scopes, draft, action["draft_sha256"], applications))
                continuity_turns.append(("applied-review", action["proposal_id"]))
                if hold_focused_review:
                    focused_review_ready.set()
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        if not await asyncio.to_thread(focused_review_release.wait, 5):
                            raise TimeoutError("The focused review cancellation gate did not release.")
                        focused_review_stopped.set()
                return {"effects": {scope: {
                    "assessment": "effect", "reason": "The requested field now contains a concrete statement.",
                    "before_quote": None, "after_quote": draft_values[scope], "connections": [],
                } for scope in scopes}, "task_check": None}
            if turn.phase in ("guide", "review"):
                outline_phases.append(str(turn.phase))
                if hold_continuation and turn.phase == "review":
                    continuity_turns.append(("review", None))
                payload = plot_fixture_payload(turn)
                action = payload.get("action") or {}
                if action.get("kind") == "continue_applied":
                    self.assertIsNone(payload["author_input"])
                    scope = action["scope"]
                    continuity_turns.append(("continue_applied", scope))
                    if hold_continuation:
                        continuation_ready.set()
                        if not await asyncio.to_thread(continuation_release.wait, 5):
                            raise TimeoutError("The remaining proposal gate did not release.")
                    return {"message": "Drafted the author's remaining field.", "basis_scopes": [], "proposal": {
                        "operation": "set_field", "target": scope,
                        "value": draft_values[scope], "reason": "Draft the author's remaining requested field.",
                    }}
                if payload["author_input"] == retry_author:
                    retry_author_calls.append(payload["author_input"])
                    if retry_author_fails:
                        raise RuntimeError("Fixture author request failed")
                if turn.phase == "review" and whole_review_fails:
                    raise RuntimeError("Fixture whole review failed")
                if action.get("kind") == "rejected" and action.get("reason") == "Change the wording." and not feedback_failed:
                    feedback_failed = True
                    raise RuntimeError("Fixture interruption after rejection")
                if payload["author_input"] in (reference_topic, reference_pending):
                    reference_turns.append(turn)
                if payload["author_input"] in ("Fixture cancelled local guidance", natural_review, reference_pending,
                                               selection_question):
                    ready.set()
                    while not release.is_set():
                        await asyncio.sleep(0.01)
                if payload["author_input"] == selection_question:
                    raise AdvisoryProviderSelectionUnavailable(choice="model")
                if payload["answers"] and "Fixture provider failure" in str(payload["answers"][-1:]):
                    reasoning_activity_observer()()
                    if observer is not None:
                        observer("recording_error", {"stage": "copy", "kind": "tool_result"})
                    raise RuntimeError("Fixture provider failure")
                idea_ids = (turn.output_schema["properties"]["context_updates"]["properties"]["existing_ideas"]["properties"]
                            if turn.phase == "guide" else {})
                reply = {
                    "message": "하나의 단서를 살펴봅니다.",
                    "question": "다음에는 어떤 장면을 보았나요?",
                    "focus": None, "detail": None,
                    "assessment": {
                        key: {"satisfied": False, "evidence": None, "reason": "더 작성할 부분입니다."}
                        for key in payload["required"]
                    },
                    "suggested_preset": None if payload["preset"] else {"preset": "essay", "reason": "관찰입니다.", "proposal": None},
                    "switch": {
                        "preset": "commentary", "reason": "주장을 전개합니다.", "evidence": direction,
                        "purpose_changed": True, "current_unsuitable": True, "alternative_better": True,
                    } if payload["preset"] == "essay" and direction in str(payload["answers"][-1:]) else None,
                    "proposal": None,
                    "evaluation": {
                        "coverage": "complete" if payload["preset"] else "insufficient",
                        "reason": "Reviewed the draft.", "overall_observation": "Continue writing.",
                    },
                    "todo_dispositions": {
                        todo["id"]: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                        for todo in (payload["previous_review"] or {}).get("todos", ())
                        if todo["id"] in turn.output_schema["properties"]["todo_dispositions"]["properties"]
                    },
                    "new_todos": [], "recommended_todo_id": None,
                    "context_updates": {
                        "intent": None, "ideas": [], "open_questions": [], "next_direction": None,
                        "existing_ideas": {
                            identity: None for identity in idea_ids
                        },
                    },
                }
                if payload["preset"] is None and payload["author_input"] == answer:
                    # Exercise the supported legacy proposal and edit workflow.
                    reply["suggested_preset"]["proposal"] = {
                        "operation": "append", "section": "experience", "detail": None,
                        "replacement": "한 가지 관찰을 발전시킨다.", "reason": "Develop the clue.",
                    }
                if not payload["structured_format"] and any(quote in payload["draft"] for quote in ("산책의 의미.", "빵 냄새.", "새로운 관점.")):
                    initial_evaluation = payload["reevaluate"] and not (payload["previous_review"] or {}).get("todos")
                    self.assertIn(payload["author_input"],
                                  (None, semantic_answer, natural_review, reflection_input, reflection_return))
                    if initial_evaluation:
                        ready.set()
                        while not release.is_set():
                            await asyncio.sleep(0.01)
                    reply["assessment"] = {
                        key: {"satisfied": True, "evidence": evidence, "reason": semantic_review_reason}
                        for key, evidence in (("intent", "산책의 의미."), ("experience", "빵 냄새."),
                                              ("reflection", "새로운 관점."))
                    }
                    if payload["author_input"] == semantic_answer:
                        reply["focus"] = "experience"
                        reply["proposal"] = {
                            "operation": "append", "section": "experience", "detail": None,
                            "replacement": "골목에 빵 냄새가 퍼졌다.", "reason": "Expand the observation.",
                        }
                        reply["new_todos"] = [{
                            "issue_key": "connection", "scope": "overall", "related_sections": ["intent", "reflection"],
                            "task": "Connect purpose and reflection.", "importance": "required",
                            "reason": "Clarify the relationship.", "evidence": semantic_evidence,
                        }]
                        reply["context_updates"]["intent"] = "A personal essay"
                        reply["context_updates"]["ideas"] = [{
                            "idea_id": None, "text": "Connect the walk with the observation.", "status": "pending",
                            "reason": "A direction to discuss.", "author_evidence": None,
                        }]
                    if payload["author_input"] == natural_review:
                        reply["evaluation_request"] = {"kind": "reevaluate", "author_evidence": natural_review}
                    if payload["author_input"] == reflection_input:
                        if action.get("source") == "author_transition":
                            reply.update(focus="reflection", message=destination_message,
                                         question="What does the visitor do differently?")
                        else:
                            reply.update(message=routing_message, work_transition={
                                "work_key": "scope:reflection", "author_evidence": reflection_route,
                                "continuation_input": reflection_topic,
                            })
                    if payload["author_input"] == reflection_return:
                        reply.update(message=routing_message, work_transition={
                            "work_key": "scope:experience", "author_evidence": reflection_return,
                            "continuation_input": None,
                        })
                    for todo in (payload["previous_review"] or {}).get("todos", ()):
                        if todo["id"] not in turn.output_schema["properties"]["todo_dispositions"]["properties"]:
                            continue
                        choice = todo["author_decision"]
                        judgment = {"disposition": "continuing", "reason": "Retain work.", "evidence": semantic_evidence}
                        if choice and choice["action"] == "reopen" and payload["reevaluate"]:
                            if todo["importance"] == "required":
                                judgment.update(disposition="corrected", task="Clarify the optional connection.",
                                                importance="improvement", related_sections=["intent", "reflection"],
                                                reason="The connection is optional.")
                            else:
                                judgment.update(disposition="withdrawn", reason="The prior judgment was invalid.")
                        reply["todo_dispositions"][todo["id"]] = judgment
                if payload["structured_format"]:
                    if payload["reevaluate"] and "편집 보호 검사" in payload["draft"]:
                        ready.set()
                        while not release.is_set():
                            await asyncio.sleep(0.01)
                    evidence = {"intent": "주의 깊은 삶", "experience": "빵 냄새.", "reflection": "새로운 관점."}
                    reply["assessment"] = {
                        key: {"satisfied": key in evidence, "evidence": evidence.get(key), "reason": "Reviewed the draft."}
                        for key in payload["required"]
                    }
                    if payload["draft"] == policy_text and not (payload["previous_review"] or {}).get("todos"):
                        reply["new_todos"] = [
                            {"issue_key": "scope_excess.action_order", "scope": policy_scope,
                             "related_sections": [policy_scope], "task": "Retain or condense the detail.",
                             "importance": "required",
                             "reason": {"purpose_and_range": "Observation summary.", "why": "Action sequence.",
                                        "later_document": "Manuscript.", "condensed_version": "Bread scent."},
                             "evidence": [policy_excerpt]},
                            {"issue_key": "optional_omission.message", "scope": "intent/f:message",
                             "related_sections": ["intent/f:message"], "task": "Consider a message.",
                             "importance": "improvement", "reason": "The message is optional.", "evidence": None},
                        ]
                    if payload["author_input"] == structured_value:
                        self.assertEqual(payload["focus_requested"], structured_scope)
                        reply["focus"] = structured_scope
                        reply["proposal"] = {"operation": "set_field", "target": structured_scope,
                                             "value": structured_value, "reason": "Complete the chosen intention."}
                if "withdraw_draft_request" in turn.output_schema["properties"]:
                    reply["withdraw_draft_request"] = ({"scope": second_scope, "author_evidence": withdraw_message}
                                                       if payload["author_input"] in (withdraw_message, conflicted_revision) else None)
                if "requested_drafts" in turn.output_schema["properties"]:
                    author_input = payload["author_input"]
                    reply["requested_drafts"] = []
                    if author_input and author_input.startswith((first_draft_request, routed_draft_request)):
                        continuity_turns.append(("guide", author_input))
                        if author_input.startswith(routed_draft_request):
                            reply["work_transition"] = {"work_key": routed_work, "author_evidence": routed_draft_request,
                                                        "continuation_input": None}
                        else:
                            reply.update(focus=structured_scope, proposal=first_draft_proposal)
                        reply["requested_drafts"] = [{"scope": structured_scope, "author_evidence": first_draft_request}]
                        for scope, quote in ((second_scope, second_draft_request), (third_scope, third_draft_request)):
                            if quote in author_input:
                                reply["requested_drafts"].append({"scope": scope, "author_evidence": quote})
                    if author_input == withdraw_message:
                        continuity_turns.append(("guide", author_input))
                    if author_input in (misrouted_revision, conflicted_revision, replace_second_request):
                        self.assertEqual((payload["waiting_draft_scope"], payload["waiting_draft_proposal_id"]),
                                         (second_scope, old_proposal["id"]))
                        continuity_turns.append(("guide", author_input))
                        if author_input == misrouted_revision:
                            reply["requested_drafts"] = [{"scope": second_scope, "author_evidence": author_input}]
                            reply["work_transition"] = {"work_key": f"scope:{second_scope}",
                                                        "author_evidence": author_input, "continuation_input": None}
                        else:
                            reply["proposal"] = {"operation": "set_field", "target": second_scope, "value": revised_second_draft,
                                                 "reason": "Use the author's revised wording.",
                                                 "author_evidence": replace_second_request}
                    if author_input == writer_reply:
                        self.assertTrue((focused_review_stopped if hold_focused_review else focused_review_committed).is_set())
                        continuity_turns.append(("guide", writer_reply))
                if action.get("source") == "author_transition" and action.get("work_key") == routed_work:
                    self.assertEqual(action["kind"], "start")
                    self.assertIsNone(payload["author_input"])
                    continuity_turns.append(("routed_start", None))
                    reply.update(focus=structured_scope, proposal=first_draft_proposal)
                if payload["author_input"] == reference_topic:
                    reply["proposal"] = {"operation": "append", "section": "experience", "detail": None,
                                         "replacement": "A watchman sees the clouds.", "reason": "Compare the observation."}
                if auto_quotes["intent"] in payload["draft"]:
                    kind, target = action.get("kind"), action.get("todo_id")
                    previous = (payload["previous_review"] or {}).get("todos", ())
                    by_key = {todo["issue_key"]: todo["id"] for todo in previous}
                    auto_calls.append((turn.phase, kind, target, payload["author_input"]))
                    reply["assessment"] = {
                        scope: {"satisfied": True, "evidence": quote, "reason": "Reviewed the draft."}
                        for scope, quote in auto_quotes.items()
                    }
                    if turn.phase == "review" and not previous:
                        required_key = "next.experience" if auto_whole_mode is None else "first.intent"
                        reply["new_todos"] = [
                            {"issue_key": key, "scope": scope, "related_sections": [scope], "task": task,
                             "importance": "required" if key == required_key else "improvement",
                             "reason": "Develop the essay.", "evidence": auto_quotes[scope]}
                            for key, (scope, task) in auto_tasks.items()
                        ]
                    if turn.phase == "review" and previous and auto_whole_mode is not None:
                        if auto_whole_mode == "fail":
                            raise RuntimeError("Fixture completion review failed")
                        reply["todo_dispositions"][by_key["first.intent"]] = {
                            "disposition": "continuing" if auto_whole_mode == "reopen" else "resolved",
                            "reason": "Rechecked the original purpose.",
                            "evidence": auto_replacement,
                        }
                        reply["new_todos"] = [{
                            "issue_key": "after.whole", "scope": "reflection", "related_sections": ["reflection"],
                            "task": "Explain why cooperation changes the outcome.", "importance": "required",
                            "reason": "A further deciding detail is needed.", "evidence": auto_quotes["reflection"],
                        }]
                    if kind == "start" and target == by_key.get("first.intent"):
                        reply["proposal"] = {"operation": "append", "section": "intent", "detail": None,
                                             "replacement": auto_replacement, "reason": "Make trust observable."}
                    if kind == "start" and target == by_key.get("next.experience"):
                        reply["question"] = auto_question
                        reply["continuity_basis"] = ["scope:experience"]
                        if auto_guide_mode in ("hold", "hold-fail"):
                            auto_ready.set()
                            try:
                                while not auto_release.is_set():
                                    await asyncio.sleep(0.01)
                            except asyncio.CancelledError:
                                reply["question"] = late_question
                                reply["proposal"] = {
                                    "operation": "append", "section": "experience", "detail": None,
                                    "replacement": "This draft arrived after the task stopped.", "reason": "Too late.",
                                }
                        if auto_guide_mode in ("fail", "hold-fail"):
                            raise RuntimeError("Fixture next guide failed")
                    if payload["author_input"] == auto_resolving_answer or (
                        turn.phase == "review" and previous and auto_review_resolves_first
                    ):
                        reply["todo_dispositions"][by_key["first.intent"]] = {
                            "disposition": "resolved", "reason": "The revised purpose is supported.",
                            "evidence": auto_replacement,
                        }
                    if kind == "review_items" and action["current_todo_id"] == by_key.get("first.intent"):
                        if auto_review_fails:
                            auto_review_fails = False
                            raise RuntimeError("Fixture applied review failed")
                        reply["todo_dispositions"][action["current_todo_id"]] = {
                            "disposition": "resolved", "reason": "The shopkeeper's action is concrete.",
                            "evidence": auto_replacement,
                        }
                if action.get("kind") == "review_items":
                    item_review_calls.append(action)
                    if action.get("proposal_id") and replacement in payload["draft"] and not item_review_failed:
                        item_review_failed = True
                        raise RuntimeError("Fixture interruption after application")
                    observer("thread_configuration", {"source": "thread/start", "thread_id": "item-review",
                                                      "model": "item-review-model", "effort": "low"})
                    observer("turn_submit_attempt", {"thread_id": "item-review", "call_id": "item-review-call"})
                    observer("turn_started", {"thread_id": "item-review", "turn_id": "item-review-turn"})
                    observer("response_usage", {"provider": "codex", "call_id": "item-review-call",
                             "thread_id": "item-review", "turn_id": "item-review-turn",
                             "input_tokens": 1_001_000, "output_tokens": 8_217})
                    structure = inspect_outline(payload["draft"])
                    reply.update(question=None, focus=None, suggested_preset=None, switch=None, proposal=None)
                    reply["dependencies"] = [{"effect": "message", "requires": []}]
                    reply["scope_assessments"] = []
                    for key in dict.fromkeys(key for scopes in action["assessment_scopes"].values() for key in scopes):
                        source = structure.scope_text(key) or ""
                        quote = next((line[:140] for raw in source.splitlines()
                                      if (line := raw.strip().removeprefix("- "))
                                      and substantive_evidence(source, line[:140])), None)
                        reply["scope_assessments"].append({
                            "section": key, "satisfied": quote is not None, "evidence": quote,
                            "reason": "The current item was inspected.", "related_evidence": [],
                        })
                    reply["item_reviews"] = {key: {"coverage": "complete", "summary": "Checked the current item."}
                                             for key in action["required_scopes"]}
                    reply["relationship_review"] = ({"coverage": "complete", "summary": "Checked the relationship."}
                                                    if action["relationship_required"] else None)
                return plot_fixture_result(turn, reply)
            if turn.phase == "placement":
                self.assertEqual(tuple(turn.payload["answers"].values()), (answer, additional_answer))
                if placement_fails:
                    raise RuntimeError("Fixture placement failed before write")
                placement_observer = reasoning_activity_observer()
                self.assertIsNotNone(placement_observer)
                placement_observer()
                request_progress_observer().append_reasoning_summary("Plot placement summary")
                ready.set()
                if not await asyncio.to_thread(release.wait, 10):
                    raise TimeoutError("The outline placement gate was not released.")
                return {"placements": {
                    selected: {"section": "experience", "detail": None} for selected in turn.payload["answers"]
                }}
            if turn.phase == "edit":
                if proposal_fails:
                    raise RuntimeError("Fixture edit proposal failed")
                model = edit_models.get(turn.payload["directive"])
                if model is not None:
                    observer("thread_configuration", {"source": "thread/start", "thread_id": "plot-thread",
                                                      "model": model, "effort": "high"})
                    observer("turn_submit_attempt", {"thread_id": "plot-thread", "call_id": "plot-edit-call"})
                    observer("turn_started", {"thread_id": "plot-thread", "turn_id": "plot-turn"})
                    observer("response_usage", {"provider": "codex", "call_id": "plot-edit-call",
                             "thread_id": "plot-thread", "turn_id": "plot-turn",
                             "input_tokens": 111, "output_tokens": 12})
                    return {"message": "현재 문안을 유지합니다.", "edit": None}
                placement_observer()
                ready.set()
                if not await asyncio.to_thread(release.wait, 10):
                    raise TimeoutError("The outline edit gate was not released.")
                selected = next(key for key, row in turn.payload["source"].items() if answer in row["text"])
                return {"message": "표현을 구체화했습니다.", "edit": {"source_id": selected, "replacement": replacement}}
            self.assertEqual(turn.phase, "transform")
            if transform_fails:
                raise RuntimeError("Fixture conversion failed before write")
            section = "experience" if turn.payload["target"] == "essay" else "evidence"
            return {"units": {
                key: {"action": "place", "section": section, "detail": None, "replacement": None, "merge_into": None}
                for key in turn.payload["source"]
            }}

        def outline(operation, **arguments):
            return request("editor-outline", operation=operation, arguments=arguments)

        def revisions(view):
            return {"revision": view["revision"], "state_revision": view["state_revision"]}

        def retry_entry(view, operation):
            entry, = [entry for entry in view["retry_requests"] if entry["operation"] == operation]
            return entry

        def retry_failed(view, operation):
            return outline("retry-request", **revisions(view), retry_id=retry_entry(view, operation)["id"])

        def settled(*, error=None, warning="", warning_code="incomplete"):
            deadline = monotonic() + 10
            while monotonic() < deadline:
                snapshot = outline("view")
                if snapshot["pending"] is None:
                    self.assertIsNone(snapshot["progress"])
                    self.assertFalse(snapshot["evaluating"])
                    self.assertFalse(snapshot["outline"]["evaluating"])
                    if error is None:
                        self.assertIsNone(snapshot["error"], snapshot)
                    else:
                        self.assertIn(error, snapshot["error"])
                    self.assertEqual(snapshot["history_warning"], warning)
                    self.assertEqual([item["code"] for item in snapshot["history_warnings"]],
                                     [warning_code] if warning else [])
                    return snapshot["outline"]
                sleep(0.01)
            self.fail("The graphical outline operation did not settle.")

        with (mock.patch("story_writing_agents.writing_session.run_plot_outline", plot),
              mock.patch.object(OutlineHelp, "review_applied_edit", observe_committed_review)):
            rejected, = exchange(frame(
                "wrong-outline", "editor-outline", operation="start",
                arguments={"path": "core_documents/part_outlines.md", "buffer": ""},
            ))
            self.assertFalse(rejected["ok"], rejected)
            started = outline("start", path=path, buffer="", item_review=True)["outline"]
            self.assertTrue(started["blank"])
            self.assertFalse(started["restored_work"])
            self.assertFalse(started["needs_initial_evaluation"])
            self.assertFalse(started["can_preview"])
            self.assertFalse({"text", "original", "conversion_original"} & started.keys())
            self.assertEqual(outline("document", source="original")["buffer"], "")
            outline("guide", revision=started["revision"], answer=answer, focus=None)
            try:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    held = outline("view")
                    if held.get("authentication") == {"provider": "antigravity", "status": "required"}:
                        break
                    sleep(0.01)
                self.assertEqual(held["authentication"], {"provider": "antigravity", "status": "required"})
                self.assertEqual(held["pending"], "guide")
                self.assertFalse(browser_started.is_set())
                self.assertEqual(outline("document", source="original")["buffer"], "")
                self.assertEqual(len(authentication_requests), 1)
                tokens = {"revision": held["outline"]["revision"],
                          "state_revision": held["outline"]["state_revision"]}
                stale, = exchange(frame(
                    "stale-plot-sign-in", "editor-outline", operation="sign-in",
                    arguments={**tokens, "request_id": "f" * 32},
                ))
                self.assertFalse(stale["ok"], stale)
                self.assertFalse(browser_started.is_set())
                outline("sign-in", **tokens, request_id=held["request_id"])
                self.assertTrue(browser_started.wait(5))
                signing = outline("view")
                self.assertEqual(signing["authentication"], {"provider": "antigravity", "status": "signing_in"})
                self.assertEqual(signing["request_id"], held["request_id"])
                self.assertEqual(signing["pending"], "guide")
                self.assertEqual(len(authentication_requests), 1)
            finally:
                browser_release.set()
            guided = settled()
            self.assertEqual(len(authentication_requests), 1)
            self.assertEqual(outline("view")["authentication"], {"provider": "antigravity", "status": "authenticated"})
            self.assertTrue(guided["can_preview"])
            self.assertEqual(guided["guidance"]["question"], "다음에는 어떤 장면을 보았나요?")
            outline("guide", **revisions(guided), answer=additional_answer, focus=None)
            guided = settled()
            preview = outline("preview", revision=guided["revision"], preset="essay")["outline"]
            self.assertTrue(preview["preview_open"])
            self.assertNotIn(answer, outline("document", source="draft")["buffer"])

            self.assertIsNone(preview["default_answer_id"])
            self.assertEqual([entry["text"] for entry in preview["answers"]], [answer, additional_answer])
            placement_fails = True
            outline("add", **revisions(preview), answer_ids=[entry["id"] for entry in preview["answers"]])
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertNotIn(answer, outline("document", source="draft")["buffer"])
            self.assertNotIn(additional_answer, outline("document", source="draft")["buffer"])
            placement_fails = False
            self.assertEqual(retry_failed(failed, "add")["pending"], "add")
            try:
                self.assertTrue(ready.wait(5), "The provider did not reach the placement gate.")
                waiting = outline("view")
                self.assertEqual(waiting["pending"], "add")
                self.assertEqual(set(waiting["progress"]), {
                    "elapsed_seconds", "reasoning_observed", "activity", "reasoning_summary",
                })
                self.assertTrue(waiting["progress"]["reasoning_observed"])
                self.assertEqual((waiting["progress"]["activity"], waiting["progress"]["reasoning_summary"]),
                                 ("Reasoning observed", "Plot placement summary"))
                self.assertGreaterEqual(waiting["progress"]["elapsed_seconds"], 0)
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    tick = outline("view")["progress"]
                    if tick["elapsed_seconds"] > waiting["progress"]["elapsed_seconds"]:
                        break
                    sleep(0.05)
                self.assertGreater(tick["elapsed_seconds"], waiting["progress"]["elapsed_seconds"])
                self.assertTrue(tick["reasoning_observed"])
                self.assertEqual(tick["reasoning_summary"], "Plot placement summary")
                self.assertTrue(waiting["outline"]["writing"])
                self.assertTrue(waiting["outline"]["notice"])
                self.assertNotIn(answer, outline("document", source="draft")["buffer"])
                blocked, = exchange(frame(
                    "busy-outline", "editor-outline", operation="edit",
                    arguments={"revision": preview["revision"], "buffer": "Competing edit"},
                ))
                self.assertFalse(blocked["ok"], blocked)
            finally:
                release.set()
            placed = settled()
            draft = outline("document", source="draft")["buffer"]
            self.assertEqual(draft.count(answer), 1)
            self.assertEqual(draft.count(additional_answer), 1)
            self.assertTrue(all(entry["applied"] for entry in placed["answers"]))
            group = outline("view")["history_group_id"]
            outline("propose", revision=placed["revision"], request="지금 문안을 유지해 주세요.")
            explained = settled()
            self.assertIsNone(explained["proposed_edit"])
            self.assertEqual(explained["guidance"]["message"], "현재 문안을 유지합니다.")
            self.assertEqual(outline("document", source="draft")["buffer"], draft)
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            explanation, = [turn for turn in turns if turn["text"] == "지금 문안을 유지해 주세요."]
            self.assertEqual((explanation["phase"], explanation["message"], explanation["plot_accepted"],
                              explanation["proposal_id"], explanation["state"]),
                             ("outline_edit", "현재 문안을 유지합니다.", True, None, "completed"))
            self.assertEqual(explanation["response_metadata"]["model"], "plot-model")
            self.assertEqual(explanation["response_metadata"]["effort"], "high")
            self.assertEqual((explanation["response_metadata"]["input_tokens"],
                              explanation["response_metadata"]["output_tokens"]), ("111", "12"))
            self.assertNotEqual(explanation["response_metadata"]["elapsed"], "미확인")
            self.assertEqual(explained["guidance"]["response_metadata"], explanation["response_metadata"])
            with mock.patch.object(writing_history, "_next_sequence", side_effect=OSError("Fixture disk full")):
                started = outline("propose", revision=explained["revision"], request="문안을 계속 유지해 주세요.")
                explained = settled(warning="이력 기록을 사용할 수 없습니다.", warning_code="unavailable")
            recent = outline("view")["settled_request"]
            live, = recent["responses"]
            self.assertEqual((recent["request_id"], live["record_id"], live["response"]),
                             (started["request_id"], None, "현재 문안을 유지합니다."))
            self.assertEqual((live["response_metadata"]["model"], live["response_metadata"]["effort"]),
                             ("plot-live", "high"))
            self.assertNotEqual(live["response_metadata"]["elapsed"], "미확인")
            self.assertEqual(explained["guidance"]["response_metadata"], live["response_metadata"])
            write_history = writing_history._write

            def only_partial_history(directory, name, value, *args, **kwargs):
                if isinstance(value, dict) and value.get("section") == "event":
                    event = value["content"]
                    if event["kind"] == "thread_configuration":
                        raise OSError("Fixture could not record provider configuration")
                    if event["kind"] == "outcome" and "response_metadata" in event["content"]:
                        facts = event["content"]
                        stored = {**facts["response_metadata"], "model": None, "effort": None}
                        value = {**value, "content": {**event, "content": {**facts, "response_metadata": stored}}}
                return write_history(directory, name, value, *args, **kwargs)

            with mock.patch.object(writing_history, "_write", only_partial_history):
                outline("propose", revision=explained["revision"], request="이번에도 문안을 유지해 주세요.")
                explained = settled(warning="이력 기록이 불완전합니다.")
            live_partial, = outline("view")["settled_request"]["responses"]
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            saved_partial, = [turn for turn in turns if turn["id"] == live_partial["record_id"]]
            self.assertEqual(saved_partial["response_metadata"]["model"], "미확인")
            self.assertEqual((live_partial["response_metadata"]["model"], live_partial["response_metadata"]["effort"]),
                             ("plot-partial", "high"))
            self.assertNotEqual(live_partial["response_id"], live["response_id"])
            self.assertEqual(explained["guidance"]["response_metadata"], live_partial["response_metadata"])
            proposal_fails = True
            with mock.patch.object(writing_history, "_next_sequence", side_effect=OSError("Fixture disk full")):
                outline("propose", **revisions(explained), request=unrecorded_directive)
                failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.",
                                 warning="이력 기록을 사용할 수 없습니다.", warning_code="unavailable")
            self.assertIsNone(retry_entry(failed, "propose")["record_id"])
            proposal_fails = False
            retry_failed(failed, "propose")
            explained = settled()
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            directive, = [turn for turn in turns if turn["text"] == unrecorded_directive]
            self.assertEqual((directive["phase"], directive["state"]), ("outline_edit", "completed"))

            ready.clear()
            release.clear()
            proposal_fails = True
            outline("propose", revision=explained["revision"], request="더 구체적으로 고쳐 주세요.")
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(outline("document", source="draft")["buffer"], draft)
            self.assertIsNone(retry_entry(failed, "propose")["text"])
            proposal_fails = False
            retry_failed(failed, "propose")
            try:
                self.assertTrue(ready.wait(5), "The provider did not reach the edit gate.")
                waiting = outline("view")
                self.assertEqual(waiting["pending"], "propose")
                self.assertFalse(waiting["progress"]["reasoning_observed"])
                self.assertEqual((waiting["progress"]["activity"], waiting["progress"]["reasoning_summary"]), (None, ""))
            finally:
                release.set()
            proposed = settled()
            self.assertEqual(outline("document", source="draft")["buffer"], draft)
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            directive, = [turn for turn in turns if turn["text"] == "더 구체적으로 고쳐 주세요."]
            self.assertEqual(directive["state"], "failed")
            proposal_id = proposed["proposed_edit"]["id"]
            applied = outline("apply-edit", revision=proposed["revision"], proposal_id=proposal_id, review_items=True)
            self.assertEqual(applied["pending"], "review-items")
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            written = outline("document", source="draft")["buffer"]
            self.assertEqual(written.count(replacement), 1)
            self.assertEqual(item_review_calls[-1]["proposal_id"], proposal_id)
            pending_scopes = failed["item_review"]["changed"]
            self.assertTrue(pending_scopes)
            outline("review-items", revision=failed["revision"], state_revision=failed["state_revision"], mode="changed")
            edit = settled()
            self.assertEqual(set(item_review_calls[-1]["required_scopes"]), set(pending_scopes))
            result = edit["item_review"]["results"][-1]
            self.assertEqual(result["response_metadata"]["model"], "item-review-model")
            self.assertEqual(result["response_metadata"]["effort"], "low")
            self.assertEqual((result["response_metadata"]["input_tokens"], result["response_metadata"]["output_tokens"]),
                             ("1.001M", "8,217"))
            item_history = request("editor-history-read", record_id=result["id"])
            self.assertEqual([section["response_metadata"] for section in item_history["transcript"]
                              if "response_metadata" in section], [result["response_metadata"]])
            self.assertTrue(result["response_metadata"]["elapsed"].endswith("초")
                            or result["response_metadata"]["elapsed"] == "0.1초 미만")
            self.assertEqual({row["scope"]: row["coverage"] for row in result["items"]},
                             dict.fromkeys(pending_scopes, "complete"))
            self.assertTrue(all(row["source_current"] is True for row in result["items"]))
            self.assertEqual({finding["reason"] for row in result["items"] for finding in row["assessments"]},
                             {"The current item was inspected."})
            self.assertEqual(edit["item_review"]["changed"], [])
            self.assertEqual(outline("document", source="draft")["buffer"], written)
            self.assertEqual(edit["revision"], failed["revision"])
            direct = written + "\n별도로 적은 관찰.\n"
            edited = outline("edit", revision=edit["revision"], buffer=direct)["outline"]
            stale, = exchange(frame(
                "stale-outline", "editor-outline", operation="apply",
                arguments={"path": path, "buffer": "다른 원문", "revision": edited["revision"]},
            ))
            self.assertFalse(stale["ok"], stale)
            clean = {"history_warnings": [], "history_warning": "", "persistence_notices": [],
                     "review_warning": None, "recovery_warning": ""}
            self.assertEqual(outline("apply", revision=edited["revision"], path=path, buffer=""),
                             {"buffer": direct, **clean})

            resumed = outline("start", path=path, buffer=direct, item_review=True)
            self.assertNotIn("history_incomplete", [notice["code"] for notice in resumed["persistence_notices"]])
            self.assertTrue(resumed["outline"]["restored_work"])
            restored_item = next(item for item in resumed["outline"]["item_review"]["results"] if item["id"] == result["id"])
            self.assertEqual(restored_item["response_metadata"], result["response_metadata"])
            self.assertEqual([row["assessments"] for row in restored_item["items"]],
                             [row["assessments"] for row in result["items"]])
            self.assertEqual(outline("document", source="draft")["buffer"], direct)
            restored_turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            self.assertEqual(next(turn for turn in restored_turns if turn["id"] == explanation["id"]), explanation)
            outline("close", **revisions(resumed["outline"]))

            history_started, history_release = Event(), Event()
            preview_started, preview_release = Event(), Event()
            history_store = writing_history.WritingHistoryStore
            read_outline_records = history_store.read_outline_records
            read_outline_record = history_store._read_outline_record
            preview_ids = ()
            first_later_id = None

            def hold_first_outline_read(store, group_id, record_ids, cache, *args, **kwargs):
                nonlocal preview_ids, first_later_id
                if history_reads.call_count == 1:
                    history_started.set()
                    if not history_release.wait(10):
                        raise AssertionError("The old outline restore was not released.")
                    raise OSError("The retired outline restore failed.")
                self.assertGreaterEqual(len(record_ids), 2)
                prefix_size = min(24, len(record_ids) // 2)
                preview_ids = record_ids[:prefix_size]
                first_later_id = record_ids[prefix_size]
                return read_outline_records(store, group_id, record_ids, cache, *args, **kwargs)

            def hold_later_outline_record(store, call, group_id, record_id, cache):
                if record_id == first_later_id:
                    preview_started.set()
                    if not preview_release.wait(10):
                        raise AssertionError("The later outline record was not released.")
                return read_outline_record(store, call, group_id, record_id, cache)

            phase_start = len(outline_phases)
            with (
                mock.patch.object(history_store, "read_outline_records", autospec=True,
                                  side_effect=hold_first_outline_read) as history_reads,
                mock.patch.object(history_store, "_read_outline_record", hold_later_outline_record),
            ):
                try:
                    opened = outline("start", path=path, buffer=direct, defer_history=True)["outline"]
                    self.assertEqual(outline("document", source="draft")["buffer"], direct)
                    history_reads.assert_not_called()
                    held = outline("history", group_id=group, before=None, include_preview=True)
                    self.assertEqual(held, {"history_state": "pending", "turns": [], "next_cursor": None})
                    self.assertTrue(history_started.wait(5))
                    blocked, = exchange(frame(
                        "pending-outline-message", "editor-outline", operation="guide",
                        arguments={**revisions(opened), "answer": "보내지 않는 답변", "focus": None},
                    ))
                    self.assertEqual((blocked["ok"], blocked["error"]), (False, "이전 대화를 불러오는 중입니다."))
                    draft_during_restore = direct + "\n복원 중에 추가한 관찰입니다.\n"
                    updated = outline("edit", **revisions(opened), buffer=draft_during_restore)["outline"]
                    outline("close", **revisions(updated))
                    reopened = outline("start", path=path, buffer=direct, defer_history=True)["outline"]
                    self.assertEqual(outline("document", source="draft")["buffer"], draft_during_restore)
                    history_release.set()
                    outline("history", group_id=group, before=None, include_preview=True)
                    self.assertTrue(preview_started.wait(5), "The later outline history read did not start.")
                    self.assertEqual(outline("history", group_id=group, before=None), held)
                    preview_turns = [turn for turn in restored_turns if turn["id"] in preview_ids]
                    self.assertTrue(any(turn["text"] or turn["message"] for turn in preview_turns))
                    preview = {"history_state": "pending", "turns": preview_turns, "next_cursor": None}
                    self.assertEqual(outline("history", group_id=group, before=None, include_preview=True), preview)
                    preview_blocked, = exchange(frame(
                        "preview-outline-message", "editor-outline", operation="guide",
                        arguments={**revisions(reopened), "answer": "같은 복원 중 답변", "focus": None},
                    ))
                    self.assertEqual((preview_blocked["ok"], preview_blocked["error"]),
                                     (False, "이전 대화를 불러오는 중입니다."))
                    self.assertEqual(outline("history", group_id=group, before=None, include_preview=True), preview)
                finally:
                    history_release.set()
                    preview_release.set()
                deadline = monotonic() + 5
                while (restored := outline("history", group_id=group, before=None))["history_state"] == "pending":
                    if monotonic() >= deadline:
                        self.fail("The reopened outline history did not settle.")
                    sleep(0.01)
                self.assertEqual(restored["history_state"], "ready")
                ids = [turn["id"] for turn in restored["turns"]]
                self.assertEqual(ids, [turn["id"] for turn in restored_turns])
                self.assertEqual(len(ids), len(set(ids)))
                self.assertIsNone(restored["next_cursor"])
                self.assertEqual(next(turn for turn in restored["turns"] if turn["id"] == explanation["id"]), explanation)
                self.assertEqual(outline("history", group_id=group, before=None), restored)
                self.assertEqual(history_reads.call_count, 2)
            self.assertEqual(len(outline_phases), phase_start)
            outline("discard", revision=reopened["revision"])
            legacy = "저장하지 않은 관찰입니다."
            started = outline("start", path=path, buffer=legacy)["outline"]
            transform_fails = True
            outline("transform", **revisions(started), preset="essay", proposal_id=None)
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(outline("document", source="draft")["buffer"], legacy)
            transform_fails = False
            whole_review_fails = True
            retry_failed(failed, "transform")
            converted_before_review = settled()
            self.assertFalse(any(row["operation"] == "transform" for row in converted_before_review["retry_requests"]))
            converted_text = outline("document", source="draft")["buffer"]
            whole_review_fails = False
            retry_failed(converted_before_review, "reevaluate")
            converted = settled()
            self.assertEqual(outline("document", source="draft")["buffer"], converted_text)
            self.assertEqual(converted["revision"], converted_before_review["revision"])
            self.assertTrue(converted["has_conversion_original"])
            self.assertEqual(outline("document", source="conversion")["buffer"], legacy)
            self.assertEqual(outline("document", source="original")["buffer"], legacy)

            outline("guide", revision=converted["revision"], answer=direction, focus=None)
            proposed = settled()
            self.assertEqual(proposed["preset"], "essay")
            swap = proposed["switch_suggestion"]
            self.assertEqual(swap["preset"], "commentary")
            outline("transform", revision=proposed["revision"], preset="commentary", proposal_id=swap["id"])
            switched = settled()
            self.assertEqual(switched["preset"], "commentary")
            self.assertIn(legacy, outline("document", source="draft")["buffer"])
            self.assertEqual(outline("discard", revision=switched["revision"]), clean)
            reopened = outline("start", path=path, buffer=legacy)["outline"]
            self.assertIsNone(reopened["preset"])
            outline("guide", revision=reopened["revision"], answer="Fixture provider failure", focus=None)
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.", warning="이력 기록이 불완전합니다.")
            self.assertEqual(outline("view")["history_warnings"], [])
            self.assertEqual(outline("discard", revision=failed["revision"]), clean)

            active = outline("start", path=path, buffer=legacy)["outline"]
            retry_author_fails = True
            with mock.patch.object(writing_history, "_next_sequence", side_effect=OSError("Fixture disk full")):
                original_attempt = outline("guide", **revisions(active), answer=retry_author, focus=None)
                failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.",
                                 warning="이력 기록을 사용할 수 없습니다.", warning_code="unavailable")
            button = retry_entry(failed, "guide")
            self.assertEqual((button["record_id"], button["text"]), (None, retry_author))
            self.assertEqual((button["request_id"], button["state"]), (original_attempt["request_id"], "failed"))
            self.assertTrue(button["error"])
            outline("close", **revisions(failed))
            reopened = outline("start", path=path, buffer=legacy)
            self.assertIsNone(reopened["pending"])
            self.assertEqual(retry_entry(reopened["outline"], "guide")["id"], button["id"])
            self.assertEqual(retry_author_calls, [retry_author])
            replayed = retry_failed(reopened["outline"], "guide")
            failed_again = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            latest = retry_entry(failed_again, "guide")
            self.assertNotEqual(latest["id"], button["id"])
            self.assertEqual((latest["origin_id"], latest["request_id"]), (button["id"], replayed["request_id"]))
            prior = next(row for row in failed_again["retry_failures"] if row["id"] == button["id"])
            self.assertEqual((prior["record_id"], prior["state"]), (None, "failed"))
            retry_author_fails = False
            retry_failed(failed_again, "guide")
            recovered = settled()
            self.assertEqual(retry_author_calls, [retry_author] * 3)
            self.assertEqual([answer["text"] for answer in recovered["answers"]], [retry_author])
            self.assertEqual(recovered["retry_requests"], [])
            self.assertEqual(outline("document", source="draft")["buffer"], legacy)
            outline("close", **revisions(recovered))
            archived = outline("start", path=path, buffer=legacy)["outline"]
            self.assertEqual([answer["text"] for answer in archived["answers"]], [retry_author])
            self.assertEqual(archived["retry_requests"], [])
            outline("discard", **revisions(archived))

            active = outline("start", path=path, buffer=semantic_text)["outline"]
            self.assertFalse(active["restored_work"])
            self.assertTrue(active["needs_initial_evaluation"])
            active = outline("preview", **revisions(active), preset=None)["outline"]
            ready.clear()
            release.clear()
            started_evaluation = outline("reevaluate", **revisions(active))
            try:
                self.assertTrue(started_evaluation["evaluating"])
                self.assertEqual(started_evaluation["pending"], "reevaluate")
                self.assertTrue(started_evaluation["outline"]["evaluating"])
                self.assertFalse(started_evaluation["outline"]["needs_initial_evaluation"])
                # The synchronous adapter admission owns the lock before polling the worker's lease.
                blocked, = exchange(frame(
                    "evaluation-admission-edit", "editor-outline", operation="edit",
                    arguments={**revisions(active), "buffer": semantic_text + "\nCompeting edit"},
                ))
                self.assertFalse(blocked["ok"], blocked)
                self.assertTrue(ready.wait(5), "The initial evaluation did not reach the gate.")
                waiting = outline("view")
                self.assertTrue(waiting["evaluating"])
                self.assertEqual(waiting["outline"]["draft_sha256"], active["draft_sha256"])
                self.assertEqual(waiting["outline"]["answers"], active["answers"])
                blocked, = exchange(frame(
                    "evaluation-active-edit", "editor-outline", operation="edit",
                    arguments={**revisions(waiting["outline"]), "buffer": semantic_text + "\nCompeting edit"},
                ))
                self.assertFalse(blocked["ok"], blocked)
                request_id = waiting["request_id"]
                self.assertEqual(request_id, started_evaluation["request_id"])
                stale, = exchange(frame(
                    "stale-evaluation-interrupt", "editor-outline", operation="interrupt",
                    arguments={**revisions(waiting["outline"]), "request_id": "f" * 32},
                ))
                self.assertFalse(stale["ok"], stale)
                interrupted = outline("interrupt", **revisions(waiting["outline"]), request_id=request_id)
                self.assertIsNone(interrupted["pending"])
                self.assertFalse(interrupted["evaluating"])
                self.assertEqual(interrupted["settled_request"]["request_id"], request_id)
                self.assertEqual(interrupted["settled_request"]["responses"], [])
                self.assertEqual(interrupted["error"], "플롯 설계 요청이 중단되었습니다.")
                self.assertEqual(interrupted["outline"]["retry_requests"], [])
                self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            finally:
                release.set()
            outline("reevaluate", **revisions(interrupted["outline"]))
            active = settled()
            self.assertFalse(active["needs_initial_evaluation"])
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            first_evaluation, = outline("view")["settled_request"]["responses"]
            first_intent, = (row for row in first_evaluation["review"]["items"] if row["scope"] == "intent")
            self.assertEqual([(row["satisfied"], row["reason"]) for row in first_intent["assessments"]],
                             [(True, semantic_review_reason)])
            ready.clear()
            release.clear()
            local = outline("guide", **revisions(active), answer="Fixture cancelled local guidance", focus=None)
            try:
                self.assertTrue(ready.wait(5), "The local guide did not reach the cancellation gate.")
                waiting = outline("view")
                self.assertEqual(waiting["request_id"], local["request_id"])
                self.assertFalse(waiting["evaluating"])
                queued = outline("reevaluate", **revisions(waiting["outline"]))
                self.assertEqual(queued["queued_review"], "reevaluate")
                self.assertEqual(queued["pending"], "guide")
                cancelled = outline("interrupt", **revisions(queued["outline"]), request_id=local["request_id"])
                self.assertIsNone(cancelled["pending"])
                self.assertIsNone(cancelled["queued_review"])
                self.assertEqual(cancelled["settled_request"]["request_id"], local["request_id"])
                self.assertEqual(cancelled["error"], "플롯 설계 요청이 중단되었습니다.")
                self.assertEqual(cancelled["outline"]["retry_requests"], [])
                self.assertIsNone(outline("view")["pending"])
                active = cancelled["outline"]
            finally:
                release.set()
            ready.clear()
            release.clear()
            phase_start = len(outline_phases)
            rejected = outline("guide", **revisions(active), answer=selection_question, focus=None)
            try:
                self.assertTrue(ready.wait(5), "The Plot selection failure did not reach GUIDE.")
                waiting = outline("view")
                queued = outline("reevaluate", **revisions(waiting["outline"]))
                self.assertEqual(queued["queued_review"], "reevaluate")
            finally:
                release.set()
            active = settled(error="선택한 모델 또는 추론 수준을 사용할 수 없습니다")
            stopped = outline("view")
            self.assertIsNone(stopped["queued_review"])
            self.assertFalse(stopped["settled_request"]["accepted"])
            self.assertEqual(stopped["settled_request"]["request_id"], rejected["request_id"])
            self.assertEqual(stopped["settled_request"]["responses"], [])
            self.assertEqual(outline_phases[phase_start:], ["guide"])
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            semantic_review_reason = "Rechecked the same draft."
            retry = outline("reevaluate", **revisions(active))
            self.assertNotEqual(retry["request_id"], rejected["request_id"])
            active = settled()
            self.assertEqual(outline_phases[phase_start:], ["guide", "review"])
            later_evaluation, = outline("view")["settled_request"]["responses"]
            self.assertNotEqual(later_evaluation["review"]["items"], first_evaluation["review"]["items"])
            ready.clear()
            release.clear()
            phase_start = len(outline_phases)
            outline("guide", **revisions(active), answer=natural_review, focus=None)
            try:
                self.assertTrue(ready.wait(5), "The natural-language evaluation request did not reach GUIDE.")
                waiting = outline("view")
                self.assertEqual(waiting["pending"], "guide")
                queued = outline("reevaluate", **revisions(waiting["outline"]))
                self.assertEqual(queued["queued_review"], "reevaluate")
            finally:
                release.set()
            active = settled()
            self.assertEqual(outline_phases[phase_start:], ["guide", "review"])
            self.assertIsNone(outline("view")["queued_review"])
            self.assertEqual(active["evaluation_state"], "current")
            outline("guide", **revisions(active), answer=semantic_answer, focus=None)
            active = settled()
            self.assertNotEqual(active["evaluation_state"], "current")
            self.assertIsNotNone(active["proposed_edit"])
            whole_review_fails = True
            outline("confirm-completion", **revisions(active))
            failed = settled(error="전체 개요 재평가를 직접 선택하거나 대화에서 요청할 수 있습니다.")
            whole_review_fails = False
            self.assertEqual(retry_failed(failed, "confirm-completion")["pending"], "confirm-completion")
            active = settled()
            self.assertEqual(active["status"], "in_progress")
            self.assertEqual(active["evaluation_state"], "current")
            self.assertFalse(active["needs_initial_evaluation"])
            self.assertEqual(active["draft_sha256"], sha256(semantic_text.encode()).hexdigest())
            self.assertEqual(active["evaluated_sha256"], active["draft_sha256"])
            detail = active["evaluation"]["overall_observation"]
            self.assertTrue(detail.startswith("Continue writing.\n\n"))
            self.assertRegex(detail, r"필드별 역할[^\n]*\n[^\n]+\n근거: .+“.+”")
            self.assertRegex(detail, r"핵심 연결[^\n]*\n[^\n]+\n근거: .+“.+”")
            self.assertFalse(active["evaluation_needs_refresh"])
            self.assertEqual(active["required_remaining"], 1)
            todo, = active["todos"]
            self.assertEqual((todo["scope"], list(todo["related_sections"]), todo["status"]),
                             ("overall", ["intent", "reflection"], "open"))
            self.assertEqual(list(todo["evidence"]), semantic_evidence)
            self.assertEqual(set(todo["actions"]), {"start", "complete", "defer", "exclude"})
            self.assertEqual(active["working_context"]["intent"], "A personal essay")
            self.assertEqual(active["current_section"], "experience")
            proposal = active["proposed_edit"]
            group = outline("view")["history_group_id"]
            card = next(item for item in active["proposal_history"] if item["edit"]["id"] == proposal["id"])
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            turn = next(item for item in turns if item["proposal_id"] == proposal["id"])
            self.assertEqual((turn["id"], turn["text"], turn["plot_accepted"], turn["phase"]),
                             (card["history_record_id"], semantic_answer, True, "outline_guide"))
            preview = outline("preview-edit", **revisions(active), proposal_id=proposal["id"])
            self.assertIn(proposal["replacement"], preview["buffer"])
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            returned = outline("reject-edit", **revisions(active), proposal_id=proposal["id"], reason="Change the wording.")
            self.assertEqual(returned["pending"], "follow-up")
            failure = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            pending, = failure["pending_feedback"]
            self.assertEqual((pending["proposal_id"], pending["reason"], pending["state"]),
                             (proposal["id"], "Change the wording.", "failed"))
            retry_failed(failure, "follow-up")
            rejected = settled()
            self.assertIsNone(rejected["proposed_edit"])
            self.assertFalse(rejected["pending_feedback"])
            self.assertEqual(rejected["revision"], active["revision"])
            self.assertGreater(rejected["state_revision"], active["state_revision"])
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            feedback_turns = [item for item in turns if item["action_proposal_id"] == proposal["id"]]
            self.assertEqual({(item["action"], item["state"]) for item in feedback_turns},
                             {("rejected", "failed"), ("rejected", "completed")})
            blocked, = exchange(frame(
                "stale-outline-state", "editor-outline", operation="decide-todo",
                arguments={**revisions(active), "todo_id": todo["id"], "action": "defer", "reason": "Later."},
            ))
            self.assertFalse(blocked["ok"], blocked)
            idea, = rejected["working_context"]["ideas"]
            before = len(outline_phases)
            for action, status in (("focus", "focused"), ("defer", "deferred"), ("reopen", "pending"),
                                   ("confirm", "confirmed"), ("reject", "rejected")):
                rejected = outline("decide-idea", **revisions(rejected), idea_id=idea["id"], action=action, reason=None)["outline"]
                actual, = rejected["working_context"]["ideas"]
                self.assertEqual((actual["id"], actual["status"], actual["source_scope"]), (idea["id"], status, idea["source_scope"]))
                self.assertEqual(actual["author_evidence"], f"{action}: {idea['id']}")
                self.assertNotIn(idea["id"], actual["display_author_evidence"])
            self.assertEqual(len(outline_phases), before)
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)

            def response_without_review_display(directory, name, value, *args, **kwargs):
                if isinstance(value, dict) and value.get("section") == "response":
                    content = {key: field for key, field in value["content"].items() if key != "outline_review_display"}
                    value = {**value, "content": content}
                return write_history(directory, name, value, *args, **kwargs)

            with mock.patch.object(writing_history, "_write", response_without_review_display):
                outline("reevaluate", **revisions(rejected))
                rejected = settled()
            legacy_evaluation, = outline("view")["settled_request"]["responses"]
            self.assertIn("review", legacy_evaluation)

            # The live JSON bridge must project one writer turn and one
            # substantive destination response, including in dialogue History.
            outline("guide", **revisions(rejected), answer=None, focus="experience")
            origin = settled()
            prior_question = origin["guidance"]["question"]
            phase_start = len(outline_phases)
            outline("discuss", **revisions(origin), topic=reflection_input, proposal_id=None)
            reflected = settled()
            self.assertEqual(outline_phases[phase_start:], ["guide", "guide"])
            self.assertEqual((reflected["current_section"], reflected["guidance"]["message"]),
                             ("reflection", destination_message))
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            writer, = (turn for turn in turns if turn["text"] == reflection_input)
            response, = (turn for turn in turns if turn["message"] == destination_message)
            self.assertEqual((writer["work_key"], writer["output_work_key"], writer["response"]),
                             ("scope:reflection", None, None))
            self.assertEqual((response["work_key"], response["output_work_key"]), ("scope:reflection", "scope:reflection"))
            self.assertFalse(any(routing_message in (turn["response"] or "") for turn in turns))

            phase_start = len(outline_phases)
            outline("discuss", **revisions(reflected), topic=reflection_return, proposal_id=None)
            rejected = settled()
            self.assertEqual(outline_phases[phase_start:], ["guide"])
            self.assertTrue(rejected["discussion_restored"])
            self.assertEqual((rejected["current_section"], rejected["guidance"]["question"]),
                             ("experience", prior_question))
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            reading_state = {
                "unread": [f"response:{group}"],
                "anchor": {"key": f"response:{group}", "offset": -8, "section": 1, "ratio": 0.25},
                "width": 512,
            }
            self.assertEqual(request("editor-outline-reading", group_id=group, state=reading_state), {"saved": True})
            self.assertEqual(request("editor-outline-reading", group_id=group, state=None), {"state": reading_state})
            self.assertEqual(request("editor-outline-reading", group_id="stale", state=reading_state), {"saved": False})
            self.assertEqual(request("editor-outline-reading", group_id="stale", state=None), {"state": None})
            review_key = f"review:{group}"
            review_reading = {"unread": [review_key],
                              "anchor": {"key": review_key, "offset": 12, "section": 2, "ratio": 0.75}}
            reading_state = {**reading_state, "review": review_reading}
            self.assertEqual(request("editor-outline-reading", group_id=group, state=reading_state), {"saved": True})
            malformed = {**reading_state, "unread": [], "review": {**review_reading, "anchor": {"key": review_key, "ratio": 2}}}
            self.assertEqual(request("editor-outline-reading", group_id=group, state=malformed), {"saved": False})
            outline("close", **revisions(rejected))
            rejected = outline("start", path=path, buffer=semantic_text)["outline"]
            self.assertEqual(request("editor-outline-reading", group_id=group, state=None), {"state": reading_state})
            self.assertTrue(rejected["restored_work"])
            self.assertTrue(rejected["discussion_restored"])
            self.assertEqual((rejected["current_section"], rejected["guidance"]["question"]),
                             ("experience", prior_question))
            self.assertEqual(outline_phases[phase_start:], ["guide"])
            restored_reviews = {turn["id"]: turn for turn in
                                request("editor-outline-dialogue", group_id=group, before=None)["turns"]}
            for evaluation in (first_evaluation, later_evaluation):
                self.assertEqual(restored_reviews[evaluation["record_id"]]["review"], evaluation["review"])
            legacy_turn = restored_reviews[legacy_evaluation["record_id"]]
            self.assertNotIn("review", legacy_turn)
            self.assertEqual((legacy_turn["review_kind"], legacy_turn["review_accepted"]), ("full-review", True))
            self.assertEqual(legacy_turn["message"], legacy_evaluation["response"])
            self.assertEqual(legacy_turn["response"], legacy_evaluation["response"])

            outline("start-todo", **revisions(rejected), todo_id=todo["id"])
            active = settled()
            self.assertEqual(active["current_todo_id"], todo["id"])
            deferred = outline("decide-todo", **revisions(active), todo_id=todo["id"],
                               action="defer", reason="Later.")["outline"]
            self.assertEqual(deferred["status"], "required_deferred")
            self.assertEqual(deferred["deferred_remaining"], 1)
            updated, = exchange(frame("plot-timeout", "timeout", value="300"))
            self.assertEqual(updated["state"]["timeoutSeconds"], 300)
            outline("reevaluate", **revisions(deferred))
            expired = settled(error="에이전트 응답 시간 초과 (300초).")
            self.assertFalse(expired["writing"])
            self.assertFalse(outline("view")["persistence_notices"])
            for field in ("evaluation", "evaluated_sha256", "todos", "working_context", "draft_sha256"):
                self.assertEqual(expired[field], deferred[field], field)
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            updated, = exchange(frame("plot-restore-timeout", "timeout", value="173"))
            self.assertEqual(updated["state"]["timeoutSeconds"], 173)
            outline("reevaluate", **revisions(expired))
            active = settled()
            self.assertEqual(active["todos"][0]["status"], "deferred")
            turns = request("editor-outline-dialogue", group_id=group, before=None)["turns"]
            self.assertIn("에이전트 응답 시간 초과 (300초).", [turn["error"] for turn in turns])
            outline("close", **revisions(active))
            changed = semantic_text + "\nIndependent editor change.\n"
            conflict = outline("start", path=path, buffer=changed)["outline"]
            self.assertEqual(conflict["recovery"], "conflict")
            self.assertFalse(conflict["restored_work"])
            self.assertFalse(conflict["needs_initial_evaluation"])
            self.assertEqual(set(conflict["document_sources"]), {"draft", "original", "recovered", "current"})
            self.assertEqual(outline("document", source="recovered")["buffer"], semantic_text)
            self.assertEqual(outline("document", source="current")["buffer"], changed)
            closed = outline("resolve-recovery", **revisions(conflict), choice="cancel", buffer=changed)
            self.assertTrue(closed["closed"])
            conflict = outline("start", path=path, buffer=changed)["outline"]
            restored = outline("resolve-recovery", **revisions(conflict), choice="resume", buffer=changed)["outline"]
            self.assertEqual(restored["recovery"], "ready")
            self.assertTrue(restored["restored_work"])
            self.assertFalse(restored["needs_initial_evaluation"])
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            outline("retry-checkpoint", **revisions(restored))
            restored = outline("view")["outline"]
            self.assertEqual(list(restored["todos"][0]["evidence"]), semantic_evidence)
            restored_card = next(item for item in restored["proposal_history"] if item["edit"]["id"] == proposal["id"])
            self.assertEqual(restored_card["history_record_id"], card["history_record_id"])
            reopened = outline("decide-todo", **revisions(restored), todo_id=todo["id"],
                               action="reopen", reason="Consider again.")["outline"]
            self.assertEqual(list(reopened["todos"][0]["decision_history"]), [{"action": "deferred", "reason": "Later."}])
            outline("reevaluate", **revisions(reopened))
            corrected = settled()
            updated, = corrected["todos"]
            self.assertEqual((updated["id"], updated["task"], updated["importance"], updated["reason"]),
                             (todo["id"], "Clarify the optional connection.", "improvement", "The connection is optional."))
            self.assertEqual((corrected["required_remaining"], corrected["improvement_remaining"]), (0, 1))
            self.assertEqual(list(updated["evidence"]), semantic_evidence)
            outline("reevaluate", **revisions(corrected))
            withdrawn = settled()
            retired, = withdrawn["todos"]
            self.assertEqual((retired["id"], retired["status"], retired["reason"], list(retired["actions"])),
                             (todo["id"], "withdrawn", "The prior judgment was invalid.", ["reopen"]))
            self.assertEqual((withdrawn["status"], withdrawn["required_remaining"], withdrawn["improvement_remaining"]),
                             ("complete", 0, 0))
            self.assertEqual(outline("document", source="draft")["buffer"], semantic_text)
            outline("close", **revisions(withdrawn))
            latest = changed + "\nA newer editor version.\n"
            conflict = outline("start", path=path, buffer=latest)["outline"]
            self.assertEqual(conflict["recovery"], "conflict")
            fresh = outline("resolve-recovery", **revisions(conflict), choice="current", buffer=latest)["outline"]
            current_group = outline("view")["history_group_id"]
            self.assertEqual(current_group, group)
            fresh_turns = request("editor-outline-dialogue", group_id=current_group, before=None)["turns"]
            self.assertFalse(fresh_turns)
            self.assertEqual(outline("document", source="draft")["buffer"], latest)
            outline("discard", **revisions(fresh))

            active = outline("start", path=path, buffer=structured_text, item_review=True)["outline"]
            active = outline("preview", **revisions(active), preset=None)["outline"]
            outline("reevaluate", **revisions(active))
            active = settled()
            self.assertEqual(active["required_remaining"], 1)
            self.assertTrue(active["actual_required_unmet"])
            todo, = (todo for todo in active["todos"] if todo["scope"] == structured_scope)
            states = {item["section"]: item for item in active["section_states"]}
            self.assertIn("창작 의도", states[structured_scope]["label"])
            self.assertEqual(states["overall"]["counts"]["required_remaining"], 1)
            theme = next(row for row in active["sections"] if row["key"] == "intent/f:theme")
            self.assertIn("주의 깊은 삶", structured_text[theme["start"]:theme["end"]])
            held = outline("decide-todo", **revisions(active), todo_id=todo["id"],
                           action="defer", reason="Later.")["outline"]
            self.assertEqual(held["deferred_remaining"], 1)
            opened = outline("decide-todo", **revisions(held), todo_id=todo["id"],
                             action="reopen", reason=None)["outline"]
            outline("propose", **revisions(opened), request=structured_value, focus=structured_scope)
            guided = settled()
            self.assertEqual(guided["current_section"], structured_scope)
            proposal = guided["proposed_edit"]
            self.assertEqual(proposal["section"], structured_scope)
            preview = outline("preview-edit", **revisions(guided), proposal_id=proposal["id"])["buffer"]
            self.assertIn("- 창작 의도: " + structured_value, preview)
            self.assertEqual(outline("document", source="draft")["buffer"], structured_text)
            applying = outline("apply-edit", **revisions(guided), proposal_id=proposal["id"], review_items=True)
            self.assertEqual(applying["pending"], "review-items")
            applied = settled()
            self.assertEqual(outline("document", source="draft")["buffer"], preview)
            self.assertEqual(tuple(item_review_calls[-1]["required_scopes"]), (structured_scope,))
            self.assertEqual(applied["item_review"]["changed"], [])
            self.assertFalse(applied["feedback_pending"])
            completed = applied
            self.assertTrue(completed["complete"])
            self.assertFalse(completed["actual_required_unmet"])
            outline("close", **revisions(completed))
            restored = outline("start", path=path, buffer=structured_text)["outline"]
            self.assertTrue(restored["restored_work"])
            self.assertTrue(restored["complete"])
            self.assertEqual(outline("document", source="draft")["buffer"], preview)
            outline("discard", **revisions(restored))

            active = outline("start", path=path, buffer=policy_text)["outline"]
            active = outline("preview", **revisions(active), preset=None)["outline"]
            outline("reevaluate", **revisions(active))
            active = settled()
            self.assertEqual(active["required_remaining"], 1)
            self.assertTrue(active["actual_required_unmet"])
            scope_task = next(todo for todo in active["todos"] if todo["scope"] == policy_scope)
            actions = scope_task["actions"]
            self.assertIn("keep_detail", actions)
            self.assertNotIn("complete", actions)
            self.assertNotIn("exclude", actions)
            active = outline("decide-todo", **revisions(active), todo_id=scope_task["id"],
                             action="keep_detail", reason="Keep the cited details.")["outline"]
            self.assertFalse(active["actual_required_unmet"])
            omitted = next(todo for todo in active["todos"] if todo["scope"] == "intent/f:message")
            self.assertIn("omit_optional", omitted["actions"])
            active = outline("decide-todo", **revisions(active), todo_id=omitted["id"],
                             action="omit_optional", reason="No intended message.")["outline"]
            self.assertTrue(active["complete"])
            self.assertEqual(outline("document", source="draft")["buffer"], policy_text)
            fields = {item["section"]: item for item in active["section_states"]}
            self.assertEqual(fields["intent/f:reader_experience"]["optional_action"], "omit_optional")
            active = outline("decide-optional", **revisions(active), section="intent/f:reader_experience",
                             action="omit_optional")["outline"]
            fields = {item["section"]: item for item in active["section_states"]}
            self.assertEqual(fields["intent/f:reader_experience"]["optional_action"], "reopen")
            active = outline("decide-optional", **revisions(active), section="intent/f:reader_experience",
                             action="reopen")["outline"]
            self.assertEqual(next(item for item in active["section_states"]
                                  if item["section"] == "intent/f:reader_experience")["optional_action"], "omit_optional")
            outline("discard", **revisions(active))

            # The document-shaped editor is a read projection and a qualified
            # author mutation of the same working Markdown, not a second draft.
            lock_source = structured_text.replace("주의 깊은 삶", "주의 깊은 삶 🧭").replace(
                "## 경험 및 관찰", "> 편집 보호 검사\n\n| 항목 | 메모 |\n| --- | --- |\n| 산책 | 그대로 |\n\n## 경험 및 관찰",
            )

            def structured_change(view, **change):
                return outline("edit-structured", **revisions(view), change=change)["outline"]

            def reject_change(view, **change):
                rejected, = exchange(frame("structured-rejection", "editor-outline", operation="edit-structured",
                                           arguments={**revisions(view), "change": change}))
                self.assertFalse(rejected["ok"], rejected)

            theme_key = "intent/f:theme"
            active = outline("start", path=path, buffer=lock_source)["outline"]
            active = outline("preview", **revisions(active), preset=None)["outline"]
            ready.clear()
            release.clear()
            outline("reevaluate", **revisions(active))
            try:
                self.assertTrue(ready.wait(5), "The structured evaluation did not reach its gate.")
                waiting = outline("view")["outline"]
                reject_change(waiting, kind="set-field", key=theme_key, value="평가 중 변경")
                self.assertEqual(outline("document", source="draft")["buffer"], lock_source)
            finally:
                release.set()
            active = settled()
            self.assertEqual(active["evaluation_state"], "current")
            changed = structured_change(active, kind="set-field", key=theme_key, value="주의 깊은 삶 🌱")
            self.assertEqual(outline("document", source="draft")["buffer"], lock_source.replace("🧭", "🌱"))
            self.assertNotEqual(changed["evaluation_state"], "current")
            outline("discard", **revisions(changed))

            source = lock_source.replace("\n", "\r\n")
            phase_start = len(outline_phases)
            active = outline("start", path=path, buffer=source)["outline"]
            reject_change(active, kind="set-field", key=theme_key, value="편집 열기 전")
            active = outline("preview", **revisions(active), preset=None)["outline"]
            projected = outline("document", source="draft")
            editor = projected["structured_editor"]
            self.assertTrue(editor["available"], editor["reason"])
            self.assertEqual(revisions(editor), revisions(active))
            nodes = {item["key"]: item for item in editor["nodes"]}
            theme = nodes[theme_key]
            self.assertEqual((theme["kind"], theme["parent"], theme["value"], theme["present"]),
                             ("field", "intent", "주의 깊은 삶 🧭", True))
            self.assertIn("주의 깊은 삶 🧭", source[theme["start"]:theme["end"]])
            self.assertFalse(nodes[structured_scope]["present"])
            self.assertTrue(nodes[structured_scope]["required"])
            raw_ranges = [source[item["start"]:item["end"]] for item in editor["nodes"] if item["kind"] == "unclassified"]
            self.assertIn("| 산책 | 그대로 |", "".join(raw_ranges))
            self.assertEqual(projected["buffer"], source)
            self.assertEqual(outline("document", source="original")["buffer"], source)
            self.assertEqual(outline("view")["outline"], active)
            self.assertEqual(len(outline_phases), phase_start)

            changed = structured_change(active, kind="set-field", key=theme_key, value="주의 깊은 삶 🌱")
            expected = source.replace("주의 깊은 삶 🧭", "주의 깊은 삶 🌱")
            self.assertEqual(outline("document", source="draft")["buffer"], expected)
            self.assertEqual(outline("document", source="original")["buffer"], source)
            self.assertGreater(changed["revision"], active["revision"])
            self.assertNotEqual(changed["evaluation_state"], "current")
            reject_change(active, kind="set-field", key=theme_key, value="오래된 요청")
            reject_change({**changed, "state_revision": active["state_revision"]}, kind="set-field",
                          key=theme_key, value="오래된 상태")
            record = "experience/r:observation:산책"
            reject_change(changed, kind="delete-record", key=record, confirmed=False)
            reject_change(changed, kind="rename-record", key=record, title="새 제목", confirmed=False)
            reject_change(changed, kind="set-field", key=theme_key, value="값", unexpected=True)
            self.assertEqual(outline("document", source="draft")["buffer"], expected)
            self.assertEqual(outline("view")["outline"], changed)
            self.assertEqual(len(outline_phases), phase_start)
            outline("close", **revisions(changed))
            restored = outline("start", path=path, buffer=source)["outline"]
            self.assertTrue(restored["restored_work"])
            self.assertEqual(outline("document", source="draft")["buffer"], expected)
            self.assertEqual(outline("document", source="original")["buffer"], source)
            outline("discard", **revisions(restored))

            # A free or ambiguous outline stays accessible as one raw buffer.
            duplicate = source.replace("- 핵심 주제: 주의 깊은 삶 🧭", "- 핵심 주제: 주의 깊은 삶 🧭\r\n- 핵심 주제: 중복")
            for invalid in ("자유 형식의 원고", duplicate):
                active = outline("start", path=path, buffer=invalid)["outline"]
                active = outline("preview", **revisions(active), preset=None)["outline"]
                document = outline("document", source="draft")
                self.assertFalse(document["structured_editor"]["available"])
                self.assertTrue(document["structured_editor"]["reason"])
                self.assertEqual(document["buffer"], invalid)
                reject_change(active, kind="set-field", key=theme_key, value="변경 금지")
                self.assertEqual(outline("document", source="draft")["buffer"], invalid)
                if invalid == duplicate:
                    repaired = outline("edit", **revisions(active), buffer=source)["outline"]
                    self.assertTrue(outline("document", source="draft")["structured_editor"]["available"])
                    active = repaired
                outline("discard", **revisions(active))

            from story_writing_agents.advisory_native_read import NativeReadInvocation, NativeReadRequest, NativeVirtualSnapshot
            from story_writing_agents.writing_artifacts import ArtifactLineRange, MAX_REFERENCE_UTF8_BYTES

            weather_path = "manuscript/reference-weather.md"
            weather = worktree / weather_path
            lines = [f"관측 자료 {number:02d}\r\n".encode() for number in range(1, 19)]
            weather.write_bytes(b"".join(lines))
            self.addCleanup(weather.unlink, missing_ok=True)
            initial_sha = sha256(weather.read_bytes()).hexdigest()
            saved_outline_sha = sha256((worktree / path).read_bytes()).hexdigest()
            buffer = "# 전체 개요\n\n- 기본 조합: 에세이\n\n## 경험 또는 관찰\n\nA storm approaches.\n"
            started = outline("start", path=path, buffer=buffer)
            self.assertEqual(started["reference_selections"], [])
            active = outline("preview", **revisions(started["outline"]), preset=None)["outline"]
            self.assertIn(weather_path, request("editor-references")["paths"])
            manual, = exchange(frame("manual-review-path", "editor-conversation-revision", path=weather_path))
            self.assertFalse(manual["ok"], manual)
            self.assertEqual(outline("reference-source", path=weather_path), {"sha256": initial_sha, "lines": 18})
            self.assertEqual(outline("reference-source", path=path), {"sha256": saved_outline_sha, "lines": 1800})

            def reference(source, start=None, end=None):
                return {"path": source, "line_range": None if start is None else {"start": start, "end": end}}

            def replace_references(view, references, *, reselect=(), expected_versions=()):
                return outline("replace-references", **revisions(view), references=references,
                               reselect=list(reselect), expected_versions=list(expected_versions))

            def rejected_reference_update(view, references, **options):
                rejected, = exchange(frame("reference-rejection", "editor-outline", operation="replace-references",
                                           arguments={**revisions(view), "references": references, **options}))
                self.assertFalse(rejected["ok"], rejected)

            whole = reference(weather_path)
            first, second = reference(weather_path, 2, 4), reference(weather_path, 10, 15)
            saved_range = reference(path, 1, 2)
            before_count = len(outline_phases)
            selected = replace_references(active, [whole])
            self.assertEqual([(row["path"], row["line_range"], row["status"]) for row in selected["reference_selections"]],
                             [(weather_path, None, "ready")])
            active = selected["outline"]
            spans = [first, second, saved_range]
            versions = [{**first, "sha256": initial_sha}, {**second, "sha256": initial_sha},
                        {**saved_range, "sha256": saved_outline_sha}]
            selected = replace_references(active, [first, second, first, saved_range], expected_versions=versions)
            self.assertEqual([{"path": row["path"], "line_range": row["line_range"]}
                              for row in selected["reference_selections"]], spans)
            self.assertEqual(len(outline_phases), before_count)
            self.assertEqual(outline("document", source="draft")["buffer"], buffer)
            stale = active
            active = selected["outline"]
            rejected_reference_update(stale, [])
            rejected_reference_update(active, [reference(weather_path, 15, 10)])
            self.assertEqual(outline("references"), {"selections": selected["reference_selections"], "read_only": False})

            outline("discuss", **revisions(active), topic=reference_topic, proposal_id=None)
            active = settled()
            card = active["proposed_edit"]
            self.assertIsNotNone(card)
            first_turn = reference_turns[-1]
            self.assertEqual(first_turn.phase, "guide")
            self.assertEqual(plot_fixture_payload(first_turn)["draft"], buffer)
            advertised = first_turn.payload["reference_catalog"]["sources"]
            self.assertEqual([(item["path"], item["start_line"], item["end_line"]) for item in advertised[:3]],
                             [("saved/" + weather_path, 2, 4), ("saved/" + weather_path, 10, 15), ("saved/" + path, 1, 2)])
            self.assertNotEqual(saved_outline_sha, next(item["sha256"] for item in advertised if item["path"] == "outline/draft"))
            selected_refs = [item for item in first_turn.references if item.writer_selected]
            with NativeReadInvocation.capture_virtual(tuple(
                NativeVirtualSnapshot(item.path, item.text.encode(), item.start_line, item.end_line, writer_selected=True)
                for item in selected_refs
            ), max_output_utf8_bytes=MAX_REFERENCE_UTF8_BYTES) as invocation:
                sources = invocation.approved_sources
                for offset, (begin, end) in enumerate(((2, 4), (10, 15))):
                    native_request = NativeReadRequest(invocation.read_ids[offset], sources[offset].source_id,
                                                       ArtifactLineRange(begin, end))
                    returned = invocation.serve(native_request).split("\n", 1)[1]
                    self.assertEqual(returned.encode(), b"".join(lines[begin - 1:end]))
                denied = NativeReadRequest(invocation.read_ids[2], sources[0].source_id, ArtifactLineRange(5, 9))
                with self.assertRaisesRegex(ValueError, "approved source range"):
                    invocation.serve(denied)

            # A newly chosen span cannot commit against metadata from an older saved revision.
            replacement_span = reference(weather_path, 16, 18)
            lines[0] = b"Edited outside both selected ranges\r\n"
            weather.write_bytes(b"".join(lines))
            latest_sha = sha256(weather.read_bytes()).hexdigest()
            rejected_reference_update(active, [replacement_span, second, saved_range],
                                      expected_versions=[{**replacement_span, "sha256": initial_sha}])
            retained = outline("references")["selections"]
            self.assertEqual([{"path": row["path"], "line_range": row["line_range"]} for row in retained], spans)
            self.assertEqual([row["current_sha256"] for row in retained[:2]], [latest_sha] * 2)
            before_count = len(outline_phases)
            before_history = active["history_refs"]
            changed = replace_references(active, [replacement_span, second, saved_range],
                                         expected_versions=[{**replacement_span, "sha256": latest_sha}])
            active = changed["outline"]
            self.assertEqual((active["proposed_edit"], len(outline_phases)), (card, before_count))
            self.assertEqual(active["history_refs"], before_history)
            self.assertEqual(outline("document", source="draft")["buffer"], buffer)

            ready.clear()
            release.clear()
            pending = outline("discuss", **revisions(active), topic=reference_pending, proposal_id=None)
            try:
                admitted = outline("references")
                self.assertTrue(admitted["read_only"])
                self.assertEqual(admitted["selections"], changed["reference_selections"])
                rejected_reference_update(pending["outline"], [])
                self.assertTrue(ready.wait(5), "The reference request did not reach the gate.")
                waiting = outline("view")
                self.assertTrue(outline("references")["read_only"])
                rejected_reference_update(waiting["outline"], [])
                self.assertEqual([item.start_line for item in reference_turns[-1].references if item.writer_selected],
                                 [16, 10, 1])
                stopped = outline("interrupt", **revisions(waiting["outline"]), request_id=waiting["request_id"])
                self.assertIsNone(stopped["pending"])
            finally:
                release.set()
            active = stopped["outline"]

            lines[9] = b"Changed inside selected range\r\n"
            weather.write_bytes(b"".join(lines))
            latest_sha = sha256(weather.read_bytes()).hexdigest()
            statuses = outline("references")["selections"]
            self.assertEqual([row["status"] for row in statuses], ["ready", "reselect", "ready"])
            selected = replace_references(active, [replacement_span, second, saved_range], reselect=[second],
                                          expected_versions=[{**second, "sha256": latest_sha}])
            self.assertEqual([row["status"] for row in selected["reference_selections"]], ["ready"] * 3)
            active = selected["outline"]
            outline("close", **revisions(active))
            restored = outline("start", path=path, buffer=buffer)
            self.assertTrue(restored["outline"]["restored_work"])
            self.assertEqual(restored["reference_selections"], selected["reference_selections"])
            weather.unlink()
            self.assertEqual(outline("reference-source", path=weather_path), {"sha256": None, "lines": None})
            self.assertEqual([row["status"] for row in outline("references")["selections"]],
                             ["unavailable", "unavailable", "ready"])
            cleared = replace_references(restored["outline"], [])
            self.assertEqual(cleared["reference_selections"], [])
            outline("discard", **revisions(cleared["outline"]))
            fresh = outline("start", path=path, buffer=buffer)
            self.assertEqual(fresh["reference_selections"], [])
            self.assertFalse(fresh["outline"]["restored_work"])
            outline("discard", **revisions(fresh["outline"]))

            def start_auto_work():
                calls_before = len(auto_calls)
                opened = outline("start", path=path, buffer=auto_text, item_review=True, auto_continue=True)
                self.assertIsNone(opened["pending"])
                self.assertEqual(len(auto_calls), calls_before)
                preview = outline("preview", **revisions(opened["outline"]), preset=None)["outline"]
                outline("reevaluate", **revisions(preview))
                evaluated = settled()
                self.assertIsNone(evaluated["current_todo_id"])
                self.assertEqual([row[0] for row in auto_calls[calls_before:]], ["review"])
                tasks = {todo["issue_key"]: todo["id"] for todo in evaluated["todos"]}
                outline("start-todo", **revisions(evaluated), todo_id=tasks["first.intent"])
                return settled(), tasks

            def await_auto_guide():
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    waiting = outline("view")
                    if waiting["pending"] == "auto-guide" and auto_ready.is_set():
                        return waiting
                    sleep(0.01)
                self.fail("The next task's guide did not reach the provider gate.")

            active, tasks = start_auto_work()
            first, next_todo = tasks["first.intent"], tasks["next.experience"]
            auto_review_fails = True
            auto_guide_mode = "hold-fail"
            previous_calls = len(auto_calls)
            proposal_id = active["proposed_edit"]["id"]
            applying = outline("apply-edit", **revisions(active), proposal_id=proposal_id, review_items=True)
            self.assertEqual(applying["pending"], "review-items")
            review_failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(review_failed["current_todo_id"], first)
            self.assertIsNone(review_failed["auto_guide_retry_todo_id"])
            self.assertEqual([row[1] for row in auto_calls[previous_calls:]], ["review_items"])
            self.assertEqual(outline("document", source="draft")["buffer"].count(auto_replacement), 1)

            retried = retry_failed(review_failed, "review-items")
            self.assertEqual(retried["pending"], "review-items")
            try:
                waiting = await_auto_guide()
                self.assertEqual(waiting["outline"]["current_todo_id"], next_todo)
                self.assertEqual(waiting["settled_request"]["request_id"], retried["request_id"])
                self.assertNotEqual(waiting["request_id"], retried["request_id"])
            finally:
                auto_release.set()
            guide_failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(guide_failed["current_todo_id"], next_todo)
            self.assertEqual(guide_failed["auto_guide_retry_todo_id"], next_todo)
            self.assertFalse(guide_failed["pending_feedback"])
            self.assertEqual(next(todo["status"] for todo in guide_failed["todos"] if todo["id"] == first), "completed")
            self.assertEqual(guide_failed["item_review"]["results"][-1]["current_todo_id"], first)
            failed_guide = outline("view")["settled_request"]
            self.assertEqual(failed_guide["operation"], "auto-guide")
            self.assertNotEqual(failed_guide["request_id"], retried["request_id"])
            self.assertEqual([row[1:3] for row in auto_calls[previous_calls:]],
                             [("review_items", None), ("review_items", None), ("start", next_todo)])

            auto_release.clear()
            auto_ready.clear()
            auto_guide_mode = "hold"
            guide_retry_id = retry_entry(guide_failed, "auto-guide")["id"]
            retry_guide = retry_failed(guide_failed, "auto-guide")
            try:
                waiting = await_auto_guide()
                self.assertEqual(waiting["request_id"], retry_guide["request_id"])
                self.assertEqual(waiting["outline"]["current_todo_id"], next_todo)
                duplicate, = exchange(frame(
                    "duplicate-outline-retry", "editor-outline", operation="retry-request",
                    arguments={**revisions(waiting["outline"]), "retry_id": guide_retry_id},
                ))
                self.assertFalse(duplicate["ok"], duplicate)
                self.assertEqual(outline("view")["request_id"], retry_guide["request_id"])
            finally:
                auto_release.set()
            guided = settled()
            self.assertEqual(guided["guidance"]["question"], auto_question)
            self.assertIsNone(guided["auto_guide_retry_todo_id"])
            self.assertEqual(guided["retry_requests"], [])
            self.assertEqual(auto_calls[previous_calls + 3:], [("guide", "start", next_todo, None)])
            outline("discard", **revisions(guided))

            active, tasks = start_auto_work()
            before_defer = len(auto_calls)
            deferred = outline("decide-todo", **revisions(active), todo_id=tasks["first.intent"],
                               action="defer", reason="Return to this later.")
            self.assertIsNone(deferred["outline"]["current_todo_id"])
            self.assertIsNone(outline("view")["pending"])
            self.assertEqual(len(auto_calls), before_defer)
            outline("discard", **revisions(deferred["outline"]))

            for operator in ("start-todo", "finish-work"):
                active, tasks = start_auto_work()
                first, next_todo, other = (tasks[key] for key in ("first.intent", "next.experience", "other.reflection"))
                auto_release.clear()
                auto_ready.clear()
                previous_calls = len(auto_calls)
                outline("decide-todo", **revisions(active), todo_id=first,
                        action="complete", reason="The current task was resolved.")
                try:
                    waiting = await_auto_guide()
                    self.assertEqual(waiting["outline"]["current_todo_id"], next_todo)
                    self.assertEqual(auto_calls[previous_calls:], [("guide", "start", next_todo, None)])
                    arguments = {"todo_id": other} if operator == "start-todo" else {}
                    changed = outline(operator, **revisions(waiting["outline"]), **arguments)
                finally:
                    auto_release.set()
                superseded = changed["settled_request"]
                self.assertEqual((superseded["request_id"], superseded["superseded"], superseded["responses"], superseded["error"]),
                                 (waiting["request_id"], True, [], None))
                if operator == "start-todo":
                    selected = settled()
                    self.assertEqual(selected["current_todo_id"], other)
                    self.assertEqual(auto_calls[previous_calls + 1:], [("guide", "start", other, None)])
                else:
                    selected = changed["outline"]
                    self.assertTrue(selected["work_paused"])
                    self.assertIsNone(changed["pending"])
                    self.assertEqual(len(auto_calls), previous_calls + 1)
                self.assertNotEqual((selected["guidance"] or {}).get("question"), late_question)
                self.assertIsNone(selected["proposed_edit"])
                self.assertIsNone(selected["auto_guide_retry_todo_id"])
                self.assertEqual(selected["retry_requests"], [])
                self.assertEqual(next(todo["status"] for todo in selected["todos"] if todo["id"] == first), "completed")
                outline("discard", **revisions(selected))

            auto_guide_mode = "succeed"
            for operation in ("guide", "reevaluate"):
                active, tasks = start_auto_work()
                first, next_todo = tasks["first.intent"], tasks["next.experience"]
                outline("start-todo", **revisions(active), todo_id=next_todo)
                earlier = settled()
                self.assertEqual(earlier["guidance"]["question"], auto_question)
                outline("start-todo", **revisions(earlier), todo_id=first)
                active = settled()
                previous_calls = len(auto_calls)
                edited_text = auto_text.replace(auto_quotes["intent"], auto_quotes["intent"] + "\n\n" + auto_replacement)
                edited = outline("edit", **revisions(active), buffer=edited_text)
                self.assertEqual((edited["outline"]["current_todo_id"], edited["pending"]), (first, None))
                self.assertEqual(len(auto_calls), previous_calls)
                active = edited["outline"]
                auto_review_resolves_first = operation == "reevaluate"
                arguments = {"answer": auto_resolving_answer, "focus": None} if operation == "guide" else {}
                outline(operation, **revisions(active), **arguments)
                restored_guide = settled()
                self.assertEqual(next(todo["status"] for todo in restored_guide["todos"] if todo["id"] == first),
                                 "completed", operation)
                self.assertEqual((restored_guide["current_todo_id"], restored_guide["guidance"]["question"]),
                                 (next_todo, auto_question), operation)
                self.assertEqual(len(auto_calls), previous_calls + 1)
                outline("discard", **revisions(restored_guide))
            auto_review_resolves_first = False

            active, tasks = start_auto_work()
            first, next_todo = tasks["first.intent"], tasks["next.experience"]
            auto_guide_mode = "fail"
            outline("decide-todo", **revisions(active), todo_id=first,
                    action="complete", reason="The purpose is clear.")
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(failed["auto_guide_retry_todo_id"], next_todo)
            author_answer = "The customer returns with a jar because the shopkeeper offered to refill it."
            calls_before_manual = len(auto_calls)
            outline("guide", **revisions(failed), answer=author_answer, focus=None)
            accepted = settled()
            self.assertEqual(accepted["current_todo_id"], next_todo)
            self.assertEqual(accepted["guidance"]["question"], "다음에는 어떤 장면을 보았나요?")
            self.assertIsNone(accepted["auto_guide_retry_todo_id"])
            self.assertEqual(auto_calls[calls_before_manual:], [("guide", "guide", None, author_answer)])
            obsolete, = exchange(frame(
                "obsolete-auto-guide-retry", "editor-outline", operation="retry-auto-guide",
                arguments={**revisions(accepted), "todo_id": next_todo},
            ))
            self.assertFalse(obsolete["ok"])
            outline("discard", **revisions(accepted))

            active, tasks = start_auto_work()
            next_todo = tasks["next.experience"]
            auto_guide_mode = "fail"
            outline("start-todo", **revisions(active), todo_id=next_todo)
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            self.assertEqual(failed["current_todo_id"], next_todo)
            auto_guide_mode = "succeed"
            before = len(auto_calls)
            retry_failed(failed, "start-todo")
            accepted = settled()
            self.assertEqual(accepted["current_todo_id"], next_todo)
            self.assertEqual(auto_calls[before:], [("guide", "start", next_todo, None)])
            self.assertEqual(accepted["retry_requests"], [])
            outline("discard", **revisions(accepted))

            active, tasks = start_auto_work()
            auto_guide_mode = "fail"
            outline("start-todo", **revisions(active), todo_id=tasks["next.experience"])
            failed = settled(error="플롯 전문가가 요청을 완료하지 못했습니다.")
            manual_retry_id = retry_entry(failed, "start-todo")["id"]
            edited = outline("edit", **revisions(failed), buffer=auto_text + "\nA more recent edit.\n")["outline"]
            before = len(auto_calls)
            stale, = exchange(frame(
                "stale-outline-retry", "editor-outline", operation="retry-request",
                arguments={**revisions(edited), "retry_id": manual_retry_id},
            ))
            self.assertFalse(stale["ok"], stale)
            self.assertEqual((edited["retry_requests"], len(auto_calls)), ([], before))
            outline("discard", **revisions(edited))
            auto_guide_mode = "succeed"

            auto_whole_mode = "fail"
            active, tasks = start_auto_work()
            first = tasks["first.intent"]
            previous_calls = len(auto_calls)
            outline("apply-edit", **revisions(active), proposal_id=active["proposed_edit"]["id"], review_items=True)
            unconfirmed = settled()
            self.assertEqual([row[0] for row in auto_calls[previous_calls:]], ["guide", "review"])
            self.assertIsNone(unconfirmed["current_todo_id"])
            self.assertEqual(next(todo["status"] for todo in unconfirmed["todos"] if todo["id"] == first), "completed")

            auto_whole_mode = "succeed"
            retry_failed(unconfirmed, "reevaluate")
            verified = settled()
            next_todo = next(todo["id"] for todo in verified["todos"] if todo["issue_key"] == "after.whole")
            self.assertEqual(verified["current_todo_id"], next_todo)
            self.assertEqual([row[0] for row in auto_calls[previous_calls:]], ["guide", "review", "review", "guide"])
            self.assertEqual(auto_calls[-1], ("guide", "start", next_todo, None))
            outline("discard", **revisions(verified))

            auto_whole_mode = "fail"
            active, tasks = start_auto_work()
            first = tasks["first.intent"]
            outline("apply-edit", **revisions(active), proposal_id=active["proposed_edit"]["id"], review_items=True)
            unconfirmed = settled()
            button = retry_entry(unconfirmed, "reevaluate")
            calls_before = len(auto_calls)
            outline("close", **revisions(unconfirmed))
            reopened = outline("start", path=path, buffer=auto_text, item_review=True, auto_continue=True)
            self.assertIsNone(reopened["pending"])
            self.assertEqual(retry_entry(reopened["outline"], "reevaluate")["id"], button["id"])
            self.assertEqual(len(auto_calls), calls_before)
            auto_whole_mode = "succeed"
            retry_failed(reopened["outline"], "reevaluate")
            reevaluated = settled()
            self.assertIsNone(reevaluated["current_todo_id"])
            self.assertEqual(next(todo["status"] for todo in reevaluated["todos"] if todo["id"] == first), "completed")
            self.assertEqual([row[0] for row in auto_calls[calls_before:]], ["review"])
            outline("discard", **revisions(reevaluated))

            auto_whole_mode = "reopen"
            active, tasks = start_auto_work()
            first = tasks["first.intent"]
            previous_calls = len(auto_calls)
            outline("apply-edit", **revisions(active), proposal_id=active["proposed_edit"]["id"], review_items=True)
            reopened = settled()
            self.assertEqual(reopened["evaluation_state"], "current")
            self.assertEqual(next(todo["status"] for todo in reopened["todos"] if todo["id"] == first), "open")
            self.assertIsNone(reopened["current_todo_id"])
            self.assertEqual([row[0] for row in auto_calls[previous_calls:]], ["guide", "review"])
            self.assertIsNone(outline("view")["pending"])
            outline("discard", **revisions(reopened))

            for has_remainder in (True, False):
                continuity_turns.clear()
                hold_focused_review = not has_remainder
                author = f"{first_draft_request} {second_draft_request}" if has_remainder else first_draft_request
                opened = outline("start", path=path, buffer=structured_text, item_review=True, separate_review=True)
                preview = outline("preview", **revisions(opened["outline"]), preset=None)["outline"]
                outline("guide", **revisions(preview), answer=author, focus=structured_scope)
                proposed = settled()
                proposal_id = proposed["proposed_edit"]["id"]
                applying = outline("apply-edit", **revisions(proposed), proposal_id=proposal_id, review_items=True)
                self.assertEqual(applying["pending"], "continue-applied-edit" if has_remainder else "review-applied-edit")
                reservation = applying["applied_review"]["active"]
                self.assertEqual(reservation["proposal_id"], proposal_id)
                self.assertEqual(reservation["work_key"], applying["work_key"])
                if not has_remainder:
                    self.assertEqual(reservation["state"], "running")
                written = outline("document", source="draft")["buffer"]
                self.assertEqual(written.count(structured_value), 1)
                self.assertNotIn(second_draft, written)
                if has_remainder:
                    waiting = settled()
                    second_proposal_id = waiting["proposed_edit"]["id"]
                    waiting_review = outline("view")["applied_review"]["active"]
                    self.assertEqual((waiting_review["id"], waiting_review["state"], waiting_review["awaited_scope"]),
                                     (reservation["id"], "waiting-for-proposal", second_scope))
                    self.assertTrue(waiting_review["can_start"])
                    self.assertEqual(continuity_turns, [("guide", author), ("continue_applied", second_scope)])
                    start_review = {**revisions(waiting), "review_id": reservation["id"]}
                    reviewing = outline("start-applied-review", **start_review)
                    self.assertEqual(reviewing["pending"], "review-applied-edit")
                    self.assertEqual(outline("start-applied-review", **start_review)["request_id"], reviewing["request_id"])
                    self.assertEqual(reviewing["outline"]["proposed_edit"]["id"], second_proposal_id)
                    self.assertTrue(focused_review_committed.wait(5), "The review did not commit.")
                    sent = outline("submit-reply", **revisions(reviewing["outline"]), work_key=reviewing["work_key"],
                                   submission_id="author-after-committed-review", answer=writer_reply, focus=None)
                    committed, = sent["applied_review"]["results"]
                    active = settled()
                    finished = outline("view")
                    result, = finished["applied_review"]["results"]
                    self.assertEqual(result, committed)
                    self.assertEqual((result["status"], finished["writer_submission"]["state"]), ("complete", "sent"))
                    self.assertEqual((result["id"], result["proposal_id"], result["work_key"]),
                                     (reservation["id"], proposal_id, reservation["work_key"]))
                    self.assertEqual(result["attempt_id"], reviewing["request_id"])
                    self.assertEqual([row["scope"] for row in result["findings"]], [structured_scope])
                    self.assertEqual([row["proposal_id"] for row in result["applications"]], [proposal_id])
                    next_proposal_id = active["proposed_edit"]["id"]
                    self.assertEqual(next_proposal_id, second_proposal_id)
                    self.assertNotEqual(next_proposal_id, proposal_id)
                    next_apply = outline("apply-edit", **revisions(active), proposal_id=next_proposal_id, review_items=True)
                    self.assertEqual(next_apply["pending"], "review-applied-edit")
                    active = settled()
                    retained, next_result = outline("view")["applied_review"]["results"]
                    self.assertEqual(retained, result)
                    self.assertEqual((next_result["proposal_id"], next_result["draft_revision"]),
                                     (next_proposal_id, next_apply["outline"]["revision"]))
                    self.assertGreater(next_result["draft_revision"], result["draft_revision"])
                    self.assertNotEqual(next_result["id"], result["id"])
                    self.assertNotEqual(next_result["attempt_id"], result["attempt_id"])
                    self.assertEqual([row["proposal_id"] for row in next_result["applications"]], [next_proposal_id])
                    next_effect, = next_result["findings"]
                    self.assertEqual((next_effect["scope"], next_effect["after_quote"]), (second_scope, second_draft))
                    written = outline("document", source="draft")["buffer"]
                    self.assertEqual((written.count(structured_value), written.count(second_draft)), (1, 1))
                    duplicate, = exchange(frame("duplicate-outline-edit", "editor-outline", operation="apply-edit",
                                                arguments={**revisions(active), "proposal_id": next_proposal_id,
                                                           "review_items": True}))
                    self.assertFalse(duplicate["ok"])
                    after_duplicate = outline("view")
                    self.assertEqual(after_duplicate["applied_review"]["results"], [retained, next_result])
                    self.assertIsNone(after_duplicate["pending"])
                    self.assertEqual(continuity_turns, [
                        ("guide", author), ("continue_applied", second_scope), ("applied-review", proposal_id),
                        ("guide", writer_reply), ("applied-review", next_proposal_id),
                    ])
                else:
                    self.assertTrue(focused_review_ready.wait(5), "The focused review did not start.")
                    working = outline("view", protected_work_key=applying["work_key"])
                    submission = {"submission_id": "graphical-author-priority", "work_key": working["work_key"],
                                  "answer": writer_reply, "focus": None}
                    try:
                        sent = outline("submit-reply", **revisions(working["outline"]), **submission)["writer_submission"]
                        self.assertEqual((sent["submission_id"], sent["state"], sent["request_id"]),
                                         (submission["submission_id"], "waiting", None))
                        repeated = outline("submit-reply", **revisions(working["outline"]), **submission)
                        self.assertEqual(repeated["writer_submission"], sent)
                        competing, = exchange(frame(
                            "competing-outline-reply", "editor-outline", operation="submit-reply",
                            arguments={**revisions(working["outline"]), **submission,
                                       "submission_id": "graphical-competing-author", "answer": "다른 답변을 보냅니다."},
                        ))
                        self.assertFalse(competing["ok"], competing)
                        self.assertEqual(outline("view")["writer_submission"], sent)
                        self.assertEqual(continuity_turns, [("guide", author), ("applied-review", proposal_id)])
                    finally:
                        focused_review_release.set()
                    active = settled()
                    final = outline("view")
                    self.assertEqual(final["writer_submission"]["submission_id"], submission["submission_id"])
                    self.assertEqual((final["writer_submission"]["state"], final["writer_submission"]["work_key"]),
                                     ("sent", submission["work_key"]))
                    self.assertEqual(continuity_turns, [
                        ("guide", author), ("applied-review", proposal_id), ("guide", writer_reply),
                    ])
                    self.assertFalse(any(row["findings"] for row in final["applied_review"]["results"]))
                self.assertEqual(outline("document", source="draft")["buffer"], written)
                outline("discard", **revisions(active))

            hold_focused_review = False

            def begin_draft_chain(author):
                continuity_turns.clear()
                applied_review_inputs.clear()
                opened = outline("start", path=path, buffer=structured_text, item_review=True, separate_review=True)
                preview = outline("preview", **revisions(opened["outline"]), preset=None)["outline"]
                outline("guide", **revisions(preview), answer=author, focus=None)
                return opened, settled()

            for withdraw in (False, True):
                routed_author = f"{routed_draft_request} {first_draft_request} {second_draft_request}"
                if not withdraw:
                    routed_author += f" {third_draft_request}"
                opened, active = begin_draft_chain(routed_author)
                proposal_id = active["proposed_edit"]["id"]
                self.assertEqual(active["current_section"], structured_scope)
                turns = request("editor-outline-dialogue", group_id=opened["history_group_id"], before=None)["turns"]
                author_turn, = (turn for turn in turns if turn["text"] == routed_author)
                proposal_turn, = (turn for turn in turns if turn["proposal_id"] == proposal_id)
                self.assertNotEqual(author_turn["id"], proposal_turn["id"])
                self.assertEqual((author_turn["work_key"], proposal_turn["work_key"]), (routed_work, routed_work))
                self.assertIsNone(author_turn["response"])
                self.assertEqual((proposal_turn["text"], proposal_turn["plot_accepted"]), (None, True))

                scopes = (structured_scope,) if withdraw else tuple(draft_values)
                expected = [("guide", routed_author), ("routed_start", None)]
                applied = []
                review_id = None
                for index, scope in enumerate(scopes):
                    proposal = active["proposed_edit"]
                    self.assertEqual((proposal["section"], proposal["replacement"]),
                                     (scope, f"- {draft_labels[scope]}: {draft_values[scope]}\n"))
                    applying = outline("apply-edit", **revisions(active), proposal_id=proposal["id"], review_items=True)
                    reservation = applying["applied_review"]["active"]
                    if review_id is None:
                        review_id = reservation["id"]
                    self.assertEqual(reservation["id"], review_id)
                    awaiting = second_scope if withdraw else scopes[index + 1] if index + 1 < len(scopes) else None
                    self.assertEqual(applying["pending"], "continue-applied-edit" if awaiting else "review-applied-edit")
                    active = settled()
                    applied.append({"proposal_id": proposal["id"], "draft_revision": active["revision"],
                                    "draft_sha256": active["draft_sha256"], "changes": [scope]})
                    if awaiting:
                        expected.append(("continue_applied", awaiting))
                        waiting = outline("view")["applied_review"]["active"]
                        self.assertEqual((waiting["id"], waiting["state"], waiting["awaited_scope"], waiting["can_start"]),
                                         (review_id, "waiting-for-proposal", awaiting, True))
                        self.assertEqual(continuity_turns, expected)
                        self.assertEqual(applied_review_inputs, [])
                if withdraw:
                    outline("guide", **revisions(active), answer=withdraw_message, focus=None)
                    active = settled()
                    expected.append(("guide", withdraw_message))
                finished = outline("view")
                result, = finished["applied_review"]["results"]
                self.assertEqual((result["id"], result["applications"], result["reverted_scopes"]),
                                 (review_id, applied, []))
                self.assertEqual(result["attempt_id"], finished["settled_request"]["request_id"])
                self.assertEqual(continuity_turns, [*expected, ("applied-review", result["proposal_id"])])
                written = outline("document", source="draft")["buffer"]
                self.assertEqual(applied_review_inputs, [(scopes, written, active["draft_sha256"], applied)])
                self.assertEqual([row["scope"] for row in result["findings"]], list(scopes))
                self.assertEqual([written.count(value) for value in draft_values.values()], [1, 0, 0] if withdraw else [1, 1, 1])
                outline("discard", **revisions(active))

            author = f"{routed_draft_request} {first_draft_request} {second_draft_request}"
            _, active = begin_draft_chain(author)
            applied = outline("apply-edit", **revisions(active), proposal_id=active["proposed_edit"]["id"], review_items=True)
            review_id = applied["applied_review"]["active"]["id"]
            active = settled()
            old_proposal = active["proposed_edit"]
            before = outline("document", source="draft")["buffer"]
            expected = [("guide", author), ("routed_start", None), ("continue_applied", second_scope)]
            for submission_id, message in (("misrouted-revision", misrouted_revision),
                                           ("conflicted-revision", conflicted_revision),
                                           ("replace-second", replace_second_request)):
                outline("submit-reply", **revisions(active), work_key=routed_work, submission_id=submission_id,
                        answer=message, focus=None)
                active = settled()
                current = outline("view")
                expected.append(("guide", message))
                self.assertEqual(continuity_turns, expected)
                self.assertEqual(applied_review_inputs, [])
                self.assertEqual((current["work_key"], active["current_section"]), (routed_work, structured_scope))
                waiting = current["applied_review"]["active"]
                self.assertEqual((waiting["id"], waiting["state"], waiting["awaited_scope"], waiting["can_start"]),
                                 (review_id, "waiting-for-proposal", second_scope, True))
                queued, = current["applied_review"]["results"]
                self.assertEqual((queued["id"], queued["status"], queued["record_id"], queued["attempt_id"], queued["findings"]),
                                 (review_id, "queued", None, None, []))
                self.assertEqual(outline("document", source="draft")["buffer"], before)
                if message != replace_second_request:
                    self.assertEqual(active["proposed_edit"], old_proposal)
            replacement = active["proposed_edit"]
            self.assertNotEqual(replacement["id"], old_proposal["id"])
            self.assertEqual((replacement["section"], replacement["replacement"]),
                             (second_scope, f"- {draft_labels[second_scope]}: {revised_second_draft}\n"))
            revised = before.replace(structured_value, "산책에서 본 장면을 작가가 직접 정리한다.", 1)
            edited = outline("edit", **revisions(active), buffer=revised)
            self.assertGreater(edited["outline"]["revision"], active["revision"])
            self.assertIsNone(edited["applied_review"]["active"])
            interrupted, = edited["applied_review"]["results"]
            self.assertEqual((interrupted["id"], interrupted["status"], interrupted["applications"]),
                             (review_id, "interrupted", queued["applications"]))
            self.assertTrue(interrupted["reason"])
            obsolete, = exchange(frame("obsolete-applied-review", "editor-outline", operation="start-applied-review",
                                       arguments={**revisions(edited["outline"]), "review_id": review_id}))
            self.assertFalse(obsolete["ok"], obsolete)
            self.assertEqual(outline("view")["applied_review"], edited["applied_review"])
            self.assertEqual(continuity_turns, expected)
            self.assertEqual(applied_review_inputs, [])
            self.assertEqual(outline("document", source="draft")["buffer"], revised)
            active = edited["outline"]
            outline("discard", **revisions(active))

            hold_continuation = True
            author = f"{first_draft_request} {second_draft_request}"
            for cancel in ("cancel-queued-review", "cancel-applied-review"):
                continuation_ready.clear()
                continuation_release.clear()
                _, active = begin_draft_chain(author)
                proposal_id = active["proposed_edit"]["id"]
                applying = outline("apply-edit", **revisions(active), proposal_id=proposal_id, review_items=True)
                review_id = applying["applied_review"]["active"]["id"]
                try:
                    self.assertTrue(continuation_ready.wait(5), "The remaining Guide did not reach its gate.")
                    writing = outline("view")
                    evaluation = outline("reevaluate", **revisions(writing["outline"]))
                    self.assertEqual((evaluation["pending"], evaluation["queued_review"]), ("continue-applied-edit", "reevaluate"))
                    remove_evaluation = cancel == "cancel-queued-review"
                    arguments = {} if remove_evaluation else {"review_id": review_id}
                    cancelled = outline(cancel, **revisions(evaluation["outline"]), **arguments)
                    waiting = cancelled["applied_review"]["active"]
                    self.assertEqual(cancelled["queued_review"], None if remove_evaluation else "reevaluate")
                    self.assertEqual(waiting["id"] if waiting else None, review_id if remove_evaluation else None)
                finally:
                    continuation_release.set()
                active = settled()
                pending_proposal = active["proposed_edit"]
                self.assertEqual((pending_proposal["section"], pending_proposal["replacement"]),
                                 (second_scope, f"- {draft_labels[second_scope]}: {second_draft}\n"))
                expected = [("guide", author), ("continue_applied", second_scope)]
                self.assertEqual(continuity_turns, expected if remove_evaluation else [*expected, ("review", None)])
                self.assertEqual(applied_review_inputs, [])
                if remove_evaluation:
                    before_evaluation = outline("view")
                    waiting = before_evaluation["applied_review"]["active"]
                    self.assertEqual((waiting["id"], waiting["state"]), (review_id, "waiting-for-proposal"))
                    for _ in range(2):
                        evaluation = outline("reevaluate", **revisions(active))
                        self.assertEqual(evaluation["pending"], "reevaluate")
                        active = settled()
                        current = outline("view")
                        expected.append(("review", None))
                        self.assertEqual(continuity_turns, expected)
                        self.assertEqual(applied_review_inputs, [])
                        self.assertEqual((active["evaluation_state"], active["evaluated_sha256"]), ("current", active["draft_sha256"]))
                        self.assertEqual(current["work_key"], before_evaluation["work_key"])
                        self.assertEqual(current["applied_review"], before_evaluation["applied_review"])
                        self.assertEqual(active["proposed_edit"], pending_proposal)
                outline("discard", **revisions(active))

    def test_init_inspect_and_expected_error_exit_codes(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        workspace_path = Path(temporary.name) / "workspace with spaces"

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = legacy_main(["init", str(workspace_path)])
        self.assertEqual(exit_code, 0)
        initialized = json.loads(stdout.getvalue())
        self.assertEqual(Path(initialized["workspace"]), workspace_path.resolve())
        self.assertTrue((workspace_path / "config" / "system_defaults.json").is_file())

        workspace = Workspace(workspace_path)
        def snapshot():
            return {path: (path.read_bytes(), path.stat().st_mtime_ns)
                    for path in workspace_path.rglob("*") if path.is_file()}
        before = snapshot()
        with (
            mock.patch.object(cli_module, "_interactive_streams_are_terminals", return_value=True),
            mock.patch.object(cli_module, "_run_interactive_cli", return_value=7) as shell,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(legacy_main(["init", str(workspace_path)]), 7)
        shell.assert_called_once()
        self.assertEqual(vars(shell.call_args.args[0]),
                         vars(cli_module.build_parser().parse_args(
                             ["chat", "--workspace", str(workspace_path.resolve())])))
        self.assertEqual(snapshot(), before)
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as retired,
        ):
            legacy_main(["init", str(workspace_path), "--overwrite-prompts"])
        self.assertEqual(retired.exception.code, 2)
        self.assertIn("unrecognized arguments: --overwrite-prompts", stderr.getvalue())
        self.assertEqual(snapshot(), before)

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = legacy_main(
                [
                    "inspect",
                    "--workspace",
                    str(workspace_path),
                    "--session",
                    "cli_session",
                ]
            )
        self.assertEqual(exit_code, 0)
        inspected = json.loads(stdout.getvalue())
        self.assertEqual(inspected["session_id"], "cli_session")
        self.assertEqual(inspected["debates"], [])

        stderr = io.StringIO()
        with (
            _resolved_workspace_patch(workspace),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = legacy_main(
                [
                    "directive",
                    "--workspace",
                    str(workspace_path),
                    "--session",
                    "cli_session",
                    "embedded [SYS: LANG=EN]",
                ]
            )
        self.assertEqual(exit_code, 2)
        self.assertEqual(
            stderr.getvalue(),
            "DirectiveError: message is not an exact standalone directive\n"
            "Debug log (if available, workspace-relative): "
            "debug_logs/runtime.jsonl\n",
        )
        debug_log = workspace.path("debug_logs/runtime.jsonl")
        raw_debug_log = debug_log.read_text(encoding="utf-8")
        records = [json.loads(line) for line in raw_debug_log.splitlines()]
        cli_failure = next(
            record
            for record in reversed(records)
            if record["component"] == "cli"
            and record["operation"] == "cli_command"
            and record["level"] == "error"
        )
        self.assertEqual(
            {
                key: value
                for key, value in cli_failure.items()
                if key not in {"timestamp", "exception"}
            },
            {
                "schema_version": 1,
                "level": "error",
                "component": "cli",
                "operation": "cli_command",
                "phase": "failed",
                "session_id": "cli_session",
                "outcome": "failed",
            },
        )
        self.assertEqual(
            set(cli_failure["exception"]),
            {"type", "frames", "frames_truncated"},
        )
        for prohibited in (
            "embedded [SYS: LANG=EN]",
            "message is not an exact standalone directive",
            str(workspace.root),
        ):
            self.assertNotIn(prohibited, raw_debug_log)

        launch_dir = Path(temporary.name).resolve()

        def successful_entry(*arguments, module=False):
            result = _writing_entry(launch_dir, *arguments, module=module)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        current = launch_dir / "new v3"
        self.assertEqual(successful_entry("init", str(current), module=True),
                         {"schema_version": 3, "workspace": str(current)})
        before_current = workspace_snapshot(current)
        self.assertEqual(successful_entry("inspect", "--workspace", str(current)),
                         {"schema_version": 3, "workspace": str(current), "read_only": False})
        self.assertEqual(workspace_snapshot(current), before_current)
        active = ("--workspace", str(current))
        self.assertEqual(successful_entry("session", "create", "proof", *active), {"session": "proof", "state": "ready"})
        self.assertEqual(successful_entry("session", "list", *active)["sessions"], [{"id": "proof", "state": "ready"}])
        self.assertEqual(successful_entry("session", "commit-status", "proof", *active)["state"], "no_pending_commit")
        self._assert_graphical_editor_bridge(current)
        self._assert_recent_workspaces(current, workspace.root)

        payload = representative_archive()
        adapter = compose_filesystem_conversation_archive(workspace)
        with WorkspaceConversationStorageMutationCoordinator(workspace).borrow(timeout_seconds=2) as lease:
            adapter.import_archive(lease, payload)
        before_v2 = workspace_snapshot(workspace.root)
        v2 = ("--workspace", str(workspace.root))
        rejected = _writing_entry(launch_dir, "init", str(workspace.root))
        self.assertEqual((rejected.returncode, rejected.stdout), (2, ""), rejected.stderr)
        self.assertIn("v3", rejected.stderr)
        self.assertEqual(successful_entry("inspect", *v2, module=True),
                         {"schema_version": 2, "workspace": str(workspace.root), "read_only": True})
        archive = successful_entry("archive", "list", *v2)
        self.assertEqual((archive["schema_version"], archive["read_only"]), (2, True))
        first = payload.sessions[0].conversations[0]
        self.assertEqual(
            archive["sessions"][0]["conversations"][0],
            {"id": first.conversation_id, "subject": first.subject, "status": first.status.value,
             "event_count": len(first.events)},
        )
        history = successful_entry("archive", "read", first.session_id, first.conversation_id, *v2)
        records = project_collaboration_readable_history(first.events)
        self.assertEqual(
            [(item["event_id"], item["kind"], item["batch_digest"]) for item in history["events"]],
            [(record.event_id, record.kind.value, record.batch_digest) for record in records],
        )
        text = next(field.text for record in records for field in record.fields if field.text.strip())
        self.assertTrue(successful_entry("archive", "search", text, *v2)["matches"])
        destination = launch_dir / "legacy export.json"
        export = successful_entry("archive", "export", str(destination), *v2)
        encoded = serialize_conversation_archive(payload)
        self.assertEqual(destination.read_bytes(), encoded)
        self.assertEqual(
            export,
            {"path": str(destination), "sha256": sha256(encoded).hexdigest(), "bytes": len(encoded)},
        )
        repeat = _writing_entry(launch_dir, "archive", "export", str(destination), *v2)
        self.assertEqual(repeat.returncode, 2)
        self.assertEqual(destination.read_bytes(), encoded)
        self.assertEqual(workspace_snapshot(workspace.root), before_v2)

if __name__ == "__main__":
    unittest.main()
