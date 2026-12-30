"""Terminal ownership contracts for hosted external read-only viewers."""

from __future__ import annotations

import os
import re
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from story_writing_agents.conversations import CollaborationLeadJudgmentPayload
from story_writing_agents.interactive_terminal import (
    InteractiveExternalViewer,
    InteractiveTerminal, InteractiveTranscriptViewer,
)
from story_writing_agents.interactive_terminal import _driver as driver_module
from story_writing_agents.interactive_terminal import (
    _external_view as external_view_module,
)
from story_writing_agents.interactive_terminal._external_view import (
    ExternalViewUnavailableError, ExternalTerminalIO,
    ExternalViewerHost,
)
from tests._external_view_support import _raw_driver, _Host, PortableTerminalScreen


class ExternalViewContractTests(unittest.TestCase):
    def test_protocol_surface_and_plain_line_event_vocabulary_are_exact(self) -> None:
        self.assertEqual(
            external_view_module.__all__,
            ["ExternalViewOperation", "ExternalViewerHost"],
        )
        values = ("q", " quit ", "j", "down", "k", "up", "pgdn", "pgup", "n", "N", "m", "h", "?", "esc", "c", "clear", "g 17", "/ provider CODEX", "", "g", "/ provider", "g 1\t2", "/ provider x\tbad", "개요", "x" * 8192)
        for value in values:
            with self.subTest(value=value[:40]):
                self.assertEqual(external_view_module._line_view_event(value), "line\t" + value)
        self.assertEqual(external_view_module._line_view_event("x" * 8193), "key\tunknown")
        with self.assertRaises(ValueError):
            external_view_module._line_view_event("q\n")

    def test_frame_validation_allows_only_printable_newline_and_authorized_sgr(
        self,
    ) -> None:
        from story_writing_agents.interactive_terminal import MenuTheme
        from story_writing_agents.writing_editor_advice_panel import AdviceBounds, AdvicePanel, paint_advice_panel
        from story_writing_agents.writing_editor_canvas import EditorCanvas

        timestamp = "문체·표현 · 12-28 22:54"
        history = AdvicePanel(AdviceBounds(106, 0, 24, 3), focus="review")
        history.button(0, "저장본 검토", "review", "2", column=1, height=3, label_row=0)
        history.line(1, timestamp, role="paper")
        canvas = EditorCanvas(131, 3, MenuTheme.DARK, color=False)
        canvas.put(1, 130, "│")
        paint_advice_panel(canvas, history)
        self.assertEqual(canvas.render().splitlines()[1], " " * 106 + timestamp + " │")

        plain = "header\nbody 한🙂"
        colored = "\x1b[31mheader\x1b[0m"
        self.assertEqual(
            external_view_module._require_external_view_frame(
                plain,
                color_enabled=False,
            ),
            plain,
        )
        self.assertEqual(
            external_view_module._require_external_view_frame(
                colored,
                color_enabled=True,
            ),
            colored,
        )
        for unsafe, color in (
            (colored, False),
            ("\x1b[2J", True),
            ("carriage\rreturn", False),
            ("nul\x00", False),
            ("bidi\u202e", False),
            ("separator\u2028", False),
        ):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                external_view_module._require_external_view_frame(
                    unsafe,
                    color_enabled=color,
                )

    def test_plain_terminal_borrows_callbacks_is_non_tty_and_discards_state(
        self,
    ) -> None:
        reads = iter(("/ provider codex", "esc", "n", "q", "q"))
        prompts: list[str] = []
        writes: list[str] = []

        def read_line(prompt: str) -> str:
            prompts.append(prompt)
            return next(reads)

        terminal = InteractiveTerminal(read_line, writes.append, width=72)
        viewer = InteractiveExternalViewer(terminal)
        observed: list[object] = []

        def operation(host: ExternalViewerHost) -> None:
            observed.extend((host.terminal_size(), host.color_enabled()))
            host.present("plain frame")
            observed.append(host.read_event())
            observed.append(host.read_event())
            observed.append(host.read_event())
            observed.append(host.read_event())
            host.close_view()
            self.assertIsNone(host.read_event())

        viewer.open(operation)
        self.assertEqual(observed, [
            (72, 24), False, "line\t/ provider codex", "line\tesc",
            "line\tn", "line\tq",
        ])
        self.assertEqual(writes, ["plain frame\n"])
        self.assertEqual(prompts, [""] * 4)

        viewer.open(lambda host: observed.append(host.read_event()))
        self.assertEqual(observed[-1], "line\tq")

    def test_plain_terminal_refuses_transient_view_without_presenting_content(self) -> None:
        writes: list[str] = []
        terminal = InteractiveTerminal(lambda _prompt: "q", writes.append)
        operation = mock.Mock()

        with self.assertRaises(ExternalViewUnavailableError):
            InteractiveExternalViewer(terminal).open(operation, transient_only=True)

        operation.assert_not_called()
        with self.assertRaises(ExternalViewUnavailableError):
            InteractiveExternalViewer(terminal).open_owned(operation)
        operation.assert_not_called()
        self.assertEqual(writes, [])

        with self.assertRaises(ExternalViewUnavailableError):
            InteractiveExternalViewer(terminal).open(operation, editor_keys=True)
        operation.assert_not_called()
        self.assertEqual(writes, [])

        from asyncio import Runner
        from story_writing_agents.interactive_terminal import MenuTheme
        from story_writing_agents.writing_advisory_host import AdvisoryCommandOutcome
        from story_writing_agents.writing_advice_requests import AdviceAuthenticationSnapshot
        from story_writing_agents.writing_command_requests import WritingCommandRequestSnapshot, WritingCommandRequests
        from story_writing_agents.writing_command_terminal import run_file_command, run_file_command_on_host
        from story_writing_agents.writing_commands import CommandResult, CommandStatus
        from story_writing_agents.writing_request_auth import request_browser_authentication

        login = mock.AsyncMock()
        local = mock.Mock(return_value=AdvisoryCommandOutcome(CommandResult(CommandStatus.COMPLETED)))

        async def file_command():
            self.assertFalse(await request_browser_authentication("antigravity", login))
            return local()

        with Runner() as runner:
            owner = WritingCommandRequests(runner)
            original = owner.start(file_command)
            result = run_file_command(terminal, MenuTheme.LIGHT, owner, original)
            self.assertIs(result.result.status, CommandStatus.COMPLETED)
            with self.assertRaises(ValueError):
                owner.poll(original.operation_id)
        local.assert_called_once_with()
        login.assert_not_called()
        self.assertEqual(writes, [])

        outcome = AdvisoryCommandOutcome(CommandResult(CommandStatus.COMPLETED))
        states = [
            WritingCommandRequestSnapshot("operation", "running", AdviceAuthenticationSnapshot("antigravity", status))
            for status in ("required", "signing_in", "authenticated")
        ]
        terminal_labels = ("Google 로그인이 필요합니다.", "브라우저에서 로그인하세요.", "로그인이 완료되었습니다. 원래 요청 확인 중")
        for size in ((38, 12), (100, 30)):
            host = mock.Mock()
            host.terminal_size.return_value = size
            host.color_enabled.return_value = False
            host.read_event.return_value = "key\tnoop"
            requests = mock.Mock()
            requests.poll.side_effect = [*states, WritingCommandRequestSnapshot("operation", "settled", outcome=outcome)]
            self.assertIs(run_file_command_on_host(host, MenuTheme.LIGHT, requests, states[0]), outcome)
            frames = [call.args[0] for call in host.present.call_args_list]
            self.assertEqual(len(frames), len(terminal_labels))
            for label, frame in zip(terminal_labels, frames, strict=True):
                self.assertIn(label, frame)

    def test_viewer_and_callback_opener_reject_non_boolean_transient_flag(self) -> None:
        writes: list[str] = []
        read_line = mock.Mock(return_value="q")
        terminal = InteractiveTerminal(read_line, writes.append)
        operation = mock.Mock()

        for value in (1, None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(TypeError, "transient_only must be a bool"):
                    InteractiveExternalViewer(terminal).open(  # type: ignore[arg-type]
                        operation, transient_only=value
                    )
                with self.assertRaisesRegex(TypeError, "transient_only must be a bool"):
                    terminal._external_view_open(  # type: ignore[arg-type]
                        operation, transient_only=value
                    )

        operation.assert_not_called()
        read_line.assert_not_called()
        self.assertEqual(writes, [])

    def test_operation_and_cleanup_failure_precedence_preserves_identity(self) -> None:
        driver, *_rest = _raw_driver("q")
        active = RuntimeError("active")
        cleanup = OSError("cleanup")
        host = _Host(close_failure=cleanup)

        def fail(_host: ExternalViewerHost) -> None:
            raise active

        with self.assertRaises(RuntimeError) as raised:
            driver._run_external_view_operation(fail, host)
        self.assertIs(raised.exception, active)
        self.assertEqual(host.closed, 1)
        cleanup_host = _Host(close_failure=cleanup)
        with self.assertRaises(OSError) as cleanup_raised:
            driver._run_external_view_operation(lambda _host: None, cleanup_host)
        self.assertIs(cleanup_raised.exception, cleanup)


class RawExternalViewLifecycleTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(driver_module._select, "select", return_value=((7,), (), ()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_live_host_owns_geometry_color_events_screen_and_restoration(self) -> None:
        driver, _input, output, fallback, termios = _raw_driver("\x1b[A\x1b[B\x1b[5~\x1b[6~jkb nNmh?cq", width=91, height=27)
        events = []
        def operation(host):
            events.extend((host.terminal_size(), host.color_enabled()))
            host.present("\x1b[36mframe\x1b[0m")
            events.extend(host.read_event() for _ in range(15))
            host.close_view()
        with mock.patch.object(driver_module._select, "select", return_value=((7,), (), ())):
            driver.open_external_view(operation, transient_only=True)
        self.assertEqual(events[:2], [(91, 27), True])
        self.assertEqual(events[2:], ["key\tup", "key\tdown", "key\tpage_up", "key\tpage_down"] + ["text\t" + c for c in "jkb nNmh?cq"])
        fallback.assert_not_called()
        self.assertEqual((termios.events.count("activate"), termios.events.count("restore")), (1, 1))
        rendered = "".join(output.records)
        self.assertEqual(rendered.count(driver_module._EXTERNAL_VIEW_SCREEN_ENTER), 1)
        self.assertEqual(rendered.count(driver_module._VIEWER_SCREEN_EXIT), 1)
        self.assertIn("\x1b[36mframe\x1b[0m", rendered)
        self._exercise_editor_paint()
        self._exercise_resized_dropdown()

        driver, input_stream, _output, _fallback, _termios = _raw_driver("€J")
        events = []
        with mock.patch.object(driver_module.time, "monotonic", side_effect=[100.0, 100.1, 100.4, 101.0, 101.0, 101.1, 102.0, 102.0]), \
             mock.patch.object(driver_module._select, "select", side_effect=[((7,), (), ()), ((), (), ()), ((7,), (), ()), ((7,), (), ()), ((7,), (), ())]) as poll:
            driver.open_external_view(lambda host: events.extend(host.read_event() for _ in range(3)))
        self.assertEqual(events, ["idle", "text\t€", "text\tJ"])
        self.assertEqual(input_stream.characters, [])
        self.assertAlmostEqual(poll.call_args_list[0].args[3], 0.4)
        self.assertAlmostEqual(poll.call_args_list[1].args[3], 0.1)

        from story_writing_agents.interactive_terminal._model import Notice, Record
        from tests.collaboration_contract_fixture import CONVERSATION_ID, contract_batches, measured_batch, store_batch
        history = ()
        batches = contract_batches(CONVERSATION_ID)
        for name in ("proposal", "confirmation", "running", "calls", "result", "completion"):
            history = store_batch(history, measured_batch(batches[name]))
        history = tuple(replace(event, payload=replace(event.payload, message=event.payload.message + "\n\n" + "Transcript page fixture.\n\n" * 80))
                        if type(event.payload) is CollaborationLeadJudgmentPayload else event for event in history)
        # Portable terminals may archive ED2 even in an alternate buffer. The
        # model also wraps eagerly at the right margin, exposing bottom-row leaks.
        leaky = PortableTerminalScreen(); before_leak = leaky.snapshot()
        leaky.write("\x1b[?1049hPRIVATE\x1b[2J\x1b[?1049l")
        self.assertNotEqual(leaky.snapshot(), before_leak)
        leaky = PortableTerminalScreen()
        leaky.write("\x1b[?1049h\x1b[27;1H" + "x" * 91 + "\x1b[?1049l")
        self.assertNotEqual(leaky.snapshot(), before_leak)
        pager_keys = "b bgG Gbgq"
        legacy_keys = "\x1b[5~\x1b[6~\x1b[5~\x1b[H\x1b[F\x1b[6~\x1b[F\x1b[5~\x1b[Hq"
        pager_frames = {}
        for characters, resize, failure in ((pager_keys, False, None), (legacy_keys, False, None),
                (pager_keys, True, None), (legacy_keys, True, None), ("q", False, None), ("\x1b", False, None),
                ("\x03", False, None), ("", False, None), ("qq", False, None),
                ("jk\x1b[B\x1b[A\x1b[6~\x1b[5~\x1b[F\x1b[Hq", True, None),
                ("\x1b[6~" * 80 + "q", False, None),
                ("j", False, "input"), ("q", False, "render")):
            driver, input_stream, output, fallback, termios = _raw_driver(characters)
            screen = PortableTerminalScreen(); baseline = screen.clone()
            original_write, original_read = output.write, input_stream.read1
            def write(value):
                screen.write(value)
                return original_write(value)
            frames = []; original_present = driver_module._RawExternalViewerHost.present
            def present(host, frame):
                frames.append((host.terminal_size(), frame))
                return original_present(host, frame)
            reads = 0
            def read(size):
                nonlocal reads
                reads += 1
                if failure == "input":
                    raise RuntimeError("viewer input failed")
                if resize and reads == 1:
                    screen.resize(47, 10); baseline.resize(47, 10)
                    driver._os_provider().get_terminal_size = lambda _fd: os.terminal_size((47, 10))
                return original_read(size)
            writes = []
            terminal = InteractiveTerminal(lambda _prompt: self.fail("fallback input"), writes.append)
            terminal._external_view_open = driver.open_external_view
            viewer = InteractiveTranscriptViewer(terminal)
            def open_view():
                viewer.open(history, request=Record("context", title="Transcript request", content="개요 e\u0301🙂"),
                    result=Notice("Transcript returned all records."), continuation=Notice("Continuation hint"))
            from story_writing_agents.interactive_terminal import _transcript_view
            render = _transcript_view.render_component
            with mock.patch.object(output, "write", side_effect=write), mock.patch.object(input_stream, "read1", side_effect=read), mock.patch.object(driver_module._RawExternalViewerHost, "present", autospec=True, side_effect=present):
                if failure:
                    with mock.patch.object(_transcript_view, "render_component", side_effect=RuntimeError("viewer render failed") if failure == "render" else render):
                        with self.assertRaisesRegex(RuntimeError, "viewer " + failure + " failed"):
                            open_view()
                else:
                    open_view()
                    if characters == "qq":
                        self.assertEqual(screen.snapshot(), baseline.snapshot())
                        open_view()
            self.assertEqual(screen.snapshot(), baseline.snapshot(), (characters, resize, failure))
            self.assertFalse(screen.alternate); self.assertEqual(screen.pending, "")
            self.assertEqual(writes, []); fallback.assert_not_called()
            self.assertEqual(termios.events.count("activate"), termios.events.count("restore"))
            self.assertTrue(all(len(frame.split("\n")) <= size[1] for size, frame in frames))
            if characters in (pager_keys, legacy_keys):
                ranges = [tuple(map(int, re.search(r"Transcript (\d+)-(\d+)/(\d+)", frame.split("\n")[-1]).groups())) for _, frame in frames]
                body, total = frames[-1][0][1] - 1, ranges[-1][2]
                maximum = total - body
                expected = [(offset + 1, min(offset + body, total), total) for offset in (0, body, 0, maximum, maximum - body, 0)]
                self.assertEqual(ranges, ([ranges[0]] if resize else []) + expected)
                if characters == pager_keys:
                    pager_frames[resize] = frames
                else:
                    self.assertEqual(frames, pager_frames[resize])
                self.assertIn("b/Space page", frames[0][1]); self.assertIn("g/G top/bottom", frames[0][1])
            if resize:
                self.assertEqual(frames[-1][0], (47, 10)); self.assertIn("Transcript 1-", frames[-1][1])
            transcript = "".join(output.records)
            self.assertEqual(transcript.count("\x1b[?1049h"), transcript.count("\x1b[?1049l"))
            if characters.startswith("\x1b[6~"):
                self.assertTrue(all(event.event_id not in transcript for event in history))
                self.assertIn(next(event.payload.message.split("\n\n", 1)[0] for event in history if type(event.payload) is CollaborationLeadJudgmentPayload), transcript)
                self.assertIn("Visible lead synthesis.", transcript)
                self.assertNotIn("Provider call", transcript)
                self.assertIn("Input tokens: 0 | Output tokens: 2", re.sub(r"\x1b\[[0-9;]*m", "", transcript))
                self.assertIn("Continuation hint", transcript)
        plain_writes = []
        with self.assertRaises(ExternalViewUnavailableError):
            InteractiveTranscriptViewer(InteractiveTerminal(lambda _p: "q", plain_writes.append)).open(
                history, request=Record("context"), result=Notice("PRIVATE transcript"))
        self.assertEqual(plain_writes, [])

    def _exercise_resized_dropdown(self) -> None:
        from story_writing_agents.writing_editor_dropdown import read_dropdown

        options = [("First", True, None), ("Second", True, None)]
        for keys, expected in (
            ("\r", 0), ("2", 1), ("\x1b[C", "Tools"), ("\x12", "Tools"),
            ("\x1b[<65;22;5M\r", 0), ("\x1b[<0;22;4M\x1b[<0;22;4m2", 1),
            ("\x1b[<35;2;2M\x1b[<0;12;3M\x1b[<0;12;3m2", 1),
        ):
            driver, stream, *_ = _raw_driver(keys, width=100, height=30)
            read_byte = stream.read1
            present = mock.Mock(return_value=True)

            def resize_and_read(size):
                driver._os_provider().get_terminal_size = lambda _fd: os.terminal_size((38, 12))
                return read_byte(size)

            def open_documents(host):
                self.assertEqual(read_dropdown(host, "Documents", options, present), expected, repr(keys))

            with mock.patch.object(stream, "read1", side_effect=resize_and_read):
                driver.open_external_view(open_documents, editor_keys=True, pointer_events=True)
            self.assertEqual([call.args[0] for call in present.call_args_list], [(100, 30), (38, 12)])
            for call, left in zip(present.call_args_list, (17, 11)):
                size, box, lines, name = call.args
                self.assertEqual((name, box.left, box.top), ("Documents", left, 4))
                self.assertLessEqual(box.left + box.width, size[0] - 1)
                self.assertEqual(lines[0], "┌" + "─" * (box.width - 2) + "┐")
                self.assertEqual(lines[-1], "└" + "─" * (box.width - 2) + "┘")

    def _exercise_editor_paint(self) -> None:
        driver, _input, output, fallback, termios = _raw_driver("", width=20, height=4, stateful_terminal=True)
        screen = PortableTerminalScreen(20, 4)
        primary = screen.clone()
        original_write = output.write

        def write(value):
            screen.write(value)
            return original_write(value)

        def operation(host):
            size = (20, 4)
            frame = "heading\n가나\u3000다라\nfooter"
            self.assertTrue(host.present_editor_frame(frame, size=size, cursor=(1, 4)))
            self.assertEqual((output.records[-1].count("\x1b[2K"), screen.cursor), (4, (1, 4)))
            contiguous = screen.clone()
            contiguous.write("\x1b[2;1H\x1b[2K가나다라\x1b[2;5H마")
            self.assertEqual(contiguous.screen[1][4:8:2], ["마", "라"])
            for marked in ("ㅁ", "마", "만"):
                overlay = screen.clone()
                overlay.write(marked)
                self.assertEqual(overlay.screen[1][4:10:2], [marked, "다", "라"])
            self.assertEqual(screen.screen[1][4:10:2], ["\u3000", "다", "라"])

            writes = len(output.records)
            self.assertTrue(host.present_editor_frame(frame, size=size, cursor=(1, 4)))
            with mock.patch.object(driver_module._select, "select", return_value=((), (), ())):
                self.assertEqual(host.read_event(), "idle")
            with self.assertRaises(ValueError):
                host.present_editor_frame(frame + "\x1b[2J", size=size, cursor=(1, 4))
            with self.assertRaises(ValueError):
                host.present_editor_frame(frame, size=size, cursor=(4, 0))
            with mock.patch.object(driver._os_provider(), "get_terminal_size", side_effect=OSError("size unavailable")):
                with self.assertRaises(ExternalViewUnavailableError):
                    host.present_editor_frame(frame, size=size, cursor=(1, 4))
            self.assertEqual(len(output.records), writes)

            self.assertTrue(host.present_editor_frame(frame, size=size, cursor=(1, 2)))
            self.assertEqual((output.records[-1].count("\x1b[2K"), screen.cursor), (0, (1, 2)))
            edited = frame.replace("가나", "가나마")
            self.assertTrue(host.present_editor_frame(edited, size=size, cursor=(1, 6)))
            self.assertEqual((output.records[-1].count("\x1b[K"), screen.cursor), (1, (1, 6)))
            self.assertNotIn("heading", output.records[-1])
            self.assertNotIn("footer", output.records[-1])

            screen.resize(40, 5)
            primary.resize(40, 5)
            driver._os_provider().get_terminal_size = lambda _fd: os.terminal_size((40, 5))
            writes = len(output.records)
            self.assertFalse(host.present_editor_frame(edited, size=size, cursor=(1, 6)))
            self.assertEqual(len(output.records), writes)
            self.assertTrue(host.present_editor_frame(edited, size=(40, 5), cursor=(1, 6)))
            self.assertEqual((output.records[-1].count("\x1b[2K"), screen.cursor), (5, (1, 6)))

        with mock.patch.object(output, "write", side_effect=write):
            driver.open_external_view(operation, editor_keys=True)
        self.assertEqual(screen.snapshot(), primary.snapshot())
        self.assertEqual(termios.attributes, termios.original)
        fallback.assert_not_called()

        driver, _input, output, _fallback, _termios = _raw_driver("", width=20, height=4, stateful_terminal=True)

        def toggle_caret(host):
            host.present_editor_frame("draft", size=(20, 4), cursor=None)
            self.assertNotIn("\x1b[?25l", "".join(output.records))
            host.set_editor_caret("#5FD7FF")
            self.assertFalse(host.present_editor_frame("menu", size=(38, 12), cursor=None))
            self.assertNotIn("\x1b[?25l", "".join(output.records))
            host.present_editor_frame("menu", size=(20, 4), cursor=None)
            host.present_editor_frame("menu", size=(20, 4), cursor=None)
            host.present_editor_frame("draft", size=(20, 4), cursor=(0, 2))
            host.present("panel")

        driver.open_external_view(toggle_caret, editor_keys=True)
        painted = "".join(output.records)
        self.assertEqual(re.findall(r"\x1b\[\?25([hl])", painted), list("lhlh"))
        self.assertLess(painted.index("\x1b[1;3H"), painted.index("\x1b[?25h"))
        self.assertLess(painted.rindex("\x1b[?25h"), painted.index(driver_module._VIEWER_SCREEN_EXIT))

        for program in ("iTerm.app", "Apple_Terminal"):
            driver, _input, output, fallback, termios = _raw_driver("", stateful_terminal=True)
            failure = RuntimeError("editor closed during a press")

            def point_and_close(host):
                self.assertIn("\x1b[?1003h", "".join(output.records))
                host.set_pointer_shape("hand2")
                host.set_pointer_shape("xterm")
                raise failure

            with mock.patch.dict(os.environ, {"TERM_PROGRAM": program, "TMUX": "", "STY": ""}), self.assertRaises(RuntimeError) as raised:
                driver.open_external_view(point_and_close, editor_keys=True, pointer_events=True, pointer_motion=True)
            self.assertIs(raised.exception, failure)
            transcript = "".join(output.records)
            for mode in (1000, 1006, 1003):
                enabled, disabled = f"\x1b[?{mode}h", f"\x1b[?{mode}l"
                self.assertLess(transcript.index(enabled), transcript.index(disabled))
                self.assertLess(transcript.index(disabled), transcript.index("\x1b[?1049l"))
            shapes = re.findall(r"\x1b\]22;([^\x07\x1b]*)(?:\x07|\x1b\\)", transcript)
            self.assertEqual(shapes, ["hand2", "xterm", ""] if program == "iTerm.app" else [])
            self.assertEqual(termios.attributes, termios.original)
            fallback.assert_not_called()

    def test_physical_input_has_no_viewer_bindings_prompts_or_history(self) -> None:
        text = "/gGqjkb nNmh?cJK개요😀e\u0301"
        controls = "\r\n\x08\x7f\x01\x05\x15\x0b\x17\x03\x04\t"
        names = ("enter", "enter", "backspace", "backspace", "ctrl_a", "ctrl_e", "ctrl_u", "ctrl_k", "ctrl_w", "interrupt", "eof", "unknown")
        driver, _input, output, fallback, termios = _raw_driver(text + controls)
        events = []
        driver.open_external_view(lambda host: events.extend(host.read_event() for _ in range(len(text + controls))))
        self.assertEqual(events, ["text\t" + c for c in text] + ["key\t" + n for n in names])
        self.assertEqual((output.records[0], output.records[-1]), ("\x1b[?1049h", "\x1b[?1049l"))
        self.assertNotIn("\x1b[2J", "".join(output.records))
        self.assertEqual((termios.events.count("activate"), termios.events.count("restore")), (1, 1))
        fallback.assert_not_called()
        self.assertEqual(driver._history_state, driver_module.MainInputHistoryState())

    def test_escape_sequences_are_physical_bounded_and_drained(self) -> None:
        for suffix, expected in (("[C", "right"), ("OD", "left"), ("[H", "home"), ("OF", "end"), ("[3~", "delete"), ("[Z", "unknown_escape"), ("[" + "0" * 40 + "Z", "unknown_escape")):
            with self.subTest(suffix=suffix):
                driver, _input, output, fallback, _termios = _raw_driver("\x1b" + suffix + "q")
                events = []
                with mock.patch.object(driver_module._select, "select", return_value=((7,), (), ())):
                    driver.open_external_view(lambda host: events.extend((host.read_event(), host.read_event())))
                self.assertEqual(events, ["key\t" + expected, "text\tq"])
                self.assertNotIn("Search", "".join(output.records))
                fallback.assert_not_called()
        driver, _input, _output, _fallback, _termios = _raw_driver("\x1bq")
        events = []
        with mock.patch.object(driver_module._select, "select", side_effect=[((7,), (), ()), ((), (), ()), ((7,), (), ())]):
            driver.open_external_view(lambda host: events.extend((host.read_event(), host.read_event())))
        self.assertEqual(events, ["key\tescape", "text\tq"])

        from story_writing_agents.interactive_terminal.selected_commit_view import SelectedCommitView

        terminal = InteractiveTerminal(mock.Mock(), mock.Mock())
        view = mock.Mock(spec=ExternalViewerHost)
        view.terminal_size.return_value = (38, 8)
        view.color_enabled.return_value = False
        first, last = "Warning line 01", "Warning line 11"
        warnings = "\n".join(f"Warning line {line:02d}" for line in range(1, 12))
        steps = (
            ("text\ti", "창을 넓혀 주세요", False, 8),
            ("text\ti", "창을 넓혀 주세요", False, 12),
            ("text\ti", first, False, 12),
            ("key\tpage_down", first, False, 12),
            ("text\tq", last, True, 12),
            ("text\ti", last, True, 8),
            ("text\ti", "창을 넓혀 주세요", False, 12),
            ("text\ti", first, False, 12),
            ("key\tpage_down", first, False, 12),
            ("text\ti", last, True, 12),
        )
        route = iter(steps)

        def next_event():
            event, visible, can_ignore, rows = next(route)
            frame = view.present.call_args.args[0]
            self.assertIn(visible, frame)
            self.assertEqual("I Ignore once" in frame, can_ignore)
            self.assertEqual("[Ignore once]" in frame, can_ignore)
            view.terminal_size.return_value = (38, rows)
            if event.startswith("["):
                offset = frame.index(event)
                row = frame.count("\n", 0, offset) + 1
                column = 1 + sum(2 if ord(char) >= 0xAC00 and ord(char) <= 0xD7A3 else 1
                                 for char in frame[frame.rfind("\n", 0, offset) + 1:offset])
                return f"pointer\t0\t{column}\t{row}\tM"
            return event

        view.read_event.side_effect = next_event
        with mock.patch.object(
            terminal, "_external_view_open", side_effect=lambda operation, **_options: operation(view)
        ) as opener:
            selected = SelectedCommitView(terminal)
            self.assertTrue(selected.confirm("Review warnings", warnings, "Ignore once", "i"))
            self.assertEqual(view.read_event.call_count, len(steps))

            pointer_steps = (
                ("pointer\t0\t1\t2\tM", first, False, 12),
                ("[다음]", first, False, 12),
                ("[Ignore once]", last, True, 8),
                ("pointer\t0\t1\t2\tM", "창을 넓혀 주세요", False, 12),
                ("[다음]", first, False, 12),
                ("[Ignore once]", last, True, 12),
            )
            route = iter(pointer_steps)
            self.assertTrue(selected.confirm("Review warnings", warnings, "Ignore once", "i"))

            keyboard_steps = (
                ("key\tpage_down", first, False, 12),
                ("key\ttab", last, True, 12),
                ("key\tenter", ">[Ignore once]", True, 12),
            )
            route = iter(keyboard_steps)
            self.assertTrue(selected.confirm("Review warnings", warnings, "Ignore once", "i"))
            route = iter((("[취소]", first, False, 12),))
            self.assertFalse(selected.confirm("Review warnings", warnings, "Ignore once", "i"))
            route = iter((("key\tenter", ">[취소]", True, 12),))
            self.assertFalse(selected.confirm("Review warnings", first, "Ignore once", "i"))
            self.assertEqual(view.read_event.call_count, len(steps) + len(pointer_steps) + len(keyboard_steps) + 2)
        self.assertEqual(opener.call_args.kwargs, {"transient_only": True, "pointer_events": True})

        for editor_keys, pointer_events, expected in (
            (False, False, ("unknown_escape", "unknown_escape", *("unknown",) * 8)),
            (True, False, ("f2", "f2", "tab", *("unknown",) * 5, "ctrl_s", "ctrl_q")),
            (True, True, ("f2", "f2", "tab", "ctrl_g", "ctrl_o", "ctrl_p", "ctrl_r", "ctrl_x", "ctrl_s", "ctrl_q")),
        ):
            driver, _input, output, fallback, _termios = _raw_driver("\x1bOQ\x1b[12~\t\x07\x0f\x10\x12\x18\x13\x11q")
            joined = "👩\u200d💻"
            events = []

            def operation(host):
                if editor_keys:
                    host.present(joined)
                else:
                    with self.assertRaises(ValueError):
                        host.present(joined)
                events.extend(host.read_event() for _ in range(len(expected) + 1))

            driver.open_external_view(operation, editor_keys=editor_keys, pointer_events=pointer_events)
            self.assertEqual(events, [*("key\t" + key for key in expected), "text\tq"])
            self.assertEqual(joined in "".join(output.records), editor_keys)
            fallback.assert_not_called()

        # The same SGR input is offered to three kinds of borrowed views.
        wire = "\x1b[<35;8;4M\x1b[<32;8;4M\x1b[<35;8;4m\x1b[<0;8;4M\x1b[<0;8;4m\x1b[<65;8;4Mq"
        for editor_keys, motion in ((False, False), (True, False), (True, True)):
            driver, _input, output, fallback, _termios = _raw_driver(wire)
            events = []
            terminal = InteractiveTerminal(mock.Mock(), mock.Mock())
            with mock.patch.object(terminal, "_external_view_open", side_effect=driver.open_external_view):
                InteractiveExternalViewer(terminal).open(
                    lambda host: events.extend(host.read_event() for _ in range(7)),
                    editor_keys=editor_keys, pointer_events=True, pointer_motion=motion,
                )
            unknown = "key\tunknown_escape"
            self.assertEqual(events, [
                "pointer\t35\t8\t4\tM" if motion else unknown,
                "pointer\t32\t8\t4\tM" if motion else unknown, unknown,
                "pointer\t0\t8\t4\tM", "pointer\t0\t8\t4\tm", "pointer\t65\t8\t4\tM", "text\tq",
            ])
            self.assertEqual("\x1b[?1003h" in "".join(output.records), motion)
            fallback.assert_not_called()

    def test_escape_partial_utf8_deadline_stops_byte_reads_and_restores_terminal(self) -> None:
        driver, input_stream, output, fallback, termios = _raw_driver("€J")
        captured = []; timeout = TimeoutError("owned deadline"); custom = ValueError("owned readiness")
        def operation(transport):
            captured.append(transport); driver._typeahead_buffer.append("Q")
            ready = mock.Mock(side_effect=[None, timeout])
            self.assertEqual(transport.read_character(ready), "Q"); ready.assert_not_called()
            with self.assertRaises(TimeoutError) as raised: transport.read_character(ready)
            self.assertIs(raised.exception, timeout)
            self.assertEqual(input_stream.characters, [0x82, 0xAC, ord("J")])
            self.assertEqual(transport.read_character(), "€")
            with self.assertRaises(ValueError) as raised: transport.read_character(mock.Mock(side_effect=custom))
            self.assertIs(raised.exception, custom)
            self.assertEqual(transport.read_character(), "J")
        with mock.patch.object(input_stream, "read1", wraps=input_stream.read1) as reads:
            driver.open_owned_external_view(operation)
        self.assertEqual(reads.call_args_list, [mock.call(1)] * 4)
        self.assertEqual(input_stream.characters, []); self.assertEqual(output.records, [])
        self.assertEqual(termios.events.count("activate"), 0); fallback.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "transport.*closed"): captured[0].read_character()

    def test_escape_drain_bound_fails_closed_and_restores_terminal(self) -> None:
        driver, input_stream, output, fallback, termios = _raw_driver("\x1b[" + "0" * 4096 + "q")
        with (
            mock.patch.object(driver_module.time, "monotonic", return_value=100.0),
            mock.patch.object(driver_module._select, "select", return_value=((7,), (), ())),
            self.assertRaisesRegex(ValueError, "drain bound"),
        ):
            driver.open_external_view(lambda host: host.read_event())
        self.assertEqual(input_stream.characters, [ord("q")])
        self.assertEqual(termios.events.count("restore"), 1)
        self.assertEqual("".join(output.records).count(driver_module._VIEWER_SCREEN_EXIT), 1)
        fallback.assert_not_called()

    def test_real_library_raw_and_line_fallback_have_equal_search_behavior(self) -> None:
        import io, re, jsonl_viewer
        from jsonl_viewer import ViewerSpec, ViewerTerminal, view_jsonl
        from jsonl_viewer import _terminal
        source = ('{"content":"개요 one 개요 one"}\n{"content":"other"}\n').encode()
        spec = ViewerSpec("s", "c", "a", input_protocol="keys"); command = "/ 개요 one\nn\nesc\nq\n"
        standalone_output = io.StringIO()
        view_jsonl(source, spec, terminal=ViewerTerminal(io.StringIO(command), standalone_output, no_color=True))
        lines = iter(command.splitlines()); story_output = []
        viewer = InteractiveExternalViewer(InteractiveTerminal(lambda prompt: next(lines), story_output.append, width=80))
        viewer.open(lambda host: view_jsonl(source, spec, host))
        driver, _input, output, fallback, termios = _raw_driver("/wrong\x15개요 one\nnq")
        with mock.patch.object(_terminal, "termios", termios), mock.patch.object(_terminal, "tty", SimpleNamespace(setcbreak=lambda descriptor, when: None)), mock.patch.dict(os.environ, {"TERM": "xterm-256color", "COLUMNS": "200"}):
            driver.open_owned_external_view(lambda transport: view_jsonl(source, spec, terminal=ViewerTerminal(transport.input_stream, transport.output_stream, transport.read_character, True), transient_only=True))
        for rendered in ("".join(story_output), standalone_output.getvalue(), "".join(output.records)):
            self.assertIn("2/2 occurrences • Search all text='개요 one'", rendered)
            self.assertIn("개요 one ⟦개요 one⟧", re.sub(r"\x1b\[[0-9;]*m", "", rendered))
            self.assertNotIn("U0015", rendered)
        self.assertEqual("".join(output.records).count("\x1b[?1049h"), 1)
        self.assertEqual("".join(output.records).count("\x1b[?1000h"), 1)
        fallback.assert_not_called(); self.assertEqual(source, ('{"content":"개요 one 개요 one"}\n{"content":"other"}\n').encode())

    def test_fallback_never_acquires_raw_or_ansi_and_maps_interrupt_eof(self) -> None:
        driver, _input, output, fallback, termios = _raw_driver(
            "",
            tty=False,
            answers=(KeyboardInterrupt(), EOFError()),
            width=43,
        )
        observed: list[object] = []

        def operation(host: ExternalViewerHost) -> None:
            observed.extend((host.terminal_size(), host.color_enabled()))
            host.present("fallback frame")
            observed.append(host.read_event())
            observed.append(host.read_event())

        driver.open_external_view(operation)
        self.assertEqual(observed, [(80, 24), False, "key\tinterrupt", None])
        self.assertEqual("".join(output.records), "fallback frame\n")
        self.assertEqual(termios.events, [])
        self.assertEqual(fallback.call_count, 2)

    def test_transient_view_refuses_line_fallback_before_writing_content(self) -> None:
        driver, _input, output, fallback, termios = _raw_driver(
            "", tty=False
        )
        operation = mock.Mock()

        with self.assertRaises(ExternalViewUnavailableError):
            driver.open_external_view(operation, transient_only=True)

        operation.assert_not_called()
        self.assertEqual(output.records, [])
        self.assertEqual(termios.events, [])
        fallback.assert_not_called()

    def test_driver_rejects_non_boolean_transient_flag_before_terminal_access(self) -> None:
        driver, _input, output, fallback, termios = _raw_driver("q")
        operation = mock.Mock()

        for value in (1, None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(TypeError, "transient_only must be a bool"):
                    driver.open_external_view(  # type: ignore[arg-type]
                        operation, transient_only=value
                    )

        operation.assert_not_called()
        self.assertEqual(output.records, [])
        self.assertEqual(termios.events, [])
        fallback.assert_not_called()

    def test_reentry_and_progress_overlap_are_rejected_then_latch_releases(
        self,
    ) -> None:
        driver, _input, _output, _fallback, _termios = _raw_driver("qq")
        reentry: list[BaseException] = []

        def operation(host: ExternalTerminalIO) -> None:
            try:
                driver.open_owned_external_view(lambda _nested: None)
            except BaseException as failure:
                reentry.append(failure)
            self.assertEqual(host.read_character(), "q")

        driver.open_owned_external_view(operation)
        self.assertIsInstance(reentry[0], RuntimeError)
        self.assertIn("already active", str(reentry[0]))
        driver.open_owned_external_view(
            lambda host: self.assertEqual(host.read_character(), "q")
        )

        driver._progress_active = True
        called = False

        def prohibited(_host: ExternalTerminalIO) -> None:
            nonlocal called
            called = True

        with self.assertRaisesRegex(RuntimeError, "overlap terminal progress"):
            driver.open_owned_external_view(prohibited)
        self.assertFalse(called)
        driver._progress_active = False

    def test_active_failure_survives_screen_and_restoration_cleanup(self) -> None:
        driver, _input, output, _fallback, termios = _raw_driver("q")
        active = RuntimeError("PRIVATE active viewer failure")
        cleanup = OSError("PRIVATE restoration failure")
        termios.restoration_failure = cleanup

        def operation(_host: ExternalViewerHost) -> None:
            output.failure = OSError("screen cleanup")
            raise active

        with self.assertRaises(RuntimeError) as raised:
            driver.open_external_view(operation)
        self.assertEqual(
            str(raised.exception), "interactive terminal restoration failed"
        )
        self.assertIs(raised.exception.__cause__, cleanup)
        self.assertTrue(
            any(
                "another interactive input failure" in note
                for note in raised.exception.__notes__
            )
        )

        driver, _input, output, _fallback, termios = _raw_driver("", stateful_terminal=True)
        set_caret = "\x1b[5 q\x1b]12;#5FD7FF\x07"
        reset_caret = "\x1b[0 q\x1b]112\x07"
        write_failure = OSError("editor caret flush failed")

        def flush():
            if output.records[-1] == set_caret:
                raise write_failure

        with mock.patch.object(output, "flush", side_effect=flush), self.assertRaises(OSError) as raised:
            driver.open_external_view(lambda host: host.set_editor_caret("#5FD7FF"), editor_keys=True)
        self.assertIs(raised.exception, write_failure)
        rendered = "".join(output.records[output.records.index(set_caret):])
        self.assertLess(rendered.index(reset_caret), rendered.index(driver_module._VIEWER_SCREEN_EXIT))
        self.assertEqual(termios.attributes, termios.original)


if __name__ == "__main__":
    unittest.main()
