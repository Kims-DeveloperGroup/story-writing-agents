"""Deterministic process verification for the interactive CLI over a POSIX PTY."""

from __future__ import annotations

import errno
import json
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from story_writing_agents.cli_context import (
    load_cli_context,
    load_default_conversation,
)
from story_writing_agents.conversation_storage import (
    WorkspaceConversationStorageMutationCoordinator,
    compose_filesystem_conversation_archive,
    serialize_conversation_archive,
)
from story_writing_agents.conversation_storage.filesystem import (
    FilesystemCollaborationEventStore,
)
from story_writing_agents.conversations import (
    CollaborationEventBatch,
    CollaborationEventKind,
    CollaborationLeadJudgmentPayload,
    CollaborationMessagePayload,
    CollaborationProviderCallPayload,
    CollaborationProviderCallState,
    ConversationMetadata,
    ConversationStatus,
)
from story_writing_agents.workspace import (
    FilesystemConversationCatalog,
)
from story_writing_agents.workspace.writing_workspace import initialize_writing_workspace

from tests.collaboration_contract_fixture import contract_batches
from tests.conversation_archive_fixture import representative_archive, workspace_snapshot
from tests.helpers import pristine_initialized_workspace, workspace_git_identity

try:
    import fcntl
    import pty
    import termios
except ImportError as _pty_import_error:
    fcntl = None  # type: ignore[assignment]
    pty = None  # type: ignore[assignment]
    termios = None  # type: ignore[assignment]
    _POSIX_PTY_SKIP_REASON = (
        f"POSIX PTY facilities are unavailable: {type(_pty_import_error).__name__}"
    )
else:
    _POSIX_PTY_SKIP_REASON = ""


_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_SOURCE_ROOT = _REPOSITORY_ROOT / "src"
_SESSION_DIRECTORY = "agent_states/orchestrator_state/provider_sessions"
_PROCESS_DEADLINE_SECONDS = 25.0
_WRITING_WAIT_GATE = """
import os, time
from pathlib import Path

def hold_writing_operation(name):
    path = os.environ.get("STORY_TEST_WRITING_WAIT_GATE")
    if path is None:
        return
    gate = Path(path)
    if not gate.exists() or gate.read_text() != name:
        return
    gate.with_suffix(".started").touch()
    deadline = time.monotonic() + (35 if name == "outline-review-guide" else 15)
    while gate.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("Timed out while the parent observed the waiting frame.")
        time.sleep(.02)
"""
_PROCESS_POLL_QUANTUM_SECONDS = 0.02
_TEARDOWN_DEADLINE_SECONDS = 3.0
_ANSI_SGR_BYTES = re.compile(rb"\x1b\[[0-9;]*m")
_VISIBLE_PROGRESS_FRAMES = (
    "[█▓▒░░░░░░░░░░░░░]",
    "[▓█▓▒░░░░░░░░░░░░]",
    "[▒▓█▓▒░░░░░░░░░░░]",
    "[░▒▓█▓▒░░░░░░░░░░]",
)


_FAKE_CODEX = r'''#!/usr/bin/env python3
"""Deterministic local Codex protocol stand-in used only by POSIX PTY tests."""

import fcntl
import json
import os
import signal
import sys
import time
from pathlib import Path


LOG_PATH = Path(os.environ["STORY_PTY_CODEX_LOG"])
CONTROL_PATH = Path(os.environ["STORY_PTY_CODEX_CONTROL"])
AUTH_LOG_PATH = Path(os.environ["STORY_PTY_AUTH_LOG"])
AUTH_STATE_PATH = Path(os.environ["STORY_PTY_AUTH_STATE"])


def delay_settings_option_read():
    """Delay only after the host test marks Settings option reads active."""

    marker = os.environ.get("STORY_PTY_OPTION_DELAY_MARKER")
    if marker and Path(marker).is_file():
        time.sleep(float(os.environ["STORY_PTY_OPTION_DELAY_SECONDS"]))


def append_record(value, *, path=LOG_PATH):
    """Append one locked, complete UTF-8 JSONL record."""

    payload = (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8")
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND,
        0o600,
    )
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        remaining = memoryview(payload)
        while remaining:
            written = os.write(descriptor, remaining)
            if written == 0:
                raise OSError("fake provider log write made no progress")
            remaining = remaining[written:]
    finally:
        os.close(descriptor)


def terminate(_signum, _frame):
    """Record backend-directed termination and exit without provider work."""

    append_record({"event": "terminated", "pid": os.getpid()})
    raise SystemExit(143)


def terminate_auth(_signum, _frame):
    """Record story reclaiming the terminal after native authentication."""

    append_record(
        {"provider": "codex", "operation": "terminated", "pid": os.getpid()},
        path=AUTH_LOG_PATH,
    )
    raise SystemExit(143)


signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.signal(signal.SIGTERM, terminate)

argv = sys.argv[1:]
catalog_log = os.environ.get("STORY_TEST_WRITING_CATALOG_LOG")
if argv == ["--version"]:
    if catalog_log:
        append_record("version", path=Path(catalog_log))
    print("codex-cli 0.172.0")
    raise SystemExit(0)
if argv == ["debug", "models", "--bundled"]:
    if catalog_log:
        append_record("codex", path=Path(catalog_log))
    delay_settings_option_read()
    sys.stdout.write(
        json.dumps(
            {
                "models": [
                    {
                        "slug": "gpt-pty",
                        "display_name": "GPT PTY",
                        "description": "Deterministic PTY catalog model",
                        "visibility": "list",
                        "supported_reasoning_levels": [
                            {"effort": "low", "description": "Quick"},
                            {
                                "effort": "future_2",
                                "description": "Future-safe",
                            },
                        ],
                        "default_reasoning_level": "future_2",
                    }
                ] + ([
                    {
                        "slug": f"gpt-fixture-{index:02d}",
                        "display_name": f"GPT Fixture {index:02d}",
                        "visibility": "list",
                        "supported_reasoning_levels": [],
                    }
                    for index in range(1, 13)
                ] if catalog_log else [])
            },
            ensure_ascii=False,
        )
    )
    sys.stdout.flush()
    raise SystemExit(0)
if argv in (["login", "status"], ["login"]):
    state = json.loads(AUTH_STATE_PATH.read_text(encoding="utf-8"))
    operation = "probe" if argv == ["login", "status"] else "login"
    append_record(
        {
            "provider": "codex",
            "operation": operation,
            "argv": argv,
            "cwd": os.getcwd(),
            "stdin_tty": sys.stdin.isatty(),
            "stdout_tty": sys.stdout.isatty(),
            "stderr_tty": sys.stderr.isatty(),
            "environment_marker": os.environ.get("STORY_PTY_AUTH_ENV_MARKER"),
            "pid": os.getpid(),
        },
        path=AUTH_LOG_PATH,
    )
    if operation == "probe":
        delay_settings_option_read()
        raise SystemExit(
            0
            if state["codex"] == "authenticated"
            else 1
            if state["codex"] == "unauthenticated"
            else 7
        )
    if state.get("codex_login") in {"authenticate", "code_then_stay"}:
        if state.get("codex_login") == "code_then_stay":
            signal.signal(signal.SIGTERM, terminate_auth)
            sys.stdout.write("FAKE_CODEX_AUTH_CODE> ")
            sys.stdout.flush()
            if not sys.stdin.readline():
                raise SystemExit(2)
        state["codex"] = "authenticated"
        AUTH_STATE_PATH.write_text(
            json.dumps(state, separators=(",", ":")),
            encoding="utf-8",
        )
    sys.stdout.write("FAKE_CODEX_NATIVE_LOGIN\n")
    sys.stdout.flush()
    if state.get("codex_login") == "code_then_stay":
        while True:
            signal.pause()
    raise SystemExit(int(state.get("codex_login_returncode", 0)))

payload = json.loads(sys.stdin.read())
control = json.loads(CONTROL_PATH.read_text(encoding="utf-8"))


def compact_agent_id(arguments):
    """Recover the bound agent id from Codex's isolated staging path."""

    if "--cd" not in arguments:
        return "agent"
    name = Path(arguments[arguments.index("--cd") + 1]).name
    prefix = "story-codex-"
    if not name.startswith(prefix):
        return "agent"
    body = name[len(prefix):]
    parts = body.rsplit("-", 2)
    if len(parts) != 3 or len(parts[1]) != 12:
        return "agent"
    return parts[0]


def compact_context_current(value, agent_id):
    query = value.get("response_contract")
    correlation = value.get("request_correlation_token")
    if not isinstance(query, dict) or not isinstance(correlation, str) or len(correlation) != 43 or "task_input" not in value:
        return None
    material = scenario_input(value["task_input"])
    command = material if isinstance(material, str) else material.get("input", material.get("command", ""))
    if not isinstance(command, str):
        raise SystemExit(83)
    phase = query["workflow_phase"]
    return {"workflow": "conversation_retrieval" if phase == "retrieval" else "conversation" if phase == "conversation" else "debate",
            "command": command, "phase": phase, "identity": {"agent_id": agent_id}}


def compact_observation_handles(value):
    observation = value.get("context_observation")
    if observation is None:
        return None, ()
    if observation.get("observation_type") == "context_search_results":
        return "search", tuple(item["read_handle"] for item in observation["search_results"])
    if observation.get("observation_type") == "context_read_results":
        return "read", tuple(item["read_handle"] for item in observation["read_results"])
    raise SystemExit(84)


def nested_mapping_with(value, key):
    """Return the first recursively nested mapping containing ``key``."""

    if isinstance(value, dict):
        if "workflow_type" in value:
            value = scenario_input(value)
        if key in value:
            return value
        for nested in value.values():
            found = nested_mapping_with(nested, key)
            if found is not None:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = nested_mapping_with(nested, key)
            if found is not None:
                return found
    return None


def lead_scope(value, activity="workflow", domains=()):
    return {"interpretation":"Inspect the supplied writing request.",
            "activity":activity, "target_paths":[], "domains":list(domains)}


def lead_consultation_answer(value, _agent_id):
    """Return one deterministic proposal, specialist reply, or synthesis."""

    contract_id = value["response_contract"]["result_contract_id"]
    if contract_id == "specialist-assignment-response-v3":
        material = nested_mapping_with(value, "assignment")
        assignment = material["assignment"]
        return {
            "assessment": "drafted" if assignment["mode"] == "draft" else "supports",
            "message": "The outline evidence supports the request.",
        }
    if contract_id == "consultation-summary-v4":
        return {
            "message": "The specialist confirms the proposed direction.",
        }
    if contract_id == "artifact-review-summary-v4":
        return {
            "decision": "approve",
            "message": "The specialist confirms the proposed direction.",
        }
    domain_by_specialist = {"plot_architect": "plot_structure",
        "character_custodian": "character_world", "execution_specialist": "tone_execution"}
    specialists = [agent for agent in domain_by_specialist
                   if agent in control.get("specialists", ["plot_architect"])]
    authoring_scope = lead_scope(value, "review", [domain_by_specialist[agent] for agent in specialists])
    return {
        "kind": "proposal",
        "authoring_scope": authoring_scope,
        "message": "Specialist review would resolve the open question.",
        "proposal": {
            "assignments": [{
                "agent_id": specialist,
                "instruction": "Check the user request against the outline.",
                "input_ids": ["user_input"],
                "mode":"review",
            } for specialist in specialists],
        },
    }


def lead_recommendation_answer(value):
    """Echo the finished user candidate, then prepare only after exact Confirm."""
    draft = "1. A courier finds a sealed map.\n2. The map reveals a false harbor.\n3. The courier returns the missing seal.\nB642-PTY-SYNTHETIC\n"
    execution = nested_mapping_with(value, "structured_recommendation_execution")
    statuses = nested_mapping_with(value, "core_document_statuses")["core_document_statuses"]
    evidence = next(item["evidence_id"] for item in statuses
                    if item["artifact_path"] == "core_documents/global_outline.md")
    if execution is None:
        scope = lead_scope(value, "review")
        scope["target_paths"] = ["core_documents/global_outline.md"]
        return {"kind": "recommendation", "message": draft,
            "authoring_scope": scope,
            "recommended_action": {"kind": "prepare_artifact",
                "instruction": "Prepare the exact offered synthetic outline.",
                "source_ids": ["current_response"],
                "target_paths": ["core_documents/global_outline.md"]}}
    request = execution["structured_recommendation_execution"]["request"]
    statuses = nested_mapping_with(value, "core_document_statuses")["core_document_statuses"]
    evidence = next(item["evidence_id"] for item in statuses
                    if item["artifact_path"] == "core_documents/global_outline.md")
    requested_scope = request["authoring_scope"]
    scope = {
        "interpretation": requested_scope["interpretation"],
        "activity": requested_scope["activity"],
        "target_paths": requested_scope["target_paths"],
        "domains": requested_scope["domains"],
    }
    return {"kind": "proposal", "message": "B642 exact candidate awaits separate specialist review.",
        "authoring_scope": scope,
        "artifact_intent": {"operations": [
            {"kind": "replace", "evidence_id": evidence, "new_text": draft}],
            "objective_intent": {"action": "start",
                "target_paths": request["target_paths"], "next_step": "prepare"}}}


def compact_answer(value, used_handles=(), *, after_retrieval=False):
    """Encode one strict natural-result ANSWER for the live phase contract."""

    phase = value["response_contract"]["workflow_phase"]
    contract_id = value["response_contract"]["result_contract_id"]
    current = compact_context_current(value, compact_agent_id(argv))
    command = current["command"] if current is not None else ""
    content = (
        "retrieval-assisted answer"
        if phase == "retrieval" and (command.startswith("retrieve ") or after_retrieval)
        else "visible \x1b[31mred\x1b[0m and bell \x07"
        if command == "show visible controls"
        else "deterministic advisory reply"
    )
    if contract_id == "lead-response-v6":
        result = {"message": content, "authoring_scope": lead_scope(value)}
    elif contract_id == "specialist-assignment-response-v3":
        result = lead_consultation_answer(value, compact_agent_id(argv))
    elif contract_id == "consultation-summary-v4":
        result = {"message": content}
    elif contract_id == "artifact-review-summary-v4":
        result = {"decision": "approve", "message": content}
    else:
        raise SystemExit(87)
    return {
        "action": {
            "kind": "answer",
            "result": result,
        },
    }


agent_id = compact_agent_id(argv)
current = compact_context_current(payload, agent_id)
query = payload.get("response_contract")
observation_kind, observation_handles = compact_observation_handles(payload)
context_action_index = (
    1
    if current is not None
    else 2
    if observation_kind == "search"
    else 3
    if observation_kind == "read"
    else None
)
correlation = payload.get("correlation", {})
append_record(
    {
        "event": "started",
        "pid": os.getpid(),
        "argv": argv,
        "operation": (
            "agent_context_v7"
            if isinstance(query, dict)
            else payload.get("operation")
        ),
        "phase": query["workflow_phase"] if isinstance(query, dict) and query else payload.get("phase"),
        "context_current": current,
        "context_action_index": context_action_index,
        "payload": payload,
    }
)

if control.get("mode") == "block":
    while True:
        signal.pause()

if control.get("mode") == "nonzero":
    sys.stderr.write(control.get("diagnostic", "simulated provider failure") + "\n")
    raise SystemExit(7)

if (
    control.get("mode") == "reference_then_submitted_failure"
    and payload.get("operation") != "writing_artifact_reference_read"
):
    sys.stderr.write("PRIVATE submitted provider diagnostic must stay hidden\n")
    raise SystemExit(7)

output_path = Path(argv[argv.index("--output-last-message") + 1])
if (
    control.get("mode") == "reference_then_submitted_failure"
    and payload.get("operation") == "writing_artifact_reference_read"
):
    output_path.write_text(
        json.dumps(
            {
                "action": {
                    "kind": "read_writing_artifacts",
                    "correlation": payload["correlation"],
                    "references": payload["references"],
                }
            }
        ),
        encoding="utf-8",
    )
elif control.get("mode") == "malformed":
    output_path.write_text(
        control.get("response", "not-json"),
        encoding="utf-8",
    )
elif control.get("mode") == "invalid_read":
    output_path.write_text(
        json.dumps(
            {
                "action": {
                    "kind": "read",
                    "handles": ["conflict", "PRIVATE/critique text"],
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
elif control.get("mode") == "correlation_mismatch":
    output_path.write_text(
        json.dumps(
            {
                "correlation": "PRIVATE critique prose\u001b]unsafe\u0007",
                "action": {"kind": "read", "handles": []},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
elif isinstance(query, dict):
    if control.get("mode") in {
        "lead_consultation",
        "lead_recommendation",
        "lead_answer",
        "lead_incomplete_then_correct",
    }:
        if control.get("mode") == "lead_consultation":
            answer = lead_consultation_answer(payload, agent_id)
        elif control.get("mode") == "lead_recommendation":
            answer = lead_recommendation_answer(payload)
        elif control.get("mode") == "lead_answer":
            answer = {
                "message": "Continued after confirmed review.",
                "authoring_scope": lead_scope(payload),
            }
        elif nested_mapping_with(payload, "response_correction") is None:
            answer = {
                "kind": "answer",
                "message": "INCOMPLETE_PROVIDER_BODY_MUST_NOT_RENDER",
                "scope": "workflow_meta",
                "evidence_status": "not_applicable",
                "artifact_intent": None,
                "objective_intent": None,
            }
        else:
            answer = {
                "message": "Corrected complete Lead answer.",
            }
            answer.setdefault("authoring_scope", lead_scope(payload))
        if "kind" in answer:
            answer.setdefault("authoring_scope", lead_scope(payload))
        response = {
            "action": {
                "kind": "answer",
                "result": answer,
            },
        }
    elif (
        len(query) != 5
        or not isinstance(payload.get("request_correlation_token"), str)
        or len(payload["request_correlation_token"]) != 43
        or not isinstance(query["allowed_action_types"], list)
    ):
        raise SystemExit(85)
    elif (
        current is not None
        and current["workflow"] == "conversation_retrieval"
        and current["command"].startswith("retrieve ")
        and "search_context" in query["allowed_action_types"]
    ):
        response = {
            "action": {
                "kind": "search",
                "queries": [
                    {
                        "text": current["command"].removeprefix("retrieve "),
                        "source_kinds": ["conversation"],
                    }
                ],
            },
        }
    elif (
        observation_kind == "search"
        and observation_handles
        and "read_context" in query["allowed_action_types"]
    ):
        response = {
            "action": {"kind": "read", "handles": list(observation_handles)},
        }
    else:
        if "submit_result" not in query["allowed_action_types"]:
            raise SystemExit(86)
        response = compact_answer(
            payload,
            observation_handles if observation_kind == "read" else (),
            after_retrieval=observation_kind in {"search", "read"},
        )
    output_path.write_text(wire_response(json.dumps(response), payload["response_contract"]["result_contract_id"]), encoding="utf-8")
elif payload.get("operation") == "conversation_retrieval":
    action_index = payload["retrieval"]["action_index"]
    correlation = {
        "session_id": payload["session_id"],
        "conversation_id": payload["conversation_id"],
        "turn_id": payload["turn_id"],
        "action_index": action_index,
    }
    if action_index == 1 and payload["content"].startswith("retrieve "):
        response = {
            "kind": "search_conversations",
            **correlation,
            "query": payload["content"].removeprefix("retrieve "),
        }
    elif action_index == 2:
        observation = json.loads(payload["observation"].splitlines()[1])
        citation_id = observation["hits"][0]["citation_id"]
        sequence = observation["hits"][0]["source"]["citation"]["sequence"]
        response = {
            "kind": "read_history",
            **correlation,
            "citation_id": citation_id,
            "start_sequence": sequence,
            "end_sequence": None,
        }
    elif action_index == 3:
        observation = json.loads(payload["observation"].splitlines()[1])
        response = {
            "kind": "answer",
            **correlation,
            "content": "retrieval-assisted answer",
            "citation_ids": [observation["source_citation_id"]],
        }
    else:
        content = (
            "visible \x1b[31mred\x1b[0m and bell \x07"
            if payload.get("content") == "show visible controls"
            else "deterministic advisory reply"
        )
        response = {
            "kind": "answer",
            **correlation,
            "content": content,
            "citation_ids": [],
        }
    output_path.write_text(
        json.dumps({"action": response}),
        encoding="utf-8",
    )
elif payload["phase"] == "audit":
    response = {
        "revision_id": payload["revision_id"],
        "verdict": "approve",
        "content": "",
    }
    output_path.write_text(json.dumps(response), encoding="utf-8")
elif payload["phase"] == "finalize":
    response = {
        "revision_id": payload["revision_id"],
        "core_updates": [
            {"filename": "global_outline.md", "content": "updated outline"}
        ],
    }
    output_path.write_text(json.dumps(response), encoding="utf-8")
else:
    response = {
        "revision_id": payload["revision_id"],
        "content": "deterministic candidate",
    }
    output_path.write_text(json.dumps(response), encoding="utf-8")

if "resume" not in argv:
    scope = correlation.get("scope", {}) if isinstance(correlation, dict) else {}
    thread_session = payload.get("session_id", scope.get("session_id", "session"))
    thread_agent = payload.get("agent_id", scope.get("agent_id", agent_id))
    thread_subject = scope.get("subject_id", "direct")
    thread_id = (
        "thread-" + agent_id + "-" + payload["request_correlation_token"][:16]
        if isinstance(query, dict) and isinstance(payload.get("request_correlation_token"), str)
        else (
            "thread-"
            + thread_session
            + "-"
            + thread_subject
            + "-"
            + thread_agent
        )
    )
    print(
        json.dumps(
            {
                "type": "thread.started",
                "thread_id": thread_id,
            }
        )
    )
'''


_FAKE_AGY = r'''#!/usr/bin/env python3
"""Deterministic local Antigravity auth stand-in used only by PTY tests."""

import fcntl
import json
import os
import signal
import sys
import time
from pathlib import Path


AUTH_LOG_PATH = Path(os.environ["STORY_PTY_AUTH_LOG"])
AUTH_STATE_PATH = Path(os.environ["STORY_PTY_AUTH_STATE"])


def delay_settings_option_read():
    """Delay only after the host test marks Settings option reads active."""

    marker = os.environ.get("STORY_PTY_OPTION_DELAY_MARKER")
    if marker and Path(marker).is_file():
        time.sleep(float(os.environ["STORY_PTY_OPTION_DELAY_SECONDS"]))


def append_record(value):
    payload = (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8")
    descriptor = os.open(
        AUTH_LOG_PATH,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND,
        0o600,
    )
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        remaining = memoryview(payload)
        while remaining:
            written = os.write(descriptor, remaining)
            if written == 0:
                raise OSError("fake auth log write made no progress")
            remaining = remaining[written:]
    finally:
        os.close(descriptor)


def terminate_auth(_signum, _frame):
    """Record story reclaiming the terminal after native authentication."""

    append_record(
        {"provider": "antigravity", "operation": "terminated", "pid": os.getpid()}
    )
    raise SystemExit(143)


argv = sys.argv[1:]
if argv not in ([], ["models"]):
    raise SystemExit(64)
state = json.loads(AUTH_STATE_PATH.read_text(encoding="utf-8"))
operation = "probe" if argv == ["models"] else "login"
append_record(
    {
        "provider": "antigravity",
        "operation": operation,
        "argv": argv,
        "cwd": os.getcwd(),
        "stdin_tty": sys.stdin.isatty(),
        "stdout_tty": sys.stdout.isatty(),
        "stderr_tty": sys.stderr.isatty(),
        "environment_marker": os.environ.get("STORY_PTY_AUTH_ENV_MARKER"),
        "pid": os.getpid(),
    }
)
if operation == "probe":
    delay_settings_option_read()
    sys.stdout.write(
        "agy-pty  Antigravity PTY\n"
        "agy-pty-next  Antigravity PTY Next\n"
    )
    sys.stdout.flush()
    raise SystemExit(
        0
        if state["antigravity"] == "authenticated"
        else 1
        if state["antigravity"] == "unauthenticated"
        else 7
    )
if state.get("antigravity_login") == "wait_for_exit":
    sys.stdout.write("FAKE_AGY_AUTH_EXIT> ")
    sys.stdout.flush()
    if sys.stdin.readline().strip() != "exit":
        raise SystemExit(2)
    append_record({"provider": "antigravity", "operation": "native_exit", "pid": os.getpid()})
if state.get("antigravity_login") in {"authenticate", "code_then_stay"}:
    if state.get("antigravity_login") == "code_then_stay":
        signal.signal(signal.SIGTERM, terminate_auth)
        sys.stdout.write("FAKE_AGY_AUTH_CODE> ")
        sys.stdout.flush()
        if not sys.stdin.readline():
            raise SystemExit(2)
    state["antigravity"] = "authenticated"
    AUTH_STATE_PATH.write_text(
        json.dumps(state, separators=(",", ":")),
        encoding="utf-8",
    )
sys.stdout.write("FAKE_AGY_NATIVE_LOGIN\n")
sys.stdout.flush()
if state.get("antigravity_login") == "code_then_stay":
    while True:
        signal.pause()
raise SystemExit(int(state.get("antigravity_login_returncode", 0)))
'''




_REFERENCE_PROBE_PREAMBLE = r"""
import json
import sys

from story_writing_agents import PLOT_ARCHITECT
from story_writing_agents.interactive_commands import (
    parse_interactive_line,
    project_provider_text_span,
)
from story_writing_agents.interactive_terminal import (
    ComposeMode,
    InteractiveCompositionInput,
    InteractiveMainInput,
    build_stream_terminal,
)
from story_writing_agents.interactive_terminal._reference_activation import (
    ReferenceInputScope,
)

PATHS = (
    "core_documents/character_sheets.md",
    "core_documents/global_outline.md",
    "core_documents/narrative_rules.md",
    "manuscript/older drafts/{世界$ 章#1.md",
)
CONTENTS = {
    PATHS[0]: "character one\ncharacter two\ncharacter three\n",
    PATHS[1]: "outline one\noutline two\noutline three\noutline four\n",
    PATHS[2]: "rule one\nrule two\nrule three\n",
    PATHS[3]: "world one\nworld two\nworld three\n",
}
catalog_calls = []
read_calls = []

def main_scope(buffer, cursor):
    span = project_provider_text_span(buffer, cursor)
    return None if span is None else ReferenceInputScope(span.start, span.end)

def composition_scope(buffer, cursor):
    return ReferenceInputScope(0, len(buffer))

def paths():
    catalog_calls.append("list")
    return PATHS

def text(selected):
    read_calls.append(selected)
    return CONTENTS[selected]

terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
main = InteractiveMainInput(terminal)
composition = InteractiveCompositionInput(terminal)
choices = lambda _buffer, _cursor: None
"""


def _control_character_byte(value: object, *, label: str) -> bytes:
    """Return one configured termios control character as a single byte."""

    if isinstance(value, bytes) and len(value) == 1:
        return value
    if isinstance(value, int) and 0 <= value <= 255:
        return bytes((value,))
    raise unittest.SkipTest(f"POSIX PTY {label} is not a one-byte value")


def _copy_terminal_attributes(attributes: list[Any]) -> list[Any]:
    """Copy one termios attribute list including its control-character vector."""

    copied = list(attributes)
    copied[6] = list(attributes[6])
    return copied


def _durable_tree(root: Path) -> dict[str, bytes]:
    """Capture exact non-diagnostic bytes below one test-owned workspace."""

    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "debug_logs" not in path.relative_to(root).parts
    }


def _durable_tree_without_access(root: Path) -> dict[str, bytes]:
    """Capture domain bytes while excluding claims and diagnostics."""

    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and not path.name.endswith(".access.json")
        and "debug_logs" not in path.relative_to(root).parts
    }


_WIRE_FIXTURE_SOURCE = (Path(__file__).parents[2] / "provider_wire_fixture.py").read_text().replace("from __future__ import annotations\n", "") + "\nwire_response = response\n"
_FAKE_CODEX = _FAKE_CODEX.replace("import fcntl\n", "import fcntl\n" + _WIRE_FIXTURE_SOURCE, 1)
_FAKE_AGY = _FAKE_AGY.replace("import json\n", "import json\n" + _WIRE_FIXTURE_SOURCE, 1)


def _mouse_report(button: int, column: int, row: int, phase: str = "M") -> bytes:
    return f"\x1b[<{button};{column};{row}{phase}".encode("ascii")


class PtyCliProcess:
    """Own one CLI child, its terminal, bounded reads, and exact group cleanup."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        master_fd: int,
        *,
        vintr: bytes,
        veof: bytes,
        stdout_is_terminal: bool,
        original_terminal_attributes: list[Any],
    ) -> None:
        """Retain validated process and terminal resources for one bounded run."""

        self.process = process
        self.master_fd = master_fd
        self.vintr = vintr
        self.veof = veof
        self.stdout_is_terminal = stdout_is_terminal
        self.original_terminal_attributes = _copy_terminal_attributes(
            original_terminal_attributes
        )
        self.final_terminal_attributes: list[Any] | None = None
        self.raw_bytes = bytearray()
        self.pipe_stdout = b""
        self.pipe_stderr = b""
        self._closed = False
        self._validated_process_group: int | None = None
        try:
            process_group = os.getpgid(process.pid)
        except ProcessLookupError:
            process_group = None
        if (
            process_group == process.pid
            and process_group != os.getpgrp()
            and process_group > 1
        ):
            self._validated_process_group = process_group

    @property
    def normalized_bytes(self) -> bytes:
        """Return captured terminal bytes with only CRLF framing normalized."""

        terminal = bytes(self.raw_bytes).replace(b"\r\n", b"\n")
        return terminal + self.pipe_stdout + self.pipe_stderr

    @property
    def normalized_text(self) -> str:
        """Decode the normalized capture for semantic terminal assertions."""

        return self.normalized_bytes.decode("utf-8", errors="replace")

    def output_mark(self) -> int:
        """Return a byte offset for assertions about subsequently rendered output."""

        return len(self.normalized_bytes)

    def text_after(self, mark: int) -> str:
        """Decode normalized output rendered at or after one prior byte mark."""

        return self.normalized_bytes[mark:].decode("utf-8", errors="replace")

    def send_line(self, line: str) -> None:
        """Write one UTF-8 canonical input line to the terminal."""

        if self.process.poll() is not None:
            raise AssertionError("cannot write to an exited CLI process")
        os.write(self.master_fd, line.encode("utf-8") + b"\n")

    def send_text(self, text: str) -> None:
        """Write exact UTF-8 input without adding a submission character."""

        if self.process.poll() is not None:
            raise AssertionError("cannot write to an exited CLI process")
        os.write(self.master_fd, text.encode("utf-8"))

    def send_bytes(self, payload: bytes) -> None:
        """Write exact terminal bytes for fragmented decoder probes."""

        if self.process.poll() is not None:
            raise AssertionError("cannot write to an exited CLI process")
        os.write(self.master_fd, payload)

    def send_interrupt(self) -> None:
        """Deliver the terminal's configured VINTR byte through the PTY."""

        os.write(self.master_fd, self.vintr)

    def send_eof(self) -> None:
        """Deliver the terminal's configured VEOF byte through the PTY."""

        os.write(self.master_fd, self.veof)

    def resize(self, columns: int, rows: int = 24) -> None:
        """Change this PTY's geometry for the next explicit redraw."""

        if type(columns) is not int or columns <= 0:
            raise ValueError("columns must be a positive integer")
        if type(rows) is not int or rows <= 0:
            raise ValueError("rows must be a positive integer")
        assert fcntl is not None
        assert termios is not None
        fcntl.ioctl(
            self.master_fd,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", rows, columns, 0, 0),
        )

    def wait_for_text(
        self,
        expected: str,
        *,
        after: int = 0,
        timeout: float = _PROCESS_DEADLINE_SECONDS,
        readiness: Callable[[], bool] | None = None,
    ) -> str:
        """Wait for a semantic fragment and optional readiness within one deadline."""

        encoded = expected.encode("utf-8")

        def captured_contains_expected() -> bool:
            return (encoded in (captured := self.normalized_bytes[after:]) or encoded in _ANSI_SGR_BYTES.sub(b"", captured)) and (readiness is None or readiness())

        deadline = time.monotonic() + timeout
        while not captured_contains_expected():
            if self.process.poll() is not None:
                self._drain_terminal()
                break
            self._read_terminal_once(deadline)
        if not captured_contains_expected():
            raise AssertionError(
                f"CLI output did not contain {expected!r}; "
                f"captured_after_mark={self.text_after(after)!r}"
            )
        return self.text_after(after)

    def wait_for_exit(
        self,
        *,
        timeout: float = _PROCESS_DEADLINE_SECONDS,
    ) -> int:
        """Wait for bounded exit, drain owned descriptors, and return status."""

        deadline = time.monotonic() + timeout
        while self.process.poll() is None:
            self._read_terminal_once(deadline)
        self._drain_terminal()
        if self.stdout_is_terminal:
            assert termios is not None
            self.final_terminal_attributes = _copy_terminal_attributes(
                termios.tcgetattr(self.master_fd)
            )
        stdout, stderr = self.process.communicate(timeout=_TEARDOWN_DEADLINE_SECONDS)
        self.pipe_stdout += stdout or b""
        self.pipe_stderr += stderr or b""
        return_code = self.process.returncode
        assert return_code is not None
        self.close()
        return return_code

    def close(self) -> None:
        """Reap this exact child group and close its PTY without broad signals."""

        if self._closed:
            return
        self._closed = True
        try:
            if self.process.poll() is None:
                self._terminate_validated_group()
            if self.process.poll() is None:
                self.process.wait(timeout=_TEARDOWN_DEADLINE_SECONDS)
        finally:
            try:
                os.close(self.master_fd)
            except OSError:
                pass

    def _terminate_validated_group(self) -> None:
        """Terminate, then kill, only the child session group validated at spawn."""

        process_group = self._validated_process_group
        if process_group is None:
            self.process.terminate()
        else:
            try:
                os.killpg(process_group, signal.SIGTERM)
            except ProcessLookupError:
                return
        try:
            self.process.wait(timeout=_TEARDOWN_DEADLINE_SECONDS)
            return
        except subprocess.TimeoutExpired:
            pass
        if process_group is None:
            self.process.kill()
        else:
            try:
                os.killpg(process_group, signal.SIGKILL)
            except ProcessLookupError:
                return
        self.process.wait(timeout=_TEARDOWN_DEADLINE_SECONDS)

    def _read_terminal_once(self, deadline: float) -> None:
        """Read available PTY bytes within an absolute monotonic deadline."""

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(
                "CLI process exceeded its output deadline; "
                f"captured={self.normalized_text!r}"
            )
        readable, _, _ = select.select(
            (self.master_fd,),
            (),
            (),
            min(remaining, _PROCESS_POLL_QUANTUM_SECONDS),
        )
        if not readable:
            return
        self._read_available_terminal_bytes()

    def _read_available_terminal_bytes(self) -> None:
        """Drain currently available PTY bytes without blocking."""

        while True:
            try:
                chunk = os.read(self.master_fd, 65_536)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno == errno.EIO:
                    return
                raise
            if not chunk:
                return
            self.raw_bytes.extend(chunk)

    def _drain_terminal(self) -> None:
        """Drain terminal bytes left after child exit without waiting."""

        self._read_available_terminal_bytes()


@unittest.skipUnless(
    not _POSIX_PTY_SKIP_REASON,
    _POSIX_PTY_SKIP_REASON or "POSIX PTY facilities are unavailable",
)
class InteractiveCliPtyTests(unittest.TestCase):
    """Exercise the real CLI process with deterministic local terminal resources."""

    def assert_transient_settings_diff_cleared_before(
        self,
        rendered: str,
        boundary: str,
    ) -> None:
        """Require the last visible Settings diff to precede cleanup and output."""

        plain = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
        boundary_offset = plain.find(boundary)
        self.assertNotEqual(boundary_offset, -1, plain)
        diff_offset = plain.rfind("(Changed)", 0, boundary_offset)
        self.assertNotEqual(diff_offset, -1, plain)
        clear_offset = plain.rfind("\x1b[J", diff_offset, boundary_offset)
        self.assertNotEqual(clear_offset, -1, plain)
        self.assertLess(diff_offset, clear_offset)
        self.assertLess(clear_offset, boundary_offset)

    @staticmethod
    def plain_terminal_text(rendered: str) -> str:
        """Remove only fixed decorative SGR from one normalized capture."""

        return re.sub(r"\x1b\[[0-9;]*m", "", rendered)

    def setUp(self) -> None:
        """Create one isolated workspace root and local fake provider command."""

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temporary_root = Path(temporary.name)
        self.workspace = pristine_initialized_workspace(self)
        self._set_existing_default()
        self.fake_directory = self.temporary_root / "provider-bin"
        self.fake_directory.mkdir()
        self.fake_executable = self.fake_directory / "codex"
        self.fake_executable.write_text(
            _FAKE_CODEX.replace(
                "#!/usr/bin/env python3",
                f"#!{sys.executable}",
                1,
            ),
            encoding="utf-8",
        )
        self.fake_executable.chmod(0o755)
        self.fake_antigravity_executable = self.fake_directory / "agy"
        self.fake_antigravity_executable.write_text(
            _FAKE_AGY.replace(
                "#!/usr/bin/env python3",
                f"#!{sys.executable}",
                1,
            ),
            encoding="utf-8",
        )
        self.fake_antigravity_executable.chmod(0o755)
        self.provider_log = self.temporary_root / "provider.jsonl"
        self.provider_control = self.temporary_root / "provider-control.json"
        self.provider_control.write_text('{"mode":"auto"}', encoding="utf-8")
        self.auth_log = self.temporary_root / "provider-auth.jsonl"
        self.auth_state = self.temporary_root / "provider-auth-state.json"
        self._set_auth_state(
            codex="authenticated",
            antigravity="authenticated",
            codex_login="authenticate",
            antigravity_login="authenticate",
        )
        self._processes: list[PtyCliProcess] = []
        self.addCleanup(self._close_processes)

    def _set_existing_default(self) -> None:
        """Give non-onboarding PTY cases one persisted provider default."""

        defaults = self.workspace.read_json("config/system_defaults.json")
        defaults["default_backend"] = "codex"
        self.workspace.write_json("config/system_defaults.json", defaults)

    def _close_processes(self) -> None:
        """Close every process harness retained by the current test."""

        for process in reversed(self._processes):
            process.close()

    def _replace_with_pristine_workspace(self) -> None:
        """Use a fresh ready root while preserving process-first cleanup order."""

        self.workspace = pristine_initialized_workspace(self)
        self.addCleanup(self._close_processes)

    def _environment(self) -> dict[str, str]:
        """Return a provider-free child environment with explicit source imports."""

        git_executable = shutil.which("git")
        if git_executable is None:
            raise AssertionError("PTY integration tests require Git")
        environment = os.environ.copy()
        for key in ("TERM_PROGRAM", "TERM_SESSION_ID", "ITERM_SESSION_ID", "KITTY_WINDOW_ID", "ALACRITTY_WINDOW_ID", "WEZTERM_PANE", "DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            environment.pop(key, None)
        environment.update(
            {
                "PYTHONPATH": str(_SOURCE_ROOT),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PATH": os.pathsep.join(
                    (str(self.fake_directory), str(Path(git_executable).parent))
                ),
                "NO_COLOR": "1",
                "TERM": "dumb",
                "STORY_REDUCED_MOTION": "1",
                "STORY_PTY_CODEX_LOG": str(self.provider_log),
                "STORY_PTY_CODEX_CONTROL": str(self.provider_control),
                "STORY_PTY_AUTH_LOG": str(self.auth_log),
                "STORY_PTY_AUTH_STATE": str(self.auth_state),
                "STORY_PTY_AUTH_ENV_MARKER": "inherited-auth-environment",
                "CODEX_API_KEY": "PTY_TEST_CREDENTIAL_MUST_NOT_APPEAR",
            }
        )
        return environment

    def _set_auth_state(self, **values: object) -> None:
        """Replace every fake native-auth result without invoking a provider."""

        current: dict[str, object] = {}
        if self.auth_state.exists():
            current = json.loads(self.auth_state.read_text(encoding="utf-8"))
        current.update(values)
        self.auth_state.write_text(
            json.dumps(current, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )

    def _auth_records(self) -> list[dict[str, Any]]:
        """Read the auth-only log without conflating story-provider work."""

        if not self.auth_log.exists():
            return []
        assert fcntl is not None, "POSIX PTY tests require fcntl"
        with self.auth_log.open("r", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
            return [json.loads(line) for line in handle.read().splitlines() if line]

    def _set_provider_control(self, **values: object) -> None:
        """Replace the fake provider's next-invocation behavior."""

        self.provider_control.write_text(
            json.dumps(values, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )

    def _provider_records(self) -> list[dict[str, Any]]:
        """Read one shared-lock-consistent fake-provider JSONL snapshot."""

        if not self.provider_log.exists():
            return []
        assert fcntl is not None, "POSIX PTY tests require fcntl"
        with self.provider_log.open("r", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
            return [json.loads(line) for line in handle.read().splitlines() if line]


    def _wait_for_provider_record(
        self,
        process: PtyCliProcess,
        predicate: Callable[[dict[str, Any]], bool],
        *,
        after_count: int = 0,
        timeout: float = _PROCESS_DEADLINE_SECONDS,
    ) -> dict[str, Any]:
        """Wait on explicit provider-log readiness while continuing to drain the PTY."""

        deadline = time.monotonic() + timeout
        while True:
            for record in self._provider_records()[after_count:]:
                if predicate(record):
                    return record
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    "fake provider did not publish the expected readiness record"
                )
            readable, _, _ = select.select(
                (process.master_fd,),
                (),
                (),
                min(remaining, 0.02),
            )
            if readable:
                process._read_available_terminal_bytes()
            if process.process.poll() is not None:
                raise AssertionError(
                    "CLI exited before fake-provider readiness; "
                    f"captured={process.normalized_text!r}"
                )


    def _wait_for_auth_record(
        self,
        process: PtyCliProcess,
        predicate: Callable[[dict[str, Any]], bool],
        *,
        after_count: int = 0,
        timeout: float = _PROCESS_DEADLINE_SECONDS,
    ) -> dict[str, Any]:
        """Wait on auth-only readiness while continuously draining the PTY."""

        deadline = time.monotonic() + timeout
        while True:
            for record in self._auth_records()[after_count:]:
                if predicate(record):
                    return record
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(
                    "fake auth command did not publish the expected record"
                )
            readable, _, _ = select.select(
                (process.master_fd,),
                (),
                (),
                min(remaining, 0.02),
            )
            if readable:
                process._read_available_terminal_bytes()
            if process.process.poll() is not None:
                raise AssertionError(
                    "CLI exited before fake-auth readiness; "
                    f"captured={process.normalized_text!r}"
                )

    def _assert_auth_code_returns_to_story(self, provider: str) -> None:
        """Accept one opaque native code, then prove story owns input again."""

        if provider == "codex":
            selection = "1"
            code_prompt = "FAKE_CODEX_AUTH_CODE> "
            arguments: tuple[str, ...] = ()
            self._set_auth_state(
                codex="unauthenticated",
                antigravity="indeterminate",
                codex_login="code_then_stay",
            )
        elif provider == "antigravity":
            selection = "2"
            code_prompt = "FAKE_AGY_AUTH_CODE> "
            arguments = (
                "chat",
                "--backend",
                "plot_architect=antigravity",
            )
            self._set_auth_state(
                codex="authenticated",
                antigravity="unauthenticated",
                antigravity_login="code_then_stay",
            )
        else:
            raise AssertionError(f"unsupported fake auth provider: {provider}")

        process = self._spawn_cli(arguments)
        process.wait_for_text("Provider authentication")
        auth_record_count = len(self._auth_records())
        process.send_line(selection)
        process.wait_for_text(code_prompt)
        login = self._wait_for_auth_record(
            process,
            lambda record: (
                record["provider"] == provider and record["operation"] == "login"
            ),
            after_count=auth_record_count,
        )
        opaque_code = f"opaque-{provider}-authorization-code"
        lobby_mark = process.output_mark()
        process.send_line(opaque_code)
        process.wait_for_text("story[lobby]> ", after=lobby_mark)
        terminated = self._wait_for_auth_record(
            process,
            lambda record: (
                record["provider"] == provider and record["operation"] == "terminated"
            ),
            after_count=auth_record_count,
        )

        login_pid = login["pid"]
        self.assertIs(type(login_pid), int)
        self.assertGreater(login_pid, 1)
        self.assertEqual(terminated["pid"], login_pid)
        with self.assertRaises(ProcessLookupError):
            os.kill(login_pid, 0)
        self.assertEqual(os.tcgetpgrp(process.master_fd), process.process.pid)
        self.assertNotIn(opaque_code, json.dumps(self._auth_records()))
        self.assertFalse(self.provider_log.exists())

        process.send_line("/quit")
        self.assertEqual(process.wait_for_exit(), 0, process.normalized_text)
        self.assertEqual(
            process.final_terminal_attributes,
            process.original_terminal_attributes,
        )
        self.assertNotIn(
            "PTY_TEST_CREDENTIAL_MUST_NOT_APPEAR",
            process.normalized_text,
        )



    def _spawn_cli(
        self,
        arguments: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin_is_terminal: bool = True,
        stdout_is_terminal: bool = True,
        environment_overrides: Mapping[str, str] | None = None,
        terminal_columns: int = 80,
        decorative_color: bool = False,
        reduced_motion: bool = True,
    ) -> PtyCliProcess:
        """Spawn the package entry with independently configurable terminal streams."""

        return self._spawn_command(
            (sys.executable, "-c", "from story_writing_agents._legacy_cli import main; raise SystemExit(main())", *arguments),
            cwd=cwd,
            stdin_is_terminal=stdin_is_terminal,
            stdout_is_terminal=stdout_is_terminal,
            environment_overrides=environment_overrides,
            terminal_columns=terminal_columns,
            decorative_color=decorative_color,
            reduced_motion=reduced_motion,
        )

    def _spawn_python(
        self,
        source: str,
        *,
        terminal_columns: int = 80,
        environment_overrides: Mapping[str, str] | None = None,
        decorative_color: bool = False,
        reduced_motion: bool = True,
    ) -> PtyCliProcess:
        """Spawn one source-backed package integration probe on a real PTY."""

        return self._spawn_command(
            (sys.executable, "-c", source),
            cwd=self.workspace.root,
            environment_overrides=environment_overrides,
            terminal_columns=terminal_columns,
            decorative_color=decorative_color,
            reduced_motion=reduced_motion,
        )

    def _spawn_command(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        stdin_is_terminal: bool = True,
        stdout_is_terminal: bool = True,
        environment_overrides: Mapping[str, str] | None = None,
        environment_removals: Sequence[str] = (),
        terminal_columns: int = 80,
        decorative_color: bool = False,
        reduced_motion: bool = True,
    ) -> PtyCliProcess:
        """Spawn an exact child command with independently configurable streams."""

        assert pty is not None
        assert fcntl is not None
        assert termios is not None
        try:
            master_fd, slave_fd = pty.openpty()
            attributes = termios.tcgetattr(slave_fd)
            fcntl.ioctl(
                slave_fd,
                termios.TIOCSWINSZ,
                struct.pack("HHHH", 24, terminal_columns, 0, 0),
            )
        except OSError as exc:
            self.skipTest(
                "POSIX PTY allocation/configuration is unavailable: "
                f"{type(exc).__name__}"
            )
        attributes[3] |= termios.ICANON | termios.ISIG | termios.ECHO
        attributes[0] |= termios.ICRNL
        attributes[1] |= termios.OPOST | termios.ONLCR
        termios.tcsetattr(slave_fd, termios.TCSANOW, attributes)
        configured = termios.tcgetattr(slave_fd)
        vintr = _control_character_byte(
            configured[6][termios.VINTR],
            label="VINTR",
        )
        veof = _control_character_byte(
            configured[6][termios.VEOF],
            label="VEOF",
        )
        fcntl.fcntl(master_fd, fcntl.F_SETFL, os.O_NONBLOCK)

        terminal_descriptor = 0 if stdin_is_terminal else 1

        def establish_controlling_terminal() -> None:
            """Create the child's isolated session and acquire its supplied PTY."""

            os.setsid()
            fcntl.ioctl(terminal_descriptor, termios.TIOCSCTTY, 0)
            os.tcsetpgrp(terminal_descriptor, os.getpgrp())

        environment = self._environment()
        if environment_overrides:
            environment.update(environment_overrides)
        for name in environment_removals:
            if type(name) is not str:
                raise TypeError("environment removal names must be strings")
            environment.pop(name, None)
        if decorative_color:
            environment.pop("NO_COLOR", None)
        if not reduced_motion:
            environment.pop("STORY_REDUCED_MOTION", None)
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd or self.workspace.root,
                env=environment,
                stdin=slave_fd if stdin_is_terminal else subprocess.PIPE,
                stdout=slave_fd if stdout_is_terminal else subprocess.PIPE,
                stderr=slave_fd if stdout_is_terminal else subprocess.PIPE,
                bufsize=0,
                close_fds=True,
                preexec_fn=establish_controlling_terminal,
            )
        finally:
            os.close(slave_fd)
        harness = PtyCliProcess(
            process,
            master_fd,
            vintr=vintr,
            veof=veof,
            stdout_is_terminal=stdout_is_terminal,
            original_terminal_attributes=configured,
        )
        self._processes.append(harness)
        return harness





    def _exercise_external_library_pty(self, *, edit_query: bool, termination_signal: int | None = None, termination_during_view: bool = False) -> None:
        gate = self.temporary_root / f"viewer-ready-{edit_query}-{termination_signal}"
        def assert_accepted_message_retained_once(managed=True):
            from tests._external_view_support import PortableTerminalScreen
            screen = PortableTerminalScreen(width=120, height=24)
            screen.primary[:] = [[" "] * 120 for _ in range(24)]
            screen.cursor = (0, 0); screen.history.clear()
            screen.archive_alternate = False
            screen.write(bytes(process.raw_bytes).decode("utf-8", errors="replace"))
            visible = "\n".join([*screen.history, *("".join(row) for row in screen.screen)])
            self.assertEqual(screen.alternate, managed)
            self.assertEqual(visible.count("LEGITIMATE_ACCEPTED_MESSAGE"), int(managed), visible)

        def viewer_rows(data: bytes) -> list[str]:
            from tests._external_view_support import PortableTerminalScreen
            screen = PortableTerminalScreen(width=120, height=24)
            screen.write(data.decode("utf-8", errors="replace"))
            return ["".join(row) for row in screen.screen]
        source = r'''
import json
import os
import signal
import sys
import time
from pathlib import Path
from story_writing_agents.agent_exchanges import AgentExchangeScopeKind
from story_writing_agents.interactive_controller._exchange_viewer import prepare_agent_exchange_view
from story_writing_agents.interactive_terminal import InteractiveExternalViewer, InteractiveInputLifecycle, InteractiveSemanticOutput, Message, build_stream_terminal
source = b"".join((json.dumps({"content": "개요 개요 " + str(i)}, ensure_ascii=False) + "\n").encode() for i in range(7))
original = bytes(source)
operation = prepare_agent_exchange_view(source, session_id="s", scope_kind=AgentExchangeScopeKind.CONVERSATION, scope_id="c", scope_subject="Subject", agent_id="lead_orchestrator")
terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
output = InteractiveSemanticOutput(terminal)
for signum in (signal.SIGTERM, signal.SIGHUP):
    signal.signal(signum, signal.SIG_DFL)
lifecycle = InteractiveInputLifecycle(terminal)
with lifecycle.session():
    assert terminal.read_main().text == "seed"
    output.write_accepted_input(Message("user", "LEGITIMATE_ACCEPTED_MESSAGE"))
    output.write_component(Message("probe", "INTER_READER_READY"))
    deadline = time.monotonic() + 10
    while not Path(os.environ["STORY_PTY_VIEWER_GATE"]).is_file():
        if time.monotonic() > deadline:
            raise RuntimeError("inter-reader barrier timed out")
        time.sleep(0.01)
    assert terminal.read_main().text.rstrip() == "/exchanges"
    InteractiveExternalViewer(terminal).open_owned(operation)
    output.write_component(Message("probe", "VIEWER_CLOSED"))
    assert terminal.read_main().text == "after-viewer"
    output.write_component(Message("probe", "AFTER_VIEWER=after-viewer"))
    with lifecycle.native_handoff():
        print(f"NATIVE_VALUE={input('native> ')}", flush=True)
    assert terminal.read_main().text == "after-native"
assert source == original
print("SOURCE_UNCHANGED=True")
print(f"SHELL_VALUE={input('shell> ')}")
'''
        before = _durable_tree(self.workspace.root)
        process = self._spawn_python(source, environment_overrides={
            "TERM": "xterm-256color", "STORY_PTY_VIEWER_GATE": str(gate)}, terminal_columns=120)
        process.wait_for_text("story[lobby]> ")
        process.send_line("seed")
        process.wait_for_text("INTER_READER_READY")
        assert_accepted_message_retained_once()
        assert termios is not None
        flags = termios.tcgetattr(process.master_fd)[3]
        self.assertFalse(flags & (termios.ECHO | termios.ECHONL))
        self.assertTrue(flags & termios.ICANON)
        if termination_signal is not None and not termination_during_view:
            os.kill(process.process.pid, termination_signal)
            self.assertEqual(process.wait_for_exit(), -termination_signal)
            self.assertEqual(process.final_terminal_attributes, process.original_terminal_attributes)
            self.assertEqual(_durable_tree(self.workspace.root), before)
            self.assertFalse(self.provider_log.exists())
            return
        mark = process.output_mark()
        process.send_bytes(b"/exchanges\n\n")
        select.select((process.master_fd,), (), (), 0.05)
        process._read_available_terminal_bytes()
        self.assertEqual(process.normalized_bytes[mark:].replace(b"\r", b""), b"")
        gate.touch()
        process.wait_for_text("Records: 7 total · 7 filtered")
        process.wait_for_text("Single ·")
        process.wait_for_text("Focus: Detail")
        process.wait_for_text("record:1 · a Full annotations")
        process.wait_for_text(" · / search")
        assert termios is not None
        self.assertFalse(termios.tcgetattr(process.master_fd)[3] & termios.ICANON)
        if termination_during_view:
            os.kill(process.process.pid, termination_signal)
            self.assertEqual(process.wait_for_exit(), -termination_signal)
            self.assertIn(b"\x1b[?1000l\x1b[?1006l\x1b[H\x1b[2J\x1b[?25h\x1b[?1049l", process.raw_bytes)
            self.assertEqual(process.final_terminal_attributes, process.original_terminal_attributes)
            return
        current = viewer_rows(process.normalized_bytes)
        row, line = next((index + 1, line) for index, line in enumerate(current) if '"content"' in line)
        column = line.index('"content"') + 1
        mark = process.output_mark(); process.send_bytes(f"\x1b[<0;{column};{row}M".encode())
        process.wait_for_text(" · / search", after=mark)
        painted = process.text_after(mark); rows = viewer_rows(process.normalized_bytes)
        if any(line.strip() == "^" for line in rows):
            caret = next(i for i, line in enumerate(rows) if line.strip() == "^"); self.assertEqual(rows[caret - 1][rows[caret].index("^")], '"')
        else: self.assertRegex(painted, r'\x1b\[(?:[0-9]+;)*7(?:;[0-9]+)*m"')
        mark = process.output_mark(); process.send_bytes(f"\x1b[<65;{column};{row}M".encode())
        process.wait_for_text(" · / search", after=mark)
        painted = process.text_after(mark); rows = viewer_rows(process.normalized_bytes)
        if any(line.strip() == "^" for line in rows):
            caret = next(i for i, line in enumerate(rows) if line.strip() == "^"); self.assertEqual(rows[caret - 1][rows[caret].index("^")], "}")
        else: self.assertRegex(painted, r"\x1b\[(?:[0-9]+;)*7(?:;[0-9]+)*m\}")
        self.assertNotIn(f"65;{column};{row}M", process.normalized_text)
        mark = process.output_mark()
        process.wait_for_text(" · / search", after=mark)
        self.assertNotRegex(process.text_after(mark), r"\x1b\[(?:[0-9]+;)*4(?:;[0-9]+)*m")
        mark = process.output_mark()
        query = b"wrong\x15" + "개요".encode() if edit_query else "개요".encode()
        process.send_bytes(b"/" + query[:-1])
        time.sleep(0.6)  # An idle poll must preserve the incomplete final UTF-8 character.
        process.send_bytes(query[-1:] + b"\nn")
        process.wait_for_text("Occurrence 2/14", after=mark)
        process.wait_for_text(" · / search", after=mark)
        # Wait for the final selected-match frame, not an earlier search frame.
        selected = process.normalized_bytes.rfind("Occurrence 2/14".encode("utf-8"))
        process.wait_for_text(" · / search", after=selected)
        captured = process.normalized_text
        footer = captured.rfind(" · / search")
        active = captured[:footer + len(" · / search")].rsplit("\x1b[1;1H\x1b[2K", 1)[1]
        self.assertIn('"content": "개요 ⟦개요⟧ 0"', active)
        self.assertIn("Search: '개요'", active)
        for draft, prompt in ((b"/JKdraft", "Query: 개요JKdraft│"), (b"g999", "Source line: 999│")):
            mark = process.output_mark()
            process.send_bytes(draft)
            process.wait_for_text(prompt, after=mark)
            self.assertFalse(termios.tcgetattr(process.master_fd)[3] & termios.ICANON)
            mark = process.output_mark()
            process.send_bytes(b"\x1b")
            process.wait_for_text("\x1b[1;1H\x1b[2K" + active, after=mark)
        mark = process.output_mark()
        process.send_bytes(b"n")
        process.wait_for_text("Occurrence 3/14", after=mark)
        process.send_bytes(b"q\x1b[<65;8;8M\x1b[<0;8;8mafter-viewer\n")
        process.wait_for_text("AFTER_VIEWER=after-viewer")
        process.wait_for_text("native> ", readiness=lambda: termios.tcgetattr(process.master_fd) == process.original_terminal_attributes)
        self.assertEqual(termios.tcgetattr(process.master_fd), process.original_terminal_attributes)
        mark = process.output_mark()
        process.send_line("opaque-native-input")
        process.wait_for_text("story[lobby]> ", after=mark)
        assert_accepted_message_retained_once()
        self.assertFalse(termios.tcgetattr(process.master_fd)[3] & termios.ECHO)
        process.send_line("\x1b[17~\x1b[H\x1bafter-native")
        process.wait_for_text("shell> ")
        assert_accepted_message_retained_once(managed=False)
        self.assertTrue(termios.tcgetattr(process.master_fd)[3] & termios.ICANON)
        process.send_line("after-view")
        process.wait_for_text("SHELL_VALUE=after-view")
        self.assertEqual(process.wait_for_exit(), 0, process.normalized_text)
        self.assertIn("SOURCE_UNCHANGED=True", process.normalized_text)
        self.assertIn("NATIVE_VALUE=opaque-native-input", process.normalized_text)
        self.assertNotIn("U0015", process.normalized_text)
        self.assertEqual(process.raw_bytes.count(b"\x1b[?1049h"), 4)
        self.assertEqual(process.raw_bytes.count(b"\x1b[?1049l"), 4)
        self.assertEqual(process.raw_bytes.count(b"\x1b[?1006h\x1b[?1000h"), 1)
        self.assertEqual(process.raw_bytes.count(b"\x1b[?1000l\x1b[?1006l"), 1)
        self.assertNotIn(b"65;8;8M", process.raw_bytes)
        self.assertEqual(process.final_terminal_attributes, process.original_terminal_attributes)
        self.assertEqual(_durable_tree(self.workspace.root), before)
        self.assertFalse(self.provider_log.exists())



























































    def _exercise_markdown_editor_pty(self) -> None:
        from hashlib import sha256

        outline = (
            "## Plot Progression\r\n가나다라 A sequence.\r\n## Conflict\r\nA risk.\r\n"
            "## Ending\r\nA result.\r\n## Required Setup\r\nAn opening.\r\n"
            "## Evidence\r\nAn outline.\r\n"
        )
        edited = outline.replace("가나다라", "가나마다라")
        question = "가나마다라?"
        source = _WRITING_WAIT_GATE + f"OUTLINE = {outline!r}\nEDITED = {edited!r}\nQUESTION = {question!r}\n" + r"""
import os, sys
from terminal_markdown_editor import Advice, SourceScope
from story_writing_agents.agents import PLOT_ARCHITECT
from story_writing_agents.interactive_terminal import InteractiveExternalViewer, MenuTheme, build_stream_terminal
from story_writing_agents.writing_advisory_history import AdvisoryHistoryTurn
from story_writing_agents.writing_artifacts import ArtifactLineRange, ArtifactReference
from story_writing_agents.writing_commands import (
    AskSpecialist, AuthoringTarget, CommandInspection, CommandResult, CommandStatus,
    DocumentRevision, OpenDocument, ReviewDocument, SaveDocument, WritingCommandSession,
    WarningCode, WritingWarning,
)
from story_writing_agents.writing_editor import WritingEditor

PATH = AuthoringTarget.GLOBAL_OUTLINE.value
SOURCE = ArtifactReference(PATH, ArtifactLineRange(1, 3))

class Host:
    def __init__(self):
        self.document = DocumentRevision(PATH, OUTLINE)
        self.opened = {}
        self.advice = {}
        self.actions = []

    def inspect(self, command):
        if os.environ.get("STORY_TEST_INLINE_ADVICE") and isinstance(command.arguments, AskSpecialist):
            hold_writing_operation("ask")
            warnings = (WritingWarning(WarningCode.MISSING_EVIDENCE, PATH, self.document.sha256),)
            return CommandInspection("head", "editor-fixture", documents=(self.document,), warnings=warnings)
        return CommandInspection("head", "editor-fixture", documents=(self.document,))

    def execute(self, command, inspected):
        args = command.arguments
        self.actions.append(type(args).__name__)
        if isinstance(args, OpenDocument):
            self.opened[command.request_id] = self.document
        elif isinstance(args, AskSpecialist):
            hold_writing_operation("ignore")
            assert (args.agent_id, args.question, args.sources) == (PLOT_ARCHITECT, QUESTION, (SOURCE,))
            self.advice[command.request_id] = Advice("Fixture answer", "Plot Architect")
        elif isinstance(args, ReviewDocument):
            hold_writing_operation("review")
            ranged = self.actions.count("ReviewDocument") == 2
            assert (args.target, args.expected_sha256, args.sources) == (
                SOURCE if ranged else ArtifactReference(PATH), self.document.sha256, (SOURCE,),
            )
            assert self.document.text == OUTLINE
            self.advice[command.request_id] = Advice(
                "Fixture range review" if ranged else "Fixture review", args.agent_id,
                citations=(SourceScope(PATH, 1, 3, self.document.sha256),),
            )
        elif isinstance(args, SaveDocument):
            assert args.expected_sha256 == self.document.sha256 and args.buffer == EDITED
            self.document = DocumentRevision(args.path, args.buffer)
        return CommandResult(CommandStatus.COMPLETED, command.request_id)

    def manuscripts(self):
        return ("manuscript/part-01/해무-속의-마지막-항로-기록.md",)

    def available_references(self):
        return (SOURCE,)

    def opened_document(self, request_id):
        return self.opened.get(request_id)

    def advice_for(self, request_id):
        return self.advice.get(request_id)

host = Host()
terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
editor = WritingEditor(
    WritingCommandSession("session", "worktree", host), host, OpenDocument(AuthoringTarget.GLOBAL_OUTLINE),
)
revision = host.document.sha256
turn = AdvisoryHistoryTurn("fixture-turn", {"question": QUESTION}, {
    "text": "Recorded fixture answer",
    "read_sources": [
        {"path": PATH, "line_range": [1, 3], "sha256": revision, "cited": True},
        {"path": AuthoringTarget.NARRATIVE_RULES.value, "line_range": None, "sha256": revision, "cited": False},
    ],
})
outline_receipt = f"{SourceScope(PATH, 1, 3).label} · rev {revision}"
rules_receipt = f"{SourceScope(AuthoringTarget.NARRATIVE_RULES.value).label} · rev {revision}"
assert editor._conversation_history(host, (turn,), None).splitlines() == [
    "Follow-up", QUESTION, "Recorded fixture answer", "Read sources", outline_receipt, rules_receipt,
    "Cited evidence", outline_receipt,
]
theme = MenuTheme.LIGHT if os.environ.get("STORY_TEST_INLINE_ADVICE") else None
editor.open(terminal, theme=theme)
assert editor.session.text == EDITED and not editor.session.dirty
assert editor.session.revision == host.document.sha256
assert editor.session.advice.text == "Fixture range review"
assert host.actions == ["OpenDocument", "AskSpecialist", "ReviewDocument", "ReviewDocument", "SaveDocument"]
print("EDITOR_PTY_RESTORED", flush=True)
if theme is not None:
    sys.exit(0)

def legacy(view):
    view.present("EDITOR_LEGACY_VIEW")
    assert view.read_event() == "key\tunknown_escape"
    assert view.read_event() == "text\tq"

InteractiveExternalViewer(terminal).open(legacy)
print("EDITOR_LEGACY_RESTORED", flush=True)
"""
        probe = self._spawn_python(source, environment_overrides={"TERM": "xterm-256color"}, terminal_columns=38)

        def send_expect(keys: bytes, expected: str, *, fresh: bool = False) -> None:
            after = probe.output_mark() if fresh else 0
            probe.send_bytes(keys)
            probe.wait_for_text(expected, after=after)

        try:
            probe.resize(38, 22)
            probe.wait_for_text("Saved · rev " + sha256(outline.encode("utf-8")).hexdigest()[:12])
            mark = probe.output_mark()
            probe.send_bytes(b"\x1b[B\x1b[C\x1b[C")
            probe.wait_for_text("가나 다라 A sequence.", after=mark,
                                readiness=lambda: "\x1b[3;9H" in probe.text_after(mark))
            mark = probe.output_mark()
            probe.send_text("마")
            probe.wait_for_text("가나마 다라 A sequence.", after=mark,
                                readiness=lambda: "\x1b[3;11H" in probe.text_after(mark))
            mark = probe.output_mark()
            probe.resize(40, 18)
            probe.wait_for_text("가나마 다라 A sequence.", after=mark,
                                readiness=lambda: "\x1b[3;11H" in probe.text_after(mark))
            send_expect(b"\x1b[17~", "Reference sources")
            send_expect(b" \r\x1bOS", "Ask specialist")
            mark = probe.output_mark()
            probe.send_text("가나다라?")
            probe.send_bytes(b"\x01\x1b[C\x1b[C")
            probe.wait_for_text("> 가나 다라?", after=mark)
            probe.send_text("마")
            send_expect(b"\r\x1b[18~", "Fixture answer")
            send_expect(b"\x1b", "A sequence.", fresh=True)
            send_expect(b"\x1b[15~", "Review saved document", fresh=True)
            send_expect(b"\r\x1b[18~", "Fixture review")
            send_expect(b"\x1b", "A sequence.", fresh=True)
            send_expect(b"\x1b[15~", "Review saved document", fresh=True)
            send_expect(b"\x1b[B\r1-999\r", "Enter a range within")
            send_expect(b"\x01\x1b[C\x1b[C\x0b3\r\x1b[18~", "Fixture range review")
            send_expect(b"\x1b", "A sequence.", fresh=True)
            send_expect(b"\x1b[20~", "Saved · rev " + sha256(edited.encode("utf-8")).hexdigest()[:12])
            probe.send_interrupt()
            probe.wait_for_text("EDITOR_PTY_RESTORED")
            probe.wait_for_text("EDITOR_LEGACY_VIEW")
            send_expect(b"\x1bOQq", "EDITOR_LEGACY_RESTORED")
            self.assertEqual(probe.wait_for_exit(), 0)
            before, after = probe.original_terminal_attributes, probe.final_terminal_attributes
            self.assertEqual((after[:3], after[4:]), (before[:3], before[4:]))
            self.assertIn(before[3] ^ after[3], (0, getattr(termios, "PENDIN", 0)))
            self.assertEqual(probe.raw_bytes.count(b"\x1b[?1049h"), 2)
            self.assertEqual(probe.raw_bytes.count(b"\x1b[?1049l"), 2)
            self.assertFalse(self.provider_log.exists())
        finally:
            probe.close()

        gate = self.temporary_root / "editor-wait"
        probe = self._spawn_python(source, environment_overrides={
            "TERM": "xterm-256color", "STORY_TEST_INLINE_ADVICE": "1",
            "STORY_TEST_WRITING_WAIT_GATE": str(gate),
        }, terminal_columns=112)

        def inline(keys: bytes, expected: str) -> None:
            mark = probe.output_mark()
            probe.send_bytes(keys)
            self.assertNotRegex(probe.wait_for_text(expected, after=mark), r"\x1b\[\?1049[hl]")

        try:
            probe.wait_for_text("A sequence.")
            probe.wait_for_text("해무 속의")
            _, _, _, inline_rows = self._v3_pty_controls(probe)
            korean_row = next(line for line in inline_rows() if "해 무" in line[:24])
            self.assertIn("…", korean_row[4:21])
            self.assertEqual(korean_row[21:24], "<5>")
            probe.send_bytes(b"\x1b[B\x1b[C\x1b[C")
            inline("마".encode(), "가나마 다라 A sequence.")
            inline(b"\x1bOS", "Ask a specialist")
            probe.send_text("가나다라?")
            probe.send_bytes(b"\x01\x1b[C\x1b[C")
            inline("마".encode(), "가나마 다라?")
            inline(b"\x1b[17~", "0 selected")
            inline(b"1", "1 selected")
            inline(b"\x1b[20~", "가나마 다라?")
            for step, result in (("ask", "Ignore once"), ("ignore", "Fixture answer")):
                started = self._observe_writing_wait(
                    probe, gate, step, "Waiting for advice", lambda: probe.send_bytes(b"\x1b[20~"),
                    inline_rows, backdrop="Story / Global outline", during=b"\x1b[20~" if step == "ask" else b"",
                )
                self.assertNotRegex(probe.wait_for_text(result, after=started), r"\x1b\[\?1049[hl]")
                self.assertNotIn("Waiting for advice", "\n".join(inline_rows()))
            inline(b"\x1b", "<F4>")
            inline(b"\x1b[13~", "Select a specialist")
            inline(b"2", "Character Custodian")
            probe.wait_for_text("Latest · Plot", readiness=lambda: any(row[86:].strip(" │") == "Latest · Plot" for row in inline_rows()))
            inline(b"\x1b[13~", "Select a specialist")
            inline(b"1", "<F4>")
            inline(b"\x1b[15~", "Entire saved file")
            inline(b"\x1b[20~", "Saved revision")
            before_resize = probe.output_mark()
            probe.resize(38, 12)
            compact_wait, _, _, compact_rows = self._v3_pty_controls(probe, columns=38, height=12)
            compact_wait("Saved revision", after=before_resize)
            started = self._observe_writing_wait(
                probe, gate, "review", "Waiting for advice", lambda: probe.send_bytes(b"\x1b[20~"),
                compact_rows, backdrop="Story / Global outline",
            )
            self.assertNotRegex(probe.wait_for_text("Fixture review", after=started), r"\x1b\[\?1049[hl]")
            self.assertNotIn("Waiting for advice", "\n".join(compact_rows()))
            probe.resize(112)
            inline(b"\x1b", "<F4>")
            inline(b"\x1b[15~", "Entire saved file")
            inline(b"2", "Lines:")
            inline(b"1-999", "Select a valid,")
            probe.send_bytes(_mouse_report(35, 108, 22) + _mouse_report(0, 108, 22) + _mouse_report(0, 108, 22, "m"))
            probe.send_bytes(b"\x1b[20~")
            inline(b"\x151-3\x1b[20~", "Saved revision")
            inline(b"\x1b[20~", "Fixture range review")
            inline(b"\x1b", "<F4>")
            inline(b"\x1b[20~", "Saved")
            probe.send_bytes(b"\x11")
            probe.wait_for_text("EDITOR_PTY_RESTORED")
            self._assert_v3_pty_restored(probe)
            self.assertEqual(probe.raw_bytes.count(b"\x1b[?1049h"), 2)
            self.assertEqual(probe.raw_bytes.count(b"\x1b[?1049l"), 2)
        finally:
            probe.close()

    def _v3_pty_controls(self, process: PtyCliProcess, *, columns: int = 112, height: int = 24):
        from tests._external_view_support import PortableTerminalScreen

        def rows() -> list[str]:
            screen = PortableTerminalScreen(width=columns, height=height)
            stream = process.normalized_text
            entered = stream.rfind("\x1b[?1049h")
            left = stream.rfind("\x1b[?1049l")
            if 0 <= entered < left:
                return [" " * columns for _ in range(height)]
            if entered > left:
                stream = stream[entered:]
            screen.write(re.sub(r"\x1b(?:\[[056] q|\](?:12;#[0-9A-Fa-f]{6}|112)\x07)", "", stream))
            return ["".join(row) for row in screen.screen]

        def cell_text(text: str) -> str:
            # PortableTerminalScreen stores a spacer in each wide character's second cell.
            return "".join(character + (" " if unicodedata.east_asian_width(character) in "WF" else "")
                           for character in text)

        def wait(expected: str, *, after: int = 0) -> str:
            expected_cells = cell_text(expected)
            wide = columns >= 74 and height >= 23
            width, count, segment = (44, 7, 12) if wide else (32, 6, 8)
            left, top = (columns - width) // 2, (height - count) // 2
            border = "┌" + "─" * (width - 2) + "┐"

            def controls_ready() -> bool:
                frame = rows()
                pending = frame[top][left:left + width] == border and (
                    "━" * segment in frame[top + count - 2][left + 2:left + width - 2]
                )
                return not pending and any(expected_cells in row for row in frame)

            return process.wait_for_text(expected, after=after, readiness=controls_ready)

        def select(event: bytes, expected: str) -> str:
            mark = process.output_mark()
            process.send_bytes(event)
            return wait(expected, after=mark)

        def click(label: str, expected: str | None = None, *, hold: float = 0) -> str:
            wait(label)
            frame = rows()
            label_cells = cell_text(label)
            locations = [(row.index(label_cells) + 1, index) for index, row in enumerate(frame, 1) if label_cells in row]
            self.assertEqual(len(locations), 1, frame)
            column, row = locations[0]
            press, release = _mouse_report(0, column, row), _mouse_report(0, column, row, "m")
            if hold and expected is None:
                process.send_bytes(press)
                time.sleep(hold)
                process.send_bytes(release)
                return ""
            event = press + release
            if expected is None:
                process.send_bytes(event)
                return ""
            return select(event, expected)

        return wait, select, click, rows

    def _resume_writing_editor(self, process, send, wait, expected="<Ctrl+S>") -> str:
        """Wait for the native caret and editor repaint after a retained loading frame."""
        mark = process.output_mark()
        send()
        caret = b"\x1b[5 q"
        process.wait_for_text(caret.decode("ascii"), after=mark)
        ready = process.normalized_bytes.index(caret, mark)
        process.wait_for_text("Story / v3-writing", after=ready)
        wait(expected, after=ready)
        return process.text_after(mark)

    def _observe_writing_wait(
        self, process: PtyCliProcess, gate: Path, operation: str, caption: str,
        send: Callable[[], object], rows: Callable[[], list[str]], *, backdrop: str, animated: bool = False,
        during: bytes = b"", advancing: bool = False,
    ) -> int:
        entered = gate.with_suffix(".started")
        entered.unlink(missing_ok=True)
        gate.write_text(operation, encoding="utf-8")
        mark = process.output_mark()

        def progress_bar() -> str | None:
            frame = rows()
            columns, lines = len(frame[0]), len(frame)
            width, height, segment = (32, 6, 8) if columns == 38 else (44, 7, 12)
            left, top = (columns - width) // 2, (lines - height) // 2
            panel = [row[left:left + width] for row in frame[top:top + height]]
            track = panel[-2][2:-2]
            title = panel[1][2:-2].strip()
            advice_wait = caption in {"Waiting for advice", "Reasoning observed"}
            if advice_wait and not re.fullmatch(r"\d+:\d{2} · " + re.escape(caption), title):
                return None
            if advancing and not re.match(r"(?:[1-9]\d*:\d{2}|0:(?!00)\d{2}) · ", title):
                return None
            if (
                backdrop in frame[0]
                and panel[0] == "┌" + "─" * (width - 2) + "┐"
                and panel[-1] == "└" + "─" * (width - 2) + "┘"
                and caption in panel[1]
                and re.fullmatch(rf"─*━{{{segment}}}─*", track)
            ):
                return track
            return None

        try:
            send()
            process.wait_for_text(caption, after=mark, readiness=lambda: entered.exists() and progress_bar() is not None)
            if animated:
                first = progress_bar()
                process.wait_for_text(caption, after=mark, readiness=lambda: progress_bar() not in (None, first))
            if len(rows()[0]) == 38:
                self.assertFalse(set(_ANSI_SGR_BYTES.findall(process.normalized_bytes[mark:])) - {b"\x1b[0m"})
            if during:
                process.send_bytes(during)
        finally:
            gate.unlink(missing_ok=True)
        return mark

    def _assert_v3_pty_restored(self, process: PtyCliProcess) -> None:
        self.assertEqual(process.wait_for_exit(), 0, process.normalized_text)
        assert termios is not None
        before, after = process.original_terminal_attributes, process.final_terminal_attributes
        self.assertEqual((after[:3], after[4:]), (before[:3], before[4:]))
        self.assertIn(before[3] ^ after[3], (0, getattr(termios, "PENDIN", 0)))
        self.assertRegex(b"".join(re.findall(rb"\x1b\[\?1006([hl])", process.raw_bytes)), rb"\Al*(?:hl+)+\Z")

    def _exercise_document_rail(self, process: PtyCliProcess, first_path: Path, last_path: Path, gate: Path) -> None:
        process.resize(100, 30)
        _wait, select, _click, rows = self._v3_pty_controls(process, columns=100, height=30)
        process.wait_for_text("", readiness=lambda: "UTF-8" in rows()[29])

        def mouse_click(column, row):
            return _mouse_report(0, column, row) + _mouse_report(0, column, row, "m")

        def ask_feedback(report, marker):
            mark = process.output_mark()
            process.send_bytes(report)
            process.wait_for_text("", after=mark, readiness=lambda: (
                process.output_mark() > mark and rows()[13][75] == marker
            ))
            self.assertIn("123ABC", "\n".join(rows()))
            self.assertNotIn("Ask a specialist", "\n".join(rows()))

        # Coordinates are one-based physical cells of the approved 100×30 frame.
        ask_feedback(_mouse_report(35, 76, 13), "+")
        ask_feedback(_mouse_report(0, 76, 13), "!")
        ask_feedback(_mouse_report(32, 83, 13) + _mouse_report(0, 83, 13, "m"), " ")
        select(mouse_click(83, 13) + mouse_click(76, 13), "Ask a specialist")
        select(b"round trip?\x1b[17~", "Select saved files")
        select(b"\x1b", "round trip?")
        back_key = rows()[27].rindex("<Esc>") + 1
        process.send_bytes(_mouse_report(0, back_key, 28))
        time.sleep(0.55)  # Keep this form press across a real idle interval.
        select(_mouse_report(0, back_key, 28, "m"), "<F4>")
        self.assertNotIn("round trip?", "\n".join(rows()))

        # Moving the list reveals the last duplicate without changing the document.
        def duplicate_key(line):
            match = re.search(r"same opening[^<]*<([0-9A-Z])>", line[:24], re.IGNORECASE)
            self.assertIsNotNone(match, line)
            return match[1].encode()

        first_key = duplicate_key(rows()[16])
        wheel = _mouse_report(65, 10, 19)
        select(wheel * 3, "4–7 of 8 manuscripts")
        self.assertNotIn("Part 02", rows()[20][:24])
        select(wheel, "5–8 of 8 manuscripts")
        sheet = rows()
        self.assertIn("Global outline", sheet[-1])
        group = next(i for i, line in enumerate(sheet) if "Part 02" in line[:24])
        last_key = duplicate_key(sheet[group + 1])
        mark = self._observe_writing_wait(
            process, gate, "document", "Opening document", lambda: process.send_bytes(mouse_click(24, group + 2)), rows,
            backdrop="Story / v3-writing",
        )
        _wait("[Ignore once] <1>", after=mark)
        self.assertNotIn("Opening document", "\n".join(rows()))
        select(b"1", "SECOND-COPY")
        select(b"\x18", "Delete manuscript")
        self.assertIn("Rename manuscript", "\n".join(rows()))
        process.send_bytes(b"\x18")
        process.wait_for_text("", readiness=lambda: not any("Delete manuscript" in line for line in rows()))
        select(b"\x01DRAFT!", "DRAFT! SECOND-COPY")
        select(b"\x18", "Esc close")
        self.assertNotRegex("\n".join(rows()), r"(?:Rename|Delete) manuscript")
        select(b"\x07", "Manuscript")
        select(b"5", "Esc back")
        select(b"\x1b", "Esc close")
        select(b"5\x1b[H\r", "FIRST-COPY")
        select(b"\x1b[Z\x1b[6~" + last_key, "DRAFT! SECOND-COPY")
        select(b"\x7f" * 6, "SECOND-COPY")
        process.wait_for_text("", readiness=lambda: "Saved" in rows()[0])
        self.assertNotIn("DRAFT!", "\n".join(rows()))
        self.assertEqual((first_path.read_bytes(), last_path.read_bytes()), (b"FIRST-COPY\n", "SECOND-COPY 한글\n".encode()))
        select(b"\x1b[Z\x1b[5~" + first_key, "FIRST-COPY")
        select(mouse_click(2, 9), "123ABC")

        # A release after a resize must not activate a button in the new layout.
        ask_feedback(_mouse_report(0, 76, 13), "!")
        process.resize(38, 12)
        compact_wait, compact_select, compact_click, compact_rows = self._v3_pty_controls(process, columns=38, height=12)
        compact_wait("Show advice")
        compact_wait("[Save] <Ctrl+S>")
        closed = compact_rows()
        self.assertRegex(closed[4], r"^┌─Documents · .* <Shift\+Tab>┐")
        self.assertTrue(all(line[0] == line[36] == "│" for line in closed[5:10]))
        self.assertEqual(closed[9][2:17], "[Save] <Ctrl+S>")
        self.assertEqual(closed[10][:37], "├" + "─" * 35 + "┤")
        self.assertRegex(closed[11], r"^└─\[ Close editor +<Ctrl\+Q> \]─+┘")
        compact_select(_mouse_report(0, 2, 3, "m") + b"\x1bOQ", "Esc close")
        process.send_bytes(b"\x1bOQ")
        process.wait_for_text("", readiness=lambda: not any("Esc close" in line for line in compact_rows()))
        compact_select(b"\x1b[Z", "CORE DOCUMENTS")
        self.assertIn("123ABC", compact_rows()[1])
        compact_select(mouse_click(35, 11), "<PgUp>")
        process.wait_for_text("", readiness=lambda: re.search(r"Back +<Esc>", compact_rows()[10]))
        middle = compact_rows()
        self.assertRegex(middle[2], r"^┌─Documents─+\[ Back +<Esc> \]─┐")
        self.assertEqual(middle[11][:37], "└" + "─" * 35 + "┘")
        self.assertRegex(middle[9], r"^│ \[Previous +<PgUp>\] +\[Next +<PgDn>\] │")
        self.assertRegex(middle[10], r"^│ \[ Back +<Esc> \] │")
        compact_select(b"\x1b[6~", "Previous page")
        process.wait_for_text("", readiness=lambda: "<PgUp>" in compact_rows()[10])
        final = compact_rows()
        self.assertIn("Part 02", "\n".join(final))
        self.assertRegex(final[10], r"^│ \[ Previous page +<PgUp> \] │")
        self.assertNotIn("<PgDn>", "\n".join(final))
        self.assertIn("123ABC", final[1])
        compact_select(mouse_click(3, 11), "<PgDn>")
        compact_select(mouse_click(35, 11), "Show advice")
        compact_click("<Shift+Tab>", "CORE DOCUMENTS")
        compact_select(b"\x1b", "Show advice")
        compact_select(b"\x1b[18~", "Review saved")
        self.assertIn("123ABC", compact_rows()[1])
        advice = compact_rows()
        self.assertEqual((advice[2][:2], advice[2][35:37], advice[11][:37]),
                         ("┌─", "─┐", "└" + "─" * 35 + "┘"))
        self.assertTrue(advice[4].startswith("│ [Ask  <F4>]  [Review saved  <F5>] │"))
        compact_select(mouse_click(14, 5) + mouse_click(3, 5), "Ask a specialist")
        self.assertIn("123ABC", compact_rows()[1])
        compact_select(b"\x1b", "Review saved")
        compact_select(b"\x1b", "Show advice")
        process.resize(112)

    def _exercise_advice_docking(self, process: PtyCliProcess, document: Path) -> None:
        """Move and resize an open Advice form while its two drafts stay live."""
        mark = process.output_mark()
        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)
        wait("UTF-8", after=mark)
        saved = document.read_bytes()
        provider_records = self._provider_records()
        manuscript = "DOCK-MANUSCRIPT "
        question = "dock question?"
        select(b"\x01" + manuscript.encode(), manuscript.rstrip())
        select(b"\x1bOS", "Ask a specialist")
        select(question.encode(), question)
        select(b"\x1b[17~", "0 selected")
        select(b"1", "1 selected")
        select(b"\x1b[20~", question)

        dock_faces = {"Right": "[◨▾]", "Left": "[◧▾]", "Bottom": "[⬓▾]"}

        def open_position(current: str, *, keyboard: bool = False) -> None:
            if keyboard:
                select(b"\x10", "Bottom")
            else:
                click(dock_faces[current], "Bottom")
            self.assertRegex("\n".join(rows()), rf"\*\s+{current}\b")

        def choose_position(current: str, target: str) -> None:
            open_position(current)
            click(f" {target} ")

        def drag(start: tuple[int, int], end: tuple[int, int]) -> None:
            process.send_bytes(_mouse_report(0, *start) + _mouse_report(32, *end) + _mouse_report(0, *end, "m"))

        def left_at(column: int) -> bool:
            frame = rows()
            divider = column - 1
            return (frame[9][divider] == "│" and any(question in row[25:divider] for row in frame)
                    and any(manuscript in row[column:] for row in frame))

        def bottom_at(row: int) -> bool:
            frame = rows()
            return (frame[row - 1][30] == "─" and any(question in line[25:] for line in frame[row:])
                    and any(manuscript in line[25:] for line in frame[:row - 1]))

        open_position("Right", keyboard=True)
        process.send_bytes(b"\x1b[B")
        process.wait_for_text("", readiness=lambda: any(re.search(r">\s+Left\b", line) for line in rows()))
        process.send_bytes(b"\x1b")
        process.wait_for_text("", readiness=lambda: not any(" Bottom " in line for line in rows()))
        self.assertTrue(any(dock_faces["Right"] in line for line in rows()))
        choose_position("Right", "Left")
        process.wait_for_text("", readiness=lambda: left_at(51))
        drag((51, 10), (55, 10))
        process.wait_for_text("", readiness=lambda: left_at(55))
        open_position("Left", keyboard=True)
        process.send_bytes(b"\x1b[B\r")
        process.wait_for_text("", readiness=lambda: bottom_at(18))
        select(b"\x12", "Resize Advice")
        self.assertNotRegex("\n".join(rows()), r"\bAdvice (Right|Left|Bottom)\b")
        click("Resize Advice")
        wait("↑/↓ height")
        process.send_bytes(b"\x1b[A" * 3 + b"\r")
        process.wait_for_text("", readiness=lambda: bottom_at(15))
        drag((31, 15), (31, 7))
        process.wait_for_text("", readiness=lambda: bottom_at(13))
        drag((31, 13), (31, 15))
        process.wait_for_text("", readiness=lambda: bottom_at(15))

        mark = process.output_mark()
        process.resize(38, 12)
        compact_wait, compact_select, _, compact_rows = self._v3_pty_controls(process, columns=38, height=12)
        compact_wait(question, after=mark)
        self.assertTrue(compact_rows()[2].startswith("┌─"))
        self.assertFalse(any(face in "\n".join(compact_rows()) for face in dock_faces.values()))
        compact_select(b"\x1b[17~", "1 selected")
        compact_select(b"\x1b", question)
        mark = process.output_mark()
        process.resize(100, 30)
        wait(question, after=mark)
        process.wait_for_text("", readiness=lambda: bottom_at(15))
        select(b"\x1b[18~", "Show advice")
        self.assertNotIn(question, "\n".join(rows()))
        process.send_bytes(b"\x1b[18~")
        process.wait_for_text("", readiness=lambda: bottom_at(15))
        choose_position("Bottom", "Left")
        process.wait_for_text("", readiness=lambda: left_at(55))
        choose_position("Left", "Right")
        process.wait_for_text("", readiness=lambda: any(question in line[70:] for line in rows()))
        self.assertEqual(document.read_bytes(), saved)
        self.assertEqual(self._provider_records(), provider_records)
        select(b"\x1b", "<F4>")
        choose_position("Right", "Left")
        process.wait_for_text("", readiness=lambda: re.search(r"Codex +Not checked", rows()[27][25:54]))
        choose_position("Left", "Bottom")
        process.wait_for_text("", readiness=lambda: "Plot Architect" in rows()[18][25:49]
                              and "<F3>" in rows()[19][25:49])
        choose_position("Bottom", "Right")
        select(b"\x7f" * len(manuscript), "Saved")
        process.resize(112)

    def _exercise_writing_controls_pty(self) -> None:
        """Use visible v3 controls for Settings, editing, Save and exact selected Commit."""
        import asyncio
        from hashlib import sha256

        from story_writing_agents.agents import PLOT_ARCHITECT
        from story_writing_agents.writing_commands import CommandStatus, SaveDocument
        from story_writing_agents.writing_session import WritingSession
        from story_writing_agents.workspace.session_resources import require_ready_session_resources

        root = (self.temporary_root / "v3-writing").resolve()
        config = self.temporary_root / "v3-appearance-config"
        gate = self.temporary_root / "writing-transition"
        catalog_log = self.temporary_root / "writing-catalog.jsonl"
        preference = config / "story-writing-agents" / "appearance"
        lobby = "Workspace lobby"
        editor_ready = "<Ctrl+S>"
        review_outline = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n\n"
            "## 주제 및 기획 의도\n\nWalk slowly.\n\n"
            "## 경험 또는 관찰\n\nBread scent.\n\n"
            "## 성찰\n\nAwareness grew.\n"
        )
        structured_outline = (
            "# 전체 개요\n\n- 기본 조합: 에세이\n- 개요 형식: 구조화 1\n\n"
            "## 주제 및 창작 의도\n\n- 핵심 주제: Everyday attention.\n\n"
            "## 경험 및 관찰\n\n### 산책\n\n- 대상 및 상황: Morning walk.\n- 주목한 내용: Bread scent. Detailed step order.\n\n"
            "## 사유 및 성찰\n\n- 중심 생각: Awareness grew.\n- 경험·관찰과의 연결: Notice familiar details.\n"
        )

        transition_source = _WRITING_WAIT_GATE + """
import asyncio
from story_writing_agents import writing_session as writing_session_module
from story_writing_agents.agents import LEAD_ORCHESTRATOR, PLOT_ARCHITECT
from story_writing_agents.cli import main
from story_writing_agents.errors import AdvisoryResponseTimeout
from story_writing_agents.writing_advice import AdviceMessage, AdvicePurpose, WritingAdviceService
from story_writing_agents.writing_editor import WritingEditor
from story_writing_agents.writing_outline_session_state import OutlineSessionState
from story_writing_agents.writing_request_progress import mark_request_accepted, reasoning_activity_observer, request_progress_observer
from story_writing_agents.writing_session import WritingSession

attach, editor_event = WritingSession.__init__, WritingEditor.handle
persist_outline = OutlineSessionState._persist
def fixture_checkpoint(self, access, record):
    gate = Path(os.environ["STORY_TEST_WRITING_WAIT_GATE"])
    try:
        fail = gate.read_text() == "outline-checkpoint-failure"
    except FileNotFoundError:
        fail = False
    if fail:
        raise OSError("Fixture checkpoint unavailable.")
    return persist_outline(self, access, record)

def delayed_attach(self, *args, **kwargs):
    hold_writing_operation("attach")
    attach(self, *args, **kwargs)
def delayed_event(self, event):
    if isinstance(event, self._api.ChangeMode):
        hold_writing_operation("document")
    return editor_event(self, event)
async def fixture_explain(self, _warnings, **_):
    # This local UI fixture uses the real warning decision and synthetic wording.
    assert self._bindings[LEAD_ORCHESTRATOR].timeout_seconds == 173
    return AdviceMessage(LEAD_ORCHESTRATOR, AdvicePurpose.WORKFLOW_ADVICE, "Review the writing prerequisites.")

async def fixture_advise(self, arguments, *, observer=None, **_):
    binding = self._bindings[arguments.agent_id]
    limit = binding.timeout_seconds
    assert limit == 173
    if arguments.agent_id == PLOT_ARCHITECT:
        assert (binding.provider, binding.model, binding.effort) == ("codex", "gpt-pty", "low")
    gate = Path(os.environ["STORY_TEST_WRITING_WAIT_GATE"])
    with gate.with_suffix(".requests").open("a", encoding="utf-8") as log:
        log.write(arguments.question + "\\n")
    if arguments.question == "Deadline probe":
        raise AdvisoryResponseTimeout(limit)
    if arguments.question == "Archive probe":
        deadline = time.monotonic() + 30
        if gate.exists() and gate.read_text() == "advice-history":
            gate.with_suffix(".started").touch()
            while gate.exists() and not gate.with_suffix(".accepted").exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError("The parent did not acknowledge the sending frame.")
                await asyncio.sleep(.02)
        mark_request_accepted()
        reasoning_activity_observer()()
        request_progress_observer().append_reasoning_summary("Advice summary")
        while gate.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError("The parent did not release the waiting frame.")
            await asyncio.sleep(.02)
    else:
        mark_request_accepted()
    reply = "Independent reply" if arguments.question == "Independent question" else "Stored advice"
    if observer is not None:
        if arguments.question == "Archive probe":
            observer("instructions", {"text": "Role instructions supplied", "inherited": False})
        observer("turn_submit_attempt", {})
        observer("prompt", {"text": arguments.question})
        observer("turn_started", {"turn_id": "fixture-turn"})
        observer("thread_configuration", {"source": "thread/start", "thread_id": "fixture-thread", "model": "model-seen"})
        observer("model_rerouted", {"source": "model/rerouted", "thread_id": "fixture-thread", "turn_id": "fixture-turn",
                                   "from_model": "model-seen", "to_model": "fallback"})
        if arguments.question == "Archive probe":
            observer("agent_message_delta", {"item_id": "answer", "text": '{"message":', "partial": True})
            observer("agent_message_delta", {"item_id": "answer", "text": '"Stored advice"}', "partial": True})
            observer("raw_response", {"item_id": "answer", "text": '{"message":"Stored advice"}'})
            observer("agent_message_delta", {"item_id": "partial", "text": '{"message":"Partial sketch","unfinished":[1,', "partial": True})
            observer("agent_message_delta", {"item_id": "partial", "text": '"two', "partial": True})
        else:
            observer("raw_response", {"text": reply})
        observer("recording_error", {"stage": "copy", "kind": "tool_result"})
    return AdviceMessage(arguments.agent_id, AdvicePurpose.SPECIALIST_ANSWER, reply)

async def fixture_outline(turn, *, provider, model, effort, timeout_seconds, observer=None, **_):
    assert (provider, model, effort, timeout_seconds) == ("codex", "gpt-pty", "low", 173)
    if turn.phase == "guide":
        payload = turn.payload
        deadline = Path(os.environ["STORY_TEST_WRITING_WAIT_GATE"]).with_suffix(".timeout")
        mark_request_accepted()
        previous = payload["previous_review"] or {}
        if "- 개요 형식: 구조화 1" in payload["draft"]:
            hold_writing_operation("outline-structured-guide")
            field = "intent/f:intention"
            value = "Reflect on the walk."
            selected = payload["focus_requested"] or previous.get("current_section")
            evidence = {"intent": "Everyday attention.", "experience": "Bread scent.", "reflection": "Awareness grew."}
            observation = "experience/r:observation:산책/f:observation"
            excess = {"issue_key": "scope_excess.action_order", "scope": observation,
                      "related_sections": [observation], "task": "Retain or condense the detail.",
                      "importance": "required", "evidence": ["Detailed step order."],
                      "reason": {"purpose_and_range": "Observation summary.", "why": "Detailed action order.",
                                 "later_document": "Manuscript.", "condensed_version": "Bread scent."}}
            return {
                "message": "Develop the intention.", "question": None, "focus": selected, "detail": None,
                "assessment": {key: {"satisfied": key in evidence, "evidence": evidence.get(key), "reason": "Verified."}
                               for key in payload["required"]},
                "suggested_preset": None, "switch": None,
                "proposal": {"operation": "set_field", "target": field, "value": value, "reason": "Complete the selected field."}
                            if selected == field and value not in payload["draft"] else None,
                "evaluation": {"coverage": "complete", "reason": "Reviewed the draft.", "overall_observation": "A focused essay."},
                "todo_dispositions": {todo["id"]: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                                      for todo in previous.get("todos", ())
                                      if todo["id"] in turn.output_schema["properties"]["todo_dispositions"]["properties"]},
                "new_todos": [excess] if value in payload["draft"] and not any(
                    todo["issue_key"].startswith("scope_excess.") for todo in previous.get("todos", ())) else [],
                "recommended_todo_id": None,
                "context_updates": {"intent": None, "ideas": [], "existing_ideas": {}, "open_questions": [], "next_direction": None},
            }
        review_fixture = payload["preset"] == "essay" and "Walk slowly." in payload["draft"]
        if review_fixture:
            if payload["author_input"] in {"Keep the walk.", "Fixture failure"}:
                reasoning_activity_observer()()
                request_progress_observer().append_reasoning_summary("Plot summary")
            hold_writing_operation("outline-review-guide")
        if deadline.exists():
            assert payload["reevaluate"]
            deadline.unlink()
            raise AdvisoryResponseTimeout(timeout_seconds)
        if review_fixture and payload["author_input"] == "Fixture failure":
            raise RuntimeError("Fixture evaluation unavailable.")
        if review_fixture:
            context = previous.get("working_context", {})
            ideas = context.get("ideas", ())
            assessment = {
                key: {"satisfied": True, "evidence": phrase, "reason": "Verified text."}
                for key, phrase in (("intent", "Walk slowly."), ("experience", "Bread scent."),
                                    ("reflection", "Awareness grew."))
            }
            correction = payload["author_input"] == "Keep the walk."
            connection_evidence = [
                {"section": section, "quote": assessment[section]["evidence"]} for section in ("intent", "reflection")
            ]
            idea_updates = {
                idea["id"]: {
                    "text": idea["text"], "status": "confirmed", "reason": "Author chose it.",
                    "author_evidence": "Keep the walk.",
                } if correction else None for idea in ideas
            }
            return {
                "message": "Connect purpose and experience.", "question": None,
                "focus": "experience", "detail": None, "assessment": assessment,
                "suggested_preset": None,
                "switch": {
                    "preset": "commentary", "reason": "Changed writing purpose.", "evidence": "Argue city policy.",
                    "purpose_changed": True, "current_unsuitable": True, "alternative_better": True,
                } if payload["author_input"] == "Argue city policy." else None,
                "proposal": None if "Warm bread." in payload["draft"] else {
                    "operation": "append", "section": "experience", "detail": None,
                    "replacement": "Warm bread.", "reason": "Clarify the observation.",
                },
                "evaluation": {
                    "coverage": "insufficient" if payload["author_input"] == "Partial assessment" else "complete",
                    "reason": "Reviewed the draft.", "overall_observation": "A focused essay.",
                },
                "todo_dispositions": {
                    todo["id"]: {"disposition": "continuing", "reason": "Retain work.",
                                 "evidence": connection_evidence if todo["issue_key"] == "connection" else None}
                    for todo in previous.get("todos", ())
                },
                "new_todos": [] if previous.get("todos") else [
                    {"issue_key": "connection", "scope": "overall", "related_sections": ["intent", "reflection"],
                     "task": "Connect scenes", "importance": "required",
                     "reason": "Explain the connection.", "evidence": connection_evidence},
                    {"issue_key": "texture", "scope": "experience", "related_sections": ["experience"],
                     "task": "Add texture", "importance": "improvement",
                     "reason": "An optional detail.", "evidence": "Bread scent."},
                ],
                "recommended_todo_id": None,
                "context_updates": {
                    "intent": "A walking essay", "existing_ideas": idea_updates,
                    "ideas": [] if ideas else [{"idea_id": None, "text": "Keep the walk", "status": "pending",
                                               "reason": "Consider this direction.", "author_evidence": None}],
                    "open_questions": ["What changed?"], "next_direction": "A reflection.",
                },
            }
        if observer is not None:
            observer("recording_error", {"stage": "copy", "kind": "tool_result"})
        reply = {
            "message": "Choose a detail from the scene.", "question": "What stood out?",
            "focus": None, "detail": None, "assessment": {
                key: {"satisfied": False, "evidence": None, "reason": "Write more."}
                for key in turn.payload["required"]
            },
            "suggested_preset": {"preset": "essay", "reason": "An observation.", "proposal": None}, "switch": None,
            "proposal": None,
            "evaluation": {
                "coverage": "complete" if turn.payload["preset"] else "insufficient",
                "reason": "Reviewed the draft.", "overall_observation": "Continue writing.",
            },
            "todo_dispositions": {
                todo["id"]: {"disposition": "continuing", "reason": "Retain work.", "evidence": None}
                for todo in (turn.payload["previous_review"] or {}).get("todos", ())
            },
            "new_todos": [], "recommended_todo_id": None,
            "context_updates": {
                "intent": None, "ideas": [], "open_questions": [], "next_direction": None,
                "existing_ideas": {
                    idea["id"]: None for idea in (turn.payload["previous_review"] or {}).get("working_context", {}).get("ideas", ())
                },
            },
        }
        if payload["preset"] is None and payload["author_input"] in {"Direct clue", "Morning light"}:
            reply["suggested_preset"]["proposal"] = {
                "operation": "append", "section": "experience", "detail": None,
                "replacement": "Direct sentence.", "reason": "Develop the clue.",
            }
        return reply
    if turn.phase == "placement":
        hold_writing_operation("outline-placement")
        return {"placements": {
            key: {"section": "experience", "detail": None} for key in turn.payload["answers"]
        }}
    if turn.phase == "transform":
        destination = "evidence" if turn.payload["target"] == "commentary" else "experience"
        return {"units": {
            key: {"action": "place" if row["kind"] == "text" else "keep",
                  "section": destination if row["kind"] == "text" else None, "detail": None,
                  "replacement": None, "merge_into": None}
            for key, row in turn.payload["source"].items()
        }}
    raise RuntimeError(f"Unexpected outline fixture phase {turn.phase}")

WritingSession.__init__, WritingEditor.handle = delayed_attach, delayed_event
WritingAdviceService.explain = fixture_explain
WritingAdviceService.advise = fixture_advise
writing_session_module.run_plot_outline = fixture_outline
OutlineSessionState._persist = fixture_checkpoint
raise SystemExit(main())
"""

        def launch(*, decorative_color: bool = False, reduced_motion: bool = True, session: str | None = None,
                   observe_waits: bool = False) -> PtyCliProcess:
            script = Path(sys.executable).with_name("story")
            command = (str(script),) if os.access(script, os.X_OK) else (sys.executable, "-m", "story_writing_agents")
            if observe_waits:
                command = (sys.executable, "-c", transition_source)
            arguments = ("chat", session) if session is not None else ("--terminal",)
            return self._spawn_command(
                (*command, *arguments), cwd=root,
                environment_overrides={"TERM": "xterm-256color", "COLORTERM": "", "XDG_CONFIG_HOME": str(config),
                                       "STORY_TEST_WRITING_WAIT_GATE": str(gate),
                                       "STORY_TEST_WRITING_CATALOG_LOG": str(catalog_log)},
                terminal_columns=112, decorative_color=decorative_color, reduced_motion=reduced_motion,
            )

        preference.parent.mkdir(parents=True)
        preference.write_bytes(b"dark\ninvalid")
        with workspace_git_identity():
            initialize_writing_workspace(root)
            process = launch(reduced_motion=False, observe_waits=True)
        wait, select, click, rows = self._v3_pty_controls(process)

        def assert_inline(output, context, screen=rows) -> None:
            self.assertNotRegex(output, r"\x1b\[\?1049[hl]")
            self.assertIn(context, screen()[0])

        def assert_direct_outline(output: str) -> None:
            self.assertNotRegex(output, "Writing mode|Esc close")
            process.wait_for_text("", readiness=lambda: any(re.match(r"^│\* +Global outline\b", line) for line in rows()))

        def assert_menu_frame(frame, left, face):
            cells = slice(left, left + len(face))
            spans = ["─" * len(segment) for segment in face.split("│")[1:-1]]
            self.assertEqual(frame[1][cells], "┌" + "┬".join(spans) + "┐")
            self.assertEqual(frame[2][cells], face)
            self.assertEqual(frame[3][cells], "└" + "┴".join(spans) + "┘")

        def dismiss_inline(title, context, screen=rows, *, event=b"\x1b") -> None:
            mark = process.output_mark()
            process.send_bytes(event)
            restored = process.wait_for_text("", after=mark, readiness=lambda:
                context in screen()[0] and not any(title in line for line in screen()))
            assert_inline(restored, context, screen)

        def assert_more_focus(column: int, initial: str) -> None:
            history = next(line for line in rows() if "History" in line[column:])
            self.assertEqual(history[column], initial)
            process.send_bytes(b"\t")
            process.wait_for_text("", readiness=lambda: any(
                line[column] == ">" and "Conversations" in line[column:] for line in rows()
            ))

        editor_context = "Story / v3-writing"
        first_frame = wait("Local workspaces and sessions")
        for label in (lobby, "LOCAL WORKSPACE", "Writing sessions", "+ New session", "[Settings] <1>", "Browse v2 archive",
                      "[Open workspace]", "[Initialize workspace]", "[Codex sign-in status]", "[Inspect Commit status]", "[Quit Story]"):
            self.assertIn(label, first_frame)
        self.assertNotRegex(first_frame, r"story\[lobby\]>|\[Workspace\]")
        process.wait_for_text("", readiness=catalog_log.is_file)
        self.assertIn("The saved appearance setting is invalid or unreadable. Using Light.", first_frame)
        before = workspace_snapshot(root)

        self.assertIn("Back to lobby", click("[Inspect workspace]", "Schema · Story v3"))
        select(b"\x1b", "Browse v2 archive")
        select(b"/session create blocked\x1bOP", "Settings and Codex")
        self.assertNotIn("/session", "\n".join(rows()))
        click("[Writing and editor]", "Writing and editor help")
        select(b"\x1b", "Settings and Codex")
        select(b"\x1b", "Browse v2 archive")
        self.assertEqual(workspace_snapshot(root), before)

        process.resize(35, 12)
        _, narrow_select, narrow_click, _ = self._v3_pty_controls(process, columns=35, height=12)
        self.assertIn("[Quit Story]", narrow_select(b"\t", "[Settings] <3>"))
        compact_settings = narrow_select(b"3", "[Sign-in] <6>")
        for label in ("[Agent settings]", "REPLY LANGUAGE", "Shell advice progress"):
            self.assertIn(label, compact_settings)
        narrow_click("[Done] <Esc>", lobby)
        name_resize_mark = process.output_mark()
        process.resize(38, 12)
        name_wait, name_select, name_click, name_rows = self._v3_pty_controls(process, columns=38, height=12)
        name_wait("Tab/Arrows · Enter · Esc", after=name_resize_mark)
        name_click("[Settings]", "[Agent settings]")

        def timeout_row(seconds, screen):
            return next((row for row in screen() if "timeout" in row.lower()
                         and re.search(rf"\b{seconds}\s*(?:s|seconds)\b", row, re.IGNORECASE)), "")

        def enter_timeout(seconds, screen, select):
            self.assertTrue(timeout_row(seconds, screen), screen())
            for _ in range(10):
                if re.search(r">\s*\[", timeout_row(seconds, screen)):
                    break
                before = screen()
                mark = process.output_mark()
                process.send_bytes(b"\t")
                process.wait_for_text("", after=mark, readiness=lambda: screen() != before)
            else:
                self.fail(f"Response timeout is unreachable by keyboard: {screen()}")
            select(b"\r", "Response timeout (seconds)")

        enter_timeout(60, name_rows, name_select)
        name_select(b"123456789012\r", "[Agent settings]")
        self.assertTrue(timeout_row(123456789012, name_rows), name_rows())
        enter_timeout(123456789012, name_rows, name_select)
        name_select(b"9007199254740991\r", "[Agent settings]")
        self.assertTrue(timeout_row(9007199254740991, name_rows), name_rows())
        enter_timeout(9007199254740991, name_rows, name_select)
        name_select(b"137\r", "137 s")
        self.assertTrue(timeout_row(137, name_rows), name_rows())
        name_click("[Agent settings]", "[Lead Orchestrator]")
        name_select(b"\r", "[Model · Configured default]")

        def compact_model_options() -> str:
            frame = name_rows()
            return "\n".join(frame[1:]) if frame[0].strip() == "Model" else ""

        next_model_page = "[Next] <PgDn>"
        model_key = b"\x1b[B\r"
        catalog_deadline = time.monotonic() + _PROCESS_DEADLINE_SECONDS
        while True:
            remaining = catalog_deadline - time.monotonic()
            self.assertGreater(remaining, 0, "The startup catalog did not become ready.")
            model_mark = process.output_mark()
            process.send_bytes(model_key)
            process.wait_for_text(
                "Model", after=model_mark, timeout=remaining,
                readiness=lambda: "[Back]" in (page := compact_model_options()) or next_model_page in page,
            )
            page = compact_model_options()
            if next_model_page in page:
                break
            self.assertRegex(page, r"Loading Codex .* \(unavailable\)")
            self.assertNotIn("[GPT PTY]", page)
            name_select(b"\x1b", "> [Model · Configured default]")
            model_key = b"\r"
        name_select(b"\x1b[6~", "[Prev] <PgUp>")
        self.assertIn("[GPT Fixture 08]", "\n".join(name_rows()))
        name_select(b"\x1b", "> [Model · Configured default]")
        name_select(b"\x1b", "> [Lead Orchestrator]")
        name_select(b"\x1b", "[Agent settings]")
        name_click("[Done] <Esc>", lobby)
        assert_inline(name_click("+ New session", "[Cancel] <Esc>"), lobby, name_rows)
        name_input_mark = process.output_mark()
        process.send_text("취소할 이름")
        assert_inline(process.wait_for_text("|[취소할 이름▏                ]|", after=name_input_mark), lobby, name_rows)
        name_wait("[Create] <F9>")
        dismiss_inline("[Cancel] <Esc>", lobby, name_rows)
        preference_key = ".git/story-advice-settings.json"

        def assert_private_preferences_only():
            snapshot = workspace_snapshot(root)
            self.assertIsNotNone(snapshot.pop(preference_key))
            self.assertEqual(snapshot, before)
            self.assertEqual((root / preference_key).stat().st_mode & 0o777, 0o600)

        assert_private_preferences_only()
        process.resize(112)
        select(b"\t", "Browse v2 archive")
        click("[Initialize workspace]", "New workspace folder")
        new_root = self.temporary_root / "not-initialized-v3"
        initialized = select((str(new_root) + "\r").encode(), "[Initialize workspace] <I>")
        self.assertIn(str(new_root), initialized)
        select(b"\x1b", "Browse v2 archive")
        self.assertFalse(new_root.exists())

        settings_mark = process.output_mark()
        process.resize(100, 30)
        settings_wait, settings_select, settings_click, settings_rows = self._v3_pty_controls(process, columns=100, height=30)
        settings_wait("Browse v2 archive", after=settings_mark)
        settings_click("[Settings]", "[Done] <Esc>")
        confirmed_preferences = (root / preference_key).read_bytes()
        enter_timeout(137, settings_rows, settings_select)
        settings_select(b"0\r", "positive")
        self.assertTrue(timeout_row(137, settings_rows), settings_rows())
        enter_timeout(137, settings_rows, settings_select)
        settings_select(b"999", "999")
        settings_select(b"\x1b", "137 s")
        self.assertTrue(timeout_row(137, settings_rows), settings_rows())
        self.assertEqual((root / preference_key).read_bytes(), confirmed_preferences)
        enter_timeout(137, settings_rows, settings_select)
        settings_select(b"173\r", "173 s")
        self.assertTrue(timeout_row(173, settings_rows), settings_rows())
        self.assertEqual(preference.read_bytes(), b"dark\ninvalid")
        settings_click("[ ] Dark ", "Appearance · Dark")
        settings_click("[x] Keep shell advice progress <Space>", "[ ] Keep shell advice progress <Space>")
        settings_select(b" ", "[x] Keep shell advice progress <Space>")
        settings_click("[Agent settings]", "[Lead Orchestrator]")
        settings_select(b"\x1b[B\r", "[Provider · Codex]")
        self.assertEqual(settings_rows()[0].strip(), "Plot & Structure Architect")
        settings_select(b"\r", "AGY · Unsupported (unavailable)")
        settings_select(b"\x1b[B", "> [ ] [Codex]")
        settings_select(b"\x1b", "> [Provider · Codex]")
        settings_select(b"\x1b[B\r", "[GPT PTY]")
        settings_select(b"\x1b[B\r", "[Model · gpt-pty]")
        settings_select(b"\x1b[B\r", "[low]")
        settings_select(b"\x1b[B\r", "[Reasoning level · low]")
        settings_select(b"\x1b", "> [Plot & Structure Architect]")
        settings_select(b"\x1b[B\r", "[Reasoning level · Configured default]")
        self.assertEqual(settings_rows()[0].strip(), "Character & World Custodian")
        self.assertIn("[Model · Configured default]", "\n".join(settings_rows()))
        settings_select(b"\x1b", "> [Character & World Custodian]")
        settings_select(b"\x1b[A\r", "[Reasoning level · low]")
        settings_click("[Model · gpt-pty]", "> [x] [GPT PTY]")
        settings_select(b"\x1b[A\r", "[Reasoning level · Configured default]")
        self.assertIn("[Model · Configured default]", "\n".join(settings_rows()))
        settings_click("[Provider · Codex]", "[Codex]")
        settings_select(b"\x1b[B\r", "[Provider · Codex]")
        settings_click("[Model · Configured default]", "[GPT PTY]")
        settings_select(b"\x1b[B\r", "[Model · gpt-pty]")
        settings_click("[Reasoning level · Configured default]", "[low]")
        settings_select(b"\x1b[B\r", "[Reasoning level · low]")
        settings_select(b"\x1b", "> [Plot & Structure Architect]")
        settings_select(b"\x1b", "[Agent settings]")
        settings_select(b"\x1b", "Browse v2 archive")
        settings_click("[Codex sign-in status]", "Codex connected")
        settings_select(b"\x1b", "Browse v2 archive")
        settings_exit_mark = process.output_mark()
        process.resize(112)
        wait("Browse v2 archive", after=settings_exit_mark)
        self.assertEqual(preference.read_bytes(), b"dark\n")
        assert_private_preferences_only()
        self.assertFalse(set(_ANSI_SGR_BYTES.findall(process.normalized_bytes)) - {b"\x1b[0m"})

        new_session_key = re.search(r"\[\+ New session\] <([0-9A-Z])>", "\n".join(rows()))
        assert new_session_key is not None
        assert_inline(select(new_session_key[1].encode(), "[Cancel] <Esc>"), lobby)
        select(b"draft", "[draft")
        mark = self._observe_writing_wait(
            process, gate, "attach", "Creating session", lambda: process.send_bytes(b"\x1b[20~"), rows,
            backdrop=lobby, animated=True,
        )
        opened = wait(editor_ready, after=mark)
        assert_direct_outline(opened)
        self.assertNotIn("Creating session", "\n".join(rows()))
        self.assertIn("\x1b[5 q", opened)
        select(b"123ABC", "123ABC")
        select(b"\x7f" * 6, "Saved")
        assert_menu_frame(rows(), 2, "│ File <Ctrl+X>│ Documents <Ctrl+G>│ Tools <Ctrl+R>│")
        assert_inline(click("<Ctrl+G>", "Esc close"), editor_context)
        self.assertEqual(rows()[2].index(">Documents") - 1, rows()[4].index("┌", 1))
        select(b"\x1b[D", "Review saved changes")
        select(b"\x1b[C", "Manuscript")
        wait("Narrative rules")
        dismiss_inline("Esc close", editor_context, event=b"\x07")
        assert_inline(click("<Ctrl+X>", "Review saved changes"), editor_context)
        dismiss_inline("Review saved changes", editor_context)
        assert_inline(select(b"\x18", "Review saved changes"), editor_context)
        click("Review saved changes", "No saved changes.")
        select(b"\x1b", editor_ready)
        for label in ("SPECIALIST", "<F3>", "Ask", "<F4>", "Review saved", "<F5>",
                      "Choose references", "<F6>", "Hide", "<F7>", "More", "<Ctrl+O>"):
            wait(label)
        for activate, key, title in ((click, "<F3>", "Execution Specialist"), (select, b"\x1bOS", "Ask a specialist")):
            assert_inline(activate(key, title), editor_context)
            dismiss_inline(title, editor_context)

        wait("Not checked")
        assert_inline(select(b"\x0f", "Sign-in status"), editor_context)
        assert_more_focus(87, ">")
        assert_inline(click("Sign-in status", "Codex connected"), editor_context)
        select(b"\x1b", "Conversations")
        assert_inline(click("History", "No history yet."), editor_context)
        select(b"\x1b", "Conversations")
        assert_inline(click("Conversations", "New conversation"), editor_context)
        click("New conversation", "Create")
        select(b"Pacing", "Pacing")
        select(b"\x1b[13~", "Execution Specialist")
        click("Execution Specialist", "Pacing")
        select(b"\x1b[20~", "Saved turns")
        wait("Pacing")
        assert_inline(click("Saved turns", "No turns yet."), editor_context)
        select(b"\x1b", "Saved turns")
        assert_inline(click("Follow-up", "Continue"), editor_context)
        assert_inline(select(b"How does the pacing read?\x1b[20~", "Send"), editor_context)
        select(b"\x1b", "Continue")
        select(b"\x1b", "Saved turns")
        select(b"\x1b", "Sign-in status")
        dismiss_inline("Sign-in status", editor_context)
        wait("Signed in")
        assert_inline(click("<Ctrl+O>", "Sign-in status"), editor_context)
        dismiss_inline("Sign-in status", editor_context)
        worktree = require_ready_session_resources(root, "draft").identity.worktree_root
        selected = "core_documents/global_outline.md"
        document = worktree / selected
        unselected = worktree / "manuscript/part-01/unselected.md"
        unselected.parent.mkdir(parents=True, exist_ok=True)
        unselected.write_bytes(b"Unselected bytes\r\n")
        original = document.read_bytes()
        content = "123ABC 선택한 개정"

        def git(*arguments: str) -> bytes:
            return subprocess.check_output(("git", "-C", str(worktree), *arguments))

        head, index = git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")
        wait("DOCUMENTS")
        for opener in (b"\x12", b"\x1b[19~"):
            assert_inline(select(opener, "Preview"), editor_context)
            click("Source", "Markdown source")
            if opener == b"\x12":
                restored = self._resume_writing_editor(
                    process, lambda: process.send_bytes(b"\x1b"), wait, "Unselected",
                )
                self.assertIn(editor_ready, restored)
        click("[Edit source]", "UTF-8  ·  Markdown source")
        select(b"\x12", "Preview")
        # Match the padded footer so the retained source-mode label cannot satisfy the wait.
        click("Source", "UTF-8  ·  Markdown  ")
        self.assertNotIn("Markdown source", "\n".join(rows()))
        assert_inline(select(b"\x1b[21~", "Review saved changes"), editor_context)
        dismiss_inline("Review saved changes", editor_context, event=_mouse_report(0, 88, 4) + _mouse_report(0, 88, 4, "m"))
        assert_inline(select(b"\x1b[17~", "0 selected"), editor_context)
        select(b"1", "1 selected")
        assert_inline(click("Use references", "<F4>"), editor_context)
        select(("X" + content[1:]).encode("utf-8"), "Modified")
        assert_inline(select(b"\x01\x1b[1;2C\x12", "Preview"), editor_context)
        select(b"\x07\x13", "Esc close")
        dismiss_inline("Esc close", editor_context)
        process.send_bytes(b"1")
        select(b"\x11", "Leave the editor with unsaved changes?")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait)
        assert_inline(select(b"\x1b[21~", "Quit Story"), editor_context)
        click("Quit Story", "Leave the editor with unsaved changes?")
        click("Leave editor", "Save any drafts")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait, "Modified")
        select(b"\x12", "Preview")
        preview_key = re.search(r"Preview +<([0-9A-Z])>", "\n".join(rows()))
        self.assertIsNotNone(preview_key, "Preview must show its direct shortcut")
        preview_mark = process.output_mark()
        select(preview_key[1].encode(), f"Markdown preview · {selected}")
        process.wait_for_text(content, after=preview_mark)
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait)
        select(b"\x12", "Preview")
        self._resume_writing_editor(process, lambda: click("Focus"), wait)
        select(b"\x12", "Exit focus mode")
        self._resume_writing_editor(process, lambda: click("Exit focus mode"), wait)
        assert_inline(select(b"\x1b[15~", "Entire saved file"), editor_context)
        self.assertEqual(document.read_bytes(), original)
        dismiss_inline("Entire saved file", editor_context)
        assert_inline(select(b"\x12", "Preview"), editor_context)
        resize_mark = process.output_mark()
        process.resize(38, 12)
        compact_wait, compact_select, compact_click, compact_rows = self._v3_pty_controls(process, columns=38, height=12)
        assert_inline(compact_wait("Preview", after=resize_mark), "Story / Global outline", compact_rows)
        compact_wait("└" + "─" * 24 + "┘", after=resize_mark)
        compact_menu = compact_rows()
        assert_menu_frame(compact_menu, 1, "│ File F10│ Documents F2│>Tools F8│")
        popup = [line[11:37] for line in compact_menu[4:12]]
        self.assertEqual((popup[0], popup[-1]), ("┌" + "─" * 24 + "┐", "└" + "─" * 24 + "┘"))
        self.assertTrue(all(line.startswith("│") and line.endswith("│") for line in popup[1:-1]), popup)
        self.assertRegex(popup[-2], r"PgDn +1/2")
        compact_select(b"\x1b[6~", "Settings")
        compact_wait("PgUp  2/2")
        compact_wait("Get outline help")
        compact_select(b"\x1b[5~", "Preview")
        dismiss_inline("Preview", "Story / Global outline", compact_rows)
        process.wait_for_text("", readiness=lambda: "Show advice" in compact_rows()[5] and "ABC" in compact_rows()[6])
        assert_inline(compact_click("Tools", "Preview"), "Story / Global outline", compact_rows)
        dismiss_inline("Preview", "Story / Global outline", compact_rows)
        compact_select(b"\x1b[18~", "Review saved")
        compact_select(b"\x1b[18~", "Show advice")
        compact_click("Show advice", "Review saved")
        for label in ("<F3>", "Ask", "<F4>", "Review saved", "<F5>", "Choose references", "<F6>", "Hide", "<F7>"):
            compact_wait(label)
        compact_select(b"\x0f", "Conversations")
        more_rows = compact_rows()
        self.assertEqual(more_rows[4].strip(" │"), "Provider · Codex · Signed in")
        self.assertEqual(more_rows[6].strip(" │"), "Current advice · No advice yet")
        compact_select(b"\x1b", "<F4>")
        assert_inline(compact_click("<F4>", "Ask a specialist"), "Story / Global outline", compact_rows)
        compact_select(b"nested?", "nested?")
        compact_select(b"\x1b[17~", "1 selected")
        compact_select(b"\x1b", "nested?")
        dismiss_inline("Ask a specialist", "Story / Global outline", compact_rows)
        self.assertEqual(document.read_bytes(), original)
        compact_select(b"\x1b[15~", "Cancel")
        review_rows = compact_rows()
        self.assertEqual(review_rows[4].strip(" │"), "Saved source · Global outline")
        self.assertEqual(review_rows[6].strip(" │"), "Entire saved file")
        self.assertRegex(review_rows[7], r"^│>\[ Entire +\* +<1> \]")
        self.assertRegex(review_rows[11][2:35], r"^\[ Cancel +<Esc> \]$")
        compact_select(b"\x1b[18~", "Show advice")
        compact_select(b"\x13", "Saved")
        compact_select(b"\x1b[18~", "Entire saved file")
        assert_inline(compact_select(b"\x1b[20~", "Saved revision changed"), "Story / Global outline", compact_rows)
        self.assertEqual(document.read_bytes(), content.encode("utf-8"))
        process.resize(112)
        dismiss_inline("Saved revision changed", editor_context)
        select(b"\x1b[21~", "Review saved changes")
        click("Review saved changes", selected)
        self.assertIn("[Unmark] <Space>", click("[Mark] <Space>", "[Continue] <1>"))
        select(b"1", "Commit message")
        preview = select(b"Record the selected revision\r", "[Commit] <C>")
        self.assertIn("Commit preview", preview)
        self.assertIn(selected, preview)
        self.assertIn("+" + content, preview)
        self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
        warnings = click("[Commit] <C>", "[Ignore once] <I>")
        self.assertIn("Commit warnings", warnings)
        self.assertIn("Missing evidence", warnings)
        self.assertEqual((git("rev-parse", "HEAD"), git("ls-files", "--stage", "-z")), (head, index))
        self.assertIn("Committed ", self._resume_writing_editor(
            process, lambda: click("[Ignore once] <I>"), wait,
        ))
        self.assertEqual(git("rev-parse", "HEAD^"), head)
        self.assertEqual(git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").decode().splitlines(), [selected])
        self.assertEqual(git("show", f"HEAD:{selected}"), document.read_bytes())
        self.assertEqual(git("diff", "--cached", "--binary"), b"")
        self.assertEqual(unselected.read_bytes(), b"Unselected bytes\r\n")

        name = "same-opening-with-a-long-title.md"
        first_path = worktree / "manuscript/part-01" / name
        last_path = worktree / "manuscript/part-02" / name
        last_path.parent.mkdir(exist_ok=True)
        first_path.write_bytes(b"FIRST-COPY\n")
        last_path.write_bytes("SECOND-COPY 한글\n".encode())
        for number in range(5):
            (first_path.parent / f"zz-{number}.md").write_bytes(b"Other chapter\n")
        self.assertIn("\x1b[0 q", select(b"\x11", lobby))
        mark = self._observe_writing_wait(
            process, gate, "document", "Opening document", lambda: click("Open session"), rows,
            backdrop=lobby,
        )
        assert_direct_outline(wait(editor_ready, after=mark))
        self.assertNotIn("Opening document", "\n".join(rows()))
        self._exercise_document_rail(process, first_path, last_path, gate)
        self._exercise_advice_docking(process, document)
        with workspace_git_identity(), WritingSession.create(root, "notes") as notes_session:
            notes_session.create_advisory_conversation(PLOT_ARCHITECT, "Unrelated")
            legacy = notes_session.create_advisory_conversation(PLOT_ARCHITECT, "Legacy")
            request = {"purpose": "specialist_answer", "question": "Earlier offline", "mode": None, "sources": []}
            fingerprint = sha256(json.dumps(request, sort_keys=True).encode("utf-8")).hexdigest()
            with notes_session._advisory_history.claim(legacy.conversation_id, PLOT_ARCHITECT, "a" * 32,
                                                       fingerprint, request=request) as claim:
                claim.mark_submitted()
                claim.finish(request, {"text": "Earlier answer", "read_sources": []})
        select(b"\x12", "Writing session")
        click("Writing session", "Writing sessions")
        mark = self._observe_writing_wait(
            process, gate, "attach", "Opening session", lambda: click("notes"), rows,
            backdrop=editor_context,
        )
        assert_direct_outline(wait(editor_ready, after=mark))
        self.assertNotIn("Opening session", "\n".join(rows()))
        notes = require_ready_session_resources(root, "notes").identity.worktree_root
        self._exercise_outline_help_pty(process, notes / selected, gate)
        self._exercise_session_history_pty(process, notes / selected, gate, legacy.conversation_id)
        with workspace_git_identity(), WritingSession.create(root, "outline-review") as review_session:
            before = review_session.load_document(selected)
            saved = asyncio.run(review_session.submit(SaveDocument(selected, before.sha256, review_outline)))
            self.assertIs(saved.result.status, CommandStatus.COMPLETED)
        select(b"\x12", "Writing session")
        click("Writing session", "Writing sessions")
        self._resume_writing_editor(process, lambda: click("outline-review"), wait)
        review_tree = require_ready_session_resources(root, "outline-review").identity.worktree_root
        self._exercise_outline_review_pty(process, review_tree / selected, review_outline, gate)
        with workspace_git_identity(), WritingSession.create(root, "outline-structured") as structured_session:
            before = structured_session.load_document(selected)
            saved = asyncio.run(structured_session.submit(SaveDocument(selected, before.sha256, structured_outline)))
            self.assertIs(saved.result.status, CommandStatus.COMPLETED)
        select(b"\x12", "Writing session")
        click("Writing session", "Writing sessions")
        self._resume_writing_editor(process, lambda: click("outline-structured"), wait)
        structured_tree = require_ready_session_resources(root, "outline-structured").identity.worktree_root
        self._exercise_structured_outline_pty(process, structured_tree / selected, structured_outline, gate)
        select(b"\x12", "Writing session")
        click("Writing session", "Writing sessions")
        assert_direct_outline(self._resume_writing_editor(process, lambda: click("draft"), wait, "123ABC"))
        self.assertIn("draft", rows()[5][:24])
        self.assertIn(lobby, select(b"\x11", "Ready"))
        quit_dialog = click("[Quit Story]", "Save any drafts")
        self.assertIn("Save any drafts you want to keep before closing the workspace.", quit_dialog)
        self.assertIn("> [Cancel] <Esc>", quit_dialog)
        self.assertNotIn("[Previous] <PgUp>", quit_dialog)
        for cancel in (b"\r", b"\x1b"):
            self.assertIn(lobby, select(cancel, "Ready"))
            click("[Quit Story]", "Save any drafts")
        click("[Quit Story]", hold=0.65)
        self._assert_v3_pty_restored(process)
        self.assertEqual(catalog_log.read_text(encoding="utf-8").splitlines(), ['"codex"'])
        caret_controls = rb"\x1b(?:\[[056] q|\](?:12;[^\x07]*|112)\x07)"
        self.assertRegex(b"".join(re.findall(caret_controls, process.raw_bytes)), rb"\A(?:\x1b\[5 q\x1b\[0 q)+\Z")

        from contextlib import closing
        from unittest.mock import patch
        from story_writing_agents import writing_advice_catalog, writing_desktop

        with (
            patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}),
            patch.object(writing_advice_catalog, "find_story_codex", return_value=None),
            closing(writing_desktop._DesktopLobby(root, None)) as graphical,
        ):
            def desktop_request(action, **data):
                reply = graphical.receive(json.dumps({"id": action, "action": action, "data": data}).encode())
                self.assertTrue(reply["ok"], reply)
                return reply

            restored = desktop_request("advice-settings")["result"]
            plot = next(row for row in restored["agents"] if row["agent"] == PLOT_ARCHITECT)
            self.assertEqual((plot["providerOverride"], plot["modelOverride"], plot["effortOverride"], restored["timeoutSeconds"]),
                             ("codex", "gpt-pty", "low", 173))
            desktop_request("open-session", name="notes")
            binding = graphical._session._commands._service._bindings[PLOT_ARCHITECT]
            self.assertEqual((binding.provider, binding.model, binding.effort, binding.timeout_seconds),
                             ("codex", "gpt-pty", "low", 173))
            self.assertEqual(desktop_request("timeout", value="300")["state"]["timeoutSeconds"], 300)

        process = launch(decorative_color=True, session="draft")
        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)

        def exercise_editor_caret(opened: str, color: str) -> None:
            process.wait_for_text("", readiness=lambda: "UTF-8" in rows()[29])
            assert_direct_outline(opened)
            self.assertLess(opened.index("\x1b[?1049h"), opened.index(f"\x1b[6 q\x1b]12;{color}\x07"))
            frame = rows()
            assert_menu_frame(frame, 2, "│ File <Ctrl+X>│ Documents <Ctrl+G>│ Tools <Ctrl+R>│")
            self.assertIn("<Shift+Tab>", frame[0])
            self.assertEqual(frame[3][:2] + frame[3][54:74], " " * 22)
            self.assertEqual([frame[4][x] for x in (0, 24, 73, 98)], ["┌", "┬", "┬", "┐"])
            labels = ("Global outline", "Part outlines", "Character sheets", "Narrative rules")
            self.assertEqual([line[4:24] for line in frame[8:12]],
                             [f"{label:<17}<{key}>" for key, label in enumerate(labels, 1)])
            self.assertEqual((frame[13][75:82], frame[14][75:82]), ("  Ask  ", " <F4>  "))
            self.assertEqual(frame[13][82:98], "  Review saved  ")
            self.assertTrue(any(row[24:35] == "│    123ABC" and row[71:74] == "  │" for row in frame))
            self.assertIn(";48;5;" + ("234m" if color == "#5FD7FF" else "254m"), opened)
            ink, muted, accent, paper, surface, highlight = (
                (255, 250, 81, 233, 235, 24) if color == "#5FD7FF" else (17, 60, 26, 231, 255, 189)
            )
            workspace_edge = 103 if color == "#5FD7FF" else 66
            process.wait_for_text(f"\x1b[22;38;5;{workspace_edge};48;5;{paper}m└" + "─" * 24 + "┘")
            heading = f"\x1b[1;38;5;{ink};48;5;{surface}m"
            edge = f"\x1b[22;38;5;{muted};48;5;{surface}m"
            active = f"\x1b[1;38;5;{accent};48;5;{highlight}m"
            normal = f"\x1b[22;38;5;{ink};48;5;{surface}m"
            for label, key in (("File", "Ctrl+X"), ("Documents", "Ctrl+G"), ("Tools", "Ctrl+R")):
                self.assertIn(heading + " " + label + normal + f" <{key}>", opened)
            self.assertIn(f"\x1b[1;38;5;{muted};48;5;{paper}mDocuments · " + selected, opened)
            self.assertIn(f"\x1b[1;38;5;{ink};48;5;{paper}m<Shift+Tab>", opened)
            self.assertRegex(opened, re.escape(normal) + r" *\[Save\] <Ctrl\+S>")
            # Both ends of the Documents heading open the same dropdown as Ctrl+G.
            top, bottom = "┌" + "─" * 25 + "┐", "└" + "─" * 25 + "┘"
            menu_mark = process.output_mark()
            select(_mouse_report(0, 19, 3) + _mouse_report(0, 37, 3, "m"), "Esc close")
            popup = process.wait_for_text("", after=menu_mark, readiness=lambda: rows()[11][17:44] == bottom)
            process.wait_for_text("\x1b[?25l", after=menu_mark)
            key_style = f"\x1b[22;38;5;{accent};48;5;{highlight}m"
            self.assertIn(active + ">Documents" + key_style + " <Ctrl+G>", popup)
            self.assertRegex(popup, re.escape(edge + "│" + active) + r" >\* Global outline +" + re.escape(key_style + "<1> " + edge + "│"))
            self.assertRegex(popup, re.escape(edge + "│" + normal) + r" +Part outlines +<2> " + re.escape(edge + "│"))
            columns = [row[17:44] for row in rows()]
            self.assertEqual((columns[4], columns[10], columns[11]), (top, "│ Esc close".ljust(26) + "│", bottom))
            dismiss_mark = process.output_mark()
            dismiss_inline("Esc close", editor_context, rows)
            process.wait_for_text("\x1b[?25h", after=dismiss_mark)
            click("<Shift+Tab>", "Back")
            wait("123ABC")
            dismiss_inline("Back", editor_context, rows)
            select(b"\x0f", "Sign-in status")
            assert_more_focus(75, " ")
            dismiss_inline("Sign-in status", editor_context, rows)

        exercise_editor_caret(wait(editor_ready), "#5FD7FF")
        closed = select(b"\x11", "Ready")
        self.assertIn(lobby, closed)
        self.assertLess(closed.index("\x1b[0 q\x1b]112\x07"), closed.index("\x1b[?1049l"))
        dark_lobby = wait("Open session")
        self.assertIn("draft", dark_lobby)
        self.assertIn("\x1b[38;5;255;48;5;234m", dark_lobby)
        click("[Settings]", "[x] Dark ")
        self.assertTrue(timeout_row(300, rows), rows())
        click("[Agent settings]", "[Lead Orchestrator]")
        select(b"\x1b[B\r", "[Reasoning level · low]")
        self.assertIn("[Model · gpt-pty]", "\n".join(rows()))
        select(b"\x1b", "> [Plot & Structure Architect]")
        select(b"\x1b", "[Agent settings]")
        light = click("[ ] Light ", "[x] Light ")
        self.assertIn("\x1b[38;5;17;48;5;255m", light)
        self.assertEqual(preference.read_bytes(), b"light\n")
        self.assertIn("Open session", select(b"\x1b", "Ready"))
        exercise_editor_caret(click("[Open session] <5>", editor_ready), "#005FAF")
        assert_inline(select(b"\x1b[21~", "Quit Story"), editor_context, rows)
        click("Quit Story", "Save any drafts")
        process.resize(38, 12)
        compact_wait, compact_select, _, _ = self._v3_pty_controls(process, columns=38, height=12)
        compact_wait("before closing the workspace.")
        compact_select(b"\t", "> [Quit Story]")
        process.send_bytes(b"\r")
        self._assert_v3_pty_restored(process)
        self.assertEqual(catalog_log.read_text(encoding="utf-8").splitlines(), ['"codex"'] * 2)
        self.assertEqual(
            re.findall(caret_controls, process.raw_bytes),
            [
                b"\x1b[6 q", b"\x1b]12;#5FD7FF\x07", b"\x1b[0 q", b"\x1b]112\x07",
                b"\x1b[6 q", b"\x1b]12;#005FAF\x07", b"\x1b[0 q", b"\x1b]112\x07",
            ],
        )
        self.assertFalse(self.provider_log.exists())

    def _exercise_recent_workspace_controls_pty(self) -> None:
        from contextlib import closing
        from unittest.mock import patch
        from story_writing_agents import writing_desktop, writing_advice_catalog
        from story_writing_agents.writing_recent_workspaces import RecentWorkspaces, recent_workspaces_path
        from story_writing_agents.workspace.session_resources import provision_session_resources

        first = (self.temporary_root / "v3-writing").resolve()
        last = (self.temporary_root / "recent-last" / first.name).resolve()
        next_root = (self.temporary_root / "recent-next" / first.name).resolve()
        config = self.temporary_root / "recent-pty-config"
        unopened = self.temporary_root / "recent-pty-unselected"
        fresh = self.temporary_root / "recent-pty-fresh"
        unopened.mkdir()
        fresh.mkdir()
        history_file = config / "story-writing-agents" / "recent-workspaces.json"
        environment = {"TERM": "xterm-256color", "XDG_CONFIG_HOME": str(config)}
        command = (sys.executable, "-m", "story_writing_agents", "--terminal")
        with workspace_git_identity():
            initial = self._spawn_command(command, cwd=fresh, environment_overrides=environment, terminal_columns=100)
        initial.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(initial, columns=100, height=30)
        wait("Initialize workspace")
        self.assertIn("Open workspace", "\n".join(rows()))
        self.assertNotIn("RECENT WORKSPACES", "\n".join(rows()))
        self.assertFalse(history_file.exists())
        select(b"2", "Initialize writing workspace")
        select(b"i", "RECENT WORKSPACES")
        self.assertIn("Current ·", "\n".join(rows()))
        self.assertEqual(RecentWorkspaces(history_file).entries, (fresh.resolve(),))
        click("[Quit Story]", "Save any drafts")
        select(b"\t", "[Cancel] <Esc>>[Quit Story] <1>")
        initial.send_bytes(b"\r")
        self._assert_v3_pty_restored(initial)
        missing = tuple((self.temporary_root / f"recent-missing-{index}").resolve() for index in range(7))
        with workspace_git_identity():
            for path, name in ((last, "last-session"), (next_root, "next-session")):
                path.parent.mkdir()
                initialize_writing_workspace(path)
                provision_session_resources(path, name)
        with (
            patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}),
            patch.object(writing_advice_catalog, "find_story_codex", return_value=None),
        ):
            for path in (last, next_root):
                with closing(writing_desktop._DesktopLobby(path, None)):
                    pass
            history_file = recent_workspaces_path()
            history = RecentWorkspaces(history_file)
            for path in missing:
                history.record(path)
            with closing(writing_desktop._DesktopLobby(first, None)):
                pass
        initial_entries = (first, *reversed(missing), next_root, last)
        self.assertEqual(RecentWorkspaces(history_file).entries, initial_entries)

        process = self._spawn_command(command, cwd=unopened, environment_overrides=environment, terminal_columns=100)
        process.resize(38, 12)
        start_wait, start_select, _, start_rows = self._v3_pty_controls(process, columns=38, height=12)
        start_wait("RECENT WORKSPACES")
        self.assertIn("Open folder", "\n".join(start_rows()))
        self.assertIn("Initialize workspace", "\n".join(start_rows()))
        start_select(b"\r", "Quit Story")
        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)
        wait("RECENT WORKSPACES")
        before = "\n".join(rows())
        for label in ("Current ·", "recent-missing-6", "recent-last/v3-writing", "recent-next/v3-writing"):
            self.assertIn(label, before)
        click("recent-missing-6", "Recent unavailable. Retry or Open.")
        self.assertIn("Writing sessions", "\n".join(rows()))
        self.assertEqual(RecentWorkspaces(history_file).entries, initial_entries)
        click("recent-last/v3-writing", "last-session")
        self.assertIn("Writing sessions", "\n".join(rows()))
        self.assertEqual(RecentWorkspaces(history_file).entries, (last, *initial_entries[:-1]))

        process.resize(38, 12)
        small_wait, small_select, small_click, small_rows = self._v3_pty_controls(process, columns=38, height=12)
        small_wait("Workspace lobby")
        small_click("[Recent]", "Recent workspaces")
        for _ in range(2):
            small_select(b"\x1b[6~", "Prev")
        self.assertIn("recent-next/v3-writing", "\n".join(small_rows()))
        focused = small_select(b"\x1b[B", "recent-next/v3-writing")
        self.assertTrue(any(row.startswith(">") and "recent-next/v3-writing" in row for row in small_rows()), focused)
        small_select(b"\r", "next-session")
        expected = (next_root, last, first, *reversed(missing))
        self.assertEqual(RecentWorkspaces(history_file).entries, expected)
        small_click("[Quit Story]", "Save any drafts")
        small_select(b"\t", "> [Quit Story]")
        process.send_bytes(b"\r")
        self._assert_v3_pty_restored(process)

        with (
            patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}),
            patch.object(writing_advice_catalog, "find_story_codex", return_value=None),
            closing(writing_desktop._DesktopLobby(unopened, None)) as graphical,
        ):
            reply = graphical.receive(json.dumps({"id": "state", "action": "state", "data": {}}).encode())
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["state"]["workspace"]["recentWorkspaces"], [
                {"path": str(path), "name": path.name, "current": False} for path in expected
            ])

    def _choose_outline_action_pty(self, label, expected, *, wait, select, rows):
        select(b"\x1b[19~", "Outline actions")
        wait("   " + label)
        frame = rows()
        locations = [(row.index(label) + 1, index) for index, row in enumerate(frame, 1) if row.strip() == label]
        self.assertEqual(len(locations), 1, frame)
        column, row = locations[0]
        select(_mouse_report(0, column, row) + _mouse_report(0, column, row, "m"), expected)

    def _wait_pty_pane(self, process: PtyCliProcess, read_pane: Callable[[], str], expected: str,
                       *, absent: str | None = None, after: int = 0) -> str:
        def ready() -> bool:
            text = read_pane()
            return expected in text and (absent is None or absent not in text)

        return process.wait_for_text(expected, after=after, readiness=ready)

    def _exercise_outline_help_pty(self, process: PtyCliProcess, document: Path, gate: Path) -> None:
        """Drive Outline Help through the existing editor, including one Undo."""
        original = document.read_bytes()
        editor = "<Ctrl+S>"
        clue = "Morning light"
        rejected = "Do not insert"
        draft, original_tab, tools, confirm = b"\x1bOR", b"\x1bOS", b"\x1b[19~", b"\x1b[20~"

        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)

        def outline_text():
            return "\n".join(row[23:62] for row in rows())

        wait(editor)
        select(tools, "Get outline help")
        click("Get outline help", "Write a line about your idea")
        wait("started.")
        self.assertTrue(rows()[0].startswith(" Outline help"))
        select((clue + "\r").encode(), "What stood out?")
        wait("History recording incomplete.")
        select(draft, "Choose preset")
        select(b"\r", "Preset · Essay")
        wait("기본 조합: 에세이")
        select(tools, "Outline actions")
        click("Add answers", "[ ] " + clue)
        select(b" ", "[x] " + clue)

        gate.with_suffix(".started").unlink(missing_ok=True)
        gate.write_text("outline-placement", encoding="utf-8")
        try:
            mark = process.output_mark()
            process.send_bytes(confirm)
            process.wait_for_text("Adding answers", after=mark, readiness=gate.with_suffix(".started").exists)
            self.assertRegex("\n".join(rows()), r"Editing locked · \d+:\d{2}")
            self.assertNotIn("Reasoning observed", "\n".join(rows()))
            select(original_tab, "[Original]")
            resize_mark = process.output_mark()
            process.resize(38, 12)
            narrow_wait, narrow_select, _, narrow_rows = self._v3_pty_controls(process, columns=38, height=12)
            narrow_wait("Starting outline", after=resize_mark)
            narrow_select(draft, "[Outline]")
            process.send_bytes(rejected.encode())
            narrow_select(original_tab, "Starting outline")
            self._wait_pty_pane(process, lambda: "\n".join(narrow_rows()), "Starting outline", absent=clue)
            self.assertNotIn(clue, "\n".join(narrow_rows()))
            narrow_select(draft, "[Outline]")
            self._wait_pty_pane(process, lambda: "\n".join(narrow_rows()), "Adding answers", absent=rejected)
            self.assertTrue(narrow_rows()[0].startswith(" Outline help"))
            self.assertNotIn(rejected, "\n".join(narrow_rows()))
        finally:
            gate.unlink(missing_ok=True)
            gate.with_suffix(".started").unlink(missing_ok=True)

        mark = process.output_mark()
        process.resize(100, 30)
        self._wait_pty_pane(process, outline_text, clue, absent=rejected, after=mark)
        settled = wait(clue)
        self.assertNotIn(rejected, settled)
        self.assertNotIn("Reasoning observed", "\n".join(rows()))
        self._resume_writing_editor(process, lambda: process.send_bytes(confirm), wait)
        wait(clue)
        self.assertEqual(document.read_bytes(), original)
        select(tools, "Get outline help")
        click("Edit", "Edit manuscript")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\r"), wait)
        self._wait_pty_pane(process, lambda: "\n".join(rows()), editor, absent=clue)
        self.assertNotIn(clue, "\n".join(rows()))
        # Apply followed by Undo leaves a recoverable guide draft. Ordinary
        # Close preserves it; the separate Discard confirmation retires it.
        select(tools, "Get outline help")
        click("Get outline help", "Restored temporary draft")
        process.wait_for_text("", readiness=lambda: not any("Editing locked" in row for row in rows()))
        wait("[Outline]")
        self._wait_pty_pane(process, outline_text, clue)
        mark = process.output_mark()
        process.resize(38, 12)
        compact_wait, _, _, _ = self._v3_pty_controls(process, columns=38, height=12)
        compact_wait("Restored draft · Save in editor", after=mark)
        mark = process.output_mark()
        process.resize(100, 30)
        wait("Restored temporary draft", after=mark)
        self._wait_pty_pane(process, outline_text, clue, after=mark)
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait)
        select(tools, "Get outline help")
        click("Get outline help", "Restored temporary draft")
        process.wait_for_text("", readiness=lambda: not any("Editing locked" in row for row in rows()))
        self._wait_pty_pane(process, outline_text, clue)
        select(tools, "Outline actions")
        click("Discard temporary work", "Discard temporary work?")
        select(b"\x1b[B", "> Discard temporary work")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\r"), wait)
        select(tools, "Get outline help")
        click("Get outline help", "Write a line about your idea")
        wait("started.")
        select(original_tab, "Starting outline · Read only")
        select(b"\x1bOQ", "[Plot]")
        mark = process.output_mark()
        select(b"Direct clue\r", "Suggested edit")
        wait("History recording incomplete.", after=mark)
        process.wait_for_text("", readiness=lambda: not any("Editing locked" in row for row in rows()))
        self._choose_outline_action_pty("Apply suggestion", "Choose proposal preset", wait=wait, select=select, rows=rows)
        click("Use Essay", "Suggestion applied to temporary draft")
        self._wait_pty_pane(process, outline_text, "Direct sentence.")
        select(tools, "Outline actions")
        click("Discard temporary work", "Discard temporary work?")
        select(b"\x1b[B", "> Discard temporary work")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\r"), wait)
        self.assertEqual(document.read_bytes(), original)
        process.resize(112, 24)

    def _exercise_outline_review_pty(self, process: PtyCliProcess, document: Path, original: str, gate: Path) -> None:
        """Use the actual guide panes and actions on a saved substantive essay."""
        guide, draft, original_tab = b"\x1bOQ", b"\x1bOR", b"\x1bOS"
        todos, tools, confirm = b"\x1b[17~", b"\x1b[19~", b"\x1b[20~"
        saved = original.encode()
        head = subprocess.check_output(("git", "-C", str(document.parent), "rev-parse", "HEAD"))
        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)

        def open_help():
            select(tools, "Get outline help")
            click("Get outline help", "Outline help")

        def pane_text():
            return "\n".join(rows())

        def outline_text():
            return "\n".join(row[23:62] for row in rows())

        def plot_text():
            return "\n".join(row[63:] for row in rows())

        def settled():
            process.wait_for_text("", readiness=lambda: not any(
                any(label in row for label in ("Plot is preparing", "Plot is updating", "Waiting for Plot",
                                               "Evaluating overall outline", "Editing locked"))
                for row in rows()
            ))

        def action(label, expected):
            select(tools, "Outline actions")
            click(label, expected)
            settled()

        def answer(text, expected):
            if "[Plot]" not in rows()[3]:
                select(guide, "[Plot]")
            wait("[Plot]")
            gate.with_suffix(".started").unlink(missing_ok=True)
            gate.write_text("outline-review-guide", encoding="utf-8")
            try:
                mark = process.output_mark()
                process.send_bytes((text + "\r").encode())
                process.wait_for_text("", after=mark, readiness=lambda: gate.with_suffix(".started").exists()
                                      and "Input locked until reply" in plot_text())
                observed = text in {"Keep the walk.", "Fixture failure"}
                clock = r"(?:[1-9]\d*:\d{2}|0:(?!00)\d{2})" if text == "Keep the walk." else r"\d+:\d{2}"
                sent = rf"You · Sent\s*\n\s*{re.escape(text)}"

                def pending_turn():
                    frame = plot_text()
                    return bool(re.search(clock, frame) and re.search(sent, frame)
                                and "Input locked until reply" in frame and "[Send] Locked" in frame
                                and ("Reasoning observed" in frame) == observed
                                and ("Summary: Plot summary" in frame) == observed)

                process.wait_for_text("You · Sent", after=mark, readiness=pending_turn)
                if "Working outline" not in outline_text():
                    self.assertIn("Read only", outline_text())
                    self.assertNotIn("Evaluating overall outline", outline_text())
                    self.assertNotIn("Editing locked", outline_text())
                    self.assertRegex(plot_text(), rf"{clock} · Evaluating overall outline")
                    self.assertIn("[Send] Locked · Editing locked", plot_text())
                    self.assertIn("[Apply unavailable]", pane_text())
                    select(draft, "Working outline")
                process.wait_for_text("", after=mark, readiness=lambda: pending_turn()
                                      and "Evaluating overall outline" in outline_text()
                                      and "Editing locked" in outline_text())
                self.assertEqual("Reasoning observed" in plot_text(), observed)
                self.assertRegex(plot_text(), sent)
                self.assertIn(text, plot_text())
            finally:
                gate.unlink(missing_ok=True)
                gate.with_suffix(".started").unlink(missing_ok=True)
            settled()
            wait(expected)
            process.wait_for_text("", readiness=lambda: "Reasoning observed" not in pane_text()
                                  and "Summary: Plot summary" not in plot_text())

        def decide(label, reason, expected):
            select(b"\r", "TODO actions")
            click(label, label + " TODO")
            select((reason + "\r").encode(), expected)

        def counts(required, improvement, held):
            for label in (f"Required {required}", f"Improve {improvement}", f"Held {held}"):
                wait(label)

        select(b"\x1bOS", "Ask a specialist")
        select(b"Deadline probe", "Deadline probe")
        select(b"\x1b[20~", "173 seconds.")
        select(b"\x1b", "Choose references")
        self.assertEqual(document.read_bytes(), saved)
        gate.with_suffix(".timeout").touch()
        gate.with_suffix(".started").unlink(missing_ok=True)
        gate.write_text("outline-review-guide", encoding="utf-8")
        try:
            open_help()
            process.wait_for_text("", readiness=lambda: gate.with_suffix(".started").exists()
                                  and "Evaluating overall outline" in outline_text())
            self.assertIn("Editing locked", outline_text())
            def overlay_spinner():
                match = re.search(r"([|/\\-]) Evaluating overall outline", outline_text())
                return match[1] if match is not None else None
            first_spinner = overlay_spinner()
            self.assertIsNotNone(first_spinner)
            process.wait_for_text("", readiness=lambda: overlay_spinner() not in (None, first_spinner))
            process.send_bytes(draft + b"BLOCKED-EDIT\x7f\x1b[5~\x1b[6~" + confirm)
            process.wait_for_text("", readiness=lambda: "Evaluating overall outline" in outline_text())
            self.assertNotIn("BLOCKED-EDIT", pane_text())
            resize_mark = process.output_mark()
            process.resize(38, 12)
            _, _, _, pending_rows = self._v3_pty_controls(process, columns=38, height=12)
            process.wait_for_text("", after=resize_mark, readiness=lambda: "Evaluating" in "\n".join(pending_rows()))
            self.assertIn("Editing locked", "\n".join(pending_rows()))
            process.resize(100, 30)
            process.wait_for_text("", readiness=lambda: "Evaluating overall outline" in outline_text())
            select(guide, "[Plot]")
            self.assertIn("Input locked until reply", plot_text())
            self.assertNotIn("Sent", plot_text())
            process.send_bytes(draft)
            returned = process.output_mark()
            process.send_bytes(b"\x1b")
            # The retained loading screen initially still shows the previous editor.
            def returned_editor_locked():
                frame = rows()
                return ("Documents · core_documents/global_outline.md" in frame[0]
                        and any("Evaluating overall outline" in row for row in frame)
                        and any("Editing locked" in row for row in frame))
            process.wait_for_text("Editing locked", after=returned, readiness=returned_editor_locked)
            process.send_bytes(b"BLOCKED-EDITOR")
            select(tools, "Get outline help")
            self.assertNotIn("BLOCKED-EDITOR", pane_text())
            click("Get outline help", "Outline help")
            process.wait_for_text("", readiness=lambda: "Evaluating overall outline" in outline_text())
            self.assertNotIn("BLOCKED-EDITOR", pane_text())
        finally:
            gate.unlink(missing_ok=True)
            gate.with_suffix(".started").unlink(missing_ok=True)
        wait("173 seconds.")
        settled()
        self.assertFalse(gate.with_suffix(".timeout").exists())
        self.assertEqual(document.read_bytes(), saved)
        action("Reevaluate", "In progress")
        wait("In progress")
        counts(1, 1, 0)
        wait("Items and TODOs")
        wait("Working outline")
        wait("Intent complete")
        wait("Experience met I1")
        wait("Overall · R1")
        wait("Experience · I1")
        wait("Connect scenes")
        wait("Reason: Explain the")
        for quote in ("Intent: Walk slowly.", "Reflection: Awareness grew."):
            process.wait_for_text("", readiness=lambda: quote in " ".join(row[:22].strip() for row in rows()))
        self._wait_pty_pane(process, plot_text, "Warm bread.")
        wide = next(row for row in rows() if "Items and TODOs" in row and "Working outline" in row)
        self.assertEqual((wide.index("Items and TODOs"), wide.index("Working outline"), wide.index("Plot")), (1, 23, 63))
        self.assertEqual((wide[22], wide[62]), ("│", "│"))
        select(todos, "Working outline")
        collapsed = next(row for row in rows() if "Working outline" in row and "Plot" in row)
        self.assertEqual((collapsed.index("Working outline"), collapsed.index("Plot")), (1, 63))
        self.assertEqual(collapsed[62], "│")
        click("TODO <F6>", "Items and TODOs")
        click("[TODO] <F6>", "Working outline")
        select(todos, "Items and TODOs")

        mark = process.output_mark()
        process.resize(38, 12)
        narrow_wait, narrow_select, _, narrow_rows = self._v3_pty_controls(process, columns=38, height=12)
        narrow_wait("Required 1", after=mark)
        narrow_wait("Connect scenes", after=mark)
        narrow_select(draft, "[Outline]")
        narrow_select(b"\x1b[B" * 6, "Walk slowly.")
        narrow_select(guide, "[Plot]")
        narrow_wait("Plot · Request ended")
        narrow_wait("Agent response timed out after 173")
        narrow_select(b"\x1b[6~", "Connect purpose and experience.")
        narrow_select(b"\x1b[6~", "Suggested edit · Experience")
        narrow_select(b"\x1b[6~", "Warm bread.")
        self._wait_pty_pane(process, lambda: "\n".join(narrow_rows()), "Warm bread.", absent="Items and TODOs")
        self._wait_pty_pane(process, lambda: "\n".join(narrow_rows()), "Warm bread.", absent="Working outline")
        self.assertNotIn("Items and TODOs", "\n".join(narrow_rows()))
        self.assertNotIn("Working outline", "\n".join(narrow_rows()))
        mark = process.output_mark()
        process.resize(100, 30)
        self._wait_pty_pane(process, plot_text, "Warm bread.", after=mark)

        # Preview and rejection cannot change the actual outline draft.
        wait("Suggested edit · Experience")
        wait("Clarify the observation.")
        click("[Preview]", "Before · Read only")
        self._wait_pty_pane(process, outline_text, "Bread scent.", absent="Warm bread.")
        self.assertNotIn("Warm bread.", outline_text())
        click("[After]", "After · Read only")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertIn("Warm bread.", outline_text())
        select(draft, "Working outline")
        self._wait_pty_pane(process, outline_text, "Bread scent.", absent="Warm bread.")
        self.assertNotIn("Warm bread.", outline_text())
        click("[Reject]", "Rejected suggestion")
        self._wait_pty_pane(process, plot_text, "Rejected suggestion", absent="[Apply suggestion]")
        self.assertNotIn("[Apply suggestion]", pane_text())
        action("Reevaluate", "Suggested edit")
        # A direct edit invalidates the outstanding proposal even if the
        # author removes that edit before requesting a fresh proposal.
        wait("[Outline]")
        select(b" ", "Stale suggestion")
        self._wait_pty_pane(process, plot_text, "Stale suggestion", absent="[Apply suggestion]")
        self.assertNotIn("[Apply suggestion]", pane_text())
        process.send_bytes(b"\x7f")
        action("Reevaluate", "Suggested edit")
        click("[Apply suggestion]", "Evaluation needed")
        wait("[Outline]")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertIn("Warm bread.", outline_text())
        self.assertEqual(document.read_bytes(), saved)
        action("Reevaluate", "In progress")

        # A cross-linked overall task is counted once; author choices change
        # only review state and keep the substantive draft.
        click("Items and TODOs", "[TODO]")
        wait("Reason: Retain work.")
        wait("Related: Intent,")
        select(b"\r", "TODO actions")
        click("Start", "[Plot]")
        settled()
        click("Items and TODOs", "[TODO]")
        decide("Hold", "Later.", "Required work held")
        counts(1, 1, 1)
        wait("Overall · R1 held")
        decide("Reopen", "Reconsider.", "In progress")
        counts(1, 1, 0)
        decide("Exclude", "Author chose.", "Required met")
        counts(0, 1, 0)
        select(b"\x1b[B", "> I Add texture")
        decide("Complete", "Enough detail.", "Complete")
        counts(0, 0, 0)
        wait("Writer: completed")

        action("Working context", "A walking essay")
        wait("Pending: Keep the walk")
        click("[Correct with Plot]", "[Plot]")
        answer("Keep the walk.", "Complete")
        action("Working context", "Confirmed: Keep the walk")
        wait("Author evidence: Keep the walk.")
        answer("Partial assessment", "Evaluation incomplete")
        counts(0, 0, 0)
        action("Reevaluate", "Complete")
        answer("Fixture failure", "Plot could not complete")
        action("Reevaluate", "Complete")

        gate.write_text("outline-checkpoint-failure", encoding="utf-8")
        try:
            action("Reevaluate", "Temporary work:")
        finally:
            gate.unlink(missing_ok=True)
        self._choose_outline_action_pty("Retry checkpoint", "Temporary draft kept", wait=wait, select=select, rows=rows)
        self.assertEqual(document.read_bytes(), saved)
        gate.write_text("outline-checkpoint-failure", encoding="utf-8")
        try:
            self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait, "checkpoint")
        finally:
            gate.unlink(missing_ok=True)

        open_help()
        wait("Restored temporary draft")
        wait("[Outline]")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertIn("Warm bread.", outline_text())
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait)
        select(b"\x1b[B" * 6 + b"\x05 Current edit.", "Modified")
        open_help()
        wait("Source changed")
        select(original_tab, "Current edit.")
        self._wait_pty_pane(process, pane_text, "Current edit.", absent="Warm bread.")
        self.assertNotIn("Warm bread.", pane_text())
        select(draft, "Warm bread.")
        self._wait_pty_pane(process, pane_text, "Warm bread.", absent="Current edit.")
        self.assertNotIn("Current edit.", pane_text())
        self._resume_writing_editor(process, lambda: click("[Cancel]"), wait, "Modified")
        self.assertEqual(document.read_bytes(), saved)
        open_help()
        click("[Resume previous draft]", "Restored temporary draft")
        wait("[Outline]")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertIn("Warm bread.", outline_text())
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b"), wait, "Modified")
        select(b" More.", "Current edit. More.")
        open_help()
        click("[Start latest]", "Current edit. More.")
        wait("Suggested edit")
        settled()
        self._wait_pty_pane(process, outline_text, "Current edit. More.", absent="Warm bread.")
        self.assertNotIn("Warm bread.", outline_text())
        click("[Apply suggestion]", "Evaluation needed")
        wait("[Outline]")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertIn("Warm bread.", outline_text())
        self._resume_writing_editor(process, lambda: process.send_bytes(confirm), wait, "Modified")
        self.assertEqual(document.read_bytes(), saved)
        select(b"\x13", "Saved")
        self.assertEqual(document.read_text().count("Warm bread."), 1)
        self.assertIn("Current edit. More.", document.read_text())
        self.assertEqual(subprocess.check_output(("git", "-C", str(document.parent), "rev-parse", "HEAD")), head)
        saved_after_apply = document.read_bytes()
        open_help()
        wait("In progress")
        settled()
        answer("Argue city policy.", "Change preset")
        action("Change preset", "기본 조합: 논평")
        action("Show before conversion", "Before conversion · Read only")
        self._wait_pty_pane(process, outline_text, "Warm bread.")
        self.assertEqual(document.read_bytes(), saved_after_apply)
        action("Discard temporary work", "Discard temporary work?")
        select(b"\x1b[B", "> Discard temporary work")
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\r"), wait)
        process.resize(112, 24)

    def _exercise_structured_outline_pty(self, process: PtyCliProcess, document: Path, original: str, gate: Path) -> None:
        """Select structured field work in the real terminal and apply its Plot proposal."""
        process.resize(100, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=100, height=30)
        select(b"\x1b[19~", "Get outline help")
        click("Get outline help", "Required 1")
        wait("Items and TODOs")
        click("Items and TODOs", "[TODO]")
        wait("창작 의도")
        select(b"\r", "TODO actions")
        click("Hold", "Hold TODO")
        select(b"Later.\r", "Required work held")
        select(b"\r", "TODO actions")
        click("Reopen", "Reopen TODO")
        select(b"Continue.\r", "In progress")
        mark = process.output_mark()
        process.resize(38, 12)
        narrow_wait, _, _, _ = self._v3_pty_controls(process, columns=38, height=12)
        narrow_wait("Required 1", after=mark)
        mark = process.output_mark()
        process.resize(100, 30)
        wait("[Actions] <F8>", after=mark)
        wait("[TODO]")
        select(b"\x1b[19~", "Outline actions")
        click("Section status", "Section status ·")
        select(b"\x1b[A" * 8, "> 전체 개요")
        select(b"\x1b[B" * 3, "unwritten")
        select(b"\r", "[Plot]")
        select(b"Suggest an intention.\r", "Suggested edit")
        self._wait_pty_pane(process, lambda: "\n".join(row[63:] for row in rows()), "Reflect on the walk.")
        select(b"\x1b[19~", "Outline actions")
        click("Reject suggestion", "Suggestion rejected")
        click("Items and TODOs", "[TODO]")
        select(b"\r", "TODO actions")
        click("Start", "[Plot]")
        wait("Suggested edit")
        self._wait_pty_pane(process, lambda: "\n".join(row[63:] for row in rows()), "Reflect on the walk.")
        click("[Apply suggestion]", "Evaluation needed")
        self.assertEqual(document.read_text(), original)
        select(b"\x1b[19~", "Outline actions")
        gate.with_suffix(".started").unlink(missing_ok=True)
        gate.write_text("outline-structured-guide", encoding="utf-8")
        mark = process.output_mark()
        try:
            click("Reevaluate")
            process.wait_for_text("Reevaluating overall outline", after=mark,
                                  readiness=lambda: gate.with_suffix(".started").exists()
                                  and any("Editing locked" in row for row in rows())
                                  and "[Apply unavailable]" in rows()[-2])
            self.assertIn("[Apply unavailable]", "\n".join(rows()))
        finally:
            gate.unlink(missing_ok=True)
            gate.with_suffix(".started").unlink(missing_ok=True)

        def evaluation_ready():
            frame = rows()
            return (frame[1].strip() == "In progress"
                    and frame[2].strip() == "Required 1  Improve 0  Held 0 · Required content unmet"
                    and "[Apply to editor] <F9> [Close] <Esc>" in frame[-2]
                    and not any("Reevaluating overall outline" in row or "Editing locked" in row for row in frame))

        process.wait_for_text("Required 1  Improve 0  Held 0", after=mark, readiness=evaluation_ready)
        click("Retain or", "> R Retain or")
        select(b"\r", "TODO actions")
        click("Keep detail", "Keep detail TODO")
        select(b"Keep the detail.\r", "Complete")
        self.assertEqual(document.read_text(), original)
        self._resume_writing_editor(process, lambda: process.send_bytes(b"\x1b[20~"), wait, "Modified")
        self.assertEqual(document.read_text(), original)
        select(b"\x13", "Saved")
        self.assertIn("- 창작 의도: Reflect on the walk.", document.read_text())
        self.assertIn("- 주목한 내용: Bread scent.", document.read_text())
        process.resize(112, 24)

    def _exercise_session_history_pty(self, process: PtyCliProcess, document: Path, gate: Path, legacy_id: str) -> None:
        original = document.read_bytes()
        process.resize(112, 30)
        wait, select, click, rows = self._v3_pty_controls(process, columns=112, height=30)
        wait("<Ctrl+S>")

        def check_response() -> None:
            wait("! History")
            if not any("Stored advice" in line for line in rows()):
                wait("<PgDn>")
                select(b"\x1b[6~", "Stored advice")
            self.assertTrue(any("Stored advice" in line for line in rows()))
            self.assertRegex(" ".join(line[87:].strip(" │┃") for line in rows()), r"! History (?:recording )?incomplete")

        select(b"HISTORY-DRAFT", "Modified")
        select(b"\x1bOS", "Ask a specialist")
        select(b"Archive probe", "Archive probe")
        entered, accepted = gate.with_suffix(".started"), gate.with_suffix(".accepted")
        entered.unlink(missing_ok=True)
        accepted.unlink(missing_ok=True)
        gate.write_text("advice-history", encoding="utf-8")
        mark = process.output_mark()
        def pending(label="Waiting"):
            process.wait_for_text("", readiness=lambda: label in "\n".join(rows()) and entered.exists())
        try:
            process.send_bytes(b"\x1b[20~")
            pending("Sending")
            self.assertIn("Archive probe", "\n".join(rows()))
            self.assertNotIn("Reasoning observed", "\n".join(rows()))
            self.assertIn("Input locked", "\n".join(rows()))
            accepted.touch()
            pending()
            process.wait_for_text("", readiness=lambda: "Reasoning observed" in "\n".join(rows())
                                  and "Summary: Advice summary" in " ".join(line[87:].strip(" │┃") for line in rows()))
            self.assertIn("Archive probe", "\n".join(rows()))
            def composer_spinner():
                match = re.search(r"([|/\\-]) \d+:\d{2} · Question", "\n".join(rows()))
                return match[1] if match is not None else None
            first_spinner = composer_spinner()
            self.assertIsNotNone(first_spinner)
            process.wait_for_text("", readiness=lambda: composer_spinner() not in (None, first_spinner))
            process.send_bytes(b"\x1b[20~")
            click("Send")
            process.send_bytes(b"\x1b[5~\x1b[6~")
            pending()
            process.wait_for_text("", readiness=lambda: any(
                re.search(r"(?:[1-9]\d*:\d{2}|0:(?!00)\d{2})", row) for row in rows()[4:]
            ))
            # Detach the composer from focus and keep typing in the manuscript.
            select(b"\x1b", "Choose references")
            select(b"LIVE ", "HISTORY-DRAFTLIVE")
            process.send_bytes(b"\x7f" * len("LIVE "))
            select(b"\x1bOS", "Back")
            pending()
            self.assertIn("Archive probe", "\n".join(rows()))
            select(b"\x1b", "Choose references")
            select(b"\x1b[13~", "Select a specialist")
            select(b"2", "Character Custodian")
            select(b"\x1bOS", "Ask a specialist")
            select(b"Independent question", "Independent")
            select(b"\x1b[20~", "Independent reply")
            self.assertTrue(gate.exists(), "The first request must remain pending.")
            select(b"\x1b", "Choose references")
            select(b"\x1b[13~", "Select a specialist")
            select(b"1", "Plot")
            select(b"\x1bOS", "Back")
            pending()
            self.assertIn("Archive probe", "\n".join(rows()))
            asks = gate.with_suffix(".requests").read_text().splitlines()
            self.assertEqual(asks.count("Archive probe"), 1)
            self.assertEqual(asks.count("Independent question"), 1)
        finally:
            gate.unlink(missing_ok=True)
            entered.unlink(missing_ok=True)
            accepted.unlink(missing_ok=True)
        wait("Advice response", after=mark)
        self.assertNotIn("Reasoning observed", "\n".join(rows()))
        self.assertNotIn("Summary: Advice summary", " ".join(line[87:].strip(" │┃") for line in rows()))
        check_response()
        select(b"\x1b", "Choose references")
        select(b"\x0f", "Sign-in status")
        click("History", "Current advice")
        click("Current advice", "Advice response")
        check_response()
        select(b"\x1b", "Current advice")
        # The independent specialist request received a later history sequence
        # while Archive probe was waiting. Its row precedes the held request.
        wait("Independent que")
        self.assertNotIn("Archive probe", "\n".join(row[87:] for row in rows()))
        select(b"\x1b[6~", "Archive probe")
        click("Archive probe", "Transcript")
        select(b"\x1b[B" * 2 + b"\r", "Execution info")
        select(b"\r", "Response timeout")
        execution_rows = rows()[13:22]
        select(b"\x1b[6~", "Language · KO")
        self.assertRegex(" ".join(line[87:].strip(" │┃") for line in execution_rows + rows()[13:22]), r"Requested provider.*Response timeout · 173(?:\.0)? s.*Local elapsed \(invocat\s*ion\) · (?:< )?\d+\.\d{3} s")
        select(b"\x1b", "Execution info")
        select(b"\x1b[B" * 2, "Provider acc")
        select(b"\r", "fixture-turn")
        select(b"\x1b", "Execution det")
        select(b"\x1b", "Transcript")
        select(b"\x1b[A\r", "Input · Role")
        self.assertNotRegex("\n".join(rows()), r"Execution info|Response timeout|References|Provider accepted|Response fr")
        select(b"\x1b[B" * 2, "Stored advice")
        self.assertIn("Output · Raw", "\n".join(rows()))
        select(b"\r", '"message": "Stored')
        self.assertNotIn("Recorded events", "\n".join(rows()))
        select(b"\x1b[20~", '{"message":"Stored')
        self.assertNotIn("Response fr", "\n".join(rows()))
        select(b"\x1b", '"message": "Stored')
        select(b"\x1b", "Exchanges")
        select(b"\x1b[B", "Partial sketch")
        self.assertIn("Output · Par", "\n".join(rows()))
        select(b"\r", '"unfinished": [')
        self.assertIn('"two', "\n".join(rows()))
        select(b"\x1b[20~", '{"message":"Partial')
        self.assertIn('"two', "\n".join(rows()))
        self.assertNotIn("Response fr", "\n".join(rows()))
        select(b"\x1b", '"unfinished": [')
        select(b"\x1b", "Exchanges")
        select(b"\x1b", "Transcript")
        select(b"\x1b[B" * 2 + b"\r", "No reference evidence")
        select(b"\x1b", "Transcript")
        select(b"\x1b", "Archive probe")
        select(b"\x1b[5~", "Filters")
        click("Filters", "Conversation")
        select(b"\r\x1b[6~", legacy_id[:6])
        click(f"{legacy_id[:6]}…{legacy_id[-4:]}", "Filters")
        select(b"\x1b", "Earlier offline")
        click("Earlier offline", "Transcript")
        select(b"\x1b[B\r", "Legacy model input")
        self.assertNotIn("Requested provider", "\n".join(rows()))
        select(b"\x1b", "Transcript")
        select(b"\x1b[B\r", "Execution info")
        select(b"\r", "Unconfirmed")
        self.assertRegex(" ".join(line[87:].strip(" │┃") for line in rows()), r"Requested provider.*Unconfirmed")
        select(b"\x1b", "Execution det")
        select(b"\x1b", "Transcript")
        select(b"\x1b", "Filters")
        click("Filters", "Conversation")
        select(b"\x1b[6~", "Clear filters")
        click("Clear filters")
        select(b"\x1b", "Independent que")
        click("Filters", "Conversation")
        click("Activity", "Review")
        click("Review", "Filters")
        select(b"\x1b", "No matching activities")
        click("Filters", "Conversation")
        select(b"\x1b[6~", "Clear filters")
        click("Clear filters")
        select(b"\x1b", "Independent que")
        resize_mark = process.output_mark()
        process.resize(38, 12)
        compact_wait, compact_select, _, compact_rows = self._v3_pty_controls(process, columns=38, height=12)
        compact_wait("Filters", after=resize_mark)
        self.assertTrue(any("Back" in row and "Esc" in row for row in compact_rows()))
        compact_select(b"\x1b", "Conversations")
        compact_select(b"\x1b", "Show advice")
        resize_mark = process.output_mark()
        process.resize(112, 30)
        wait("HISTORY-DRAFT", after=resize_mark)
        select(b"\x0f", "Sign-in status")
        click("Conversations", "Unrelated")
        click("Unrelated", "Saved turns")
        self.assertNotIn("! History", "\n".join(row[87:] for row in rows()))
        click("Saved turns", "No turns yet.")
        self.assertNotIn("! History", "\n".join(row[87:] for row in rows()))
        select(b"\x1b", "Follow-up")
        select(b"\x1b", "Sign-in status")
        select(b"\x1b", "Choose references")
        self.assertEqual(document.read_bytes(), original)
        select(b"\x7f" * len("HISTORY-DRAFT"), "Saved")
        self.assertEqual(document.read_bytes(), original)
        process.resize(112, 24)

    def _exercise_archive_controls_pty(self) -> None:
        """Read and copy exact v2 data through visible controls without source mutation."""
        from hashlib import sha256
        from story_writing_agents.workspace.session_resources import provision_session_resources

        archive = pristine_initialized_workspace(self)
        archive_contents = representative_archive()
        with WorkspaceConversationStorageMutationCoordinator(archive).borrow(timeout_seconds=2) as lease:
            compose_filesystem_conversation_archive(archive).import_archive(lease, archive_contents)
        manuscript = "core_documents/global_outline.md"
        payload = "첫째 줄\r\nSecond line\r마지막 줄\n".encode("utf-8")
        (archive.root / manuscript).write_bytes(payload)
        before = workspace_snapshot(archive.root)
        destination = (self.temporary_root / "v3-copy-destination").resolve()
        with workspace_git_identity():
            initialize_writing_workspace(destination)
            receiver = provision_session_resources(destination, "receiver")
        copied = receiver.identity.worktree_root / manuscript
        home = "Archived conversations   READ ONLY"
        process = self._spawn_command(
            (sys.executable, "-m", "story_writing_agents", "--terminal"), cwd=archive.root,
            environment_overrides={"TERM": "xterm-256color", "XDG_CONFIG_HOME": str(self.temporary_root)},
            terminal_columns=112,
        )
        wait, select, click, rows = self._v3_pty_controls(process)
        first = wait("Original v2 records are read only")
        self.assertIn(home, first)
        self.assertNotIn("story[archive]>", first)
        process.resize(38, 12)
        _, compact_select, compact_click, _ = self._v3_pty_controls(process, columns=38, height=12)
        compact_select(b"\t", "Archive · Conversations")
        compact_click("[More actions] <PgDn>", "[Settings]")
        compact_select(b"\x1b[5~", "Archive · Conversations")
        process.resize(112)
        select(b"\t", home)
        select(b"/conversation new blocked\x1bOP", "Archive help")
        select(b"\x1b", home)

        click("Include archived] <Space>", "[x] Include archived")
        select(b" ", "[ ] Include archived")
        self.assertNotIn("conversation_unknown", "\n".join(rows()))
        select(b" ", "[x] Include archived")
        click("Find a conversation", "Find a conversation · blank clears the filter")
        select(b"Archived outcome unknown\r", "Open transcript")
        click("Open transcript", "Original event ID")
        self.assertIn("session_a/conversation_unknown", "\n".join(rows()))
        click("[All records]", "Show last 1 event")
        click("Count · 1", "Transcript count")
        select(b"2\r", "Show last 2 events")
        click("Start at sequence ·", "Start at sequence")
        select(b"17\r", "Read from sequence 17")
        select(b"\x1bOQ", "Last 2 events")
        click("[Last 2 events]", "Read from sequence 17")
        self.assertIn("From · 17", select(b"\x1bOR", "#17  "))
        select(b"\x1b", "[Search records] <8>")

        select(b"8", "Search saved records")
        select(b"Consult specialists\r", "Maximum record matches")
        select(b"1\r", "session_a/conversation_completed")
        click("session_a/conversation_completed", "Original event ID")
        select(b"\x1b", "Search records ·")
        select(b"\x1b", home)
        self.assertEqual(workspace_snapshot(archive.root), before)

        def prepare_copy(expected: str) -> None:
            source_option = f"[{manuscript}]"
            click("Copy Markdown…", source_option)
            click(source_option, "Choose another workspace folder")
            click("Choose another workspace folder", "Destination v3 workspace folder")
            select((str(destination) + "\r").encode(), "receiver")
            click("[receiver]", "Copy destination")
            click("Use the same relative path", expected)

        approval = "[Confirm copy to v3] <F9>"
        prepare_copy(approval)
        frame = "".join(row.rstrip() for row in rows())
        for detail in ("Confirm Markdown copy", f"V2 · {manuscript}", f"V3 · {copied}", "Destination session · receiver", ">[Back] <Esc>"):
            self.assertIn(detail, frame)
        select(b"\x1b", home)
        self.assertEqual(copied.read_bytes(), b"")
        prepare_copy(approval)
        self.assertIn(f"Saved archive copy · {manuscript}", click(approval, "Markdown copied to v3"))
        self.assertEqual(copied.read_bytes(), payload)
        self.assertEqual((destination / manuscript).read_bytes(), b"")
        click("Done", home)
        prepare_copy("Choose a new manuscript or an empty core document in the v3 session.")
        self.assertEqual(copied.read_bytes(), payload)

        exported = (self.temporary_root / "archive.json").resolve()
        export_label = "[Export archive] <E>"

        def confirm_export() -> None:
            click("[Expor", "New archive export path")
            result = select((str(exported) + "\r").encode(), export_label)
            self.assertIn("Confirm archive export", result)
            frame = "".join(row.rstrip() for row in rows())
            self.assertIn(f"Source archive · {archive.root}", frame)
            self.assertIn(f"Destination · {exported}", frame)

        confirm_export()
        self.assertFalse(exported.exists())
        select(b"\x1b", home)
        self.assertFalse(exported.exists())
        confirm_export()
        expected_export = serialize_conversation_archive(archive_contents)
        receipt = select(b"e", f"SHA-256 {sha256(expected_export).hexdigest()}")
        self.assertIn("Archive exported", receipt)
        self.assertEqual(exported.read_bytes(), expected_export)
        select(b"\x1b", home)
        click("[Quit]")
        self._assert_v3_pty_restored(process)
        self.assertNotIn("awaiting_confirmation", process.normalized_text)
        self.assertEqual(workspace_snapshot(archive.root), before)
        self.assertFalse((self.temporary_root / "story-writing-agents" / "recent-workspaces.json").exists())
        self.assertFalse(self.provider_log.exists())

    def test_conversation_management_routes_controls_and_main_interrupt(
        self,
    ) -> None:
        """Cover retained conversation management and main-input cleanup."""
        gate = self.temporary_root / "progress-block"
        release = gate.with_suffix(".release")
        probe = self._spawn_python("""
import asyncio, os, sys, time
from pathlib import Path
from story_writing_agents.interactive_terminal._core import build_stream_terminal, InteractiveAdvisoryProgress, InteractiveInputLifecycle
from story_writing_agents.interactive_terminal import Message, MessagePresentation, InteractiveSemanticOutput
terminal = build_stream_terminal(input, sys.stdin, sys.stdout)
progress = InteractiveAdvisoryProgress(terminal)
progress.begin()
async def operation():
    gate = Path(os.environ["STORY_PTY_PROGRESS_GATE"])
    gate.touch(); deadline = time.monotonic() + 5
    while not gate.with_suffix(".release").exists():
        if time.monotonic() > deadline: raise RuntimeError("parent block watchdog expired")
    await asyncio.sleep(5)
with InteractiveInputLifecycle(terminal).session():
    InteractiveSemanticOutput(terminal).write_component(Message("Lead", "RESIZE_COMPLETE 界 é", presentation=MessagePresentation.CHAT_BLOCK))
    terminal.read_main()
    try: asyncio.run(progress.run(operation(), keep_frame=False))
    except KeyboardInterrupt: print("PROGRESS_INTERRUPTED", flush=True)
print("PROGRESS_FINAL", flush=True)
""", environment_overrides={"TERM": "xterm-256color", "STORY_PTY_PROGRESS_GATE": str(gate)})
        try:
            probe.wait_for_text("story[lobby]> ")
            for width in (47, 100):
                mark = probe.output_mark(); probe.resize(width, 24)
                probe.wait_for_text("RESIZE_COMPLETE", after=mark, timeout=2)
                probe.wait_for_text("story[lobby]> ", after=mark, timeout=2)
            probe.send_line("continue")
            probe.wait_for_text("Working", readiness=gate.exists)
            mark = probe.output_mark()
            probe.resize(47, 12)
            probe.wait_for_text("Working", after=mark, timeout=1, readiness=lambda:
                len(set(re.findall(r"\[([^\]\r\n]+)\] \d\d:\d\d:\d\d", probe.text_after(mark)))) >= 3)
            self.assertFalse(release.exists())
        finally:
            release.touch()
        probe.send_interrupt()
        probe.wait_for_text("PROGRESS_FINAL")
        self.assertEqual(probe.wait_for_exit(), 0)
        self.assertIn("PROGRESS_INTERRUPTED", probe.normalized_text)
        self.assertNotIn("animation unavailable", probe.normalized_text.casefold())
        self.assertNotIn("Working", probe.normalized_text.split("PROGRESS_FINAL", 1)[1])
        self.assertEqual(probe.final_terminal_attributes, probe.original_terminal_attributes)
        for edit_query in (False, True):
            self._exercise_external_library_pty(edit_query=edit_query)
        for signum in (signal.SIGTERM, signal.SIGHUP):
            self._exercise_external_library_pty(edit_query=False, termination_signal=signum)
            self._exercise_external_library_pty(edit_query=False, termination_signal=signum, termination_during_view=True)
        self._exercise_markdown_editor_pty()
        for provider in ("codex", "antigravity"):
            self._assert_auth_code_returns_to_story(provider)

        process = self._spawn_cli(())
        process.wait_for_text("story[lobby]> ")
        mark = process.output_mark()
        process.send_text("\n\n \u2003\n")
        process.wait_for_text("Enter a message or slash command.", after=mark)
        mark = process.output_mark()
        process.send_line("/xz")
        rejected = process.wait_for_text("unknown command: /xz", after=mark)
        self.assertNotIn("Interactive error", rejected)
        mark = process.output_mark()
        process.send_line("/session create alpha")
        accepted = process.wait_for_text("story[alpha]> ", after=mark)
        self.assertNotIn("unknown command: /xz", accepted)

        mark = process.output_mark()
        process.send_line("/conversation new First Subject")
        created_output = process.wait_for_text("Subject: First Subject", after=mark)
        match = re.search(
            r"Created and focused ([A-Za-z0-9_-]+) \| Subject: First Subject",
            created_output,
        )
        self.assertIsNotNone(match, created_output)
        assert match is not None
        first_handle = match.group(1)

        process.send_line("/conversation new Second Subject")
        process.wait_for_text("Subject: Second Subject")
        mark = process.output_mark()
        process.send_line("/conversation list")
        listed = process.wait_for_text("First Subject", after=mark)
        process.wait_for_text("Second Subject", after=mark)
        process.wait_for_text("story[alpha]> ", after=mark)
        self.assertIn("focused", listed)

        process.send_line(f"/conversation resume {first_handle}")
        process.wait_for_text("Current focus: ")
        process.send_line("/conversation subject Renamed Subject")
        process.wait_for_text("Subject: Renamed Subject")
        mark = process.output_mark()
        process.send_line("/conversation archive")
        confirmation = process.wait_for_text("default=no", after=mark)
        self.assertIn("Confirmation", confirmation)
        self.assertIn("KEYS", confirmation)
        ready_mark = process.output_mark()
        process.send_line("yes")
        process.wait_for_text("Archived ", after=ready_mark)
        process.wait_for_text("Subject: Second Subject", after=ready_mark)
        process.wait_for_text("story[alpha]> ", after=ready_mark)

        mark = process.output_mark()
        process.send_text("cancel me")
        process.send_interrupt()
        process.wait_for_text("story[alpha]> ", after=mark)
        process.send_line("/quit")
        self.assertEqual(process.wait_for_exit(), 0, process.normalized_text)

        catalog = FilesystemConversationCatalog(self.workspace)
        conversations = catalog.list("alpha", include_archived=True)
        self.assertEqual(len(conversations), 2)
        by_subject = {item.subject: item for item in conversations}
        self.assertIs(by_subject["Renamed Subject"].status, ConversationStatus.ARCHIVED)
        successor = by_subject["Second Subject"]
        self.assertIs(successor.status, ConversationStatus.ACTIVE)
        self.assertEqual(
            load_default_conversation(self.workspace, "alpha"),
            successor.conversation_id,
        )
        events = FilesystemCollaborationEventStore(
            self.workspace,
            catalog=catalog,
        ).read("alpha", successor.conversation_id)
        self.assertEqual(events, ())
        self.assertFalse(self.provider_log.exists())
        self.assertFalse(self.workspace.path(f"{_SESSION_DIRECTORY}/alpha.access.json").exists())
        self._exercise_writing_controls_pty()
        self._exercise_recent_workspace_controls_pty()
        self._exercise_archive_controls_pty()












if __name__ == "__main__":
    unittest.main()
