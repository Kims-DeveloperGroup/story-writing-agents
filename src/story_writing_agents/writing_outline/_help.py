"""Scope-bound overall outline help and its temporary edition."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass, field
from threading import RLock
from typing import TYPE_CHECKING, NoReturn, Protocol
from uuid import uuid4

from ..writing_artifacts import MAX_VIEWER_UTF8_BYTES

if TYPE_CHECKING:
    from ..writing_history import HistoryWarning
from ._assembly import (
    SourceUnit,
    assemble_conversion,
    conversion_source,
    edited_source,
    source_units,
)
from ._document import (
    REQUIRED_SECTIONS,
    SECTION_TITLES,
    Destination,
    OutlinePreset,
    OutlineStructure,
    append_to_section,
    blank_outline_with_preset,
    change_deferral,
    inspect_outline,
    suggested_destination,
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


@dataclass(frozen=True, slots=True)
class OutlineAssessment:
    section: str
    satisfied: bool
    reason: str = field(repr=False)
    evidence: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class _DeclinedPreset:
    evidence: str
    text: str = field(repr=False)
    answer_count: int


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

    @property
    def preset(self) -> OutlinePreset | None:
        return self.structure.preset


_WRITE_MESSAGE = "Plot is updating the outline. You can continue editing when it finishes."
_FIRST_MESSAGE = "Write a line about your idea to get started."
_MAX_TURN_INPUT = 32_768
_RECENT_DIALOGUE = 24


class _OutlineRecording(Protocol):
    def observe(self, kind: str, content: dict[str, object]) -> None: ...

    def finish(self, status: str, *, response: dict[str, object] | None = None) -> None: ...


@dataclass(slots=True)
class _OutlineResult:
    response: dict[str, object] = field(repr=False)
    displayed: OutlineGuidance | None = field(default=None, repr=False)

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
    """One writer-owned draft. Plot can propose changes; the writer applies them."""

    def __init__(
        self, buffer: str, provider: OutlineProvider, *,
        record_call: Callable[[OutlineRequest], AbstractContextManager[_OutlineRecording]] | None = None,
        take_history_warnings: Callable[[], tuple[HistoryWarning, ...]] | None = None,
    ) -> None:
        _validate_text(buffer)
        self._original = self._text = buffer
        self._provider = provider
        self._record_call = record_call
        self._take_history_warnings = take_history_warnings
        self._structure = inspect_outline(buffer)
        self._conversion_original: str | None = None
        self._revision = 0
        self._preview = False
        self._closed = False
        self._guard = RLock()
        self._writer: object | None = None
        self._reader: tuple[int, object] | None = None
        self._answers: dict[str, str] = {}
        self._applied: set[str] = set()
        self._dialogue: list[dict[str, str]] = []
        self._guidance: OutlineGuidance | None = None
        self._assessment: tuple[OutlineAssessment, ...] = ()
        self._preset_suggestion: OutlinePresetSuggestion | None = None
        self._switch: tuple[OutlinePresetSuggestion, str] | None = None
        self._declined: dict[OutlinePreset, _DeclinedPreset] = {}
        self._proposal: tuple[OutlineEdit, str] | None = None
        self._notice: str | None = _FIRST_MESSAGE if self._structure.blank else None

    @property
    def closed(self) -> bool:
        with self._guard:
            return self._closed

    def view(self) -> OutlineView:
        """Return a current snapshot, including during a pending automatic write."""
        with self._guard:
            self._check(self._revision)
            applied = self._applied
            answers = tuple(OutlineAnswer(id_, text, id_ in applied) for id_, text in self._answers.items())
            default = next((answer.id for answer in reversed(answers) if not answer.applied), None)
            return OutlineView(
                self._revision, self._text, self._original, self._conversion_original, self._structure,
                self._preview, self._may_preview(), self._writer is not None, self._complete(),
                self._guidance, self._assessment, answers, default, self._preset_suggestion,
                self._switch[0] if self._switch else None, self._proposal[0] if self._proposal else None,
                _WRITE_MESSAGE if self._writer is not None else self._notice,
            )

    async def guide(
        self, revision: int, answer: str | None = None, *, focus: str | None = None,
    ) -> OutlineView:
        """Discuss one topic and assess the current draft without holding a write lease."""
        with self._read(revision):
            with self._guard:
                self._check(revision)
                if focus is not None and focus not in SECTION_TITLES:
                    raise OutlineError("Choose a known outline section.")
                if answer is not None:
                    _validate_turn_input(answer)
                    answer_id = f"a{len(self._answers) + 1}"
                    self._answers[answer_id] = answer
                    self._dialogue.append({"role": "author", "id": answer_id, "text": answer})
                if self._structure.blank and not self._answers:
                    return self.view()
                self._assessment = ()
                self._switch = None
                self._notice = None
                request = guide_request(
                    self._structure, self._text, tuple(self._dialogue[-_RECENT_DIALOGUE:]), focus,
                    tuple({"preset": preset, "evidence": item.evidence} for preset, item in self._declined.items()),
                    answer=answer,
                )
            try:
                async with self._receive(request) as result:
                    with self._guard:
                        self._check(revision)
                        self._record_guidance(result.response, focus, answer)
                        view = self.view()
                        result.displayed = view.guidance
                        return view
            except OutlineUnavailable:
                self._record_unavailable(revision)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)

    def open_preview(self, revision: int, preset: OutlinePreset | None = None) -> OutlineView:
        """Open the whole working copy and optionally name a preset for a new outline."""
        with self._guard:
            self._check(revision, writable=True)
            if not self._may_preview():
                raise OutlineError("Add a clue and receive a question before opening the preview.")
            if preset is not None and type(preset) is not OutlinePreset:
                raise OutlineError("Choose a supported outline preset.")
            chosen = preset or self._structure.preset
            if chosen is None and self._preset_suggestion is not None:
                chosen = self._preset_suggestion.preset
            if self._structure.blank and chosen is not None and chosen != self._structure.preset:
                self._replace(blank_outline_with_preset(self._text, chosen), keep_guidance=True)
            elif preset is not None and self._structure.preset is not None and preset != self._structure.preset:
                raise OutlineError("Use the outline conversion to change a written preset.")
            self._preview = True
            return self.view()

    def edit(self, revision: int, text: str) -> OutlineView:
        """Replace the work-in-progress buffer through a direct author edit."""
        with self._guard:
            self._check(revision, writable=True, preview=True)
            self._replace(text)
            return self.view()

    def defer(self, revision: int, section: str, deferred: bool = True) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True)
            if type(deferred) is not bool:
                raise OutlineError("Choose whether to defer the section.")
            try:
                self._replace(change_deferral(self._text, section, deferred))
            except ValueError as error:
                raise OutlineError(str(error)) from None
            return self.view()

    async def add_answers(self, revision: int, answer_ids: tuple[str, ...]) -> OutlineView:
        """Add exactly the selected author replies and no generated wording."""
        with self._write(revision, preview=True):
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
                request = placement_request(answers, text, self._structure.preset)
            try:
                async with self._receive(request) as result:
                    for id_, raw in answers.items():
                        text = append_to_section(text, destination(result.response["placements"][id_]), raw)
                    with self._guard:
                        self._check(revision)
                        self._replace(text)
                        self._applied.update(answer_ids)
            except OutlineUnavailable:
                self._record_unavailable(revision)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
        return self.view()

    async def propose_edit(self, revision: int, request: str) -> OutlineView:
        """Offer a revision to one exact range; keep the current working copy."""
        _validate_turn_input(request)
        with self._read(revision, preview=True):
            with self._guard:
                self._check(revision, preview=True)
                units = source_units(self._text, sentences=False)
                proposal_request = edit_request(units, request)
                original = self._text
            try:
                async with self._receive(proposal_request) as result:
                    with self._guard:
                        self._check(revision)
                        self._record_edit(original, units, result.response)
                        view = self.view()
                        result.displayed = view.guidance
                        return view
            except OutlineUnavailable:
                self._record_unavailable(revision)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)

    def apply_edit(self, revision: int, proposal_id: str) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True, preview=True)
            if self._proposal is None or self._proposal[0].id != proposal_id:
                raise OutlineStale("This edit proposal no longer belongs to the current outline.")
            self._replace(self._proposal[1])
            self._proposal = None
            return self.view()

    async def transform(
        self, revision: int, preset: OutlinePreset, proposal_id: str | None = None,
    ) -> OutlineView:
        """Convert the current text after the writer chooses the destination preset."""
        if type(preset) is not OutlinePreset:
            raise OutlineError("Choose a supported outline preset.")
        with self._write(revision):
            with self._guard:
                if proposal_id is not None and (
                    self._switch is None or self._switch[0].id != proposal_id or self._switch[0].preset != preset
                ):
                    raise OutlineStale("This preset proposal no longer belongs to the current outline.")
                original = self._text
                source = conversion_source(original, preset)
                request = transform_request(source.units, preset, source.previous) if source.units else None
            try:
                async with (self._receive(request) if request is not None else nullcontext(None)) as result:
                    plan = {} if result is None else conversion_plan(source.units, result.response["units"])
                    converted = assemble_conversion(source, preset, plan)
                    with self._guard:
                        self._check(revision)
                        self._replace(converted)
                        self._preview = True
                        self._conversion_original = original
                        converted_revision = self._revision
            except OutlineUnavailable:
                self._record_unavailable(revision)
                raise
            except OutlineStale:
                raise
            except ValueError as error:
                self._record_rejection(revision, error)
        try:
            return await self.guide(converted_revision)
        except OutlineError:
            # The writer can retry the assessment on the converted working copy.
            return self.view()

    def decline_transform(self, revision: int, proposal_id: str) -> OutlineView:
        with self._guard:
            self._check(revision, writable=True)
            if self._switch is None or self._switch[0].id != proposal_id:
                raise OutlineStale("This preset proposal no longer belongs to the current outline.")
            suggestion, evidence = self._switch
            self._declined[suggestion.preset] = _DeclinedPreset(evidence, self._text, len(self._answers))
            self._switch = None
            return self.view()

    def apply_to_editor(self, revision: int, current_buffer: str) -> str:
        """Return one replacement for an unchanged editor buffer and retire this preview."""
        with self._guard:
            self._check(revision, writable=True, preview=True)
            if current_buffer != self._original:
                raise OutlineStale("The editor changed since this preview opened. The draft was kept.")
            replacement = self._text
            self.close()
            return replacement

    def discard(self, revision: int) -> None:
        with self._guard:
            self._check(revision, writable=True)
            self.close()

    def take_history_warnings(self) -> tuple[HistoryWarning, ...]:
        """Consume warnings from this help group, including completed cancellation cleanup."""
        return () if self._take_history_warnings is None else self._take_history_warnings()

    def close(self) -> None:
        """Retire the workflow while its attached writing session closes."""
        with self._guard:
            self._closed = True

    def _replace(self, text: str, *, keep_guidance: bool = False) -> None:
        _validate_text(text)
        if text == self._text:
            return
        structure = inspect_outline(text)
        self._text, self._structure = text, structure
        self._revision += 1
        self._assessment = ()
        self._switch = self._proposal = None
        self._notice = None
        if not keep_guidance:
            self._guidance = None
            self._preset_suggestion = None

    def _check(self, revision: int, *, writable: bool = False, preview: bool = False) -> None:
        if self._closed or type(revision) is not int or revision != self._revision:
            raise OutlineStale("The current outline has changed. Reopen the current draft.")
        if writable and self._writer is not None:
            raise OutlineBusy(_WRITE_MESSAGE)
        if preview and not self._preview:
            raise OutlineError("Open the outline preview first.")

    def _may_preview(self) -> bool:
        return self._preview or not self._structure.blank or (
            bool(self._answers) and self._guidance is not None and self._guidance.question is not None
        )

    def _complete(self) -> bool:
        return (
            self._structure.preset is not None
            and not self._structure.problems
            and len(self._assessment) == len(REQUIRED_SECTIONS[self._structure.preset])
            and all(item.satisfied for item in self._assessment)
        )

    @contextmanager
    def _read(self, revision: int, *, preview: bool = False) -> Iterator[None]:
        with self._guard:
            self._check(revision, preview=preview)
            if self._reader is not None and self._reader[0] == revision:
                raise OutlineBusy("Plot is already preparing guidance.")
            identity = self._reader = (revision, object())
        try:
            yield
        finally:
            with self._guard:
                if self._reader is identity:
                    self._reader = None

    @contextmanager
    def _write(self, revision: int, *, preview: bool = False) -> Iterator[None]:
        with self._guard:
            self._check(revision, writable=True, preview=preview)
            self._writer = object()
        try:
            yield
        finally:
            with self._guard:
                self._writer = None

    @asynccontextmanager
    async def _receive(self, request: OutlineRequest) -> AsyncIterator[_OutlineResult]:
        context = self._record_call(request) if self._record_call is not None else nullcontext(None)
        with context as recording:
            try:
                if recording is None:
                    response = await self._provider(request)
                else:
                    response = await self._provider(request, observer=recording.observe)
            except (OSError, RuntimeError, ValueError) as error:
                if isinstance(error, OutlineUnavailable):
                    raise
                raise OutlineUnavailable("Plot could not complete the request. You can continue editing.") from None
            validate_response(request, response)
            result = _OutlineResult(response)
            yield result
            if recording is not None:
                recording.finish("completed", response=result.history_response())

    def _record_rejection(self, revision: int, error: ValueError) -> NoReturn:
        with self._guard:
            if not self._closed and revision == self._revision:
                self._notice = str(error)
        raise OutlineError(str(error)) from None

    def _record_unavailable(self, revision: int) -> None:
        with self._guard:
            if not self._closed and revision == self._revision:
                self._notice = "Plot could not complete the request. You can continue editing."

    def _record_edit(self, original: str, units: tuple[SourceUnit, ...], reply: dict[str, object]) -> None:
        self._proposal = None
        self._guidance = OutlineGuidance(reply["message"], None)
        edit = reply["edit"]
        if edit is not None:
            unit = next(value for value in units if value.id == edit["source_id"])
            replacement = edit["replacement"]
            self._proposal = (
                OutlineEdit(uuid4().hex, reply["message"], unit.text, replacement),
                edited_source(original, unit, replacement),
            )

    def _record_guidance(self, reply: dict[str, object], focus: str | None, answer: str | None) -> None:
        requested_focus = focus
        focus = reply["focus"] if focus is None else focus
        destination_ = (
            suggested_destination(focus, reply["detail"] if reply["focus"] == focus else None)
            if focus is not None else None
        )
        if focus in self._structure.deferred and requested_focus is None:
            destination_ = None
            message, question = "That section is deferred. Continue with another part of the outline.", None
        else:
            message, question = reply["message"], reply["question"]
        self._guidance = OutlineGuidance(message, question, destination_)
        self._dialogue.append({"role": "plot", "text": message + ("\n" + question if question else "")})
        self._assessment = tuple(self._assess(key, judgment) for key, judgment in reply["assessment"].items())
        suggested = reply["suggested_preset"]
        self._preset_suggestion = (
            None if suggested is None else OutlinePresetSuggestion(OutlinePreset(suggested["preset"]), suggested["reason"])
        )
        self._switch = self._switch_from(reply["switch"], answer)

    def _assess(self, key: str, judgment: dict[str, object]) -> OutlineAssessment:
        section = self._structure.section(key)
        evidence = judgment["evidence"]
        satisfied = (
            self._structure.structural_status(key) == "present"
            and judgment["satisfied"] is True and bool(evidence and evidence.strip())
            and section is not None and evidence in section.text
        )
        return OutlineAssessment(key, satisfied, judgment["reason"], evidence if satisfied else None)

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


def _validate_text(text: str) -> None:
    if type(text) is not str or "\0" in text or len(text.encode("utf-8")) > MAX_VIEWER_UTF8_BYTES:
        raise OutlineError("The outline text exceeds the supported editing limits.")


def _validate_turn_input(text: str) -> None:
    if type(text) is not str or not text.strip() or "\0" in text or len(text.encode("utf-8")) > _MAX_TURN_INPUT:
        raise OutlineError("Enter an outline reply within the supported length.")
