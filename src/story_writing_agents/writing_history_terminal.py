"""Browse retained session history through the existing read-only Terminal controls."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from typing import Protocol, runtime_checkable

from .errors import StoryWritingAgentsError
from .writing_editor_view import WritingEditorView
from .writing_commands import AuthoringTarget
from .writing_history import HistoryDetail, HistoryPage
from .writing_ui_text import ResponseUsageFooter, role_label, status_label
from .writing_history_presentation import (
    ACTIVITY_LABELS, AGENT_LABELS, SOURCE_EVIDENCE_LABELS, detail_payload, event_payload, page_payload,
)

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
        self._group_label = "모든 대화"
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
                options = [("retry", "재시도")]
                if current_advice is not None:
                    options.append(("current", "최근 응답"))
                choice = view.choose("이력 사용 불가", options, note="이력을 안전하게 읽을 수 없습니다.")
                if choice == "current":
                    current_advice()
                    continue
                if choice == "retry":
                    self._reset_page()
                    continue
                return
            while True:
                entries = page["entries"]
                rows = [("filters", "필터")]
                if current_advice is not None:
                    rows.append(("current", "최근 응답"))
                secondary = {}
                compact_labels = {}
                for entry in entries:
                    identity = entry["record_id"]
                    rows.append((identity, entry["display_title"]))
                    secondary[identity] = _row_metadata(entry)
                    compact_labels[identity] = _compact_label(entry)
                if self._previous:
                    rows.append(("newer", "더 최신 기록"))
                if page["next_cursor"] is not None:
                    rows.append(("older", "더 이전 기록"))
                if page["read_issues"]:
                    rows.append(("issues", "읽기 문제"))
                note = self._list_note(page)
                choice = view.choose("이력", rows, highlighted=self._selected, note=note,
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
                    view.page("읽기 문제", _issues_text(page["read_issues"]))
                elif choice == "current" and current_advice is not None:
                    current_advice()
                else:
                    self._selected = choice
                    self._transcript(view, choice)

    def _list_note(self, page: dict[str, object]) -> str:
        count = sum(choice is not None for choice in (self._group, self._agent, self._activity))
        lines = ["현재 집필 세션", f"{count}개 필터 적용됨" if count else "모든 활동"]
        if not page["entries"]:
            if page["read_issues"]:
                lines.append("읽을 수 있는 일치 활동 없음." if count else "읽을 수 있는 활동 없음.")
            else:
                if not page["has_records"] and page["recording_unavailable"]:
                    lines.append("기록된 이력 없음.")
                else:
                    lines.append("일치하는 활동 없음." if page["has_records"] else "이력 없음.")
        if page["read_issues"]:
            lines.append("일부 기록을 읽지 못했습니다.")
        if page["recording_unavailable"]:
            lines.append("일부 활동을 기록하지 못했습니다.")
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
                ("conversation", "대화: " + self._group_label),
                ("agent", "에이전트: " + (AGENT_LABELS[self._agent] if self._agent else "모든 에이전트")),
                ("activity", "활동: " + (dict(_ACTIVITIES)[self._activity] if self._activity else "모든 활동")),
                ("clear", "필터 지우기"),
            )
            choice = view.choose("필터", rows, highlighted=highlighted)
            if choice is None:
                return before != (self._group, self._agent, self._activity)
            highlighted = choice
            if choice == "clear":
                self._group = self._agent = self._activity = None
                self._group_label = "모든 대화"
            elif choice == "conversation":
                self._choose_group(view)
            elif choice == "agent":
                selected = view.choose("에이전트", (("all", "모든 에이전트"), *AGENT_LABELS.items()),
                                       highlighted=self._agent or "all")
                if selected is not None:
                    self._agent = None if selected == "all" else selected
            elif choice == "activity":
                selected = view.choose("활동", (("all", "모든 활동"), *_ACTIVITIES), highlighted=self._activity or "all")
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
                view.page("대화 사용 불가", "이력을 안전하게 읽을 수 없습니다.")
                return
            for entry in page["entries"]:
                group = entry["group_id"]
                if group is not None:
                    # Put a stable distinguishing prefix first so even the compact
                    # terminal cannot clip it off a long, duplicate group title.
                    groups.setdefault(group, f'{group[:6]}…{group[-4:]}: {entry["group_title"] or "대화"}')
            issues = issues or bool(page["read_issues"])
            options = [("all", "모든 대화"), *groups.items()]
            cursor = page["next_cursor"]
            if cursor is not None:
                options.append(("older", "더 이전 대화"))
            choice = view.choose("대화", options, highlighted=selected,
                                 note="일부 기록을 읽지 못했습니다." if issues else "")
            if choice is None:
                return
            if choice == "older":
                selected = choice
                continue
            self._group = None if choice == "all" else choice
            self._group_label = "모든 대화" if choice == "all" else groups[choice]
            return

    def _transcript(self, view: WritingEditorView, initial: str) -> None:
        stack = [(initial, None)]
        while stack:
            record, highlighted = stack[-1]
            try:
                detail = self._host.read_history(record)
                payload = detail_payload(detail)
            except _READ_ERRORS:
                view.page("대화 기록 사용 불가", "기록을 안전하게 읽을 수 없습니다.")
                stack.pop()
                continue
            entry = payload["entry"]
            summary = [entry["display_title"], f'{entry["agent_label"]}, {entry["activity_label"]}, {entry["status_label"]}']
            response = next((item["text"] for item in payload["transcript"] if item["label"] == "표시된 응답"), "")
            if response:
                summary.append(response.split("\n", 1)[0][:160])
            note = "\n".join(summary)
            if payload["read_issues"]:
                note += "\n\n일부 세부 정보를 읽지 못했습니다."
            options = [("read", "대화 기록 읽기"), ("exchanges", "통신 내역"),
                       ("execution", "실행 세부 정보"), ("references", "참고 자료")]
            for item in payload["related_entries"]:
                options.append((item["record_id"], f'관련 {item["activity_label"]}: {item["title"]}'))
            if payload["read_issues"]:
                options.append(("issues", "읽기 문제"))
            choice = view.choose("대화 기록", options, highlighted=highlighted, note=note)
            if choice is None:
                stack.pop()
            elif choice == "read":
                view.page("대화 기록 읽기", _detail_note(payload))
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
                view.page("읽기 문제", _issues_text(payload["read_issues"]))
                stack[-1] = (record, choice)
            else:
                stack[-1] = (record, choice)
                if not any(record_id == choice for record_id, _ in stack):
                    stack.append((choice, None))
                else:
                    stack = stack[:next(index + 1 for index, (record_id, _) in enumerate(stack) if record_id == choice)]

    @staticmethod
    def _references(view: WritingEditorView, _detail: HistoryDetail, payload: dict[str, object]) -> None:
        evidence = payload["reference_evidence"]
        if not evidence:
            view.page("참고 자료", "기록된 참고 근거 없음.")
            return
        options = tuple((str(i), _source_title(item["path"])) for i, item in enumerate(evidence))
        secondary = {str(i): _reference_stage(item["label"]) for i, item in enumerate(evidence)}
        compact = {str(i): f'{_reference_stage(item["label"])}: {_source_title(item["path"])}' for i, item in enumerate(evidence)}
        selected = None
        while True:
            choice = view.choose("참고 자료", options, highlighted=selected, secondary=secondary, compact_labels=compact)
            if choice is None:
                return
            selected = choice
            item = evidence[int(choice)]
            version = item["sha256"] or "사용할 수 없음"
            state = SOURCE_EVIDENCE_LABELS[item["evidence"]]
            view.page(item["label"], f'{item["path"]}\n{item["range_label"]}\n버전: {version}\n근거: {state}')

    @staticmethod
    def _exchanges(view: WritingEditorView, detail: HistoryDetail, payload: dict[str, object]) -> None:
        entry = payload["entry"]
        events = payload["model_exchanges"]
        if not events:
            if entry["sequence"] is None:
                message = "이전 형식의 모델 입출력 세부 정보가 없습니다."
            elif entry["status"] == "in_progress":
                message = "모델 입출력 세부 정보가 아직 없습니다."
            elif not entry["recording_complete"] or payload["read_issues"]:
                message = "기록된 모델 입출력 세부 정보가 없거나 불완전합니다."
            else:
                message = "확인된 모델 입출력이 없습니다."
            view.page("통신 내역", message)
            return
        notes = []
        if payload["read_issues"]:
            notes.append("일부 세부 정보를 읽지 못했습니다.")
        if not entry["recording_complete"] and entry["status"] != "in_progress":
            notes.append("이력 기록이 불완전합니다.")
        HistoryBrowser._event_list(view, detail, "통신 내역", events, "\n".join(notes))

    @staticmethod
    def _execution_details(view: WritingEditorView, detail: HistoryDetail, payload: dict[str, object]) -> None:
        entry = payload["entry"]
        facts = [entry["status_label"], entry["transmission_label"], entry["acceptance_label"], entry["recording_label"]]
        execution_info = _execution_text(payload)
        if payload["read_issues"]:
            facts.append("일부 세부 정보를 읽지 못했습니다.")
            execution_info += "\n\n" + _issues_text(payload["read_issues"])
        events = payload["execution_events"]
        if not events:
            if entry["sequence"] is None:
                facts.append("이전 형식의 실행 세부 정보가 없습니다.")
            elif entry["status"] == "in_progress":
                facts.append("실행 세부 정보가 아직 없습니다.")
            elif not entry["recording_complete"] or payload["read_issues"]:
                facts.append("기록된 실행 세부 정보가 없거나 불완전합니다.")
            else:
                facts.append("기록된 실행 이벤트 없음.")
        HistoryBrowser._event_list(view, detail, "실행 세부 정보", events, "\n".join(facts), execution_info=execution_info)

    @staticmethod
    def _event_list(view: WritingEditorView, detail: HistoryDetail, title: str, events: list[dict[str, object]],
                    note: str, *, execution_info: str | None = None) -> None:
        options = tuple((str(event["ordinal"]), event["title"]) for event in events)
        if execution_info is not None:
            options = (("execution", "실행 정보"), *options)
        categories = {str(event["ordinal"]):
                      f'{status_label(event["direction"])}: {event["label"]}' if event.get("direction") else event["label"]
                      for event in events}
        secondary = {str(event["ordinal"]): f'{event["ordinal"] + 1}. {categories[str(event["ordinal"])]}' for event in events}
        compact = {str(event["ordinal"]): f'{event["title"]}: {categories[str(event["ordinal"])]}' for event in events}
        selected = options[0][0]
        while True:
            choice = view.choose(title, options, highlighted=selected, note=note, secondary=secondary, compact_labels=compact)
            if choice is None:
                return
            selected = choice
            if choice == "execution" and execution_info is not None:
                view.page("실행 설정 및 소요 시간", execution_info)
                continue
            try:
                event = event_payload(detail, int(choice))
                HistoryBrowser._event_detail(view, event)
            except _READ_ERRORS:
                view.page("통신 내역 사용 불가", "기록된 이벤트를 안전하게 읽을 수 없습니다.")

    @staticmethod
    def _event_detail(view: WritingEditorView, event: dict[str, object]) -> None:
        message = event["message"]
        displayed = message or event
        original = displayed["original_text"]
        title = "원본 이벤트"
        if message:
            title = "원본 부분 응답" if event["kind"] == "agent_message_delta" else "원본 응답"
        body = displayed["text"]
        if event["title"] != displayed["label"]:
            body = event["title"] + "\n\n" + body
        while view.page(displayed["label"], body, confirm=title if original is not None else None):
            view.page(title, original)


def _row_time(entry: dict[str, object]) -> str:
    started = entry["started_at"]
    return started[5:16].replace("T", " ") if started is not None else "시간 알 수 없음"


def _activity_short(entry: dict[str, object]) -> str:
    labels = {"workflow_advice": "총괄", "outline_guide": "안내", "outline_review": "평가", "outline_placement": "배치",
              "outline_edit": "편집", "outline_transform": "변환"}
    return labels.get(entry["activity"], entry["activity_label"])


def _row_metadata(entry: dict[str, object]) -> str:
    agent = _short_agent(entry)
    return f'{_activity_short(entry)}: {entry["status_label"]}\n{agent} ({_row_time(entry)})'


def _short_agent(entry: dict[str, object]) -> str:
    return {"lead_orchestrator": "총괄", "plot_architect": "플롯",
            "execution_specialist": "문체와 표현", "character_custodian": "인물과 세계관"}.get(
                entry["agent_id"], role_label(entry["agent_id"]))


def _compact_label(entry: dict[str, object]) -> str:
    agent = _short_agent(entry)
    return f'{entry["display_title"]}: {_activity_short(entry)}, {agent}, {_row_time(entry)}'


_SOURCE_TITLES = {
    AuthoringTarget.GLOBAL_OUTLINE.value: "전체 개요", AuthoringTarget.PART_OUTLINES.value: "부별 개요",
    AuthoringTarget.CHARACTER_SHEETS.value: "인물 설정", AuthoringTarget.NARRATIVE_RULES.value: "서사 규칙",
    "outline/draft": "개요 임시 편집본", "outline/rules": "개요 작성 규칙",
    "outline/history": "현재 개요 작업 이력", "outline/review": "개요 평가 근거",
}


def _source_title(path: str) -> str:
    return _SOURCE_TITLES.get(path, PurePosixPath(path).name or path)


def _reference_stage(label: str) -> str:
    return {
        "선택한 참고 자료": "선택됨", "선택한 검토 대상": "검토 대상", "호스트 읽기 스냅샷": "호스트 읽기",
        "도구 반환 관찰 · 전달 확인": "전달 확인: 도구 반환",
        "도구 반환 관찰 · 전달 미확인": "전달 미확인: 도구 반환",
        "도구 반환 확인 · 전달 확인": "전달 확인: 도구 반환",
        "도구 반환 확인 · 전달 미확인": "전달 미확인: 도구 반환",
        "도구 반환 확인: 전달 확인": "전달 확인: 도구 반환",
        "도구 반환 확인: 전달 미확인": "전달 미확인: 도구 반환",
        "일치한 자료 프레임 · 전달 확인": "전달 확인: 자료 일치",
        "일치한 자료 프레임 · 전달 미확인": "전달 미확인: 자료 일치",
        "일치한 자료 프레임: 전달 확인": "전달 확인: 자료 일치",
        "일치한 자료 프레임: 전달 미확인": "전달 미확인: 자료 일치",
        "자료 전달 확인": "전달 확인",
        "이전 전달 근거 재사용": "이전 재사용",
    }.get(label, label)


def _execution_text(payload: dict[str, object]) -> str:
    return "\n".join(f'{row["label"]}: {row["value"]}' for row in payload["execution_metadata"])


def _detail_note(payload: dict[str, object]) -> str | tuple[str | ResponseUsageFooter, ...]:
    entry = payload["entry"]
    facts = [f'{entry["started_label"]}, {entry["agent_label"]}, {entry["activity_label"]}',
             f'대화: {entry["group_label"]}', f'결과: {entry["status_label"]}',
             f'전송: {entry["transmission_label"]}', f'접수: {entry["acceptance_label"]}',
             f'기록: {entry["recording_label"]}']
    if entry["group_id"]:
        facts.append(f'대화 ID: {entry["group_id"]}')
    facts.append(_execution_text(payload))
    for label, key in (("이전 요청", "previous_request_id"), ("요청 재시도", "retry_of_request_id"),
                       ("이전 검토", "prior_review_id")):
        if entry.get(key) is not None:
            facts.append(f"{label}: {entry[key]}")
    if payload["disposition"] is not None:
        decision = payload["disposition"]
        facts.append(f'총괄 결정: {status_label(decision["choice"])}, 결과: {status_label(decision["outcome"])}, 명령 상태: {status_label(decision["command_status"])}')
    if payload["authoritative_state"] is not None:
        facts.append(f'대화 상태: {status_label(payload["authoritative_state"])}')
    segments: list[str | ResponseUsageFooter] = ["\n".join(facts)]
    for item in payload["transcript"]:
        segments.extend(("", f'{item["label"]}\n{item["text"]}'))
        if (metadata := item.get("response_metadata")) is not None:
            segments.append(ResponseUsageFooter(metadata))
    if all(isinstance(segment, str) for segment in segments):
        return "\n".join(segments)
    return tuple(segments)


def _issues_text(issues: list[dict[str, object]]) -> str:
    return "\n\n".join(
        ": ".join(str(value) for value in (issue.get("record_id") or "알 수 없는 기록", issue.get("section"), issue.get("message") or issue.get("code")) if value)
        for issue in issues
    ) or "읽기 문제 없음."
