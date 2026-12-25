"""Korean labels for Story's human-readable presentation boundaries."""

import re

_ROLE_LABELS = {
    "lead_orchestrator": "총괄",
    "plot_architect": "플롯 및 구성 설계",
    "character_custodian": "인물 및 세계관 관리",
    "execution_specialist": "문체 및 표현 전문가",
    "Lead Orchestrator": "총괄",
    "Plot & Structure Architect": "플롯 및 구성 설계",
    "Character & World Custodian": "인물 및 세계관 관리",
    "Tone & Execution Specialist": "문체 및 표현 전문가",
    "Plot Architect": "플롯 및 구성 설계",
    "Character Custodian": "인물 및 세계관 관리",
    "Execution Specialist": "문체 및 표현 전문가",
}
_STATUS_LABELS = {
    "absent": "없음", "ready": "준비됨", "paused": "일시 중지됨",
    "provisioning": "준비 중", "outcome_unknown": "결과 불명",
    "needs_input": "입력 필요", "awaiting_decision": "결정 대기",
    "completed": "완료", "failed": "실패", "cancelled": "취소됨",
    "stale": "유효하지 않음", "recovery_required": "복구 필요",
    "committed": "커밋됨", "not_committed": "커밋되지 않음",
    "no_pending_commit": "대기 중인 커밋 없음",
    "interrupted": "중단됨", "in_progress": "진행 중", "reserved": "준비 중",
    "waiting": "대기 중", "sending": "전송 중",
    "submitted": "제출됨", "unsent": "미전송", "open": "미완료",
    "deferred": "보류됨", "excluded": "제외됨", "withdrawn": "철회됨", "pending": "미확정",
    "required": "필수", "conditional": "조건부 필수", "optional": "선택",
    "improvement": "개선", "authenticated": "로그인됨", "unauthenticated": "로그아웃됨",
    "signing_in": "로그인 중", "unavailable": "사용 불가", "checking": "확인 중",
    "ignore": "무시", "cancel": "취소", "left": "왼쪽", "right": "오른쪽", "bottom": "아래쪽",
    "light": "밝은 테마", "dark": "어두운 테마", "novel": "소설", "essay": "에세이", "commentary": "논평",
    "unknown": "알 수 없음", "outbound": "발신", "inbound": "수신",
    "input": "입력", "output": "출력",
    "closed": "닫힘", "detach": "연결 해제", "detached": "연결 해제됨",
    "blocked": "차단됨", "followup_started": "후속 요청 시작됨",
    "reused": "재사용됨", "local_completed": "로컬 완료됨",
    "confirmed": "확정됨", "rejected": "거절됨", "suggested": "제안됨", "reopen": "다시 열기",
    "keep_detail": "세부 내용 유지", "omit_optional": "선택 사항 생략",
}
_WARNING_LABELS = {
    "missing_document": "문서 누락", "missing_section": "항목 누락",
    "empty_section": "빈 항목", "missing_evidence": "근거 누락", "broken_reference": "참조 깨짐",
}
_COMMAND_MESSAGES = {
    "The pending command is no longer current. Reissue the command to continue.": "대기 중인 명령이 더 이상 유효하지 않습니다. 계속하려면 명령을 다시 실행하세요.",
    "The advisory request is no longer current. Reissue the command to continue.": "에이전트 요청이 더 이상 유효하지 않습니다. 계속하려면 다시 요청하세요.",
    "Some writing criteria need attention before this command.": "이 명령을 실행하기 전에 일부 집필 기준을 확인해야 합니다.",
    "Resolve the pending command before submitting another.": "새 명령을 제출하기 전에 대기 중인 명령을 해결하세요.",
    "Finish or cancel the active advisory request first.": "진행 중인 에이전트 요청을 마치거나 취소하세요.",
    "Writing preflight failed.": "집필 사전 검사에 실패했습니다.",
    "Submit an Ignore or Cancel decision.": "무시 또는 취소를 선택하세요.",
    "Wait for the Lead explanation or cancel the pending command.": "총괄 설명을 기다리거나 대기 중인 명령을 취소하세요.",
    "Specialist advice was unavailable.": "전문가의 응답을 받을 수 없습니다.",
    "The command outcome could not be verified.": "명령 결과를 확인할 수 없습니다.",
    "The saved document changed.": "저장된 문서가 변경되었습니다.",
    "The destination already exists.": "대상이 이미 존재합니다.",
    "The manuscript does not exist.": "원고가 존재하지 않습니다.",
    "Select a valid, bounded range of saved document lines.": "저장된 문서에서 유효한 줄 범위를 선택하세요.",
    "Select a confirmed Commit preview.": "확인된 커밋 미리보기를 선택하세요.",
    "The writing worktree changed.": "집필 작업 트리가 변경되었습니다.",
    "Choose a document file command.": "문서 파일 명령을 선택하세요.",
    "The saved document or destination changed.": "저장된 문서 또는 대상이 변경되었습니다.",
    "The opened document could not be verified.": "열린 문서를 확인할 수 없습니다.",
    "The opened document could not be presented.": "열린 문서를 표시할 수 없습니다.",
    "The document was saved. Its outline review could not be saved.": "문서를 저장했습니다. 개요 검토를 저장하지 못했습니다.",
    "The new manuscript buffer is ready for Save.": "새 원고를 저장할 수 있습니다.",
    "This Commit preview changed. Review a new preview before committing.": "커밋 미리보기가 변경되었습니다. 커밋 전에 새 미리보기를 검토하세요.",
    "Resolve the current Commit before creating a preview.": "미리보기 전에 현재 커밋을 해결하세요.",
    "Inspect the recorded Commit outcome.": "기록된 커밋 결과를 검사하세요.",
    "The confirmed Commit did not update the session branch.": "확인한 커밋이 세션 브랜치를 갱신하지 않았습니다.",
    "Plot is updating the outline. You can continue editing when it finishes.": "플롯 전문가가 개요를 갱신하고 있습니다. 완료되면 편집을 계속할 수 있습니다.",
    "Plot is evaluating the outline. You can continue editing when it finishes.": "플롯 전문가가 개요를 평가하고 있습니다. 완료되면 편집을 계속할 수 있습니다.",
    "Write a line about your idea to get started.": "아이디어를 한 줄 작성해 시작하세요.",
    "Plot could not complete the request. You can continue editing.": "플롯 전문가가 요청을 완료하지 못했습니다. 편집을 계속할 수 있습니다.",
    "Plot returned evidence outside the current reference scope.": "현재 허용된 참조 범위를 벗어난 근거로 판단을 완료하지 못했습니다.",
    "Plot returned evidence from a different reference version.": "현재 허용된 참조 버전과 다른 근거로 판단을 완료하지 못했습니다.",
    "Outline reference delivery proof exceeds the admitted source.": "허용된 참조 범위를 벗어난 전달 근거를 확인할 수 없습니다.",
    "Outline reference delivery proof has a different source version.": "현재 참조 버전과 다른 전달 근거를 확인할 수 없습니다.",
    "Choose a known outline target.": "유효한 개요 대상을 선택하세요.",
    "Choose an open outline TODO.": "미완료 개요 할 일을 선택하세요.",
    "Add a clue and receive guidance before opening the preview.": "단서를 추가하고 안내를 받은 뒤 미리보기를 여세요.",
    "Choose a supported outline preset.": "지원되는 개요 유형을 선택하세요.",
    "Use the outline conversion to change a written preset.": "작성한 개요의 유형을 바꾸려면 개요 변환을 사용하세요.",
    "Choose whether to defer the section.": "항목의 보류 여부를 선택하세요.",
    "Choose a valid outline structure in the preview before adding answers.": "답변을 추가하기 전에 미리보기에서 유효한 개요 구조를 선택하세요.",
    "Choose one or more distinct answers from this outline conversation.": "현재 개요 대화에서 서로 다른 답변을 하나 이상 선택하세요.",
    "This edit proposal no longer belongs to the current outline.": "이 편집 제안은 현재 개요에 속하지 않습니다.",
    "Request a new proposal for the current outline.": "현재 개요에 대한 새 제안을 요청하세요.",
    "Choose the proposal's outline preset before applying it.": "제안을 적용하기 전에 개요 유형을 선택하세요.",
    "This preset proposal no longer belongs to the current outline.": "이 유형 제안은 현재 개요에 속하지 않습니다.",
    "There is no pending outline recovery choice.": "대기 중인 개요 복구 선택이 없습니다.",
    "The editor changed during recovery. Reopen outline help.": "복구 중 편집기가 변경되었습니다. 개요 도움말을 다시 여세요.",
    "Choose the recovered draft, current original, or cancel.": "복구한 초안, 현재 원본 또는 취소를 선택하세요.",
    "The editor changed since this preview opened. The draft was kept.": "미리보기를 연 뒤 편집기가 변경되었습니다. 초안을 유지했습니다.",
    "The current outline has changed. Reopen the current draft.": "현재 개요가 변경되었습니다. 현재 초안을 다시 여세요.",
    "Choose the recovered draft or current original before continuing.": "계속하려면 복구한 초안 또는 현재 원본을 선택하세요.",
    "Open the outline preview first.": "먼저 개요 미리보기를 여세요.",
    "Plot is already preparing guidance.": "플롯 전문가가 이미 안내를 준비하고 있습니다.",
    "Wait for the current Plot request before starting another.": "새 요청 전에 현재 플롯 전문가 요청을 기다리세요.",
    "A new outline proposal requires its suggested preset.": "새 개요 제안에 맞는 유형을 선택해야 합니다.",
    "The writing proposal is outside the selected outline target.": "집필 제안이 선택한 개요 대상 범위를 벗어났습니다.",
    "The outline text exceeds the supported editing limits.": "개요 텍스트가 편집 제한을 초과했습니다.",
    "Enter an outline reply within the supported length.": "허용된 길이 이내로 개요 답변을 입력하세요.",
}


def role_label(value: str) -> str:
    """Translate a registered role while keeping unfamiliar identifiers intact."""
    return _ROLE_LABELS.get(value, value)


def status_label(value: str) -> str:
    """Present a stable status identifier without changing the value itself."""
    return _STATUS_LABELS.get(value, f"상태: {value}")


def idea_author_evidence(value: str | None, idea_id: str) -> str | None:
    """Present an exact direct idea decision while preserving quoted writer input."""
    if value is None:
        return None
    action, separator, evidence = value.partition(": ")
    identity, reason_separator, reason = evidence.partition(" — ")
    labels = {"focus": "집중 논의", "confirm": "확정", "reject": "거절", "defer": "보류", "reopen": "다시 탐색"}
    if not separator or identity != idea_id or action not in labels:
        return value
    return labels[action] + (reason_separator + reason if reason_separator else " · 직접 선택")


_STRUCTURAL_TODO_ACTIONS = {
    "required_section": "작성",
    "required_field": "작성",
    "required_record": "기록 작성",
    "invalid_field": "검토",
    "title_coherence": "선택 항목 내 검토",
    "optional_partial": "선택 항목 내 검토",
}
_STRUCTURAL_TODO_REASONS = {
    "unclassified_content": {
        "Unclassified material does not fulfill any field. Place relevant facts into fields, then review "
        "the material and decide whether to retain, remove or condense it.":
        "미분류 내용은 작성된 필드로 집계되지 않습니다. 관련 사실을 필드에 배치한 뒤 이 내용을 유지할지, 삭제할지, 요약할지 결정하세요.",
    },
    "title_coherence": {
        "A provisional or confirmed title state requires a written title.": "작품명이 가제 또는 확정 상태라면 실제 제목을 작성하세요.",
        "Review the title state: a written title needs a provisional or confirmed state.":
        "작품명을 작성했다면 가제 또는 확정 상태를 선택하세요.",
    },
}
_STRUCTURE_PROBLEMS = {
    "An outline requires one top-level title.": "전체 개요의 최상위 제목은 하나여야 합니다.",
    "An outline requires a recognized preset and valid deferred sections.": "지원하는 개요 유형과 유효한 보류 항목을 지정하세요.",
    "An outline requires a recognized preset, format and valid deferred sections.":
    "지원하는 개요 유형과 형식, 유효한 보류 항목을 지정하세요.",
}
_STRUCTURE_PROBLEM_HEADINGS = {
    "Duplicate outline field": "중복 개요 필드",
    "Invalid outline heading": "유효하지 않은 개요 제목",
    "Duplicate outline section": "중복 개요 항목",
    "Invalid or duplicate outline detail": "유효하지 않거나 중복된 하위 항목",
    "Invalid outline detail": "유효하지 않은 하위 항목",
}


def _outline_structure_problem(line: str) -> str:
    heading, separator, text = line.partition(": ")
    if separator and heading in _STRUCTURE_PROBLEM_HEADINGS:
        return _STRUCTURE_PROBLEM_HEADINGS[heading] + separator + text
    return _STRUCTURE_PROBLEMS.get(line, line)


def outline_todo_text(
    identity: str, issue_key: str, scope: str, scope_label: str, task: str, reason: str, *,
    legacy_section_status: str | None = None,
) -> tuple[str, str]:
    """Present known structural work without translating author or provider text."""
    if identity == "structure:overall" and issue_key == "structure" and scope == "overall":
        return "개요 구조 정리", "\n".join(_outline_structure_problem(line) for line in reason.split("\n"))
    if identity == f"structure:raw:{scope}" and issue_key == "unclassified_content":
        display_reason = _STRUCTURAL_TODO_REASONS[issue_key].get(reason, reason)
        return f"{scope_label} 미분류 내용 검토", display_reason
    if identity != f"structure:{scope}" or issue_key not in _STRUCTURAL_TODO_ACTIONS:
        return task, reason
    display_reason = _STRUCTURAL_TODO_REASONS.get(issue_key, {}).get(reason, reason)
    if issue_key == "required_section":
        # The same issue and ID can carry Plot's assessment reason. A missing
        # or empty legacy section has a fixed host reason instead.
        if legacy_section_status == "missing" and reason == "Required section is missing.":
            display_reason = "필수 항목을 추가하세요."
        elif legacy_section_status == "empty" and reason == "Required section is empty.":
            display_reason = "필수 항목에 내용을 작성하세요."
    return f"{scope_label} {_STRUCTURAL_TODO_ACTIONS[issue_key]}", display_reason


def outline_recommendation_text(reason: str | None, task_reason: str, display_reason: str) -> str | None:
    """Translate the embedded reason only in a verified host recommendation fallback."""
    if reason is None or task_reason == display_reason:
        return reason
    # The caller has ruled out a provider recommendation. Match only the end
    # of the host-composed fallback, leaving its priority text intact.
    original_suffix = " " + task_reason
    if reason.endswith(original_suffix):
        return reason.removesuffix(original_suffix) + " " + display_reason
    return reason


def warning_label(code: str) -> str:
    """Describe a known writing warning by its stable code."""
    return _WARNING_LABELS.get(code, f"경고: {code}")


def display_notice(message: str) -> str:
    """Translate known app notices while preserving other text in its original form."""
    if message in _COMMAND_MESSAGES:
        return _COMMAND_MESSAGES[message]
    timeout = re.fullmatch(r"Agent response timed out after ([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?) seconds\.", message)
    if timeout is not None:
        return f"에이전트 응답 시간 초과 ({timeout[1]}초)."
    return message


def command_message(message: str | None, status: str | None = None) -> str:
    """Translate exact host-authored notices, preserving unfamiliar diagnostic details."""
    if not message:
        return ""
    localized = display_notice(message)
    if localized != message or status == "completed":
        return localized
    return f"{status_label(status) if status else '세부 정보'}: {message}"


_WARNING_HEADINGS = {
    "Plot Progression": "줄거리 전개", "Conflict": "갈등", "Ending": "결말",
    "Required Setup": "필수 설정", "All Units": "전체 구성", "Transitions": "전환",
    "Late Progression": "후반부 전개", "Roles": "역할", "Relationships": "관계",
    "Motivation": "동기", "Character Settings": "인물 설정", "Character Change": "인물 변화",
    "Point Of View": "시점", "Tone": "어조", "Expression": "표현", "Narration": "서술",
    "Exceptions": "예외", "Evidence": "근거",
}


def warning_heading(value: str | None) -> str | None:
    """Translate the readiness check's generated criterion names only."""
    return _WARNING_HEADINGS.get(value, value)


def progress_label(activity: str | None) -> str:
    """Present observed activity without changing the recorded progress value."""
    return {
        "Reasoning observed": "추론 확인됨", "Response received": "응답 수신됨",
        "Source read": "원본 읽기 완료", "Source delivered": "원본 전달됨",
    }.get(activity, activity or "")
