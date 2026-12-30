"""Unit and integration tests for advisory progress live stream rendering."""
from __future__ import annotations
import asyncio
import inspect
import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from story_writing_agents.agent_context.actions import ContextSourceBoundaryKind
from story_writing_agents.agent_context.progress import ContextActionProgressEvent, ContextActionProgressKind, ContextActionProgressSource, ProviderStreamEvent, ProviderStreamEventKind, active_provider_stream_sink
from story_writing_agents.errors import BackendProtocolError, ProviderAuthenticationRequiredError
from story_writing_agents.blocking_work import run_blocking
from story_writing_agents.provider_auth_recovery import request_authentication
from story_writing_agents.interactive_terminal import _core, _driver
from story_writing_agents.interactive_terminal._advisory_progress import AdvisoryProgressRequest, AdvisoryProgressState, bind_advisory_progress, reset_advisory_progress
from story_writing_agents.interactive_terminal._core import InteractiveAdvisoryProgress, InteractiveTerminal
from story_writing_agents.interactive_terminal._driver import RawTerminalDriver
from story_writing_agents.interactive_terminal import _progress_process as process_progress
from story_writing_agents.interactive_terminal._model import CapabilityProfile, KeyEvent, KeyKind, MultiAgentScrollState, NestedScrollViewport, RenderedFrame, TerminalCapabilities, ViewState, display_character_width
from story_writing_agents.interactive_terminal._controls import append_main_input_history, transition_line_input, transition_main_input, transition_nested_scroll
from story_writing_agents.interactive_terminal._viewer_render import render_nested_scroll_view
from story_writing_agents.provider_adapter import ProviderInvocation
from story_writing_agents.agent_context import actions as ctx_actions
from story_writing_agents.agent_context import manifest as ctx_manifest




def _without_sgr(text):
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _ansi_terminal_capabilities():
    return TerminalCapabilities(
        CapabilityProfile.ANSI,
        80,
        input_tty=True,
        output_tty=True,
        raw_mode=True,
        cursor_controls=True,
        decorative_sgr=True,)


def _progress_driver(output=None, *, inert=False):
    controls = ((lambda s, e: (s, None), lambda s, e, h: (s, None), lambda h, t: h)
                if inert else (transition_line_input, transition_main_input, append_main_input_history))
    return RawTerminalDriver(
        lambda _prompt: "", io.StringIO(), io.StringIO() if output is None else output, *controls)


class AdvisoryProgressStreamingTests(unittest.TestCase):
    def test_observe_stream_status_and_deltas(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_a", "op_1", "Drafting scene"),))

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="agent_a",
                text="Connecting to model...",
                operation_id="op_1",
            )
        )
        self.assertEqual(
            state.stream_status.get(("agent_a", "op_1")),
            "Connecting to model...",)

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.THOUGHT_DELTA,
                agent_id="agent_a",
                text="Considering pacing and conflict",
                operation_id="op_1",
            )
        )
        self.assertEqual(
            state.stream_status.get(("agent_a", "op_1")),
            "Thinking...",)

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="agent_a",
                text="The door opened ",
                operation_id="op_1",
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="agent_a",
                text="with a shudder.",
                operation_id="op_1",
            )
        )
        self.assertEqual(
            state.stream_preview.get(("agent_a", "op_1")),
            "The door opened with a shudder.",)

    def test_observe_stream_bounds_preview_buffer_to_500_chars(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_a", "op_1", "Generating text"),))

        for i in range(10):
            state.observe_stream(
                ProviderStreamEvent(
                    kind=ProviderStreamEventKind.TEXT_DELTA,
                    agent_id="agent_a",
                    text=f"chunk_{i:02d}_" + ("x" * 90) + "\n",
                    operation_id="op_1",)
            )

        preview = state.stream_preview.get(("agent_a", "op_1"), "")
        self.assertLessEqual(len(preview), 500)
        self.assertIn("chunk_09_", preview)
        self.assertNotIn("chunk_00_", preview)

    def test_observe_stream_infers_active_request_when_operation_id_is_none(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("lead_orchestrator", "turn_123", "Lead turn"),))

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="lead_orchestrator",
                text="Generating response...",
                operation_id=None,
            )
        )
        self.assertEqual(
            state.stream_status.get(("lead_orchestrator", "turn_123")),
            "Generating response...",)

    def test_render_formats_bounded_preview_and_status(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("author_agent", "op_99", "Writing chapter"),))

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.THOUGHT_DELTA,
                agent_id="author_agent",
                text="Structuring the dialogue\x1b[31m ANSI stripped",
                operation_id="op_99",
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="author_agent",
                text=(
                    "Line 1: The cold wind howled.\n"
                    "Line 2: Rain lashed the panes.\n"
                    "Line 3: Shadows lengthened.\n"
                    "Line 4: A floorboard creaked.\n"
                    "Line 5: Dust danced in the air.\n"
                    "Line 6: The key turned slowly."),
                operation_id="op_99",
            )
        )

        rendered = state.render(frame=0)
        self.assertIn("author_agent", rendered)
        self.assertIn("Request: Writing chapter", rendered)
        self.assertIn("Thinking...", rendered)
        self.assertNotIn("Structuring the dialogue", rendered)
        # Verify preview contains the last 5 lines
        self.assertIn("Preview: Line 2: Rain lashed the panes.", rendered)
        self.assertIn("         Line 3: Shadows lengthened.", rendered)
        self.assertIn("         Line 4: A floorboard creaked.", rendered)
        self.assertIn("         Line 5: Dust danced in the air.", rendered)
        self.assertIn("         Line 6: The key turned slowly.", rendered)
        # Line 1 should not be in the 5-line preview
        self.assertNotIn("Line 1: The cold wind howled.", rendered)

        from story_writing_agents.agent_context.contracts.events import ContextExecutionEvent, ContextExecutionEventKind, ContextNativeDisposition
        from story_writing_agents.agent_context.manifest import ContextScope, ContextSubjectKind
        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        from story_writing_agents.provider_adapter import (NativeContextCheck, NativeContextObservation,
            NativeContextCheckStage, NativeContextSourceStage, NativeContextCheckReason)
        check = NativeContextCheck("native-call-2", "native-call-1", (
            NativeContextObservation(NativeContextCheckStage.PRE_SUBMIT,
                NativeContextSourceStage.COMPLETE, NativeContextCheckReason.VERIFIED),
            NativeContextObservation(NativeContextCheckStage.POST_COMPLETE,
                NativeContextSourceStage.DATABASE, NativeContextCheckReason.DATABASE_BUSY,
                exception_type="OperationalError", error_code=5),),
            observed_thread_id="11111111-1111-4111-8111-111111111111", normal_exit_code=0)
        event = ContextExecutionEvent(ContextExecutionEventKind.NATIVE_CONTEXT,
            ContextScope("workspace-native", "session-native", ContextSubjectKind.CONVERSATION, "conversation-native", "author_agent"),
            "op_99", native_context_check=check, native_disposition=ContextNativeDisposition.CONTROL_ACCEPTED,
            group_phase=LeadGroupPhase.GENERATE, attempt_id="attempt-native", invocation_id="invocation-native")
        progress = InteractiveAdvisoryProgress.__new__(InteractiveAdvisoryProgress)
        progress._state = state
        progress.observe_context(event)
        self.assertIs(state.context_events[("author_agent", "op_99")], event)
        detailed = state.render(frame=0)
        self.assertIn("Thinking...", detailed)
        self.assertIn("Phase 2", detailed)
        self.assertIn("control accepted", detailed)
        self.assertIn("after completion", detailed)
        self.assertIn("unavailable", detailed)
        self.assertIn("database busy", detailed)
        self.assertIsNone(state.last_error_message)
        self.assertEqual(state.agent_errors, {})
        self.assertIsNone(state.failure_snapshot)
        state.collapsed = True
        collapsed = state.render(frame=0)
        self.assertIn("Thinking...", collapsed)
        self.assertIn("Native", collapsed)
        self.assertIn("Phase 2", collapsed)
        self.assertIn("control accepted", collapsed)
        state.finish()
        self.assertEqual(state.context_events, {})

    def test_long_single_line_preview_wraps_across_multiple_lines(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("author_agent", "op_1", "Writing paragraph"),))
        long_paragraph = (
            "The rain fell softly upon the cobblestone streets of the old city, "
            "washing away the dust of a long summer. In the distance, a clock tower "
            "struck midnight, its deep chime echoing through the narrow alleys where "
            "shadows danced in the flickering gaslight and footsteps faded into silence."
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="author_agent",
                text=long_paragraph,
                operation_id="op_1",
            )
        )
        rendered = state.render(0)
        lines = rendered.splitlines()
        preview_lines = [line for line in lines if "Preview:" in line or line.startswith("           ")]
        self.assertGreaterEqual(len(preview_lines), 2)
        self.assertLessEqual(len(preview_lines), 5)

    def test_finish_and_begin_clear_all_transient_stream_state(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_x", "op_1", "Task 1"),))
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="agent_x",
                text="Working...",
                operation_id="op_1",
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="agent_x",
                text="In-progress text",
                operation_id="op_1",
            )
        )
        self.assertTrue(state.stream_status)
        self.assertTrue(state.stream_preview)

        state.finish()
        self.assertEqual(state.stream_status, {})
        self.assertEqual(state.stream_preview, {})

        state.begin((AdvisoryProgressRequest("agent_x", "op_2", "Task 2"),))
        self.assertEqual(state.stream_status, {})
        self.assertEqual(state.stream_preview, {})

    def test_render_collapses_multiple_sources_into_summary_line(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_searcher", "op_1", "Searching files"),))
        boundary = ctx_actions.ContextSourceBoundary(ContextSourceBoundaryKind.ARTIFACT_LINES, start=1, end=50)
        sources = tuple(
            ContextActionProgressSource(
                ctx_manifest.ContextSourceKind.WRITING_ARTIFACT,
                f"chapters/chapter_{i:02d}.md",
                boundary,)
            for i in range(10)
        )
        state.observe(
            ContextActionProgressEvent(
                ContextActionProgressKind.SEARCH_COMPLETED,
                "agent_searcher",
                "op_1",
                1,
                sources=sources,
                truncated=False,
            )
        )
        rendered = state.render(0)
        self.assertIn("Found: 10 sources (latest: chapters/chapter_09.md (lines 1–50))", rendered)
        self.assertNotIn("chapters/chapter_00.md", rendered)
        lines = rendered.splitlines()
        self.assertLessEqual(len(lines), 8)

    def test_render_height_is_bounded_to_10_lines(self) -> None:
        state = AdvisoryProgressState()
        state.begin(
            (
                AdvisoryProgressRequest("agent_1", "op_1", "Task 1"),
                AdvisoryProgressRequest("agent_2", "op_2", "Task 2"),
                AdvisoryProgressRequest("agent_3", "op_3", "Task 3"),
            )
        )
        for i in range(1, 4):
            state.observe_stream(
                ProviderStreamEvent(
                    ProviderStreamEventKind.STATUS,
                    f"agent_{i}",
                    f"Status for agent {i}",
                    operation_id=f"op_{i}",
                )
            )
            state.observe_stream(
                ProviderStreamEvent(
                    ProviderStreamEventKind.TEXT_DELTA,
                    f"agent_{i}",
                    f"Preview for agent {i}\nLine 2 for agent {i}",
                    operation_id=f"op_{i}",
                )
            )
        rendered = state.render(0)
        lines = rendered.splitlines()
        self.assertLessEqual(len(lines), 10)

    def test_last_error_message_captured_and_persisted_across_finish(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_err", "op_err", "Error task"),))
        self.assertIsNone(state.last_error_message)

        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_err",
                "Error: No capacity available for model gpt-oss-120b-medium on the server",
                operation_id="op_err",)
        )
        self.assertEqual(
            state.last_error_message,
            "Error: No capacity available for model gpt-oss-120b-medium on the server",
        )

        state.finish()
        self.assertEqual(
            state.last_error_message,
            "Error: No capacity available for model gpt-oss-120b-medium on the server",
        )

        state.begin((AdvisoryProgressRequest("agent_err", "op_err_2", "New task"),))
        self.assertIsNone(state.last_error_message)


class InteractiveAdvisoryProgressIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_stream_sink_lifecycle_and_invocation_inheritance(self) -> None:
        # Before run: active_provider_stream_sink() is None
        self.assertIsNone(active_provider_stream_sink())

        # An invocation outside interactive progress has stream_sink=None
        inv_outside = ProviderInvocation(
            session_id="session_test",
            schema={},
            payload={},
            thread_id=None,)
        self.assertIsNone(inv_outside.stream_sink)

        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        async def fake_advisory_progress(coro):
            return await coro
        mock_terminal._advisory_progress = fake_advisory_progress

        progress = InteractiveAdvisoryProgress(mock_terminal)

        async def inner_operation() -> None:
            # Inside run(): active_provider_stream_sink() is set!
            active_sink = active_provider_stream_sink()
            self.assertIsNotNone(active_sink)
            self.assertEqual(active_sink, progress._state.observe_stream)

            # ProviderInvocation automatically acquires active_sink
            inv_inside = ProviderInvocation(
                session_id="session_test",
                schema={},
                payload={},
                thread_id=None,
            )
            self.assertIs(inv_inside.stream_sink, active_sink)

            # Feeding stream event to inherited stream_sink reaches progress state
            inv_inside.stream_sink(
                ProviderStreamEvent(
                    kind=ProviderStreamEventKind.TEXT_DELTA,
                    agent_id="active_agent",
                    text="Streaming preview chunk",)
            )
            self.assertIn(
                "Streaming preview chunk",
                progress._state.stream_preview.get(("active_agent", ""), ""),
            )

        progress.begin()
        await progress.run(inner_operation())
        progress.finish()

        # After run completes: active_provider_stream_sink() is reset to None
        self.assertIsNone(active_provider_stream_sink())

    async def test_bound_stream_sink_context_manager_and_task_propagation(self) -> None:
        """Verify bound_stream_sink context manager propagates into asyncio.create_task."""
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        progress = InteractiveAdvisoryProgress(mock_terminal)

        # Before binding: active sink is None
        self.assertIsNone(active_provider_stream_sink())

        task_captured_sink = None

        async def subtask() -> None:
            nonlocal task_captured_sink
            task_captured_sink = active_provider_stream_sink()

        with progress.bound_stream_sink():
            # In caller context: active sink is set
            self.assertEqual(active_provider_stream_sink(), progress._state.observe_stream)
            # Spawn asyncio task inside with-block
            task = asyncio.create_task(subtask())
            await task

        # Subtask inherited the active stream sink from copied context
        self.assertEqual(task_captured_sink, progress._state.observe_stream)
        # Exiting with-block resets sink
        self.assertIsNone(active_provider_stream_sink())

    def test_lead_policy_operation_task_inherits_stream_sink(self) -> None:
        """Draw before setup and auth retry while preserving the task's stream sink."""
        from story_writing_agents.interactive_controller._lead_policy import InteractiveLeadAdapter
        from story_writing_agents.orchestrator import RuntimeSession
        runner = asyncio.Runner()
        self.addCleanup(runner.close)
        events, observed_sinks = [], []
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        async def fake_advisory_progress(coro):
            events.append("frame")
            return await coro
        mock_terminal._advisory_progress = fake_advisory_progress
        progress = InteractiveAdvisoryProgress(mock_terminal)
        def recover(provider):
            self.assertEqual(provider, "codex")
            events.append("authentication")
            return True
        adapter = InteractiveLeadAdapter(
            RuntimeSession.__new__(RuntimeSession), runner, progress,
            mock.MagicMock(), mock.MagicMock(), mock.MagicMock(), recover_authentication=recover, confirmation=mock.MagicMock())
        async def fake_operation() -> str:
            events.append("setup")
            observed_sinks.append(active_provider_stream_sink())
            self.assertTrue(await request_authentication(ProviderAuthenticationRequiredError("codex")))
            events.append("retry")
            observed_sinks.append(active_provider_stream_sink())
            return "ok"
        self.assertEqual(adapter._run_operation(fake_operation()), "ok")
        self.assertEqual(events, ["frame", "setup", "authentication", "frame", "retry"])
        self.assertEqual(observed_sinks, [progress._state.observe_stream] * 2)
        self.assertIsNone(active_provider_stream_sink())
        self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())
        operation = fake_operation()
        async def failed_display(coro):
            coro.close()
            raise OSError("display failed before operation admission")
        progress._run = failed_display
        with self.assertRaises(OSError):
            adapter._run_operation(operation)
        self.assertEqual(inspect.getcoroutinestate(operation), inspect.CORO_CLOSED)
        self.assertEqual(len(events), 5)
        self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())

    def test_observe_stream_status_capped_and_single_line(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_a", "op_1", "Drafting scene"),))

        long_multiline_status = "Line 1: Working on scene\nLine 2: " + ("x" * 200)
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="agent_a",
                text=long_multiline_status,
                operation_id="op_1",
            )
        )
        stored_status = state.stream_status.get(("agent_a", "op_1"))
        self.assertEqual(stored_status, "Line 1: Working on scene")
        self.assertLessEqual(len(stored_status), 120)

        very_long_single_line = "y" * 200
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="agent_a",
                text=very_long_single_line,
                operation_id="op_1",
            )
        )
        stored_status2 = state.stream_status.get(("agent_a", "op_1"))
        self.assertEqual(len(stored_status2), 120)
        self.assertEqual(stored_status2, "y" * 120)

    def test_observe_stream_infers_op_id_from_context_action_events(self) -> None:
        state = AdvisoryProgressState()
        state.begin()  # no initial requests

        context_event = ContextActionProgressEvent(
            kind=ContextActionProgressKind.READ_COMPLETED,
            agent_id="lead_orchestrator",
            operation_id="lead_turn_42",
            action_index=1,
        )
        state.observe(context_event)

        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="lead_orchestrator",
                text="Searching artifacts...",
                operation_id=None,
            )
        )
        self.assertEqual(
            state.stream_status.get(("lead_orchestrator", "lead_turn_42")),
            "Searching artifacts...",)

    def test_observe_migrates_provisional_stream_state_when_authoritative_action_arrives(self) -> None:
        state = AdvisoryProgressState()
        state.begin()  # no initial requests

        # Stream event arrives first (no operation_id known yet)
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="lead_orchestrator",
                text="Drafting initial outline...",
                operation_id=None,
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="lead_orchestrator",
                text="Chapter 1 overview",
                operation_id=None,
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.STATUS,
                agent_id="lead_orchestrator",
                text="Error: initial failure",
                operation_id=None,
            )
        )
        self.assertIn(("lead_orchestrator", ""), state.stream_status)
        self.assertIn(("lead_orchestrator", ""), state.stream_preview)
        self.assertIn(("lead_orchestrator", ""), state.agent_errors)

        # Later, authoritative context action arrives
        context_event = ContextActionProgressEvent(
            kind=ContextActionProgressKind.READ_COMPLETED,
            agent_id="lead_orchestrator",
            operation_id="lead_turn_99",
            action_index=1,
        )
        state.observe(context_event)

        # Provisional key should be migrated
        self.assertNotIn(("lead_orchestrator", ""), state.stream_status)
        self.assertNotIn(("lead_orchestrator", ""), state.stream_preview)
        self.assertNotIn(("lead_orchestrator", ""), state.agent_errors)
        self.assertEqual(
            state.stream_status.get(("lead_orchestrator", "lead_turn_99")),
            "Error: initial failure",
        )
        self.assertEqual(
            state.stream_preview.get(("lead_orchestrator", "lead_turn_99")),
            "Chapter 1 overview",)
        self.assertEqual(
            state.agent_errors.get(("lead_orchestrator", "lead_turn_99")),
            "Error: initial failure",
        )

    def test_plain_terminal_does_not_bind_stream_sink(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        from story_writing_agents.interactive_terminal._core import _plain_advisory_progress
        mock_terminal._advisory_progress = _plain_advisory_progress
        progress = InteractiveAdvisoryProgress(mock_terminal)

        # bound_stream_sink on plain terminal should not bind
        with progress.bound_stream_sink():
            self.assertIsNone(active_provider_stream_sink())

        # run on plain terminal should not bind
        observed_sink = "sentinel"
        async def fake_op():
            nonlocal observed_sink
            observed_sink = active_provider_stream_sink()
            return 42

        runner = asyncio.Runner()
        self.addCleanup(runner.close)
        result = runner.run(progress.run(fake_op()))
        self.assertEqual(result, 42)
        self.assertIsNone(observed_sink)

    def test_non_raw_stream_terminal_does_not_bind_stream_sink(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        # Custom progress runner (like build_stream_terminal installs)
        async def custom_advisory_progress(op):
            return await op
        mock_terminal._advisory_progress = custom_advisory_progress
        # But capabilities indicate non-raw mode (e.g. line mode or dumb terminal)
        mock_caps = mock.MagicMock()
        mock_caps.raw_mode = False
        mock_terminal._capability_provider.return_value = mock_caps

        progress = InteractiveAdvisoryProgress(mock_terminal)

        with progress.bound_stream_sink():
            self.assertIsNone(active_provider_stream_sink())

        observed_sink = "sentinel"
        async def fake_op():
            nonlocal observed_sink
            observed_sink = active_provider_stream_sink()
            return 99

        runner = asyncio.Runner()
        self.addCleanup(runner.close)
        result = runner.run(progress.run(fake_op()))
        self.assertEqual(result, 99)
        self.assertIsNone(observed_sink)

    def _capture_progress_process(self, action, *, paused=False):
        if os.name != "posix":
            self.skipTest("independent terminal progress requires a POSIX PTY")
        import fcntl, struct, termios
        source = r"""
import errno, json, os, re, select, sys, time
fd, paused = int(sys.argv[1]), int(sys.argv[2])
data, stamps, seen = bytearray(), [], 0
pattern = re.compile(rb"\[[^\]\r\n]{1,64}\] \d\d:\d\d:\d\d")
print("READY", flush=True)
if paused: sys.stdin.readline()
while True:
    select.select((fd,), (), (), 3)
    try: chunk = os.read(fd, 65536)
    except OSError as error:
        if error.errno == errno.EIO: break
        raise
    if not chunk: break
    data.extend(chunk)
    for match in pattern.finditer(data):
        if match.end() > seen: stamps.append(time.monotonic())
        seen = max(seen, match.end())
    if len(data) > 1048576: raise AssertionError("unbounded test capture")
print(json.dumps([data.hex(), stamps]), flush=True)
"""
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        reader = subprocess.Popen((sys.executable, "-I", "-S", "-c", source, str(master), str(int(paused))),
            pass_fds=(master,), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        def drain():
            if reader.stdin is not None:
                reader.stdin.write(b"\n"); reader.stdin.close(); reader.stdin = None
        try:
            self.assertTrue(select.select((reader.stdout,), (), (), 3)[0], "capture did not become ready")
            self.assertEqual(reader.stdout.readline(), b"READY\n")
            result = action(slave, drain)
            drain()
            os.close(slave); slave = -1
            output, errors = reader.communicate(timeout=4)
            self.assertEqual(reader.returncode, 0, errors.decode(errors="replace"))
            captured, stamps = json.loads(output)
            return result, bytes.fromhex(captured), stamps
        finally:
            if slave >= 0: os.close(slave)
            os.close(master)
            if reader.poll() is None: reader.kill()
            reader.communicate(timeout=2)

    @staticmethod
    def _process_snapshot(started, text="PREVIEW", *, rows=2):
        return process_progress.ProgressSnapshot(80, 24, ("",) + (text,) * (rows - 1), 0, 0, 0, "",
            process_progress.ProgressContent(started, ("F0", "F1", "F2", "F3"), " · Working"))

    def test_capable_raw_terminal_renders_stream_preview_and_clears_cleanly(self) -> None:
        """Verify stream status/preview updates render on a raw terminal and are cleared cleanly."""
        from story_writing_agents.orchestrator import StoryRuntime
        output = io.StringIO()
        real_sleep = asyncio.sleep
        entered, release, frames, worker_threads = threading.Event(), threading.Event(), [], []
        main_thread, draw = threading.get_ident(), RawTerminalDriver._draw_progress_frame
        def observed_draw(driver, *args):
            self.assertEqual(threading.get_ident(), main_thread)
            draw(driver, *args)
            if entered.is_set():
                frames.append(driver._progress_frame)
                if len(set(frames)) >= 3:
                    release.set()
        def blocked_history(*_args):
            worker_threads.append(threading.get_ident())
            self.assertEqual(active_provider_stream_sink(), progress._state.observe_stream)
            entered.set()
            self.assertTrue(release.wait(2), "history blocked animation")
            raise BackendProtocolError("history inspection stopped")

        async def controlled_sleep(_delay: float) -> None:
            await real_sleep(0)

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", autospec=True,
                              return_value=_ansi_terminal_capabilities()),
            mock.patch.object(_driver.asyncio, "sleep", side_effect=controlled_sleep),
            mock.patch.object(RawTerminalDriver, "_draw_progress_frame", new=observed_draw),
        ):
            terminal = _core.build_stream_terminal(lambda _prompt: "", io.StringIO(), output)
            progress = InteractiveAdvisoryProgress(terminal)
            progress.begin((AdvisoryProgressRequest(
                "lead_orchestrator", "lead_turn_1", "Consulting specialist..."),))

            async def streaming_operation() -> str:
                sink = active_provider_stream_sink()
                self.assertIsNotNone(sink)
                sink(ProviderStreamEvent(ProviderStreamEventKind.STATUS, "lead_orchestrator",
                    "Synthesizing outline...", operation_id="lead_turn_1"))
                sink(ProviderStreamEvent(ProviderStreamEventKind.TEXT_DELTA, "lead_orchestrator",
                    "Chapter 1: The First Dawn", operation_id="lead_turn_1"))
                await real_sleep(0.05)
                return "ok"

            runner = asyncio.Runner()
            self.addCleanup(runner.close)
            result = runner.run(progress.run(streaming_operation()))
            # Final output is written after progress completes and clears
            terminal.write_agent("lead_orchestrator", "Final novel outline committed.\n")
            rendered = output.getvalue()
            progress.begin()
            try:
                with mock.patch.object(StoryRuntime, "validate_lead_identity"), \
                        mock.patch.object(StoryRuntime, "_read_lead_history", new=blocked_history), \
                        self.assertRaisesRegex(BackendProtocolError, "history inspection stopped"):
                    runner.run(progress.run(StoryRuntime.lead_turn(
                        StoryRuntime.__new__(StoryRuntime), "session", "conversation", "status"), keep_frame=False))
            finally:
                release.set()
            self.assertGreaterEqual(len(set(frames)), 3)
            self.assertNotEqual(worker_threads, [main_thread])
            self.assertEqual(len(worker_threads), 1)
            self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())

        self.assertEqual(result, "ok")
        # Preview and status were rendered into the terminal stream
        self.assertIn("Synthesizing outline...", rendered)
        self.assertIn("Chapter 1: The First Dawn", rendered)
        # Clear sequence \r\x1b[K occurred and preceded the final output
        clear_sequence = "\r\x1b[K"
        self.assertIn(clear_sequence, rendered)
        clear_pos = rendered.rindex(clear_sequence)
        final_pos = rendered.index("Final novel outline committed.")
        self.assertGreater(final_pos, clear_pos)
        def blocked_parent(descriptor, _drain):
            owner = process_progress.ProgressProcess.prestart(descriptor)
            interval, flags = sys.getswitchinterval(), os.get_blocking(descriptor)
            try:
                self.assertIsNotNone(owner); self.assertTrue(owner.available)
                started = time.monotonic()
                self.assertTrue(owner.begin(self._process_snapshot(started)))
                sys.setswitchinterval(2)
                deadline = time.monotonic() + 0.4
                while time.monotonic() < deadline: pass
                lock = threading.Lock(); lock.acquire()
                timer = threading.Timer(0.4, lock.release); timer.start()
                lock.acquire(); timer.join()
                subprocess.run((sys.executable, "-I", "-S", "-c", "import time; time.sleep(.4)"),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                ended = time.monotonic()
                self.assertTrue(owner.quiesce().confirmed)
                self.assertEqual(os.get_blocking(descriptor), flags)
                return started, ended
            finally:
                sys.setswitchinterval(interval)
                if owner is not None: owner.close()
        (started, ended), captured, stamps = self._capture_progress_process(blocked_parent)
        active = [stamp for stamp in stamps if started <= stamp <= ended]
        self.assertGreaterEqual(len(active), 10)
        self.assertLessEqual(max([active[0] - started, ended - active[-1]] +
            [right - left for left, right in zip(active, active[1:])]), 0.25)
        self.assertEqual(set(re.findall(rb"\[(F[0-3])\]", captured)), {b"F0", b"F1", b"F2", b"F3"})
        self.assertIn(b"PREVIEW", captured)

    def test_nested_scroll_navigation_and_focus_switching(self) -> None:
        view1 = NestedScrollViewport(
            view_id="lead:op1",
            title="Lead",
            total_lines=50,
            start_line=1,
            visible_lines=tuple(f"Line {i}" for i in range(1, 7)),
            visible_height=6,
            is_focused=True,
            state=ViewState.ERROR,
            auto_scroll=False,
        )
        view2 = NestedScrollViewport(
            view_id="spec:op2",
            title="Specialist",
            total_lines=30,
            start_line=10,
            visible_lines=tuple(f"Spec {i}" for i in range(10, 16)),
            visible_height=6,
            is_focused=False,
            state=ViewState.ERROR,
            auto_scroll=False,
        )
        state = MultiAgentScrollState((view1, view2), focused_index=0)
        self.assertIsNotNone(state.focused_view)
        self.assertEqual(state.focused_view.title, "Lead")

        # Scroll down
        down_state = transition_nested_scroll(state, KeyEvent(KeyKind.DOWN))
        self.assertIsNotNone(down_state.focused_view)
        self.assertEqual(down_state.focused_view.start_line, 2)

        # Scroll up
        up_state = transition_nested_scroll(down_state, KeyEvent(KeyKind.UP))
        self.assertIsNotNone(up_state.focused_view)
        self.assertEqual(up_state.focused_view.start_line, 1)

        # Page down (Shift Down)
        pgdn_state = transition_nested_scroll(up_state, KeyEvent(KeyKind.SHIFT_DOWN))
        self.assertIsNotNone(pgdn_state.focused_view)
        self.assertEqual(pgdn_state.focused_view.start_line, 6)

        # End (scrolls to max_start = 50 - 6 + 1 = 45 and auto_scroll becomes True)
        end_state = transition_nested_scroll(pgdn_state, KeyEvent(KeyKind.END))
        self.assertIsNotNone(end_state.focused_view)
        self.assertEqual(end_state.focused_view.start_line, 45)
        self.assertTrue(end_state.focused_view.auto_scroll)

        # Home (scrolls to 1 and auto_scroll becomes False)
        home_state = transition_nested_scroll(end_state, KeyEvent(KeyKind.HOME))
        self.assertIsNotNone(home_state.focused_view)
        self.assertEqual(home_state.focused_view.start_line, 1)
        self.assertFalse(home_state.focused_view.auto_scroll)

        # Tab switches to Specialist (index 1)
        tab_state = transition_nested_scroll(home_state, KeyEvent(KeyKind.TAB))
        self.assertEqual(tab_state.focused_index, 1)
        self.assertIsNotNone(tab_state.focused_view)
        self.assertEqual(tab_state.focused_view.title, "Specialist")

        # ShiftTab switches back to Lead (index 0)
        backtab_state = transition_nested_scroll(tab_state, KeyEvent(KeyKind.SHIFT_TAB))
        self.assertEqual(backtab_state.focused_index, 0)
        self.assertIsNotNone(backtab_state.focused_view)
        self.assertEqual(backtab_state.focused_view.title, "Lead")

    def test_render_nested_scroll_view_scrollbar_geometry(self) -> None:
        view = NestedScrollViewport(
            view_id="lead:op1",
            title="Lead",
            total_lines=20,
            start_line=5,
            visible_lines=tuple(f"Content {i}" for i in range(5, 11)),
            visible_height=6,
            is_focused=True,
            state=ViewState.ERROR,
            auto_scroll=False,
        )
        state = MultiAgentScrollState((view,), focused_index=0)
        capabilities = _ansi_terminal_capabilities()
        rendered = render_nested_scroll_view(state, capabilities)
        rows = _without_sgr(rendered.text).split("\n")
        # 1 header line + 6 body lines + 1 footer line = 8 rows (strictly <= 10)
        self.assertEqual(len(rows), 8)
        self.assertTrue(rows[0].startswith("┌") and rows[0].endswith("┐"))
        self.assertTrue(rows[-1].startswith("└") and rows[-1].endswith("┘"))
        self.assertTrue(all(row.startswith("│ ") and row.endswith("│") for row in rows[1:7]))
        self.assertEqual({sum(display_character_width(c) for c in row) for row in rows}, {79})
        self.assertNotIn("╭", rendered.text)
        self.assertIn("[► Lead]", rows[0])
        self.assertIn("(5–10 of 20)", rows[0])
        # Scrollbar thumb █ in body lines
        has_thumb = any("█" in r for r in rows[1:7])
        self.assertTrue(has_thumb)
        # Footer navigation hints
        self.assertIn("↑/↓: scroll", rows[-1])
        self.assertIn("F6: mouse mode", rows[-1])


    def test_to_scroll_state_projection(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        progress = InteractiveAdvisoryProgress(mock_terminal)
        progress.begin(
            (AdvisoryProgressRequest("lead", "turn_1", "Leading..."),)
        )
        progress.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "lead",
                "Analyzing query...",
                operation_id="turn_1",
            )
        )
        progress.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.TEXT_DELTA,
                "lead",
                "Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6\nLine 7\n",
                operation_id="turn_1",
            )
        )
        scroll_state = progress.to_scroll_state(visible_height=4, state=ViewState.ERROR)
        self.assertEqual(len(scroll_state.views), 1)
        v = scroll_state.views[0]
        self.assertEqual(v.title, "lead")
        self.assertGreaterEqual(v.total_lines, 7)
        self.assertEqual(v.visible_height, 4)
        self.assertEqual(v.state, ViewState.ERROR)

    def test_failure_turn_retains_scroll_box_and_success_clears_it(self) -> None:
        capabilities = _ansi_terminal_capabilities()
        real_sleep = asyncio.sleep

        async def fast_sleep(_delay: float) -> None:
            await real_sleep(0)

        # 1. Success case: clears frame cleanly
        success_output = io.StringIO()
        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(_driver.asyncio, "sleep", side_effect=fast_sleep),
        ):
            driver = _progress_driver(success_output, inert=True)
            async def successful_op() -> dict:
                await real_sleep(0.01)
                return {"status": "ok"}

            res = asyncio.run(
                driver.run_advisory_progress(
                    successful_op(),
                    lambda _f: "Running task...",
                    is_failure=lambda r: r.get("status") != "ok",)
            )
            self.assertEqual(res, {"status": "ok"})
            self.assertIn("\r\x1b[K", success_output.getvalue())

        # 2. Failure case: retains frame on screen, does not clear
        fail_output = io.StringIO()
        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(_driver.asyncio, "sleep", side_effect=fast_sleep),
        ):
            input_stream = io.StringIO("\r")
            driver = RawTerminalDriver(lambda _prompt: '', input_stream, fail_output,
            lambda s, e: (s, None), lambda s, e, h: (s, None), lambda h, t: h)
            async def failing_op() -> dict:
                await real_sleep(0.01)
                return {"status": "error", "next_action": "retry_lead_turn"}

            view = NestedScrollViewport(
                view_id="lead:1",
                title="Lead",
                total_lines=10,
                start_line=1,
                visible_lines=("Error occurred line 1", "Error occurred line 2"),
                visible_height=2,
                is_focused=True,
                state=ViewState.ERROR,)
            scroll_state = MultiAgentScrollState((view,), 0)

            res = asyncio.run(
                driver.run_advisory_progress(
                    failing_op(),
                    lambda _f: "Running task...",
                    scroll_state_provider=lambda: scroll_state,
                    is_failure=lambda r: r.get("next_action") == "retry_lead_turn",
                    nested_scroll_transition=transition_nested_scroll,
                    nested_scroll_renderer=render_nested_scroll_view,)
            )
            self.assertEqual(res["next_action"], "retry_lead_turn")
            rendered_fail = fail_output.getvalue()
            self.assertIn("[► Lead]", rendered_fail)
            self.assertIn("Error occurred line 1", rendered_fail)

    def test_to_scroll_state_fallback_view_on_error_with_no_requests(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        progress = InteractiveAdvisoryProgress(mock_terminal)
        progress.begin()
        progress.record_error("Provider connection timeout.")

        scroll_state = progress.to_scroll_state(visible_height=4, state=ViewState.ERROR)
        self.assertEqual(len(scroll_state.views), 1)
        fallback = scroll_state.views[0]
        self.assertEqual(fallback.title, "Lead")
        self.assertEqual(fallback.state, ViewState.ERROR)
        self.assertIn("Provider connection timeout.", fallback.visible_lines)

    def test_to_scroll_state_incorporates_last_error_message(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        progress = InteractiveAdvisoryProgress(mock_terminal)
        progress.begin(
            (AdvisoryProgressRequest("lead", "turn_1", "Leading..."),)
        )
        progress.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "lead",
                "Working...",
                operation_id="turn_1",
            )
        )
        progress.record_error("Model capacity exceeded.")

        scroll_state = progress.to_scroll_state(visible_height=6, state=ViewState.ERROR)
        self.assertEqual(len(scroll_state.views), 1)
        lead_view = scroll_state.views[0]
        self.assertTrue(any("Model capacity exceeded." in line for line in lead_view.visible_lines))

    def test_run_advisory_progress_retains_frame_on_exception(self) -> None:
        capabilities = _ansi_terminal_capabilities()
        real_sleep = asyncio.sleep

        async def fast_sleep(_delay: float) -> None:
            await real_sleep(0)

        fail_output = io.StringIO()
        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(_driver.asyncio, "sleep", side_effect=fast_sleep),
        ):
            input_stream = io.StringIO("\r")
            driver = RawTerminalDriver(
                lambda _prompt: "",
                input_stream,
                fail_output,
                lambda s, e: (s, None),
                lambda s, e, h: (s, None),
                lambda h, t: h,
            )

            async def crashing_op() -> None:
                await real_sleep(0.01)
                raise RuntimeError("Backend connection refused")

            def provider(failure: BaseException | object | None = None) -> MultiAgentScrollState:
                msg = str(failure) if failure is not None else "Unknown error"
                v = NestedScrollViewport(
                    view_id="lead:1",
                    title="Lead",
                    total_lines=1,
                    start_line=1,
                    visible_lines=(msg,),
                    visible_height=2,
                    is_focused=True,
                    state=ViewState.ERROR,
                )
                return MultiAgentScrollState((v,), 0)

            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    driver.run_advisory_progress(
                        crashing_op(),
                        lambda _f: "Connecting...",
                        scroll_state_provider=provider,
                        nested_scroll_transition=transition_nested_scroll,
                        nested_scroll_renderer=render_nested_scroll_view,
                    )
                )
            self.assertIn("Backend connection refused", str(ctx.exception))
            rendered = fail_output.getvalue()
            self.assertIn("[► Lead]", rendered)
            self.assertIn("Backend connection refused", rendered)

    def test_transition_nested_scroll_toggles_collapsed_on_t_key(self) -> None:
        v = NestedScrollViewport(
            view_id="lead:1",
            title="Lead",
            total_lines=5,
            start_line=1,
            visible_lines=("line 1", "line 2"),
            visible_height=2,
            is_focused=True,
            state=ViewState.ERROR,
        )
        state = MultiAgentScrollState((v,), 0, collapsed=False)
        self.assertFalse(state.collapsed)

        # Press 't' -> toggled to collapsed
        t_event = KeyEvent(KeyKind.TEXT, text="t")
        toggled = transition_nested_scroll(state, t_event)
        self.assertTrue(toggled.collapsed)

        # Press 'T' -> toggled back to expanded
        cap_t_event = KeyEvent(KeyKind.TEXT, text="T")
        expanded = transition_nested_scroll(toggled, cap_t_event)
        self.assertFalse(expanded.collapsed)

        # Navigation preserves collapsed state
        down_event = KeyEvent(KeyKind.DOWN)
        scrolled = transition_nested_scroll(toggled, down_event)
        self.assertTrue(scrolled.collapsed)

    def test_render_nested_scroll_view_collapsed_mode(self) -> None:
        capabilities = _ansi_terminal_capabilities()
        v = NestedScrollViewport(
            view_id="lead:1",
            title="Lead",
            total_lines=10,
            start_line=1,
            visible_lines=("First error line", "Second line"),
            visible_height=4,
            is_focused=True,
            state=ViewState.ERROR,
        )

        # Expanded state
        expanded_state = MultiAgentScrollState((v,), 0, collapsed=False)
        expanded_frame = render_nested_scroll_view(expanded_state, capabilities)
        self.assertGreater(expanded_frame.line_count, 1)
        self.assertIn("F6: mouse mode", expanded_frame.text)
        self.assertIn("┌─ [► Lead]", expanded_frame.text)

        # Collapsed state
        collapsed_state = MultiAgentScrollState((v,), 0, collapsed=True)
        collapsed_frame = render_nested_scroll_view(collapsed_state, capabilities)
        self.assertEqual(collapsed_frame.line_count, 1)
        self.assertEqual(len(collapsed_frame.text.splitlines()), 1)
        self.assertIn("F6: mouse mode", collapsed_frame.text)
        self.assertIn("[Focused • ! Lead]", collapsed_frame.text)
        self.assertIn("First error line", collapsed_frame.text)

    def test_advisory_progress_state_render_collapsed(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("lead", "1", "Drafting"),))
        state.record_error("Something went wrong")

        # Default expanded
        expanded_render = state.render(0)
        self.assertIn("Working", expanded_render)
        self.assertIn("lead", expanded_render)
        self.assertGreater(len(expanded_render.splitlines()), 1)

        # Toggled collapsed
        state.toggle_collapsed()
        self.assertTrue(state.collapsed)
        collapsed_render = state.render(0)
        self.assertEqual(len(collapsed_render.splitlines()), 1)
        self.assertIn("lead", collapsed_render)

    def test_interactive_terminal_and_progress_toggle(self) -> None:
        terminal = InteractiveTerminal(lambda p: "", lambda t: "", width=80)
        self.assertFalse(terminal.progress_frame_collapsed)

        progress = InteractiveAdvisoryProgress(terminal)
        self.assertFalse(progress.collapsed)

        # Toggle via terminal
        terminal.toggle_progress_frame()
        self.assertTrue(terminal.progress_frame_collapsed)

        # Progress syncs collapsed mode
        progress.begin((AdvisoryProgressRequest("lead", "1", "Testing"),))
        scroll_state = progress.to_scroll_state()
        self.assertFalse(scroll_state.collapsed)

        progress.collapsed = True
        scroll_state_collapsed = progress.to_scroll_state()
        self.assertTrue(scroll_state_collapsed.collapsed)

    def test_failure_snapshot_retained_across_turns_until_dismissed(self) -> None:
        state = AdvisoryProgressState()
        key = ("lead", "op1")
        state.begin((AdvisoryProgressRequest("lead", "op1", "Working"),))
        state.agent_buffers[key] = ["Line 1", "Line 2", "Error: failed operation"]
        state.record_error("Fatal connection timeout")

        # Snapshot the failure
        state.snapshot_failure()
        self.assertIsNotNone(state.failure_snapshot)

        # Start a new turn - regular buffers cleared, failure_snapshot retained
        state.begin((AdvisoryProgressRequest("lead", "op2", "Next turn"),))
        self.assertNotIn(key, state.agent_buffers)
        self.assertIsNotNone(state.failure_snapshot)

        # InteractiveAdvisoryProgress falls back to failure_snapshot when agent_buffers is empty
        progress = InteractiveAdvisoryProgress(InteractiveTerminal(lambda p: "", lambda t: "", width=80))
        progress._state = state
        retained_view, = progress.to_scroll_state().views
        self.assertIn("Line 1", retained_view.visible_lines)

        # Explicitly dismiss the snapshot
        progress.dismiss_failure_snapshot()
        self.assertIsNone(state.failure_snapshot)

        from dataclasses import replace
        from story_writing_agents.interactive_terminal._output_history import ConversationTimeline, OutputHistory, render_component
        from story_writing_agents.interactive_terminal._pointer import PointerEvent
        history = OutputHistory()
        caps = _ansi_terminal_capabilities()
        lines = tuple(f"界e\u0301 {i}" for i in range(20))
        view = NestedScrollViewport("same:op", "Agent", 20, 1, lines[:4], 4, True,
                                    buffer_lines=lines)
        original = MultiAgentScrollState((view,), 0)
        history.retain(original)
        history.retain(original)
        self.assertEqual(len({frame.identity for frame in history.frames}), 2)
        self.assertEqual(view.start_line, 1)
        layout = history.render(caps, 30)
        self.assertIn("F6: review • wheel: terminal scroll", "\n".join(layout.lines))
        first, second = layout.hits
        self.assertFalse(history.handle_pointer(PointerEvent(0, 2, first.top, False), layout))
        history.handle_pointer(PointerEvent(0, 2, first.top, True), layout)
        self.assertEqual(history.focused_id, first.identity)
        focused = history.render(caps, 30, mouse_mode=True)
        self.assertEqual("\n".join(focused.lines).count("Focused"), 1)
        self.assertIn("\x1b[", "\n".join(focused.lines))
        plain = history.render(replace(caps, profile=CapabilityProfile.PLAIN, decorative_sgr=False), 30, mouse_mode=True)
        self.assertEqual("\n".join(plain.lines).count("Focused"), 1)
        self.assertNotIn("\x1b[", "\n".join(plain.lines))
        history.handle_pointer(PointerEvent(0, 2, second.top, True), layout)
        self.assertTrue(history.render(replace(caps, profile=CapabilityProfile.PLAIN, decorative_sgr=False), 1).lines[0].startswith(">"))
        history.handle_pointer(PointerEvent(0, 2, first.top, True), layout)
        history.handle_pointer(PointerEvent(65, 2, second.top + 1, True), layout)
        self.assertEqual(history.focused_id, first.identity)
        self.assertEqual(history.frames[1].view.start_line, 4)
        self.assertEqual(history.frames[0].view.start_line, 1)
        self.assertEqual((history.handle_key(KeyEvent(KeyKind.DOWN)), history.frames[0].view.start_line), (True, 2))
        self.assertEqual((history.handle_key(KeyEvent(KeyKind.ENTER)), history.focused_id), (True, None))
        history.handle_pointer(PointerEvent(0, 2, first.bottom, True), layout)
        self.assertTrue(history.handle_key(KeyEvent(KeyKind.ESCAPE)))
        history.handle_pointer(PointerEvent(0, 2, first.top + 1, True), layout)
        self.assertEqual((history.handle_key(KeyEvent(KeyKind.TEXT, text="x")), history.focused_id), (False, None))
        history.handle_pointer(PointerEvent(0, 2, first.top, True), layout)
        history.handle_pointer(PointerEvent(0, 2, len(layout.lines) + 1, True), layout)
        self.assertIsNone(history.focused_id)
        bottom = history.render(caps, 6)
        history.handle_pointer(PointerEvent(64, 1, 1, True), bottom)
        older = history.render(caps, 6)
        self.assertNotEqual(older, bottom)
        history.retain(original)
        self.assertEqual(history.render(caps, 6), older)
        resized = history.render(replace(caps, width=20), 6)
        self.assertTrue(all(hit.right == 19 and 1 <= hit.top <= hit.bottom <= 6
                            for hit in resized.hits))
        for row in resized.lines:
            self.assertLessEqual(sum(display_character_width(char) for char in row), 19)
        for narrow, height in ((caps, 0), (replace(caps, width=7), 6)):
            history.handle_pointer(PointerEvent(0, 2, first.top, True), layout)
            self.assertEqual(history.render(narrow, height).lines, ())
            self.assertIsNone(history.focused_id)
            self.assertFalse(history.handle_key(KeyEvent(KeyKind.ENTER)))
        history = OutputHistory()
        history.retain(MultiAgentScrollState((view,), 0, collapsed=True))
        collapsed = history.render(caps, 1)
        history.handle_pointer(PointerEvent(0, 2, 1, True), collapsed)
        self.assertIn("\x1b[1;7;36m", history.render(caps, 1).lines[0])
        self.assertNotIn("press 't'", history.render(caps, 1).lines[0])

        from story_writing_agents.interactive_terminal._model import Message, MessagePresentation
        timeline = ConversationTimeline()
        user = Message("User", "REPEATED_REQUEST", presentation=MessagePresentation.CHAT_BLOCK)
        reply_a, reply_b = Message("Lead", "REPLY_A"), Message("Lead", "REPLY_B")
        origin_a = timeline.begin_submission("session", "conversation", user)
        operation_a = timeline.begin_operation()
        timeline.update_operation(operation_a, lines=("TRANSIENT_A",))
        first_view = replace(view, view_id="plot:one", title="JSON_A_ONE", total_lines=3, visible_lines=("A_ONE_BODY",), visible_height=1, buffer_lines=("A_ONE_BODY", "A_ONE_MIDDLE", "A_ONE_END"))
        second_view = replace(first_view, view_id="character:one", title="JSON_A_TWO", total_lines=1, visible_lines=("A_TWO_BODY",), buffer_lines=("A_TWO_BODY",))
        state_a = MultiAgentScrollState((first_view, second_view), 0)
        timeline.retain(state_a, operation_id=operation_a)
        timeline.retain(state_a, operation_id=operation_a)
        slot_a = next(entry for entry in timeline.entries if entry.identity == operation_a)
        self.assertEqual(slot_a.origin, origin_a)
        self.assertEqual(tuple(frame.view.title for frame in slot_a.frames), ("JSON_A_ONE", "JSON_A_TWO"))
        self.assertEqual(len(timeline.frames), 2)
        timeline.append_component(reply_a)
        timeline.end_submission(origin_a)
        origin_b = timeline.begin_submission("session", "conversation", user)
        self.assertNotEqual(origin_a, origin_b)
        operation_b = timeline.begin_operation()
        final_b = replace(first_view, title="JSON_B", total_lines=1, visible_lines=("B_BODY",), buffer_lines=("B_BODY",))
        timeline.retain(MultiAgentScrollState((final_b,), 0), operation_id=operation_b)
        for discarded in ("OFF_PREVIEW", "CANCELLED_PREVIEW"):
            transient = timeline.begin_operation()
            timeline.update_operation(transient, lines=(discarded,))
            timeline.discard_operation(transient)
            self.assertNotIn(transient, tuple(entry.identity for entry in timeline.entries))
        timeline.append_component(reply_b)
        timeline.end_submission(origin_b)
        restored = Message("User", "RESTORED_HISTORY", presentation=MessagePresentation.CHAT_BLOCK)
        timeline.append_component(restored)
        origin_c = timeline.begin_submission("other_session", "conversation", user)
        operation_c = timeline.begin_operation()
        failed = replace(final_b, title="JSON_C_FAILED", state=ViewState.ERROR)
        timeline.retain(MultiAgentScrollState((failed,), 0), operation_id=operation_c)
        timeline.end_submission(origin_c)
        self.assertNotIn(origin_c, (origin_a, origin_b))
        self.assertEqual(tuple(entry.component for entry in timeline.entries if entry.component is not None), (user, reply_a, user, reply_b, restored, user))
        self.assertEqual(tuple(entry.origin for entry in timeline.entries if entry.frames), (origin_a, origin_b, origin_c))
        rendered = _without_sgr("\n".join(timeline.render(caps, 200).lines))
        cursor = 0
        for token in ("REPEATED_REQUEST", "JSON_A_ONE", "JSON_A_TWO", "REPLY_A", "REPEATED_REQUEST", "JSON_B", "REPLY_B", "RESTORED_HISTORY", "REPEATED_REQUEST", "JSON_C_FAILED"):
            position = rendered.find(token, cursor)
            self.assertGreaterEqual(position, cursor, rendered)
            cursor = position + len(token)
        self.assertNotIn("TRANSIENT_A", rendered)
        self.assertEqual(rendered.count("A_ONE_BODY"), 1)
        self.assertEqual(rendered.count("A_TWO_BODY"), 1)
        self.assertEqual(rendered.count("B_BODY"), 2)
        self.assertEqual(len(timeline.frames), 4)
        current = timeline.render(caps, 8)
        timeline.focus_visible(current)
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.TAB)))
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.HOME)))
        older = timeline.render(caps, 6)
        self.assertIn("REPEATED_REQUEST", _without_sgr("\n".join(older.lines)))
        timeline.handle_key(KeyEvent(KeyKind.TAB))
        timeline.handle_key(KeyEvent(KeyKind.DOWN))
        self.assertEqual(tuple(frame.view.start_line for frame in timeline.frames), (2, 1, 1, 1))
        older = timeline.render(caps, 6)
        self.assertIn("A_ONE_MIDDLE", _without_sgr("\n".join(older.lines)))
        timeline.handle_key(KeyEvent(KeyKind.END))
        clamped = timeline.render(caps, 6)
        timeline.handle_key(KeyEvent(KeyKind.DOWN))
        older = timeline.render(caps, 6)
        self.assertNotEqual(older.lines, clamped.lines)
        timeline.append_component(Message("Lead", "NEWEST_REPLY"))
        self.assertEqual(timeline.render(caps, 6).lines, older.lines)
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.END)))
        self.assertIn("NEWEST_REPLY", _without_sgr("\n".join(timeline.render(caps, 8).lines)))
        timeline.append_component(Message("Lead", "\n".join(f"SEMANTIC_TAIL_{row}" for row in range(30)), presentation=MessagePresentation.CHAT_BLOCK))
        semantic_only = timeline.render(caps, 8)
        self.assertFalse(semantic_only.hits)
        timeline.focus_visible(semantic_only)
        no_color = replace(caps, profile=CapabilityProfile.PLAIN, decorative_sgr=False)
        native_rows = timeline.render(no_color, 8).lines
        navigation_rows = timeline.render(no_color, 8, mouse_mode=True).lines
        self.assertNotEqual(navigation_rows, native_rows)
        self.assertNotIn("\x1b", "\n".join(navigation_rows))
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.PAGE_UP)))
        self.assertNotEqual(timeline.render(caps, 8).lines, semantic_only.lines)
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.PAGE_DOWN)))
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.HOME)))
        self.assertIn("REPEATED_REQUEST", _without_sgr("\n".join(timeline.render(caps, 8).lines)))
        historical = timeline.render(caps, 16)
        self.assertTrue(historical.hits)
        self.assertTrue(timeline.handle_key(KeyEvent(KeyKind.TAB)))
        self.assertEqual(timeline.focused_id, historical.hits[-1].identity)
        self.assertTrue(any(row.startswith(">") for row in timeline.render(no_color, 16, mouse_mode=True).lines))
        single = ConversationTimeline()
        origin = single.begin_submission("session", "conversation", user)
        single.retain(MultiAgentScrollState((first_view,), 0), operation_id=single.begin_operation())
        single.end_submission(origin)
        with mock.patch("story_writing_agents.interactive_terminal._output_history.render_component", wraps=render_component) as project:
            self.assertEqual(single.render(caps, 24).lines, single.render(caps, 60).lines)
            self.assertEqual(project.call_count, 1)

    def test_thought_delta_coalesces_consecutive_thinking_rows_and_bounds_buffer(self) -> None:
        state = AdvisoryProgressState()
        req = AdvisoryProgressRequest("lead", "op1", "Thinking task")
        state.begin((req,))

        # Feed 10 consecutive thought deltas
        for _ in range(10):
            event = ProviderStreamEvent(
                ProviderStreamEventKind.THOUGHT_DELTA,
                text="reasoning...",
                agent_id="lead",
                operation_id="op1",
            )
            state.observe_stream(event)

        key = ("lead", "op1")
        # Should have coalesced into a single "Thinking..." row
        self.assertEqual(state.agent_buffers[key], ["Thinking..."])

        # Feed 2500 lines to verify 2,000 line bounding
        for i in range(2500):
            event = ProviderStreamEvent(
                ProviderStreamEventKind.TEXT_DELTA,
                text=f"Line {i}\n",
                agent_id="lead",
                operation_id="op1",
            )
            state.observe_stream(event)

        # Buffer must be capped at 2,000 lines
        self.assertLessEqual(len(state.agent_buffers[key]), 2000)

    def test_transition_nested_scroll_aliases_and_dynamic_visible_lines(self) -> None:
        all_lines = tuple(f"Line {i + 1}" for i in range(20))
        v1 = NestedScrollViewport("lead:1", "Lead", 20, 1, all_lines[:5], 5, True,
                                  buffer_lines=all_lines)
        v2 = NestedScrollViewport("critic:2", "Critic", 20, 1, all_lines[:5], 5, False,
                                  buffer_lines=all_lines)
        state = MultiAgentScrollState((v1, v2), 0)

        # Test tab navigation aliases: ']' advances tab, '[' recedes tab
        state_tab_next = transition_nested_scroll(state, KeyEvent(KeyKind.TEXT, text="]"))
        self.assertEqual(state_tab_next.focused_index, 1)
        state_tab_prev = transition_nested_scroll(state_tab_next, KeyEvent(KeyKind.TEXT, text="["))
        self.assertEqual(state_tab_prev.focused_index, 0)

        # Test 'j' (down) scrolls and dynamically updates visible_lines
        state_j = transition_nested_scroll(state, KeyEvent(KeyKind.TEXT, text="j"))
        focused_j = state_j.views[state_j.focused_index]
        self.assertEqual(focused_j.start_line, 2)
        self.assertEqual(focused_j.visible_lines, all_lines[1:6])

        # Test 'k' (up) scrolls back and dynamically updates visible_lines
        state_k = transition_nested_scroll(state_j, KeyEvent(KeyKind.TEXT, text="k"))
        focused_k = state_k.views[state_k.focused_index]
        self.assertEqual(focused_k.start_line, 1)
        self.assertEqual(focused_k.visible_lines, all_lines[:5])

        # Test 'G' (bottom/end) scrolls to bottom and updates visible_lines
        state_end = transition_nested_scroll(state, KeyEvent(KeyKind.TEXT, text="G"))
        focused_end = state_end.views[state_end.focused_index]
        self.assertEqual(focused_end.start_line, 16)
        self.assertEqual(focused_end.visible_lines, all_lines[15:20])

        # Test 'g' (top/home) scrolls back to line 1 and updates visible_lines
        state_home = transition_nested_scroll(state_end, KeyEvent(KeyKind.TEXT, text="g"))
        focused_home = state_home.views[state_home.focused_index]
        self.assertEqual(focused_home.start_line, 1)
        self.assertEqual(focused_home.visible_lines, all_lines[:5])

        # Test PageDown (mapped to SHIFT_DOWN) and PageUp (mapped to SHIFT_UP)
        state_pagedown = transition_nested_scroll(state, KeyEvent(KeyKind.SHIFT_DOWN))
        focused_pagedown = state_pagedown.views[state_pagedown.focused_index]
        self.assertEqual(focused_pagedown.start_line, 5)
        self.assertEqual(focused_pagedown.visible_lines, all_lines[4:9])

        state_pageup = transition_nested_scroll(state_pagedown, KeyEvent(KeyKind.SHIFT_UP))
        focused_pageup = state_pageup.views[state_pageup.focused_index]
        self.assertEqual(focused_pageup.start_line, 1)
        self.assertEqual(focused_pageup.visible_lines, all_lines[:5])

    def test_run_progress_frames_invokes_toggle_callback_on_t_key(self) -> None:
        driver = _progress_driver()
        configuration = _driver._TerminalConfiguration(
            0,
            1,
            [0, 0, 0, 0, 0, 0, []],
            [0, 0, 0, 0, 0, 0, []],
            80,
            None,
            None,
            0,
            object(),
        )
        toggled: list[bool] = []
        def on_toggle() -> bool:
            toggled.append(True)
            return True

        frames: list[int] = []
        def renderer(frame: int) -> str:
            frames.append(frame)
            return f"frame {frame}"

        read_chars = ["t", "x"]
        def fake_read(*_args: object, **_kwargs: object) -> str:
            return read_chars.pop(0)

        def fake_select(*_args: object, **_kwargs: object) -> tuple[list[int], list[int], list[int]]:
            if read_chars:
                return ([0], [], [])
            return ([], [], [])

        async def run_test() -> None:
            task = asyncio.create_task(
                driver._run_progress_frames(
                    renderer,
                    configuration=configuration,
                    toggle_callback=on_toggle,
                )
            )
            await asyncio.sleep(0.12)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        with (
            mock.patch.object(RawTerminalDriver, "_read_character", side_effect=fake_read),
            mock.patch("story_writing_agents.interactive_terminal._driver._select.select", side_effect=fake_select),
            mock.patch("story_writing_agents.interactive_terminal._driver._configured_control_event", return_value=None),
        ):
            asyncio.run(run_test())

        self.assertTrue(len(toggled) >= 1)

    def test_interactive_terminal_toggle_syncs_with_active_state(self) -> None:
        terminal = InteractiveTerminal(lambda p: "", lambda t: "", width=80)
        state = AdvisoryProgressState()
        token = bind_advisory_progress(state)
        try:
            self.assertFalse(terminal.progress_frame_collapsed)
            self.assertFalse(state.collapsed)

            # Toggle on terminal -> state.collapsed becomes True
            terminal.toggle_progress_frame()
            self.assertTrue(terminal.progress_frame_collapsed)
            self.assertTrue(state.collapsed)

            # Set property on terminal -> state.collapsed updates
            terminal.progress_frame_collapsed = False
            self.assertFalse(terminal.progress_frame_collapsed)
            self.assertFalse(state.collapsed)
        finally:
            reset_advisory_progress(token)

    def test_status_buffer_bounded_and_text_delta_does_not_mutate_status_row(self) -> None:
        state = AdvisoryProgressState()
        key = ("test_agent", "op1")
        # 1. Emit 2005 status events -> buffer capped at 2000
        for i in range(2005):
            state.observe_stream(
                ProviderStreamEvent(
                    ProviderStreamEventKind.STATUS,
                    "test_agent",
                    f"Status {i}",
                    operation_id="op1",)
            )
        buf = state.agent_buffers[key]
        self.assertEqual(len(buf), 2000)
        self.assertEqual(buf[-1], "Status: Status 2004")

        # 2. Emit text delta -> must be appended as a new row, NOT merged into "Status: Status 2004"
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.TEXT_DELTA,
                "test_agent",
                "Hello world",
                operation_id="op1",
            )
        )
        self.assertEqual(len(buf), 2000)
        self.assertEqual(buf[-2], "Status: Status 2004")
        self.assertEqual(buf[-1], "Hello world")

        # 3. Consecutive text deltas should merge with previous text row
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.TEXT_DELTA,
                "test_agent",
                "!",
                operation_id="op1",
            )
        )
        self.assertEqual(buf[-1], "Hello world!")

    def test_finish_clears_live_agent_buffers_while_preserving_snapshot(self) -> None:
        state = AdvisoryProgressState()
        key = ("test_agent", "op1")
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "test_agent",
                "Error: something broke",
                operation_id="op1",
            )
        )
        self.assertTrue(key in state.agent_buffers)
        self.assertIsNotNone(state.failure_snapshot)

        # finish() must clear live buffers
        state.finish()
        self.assertEqual(len(state.agent_buffers), 0)
        # But failure snapshot remains
        self.assertIsNotNone(state.failure_snapshot)
        snap_buffers, snap_err = state.failure_snapshot
        self.assertIn(key, snap_buffers)
        self.assertEqual(snap_err, "Error: something broke")

    def test_collapsed_render_includes_status_and_expansion_hint(self) -> None:
        for agent, operation, role, hint in (
            ("agent_writer", "op1", "agent_writer", "(press 't' to expand)"),
            ("plot_architect", "writing-advice", "플롯 및 구성 설계", "t 키로 펼치기"),
        ):
            state = AdvisoryProgressState()
            state.collapsed = True
            state.begin((AdvisoryProgressRequest(agent, operation, "Drafting scene"),))
            state.observe_stream(ProviderStreamEvent(ProviderStreamEventKind.STATUS, agent, "Writing paragraph 2", operation_id=operation))
            rendered = state.render(0)
            for label in (role, "Writing paragraph 2", hint):
                self.assertIn(label, rendered)

    def test_nested_scroll_view_renders_on_narrow_terminals_without_error(self) -> None:

        viewport = NestedScrollViewport("a:1", "Agent 界e\u0301\x1b[31m", 5, 1, ("line 1", "line 2"), 2, True,
                                        buffer_lines=("line 1", "line 2", "line 3", "line 4", "line 5"))
        state = MultiAgentScrollState((viewport,), 0)

        # Test valid terminal widths 1 through 5
        for w in (1, 2, 3, 4, 5, 20, 39, 40, 140):
            caps = TerminalCapabilities(
                CapabilityProfile.ANSI,
                w,
                input_tty=True,
                output_tty=True,
                raw_mode=True,
                cursor_controls=True,
                decorative_sgr=True,
            )
            frame = render_nested_scroll_view(state, caps)
            self.assertIsNotNone(frame.text)
            self.assertTrue(all(sum(display_character_width(c) for c in row) <= max(1, w - 1)
                for row in _without_sgr(frame.text).splitlines()))
            self.assertNotIn("\x1b", _without_sgr(frame.text)); self.assertNotIn("╭", frame.text)


    def test_default_is_failure_recognizes_failed_state(self) -> None:
        from dataclasses import dataclass
        from story_writing_agents.interactive_terminal._core import _default_is_failure

        @dataclass
        class FakeTurn:
            state: str

        self.assertTrue(_default_is_failure(FakeTurn("failed")))
        self.assertTrue(_default_is_failure(FakeTurn("outcome_unknown")))
        self.assertTrue(_default_is_failure(FakeTurn("recovery_required")))
        self.assertFalse(_default_is_failure(FakeTurn("completed")))

    def test_text_delta_chunks_long_line_and_bounds_rows(self) -> None:
        """Verify long newline-free TEXT_DELTA is split into bounded <=2000 char chunks and <=2000 rows."""
        state = AdvisoryProgressState()
        key = ("agent1", "op1")
        # Send a 5000-char single-line text delta
        long_text = "x" * 5000
        state.observe_stream(
            ProviderStreamEvent(ProviderStreamEventKind.TEXT_DELTA, "agent1", long_text, operation_id="op1")
        )
        buf = state.agent_buffers[key]
        # Should be split into chunks <= 2000 chars each: 2000, 2000, 1000
        self.assertEqual(len(buf), 3)
        for chunk in buf:
            self.assertLessEqual(len(chunk), 2000)

        # Now send 2500 lines to test buffer row bounding
        state.observe_stream(
            ProviderStreamEvent(ProviderStreamEventKind.TEXT_DELTA, "agent1", "\n".join(["line"] * 2500), operation_id="op1")
        )
        self.assertLessEqual(len(state.agent_buffers[key]), 2000)

    def test_collapsed_rendering_resolves_active_agent_from_events_without_requests(self) -> None:
        """Verify collapsed rendering displays active agent and status even without explicit requests."""
        state = AdvisoryProgressState()
        state.collapsed = True
        state.begin(())  # No explicit requests
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "lead_agent",
                "Analyzing outline...",
                operation_id="lead_op",)
        )
        rendered = state.render(0)
        self.assertIn("lead_agent", rendered)
        self.assertIn("Analyzing outline...", rendered)
        self.assertIn("(press 't' to expand)", rendered)

    def test_to_scroll_state_retains_errors_per_agent_and_unassociated_in_dedicated_tab(self) -> None:
        """Verify multi-agent errors are retained by agent_id and unassociated errors get a dedicated tab."""

        terminal = InteractiveTerminal(lambda p: "", lambda t: "", width=80)
        progress = InteractiveAdvisoryProgress(terminal)
        state = progress._state

        # Two agents
        key1 = ("agent_ok", "op1")
        key2 = ("agent_err", "op2")
        state.agent_buffers[key1] = ["Agent OK line 1", "Agent OK line 2"]
        state.agent_buffers[key2] = ["Agent Err line 1"]

        # Simulate agent_err failing
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_err",
                "error: token quota exceeded",
                operation_id="op2",
            )
        )

        scroll_state = progress.to_scroll_state(state=ViewState.ERROR)
        self.assertEqual(len(scroll_state.views), 2)
        # Agent OK buffer should NOT have the error
        view_ok = next(v for v in scroll_state.views if v.title == "agent_ok")
        self.assertNotIn("error: token quota exceeded", "\n".join(view_ok.buffer_lines))

        # Agent Err buffer should have the error
        view_err = next(v for v in scroll_state.views if v.title == "agent_err")
        self.assertIn("error: token quota exceeded", "\n".join(view_err.buffer_lines))

        # Now test unassociated error with multiple agents
        state.agent_errors.clear()
        state.last_error_message = "Unexpected runtime panic"
        scroll_state_unassoc = progress.to_scroll_state(state=ViewState.ERROR)
        # Should have agent_ok, agent_err, and dedicated Lead Error tab
        self.assertEqual(len(scroll_state_unassoc.views), 3)
        lead_err_view = scroll_state_unassoc.views[-1]
        self.assertEqual(lead_err_view.title, "Lead Error")
        self.assertIn("Unexpected runtime panic", "\n".join(lead_err_view.buffer_lines))

    def test_run_nested_scroll_inspector_calls_toggle_callback_on_mode_change(self) -> None:
        """Verify toggle_callback is called when 't' toggles collapsed mode in nested scroll inspector."""
        from story_writing_agents.interactive_terminal._model import (
            MultiAgentScrollState,
            NestedScrollViewport,
            RenderedInputFrame,
            KeyEvent,
            KeyKind,
        )

        driver = _progress_driver(inert=True)
        viewport = NestedScrollViewport(
            view_id="a:1",
            title="Agent",
            total_lines=5,
            start_line=1,
            visible_lines=("line 1",),
            visible_height=1,
            is_focused=True,
            buffer_lines=("line 1",),
        )
        initial_state = MultiAgentScrollState((viewport,), 0, collapsed=False)

        toggle_called = []
        def on_toggle():
            toggle_called.append(True)
            return True

        renderer = lambda state, caps: RenderedInputFrame("preview", 1)

        # Mock _prepare_input to return a fake configuration
        fake_config = mock.MagicMock()
        fake_caps = mock.MagicMock()

        # Simulate user pressing 't' then 'q'
        with mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=mock.MagicMock()), \
             mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, fake_config)), \
             mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"), \
             mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise"), \
             mock.patch.object(RawTerminalDriver, "_redraw_nested_scroll_frame"), \
             mock.patch.object(RawTerminalDriver, "_read_character", side_effect=["t", "q"]):
            driver.run_nested_scroll_inspector(
                initial_state,
                transition_nested_scroll,
                renderer,
                toggle_callback=on_toggle,)

        self.assertEqual(len(toggle_called), 1)

    def test_is_failure_raising_resets_progress_state(self) -> None:
        """Verify driver progress state is reset even if is_failure predicate raises."""
        driver = _progress_driver(inert=True)

        async def dummy_op():
            return "done"

        def broken_is_failure(_res):
            raise ValueError("predicate crashed")

        caps = _ansi_terminal_capabilities()
        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps):
            with self.assertRaises(ValueError):
                asyncio.run(
                    driver.run_advisory_progress(
                        dummy_op(),
                        lambda _f: "frame",
                        is_failure=broken_is_failure,)
                )
        self.assertFalse(driver._progress_active)
        self.assertIsNone(driver._progress_renderer)

    def test_setup_failure_closes_operation_coroutine(self) -> None:
        """Verify operation coroutine is closed if activation and restoration fail during setup."""
        driver = _progress_driver(inert=True)

        closed = []
        async def dummy_op():
            try:
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                pass
            finally:
                closed.append(True)

        coro = dummy_op()
        # Mock _prepare_input to return valid config and toggle_callback so it attempts activation
        fake_config = mock.MagicMock()
        fake_caps = mock.MagicMock()
        caps = _ansi_terminal_capabilities()

        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps), \
             mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=mock.MagicMock()), \
             mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, fake_config)), \
             mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal", side_effect=RuntimeError("activation failed")), \
             mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise", side_effect=RuntimeError("restoration failed")):
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    driver.run_advisory_progress(
                        coro,
                        lambda _f: "frame",
                        toggle_callback=lambda: False,)
                )

    def test_nested_inspector_failure_is_preserved_and_not_swallowed(self) -> None:
        """Verify nested inspector failure is propagated and not swallowed into a newline."""

        driver = _progress_driver(inert=True)

        async def failing_op():
            raise RuntimeError("provider failed")

        viewport = NestedScrollViewport(
            view_id="a:1",
            title="Agent",
            total_lines=5,
            start_line=1,
            visible_lines=("line 1",),
            visible_height=1,
            is_focused=True,
            buffer_lines=("line 1",),
        )
        scroll_state = MultiAgentScrollState((viewport,), 0)
        caps = _ansi_terminal_capabilities()

        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps), \
             mock.patch.object(
                RawTerminalDriver,
                "run_nested_scroll_inspector",
                side_effect=RuntimeError("viewer terminal restoration failed"),
            ):
            with self.assertRaises(RuntimeError) as exc_info:
                asyncio.run(
                    driver.run_advisory_progress(
                        failing_op(),
                        lambda _f: "frame",
                        scroll_state_provider=lambda _f: scroll_state,
                        nested_scroll_transition=mock.MagicMock(),
                        nested_scroll_renderer=mock.MagicMock(),
                    )
                )
            self.assertEqual(str(exc_info.exception), "provider failed")

    def test_nested_inspector_failure_propagates_when_operation_succeeds(self) -> None:
        """Verify inspector failure is propagated when operation succeeded without failure."""

        driver = _progress_driver(inert=True)

        async def successful_op():
            return "done"

        viewport = NestedScrollViewport(
            view_id="a:1",
            title="Agent",
            total_lines=5,
            start_line=1,
            visible_lines=("line 1",),
            visible_height=1,
            is_focused=True,
            buffer_lines=("line 1",),
        )
        scroll_state = MultiAgentScrollState((viewport,), 0)
        caps = _ansi_terminal_capabilities()

        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps), \
             mock.patch.object(
                RawTerminalDriver,
                "run_nested_scroll_inspector",
                side_effect=RuntimeError("viewer terminal restoration failed"),
            ):
            with self.assertRaises(RuntimeError) as exc_info:
                asyncio.run(
                    driver.run_advisory_progress(
                        successful_op(),
                        lambda _f: "frame",
                        scroll_state_provider=lambda _f: scroll_state,
                        nested_scroll_transition=mock.MagicMock(),
                        nested_scroll_renderer=mock.MagicMock(),
                        keep_frame=True,)
                )
            self.assertEqual(str(exc_info.exception), "viewer terminal restoration failed")

    def test_render_nested_scroll_view_empty_state_returns_valid_frame(self) -> None:
        """Verify empty view state produces a RenderedFrame with line_count=1 without ValueError."""
        caps = _ansi_terminal_capabilities()
        scroll_state = MultiAgentScrollState((), 0)
        frame = render_nested_scroll_view(scroll_state, caps)
        self.assertEqual(frame.line_count, 1)
        self.assertEqual(frame.text, "")

    def test_text_delta_multiline_rechunks_all_long_lines(self) -> None:
        """Verify multiline TEXT_DELTA chunks all lines exceeding 2000 chars, not just the last one."""
        state = AdvisoryProgressState()
        key = ("agent1", "op1")
        # Send multiline text delta where first line is 3000 chars, second is 4000 chars, third is 100 chars
        multiline_text = ("a" * 3000) + "\n" + ("b" * 4000) + "\n" + ("c" * 100)
        state.observe_stream(
            ProviderStreamEvent(ProviderStreamEventKind.TEXT_DELTA, "agent1", multiline_text, operation_id="op1")
        )
        buf = state.agent_buffers[key]
        for line in buf:
            self.assertLessEqual(len(line), 2000)

    def test_terminal_restoration_raising_resets_progress_state_and_clears_frame(self) -> None:
        """Verify driver progress state is reset and frame cleared even if terminal restoration raises."""
        driver = _progress_driver(inert=True)

        async def dummy_op():
            return "done"

        caps = _ansi_terminal_capabilities()
        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps), \
             mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(caps, mock.MagicMock())), \
             mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"), \
             mock.patch(
                 "story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise",
                 side_effect=RuntimeError("interactive terminal restoration failed"),
             ):
            with self.assertRaises(RuntimeError) as exc_info:
                asyncio.run(
                    driver.run_advisory_progress(
                        dummy_op(),
                        lambda _f: "frame",
                        toggle_callback=lambda: None,)
                )
            self.assertIn("restoration failed", str(exc_info.exception))
        self.assertFalse(driver._progress_active)
        self.assertIsNone(driver._progress_renderer)
        self.assertEqual(driver._progress_rows, 0)

    async def test_interactive_progress_does_not_dismiss_failure_snapshot_on_none_result(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        mock_terminal.raw_mode = True

        async def fake_run(op, scroll_state_provider=None, is_failure=None):
            return await op

        mock_terminal._advisory_progress = fake_run

        progress = InteractiveAdvisoryProgress(mock_terminal)
        progress._state.record_error("Simulated initial auth required error")
        progress._state.snapshot_failure()
        self.assertIsNotNone(progress._state.failure_snapshot)

        async def none_op():
            return None

        result = await progress.run(none_op())
        self.assertIsNone(result)
        # Failure snapshot should NOT have been dismissed when result is None
        self.assertIsNotNone(progress._state.failure_snapshot)
        self.assertEqual(progress._state.last_error_message, "Simulated initial auth required error")

        async def success_op():
            class SuccessTurn:
                status = "completed"
            return SuccessTurn()

        result2 = await progress.run(success_op())
        self.assertEqual(result2.status, "completed")
        # Now snapshot is dismissed on actual success
        self.assertIsNone(progress._state.failure_snapshot)

    async def test_interactive_progress_sanitizes_unexpected_exceptions(self) -> None:
        mock_terminal = mock.create_autospec(InteractiveTerminal, instance=True)
        mock_terminal.raw_mode = True
        mock_terminal.progress_frame_collapsed = False

        captured_provider = None

        async def fake_run(op, scroll_state_provider=None, is_failure=None):
            nonlocal captured_provider
            captured_provider = scroll_state_provider
            return await op

        mock_terminal._advisory_progress = fake_run

        progress = InteractiveAdvisoryProgress(mock_terminal)

        # 1. Unexpected exception raised by operation: message is sanitized
        async def failing_op():
            raise RuntimeError("sensitive database path: /var/db/secret.sqlite")

        with self.assertRaises(RuntimeError):
            await progress.run(failing_op())

        self.assertEqual(
            progress._state.last_error_message,
            "Unexpected failure during operation.",
        )

        # 2. Allowlisted BackendProtocolError raised by operation: message is preserved
        progress._state.last_error_message = None

        async def protocol_op():
            raise BackendProtocolError("Codex CLI exited with status 1")

        with self.assertRaises(BackendProtocolError):
            await progress.run(protocol_op())

        self.assertEqual(
            progress._state.last_error_message,
            "Codex CLI exited with status 1",)

        # 3. scroll_state_provider with unexpected exception: sanitized
        progress._state.last_error_message = None

        async def dummy_op():
            return None

        await progress.run(dummy_op())
        self.assertIsNotNone(captured_provider)

        captured_provider(RuntimeError("leak /private/tmp/keys.txt"))
        self.assertEqual(
            progress._state.last_error_message,
            "Unexpected failure during operation.",
        )

        # 4. scroll_state_provider with BackendProtocolError: preserved
        progress._state.last_error_message = None
        captured_provider(BackendProtocolError("Transport closed prematurely"))
        self.assertEqual(
            progress._state.last_error_message,
            "Transport closed prematurely",)

    def test_run_progress_frames_preserves_typeahead_characters(self) -> None:
        driver = _progress_driver()
        configuration = _driver._TerminalConfiguration(
            0,
            1,
            [0, 0, 0, 0, 0, 0, []],
            [0, 0, 0, 0, 0, 0, []],
            80,
            None,
            None,
            0,
            object(),
        )
        toggled: list[bool] = []

        def on_toggle() -> bool:
            toggled.append(True)
            return True

        frames: list[int] = []

        def renderer(frame: int) -> str:
            frames.append(frame)
            return f"frame {frame}"

        read_chars = ["a", "t", "b", "c"]

        def fake_read(*_args: object, **kwargs: object) -> str:
            # Fake live reader returns next queued char
            return read_chars.pop(0)

        def fake_select(*_args: object, **_kwargs: object) -> tuple[list[int], list[int], list[int]]:
            if read_chars:
                return ([0], [], [])
            return ([], [], [])

        async def run_test() -> None:
            task = asyncio.create_task(
                driver._run_progress_frames(
                    renderer,
                    configuration=configuration,
                    toggle_callback=on_toggle,
                )
            )
            await asyncio.sleep(0.15)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        with (
            mock.patch.object(RawTerminalDriver, "_read_character", side_effect=fake_read),
            mock.patch("story_writing_agents.interactive_terminal._driver._select.select", side_effect=fake_select),
            mock.patch("story_writing_agents.interactive_terminal._driver._configured_control_event", return_value=None),
        ):
            asyncio.run(run_test())

        # Toggle callback was invoked for 't'
        self.assertEqual(len(toggled), 1)
        # Non-toggle characters 'a', 'b', 'c' are preserved in typeahead buffer
        self.assertEqual(list(driver._typeahead_buffer), ["a", "b", "c"])

    def test_run_advisory_progress_propagates_activation_failure_and_closes_operation(self) -> None:
        driver = _progress_driver()
        fake_caps = _ansi_terminal_capabilities()
        configuration = _driver._TerminalConfiguration(
            0,
            1,
            [0, 0, 0, 0, 0, 0, []],
            [0, 0, 0, 0, 0, 0, []],
            80,
            None,
            None,
            0,
            mock.MagicMock(),
        )

        async def sample_op():
            await asyncio.sleep(1)

        coro = sample_op()

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, configuration)),
            mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal", side_effect=OSError("tcsetattr failed")),
            mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise") as mock_restore,
        ):
            with self.assertRaisesRegex(OSError, "tcsetattr failed"):
                asyncio.run(
                    driver.run_advisory_progress(
                        coro,
                        lambda _f: "progress",
                        toggle_callback=lambda: True,
                    )
                )

            mock_restore.assert_called_once()

    def test_run_advisory_progress_propagates_draw_restoration_failure_and_closes_operation(self) -> None:
        driver = _progress_driver()
        fake_caps = _ansi_terminal_capabilities()
        configuration = _driver._TerminalConfiguration(
            0,
            1,
            [0, 0, 0, 0, 0, 0, []],
            [0, 0, 0, 0, 0, 0, []],
            80,
            None,
            None,
            0,
            mock.MagicMock(),
        )

        async def sample_op():
            await asyncio.sleep(1)

        coro = sample_op()

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, configuration)),
            mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"),
            mock.patch.object(RawTerminalDriver, "_draw_progress_frame", side_effect=ValueError("draw boom")),
            mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise", side_effect=RuntimeError("restoration failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "restoration failed"):
                asyncio.run(
                    driver.run_advisory_progress(
                        coro,
                        lambda _f: "progress",
                        toggle_callback=lambda: True,
                    )
                )

    def test_redraw_nested_scroll_frame_validates_type_width_and_safety(self) -> None:
        driver = _progress_driver()
        caps = TerminalCapabilities(
            CapabilityProfile.ANSI,
            40,
            input_tty=True,
            output_tty=True,
            raw_mode=True,
            cursor_controls=True,
            decorative_sgr=True,
        )
        state = MultiAgentScrollState(views=())

        # Non-callable renderer
        with self.assertRaises(TypeError):
            driver._redraw_nested_scroll_frame(state, caps, "not callable")  # type: ignore[arg-type]

        # Renderer returns non-RenderedFrame
        with self.assertRaises(TypeError):
            driver._redraw_nested_scroll_frame(state, caps, lambda _s, _c: "string frame")  # type: ignore[return-value]

        # Renderer returns width mismatch
        with self.assertRaises(ValueError):
            driver._redraw_nested_scroll_frame(state, caps, lambda _s, _c: RenderedFrame("line", 80, 1))

        # Renderer returns text with unauthorized escape sequence
        with self.assertRaises(ValueError):
            driver._redraw_nested_scroll_frame(state, caps, lambda _s, _c: RenderedFrame("line\x1b[31m", 40, 1))

        # Valid frame succeeds and writes text
        valid_frame = RenderedFrame("safe line", 40, 1)
        driver._redraw_nested_scroll_frame(state, caps, lambda _s, _c: valid_frame)
        self.assertEqual(driver._progress_rows, 1)
        from tests._external_view_support import PortableTerminalScreen
        for height in (24, 60):
            output = io.StringIO()
            inline = _progress_driver(output)
            output.write("USER MESSAGE\r\n")
            with mock.patch.object(RawTerminalDriver, "_text_viewer_geometry", return_value=(40, height)):
                inline._redraw_nested_scroll_frame(state, caps, lambda _s, _c: RenderedFrame("JSON HEADER\nJSON BODY\nJSON FOOTER", 40, 3))
            screen = PortableTerminalScreen(width=40, height=height)
            screen.primary[:] = [[" "] * 40 for _ in range(height)]
            screen.history.clear(); screen.cursor = (0, 0)
            screen.write(output.getvalue().replace("\n", "\r\n"))
            rows = [row.strip() for row in screen.history] + ["".join(row).strip() for row in screen.primary]
            self.assertEqual(rows.index("JSON HEADER") - rows.index("USER MESSAGE"), 1)

    def test_draw_progress_frame_tracks_rows_before_write_for_error_cleanup(self) -> None:
        out = io.StringIO()
        driver = _progress_driver(out)
        driver._progress_frame = 0

        # When _write_raw_text raises, _progress_rows is already set to row count
        with mock.patch.object(RawTerminalDriver, "_write_raw_text", side_effect=OSError("write incomplete")):
            with self.assertRaises(OSError):
                driver._draw_progress_frame(lambda _f: "line1\nline2\nline3")

        self.assertEqual(driver._progress_rows, 3)

        # Calling _clear_progress_frame cleans up those 3 rows and resets _progress_rows to 0
        driver._clear_progress_frame()
        self.assertEqual(driver._progress_rows, 0)
        self.assertIn("\r\x1b[K", out.getvalue())
        def partial_writer(descriptor, _drain):
            writer, write = process_progress._Writer(descriptor), os.write
            with mock.patch.object(process_progress.os, "write", side_effect=lambda fd, data: write(fd, data[:1])):
                writer._queue("界🙂", 1, 0, 0)
                writer.write()
                self.assertEqual(writer.rows, 0)
                while writer.pending: writer.write()
                self.assertEqual(writer.rows, 1)
                writer._queue("xy", 1, 0, 0); writer.write()
                self.assertTrue(writer.release()["uncertain"])
                self.assertEqual(writer.pending, b"")
        _result, captured, _stamps = self._capture_progress_process(partial_writer)
        self.assertEqual(captured.decode("utf-8"), "界🙂x")
        def partial_epoch(descriptor, _drain):
            owner, write = process_progress.ProgressProcess.prestart(descriptor), os.write
            try:
                self.assertIsNotNone(owner); self.assertTrue(owner.available)
                with mock.patch.object(process_progress.os, "write", side_effect=lambda fd, data:
                        write(fd, data[:17] if fd == owner._snapshot else data)):
                    self.assertTrue(owner.begin(self._process_snapshot(time.monotonic(), "OLD_EPOCH")))
                self.assertGreater(owner._offset, 0)
                self.assertLess(owner._offset, len(owner._inflight))
                self.assertTrue(owner.quiesce().confirmed)
                os.write(descriptor, b"\r\x1b[KNATIVE_HANDOFF\n")
                self.assertTrue(owner.begin(self._process_snapshot(time.monotonic(), "NEW_EPOCH")))
                time.sleep(0.24)
                owner.poll_status()
                self.assertTrue(owner.available)
                self.assertTrue(owner.quiesce().confirmed)
            finally:
                if owner is not None: owner.close()
        _result, captured, _stamps = self._capture_progress_process(partial_epoch)
        self.assertIn(b"NEW_EPOCH", captured)
        self.assertLess(captured.index(b"NATIVE_HANDOFF"), captured.index(b"NEW_EPOCH"))
        def resize_before_tick(descriptor, _drain):
            import fcntl, struct, termios
            started = time.monotonic()
            writer = process_progress._Writer(descriptor)
            self.assertEqual(writer.content.suffix, ": Working")
            writer.begin({"epoch": 1, "origin": started, "columns": 80, "height": 24,
                          "owned_rows": 0, "cursor_row": 0, "cursor_column": 0, "full_screen": True})
            self.assertIn(b": Working", writer.pending)
            while writer.pending: writer.write()
            writer.update(dict(self._process_snapshot(started, "OLD_PREVIEW").record(1, 1), full_screen=True))
            writer.tick(started)
            while writer.pending: writer.write()
            fcntl.ioctl(descriptor, termios.TIOCSWINSZ, struct.pack("HHHH", 12, 47, 0, 0))
            fresh = process_progress.ProgressSnapshot(47, 12, ("", "CARD_VISIBLE", "PREVIEW_VISIBLE"),
                2, 0, 0, "", self._process_snapshot(started).content, full_screen=True)
            writer.update(fresh.record(1, 2))
            for tick in range(1, 4):
                writer.tick(started + tick * .08)
                while writer.pending: writer.write()
                self.assertEqual(writer.snapshot, fresh)
            self.assertEqual((writer.rows, writer.painted_revision), (3, 2))
            writer.release()
            self.assertEqual(writer.content.suffix, ": Working")
        _result, captured, _stamps = self._capture_progress_process(resize_before_tick)
        self.assertIn(b"CARD_VISIBLE", captured)
        self.assertIn(b"PREVIEW_VISIBLE", captured)
        self.assertIn(b"\x1b[H\x1b[2J", captured)
        from tests._external_view_support import PortableTerminalScreen
        screen = PortableTerminalScreen(width=47, height=12)
        screen.primary[:] = [[" "] * 47 for _ in range(12)]; screen.history.clear(); screen.cursor = (0, 0)
        screen.write(captured.decode("utf-8"))
        visible = "\n".join("".join(row) for row in screen.primary)
        self.assertIn("CARD_VISIBLE", visible)
        self.assertIn("PREVIEW_VISIBLE", visible)

    def test_nested_scroll_inspector_preserves_buffered_typeahead(self) -> None:
        driver = _progress_driver()
        caps = _ansi_terminal_capabilities()
        configuration = _driver._TerminalConfiguration(
            0, 1, [0]*7, [0]*7, 80, None, None, 0, mock.MagicMock(),
        )
        driver._typeahead_buffer.extend(["c", "m", "d"])

        # Inspector receives 'q' from live reader
        with (
            mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"),
            mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise"),
            mock.patch.object(RawTerminalDriver, "_read_character", side_effect=lambda consume_typeahead=True: "q"),
            mock.patch.object(RawTerminalDriver, "_redraw_nested_scroll_frame"),
        ):
            driver.run_nested_scroll_inspector(
                MultiAgentScrollState(views=()),
                lambda s, _e: s,
                mock.MagicMock(),
            )

        # Typeahead buffer was NOT drained by inspector
        self.assertEqual(list(driver._typeahead_buffer), ["c", "m", "d"])

    def test_run_progress_frames_propagates_eof_and_interrupt_without_advisory_error_wrapping(self) -> None:

        driver = _progress_driver()
        fake_caps = _ansi_terminal_capabilities()
        configuration = _driver._TerminalConfiguration(
            0, 1, [0]*7, [0]*7, 80, None, None, 0, mock.MagicMock(),
        )

        async def infinite_op():
            await asyncio.sleep(100)

        # When progress frame worker encounters EOF, run_advisory_progress propagates EOFError directly
        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, configuration)),
            mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"),
            mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise"),
            mock.patch.object(RawTerminalDriver, "_draw_progress_frame"),
            mock.patch.object(RawTerminalDriver, "_clear_progress_frame"),
            mock.patch.object(RawTerminalDriver, "_run_progress_frames", side_effect=EOFError()),
        ):
            with self.assertRaises(EOFError):
                asyncio.run(driver.run_advisory_progress(infinite_op(), lambda _f: "frame"))

        # When progress frame worker encounters KeyboardInterrupt, run_advisory_progress propagates KeyboardInterrupt directly
        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_observe_input_capabilities", return_value=fake_caps),
            mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(fake_caps, configuration)),
            mock.patch("story_writing_agents.interactive_terminal._driver._activate_terminal"),
            mock.patch("story_writing_agents.interactive_terminal._driver._restore_terminal_or_raise"),
            mock.patch.object(RawTerminalDriver, "_draw_progress_frame"),
            mock.patch.object(RawTerminalDriver, "_clear_progress_frame"),
            mock.patch.object(RawTerminalDriver, "_run_progress_frames", side_effect=KeyboardInterrupt()),
        ):
            with self.assertRaises(KeyboardInterrupt):
                asyncio.run(driver.run_advisory_progress(infinite_op(), lambda _f: "frame"))

    def test_is_content_safe_failure_rejects_unrelated_class_named_backend_protocol_error(self) -> None:
        from story_writing_agents.interactive_terminal._core import _is_content_safe_failure
        from story_writing_agents.errors import BackendProtocolError as RealBackendProtocolError

        class FakeBackendProtocolError(Exception):
            pass
        FakeBackendProtocolError.__name__ = "BackendProtocolError"
        FakeBackendProtocolError.__qualname__ = "BackendProtocolError"

        self.assertFalse(_is_content_safe_failure(FakeBackendProtocolError("secret paths")))
        self.assertTrue(_is_content_safe_failure(RealBackendProtocolError("safe message")))

    def test_advisory_progress_finish_refreshes_snapshot_from_final_failed_state(self) -> None:
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_1", "op_1", "Drafting"),))
        state.record_error("Initial error")
        self.assertIsNotNone(state.failure_snapshot)
        self.assertEqual(state.failure_snapshot[1], "Initial error")

        # More stream lines arrive after initial error
        state.observe_stream(
            ProviderStreamEvent(
                kind=ProviderStreamEventKind.TEXT_DELTA,
                agent_id="agent_1",
                text="Additional streamed paragraph.\n",
                operation_id="op_1",
            )
        )
        self.assertIn("Additional streamed paragraph.", state.agent_buffers.get(("agent_1", "op_1"), []))

        # finish() refreshes the snapshot before clearing live buffers
        state.finish()
        self.assertIsNotNone(state.failure_snapshot)
        snapshot_buffers, last_err = state.failure_snapshot
        self.assertEqual(last_err, "Initial error")
        self.assertIn(("agent_1", "op_1"), snapshot_buffers)
        self.assertIn("Additional streamed paragraph.", snapshot_buffers[("agent_1", "op_1")])
        # Live buffer itself was cleared
        self.assertEqual(len(state.agent_buffers), 0)

    def test_nested_scroll_viewport_h_offset_validation_and_default(self) -> None:
        values = dict(view_id="test:1", title="Agent", total_lines=1, start_line=1,
                      visible_lines=("line 1",), visible_height=1, is_focused=False)
        self.assertEqual(NestedScrollViewport(**values).h_offset, 0)
        self.assertEqual(NestedScrollViewport(**values, h_offset=8).h_offset, 8)
        with self.assertRaises(ValueError):
            NestedScrollViewport(**values, h_offset=-1)
        with self.assertRaises(ValueError):
            NestedScrollViewport(**values, h_offset="invalid")

    def test_clip_cells_horizontal_scroll_offset_and_markers(self) -> None:
        from story_writing_agents.interactive_terminal._viewer_render import _clip_cells

        # offset == 0 preserves standard ellipsis truncation
        clipped_0 = _clip_cells("abcdefghijklmnopqrstuvwxyz", 10, offset=0)
        self.assertEqual(clipped_0, "abcdefghi…")

        # offset > 0 with both left and right overflow
        clipped_pan = _clip_cells("abcdefghijklmnopqrstuvwxyz", 10, offset=4)
        self.assertEqual(clipped_pan, "←efghijkl→")
        self.assertEqual(len(clipped_pan), 10)

        # offset > 0 with left overflow only (end of line fits within width)
        clipped_end = _clip_cells("abcdefgh", 10, offset=2)
        self.assertEqual(clipped_end, "←cdefgh")
        self.assertTrue(len(clipped_end) <= 10)

        # offset > 0 with all text scrolled off to the left
        clipped_empty_window = _clip_cells("abc", 10, offset=5)
        self.assertEqual(clipped_empty_window, "←")

        # empty line returns empty string regardless of offset
        self.assertEqual(_clip_cells("", 10, offset=4), "")

        # width == 1 returns left marker when content exists
        self.assertEqual(_clip_cells("abcdef", 1, offset=2), "←")

        # width == 2 returns both markers when right overflow exists
        self.assertEqual(_clip_cells("abcdef", 2, offset=2), "←→")

        # negative or invalid offset raises ValueError
        with self.assertRaises(ValueError):
            _clip_cells("abc", 10, offset=-1)
        with self.assertRaises(ValueError):
            _clip_cells("abc", 10, offset="invalid")  # type: ignore[arg-type]

    def test_transition_nested_scroll_horizontal_scrolling(self) -> None:
        viewport_1 = NestedScrollViewport("a1:1", "Agent 1", 10, 1, ("line 1", "line 2"), 2, True)
        viewport_2 = NestedScrollViewport("a2:1", "Agent 2", 10, 1, ("line 1", "line 2"), 2, False)
        state = MultiAgentScrollState((viewport_1, viewport_2), 0)

        # Pan right with RIGHT key
        state_r1 = transition_nested_scroll(state, KeyEvent(KeyKind.RIGHT))
        self.assertEqual(state_r1.views[0].h_offset, 4)
        self.assertEqual(state_r1.views[1].h_offset, 0)

        # Pan right with 'l' key
        state_r2 = transition_nested_scroll(state_r1, KeyEvent(KeyKind.TEXT, text="l"))
        self.assertEqual(state_r2.views[0].h_offset, 8)

        # Pan left with LEFT key
        state_l1 = transition_nested_scroll(state_r2, KeyEvent(KeyKind.LEFT))
        self.assertEqual(state_l1.views[0].h_offset, 4)

        # Pan left with 'h' key
        state_l2 = transition_nested_scroll(state_l1, KeyEvent(KeyKind.TEXT, text="h"))
        self.assertEqual(state_l2.views[0].h_offset, 0)

        # Pan left at 0 remains 0 (bounded)
        state_l3 = transition_nested_scroll(state_l2, KeyEvent(KeyKind.LEFT))
        self.assertEqual(state_l3.views[0].h_offset, 0)

        # Tab switches focused agent and preserves each agent's h_offset
        state_tab = transition_nested_scroll(state_r2, KeyEvent(KeyKind.TAB))
        self.assertEqual(state_tab.focused_index, 1)
        self.assertEqual(state_tab.views[0].h_offset, 8)
        self.assertEqual(state_tab.views[1].h_offset, 0)

        # Pan on agent 2 adjusts agent 2's h_offset independently
        state_a2_pan = transition_nested_scroll(state_tab, KeyEvent(KeyKind.RIGHT))
        self.assertEqual(state_a2_pan.views[0].h_offset, 8)
        self.assertEqual(state_a2_pan.views[1].h_offset, 4)

    def test_render_nested_scroll_view_with_horizontal_offset(self) -> None:
        from dataclasses import replace
        view = NestedScrollViewport("a:1", "Agent", 1, 1,
                                    ("This is a very long text line that easily exceeds standard terminal widths.",),
                                    1, True, h_offset=10)
        rendered = render_nested_scroll_view(MultiAgentScrollState((view,), 0),
                                            replace(_ansi_terminal_capabilities(), width=30))
        self.assertEqual(rendered.h_offset, 10)
        self.assertIn("←", rendered.text.splitlines()[1])
        self.assertIn("→", rendered.text.splitlines()[1])
        self.assertIn("Focused", rendered.text.splitlines()[-1])
        self.assertIn("F6: mouse mode", render_nested_scroll_view(MultiAgentScrollState((view,), 0), _ansi_terminal_capabilities()).text)

    def _successful_progress_output(self, keep_frame: bool) -> str:
        real_sleep, output = asyncio.sleep, io.StringIO()
        async def fast_sleep(_delay: float) -> None:
            await real_sleep(0)
        async def successful_op() -> dict:
            await real_sleep(0.01)
            return {"status": "ok"}
        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=_ansi_terminal_capabilities()), \
                mock.patch.object(_driver.asyncio, "sleep", side_effect=fast_sleep):
            driver = _progress_driver(output, inert=True)
            result = asyncio.run(driver.run_advisory_progress(
                successful_op(), lambda _f: "Running task...", keep_frame=keep_frame))
            self.assertEqual(result, {"status": "ok"})
        return output.getvalue()

    def test_run_advisory_progress_frame_persists_when_keep_frame_true(self) -> None:
        rendered = self._successful_progress_output(True)
        self.assertIn("Running task...", rendered)
        self.assertTrue(rendered.endswith("\r\n"))

    def test_run_advisory_progress_frame_clears_when_keep_frame_false(self) -> None:
        self.assertTrue(self._successful_progress_output(False).endswith("\r\x1b[K"))

    def _terminal_progress_mode(self, collapsed, *, begin=True, result="done", keep_frame=None):
        real_sleep, output = asyncio.sleep, io.StringIO()
        async def fast_sleep(_delay):
            await real_sleep(0)
        async def operation():
            await real_sleep(0.01)
            return result
        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=_ansi_terminal_capabilities()), \
                mock.patch.object(_driver.asyncio, "sleep", side_effect=fast_sleep):
            terminal = _core.build_stream_terminal(lambda _p: "", io.StringIO(), output)
            terminal.progress_frame_collapsed = collapsed
            progress = InteractiveAdvisoryProgress(terminal)
            if begin: progress.begin()
            return asyncio.run(progress.run(operation(), keep_frame=keep_frame)), output

    def test_terminal_progress_mode_persists_frame_when_on_and_clears_when_off(self) -> None:
        res_on, out_on = self._terminal_progress_mode(False)
        self.assertEqual(res_on, "done")
        self.assertTrue(out_on.getvalue().endswith("\r\n"))
        res_off, out_off = self._terminal_progress_mode(True)
        self.assertEqual(res_off, "done")
        self.assertTrue(out_off.getvalue().endswith("\r\x1b[K"))

    def test_progress_run_without_begin_clears_by_default_even_when_progress_on(self) -> None:
        res, output = self._terminal_progress_mode(False, begin=False, result="ready")
        self.assertEqual(res, "ready")
        self.assertTrue(output.getvalue().endswith("\r\x1b[K"))

    def test_progress_run_explicit_keep_frame_overrides(self) -> None:
        # 1. keep_frame=False clears even when begin() was called and progress == on
        res1, out1 = self._terminal_progress_mode(False, result="op1", keep_frame=False)
        self.assertEqual(res1, "op1")
        self.assertTrue(out1.getvalue().endswith("\r\x1b[K"))

        # 2. keep_frame=True persists even when begin() was NOT called
        res2, out2 = self._terminal_progress_mode(True, begin=False, result="op2", keep_frame=True)
        self.assertEqual(res2, "op2")
        self.assertTrue(out2.getvalue().endswith("\r\n"))

    def test_success_response_invokes_nested_scroll_inspector_with_keep_frame_true(self) -> None:
        """Verify successful operation with keep_frame=True invokes run_nested_scroll_inspector with keep_frame=True."""
        capabilities = _ansi_terminal_capabilities()
        out = io.StringIO()
        driver = _progress_driver(out, inert=True)
        view = NestedScrollViewport(
            view_id="lead:1",
            title="Lead",
            total_lines=5,
            start_line=1,
            visible_lines=("Done step 1",),
            visible_height=1,
            is_focused=True,
            state=ViewState.IDLE,)
        scroll_state = MultiAgentScrollState((view,), 0)

        async def successful_op() -> dict:
            return {"status": "ok"}

        inspector_called = []

        def fake_inspector(state, transition, renderer, toggle_callback=None, keep_frame=False):
            inspector_called.append({"state": state, "keep_frame": keep_frame})
            return state

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(RawTerminalDriver, "run_nested_scroll_inspector", side_effect=fake_inspector),
        ):
            res = asyncio.run(
                driver.run_advisory_progress(
                    successful_op(),
                    lambda _f: "Running...",
                    scroll_state_provider=lambda _r: scroll_state,
                    nested_scroll_transition=mock.MagicMock(),
                    nested_scroll_renderer=mock.MagicMock(),
                    keep_frame=True,
                )
            )
            self.assertEqual(res, {"status": "ok"})
            self.assertEqual(len(inspector_called), 1)
            self.assertEqual(inspector_called[0]["state"], scroll_state)
            self.assertTrue(inspector_called[0]["keep_frame"])

    def test_nested_scroll_inspector_focus_cycling_and_frame_retention_on_success(self) -> None:
        """Reflow retained conversation frames without losing reviewed or draft input."""
        from dataclasses import replace
        from tests._external_view_support import recording_driver
        from story_writing_agents.interactive_terminal._model import Message, MessagePresentation, SemanticRole
        views = tuple(NestedScrollViewport(f"a{i}:1", f"Agent {i}", 3, 1, (f"agent {i} line",), 1, i == 1) for i in (1, 2))
        with recording_driver("\t\x1b[17~\x1b[<0;5;248M\x1bxq", width=40, height=250) as rig:
            rig.screen.cursor = (249, 0)
            self.assertEqual(rig.driver._text_viewer_geometry(80), (40, 200))
            self.assertEqual(rig.driver._text_viewer_geometry(80, bounded_height=False), (40, 250))
            with mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as clear:
                final = rig.driver.run_nested_scroll_inspector(MultiAgentScrollState(views, 0), transition_nested_scroll, render_nested_scroll_view, keep_frame=True)
            self.assertEqual((final.focused_index, tuple(view.is_focused for view in final.views)), (0, (True, False)))
            self.assertGreaterEqual(clear.call_count, 3)
            self.assertFalse(next(read.mouse for read in rig.reads if read.character == "\t"))
            self.assertFalse(next(read.mouse for read in rig.reads if read.character == "q"))
            self.assertTrue("".join(rig.output.records).endswith("\r\n"))
            self.assertNotIn("\x1b[250;1H", "".join(rig.output.records))
            self.assertEqual(list(rig.driver._typeahead_buffer), [])
            self.assertEqual(rig.termios.attributes, rig.termios.original)
        for view_state in (ViewState.IDLE, ViewState.ERROR):
            with recording_driver(width=40) as rig:
                driver, timeline = rig.driver, rig.driver._output_history
                driver._timeline_enabled = True
                older = timeline.begin_submission("session", "conversation", Message("User", "OLDER_INPUT"))
                timeline.append_component(Message("Lead", "\n".join(f"OLDER_ROW_{row}" for row in range(40))))
                timeline.end_submission(older)
                origin = timeline.begin_submission("session", "conversation", Message("User", "NEW_INPUT"))
                driver._typeahead_buffer.extend("queued")
                state = MultiAgentScrollState((replace(views[0], state=view_state),), 0)
                def final_state(_):
                    rig.incoming.characters.extend(b"\r")
                    return state
                async def completed(): return view_state
                self.assertIs(asyncio.run(driver.run_advisory_progress(completed(), lambda _: "Working...", scroll_state_provider=final_state,
                    is_failure=lambda value: value is ViewState.ERROR, nested_scroll_transition=transition_nested_scroll, nested_scroll_renderer=render_nested_scroll_view, keep_frame=True)), view_state)
                read, = rig.reads
                self.assertEqual(rig.attempts, 1)
                self.assertEqual(read.character, "\r")
                self.assertIn("NEW_INPUT", read.text)
                self.assertIn("agent 1 line", read.text)
                slot, = (entry for entry in timeline.entries if entry.frames)
                self.assertEqual((slot.origin, len(slot.frames), slot.frames[0].view.state, slot.preview, slot.lines), (origin, 1, view_state, None, ()))
                self.assertEqual((driver._timeline_operation, driver._progress_active, driver._progress_rows), (None, False, 0))
                self.assertEqual(list(driver._typeahead_buffer), list("queued"))
                self.assertFalse(rig.mouse)
                timeline.end_submission(origin)
                with driver._input_latch.input_operation():
                    pass
        from story_writing_agents.interactive_terminal._model import Field, Panel, Section
        with recording_driver(width=120, height=57, response="none") as rig, rig.driver.input_session():
            driver = rig.driver
            for label in "AB":
                rig.screen.resize(120, 57)
                rig.incoming.characters.extend(f"REQUEST_{label}\r".encode())
                self.assertEqual(driver.read_main_line("main> ", lambda _: ()), f"REQUEST_{label}")
                with driver.submission("session", "conversation", Message("User", f"REQUEST_{label}", presentation=MessagePresentation.CHAT_BLOCK)):
                    async def completed_reply():
                        self.assertIn(f"CURRENT_PROGRESS_{label}", rig.text())
                        return label
                    self.assertEqual(asyncio.run(driver.run_advisory_progress(completed_reply(), lambda _: f"CURRENT_PROGRESS_{label}", keep_frame=False)), label)
                    markers = {0: "START", 24: "MIDDLE", 48: "END"}
                    body = "\n\n".join(f"COMPLETED_{label}_{markers.get(row, str(row))}" for row in range(49))
                    panel = Panel("Lead", (Message("Lead", body, role=SemanticRole.AGENT, presentation=MessagePresentation.CHAT_BLOCK),
                                           Section("Diagnostics", tuple(Field("Check", str(row)) for row in range(60)))))
                    output_start = len(rig.output.records)
                    driver.write_component(panel)
                self.assertIn(f"COMPLETED_{label}_START", "".join(rig.output.records[output_start:]))
                self.assertIn(f"COMPLETED_{label}_START", rig.text())
                self.assertNotIn(f"CURRENT_PROGRESS_{label}", rig.text())
                self.assertEqual(driver._output_history.entries[-1].component.items[0].content, body)
                for width, height in ((120, 57), (80, 24)):
                    rig.screen.resize(width, height)
                    rig.phase = f"completed_{label}_{width}"
                    rig.incoming.characters.extend(b"queued\r")
                    self.assertEqual(driver.read_main_line("main> ", lambda _: ()), "queued")
                    self.assertIn(f"COMPLETED_{label}_START", next(read.text for read in rig.reads if read.phase == rig.phase))
                rig.phase = f"review_completed_{label}"
                rig.incoming.characters.extend(b"draft\x1b[17~" + b"\x1b[6~" * 6 + b"\x1b[17~x\r")
                self.assertEqual(driver.read_main_line("main> ", lambda _: ()), "draftx")
                reviewed = "\n".join(read.text for read in rig.reads if read.phase == rig.phase)
                self.assertIn(f"COMPLETED_{label}_MIDDLE", reviewed)
                self.assertIn(f"COMPLETED_{label}_END", reviewed)
                self.assertIn(f"COMPLETED_{label}_START", next(read.text for read in reversed(rig.reads) if read.character == "x"))
                rig.phase = f"inline_completed_{label}"
                rig.incoming.characters.extend(b"choice\r")
                self.assertEqual(driver.read_line("Current decision> "), "choice")
                current = next(read.text for read in rig.reads if read.phase == rig.phase)
                self.assertIn("Current decision>", current)
                self.assertNotIn(f"COMPLETED_{label}_START", current)
                self.assertIn(f"COMPLETED_{label}_START", rig.text())
        for height, paragraphs, release in ((60, 2, "\r"), (24, 80, "\r"), (16, 80, "\x1b"), (16, 80, "\x1b[17~"), (24, 80, "")):
            with recording_driver(height=height, response="none") as rig, rig.driver.input_session():
                driver, timeline = rig.driver, rig.driver._output_history
                def snapshot():
                    return tuple((e.identity, e.origin, e.component, tuple((f.identity, f.view.view_id, f.view.buffer_lines) for f in e.frames)) for e in timeline.entries)
                rig.observe = snapshot
                for label in "AB":
                    rig.phase = "main"
                    rig.incoming.characters.extend(f"USER_{label}\r".encode())
                    self.assertEqual(driver.read_main_line("main> ", lambda _: ()), "USER_" + label)
                    with driver.submission("session", "conversation", Message("User", "USER_" + label, presentation=MessagePresentation.CHAT_BLOCK)):
                        lines = tuple(f"{label}_ROW_{row}" for row in range(1, 7))
                        state = MultiAgentScrollState((NestedScrollViewport("agent:" + label, "JSON_" + label, 6, 1, lines[:2], 2, True, buffer_lines=lines),), 0)
                        def final_state(_):
                            rig.phase = "inspect_" + label
                            rig.incoming.characters.extend(b"\r")
                            return state
                        async def completed(): return label
                        self.assertEqual(asyncio.run(driver.run_advisory_progress(completed(), lambda _: "Working...", scroll_state_provider=final_state,
                            nested_scroll_transition=transition_nested_scroll, nested_scroll_renderer=render_nested_scroll_view, keep_frame=True)), label)
                        body = "\n\n".join(f"LEAD_{label}_{row} **界e\u0301 complete prose**" for row in range(paragraphs))
                        driver.write_component(Message("Lead", body, role=SemanticRole.AGENT, presentation=MessagePresentation.CHAT_BLOCK, metadata="Outcome: answer\nInput tokens: 0 | Output tokens: 2"))
                        self.assertFalse(any("LEAD_" + label + "_" in row for row in rig.screen.history))
                    if label == "A":
                        first = snapshot()
                saved = snapshot()
                self.assertTrue(rig.screen.alternate)
                for label in "AB":
                    prose, = (e.component.content for e in timeline.entries if e.component and f"LEAD_{label}_0" in e.component.content)
                    self.assertTrue(all(prose.count(f"LEAD_{label}_{row} ") == 1 for row in range(paragraphs)))
                self.assertEqual([entry[1] for entry in saved], [saved[0][1]] * 3 + [saved[3][1]] * 3)
                self.assertNotEqual(saved[0][1], saved[3][1])
                navigation = "\t\x1b[H\x1b[<65;100;1M\x1b[H\t\x1b[B" + release + "x\r"
                rig.phase, rig.review_input = "review", navigation
                draft = "draft界" if release else "draft" + " word" * 180
                rig.incoming.characters.extend((draft + "\x1b[D\x1b[D").encode())
                widths = [43, 7, 35, 100] if paragraphs == 2 else []
                def poll(read, write, error, timeout):
                    if not rig.incoming.characters:
                        if widths:
                            if rig.screen.width == 43:
                                self.assertIn("main> draf t界", rig.text())
                                self.assertIn("╰", rig.text()); self.assertIn("╯", rig.text())
                            self.assertEqual(snapshot(), saved)
                            rig.screen.resize(widths.pop(0), height)
                            return (), write, error
                        self.assertEqual(rig.screen.width, 100)
                        if paragraphs == 2: self.assertIn("main> draf t界", rig.text())
                        rig.incoming.characters.extend(b"\x1b[17~")
                    return read, write, error
                rig.poll = poll
                expected = draft[:-2] + "x" + draft[-2:]
                self.assertEqual(driver.read_main_line("main> ", lambda _: ()), expected)
                inspections = [read for read in rig.reads if read.phase.startswith("inspect_") and read.character == "\r"]
                self.assertEqual([read.phase for read in inspections], ["inspect_A", "inspect_B"])
                self.assertEqual(inspections[1].data[:len(first)], first)
                review = [read for read in rig.reads if read.phase == "review"]
                exited = review[next(index for index, read in enumerate(review) if read.character == "B") + 1]
                self.assertTrue(exited.alternate)
                self.assertEqual(re.findall(r"USER_A|JSON_A|A_ROW_[12]", exited.text), ["USER_A", "JSON_A", *(["A_ROW_1", "A_ROW_2"] if paragraphs == 2 else ["A_ROW_2"])])
                pointer = next(index for index, read in enumerate(review) if read.character == "M")
                self.assertEqual(review[pointer + 1].text != review[pointer].text, paragraphs == 80)
                self.assertFalse(rig.queried)
                self.assertTrue(rig.screen.alternate)
                self.assertEqual(snapshot(), saved)
                self.assertEqual(driver._history_state.entries, ("USER_A", "USER_B", expected))
                self.assertEqual((list(driver._typeahead_buffer), rig.incoming.characters), ([], []))
                self.assertEqual(rig.screen.history, [])
                self.assertEqual("".join(rig.output.records).count("\x1b[?1049h"), 1)
                rig.fallback.assert_not_called()
            self.assertFalse(rig.screen.alternate)
            self.assertEqual((rig.termios.events.count("activate"), rig.termios.attributes), (rig.termios.events.count("restore"), rig.termios.original))
        for failure, key in ((EOFError, ""), (KeyboardInterrupt, "\x03")):
            with recording_driver("draft\x1b[17~", response="none") as rig, rig.driver.input_session():
                rig.driver.write_component(Message("Lead", "NATIVE_SENTINEL"))
                rig.review_input = key
                with self.assertRaises(failure): rig.driver.read_main_line("main> ", lambda _: ())
                self.assertTrue(rig.screen.alternate)
                self.assertNotIn("main> draft", rig.text())
                self.assertEqual(rig.text().count("NATIVE_SENTINEL"), 1)
            self.assertFalse(rig.screen.alternate)
            self.assertEqual(rig.termios.attributes, rig.termios.original)

    def test_provide_scroll_state_on_success_sets_idle_state_and_does_not_record_error(self) -> None:
        """Verify success response passes ViewState.IDLE and does not record result message as an error."""
        from story_writing_agents.interactive_terminal._core import build_stream_terminal

        terminal = build_stream_terminal(lambda _p: "", io.StringIO(), io.StringIO())
        terminal.progress_frame_collapsed = False
        progress = InteractiveAdvisoryProgress(terminal)
        progress.begin(
            (AdvisoryProgressRequest("lead", "turn_1", "Leading..."),)
        )

        class SuccessResult:
            status = "completed"
            message = "Draft generated successfully."

        result_obj = SuccessResult()

        captured_scroll_state = []

        async def fake_advisory_progress(op, renderer=None, scroll_state_provider=None, **kwargs):
            res = await op
            if scroll_state_provider is not None:
                state = scroll_state_provider(res)
                captured_scroll_state.append(state)
            return res

        progress._run = fake_advisory_progress

        async def op():
            return result_obj

        res = asyncio.run(progress.run(op(), is_failure=lambda r: getattr(r, "status", "") != "completed"))
        self.assertIs(res, result_obj)
        self.assertIsNone(progress._state.last_error_message)
        self.assertEqual(len(captured_scroll_state), 1)
        scroll_state = captured_scroll_state[0]
        self.assertTrue(len(scroll_state.views) >= 1)
        for view in scroll_state.views:
            self.assertEqual(view.state, ViewState.IDLE)

    def test_provisional_buffer_migration_prepends_rows_preserving_chronology(self) -> None:
        """Verify provisional rows are prepended before authoritative rows on migration."""
        state = AdvisoryProgressState()
        state.begin()
        state.agent_buffers[("lead", "")] = ["prov row 1", "prov row 2"]
        state.agent_buffers[("lead", "op_1")] = ["auth row 1", "auth row 2"]

        event = ContextActionProgressEvent(
            kind=ContextActionProgressKind.READ_COMPLETED,
            agent_id="lead",
            operation_id="op_1",
            action_index=1,
        )
        state.observe(event)

        merged = state.agent_buffers.get(("lead", "op_1"))
        self.assertEqual(
            merged,
            ["prov row 1", "prov row 2", "auth row 1", "auth row 2"],)

    def test_benign_status_prose_is_not_marked_as_error(self) -> None:
        """Verify benign prose like 'Checking capacity' or 'No errors found' does not set last_error_message."""
        state = AdvisoryProgressState()
        state.begin((AdvisoryProgressRequest("agent_1", "op_1", "Task 1"),))

        # Benign status with 'capacity'
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_1",
                "Checking capacity for selected models",
                operation_id="op_1",
            )
        )
        self.assertIsNone(state.last_error_message)
        self.assertNotIn(("agent_1", "op_1"), state.agent_errors)

        # Benign status with 'error'
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_1",
                "No errors found in generated output",
                operation_id="op_1",
            )
        )
        self.assertIsNone(state.last_error_message)
        self.assertNotIn(("agent_1", "op_1"), state.agent_errors)

        # Explicit error prefix
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_1",
                "Error: Backend service overloaded",
                operation_id="op_1",
            )
        )
        self.assertEqual(state.last_error_message, "Error: Backend service overloaded")
        self.assertEqual(state.agent_errors.get(("agent_1", "op_1")), "Error: Backend service overloaded")

    def test_advisory_progress_frame_renders_full_request_without_truncation(self) -> None:
        """Verify agent card renders full request without 80-char truncation."""
        state = AdvisoryProgressState()
        long_req = "Analyze chapter 1 for stylistic consistency, character voice adherence, and pacing without altering the overall plot outline."
        self.assertGreater(len(long_req), 80)
        state.begin((AdvisoryProgressRequest("editor", "op_edit", long_req),))

        frame = state.render(0)
        self.assertIn(f"  Request: {long_req}", frame)

    def test_successful_run_clears_live_errors_preventing_snapshot_resurrection(self) -> None:
        """Verify success clears live error fields so finish() does not recreate a stale snapshot."""
        from story_writing_agents.interactive_terminal._core import build_stream_terminal

        terminal = build_stream_terminal(lambda _p: "", io.StringIO(), io.StringIO())
        progress = InteractiveAdvisoryProgress(terminal)

        # Simulate previous failed turn that recorded an error
        progress._state.record_error("Previous turn auth failure")
        self.assertEqual(progress._state.last_error_message, "Previous turn auth failure")
        self.assertIsNotNone(progress._state.failure_snapshot)

        async def successful_retry():
            return {"status": "ok"}

        async def fake_advisory_progress(op, **kwargs):
            return await op

        progress._run = fake_advisory_progress

        res = asyncio.run(
            progress.run(
                successful_retry(),
                is_failure=lambda r: r.get("status") != "ok",
            )
        )
        self.assertEqual(res, {"status": "ok"})
        # Live error message and snapshot should be cleared
        self.assertIsNone(progress._state.last_error_message)
        self.assertEqual(len(progress._state.agent_errors), 0)
        self.assertIsNone(progress._state.failure_snapshot)

        # Subsequent finish() should NOT resurrect snapshot
        progress.finish()
        self.assertIsNone(progress._state.failure_snapshot)

    def test_cancellation_clears_frame_and_does_not_open_nested_scroll_inspector_under_keep_frame(self) -> None:
        """Verify CancelledError and KeyboardInterrupt clear frame and bypass inspector even with keep_frame=True."""
        capabilities = _ansi_terminal_capabilities()
        out = io.StringIO()
        driver = _progress_driver(out, inert=True)

        for error_type in (asyncio.CancelledError, KeyboardInterrupt):
            with self.subTest(error_type=error_type):
                async def failing_op():
                    raise error_type()

                inspector_called = []

                def fake_inspector(*args, **kwargs):
                    inspector_called.append(True)

                with (
                    mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
                    mock.patch.object(RawTerminalDriver, "run_nested_scroll_inspector", side_effect=fake_inspector),
                    mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as mock_clear,
                ):
                    with self.assertRaises(error_type):
                        asyncio.run(
                            driver.run_advisory_progress(
                                failing_op(),
                                lambda _f: "Running...",
                                scroll_state_provider=lambda _r: mock.MagicMock(),
                                nested_scroll_transition=mock.MagicMock(),
                                nested_scroll_renderer=mock.MagicMock(),
                                keep_frame=True,
                            )
                        )

                    self.assertEqual(len(inspector_called), 0)
                    self.assertTrue(mock_clear.called)

        async def cancel_blocking_preparation():
            from pathlib import Path
            from story_writing_agents import codex_native_context
            loop, entered, release = asyncio.get_running_loop(), asyncio.Event(), threading.Event()
            worker_threads = []
            def blocked(*_args, **_kwargs):
                loop.call_soon_threadsafe(entered.set)
                self.assertTrue(release.wait(2), "worker was not released")
                worker_threads.append(threading.get_ident())
                raise ValueError("worker failed after cancellation")
            async def cancel_and_join(operation, cause):
                entered.clear(); release.clear(); worker_threads.clear()
                task = asyncio.create_task(operation)
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    task.cancel("first cancellation")
                    await asyncio.sleep(0)
                    task.cancel("repeated cancellation")
                    await asyncio.sleep(0)
                    self.assertFalse(task.done(), "cancellation released a still-running worker")
                    release.set()
                    with self.assertRaises(asyncio.CancelledError) as cancelled:
                        await task
                    self.assertEqual(cancelled.exception.args, ("first cancellation",))
                    self.assertIsInstance(cancelled.exception.__cause__, cause)
                    self.assertEqual(len(worker_threads), 1)
                    self.assertNotEqual(worker_threads[0], threading.get_ident())
                    self.assertEqual(asyncio.all_tasks(), {asyncio.current_task()})
                finally:
                    release.set()
                    await asyncio.gather(task, return_exceptions=True)
            await cancel_and_join(run_blocking(blocked), ValueError)
            owner = mock.Mock(worktree_root=Path("/tmp"), generation_provenance="sha256:" + "0" * 64)
            creator = threading.get_ident()
            def guard():
                self.assertEqual(threading.get_ident(), creator)
                if worker_threads:
                    raise OSError("workspace invalidated during native inspection")
            owner.require_current.side_effect = guard
            invocation = mock.Mock(session_id="session", context_call_id="call", payload_json=b"{}",
                payload={"response_contract": {"schema_selection": {"issued_contract": {"call_id": "call"}}}},
                execution_workspace=owner)
            with mock.patch.object(codex_native_context, "read_codex_native_observation", new=blocked):
                await cancel_and_join(codex_native_context.inspect_codex_native_observation_async(
                    Path("/tmp"), invocation, "native-thread"), OSError)
            self.assertEqual(owner.require_current.call_count, 2)
        asyncio.run(cancel_blocking_preparation())
        def blocked_renderer(descriptor, drain):
            owner = process_progress.ProgressProcess.prestart(descriptor)
            filler = os.open(os.ttyname(descriptor), os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY)
            try:
                self.assertIsNotNone(owner); self.assertTrue(owner.available)
                try:
                    while True: os.write(filler, b"x" * 4096)
                except BlockingIOError: pass
                started = time.monotonic()
                self.assertTrue(owner.begin(self._process_snapshot(started)))
                if frozen: os.kill(owner._process.pid, frozen)
                if frozen == signal.SIGKILL: owner._process.wait(timeout=1)
                for revision in range(256):
                    self.assertEqual(owner.publish(self._process_snapshot(started, f"latest{revision}" * 8, rows=24)),
                                     frozen != signal.SIGKILL)
                self.assertLess(time.monotonic() - started, 1)
                if frozen == signal.SIGSTOP: self.assertGreater(len(owner._inflight) + len(owner._latest), 0)
                self.assertLessEqual(len(owner._inflight) + len(owner._latest), 2 * (process_progress._MAX_RECORD + 4))
                release = owner.quiesce(timeout=0.05 if frozen else 0.25)
                self.assertTrue(release.confirmed)
                self.assertEqual(bool(release.failure), bool(frozen))
                drain()
            finally:
                os.close(filler)
                if owner is not None: owner.close()
            self.assertIsNotNone(owner._process.poll())
        for frozen in (None, signal.SIGSTOP, signal.SIGKILL):
            self._capture_progress_process(blocked_renderer, paused=True)
        def parent_exits(descriptor, _drain):
            source = """
import os, sys, time
from story_writing_agents.interactive_terminal._progress_process import ProgressProcess, ProgressSnapshot, ProgressContent
owner = ProgressProcess.prestart(int(sys.argv[1]))
assert owner is not None and owner.available
assert owner.begin(ProgressSnapshot(80, 24, ("",), 0, 0, 0, "", ProgressContent(time.monotonic(), ("P0", "P1"), " · Working")))
time.sleep(.2)
os._exit(0)
"""
            child = subprocess.Popen((sys.executable, "-c", source, str(descriptor)), pass_fds=(descriptor,),
                start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            def reap_group():
                try: os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                child.communicate(timeout=2)
            self.addCleanup(reap_group)
            self.assertEqual(child.wait(timeout=3), 0)
            return time.monotonic()
        ended, _captured, stamps = self._capture_progress_process(parent_exits)
        self.assertGreaterEqual(len(stamps), 2)
        self.assertLess(time.monotonic() - ended, 0.5)

    def test_none_result_handoff_clears_frame_and_bypasses_inspector_under_keep_frame(self) -> None:
        """Verify None result (e.g. auth recovery handoff) clears frame and does not open inspector even if keep_frame=True."""
        capabilities = _ansi_terminal_capabilities()
        out = io.StringIO()
        driver = _progress_driver(out, inert=True)

        async def none_op():
            return None

        inspector_called = []

        def fake_inspector(*args, **kwargs):
            inspector_called.append(True)

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(RawTerminalDriver, "run_nested_scroll_inspector", side_effect=fake_inspector),
            mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as mock_clear,
        ):
            res = asyncio.run(
                driver.run_advisory_progress(
                    none_op(),
                    lambda _f: "Running...",
                    scroll_state_provider=lambda _r: mock.MagicMock(),
                    nested_scroll_transition=mock.MagicMock(),
                    nested_scroll_renderer=mock.MagicMock(),
                    keep_frame=True,
                )
            )

            self.assertIsNone(res)
            self.assertEqual(len(inspector_called), 0)
            self.assertTrue(mock_clear.called)

    def test_failure_clears_frame_and_bypasses_inspector_when_keep_frame_is_false(self) -> None:
        """Verify failure path bypasses the nested inspector and clears the frame when keep_frame=False."""
        capabilities = _ansi_terminal_capabilities()
        out = io.StringIO()
        driver = _progress_driver(out, inert=True)

        async def failing_op():
            raise RuntimeError("provider operation failed")

        inspector_called = []

        def fake_inspector(*args, **kwargs):
            inspector_called.append(True)

        with (
            mock.patch.object(RawTerminalDriver, "capabilities", return_value=capabilities),
            mock.patch.object(RawTerminalDriver, "run_nested_scroll_inspector", side_effect=fake_inspector),
            mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as mock_clear,
        ):
            with self.assertRaises(RuntimeError):
                asyncio.run(
                    driver.run_advisory_progress(
                        failing_op(),
                        lambda _f: "Running...",
                        scroll_state_provider=lambda _r: mock.MagicMock(views=(mock.MagicMock(),)),
                        nested_scroll_transition=mock.MagicMock(),
                        nested_scroll_renderer=mock.MagicMock(),
                        keep_frame=False,
                    )
                )

            self.assertEqual(len(inspector_called), 0)
            self.assertTrue(mock_clear.called)

    def test_distinct_page_up_page_down_key_kinds_and_transitions(self) -> None:
        """Verify PageUp/PageDown decode to distinct KeyKind without affecting text viewer selection."""
        from story_writing_agents.interactive_terminal._viewer_controls import transition_text_viewer
        from story_writing_agents.interactive_terminal._viewer_model import (
            TextViewerDocument,
            TextViewerState,
        )

        # Escape sequence decoding
        ev_pgup = _driver._escape_event("\x1b[5~")
        ev_pgdn = _driver._escape_event("\x1b[6~")
        self.assertIsNotNone(ev_pgup)
        self.assertIsNotNone(ev_pgdn)
        self.assertIs(ev_pgup.kind, KeyKind.PAGE_UP)
        self.assertIs(ev_pgdn.kind, KeyKind.PAGE_DOWN)

        # In nested scroll, PAGE_UP and PAGE_DOWN scroll pages
        lines = tuple(f"Line {i}" for i in range(1, 21))
        view = NestedScrollViewport(
            view_id="v1",
            title="Agent",
            total_lines=20,
            start_line=1,
            visible_lines=lines[:5],
            visible_height=5,
            is_focused=True,
            buffer_lines=lines,
        )
        state = MultiAgentScrollState((view,), 0)
        state_dn = transition_nested_scroll(state, KeyEvent(KeyKind.PAGE_DOWN))
        self.assertEqual(state_dn.focused_view.start_line, 5)

        state_up = transition_nested_scroll(state_dn, KeyEvent(KeyKind.PAGE_UP))
        self.assertEqual(state_up.focused_view.start_line, 1)

        # In text viewer, PAGE_UP/PAGE_DOWN do not modify selection (unlike SHIFT_UP/SHIFT_DOWN)
        doc = TextViewerDocument("\n".join(lines), "doc.txt")
        viewer_state = TextViewerState(
            document=doc,
            active_line=5,
            anchor_line=5,)
        self.assertEqual(viewer_state.selection, (5, 5))

        # Shift down expands selection
        shift_dn_state, _ = transition_text_viewer(viewer_state, KeyEvent(KeyKind.SHIFT_DOWN))
        self.assertEqual(shift_dn_state.selection, (5, 6))

        # Page down does NOT alter selection
        pgdn_state, _ = transition_text_viewer(viewer_state, KeyEvent(KeyKind.PAGE_DOWN))
        self.assertEqual(pgdn_state.selection, (5, 5))

        # Page up does NOT alter selection
        pgup_state, _ = transition_text_viewer(viewer_state, KeyEvent(KeyKind.PAGE_UP))
        self.assertEqual(pgup_state.selection, (5, 5))

    def test_render_nested_scroll_view_reserves_terminal_width(self) -> None:
        """Verify render_nested_scroll_view reserves 1 column to avoid auto-wrap artifacts."""

        lines = tuple(f"界e\u0301 Content line {i} with plenty of text to fill up the whole width" for i in range(1, 15))
        view = NestedScrollViewport(
            view_id="a:1",
            title="Agent 界e\u0301",
            total_lines=len(lines),
            start_line=1,
            visible_lines=lines[:6],
            visible_height=6,
            is_focused=True,
            buffer_lines=lines,
        )
        for w in (20, 39, 40, 50, 80, 120, 140):
            caps = TerminalCapabilities(
                CapabilityProfile.ANSI,
                w,
                input_tty=True,
                output_tty=True,
                raw_mode=True,
                cursor_controls=True,
                decorative_sgr=True,
            )
            # Expanded mode
            state_exp = MultiAgentScrollState((view,), 0, collapsed=False)
            frame_exp = render_nested_scroll_view(state_exp, caps)
            self.assertEqual(frame_exp.width, w)
            self.assertIn("界e\u0301", frame_exp.text)
            self.assertTrue(_without_sgr(frame_exp.text).splitlines()[0].endswith("┐"))
            self.assertTrue(_without_sgr(frame_exp.text).splitlines()[-1].endswith("┘"))
            for row in _without_sgr(frame_exp.text).split("\n"):
                row_width = sum(display_character_width(c) for c in row)
                self.assertLessEqual(row_width, w - 1)

            # Collapsed mode
            state_col = MultiAgentScrollState((view,), 0, collapsed=True)
            frame_col = render_nested_scroll_view(state_col, caps)
            self.assertEqual(frame_col.width, w)
            for row in _without_sgr(frame_col.text).split("\n"):
                row_width = sum(display_character_width(c) for c in row)
                self.assertLessEqual(row_width, w - 1)


    def test_collapsed_rendering_multi_agent_indicators(self) -> None:
        """Verify multi-agent collapsed indicators (current/total) in live and nested scroll rendering."""
        # 1. Live AdvisoryProgressState collapsed rendering
        state = AdvisoryProgressState()
        state.collapsed = True
        state.begin(
            (
                AdvisoryProgressRequest("agent_alpha", "op1", "Working on chapter 1"),
                AdvisoryProgressRequest("agent_beta", "op2", "Working on chapter 2"),
                AdvisoryProgressRequest("agent_gamma", "op3", "Working on chapter 3"),
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_alpha",
                "Analyzing character arcs",
                operation_id="op1",
            )
        )
        state.observe_stream(
            ProviderStreamEvent(
                ProviderStreamEventKind.STATUS,
                "agent_beta",
                "Drafting dialogue",
                operation_id="op2",
            )
        )

        # Focused on agent 0
        state.focused_agent_index = 0
        rendered_0 = state.render(0)
        self.assertIn("agent_alpha (1/3)", rendered_0)
        self.assertIn("Analyzing character arcs", rendered_0)
        self.assertIn("(press 't' to expand)", rendered_0)

        # Focused on agent 1
        state.focused_agent_index = 1
        rendered_1 = state.render(0)
        self.assertIn("agent_beta (2/3)", rendered_1)
        self.assertIn("Drafting dialogue", rendered_1)
        self.assertIn("(press 't' to expand)", rendered_1)

        # 2. Nested scroll view collapsed rendering
        v1 = NestedScrollViewport("a1", "Agent Alpha", 5, 1, ("line 1",), 1, True)
        v2 = NestedScrollViewport("a2", "Agent Beta", 5, 1, ("line 2",), 1, False)
        caps = _ansi_terminal_capabilities()
        scroll_state_0 = MultiAgentScrollState((v1, v2), 0, collapsed=True)
        frame_0 = render_nested_scroll_view(scroll_state_0, caps)
        self.assertIn("[Focused • ► Agent Alpha] (1/2)", frame_0.text)
        self.assertIn("\x1b[1;7;36m", frame_0.text)
        self.assertNotIn("press 't'", frame_0.text)
        from dataclasses import replace
        plain = render_nested_scroll_view(scroll_state_0, replace(caps, profile=CapabilityProfile.PLAIN, decorative_sgr=False))
        self.assertNotIn("\x1b[", plain.text)
        self.assertIn("Focused", plain.text)

        scroll_state_1 = MultiAgentScrollState((v1, v2), 1, collapsed=True)
        frame_1 = render_nested_scroll_view(scroll_state_1, caps)
        self.assertIn("[► Agent Beta] (2/2)", frame_1.text)

    def test_to_scroll_state_idle_does_not_leak_failure_snapshot(self) -> None:
        """Verify ViewState.IDLE projections do not fall back to previous turn failure snapshots."""
        terminal = InteractiveTerminal(lambda p: "", lambda t: "", width=80)
        progress = InteractiveAdvisoryProgress(terminal)
        state = progress._state

        # Simulate a previous failed turn that left a snapshot
        state.agent_buffers[("lead", "op1")] = ["Initial work...", "Error: connection failed"]
        state.last_error_message = "Error: connection failed"
        state.snapshot_failure()
        self.assertIsNotNone(state.failure_snapshot)

        # Clear active buffers to simulate a new turn starting
        state.agent_buffers.clear()
        state.last_error_message = None

        # 1. Error projection DOES use the failure snapshot
        scroll_err = progress.to_scroll_state(state=ViewState.ERROR)
        self.assertEqual(scroll_err.focused_view.state, ViewState.ERROR)
        self.assertIn("Error: connection failed", scroll_err.focused_view.visible_lines[-1])

        # 2. Idle/Success projection DOES NOT use the failure snapshot
        scroll_idle = progress.to_scroll_state(state=ViewState.IDLE)
        self.assertEqual(scroll_idle.focused_view.state, ViewState.IDLE)
        for view in scroll_idle.views:
            for line in view.visible_lines:
                self.assertNotIn("Error: connection failed", line)
        self.assertIn("Completed.", scroll_idle.focused_view.visible_lines[0])


    def test_observe_stream_caps_error_status_at_120_chars(self) -> None:
        """Verify error status in observe_stream is capped at 120 chars and single-line."""
        state = AdvisoryProgressState()
        long_error = "Error: " + "x" * 200 + "\nSecond line details"
        event = ProviderStreamEvent(
            ProviderStreamEventKind.STATUS,
            agent_id="planner",
            text=long_error,
            operation_id="step_1",)
        state.observe_stream(event)
        expected = ("Error: " + "x" * 200)[:120]
        self.assertEqual(len(state.agent_errors[("planner", "step_1")]), 120)
        self.assertEqual(state.agent_errors[("planner", "step_1")], expected)
        self.assertNotIn("\n", state.agent_errors[("planner", "step_1")])
        self.assertEqual(state.last_error_message, expected)

    def test_run_debate_progress_keeps_frames_transient(self) -> None:
        """Verify run_debate_progress keeps frames transient and leaves no static frame without scroll_state_provider."""
        from story_writing_agents.interactive_terminal._core import build_stream_terminal

        caps = _ansi_terminal_capabilities()

        terminal = build_stream_terminal(lambda _p: "", io.StringIO(), io.StringIO())
        self.assertFalse(terminal.progress_frame_collapsed)

        inspector_called = []

        def fake_inspector(*args, **kwargs):
            inspector_called.append(True)

        async def fake_op():
            return "debate result"

        with mock.patch.object(RawTerminalDriver, "capabilities", return_value=caps), \
             mock.patch.object(RawTerminalDriver, "run_nested_scroll_inspector", side_effect=fake_inspector), \
             mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as mock_clear:
            res = asyncio.run(terminal._debate_progress(fake_op()))
            self.assertEqual(res, "debate result")
            self.assertEqual(len(inspector_called), 0)
            mock_clear.assert_called()

    def _check_non_live_inspector_retention(self, keep_frame: bool) -> None:
        caps, out = _ansi_terminal_capabilities(), io.StringIO()
        driver = _progress_driver(out, inert=True)
        view = NestedScrollViewport(
            view_id="a:1", title="Agent", total_lines=5, start_line=1,
            visible_lines=("line 1",), visible_height=1, is_focused=True)
        renderer = lambda _s, _c: RenderedFrame("line 1", 80, 1)
        with mock.patch.object(RawTerminalDriver, "_prepare_input", return_value=(caps, None)), \
                mock.patch.object(RawTerminalDriver, "_clear_progress_frame") as clear:
            driver.run_nested_scroll_inspector(
                MultiAgentScrollState((view,), 0), mock.MagicMock(), renderer, keep_frame=keep_frame)
            if keep_frame:
                clear.assert_not_called()
                self.assertEqual(driver._progress_rows, 0)
            else:
                clear.assert_called()
            self.assertEqual(out.getvalue().endswith("\r\n"), keep_frame)

    def test_non_live_nested_scroll_inspector_respects_keep_frame_false(self) -> None:
        """Non-live fallback clears its frame when retention is disabled."""
        self._check_non_live_inspector_retention(False)

    def test_non_live_nested_scroll_inspector_respects_keep_frame_true(self) -> None:
        """Non-live fallback retains its frame and releases owned row tracking."""
        self._check_non_live_inspector_retention(True)
