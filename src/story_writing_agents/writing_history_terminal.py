"""Browse retained session history through the existing read-only Terminal controls."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Protocol, runtime_checkable

from .errors import StoryWritingAgentsError
from .writing_editor_view import WritingEditorView
from .writing_commands import AuthoringTarget
from .writing_history import HistoryDetail, HistoryPage
from .writing_history_presentation import ACTIVITY_LABELS, AGENT_LABELS, detail_payload, event_payload, page_payload

_ACTIVITIES = tuple(ACTIVITY_LABELS.items())
_READ_ERRORS = (StoryWritingAgentsError, OSError, ValueError, RuntimeError)


@runtime_checkable
class HistoryQuery(Protocol):
    def list_history(
        self, *, conversation_id: str | None = None, agent_id: str | None = None,
        activity: str | None = None, limit: int = 50, before: str | None = None,
    ) -> HistoryPage: ...

    def read_history(self, record_id: str) -> HistoryDetail: ...


class HistoryBrowser:
    """Retain the current History filters, page and selected activity across Back."""

    def __init__(self, host: HistoryQuery) -> None:
        self._host = host
        self._group: str | None = None
        self._group_label = "All conversations"
        self._agent: str | None = None
        self._activity: str | None = None
        self._before: str | None = None
        self._previous: list[str | None] = []
        self._selected: str | None = None

    def _load(self) -> dict[str, object]:
        return page_payload(self._host.list_history(
            conversation_id=self._group, agent_id=self._agent, activity=self._activity,
            before=self._before,
        ))

    def open(self, view: WritingEditorView, *, current_advice: Callable[[], None] | None = None) -> None:
        while True:
            try:
                page = self._load()
            except _READ_ERRORS:
                options = [("retry", "Retry")]
                if current_advice is not None:
                    options.append(("current", "Current advice"))
                choice = view.choose("History unavailable", options, note="The history could not be safely read.")
                if choice == "current":
                    current_advice()
                    continue
                if choice == "retry":
                    self._reset_page()
                    continue
                return
            while True:
                entries = page["entries"]
                rows = [("filters", "Filters")]
                if current_advice is not None:
                    rows.append(("current", "Current advice"))
                secondary = {}
                compact_labels = {}
                for entry in entries:
                    identity = entry["record_id"]
                    rows.append((identity, entry["display_title"]))
                    secondary[identity] = _row_metadata(entry)
                    compact_labels[identity] = _compact_label(entry)
                if self._previous:
                    rows.append(("newer", "Newer records"))
                if page["next_cursor"] is not None:
                    rows.append(("older", "Older records"))
                if page["read_issues"]:
                    rows.append(("issues", "Read issues"))
                note = self._list_note(page)
                choice = view.choose("History", rows, highlighted=self._selected, note=note,
                                     secondary=secondary, compact_labels=compact_labels)
                if choice is None:
                    return
                if choice == "filters":
                    if self._filters(view):
                        self._reset_page()
                        break
                elif choice == "newer":
                    self._before = self._previous.pop()
                    self._selected = None
                    break
                elif choice == "older":
                    self._previous.append(self._before)
                    self._before = page["next_cursor"]
                    self._selected = None
                    break
                elif choice == "issues":
                    view.page("Read issues", _issues_text(page["read_issues"]))
                elif choice == "current" and current_advice is not None:
                    current_advice()
                else:
                    self._selected = choice
                    self._transcript(view, choice)

    def _list_note(self, page: dict[str, object]) -> str:
        count = sum(choice is not None for choice in (self._group, self._agent, self._activity))
        lines = ["This writing session", f"{count} filters active" if count else "All activities"]
        if not page["entries"]:
            if page["read_issues"]:
                lines.append("No matching readable activities." if count else "No readable activities.")
            else:
                if not page["has_records"] and page["recording_unavailable"]:
                    lines.append("No recorded history.")
                else:
                    lines.append("No matching activities." if page["has_records"] else "No history yet.")
        if page["read_issues"]:
            lines.append("Some records could not be read.")
        if page["recording_unavailable"]:
            lines.append("Some activity could not be recorded.")
        return "\n".join(lines)

    def _reset_page(self) -> None:
        self._before = None
        self._previous.clear()
        self._selected = None

    def _filters(self, view: WritingEditorView) -> bool:
        before = (self._group, self._agent, self._activity)
        highlighted = None
        while True:
            rows = (
                ("conversation", "Conversation · " + self._group_label),
                ("agent", "Agent · " + (AGENT_LABELS[self._agent] if self._agent else "All agents")),
                ("activity", "Activity · " + (dict(_ACTIVITIES)[self._activity] if self._activity else "All activities")),
                ("clear", "Clear filters"),
            )
            choice = view.choose("Filters", rows, highlighted=highlighted)
            if choice is None:
                return before != (self._group, self._agent, self._activity)
            highlighted = choice
            if choice == "clear":
                self._group = self._agent = self._activity = None
                self._group_label = "All conversations"
            elif choice == "conversation":
                self._choose_group(view)
            elif choice == "agent":
                selected = view.choose("Agent", (("all", "All agents"), *AGENT_LABELS.items()),
                                       highlighted=self._agent or "all")
                if selected is not None:
                    self._agent = None if selected == "all" else selected
            elif choice == "activity":
                selected = view.choose("Activity", (("all", "All activities"), *_ACTIVITIES), highlighted=self._activity or "all")
                if selected is not None:
                    self._activity = None if selected == "all" else selected

    def _choose_group(self, view: WritingEditorView) -> None:
        groups: dict[str, str] = {}
        cursor = None
        issues = False
        selected = self._group or "all"
        while True:
            try:
                page = page_payload(self._host.list_history(before=cursor))
            except _READ_ERRORS:
                view.page("Conversation unavailable", "The history could not be safely read.")
                return
            for entry in page["entries"]:
                group = entry["group_id"]
                if group is not None:
                    # Put a stable distinguishing prefix first so even the compact
                    # terminal cannot clip it off a long, duplicate group title.
                    groups.setdefault(group, f'{group[:6]}…{group[-4:]} · {entry["group_title"] or "Conversation"}')
            issues = issues or bool(page["read_issues"])
            options = [("all", "All conversations"), *groups.items()]
            cursor = page["next_cursor"]
            if cursor is not None:
                options.append(("older", "Older conversations"))
            choice = view.choose("Conversation", options, highlighted=selected,
                                 note="Some records could not be read." if issues else "")
            if choice is None:
                return
            if choice == "older":
                selected = choice
                continue
            self._group = None if choice == "all" else choice
            self._group_label = "All conversations" if choice == "all" else groups[choice]
            return

    def _transcript(self, view: WritingEditorView, initial: str) -> None:
        stack = [(initial, None)]
        while stack:
            record, highlighted = stack[-1]
            try:
                detail = self._host.read_history(record)
                payload = detail_payload(detail)
            except _READ_ERRORS:
                view.page("Transcript unavailable", "The record could not be safely read.")
                stack.pop()
                continue
            entry = payload["entry"]
            summary = [entry["display_title"], f'{entry["agent_label"]} · {entry["activity_label"]} · {entry["status_label"]}']
            response = next((item["text"] for item in payload["transcript"] if item["label"] == "Displayed response"), "")
            if response:
                summary.append(response.split("\n", 1)[0][:160])
            note = "\n".join(summary)
            if payload["read_issues"]:
                note += "\n\nSome details could not be read."
            options = [("read", "Read transcript"), ("exchanges", "Exchanges"),
                       ("execution", "Execution details"), ("references", "References")]
            for item in payload["related_entries"]:
                options.append((item["record_id"], f'Related · {item["activity_label"]} · {item["title"]}'))
            if payload["read_issues"]:
                options.append(("issues", "Read issues"))
            choice = view.choose("Transcript", options, highlighted=highlighted, note=note)
            if choice is None:
                stack.pop()
            elif choice == "read":
                view.page("Read transcript", _detail_note(payload))
                stack[-1] = (record, choice)
            elif choice == "exchanges":
                self._exchanges(view, detail, payload)
                stack[-1] = (record, choice)
            elif choice == "execution":
                self._execution_details(view, detail, payload)
                stack[-1] = (record, choice)
            elif choice == "references":
                self._references(view, detail, payload)
                stack[-1] = (record, choice)
            elif choice == "issues":
                view.page("Read issues", _issues_text(payload["read_issues"]))
                stack[-1] = (record, choice)
            else:
                stack[-1] = (record, choice)
                if not any(record_id == choice for record_id, _ in stack):
                    stack.append((choice, None))
                else:
                    stack = stack[:next(index + 1 for index, (record_id, _) in enumerate(stack) if record_id == choice)]

    @staticmethod
    def _references(view: WritingEditorView, detail: HistoryDetail, payload: dict[str, object]) -> None:
        evidence = payload["reference_evidence"]
        if not evidence:
            view.page("References", "No reference evidence recorded.")
            return
        options = tuple((str(i), _source_title(item["path"])) for i, item in enumerate(evidence))
        secondary = {str(i): _reference_stage(item["label"]) for i, item in enumerate(evidence)}
        compact = {str(i): f'{_source_title(item["path"])} · {_reference_stage(item["label"])}' for i, item in enumerate(evidence)}
        selected = None
        while True:
            choice = view.choose("References", options, highlighted=selected, secondary=secondary, compact_labels=compact)
            if choice is None:
                return
            selected = choice
            item = evidence[int(choice)]
            ordinal = item["ordinal"]
            if ordinal is not None:
                try:
                    event = event_payload(detail, ordinal)
                    context = f'{item["path"]}\n{item["range_label"]}\nRevision · {item["sha256"] or "Unavailable"}'
                    view.page(event["label"], "\n\n".join((event["label"], context, event["text"])))
                except _READ_ERRORS:
                    view.page("Reference unavailable", "The recorded event could not be safely read.")
            else:
                view.page(item["label"], f'{item["path"]}\n{item["range_label"]}\nRevision · {item["sha256"] or "Unavailable"}')

    @staticmethod
    def _exchanges(view: WritingEditorView, detail: HistoryDetail, payload: dict[str, object]) -> None:
        entry = payload["entry"]
        events = payload["model_exchanges"]
        if not events:
            if entry["sequence"] is None:
                message = "Legacy model input/output details are unavailable."
            elif entry["status"] == "in_progress":
                message = "Model input/output details are not yet available."
            elif not entry["recording_complete"] or payload["read_issues"]:
                message = "Recorded model input/output details are unavailable or incomplete."
            else:
                message = "No model input or output was observed."
            view.page("Exchanges", message)
            return
        notes = []
        if payload["read_issues"]:
            notes.append("Some recorded details could not be read.")
        if not entry["recording_complete"] and entry["status"] != "in_progress":
            notes.append("History recording incomplete.")
        HistoryBrowser._event_list(view, detail, "Exchanges", events, "\n".join(notes))

    @staticmethod
    def _execution_details(view: WritingEditorView, detail: HistoryDetail, payload: dict[str, object]) -> None:
        entry = payload["entry"]
        facts = [entry["status_label"], entry["transmission_label"], entry["acceptance_label"], entry["recording_label"]]
        execution_info = _execution_text(payload)
        if payload["read_issues"]:
            facts.append("Some recorded details could not be read.")
            execution_info += "\n\n" + _issues_text(payload["read_issues"])
        events = payload["execution_events"]
        if not events:
            if entry["sequence"] is None:
                facts.append("Legacy execution details are unavailable.")
            elif entry["status"] == "in_progress":
                facts.append("Execution details are not yet available.")
            elif not entry["recording_complete"] or payload["read_issues"]:
                facts.append("Recorded execution details are unavailable or incomplete.")
            else:
                facts.append("No recorded execution events.")
        HistoryBrowser._event_list(view, detail, "Execution details", events, "\n".join(facts), execution_info=execution_info)

    @staticmethod
    def _event_list(view: WritingEditorView, detail: HistoryDetail, title: str, events: list[dict[str, object]],
                    note: str, *, execution_info: str | None = None) -> None:
        options = tuple((str(event["ordinal"]), event["title"]) for event in events)
        if execution_info is not None:
            options = (("execution", "Execution info"), *options)
        categories = {str(event["ordinal"]):
                      f'{event["direction"].capitalize()} · {event["label"]}' if event.get("direction") else event["label"]
                      for event in events}
        secondary = {str(event["ordinal"]): f'{event["ordinal"] + 1} · {categories[str(event["ordinal"])]}' for event in events}
        compact = {str(event["ordinal"]): f'{event["title"]} · {categories[str(event["ordinal"])]}' for event in events}
        selected = options[0][0]
        while True:
            choice = view.choose(title, options, highlighted=selected, note=note, secondary=secondary, compact_labels=compact)
            if choice is None:
                return
            selected = choice
            if choice == "execution" and execution_info is not None:
                view.page("Execution settings and timing", execution_info)
                continue
            try:
                event = event_payload(detail, int(choice))
                HistoryBrowser._event_detail(view, event)
            except _READ_ERRORS:
                view.page("Exchange unavailable", "The recorded event could not be safely read.")

    @staticmethod
    def _event_detail(view: WritingEditorView, event: dict[str, object]) -> None:
        message = event["message"]
        displayed = message or event
        original = displayed["original_text"]
        title = "Original event"
        if message:
            title = "Original partial response" if event["kind"] == "agent_message_delta" else "Original response"
        body = displayed["text"]
        if event["title"] != displayed["label"]:
            body = event["title"] + "\n\n" + body
        while view.page(displayed["label"], body, confirm=title if original is not None else None):
            view.page(title, original)


def _row_time(entry: dict[str, object]) -> str:
    started = entry["started_at"]
    return started[5:16].replace("T", " ") if started is not None else "Time unknown"


def _activity_short(entry: dict[str, object]) -> str:
    labels = {"workflow_advice": "Lead", "outline_guide": "Guide", "outline_placement": "Place",
              "outline_edit": "Edit", "outline_transform": "Convert"}
    return labels.get(entry["activity"], entry["activity_label"])


def _row_metadata(entry: dict[str, object]) -> str:
    agent = _short_agent(entry)
    return f'{_activity_short(entry)} · {entry["status_label"]}\n{agent} · {_row_time(entry)}'


def _short_agent(entry: dict[str, object]) -> str:
    name = entry["agent_label"].split()[0]
    return {"Execution": "Exec", "Character": "Char"}.get(name, name)


def _compact_label(entry: dict[str, object]) -> str:
    agent = _short_agent(entry)
    return f'{entry["display_title"]} · {_activity_short(entry)} · {agent} · {_row_time(entry)}'


_SOURCE_TITLES = {
    AuthoringTarget.GLOBAL_OUTLINE.value: "Global outline", AuthoringTarget.PART_OUTLINES.value: "Part outlines",
    AuthoringTarget.CHARACTER_SHEETS.value: "Character sheets", AuthoringTarget.NARRATIVE_RULES.value: "Narrative rules",
}


def _source_title(path: str) -> str:
    return _SOURCE_TITLES.get(path, PurePosixPath(path).name or path)


def _reference_stage(label: str) -> str:
    return {
        "Selected reference": "Selected", "Selected review target": "Review target", "Host read snapshot": "Host read",
        "Tool return observed · delivery confirmed": "Tool return · confirmed",
        "Tool return observed · delivery unconfirmed": "Tool return · unconfirmed",
        "Matched source frame · delivery confirmed": "Matched · confirmed",
        "Matched source frame · delivery unconfirmed": "Matched · unconfirmed",
        "Source delivery confirmed": "Delivery confirmed",
    }.get(label, label)


def _execution_text(payload: dict[str, object]) -> str:
    return "\n".join(f'{row["label"]} · {row["value"]}' for row in payload["execution_metadata"])


def _detail_note(payload: dict[str, object]) -> str:
    entry = payload["entry"]
    facts = [f'{entry["started_label"]} · {entry["agent_label"]} · {entry["activity_label"]}',
             f'Conversation · {entry["group_label"]}', f'Result · {entry["status_label"]}',
             f'Transmission · {entry["transmission_label"]}', f'Acceptance · {entry["acceptance_label"]}',
             f'Recording · {entry["recording_label"]}']
    if entry["group_id"]:
        facts.append(f'Conversation ID · {entry["group_id"]}')
    facts.append(_execution_text(payload))
    for label, key in (("Previous request", "previous_request_id"), ("Retry of request", "retry_of_request_id"),
                       ("Earlier review", "prior_review_id")):
        if entry.get(key) is not None:
            facts.append(f"{label} · {entry[key]}")
    if payload["disposition"] is not None:
        decision = payload["disposition"]
        facts.append(f'Lead decision · {decision["choice"]} · {decision["outcome"].replace("_", " ")} · {decision["command_status"]}')
    if payload["authoritative_state"] is not None:
        facts.append(f'Conversation state · {payload["authoritative_state"]}')
    return "\n".join(facts) + "\n\n" + "\n\n".join(
        f'{item["label"]}\n{item["text"]}' for item in payload["transcript"]
    )


def _issues_text(issues: list[dict[str, object]]) -> str:
    return "\n\n".join(
        " · ".join(str(value) for value in (issue.get("record_id") or "Unknown record", issue.get("section"), issue.get("message") or issue.get("code")) if value)
        for issue in issues
    ) or "No read issues."
