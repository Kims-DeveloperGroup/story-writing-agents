"""Compose the standalone Markdown editor with app-owned writing authority."""

from __future__ import annotations

import re
from collections.abc import Callable
from hashlib import sha256
from importlib import import_module
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Protocol

from .agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from .interactive_terminal import (
    InteractiveExternalViewer,
    InteractiveTerminal,
    MenuTheme,
    project_markdown,
)
from .writing_advice import AdviceMessage, AdvicePurpose
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_artifacts import MAX_REFERENCE_COUNT, ArtifactLineRange, ArtifactReference
from .writing_commands import (
    AskSpecialist,
    AuthoringTarget,
    CommandDecision,
    CommandResult,
    CommandStatus,
    CreateManuscript,
    DecisionChoice,
    DocumentRevision,
    OpenDocument,
    ReviewDocument,
    SaveDocument,
    WritingArguments,
    WritingWarning,
)

from .writing_editor_view import DocumentSelection, EditorAction, WritingEditorView

if TYPE_CHECKING:
    from asyncio import Runner

    from terminal_markdown_editor import Advice, EditorDocument, EditorEvent, EditorReply, EditorSession, EditorTerminal, SourceScope

    from .advisory_native_read import NativeReadReceipt
    from .writing_advisory_host import WritingAdvisoryHost


_SAVED_RANGE = re.compile(r"([1-9][0-9]{0,8})(?:\s*[-–:]\s*([1-9][0-9]{0,8}))?")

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


class WritingEditorCommands(Protocol):
    """Synchronous command boundary used by the borrowed terminal."""

    def submit(self, arguments: WritingArguments) -> CommandResult | AdvisoryCommandOutcome: ...

    def decide(self, decision: CommandDecision) -> CommandResult | AdvisoryCommandOutcome: ...


class WritingEditorAdvisoryBridge:
    """Run the already-bound advisory host on the caller's event loop."""

    def __init__(self, host: WritingAdvisoryHost, runner: Runner) -> None:
        self._host = host
        self._runner = runner

    def submit(self, arguments: WritingArguments) -> AdvisoryCommandOutcome:
        return self._runner.run(self._host.submit(arguments))

    def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        return self._runner.run(self._host.decide(decision))


_EditorCommand = OpenDocument | CreateManuscript | SaveDocument | AskSpecialist | ReviewDocument


class WritingEditor:
    """Retain one editor and its unsaved drafts across borrowed terminal views."""

    def __init__(
        self, commands: WritingEditorCommands, workspace: WritingEditorWorkspace, initial: OpenDocument
    ) -> None:
        self._api = import_module("terminal_markdown_editor")
        self._commands = commands
        self._workspace = workspace
        self._initial: OpenDocument | None = initial
        self._new_manuscripts: set[str] = set()
        self._dirty_paths: set[str] = set()
        self._focused = False
        self._initial_draft: DocumentRevision | None = None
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

    def select_document(
        self, initial: OpenDocument, *, draft: DocumentRevision | None = None,
    ) -> None:
        """Select the next view and optionally project an admitted unsaved manuscript."""
        if self._pending is not None:
            return
        if draft is not None:
            if (
                initial.mode is not AuthoringTarget.MANUSCRIPT
                or draft.path != initial.document_path
                or draft.text is not None
            ):
                raise ValueError("The unsaved manuscript does not match this view.")
            known = draft.path in self._new_manuscripts
            self._new_manuscripts.add(draft.path)
            if known:
                draft = None
        self._initial = initial
        self._initial_draft = draft
        self._state.available_sources = tuple(
            self._source_scope(ref) for ref in dict.fromkeys(self._workspace.available_references())
        )

    def has_unsaved_changes(self, path: str) -> bool:
        """Check the active buffer or its last observed state before a document switch."""
        if self._state.document.path == path:
            return self._state.dirty
        return path in self._dirty_paths

    def _remember_draft(self) -> None:
        path = self._state.document.path
        if path:
            if self._state.dirty:
                self._dirty_paths.add(path)
            else:
                self._dirty_paths.discard(path)

    def open(
        self, terminal: InteractiveTerminal, *,
        theme: MenuTheme | None = None, commit: Callable[[], None] | None = None,
    ) -> None:
        """Borrow the current terminal and continue the same editor session."""
        try:
            if theme is None:
                InteractiveExternalViewer(terminal).open(self._run, editor_keys=True)
            else:
                self._open_themed(WritingEditorView(terminal, theme, can_commit=commit is not None), commit)
        finally:
            self._remember_draft()

    def _run(self, terminal: EditorTerminal) -> None:
        self._load_initial()
        self._api.run_editor(terminal, self._state, self)

    def _load_initial(self, view: WritingEditorView | None = None) -> None:
        if self._initial is None:
            return
        arguments = self._initial
        draft = self._initial_draft
        self._initial = None
        self._initial_draft = None
        event = self._api.ChangeMode(arguments.mode.value, arguments.path)
        if draft is not None:
            self._receive(event, self._api.EditorReply(document=self._editor_document(arguments.mode, draft)))
        elif view is None:
            self._receive(event, self.handle(event))
        else:
            self._dispatch(view, event)

    def _receive(self, event: EditorEvent, reply: EditorReply) -> None:
        self._remember_draft()
        self._state.receive(event, reply)
        self._remember_draft()

    def _run_focused(self, terminal: EditorTerminal) -> None:
        if not self._focused:
            self._api.run_editor(terminal, self._state, self)
            return
        advice = self._state.advice
        self._state.advice = None
        try:
            self._api.run_editor(terminal, self._state, self)
        finally:
            self._state.advice = advice

    def _open_themed(self, view: WritingEditorView, commit: Callable[[], None] | None) -> None:
        self._load_initial(view)
        while True:
            action = view.edit(self._run_focused, state=self._state, focused=self._focused)
            if action is None:
                return
            self._remember_draft()
            if action is EditorAction.ACTIONS:
                action = view.actions(focused=self._focused, can_review=self._state.revision is not None)
            if isinstance(action, DocumentSelection):
                self._choose_document(view, mode=action.mode)
            elif action is EditorAction.COMMIT:
                if commit is not None:
                    commit()
            elif action is EditorAction.EXIT:
                if not self._dirty_paths or view.choose(
                    "Keep unsaved drafts and exit?",
                    (("continue", "Keep editing"), ("exit", "Exit editor")),
                ) == "exit":
                    return
            elif action is not None:
                self._perform(view, action)

    def _perform(self, view: WritingEditorView, action: EditorAction) -> None:
        if action is EditorAction.DOCUMENT:
            self._choose_document(view)
        elif action is EditorAction.FOCUS:
            self._focused = not self._focused
        elif action is EditorAction.PREVIEW:
            text = "\n".join(line.text for line in project_markdown(self._state.text))
            view.page(f"Preview · {self._state.document.path}", text)
        elif action is EditorAction.SPECIALIST:
            self._choose_specialist(view)
        elif action is EditorAction.REFERENCES:
            self._choose_references(view)
        elif action is EditorAction.ADVICE:
            self._show_advice(view)
        else:
            self._run_command(view, action)

    def _choose_document(self, view: WritingEditorView, *, mode: str | None = None) -> None:
        if mode is None:
            mode = view.choose("Writing mode", ((item.value, item.label) for item in self._state.modes),
                               selected=self._state.document.mode)
        if mode is None:
            return
        path = None
        if mode == AuthoringTarget.MANUSCRIPT.value:
            event = self._api.ChangeMode(mode)
            options = self.handle(event)
            if not options.document_options:
                self._receive(event, options)
                return
            path = view.choose("Choose manuscript", ((item.value, item.label) for item in options.document_options))
            if path is None:
                return
        self._dispatch(view, self._api.ChangeMode(mode, path))

    def _choose_specialist(self, view: WritingEditorView) -> None:
        specialist = view.choose("Specialist", ((item.value, item.label) for item in self._state.specialists),
                                 selected=self._state.specialist)
        if specialist is not None:
            self._state.specialist = specialist
            self._state.message = dict(_SPECIALIST_LABELS)[specialist]
            self._state.status = self._api.ReplyStatus.COMPLETED

    def _choose_references(self, view: WritingEditorView) -> None:
        sources = tuple(self._source_scope(ref) for ref in dict.fromkeys(self._workspace.available_references()))
        self._state.available_sources = sources
        selected = set(self._state.selected_sources) & set(sources)
        focus = None
        while True:
            options = [("done", "Done")]
            for index, source in enumerate(sources):
                marker = "[x]" if source in selected else "[ ]"
                options.append((str(index), f"{marker} {source.label}"))
            selection = view.choose("Reference sources", options, highlighted=focus, toggle=True)
            if selection is None:
                return
            if selection == "done":
                self._state.selected_sources = tuple(source for source in sources if source in selected)
                self._state.status = self._api.ReplyStatus.COMPLETED
                self._state.message = f"{len(selected)} selected sources"
                return
            focus = selection
            source = sources[int(selection)]
            if source in selected:
                selected.remove(source)
            elif len(selected) < MAX_REFERENCE_COUNT:
                selected.add(source)
            else:
                view.page("Reference sources", f"Choose at most {MAX_REFERENCE_COUNT} sources.")

    def _run_command(self, view: WritingEditorView, action: EditorAction) -> None:
        state = self._state
        if not state.document.path:
            self._notice("Open a writing document first.")
            return
        if action is EditorAction.SAVE:
            event = self._api.Save(state.document.path, state.revision, state.text)
        elif state.specialist is None:
            self._notice("Choose a specialist first (F3).")
            return
        elif action is EditorAction.ASK:
            question = view.prompt("Ask specialist")
            if question is None:
                return
            if not question.strip():
                self._notice("Enter a question.")
                return
            event = self._api.Ask(state.specialist, question, state.selected_sources, state.document.mode)
        else:
            event = self._review_event(view)
            if event is None:
                return
        self._dispatch(view, event)

    def _review_event(self, view: WritingEditorView) -> EditorEvent | None:
        state = self._state
        if state.revision is None:
            self._notice("Save this document before requesting a review.")
            return None
        scope = view.choose("Review saved document", (("whole", "Whole saved file"), ("range", "Saved line range")))
        if scope is None:
            return None
        start = end = None
        if scope == "range":
            value = view.prompt("Saved lines (for example, 3–8)")
            if value is None:
                return None
            match = _SAVED_RANGE.fullmatch(value.strip())
            if match is None or (match[2] is not None and int(match[1]) > int(match[2])):
                self._notice("Enter an inclusive saved line range.")
                return None
            start, end = int(match[1]), int(match[2] or match[1])
        source = self._api.SourceScope(state.document.path, start, end, revision=state.revision)
        return self._api.Review(state.specialist, source, state.revision, state.selected_sources)

    def _show_advice(self, view: WritingEditorView) -> None:
        advice = self._state.advice
        history = self._state.previous_reviews
        if advice is not None and history and history[-1] is advice:
            history = history[:-1]
        entries = ([advice] if advice is not None else []) + list(reversed(history))
        text = "\n\n".join(_advice_text(entry) for entry in entries) or "No advice yet"
        view.page("Advice and review history", text)

    def _notice(self, message: str) -> None:
        self._state.status = self._api.ReplyStatus.NEEDS_INPUT
        self._state.message = message

    def _dispatch(self, view: WritingEditorView, event: EditorEvent) -> None:
        reply = self._guarded_reply(event)
        if reply.pending_id is not None:
            ignore = False
            try:
                ignore = view.page("Review this warning", reply.message, confirm="Ignore once")
            finally:
                reply = self._guarded_reply(self._api.Decide(reply.pending_id, ignore))
                self._receive(event, reply)
        else:
            self._receive(event, reply)

    def _guarded_reply(self, event: EditorEvent) -> EditorReply:
        try:
            return self.handle(event)
        except KeyboardInterrupt:
            return self._api.EditorReply(self._api.ReplyStatus.CANCELLED, "Operation interrupted. Edits kept.")
        except Exception:
            return self._api.EditorReply(self._api.ReplyStatus.FAILED, "The host operation failed. Edits kept.")

    def handle(self, event: EditorEvent) -> EditorReply:
        """Implement the editor host with exact scoped Story command submissions."""
        self._remember_draft()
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
            saved = set(self._workspace.manuscripts())
            choices = saved | self._new_manuscripts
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
            if path not in saved:
                return self._submit(CreateManuscript(path))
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
        return self._project(arguments, self._commands.submit(arguments))

    def _decide(self, pending_id: str, ignore: bool) -> EditorReply:
        if self._pending is None or self._pending[0] != pending_id:
            return self._api.EditorReply(self._api.ReplyStatus.STALE, "This editor decision is no longer current.")
        if type(ignore) is not bool:
            raise TypeError("Choose Ignore or Cancel.")
        _, arguments = self._pending
        self._pending = None
        decision = DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL
        return self._project(arguments, self._commands.decide(CommandDecision(pending_id, decision)))

    def _project(
        self, arguments: _EditorCommand, outcome: CommandResult | AdvisoryCommandOutcome
    ) -> EditorReply:
        if isinstance(outcome, AdvisoryCommandOutcome):
            native, result = outcome, outcome.result
        else:
            native, result = None, outcome
        status = self._api.ReplyStatus(result.status.value)
        lead_explanation = f"Lead · {result.advisory_text}" if result.advisory_text else None
        message = "\n".join(filter(None, (
            result.message, *(_warning_text(warning) for warning in result.warnings), lead_explanation,
        ))) or None
        advice = self._display_advice(arguments, native, message) if native is not None else None
        if result.status is CommandStatus.AWAITING_DECISION:
            assert result.pending_id is not None
            self._pending = (result.pending_id, arguments)
            return self._api.EditorReply(status, message, pending_id=result.pending_id, advice=advice)
        if result.status is not CommandStatus.COMPLETED:
            footer = "Advice unavailable · F7" if advice is not None else message
            return self._api.EditorReply(status, footer, advice=advice)
        if result.request_id is None:
            return self._missing_projection()
        if isinstance(arguments, SaveDocument):
            self._new_manuscripts.discard(arguments.path)
            return self._api.EditorReply(
                status, message, saved_revision=sha256(arguments.buffer.encode("utf-8")).hexdigest()
            )
        if isinstance(arguments, CreateManuscript):
            document = self._editor_document(AuthoringTarget.MANUSCRIPT, DocumentRevision(arguments.path, None))
            return self._api.EditorReply(status, message, document=document, advice=advice)
        if isinstance(arguments, OpenDocument):
            document = self._workspace.opened_document(result.request_id)
            if not isinstance(document, DocumentRevision) or document.path != arguments.document_path:
                return self._missing_projection()
            return self._api.EditorReply(status, message, document=self._editor_document(arguments.mode, document))
        if native is not None:
            if advice is None:
                return self._api.EditorReply(
                    self._api.ReplyStatus.FAILED,
                    "Advice unavailable · F7",
                    advice=self._api.Advice(
                        "No matching advice was returned for this request.", kind="Advice unavailable"
                    ),
                )
            return self._api.EditorReply(status, "Advice available · F7", advice=advice)
        advice = self._workspace.advice_for(result.request_id)
        if not isinstance(advice, self._api.Advice):
            return self._missing_projection()
        return self._api.EditorReply(status, message, advice=advice)

    def _display_advice(
        self, arguments: _EditorCommand, outcome: AdvisoryCommandOutcome, message: str | None
    ) -> Advice | None:
        status = outcome.result.status
        advice = outcome.advice
        if status is CommandStatus.AWAITING_DECISION:
            if (
                isinstance(advice, AdviceMessage) and advice.agent_id == LEAD_ORCHESTRATOR
                and advice.purpose is AdvicePurpose.WORKFLOW_ADVICE
                and outcome.result.advisory_text == advice.response_text
            ):
                return self._api.Advice(advice.response_text, kind="Lead workflow advice")
            return self._api.Advice(message, kind="Workflow warning") if message else None
        if not isinstance(arguments, (AskSpecialist, ReviewDocument)):
            return None
        specialist = dict(_SPECIALIST_LABELS).get(arguments.agent_id)
        if status in (CommandStatus.FAILED, CommandStatus.STALE, CommandStatus.RECOVERY_REQUIRED):
            return self._api.Advice(
                message or "The advice request could not be completed.", specialist, kind="Advice unavailable"
            )
        expected = (
            AdvicePurpose.SPECIALIST_ANSWER if isinstance(arguments, AskSpecialist)
            else AdvicePurpose.SPECIALIST_REVIEW
        )
        if (
            status is not CommandStatus.COMPLETED or not isinstance(advice, AdviceMessage)
            or advice.purpose is not expected or advice.agent_id != arguments.agent_id
            or outcome.result.message != advice.response_text
        ):
            return None
        kind = "Review" if expected is AdvicePurpose.SPECIALIST_REVIEW else "Advice"
        if advice.previous_revision:
            kind += " · previous saved revision"
        return self._api.Advice(
            advice.response_text,
            specialist,
            tuple(self._receipt_scope(receipt) for receipt in advice.read_sources),
            tuple(self._receipt_scope(receipt) for receipt in advice.cited_sources),
            kind,
        )

    def _receipt_scope(self, receipt: NativeReadReceipt) -> SourceScope:
        lines = receipt.line_range
        return self._api.SourceScope(
            receipt.path, None if lines is None else lines.start, None if lines is None else lines.end,
            revision=receipt.source_sha256,
        )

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


def _advice_text(advice: Advice) -> str:
    title = advice.kind if advice.specialist is None else f"{advice.kind} · {advice.specialist}"
    lines = [title, advice.text]
    for label, sources in (("Read sources", advice.reads), ("Cited evidence", advice.citations)):
        if sources:
            lines.append(label)
            for source in sources:
                revision = f" · rev {source.revision}" if source.revision is not None else ""
                lines.append(f"{source.label}{revision}")
    return "\n".join(lines)
