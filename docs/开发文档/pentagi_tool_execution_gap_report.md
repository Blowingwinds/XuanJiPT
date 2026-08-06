# Tool Execution Layer Gap Report: XuanJiPT vs PentAGI

## Purpose

This report compares the tool/action execution layer of XuanJiPT against
PentAGI (`C:\projects\pentagi`), a production Go-based autonomous pentest
platform, to identify architectural gaps and design differences. Both
codebases were read directly (not inferred) via read-only static analysis;
no code was modified as part of this investigation.

Scope: LLM-to-tool dispatch, sandboxing/isolation, approval/safety gating,
concurrency model, retry/failure handling, and result persistence/audit.

## Headline Finding

PentAGI has a complete, production-running tool execution chain: LLM
function call -> executor dispatch -> Docker-sandboxed command -> DB
persistence -> GraphQL live stream to the frontend. XuanJiPT has a more
elaborate *governance* model (risk tiers, approval state machine, lease
arbitration, DAG patch validation) but its actual execution backend is
largely unimplemented: `tool_library`'s adapter/backend modules do not
exist in the tree, real-tool execution is double-gated off by default,
and the only code path that executes anything today is a local,
read-only, no-subprocess file inspector (magic-byte sniff + ASCII string
scan). Everything else that "runs" is a deterministic mock.

---

## 1. Architecture Positioning

| | PentAGI | XuanJiPT |
|---|---|---|
| Stack | Go backend + React frontend | Python, staged (Stage 1-6) orchestration |
| Execution model | LLM function-calling -> `customExecutor.Execute` -> `Tool.Handle()` | Operator (workflow) -> Atomic Action -> Adapter/Backend (designed, not implemented) |
| Status | Live, used in real assessments | `tool_library` adapter/backend layer missing; `ptt_orchestrator/` is a forwarding shim over nonexistent modules |

## 2. Tool/Operator Schema Definition

- **PentAGI**: Tool parameter schemas are derived automatically from Go
  structs via `jsonschema.Reflector` (`backend/pkg/tools/registry.go`).
  One struct definition serves both Go-side argument parsing and the
  LLM-facing function-calling schema — single source of truth.
- **XuanJiPT**: `AtomicActionDefinition` / `OperatorWorkflowDefinition`
  are loaded from YAML (`knowledge_base/operators/atomic_actions.yaml`,
  `operator_workflows.yaml`). The LLM planner is deliberately shown only
  `planner_operator_templates()` (`operator_id`, `required_inputs`,
  `produces`) — raw atomic-action/tool detail is hidden from the
  planner by design. This is a more conservative exposure model than
  PentAGI's, where the LLM directly emits shell commands.

## 3. Real Execution / Sandboxing

| | PentAGI | XuanJiPT |
|---|---|---|
| Isolation | One long-lived Docker container per flow (`tail -f /dev/null`), commands run via `ContainerExecCreate/Attach` (`docker exec` semantics) | None found — no Docker SDK, VM, or subprocess call anywhere in `agent_core` (`grep` for `subprocess\|docker\|Popen\|requests\.\|socket\.` returns zero matches) |
| Command origin | LLM emits raw shell command strings, executed via `sh -c "<command>"`, no content filtering | No real command execution exists; `real_execution.real_adapters_enabled` defaults to `false` in `execution_policy.yaml` |
| Resource limits | No CPU/memory limits, no seccomp/AppArmor, no read-only rootfs; only `NET_RAW` (+ optional `NET_ADMIN`) capability added | N/A (no execution backend) |
| What actually runs today | Full stack: terminal, file I/O, browser, search engines, memory/vector store | Only `LocalSafeAtomicActionRunner`: in-process magic-byte file-type detection and manual ASCII string extraction — no shell-out, no network |
| Everything else | — | Hardcoded mock (`MockAtomicActionRunner`, `MockReconProbeRunner`, `mock_exploit_validation.py`) |

Even the *intended* real-execution allowlist in XuanJiPT
(`execution_policy.yaml: local_process.allowed_executables`) is narrow:
`file, checksec, readelf, strings, objdump` — five read-only binary
analysis tools, no scanning or exploitation tools. And even if the flag
were flipped on, `_require_tool_library()`
(`agent_core/stage4_runtime.py`) immediately raises `RuntimeError`
because the adapter/backend modules it depends on were never written.

## 4. Approval / Safety Gating

- **PentAGI**: No human-in-the-loop approval, command allowlist, or
  denylist exists anywhere in the codebase. Safety is scoped entirely to
  Docker container isolation. The only "interactive" control is the
  `ask` barrier tool, which is a workflow/UX mechanism (the agent
  chooses to pause and ask), not a review of the command about to run.
- **XuanJiPT**: Multiple explicit safety layers exist even though the
  execution backend behind them is incomplete:
  - `MinimalExecutionGate` — hard allowlist of safe recon semantic
    types and a fixed set of low-risk local static-analysis operators;
    anything flagged `requires_human_approval` is unconditionally
    rejected here.
  - `stage3_policy.approval_reasons()` computes approval requirements
    from risk level, side effects (state change / credential exposure /
    service disruption), and target sensitivity; feeds into
    `ArbiterAgent`, which converts a blocked action into a
    `waiting_approval` state plus an `approval_queue` entry — the real
    HITL gate for lease-mediated execution.
  - `skills/exploitation_alignment.json` enforces at the schema level
    that every "exploitation"-category operator must have
    `requires_human_approval=True` and risk `high`/`critical`.
  - `mock_exploit_validation.py` requires two independent flags
    (`enable_exploit_validation` + `exploit_validation_mode=="mock"` +
    `allow_high_risk`, at both plan and action level) and even then only
    produces a `modeled_not_executed` verdict — there is no code path
    that sends a payload, regardless of flags.

This is the sharpest philosophical divergence between the two projects:
PentAGI trusts container isolation plus LLM autonomy and does not review
command content; XuanJiPT has made approval/risk-tiering a first-class
state machine, but the execution capability that approval is meant to
gate is not yet wired to anything real.

## 5. Concurrency / Queue Model

- **PentAGI**: One long-lived goroutine per flow; tool calls within a
  chain execute strictly sequentially. `pkg/queue` is a generic worker
  pool but is only used for parallelizing Docker container path-stat
  lookups — it is not the primary execution scheduler.
- **XuanJiPT**: Two distinct lease concepts:
  - Task-level: `flow_worker.py`'s optimistic per-task lease
    (`lease_owner`/`lease_expires_at`) prevents duplicate processing of
    the same flow by multiple worker processes.
  - Resource-level: `lease_manager.py`'s `InMemoryLeaseManager` prevents
    two concurrent Actions from racing on the same target/service,
    computing conflicts by scope (`global`/`target`) and lease type.
  Both are finer-grained than PentAGI's model but are in-memory only —
  no persistence, no cross-process distribution.

## 6. Retry / Failure Handling

- **PentAGI**: Layered retries — tool-argument-fix retry (3x),
  repeating-call detection with chain abort, chain-length ceilings
  (100/20 iterations), and Docker image-pull fallback to a default
  image. Shell command failures (non-zero exit, timeout) are converted
  to descriptive text and returned to the LLM rather than triggering the
  retry mechanism — the LLM decides whether to retry the command itself.
- **XuanJiPT**: `execution_policy.yaml` declares
  `retries.max_attempts` / `retry_on_statuses` / `retry_backoff_seconds`,
  but no code in `action_executor.py`, `execution_loop.py`, or
  `operator_runtime.py` reads or applies this policy — it is currently
  declared but unused configuration. DAG patch validation
  (`dag_patch_validator.py`) does have rigorous state-machine
  pre-validation to reject illegal status transitions before they are
  applied.

## 7. Result Persistence & Audit Trail

- **PentAGI**: Two dedicated tables, `toolcalls` and `termlogs`, written
  on execution start/finish and immediately published via GraphQL
  subscriptions (`ToolCallLogAdded/Updated`, `TerminalLogAdded`) to the
  frontend over WebSocket. Full raw output is captured and streamable —
  designed for full-fidelity replay/audit.
  Model: **full-fidelity capture, replayable.**
- **XuanJiPT**: `EvidenceRecord` is explicitly reference-only and its
  docstring states it "never stores raw process output." The final
  report builder (`report_agent.py`) actively redacts
  `stdout/stderr/raw_output/command/payload` fields wherever they
  appear (`FORBIDDEN_OUTPUT_KEYS`, recursive `_redact_report()`).
  Evidence storage today is an in-memory dict, not persisted.
  Model: **structured evidence reference + active redaction, not
  raw-output capture.**

This is a second, independent design divergence, not just an
implementation gap: even once XuanJiPT's execution backend is built,
its audit model intentionally does not aim for PentAGI's full raw-output
replay — it is built around evidence references and redaction by
default.

## 8. Summary Table

| Dimension | PentAGI | XuanJiPT |
|---|---|---|
| Real tool execution | Yes, full stack, in production | No — only local file-inspection primitives are real; rest is mock |
| Sandboxing | Per-flow Docker container | None (no execution backend exists yet) |
| Command approval gate | None (container isolation only) | Multi-layer risk-tier + HITL approval state machine (governance built, backend missing) |
| Concurrency | 1 goroutine/flow, sequential tool calls | Task-level lease + resource-level lease arbitration (in-memory only) |
| Retry logic | Implemented and active (arg-fix, chain ceilings, image fallback) | Declared in policy YAML but unused in code |
| Result audit | Full raw output persisted + streamed live via GraphQL | Structured evidence refs; raw output intentionally redacted from reports |

## Conclusion

These are not two systems at the same maturity stage on the same axis.
PentAGI is a "ship it, rely on container isolation, trust the LLM"
system that already works end to end. XuanJiPT is building a
"governance-first" framework — risk tiering, approval workflows,
evidence redaction — but as of this investigation its execution layer
itself is not yet real: the only genuinely executable actions are two
read-only local file-analysis primitives, and the adapter/backend
modules needed for anything else (`tool_library.atomic_adapter`,
`tool_library.backends.*`, `tool_library.legacy_adapters.*`) do not
exist in the repository.

If XuanJiPT's goal is a more auditable, approval-gated pentest
framework, its governance design (execution gate, lease arbitration,
DAG patch validation, exploitation-alignment schema enforcement) is
worth preserving and is more rigorous than anything in PentAGI. But to
reach functional parity on the "tool execution layer" itself, the
missing `tool_library` adapter/backend implementation is the primary
blocker — everything downstream of it (real Docker/subprocess
execution, retry policy enforcement, real approval-gated tool runs) is
currently either absent or unreachable code.

## Investigation Method

Both reports were produced by read-only static analysis (file reads,
grep/import checks, git history inspection) of the two repositories as
of 2026-07-31. No code was modified. PentAGI claims were verified
against `backend/pkg/tools/`, `backend/pkg/docker/`,
`backend/pkg/providers/performer.go`, `backend/pkg/queue/`,
`backend/pkg/graph/`, and the initial DB migration. XuanJiPT claims were
verified against `agent_core/*.py`, `tool_library/*`,
`ptt_orchestrator/*`, `skills/*`, and `knowledge_base/policies/
execution_policy.yaml`, including direct `python -c "import ..."`
attempts to confirm which modules do and do not exist on disk.
