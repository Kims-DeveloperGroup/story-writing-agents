# Python Module Index

## Purpose
This is the current navigation map for production Python under
`src/story_writing_agents/`. It groups importable units by responsibility instead of
duplicating implementation detail. The source tree and package exports remain the source
of truth; update this map when a module moves between subsystems, a public facade changes,
or resource ownership/dependency direction changes. Normative boundary rules live in the
[Python Modularity Policy](.codex/agents/runtime_implementer/PYTHON_MODULARITY_POLICY.md).

Paths below are import paths relative to `story_writing_agents`; each maps to the same path
below `src/story_writing_agents/` with `.py` or `/__init__.py`. A package name in an
inventory includes its `__init__.py`.

Exact module and import-edge counts are intentionally omitted; the source tree is authoritative.

## Supported public surfaces
- `story_writing_agents` is the library facade. Its `__all__` is the supported top-level
  API for agent specifications, conversations and retrieval, directives, errors, commands,
  runtime models, session lifecycle, workspace access, and `StoryRuntime`. This facade and `agent_context` resolve their declared exports lazily; direct context-owner imports do not load execution services.
- `story_writing_agents.cli:main` backs both installed commands: `story` and
  `story-writing-agents`. `story_writing_agents.__main__` is the module entry point.
- Package facades with intentional re-exports are `agent_context`, `agent_exchanges`,
  `consensus`, `conversation_storage`, `conversations`, `git`, `interactive_controller`,
  `interactive_terminal`, `session_recovery`, `workspace`, `writing_artifacts`, and `writing_commands`.
- Underscored modules and symbols are private. Consumers must use the owning facade or
  documented public module; tests importing private paths do not promote them to API.

## Dependency direction and boundary rules

The normal runtime direction is:

```text
CLI / interactive shell
  -> runtime orchestration and session policies
  -> domain contracts and package facades
  -> storage, Git, provider, and filesystem adapters
  -> operating system / external tools
```

- Domain contracts must not import CLI, terminal rendering, or concrete persistence.
- Orchestration may compose adapters; adapters must not call back into orchestration.
- Filesystem, SQLite, Git subprocesses, provider processes, authentication, logs, and
  runtime state each remain behind their named owner below.
- Optional RAG infrastructure is loaded through composition/adapters so core imports do
  not require optional packages.
- Runtime import cycles are prohibited. `TYPE_CHECKING`, local imports, or dynamic imports
  must not hide a cycle; dynamic loading is reserved for documented extension boundaries.
- Cross-subsystem access to underscored modules or mutable internals is prohibited except
  for the two documented controller-to-terminal presentation bridges below. Add a narrow
  owner-facing contract or facade instead of expanding a private boundary.
- `tests/` is not a production package. Contract tests should prefer supported facades;
  focused tests may import private owners to verify internal invariants, but those imports
  neither create a public API nor justify production dependencies on test helpers.

## Subsystem inventory

### Public facade, entry points, and operational commands

Responsibility: expose APIs and CLI context through `__init__`, `__main__`, `cli`, `cli_parser`, `cli_context`, and provider-free `smoke`.
CLI adapters compose runtime, storage, interactive, and workspace facades; those owners never depend on CLI adapters. `cli_parser` owns argument grammar without dispatch. `cli.build_parser` remains its existing import path.
Standalone stdlib-only `tools/evaluate_lead_editorial.py` owns bounded offline capture validation, deterministic blinding, blinded participant grading with packet-bound reviews,
and descriptive paired reports without runtime imports, provider execution, or workflow authority.

### Core agent and runtime contracts

Responsibility: define agent identities, shared request/result models, directives, artifact
proposal contracts, prompt construction, specialist routing, reply provenance, and common
errors/configuration. These are stable inputs to orchestration and adapters; they must not
depend on terminal presentation or concrete persistence.

- `agents`, `models`, `errors`, `config`, `prompts`, `directives`, `artifact_proposals`
- `specialist_routing`, `review_contracts`, `authoring_task_lifecycle`, `agent_task_projection`, `document_plan`, `authoring_admission`, `core_document_readiness`, `reply_trace`, `run_inputs`

Primary access is the root facade. `specialist_routing` separates identity-free scope/stage specifications from compatible bound records; `authoring_task_lifecycle` owns pure host task binding without persistence or execution authority. `agent_task_projection` shares typed runtime-metadata agent views across wire/history owners, preserves literal bodies, and owns no lifecycle state. `specialist_routing` owns pure shared `AuthoringIntent`, independent of activity; conversation codecs preserve its immutable task lineage. `config` owns configuration loading. Scope-v3 contribution/dependency declarations and consistent per-specialist roles remain pure routing contracts; historical scope constructors retain default version 2. Historical drafting-input eligibility is pure routing policy; current execution proof remains host-owned. `core_document_readiness` owns pure whole-book assessment and current-source projection, using criteria and dependencies from `document_modes`; adapters qualify actual USER/READ origins and retain causal captures in existing event stores. Completion grants no execution or write authority. Scope duties and exact legal rosters share immutable pure declarations; admission, readiness, exploration and premise owners declare their intrinsic result rules and current finite coverage codecs.
The `writing_commands` facade shares file, preflight, and warning decision contracts. `writing_document_host` binds user file commands to a guarded artifact session. `writing_editor` retains drafts and projects user commands and advice through the borrowed terminal. `writing_advice` validates concise provider advice and scope-bound citations. `writing_advisory_host` supplies revision-aware source capture and split-phase advisory dispatch. `writing_editor_session` composes the document host, Codex adviser, exact opened revisions, and editor for one attached session. `writing_commit_host` binds exact user confirmation to a preview and keeps Ignore separate. `writing_commit_view` presents selection, preview, and warnings through borrowed terminal input.
`prompts` owns captured policy bytes, stable fingerprints and runtime authority invariants; stages remain invocation data without provider execution.
`models` carries optional diagnostics and keyword-only `AgentRequest.expected_reviewed_proposal` and `review_only` hints, without next-action authority. Frozen scope rules own stage-specific participants without losing semantic domains. `review_contracts` owns immutable preliminary coverage and final-basis comparison; orchestration/conversation owners retain actual USER/READ freshness, reuse and Apply authority. `document_plan` owns bounded immutable document windows, untrusted node/candidate selections, host-derived binding values and closed codecs; existing conversation/session owners replay goals, Confirm/Apply evidence and cumulative costs, while orchestration owns live readiness and authority.

### Runtime orchestration and providers

Responsibility: coordinate lead/specialist execution and isolate provider-specific process,
authentication, recovery, and diagnostic behavior behind provider-neutral contracts.

- `orchestrator`, `lead_execution`, `lead_execution.collaboration_result_publication`, `lead_execution.known_result_finalization`, `artifact_transactions`, `collaboration_execution_results`, `lead_control_events`, `runtime_resources`, `lead_preparation`, `lead_preparation.recommendation_preparation`, `lead_preparation.recommendation_requests`, `lead_preparation.recommendation_decisions`, `lead_preparation.premise_preparation`, `lead_preparation.lead_task_control`, `lead_preparation.specialist_advisory_values`, `lead_preparation.artifact_review_planning`, `lead_preparation.artifact_objective_planning`, `lead_preparation.lead_consultation_planning`, `lead_preparation.lead_terminal_planning`, `lead_preparation.proposal_basis_values`, `lead_preparation.lead_document_nodes`, `lead_preparation.document_plan_selection`, `lead_preparation.document_plan_views`, `lead_preparation.lead_material_inputs`, `lead_preparation.lead_evidence_receipts`, `lead_preparation.lead_proposal_inputs`, `lead_preparation.current_lead_evidence`, `lead_preparation.editorial_capture`, `lead_preparation.authoring_source_history`, `lead_preparation.lead_source_qualification`, `lead_preparation.review_material_validation`, `lead_preparation.current_lead_inputs`, `lead_preparation.current_proposal_authority`, `backend`, `backend_diagnostic_events`, `provider_adapter`, `antigravity_adapter`, `antigravity_native_output_schema`, `antigravity_agent_definition`, `antigravity_state_directories`, `antigravity_response_decoding`, `antigravity_native_recovery`, `antigravity_recovery_matching`, `codex_adapter`, `codex_command_preflight`, `codex_definition_sources`, `codex_invocation_files`, `codex_native_context`, `codex_event_decoding`, `codex_stream_observation`
- `provider_auth`, `provider_auth_recovery`, `provider_bound_context`, `bound_agent_logical_invocation`, `provider_context_invocation`, `provider_reference_read_lifecycle`, `provider_structured_invocation`, `provider_direct_structured_calls`, `provider_invocation_routing`, `provider_conversation_retrieval_loop`, `provider_context_thread_store`, `provider_direct_call_wire`, `conversation_retrieval_wire`, `provider_execution_profiles`, `provider_manifest_thread_store`, `provider_session_access_records`, `provider_session_access_transactions`, `provider_session_artifacts`, `provider_session_claim_guard`, `provider_session_lifecycle_queries`, `provider_session_timestamps`, `provider_session_transitions`, `provider_thread_records`, `provider_catalog`, `provider_process`, `provider_execution_workspace`, `blocking_work`
- `provider_error_artifacts`, `debug_log`, `structured_output_validation`, `validation_findings`, `provider_schema_patterns`, `lead_provider_contracts`, `lead_schema_choice_compilation`, `provider_message_catalog`, `provider_contract_guidance`, `provider_schema_projection`, `provider_request_mapping`, `provider_response_mapping`, `provider_schema_selection`

`orchestrator` composes domain contracts, storage, consensus, Git story commits, references, and provider-neutral backends. Its Apply handoff prepares the Git candidate before atomically publishing the known result with one exact Commit request; proven absence publishes a reprepare result, while ambiguous publication requires inspection. The shared reference loader forwards typed delivery proofs; legacy consumers receive context only. Lead group 관측은 invocation-local로 모은 뒤 기존 terminal 게시 배치에 private trace로 함께 저장하며 `lead_group_reports`가 명시적으로 조회한다. `runtime_resources` owns the process-wide PID/fork reference registry and per-runtime binding leases/session scopes. Provider-local accounting retains required Runtime I/O callbacks; stateless journaling and guarded worktree access depend on contracts below orchestration. `artifact_transactions` owns reviewed artifact authority, generation-pin handoff, prepared Commit registration/retirement, and structured Commit decisions. `story_commit_qualification` binds exact session Apply history and prospective artifact revisions into the shared Git guard at preparation, approval, and execution. `orchestrator` retains public composition and call-local live semantic capabilities. `lead_execution` owns exact Lead decisions, private single-use Confirm authority, live markers, specialist Task/join/finally, and restart normalization; it uses existing scoped resources and incoming behavior contracts without importing Root. `collaboration_result_publication` owns synchronous result publication and synthesis pin cleanup, retaining only storage while receiving invocation-local callbacks selected by Root; `known_result_finalization` owns known-result recovery, finalization and continuation, retaining only storage and artifact authority while receiving live context and semantic operations per invocation; Shared execution results preserve binding/pin ownership and closed result projections; `lead_control_events` owns chronological admission predicates. `premise_preparation` owns premise capture/control and fresh-work admission through invocation-local reads; `lead_task_control` owns USER task/ordinary-turn values; `specialist_advisory_values` owns bounded specialist policy and publication values. Root retains live resource/read/append/await phases and task supersession local failure scope. `recommendation_requests` owns request policy values and proposal-basis construction; `recommendation_preparation` owns the live single-use capability and synchronous preparation validation/closure drafts; `recommendation_decisions` owns decision drafts and terminal accounting policy; Root retains live resource and publication phases; `proposal_basis_values` owns call-local document, premise, disclosure and pinned editorial projections without storing Root state. `lead_document_nodes` owns document views, node validation and candidate-input policy through invocation-local snapshot/history/readiness/selection operations; Root retains live operations and caller resource lifetimes. `lead_preparation` exposes call factories, closed reply/digest values, response rules, strict outcome decoding and authoring authority/review-floor/call-reference reservation rules through its domain owner modules; these depend downward on provider/domain contracts. `lead_material_inputs` assembles current materials and input revisions from caller-owned snapshots and the live reference operation. `lead_evidence_receipts` maps invocation-local authority facts into durable receipts; `lead_proposal_inputs` materializes cited inputs and validates assignment coverage. `current_lead_evidence` revalidates selected source receipts through invocation-local domain services and live read operations; Root retains those operations and resource lifetimes. Root retains reference-operation, lease, lock, and pin lifetimes plus async cleanup; process affinity remains in `RuntimeReferenceOperation`. Editorial capture, authoring source history, source qualification, concrete review, current-input reconstruction and proposal authority are owned by their `lead_preparation` modules; Root supplies invocation-local actual operations and retains live resource admission. Document goal/selection and plan-view policies belong to their lead_preparation owners; Root retains snapshot/readiness I/O prefixes and supplies call-local history operations. Artifact review, objective/source lineage, consultation proposals and terminal events have domain planning owners; Root retains actual snapshots, provider publication, history reads and postappend result composition. `lead_preparation.collaboration_response_contracts` owns pure specialist/synthesis declarations and single correction values; `collaboration_response_decoding` owns correlated response decoding, with Root retaining live invocation callbacks. Request material/constraint projections stay in `lead_material_inputs`; `premise_preparation` owns current-history provenance and synthesis values while Root retains report UUID construction. Diagnosis and locked-answer normalization stay in the actual decoding owners before deferred host result assignment. `lead_answer_authority` owns guarded answer eligibility and scope/correlation laws; `lead_front_values` owns request fragments. Root retains the original authorization checkpoints, live reads and resource/callback lifetimes. Guarded document/source admission and front-value policies live in their existing domain peers; Root retains live reads and failure/accounting order.
`provider_process` owns bounded subprocess transport and descriptor-pinned launch/cleanup for trusted native provider processes; it provides no OS filesystem confinement. `blocking_work` joins complete preparation workers before propagating cancellation; runtime/provider owners retain live guards and callback execution on their creator thread. `advisory_native_read` owns immutable approved saved excerpts, bounded helper output and call-local receipt qualification; its Codex and Antigravity observers require exact native command results and independently authenticated model-delivery evidence. The isolated Codex app-server launch owns a single native advice turn and an authenticated loopback virtual executor with no filesystem or subprocess authority. Its recorded model-facing outputs are checked after Code Mode truncation and tied to the same native command; specialist response handling owns citation admission. It depends on the guarded writing-artifact read boundary, independently of schema-v2 context delivery.
Adapters own native settings/resources. `antigravity_native_outcome` interprets completed native process output, authentication, and submitted failure accounting. `codex_native_outcome` interprets completed Codex process output, thread and usage evidence, and authentication. The Codex adapter retains submitted diagnostics, failure accounting, and cleanup. `provider_bound_context` owns the contextual provider call lifecycle and active invocation state; the backend supplies the current bound-agent operations. `bound_agent_logical_invocation` coordinates ordinary calls and direct workspaces using the bound agent's existing lifecycle and backend operations. `bound_agent_request_validation` normalizes conversation and retrieval requests against the bound agent’s definition and provider. `provider_context_invocation` owns physical submission, replay checks, and contextual continuation outcomes. `provider_reference_read_lifecycle` owns reference loading, framing, and completion or failure handling for provider calls. `provider_workspace_authority_lifecycle` owns provider execution-workspace opening and the correlated context reference handoff. `provider_structured_invocation` owns legacy structured submission, reply validation and repair, and deferred exchange acceptance records. `provider_direct_structured_calls` builds direct debate and conversation requests and selects their shared submission path. `provider_invocation_routing` owns vendor selection, adapter admission checks, and forwarding for debate, conversation, and retrieval calls. `provider_conversation_retrieval_loop` owns the shared retrieval call budget, handler results, and incomplete-thread cleanup. `provider_execution_profile_observations` uses Backend's generation lock for active profile reads and confirmation, correlation and thread state. It emits first-success diagnostics after unlocking. `provider_adapter_generations` owns generation records, reservations, registration, binding counts, retirement, and per-generation adapter cleanup. Backend owns its live binding membership, generation lock, and shutdown flags. `provider_binding_admission` prepares an exact provider binding in the caller’s generation transaction. `backend_shutdown` releases Backend-wide claims and locks and closes the current adapters after binding retirement. `provider_direct_call_wire` and `conversation_retrieval_wire` assemble outbound payloads and schemas through the lower mapping and schema projectors; backend retains execution and retry. `provider_retrieval_handler_outcomes` reconstructs handler values using the retrieval contracts; backend retains handler execution, correlation, failure handling, and reference and thread lifecycles. `provider_startup_options` validates explicit startup models, effort, and timeout and translates their errors. `provider_execution_profiles` resolves execution settings and fingerprints. `provider_generation_adapters` constructs concrete adapters for initial and staged generations. `provider_configuration_candidate` stages and preflights unpublished configurations and rolls back their adapters on failure. `provider_configuration_activation` coordinates validation, generation publication, retirement, and recovery diagnostics. Backend retains candidate identity and updates its compatibility mirrors inside the activation lock. `provider_context_thread_store` owns scoped continuation record I/O using backend access checks. `provider_manifest_thread_store` owns ordinary thread I/O in session manifests. `provider_legacy_thread_compatibility` derives the legacy workspace-bound fingerprint and classifies the initial thread state. `provider_thread_records` owns manifest validation and thread record semantics using `provider_session_timestamps` for shared timestamp rules; backend owns the access token map, thread locks and lifecycle entry points. `provider_session_lifecycle_operations` composes Backend session access and lifecycle entry points, readiness checks, and diagnostics. `provider_session_transitions` runs durable changes and their existing access compensation. `provider_session_access_transactions` owns claim mutation and rollback using that token map. `provider_session_artifacts` owns manifest and access artifact paths and I/O. `provider_session_lifecycle_queries` reads and projects lifecycle states using backend access classification. `provider_session_access_records` owns claim values and diagnostics. `provider_session_claim_guard` owns access-claim lock and descriptor lifetime. `backend_reply_decoding` owns typed reply reconstruction and `PhaseReplyConstraintError` below backend through canonical model/wire contracts; backend retains generation, invocation, and diagnostic lifetimes. `backend_diagnostic_events` owns backend event payloads and sink failure isolation. `debug_log` owns workspace log storage. `antigravity_agent_definition` assembles, stages and verifies agent definitions. `antigravity_state_directories` creates and hardens provider-owned directories. `antigravity_invocation_options` owns immutable invocation option validation and resolution. `antigravity_command` owns command arguments, execution preflight and bounded capability checks. `antigravity_native_output_schema` owns the pure schema transformation used for invocation and completion-echo validation, with exact regex lowering from `provider_schema_patterns`. `antigravity_rules` owns bounded file reads, installation and descriptor cleanup. The adapter retains binding and invocation lifetimes. `antigravity_response_decoding` owns strict JSON, terminal envelopes, usage normalization, and content-free result decoding below the adapter. `antigravity_stream_observation` owns per-invocation line reception and replay over the public progress and strict JSON contracts. The Antigravity adapter retains diagnostic and result selection. `antigravity_native_recovery` owns bounded evidence reads and invocation baselines. It relies on `antigravity_recovery_matching` for trace parsing and finish matching over the shared decoder. The adapter retains native timeout classification and completion-check timing. `codex_definition_sources` owns source reads and staged component-byte assembly through `read_definition_source`; the Codex adapter retains staging creation, registration and cleanup. `codex_native_context` owns bounded Codex witness and usage observation. `codex_event_decoding` owns buffered JSONL decoding in permissive and strict modes, thread ID syntax, terminal usage counters, and stream/native value interpretation using public provider error and accounting contracts. `codex_stream_observation` owns invocation-local progress state and the line callback over the shared decoder. `codex_invocation_files` owns temporary schema and response files, bounded response reads and directory cleanup. `codex_command_preflight` owns Codex command arguments, option resolution and execution path checks. The adapter retains factory and snapshot references, process and workspace validation lifetimes. `provider_auth` owns probes; diagnostic adapters own files. `provider_invocation_accounting` owns invocation timing, payload attribution and accounting observations through provider and context contracts; Backend retains observer registration and session ownership. `provider_binding_call_lifetime` owns each binding lock, call admission, retirement, and the decision to finalize. Backend success postchecks normalize admitted records; failure diagnostics retain strict native schemas. `provider_adapter`의 불변 witness는 thread·세션 범위와 bootstrap 이후 논리 입력 계보를 연결하며, Codex는 안전하게 연 native 이력을 한정해 검사하고 단계·원인 진단을 backend/service로 전달한다. 사후 관측 불가와 명확한 모순을 구분하고 증분 근거가 없으면 다음 호출에 전체 맥락을 전달한다. 공개 진행 이벤트는 업무 권한 없이 UI에 진단과 실제 복구 결정을 전달한다. 설정 resolver·새 store·업무 권한은 추가하지 않는다. 실제 native 입력 회계·호출 지연·raw usage 범위와 출처를 보존하며, 검증된 native session/prefix의 단조 누적만 정규화한다.
Concrete adapters depend on `provider_adapter`. `provider_execution_workspace` owns the internal exact-worktree capability
borrowed from the workspace binding for both providers; launch uses its duplicated root descriptor. No Git lease spans provider work.
Continuation, structured repair, authentication replay, and deferred acceptance retain the same generation authority.
`provider_schema_patterns` owns strict regex compilation and Unicode scalar alphabets and preserves exact Antigravity nonblank regex equivalence. `structured_output_validation` owns sealed bound contracts derived from one canonical rule graph, exact JSON numbers, construction-time typed-decoder declarations, named host-check declarations and trusted repair facts. Pure owners declare rules and permitted hooks; concrete contracts fix schema identity, validation sequencing and repair. `validation_findings` owns source-authored property findings, domain-rule diagnostics, and bounded issue chunks below the schema kernel. Domain validators supply those findings; orchestration preserves them through provider path translation and retains language-neutral terminal facts and literal answers. Free authoring-slot ID uniqueness stays with the specialist scope rule owner and supplies a named residual check plus concrete native findings before typed scope construction; fixed slot objects remain structurally unique. Alias-neutral acyclic fingerprints support pure Lead graph factoring. Complete graph fingerprints retain all definition checks; compiler-only selected-root identities share the same fresh recursion for detached plain JSON contexts. Explicit schema-node proofs remain available for independent compiler queries. Each `SchemaRules` lazily owns immutable diagnostic grammar with prepared reference/union metadata and schema-admission facts for eligible repeated findings; fresh bounded payload/query state and schema source/owner consistency preserve mutable exports and diagnostic behavior without repeated implementation attestation. The Source-authored optional records have one logical declaration; strict native presence encoding is compiled transport output. `SchemaRules.provider_projection` binds an exact owner to a checked `ProviderSchemaProjection` (including declared numeric lowering), with immutable native bytes and fresh strict query state. JSON/value diagnostic entrypoints accept either exact owner for caller-scoped reuse; raw mappings retain their original diagnostic path. This package-internal boundary owns no provider state, persistence, authority or public facade. Canonical schema regex compilation shares prepared matchers within the existing immutable diagnostic grammar and fresh-query memo. SchemaRules owns immutable union-scoped identity dispatch and response-record normalization; explicit finite-selection maps retain semantic keys, while provider exports remove internal role annotations and remain strict. `agent_context.invocation.context_execution`는 이 불변 계약을 하향 소비하며 Codex 구현·SQLite에 의존하지 않는다.

`provider_message_catalog` owns shared vocabulary/catalog initialization, contract enum maps and the single `WireShapeError`; it is a project-module leaf. `provider_contract_guidance` owns provider-facing descriptions, diagnostic wording, and shared schema descriptions. `provider_schema_projection` owns pure schema factoring plus forward/inverse schema and structured diagnostic projection, consuming guidance/catalog and public core validation fingerprints. `lead_schema_choice_compilation` owns finite Lead choice compilation over schema projection and canonical rule fingerprints. `lead_provider_contracts` consumes the compiler and retains its existing public factoring path. `provider_request_mapping` owns outbound runtime/candidate/material values; `provider_response_mapping` owns response/action normalization and the existing JSON/text recovery. Consumers import the actual owner without a compatibility facade. Mutable values, defaults and initialization order remain local to their original responsibility. Fresh decoder bindings use current schema ID pairs and live provenance; rule content hashes remain separate from generated binding identity. `provider_schema_selection` retains the immutable `SchemaSelectionInput` and phase guidance; request/guidance and bound-call delivery consume the same public values. `SchemaSelectionInput`은 현재 전체 ID 쌍·카탈로그·전달 참조의 단일 닫힌 선언이며 현재 국면 안내를 한 번 생성한다.

`lead_exploration`, `editorial_state`/`editorial_scope`, `lead_premise_decisions`, and `lead_task_transitions` own immutable whole/ranged provisional material with explicit intent, USER editorial records with canonical coverage/causal relations and exact application observations, whole premise choice/cost contracts, USER task/discussion/source receipts, and independent public-response kind/disposition values. Exploration shares pure specialist intent without an upward dependency. Consumers own workflow authority; conversation events/replay retain these facts in the existing store without a new registry or resource owner. Task projection derives local USER origins from verified task/revision lineage; admission-only historical source snapshots remain separate from assignment inputs and are revalidated against those origins.

`lead_provider_contracts` owns pure Lead rule owners and complete frozen semantic indices. Physical policy, compiled finite choices, typed codecs and named checks derive schema IDs together; current duties, source edges and family details depend on domain and wire owners. Orchestration captures pure Lead planning seeds, stage, language and logical eligibility and constructs the typed factory before request composition. The factory captures its authorization declaration during construction; response decoding checks actual call/offer/repair/replay binding and invokes the captured validator with live authorization context. Current scope and prospective targets retain distinct owner constraints; substantive assignment and artifact eligibility remain in the shared rule graph. Complete indices use Wire-owned lossless annotation sharing after graph factoring. Orchestration and service retain confirmation, current-source membership, READ receipt and lifecycle authority. The Lead owner shares semantic admission/target requirements with orchestration, specializes preparation recommendations through the admission owner's sufficient shape, and offers historical USER assessment aliases independently of assignment choices. Current wire binds version-3 rosters; orchestration preserves reviewer-agent/input-alias pairs from actual receipts. The conversations-owned `lead_outcome_scope_paths` law shares actual kind/scope eligibility between frozen graphs, durable evidence validation and current authorized receipt checks; only qualified ordinary factual ANSWER uses REVIEW without action authority, while non-WORKFLOW CRITIQUE is unavailable. Common-scalar fingerprint groups retain original logical families, exact decoder members and contiguous physical cost partitions. Shared family details carry explicit member variant identities; direct selection retains the original member validation and inverse codec.
Empty-core evidence shares a pure eligibility rule with final runtime checks. Artifact operations consume shared source protection and canonical destination-kind rules before frozen binding. `lead_schema_groups`는 단일 레지스트리, 불변 카탈로그·선택 기록, 전체 bound member의 생성 연결과 하위 구조 검증 계약을 따르는 typed 제어 owner를 소유한다. `lead_provider_contracts`는 호출자가 보유한 준비된 의미 계획과 codec 근거를 유지하고 선택 그룹의 모든 partition을 컴파일한다. 전체 READ 사실과 신뢰된 factory 선언이 카탈로그의 근거가 되며, orchestration은 현재 요청·작업 revision·범위 근거와 기존 공유 호출 한도를 소유한다. Prepared semantic plans retain rule data and codec references; selected contracts bind codec identities during construction, while current offer checks retain frozen declaration data.

### Agent context source budgeting

Responsibility: plan, account for, persist, resume, and report bounded context reads.
`contracts`/`planning` own pure declarations/projections; `payload` owns wire rendering.
`invocation.invocation_session` owns one RLock/secret/handle/receipt/budget lifecycle; `invocation.context_execution` retains workspace policies, exact scope locks, and publication callbacks. Context requests select fixed legacy limits or progress-based execution. The ledger retains the policy for exact replay.

- `agent_context`, `agent_context.accounting`, `agent_context.actions`, `agent_context.manifest`, `agent_context.progress`
- `agent_context.contracts`, `agent_context.planning`, `agent_context.payload`, `agent_context.request_compaction`
- `agent_context.invocation`, `agent_context.continuation`, `agent_context.ledger`, `agent_context.sources`, `agent_context.group_observation`, `agent_context.group_reporting`

Dependencies flow from execution to source/ledger owners and manifest/action/planning contracts. Optional validation diagnostics preserve rejection, repair, checkpoint, and authority decisions.
The lazy `ledger` facade separates values/codecs from `checkpoint_ledger`; `atomic_files` solely owns writer weak registry/guard, descriptors, thread/advisory locks, shared deadline, and atomic persistence.
The lazy `sources` facade separates capture values from concrete adapters borrowing authority. Complete searchable history retains source limits, omitted coverage/search truncation, and delegated writing-artifact/workspace access.

`invocation.context_execution` retains factory declaration and host callbacks on its calling loop; the built-in Lead factory prepares immutable group compilation separately. `invocation.context_execution` owns provider delivery, exact payload UTF-8 capacity diagnostics and verified native continuity; `backend` enforces native-schema and combined schema-plus-payload input budgets from `conversations.session_context`. Logical payload and member-schema preflights retain their limits. Host retains integrity receipts and complete-history coverage. `request_compaction` shares only when properties and bytes decrease before accounting; it owns no durable state or resources. Genuine mandatory-reference proofs enter current READ offers only through the typed prelude factory and reservation checks; their complete metadata is bound into the offer digest. `group_observation`은 순수 group/accounting에 의존하는 불변 DTO와 sink이며 service와 conversation event가 소비한다. `group_reporting`은 최종 native 준비값·동결 비교 조건·trace 회계의 읽기 전용 크기/종단 보고만 소유하며 실행·컴파일·저장 권한이 없다.
Actual status snapshots stay separate from READ and are pinned in offer and repair digests.
`BoundCallContract` retains exact call/offer and outer/inner relationships. 생성 연결에는 제공한 전체 owner/member, 실제·eligibility 스냅샷과 repair/replay 근거를 보존한다. typed 제어 결과는 업무 승인에 사용할 수 없으며 같은 전체 사실의 준비된 의미 계획은 호출자가 명시적으로 전달하여 재사용한다. 서비스는 `ContextGroupInvocationState`를 request/result/failure facts로 전달하고 실제 호출 원장의 잔여량으로 국면·컨텍스트·교정·replay를 제한한다. 선택 제어는 업무 승인·체크포인트 전에 별도 진행하며, 종료 이력은 실패 상태로도 보존한다. `invocation.delivery`의 불변 `ContextDeliverySnapshot`은 실제 입력만 고정하고 transport와 typed 수락을 분리한다. 논리 add/replace/remove와 native witness가 맞는 경우에만 delta를 사용하며, 미확인은 전체 bootstrap 또는 STOP이다. 기존 불변 ledger record로 실제 append와 reserve 전 인계를 검증하며 새 원장 형식이나 저장소를 추가하지 않는다. Raw JSON and decoded-value entry points share owner-issued normalized values, typed/domain validation and live host checks; raw parsing and original-byte limits remain at the wire entry.
Stable trusted schema/decoder implementations are not re-attested for each response.

### Agent exchange capture

Responsibility: model, capture, locate, and persist provider exchange records. The package
facade is public; capture owns once-only physical terminal records and capture-only call
identity. `provider_finalization` owns terminal reporting and context finalizers, which
attach validated task diagnostics only on accepted publication. `storage` owns persistence and filesystem resource lifetime. `storage_record_codec` owns persisted record and sequence formats. Diagnostic failures never change provider or workflow authority.

- `agent_exchanges`, `agent_exchanges.contracts`, `agent_exchanges.capture`, `agent_exchanges.provider_finalization`
- `agent_exchanges.storage`, `agent_exchange_paths`, `agent_exchanges.storage_record_codec`

### Conversations and retrieval

Responsibility: own conversation metadata/events/context, literal search policy, and bounded
retrieval actions. `conversations` is the main conversation facade; retrieval consumes
search/storage contracts without owning persistence.

- `conversations`, `conversations.catalog`, `conversations.context`
- `conversations.events`, `conversations.event_vocabulary`, `conversations.session_context`, `conversations.event_value_validation`, `conversations.event_contracts`
- `conversation_search`, `conversation_literal_search`, `conversation_retrieval`, `collaboration_history`, `collaboration_history_search`

`catalog` owns catalog behavior; `event_vocabulary` owns closed event enum values, schema versions, and collaboration limits below DTO and codec owners; `events` owns the schema-v2 event and batch contracts, including typed exploration captures and shared proposal and intent contracts. It re-exports the lower conversation contracts. `payload_codec` owns independent schema-v2 payload wire bodies, `event_payload_validation` owns direction and correlation between actors and payloads, and `event_append_results` owns append receipts and errors. The exact event/draft/batch contracts, payload type union, and dispatch remain in `events`. `event_contracts` owns conversation records, proposal inputs, evidence, Lead scope, and the Lead outcome, execution, control, and authoring record families, plus artifact review, Apply, and Story Commit contracts and their payload codecs; the Apply owner uses the canonical reviewed-proposal contract, and the event dispatcher retains its common batch and wire checks. `event_value_validation` owns scalar checks including exact schema version and strict visible UTF-8, plus canonical JSON codecs. `conversations.views` owns immutable plain conversation windows, readable collaboration records, and decision, result, and history values. `context` preserves public imports alongside the Lead decision result and artifact-objective lookup. `conversations.reducers` owns chronological replay, immutable history projections, task projections, domain reductions, transition policy, and stored batch checks. `review_round_history` derives and validates candidate-and-scope review identities and durable review starts from typed records. Exact proposal/candidate authority continues to use the existing event identities. `candidate_batch_validation` owns candidate validation in conflict order. `readable_context` and `editorial_context` project read-only history. `event_store_contract` defines the storage-neutral protocol. The task reducer enforces exact USER adoption input and fresh intent-bound work; `session_context` qualifies pinned same-session report sources across owners, and the artifact operation reducer projects exact Commit authority or typed reprepare from durable Apply history; `session_context` projects exact session history and owns the fixed UTF-8 delivery cap/content-free capacity exception, without storage bookkeeping or native-thread ownership; `events` also owns immutable qualified premise captures, strict basis-v2 codecs, and the pure factual-READ scope law exposed through `conversations` (with the existing `lead_provider_contracts` import retained); the chronological reducer validates first-confirm task pins and inherits both physical-call and round counters through the existing confirmed recommendation handoff. Exact USER NEW_TASK preparation-source eligibility is shared with orchestration for live/replay. `conversations.artifact_revision_sources.artifact_revision_source` owns the shared artifact-review REVISE/task-RESUME history law below Root and context projection, using canonical DTOs without state or I/O.
fresh delivery is complete, while compatible continuation carries unseen facts. `conversation_search` owns shared search values, literal match coordinates, and the existing transcript services. `collaboration_history_search` owns ordered schema-v2 readable field search. `collaboration_history` owns the scoped history service and delegates catalog and event access to its existing collaborators. Search implementations must return public
search/retrieval contracts rather than expose storage internals. Conversation events and
retrieval may carry bounded validation details associated with the physical provider call; Private group trace는 일반 readable/context/search 및 task authority에서 제외되며 명시적 읽기 전용 조회만 제공한다.
`synchronization_assessment` owns canonical impact coverage and evidence, `synchronization_obligations` owns causal repair conditions, and the conversation synchronization reducer projects typed event history across archived and active conversations. Artifact transaction owners qualify current READ, candidate and Apply facts, while Lead preparation owns the closed provider judgment contract. older records without them remain valid. `story_commit_history` replays the ordered reviewed Apply chain. `story_commit_review_coverage` verifies specialist evidence and obligations for the worktree and prospective documents. The `conversations` facade exports the additive structured Commit preparation request; prose cannot authorize Commit. `synchronization_repair` defines an exact repair selection. The conversation repair reducer restores disclosed Apply and obligation lineage. `synchronization_apply_qualification` verifies complete known-discrepancy evidence at the separate Apply consent boundary. Lead preparation limits edits to the selected document and read-only review to the exact pair. `narrative_rule_revision` defines the explicit USER selection, `conversations.reducers.narrative_rule_revision_history` projects its task and `artifact_transactions.narrative_rule_revision_control` checks the current rule digest and work inventory before authoring, candidate use, and Apply.

### Conversation storage

Responsibility: select and compose conversation stores, implement filesystem/SQLite stores,
archive and migrate data, and provision storage resources. Public contracts and composition
are re-exported by `conversation_storage`; backend details stay internal to the subsystem.

- `conversation_storage`, `conversation_storage.contracts`
- `conversation_storage.composition`, `conversation_storage.selection`
- `conversation_storage.filesystem`, `conversation_storage.filesystem_archive`
- `conversation_storage.sqlite`, `conversation_storage.sqlite_database`
- `conversation_storage.sqlite_search_index`, `conversation_storage.archive`, `conversation_storage.v2_archive_reader`
- `conversation_storage.migration`, `conversation_storage.provisioning`

`filesystem` and `sqlite` own their data layout and handles. `filesystem_history_codec` owns canonical schema-v2 JSON Lines. `sqlite_row_codec` owns typed catalog and schema-v2 row decoding. `migration` may coordinate both
backends through contracts; conversation/domain modules must not import a concrete backend.

### Retrieval-augmented conversation search

Responsibility: define the RAG contract, provide local and optional generic-RAG adapters,
persist indexes, compose them, expose runtime retrieval, and support RAG administration.

- `conversation_rag`, `conversation_rag_local`, `conversation_rag_store`, `conversation_rag_generation_contracts`
- `conversation_rag_composition`, `conversation_rag_runtime`, `conversation_rag_cli`
- `generic_rag_adapter`

Core runtime depends on `conversation_rag_runtime`, not concrete optional packages.
`conversation_rag_composition` is the only normal construction boundary for optional
adapters; `conversation_rag_store` owns index persistence and the lifetime of filesystem resources. `conversation_rag_generation_contracts` defines stored generation values, canonical formats, validation, and errors below the store.

### Consensus workflow

Responsibility: define consensus state, execute phases, project and serialize events, adapt
runtime collaborators, and persist event/material records. `consensus` is the supported
facade; contracts and projections remain infrastructure-neutral.

- `consensus`, `consensus.contracts`, `consensus.execution`, `consensus.projection`
- `consensus.serialization`, `consensus.runtime_adapter` Source-bound authoring admission is preserved in phase/submission codecs and requalified by the owning runtime port before Confirm/dispatch; new USER rulings require fresh semantic input. Explicit authoring targets/readiness use current codecs and fresh runtime dispatch checks; REVIEW_ONLY stays completion-free.
- `consensus.event_store`, `consensus.material_store`

Execution and serialization depend on contracts/projection; stores own durable records. `provider_reply_mapping` owns strict reply/result mapping, `provider_request_policy` confirmed request/phase values, and `authoring_qualification` exact lineage and USER/material admission. Root retains live reads, reference/lease/provider dispatch and cleanup through existing public ports.
Consensus contracts bind shared pure intent and INPUT_ADOPTION/REVIEW_COMPLETION phases; execution uses existing material ports and confirmation capabilities without providers. The supported facade re-exports the owned intent enum. Review-only audit report handles retain approving observations for ordered synthesis through existing immutable material storage; older missing reports remain explicitly unavailable.
Serialization writes v4; AUTHORING requires current typed admission. Historical AUTHORING bytes lacking it are rejected without compatibility or backfill. Existing result/projection owners retain review-only synthesis reports for inspection without granting authority.
Results may carry ordered provider validation details; historical serialized results without the optional field remain valid.

### Writing artifacts and references

Responsibility: parse artifact references, authorize reviewed changes, model change sets and
relationships, read sources, and apply/persist artifacts through a repository boundary.
`writing_artifacts` is the supported facade; underscored storage/evidence modules are private. `relationship_policy` owns shared source-operation/kind rules; `catalog` declares exact kind-path grammar for host and Lead.

- `writing_artifacts`, `writing_artifacts.application_contracts`
- `writing_artifacts.authorization`, `writing_artifacts.catalog`, `writing_artifacts.change_sets`, `writing_artifacts.directives`
- `writing_artifacts.read_actions`, `writing_artifacts.references`, `writing_artifacts.relationship_policy`, `writing_artifacts.runtime_references`
- `writing_artifacts.filesystem_sources`, `writing_artifacts.repository`, `writing_artifacts._reference_evidence`, `writing_artifacts._application_store`, `writing_artifacts._storage`

`repository` owns artifact filesystem mutation and strict core absence batches; private stores own durable metadata. The public `read_actions.ReferenceReadResult` preserves actual authorized delivery proofs beside closeable bytes; no lower reference owner imports context or backend code.
Session callers borrow descriptor-bound repositories from the workspace binding; root configuration remains the control plane.
Runtime references retain exact session-owned evidence and release their generation pin at terminal use. `references.coalesce_reference_aliases` owns physical alias coverage; `authorization` projects exact logical-alias proofs from captured bytes through the public `runtime_references` facade without another READ.
`_application_store` owns locked Apply, recovery, and publication. `application_journal` owns persisted values, strict codecs, and shape validation and depends on value contracts.
`_manual_documents` binds user Save to descriptor-relative storage and atomic replacement. `_manual_document_custody` qualifies exact saved revisions and rename groups from the bounded `_manual_custody_log`. The relationship policy compares link failures in the selected result tree. Callers use the repository facade.

### Git resources, history, checkpoints, and story commits

Responsibility: isolate fixed Git commands and contracts, own repository locking, provision
session resources, record session history/checkpoints, and prepare/execute local story
commits. `git` re-exports the general adapter/contracts; workflow-specific modules expose
only their intentional contract paths.

`git.adapter` composes the public repository operations. `adapter_execution` runs typed command queries through `git.process`, which owns fixed child profiles and bounded pipes.
`repository_topology`, `external_operation_inspection`, `repository_baseline`, and `repository_metadata` own topology, descriptor-based markers, baseline commits, and guarded status/diff/log respectively.
`session_resources` composes inspection and provisioning. `session_resource_repository` owns lease-scoped storage, journal I/O, and fixed process calls.
`session_resource_inspection` classifies inventory and recovery from bounded ref/tree proofs in `session_inspection_data`. Loose frames use `inspection_objects`.
`session_provisioning` owns restart-safe ref and worktree mutation. `session_generation` owns creator-bound descriptors and pins. `repository_lock` serializes repository operations.
Locked generation admission verifies the literal top-level `.agents` namespace and every case variant, plus the exact linked-worktree effective-ignore proof.
`session_history` and `session_checkpoints` own durable history and checkpoint operations under their typed contracts.
`story_commit_candidates` owns legacy candidate qualification, and `story_commits` owns its durable execution. `story_commit_data` supplies bounded tree and identity reads. `selected_story_commits` projects exact approved user commits and publishes through a guarded index and session ref.
`story_commit_git` and `story_commit_recovery` own the legacy execution and recovery. `_selected_commit_storage` owns the manual index lock and durable records. `selected_commit_recovery` reads topology and reconciles exact recorded outcomes without another ref write.
Resource, history, checkpoint, and commit owners depend inward. General Git contracts have no workflow dependencies.

### Workspace, runtime state, and session lifecycle

Responsibility: validate workspace schema, initialize roots, derive runtime paths, manage session lifecycle, and assess/reconcile recovery.

`workspace` is the public facade. `workspace.core` owns ordinary paths and configuration and delegates persisted records to `session_records`.
`initialization` owns root creation and recovery. `discovery` owns nearest-root lookup. Both use `root_contracts` and `root_filesystem`.
`schema` validates schema-v2, `policy_material` owns current policy bytes, and `policy_scaffold` validates current and historical materials and permitted configuration.
`session_resources` composes Git session operations. `session_artifact_binding` owns guarded repositories, root descriptors, and generation pins.
`session_source_workspace` borrows guarded access for descriptor-bound source reads. `session_record_validation` owns pure record checks. `debate_context_codec` owns the versioned sidecar shape.
The binding runs Git index and effective-ignore proofs after exclusion preparation and again after role publication.
`session_role_projection` owns create-only read-only role files and the private Git exclusion. `/.agents/` is its final nonempty record.
Bounded positive short writes complete on the retained descriptor before fsync and readback.
`runtime_state_paths` and `session_lifecycle` manage state paths and lifecycle. `session_recovery` contains contracts, transition assessment, and reconciliation.
Recovery contracts point inward; reconciliation borrows opaque Git generation authority.
For known Apply or partial Commit, recovery correlates the exact request with Git history and projects the next confirmation or reprepare action.
Workspace readers accept optional bounded validation details and legacy entries without them.

### Interactive controller

Responsibility: coordinate shell commands and runtime policies while keeping conversation,
exchange, lead, session, and runtime concerns in focused private policy modules.
`interactive_controller.InteractiveController` is the supported facade.

- `interactive_controller`, `interactive_controller._core`
- `interactive_controller._conversation_policy`, `interactive_controller._exchange_policy`
- `interactive_controller._exchange_projection`, `interactive_controller._exchange_viewer`, `interactive_controller._lead_policy`
- `interactive_controller._runtime_policy`, `interactive_controller._session_policy`, `interactive_controller._settings_projection`

`_settings_projection` derives current and pending settings rows and effective provider labels. The controller owns edits, confirmation, and saves.
Only `_core` composes the private policies. Other subsystems must not import those policies;
the controller may depend on runtime/storage/terminal facades, never the reverse.
The existing `_lead_policy` to `interactive_terminal._collaboration_view` and `_exchange_viewer` to `interactive_terminal._external_view` imports are narrow presentation bridges. `_exchange_projection` derives pure Story facts from exact source lines and typed history without authority re-evaluation; the lazy `_exchange_viewer` alone maps bounded inert descriptors to the pinned four-export generic viewer. `_core` owns history reads and terminal preparation; metadata overflow retains the whole raw source. Transcript paging preserves immutable store snapshots and raw event-sequence anchors.

### Interactive terminal and presentation

Responsibility: own terminal models, rendering, controls, input lifecycle, external viewer,
live composition, reference activation, collaboration presentation, and the terminal driver.
`interactive_terminal` is the supported presentation facade. `InteractiveTranscriptViewer` owns transient transcript viewport state without storage ownership.

- `interactive_terminal`, `interactive_terminal._core`, `interactive_terminal._model`
- `interactive_terminal._driver`, `interactive_terminal._input_lifecycle`
- `interactive_terminal._controls`, `interactive_terminal._render`, `interactive_terminal._startup_welcome_render`, `interactive_terminal._ansi`
- `interactive_terminal._advisory_progress`, `interactive_terminal._collaboration_view`, `interactive_terminal._progress_process`
- `interactive_terminal._external_view`, `interactive_terminal._transcript_view`, `interactive_terminal._live_composer`
- `interactive_terminal._reference_activation`, `interactive_terminal._viewer_model`
- `interactive_terminal._viewer_controls`, `interactive_terminal._viewer_render`, `interactive_terminal.selected_commit_view`

`_startup_welcome_render` owns fixed startup frame layout and decoration. It uses terminal models and the shared reset and decorative SGR vocabulary from `_ansi`.
Presentation consumes domain contracts without owning runtime state. `interactive_terminal._core`는 공개 `conversations.CollaborationEventKind`로 비공개 Lead 그룹 trace를 건너뛰며 검증한 이력 cursor를 전진시킨다. 일반 상세 이력은 공개 이벤트 panel을 표시하고, 명시적 전체 감사 projection은 모든 typed 이벤트를 보존한다. Private `_box.Box` shares Unicode cell geometry. The unlisted confirmation adapter composes existing semantic values, safe scoped decisions and normal/dense Box rendering through the same driver; generic pickers and legacy yes/no input remain separate.
`_markdown` owns sanitized prose; `_metadata_text` owns readable metadata and diagnostic controls without rewriting literal content; `_response_usage` joins exact scoped call usage/elapsed and separate turn summaries. The facade's pure `project_conversation_messages` selects and deduplicates original responses and Runtime notices for restoration/transcripts; detailed history retains event panels. Live/history/transcript preserve response provenance through shared projections and frames.
The main-input facade owns queued semantic alerts until the next read. Shared pure input-text geometry owns Hangul editing boundaries and source-to-display projection without changing literal buffers. `_output_history` owns semantic message/JSON order, active-group barriers, navigation and cached row indexing. The driver owns the managed conversation-screen lease, generation-qualified differential paint snapshots, semantic redraw and review, linear fallback publication, terminal geometry and input lifecycle. It restores the primary screen while lending native input or an independent view. Its live session lends writing to `_progress_process`, which owns bounded presentation IPC and an independent bar clock until confirmed quiescence; the driver retains screen authority, input, signals and semantic state; borrowed views own transient rows. Lazy `open_owned` lends validated LIVE transport; jsonl-viewer owns exchange raw/screen/cursor/mouse modes. Callback/fallback refuse before content.
The driver owns `_input_sources` session baselines and main-command source leases; private macOS TIS and Linux desktop-tool adapters perform optional selection without changing input text or public APIs.
Resumable idle preserves partial decoding/typeahead. Main-thread termination and `InteractiveInputLifecycle` retain
native-auth handoff and lobby cleanup. Model/render/control internals are not public APIs.

### Interactive support

Responsibility: parse shell commands, manage line editing, authenticate providers, and edit
interactive settings. These adapters are composed by the controller and terminal.

- `interactive_auth`, `interactive_commands`, `interactive_line_editor`
- `interactive_settings`

`interactive_commands` is re-exported selectively by the root facade. Authentication and
settings modules may use provider/config/workspace owners but must not own their state.
The authentication coordinator borrows `InteractiveInputLifecycle` only around native login; terminal settings remain driver-owned.

## Maintenance checks

1. When production module boundaries change, compare the inventory with `src/story_writing_agents/**/*.py`, treating each package `__init__.py` as its package path.
2. Verify affected `__all__` declarations and `pyproject.toml` entry points.
3. Inspect runtime imports for cycles, reversed adapter dependencies, and private imports.
4. Confirm single ownership of stateful resources and no import-time I/O, authentication, subprocesses, or startup; document only implemented state; put design proposals in the change brief.
