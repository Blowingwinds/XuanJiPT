# Durable Flow Runtime Architecture

## Purpose

The Flow runtime is the canonical application entry for XuanJiPT. It accepts
natural language, persists it before analysis, creates independently
checkpointed Tasks, carries verified memory between Tasks, pauses on typed
questions or approvals, and exposes ordered durable events.

Legacy JSON Stage 6 invocation remains a compatibility adapter. It is not the
primary application contract.

## Aggregate And Runtime Boundaries

```text
Flow
|- FlowInput (raw durable instruction, answer, or typed scope amendment)
|- Task 1 (thread_id A, request/result snapshot, lease/run attempt)
|- Task 2 (thread_id B, imports Flow memory version N)
|- PendingQuestion (scope or runtime clarification)
|- ApprovalRequest (typed actions + truth version)
|- FlowMemorySnapshot 1..N (verified facts only)
`- FlowEvent 1..N (global persisted sequence)

Natural language
  -> FlowService: persist input.received
  -> Analyzer + ScopePolicy
  -> Task or PendingQuestion
  -> FlowWorker: Task lease + Stage6Runtime
  -> checkpoint / approval interrupt / terminal result
  -> FlowMemoryManager
  -> FIFO next input

Every mutation
  -> flow.sqlite transaction + flow_events
  -> post-commit FlowEventBus publish
```

`FlowService` owns application use cases and per-process Flow locks.
`FlowStore` owns the SQLite transaction and repository boundary. `FlowWorker`
owns Task lease/run lifecycle and FIFO draining. `FlowRecovery` reconciles
durable state after restart. None of these modules may make scheduling,
approval, evidence, truth-version, or execution-policy decisions inside the
protected orchestration kernel.

## Storage Layout

The operational CLI defaults to:

```text
outputs/flow.sqlite               domain state and ordered events
outputs/flow.checkpoints.sqlite   LangGraph checkpoints
```

For a custom `--db path/name.sqlite`, the checkpoint database is
`path/name.checkpoints.sqlite`.

The Flow database uses WAL, foreign keys, a 5000 ms busy timeout, explicit
`BEGIN IMMEDIATE` units of work, stable UTF-8 JSON, and parameterized SQL. The
tables are:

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

The checkpoint database is managed by `langgraph-checkpoint-sqlite==3.1.1`.
Each Task has one immutable `thread_id`; a later Task in the same Flow always
uses a different thread.

## State Transitions

Flow states:

```text
created
  -> running | waiting_user | waiting_input | stopped | failed
running
  -> waiting_user | waiting_input | waiting_approval | stopping | finished | failed
waiting_user
  -> running | waiting_input | stopping | stopped | failed
waiting_approval
  -> running | waiting_input | stopping | stopped | failed
waiting_input
  -> running | stopping | stopped | finished | failed
stopping -> stopped | failed
```

`finished -> running` and `stopped -> running` are application-level reopen
operations performed only when `submit_input()` creates a new Task. `failed`
requires explicit recovery; normal input cannot reopen it.

Task states:

```text
created -> queued -> running
running -> waiting_input | waiting_approval | stopping | finished | failed
waiting_input | waiting_approval -> running | stopping | stopped | failed
stopping -> stopped | failed
```

Terminal Task records release their lease. A finished Task atomically claims
the oldest queued FlowInput as `processing`; only that exact claimed input can
be consumed into the next Task.

## Input And Idempotency

Natural-language input is inserted as `received` and its `input.received`
event is committed before Analyzer execution. A duplicate `(flow_id,
idempotency_key)` returns the original input, Task/question identifiers, and
event sequence without invoking the Analyzer or appending events.

Input routing priority is:

1. Correlate the exact pending question.
2. Queue while a Task is running or waiting for approval.
3. Analyze immediately when the Flow is idle or finished.

Natural-language strings such as `approve`, `continue`, or `ok` are ordinary
queued input. They never resolve `ApprovalRequest` and never expand scope.

## Authorization And Scope Amendment

Only explicit Analyzer targets can establish the initial authorization roots.
Missing scope creates a `scope_required` question; planner and worker are not
called. A later request may omit targets and inherit current roots.

A new root creates `scope_expansion_confirmation`. It is stored in the pending
question and cannot mutate `Flow.authorized_scope`. Expansion requires the
typed `amend_scope(flow_id, question_id, proposed_roots, confirmed, ...)`
command. The roots must exactly match the pending proposal. A confirmed command
merges roots and resumes the already-normalized origin request without a second
Analyzer call.

Discovery may add child facts only when `ScopePolicy.contains()` proves exact,
subdomain, CIDR, or evidence-backed DNS derivation containment. Discovery never
authorizes a new root.

## Asset Provenance And Memory

User text supplies goals, constraints, and authorization candidates. It never
creates `known_assets`, services, findings, credentials, or evidence.

Memory accepts only verified runtime facts with:

```text
source_task_id
source_action_id
evidence_ref
observed_at
confidence
```

Facts without provenance or outside current scope are excluded with a
diagnostic event. Snapshots are immutable and versioned per Flow. Task N+1
imports a bounded, redacted view of the latest snapshot and records
`memory_version_read`; conflicting observations are retained rather than
silently overwritten.

## Approval Contract

Approval is a typed command, separate from chat/input:

```json
{
  "truth_version": 4,
  "decisions": [
    {
      "action_id": "act-001",
      "decision": "approved",
      "reason": "authorized change window",
      "actor_id": "reviewer-001"
    }
  ]
}
```

The service requires a pending ApprovalRequest, exact Flow/Task/request IDs,
the exact truth version, and exactly one decision for every requested Action.
It then validates the same values against the durable checkpoint before
committing `approval.resolved` and resuming that Task/thread.

## Worker Lease And Stop

Task lease acquisition is a SQLite compare-and-swap over owner and expiry. A
live lease blocks every worker, including a retry by the same worker, from
starting a duplicate run. An expired lease may increment `run_attempt` and
resume the same Task/thread. Heartbeats renew every time but emit status events
at a bounded interval.

Stop is cooperative. `FlowService.stop()` records `stopping`; the worker checks
this state after the current Stage 6 boundary returns, releases the lease, and
records `stopped` without exporting partial facts into Flow memory. Checkpoint
data is retained.

## Restart Procedure

1. Reopen the Flow database and checkpoint database.
2. Build the application with the same paths.
3. Run `python -m agent_core.flow_cli recover --db <path>`.
4. Inspect any non-zero recovery result and `flow.recovered` diagnostics.
5. Replay events after the consumer's last committed sequence.

Recovery preserves pending approval, validates checkpoints before resuming an
expired running Task, returns orphan `processing` input to FIFO, and fails
missing/corrupt checkpoints explicitly. Every correction rechecks current
state inside its transaction, so a second recovery scan is a no-op.

## CLI And Compatibility

```text
python -m agent_core.flow_cli create --input "Assess https://example.test" --db outputs/flow.sqlite
python -m agent_core.flow_cli input --flow-id FLOW_ID --input "Review login" --db outputs/flow.sqlite
python -m agent_core.flow_cli status --flow-id FLOW_ID --db outputs/flow.sqlite
python -m agent_core.flow_cli events --flow-id FLOW_ID --after-sequence 0 --follow --db outputs/flow.sqlite
python -m agent_core.flow_cli approve --flow-id FLOW_ID --approval-id APPROVAL_ID --decisions approvals.json --db outputs/flow.sqlite
python -m agent_core.flow_cli stop --flow-id FLOW_ID --reason operator_request --db outputs/flow.sqlite
python -m agent_core.flow_cli recover --db outputs/flow.sqlite
```

`python -m agent_core.stage6_cli` remains available for explicit-scope legacy
JSON requests. It does not provide Flow multi-Task memory, durable input
routing, typed scope amendment, or Flow event subscription.
