"""Compose the standalone Markdown editor with app-owned writing authority."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import PurePosixPath
from sys import getsizeof
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from weakref import WeakKeyDictionary

from .agents import CHARACTER_CUSTODIAN, EXECUTION_SPECIALIST, LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from .interactive_terminal import (
    ExternalViewUnavailableError,
    InteractiveExternalViewer,
    InteractiveTerminal,
    MenuTheme,
    project_markdown,
)
from .writing_advice import AdviceMessage, AdvicePurpose
from .writing_advice_requests import AdviceRequestSnapshot
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_artifacts import (
    MAX_REFERENCE_COUNT,
    MAX_VIEWER_UTF8_BYTES,
    ArtifactLineRange,
    ArtifactReference,
)
from .writing_artifacts.authorization import ReferenceAuthorizationError, select_reference_bytes
from .writing_commands import (
    AskSpecialist,
    AuthoringTarget,
    CommandDecision,
    CommandResult,
    CommandStatus,
    CreateManuscript,
    DecisionChoice,
    DeleteManuscript,
    DocumentRevision,
    OpenDocument,
    RenameManuscript,
    ReviewDocument,
    SaveDocument,
    WritingArguments,
    WritingWarning,
)

from .writing_editor_view import DocumentSelection, EditorAction, WritingEditorView
from .writing_editor_advice_panel import request_active
from .writing_outline_terminal import OutlineTerminalSession
from .writing_outline import OutlineError, OutlineHelp
from .writing_history_presentation import warning_text
from .writing_history_terminal import HistoryBrowser, HistoryQuery

if TYPE_CHECKING:
    from asyncio import Runner

    from terminal_markdown_editor import Advice, EditorDocument, EditorEvent, EditorReply, EditorSession, EditorTerminal, SourceScope
    from terminal_text_input import TextInput

    from .advisory_native_read import NativeReadReceipt
    from .writing_advisory_history import AdvisoryConversation, AdvisoryHistoryTurn, AdvisoryPendingTurn
    from .writing_advisory_host import WritingAdvisoryHost
    from .writing_lobby_view import WritingWaitScreen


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
_CONVERSATION_STATUS = {"reserved": "Preparing", "submitted": "In progress", "unsent": "Unsent"}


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


@runtime_checkable
class WritingEditorRequests(Protocol):
    """Nonblocking Advice capability of the attached writing session."""

    def start_advice_request(
        self, arguments: AskSpecialist | ReviewDocument, *, document_path: str,
        conversation_id: str | None = None, prior_review_id: str | None = None,
        retry_of_request_id: str | None = None,
    ) -> AdviceRequestSnapshot: ...

    def list_advice_requests(self) -> tuple[AdviceRequestSnapshot, ...]: ...

    def decide_advice_request(self, request_id: str, decision: CommandDecision) -> AdviceRequestSnapshot: ...

    def cancel_advice_request(self, request_id: str) -> AdviceRequestSnapshot: ...


@runtime_checkable
class WritingEditorOutline(Protocol):
    def open_outline_help(self, buffer: str, *, path: str) -> OutlineHelp: ...


class WritingEditorConversations(Protocol):
    """Borrow the attached session's conversation operations."""

    def create_advisory_conversation(self, agent_id: str, title: str) -> AdvisoryConversation: ...

    def list_advisory_conversations(self) -> tuple[AdvisoryConversation, ...]: ...

    def read_advisory_conversation(
        self, conversation_id: str,
    ) -> tuple[AdvisoryConversation, tuple[AdvisoryHistoryTurn, ...], AdvisoryPendingTurn | None]: ...

    def load_document(self, path: str) -> DocumentRevision: ...

    def submit_advisory_turn(
        self, conversation_id: str, arguments: AskSpecialist | ReviewDocument,
        *, prior_review_id: str | None = None, retry_of_request_id: str | None = None,
    ) -> AdvisoryCommandOutcome: ...


class WritingEditorAdvisoryBridge:
    """Run the already-bound advisory host on the caller's event loop."""

    def __init__(self, host: WritingAdvisoryHost, runner: Runner) -> None:
        self._host = host
        self._runner = runner

    def submit(self, arguments: WritingArguments) -> AdvisoryCommandOutcome:
        return self._runner.run(self._host.submit(arguments))

    def decide(self, decision: CommandDecision) -> AdvisoryCommandOutcome:
        return self._runner.run(self._host.decide(decision))


_EditorCommand = (
    OpenDocument | CreateManuscript | RenameManuscript | DeleteManuscript | SaveDocument | AskSpecialist | ReviewDocument
)


_HISTORY_BUFFERS = 8
_HISTORY_EDITS = 64
_HISTORY_BYTES = 2 * MAX_VIEWER_UTF8_BYTES
_MUTATING_KEYS = frozenset({"enter", "tab", "backspace", "delete", "ctrl_u", "ctrl_k", "ctrl_w"})


@dataclass(frozen=True, slots=True)
class _EditSnapshot:
    text: str
    cursor: int
    anchor: int | None

    @classmethod
    def capture(cls, buffer: TextInput) -> _EditSnapshot:
        return cls(buffer.text, buffer.cursor, buffer.anchor)


@dataclass(frozen=True, slots=True)
class _EditDelta:
    start: int
    removed: str
    inserted: str
    before: tuple[int, int | None]
    after: tuple[int, int | None]

    @classmethod
    def from_edits(cls, before: _EditSnapshot, after: _EditSnapshot) -> _EditDelta:
        old, new = before.text, after.text
        # The source positions locate the change without walking an entire
        # manuscript one character at a time on every keyboard event.
        anchor = before.cursor if before.anchor is None else before.anchor
        start = min(before.cursor, anchor, after.cursor)
        if not old.startswith(new[:start]):
            start = next((index for index in range(start) if old[index] != new[index]), start)
        suffix = min(len(old) - start, len(new) - after.cursor)
        if suffix and not old.endswith(new[len(new) - suffix:]):
            suffix = next(
                (count for count in range(suffix) if old[-count - 1] != new[-count - 1]),
                suffix,
            )
        return cls(
            start=start,
            removed=old[start:len(old) - suffix],
            inserted=new[start:len(new) - suffix],
            before=(before.cursor, before.anchor),
            after=(after.cursor, after.anchor),
        )

    @property
    def cost(self) -> int:
        return getsizeof(self.removed) + getsizeof(self.inserted)

    def apply(self, buffer: TextInput, *, undo: bool) -> bool:
        current, target = (self.inserted, self.removed) if undo else (self.removed, self.inserted)
        text = buffer.text
        if not text.startswith(current, self.start):
            return False
        end = self.start + len(current)
        cursor, anchor = buffer.cursor, buffer.anchor
        buffer.cursor = end
        buffer.anchor = self.start if current else None
        if current:
            # Borrowed selection rounds to grapheme or line-break boundaries.
            # Reinsert its surrounding context if a delta ends inside one.
            first, last = buffer.selection or (self.start, end)
            if first > self.start or last < end:
                buffer.cursor, buffer.anchor = cursor, anchor
                return False
            target = text[first:self.start] + target + text[end:last]
        buffer.replace_selection(target)
        buffer.cursor, buffer.anchor = self.before if undo else self.after
        return True


class _EditHistory:
    def __init__(self, text: str) -> None:
        self.text = text
        self.undo: deque[_EditDelta] = deque()
        self.redo: deque[_EditDelta] = deque()
        self._bytes = 0

    def synchronize(self, text: str) -> None:
        if self.text != text:
            self.undo.clear()
            self.redo.clear()
            self._bytes = 0
        self.text = text

    def record(self, before: _EditSnapshot, after: _EditSnapshot, *, keep_latest: bool = False) -> None:
        self.synchronize(before.text)
        if before.text == after.text:
            return
        delta = _EditDelta.from_edits(before, after)
        self._bytes -= sum(item.cost for item in self.redo)
        self.redo.clear()
        self.undo.append(delta)
        self._bytes += delta.cost
        while len(self.undo) > _HISTORY_EDITS or (
            self._bytes > _HISTORY_BYTES and (len(self.undo) > 1 or not keep_latest)
        ):
            self._bytes -= self.undo.popleft().cost
        self.text = after.text

    def apply(self, buffer: TextInput, *, undo: bool) -> None:
        previous, following = (self.undo, self.redo) if undo else (self.redo, self.undo)
        if previous and previous[-1].apply(buffer, undo=undo):
            following.append(previous.pop())
            self.text = buffer.text


class WritingEditor:
    """Retain one editor and its unsaved drafts across borrowed terminal views."""

    def __init__(
        self, commands: WritingEditorCommands, workspace: WritingEditorWorkspace, initial: OpenDocument,
        *, conversations: WritingEditorConversations | None = None,
    ) -> None:
        self._api = import_module("terminal_markdown_editor")
        self._commands = commands
        self._workspace = workspace
        self._conversations = conversations
        self._outline = commands if isinstance(commands, WritingEditorOutline) else None
        self._outline_screen: OutlineTerminalSession | None = None
        self._requests = commands if isinstance(commands, WritingEditorRequests) else None
        self._history_browser = HistoryBrowser(commands) if isinstance(commands, HistoryQuery) else None
        self._history_warning = ""
        self._result_history_warning = ""
        self._advice_recording_warning: tuple[Advice, str] | None = None
        self._history_warning_conversation_id: str | None = None
        self._history_warning_request_id: str | None = None
        self._active_conversation_id: str | None = None
        self._conversation_id: str | None = None
        self._advice_history: deque[tuple[str, Advice]] = deque(maxlen=64)
        self._initial: OpenDocument | None = initial
        self._new_manuscripts: set[str] = set()
        self._dirty_paths: set[str] = set()
        self._focused = False
        self._editing_source = False
        self._advice_open = True
        self._edit_histories: WeakKeyDictionary[TextInput, _EditHistory] = WeakKeyDictionary()
        self._pending_edit: tuple[TextInput, _EditHistory, _EditSnapshot] | None = None
        self._initial_draft: DocumentRevision | None = None
        self._pending: tuple[str, _EditorCommand] | None = None
        self._state: EditorSession = self._api.EditorSession(
            self._api.EditorDocument("", _MODE_LABELS[initial.mode], initial.mode.value, "", None),
            modes=tuple(self._api.PickerOption(mode.value, label) for mode, label in _MODE_LABELS.items()),
            specialists=tuple(self._api.PickerOption(key, label) for key, label in _SPECIALIST_LABELS),
            sources=tuple(self._source_scope(ref) for ref in dict.fromkeys(workspace.available_references())),
        )

    def close(self) -> None:
        """Retire a suspended Plot operation when the writing attachment closes."""
        screen, self._outline_screen = self._outline_screen, None
        if screen is not None:
            screen.close()

    def _outline_status(self) -> tuple[str, int, bool, str | None, str] | None:
        screen = self._outline_screen
        if screen is None or self._state.document.path != AuthoringTarget.GLOBAL_OUTLINE:
            return None
        return screen.status()

    def _outline_transcript(self, help_: OutlineHelp) -> tuple[tuple[str, str], ...]:
        if not isinstance(self._commands, HistoryQuery):
            return ()
        entries = []
        cursor = None
        try:
            while True:
                page = self._commands.list_history(conversation_id=help_.history_group_id, limit=100, before=cursor)
                entries.extend(page.entries)
                cursor = page.next_cursor
                if cursor is None:
                    break
            rows: list[tuple[str, str]] = []
            for entry in reversed(entries):
                detail = self._commands.read_history(entry.record_id)
                request = detail.request or {}
                author = request.get("answer") or request.get("directive")
                if isinstance(author, str) and author:
                    state = "Sent" if entry.acceptance == "accepted" or entry.status == "completed" else "Unconfirmed"
                    rows.append((f"You · {state}", author))
                response = detail.response or {}
                text = response.get("text")
                if not isinstance(text, str):
                    text = response.get("message")
                if isinstance(text, str) and text:
                    rows.append(("Plot", text))
            return tuple(rows)
        except (OSError, RuntimeError, ValueError):
            return ()

    def _lane_requests(self, conversation_id: str | None = None) -> tuple[AdviceRequestSnapshot, ...]:
        if self._requests is None:
            return ()
        snapshots = self._requests.list_advice_requests()
        if conversation_id is not None:
            return tuple(item for item in snapshots if item.conversation_id == conversation_id)
        path, agent = self._state.document.path, self._state.specialist
        return tuple(item for item in snapshots if item.conversation_id is None and
                     item.document_path == path and item.agent_id == agent)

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
        navigate: Callable[[str], bool | MenuTheme] | None = None,
        workspace_name: str = "", session_name: str = "",
        advice_auth: Callable[[WritingEditorView], bool] | None = None,
        retained: WritingWaitScreen | None = None,
    ) -> None:
        """Borrow the current terminal and continue the same editor session."""
        try:
            if theme is None:
                InteractiveExternalViewer(terminal).open(self._run, editor_keys=True)
            else:
                view = WritingEditorView(
                    terminal, theme, can_commit=commit is not None, navigation=navigate is not None,
                    workspace=workspace_name, session=session_name, retained=retained,
                )
                self._open_themed(view, commit, navigate, advice_auth)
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
        if reply.advice is not None and self._state.advice is reply.advice:
            warning = self._result_history_warning
            self._advice_recording_warning = (reply.advice, warning) if warning else None
        if reply.advice is not None and reply.status is self._api.ReplyStatus.COMPLETED:
            if isinstance(event, self._api.Ask):
                self._advice_history.appendleft((event.question, reply.advice))
            elif isinstance(event, self._api.Review):
                self._advice_history.appendleft((event.scope.label, reply.advice))
        if isinstance(event, self._api.ChangeMode) and reply.document is not None:
            self._editing_source = False
        self._remember_draft()

    def _open_themed(
        self, view: WritingEditorView, commit: Callable[[], None] | None,
        navigate: Callable[[str], bool | MenuTheme] | None,
        advice_auth: Callable[[WritingEditorView], bool] | None,
    ) -> None:
        self._load_initial(view)
        rail_advice = self._state.advice
        inside_advice = False

        def run_canvas(terminal: EditorTerminal) -> None:
            # The native editor draws its own extra pane when its advice slot is populated.
            self._state.advice = None
            try:
                self._api.run_editor(terminal, self._state, self)
            finally:
                self._state.advice = rail_advice

        def run_advice(action: EditorAction) -> Advice | None:
            nonlocal rail_advice, inside_advice
            if inside_advice:
                self._perform(view, action)
                return self._state.advice
            inside_advice = True
            self._state.advice = rail_advice
            try:
                if action is EditorAction.AUTH:
                    if advice_auth is not None:
                        advice_auth(view)
                else:
                    self._perform(view, action)
                return self._state.advice
            finally:
                rail_advice = self._state.advice
                self._state.advice = None
                inside_advice = False

        def visibility(visible: bool) -> None:
            self._advice_open = visible
            if visible:
                self._focused = False

        def reference_summary() -> str:
            sources = self._state.selected_sources
            if not sources:
                return "No references selected"
            return f"{len(sources)} reference{'s' if len(sources) != 1 else ''} selected"

        def may_close() -> bool:
            self._remember_draft()
            return self._may_leave(view)

        def manuscripts() -> tuple[str, ...]:
            return tuple(sorted(set(self._workspace.manuscripts()) | self._new_manuscripts))

        while True:
            rail_advice = self._state.advice
            action = view.edit(
                run_canvas, state=self._state, focused=self._focused, editing_source=self._editing_source,
                advice_open=self._advice_open, run_advice=run_advice, reference_summary=reference_summary,
                has_conversations=self._conversations is not None, on_advice_visibility=visibility,
                authorize_suspended_close=may_close,
                dirty_paths=frozenset(self._dirty_paths),
                manuscripts=manuscripts,
                can_manage_files=self._can_manage_files, observe_edit=self._observe_edit,
                has_outline_help=self._outline is not None and self._state.document.path == AuthoringTarget.GLOBAL_OUTLINE,
                history_warning=lambda: self._history_warning, requests=self._lane_requests,
                outline_status=self._outline_status,
            )
            if action is None or action is EditorAction.EXIT_CONFIRMED:
                return
            self._remember_draft()
            if isinstance(action, DocumentSelection):
                self._dispatch(view, self._api.ChangeMode(action.mode, action.path))
            elif self._activate(view, action, commit, navigate):
                return

    def _activate(
        self, view: WritingEditorView, action: EditorAction,
        commit: Callable[[], None] | None, navigate: Callable[[str], bool | MenuTheme] | None,
    ) -> bool:
        if action is EditorAction.ADVICE_TOOLS:
            while True:
                selected = view.actions(
                    action, focused=self._focused, can_review=self._state.revision is not None,
                    has_advice=self._state.advice is not None or self._history_browser is not None,
                    advice_open=self._advice_open,
                    has_conversations=self._conversations is not None,
                )
                if selected is None:
                    return False
                if selected is EditorAction.ADVICE:
                    self._perform(view, selected)
                    return False
                if self._activate(view, selected, commit, navigate):
                    return True
        if action is EditorAction.COMMIT:
            if commit is not None:
                commit()
            return False
        if action is EditorAction.EXIT:
            return self._may_leave(view)
        if action in (
            EditorAction.HELP, EditorAction.SETTINGS, EditorAction.AUTH,
            EditorAction.SESSIONS, EditorAction.PAUSE, EditorAction.QUIT,
        ):
            if navigate is None:
                return False
            leaves = action in (EditorAction.SESSIONS, EditorAction.PAUSE, EditorAction.QUIT)
            if leaves and not self._may_leave(view):
                return False
            result = navigate(action.value)
            if isinstance(result, MenuTheme):
                view.set_theme(result)
            return leaves and result is True
        self._perform(view, action)
        return False

    def _may_leave(self, view: WritingEditorView) -> bool:
        if not self._dirty_paths:
            return True
        return view.choose(
            "Leave the editor with unsaved changes?",
            (("continue", "Keep editing"), ("exit", "Leave editor")),
            highlighted="continue",
        ) == "exit"

    def _perform(self, view: WritingEditorView, action: EditorAction) -> None:
        if self._outline_status() is not None and action in (EditorAction.SAVE, EditorAction.EDIT, EditorAction.SOURCE):
            self._notice("Overall outline evaluation is in progress. Editing is locked.")
            return
        match action:
            case EditorAction.REQUEST_OPEN | EditorAction.REQUEST_RESPONSE | EditorAction.REQUEST_INTERRUPT | EditorAction.REQUEST_DECISION:
                self._request_action(view, action.value)
            case EditorAction.DOCUMENT:
                self._choose_document(view)
            case EditorAction.FOCUS:
                self._focused = not self._focused
                if self._focused:
                    self._editing_source = False
            case EditorAction.SOURCE:
                if self._editing_source:
                    self._editing_source = False
                else:
                    self._editing_source = view.page("Markdown source", self._state.text, confirm="Edit source")
            case EditorAction.PREVIEW:
                text = "\n".join(line.text for line in project_markdown(self._state.text))
                view.page(f"Markdown preview · {self._state.document.path}", text)
            case EditorAction.OUTLINE_HELP:
                self._open_outline_help(view)
            case EditorAction.EDIT:
                self._edit_selection(view)
            case EditorAction.NEW:
                self._create_manuscript(view)
            case EditorAction.RENAME | EditorAction.DELETE:
                self._change_manuscript(view, action)
            case EditorAction.SPECIALIST:
                self._choose_specialist(view)
            case EditorAction.REFERENCES:
                self._choose_references(view)
            case EditorAction.HISTORY:
                self._show_advice(view)
            case EditorAction.CONVERSATIONS:
                self._show_conversations(view)
            case EditorAction.ADVICE:
                if self._focused:
                    self._focused = False
                    self._advice_open = True
                else:
                    self._advice_open = not self._advice_open
            case EditorAction.SAVE | EditorAction.ASK | EditorAction.REVIEW:
                self._run_command(view, action)

    def _open_outline_help(self, view: WritingEditorView) -> None:
        path = self._state.document.path
        if self._outline is None or path != AuthoringTarget.GLOBAL_OUTLINE:
            return
        buffer = self._state.buffer
        screen = self._outline_screen
        help_ = None
        failure = ""
        persistence_warning = ""
        try:
            if screen is None or screen.help.closed:
                help_ = self._outline.open_outline_help(buffer.text, path=path)
                screen = OutlineTerminalSession(
                    help_, lambda: self._state.buffer.text, self._set_history_warning,
                    transcript=self._outline_transcript(help_),
                )
                self._outline_screen = screen
            else:
                help_ = screen.help
            replacement = view.outline_help(screen)
        except (OutlineError, ExternalViewUnavailableError) as error:
            failure = str(error)
            replacement = None
        finally:
            if screen is not None and not screen.suspended:
                self._outline_screen = None
                screen.close()
            if help_ is not None and (screen is None or not screen.suspended):
                take = getattr(help_, "take_history_warnings", None)
                history = warning_text(take()) if callable(take) else ""
                if history:
                    self._set_history_warning(history)
                notices = getattr(help_, "persistence_notices", None)
                if callable(notices):
                    labels = {"checkpoint": "Outline checkpoint", "saved_review": "Saved review", "recovery": "Recovery"}
                    persistence_warning = " ".join(f"{labels[item.area]}: {item.message}" for item in notices())
        if replacement is None or replacement == buffer.text:
            warning = " ".join(part for part in (failure, persistence_warning) if part)
            if warning:
                self._notice(warning)
            return
        history = self._history(buffer)
        before = _EditSnapshot.capture(buffer)
        buffer.cursor = len(buffer.text)
        buffer.anchor = 0
        buffer.replace_selection(replacement)
        buffer.cursor = min(before.cursor, len(buffer.text))
        history.record(before, _EditSnapshot.capture(buffer), keep_latest=True)
        self._remember_draft()
        message = "Outline applied. Save to write the file."
        self._notice(" ".join(part for part in (message, persistence_warning) if part))


    def _history(self, buffer: TextInput) -> _EditHistory:
        history = self._edit_histories.pop(buffer, None)
        if history is None:
            history = _EditHistory(buffer.text)
        history.synchronize(buffer.text)
        self._edit_histories[buffer] = history
        if len(self._edit_histories) > _HISTORY_BUFFERS:
            del self._edit_histories[next(iter(self._edit_histories))]
        return history

    def _observe_edit(self, event: str | None) -> None:
        previous, self._pending_edit = self._pending_edit, None
        buffer = self._state.buffer
        if previous is not None and previous[0] is buffer:
            _, history, before = previous
            history.record(before, _EditSnapshot.capture(buffer))
        if event is None or self._state.dialog is not None:
            return
        kind, _, value = event.partition("\t")
        if kind in {"text", "line"} or kind == "key" and value.removeprefix("shift_") in _MUTATING_KEYS:
            self._pending_edit = buffer, self._history(buffer), _EditSnapshot.capture(buffer)

    def _edit_selection(self, view: WritingEditorView) -> None:
        buffer = self._state.buffer
        history = self._history(buffer)
        selection = self._state.selection
        disabled = {action for action, stack in (("undo", history.undo), ("redo", history.redo)) if not stack}
        if selection is None:
            disabled.update(("indent", "delete"))
        action = view.choose(
            "Edit manuscript",
            (("undo", "Undo"), ("redo", "Redo"), ("select", "Select all"),
             ("indent", "Indent selection"), ("delete", "Delete selected text")),
            disabled=frozenset(disabled),
        )
        if action in ("undo", "redo"):
            history.apply(buffer, undo=action == "undo")
        elif action == "select":
            buffer.cursor = len(buffer.text)
            buffer.anchor = 0
        elif selection is not None and action in ("indent", "delete"):
            before = _EditSnapshot.capture(buffer)
            start, end = selection
            replacement = ""
            if action == "indent":
                replacement = "  " + re.sub(r"(\r\n|\r(?!\n)|\n)(?!\Z)", r"\1  ", buffer.text[start:end])
            buffer.replace_selection(replacement)
            history.record(before, _EditSnapshot.capture(buffer))

    def _create_manuscript(self, view: WritingEditorView) -> None:
        value = view.prompt("New manuscript path")
        if value is None:
            return
        try:
            path = CreateManuscript(value).path
        except (TypeError, ValueError) as error:
            self._notice(str(error))
            return
        if path in self._workspace.manuscripts() or path in self._new_manuscripts:
            self._notice("That manuscript exists. Open it from Documents.")
            return
        self._new_manuscripts.add(path)
        self._dispatch(view, self._api.ChangeMode(AuthoringTarget.MANUSCRIPT.value, path))
        if self._state.document.path != path:
            self._new_manuscripts.discard(path)

    def _can_manage_files(self) -> bool:
        state = self._state
        return bool(state.document.mode == AuthoringTarget.MANUSCRIPT.value and state.revision and not state.dirty)

    def _change_manuscript(self, view: WritingEditorView, action: EditorAction) -> None:
        path, revision = self._state.document.path, self._state.revision
        if revision is None or not self._can_manage_files():
            self._notice("Save the current manuscript before renaming or deleting it.")
            return
        if action is EditorAction.RENAME:
            target = view.prompt("New manuscript path")
            if target is None:
                return
            try:
                command = RenameManuscript(path, target, revision)
            except (TypeError, ValueError) as error:
                self._notice(str(error))
                return
        else:
            if not view.page("Delete manuscript?", f"Manuscript · {path}", confirm="Delete manuscript"):
                return
            command = DeleteManuscript(path, revision, True)

        def receive(reply: EditorReply) -> None:
            event = self._api.ChangeMode(
                AuthoringTarget.MANUSCRIPT.value,
                command.new_path if isinstance(command, RenameManuscript) else command.path,
            )
            self._receive(event, reply)
            if reply.status is self._api.ReplyStatus.COMPLETED and isinstance(command, DeleteManuscript):
                warning = self._result_history_warning
                view.page("Manuscript deleted", f"Manuscript · {command.path}",
                          **({"history_warning": warning} if warning else {}))
                self._dispatch(view, self._api.ChangeMode(AuthoringTarget.GLOBAL_OUTLINE.value))

        try:
            reply = self._submit(command)
        except KeyboardInterrupt:
            warning = self._drain_history_warning(clear=True)
            self._notice(_with_warning("Operation interrupted. The editor kept the current draft.", warning))
            return
        except Exception:
            warning = self._drain_history_warning()
            self._notice(_with_warning("The host operation failed. The editor kept the current draft.", warning))
            return
        self._deliver(view, reply, receive)

    def _choose_document(self, view: WritingEditorView) -> None:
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
        choices = tuple((str(index), _reference_label(source)) for index, source in enumerate(sources))
        selected = frozenset(str(index) for index, source in enumerate(sources) if source in self._state.selected_sources)
        applied = view.references(choices, selected=selected, limit=MAX_REFERENCE_COUNT)
        if applied is not None:
            self._state.selected_sources = tuple(source for index, source in enumerate(sources) if str(index) in applied)
            self._state.status = self._api.ReplyStatus.COMPLETED
            self._state.message = f"{len(applied)} selected sources"

    def _run_command(self, view: WritingEditorView, action: EditorAction) -> None:
        state = self._state
        if not state.document.path:
            self._notice("Open a writing document first.")
            return
        if action in (EditorAction.ASK, EditorAction.REVIEW):
            lane = self._lane_requests()
            if lane and request_active(lane[-1]):
                self._request_action(view, "request open")
                return
        if action is EditorAction.SAVE:
            event = self._api.Save(state.document.path, state.revision, state.text)
        elif state.specialist is None:
            self._notice("Choose a specialist first (F3).")
            return
        elif action is EditorAction.ASK:
            question = view.prompt("Ask a specialist", field="Question", submit="Send", references=True)
            if question is None:
                return
            if not question.strip():
                view.page("Ask a specialist", "Enter a question.")
                return
            event = self._api.Ask(state.specialist, question, state.selected_sources, state.document.mode)
        else:
            event = self._review_event(view)
            if event is None:
                return
        if action in (EditorAction.ASK, EditorAction.REVIEW) and self._requests is not None:
            arguments = self._editor_arguments(event)
            assert isinstance(arguments, (AskSpecialist, ReviewDocument))
            try:
                self._requests.start_advice_request(arguments, document_path=state.document.path)
            except (ValueError, RuntimeError, OSError) as error:
                view.page("Advice unavailable", str(error))
                return
            self._request_action(view, "request open")
        elif action in (EditorAction.ASK, EditorAction.REVIEW):
            before = state.advice
            self._dispatch(view, event)
            if state.advice is not None and state.advice is not before:
                self._read_advice(view, state.advice, history_warning=self._warning_for_advice(state.advice))
            elif state.status is not self._api.ReplyStatus.COMPLETED and state.message:
                warning = self._result_history_warning
                view.page("Advice", _without_warning(state.message, warning),
                          **({"history_warning": warning} if warning else {}))
        else:
            self._dispatch(view, event)

    def _request_action(
        self, view: WritingEditorView, action: str, *, conversation_id: str | None = None,
        saved_history: str = "",
    ) -> None:
        requests = self._requests
        if requests is None:
            return
        def read() -> tuple[AdviceRequestSnapshot, ...]:
            return self._lane_requests(conversation_id)

        while True:
            snapshots = read()
            if not snapshots:
                return
            current = snapshots[-1]
            if action == "request open":
                chosen = view.request_timeline(
                    read, dict(_SPECIALIST_LABELS).get(current.agent_id, ""), saved_history=saved_history,
                )
                if chosen is None:
                    return
                action = chosen
                continue
            try:
                if action == "request interrupt" and request_active(current):
                    requests.cancel_advice_request(current.request_id)
                elif action == "request decision" and current.state == "awaiting_decision" and current.outcome is not None:
                    outcome = current.outcome
                    result = outcome.result
                    if result.pending_id is None:
                        return
                    warning = warning_text(outcome.history_warnings)
                    message = "\n".join(filter(None, (
                        result.message, *(_warning_text(item) for item in result.warnings),
                        f"Lead · {result.advisory_text}" if result.advisory_text else None,
                    )))
                    ignore = view.page("Review this warning", message, confirm="Ignore once", history_warning=warning)
                    requests.decide_advice_request(current.request_id, CommandDecision(
                        result.pending_id, DecisionChoice.IGNORE if ignore else DecisionChoice.CANCEL,
                    ))
                elif action == "request response" and current.state == "completed" and current.outcome is not None:
                    advice = self._display_advice(current.arguments, current.outcome, current.outcome.result.message)
                    if advice is not None:
                        self._read_advice(view, advice, read_only=True, history_warning=warning_text(current.outcome.history_warnings))
                    else:
                        view.page("Advice response", current.outcome.result.message or "No matching response available.")
                else:
                    return
            except (ValueError, RuntimeError, OSError) as error:
                view.page("Advice unavailable", str(error))
            action = "request open"

    def _review_event(self, view: WritingEditorView) -> EditorEvent | None:
        state = self._state
        if state.revision is None:
            view.page("Review saved revision", "Save this document before requesting a review.")
            return None
        path, revision = state.document.path, state.revision
        scope = self._select_review_scope(view, path, revision, state.buffer.saved)
        if scope is None:
            return None
        if state.document.path != path or state.revision != revision:
            view.page("Saved revision changed", "Open Review again to select lines from the new saved revision.")
            return None
        start, end = scope
        source = self._api.SourceScope(path, start, end, revision=revision)
        return self._api.Review(state.specialist, source, revision, state.selected_sources)

    @staticmethod
    def _select_review_scope(
        view: WritingEditorView, path: str, revision: str, saved_text: str,
    ) -> tuple[int | None, int | None] | None:
        saved = saved_text.encode("utf-8")
        _, line_count = select_reference_bytes(saved, None, max_selected_bytes=MAX_VIEWER_UTF8_BYTES)

        def valid_range(start: int, end: int) -> bool:
            try:
                select_reference_bytes(saved, ArtifactLineRange(start, end))
            except (ReferenceAuthorizationError, ValueError):
                return False
            return True

        return view.review_scope(path, revision, line_count=line_count, validate_range=valid_range)

    def _warning_for_advice(self, advice: Advice | None) -> str:
        retained = self._advice_recording_warning
        return retained[1] if retained is not None and retained[0] is advice else ""

    def _show_advice(self, view: WritingEditorView) -> None:
        if self._history_browser is not None:
            advice = self._state.advice
            warning = self._warning_for_advice(advice)
            lane = self._lane_requests()
            if lane and lane[-1].outcome is not None and lane[-1].state == "completed":
                outcome = lane[-1].outcome
                current_advice = self._display_advice(lane[-1].arguments, outcome, outcome.result.message)
                current_warning = warning_text(outcome.history_warnings)
                if current_advice is not None and current_warning:
                    advice, warning = current_advice, current_warning
            if warning and advice is not None:
                self._history_browser.open(view, current_advice=lambda: self._read_advice(
                    view, advice, read_only=True, history_warning=warning,
                ))
            else:
                self._history_browser.open(view)
            return
        entries = list(self._advice_history)
        seen = {id(entry) for _, entry in entries}
        prior = (self._state.advice, *reversed(self._state.previous_reviews))
        for entry in prior:
            if entry is not None and id(entry) not in seen:
                entries.append((entry.kind, entry))
                seen.add(id(entry))
        if not entries:
            view.page("Advice history", "No advice yet")
            return
        options = tuple((str(i), title) for i, (title, _) in enumerate(entries))
        while True:
            selected = view.choose("Advice history", options)
            if selected is None:
                return
            if self._read_advice(view, entries[int(selected)][1]):
                return

    def _read_advice(
        self, view: WritingEditorView, advice: Advice, *, read_only: bool = False, history_warning: str = "",
    ) -> bool:
        while True:
            group = view.choose(
                "Advice response" if advice.kind == "Advice" else advice.kind,
                (("cited", f"Cited evidence ({len(advice.citations)})"),
                 ("read", f"Read sources ({len(advice.reads)})")),
                note="\n".join(filter(None, (advice.specialist, advice.text))),
                **({"history_warning": history_warning} if history_warning else {}),
            )
            if group is None:
                return False
            sources = advice.citations if group == "cited" else advice.reads
            title = "Cited evidence" if group == "cited" else "Read sources"
            if not sources:
                view.page(title, "No sources recorded.")
                continue
            selected = view.choose(title, ((str(i), source.label) for i, source in enumerate(sources)))
            if selected is None:
                continue
            source = sources[int(selected)]
            detail = f"{source.label}\nSaved revision · {source.revision or 'Unavailable'}"
            open_file = view.page(title, detail, confirm=None if read_only else "Open file")
            if not read_only and open_file:
                mode = next((item for item in AuthoringTarget if item.value == source.path), AuthoringTarget.MANUSCRIPT)
                self._dispatch(view, self._api.ChangeMode(mode.value, source.path))
                if self._state.document.path == source.path and self._state.status is self._api.ReplyStatus.COMPLETED:
                    if source.revision and self._state.revision != source.revision:
                        self._notice("The current file differs from the cited saved revision.")
                    return True
                if self._state.message:
                    view.page("Open file", self._state.message)

    def _show_conversations(self, view: WritingEditorView) -> None:
        host = self._conversations
        if host is None:
            return
        open_history = False
        while True:
            try:
                listing = sorted(host.list_advisory_conversations(), key=lambda item: item.title.casefold())
                ids = {conversation.conversation_id for conversation in listing}
                if self._conversation_id not in ids:
                    self._conversation_id = listing[0].conversation_id if listing else None
                conversation = None
                history: tuple[AdvisoryHistoryTurn, ...] = ()
                pending = None
                if self._conversation_id is not None:
                    conversation, history, pending = host.read_advisory_conversation(self._conversation_id)
                latest_review = next(
                    (turn for turn in reversed(history) if _review_target(turn.request) is not None),
                    None,
                )
                lane = self._lane_requests(self._conversation_id) if self._conversation_id is not None else ()
                busy = (pending is not None and pending.state in {"reserved", "submitted"}) or bool(lane and request_active(lane[-1]))
                transcript = self._conversation_history(host, history, pending) if conversation else ""
                actions = _conversation_actions(conversation, pending, latest_review, busy=busy)
                if lane:
                    actions += (("request", "Request status" if busy else "Request history"),)
                if history:
                    actions += (("turns", "Earlier turns"),)
                history_warning = (self._history_warning if open_history and conversation is not None
                                   and self._history_warning_conversation_id == conversation.conversation_id else "")
                saved_turn_warning = (history_warning if history and history[-1].request_id == self._history_warning_request_id else "")
                choice = view.conversation(
                    tuple(
                        (item.conversation_id, item.title, dict(_SPECIALIST_LABELS)[item.agent_id])
                        for item in listing
                    ),
                    selected=self._conversation_id,
                    open_history=open_history,
                    title=conversation.title if conversation else "",
                    specialist=dict(_SPECIALIST_LABELS)[conversation.agent_id] if conversation else "",
                    history=transcript,
                    actions=actions,
                    **({"history_warning": history_warning} if history_warning else {}),
                    **({"saved_turn_warning": saved_turn_warning} if saved_turn_warning else {}),
                )
                if choice is None:
                    return
                if choice == "list":
                    open_history = False
                elif choice == "new":
                    created = self._create_conversation(view, host)
                    if created is not None:
                        self._conversation_id = created.conversation_id
                        open_history = True
                elif choice in ids:
                    self._conversation_id = choice
                    open_history = True
                elif choice == "request" and conversation is not None:
                    self._open_conversation_requests(view, host, conversation.conversation_id, history)
                elif choice == "turns" and conversation is not None:
                    if self._show_earlier_turns(view, conversation, history):
                        return
                elif conversation is not None:
                    self._run_conversation_action(view, host, conversation, history, pending, latest_review, choice)
            except ValueError as error:
                warning = self._drain_history_warning()
                view.page("Advice / Conversations", str(error), **({"history_warning": warning} if warning else {}))
            except (OSError, RuntimeError):
                warning = self._drain_history_warning()
                view.page("Advice / Conversations", "The conversation could not be opened. Edits kept.",
                          **({"history_warning": warning} if warning else {}))
                return
            finally:
                # Keep the request scope through outcome and error handling, never across browsing.
                self._active_conversation_id = None

    def _create_conversation(
        self, view: WritingEditorView, host: WritingEditorConversations,
    ) -> AdvisoryConversation | None:
        values = view.new_conversation(_SPECIALIST_LABELS, self._state.specialist)
        if values is None:
            return None
        title, specialist = values
        return host.create_advisory_conversation(specialist, title.strip())

    def _show_earlier_turns(
        self, view: WritingEditorView, conversation: AdvisoryConversation, history: tuple[AdvisoryHistoryTurn, ...],
    ) -> bool:
        turns = tuple(reversed(history))
        options = tuple((str(i), str(turn.request.get("question") or turn.request.get("target_path") or "Review"))
                        for i, turn in enumerate(turns))
        while turns:
            selected = view.choose("Earlier turns", options)
            if selected is None:
                break
            turn = turns[int(selected)]
            reads, cited = self._recorded_sources(turn)
            advice = self._api.Advice(str(turn.advice.get("text", "")), dict(_SPECIALIST_LABELS)[conversation.agent_id],
                                      tuple(reads), tuple(cited), "Advice response")
            if self._read_advice(view, advice):
                return True
        return False

    def _open_conversation_requests(
        self, view: WritingEditorView, host: WritingEditorConversations, conversation_id: str,
        history: tuple[AdvisoryHistoryTurn, ...],
    ) -> None:
        lane = self._lane_requests(conversation_id)
        recorded = {
            item.outcome.recorded_advice.request_id
            for item in lane if item.outcome is not None and item.outcome.recorded_advice is not None
        }
        earlier = tuple(turn for turn in history if turn.request_id not in recorded)
        self._request_action(view, "request open", conversation_id=conversation_id,
                             saved_history=self._conversation_history(host, earlier, None) if earlier else "")

    def _run_conversation_action(
        self,
        view: WritingEditorView,
        host: WritingEditorConversations,
        conversation: AdvisoryConversation,
        history: tuple[AdvisoryHistoryTurn, ...],
        pending: AdvisoryPendingTurn | None,
        latest_review: AdvisoryHistoryTurn | None,
        action: str,
    ) -> None:
        arguments: AskSpecialist | ReviewDocument | None
        prior = latest_review if action == "review" else None
        if action == "retry" and pending is not None:
            if pending.state not in {"interrupted", "failed", "unsent"}:
                return
            retry = pending.request
            if _review_target(retry) is not None:
                prior = next((item for item in history if item.request_id == retry.get("prior_review_id")), None)
                if retry.get("prior_review_id") is not None and prior is None:
                    raise ValueError("The earlier review for this retry is unavailable.")
                arguments = self._conversation_review(view, host, conversation, prior, retry=retry)
            else:
                question = retry.get("question")
                arguments = self._conversation_question(
                    view, conversation, question if isinstance(question, str) else None,
                )
        elif action == "review":
            arguments = self._conversation_review(view, host, conversation, prior)
        elif action == "ask":
            arguments = self._conversation_question(view, conversation)
        else:
            return
        if arguments is None:
            return
        if self._requests is not None:
            document_path = arguments.target.path if isinstance(arguments, ReviewDocument) else self._state.document.path
            self._requests.start_advice_request(
                arguments, document_path=document_path, conversation_id=conversation.conversation_id,
                prior_review_id=prior.request_id if prior else None,
                retry_of_request_id=pending.request_id if action == "retry" and pending is not None else None,
            )
            self._open_conversation_requests(view, host, conversation.conversation_id, history)
            return
        self._history_warning_conversation_id = None
        self._history_warning_request_id = None
        self._active_conversation_id = conversation.conversation_id
        try:
            waiting = ("Waiting for advice", conversation.title)
            result = view.wait(
                *waiting, lambda: host.submit_advisory_turn(
                    conversation.conversation_id, arguments, prior_review_id=prior.request_id if prior else None,
                    **({"retry_of_request_id": pending.request_id} if action == "retry" and pending is not None else {}),
                ),
            )
            if result.recorded_advice is not None and result.advice is None:
                self._capture_history_warning(result)
                return
            reply = self._project(arguments, result)
            self._deliver(view, reply, lambda final: self._show_conversation_outcome(view, final), waiting=waiting)
        except KeyboardInterrupt:
            warning = self._drain_history_warning(clear=True)
            view.page("Advice / Conversations", "Operation interrupted. Edits kept.",
                      **({"history_warning": warning} if warning else {}))

    def _show_conversation_outcome(self, view: WritingEditorView, reply: EditorReply) -> None:
        warning = self._result_history_warning
        if reply.status is self._api.ReplyStatus.CANCELLED and warning:
            message = _without_warning(reply.message, warning) or "Operation cancelled. Edits kept."
            view.page("Advice / Conversations", message, history_warning=warning)
        elif reply.status not in (self._api.ReplyStatus.COMPLETED, self._api.ReplyStatus.CANCELLED) and reply.message:
            message = _advice_text(reply.advice) if reply.advice is not None else reply.message
            view.page("Advice / Conversations", _without_warning(message, warning),
                      **({"history_warning": warning} if warning else {}))

    def _conversation_question(
        self, view: WritingEditorView, conversation: AdvisoryConversation, previous_question: str | None = None,
    ) -> AskSpecialist | None:
        retry = previous_question is not None
        question = previous_question
        while True:
            if not retry or not question:
                question = view.prompt("Follow-up", default=question, field="Question", submit="Continue", references=True)
                if question is None:
                    return None
                if not question.strip():
                    continue
            if view.page(
                "Retry follow-up" if retry else "Send follow-up", f"{conversation.title}\n\n{question}",
                confirm="Send again" if retry else "Send", references=True,
            ):
                return AskSpecialist(
                    conversation.agent_id, question, self._references(self._state.selected_sources),
                    AuthoringTarget(self._state.document.mode),
                )
            if retry:
                return None

    def _conversation_review(
        self, view: WritingEditorView, host: WritingEditorConversations, conversation: AdvisoryConversation,
        prior: AdvisoryHistoryTurn | None, *, retry: dict[str, object] | None = None,
    ) -> ReviewDocument | None:
        saved = _review_target(retry if retry is not None else (prior.request if prior else {}))
        path = saved.path if saved else self._state.document.path
        if not path:
            raise ValueError("Open a writing document first.")
        revision = host.load_document(path)
        if revision.sha256 is None:
            raise ValueError("Save this document before requesting a review.")
        if saved is not None:
            choice = view.choose("Review scope", (
                ("same", _review_range(saved.line_range)), ("change", "Choose review scope"),
            ), selected="same")
            if choice is None:
                return None
        else:
            choice = "change"
        if choice == "same" and saved is not None:
            approved = saved.line_range
        else:
            scope = self._select_review_scope(view, path, revision.sha256, revision.text or "")
            if scope is None:
                return None
            start, end = scope
            approved = ArtifactLineRange(start, end) if start is not None and end is not None else None

        def summary(label: str, sha: object, bounds: ArtifactLineRange | None) -> str:
            scope = f"{bounds.start}–{bounds.end}" if bounds else "Whole file"
            return f"{label} {_short_revision(sha)} · {scope}"

        comparison = prior.request if prior is not None else retry
        before = None
        if comparison is not None:
            recorded = _review_target(comparison)
            if recorded is None:
                raise ValueError("The previous saved review scope is unavailable.")
            before = summary("Prior", comparison.get("expected_sha256"), recorded.line_range)
        if not view.review_comparison(path, before, summary("Now", revision.sha256, approved)):
            return None
        if host.load_document(path).sha256 != revision.sha256:
            view.page("Saved revision changed", "Open Review again to compare the new saved revision.")
            return None
        return ReviewDocument(conversation.agent_id, ArtifactReference(path, approved), revision.sha256,
                              self._references(self._state.selected_sources))

    def _conversation_history(
        self, host: WritingEditorConversations, history: tuple[AdvisoryHistoryTurn, ...],
        pending: AdvisoryPendingTurn | None,
    ) -> str:
        entries = []
        by_id = {turn.request_id: turn for turn in history}
        revisions: dict[str, str | None] = {}
        for turn in history:
            request = turn.request
            target = _review_target(request)
            if target is None:
                lines = ["Follow-up", str(request.get("question", ""))]
            else:
                if target.path not in revisions:
                    try:
                        revisions[target.path] = host.load_document(target.path).sha256
                    except (OSError, RuntimeError, ValueError):
                        revisions[target.path] = None
                previous = request.get("expected_sha256")
                comparison = request.get("prior_review_id")
                prior = by_id.get(comparison) if isinstance(comparison, str) else None
                label = "Current" if revisions[target.path] == previous else "Previous"
                lines = [
                    "Review revised passage" if prior else "Review saved revision",
                    f"{label}: {_short_revision(previous)}  |  {_review_range(target.line_range)}",
                ]
                if prior is not None:
                    old = _review_target(prior.request)
                    if old is not None:
                        lines.append(
                            f"Compared with {_short_revision(prior.request.get('expected_sha256'))}"
                            f"  |  {_review_range(old.line_range)}"
                        )
            lines.append(str(turn.advice.get("text", "")))
            reads, citations = self._recorded_sources(turn)
            lines.extend(_advice_evidence_lines(reads, citations))
            entries.append("\n".join(lines))
        if pending is not None:
            target = _review_target(pending.request)
            title = "Review" if target else "Follow-up"
            request = target.path if target else str(pending.request.get("question", ""))
            status = _CONVERSATION_STATUS.get(pending.state, pending.state.title())
            entries.append(f"[{status}] {title}\n{request}")
        return "\n\n".join(entries) or "No turns yet."

    def _recorded_sources(
        self, turn: AdvisoryHistoryTurn
    ) -> tuple[list[SourceScope], list[SourceScope]]:
        reads: list[SourceScope] = []
        citations: list[SourceScope] = []
        sources = turn.advice.get("read_sources", [])
        if not isinstance(sources, list):
            raise ValueError("The advice record has invalid source evidence.")
        for item in sources:
            if not isinstance(item, dict):
                raise ValueError("The advice record has invalid source evidence.")
            path, revision, bounds = item.get("path"), item.get("sha256"), item.get("line_range")
            if not isinstance(path, str) or not isinstance(revision, str):
                raise ValueError("The advice record has invalid source evidence.")
            if bounds is not None and (not isinstance(bounds, list) or len(bounds) != 2):
                raise ValueError("The advice record has invalid source evidence.")
            first, last = bounds if bounds is not None else (None, None)
            source = self._api.SourceScope(path, first, last, revision=revision)
            reads.append(source)
            if item.get("cited") is True:
                citations.append(source)
        return reads, citations

    def _notice(self, message: str) -> None:
        self._state.status = self._api.ReplyStatus.NEEDS_INPUT
        self._state.message = message

    def _dispatch(self, view: WritingEditorView, event: EditorEvent) -> None:
        waiting = None
        if isinstance(event, self._api.ChangeMode):
            detail = event.path or _MODE_LABELS.get(event.mode, "Document")
            waiting = ("Opening document…", detail)
        elif isinstance(event, (self._api.Ask, self._api.Review)):
            detail = dict(_SPECIALIST_LABELS).get(event.specialist, "")
            waiting = ("Waiting for advice", detail)
        reply = view.wait(*waiting, lambda: self._guarded_reply(event)) if waiting else self._guarded_reply(event)
        self._deliver(view, reply, lambda result: self._receive(event, result), waiting=waiting)

    def _deliver(
        self, view: WritingEditorView, reply: EditorReply, receive: Callable[[EditorReply], None],
        *, waiting: tuple[str, str] | None = None,
    ) -> None:
        if reply.pending_id is None:
            receive(reply)
            return
        ignore = False
        try:
            warning = self._result_history_warning
            ignore = view.page("Review this warning", _without_warning(reply.message, warning), confirm="Ignore once",
                               **({"history_warning": warning} if warning else {}))
        finally:
            decision = self._api.Decide(reply.pending_id, ignore)
            if ignore and waiting:
                receive(view.wait(*waiting, lambda: self._guarded_reply(decision)))
            else:
                receive(self._guarded_reply(decision))

    def _set_history_warning(self, text: str) -> None:
        self._history_warning = text
        self._history_warning_conversation_id = self._active_conversation_id if text else None
        self._history_warning_request_id = None

    def _capture_history_warning(self, outcome: AdvisoryCommandOutcome) -> str:
        text = warning_text(outcome.history_warnings)
        self._result_history_warning = text
        if outcome.history_started or text:
            self._set_history_warning(text)
            if (text and self._active_conversation_id is not None and outcome.result.status is CommandStatus.COMPLETED
                    and outcome.advice is not None and outcome.recorded_advice is not None):
                self._history_warning_request_id = outcome.recorded_advice.request_id
        return text

    def _drain_history_warning(self, *, clear: bool = False) -> str:
        take = getattr(self._commands, "take_history_warnings", None)
        text = warning_text(take()) if callable(take) else ""
        self._result_history_warning = text
        if text or clear:
            self._set_history_warning(text)
        return text

    def _guarded_reply(self, event: EditorEvent) -> EditorReply:
        try:
            return self.handle(event)
        except KeyboardInterrupt:
            warning = self._drain_history_warning(clear=True)
            return self._api.EditorReply(self._api.ReplyStatus.CANCELLED, _with_warning("Operation interrupted. Edits kept.", warning))
        except Exception:
            warning = self._drain_history_warning()
            return self._api.EditorReply(self._api.ReplyStatus.FAILED, _with_warning("The host operation failed. Edits kept.", warning))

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
            warning = self._drain_history_warning()
            return self._api.EditorReply(self._api.ReplyStatus.NEEDS_INPUT, _with_warning(str(failure), warning))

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
        history_warning = self._capture_history_warning(native) if native is not None else ""
        if native is None:
            self._result_history_warning = ""
        message = _with_warning(message, history_warning)
        if result.status is CommandStatus.AWAITING_DECISION:
            assert result.pending_id is not None
            self._pending = (result.pending_id, arguments)
            return self._api.EditorReply(status, message, pending_id=result.pending_id, advice=advice)
        if result.status is not CommandStatus.COMPLETED:
            footer = _with_warning("Advice unavailable · F7", history_warning) if advice is not None else message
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
        if isinstance(arguments, RenameManuscript):
            revision = DocumentRevision(arguments.new_path, self._state.text)
            if revision.sha256 != arguments.expected_sha256:
                return self._missing_projection()
            document = self._editor_document(AuthoringTarget.MANUSCRIPT, revision)
            return self._api.EditorReply(status, message or "Manuscript renamed.", document=document)
        if isinstance(arguments, DeleteManuscript):
            document = self._api.EditorDocument(
                "", _MODE_LABELS[AuthoringTarget.MANUSCRIPT], AuthoringTarget.MANUSCRIPT.value, "", None,
            )
            return self._api.EditorReply(status, message or "Manuscript deleted.", document=document)
        if isinstance(arguments, OpenDocument):
            document = self._workspace.opened_document(result.request_id)
            if not isinstance(document, DocumentRevision) or document.path != arguments.document_path:
                return self._missing_projection()
            return self._api.EditorReply(status, message, document=self._editor_document(arguments.mode, document))
        if native is not None:
            if advice is None:
                return self._api.EditorReply(
                    self._api.ReplyStatus.FAILED,
                    _with_warning("Advice unavailable · F7", history_warning),
                    advice=self._api.Advice(
                        "No matching advice was returned for this request.", kind="Advice unavailable"
                    ),
                )
            return self._api.EditorReply(status, _with_warning("Advice available · F7", history_warning), advice=advice)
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


def _with_warning(message: str | None, warning: str) -> str | None:
    if not warning or (message and warning in message):
        return message
    return "\n\n".join(filter(None, (message, warning)))


def _without_warning(message: str | None, warning: str) -> str:
    text = message or ""
    if warning and text == warning:
        return ""
    return text.removesuffix("\n\n" + warning) if warning else text


def _review_target(request: dict[str, object]) -> ArtifactReference | None:
    if request.get("purpose") != AdvicePurpose.SPECIALIST_REVIEW.value:
        return None
    path = request.get("target_path")
    bounds = request.get("target_range")
    if not isinstance(path, str):
        raise ValueError("The recorded review path is unavailable.")
    lines = None
    if bounds is not None:
        if not isinstance(bounds, list) or len(bounds) != 2 or any(type(item) is not int for item in bounds):
            raise ValueError("The recorded review range is unavailable.")
        lines = ArtifactLineRange(bounds[0], bounds[1])
    return ArtifactReference(path, lines)


def _reference_label(source: SourceScope) -> str:
    name = next((label for mode, label in _MODE_LABELS.items() if mode.value == source.path), source.path)
    if source.start_line is None:
        return name
    return f"{name} · {source.start_line}–{source.end_line}"


def _review_range(lines: ArtifactLineRange | None) -> str:
    return "Whole saved file" if lines is None else f"Lines {lines.start}–{lines.end}"


def _short_revision(sha256: object) -> str:
    return sha256[:7] if isinstance(sha256, str) else "Unavailable"


def _conversation_actions(
    conversation: AdvisoryConversation | None, pending: AdvisoryPendingTurn | None,
    latest_review: AdvisoryHistoryTurn | None, *, busy: bool,
) -> tuple[tuple[str, str], ...]:
    if conversation is None or busy:
        return ()
    actions = (("review", "Review revised passage" if latest_review else "Review saved revision"), ("ask", "Follow-up"))
    if pending is not None and pending.state in {"interrupted", "failed", "unsent"}:
        return (("retry", "Retry"), *actions)
    return actions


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
    return "\n".join([title, advice.text, *_advice_evidence_lines(advice.reads, advice.citations)])


def _advice_evidence_lines(
    reads: Sequence[SourceScope], citations: Sequence[SourceScope],
) -> list[str]:
    lines: list[str] = []
    for label, sources in (("Read sources", reads), ("Cited evidence", citations)):
        if sources:
            lines.append(label)
            for source in sources:
                revision = f" · rev {source.revision}" if source.revision is not None else ""
                lines.append(f"{source.label}{revision}")
    return lines
