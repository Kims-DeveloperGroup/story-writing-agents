"""Connect the pinned Markdown editor to one guarded Story session."""

from __future__ import annotations

from asyncio import Runner
from collections.abc import Mapping
from pathlib import Path

from .interactive_terminal import InteractiveTerminal
from .provider_adapter import AgentExecutionProfile
from .workspace.session_artifact_binding import SessionArtifactBinding
from .writing_advisory_host import WritingAdvisoryHost
from .writing_artifacts import ArtifactKind, ArtifactReference, canonical_artifact_kind
from .writing_commands import DocumentRevision, OpenDocument
from .writing_editor import WritingEditor, WritingEditorAdvisoryBridge


class SessionEditorWorkspace:
    """Project exact opened revisions and saved paths for one retained editor."""
    def __init__(self, binding: SessionArtifactBinding) -> None:
        self._binding = binding
        self._opened: tuple[str, DocumentRevision] | None = None

    def bind(self, binding: SessionArtifactBinding) -> None:
        self._binding = binding
        self._opened = None

    def remember_opened(self, request_id: str, revision: DocumentRevision) -> None:
        self._opened = request_id, revision

    def opened_document(self, request_id: str) -> DocumentRevision | None:
        if self._opened is not None and self._opened[0] == request_id:
            return self._opened[1]
        return None

    def manuscripts(self) -> tuple[str, ...]:
        return tuple(
            path for path in self._paths()
            if canonical_artifact_kind(path) is ArtifactKind.MANUSCRIPT
        )

    def available_references(self) -> tuple[ArtifactReference, ...]:
        return tuple(ArtifactReference(path) for path in self._paths())

    def advice_for(self, request_id: str) -> None:
        return None

    def _paths(self) -> tuple[str, ...]:
        with self._binding.open_ready_resources() as access:
            return access.repository.list_paths()


def open_writing_editor(
    terminal: InteractiveTerminal,
    binding: SessionArtifactBinding,
    initial: OpenDocument,
    profiles: Mapping[str, AgentExecutionProfile],
    *,
    runner: Runner,
    codex_executable: Path | None,
    language_by_agent: Mapping[str, str],
    timeout_seconds: float,
) -> WritingEditor:
    """Open document editing with one app command owner and an explicit provider profile."""
    workspace = SessionEditorWorkspace(binding)
    host = WritingAdvisoryHost.open_session(
        binding, profiles, codex_executable=codex_executable,
        language_by_agent=language_by_agent, timeout_seconds=timeout_seconds,
        on_opened=workspace.remember_opened,
    )
    try:
        editor = WritingEditor(WritingEditorAdvisoryBridge(host, runner), workspace, initial)
        editor.open(terminal)
        return editor
    finally:
        host.close()
