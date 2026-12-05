"""Pure canonical schema-v2 workspace definition and scaffold bytes."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from ..agents import (
    AGENT_SPECS,
    COMMON_BEHAVIOR_POLICY_FILE,
    ROSTER,
    SPECIALIST_COLLABORATION_POLICY_FILE,
)
from ..errors import (
    SessionIdError,
    WorkspaceFormatError,
    WorkspaceSecurityError,
    WorkspaceVersionUnsupportedError,
)
from ..git.session_contracts import (
    GIT_SESSION_BRANCH_PREFIX as SESSION_BRANCH_PREFIX,
    GIT_SESSION_INTERNAL_REF_PREFIX as SESSION_INTERNAL_REF_PREFIX,
    GIT_SESSION_WORKTREE_SIBLING_SUFFIX as SESSION_WORKTREE_SIBLING_SUFFIX,
)
from .policy_material import (
    DEFAULT_AGENT_PROMPTS,
    DEFAULT_PERSONA,
    DEFAULT_SHARED_AGENT_POLICIES,
)


WORKSPACE_SCHEMA_VERSION = 2
WRITING_WORKSPACE_SCHEMA_VERSION = 3
WORKSPACE_MARKER_PATH = "config/workspace.json"
WORKSPACE_INITIALIZATION_JOURNAL_PATH = ".story-writing-agents-initialize-v2.json"
WRITING_WORKSPACE_INITIALIZATION_JOURNAL_PATH = ".story-writing-agents-initialize-v3.json"
_SAFE_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_SAFE_TEMPLATE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_DIGEST = re.compile(r"[0-9a-f]{64}")

CANONICAL_CORE_DOCUMENT_PATHS = (
    "core_documents/character_sheets.md",
    "core_documents/global_outline.md",
    "core_documents/narrative_rules.md",
    "core_documents/part_outlines.md",
)

WORKSPACE_DIRECTORIES: tuple[str, ...] = (
    "config/agents/common",
    "config/agents/lead_orchestrator",
    "config/agents/plot_architect",
    "config/agents/character_custodian",
    "config/agents/execution_specialist",
    "config/agents/specialist_collaboration",
    "config/persona_templates/alternative_templates",
    "core_documents",
    "agent_states/orchestrator_state/conversation_defaults",
    "agent_states/orchestrator_state/consensus_materials/v1",
    "agent_states/orchestrator_state/consensus_workflows/v2",
    "agent_states/orchestrator_state/sessions",
    "agent_states/orchestrator_state/provider_sessions",
    "agent_states/plot_architect_state",
    "agent_states/character_custodian_state",
    "agent_states/execution_specialist_state",
    "debug_logs",
    "discussion_logs",
    "manuscript",
)

WRITING_WORKSPACE_DIRECTORIES = (
    "config/persona_templates/alternative_templates",
    "core_documents",
    "agent_states/orchestrator_state/sessions",
    "debug_logs",
    "discussion_logs",
    "manuscript",
)


def validate_workspace_template_name(value: str) -> str:
    """Return one safe persona-template identity without filesystem access."""

    if not isinstance(value, str) or _SAFE_TEMPLATE_NAME.fullmatch(value) is None:
        raise WorkspaceSecurityError(
            "persona template name contains unsafe characters"
        )
    return value

DEFAULT_SYSTEM_CONFIG = MappingProxyType(
    {
        "language": "KO",
        "persona": "default_kim_eun_hee",
        "max_debate_rounds": 1,
        "codex_model": None,
        "codex_reasoning_effort": None,
        "antigravity_model": None,
        "antigravity_effort": None,
        "default_backend": None,
        "conversation_storage_backend": "filesystem",
        "show_message_details": False,
        "conversation_rag_provider": None,
        "conversation_rag_automatic": False,
    }
)

DEFAULT_AGENT_CONFIGS = MappingProxyType(
    {
        agent_id: MappingProxyType(
            {
                "backend": None,
                "language": None,
                "persona": None,
                "codex_model": None,
                "codex_reasoning_effort": None,
                "antigravity_model": None,
                "antigravity_effort": None,
            }
        )
        for agent_id in ROSTER
    }
)


_GITKEEP_PATHS = (
    "agent_states/character_custodian_state/.gitkeep",
    "agent_states/execution_specialist_state/.gitkeep",
    "agent_states/orchestrator_state/.gitkeep",
    "agent_states/orchestrator_state/conversation_defaults/.gitkeep",
    "agent_states/orchestrator_state/sessions/.gitkeep",
    "agent_states/plot_architect_state/.gitkeep",
    "config/persona_templates/alternative_templates/.gitkeep",
    "debug_logs/.gitkeep",
    "discussion_logs/.gitkeep",
    "manuscript/.gitkeep",
)


@dataclass(frozen=True, slots=True)
class WorkspaceSessionTopology:
    """The one schema-v2 session naming policy, without materialized resources."""

    branch_prefix: str = SESSION_BRANCH_PREFIX
    internal_ref_prefix: str = SESSION_INTERNAL_REF_PREFIX
    worktree_sibling_suffix: str = SESSION_WORKTREE_SIBLING_SUFFIX

    def __post_init__(self) -> None:
        if (
            self.branch_prefix != SESSION_BRANCH_PREFIX
            or self.internal_ref_prefix != SESSION_INTERNAL_REF_PREFIX
            or self.worktree_sibling_suffix != SESSION_WORKTREE_SIBLING_SUFFIX
        ):
            raise WorkspaceFormatError("workspace topology is invalid")


@dataclass(frozen=True, slots=True)
class WorkspaceV2Marker:
    """The exact schema-v2 workspace marker value."""

    schema_version: int = WORKSPACE_SCHEMA_VERSION
    session_topology: WorkspaceSessionTopology = field(
        default_factory=WorkspaceSessionTopology
    )

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int:
            raise WorkspaceFormatError("workspace schema version is invalid")
        if self.schema_version != WORKSPACE_SCHEMA_VERSION:
            raise WorkspaceVersionUnsupportedError(
                "workspace version is unsupported; migration and compatibility "
                "are unsupported, so create a new workspace"
            )
        if type(self.session_topology) is not WorkspaceSessionTopology:
            raise WorkspaceFormatError("workspace topology is invalid")


@dataclass(frozen=True, slots=True)
class WorkspaceInitializationJournal:
    """The exact durable initialization recovery marker."""

    manifest_digest: str
    schema_version: int = WORKSPACE_SCHEMA_VERSION
    state: str = "initializing"

    def __post_init__(self) -> None:
        if (
            type(self.manifest_digest) is not str
            or _DIGEST.fullmatch(self.manifest_digest) is None
        ):
            raise WorkspaceFormatError("workspace initialization journal is invalid")
        if type(self.schema_version) is not int:
            raise WorkspaceFormatError("workspace initialization journal is invalid")
        if self.schema_version != WORKSPACE_SCHEMA_VERSION:
            raise WorkspaceVersionUnsupportedError(
                "workspace version is unsupported; migration and compatibility "
                "are unsupported, so create a new workspace"
            )
        if self.state != "initializing":
            raise WorkspaceFormatError("workspace initialization journal is invalid")


@dataclass(frozen=True, slots=True)
class WorkspaceScaffoldEntry:
    """One exact initializer-owned regular file."""

    path: str
    content: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.path) is not str or not self.path:
            raise WorkspaceFormatError("workspace scaffold path is invalid")
        if type(self.content) is not bytes:
            raise WorkspaceFormatError("workspace scaffold content is invalid")


def validate_workspace_identifier(value: str, *, label: str = "session ID") -> str:
    """Validate the exact session identifier grammar recorded by schema v2."""

    if not isinstance(value, str) or _SAFE_IDENTIFIER.fullmatch(value) is None:
        raise SessionIdError(f"{label} must match [A-Za-z0-9][A-Za-z0-9_-]{{0,63}}")
    return value


def encode_workspace_marker(marker: WorkspaceV2Marker | None = None) -> bytes:
    """Encode the one canonical marker as strict UTF-8 with a trailing newline."""

    supplied = marker or WorkspaceV2Marker()
    if type(supplied) is not WorkspaceV2Marker:
        raise WorkspaceFormatError("workspace marker is invalid")
    try:
        if type(supplied.session_topology) is not WorkspaceSessionTopology:
            raise WorkspaceFormatError("workspace topology is invalid")
        value = WorkspaceV2Marker(
            schema_version=supplied.schema_version,
            session_topology=WorkspaceSessionTopology(
                branch_prefix=supplied.session_topology.branch_prefix,
                internal_ref_prefix=supplied.session_topology.internal_ref_prefix,
                worktree_sibling_suffix=(
                    supplied.session_topology.worktree_sibling_suffix
                ),
            ),
        )
    except WorkspaceFormatError:
        raise
    except Exception:
        raise WorkspaceFormatError("workspace marker is invalid") from None
    payload = {
        "schema_version": value.schema_version,
        "session_topology": {
            "branch_prefix": value.session_topology.branch_prefix,
            "internal_ref_prefix": value.session_topology.internal_ref_prefix,
            "worktree_sibling_suffix": value.session_topology.worktree_sibling_suffix,
        },
    }
    return _canonical_json(payload)


def decode_workspace_marker(payload: bytes) -> WorkspaceV2Marker:
    """Decode only the exact canonical schema-v2 marker bytes."""

    value = _decode_exact_json(payload, label="workspace marker")
    if (
        isinstance(value, dict)
        and type(value.get("schema_version")) is int
        and value["schema_version"] != WORKSPACE_SCHEMA_VERSION
    ):
        raise WorkspaceVersionUnsupportedError(
            "workspace version is unsupported; migration and compatibility "
            "are unsupported, so create a new workspace"
        )
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "session_topology",
    }:
        raise WorkspaceFormatError("workspace marker is invalid")
    version = value["schema_version"]
    if type(version) is not int:
        raise WorkspaceFormatError("workspace schema version is invalid")
    if version != WORKSPACE_SCHEMA_VERSION:
        raise WorkspaceVersionUnsupportedError(
            "workspace version is unsupported; migration and compatibility "
            "are unsupported, so create a new workspace"
        )
    topology = value["session_topology"]
    if not isinstance(topology, dict) or set(topology) != {
        "branch_prefix",
        "internal_ref_prefix",
        "worktree_sibling_suffix",
    }:
        raise WorkspaceFormatError("workspace topology is invalid")
    marker = WorkspaceV2Marker(
        schema_version=version,
        session_topology=WorkspaceSessionTopology(
            branch_prefix=topology["branch_prefix"],
            internal_ref_prefix=topology["internal_ref_prefix"],
            worktree_sibling_suffix=topology["worktree_sibling_suffix"],
        ),
    )
    if encode_workspace_marker(marker) != payload:
        raise WorkspaceFormatError("workspace marker is not canonical")
    return marker


def encode_writing_workspace_marker() -> bytes:
    """Encode the canonical schema-v3 marker with the guarded Git topology."""

    topology = WorkspaceSessionTopology()
    return _canonical_json({
        "schema_version": WRITING_WORKSPACE_SCHEMA_VERSION,
        "session_topology": {
            "branch_prefix": topology.branch_prefix,
            "internal_ref_prefix": topology.internal_ref_prefix,
            "worktree_sibling_suffix": topology.worktree_sibling_suffix,
        },
    })


def decode_writing_workspace_marker(payload: bytes) -> None:
    """Require exact schema-v3 marker bytes without reinterpreting a v2 marker."""

    value = _decode_exact_json(payload, label="workspace marker")
    if isinstance(value, dict) and type(version := value.get("schema_version")) is int:
        if version != WRITING_WORKSPACE_SCHEMA_VERSION:
            raise WorkspaceVersionUnsupportedError("The active writing workspace must use schema v3.")
    if payload != encode_writing_workspace_marker():
        raise WorkspaceFormatError("workspace marker is not canonical")


def workspace_marker_version(payload: bytes) -> int:
    """Identify only exact supported markers, preserving both frozen encodings."""

    value = _decode_exact_json(payload, label="workspace marker")
    if type(value) is not dict or type(version := value.get("schema_version")) is not int:
        raise WorkspaceFormatError("workspace schema version is invalid")
    if version == WORKSPACE_SCHEMA_VERSION:
        decode_workspace_marker(payload)
    elif version == WRITING_WORKSPACE_SCHEMA_VERSION:
        decode_writing_workspace_marker(payload)
    else:
        raise WorkspaceVersionUnsupportedError("The workspace schema version is unsupported.")
    return version


def encode_initialization_journal(
    journal: WorkspaceInitializationJournal,
) -> bytes:
    """Encode the exact initialization journal with a trailing newline."""

    if type(journal) is not WorkspaceInitializationJournal:
        raise WorkspaceFormatError("workspace initialization journal is invalid")
    try:
        value = WorkspaceInitializationJournal(
            manifest_digest=journal.manifest_digest,
            schema_version=journal.schema_version,
            state=journal.state,
        )
    except WorkspaceFormatError:
        raise
    except Exception:
        raise WorkspaceFormatError(
            "workspace initialization journal is invalid"
        ) from None
    return _canonical_json(
        {
            "manifest_digest": value.manifest_digest,
            "schema_version": value.schema_version,
            "state": value.state,
        }
    )


def decode_initialization_journal(payload: bytes) -> WorkspaceInitializationJournal:
    """Decode only one exact canonical initialization journal."""

    value = _decode_exact_json(payload, label="workspace initialization journal")
    if not isinstance(value, dict) or set(value) != {
        "manifest_digest",
        "schema_version",
        "state",
    }:
        raise WorkspaceFormatError("workspace initialization journal is invalid")
    journal = WorkspaceInitializationJournal(
        manifest_digest=value["manifest_digest"],
        schema_version=value["schema_version"],
        state=value["state"],
    )
    if encode_initialization_journal(journal) != payload:
        raise WorkspaceFormatError("workspace initialization journal is not canonical")
    return journal


def encode_writing_initialization_journal(manifest_digest: str) -> bytes:
    """Encode an exact recovery record for the new v3 initializer."""

    WorkspaceInitializationJournal(manifest_digest)
    return _canonical_json({
        "manifest_digest": manifest_digest,
        "schema_version": WRITING_WORKSPACE_SCHEMA_VERSION,
        "state": "initializing",
    })


def decode_writing_initialization_journal(payload: bytes) -> str:
    """Return the exact v3 baseline digest from its canonical recovery record."""

    value = _decode_exact_json(payload, label="workspace initialization journal")
    if type(value) is not dict or encode_writing_initialization_journal(value.get("manifest_digest")) != payload:
        raise WorkspaceFormatError("workspace initialization journal is not canonical")
    return value["manifest_digest"]


def canonical_initializer_scaffold() -> tuple[WorkspaceScaffoldEntry, ...]:
    """Return the complete exact initializer manifest selection."""

    entries: dict[str, bytes] = {
        WORKSPACE_MARKER_PATH: encode_workspace_marker(),
        ".gitignore": (
            b"/agent_states/*\n"
            b"/config/.conversation_storage.lock\n"
            b"/debug_logs/*\n"
            b"/discussion_logs/*\n"
        ),
        "config/system_defaults.json": _canonical_json(dict(DEFAULT_SYSTEM_CONFIG)),
        "config/agent_configs.json": _canonical_json(
            {agent_id: dict(DEFAULT_AGENT_CONFIGS[agent_id]) for agent_id in ROSTER}
        ),
        "config/persona_templates/default_kim_eun_hee.md": DEFAULT_PERSONA.encode(),
        **{
            AGENT_SPECS[agent_id].system_prompt_file: DEFAULT_AGENT_PROMPTS[
                agent_id
            ].encode()
            for agent_id in ROSTER
        },
        **{
            path: DEFAULT_SHARED_AGENT_POLICIES[path].encode()
            for path in (
                COMMON_BEHAVIOR_POLICY_FILE,
                SPECIALIST_COLLABORATION_POLICY_FILE,
            )
        },
        **{path: b"" for path in _GITKEEP_PATHS},
        **{path: b"" for path in CANONICAL_CORE_DOCUMENT_PATHS},
    }
    result = tuple(
        WorkspaceScaffoldEntry(path, entries[path])
        for path in sorted(entries, key=lambda item: item.encode("utf-8"))
    )
    if len(result) != 25:
        raise WorkspaceFormatError("workspace scaffold definition is invalid")
    return result


def canonical_writing_initializer_scaffold() -> tuple[WorkspaceScaffoldEntry, ...]:
    """Return the v3 baseline files needed for user editing and local sessions."""

    entries = {
        WORKSPACE_MARKER_PATH: encode_writing_workspace_marker(),
        ".gitignore": b"/agent_states/*\n/debug_logs/*\n/discussion_logs/*\n",
        "config/system_defaults.json": _canonical_json({
            "language": DEFAULT_SYSTEM_CONFIG["language"],
            "persona": DEFAULT_SYSTEM_CONFIG["persona"],
            "default_backend": "codex",
        }),
        "config/agent_configs.json": _canonical_json({agent_id: {} for agent_id in ROSTER}),
        "config/persona_templates/default_kim_eun_hee.md": DEFAULT_PERSONA.encode(),
        **{
            path: b""
            for path in _GITKEEP_PATHS
            if not path.startswith("agent_states/") or path.startswith((
                "agent_states/orchestrator_state/.gitkeep",
                "agent_states/orchestrator_state/sessions/",
            ))
        },
        **{path: b"" for path in CANONICAL_CORE_DOCUMENT_PATHS},
    }
    return tuple(WorkspaceScaffoldEntry(path, entries[path]) for path in sorted(entries))


def _canonical_json(value: Any) -> bytes:
    try:
        return (
            json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeError):
        raise WorkspaceFormatError("workspace schema value is invalid") from None


def _decode_exact_json(payload: bytes, *, label: str) -> Any:
    if type(payload) is not bytes:
        raise WorkspaceFormatError(f"{label} is invalid")

    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate")
            result[key] = value
        return result

    try:
        text = payload.decode("utf-8", errors="strict")
        return json.loads(text, object_pairs_hook=reject_duplicates)
    except (UnicodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise WorkspaceFormatError(f"{label} is invalid") from None


__all__: list[str] = []
