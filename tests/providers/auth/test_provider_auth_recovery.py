"""Issue 631 authentication evidence; all providers and login processes are synthetic."""
from __future__ import annotations
from story_writing_agents.agent_context.actions import CONTEXT_ACTION_POLICY
from story_writing_agents.agent_context.accounting import ProviderCallKind
from story_writing_agents.agent_context.invocation import context_execution as owner_context_execution
from tests.agent_context.fixtures import execution_fixture as fixture_execution_fixture
from story_writing_agents.agent_context.contracts import call_offers as owner_call_offers
from tests.provider_wire_fixture import OwnedNativeHistory, selection_plan, assert_phase_guide
from story_writing_agents.lead_schema_groups import LeadGroupPhase
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from types import CoroutineType, GeneratorType
from unittest import mock
from story_writing_agents.backend import AgentBackend
from story_writing_agents.orchestrator import StoryRuntime
from story_writing_agents import provider_context_thread_store
from story_writing_agents import orchestrator as orchestrator_module
from story_writing_agents.agent_context import ProviderCallState, canonical_provider_json
from story_writing_agents.agent_context.manifest import ContextScope, ContextSubjectKind
from story_writing_agents.agents import LEAD_ORCHESTRATOR, PLOT_ARCHITECT, CHARACTER_CUSTODIAN
from story_writing_agents.antigravity_adapter import AntigravityAdapter
from story_writing_agents.codex_adapter import CodexAdapter
from story_writing_agents.config import ConfigManager
from story_writing_agents.conversations import CollaborationConfirmationDecision, CollaborationEventKind, CollaborationExecutionResult, CollaborationSpecialistReplyPayload, CollaborationLeadOutcomeFailureCode, CollaborationLeadOutcomeFailurePayload, CollaborationNextAction, CollaborationStepState
from story_writing_agents.conversations.event_vocabulary import CollaborationBudgetPolicy
from story_writing_agents.errors import ProviderAuthenticationRequiredError
from story_writing_agents.interactive_controller._lead_policy import InteractiveLeadAdapter
from story_writing_agents.orchestrator import RuntimeSession
from story_writing_agents.prompts import PromptAssembler
from story_writing_agents.provider_adapter import ProviderInvocation, ProviderInvocationError, ProviderResponseDiagnostic, ProviderResult, provider_failure_accounting, record_provider_failure_accounting
from story_writing_agents.provider_auth import ProviderAuthService, ProviderAuthState, ProviderLoginResult
from story_writing_agents.provider_auth_recovery import ProviderAuthRecovery, authentication_replay, provider_activity, request_authentication, validate_provider_replay
from story_writing_agents.provider_process import ProcessResult
from story_writing_agents.workspace.session_artifact_binding import compose_session_artifact_binding
from story_writing_agents.workspace.session_resources import provision_session_resources

from tests import controller_lead_adapter_fixture as terminal_fixtures
from tests.lead_fixtures import preparation_data, provider_responses, runtime_setup
from story_writing_agents.conversations import LeadOutcomeKind, CollaborationNextAction
from tests.lead_fixtures.provider_responses import specialist_assignments as _assignments
from tests.helpers import initialized_workspace, live_provider_execution_workspace, pristine_initialized_workspace
from tests.providers.auth.test_interactive_auth import ScriptedAuthService, TerminalHarness, snapshot, status
from tests.providers.auth.test_provider_auth import ScriptedProcess, ScriptedProcessFactory
from story_writing_agents.agent_context.invocation import provider as ctx_provider




def incident_bytes(**changes):
    """Preserve native failure shape; never import private incident diagnostics."""
    terminal = dict(conversation_id='', status='ERROR', response='',
        error='authentication failed or timed out', duration_seconds=0, num_turns=0, usage=dict(
        input_tokens=0, output_tokens=0, thinking_tokens=0, cache_read_tokens=0, total_tokens=0))
    terminal.update(changes)
    return canonical_provider_json(terminal) + b"\n"


def auth_failure(provider="antigravity", *, safe=True, validator=lambda: True):
    failure = ProviderAuthenticationRequiredError(provider, replay_safe=safe)
    if validator is not None: failure.attach_replay_validator(validator)
    return failure


async def drive_recovery(operation, callback=lambda _key: True, *, progress_timeout=30, progress_state=None):
    """Drive the private async coordination seam with bounded synthetic authority."""
    recovery = ProviderAuthRecovery()
    keys = []
    async def scoped():
        with recovery.scope(): return await operation
    task = asyncio.create_task(scoped())
    try:
        while not task.done():
            ready = asyncio.create_task(recovery.wait_ready())
            # Harness progress allowance includes synchronous fixture Git work.
            done, _ = await asyncio.wait((task, ready), return_when=asyncio.FIRST_COMPLETED,
                                         timeout=progress_timeout)
            ready.cancel()
            await asyncio.gather(ready, return_exceptions=True)
            if not done:
                failure = AssertionError("recovery failed to make bounded progress")
                try:
                    state = {"auth_ready": recovery._ready.is_set(), "pending_auth": len(recovery._pending),
                             "active_providers": recovery._active, "task_done": task.done()}
                    failure.add_note(f"safe coordination state: {state!r}")
                    if progress_state is not None:
                        failure.add_note(f"safe fixture state: {progress_state()!r}")
                    chain, link = [], task.get_coro()
                    for _ in range(16):
                        if type(link) is CoroutineType:
                            label = "coroutine"
                            code, frame, link = link.cr_code, link.cr_frame, link.cr_await
                        elif type(link) is GeneratorType:
                            label = "generator"
                            code, frame, link = link.gi_code, link.gi_frame, link.gi_yieldfrom
                        else:
                            chain.append(("unknown-terminal",))
                            break
                        chain.append((label, code.co_qualname, frame.f_lineno if frame is not None else None))
                    failure.add_note(f"safe await chain (max16 links): {chain!r}")
                    stacks = []
                    for frame in tuple(sys._current_frames().values())[:8]:
                        stack = []
                        for _ in range(16):
                            if frame is None: break
                            stack.append((frame.f_code.co_qualname, frame.f_lineno))
                            frame = frame.f_back
                        stacks.append(stack)
                    failure.add_note(f"safe anonymous stacks (max8x16): {stacks!r}")
                except Exception as error:
                    failure.add_note(f"safe diagnostic exception: {type(error).__name__}")
                raise failure
            if task.done(): break
            key = recovery.next_request()
            keys.append(key)
            recovery.resolve(key, callback(key))
        return await task, keys
    finally:
        if not task.done(): task.cancel()
        recovery.close()
        await asyncio.gather(task, return_exceptions=True)


class AuthClassificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_antigravity_incident_shape_is_auth_and_safe_to_replay(self):
        self.assertTrue(incident_bytes().endswith(b"\n"))
        failure = AntigravityAdapter._authentication_failure(incident_bytes(), 1)
        self.assertEqual(failure.provider, "antigravity")
        self.assertTrue(failure.replay_safe)
        self.assertFalse(failure.validate_replay())

    async def test_antigravity_partial_timeout_auth_preserves_both_native_facts(self):
        workspace = pristine_initialized_workspace(self)
        adapter = AntigravityAdapter(executable=str(Path(sys.executable).resolve(strict=True)),
            timeout_seconds=7, state_root=workspace.path('auth-partial-timeout'),
            explicit_model=None, explicit_effort=None)
        definition = replace(PromptAssembler(workspace).build_definition(
            session_id='auth-partial-timeout', agent_id=PLOT_ARCHITECT), backend='antigravity')
        binding = adapter.bind(definition)
        self.addCleanup(adapter.release, binding)
        provision_session_resources(workspace.root, "auth-partial-timeout")
        owner = compose_session_artifact_binding(workspace.root, "auth-partial-timeout")
        with owner.open_ready_resources() as access:
            access.install_provider_role(adapter.session_role_projection(binding))
        invocation = ProviderInvocation(session_id='auth-partial-timeout', schema={
            'type': 'object'}, payload={'synthetic': 'unchanged'}, thread_id='existing-thread',
            execution_workspace=self.enterContext(live_provider_execution_workspace(workspace.root,
            'auth-partial-timeout')))
        marker = b'[agy] print timeout after 7s with turn in progress; returning partial output\n'
        native = ProcessResult(stdout=incident_bytes(), stderr=marker, returncode=1)

        with (mock.patch('story_writing_agents.antigravity_adapter.run_process',
            new=mock.AsyncMock(return_value=native))):
            with self.assertRaises(ProviderInvocationError) as caught:
                await adapter.invoke(binding, invocation)

        failure = caught.exception
        authentication = failure.authentication_failure
        self.assertIs(type(authentication), ProviderAuthenticationRequiredError)
        self.assertTrue(authentication.replay_safe)
        self.assertTrue(failure.timed_out)
        self.assertFalse(failure.taint_existing_thread)
        self.assertTrue(AgentBackend._context_failure_timed_out(failure))
        self.assertEqual(failure.response_diagnostic, ProviderResponseDiagnostic(native.stdout, marker, 1))
        accounting = provider_failure_accounting(failure)
        self.assertIs(accounting.state, ProviderCallState.SUBMITTED)
        self.assertEqual(accounting.actual_transport_utf8_bytes, len(invocation.payload_json))

    async def test_antigravity_partial_and_malformed_shapes_never_grant_replay(self):
        original = json.loads(incident_bytes())
        variants = []
        for key in original:
            value = dict(original)
            value.pop(key)
            variants.append(value)
        for (key, value) in ((('num_turns', 1), ('num_turns', False), ('duration_seconds', 0.0),
            ('conversation_id', 'started'), ('response', 'partial generated text'),
            ('structured_output', {}), ('unexpected', None))):
            variants.append({**original, key: value})
        for value in (True, -1, 1, "0", None):
            variants.append({**original, "usage": {**original["usage"], "input_tokens": value}})
        variants.extend(({**original, "usage": {}}, {**original, "usage": None}))
        for value in variants:
            with self.subTest(value=value):
                failure = AntigravityAdapter._authentication_failure(canonical_provider_json(value), 1)
                self.assertFalse(failure is not None and failure.replay_safe)
        for code in (0, 2, -9):
            self.assertFalse(AntigravityAdapter._authentication_failure(incident_bytes(), code).replay_safe)

    async def test_native_401_is_assisted_without_replay(self):
        for error in ({"status_code": 401, "message": "expired"}, "HTTP status: 401", "401 Unauthorized"):
            with self.subTest(error=error):
                agy = AntigravityAdapter._authentication_failure(incident_bytes(error=error, num_turns=2), 1)
                self.assertEqual(agy.provider, "antigravity")
                self.assertFalse(agy.replay_safe)
        for event in ({"type": "error", "status": 401},
                      {"type": "turn.failed", "error": {"message": "HTTP 401"}}):
            codex = CodexAdapter._authentication_failure(canonical_provider_json(event))
            self.assertEqual(codex.provider, "codex")
            self.assertFalse(codex.replay_safe)

    async def test_generated_text_warnings_and_forbidden_errors_do_not_trigger_auth(self):
        for event in ({"type": "item.completed", "item": {"type": "agent_message", "text": "HTTP 401"}},
                      {"type": "warning", "message": "HTTP 401"},
                      {"type": "error", "status": 403, "message": "Forbidden"},
                      {"type": "error", "message": "authentication failed or timed out"}):
            self.assertIsNone(CodexAdapter._authentication_failure(canonical_provider_json(event)))
        for changes in ({"status": "SUCCESS"}, {"error": "HTTP 403 Forbidden"},
                        {"error": "unrelated failure", "response": "HTTP 401"},
                        {"error": "unrelated failure"}):
            self.assertIsNone(AntigravityAdapter._authentication_failure(incident_bytes(**changes), 1))

    def codex(self):
        native_state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        native_state.chmod(0o700)
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(native_state)}))
        workspace = pristine_initialized_workspace(self)
        adapter = CodexAdapter(executable=str(Path(sys.executable).resolve(strict=True)), timeout_seconds=2,
                               configuration=ConfigManager(workspace).load_configuration_baseline().configuration, explicit_model=None, control_root=workspace.root)
        binding = adapter.bind(PromptAssembler(workspace).build_definition(
            session_id="auth", agent_id=PLOT_ARCHITECT))
        self.addCleanup(adapter.release, binding)
        return adapter, binding, replace(ProviderInvocation(session_id="auth", schema={"type": "object"},
            payload={"synthetic": "unchanged"}, thread_id=None), execution_workspace=self.enterContext(live_provider_execution_workspace(workspace.root, "auth")))

    async def test_codex_completed_turn_with_historical_401_remains_success(self):
        adapter, binding, invocation = self.codex()
        stdout = b'{"type":"error","message":"HTTP 401"}\n{"type":"thread.started","thread_id":"auth-thread"}\n{"type":"turn.completed","usage":{"input_tokens":3,"output_tokens":1}}\n'
        async def completed(request, **kwargs):
            Path(request.command[request.command.index("--output-last-message") + 1]).write_text('{"answer":"retained"}')
            return ProcessResult(stdout=stdout, stderr=b"native warning", returncode=0)
        with mock.patch("story_writing_agents.codex_adapter.run_process", new=completed):
            result = await adapter.invoke(binding, invocation)
        self.assertEqual(result.response_text, '{"answer":"retained"}')
        self.assertEqual(result.thread_id, "auth-thread")
        self.assertIsNone(CodexAdapter._authentication_failure(stdout))

    async def test_duplicate_nonfinite_and_invalid_native_fields_do_not_create_auth_authority(self):
        for raw in (b'{"type":"error","type":"error","status":401}',
                    b'{"type":"error","error":{"status":401,"status":401}}',
                    b'{"type":"error","status":401,"extra":NaN}',
                    b'{"type":"error","status":401,"extra":1e999}', b'\xff', b'[]', b'{'):
            self.assertIsNone(CodexAdapter._authentication_failure(raw))
        # Normal Codex parsing retains its prior last-field-wins behavior.
        self.assertEqual(CodexAdapter.parse_events(b'{"type":"old","type":"new"}')[0]["type"], "new")
        raw = incident_bytes().replace(b'"status":"ERROR"', b'"status":"ERROR","status":"ERROR"')
        self.assertIsNone(AntigravityAdapter._authentication_failure(raw, 1))

    async def test_codex_completed_failures_keep_diagnostics_and_accounting(self):
        adapter, binding, invocation = self.codex()
        history = OwnedNativeHistory(self)
        self.enterContext(mock.patch.dict(os.environ, {"CODEX_HOME": str(history.root)}))
        def native_payload(call_id):
            return {"response_contract": {"schema_selection": {"issued_contract": {"call_id": call_id}}}}
        initial = replace(invocation, context_call_id="native-failure-initial", payload=native_payload("native-failure-initial"))
        history.complete(initial)
        previous = history.witnesses[-1]
        continued = replace(
            invocation, thread_id=history.thread_id, payload=native_payload("native-failure-continued"),
            context_call_id="native-failure-continued", context_witness=previous, context_anchor=previous,
        )
        completed = b'{"type":"item.completed","item":{"type":"agent_message","text":"stream refusal"}}'
        for stdout, code in ((b'{"type":"error","status":401}\n', 1), (b'\xff\n' + completed, 0), (b'{}', 7)):
            with self.subTest(code=code, stdout=stdout):
                result = ProcessResult(stdout=stdout, stderr=b"synthetic private diagnostic", returncode=code)
                active = continued if code == 7 else invocation
                native_error = "Current native completion failed." if code == 7 else None

                async def run_process(request, **_kwargs):
                    if code:
                        output = request.command[request.command.index("--output-last-message") + 1]
                        Path(output).write_text("file refusal", encoding="utf-8")
                    if native_error is not None:
                        history.complete(active, failure_message=native_error)
                    return result

                with mock.patch("story_writing_agents.codex_adapter.run_process", side_effect=run_process):
                    with self.assertRaises(ProviderInvocationError) as caught:
                        await adapter.invoke(binding, active)
                response_text = {0: "stream refusal", 7: "file refusal"}.get(code)
                self.assertEqual(caught.exception.response_diagnostic, ProviderResponseDiagnostic(
                    stdout, result.stderr, code, response_text=response_text, native_error_message=native_error,
                ))
                self.assertEqual(provider_failure_accounting(caught.exception).actual_transport_utf8_bytes, len(active.payload_json))
                self.assertNotIn("private", str(caught.exception))

    async def test_typed_auth_error_validator_is_single_use_and_fail_closed(self):
        for validator in (None, lambda: 1, lambda: False, lambda: (_ for _ in ()).throw(OSError())):
            self.assertFalse(auth_failure(validator=validator).validate_replay())
        failure = auth_failure()
        self.assertTrue(failure.validate_replay())
        with self.assertRaises(ValueError):
            failure.attach_replay_validator(lambda: True)
        failure.abort_replay()
        self.assertTrue(failure.replay_aborted)
        self.assertFalse(failure.validate_replay())
        with self.assertRaises(ValueError):
            failure.attach_replay_validator(lambda: True)


class AuthContextProvider(fixture_execution_fixture.ScriptedProvider):
    """Explicitly model provider-owned proof, accounting, admission, and veto."""
    def __init__(self, responses, **kwargs):
        super().__init__(responses, provider_id="antigravity", **kwargs)
        self.prelude_calls = []

    async def invoke_context(self, request):
        async with provider_activity(self.provider_id) as generation:
            validate_provider_replay()
            try:
                return await super().invoke_context(request)
            except ProviderAuthenticationRequiredError as failure:
                failure.auth_generation = generation
                ctx_provider.record_context_provider_failure(failure, ctx_provider.ContextProviderFailureFacts(
                    self._accounting(request), taint_existing_thread=not failure.replay_safe,
                    submission_uncertain=not failure.replay_safe))
                raise

    async def prepare_references(self, request):
        async with provider_activity(self.provider_id) as generation:
            validate_provider_replay()
            self.prelude_calls.append(request)
            return await super().prepare_references(request)


class ContextRecoveryTests(fixture_execution_fixture.ContextExecutionTestCase):
    async def _bound_replay(self, responses, *, seed, before_script_response, action_policy=None):
        from story_writing_agents.agent_context.invocation.context_execution import AgentContextService
        case = runtime_setup.task_fixture(self)
        if action_policy is not None:
            case.runtime.agent_context_service = AgentContextService(
                case.workspace, action_policy=action_policy)
        conversation_id = runtime_setup.LeadOrchestrationTestCase.conversation(case, "Bound authority replay")
        if seed is not None:
            case.backend.enqueue(preparation_data.visible_outcome("answer", seed),
                                 control_plan=selection_plan("answer.workflow"))
            await case.runtime.lead_turn(case.session_id, conversation_id, seed)
        start = len(case.backend.calls)
        remaining, captured, failed = list(responses), [], []
        async def guarded(request, provider):
            async with provider_activity(provider.backend.vendor) as generation:
                validate_provider_replay()
                response = remaining.pop(0)
                if isinstance(response, ProviderAuthenticationRequiredError):
                    response.auth_generation = generation
                    accounting = provider._account(request.schema, request.payload,
                        call_kind=request.call_kind, component_paths=request.component_paths,
                        mandatory_reference_paths=request.mandatory_reference_paths)
                    ctx_provider.record_context_provider_failure(response, ctx_provider.ContextProviderFailureFacts(
                        accounting, taint_existing_thread=False, submission_uncertain=False))
                    failed.append(request.call_id)
                    return response
                return response(request, provider)
        invoke = AgentContextService.invoke
        async def capture(service, *args, **kwargs):
            result = await invoke(service, *args, **kwargs)
            captured.append(result)
            return result
        case.backend.enqueue(*(guarded for _ in responses),
                             control_plan=selection_plan("answer.workflow",
                                                         before_script_response=before_script_response))
        with mock.patch.object(AgentContextService, "invoke", capture):
            outcome, keys = await drive_recovery(case.runtime.lead_turn(
                case.session_id, conversation_id, "Explain bounded workflow."), progress_timeout=None,
                progress_state=lambda: {
                    "script_cursor": (case.backend._all_scripts[-1].script_responses_consumed
                                      if case.backend._all_scripts else None),
                    "pending_controls": (len(case.backend._all_scripts[-1].controls)
                                         if case.backend._all_scripts else None),
                    "remaining_responses": len(remaining),
                    "phases": tuple(phase.value if isinstance(phase, LeadGroupPhase) else None
                                    for phase in (getattr(getattr(call, "contract", None), "schema_group_phase", None)
                                                  for call in case.backend.calls[start:]))})
        self.assertEqual(keys, [("antigravity", 0)])
        self.assertEqual(len(captured), 1)
        self.assertEqual(remaining, [])
        self.assertIsNone(outcome.state)
        self.assertIs(outcome.kind, LeadOutcomeKind.ANSWER)
        self.assertIs(outcome.next_action, CollaborationNextAction.CONTINUE_WITH_LEAD)
        self.assertEqual(outcome.message, json.loads(captured[0].answer)['message'])
        return case.backend.calls[start:], captured[0], failed

    def _require_bound_replay(self, calls, result, failed, *, count, failure_index):
        from story_writing_agents.agent_context.invocation.provider import BoundContextProviderCallRequest
        self.assertEqual(len(calls), count)
        self.assertTrue(all(type(call) is BoundContextProviderCallRequest for call in calls))
        self.assertEqual([call.call_id for call in result.provider_calls], [call.call_id for call in calls])
        self.assertEqual([call.accounting.state for call in result.provider_calls],
                         [ProviderCallState.SUBMITTED] * count)
        first, replay = calls[failure_index:failure_index + 2]
        self.assertEqual(failed, [first.call_id])
        self.assertNotEqual(first.call_id, replay.call_id)
        self.assertNotEqual(first.contract.offers.offer_digest, replay.contract.offers.offer_digest)
        self.assertEqual(first.contract.eligibility_offers, replay.contract.eligibility_offers)
        self.assertIs(first.contract.factory, replay.contract.factory)
        self.assertEqual(
            tuple(m.owner.declare_rules().canonical_bytes
                  for m in first.contract.semantic_index.contracts),
            tuple(m.owner.declare_rules().canonical_bytes
                  for m in replay.contract.semantic_index.contracts))
        self.assertNotEqual(first.contract.semantic_index.expected_schema_ids,
                            replay.contract.semantic_index.expected_schema_ids)
        for call in (first, replay):
            call.contract.require_submission(call.payload, call.schema)
            call.contract.require_current_offer(call.contract.offers)
        with self.assertRaises(ValueError):
            replay.contract.require_current_offer(first.contract.offers)

    async def test_safe_replay_preserves_wire_and_counts_distinct_physical_calls(self):
        provider = AuthContextProvider((auth_failure(), fixture_execution_fixture.make_answer))
        result, keys = await drive_recovery(self.invoke(provider))
        self.assertEqual(keys, [('antigravity', 0)])
        self.assertEqual(len(result.provider_calls), 2)
        first, replay = provider.calls
        self.assertNotEqual(first.call_id, replay.call_id)
        self.assertEqual(replace(first, call_id=replay.call_id), replay)
        self.assertEqual(provider.application_bytes[0], provider.application_bytes[1])
        self.assertEqual(len({call.call_id for call in result.provider_calls}), 2)
        calls, bound_result, failed = await self._bound_replay(
            (auth_failure(), preparation_data.visible_outcome("answer")), seed=None, before_script_response=1)
        self._require_bound_replay(calls, bound_result, failed, count=3, failure_index=0)
        self.assertEqual(calls[0].contract.eligibility_offers.completed_read_facts, ())
        self.assertEqual(calls[0].contract.eligibility_offers.delivery_read_facts, ())

        from story_writing_agents.lead_schema_groups import LeadGroupPhase
        from story_writing_agents.agent_context.invocation.provider import context_provider_failure_facts
        for cap, succeeds in ((4, True), (3, False)):
            label = f"group-auth-select-{cap}"
            plain_request = self.request(
                operation_id=label, result_correlation_id=label + "-result",
                invocation_kind=owner_call_offers.ContextInvocationKind.LEAD, result_contract=fixture_execution_fixture.LEAD_CALL_FACTORY,
                agent_id=LEAD_ORCHESTRATOR, physical_call_limit=cap)
            grouped_request = fixture_execution_fixture.make_group_request(plain_request)
            pending = () if succeeds else (fixture_execution_fixture.make_group_control("answer.workflow"),)
            controls = ((0, LeadGroupPhase.SELECT, auth_failure()),)
            if succeeds:
                controls += ((0, LeadGroupPhase.SELECT, fixture_execution_fixture.make_group_control("answer.workflow")),)
            grouped_provider = AuthContextProvider((*pending, fixture_execution_fixture.make_group_answer), control_plan=controls)
            if succeeds:
                auth_observations = []
                grouped, keys = await drive_recovery(self.invoke(grouped_provider, grouped_request, group_observation_sink=auth_observations.append))

                from story_writing_agents.agent_context.group_observation import LeadGroupTrace
                from story_writing_agents.agent_context.group_reporting import group_trace_report
                auth_trace = LeadGroupTrace("auth-replay-observation", tuple(auth_observations), "accepted")
                auth_report = group_trace_report(auth_trace,
                    tuple((item.call_id, item.accounting) for item in grouped.provider_calls))
                self.assertEqual(auth_report["submitted_calls"], len(grouped_provider.calls))
                self.assertEqual({item["call_id"] for item in auth_report["physical_calls"]},
                                 {item.call_id for item in grouped_provider.calls})
                self.assertEqual(auth_report["observed_replay_calls"], 1)
                self.assertEqual(auth_report["prepared_only_replays"], 0)
                self.assertEqual(auth_report["rates"]["replay_calls_per_submitted_call"],
                                 {"numerator": 1, "denominator": len(grouped_provider.calls),
                                  "fraction": 1 / len(grouped_provider.calls)})
                self.assertTrue(auth_report["result_accepted"])
                self.assertIsNone(auth_report["task_completion"])
                self.assertIsNone(auth_report["objective_completion"])
                self.assertEqual(len(keys), 1)
                self.assertIs(grouped.group_state.workflow.phase, LeadGroupPhase.DONE)
                self.assertEqual(len(grouped.group_state.workflow.history), 1)
                self.assertEqual(len(grouped.provider_calls), 3)
                first, replay, _answer_call = grouped_provider.calls
                self.assertEqual(replay.contract.phase, "replay")
                self.assertEqual(replay.contract.logical_origin_call_id, first.call_id)
                self.assertEqual(replay.contract.eligibility_offers, first.contract.eligibility_offers)
                self.assertNotEqual(replay.contract.offers.offer_digest, first.contract.offers.offer_digest)
                self.assertEqual(tuple(member.owner.declare_rules().canonical_bytes for member in replay.contract.semantic_index.contracts),
                                 tuple(member.owner.declare_rules().canonical_bytes for member in first.contract.semantic_index.contracts))
                self.assertEqual(tuple(dict(call.contract.offers.action_limits)["nonterminal_actions"]
                                       for call in grouped_provider.calls), (2, 1, 1))
                self.assertEqual(dict(replay.contract.eligibility_offers.action_limits)["nonterminal_actions"], 2)
                self.assertEqual(len({call.call_id for call in grouped.provider_calls}), 3)
            else:
                with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                    stopped_observations = []
                    await drive_recovery(self.invoke(grouped_provider, grouped_request, group_observation_sink=stopped_observations.append))

                self.assertTrue(stopped_observations)
                self.assertEqual(stopped_observations[-1].kind.value, "terminal")
                self.assertNotEqual(stopped_observations[-1].terminal_code, "accepted")
                facts = context_provider_failure_facts(caught.exception)
                self.assertIs(facts.group_state.workflow.phase, LeadGroupPhase.STOP)
                self.assertEqual(facts.group_state.workflow.stop_reason, "authentication_replay_budget_exhausted")
                self.assertEqual(facts.group_state.workflow.history, ())
                self.assertEqual(len(grouped_provider.calls), 1)
                self.assertEqual(len(grouped_provider.responses), 2)
            offered = {member.rule_graph.literal_at(("action_type",))
                       for member in grouped_provider.calls[0].contract.action_index.contracts}
            self.assertIn("search_context", offered)
            phases = (LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE) if succeeds else (LeadGroupPhase.SELECT,)
            for call, phase in zip(grouped_provider.calls, phases, strict=True):
                assert_phase_guide(self, call, phase)
        no_context_service = owner_context_execution.AgentContextService(
            self.workspace, action_policy=replace(CONTEXT_ACTION_POLICY, max_search_actions=1))
        def zero_hit_search(call, provider):
            packet = json.loads(fixture_execution_fixture.make_search(call, provider))
            packet["agent_action"]["queries"][0]["search_text"] = "GROUP_AUTH_ZERO_HIT_895"
            return json.dumps(packet)
        def select_after_empty_search(call, provider):
            self.assertEqual(provider.callback_payload(call)["context_observation"]["search_results"], [])
            self.assertEqual(call.contract.offers.issued_handle_aliases, ())
            return fixture_execution_fixture.make_group_control("answer.workflow")(call, provider)
        for cap, succeeds, expected_limits in ((4, True, (2, 1, 1, 0)), (3, False, (1, 0, 0))):
            label = f"group-auth-generate-{cap}"
            grouped_request = fixture_execution_fixture.make_group_request(self.request(
                operation_id=label, result_correlation_id=label + "-result",
                invocation_kind=owner_call_offers.ContextInvocationKind.LEAD, result_contract=fixture_execution_fixture.LEAD_CALL_FACTORY,
                agent_id=LEAD_ORCHESTRATOR, physical_call_limit=cap))
            grouped_provider = AuthContextProvider((zero_hit_search, auth_failure(), fixture_execution_fixture.make_group_answer),
                control_plan=(*selection_plan("answer.workflow", before_script_response=1)[:-1],
                    (1, LeadGroupPhase.SELECT, select_after_empty_search)))
            if succeeds:
                auth_observations = []
                grouped, keys = await drive_recovery(self.invoke(
                    grouped_provider, grouped_request, service=no_context_service, group_observation_sink=auth_observations.append))

                from story_writing_agents.agent_context.group_observation import LeadGroupTrace
                from story_writing_agents.agent_context.group_reporting import group_trace_report
                auth_trace = LeadGroupTrace("auth-replay-observation", tuple(auth_observations), "accepted")
                auth_report = group_trace_report(auth_trace,
                    tuple((item.call_id, item.accounting) for item in grouped.provider_calls))
                self.assertEqual(auth_report["submitted_calls"], len(grouped_provider.calls))
                self.assertEqual({item["call_id"] for item in auth_report["physical_calls"]},
                                 {item.call_id for item in grouped_provider.calls})
                self.assertEqual(auth_report["observed_replay_calls"], 1)
                self.assertEqual(auth_report["prepared_only_replays"], 0)
                self.assertEqual(auth_report["rates"]["replay_calls_per_submitted_call"],
                                 {"numerator": 1, "denominator": len(grouped_provider.calls),
                                  "fraction": 1 / len(grouped_provider.calls)})
                self.assertTrue(auth_report["result_accepted"])
                self.assertIsNone(auth_report["task_completion"])
                self.assertIsNone(auth_report["objective_completion"])
                self.assertEqual(len(keys), 1)
                self.assertIs(grouped.group_state.workflow.phase, LeadGroupPhase.DONE)
                self.assertEqual(len(grouped.group_state.workflow.history), 1)
                self.assertEqual(len(grouped.provider_calls), 4)
                self.assertEqual(len({call.call_id for call in grouped.provider_calls}), 4)
                first, replay = grouped_provider.calls[2:]
                self.assertEqual(replay.contract.phase, "replay")
                self.assertEqual(replay.contract.logical_origin_call_id, first.call_id)
                self.assertEqual(replay.contract.eligibility_offers, first.contract.eligibility_offers)
                self.assertNotEqual(replay.contract.offers.offer_digest, first.contract.offers.offer_digest)
                self.assertEqual(tuple(member.owner.declare_rules().canonical_bytes for member in replay.contract.semantic_index.contracts),
                                 tuple(member.owner.declare_rules().canonical_bytes for member in first.contract.semantic_index.contracts))
                self.assertEqual(dict(replay.contract.eligibility_offers.action_limits)["nonterminal_actions"], 1)
                self.assertEqual(dict(replay.contract.offers.action_limits)["nonterminal_actions"], 0)
                self.assertEqual(tuple(call.contract.schema_group_phase for call in grouped_provider.calls),
                                 (LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE, LeadGroupPhase.GENERATE))
            else:
                with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                    stopped_observations = []
                    await drive_recovery(self.invoke(grouped_provider, grouped_request, service=no_context_service, group_observation_sink=stopped_observations.append))

                self.assertTrue(stopped_observations)
                self.assertEqual(stopped_observations[-1].kind.value, "terminal")
                self.assertNotEqual(stopped_observations[-1].terminal_code, "accepted")
                facts = context_provider_failure_facts(caught.exception)
                self.assertIs(facts.group_state.workflow.phase, LeadGroupPhase.STOP)
                self.assertEqual(facts.group_state.workflow.stop_reason, "authentication_replay_budget_exhausted")
                self.assertEqual(len(facts.group_state.workflow.history), 1)
                self.assertEqual(len(facts.submitted_accountings), 3)
                self.assertEqual(len(grouped_provider.calls), 3)
                self.assertEqual(len(grouped_provider.responses), 1)
            original_generate = grouped_provider.calls[2].contract
            self.assertEqual(original_generate.eligibility_offers.issued_handle_aliases, ())
            self.assertEqual({member.rule_graph.literal_at(("action_type",))
                              for member in original_generate.action_index.contracts}, {"submit_result"})
            self.assertEqual(tuple(dict(call.contract.offers.action_limits)["nonterminal_actions"]
                                   for call in grouped_provider.calls), expected_limits)
            phases = (LeadGroupPhase.SELECT, LeadGroupPhase.SELECT, LeadGroupPhase.GENERATE)
            if succeeds:
                phases += (LeadGroupPhase.GENERATE,)
            for call, phase in zip(grouped_provider.calls, phases, strict=True):
                assert_phase_guide(self, call, phase)

    def reference_request(self, limit=5):
        reference_operation_id = f"reference-operation-{limit}"
        proof = self.reference(operation_id=reference_operation_id)
        return self.request(reference_operation_id=reference_operation_id,
            mandatory_references=(proof,), physical_call_limit=limit)

    async def test_local_reference_load_does_not_consume_provider_capacity(self):
        request = self.reference_request()
        provider = AuthContextProvider((fixture_execution_fixture.make_answer,), reference_operation_id=request.reference_operation_id)
        result = await self.invoke(provider, request)
        self.assertEqual(len(result.provider_calls), 1)
        self.assertEqual(len(provider.prelude_calls), 1)
        self.assertEqual(provider.completed_references, 1)
        constrained = self.reference_request(limit=1)
        constrained = replace(constrained, operation_id="limited", result_correlation_id="limited")
        provider = AuthContextProvider((fixture_execution_fixture.make_answer,), reference_operation_id=constrained.reference_operation_id)
        constrained_result = await self.invoke(provider, constrained)
        self.assertEqual(len(provider.prelude_calls), 1)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(len(constrained_result.provider_calls), 1)

    async def test_later_action_recovery_preserves_prior_evidence_and_per_call_cap(self):
        provider = AuthContextProvider((auth_failure(), fixture_execution_fixture.make_search, auth_failure(), fixture_execution_fixture.make_answer))
        result, keys = await drive_recovery(self.invoke(provider))
        self.assertEqual(keys, [("antigravity", 0), ("antigravity", 1)])
        self.assertEqual(len(result.provider_calls), 4)
        self.assertEqual(provider.calls[2].payload, provider.calls[3].payload)
        self.assertEqual(provider.calls[2].expected_thread_id, provider.calls[3].expected_thread_id)
        search = lambda call, provider: preparation_data.search_history(call, provider, "Bound history evidence")
        with mock.patch.object(
            orchestrator_module, "_FRESH_LEAD_BUDGET_POLICY", CollaborationBudgetPolicy.LEGACY
        ):
            calls, bound_result, failed = await self._bound_replay(
                (search, preparation_data.read_history_hit, auth_failure(), preparation_data.answer_from_history),
                seed="Bound history evidence", before_script_response=2,
                action_policy=replace(CONTEXT_ACTION_POLICY,
                                      max_search_actions=1, max_read_actions=1))
        self._require_bound_replay(calls, bound_result, failed, count=5, failure_index=3)
        self.assertEqual([call.contract.offers.action_index for call in calls], [1, 2, 3, 4, 4])
        limits = dict(calls[2].contract.offers.action_limits)
        self.assertEqual((limits["search_actions"], limits["read_actions"]), (0, 0))
        self.assertEqual(calls[3].contract.eligibility_offers.allowed_actions, ("answer",))
        self.assertEqual(tuple(call.contract.offers.remaining_provider_calls for call in calls),
                         (5, 4, 3, 2, 1))
        self.assertEqual(calls[3].contract.eligibility_offers.completed_read_facts,
                         calls[4].contract.eligibility_offers.completed_read_facts)
        self.assertEqual(calls[3].contract.eligibility_offers.delivery_read_facts,
                         calls[4].contract.eligibility_offers.delivery_read_facts)
        self.assertEqual(len(bound_result.authorization.used_evidence), 1)
        self.assertEqual(bound_result.authorization.used_evidence[0].source_kind.value, "conversation")

    async def test_unsafe_unconfirmed_and_repeated_auth_failure_never_replay(self):
        for index, (safe, approved, twice) in enumerate(((False, True, False), (True, False, False), (True, True, True))):
            failures = [auth_failure(safe=safe)] + ([auth_failure()] if twice else [])
            provider = AuthContextProvider(tuple(failures) + (fixture_execution_fixture.make_answer,))
            request = self.request(operation_id=f"unsafe-{index}", result_correlation_id=f"unsafe-{index}")
            callbacks = []
            with self.assertRaises(ProviderAuthenticationRequiredError):
                await drive_recovery(self.invoke(provider, request), lambda key: callbacks.append(key) or approved)
            self.assertEqual(len(provider.calls), 2 if twice else 1)
            self.assertEqual(len(callbacks), 1)

    async def test_replay_requires_explicit_exact_true_validator(self):
        for index, validator in enumerate((None, lambda: False, lambda: 1, lambda: (_ for _ in ()).throw(OSError()))):
            provider = AuthContextProvider((auth_failure(validator=validator), fixture_execution_fixture.make_answer))
            with self.assertRaises(ProviderAuthenticationRequiredError):
                await drive_recovery(self.invoke(provider, self.request(operation_id=f"veto-{index}", result_correlation_id=f"veto-{index}")))
            self.assertEqual(len(provider.calls), 1)

    async def test_source_drift_vetoes_replay_before_submission(self):
        provider = AuthContextProvider((auth_failure(), fixture_execution_fixture.make_answer))
        def drift(_key):
            self.workspace.path("core_documents/global_outline.md").write_text("Changed synthetic outline.\n")
            return True
        with self.assertRaises(ProviderAuthenticationRequiredError):
            await drive_recovery(self.invoke(provider), drift)
        self.assertEqual(len(provider.calls), 1)

        grouped_request = fixture_execution_fixture.make_group_request(self.request(
            operation_id="group-auth-source", result_correlation_id="group-auth-source-result",
            invocation_kind=owner_call_offers.ContextInvocationKind.LEAD, result_contract=fixture_execution_fixture.LEAD_CALL_FACTORY,
            agent_id=LEAD_ORCHESTRATOR, physical_call_limit=4))
        grouped_provider = AuthContextProvider((fixture_execution_fixture.make_group_control("answer.workflow"), fixture_execution_fixture.make_group_answer),
            control_plan=((0, LeadGroupPhase.SELECT, auth_failure()),))
        def change_group_source(_key):
            self.workspace.path("core_documents/global_outline.md").write_text("Changed typed group source.")
            return True
        with self.assertRaises(ProviderAuthenticationRequiredError):
            drift_observations = []
            await drive_recovery(self.invoke(grouped_provider, grouped_request, group_observation_sink=drift_observations.append), change_group_source)

        self.assertTrue(drift_observations)
        self.assertNotEqual(drift_observations[-1].terminal_code, "accepted")
        self.assertFalse(any(item.kind.value == "control_accepted" for item in drift_observations))
        self.assertEqual(len(grouped_provider.calls), 1)
        self.assertEqual(len(grouped_provider.responses), 2)

    async def backend_fixture(self):
        workspace = pristine_initialized_workspace(self)
        backend = AgentBackend(workspace, backend_overrides={PLOT_ARCHITECT: "antigravity"})
        self.addCleanup(backend.close)
        backend.create_session_with_access("replay")
        provision_session_resources(workspace.root, "replay")
        definition = PromptAssembler(workspace, backend_overrides={PLOT_ARCHITECT: "antigravity"}).build_definition(
            session_id="replay", agent_id=PLOT_ARCHITECT)
        bound = await backend.bind(definition)
        provider = bound._context_provider()
        scope = ContextScope("auth-workspace", "replay", ContextSubjectKind.CONVERSATION, "conversation", PLOT_ARCHITECT)
        request = ctx_provider.ContextProviderCallRequest(scope, "sha256:" + "1" * 64, "call-original",
            ProviderCallKind.COLLABORATION_INITIAL, {"type": "object"}, {"synthetic": "held bytes"})
        calls = []
        async def rejected(_binding, invocation):
            calls.append(invocation)
            failure = ProviderInvocationError("synthetic auth", taint_existing_thread=False,
                authentication_failure=auth_failure(validator=None))
            record_provider_failure_accounting(failure, state=ProviderCallState.SUBMITTED,
                actual_transport_utf8_bytes=len(invocation.payload_json))
            failure.record_response_diagnostic(ProviderResponseDiagnostic(incident_bytes(), b"", 1))
            raise failure
        return workspace, backend, bound, provider, request, calls, rejected

    async def test_backend_route_session_thread_and_workspace_drift_veto_replay(self):
        for dimension in ("config", "session", "thread", "workspace"):
            with self.subTest(dimension=dimension):
                workspace, backend, bound, provider, request, calls, rejected = await self.backend_fixture()
                async with provider.invocation(request.scope, request.policy_fingerprint):
                    with mock.patch.object(backend._antigravity_adapter, "invoke", new=rejected):
                        with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                            await provider.invoke_context(request)
                    failure = caught.exception
                    self.assertTrue(failure.validate_replay())
                    if dimension == "config":
                        path = workspace.path("config/system_defaults.json")
                        value = json.loads(path.read_text()); value["codex_model"] = "synthetic-drift"
                        path.write_text(json.dumps(value))
                        self.assertFalse(failure.validate_replay())
                    elif dimension == "session":
                        with mock.patch.object(backend, "_assert_provider_work_ready", side_effect=RuntimeError()):
                            self.assertFalse(failure.validate_replay())
                    elif dimension == "thread":
                        with mock.patch.object(
                            provider_context_thread_store, "load_context_thread", return_value="other-thread"
                        ):
                            self.assertFalse(failure.validate_replay())
                    else:
                        moved = workspace.root.with_name(workspace.root.name + "-moved")
                        workspace.root.rename(moved)
                        try:
                            workspace.root.mkdir()
                            self.assertFalse(failure.validate_replay())
                        finally:
                            workspace.root.rmdir(); moved.rename(workspace.root)
                    failure.clear_replay_validator()
                self.assertEqual(len(calls), 1)
                backend.close()

    async def test_admission_race_abort_keeps_original_accounting_and_exchanges(self):
        workspace, backend, bound, provider, request, calls, rejected = await self.backend_fixture()
        async with provider.invocation(request.scope, request.policy_fingerprint):
            with mock.patch.object(backend._antigravity_adapter, "invoke", new=rejected):
                with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                    await provider.invoke_context(request)
                failure = caught.exception
                before = {p: p.read_bytes() for p in workspace.path("debug_logs/agent_exchanges").rglob("*.jsonl")}
                facts = ctx_provider.context_provider_failure_facts(failure)
                source_is_valid = True
                @asynccontextmanager
                async def delayed_admission(_provider):
                    nonlocal source_is_valid
                    source_is_valid = False
                    yield 1
                with authentication_replay(failure, lambda: source_is_valid), mock.patch(
                    "story_writing_agents.backend.provider_activity", new=delayed_admission):
                    with self.assertRaises(ProviderAuthenticationRequiredError) as aborted:
                        await provider.invoke_context(replace(request, call_id="call-replay"))
                self.assertIs(aborted.exception, failure)
                self.assertTrue(failure.replay_aborted)
                self.assertIs(ctx_provider.context_provider_failure_facts(failure), facts)
                self.assertEqual(len(calls), 1)
                self.assertEqual({p: p.read_bytes() for p in before}, before)
                self.assertEqual(len(list(workspace.path("debug_logs/agent_exchanges").rglob("*.jsonl"))), len(before))

    async def test_noninteractive_auth_errors_and_restart_never_replay(self):
        failure = auth_failure()
        provider = AuthContextProvider((failure, fixture_execution_fixture.make_answer))
        with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
            await self.invoke(provider)
        self.assertIs(caught.exception, failure)
        self.assertFalse(failure.validate_replay())
        self.assertEqual(len(provider.calls), 1)
        owner_context_execution.AgentContextService(self.workspace)
        self.assertEqual(len(provider.calls), 1)

    async def test_auth_cancel_cleans_validator_and_retains_prior_call_facts(self):
        failure = auth_failure()
        provider = AuthContextProvider((failure, fixture_execution_fixture.make_answer))
        def interrupted(_key): raise asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await drive_recovery(self.invoke(provider), interrupted)
        self.assertFalse(failure.validate_replay())
        self.assertEqual(len(provider.calls), 1)
        self.assertIs(ctx_provider.context_provider_failure_facts(failure).accounting.state, ProviderCallState.SUBMITTED)


class RecoveryCoordinationTests(runtime_setup.LeadOrchestrationTestCase):
    async def test_next_request_order_is_stable_across_provider_insertions(self):
        expected = (("antigravity", 1), ("antigravity", 2), ("codex", 0))
        insertion = (expected[2], expected[1], expected[0])
        for order in (insertion, tuple(reversed(insertion))):
            with self.subTest(insertion_order=order):
                recovery = ProviderAuthRecovery()
                tasks = []
                try:
                    for provider, generation in order:
                        for _ in range(2):
                            failure = auth_failure(provider)
                            failure.auth_generation = generation
                            tasks.append(asyncio.create_task(recovery.request(failure)))
                    await asyncio.sleep(0)
                    for key in expected:
                        await asyncio.wait_for(recovery.wait_ready(), 1)
                        self.assertEqual(recovery.next_request(), key)
                        recovery.resolve(key, key != ("antigravity", 2))
                    self.assertEqual(await asyncio.wait_for(asyncio.gather(*tasks), 1), [key != (
                        'antigravity', 2) for key in order for _ in range(2)])
                    with self.assertRaises(RuntimeError): recovery.next_request()
                finally:
                    recovery.close()
                    await asyncio.gather(*tasks, return_exceptions=True)

    async def test_same_generation_auth_coalesces_after_all_activity_drains(self):
        recovery = ProviderAuthRecovery()
        with recovery.scope():
            async with provider_activity("antigravity"):
                tasks = [asyncio.create_task(request_authentication(auth_failure())) for _ in range(3)]
                await asyncio.sleep(0)
                with self.assertRaises(RuntimeError):
                    recovery.next_request()
            await asyncio.wait_for(recovery.wait_ready(), 1)
            recovery.resolve(recovery.next_request(), True)
            self.assertEqual(await asyncio.gather(*tasks), [True] * 3)
            self.assertTrue(await request_authentication(auth_failure()))
        recovery.close()

    async def test_provider_generations_and_context_scopes_are_isolated(self):
        outer, inner = ProviderAuthRecovery(), ProviderAuthRecovery()
        with outer.scope():
            first = asyncio.create_task(request_authentication(auth_failure()))
            await outer.wait_ready(); outer.resolve(outer.next_request(), True)
            self.assertTrue(await first)
            async with provider_activity("antigravity") as generation:
                self.assertEqual(generation, 1)
            with inner.scope():
                async with provider_activity("antigravity") as generation:
                    self.assertEqual(generation, 0)
            async with provider_activity("codex") as generation: self.assertEqual(generation, 0)
        self.assertFalse(await request_authentication(auth_failure()))
        outer.close(); inner.close()

    async def test_pending_auth_blocks_new_activity_and_serializes_providers(self):
        recovery = ProviderAuthRecovery()
        entered = []
        async def later():
            async with provider_activity("codex"): entered.append(True)
        with recovery.scope():
            a = asyncio.create_task(request_authentication(auth_failure()))
            b = asyncio.create_task(request_authentication(auth_failure("codex", safe=False)))
            await asyncio.sleep(0)
            task = asyncio.create_task(later()); await asyncio.sleep(0)
            self.assertEqual(entered, [])
            recovery.resolve(recovery.next_request(), True)
            await asyncio.sleep(0); self.assertEqual(entered, [])
            recovery.resolve(recovery.next_request(), False)
            self.assertEqual(await asyncio.gather(a, b), [True, False])
            await task
            self.assertEqual(entered, [True])
        recovery.close()

    async def test_close_and_waiter_cancellation_release_all_owned_waiters(self):
        recovery = ProviderAuthRecovery()
        with recovery.scope():
            a = asyncio.create_task(request_authentication(auth_failure()))
            b = asyncio.create_task(request_authentication(auth_failure()))
            await recovery.wait_ready()
            a.cancel()
            await asyncio.gather(a, return_exceptions=True)
            recovery.close()
            self.assertFalse(await b)
            with self.assertRaises(asyncio.CancelledError):
                async with provider_activity("antigravity"): self.fail("closed activity admitted")

    async def test_specialist_auth_failure_preserves_completed_siblings_and_durable_outcome(self):
        from tests.recommendation_fixture import task_assessment
        from story_writing_agents.conversations import project_collaboration_history

        for safe in (True, False):
            with self.subTest(proved_preturn_rejection=safe):
                conversation = self.conversation("Known rejection" if safe else "Uncertain submission")
                proposed = await self.proposal(conversation,
                    assignments=_assignments(PLOT_ARCHITECT, CHARACTER_CUSTODIAN),
                domains=('plot_structure', 'character_world'), text=(
                'Please check the story direction.\nSupplied story facts: Mara wants safety and fears exposure. '
                'Review the story direction against those facts and the exact requested references. You may give '
                'bounded story-direction review judgments; preserve supplied facts and do not write files. Execution '
                'requires separate exact confirmation.'
            ), authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))))
                failure = auth_failure("codex", safe=safe)
                self.backend.enqueue_for(PLOT_ARCHITECT, provider_responses.SubmittedFailure(failure, submission_uncertain=not safe))
                self.backend.enqueue_for(CHARACTER_CUSTODIAN, preparation_data.lead_specialist_outcome())
                with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                    await self.runtime.decide_lead_step(preparation_data.lead_confirmation_decision(proposed, CollaborationConfirmationDecision.CONFIRM))
                self.assertIs(caught.exception, failure)
                events = self.history(conversation)
                self.assertEqual(sum(isinstance(e.payload, CollaborationSpecialistReplyPayload) for e in events), 1)
                self.assertEqual(sum(isinstance(e.payload, CollaborationExecutionResult) for e in events), int(safe))
                self.assertIs(project_collaboration_history(events).current_state,
                    CollaborationStepState.FAILED if safe else CollaborationStepState.OUTCOME_UNKNOWN)
                before = list(self.backend.calls)
                restarted = StoryRuntime(self.control_workspace, self.backend)
                self.assertEqual(self.backend.calls, before)
                with self.assertRaises(ValueError):
                    await restarted.decide_lead_step(preparation_data.lead_confirmation_decision(proposed, CollaborationConfirmationDecision.CONFIRM))
                self.assertEqual(self.backend.calls, before)
                self.assertEqual(self.history(conversation), events)

    async def test_partial_timeout_auth_is_assisted_without_replay_and_closes_lead(self):
        from story_writing_agents.conversations import project_collaboration_history

        self.backend = provider_responses.LeadBackend(persist_context_threads=True, test_case=self)
        self.runtime = StoryRuntime(self.workspace, self.backend)
        conversation = self.conversation("Authentication and timeout")
        with (mock.patch.object(provider_responses.LeadContextProvider, 'provider_id', 'antigravity')):
            self.backend.enqueue(preparation_data.visible_outcome("answer"),
                                 control_plan=selection_plan("answer.workflow"))
            await self.runtime.lead_turn(self.session_id, conversation, 'Seed the existing provider thread.')
            assert self.backend.context_threads is not None
            retained_thread = next(iter(self.backend.context_threads.values()))
            before_calls = len(self.backend.calls)

            failure = auth_failure("antigravity", safe=True)
            self.backend.enqueue(control_plan=((0, LeadGroupPhase.SELECT,
                provider_responses.SubmittedFailure(failure, timed_out=True, submission_uncertain=True)),))
            assisted = []
            with self.assertRaises(ProviderAuthenticationRequiredError) as caught:
                await drive_recovery(self.runtime.lead_turn(self.session_id, conversation,
                    'Retain this timed-out request.'), lambda key: assisted.append(key) or True,
                                     progress_timeout=120)

        self.assertIs(caught.exception, failure)
        self.assertEqual(assisted, [("antigravity", 0)])
        self.assertEqual(len(self.backend.calls), before_calls + 1)
        facts = ctx_provider.context_provider_failure_facts(failure)
        self.assertTrue(facts.timed_out)
        self.assertTrue(facts.submission_uncertain)
        self.assertTrue(facts.taint_existing_thread)
        self.assertFalse(failure.validate_replay())
        self.assertEqual(self.backend.tainted_thread_ids, [retained_thread])
        assert self.backend.context_threads is not None
        self.assertNotIn(retained_thread, self.backend.context_threads.values())

        events = self.history(conversation)
        closures = [event.payload for event in events if type(
            event.payload) is CollaborationLeadOutcomeFailurePayload]
        self.assertEqual(len(closures), 1)
        self.assertIs(closures[0].code, CollaborationLeadOutcomeFailureCode.PROVIDER_TIMED_OUT)
        projection = project_collaboration_history(events)
        self.assertIsNone(projection.current_state)
        self.assertIs(projection.next_safe_action, CollaborationNextAction.RETRY_LEAD_TURN)

    async def test_parallel_specialists_resume_without_duplicate_dispatch_or_synthesis(self):
        from tests.recommendation_fixture import task_assessment
        conversation = self.conversation()
        proposed = await self.proposal(conversation, assignments=_assignments(PLOT_ARCHITECT, CHARACTER_CUSTODIAN),
                domains=('plot_structure', 'character_world'), text=(
                'Please check the story direction.\nSupplied story facts: Mara wants safety and fears exposure. '
                'Review the story direction against those facts and the exact requested references. You may give '
                'bounded story-direction review judgments; preserve supplied facts and do not write files. Execution '
                'requires separate exact confirmation.'
            ), authoring_assessment=asdict(task_assessment(foundation_ids=('user_input',), actions=('bounded story-direction review judgments',))))
        original = provider_responses.LeadContextProvider.invoke_context
        failed = set()
        both_active = asyncio.Event()
        async def physical(provider, request):
            async with provider_activity(provider.provider_id) as generation:
                validate_provider_replay()
                if provider.agent_id in (PLOT_ARCHITECT, CHARACTER_CUSTODIAN) and provider.agent_id not in failed:
                    failed.add(provider.agent_id)
                    if len(failed) == 2: both_active.set()
                    await asyncio.wait_for(both_active.wait(), timeout=30)
                    failure = auth_failure("codex")
                    failure.auth_generation = generation
                    accounting = provider._account(request.schema, request.payload, call_kind=request.call_kind,
                        component_paths=request.component_paths, mandatory_reference_paths=request.mandatory_reference_paths)
                    ctx_provider.record_context_provider_failure(failure, ctx_provider.ContextProviderFailureFacts(accounting))
                    raise failure
                return await original(provider, request)
        self.backend.enqueue_for(PLOT_ARCHITECT, preparation_data.lead_specialist_outcome())
        self.backend.enqueue_for(CHARACTER_CUSTODIAN, preparation_data.lead_specialist_outcome())
        self.backend.enqueue_for(LEAD_ORCHESTRATOR, preparation_data.synthesis_outcome())
        with mock.patch.object(provider_responses.LeadContextProvider, "invoke_context", new=physical):
            result, keys = await drive_recovery(self.runtime.decide_lead_step(
                preparation_data.lead_confirmation_decision(proposed, CollaborationConfirmationDecision.CONFIRM)))
        self.assertEqual(keys, [("codex", 0)])
        self.assertIs(result.turn.state, CollaborationStepState.COMPLETED)
        events = self.history(conversation)
        self.assertEqual(sum(e.kind is CollaborationEventKind.ASSIGNMENT_DISPATCH for e in events), 2)
        self.assertEqual(sum(isinstance(e.payload, CollaborationSpecialistReplyPayload) for e in events), 2)
        self.assertEqual(sum(e.kind is CollaborationEventKind.LEAD_SYNTHESIS for e in events), 1)


class InteractiveRecoveryTests(unittest.TestCase):
    def native(self, *processes):
        directory = tempfile.TemporaryDirectory(prefix="auth631-native-")
        self.addCleanup(directory.cleanup)
        factory = ScriptedProcessFactory(*processes)
        return ProviderAuthService(Path(directory.name), _process_factory=factory), factory

    def test_recovery_native_login_bypasses_authenticated_baseline_without_forced_flags(self):
        for provider, argv in (("codex", ("codex", "login")), ("antigravity", ("agy",))):
            service, factory = self.native(ScriptedProcess(0), ScriptedProcess(0), ScriptedProcess(0))
            self.assertTrue(service.login(provider, recovery=True).authenticated)
            self.assertEqual(factory.calls[1][0], argv)
            self.assertEqual(set(factory.calls[1][1]), {"cwd", "shell"})

    def test_unchanged_success_keeps_login_alive_until_native_exit(self):
        timeout = subprocess.TimeoutExpired(("agy",), 1)
        login = ScriptedProcess(timeout, timeout, 0)
        service, factory = self.native(ScriptedProcess(0), login, ScriptedProcess(0), ScriptedProcess(0), ScriptedProcess(0))
        self.assertTrue(service.login("antigravity", recovery=True).authenticated)
        self.assertEqual(login.terminate_calls, 0)
        self.assertEqual(login.kill_calls, 0)
        self.assertEqual(len(login.wait_calls), 3)

    def test_fresh_transition_allows_bounded_cleanup_but_native_failure_vetoes(self):
        login = ScriptedProcess(subprocess.TimeoutExpired(("agy",), 1), 143)
        service, _ = self.native(ScriptedProcess(1), login, ScriptedProcess(0))
        self.assertTrue(service.login("antigravity", recovery=True).authenticated)
        self.assertEqual(login.terminate_calls, 1)
        service, _ = self.native(ScriptedProcess(0), ScriptedProcess(7), ScriptedProcess(0))
        self.assertFalse(service.login("antigravity", recovery=True).authenticated)

    def test_recovery_status_disagreement_and_invalid_collaborators_fail_closed(self):
        class RecoverableAuth(ScriptedAuthService):
            def login(self, provider, *, recovery=False):
                self.events.append(("recovery", recovery))
                return self.login_results.pop(0)
        for login_good, probe_good in ((False, True), (True, False), (True, True)):
            auth = RecoverableAuth()
            auth.login_results.append(ProviderLoginResult("antigravity", 0,
                status("antigravity", ProviderAuthState.AUTHENTICATED if login_good else ProviderAuthState.INDETERMINATE)))
            auth.probe_all_results.append(snapshot(ProviderAuthState.AUTHENTICATED,
                ProviderAuthState.AUTHENTICATED if probe_good else ProviderAuthState.UNAUTHENTICATED))
            harness = TerminalHarness()
            self.assertIs(harness.coordinator(auth).recover("antigravity"), login_good and probe_good)
            self.assertEqual(auth.events[0], ("recovery", True))
            self.assertFalse(harness.picker_states)
        auth = RecoverableAuth(); auth.login_results.append(object())
        with self.assertRaises(TypeError): TerminalHarness().coordinator(auth).recover("codex")

    def adapter(self, recover=None):
        runner = asyncio.Runner()
        self.addCleanup(runner.close)
        output = terminal_fixtures._Output()
        session = RuntimeSession.__new__(RuntimeSession)
        session.session_id = "session"
        adapter = InteractiveLeadAdapter(session, runner,
            terminal_fixtures._Progress(), terminal_fixtures._Picker(), terminal_fixtures._Prompt(),
            output, recover_authentication=recover, confirmation=mock.MagicMock())
        return adapter, runner, output

    def test_runner_handoff_runs_on_main_thread_with_no_running_loop(self):
        events = []
        main_thread = threading.get_ident()
        async def operation():
            task = asyncio.current_task()
            events.append("entered")
            self.assertTrue(await request_authentication(auth_failure()))
            self.assertIs(asyncio.current_task(), task)
            events.append("resumed")
            return "completed"
        def recover(provider):
            self.assertEqual(provider, "antigravity")
            self.assertEqual(threading.get_ident(), main_thread)
            with self.assertRaises(RuntimeError): asyncio.get_running_loop()
            events.append("native")
            return True
        adapter, runner, _ = self.adapter(recover)
        self.assertEqual(adapter._run_operation(operation()), "completed")
        self.assertEqual(events, ["entered", "native", "resumed"])
        self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())

    def test_interruption_and_recovery_failure_restore_same_runner_and_notice(self):
        for control in (KeyboardInterrupt, asyncio.CancelledError):
            finalized = []
            async def turn(_session, _conversation_id, _text, context_event_sink=None, *,
                action_progress_sink=None):
                try:
                    await request_authentication(auth_failure())
                finally:
                    finalized.append(True)
            def recover(_provider): raise control()
            adapter, runner, output = self.adapter(recover)
            with mock.patch.object(RuntimeSession, "lead_turn", new=turn):
                self.assertFalse(adapter.submit("conversation", "literal input"))
            self.assertEqual(finalized, [True])
            self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())
            self.assertIn("interrupted", repr(output.components))
            self.assertEqual(runner.run(asyncio.sleep(0, result="usable")), "usable")

    def test_no_recovery_callback_preserves_typed_error_and_fixed_notice(self):
        async def turn(_session, _conversation_id, _text, context_event_sink=None, *,
            action_progress_sink=None):
            raise auth_failure()
        adapter, runner, output = self.adapter()
        with mock.patch.object(RuntimeSession, "lead_turn", new=turn):
            self.assertFalse(adapter.submit("conversation", "literal input"))
        self.assertIn("authentication required", repr(output.components))
        self.assertEqual(asyncio.all_tasks(runner.get_loop()), set())
