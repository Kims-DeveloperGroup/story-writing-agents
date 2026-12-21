"""Scope-bound overall outline help and its temporary edition."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from hashlib import sha256
from threading import RLock
from typing import TYPE_CHECKING, NoReturn, Protocol
from uuid import uuid4

from ..errors import AdvisoryResponseTimeout
from ..writing_artifacts import MAX_VIEWER_UTF8_BYTES

if TYPE_CHECKING:
    from ..writing_history import HistoryWarning
from ._assembly import (
    SourceUnit,
    assemble_conversion,
    conversion_source,
    edited_source,
    source_units,
    structured_edit,
)
from ._document import (
    ALL_SECTION_TITLES,
    SECTION_TITLES,
    Destination,
    OutlinePreset,
    OutlineStructure,
    append_to_section,
    append_structured_answer,
    blank_outline_with_preset,
    change_deferral,
    field_inventory,
    inspect_outline,
    suggested_destination,
    substantive_evidence,
    upgrade_outline,
    within_scope,
)
from ._persistence import (
    MAX_OUTLINE_HISTORY_REFS, OutlineCheckpointFrame, OutlineDeclinedPreset, OutlineHistoryRef,
    OutlinePersistence, OutlinePersistenceNotice, OutlineRestore,
)
from ._review import (
    OutlineAssessment, OutlineReviewState, OutlineSectionState, OutlineTodo, OutlineTodoCounts,
    OutlineTodoStatus, OutlineWorkingContext, OutlineWritingStatus, available_todo_actions,
    decide_optional_scope, decide_todo, evaluation_keys, evaluation_rule_current,
    is_current_scope, navigate_work, omitted_optional_scopes, optional_scope_action,
    projected_assessments, recommended_todo, refresh_optional_omissions, review_status,
    scope_excess_current, scope_is_omitted, section_states, todo_status, update_review,
)
from ._plot import (
    OutlineBusy,
    OutlineError,
    OutlineProvider,
    OutlineRequest,
    OutlineStale,
    OutlineUnavailable,
    conversion_plan,
    destination,
    edit_request,
    guide_request,
    placement_request,
    transform_request,
    validate_response,
)


@dataclass(frozen=True, slots=True)
class OutlineAnswer:
    id: str
    text: str = field(repr=False)
    applied: bool


@dataclass(frozen=True, slots=True)
class OutlinePresetSuggestion:
    preset: OutlinePreset
    reason: str
    id: str | None = None


@dataclass(frozen=True, slots=True)
class OutlineGuidance:
    message: str = field(repr=False)
    question: str | None = field(repr=False)
    focus: Destination | None = None


@dataclass(frozen=True, slots=True)
class OutlineEdit:
    id: str
    message: str = field(repr=False)
    original: str = field(repr=False)
    replacement: str = field(repr=False)
    section: str | None = None
    kind: str = "replace"
    basis_sha256: str | None = None
    basis_revision: int | None = None
    preset: OutlinePreset | None = None


@dataclass(frozen=True, slots=True)
class OutlineView:
    revision: int
    text: str = field(repr=False)
    original: str = field(repr=False)
    conversion_original: str | None = field(repr=False)
    structure: OutlineStructure
    preview_open: bool
    can_preview: bool
    writing: bool
    complete: bool
    guidance: OutlineGuidance | None
    assessment: tuple[OutlineAssessment, ...]
    answers: tuple[OutlineAnswer, ...]
    default_answer_id: str | None
    preset_suggestion: OutlinePresetSuggestion | None
    switch_suggestion: OutlinePresetSuggestion | None
    proposed_edit: OutlineEdit | None
    notice: str | None = None
    state_revision: int = 0
    draft_sha256: str = ""
    status: OutlineWritingStatus = OutlineWritingStatus.EVALUATION_NEEDED
    evaluation_state: str = "missing"
    evaluated_sha256: str | None = None
    counts: OutlineTodoCounts = field(default_factory=lambda: OutlineTodoCounts(0, 0, 0))
    section_states: tuple[OutlineSectionState, ...] = ()
    todos: tuple[OutlineTodo, ...] = ()
    todo_statuses: tuple[tuple[str, OutlineTodoStatus], ...] = ()
    current_todo_id: str | None = None
    recommended_todo_id: str | None = None
    working_context: OutlineWorkingContext = field(default_factory=OutlineWorkingContext)
    recovery: str = "ready"
    recovered_text: str | None = field(default=None, repr=False)
    needs_initial_evaluation: bool = False
    persistence_notices: tuple[OutlinePersistenceNotice, ...] = ()
    review: OutlineReviewState = field(default_factory=OutlineReviewState)
    restored_work: bool = False
    evaluating: bool = False

    def actions_for_todo(self, todo_id: str) -> tuple[str, ...]:
        todo = next((item for item in self.todos if item.id == todo_id), None)
        if todo is None:
            return ()
        omitted = omitted_optional_scopes(self.todos, self.structure)
        return available_todo_actions(todo, self.structure, omitted=omitted)

    def optional_action(self, scope: str) -> str | None:
        return optional_scope_action(self.review, self.structure, scope)

    @property
    def actual_required_unmet(self) -> bool:
        if not self.structure.structured:
            return False
        return (
            any(item.actual_required_unmet for item in self.section_states)
            or bool(self.structure.problems)
            or any(todo.scope == "overall" and todo.importance == "required"
                   and not todo.resolved and not todo.withdrawn for todo in self.todos)
        )

    @property
    def current_section(self) -> str | None:
        return self.review.current_section

    @property
    def writing_status(self) -> OutlineWritingStatus:
        return self.status

    @property
    def todo_counts(self) -> OutlineTodoCounts:
        return self.counts

    @property
    def required_remaining(self) -> int:
        return self.counts.required_remaining

    @property
    def improvement_remaining(self) -> int:
        return self.counts.improvement_remaining

    @property
    def deferred_remaining(self) -> int:
        return self.counts.deferred_remaining

    @property
    def preset(self) -> OutlinePreset | None:
        return self.structure.preset


_WRITE_MESSAGE = "Plot is updating the outline. You can continue editing when it finishes."
_EVALUATION_MESSAGE = "Plot is evaluating the outline. You can continue editing when it finishes."
_FIRST_MESSAGE = "Write a line about your idea to get started."
_MAX_TURN_INPUT = 32_768
_RECENT_DIALOGUE = 24


class _OutlineRecording(Protocol):
    @property
    def record_id(self) -> str | None: ...

    def observe(self, kind: str, content: dict[str, object]) -> None: ...

    def finish(self, status: str, *, response: dict[str, object] | None = None) -> None: ...


@dataclass(slots=True)
class _OutlineResult:
    response: dict[str, object] = field(repr=False)
    displayed: OutlineGuidance | None = field(default=None, repr=False)
    record_id: str | None = None

    def history_response(self) -> dict[str, object]:
        guidance = self.displayed
        if guidance is None:
            return self.response
        return {
            **self.response,
            "displayed": {"message": guidance.message, "question": guidance.question},
            "text": guidance.message + ("\n" + guidance.question if guidance.question else ""),
        }


class OutlineHelp:
    """One writer-owned draft and review. Plot proposes, the writer applies."""

    def __init__(
        self, buffer: str, provider: OutlineProvider, *,
        record_call: Callable[[OutlineRequest], AbstractContextManager[_OutlineRecording]] | None = None,
        take_history_warnings: Callable[[], tuple[HistoryWarning, ...]] | None = None,
        restore: OutlineRestore | None = None,
        persistence: OutlinePersistence | None = None,
    ) -> None:
        _validate_text(buffer)
        self._original = self._text = buffer
        self._provider = provider
        self._record_call = record_call
        self._take_history_warnings = take_history_warnings
        self._persistence = persistence
        self._structure = inspect_outline(buffer)
        self._conversion_original: str | None = None
        self._revision = self._state_revision = 0
        self._preview = False
        self._closed = False
        self._guard = RLock()
        self._writer: object | None = None
        self._reader: object | None = None
        self._evaluating = False
        self._answers: dict[str, str] = {}
        self._applied: set[str] = set()
        self._dialogue: list[dict[str, str]] = []
        self._guidance: OutlineGuidance | None = None
        self._preset_suggestion: OutlinePresetSuggestion | None = None
        self._switch: tuple[OutlinePresetSuggestion, str] | None = None
        self._declined: dict[OutlinePreset, OutlineDeclinedPreset] = {}
        self._proposal: tuple[OutlineEdit, str] | None = None
        self._notice: str | None = _FIRST_MESSAGE if self._structure.blank else None
        self._work_id = uuid4().hex
        self._history_group_id = uuid4().hex
        self._history_refs: list[OutlineHistoryRef] = []
        self._workflow = "active"
        self._saved_source_sha256 = None
        self._saved_review: OutlineReviewState | None = None
        self._review: OutlineReviewState | None = None
        self._recovery: OutlineCheckpointFrame | None = None
        self._restored_work = False
        self._restored_history = ()
        self._persistence_notices: dict[str, OutlinePersistenceNotice] = {}
        if restore is not None:
            self._initialize_restore(restore)

    def _initialize_restore(self, restore: OutlineRestore) -> None:
        self._saved_source_sha256 = restore.saved_outline_sha256
        self._history_group_id = restore.history_group_id
        self._saved_review = None if restore.saved_review is None else restore.saved_review.review
        self._review = (None if self._saved_review is None else
                        refresh_optional_omissions(self._saved_review, self._structure))
        self._persistence_notices = {notice.area: notice for notice in restore.notices}
        frame = restore.checkpoint
        if frame is None:
            return
        self._work_id = frame.work_id
        self._history_group_id = frame.history_group_id
        self._revision, self._state_revision = frame.draft_revision, frame.state_revision
        self._restored_history = restore.history
        current = self._text.encode("utf-8")
        saved_matches = restore.saved_outline_sha256 in (frame.saved_source_sha256, frame.draft_sha256)
        if saved_matches and current in (frame.draft_utf8, frame.original_utf8):
            self._restore_frame(frame, self._text)
        else:
            self._recovery = frame

    def _restore_frame(self, frame: OutlineCheckpointFrame, current_buffer: str) -> None:
        self._original = current_buffer
        self._text = frame.draft_utf8.decode("utf-8")
        self._structure = inspect_outline(self._text)
        self._conversion_original = (
            None if frame.conversion_original_utf8 is None else frame.conversion_original_utf8.decode("utf-8")
        )
        self._preview = frame.preview_open
        self._review = (None if frame.review is None else refresh_optional_omissions(frame.review, self._structure))
        self._declined = {item.preset: item for item in frame.declined_presets}
        self._history_refs = list(frame.history_refs)
        by_record = {turn.ref.record_id: turn for turn in self._restored_history}
        recent = {ref.record_id for ref in frame.history_refs[-_RECENT_DIALOGUE:]}
        for ref in frame.history_refs:
            if ref.applied and ref.answer_id is not None:
                self._applied.add(ref.answer_id)
            if ref.answer_id is None and ref.record_id not in recent:
                continue
            turn = by_record.get(ref.record_id)
            if turn is None or turn.ref != ref:
                self._persistence_notices["recovery"] = OutlinePersistenceNotice(
                    "recovery", "history_missing", "Some earlier outline dialogue could not be restored.", False,
                )
                continue
            if turn.author_text is not None:
                author = {"role": "author", "text": turn.author_text}
                if ref.answer_id is not None:
                    self._answers[ref.answer_id] = turn.author_text
                    author["id"] = ref.answer_id
                    if ref.applied:
                        self._applied.add(ref.answer_id)
                self._dialogue.append(author)
            if ref.plot_accepted and turn.plot_message is not None:
                self._guidance = OutlineGuidance(turn.plot_message, turn.plot_question)
                self._dialogue.append({"role": "plot", "text": turn.plot_message + (
                    "\n" + turn.plot_question if turn.plot_question else ""
                )})
        self._dialogue = self._dialogue[-_RECENT_DIALOGUE:]
        self._restored_history = ()
        self._recovery = None
        self._restored_work = True
        self._workflow = "active"
        self._state_revision += 1

    @property
    def history_group_id(self) -> str:
        """Identify the attached outline dialogue's passive History group."""
        with self._guard:
            return self._history_group_id

    @property
    def closed(self) -> bool:
        with self._guard:
            return self._closed

    def _evaluation_state(self) -> str:
        review = self._review
        evaluation = None if review is None else review.evaluation
        if evaluation is None:
            return "insufficient" if review is not None and review.evaluation_needs_refresh else "missing"
        if (
            evaluation.outline_sha256 != _digest(self._text) or evaluation.preset != self._structure.preset
            or not evaluation_rule_current(evaluation, self._structure)
        ):
            return "stale"
        if review.evaluation_needs_refresh:
            return "insufficient"
        if set(evaluation_keys(self._structure)) != {item.section for item in evaluation.sections}:
            return "stale"
        for item in evaluation.sections:
            section = self._structure.section(item.section)
            if item.satisfied and (
                self._structure.structural_status(item.section) != "present" or section is None
                or not item.evidence or not substantive_evidence(section.text, item.evidence)
            ):
                return "stale"
        return "current"

    def view(self) -> OutlineView:
        """Return the authoritative snapshot, including during a pending evaluation or write."""
        with self._guard:
            self._check(self._revision, recovery_allowed=True)
            answers = tuple(OutlineAnswer(id_, text, id_ in self._applied) for id_, text in self._answers.items())
            review = self._review or OutlineReviewState()
            text, structure = self._text, self._structure
            if self._recovery is not None:
                text = self._recovery.draft_utf8.decode("utf-8")
                structure = inspect_outline(text)
                review = self._recovery.review or OutlineReviewState()
            evaluation = review.evaluation
            evaluation_state = "stale" if self._recovery is not None else self._evaluation_state()
            current = evaluation_state == "current" and self._recovery is None
            omitted = omitted_optional_scopes(review.todos, structure)
            status, counts = review_status(review.todos, structure, current=current, omitted=omitted)
            recommendation = None if self._recovery is not None else recommended_todo(review, structure)
            return OutlineView(
                self._revision, text, self._original, self._conversion_original, structure,
                self._preview, self._recovery is None and self._may_preview(), self._writer is not None,
                status in (OutlineWritingStatus.COMPLETE, OutlineWritingStatus.REQUIRED_MET),
                self._guidance, projected_assessments(review, structure, current=current), answers, None,
                self._preset_suggestion, self._switch[0] if self._switch else None,
                self._proposal[0] if self._proposal else None,
                _EVALUATION_MESSAGE if self._evaluating else (
                    _WRITE_MESSAGE if self._writer is not None else self._notice
                ),
                self._state_revision, _digest(text), status, evaluation_state,
                None if evaluation is None else evaluation.outline_sha256, counts,
                section_states(review, structure, current=current), review.todos,
                tuple((todo.id, todo_status(todo, structure, omitted=omitted)) for todo in review.todos),
                review.current_todo_id, recommendation, review.working_context,
                "conflict" if self._recovery is not None else (
                    "unavailable" if "recovery" in self._persistence_notices else "ready"
                ),
                None if self._recovery is None else self._recovery.draft_utf8.decode("utf-8"),
                not current and not self._evaluating and self._recovery is None and (
                    not self._structure.blank or self._structure.preset is not None
                ),
                tuple(self._persistence_notices.values()), review, self._restored_work, self._evaluating,
            )

    def _frame(self) -> OutlineCheckpointFrame:
        return OutlineCheckpointFrame(
            self._work_id, self._original.encode("utf-8"), self._text.encode("utf-8"),
            self._saved_source_sha256, self._revision, self._state_revision, self._workflow,
            self._preview, None if self._conversion_original is None else self._conversion_original.encode("utf-8"),
            self._review, tuple(self._declined.values()), self._history_group_id,
            tuple(replace(ref, applied=ref.answer_id in self._applied) for ref in self._history_refs),
        )

    def _checkpoint(self, frame: OutlineCheckpointFrame | None = None) -> None:
        if self._persistence is None:
            return
        if frame is None:
            with self._guard:
                if self._recovery is not None or self._closed:
                    return
                frame = self._frame()
        try:
            notice = self._persistence.checkpoint(frame)
        except (ValueError, OSError, RuntimeError):
            notice = OutlinePersistenceNotice("checkpoint", "unavailable", "Outline work could not be stored.", True)
        with self._guard:
            if frame.state_revision == self._state_revision:
                if notice is None:
                    self._persistence_notices.pop("checkpoint", None)
                    if frame.draft_sha256 == frame.saved_source_sha256 and frame.review not in (
                        None, OutlineReviewState(), OutlineReviewState(evaluation_needs_refresh=True),
                    ):
                        self._persistence_notices.pop("saved_review", None)
                else:
                    if notice.area == "saved_review":
                        self._persistence_notices.pop("checkpoint", None)
                    self._persistence_notices[notice.area] = notice

    def persistence_notices(self) -> tuple[OutlinePersistenceNotice, ...]:
        with self._guard:
            return tuple(self._persistence_notices.values())

    def _next_answer_id(self) -> str:
        identities = (*self._answers, *(ref.answer_id for ref in self._history_refs if ref.answer_id))
        previous = max((int(id_[1:]) for id_ in identities if id_.startswith("a") and id_[1:].isdigit()), default=0)
        return f"a{previous + 1}"

    async def guide(
        self, revision: int, answer: str | None = None, *, focus: str | None = None,
        state_revision: int | None = None, _reevaluate: bool = False,
    ) -> OutlineView:
        """Discuss one topic and evaluate an unchanged working draft."""
        with self._read(revision, state_revision=state_revision, evaluating=True):
            await self._guide(revision, answer, focus=focus, state_revision=state_revision, reevaluate=_reevaluate)
        return self.view()

    async def _guide(
        self, revision: int, answer: str | None = None, *, focus: str | None = None,
        state_revision: int | None = None, reevaluate: bool = False,
    ) -> None:
        """Run an evaluation under the caller's existing operation lease."""
        captured = None
        try:
            with self._guard:
                self._check(revision, state_revision=state_revision)
                if focus is not None and not is_current_scope(focus, self._structure):
                    raise OutlineError("Choose a known outline target.")
                if answer is not None:
                    _validate_turn_input(answer)
                if self._structure.blank and self._structure.preset is None and not self._answers and answer is None:
                    return
                review = self._review or OutlineReviewState()
                if focus is not None:
                    review = navigate_work(review, self._structure, focus, review.recommended_todo_id)
                self._review = replace(review, evaluation_needs_refresh=True)
                self._state_revision += 1
                answer_id = None if answer is None else self._next_answer_id()
                dialogue = list(self._dialogue)
                if answer_id is not None:
                    dialogue.append({"role": "author", "id": answer_id, "text": answer})
                units = source_units(self._text, sentences=False)
                captured = self._state_revision
                request = guide_request(
                    self._structure, self._text, tuple(dialogue[-_RECENT_DIALOGUE:]), focus,
                    tuple({"preset": preset, "evidence": item.evidence} for preset, item in self._declined.items()),
                    answer=answer, answer_id=answer_id, review=self._review, units=units, reevaluate=reevaluate,
                )
                if answer_id is not None:
                    self._answers[answer_id] = answer
                    self._dialogue = dialogue[-_RECENT_DIALOGUE:]
                    self._state_revision += 1
                self._notice = None
                captured = self._state_revision
            def admitted(record_id: str | None) -> None:
                nonlocal captured
                with self._guard:
                    self._check(revision, state_revision=captured)
                    if record_id is not None:
                        self._admit_history(record_id, answer_id)
                    captured = self._state_revision
                    frame = self._frame()
                self._checkpoint(frame)

            async with self._receive(request, admitted=admitted) as result:
                with self._guard:
                    self._check(revision, state_revision=captured)
                    self._record_guidance(result.response, focus, answer, units)
                    if result.record_id is not None:
                        self._history_refs = [
                            replace(ref, plot_accepted=True) if ref.record_id == result.record_id else ref
                            for ref in self._history_refs
                        ]
                    self._state_revision += 1
                    result.displayed = self._guidance
        except OutlineStale:
            raise
        except OutlineUnavailable as error:
            self._record_evaluation_failure(revision, captured, str(error))
            raise
        except ValueError as error:
            if captured is None:
                raise
            self._record_evaluation_failure(revision, captured, str(error))
            raise OutlineError(str(error)) from None
        finally:
            self._checkpoint()

    async def reevaluate(self, revision: int, state_revision: int) -> OutlineView:
        return await self.guide(revision, state_revision=state_revision, _reevaluate=True)

    async def start_todo(self, revision: int, state_revision: int, todo_id: str) -> OutlineView:
        with self._read(revision, state_revision=state_revision, evaluating=True):
            with self._guard:
                review = self._review or OutlineReviewState()
                todo = next((item for item in review.todos if item.id == todo_id), None)
                omitted = omitted_optional_scopes(review.todos, self._structure)
                if todo is None or todo_status(todo, self._structure, omitted=omitted) is not OutlineTodoStatus.OPEN:
                    raise OutlineError("Choose an open outline TODO.")
                self._review = replace(
                    review, current_todo_id=todo_id, recommended_todo_id=todo_id, current_section=todo.scope,
                )
                self._state_revision += 1
                selected_state = self._state_revision
                focus = todo.scope if self._structure.structured else None
            self._checkpoint()
            await self._guide(revision, focus=focus, state_revision=selected_state)
        return self.view()

    def decide_todo(
        self, revision: int, state_revision: int, todo_id: str, action: str, reason: str | None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if reason is not None:
                _validate_turn_input(reason)
            action = {"complete": "completed", "defer": "deferred", "exclude": "excluded"}.get(action, action)
            try:
                self._review = decide_todo(
                    self._review or OutlineReviewState(), todo_id, action, reason, structure=self._structure,
                )
            except ValueError as error:
                raise OutlineError(str(error)) from None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def decide_optional(self, revision: int, state_revision: int, scope: str, action: str) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            try:
                self._review = decide_optional_scope(
                    self._review or OutlineReviewState(), self._structure, scope, action,
                )
            except ValueError as error:
                raise OutlineError(str(error)) from None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def open_preview(
        self, revision: int, preset: OutlinePreset | None = None, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if not self._may_preview():
                raise OutlineError("Add a clue and receive guidance before opening the preview.")
            if preset is not None and type(preset) is not OutlinePreset:
                raise OutlineError("Choose a supported outline preset.")
            chosen = preset or self._structure.preset
            if chosen is None and self._preset_suggestion is not None:
                chosen = self._preset_suggestion.preset
            proposal = self._proposal
            if self._structure.blank and chosen is not None and chosen != self._structure.preset:
                scaffold = blank_outline_with_preset(self._text, chosen)
                if not self._structure.structured and (
                    proposal is None or proposal[0].kind in ("create_section", "create_group", "create_record", "set_field")
                ):
                    scaffold = upgrade_outline(scaffold)
                self._replace(scaffold, keep_guidance=True)
                if proposal is not None and proposal[0].preset == chosen:
                    edit, replacement = proposal
                    self._proposal = replace(edit, basis_revision=self._revision,
                                             basis_sha256=_digest(self._text)), replacement
            elif preset is not None and self._structure.preset is not None and preset != self._structure.preset:
                raise OutlineError("Use the outline conversion to change a written preset.")
            if not self._preview:
                self._preview = True
                self._state_revision += 1
        self._checkpoint()
        return self.view()

    def edit(self, revision: int, text: str, *, state_revision: int | None = None) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            self._replace(text)
        self._checkpoint()
        return self.view()

    def defer(
        self, revision: int, section: str, deferred: bool = True, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            if type(deferred) is not bool:
                raise OutlineError("Choose whether to defer the section.")
            try:
                self._replace(change_deferral(self._text, section, deferred))
            except ValueError as error:
                raise OutlineError(str(error)) from None
        self._checkpoint()
        return self.view()

    async def add_answers(
        self, revision: int, answer_ids: tuple[str, ...], *, state_revision: int | None = None,
    ) -> OutlineView:
        """Add exactly the selected author replies and no generated wording."""
        with self._write(revision, preview=True, state_revision=state_revision):
            with self._guard:
                if self._structure.preset is None or self._structure.problems:
                    raise OutlineError("Choose a valid outline structure in the preview before adding answers.")
                if (
                    type(answer_ids) is not tuple or not answer_ids
                    or any(type(id_) is not str or id_ not in self._answers for id_ in answer_ids)
                    or len(set(answer_ids)) != len(answer_ids)
                ):
                    raise OutlineError("Choose one or more distinct answers from this outline conversation.")
                answers = {id_: self._answers[id_] for id_ in answer_ids}
                text = self._text
                captured = self._state_revision
                request = placement_request(answers, text, self._structure.preset)
            try:
                async with self._receive(request) as result:
                    for id_, raw in answers.items():
                        placement = result.response["placements"][id_]
                        if self._structure.structured:
                            text = append_structured_answer(text, placement["section"], placement["detail"], raw)
                        else:
                            text = append_to_section(text, destination(placement), raw)
                    with self._guard:
                        self._check(revision, state_revision=captured)
                        self._replace(text)
                        self._applied.update(answer_ids)
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
        self._checkpoint()
        return self.view()

    async def propose_edit(
        self, revision: int, request: str, *, state_revision: int | None = None, focus: str | None = None,
    ) -> OutlineView:
        """Offer a revision to one exact range; keep the current working copy."""
        _validate_turn_input(request)
        with self._guard:
            self._check(revision, preview=True, state_revision=state_revision)
            structured = self._structure.structured
        if structured:
            return await self.guide(revision, request, focus=focus, state_revision=state_revision)
        with self._read(revision, preview=True, state_revision=state_revision):
            with self._guard:
                self._check(revision, preview=True, state_revision=state_revision)
                captured = self._state_revision
                units = source_units(self._text, sentences=False)
                proposal_request = edit_request(units, request)
                original = self._text
            try:
                async with self._receive(proposal_request) as result:
                    with self._guard:
                        self._check(revision, state_revision=captured)
                        self._record_edit(original, units, result.response)
                        self._state_revision += 1
                        result.displayed = self._guidance
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
            finally:
                self._checkpoint()
        return self.view()

    def _require_proposal(self, proposal_id: str) -> tuple[OutlineEdit, str]:
        if self._proposal is None or self._proposal[0].id != proposal_id:
            raise OutlineStale("This edit proposal no longer belongs to the current outline.")
        edit, replacement = self._proposal
        if edit.basis_revision != self._revision or edit.basis_sha256 != _digest(self._text):
            raise OutlineStale("Request a new proposal for the current outline.")
        return edit, replacement

    def preview_edit(self, revision: int, state_revision: int, proposal_id: str) -> str:
        with self._guard:
            self._check(revision, state_revision=state_revision)
            return self._require_proposal(proposal_id)[1]

    def reject_edit(self, revision: int, state_revision: int, proposal_id: str) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            self._require_proposal(proposal_id)
            self._proposal = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def apply_edit(
        self, revision: int, proposal_id: str, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            edit, replacement = self._require_proposal(proposal_id)
            if edit.preset is not None and self._structure.preset != edit.preset:
                raise OutlineError("Choose the proposal's outline preset before applying it.")
            if edit.kind == "upgrade_structure":
                self._conversion_original = self._text
            self._replace(replacement)
            self._proposal = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    async def transform(
        self, revision: int, preset: OutlinePreset, proposal_id: str | None = None, *,
        state_revision: int | None = None,
    ) -> OutlineView:
        if type(preset) is not OutlinePreset:
            raise OutlineError("Choose a supported outline preset.")
        with self._write(revision, state_revision=state_revision):
            with self._guard:
                if proposal_id is not None and (
                    self._switch is None or self._switch[0].id != proposal_id or self._switch[0].preset != preset
                ):
                    raise OutlineStale("This preset proposal no longer belongs to the current outline.")
                original = self._text
                source = conversion_source(original, preset)
                request = transform_request(source.units, preset, source.previous,
                                            structured=source.structured) if source.units else None
                captured = self._state_revision
            try:
                async with (self._receive(request) if request is not None else nullcontext(None)) as result:
                    plan = {} if result is None else conversion_plan(source.units, result.response["units"])
                    converted = assemble_conversion(source, preset, plan)
                    if self._structure.structured:
                        converted = upgrade_outline(converted)
                    with self._guard:
                        self._check(revision, state_revision=captured)
                        self._replace(converted)
                        self._preview = True
                        self._conversion_original = original
                        self._state_revision += 1
                        converted_revision = self._revision
            except OutlineUnavailable as error:
                self._record_unavailable(revision, error)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
            self._checkpoint()
            # Keep the conversion lease through the follow-up evaluation so an
            # author edit cannot interleave between the two phases.
            with self._guard:
                self._evaluating = True
            try:
                await self._guide(converted_revision)
            except OutlineError:
                pass
        return self.view()

    def decline_transform(
        self, revision: int, proposal_id: str, *, state_revision: int | None = None,
    ) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision)
            if self._switch is None or self._switch[0].id != proposal_id:
                raise OutlineStale("This preset proposal no longer belongs to the current outline.")
            suggestion, evidence = self._switch
            self._declined[suggestion.preset] = OutlineDeclinedPreset(
                suggestion.preset, evidence, self._text, len(self._answers),
            )
            self._switch = None
            self._state_revision += 1
        self._checkpoint()
        return self.view()

    def resolve_recovery(
        self, revision: int, state_revision: int, choice: str, current_buffer: str,
    ) -> OutlineView | None:
        with self._guard:
            self._check(revision, state_revision=state_revision, writable=True, recovery_allowed=True)
            if self._recovery is None:
                raise OutlineError("There is no pending outline recovery choice.")
            if current_buffer != self._original:
                raise OutlineStale("The editor changed during recovery. Reopen outline help.")
            if choice == "cancel":
                self._closed = True
                return None
            if choice == "resume":
                self._restore_frame(self._recovery, current_buffer)
            elif choice == "current":
                self._review = (None if self._saved_review is None else
                                refresh_optional_omissions(self._saved_review, self._structure))
                self._recovery = None
                self._restored_work = False
                self._restored_history = ()
                self._state_revision += 1
                self._revision += 1
            else:
                raise OutlineError("Choose the recovered draft, current original, or cancel.")
        self._checkpoint()
        return self.view()

    def retry_checkpoint(self, revision: int, state_revision: int) -> OutlineView:
        with self._guard:
            self._check(revision, state_revision=state_revision)
        self._checkpoint()
        return self.view()

    def apply_to_editor(
        self, revision: int, current_buffer: str, *, state_revision: int | None = None,
    ) -> str:
        with self._guard:
            self._check(revision, writable=True, preview=True, state_revision=state_revision)
            if current_buffer != self._original:
                raise OutlineStale("The editor changed since this preview opened. The draft was kept.")
            replacement = self._text
            self._workflow = "handed_off"
            self._state_revision += 1
            frame = self._frame()
            self._closed = True
        self._checkpoint(frame)
        return replacement

    def discard(self, revision: int, *, state_revision: int | None = None) -> None:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision, recovery_allowed=True)
            self._writer = object()
            self._state_revision += 1
            state = self._state_revision
        try:
            notice = None if self._persistence is None else self._persistence.discard(
                work_id=self._work_id, state_revision=state,
            )
        except (ValueError, OSError, RuntimeError):
            notice = OutlinePersistenceNotice("checkpoint", "discard_failed",
                                               "The outline work could not be discarded.", True)
        except BaseException:
            with self._guard:
                self._writer = None
            raise
        with self._guard:
            self._writer = None
            if notice is not None:
                self._persistence_notices[notice.area] = notice
                raise OutlineError(notice.message)
            self._closed = True

    def leave(self, revision: int, state_revision: int) -> None:
        with self._guard:
            self._check(revision, writable=True, state_revision=state_revision, recovery_allowed=True)
            frame = None if self._recovery is not None else self._frame()
            self._closed = True
        if frame is not None:
            self._checkpoint(frame)

    def take_history_warnings(self) -> tuple[HistoryWarning, ...]:
        return () if self._take_history_warnings is None else self._take_history_warnings()

    def close(self) -> None:
        """Retire asynchronous work while retaining the last recoverable draft."""
        with self._guard:
            if self._closed:
                return
            frame = None if self._recovery is not None else self._frame()
            self._closed = True
        if frame is not None:
            self._checkpoint(frame)

    def _replace(self, text: str, *, keep_guidance: bool = False) -> None:
        _validate_text(text)
        if text == self._text:
            return
        structure = inspect_outline(text)
        self._text, self._structure = text, structure
        self._revision += 1
        self._state_revision += 1
        if self._review is not None:
            self._review = replace(
                refresh_optional_omissions(self._review, structure), evaluation_needs_refresh=True,
            )
        self._switch = self._proposal = None
        self._notice = None
        if not keep_guidance:
            self._guidance = None
            self._preset_suggestion = None

    def _check(
        self, revision: int, *, writable: bool = False, preview: bool = False,
        state_revision: int | None = None, recovery_allowed: bool = False,
    ) -> None:
        if (
            self._closed or type(revision) is not int or revision != self._revision
            or (state_revision is not None and (
                type(state_revision) is not int or state_revision != self._state_revision
            ))
        ):
            raise OutlineStale("The current outline has changed. Reopen the current draft.")
        if not recovery_allowed and self._recovery is not None:
            raise OutlineError("Choose the recovered draft or current original before continuing.")
        if writable and self._evaluating:
            raise OutlineBusy(_EVALUATION_MESSAGE)
        if writable and self._writer is not None:
            raise OutlineBusy(_WRITE_MESSAGE)
        if preview and not self._preview:
            raise OutlineError("Open the outline preview first.")

    def _may_preview(self) -> bool:
        return self._preview or self._structure.preset is not None or not self._structure.blank or (
            self._guidance is not None and (bool(self._answers) or self._structure.preset is not None)
        )

    @contextmanager
    def _read(
        self, revision: int, *, preview: bool = False, state_revision: int | None = None,
        evaluating: bool = False,
    ) -> Iterator[None]:
        with self._guard:
            self._check(revision, writable=True, preview=preview, state_revision=state_revision)
            if self._reader is not None:
                raise OutlineBusy("Plot is already preparing guidance.")
            self._reader = object()
            self._evaluating = evaluating
        try:
            yield
        finally:
            with self._guard:
                self._reader = None
                self._evaluating = False

    @contextmanager
    def _write(
        self, revision: int, *, preview: bool = False, state_revision: int | None = None,
    ) -> Iterator[None]:
        with self._guard:
            self._check(revision, writable=True, preview=preview, state_revision=state_revision)
            if self._reader is not None:
                raise OutlineBusy("Wait for the current Plot request before starting another.")
            self._writer = object()
        try:
            yield
        finally:
            with self._guard:
                self._writer = None
                self._evaluating = False

    def _admit_history(self, record_id: str, answer_id: str | None) -> None:
        if len(self._history_refs) >= MAX_OUTLINE_HISTORY_REFS:
            self._persistence_notices["recovery"] = OutlinePersistenceNotice(
                "recovery", "history_limit", "The outline History reference limit was reached.", False,
            )
            return
        self._history_refs.append(OutlineHistoryRef(record_id, answer_id, False, False))
        self._state_revision += 1

    @asynccontextmanager
    async def _receive(
        self, request: OutlineRequest, *, admitted: Callable[[str | None], None] | None = None,
    ) -> AsyncIterator[_OutlineResult]:
        context = self._record_call(request) if self._record_call is not None else nullcontext(None)
        try:
            with context as recording:
                record_id = getattr(recording, "record_id", None)
                if admitted is not None:
                    admitted(record_id)
                try:
                    if recording is None:
                        response = await self._provider(request)
                    else:
                        response = await self._provider(request, observer=recording.observe)
                except AdvisoryResponseTimeout:
                    raise
                except (OSError, RuntimeError, ValueError) as error:
                    if isinstance(error, OutlineUnavailable):
                        raise
                    raise OutlineUnavailable("Plot could not complete the request. You can continue editing.") from None
                validate_response(request, response)
                require_current = getattr(recording, "require_current", None)
                if callable(require_current):
                    require_current()
                result = _OutlineResult(response, record_id=record_id)
                yield result
                if recording is not None:
                    recording.finish("completed", response=result.history_response())
        except AdvisoryResponseTimeout as error:
            raise OutlineUnavailable(str(error)) from error

    def _record_evaluation_failure(self, revision: int, state: int | None, message: str) -> None:
        with self._guard:
            if not self._closed and revision == self._revision and state is not None:
                # Admission already made the evaluation pending. A later
                # author decision must not be overwritten by this failure.
                self._notice = message

    def _record_rejection(self, revision: int, error: ValueError) -> NoReturn:
        with self._guard:
            if not self._closed and revision == self._revision:
                self._notice = str(error)
        raise OutlineError(str(error)) from None

    def _record_unavailable(self, revision: int, error: OutlineUnavailable) -> None:
        with self._guard:
            if not self._closed and revision == self._revision:
                self._notice = (
                    str(error) if isinstance(error.__cause__, AdvisoryResponseTimeout)
                    else "Plot could not complete the request. You can continue editing."
                )

    def _record_edit(self, original: str, units: tuple[SourceUnit, ...], reply: dict[str, object]) -> None:
        edit = reply["edit"]
        proposal = None
        if edit is not None:
            unit = next(value for value in units if value.id == edit["source_id"])
            replacement = edit["replacement"]
            amended = edited_source(original, unit, replacement)
            _validate_text(amended)
            proposal = (
                OutlineEdit(uuid4().hex, reply["message"], unit.text, replacement, unit.section,
                            "replace", _digest(original), self._revision), amended,
            )
        self._proposal = proposal
        self._guidance = OutlineGuidance(reply["message"], None)

    def _guide_proposal(self, reply: dict[str, object], units: tuple[SourceUnit, ...]) -> tuple[OutlineEdit, str] | None:
        suggestion = reply["suggested_preset"]
        item = reply["proposal"]
        if self._structure.preset is None and suggestion is not None:
            item = suggestion["proposal"]
        if item is None:
            return None
        action = item["operation"]
        preset = None
        basis = self._text
        if self._structure.preset is None:
            if not self._structure.blank or suggestion is None:
                raise OutlineError("A new outline proposal requires its suggested preset.")
            preset = OutlinePreset(suggestion["preset"])
            basis = blank_outline_with_preset(basis, preset)
        if action in ("create_section", "create_group", "create_record", "set_field", "upgrade_structure"):
            change = structured_edit(basis, item)
            section, original, replacement, result = change.scope, change.original, change.replacement, change.text
        else:
            replacement = item["replacement"]
            original = ""
            if action == "append":
                section = item["section"]
                result = append_to_section(basis, suggested_destination(section, item["detail"]), replacement)
            else:
                unit = next(value for value in units if value.id == item["source_id"])
                section = unit.section
                original = unit.text
                result = edited_source(self._text, unit, replacement)
        _validate_text(result)
        if result == self._text:
            return None
        return (
            OutlineEdit(uuid4().hex, item["reason"], original, replacement, section,
                        action, _digest(self._text), self._revision, preset), result,
        )

    def _record_guidance(
        self, reply: dict[str, object], focus: str | None, answer: str | None,
        units: tuple[SourceUnit, ...],
    ) -> None:
        requested_focus = focus
        previous = self._review or OutlineReviewState()
        review = update_review(
            previous, self._structure, self._text, reply, answer,
            requested_focus=requested_focus,
        )
        focus = review.current_section or reply["focus"]
        if self._structure.structured:
            destination_ = Destination(focus) if focus is not None and focus != "overall" and is_current_scope(
                focus, self._structure,
            ) else None
        else:
            destination_ = (
                suggested_destination(focus, reply["detail"] if reply["focus"] == focus else None)
                if focus in ALL_SECTION_TITLES else None
            )
        proposal = self._guide_proposal(reply, units)
        if (
            requested_focus is not None and proposal is not None
            and (self._structure.structured or proposal[0].kind in (
                "create_section", "create_group", "create_record", "set_field", "upgrade_structure",
            ))
            and not within_scope(proposal[0].section or "overall", requested_focus)
        ):
            raise OutlineError("The writing proposal is outside the selected outline target.")
        if (reply["focus"] is not None and self._structure.is_deferred(reply["focus"])
                and requested_focus != reply["focus"] and review.current_section != reply["focus"]):
            destination_ = None
            message, question = "That section is deferred. Continue with another part of the outline.", None
            proposal = None
        else:
            message, question = reply["message"], reply["question"]
        omitted = omitted_optional_scopes(review.todos, self._structure)
        proposal_omitted = False
        if proposal is not None and omitted:
            proposal_omitted = scope_is_omitted(proposal[0].section or "overall", omitted)
            if not proposal_omitted and self._structure.structured:
                current = field_inventory(self._structure)
                proposed = field_inventory(inspect_outline(proposal[1]))
                # Group and section proposals can write children whose field
                # identities differ from the proposal's parent scope.
                proposal_omitted = any(
                    current.get(key) != value and scope_is_omitted(key, omitted)
                    for key, value in proposed.items()
                )
        focus_omitted = reply["focus"] is not None and scope_is_omitted(reply["focus"], omitted)
        if proposal_omitted or focus_omitted:
            proposal, destination_, question = None, None, None
            message = "This optional target is intentionally omitted. Reopen its writing decision before developing it."
        known = {todo.id for todo in previous.todos}
        discovered = tuple(todo for todo in review.todos if todo.id not in known
                           and scope_excess_current(todo, self._structure))
        if discovered:
            labels = tuple(dict.fromkeys(self._structure.target(todo.scope).label for todo in discovered))
            message += "\n\nScope-excess confirmation required. Review the exact excerpts and writing guidance in Items and TODOs: " + ", ".join(labels)
        suggested = reply["suggested_preset"]
        suggestion = None if suggested is None else OutlinePresetSuggestion(
            OutlinePreset(suggested["preset"]), suggested["reason"],
        )
        switch = self._switch_from(reply["switch"], answer)
        self._review = review
        self._proposal = proposal
        self._guidance = OutlineGuidance(message, question, destination_)
        self._dialogue.append({"role": "plot", "text": message + ("\n" + question if question else "")})
        self._dialogue = self._dialogue[-_RECENT_DIALOGUE:]
        self._preset_suggestion = suggestion
        self._switch = switch
        if reply["evaluation"]["coverage"] == "insufficient":
            self._notice = reply["evaluation"]["reason"]

    def _switch_from(
        self, proposal: dict[str, object] | None, answer: str | None,
    ) -> tuple[OutlinePresetSuggestion, str] | None:
        if proposal is None or not all(
            proposal[key] is True for key in ("purpose_changed", "current_unsuitable", "alternative_better")
        ):
            return None
        preset, evidence = OutlinePreset(proposal["preset"]), proposal["evidence"]
        if not evidence.strip() or (evidence not in self._text and evidence not in (answer or "")):
            return None
        identity = " ".join(evidence.split()).casefold()
        declined = self._declined.get(preset)
        if declined is not None and (
            declined.evidence in identity or identity in declined.evidence or evidence in declined.text
            or any(evidence in line for line in tuple(self._answers.values())[:declined.answer_count])
        ):
            return None
        return OutlinePresetSuggestion(preset, proposal["reason"], uuid4().hex), identity


def _digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _validate_text(text: str) -> None:
    if type(text) is not str or "\0" in text or len(text.encode("utf-8")) > MAX_VIEWER_UTF8_BYTES:
        raise OutlineError("The outline text exceeds the supported editing limits.")


def _validate_turn_input(text: str) -> None:
    if type(text) is not str or not text.strip() or "\0" in text or len(text.encode("utf-8")) > _MAX_TURN_INPUT:
        raise OutlineError("Enter an outline reply within the supported length.")
