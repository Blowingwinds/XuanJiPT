# XuanJiPT System Flow P0 and Realtime Events Overhaul Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Every behavior change follows red-green-refactor and every completion claim requires fresh verification evidence.

**Goal:** Replace the JSON-request-centered entry path with a durable PentAGI-style natural-language Flow runtime that supports multiple Tasks per Flow, autonomous asset discovery and cross-Task memory, appendable input, explicit approvals, restart recovery, and replayable realtime events.

**Architecture:** Flow becomes the primary application aggregate rather than a wrapper around the old CLI. Natural-language input, Flow identity, authorization scope, memory context, durable checkpoints, and event emission are integrated at the application and LangGraph boundaries, while the existing controlled task-orchestration core remains the fixed system kernel. SQLite stores domain state, input, memory snapshots, approval requests, worker leases, and an append-only event log; an in-process event bus provides low-latency delivery while sequence-based replay provides correctness.

**Tech Stack:** Python, standard-library `sqlite3`, existing `langgraph==1.2.5`, `langgraph-checkpoint-sqlite==3.1.1`, pytest, existing PTT-DAG/Stage 1-6 modules.

## Global Constraints

- The user explicitly authorizes changes to Stage 1-6 for this system-level overhaul.
- The controlled task-orchestration core is the system's defining feature and is immutable for this overhaul. PTT-DAG validation, dependency release, scheduler ordering, lease ownership/expiry, Arbiter decisions, HITL approval, execution gate, action state transitions, truth-version checks, Blackboard commits, and evidence gates retain their current algorithms and contracts.
- Stage 1-6 changes are allowed only outside that kernel: input adapters, LangGraph boundary state, checkpoint injection, memory import/export, compatibility entry points, and non-invasive observation. They must be requirement-driven and covered by characterization/regression tests.
- Realtime instrumentation must not be inserted into decision branches in the controlled core. Use observer/decorator/projector boundaries that consume immutable snapshots before/after a core call.
- Natural-language input is the canonical external input. Legacy request JSON remains a compatibility adapter only and is not the primary runtime contract.
- Raw input is persisted before intent analysis, planning, execution, or external model calls.
- User-provided targets define authorization candidates; Agent discovery and memory may enrich facts only inside the authorized scope. Agents cannot authorize a new root target.
- `known_assets` is no longer constructed from user input. Assets, services, findings, and evidence enter Flow memory only from validated Agent/tool results.
- Every Task has its own LangGraph `thread_id`; every Flow has durable shared memory that is explicitly imported into new Tasks.
- Natural-language phrases such as "continue", "ok", or "approve" are never converted into approval decisions. Approval uses a separate typed command associated with an `ApprovalRequest` and truth version.
- Domain mutations and their lifecycle events are committed in one SQLite transaction. Runtime progress events are appended before they are broadcast.
- Event consumers order by persisted sequence, not timestamp. A disconnected consumer resumes with `after_sequence`.
- Tests must not call a real LLM, Neo4j instance, scanner, or external network endpoint. All external boundaries are injectable.
- Existing user changes and deleted/untracked files are preserved. The implementation session starts by recording `git status --short` and never resets the worktree.

## P0 Scope

| P0 capability | Required behavior | Acceptance evidence |
|---|---|---|
| Natural-language Flow creation | One text input creates a persistent Flow, analyzes intent and scope, then creates the first Task or a clarification question | DB rows plus ordered `flow.created`, `input.received`, and Task/question events |
| Durable input | Raw text and normalized intent survive restart; duplicate idempotency keys do not duplicate work | SQLite reopen and idempotency tests |
| Multiple Tasks per Flow | An idle/completed Flow accepts another instruction and creates a new Task with a new thread | Two Tasks, distinct threads, shared memory version |
| Append while running | New input is persisted and queued FIFO while a Task is active | Queue test across restart and subsequent consumption |
| Waiting-question answer | Input is routed to the exact pending question before it can become a new Task | Question-answer correlation test |
| Explicit scope safety | Missing scope pauses; out-of-scope roots require an explicit scope amendment; Agent discovery cannot expand authorization | Scope policy and negative tests |
| Autonomous known assets | No synthetic `known_assets`; memory is populated only by verified runtime output | Request snapshot assertion and provenance tests |
| Cross-Task memory | Assets/services/findings/evidence summaries from Task N are available to Task N+1 within scope | Memory version and import tests |
| Durable LangGraph checkpoint | Approval interrupt and resumable state survive process restart | Close/reopen saver and resume integration test |
| Explicit approval | Pending actions resume only through typed decisions matching request/action/truth version | Stale and natural-language approval rejection tests |
| Startup recovery | Stale running work, pending approval, and queued input are reconciled deterministically | Recovery idempotency tests |
| Realtime events | Persisted, ordered, replayable events plus immediate in-process delivery | Replay/live boundary, overflow, and reconnect tests |
| Operational entry point | CLI can create Flow, append input, approve, inspect/replay/follow events, and recover | CLI integration tests |

## Target Runtime

```text
Natural-language input
  -> persist FlowInput(input.received)
  -> IntentAgent + ScopePolicy
       -> missing/ambiguous scope: PendingQuestion
       -> authorized request: FlowTaskRequest
  -> create Task with independent thread_id
  -> LangGraph Flow Runtime
       intent -> planner -> reviewer -> execute/approval -> evidence -> memory -> report
  -> persist Task result + FlowMemorySnapshot
  -> consume next queued input

Every transition
  -> SQLite flow_events
  -> post-commit FlowEventBus
  -> replay/follow consumer
```

## System Boundaries and Files

### New domain and application modules

- `agent_core/flow_models.py`: Flow/Input/Task/Question/Approval/Memory/Event dataclasses and state transitions.
- `agent_core/flow_store.py`: SQLite schema, migrations, unit of work, repositories, worker leases, and event persistence.
- `agent_core/flow_events.py`: typed runtime event sink, persistent recorder, realtime bus, subscription replay, backpressure, and redaction.
- `agent_core/flow_input.py`: natural-language normalization, intent adapter, target normalization, scope policy, and request construction.
- `agent_core/flow_memory.py`: scoped memory import/export, provenance validation, versioning, and summary construction.
- `agent_core/flow_checkpoint.py`: SQLite LangGraph checkpointer lifecycle and checkpoint inspection.
- `agent_core/flow_observers.py`: read-only projection of controlled-orchestration snapshots into events; no decision or mutation authority.
- `agent_core/flow_service.py`: public Flow use cases, input routing, typed approval, Task lifecycle, and queue handoff.
- `agent_core/flow_worker.py`: per-Flow serialization, durable worker leases, Stage 6 invocation, queue draining, and cancellation.
- `agent_core/flow_recovery.py`: restart reconciliation and recovery report.
- `agent_core/flow_cli.py`: create/input/status/events/approve/stop/recover commands.

### Stage 1-6 modules to refactor

- `agent_core/intent_analysis.py`: extend structured intent result with language/title and explicit scope quality while remaining backward compatible.
- `agent_core/chat.py`: replace direct request/DAG construction with a Flow chat adapter; remove synthetic asset creation from the primary path.
- `agent_core/app.py`: make Flow chat/CLI the default interactive experience.
- `agent_core/mvp_runner.py`: remove the default-target fallback and stop treating request `known_assets` as discovered truth.
- `agent_core/stage6_runtime.py`: evolve the graph state and public invocation around Flow/Task context, durable checkpoints, real intent, memory, and event sink.
- `agent_core/stage6_cli.py`: preserve legacy JSON invocation as a compatibility command and direct users to `flow_cli`.

### Controlled orchestration kernel: do not edit

The implementation session must treat the following modules as protected unless the user later names a specific required defect inside them:

- `reviewers/dag_validator.py` and PTT-DAG structural/policy validation.
- `dag_builder/` route selection and four-level PTT-DAG construction semantics.
- `agent_core/stage2_contract.py` acceptance boundary.
- `agent_core/agent_scheduler.py` and `agent_core/scheduler.py`.
- `agent_core/lease_manager.py`.
- `agent_core/execution_gate.py`.
- `agent_core/stage3_runtime_loop.py`.
- `agent_core/agents/arbiter_agent.py`.
- `agent_core/agents/approval_agent.py`.
- `agent_core/agents/leased_execution_agent.py`.
- `agent_core/action_executor.py`, `agent_core/operator_runtime.py`, and backend execution-policy decisions.
- `agent_core/dag_patch.py`, `agent_core/dag_patch_validator.py`, `agent_core/dag_patch_applier.py`, and Replan/patch rules.
- `agent_core/orchestrator.py` and `agent_core/execution_loop.py` controlled dispatch behavior.
- `agent_core/target_blackboard.py`, evidence storage/gating, and Blackboard truth-version validation/commit algorithms.
- `agent_core/report_agent.py` report construction behavior.
- `ptt_orchestrator/core/` controlled planning, validation, scheduling, approval, and execution behavior still used by compatibility paths.

Add `agent_core/flow_observers.py` for observation instead. It receives copies of request/result state at the existing Stage 6 composite-node boundary, derives lifecycle/action/tool events, and cannot return or mutate orchestration state.

### Dependency and documentation files

- Add/update `requirements-runtime.txt` with exact LangGraph pins.
- Update `agent_core/__init__.py`, `README.md`, and `PROGRESS.md`.
- Create `docs/开发文档/flow_runtime_architecture.md` and `docs/开发文档/flow_event_contract.md`.

### Test files

- `tests/test_flow_models.py`
- `tests/test_flow_store.py`
- `tests/test_flow_events.py`
- `tests/test_flow_input.py`
- `tests/test_flow_memory.py`
- `tests/test_flow_checkpoint.py`
- `tests/test_flow_observers.py`
- `tests/test_flow_stage6_integration.py`
- `tests/test_flow_service.py`
- `tests/test_flow_worker.py`
- `tests/test_flow_recovery.py`
- `tests/test_flow_cli.py`
- Characterization/regression tests for every modified Stage 1-6 module.

## Domain Model

### Flow

Fields:

```text
id, title, language, status, default_provider
active_task_id, authorized_scope, memory_version
context_summary, last_event_sequence
created_at, updated_at, finished_at
```

Statuses:

```text
created
waiting_user
waiting_input
running
waiting_approval
stopping
stopped
finished
failed
```

Allowed transitions are explicit in `flow_models.py`. `finished -> running` and `stopped -> running` are allowed only through `submit_input()` creating a new Task. `failed` is terminal until a dedicated recovery action records why it is reopening the Flow.

### FlowInput

Fields:

```text
id, flow_id, task_id, question_id
input_type, raw_text, normalized_intent
resource_ids, status, idempotency_key
queue_sequence, error_code, created_at, processed_at
```

Types: `task_request`, `question_answer`, `scope_amendment`, `system`.

Statuses: `received`, `analyzing`, `queued`, `accepted`, `answered`, `rejected`, `processing`, `failed`.

### Task

Fields:

```text
id, flow_id, origin_input_id, title, goal
status, thread_id, memory_version_read
request_snapshot, result_snapshot
run_attempt, lease_owner, lease_expires_at
last_error_code, created_at, started_at, updated_at, finished_at
```

Statuses: `created`, `queued`, `running`, `waiting_input`, `waiting_approval`, `stopping`, `stopped`, `finished`, `failed`.

### PendingQuestion

Fields: `id`, `flow_id`, `task_id`, `action_id`, `kind`, `question`, `expected_answer_schema`, `status`, `answer_input_id`, `created_at`, `answered_at`.

Kinds: `scope_required`, `scope_expansion_confirmation`, `task_clarification`, `runtime_question`. Approval is intentionally not a question kind.

### ApprovalRequest

Fields: `id`, `flow_id`, `task_id`, `action_ids`, `truth_version`, `status`, `decision_schema`, `decision_snapshot`, `created_at`, `resolved_at`, `expires_at`.

Statuses: `pending`, `approved`, `rejected`, `expired`, `cancelled`.

### FlowMemorySnapshot

Fields: `id`, `flow_id`, `task_id`, `version`, `authorized_scope_hash`, `assets`, `services`, `findings`, `evidence_refs`, `blackboard_summary`, `created_at`.

Every fact stored in assets/services/findings has provenance fields: `source_task_id`, `source_action_id`, `evidence_ref`, `observed_at`, and `confidence`. Raw user text alone is never valid provenance.

### FlowEvent

Fields:

```text
sequence, event_id, schema_version
flow_id, task_id, input_id, action_id
event_type, source, severity
correlation_id, causation_id
payload, created_at
```

Sequence is a global SQLite `INTEGER PRIMARY KEY AUTOINCREMENT`; consumers filter by Flow and retain the last sequence.

### Supporting Commands and Results

- `ApprovalDecision`: `action_id`, `decision`, `reason`, `actor_id`.
- `ResumeTaskContext`: `flow_id`, `task_id`, `thread_id`, `approval_request_id`, `truth_version`, `run_attempt`.
- `NewFlowEvent`: the Flow/Task/Input/Action identifiers, event type, source, severity, correlations, and sanitized payload before SQLite assigns sequence/time.
- `FlowSubmission`: `flow_id`, optional `task_id`, optional `question_id`, status, accepted input id, and last committed event sequence.
- `RecoveryReport`: counts and identifiers for resumed, preserved-waiting, requeued, failed, and unchanged records.

## Scope and Asset Rules

1. The initial user message may authorize targets when the intent result contains explicit targets and the scope quality is `explicit`.
2. An ambiguous or missing target creates `scope_required`; the graph does not plan or execute.
3. A later Task may omit targets and inherit the Flow authorization roots.
4. A later Task naming a new root creates `scope_expansion_confirmation`; it is not merged automatically.
5. Scope amendment uses a typed command containing the pending question id, proposed roots, and confirmation. This is persisted as `FlowInput(type=scope_amendment)`.
6. Discovered hosts are accepted only when `ScopePolicy.contains(discovered, authorized_roots)` returns true or a configured derivation rule proves that the asset belongs to an authorized domain/CIDR.
7. User text produces goals/constraints/scope only. It never produces an asset fact, open port, service, vulnerability, or credential.
8. Flow memory imports only facts emitted by validated Blackboard/Evidence records and filters them against the current scope before the next Task.

## State and Request Contracts

The primary Task request passed into the graph is:

```python
@dataclass(frozen=True, slots=True)
class FlowTaskRequest:
    flow_id: str
    task_id: str
    input_id: str
    thread_id: str
    raw_text: str
    goal: str
    intent: str
    authorized_scope: tuple[str, ...]
    constraints: dict[str, Any]
    memory_context: dict[str, Any]
    memory_version: int
    model_provider: str | None
```

`FlowTaskRequest.to_stage6_state()` may create a compatibility `request` mapping for old planner functions, but that mapping must not include synthetic `known_assets`. Existing code needing prior facts reads `memory_context` explicitly.

`Stage6GraphState` is expanded with:

```text
flow_id, task_id, input_id, thread_id
raw_input, normalized_intent, authorized_scope
memory_context, memory_version
request, stage1_plan, stage3_state
approval_request, evidence_records
memory_snapshot, report_data
runtime_status, terminal_status, node_trace
```

The Stage 6 public API becomes:

```python
Stage6Runtime.invoke_task(task_request: FlowTaskRequest, *, max_ticks: int | None = None)
Stage6Runtime.resume_task(task_context: ResumeTaskContext, decisions: list[ApprovalDecision])
Stage6Runtime.inspect(thread_id: str)
```

The old `invoke(request, approvals, thread_id, max_ticks)` remains as a deprecated adapter for regression compatibility and converts only explicit legacy fields.

## SQLite Schema and Transaction Rules

`flow_store.py` uses `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000`, and an explicit `schema_migrations` table. JSON is encoded with stable keys and UTF-8. SQL is always parameterized.

Tables:

```text
flows
flow_inputs
tasks
pending_questions
approval_requests
flow_memory_snapshots
flow_events
schema_migrations
```

Important constraints and indexes:

- `UNIQUE(flow_id, idempotency_key)` on `flow_inputs`.
- `UNIQUE(thread_id)` on `tasks`.
- `UNIQUE(flow_id, version)` on `flow_memory_snapshots`.
- `INDEX(flow_id, status, queue_sequence)` on `flow_inputs`.
- `INDEX(flow_id, status, created_at)` on `tasks`.
- `INDEX(flow_id, sequence)` and `INDEX(task_id, sequence)` on `flow_events`.
- One pending ApprovalRequest per Task, enforced by repository transaction logic and a partial unique index where supported.
- `PRAGMA foreign_key_check` must be empty after migrations.

The unit-of-work API collects committed events:

```python
with store.unit_of_work() as uow:
    flow = uow.flows.require(flow_id)
    task = uow.tasks.create(task_value)
    event = uow.events.append(new_event)
committed_events = uow.committed_events
events.publish_many(committed_events)
```

If the transaction rolls back, `committed_events` is empty and nothing is broadcast.

## Event Contract

### Lifecycle events

```text
flow.created
flow.status_changed
flow.stopped
flow.finished
flow.failed
flow.recovered
input.received
input.analyzed
input.queued
input.accepted
input.rejected
question.created
question.answered
task.created
task.started
task.waiting_input
task.waiting_approval
task.finished
task.failed
approval.required
approval.resolved
memory.updated
checkpoint.saved
```

### Runtime progress events

```text
graph.node_started
graph.node_completed
graph.node_failed
plan.created
plan.validation_passed
plan.validation_failed
action.ready
action.leased
action.started
action.completed
action.failed
action.waiting_approval
tool.started
tool.completed
tool.failed
evidence.recorded
report.generated
```

P0 event timing is honest about the protected core boundary: Flow/graph/checkpoint lifecycle events are emitted live at their boundaries; detailed action/lease/tool events are projected immediately when a controlled orchestration segment returns. The plan does not modify the kernel to stream from inside an in-flight scheduling tick. A future version may add a read-only observer port only after a separate design review proves it cannot affect decisions.

Every event type has a versioned payload schema in `docs/开发文档/flow_event_contract.md`. Payloads contain identifiers, statuses, duration, bounded summaries, hashes, and evidence references. They do not contain environment values, API keys, raw credentials, authorization headers, or unlimited tool stdout/stderr.

### Realtime delivery

- `PersistentEventSink.emit()` appends to SQLite and publishes only after commit.
- `FlowEventBus.subscribe(flow_id, after_sequence)` returns historical events first, then live events.
- Subscription registration and replay catch-up use a lock and sequence de-duplication so events at the boundary are neither missed nor duplicated.
- Each subscriber has a bounded queue. On overflow it receives/closes with a `subscriber_overflow` diagnostic including the last delivered sequence; it never silently drops persisted events.
- `EventSubscription.close()` is idempotent and removes the subscriber.
- Cross-process correctness relies on replay. P0 does not claim that the in-memory bus broadcasts between separate processes.

## Input Routing Algorithm

`FlowService.submit_input()` executes in this order:

1. Validate non-empty text, provider/resource identifiers, Flow ownership context, and idempotency key.
2. Persist `FlowInput(received)` and `input.received` before invoking the analyzer.
3. If the idempotency key already exists, return the existing submission without new events or work.
4. If a pending non-approval question exists, classify as `question_answer`, correlate it, and validate against `expected_answer_schema`.
5. If a pending ApprovalRequest exists, ordinary text cannot resolve it. Queue or reject the text according to Flow status and emit a message directing the caller to typed approval.
6. If a Task is `running`, `stopping`, or `waiting_approval`, mark input `queued`; do not create another active Task.
7. Otherwise analyze intent. Missing scope creates a question. A new root creates a scope-expansion question. General chat returns a non-execution response while preserving the input audit record.
8. Build `FlowTaskRequest`, read the latest scoped memory snapshot, create a Task and worker lease, and enqueue execution.
9. On Task terminal state, release the lease, persist result/memory/events, then claim the oldest queued input using `queue_sequence`.

Per-Flow concurrency is serialized by a database lease plus a process lock. A second process can take a lease only after `lease_expires_at`; lease ownership and run attempt are persisted.

## Approval Algorithm

`FlowService.resolve_approval(flow_id, approval_id, decisions, actor)` validates:

- the Flow, Task, ApprovalRequest, and actor ownership context match;
- request status is `pending` and not expired;
- every action id is requested exactly once;
- decisions use allowed values and required reason fields;
- checkpoint inspection reports the same thread and truth version;
- the Task is still `waiting_approval`.

It commits `approval.resolved`, changes Task/Flow status to running, and calls `resume_task`. A stale truth version changes the request to `expired` and creates a new diagnostic event; it never applies stale decisions.

## Memory Algorithm

After evidence processing and before report completion, `FlowMemoryAgent`:

1. Reads validated evidence records and TargetBlackboard facts from the Task result.
2. Discards fields without provenance and facts outside the authorized scope.
3. Normalizes asset and service keys and merges by stable identity.
4. Preserves older facts when the new result is additive; records conflicts rather than silently overwriting them.
5. Creates immutable memory snapshot version N+1 linked to the source Task.
6. Emits `memory.updated` with counts and version, not raw secrets.
7. Supplies the next Task with a bounded `memory_context` containing scope-filtered facts, summaries, and evidence references.

No Task imports the prior Task's mutable LangGraph state. Checkpoints remain Task-local; Flow memory is the explicit cross-Task contract.

## Checkpoint and Recovery Rules

- Pin `langgraph-checkpoint-sqlite==3.1.1` and verify the installed `SqliteSaver` API before coding against it.
- Use a dedicated checkpoint SQLite path or documented tables in the runtime database; do not create a new in-memory saver per command.
- Checkpointer connection lifetime covers the worker/service lifetime and uses `check_same_thread=False` only with explicit serialization.
- `checkpoint.saved` contains thread id, checkpoint id/hash, and Task id, not full state.
- Restart recovery inspects every non-terminal Task:
  - `waiting_approval`: restore the pending request and do not resume automatically.
  - `running` with valid checkpoint: reacquire/renew lease and resume using the same thread.
  - `running` without checkpoint: mark failed with `checkpoint_missing` and emit a recovery event.
  - expired worker lease: increment run attempt before retry and preserve idempotency.
  - `processing` input without a Task: return it to queued.
- Recovery is idempotent. Running recovery twice produces no duplicate Task, approval, memory version, or terminal event.

---

## Implementation Tasks

### Task 0: Baseline and Characterization Gate

**Files:** inspect all files listed above; add characterization tests beside existing tests where behavior is not already covered.

**Steps:**

- [ ] Record `git status --short`, Python/package versions, and `python -m pytest --collect-only -q` without modifying the worktree.
- [ ] Record SHA-256 hashes of every protected kernel file in a baseline manifest. This captures the current dirty-worktree content, not Git HEAD, so pre-existing user changes are preserved.
- [ ] Run the currently available test suite and record actual pass/fail/collection counts. Missing or user-deleted tests are reported, not reconstructed from assumptions.
- [ ] Add characterization tests for current Stage 6 invoke/resume, Stage 3 approval/lease behavior, planner target fallback, chat request construction, evidence provenance, and report output.
- [ ] Run each new characterization test and confirm it passes against current behavior, except tests intentionally documenting bugs that will become RED in later tasks.
- [ ] Save the baseline evidence in the implementation session notes; do not update `PROGRESS.md` yet.

**Gate:** no Stage 1-6 integration refactor begins until the current safety/approval/lease behavior has executable coverage and the protected-kernel hash manifest exists.

### Task 1: Flow Domain Models and State Machines

**Files:** create `agent_core/flow_models.py`; create `tests/test_flow_models.py`.

**RED tests:**

- Invalid Flow/Task transitions raise `ValueError` with source and destination status.
- Empty raw input, Flow id, Task id, event type, or idempotency key is rejected.
- `FlowTaskRequest` rejects empty authorization scope for an executable penetration-test Task.
- Public serialization redacts keys containing password, secret, token, credential, and authorization.
- UTC timestamps and memory versions are monotonic/validated.

**GREEN implementation:** add frozen slotted dataclasses, enums/string constants, constructors, transition functions, public serializers, and redaction. Keep this module independent from SQLite, LangGraph, and network code.

**Verification:** `python -m pytest -q tests/test_flow_models.py`.

### Task 2: SQLite Store, Migrations, and Unit of Work

**Files:** create `agent_core/flow_store.py`; create `tests/test_flow_store.py`.

**RED tests:**

- Migration creates all tables/indexes, enables WAL/foreign keys, and passes `foreign_key_check`.
- Flow/Input/Task/Question/Approval/Memory/Event round-trip retains UTF-8 and typed JSON.
- Duplicate `(flow_id, idempotency_key)` returns the existing input and creates no extra Task.
- A forced transaction failure rolls back both state and event.
- Event sequence remains increasing after closing and reopening the database.
- Competing claims cannot acquire the same active Task/queued input lease.

**GREEN implementation:** implement schema version 1, parameterized repositories, `require_*` methods, transaction nesting guard, committed event collection, queue sequence assignment, worker lease compare-and-swap, and stable JSON encoding.

**Verification:** `python -m pytest -q tests/test_flow_store.py`.

### Task 3: Persistent and Realtime Event Infrastructure

**Files:** create `agent_core/flow_events.py`; create `tests/test_flow_events.py`.

**RED tests:**

- A new subscriber replays exactly the rows after `after_sequence`.
- An event committed during replay appears once after the historical batch.
- Publishing before DB commit is rejected by the recorder API.
- Subscriber close is idempotent and stops delivery.
- Full subscriber queue closes with an overflow diagnostic and preserves replayability.
- Sensitive nested payload fields and excessive output are redacted/truncated.

**GREEN implementation:** add `RuntimeEventSink` protocol, `PersistentEventSink`, `FlowEventBus`, `EventSubscription`, replay/live lock, sequence de-duplication, bounded queues, and payload sanitizer.

**Verification:** `python -m pytest -q tests/test_flow_events.py tests/test_flow_store.py`.

### Task 4: Natural-Language Intent and Scope Policy

**Files:** modify `agent_core/intent_analysis.py`; create `agent_core/flow_input.py`; create `tests/test_flow_input.py`; extend intent characterization tests.

**RED tests:**

- Chinese and English messages preserve raw text, language, title, intent, constraints, and explicit targets.
- Missing/ambiguous targets yield `scope_required` and no executable request.
- Duplicate URL/host targets normalize without manufacturing asset facts.
- A new root on an existing Flow yields `scope_expansion_confirmation`.
- A discovered subdomain/IP is accepted only by a documented derivation rule.
- Malformed model JSON fails closed and stores an analyzable error code.
- Tests inject an analyzer and perform zero HTTP requests.

**GREEN implementation:** extend the response schema compatibly; add analyzer protocol/default adapter; implement normalization, `ScopePolicy`, scope-quality classification, request construction, and typed errors. Preserve existing `parse_intent_analysis_result()` callers.

**Verification:** `python -m pytest -q tests/test_flow_input.py` plus current intent/chat regression tests.

### Task 5: Remove Synthetic Assets and Unsafe Target Fallbacks

**Files:** modify `agent_core/chat.py`, `agent_core/mvp_runner.py`, planning/request validation code, and their tests.

**RED tests:**

- `build_local_stage1_ptt_plan` raises a typed missing-scope error instead of selecting a default IP.
- Flow Task request serialization contains no auto-generated `known_assets`.
- Raw user claims about ports/findings do not enter TargetBlackboard as verified facts.
- Explicit legacy `known_assets` are quarantined as unverified compatibility input and cannot bypass discovery/validation.
- Existing valid explicit-scope planning still selects and validates the same route.

**GREEN implementation:** remove `_target_from_request` default return, change callers to handle missing scope before planning, deprecate `_known_asset`, introduce compatibility quarantine where necessary, and update chat to delegate to Flow input rather than direct DAG creation.

**Verification:** run focused planner/chat/MVP tests and Stage 1-2 regression tests available in the workspace.

### Task 6: Scoped Cross-Task Flow Memory

**Files:** create `agent_core/flow_memory.py`; create `tests/test_flow_memory.py`. Existing Blackboard and evidence modules are read-only inputs to this adapter.

**RED tests:**

- Export accepts verified evidence facts and rejects facts with missing provenance.
- Facts outside authorized scope are excluded and produce a diagnostic event.
- Snapshot versions increase exactly once per completed Task.
- Two Tasks merge additive service facts and record conflicts without destructive overwrite.
- Import returns a bounded scope-filtered context and does not expose credentials.
- Raw input alone cannot create a memory asset.

**GREEN implementation:** add memory exporter/importer, canonical identities, provenance checks against existing evidence fields, conflict records, redaction, snapshot persistence hooks, and context size limits. If the protected state lacks enough provenance for a fact, exclude the fact and emit a diagnostic; do not modify the orchestration/evidence kernel to manufacture provenance.

**Verification:** `python -m pytest -q tests/test_flow_memory.py` plus evidence/blackboard regression tests.

### Task 7: Durable LangGraph Checkpointer

**Files:** add/update `requirements-runtime.txt`; create `agent_core/flow_checkpoint.py`; create `tests/test_flow_checkpoint.py`.

**RED sequence:** add an import/API test, run it to observe the missing package or missing wrapper, install the exact pin, then implement against the verified API.

**Tests:**

- Setup/write/close/reopen preserves a checkpoint for one thread.
- Two Task threads remain isolated.
- Checkpoint inspection returns a bounded reference/metadata view.
- Corrupt or missing checkpoint maps to typed recovery errors.
- Connection closure and concurrent serialized access do not leak resources.

**GREEN implementation:** provide saver context/lifecycle, setup, health check, inspect, and runtime factory. Do not default production Flow execution back to `InMemorySaver`.

**Verification:** `python -m pytest -q tests/test_flow_checkpoint.py` and an explicit package version/import command.

### Task 8: Refactor the Stage 6 Boundary into a Flow-Aware Graph Runtime

**Files:** modify `agent_core/stage6_runtime.py`; use new Flow memory/observer adapters; create `tests/test_flow_stage6_integration.py`; retain/update Stage 6 regression tests. Do not modify `stage2_contract.py`, evidence/report construction, or the controlled orchestration kernel.

**RED tests:**

- `invoke_task()` carries Flow/Task/Input/thread identifiers through every node.
- Intent node consumes normalized intent rather than hard-coding `penetration_test`.
- Planner receives explicit scope, constraints, and memory context without synthetic assets.
- Every graph node emits start/completed or failed events with correlation ids.
- Approval interrupt persists action ids/truth version and survives saver reopen.
- Evidence produces one memory snapshot; terminal report includes stable summary.
- Deprecated legacy invoke still handles valid legacy requests under explicit scope.
- The exact request entering `accept_stage1_ptt_plan()` and the exact state returned by the controlled Stage 3 call retain their established contracts.

**GREEN implementation:** expand graph state, add Flow-aware APIs, add a node wrapper for event emission/error mapping, insert a memory node between evidence and report, inject checkpointer/event sink/memory exporter, and keep old invoke as an adapter. The reviewer and execute nodes remain adapters around the existing Stage 2/3 calls; preserve their inputs, outputs, validation, scheduling, lease, approval, execution-gate, and conditional-routing semantics.

**Verification:** `python -m pytest -q tests/test_flow_stage6_integration.py` plus Stage 2-6 regression suites.

### Task 9: Read-Only Orchestration Event Projection

**Files:** create `agent_core/flow_observers.py`; create `tests/test_flow_observers.py`; modify only the Stage 6 composite-node wrapper to call the observer before/after the protected core.

**RED tests:**

- Snapshot projection derives ready/leased/started/completed/failed action events from persisted node status and Stage 3 tick/result data.
- Approval wait/resolution and lease expiration/retry projections contain action/truth/lease identifiers already present in the returned state.
- Tool outcome projection contains adapter name, status, evidence hash, and bounded summaries only when those fields already exist in the result.
- Projecting events does not mutate the before/after dictionaries; deep-equality and content-hash assertions prove this.
- Retry/resume de-duplicates projected events using a stable event key built from Task, action, status, truth version, and run attempt.
- With a no-op observer/sink, controlled runtime output is byte-for-byte equivalent to the characterization fixture.

**GREEN implementation:** implement `OrchestrationEventProjector.project(before, after, context) -> tuple[NewFlowEvent, ...]` using deep copies and no mutation callbacks. The Stage 6 execute boundary emits `graph.node_started` before calling the protected core and projects detailed events only after the core returns. Do not edit Stage 3, scheduler, lease, Arbiter, approval, execution-gate, action-executor, operator-runtime, or backend-policy code.

**Verification:** run `python -m pytest -q tests/test_flow_observers.py` plus Stage 3-4, lease, approval, action-executor, and Flow event regression tests. Recompute protected-kernel SHA-256 hashes and require an exact match with the Task 0 baseline manifest.

### Task 10: FlowService and Typed Approval

**Files:** create `agent_core/flow_service.py`; create `tests/test_flow_service.py`.

**RED tests:**

- Create with explicit scope persists input before analyzer execution and starts one Task.
- Create without scope persists a question and never invokes Stage 6.
- Waiting question consumes the next matching answer before Task creation.
- Running/waiting-approval Flow queues additional input FIFO.
- Text "approve and continue" does not alter ApprovalRequest.
- Typed valid decisions resume the exact Task; stale/wrong decisions fail closed.
- Completed Flow accepts a second Task with a different thread and latest memory.
- Duplicate submission returns the original ids with no duplicate events.
- Out-of-scope request does not mutate authorization.

**GREEN implementation:** implement create/submit/answer/amend-scope/resolve-approval/stop/status use cases, transaction/event ordering, per-Flow process lock, and Task handoff interface.

**Verification:** `python -m pytest -q tests/test_flow_service.py tests/test_flow_input.py tests/test_flow_store.py tests/test_flow_events.py`.

### Task 11: Durable Worker, Queue Drain, and Cancellation

**Files:** create `agent_core/flow_worker.py`; create `tests/test_flow_worker.py`.

**RED tests:**

- Only one worker owns a Flow lease at a time.
- Additional input remains queued while a Task runs.
- Terminal Task releases lease and claims the oldest queued input.
- Worker crash after Task creation does not create a duplicate Task on retry.
- Stop marks stopping/stopped and does not corrupt checkpoint or memory.
- Worker emits heartbeat/status events without unbounded event volume.

**GREEN implementation:** add lease claim/renew/release, synchronous worker loop suitable for future background execution, FIFO drain, idempotent run attempts, cooperative stop checks, and bounded heartbeat policy.

**Verification:** `python -m pytest -q tests/test_flow_worker.py tests/test_flow_service.py`.

### Task 12: Restart Recovery

**Files:** create `agent_core/flow_recovery.py`; create `tests/test_flow_recovery.py`.

**RED tests:**

- Pending approval remains pending and is queryable after reopen.
- Running Task with valid checkpoint resumes same thread and attempt semantics.
- Missing/corrupt checkpoint fails explicitly with diagnostic event.
- Expired lease is reclaimed once.
- Orphan processing input returns to queue.
- Running recovery twice is a no-op on the second run.

**GREEN implementation:** inspect non-terminal records, reconcile leases/checkpoints/questions/approvals, invoke worker only for resumable work, emit one recovery event per actual correction, and return a structured `RecoveryReport`.

**Verification:** `python -m pytest -q tests/test_flow_recovery.py tests/test_flow_checkpoint.py tests/test_flow_worker.py`.

### Task 13: Chat and CLI Integration

**Files:** create `agent_core/flow_cli.py`; modify `agent_core/chat.py`, `agent_core/app.py`, `agent_core/stage6_cli.py`, `agent_core/__init__.py`; create `tests/test_flow_cli.py`; update chat/app tests.

**Commands:**

```text
python -m agent_core.flow_cli create --input "Assess https://example.test with non-destructive checks" --db outputs/flow.sqlite
python -m agent_core.flow_cli input --flow-id FLOW_ID --input "Also review the login endpoint" --db outputs/flow.sqlite
python -m agent_core.flow_cli status --flow-id FLOW_ID --db outputs/flow.sqlite
python -m agent_core.flow_cli events --flow-id FLOW_ID --after-sequence 0 --follow --db outputs/flow.sqlite
python -m agent_core.flow_cli approve --flow-id FLOW_ID --approval-id APPROVAL_ID --decisions approvals.json --db outputs/flow.sqlite
python -m agent_core.flow_cli stop --flow-id FLOW_ID --reason operator_request --db outputs/flow.sqlite
python -m agent_core.flow_cli recover --db outputs/flow.sqlite
```

**RED tests:** natural-language create/input, replay/follow JSON Lines ordering, typed approval file requirement, status redaction, recover exit codes, interactive chat reuse of one Flow, and legacy Stage 6 CLI compatibility.

**GREEN implementation:** wire one application factory, make chat retain Flow id across turns, expose stable JSON errors/exit codes, close subscriptions/connections on exit, and keep external dependencies injectable for tests.

**Verification:** `python -m pytest -q tests/test_flow_cli.py` plus chat/app/stage6_cli regression tests.

### Task 14: Documentation, Migration, and Final Verification

**Files:** create architecture/event docs; modify `README.md`, `PROGRESS.md`, dependency metadata.

**Documentation must include:** aggregate/state diagrams, DB/checkpoint paths, state transitions, authorization/amendment rules, asset provenance, memory lifecycle, approval schema, full event catalog/payload examples, replay/overflow behavior, CLI examples, restart procedure, and compatibility/deprecation notes.

**Fresh verification commands:**

```text
python -m pytest -q tests/test_flow_models.py tests/test_flow_store.py tests/test_flow_events.py tests/test_flow_input.py tests/test_flow_memory.py tests/test_flow_checkpoint.py tests/test_flow_observers.py tests/test_flow_stage6_integration.py tests/test_flow_service.py tests/test_flow_worker.py tests/test_flow_recovery.py tests/test_flow_cli.py
python -m pytest -q
python -m compileall agent_core
python -m agent_core.flow_cli --help
python -m agent_core.stage6_cli --help
```

Run an offline end-to-end scenario with an injected deterministic analyzer/runner, close and reopen both SQLite databases at an approval pause, replay events from the last sequence, resolve approval structurally, append a second Task, and confirm memory version increments. Record exact output/counts. Update `PROGRESS.md` only after these commands pass.

## End-to-End Acceptance Scenarios

### A. New Flow with explicit target

Input: `请对 https://example.test 做 Web 安全评估，只做非破坏性探测。`

Expected: Flow and raw input persist first; intent retains Chinese language and constraints; one Task starts with explicit scope; request has no `known_assets`; ordered lifecycle and graph-node events are replayable.

### B. Missing target

Input: `帮我做一次安全评估。`

Expected: Flow becomes `waiting_user`; a `scope_required` question persists; no plan, Task, tool, or approval event occurs. A target answer creates exactly one Task.

### C. Autonomous asset memory

Task 1 discovers an in-scope service and emits evidence. Expected: memory version 1 stores the service with provenance. Task 2 receives it in `memory_context`; the original user input is not cited as evidence and out-of-scope discoveries are absent.

### D. Input while running

While Task 1 runs, submit `再检查登录接口`. Expected: durable queued input and immediate event; no concurrent Task. After Task 1 terminates, Task 2 starts with a new thread and latest memory.

### E. Approval boundary

While waiting approval, submit `可以，继续`. Expected: no approval mutation and no resume. A typed decision matching approval id/action ids/truth version resumes the same checkpoint and emits `approval.resolved`.

### F. Restart and reconnect

Stop the process after approval pause and queued input. Reopen DB/checkpointer, run recovery, replay with the previous sequence, then subscribe live. Expected: no missing/duplicate event, approval stays pending, queue order remains stable, and recovery is idempotent.

## Completion Checklist

- [ ] Natural language is the canonical entry across chat, app, CLI, and Flow service.
- [ ] Stage 6 intent is real, not hard-coded.
- [ ] Missing scope cannot reach planner/executor and no default IP remains.
- [ ] No primary path creates `known_assets` from user text.
- [ ] Memory facts have evidence provenance and are scope-filtered.
- [ ] Multiple Tasks use distinct checkpoints and share only explicit Flow memory.
- [ ] Input, questions, approvals, queue, worker lease, memory, and events survive restart.
- [ ] Natural language cannot approve actions or expand scope implicitly.
- [ ] Lifecycle, graph, action, tool, evidence, memory, report, checkpoint, and recovery events are persisted and replayable.
- [ ] Realtime subscribers have correct replay/live boundary and explicit overflow behavior.
- [ ] The protected controlled-orchestration kernel matches the Task 0 SHA-256 baseline exactly.
- [ ] Existing Stage 1-6 safety/approval/lease/validation behavior has regression coverage and unchanged outputs at the protected boundary.
- [ ] Complete available test suite and compile checks pass with fresh output.
- [ ] Documentation and `PROGRESS.md` report only evidence actually observed.

## Instructions for the Next Session

Read this file and `PROGRESS.md` completely, inspect current `git status`, then start at Task 0. Do not batch implementation before RED tests. After each Task, report changed files, exact test command, and exact result; continue only when the focused regression set is green. Treat any discovered mismatch in installed LangGraph APIs or current workspace tests as evidence to update this plan explicitly before changing architecture.
