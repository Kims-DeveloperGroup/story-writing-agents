"""Shared runtime and terminal preparation for controller tests."""

from __future__ import annotations

import sys
import unittest

from story_writing_agents.backend import AgentBackend
from story_writing_agents.cli_context import CliContext, load_cli_context
from story_writing_agents.collaboration_history_search import ReferenceCollaborationHistorySearch
from story_writing_agents.conversation_storage import (
    ConversationStorageComponentBinding,
    ConversationStorageServices,
    compose_filesystem_conversation_storage,
)
from story_writing_agents.conversation_storage.filesystem import FilesystemCollaborationEventStore
from story_writing_agents.conversations import ConversationCatalog
from story_writing_agents.interactive_controller import InteractiveController
from story_writing_agents.interactive_terminal import InteractiveTerminal
from story_writing_agents.session_lifecycle import SessionDurableState
from story_writing_agents.workspace import Workspace
from tests.helpers import pristine_initialized_workspace


class ScriptedTerminalCallbacks:
    """Record terminal traffic and supply scripted text, events, or callbacks."""

    def __init__(self, *reads: object) -> None:
        self.reads = list(reads)
        self.prompts: list[str] = []
        self.records: list[str] = []

    def read_line(self, prompt: str) -> str:
        """Return the next scripted line after recording its exact prompt."""

        self.prompts.append(prompt)
        if "Manuscript output" in prompt:
            return f"part-01/controller-{len(self.prompts)}.md"
        if not self.reads:
            raise AssertionError(f"unexpected input request: {prompt}")
        value = self.reads.pop(0)
        if isinstance(value, BaseException):
            raise value
        if callable(value):
            value = value(prompt)
        return value  # type: ignore[return-value]

    def write_text(self, text: str) -> None:
        """Append one terminal-owned output record without transformation."""

        self.records.append(text)


class ControllerTestCase(unittest.TestCase):
    """Provide real workspace/backend/controller construction helpers."""

    def make_workspace(self) -> Workspace:
        """Create one initialized workspace registered for test cleanup."""

        return pristine_initialized_workspace(self)

    def make_backend(self, workspace: Workspace) -> AgentBackend:
        """Create a provider-free lifecycle backend using Python as executable."""

        backend = AgentBackend(workspace, executable=sys.executable)
        self.addCleanup(backend.close)
        return backend

    def seed_session(
        self,
        workspace: Workspace,
        session_id: str,
        *,
        durable_state: SessionDurableState,
    ) -> None:
        """Persist one ready or paused session without retaining access."""

        backend = AgentBackend(workspace, executable=sys.executable)
        try:
            backend.provision_session_resources(session_id)
            backend.create_session_with_access(session_id)
            if durable_state is SessionDurableState.PAUSED:
                backend.pause_session_and_release_access(session_id)
        finally:
            backend.close()

    def make_controller(
        self,
        workspace: Workspace,
        *reads: object,
        context: CliContext | None = None,
        backend: AgentBackend | None = None,
        conversation_catalog: ConversationCatalog | None = None,
        conversation_storage_services: ConversationStorageServices | None = None,
        auth_coordinator: object | None = None,
        provider_catalog: object | None = None,
        terminal_width: int = 80,
    ) -> tuple[
        InteractiveController,
        AgentBackend,
        ScriptedTerminalCallbacks,
    ]:
        """Bind a controller to real lifecycle state and scripted terminal I/O."""

        selected_context = context or load_cli_context(workspace)
        selected_backend = backend or self.make_backend(workspace)
        callbacks = ScriptedTerminalCallbacks(*reads)
        terminal = InteractiveTerminal(
            callbacks.read_line,
            callbacks.write_text,
            width=terminal_width,
        )
        controller_keywords: dict[str, object] = {}
        if conversation_catalog is not None:
            if conversation_storage_services is not None:
                raise TypeError("catalog and storage services are mutually exclusive")
            base = compose_filesystem_conversation_storage(workspace)
            event_store = FilesystemCollaborationEventStore(
                workspace,
                catalog=conversation_catalog,
            )
            conversation_storage_services = ConversationStorageServices(
                catalog_binding=ConversationStorageComponentBinding(
                    base.provenance,
                    conversation_catalog,
                ),
                event_store_binding=ConversationStorageComponentBinding(
                    base.provenance,
                    event_store,
                ),
                search_binding=ConversationStorageComponentBinding(
                    base.provenance,
                    ReferenceCollaborationHistorySearch(
                        conversation_catalog,
                        event_store,
                    ),
                ),
                mutation_coordinator=base.mutation_coordinator,
            )
        if conversation_storage_services is not None:
            controller_keywords["conversation_storage_services"] = (
                conversation_storage_services
            )
        if auth_coordinator is not None:
            controller_keywords["auth_coordinator"] = auth_coordinator
        if provider_catalog is not None:
            controller_keywords["provider_catalog"] = provider_catalog
        return (
            InteractiveController(
                workspace,
                selected_context,
                selected_backend,
                terminal,
                **controller_keywords,
            ),
            selected_backend,
            callbacks,
        )
