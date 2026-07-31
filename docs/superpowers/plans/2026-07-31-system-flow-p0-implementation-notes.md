# System Flow P0 Implementation Notes

## Task 0 Baseline

Captured on 2026-07-31 from the current dirty working tree.

- Branch before implementation: `main`.
- Implementation branch: `codex/flow-p0-realtime-overhaul`.
- Existing modified, deleted, and untracked files were preserved.
- Python: `3.11.9`.
- pytest: `8.4.2`.
- langgraph: `1.2.5`.
- langgraph-checkpoint: `4.1.1`.
- langgraph-checkpoint-sqlite: not installed.
- `python -m pytest --collect-only -q`: exit 1, no tests collected.
- `python -m pytest -q`: exit 1, no tests ran.
- The tracked historical test files are deleted in the current working tree.
  Their compiled `__pycache__` artifacts remain, but source tests were not
  reconstructed or restored.
- The current source tree referenced a missing, untracked `tool_library`
  package. Task 0 restored only the `execution_models` contract required by
  the Stage 6 import path; other historical tool backends were not recreated.
  `stage4_runtime` now treats those real adapters as optional and fails only
  when a caller explicitly enables that unavailable execution path.
- The legacy `ExecutionAgent` export is loaded lazily so its unavailable
  legacy adapter dependency does not prevent the sealed Stage 3-6 agents from
  importing.
- Protected-kernel hashes are recorded in
  `2026-07-31-system-flow-p0-protected-kernel-sha256.txt`.

Task 0 adds only current-behavior characterization tests. Production behavior
must remain unchanged until the baseline tests pass.

Task 0 verification after characterization coverage:

- `python -m pytest --collect-only -q`: 7 tests collected.
- `python -m pytest -q tests\\test_flow_baseline_characterization.py`:
  7 passed in 1.49s.
- `python -m pytest -q`: 7 passed in 1.45s.
- Protected-kernel comparison: all 43 recorded files match.

## Task 1 Flow Domain Models

- Added frozen, slotted Flow/Input/Task/Question/Approval/Memory/Event values.
- Added explicit Flow and Task transition tables and monotonic UTC validation.
- Added recursive public redaction and Flow-to-Stage-6 compatibility state.
- RED: `python -m pytest -q tests\\test_flow_models.py` failed because
  `agent_core.flow_models` did not exist.
- GREEN: `python -m pytest -q tests\\test_flow_models.py` -> 12 passed.
- Regression: `python -m pytest -q` -> 19 passed in 1.46s.

## Task 2 SQLite Store

- Added schema version 1, WAL/foreign-key/busy-timeout setup, repositories,
  explicit Unit of Work, stable UTF-8 JSON, event sequencing, idempotent input
  insertion, and Task/input claims.
- RED: `python -m pytest -q tests\\test_flow_store.py` failed because
  `agent_core.flow_store` did not exist.
- GREEN: `python -m pytest -q tests\\test_flow_store.py` -> 7 passed.
- A second RED/GREEN cycle fixed nested transaction ownership after repeated
  rejected nested entries.
- Focused regression: 19 passed in 0.44s.
- Complete regression: 26 passed in 1.87s.

## Task 3 Persistent and Realtime Events

- Added post-commit `PersistentEventSink`, replay/live `FlowEventBus`, bounded
  subscriptions, sequence de-duplication, explicit overflow diagnostics, and
  recursive payload sanitization.
- Added a committed-event read path using a separate SQLite reader connection
  to avoid reversing Store and event-bus lock order.
- RED: `python -m pytest -q tests\\test_flow_events.py` failed because
  `agent_core.flow_events` did not exist.
- Focused verification: 13 passed in 0.92s.
- Complete regression: 32 passed in 2.45s.

## Task 4 Natural-Language Intent and Scope

- Extended the intent result compatibly with language, title, and scope
  quality; added injectable analysis, target normalization, explicit scope
  questions, expansion confirmation, inheritance, and derivation policy.
- RED: `python -m pytest -q tests\\test_flow_input.py` failed because
  `agent_core.flow_input` did not exist.
- Focused verification: 16 passed in 1.42s.
- Complete regression: 41 passed in 2.37s.

## Task 5 Synthetic Asset and Target Fallback Removal

- Replaced the default target with `MissingScopeError`.
- Removed Chat-created `known_assets`; legacy values are retained only in an
  unverified, non-planning compatibility quarantine.
- RED: safety tests failed because the typed scope error did not exist.
- Focused safety/characterization verification: 11 passed in 1.70s.
- Complete regression: 45 passed in 2.67s.
- Explicit-scope MVP smoke: validation passed and all 9 Actions succeeded.
- Protected-kernel comparison: all 43 files still match.

## Task 9 Read-Only Orchestration Event Projection

- Added immutable before/after projection for Action, approval, lease retry,
  and bounded Tool events with stable Task/action/status/truth/run keys.
- Stage 6 deep-copies both controlled boundary snapshots; projected events are
  external side effects and cannot alter the returned Stage 3 state.
- RED: missing `agent_core.flow_observers`.
- Focused verification: 24 passed in 4.66s.
- Complete regression: 68 passed in 5.49s.
- Protected-kernel comparison: all 43 files still match.

## Task 7 Durable LangGraph Checkpointer

- Installed and pinned `langgraph-checkpoint-sqlite==3.1.1`; the verified API
  is `langgraph.checkpoint.sqlite.SqliteSaver(conn)` with
  `setup/get_tuple/list` on `langgraph-checkpoint==4.1.1`.
- Added managed connection lifecycle, typed missing/corrupt/closed errors,
  serialized bounded inspection, health checks, and idempotent close.
- Package RED: missing `langgraph.checkpoint.sqlite`.
- Wrapper RED: missing `agent_core.flow_checkpoint`.
- Focused verification: 13 passed in 1.61s.
- Complete regression: 57 passed in 2.90s.

## Task 8 Flow-Aware Stage 6 Runtime

- Added `invoke_task`, `resume_task`, and bounded `inspect`; Flow/Task/Input/
  thread context now survives every graph node.
- Stage 6 consumes normalized intent, passes explicit scope/constraints/memory
  to the planner, emits node boundary events, creates a memory snapshot before
  reporting, and retains the legacy explicit-scope adapter.
- Reviewer and controlled Stage 3 runner are injected around unchanged input
  contracts; all production calls still default to the sealed functions.
- RED: six integration failures for missing Flow APIs/instrumentation/memory.
- Focused verification: 25 passed in 4.18s.
- Complete regression: 63 passed in 5.40s.
- Stage 6 CLI help and `compileall agent_core` succeeded.
- Protected-kernel comparison: all 43 files still match.

## Task 6 Scoped Cross-Task Memory

- Added evidence-provenance validation, scope filtering, immutable versioned
  snapshots, additive merging, non-destructive conflict records, idempotent
  per-Task persistence, and bounded/redacted imports.
- `memory.updated` and exclusion diagnostics commit in the same UoW as the
  snapshot.
- RED: `python -m pytest -q tests\\test_flow_memory.py` failed because
  `agent_core.flow_memory` did not exist.
- Focused regression: 26 passed in 2.44s.
- Complete regression: 51 passed in 2.65s.
- Protected-kernel comparison: all 43 files still match.

## Task 10 FlowService and Typed Approval

- Added per-Flow serialized create/submit/question-answer/typed-scope-amendment/
  typed-approval/stop/status use cases with post-commit Task handoff.
- Raw natural-language input commits before Analyzer execution; running and
  approval-waiting Flows queue later input FIFO without invoking the Analyzer.
- Added repository update/query helpers for durable state changes, pending
  questions/approvals, active Tasks, queue sequencing, and latest events.
- Scope expansion is fail-closed: natural-language input creates a pending
  question, while an exact typed amendment resumes the persisted origin request
  without a second Analyzer call.
- RED: missing `agent_core.flow_service`; the typed amendment cycle separately
  failed because `FlowService.amend_scope` did not exist.
- Focused verification: 31 passed in 1.67s.
- Complete regression: 77 passed in 8.97s.
- Protected-kernel comparison: all 43 files still match.

## Task 11 Durable Worker, Queue Drain, and Cancellation

- Added synchronous `FlowWorker` Task handoff with SQLite lease CAS, run
  attempts, post-commit runner invocation, bounded heartbeat events, and
  approval-pause persistence.
- Terminal Tasks release their lease and atomically claim the oldest queued
  input; `FlowService` consumes only the exact `processing` input and creates
  one new Task/thread.
- A live crashed lease prevents immediate duplicate execution; cooperative stop
  commits stopped state without exporting partial runtime facts into memory.
- Added a real Stage 6 approval-payload regression: Flow identity is restored
  from the durable Task because the checkpoint payload intentionally omits it.
- RED: missing `agent_core.flow_worker`; the Stage 6 approval regression then
  failed on an empty Flow id before the persisted context was applied.
- Focused verification: 15 passed in 1.06s.
- Complete regression: 83 passed in 6.55s.
- Protected-kernel comparison: all 43 files still match.

## Task 12 Restart Recovery

- Added deterministic recovery scans for waiting approvals, expired running
  Tasks, newly queued Tasks, orphan processing input, and checkpoint failure.
- Running work is resumed only after the exact Task thread has a readable
  checkpoint; missing/corrupt checkpoints fail closed with stable error codes
  and `flow.recovered` diagnostics.
- Orphan processing input keeps its FIFO sequence when returned to `queued`;
  every correction rechecks current state inside its own transaction, making a
  second recovery scan a no-op.
- RED: missing `agent_core.flow_recovery`.
- Focused verification: 17 passed in 1.24s.
- Complete regression: 88 passed in 6.93s.
- Protected-kernel comparison: all 43 files still match.

## Task 13 Chat and CLI Integration

- Added one application factory wiring Flow Store/event bus, durable LangGraph
  checkpointer, Stage 6 runtime, worker, service, and recovery lifecycle.
- Added create/input/status/events/approve/stop/recover commands with JSON
  output, stable error exit codes, typed approval files, replay/follow ordering,
  and deterministic resource cleanup.
- Interactive Flow chat now creates once and appends all later turns to the
  same Flow; the legacy JSON Stage 6 CLI remains available and is explicitly
  labeled as a compatibility entry.
- Status projection omits raw input, Task goals, and request/result snapshots;
  the redaction regression caught and removed a secondary leak through the
  Task request snapshot.
- RED: missing `agent_core.flow_cli`; status regression then exposed raw text
  through Task fields.
- Focused verification: 25 passed in 1.77s.
- Complete regression: 93 passed in 7.11s.
- `python -m compileall -q agent_core`, Flow CLI help, and legacy Stage 6 CLI
  help succeeded.
- Protected-kernel comparison: all 43 files still match.

## Task 14 Documentation, Migration, and Final Verification

- Added Flow runtime architecture and event-contract documents covering state,
  storage paths, authorization, memory provenance, typed approval, leases,
  recovery, event payloads, replay/live ordering, overflow, and compatibility.
- Updated README and PROGRESS only after the required verification commands
  passed with fresh output.
- Flow-focused verification: 82 passed in 5.63s.
- Complete available regression: 94 passed in 13.03s.
- `python -m compileall agent_core`, Flow CLI help, and legacy Stage 6 CLI help
  succeeded.
- Offline close/reopen acceptance: 2 Analyzer calls, 2 Tasks, 2 distinct
  threads, 6 typed approval requests per Task, 23 replayed events, 231 total
  events, max sequence 231, and final Flow memory version 2.
- The acceptance scenario exposed a Stage 6 adapter mismatch: successful
  `all_actions_terminal`/`terminal_with_skips` results were not recognized by
  the worker's generic terminal mapping. A focused boundary fix was verified by
  the real SQLite restart scenario.
- Protected-kernel comparison: all 43 files still match.
