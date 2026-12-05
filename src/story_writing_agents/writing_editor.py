"""Compose the standalone Markdown editor with app-owned writing authority."""

from __future__ import annotations

from hashlib import sha256
from importlib import import_module
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Protocol

from .agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, PLOT_ARCHITECT
from .interactive_terminal import InteractiveExternalViewer, InteractiveTerminal
from .writing_artifacts import ArtifactLineRange, ArtifactReference
from .writing_commands import (
    AskSpecialist,
    AuthoringTarget,
    CommandDecision,
    CommandResult,
    CommandStatus,
    DecisionChoice,
    DocumentRevision,
    OpenDocument,
    ReviewDocument,
    SaveDocument,
    WritingCommandSession,
    WritingWarning,
)

if TYPE_CHECKING:
    from terminal_markdown_editor import Advice, EditorDocument, EditorEvent, EditorReply, EditorSession, EditorTerminal, SourceScope


_MODE_LABELS = {
    AuthoringTarget.GLOBAL_OUTLINE: "Global outline",
    AuthoringTarget.PART_OUTLINES: "Part outlines",
    AuthoringTarget.CHARACTER_SHEETS: "Character sheets",
    AuthoringTarget.NARRATIVE_RULES: "Narrative rules",
    AuthoringTarget.MANUSCRIPT: "Manuscript",
}
_DEFAULT_SPECIALISTS = {
    AuthoringTarget.GLOBAL_OUTLINE: PLOT_ARCHITECT,
    AuthoringTarget.PART_OUTLINES: PLOT_ARCHITECT,
    AuthoringTarget.CHARACTER_SHEETS: CHARACTER_CUSTODIAN,
    AuthoringTarget.NARRATIVE_RULES: EXECUTION_SPECIALIST,
    AuthoringTarget.MANUSCRIPT: EXECUTION_SPECIALIST,
}
_SPECIALIST_LABELS = (
    (PLOT_ARCHITECT, "Plot Architect"),
    (CHARACTER_CUSTODIAN, "Character Custodian"),
    (EXECUTION_SPECIALIST, "Execution Specialist"),
)


class WritingEditorWorkspace(Protocol):
    """Supply inert snapshots and projections from the same command host."""

    def manuscripts(self) -> tuple[str, ...]:
        """Return the canonical paths of selectable manuscripts."""

    def available_references(self) -> tuple[ArtifactReference, ...]:
        """Return the authoritative saved references currently offered to the editor."""

    def opened_document(self, request_id: str) -> DocumentRevision | None:
        """Return the exact document projection produced by the Open request."""

    def advice_for(self, request_id: str) -> Advice | None:
        """Return the sanitized presentation of the completed advisory request."""


_EditorCommand = OpenDocument | SaveDocument | AskSpecialist | ReviewDocument


class WritingEditor:
    """Retain one editor and its unsaved drafts across borrowed terminal views."""

    def __init__(
        self, commands: WritingCommandSession, workspace: WritingEditorWorkspace, initial: OpenDocument
    ) -> None:
        self._api = import_module("terminal_markdown_editor")
        self._commands = commands
        self._workspace = workspace
        self._initial: OpenDocument | None = initial
        self._pending: tuple[str, _EditorCommand] | None = None
        self._state: EditorSession = self._api.EditorSession(
            self._api.EditorDocument("", _MODE_LABELS[initial.mode], initial.mode.value, "", None),
            modes=tuple(self._api.PickerOption(mode.value, label) for mode, label in _MODE_LABELS.items()),
            specialists=tuple(self._api.PickerOption(key, label) for key, label in _SPECIALIST_LABELS),
            sources=tuple(self._source_scope(ref) for ref in dict.fromkeys(workspace.available_references())),
        )

    @property
    def session(self) -> EditorSession:
        """Return the retained editor state, including drafts and review history."""
        return self._state

    def open(self, terminal: InteractiveTerminal) -> None:
        """Borrow the current terminal and run the retained editor in its own view."""
        InteractiveExternalViewer(terminal).open(self._run, editor_keys=True)

    def _run(self, terminal: EditorTerminal) -> None:
        if self._initial is not None:
            arguments = self._initial
            self._initial = None
            event = self._api.ChangeMode(arguments.mode.value, arguments.path)
            self._state.receive(event, self.handle(event))
        self._api.run_editor(terminal, self._state, self)

    def handle(self, event: EditorEvent) -> EditorReply:
        """Implement the editor host with exact scoped Story command submissions."""
        try:
            if isinstance(event, self._api.Decide):
                return self._decide(event.pending_id, event.ignore)
            if isinstance(event, self._api.Exit):
                return self._api.EditorReply()
            if isinstance(event, self._api.ChangeMode):
                return self._open_mode(AuthoringTarget(event.mode), event.path)
            return self._submit(self._editor_arguments(event))
        except (TypeError, ValueError) as failure:
            return self._api.EditorReply(self._api.ReplyStatus.NEEDS_INPUT, str(failure))

    def _open_mode(self, mode: AuthoringTarget, path: str | None) -> EditorReply:
        if mode is AuthoringTarget.MANUSCRIPT:
            choices = set(self._workspace.manuscripts())
            if path is None:
                if not choices:
                    return self._api.EditorReply(
                        self._api.ReplyStatus.NEEDS_INPUT, "No saved manuscript is available."
                    )
                options = []
                for choice in sorted(choices):
                    OpenDocument(mode, choice)
                    options.append(self._api.PickerOption(choice, choice))
                return self._api.EditorReply(document_options=tuple(options))
            if path not in choices:
                raise ValueError("Choose an available manuscript.")
        return self._submit(OpenDocument(mode, path))

    def _editor_arguments(self, event: EditorEvent) -> _EditorCommand:
        document = self._state.document
        if not document.path:
            raise ValueError("Open a writing document first.")
        if isinstance(event, self._api.Save):
            if event.path != document.path or event.expected_revision != self._state.revision:
                raise ValueError("The Save does not identify the open saved revision.")
            return SaveDocument(event.path, event.expected_revision, event.buffer)
        if isinstance(event, self._api.Ask):
            if event.mode != document.mode:
                raise ValueError("The Ask does not identify the open writing mode.")
            return AskSpecialist(
                event.specialist, event.question, self._references(event.sources), AuthoringTarget(event.mode)
            )
        if isinstance(event, self._api.Review):
            if (
                event.scope.path != document.path
                or event.scope.revision != event.expected_revision
                or event.expected_revision != self._state.revision
            ):
                raise ValueError("The Review does not identify the open saved revision.")
            return ReviewDocument(
                event.specialist,
                self._artifact_reference(event.scope),
                event.expected_revision,
                self._references(event.sources),
            )
        raise ValueError("Unsupported editor event.")

    def _source_scope(self, reference: ArtifactReference) -> SourceScope:
        line_range = reference.line_range
        return self._api.SourceScope(
            reference.path, line_range.start if line_range else None, line_range.end if line_range else None
        )

    @staticmethod
    def _artifact_reference(scope: SourceScope) -> ArtifactReference:
        lines = None if scope.start_line is None else ArtifactLineRange(scope.start_line, scope.end_line)
        return ArtifactReference(scope.path, lines)

    def _references(self, sources: tuple[SourceScope, ...]) -> tuple[ArtifactReference, ...]:
        references = tuple(self._artifact_reference(scope) for scope in sources)
        if references and not set(references).issubset(self._workspace.available_references()):
            raise ValueError("Choose references offered for this writing session.")
        return references

    def _submit(self, arguments: _EditorCommand) -> EditorReply:
        result = self._commands.submit(arguments)
        if result.status is CommandStatus.AWAITING_DECISION:
            assert result.pending_id is not None
            self._pending = (result.pending_id, arguments)
        return self._project(arguments, result)

    def _decide(self, pending_id: str, ignore: bool) -> EditorReply:
        if self._pending is None or self._pending[0] != pending_id:
            return self._api.EditorReply(self._api.ReplyStatus.STALE, "This editor decision is no longer current.")
        if type(ignore) is not bool:
            raise TypeError("Choose Ignore or Cancel.")
        _, arguments = self._pending
        self._pending = None
        decision = DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL
        return self._project(arguments, self._commands.decide(CommandDecision(pending_id, decision)))

    def _project(self, arguments: _EditorCommand, result: CommandResult) -> EditorReply:
        status = self._api.ReplyStatus(result.status.value)
        message = "\n".join(filter(None, (
            result.message, *(_warning_text(warning) for warning in result.warnings), result.advisory_text,
        )))
        if result.status is not CommandStatus.COMPLETED:
            return self._api.EditorReply(status, message, pending_id=result.pending_id)
        if result.request_id is None:
            return self._missing_projection()
        if isinstance(arguments, SaveDocument):
            return self._api.EditorReply(
                status, message, saved_revision=sha256(arguments.buffer.encode("utf-8")).hexdigest()
            )
        if isinstance(arguments, OpenDocument):
            document = self._workspace.opened_document(result.request_id)
            if not isinstance(document, DocumentRevision) or document.path != arguments.document_path:
                return self._missing_projection()
            return self._api.EditorReply(status, message, document=self._editor_document(arguments.mode, document))
        advice = self._workspace.advice_for(result.request_id)
        if not isinstance(advice, self._api.Advice):
            return self._missing_projection()
        return self._api.EditorReply(status, message, advice=advice)

    def _editor_document(self, mode: AuthoringTarget, revision: DocumentRevision) -> EditorDocument:
        title = PurePosixPath(revision.path).name if mode is AuthoringTarget.MANUSCRIPT else _MODE_LABELS[mode]
        return self._api.EditorDocument(
            revision.path, title, mode.value, revision.text or "", revision.sha256, _DEFAULT_SPECIALISTS[mode]
        )

    def _missing_projection(self) -> EditorReply:
        return self._api.EditorReply(
            self._api.ReplyStatus.FAILED, "No matching result is available for the completed writing command."
        )


def _warning_text(warning: WritingWarning) -> str:
    label = warning.code.value.replace("_", " ").capitalize()
    location = f"{warning.path}:{warning.line}" if warning.line is not None else warning.path
    parts = [f"{label}: {location}"]
    if warning.heading:
        parts.append(warning.heading)
    if warning.related_path:
        parts.append(warning.related_path)
    return " · ".join(parts)
