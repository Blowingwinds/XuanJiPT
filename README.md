# 玄机 XuanJiPT

`玄机 XuanJiPT` is a paper-oriented PTT-DAG penetration testing task planning prototype.

The project explores a constrained planning pipeline:

```text
User goal / environment profile
  -> fixed route template
  -> tactic-grouped Technique selection
  -> Technique to Operator Template mapping
  -> Operator-instantiated Action
  -> PTT-DAG generation
  -> Validator checks
  -> Scheduler / Adapter / Blackboard / Reporter execution loop
```

## Core Design

- LLMs do not freely generate complete attack chains.
- LLMs do not generate tool commands, payloads, exploit steps, or credential guessing steps.
- Routes, Tactics, Techniques, Operators, and tools are constrained by local templates and policies.
- Actions must come from `knowledge_base/operators/operator_templates.yaml`.
- PTT-DAG output must pass programmatic validation before downstream use.
- High-risk Actions must enter `waiting_approval`.

## Package Layout

Active implementations are grouped by domain below `agent_core`: `flow`,
`governance`, `blackboard`, `execution`, `evidence`, `reporting`, and
`orchestration`. Existing flat imports remain compatibility facades, while new
code must use the domain paths. Tool adapters and backends remain isolated in
`tool_library`.

See [package architecture](docs/开发文档/package_architecture.md) for ownership,
dependency direction, compatibility rules, and placement guidance.

## Durable Flow Runtime

Natural-language Flow is the primary application entry. Raw input is committed
before intent analysis, each Task has its own durable LangGraph thread, and
verified scoped memory is imported into later Tasks in the same Flow.

```text
python -m agent_core.flow_cli create --input "Assess https://example.test with non-destructive checks" --db outputs/flow.sqlite
python -m agent_core.flow_cli input --flow-id FLOW_ID --input "Also review the login endpoint" --db outputs/flow.sqlite
python -m agent_core.flow_cli status --flow-id FLOW_ID --db outputs/flow.sqlite
python -m agent_core.flow_cli events --flow-id FLOW_ID --after-sequence 0 --follow --db outputs/flow.sqlite
python -m agent_core.flow_cli approve --flow-id FLOW_ID --approval-id APPROVAL_ID --decisions approvals.json --db outputs/flow.sqlite
python -m agent_core.flow_cli recover --db outputs/flow.sqlite
```

Flow state and ordered events use `outputs/flow.sqlite`; durable checkpoints use
`outputs/flow.checkpoints.sqlite`. Natural-language input never acts as an
approval or scope expansion. Approval decisions and scope amendments are typed
commands bound to a pending record and truth version/proposed roots.

See [Flow runtime architecture](docs/开发文档/flow_runtime_architecture.md) and
[Flow event contract](docs/开发文档/flow_event_contract.md). The legacy
`python -m agent_core.stage6_cli` JSON entry remains available for compatibility.

## Current Status

Implemented:

- Post-migration package layout: `agent_core`, `dag_builder`, `reviewers`,
  `tool_library`, `knowledge_base`, and compatibility `ptt_orchestrator`
  imports.
- Config, data, prompt, and schema documentation scaffolding under the
  reorganized `knowledge_base` layout.
- Route selection helpers.
- Operator registry and template consistency checks.
- Rule-first PTT-DAG planner.
- PTT-DAG validator.
- Action scheduler readiness selection.
- Safe MockAdapter / Blackboard execution tick.
- Mock assessment orchestration entry point.
- Safe PDF report generation.
- Human approval engine for `waiting_approval` Actions.
- Semantic-first mock execution for registered safe MVP capabilities, with
  legacy mock fallback for unsupported Actions.

Current test status:

```text
python -m pytest -q
290 passed
```

This is the current package-reorganization and PentAGI Tasks 1-12 regression
suite. The implementation boundary and remaining Tasks 13-18 are tracked in
`docs/superpowers/plans/2026-07-31-pentagi-full-tool-migration-roadmap.md`.

## Local MVP Runner

The current deterministic local MVP entry point runs without Agent API or
Neo4j. It supports two local modes.

Network assessment mock mode:

```text
python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json
```

Local artifact static triage mode:

```text
python -m agent_core.mvp_runner --input inputs/examples/input_binary_static_triage.json --output outputs/mvp/binary-static-triage-result.json
```

The network assessment mode executes:

```text
local Stage 1 ptt_plan
  -> Stage 2 validation
  -> runtime loop
  -> ExecutionGate
  -> ReconAgent mock probes
  -> controlled mock exploit-validation Action when enabled in input constraints
  -> BlackboardDelta
  -> in-memory graph commit
  -> JSON result
```

`inputs/examples/input_basic_assessment.json` currently enables controlled mock
exploit validation:

```json
{
  "enable_exploit_validation": true,
  "exploit_validation_mode": "mock",
  "allow_high_risk": true
}
```

This opens the exploit-validation chain in the PTT-DAG and runtime result, but
it does not generate payloads or send real exploit traffic.

The local artifact mode executes:

```text
local Stage 1 ptt_plan
  -> Stage 2 validation
  -> runtime loop
  -> ExecutionGate
  -> OperatorRuntime
  -> repository-defined Atomic Action workflow
  -> LocalSafeAtomicActionRunner / mock fallback
  -> BlackboardDelta
  -> in-memory graph commit
  -> JSON result
```

The JSON output includes validation status, final Action statuses, gate
decisions, BlackboardDelta records, graph commit summary, blocked Action IDs,
and a stable Stage 2 terminal reason:

- `all_actions_terminal`
- `terminal_with_skips`
- `terminal_with_failures`
- `blocked_no_ready_actions`
- `max_ticks_reached`

## Stage 3 Lease Arbitration and HITL

Stage 3 adds a standalone execution boundary without changing the sealed Stage
2 runtime contract:

```text
ready Action
  -> MinimalExecutionGate
  -> ArbiterAgent
  -> approval_locked lease and explicit HITL when required
  -> current-truth execution lease
  -> LeasedExecutionAgent
  -> BlackboardDelta
  -> lease release
```

Run the approval-complete smoke path:

```text
python -m agent_core.stage3_mvp_runner --input inputs/examples/input_basic_assessment.json --approvals inputs/examples/stage3_mock_approvals.json --output outputs/mvp/stage3-result.json --max-ticks 20
```

Run the valid no-approval pause path:

```text
python -m agent_core.stage3_mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/stage3-waiting-approval.json --max-ticks 20
```

The first path completes all nine Actions using six explicit approval records.
The second completes safe reconnaissance and returns
`waiting_for_approval`; this is a controlled paused result, not a CLI failure.
Standalone Stage 3 uses deterministic in-memory leases and defaults to the
existing safe local/mock execution path. The durable Flow application injects
`SQLiteLeaseManager`, namespaced by Flow, so Action conflicts and approval locks
survive worker-process and checkpoint restarts.

## Stage 4 Execution Backend Foundation

The first Stage 4 slice adds a policy-controlled real execution path without
changing the sealed Stage 2 runtime:

```text
LeasedExecutionAgent
  -> OperatorRuntime
  -> fixed Atomic Action workflow
  -> AtomicActionAdapter
  -> LocalProcessBackend or MockExecutionBackend
  -> normalized AtomicActionResult
  -> verified BlackboardDelta
```

The binary-triage real command adapters support `file`, `checksec`, `readelf`,
`strings`, and `objdump`. Commands are constructed only by adapters as an
executable plus argv; the local backend performs an allowlisted health/version
check before execution and uses a filtered environment, timeout, and bounded
captured output. Raw stdout and stderr are not written to TargetBlackboard.

`op_binary_static_triage` requires `file_type`, `binary_protections`, and
`interesting_strings`. Missing required outputs fail the Operator even when a
process exits successfully. Architecture and imported-symbol outputs remain
optional because their `readelf` and `objdump` workflow steps are optional.

Real adapters are disabled by default. To enable installed local tools for the
Stage 3 runtime, update `knowledge_base/policies/execution_policy.yaml`:

```yaml
real_execution:
  real_adapters_enabled: true
  enabled_real_tools:
    - file
    - checksec
    - readelf
    - strings
    - objdump
```

Enabled tools must also appear in `local_process.allowed_executables`. A missing
or failing real tool produces an explicit blocked/failed result; real execution
never silently falls back to a mock success. On the current Windows development
host, all five external commands are absent; fixture-backed tests exercise the
external-command Adapter parsers, while local health checks return `unavailable`
without executing or falling back.

For a real local Windows execution path without those GNU commands, install the
portable analysis dependency:

```text
python -m pip install -r requirements-local-tools.txt
```

Then run the Stage 4 portable binary-triage CLI. It defaults to analyzing the
current `python.exe`, or accepts an explicit scoped PE file with `--artifact`:

```text
python -m agent_core.stage4_local_binary_runner --output outputs/mvp/stage4-local-binary-result.json
```

This path invokes the repository-owned analysis module as five fixed Python
subprocess commands through `LocalProcessBackend`. It uses `pefile` for PE
headers, protections, imports, and sections; strings are extracted locally with
bounded stdlib parsing. The current Python executable is the only allowlisted
process, raw process output is not written to TargetBlackboard, and execution
still passes through `ArbiterAgent`, a Stage 3 shared-read lease, and
`LeasedExecutionAgent`. There is no Mock, Fixture, remote, MCP, or Docker
fallback in this path.

### Flow-Scoped Docker Backend Phase 1

The first Docker execution slice preserves the same governed execution path:

```text
ArbiterAgent -> Action lease/HITL -> LeasedExecutionAgent
  -> OperatorRuntime -> AtomicActionAdapter
  -> one reusable Docker sandbox per Flow
  -> parsed AtomicActionResult -> BlackboardDelta -> TargetBlackboard
```

`file`, `strings`, and `nmap` have controlled adapters. They construct fixed
argv values; no adapter accepts an LLM-authored command string. `nmap` emits XML
and only parsed port/service facts reach TargetBlackboard. Docker stdout and
stderr remain backend data and are not copied into Blackboard facts or traces.

The Docker SDK is imported lazily. The default policy remains disabled and does
not contact a Docker daemon. To prepare an environment, install the runtime
dependencies and then explicitly enable the container backend:

```text
python -m pip install -r requirements-runtime.txt
```

```yaml
container:
  enabled: true
  image: your-registry/xuanji-tools@sha256:<approved-digest>
  enabled_tools:
    - file
    - strings
    - nmap
```

The runtime creates one labeled container and named work volume per Flow, uses
structured `docker exec` calls without TTY, drops capabilities before adding the
selected profile allowance, applies CPU/memory/PID limits, and rejects host
network mode. It never mounts the Docker socket or repository root. The bundled
tag in the disabled default policy is for compatibility discovery only; pin an
approved image digest before enabling real execution.

Raw terminal, detached commands, browser/search services, exploitation tools,
and state-changing adapters are not enabled in this phase.

## Stage 5 Evidence and Reporting

Stage 5 consumes the completed Stage 3/4 result and produces a deterministic,
redacted report without changing Action execution:

```text
BlackboardDelta + PTT-DAG history + approval/lease events
  -> EvidenceAgent / EvidenceStore
  -> controlled Blackboard Summary
  -> ReportAgent
  -> JSON / Markdown / PDF
```

Run the Stage 5 report path for the Stage 3 local runtime:

```text
python -m agent_core.stage5_mvp_runner \
  --input inputs/examples/input_basic_assessment.json \
  --output outputs/reports/stage5-report.json \
  --format json
```

Run it for the Stage 4 portable binary runtime:

```text
python -m agent_core.stage5_mvp_runner \
  --mode stage4 \
  --output outputs/reports/stage5-binary-report.md \
  --format markdown
```

The Stage 5 report includes the selected route, validation result, Action
statuses, findings, evidence references, pruning events, approval events,
execution status, and Blackboard `truth_version`. Raw stdout/stderr, commands,
payloads, credentials, and sensitive request headers are excluded. The report
path is a terminal aggregation boundary; it does not bypass Stage 3 leases or
HITL decisions.

## Stage 6 Unified LangGraph Runtime

Stage 6 composes the sealed planning, execution, evidence, and reporting
boundaries into a real checkpointed LangGraph `StateGraph`:

```text
Intent -> Planner -> Reviewer -> Stage 3 execution cycle
  -> approval interrupt/resume when required
  -> EvidenceAgent -> ReportAgent -> END
```

Install the pinned runtime dependency when preparing a new environment:

```text
python -m pip install -r requirements-runtime.txt
```

Run a safe terminal path:

```text
python -m agent_core.stage6_cli \
  --input inputs/examples/input_binary_static_triage.json \
  --thread-id stage6-binary \
  --output outputs/mvp/stage6-binary.json
```

Run the approval-complete path in one invocation:

```text
python -m agent_core.stage6_cli \
  --input inputs/examples/input_basic_assessment.json \
  --approvals inputs/examples/stage3_mock_approvals.json \
  --thread-id stage6-approved \
  --output outputs/mvp/stage6-approved.json
```

Without `--approvals`, the graph returns a controlled
`waiting_for_approval` result. Programmatic callers can retain the same
`Stage6Runtime` instance and call `resume(approvals, thread_id=...)`; the
in-memory checkpointer resumes at the approval node and preserves the current
TargetBlackboard truth version. Durable cross-process checkpoints remain a
later deployment concern.

Generate a legacy phase-one PDF report:

```text
python -m ptt_orchestrator.app --input inputs/examples/input_basic_assessment.json --output outputs/reports/report.pdf
```

## Semantic Tool Capability MVP

The `tool_library` package adds a safe middle layer between
abstract LLM/orchestrator actions and concrete tools. The LLM provides an
`AbstractAction` such as `service_fingerprint`; the registry, selector, policy,
adapter, engine, and blackboard decide whether and how a registered capability
may run. The MVP ships only deterministic mock adapters.

The main mock assessment flow now uses this semantic engine first for registered
MVP capabilities such as `service_fingerprint`, `port_scan`, and
`web_fingerprint`. Actions not covered by the MVP capability library continue
through the legacy safe `MockAdapter`, so existing planning/reporting flows keep
working while real tool adapters are added incrementally. Approval handling is
left as the existing phase-one behavior.

Run the demo:

```text
python examples/tool_semantics_demo.py
```

The sample capability metadata lives in:

```text
knowledge_base/tool_capabilities/semantic_tools.yaml
```

Current safe mock capability types:

- `port_scan`
- `service_fingerprint`
- `web_fingerprint`
- `cve_lookup`

Still out of scope:

- Broader real tool adapters beyond the current binary-triage slice.
- Durable cross-process LangGraph checkpoints.
- Approval UI and distributed approval storage.
- Full restored historical behavioral test coverage.

To add a new tool capability:

1. Add a YAML entry with `tool_id`, `action_type`, `target_types`,
   `input_schema`, `output_schema`, `preconditions`, `side_effects`,
   `risk_level`, `attck_mapping`, and `adapter_class`.
2. Implement a `ToolAdapter` subclass with `validate`, `build_command`,
   `execute`, `parse`, and `extract_delta`.
3. Register the adapter class in `ToolRegistry` through an explicit adapter
   mapping, or extend the built-in mock adapter map.
4. Keep any real command construction inside the adapter. LLM-supplied
   `parameters.command` is ignored by the mock adapters and must not be
   executed by real adapters.
