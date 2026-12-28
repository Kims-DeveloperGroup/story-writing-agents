"""Present request-bound file-command authentication on a borrowed terminal."""

from __future__ import annotations

from time import sleep
from typing import Protocol

from .interactive_terminal import ExternalViewUnavailableError, InteractiveExternalViewer, InteractiveTerminal, MenuTheme
from .writing_advisory_host import AdvisoryCommandOutcome
from .writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
from .writing_commands import CommandResult, CommandStatus
from .writing_editor_canvas import EditorCanvas


class _CommandHost(Protocol):
    def terminal_size(self) -> tuple[int, int]: ...
    def color_enabled(self) -> bool: ...
    def present(self, frame: str) -> None: ...
    def read_event(self) -> str | None: ...


def _outcome(snapshot: WritingCommandRequestSnapshot) -> AdvisoryCommandOutcome:
    if snapshot.outcome is not None:
        return snapshot.outcome
    status = CommandStatus.CANCELLED if snapshot.state == "cancelled" else CommandStatus.FAILED
    return AdvisoryCommandOutcome(CommandResult(status, message=snapshot.error or "파일 요청이 중단되었습니다."))


def _cancel_and_drain(requests: WritingCommandRequests, snapshot: WritingCommandRequestSnapshot) -> None:
    current = requests.cancel(snapshot.operation_id) if snapshot.state == "running" else snapshot
    while current.state == "running":
        current = requests.poll(snapshot.operation_id)
        if current.state == "running":
            sleep(0.05)
    requests.release(snapshot.operation_id)


def run_file_command_on_host(
    host: _CommandHost, theme: MenuTheme, requests: WritingCommandRequests, snapshot: WritingCommandRequestSnapshot,
) -> AdvisoryCommandOutcome:
    """Keep the original command on this thread and mask the temporary login code."""
    current = snapshot
    code = ""
    error = ""
    cancelling = False
    interrupted = False
    try:
        while current.state == "running":
            current = requests.poll(current.operation_id)
            if current.state != "running":
                break
            status = current.authentication.status if current.authentication is not None else "running"
            columns, rows = host.terminal_size()
            canvas = EditorCanvas(max(1, columns - 1), max(1, rows), theme, host.color_enabled())
            canvas.put(1, 2, "파일 요청", ink="accent", bold=True)
            if cancelling:
                detail, prompt = "요청을 안전하게 중단하고 있습니다.", "잠시 기다려 주세요."
            elif status == "required":
                detail, prompt = "계속하려면 Google 로그인이 필요합니다.", "Enter 로그인 · Esc 취소"
            elif status == "signing_in":
                detail, prompt = "브라우저에서 Google 로그인을 진행하세요.", "Esc 취소"
            elif status == "code_required":
                detail, prompt = "Google 인증 코드 · " + "•" * min(len(code), 40), "Enter 확인 · Esc 취소"
            elif status == "authenticated":
                detail, prompt = "로그인 완료 · 원래 요청을 확인하고 있습니다.", "Esc 취소"
            else:
                detail, prompt = "이 작업의 경고를 확인하고 있습니다.", "Esc 취소"
            canvas.put(3, 2, detail)
            canvas.put(5, 2, prompt, ink="muted")
            if error:
                canvas.put(7, 2, error, ink="warning")
            host.present(canvas.render())
            event = host.read_event()
            if event in (None, "key\teof", "key\tescape", "key\tinterrupt", "key\tctrl_q"):
                interrupted = interrupted or event == "key\tinterrupt"
                if not cancelling:
                    current = requests.cancel(current.operation_id)
                    cancelling = True
                    code = ""
                continue
            if cancelling:
                continue
            try:
                if event == "key\tenter" and status == "required":
                    current = requests.begin_authentication(current.operation_id)
                elif event == "key\tenter" and status == "code_required":
                    current = requests.provide_authentication_code(current.operation_id, code)
                    code = ""
                elif status == "code_required" and event.startswith("text\t"):
                    value = event.partition("\t")[2]
                    if value.isascii() and len(code) + len(value) <= 2048:
                        code += value
                elif status == "code_required" and event == "key\tbackspace":
                    code = code[:-1]
                elif status == "code_required" and event == "key\tctrl_u":
                    code = ""
                error = ""
            except ValueError as problem:
                error = str(problem)
        outcome = _outcome(current)
        requests.release(current.operation_id)
    except BaseException:
        _cancel_and_drain(requests, current)
        raise
    if interrupted:
        raise KeyboardInterrupt
    return outcome


def run_file_command(
    terminal: InteractiveTerminal, theme: MenuTheme, requests: WritingCommandRequests,
    snapshot: WritingCommandRequestSnapshot,
) -> AdvisoryCommandOutcome:
    """Borrow the same terminal for initial editor and lobby file operations."""
    result: AdvisoryCommandOutcome | None = None
    started = False

    def visit(host: _CommandHost) -> None:
        nonlocal result, started
        started = True
        result = run_file_command_on_host(host, theme, requests, snapshot)

    try:
        InteractiveExternalViewer(terminal).open(visit, transient_only=True, editor_keys=True)
    except ExternalViewUnavailableError:
        if started:
            raise
        try:
            completed = requests.finish_without_authentication(snapshot.operation_id)
        except BaseException:
            _cancel_and_drain(requests, snapshot)
            raise
        requests.release(snapshot.operation_id)
        return _outcome(completed)
    except BaseException:
        if not started:
            _cancel_and_drain(requests, snapshot)
        raise
    assert result is not None
    return result
