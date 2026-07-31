# Flow Event Contract

## Envelope

Every event is committed to `flow_events` before in-process delivery:

```json
{
  "sequence": 42,
  "event_id": "event-...",
  "schema_version": 1,
  "flow_id": "flow-...",
  "task_id": "task-...",
  "input_id": "input-...",
  "action_id": null,
  "event_type": "task.started",
  "source": "flow_worker",
  "severity": "info",
  "correlation_id": null,
  "causation_id": null,
  "payload": {"run_attempt": 1, "worker_id": "flow-cli-worker"},
  "created_at": "2026-07-31T00:00:00+00:00"
}
```

`sequence` is the only ordering authority. It is a global SQLite autoincrement
value; timestamps are informational. Payloads are recursively redacted and
bounded before persistence.

## Lifecycle Events

| Event | Required payload fields | Emission boundary |
|---|---|---|
| `flow.created` | `title` | Flow and origin input transaction |
| `flow.status_changed` | `from`, `to`; optional `reason` | Same transaction as Flow state |
| `flow.stopped` | optional `reason` | Cooperative terminal stop |
| `flow.finished` | optional counts | Terminal Flow completion |
| `flow.failed` | `error_code` | Terminal Flow failure |
| `flow.recovered` | `correction`; optional `error_code`, record id | Recovery correction transaction |
| `input.received` | `input_type` | Raw input persistence |
| `input.analyzed` | normalized intent/scope summary | Analyzer result persistence |
| `input.queued` | `queue_sequence`; optional `reason` | FIFO queue mutation |
| `input.processing` | `queue_sequence` | Worker queue claim |
| `input.accepted` | `task_id` or `question_id` | Task/question creation |
| `input.rejected` | `error_code` | Fail-closed input result |
| `question.created` | `question_id`, `kind` | Pending question insert |
| `question.answered` | `question_id`; optional `confirmed`, `proposed_roots` | Answer/amendment commit |
| `task.created` | `thread_id`, `memory_version` | Task insert |
| `task.started` | `worker_id`, `run_attempt` | Lease-backed start |
| `task.waiting_input` | optional question id | Runtime input pause |
| `task.waiting_approval` | `approval_request_id` | Approval pause commit |
| `task.finished` | `run_attempt` | Terminal Task transaction |
| `task.failed` | `error_code` or run summary | Terminal Task transaction |
| `task.stopped` | `run_attempt` | Cooperative terminal stop |
| `approval.required` | `approval_request_id`, `action_ids`, `truth_version` | Approval insert |
| `approval.resolved` | `approval_request_id`, `status`, `action_ids`, `truth_version` | Typed resolution commit |
| `memory.updated` | `version`, `asset_count`, `service_count`, `finding_count` | Snapshot insert |
| `checkpoint.saved` | checkpoint id/hash summary | Checkpoint lifecycle boundary |
| `worker.heartbeat` | `worker_id` | Rate-limited lease heartbeat |

Events not emitted by a particular path are not synthesized. For example,
`flow.finished` is not a substitute for the persisted `flow.status_changed`
event already associated with the terminal mutation.

## Graph And Planning Events

| Event | Required payload fields |
|---|---|
| `graph.node_started` | `node` |
| `graph.node_completed` | `node`, bounded status summary |
| `graph.node_failed` | `node`, redacted error type/message |
| `plan.created` | plan/route identifiers and bounded counts |
| `plan.validation_passed` | validation identifier/counts |
| `plan.validation_failed` | bounded validation errors |

Graph node events carry Flow/Task/Input correlation IDs. A node failure event
is persisted before the exception is re-raised at the runtime boundary.

## Controlled Orchestration Projection

The protected orchestration kernel does not emit events from decision
branches. `OrchestrationEventProjector` compares deep-copied before/after
snapshots after a controlled segment returns.

| Event | Required payload fields |
|---|---|
| `action.ready` | action id/status, truth version, run attempt |
| `action.leased` | action id, lease id/owner/expiry, run attempt |
| `action.started` | action id, status, run attempt |
| `action.completed` | action id, status, truth version, run attempt |
| `action.failed` | action id, status, bounded reason, run attempt |
| `action.waiting_approval` | action id, truth version, approval identity |
| `tool.started` | action id, adapter/tool name |
| `tool.completed` | action id, adapter/tool name, status, evidence hash, bounded summary |
| `tool.failed` | action id, adapter/tool name, status, bounded error |
| `evidence.recorded` | action id, evidence reference/hash |
| `report.generated` | report identifier and bounded summary |

Projected events use a stable deduplication key composed from Task, Action,
status, truth version, run attempt, and event type. Projection cannot mutate or
return orchestration state.

## Example Approval Sequence

```json
{"sequence":100,"event_type":"task.waiting_approval","payload":{"approval_request_id":"approval-1"}}
{"sequence":101,"event_type":"approval.required","payload":{"approval_request_id":"approval-1","action_ids":["act-1"],"truth_version":4}}
{"sequence":102,"event_type":"input.received","payload":{"input_type":"task_request"}}
{"sequence":103,"event_type":"input.queued","payload":{"queue_sequence":1}}
{"sequence":104,"event_type":"approval.resolved","payload":{"approval_request_id":"approval-1","status":"approved","action_ids":["act-1"],"truth_version":4}}
```

The input at sequences 102-103 is not an approval even if its raw text said
`approve`. Only the typed command produces sequence 104.

## Replay And Follow

Consumers persist the last delivered `sequence` and reconnect with:

```text
events --flow-id FLOW_ID --after-sequence LAST --follow
```

`FlowEventBus.subscribe()` holds the replay/live boundary lock while it:

1. registers the subscriber;
2. loads committed events after the requested sequence;
3. delivers replay in ascending sequence;
4. accepts subsequent post-commit publications.

The subscription rejects events whose sequence is not greater than its last
delivered sequence, so a replay/live race cannot duplicate delivery. Store
readers and subscribers filter by Flow but retain the global sequence.

## Backpressure And Overflow

Each in-process subscription has a bounded queue. When the queue is full, the
subscription closes and exposes `SubscriptionOverflow` with:

```text
flow_id
last_delivered_sequence
overflow_sequence
```

No event is silently dropped while the subscription remains open. The client
must reconnect using `last_delivered_sequence`; SQLite replay supplies the
missing interval. Closing a subscription or the bus is idempotent.

## Transaction And Broadcast Rule

Domain mutations and lifecycle events share one unit of work. On rollback,
`committed_events` is empty and nothing is broadcast. `PersistentEventSink`
rejects publication before the transaction exits and publishes only the
committed tuple afterward. Runtime progress events emitted outside a larger
domain mutation are each committed before broadcast through the same sink.

## Redaction And Versioning

Sensitive keys include password, secret, token, credential, authorization,
private key, and cookie variants. Text, collection size, and nesting depth are
bounded. Operational status output separately omits raw input and Task
request/result snapshots.

Consumers must reject unsupported `schema_version` values rather than guessing
payload meaning. Additive optional payload fields do not change version 1;
removing/renaming a required field or changing its meaning requires a new
schema version.
