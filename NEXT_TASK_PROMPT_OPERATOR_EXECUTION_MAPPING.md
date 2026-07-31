# Next Task Prompt: Operator Execution and Mapping Module

> Status: completed and superseded on 2026-07-30. The Operator/Atomic Action
> metadata, deterministic Binder, graph query registry, GraphContextResolver,
> safe local OperatorRuntime, and Stage 2 execution mapping described here are
> implemented. This file is retained as design history; use
> `docs/superpowers/plans/2026-07-30-stage2-completion.md` and `PROGRESS.md` as
> the current completion record.

## Goal

Build the action execution and mapping module discussed in the previous session.
The system should expose high-quality semantic Operators to the PTT planner,
keep low-level tool calls as Atomic Actions inside execution workflows, and use
a deterministic Binder plus template-based graph queries to fill operator
inputs before execution.

## Current Baseline

Repository root: `C:\XuanJiPT`

Current local smoke command:

```text
python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json
```

Current runtime shape:

```text
local deterministic Stage 1 ptt_plan
  -> Stage 2 validation
  -> run_stage2_runtime_loop
  -> MinimalExecutionGate
  -> ReconAgent / MockReconProbeRunner
  -> BlackboardDelta
  -> in-memory graph commit
  -> JSON result
```

Important existing modules:

- `agent_core/stage2_runtime_loop.py`
- `agent_core/execution_gate.py`
- `agent_core/recon_probe_runner.py`
- `agent_core/operator_instantiation.py`
- `agent_core/environment_graph.py`
- `agent_core/neo4j_environment_graph.py`
- `agent_core/blackboard_delta.py`
- `agent_core/target_blackboard.py`
- `knowledge_base/operators/operator_templates.yaml`
- `knowledge_base/tool_capabilities/semantic_tools.yaml`

## Architecture Decisions To Preserve

### Naming

Use these terms consistently:

- Atomic Action: the smallest executable step, usually one controlled tool call
  or one internal deterministic operation.
- Operator: a high-quality semantic action set composed of one or more Atomic
  Actions. This is the level PTT Action nodes should select.
- Operator Template: the planner-facing description and input/output contract
  for an Operator.
- PTT Action Node: a concrete task instance that references an Operator and
  contains target, inputs, constraints, status, and expected outputs.

### Planner Boundary

The PTT four-level planning tree must stop at semantic Operators.

Do not make the planner choose low-level actions such as:

- `read_file`
- `run_strings`
- `curl_head`
- `readelf_headers`
- raw command flags

The planner should choose Operators such as:

- `op_port_scan`
- `op_web_title`
- `op_web_header_analysis`
- `op_web_tech_stack`
- `op_secret_scan`
- `op_dependency_vuln_scan`
- `op_iac_misconfig_check`
- `op_apk_decompile`
- `op_mobile_static_scan`
- `op_binary_static_triage`
- `op_metadata_extract`
- `op_cloud_inventory_review`

Operator granularity decision:

- Planner-facing choices are concrete `operator_id` values from the Operator
  template/workflow libraries.
- `web_fingerprint` is a `semantic_action_type` / classification label, not a
  planner-selectable virtual Operator.
- Do not introduce `op_web_fingerprint` unless a real aggregate Operator
  template and fixed workflow are added.
- Existing concrete web fingerprint Operators remain planner-facing:
  `op_web_title`, `op_web_header_analysis`, and `op_web_tech_stack`.

Atomic Action decision:

- Atomic Actions are internal OperatorRuntime workflow steps only.
- Atomic Actions are not planner-facing.
- Agents must not select Atomic Actions.
- Agents must not dynamically compose new Operators from Atomic Actions.
- Only repository-defined Operator workflows may reference Atomic Actions.

### Operator I/O Contract

LLM-facing Operator I/O must be standardized and concise. Do not expose all
Atomic Action parameters to the LLM.

Example:

```yaml
operator_id: op_binary_static_triage
required_inputs:
  artifact_path:
    type: path
produces:
  - file_type
  - architecture
  - binary_protections
  - interesting_strings
  - imported_symbols
  - triage_findings
```

Internally, the Operator may run Atomic Actions backed by tools such as:

```text
file
checksec
strings
readelf
objdump
```

The Operator implementation is responsible for mapping different Atomic Action
outputs into normalized BlackboardDelta facts.

### Input Filling

Do not require the planning LLM to fill all concrete execution parameters.

Use this boundary:

```text
LLM selects Operator and maybe a semantic target
  -> OperatorInputBinder fills inputs
  -> GraphContextResolver reads long-term environment facts
  -> Blackboard resolver reads short-term runtime facts
  -> Operator default policy fills safe defaults
  -> Payload Provider supplies controlled payload templates when needed
  -> Policy / ExecutionGate decides whether execution is allowed
```

Binder should be deterministic. It should not freely generate Cypher or shell
commands.

### Graph Query Model

The Agent may choose a graph query template and fill parameters. The Agent must
not write raw Cypher.

Agent request shape:

```json
{
  "template_id": "asset_by_ip",
  "params": {
    "ip": "192.168.1.10"
  },
  "purpose": "resolve target asset for op_web_header_analysis",
  "requested_by_action_id": "act-web-fingerprint"
}
```

System responsibilities:

- verify `template_id` exists;
- validate parameter types;
- automatically apply scope constraints;
- execute only read-only predefined Cypher;
- return structured rows;
- enforce result limits.

Initial graph query templates to implement:

- `asset_by_ip`
- `asset_by_host`
- `services_by_asset`
- `service_by_port`
- `web_services_by_host`
- `findings_by_asset`
- `latest_target_snapshot`

## T3MP3ST Tool Catalog Reference

Reference project: `C:\projects\T3MP3ST`

Actual source file:

```text
C:\projects\T3MP3ST\src\arsenal\catalog.ts
```

The source currently declares 67 tools:

- 31 `safe_command`: candidates for first real adapter batch.
- 31 `receipt_required`: candidates for gated adapters with scope and approval.
- 4 `catalog_only`: model only, do not expose generic execution.
- 1 `import_only`: import evidence only, do not execute directly.

Do not map 67 tools to 67 Operators. Map tools into fewer semantic Operators.

Initial suggested mapping:

```text
op_port_scan:
  nmap, naabu

op_web_title / op_web_header_analysis / op_web_tech_stack:
  curl, httpx, nuclei

op_web_content_discovery:
  ffuf, gobuster, feroxbuster, katana

op_secret_scan:
  gitleaks, trufflehog, apkleaks

op_dependency_vuln_scan:
  trivy, grype, osv-scanner

op_iac_misconfig_check:
  checkov, trivy

op_apk_decompile:
  apktool, jadx

op_mobile_static_scan:
  apkleaks, mobsfscan

op_binary_static_triage:
  file, strings, readelf, objdump, checksec

op_metadata_extract:
  exiftool

op_yara_match:
  yara

op_cloud_inventory_review:
  aws-cli, az-cli, gcloud-cli

op_cloud_misconfig_review:
  prowler, scoutsuite, cloudfox, pmapper
```

Dangerous or credential-oriented tools such as `metasploit`, `hydra`, `pacu`,
`frida`, and `bloodhound` should be modeled as catalog/import capabilities only
until explicit narrow adapters and approval gates exist.

## Implementation Tasks

Use TDD for implementation changes. Keep the local MVP smoke command passing.

### Task 1: Add Operator/Atomic Action Metadata Models

Add data models for:

- Atomic Action definition
- Operator definition
- Operator input schema
- Operator output schema
- Operator internal Atomic Action workflow

Prefer a narrow module under `agent_core` or `tool_library` depending on current
ownership after inspecting existing imports.

Expected behavior:

- load declarative metadata from YAML;
- validate unique IDs;
- validate that Operator workflows reference existing Atomic Actions;
- expose planner-facing Operator templates separately from internal workflows.

### Task 2: Add Graph Query Template Registry

Add a deterministic registry for graph query templates.

Required behavior:

- templates are selected by `template_id`;
- params are validated before query construction;
- raw Cypher from Agent is rejected;
- read-only templates only;
- result limit is enforced;
- scope filter metadata exists even if the first implementation uses an
  in-memory graph store.

### Task 3: Add GraphContextResolver

Add a resolver that accepts a structured `GraphQueryIntent` and returns
structured rows.

It should support the initial templates:

- `asset_by_ip`
- `asset_by_host`
- `services_by_asset`
- `service_by_port`
- `web_services_by_host`
- `findings_by_asset`
- `latest_target_snapshot`

The first version may work against `InMemoryEnvironmentGraphStore` snapshots and
must preserve the same interface for Neo4j-backed reads later.

### Task 4: Refactor Operator Input Binding

Extend or replace the current `agent_core/operator_instantiation.py` boundary so
it becomes an OperatorInputBinder.

Binding source priority:

```text
explicit PTT Action inputs
  -> TargetBlackboard runtime facts
  -> EnvironmentGraph / GraphContextResolver facts
  -> Operator defaults
  -> controlled Payload Provider, only for allowed high-risk slots
```

Required output shapes:

```yaml
status: ready
bound_inputs: {}
resolution_trace: []
```

or:

```yaml
status: missing_inputs
missing_inputs: []
suggested_queries: []
suggested_precondition_operators: []
```

### Task 5: Add First Composite Operator Workflow

Implement one safe composite Operator first. Recommended:

```text
op_binary_static_triage
```

Use mock Atomic Actions first unless the local environment already has safe
tools available and a controlled adapter exists.

Composite workflow entry point:

```text
ReconAgent
  -> OperatorRuntime
  -> OperatorWorkflowRegistry
  -> AtomicActionRunner
  -> BlackboardDelta
```

The first version must add `OperatorRuntime` as the formal composite workflow
entry point. `ReconAgent` may call it during the transition. Existing
`ReconProbeRunner` / `MockReconProbeRunner` behavior remains as a compatibility
path for old Stage 2 smoke tests and simple mock reconnaissance Operators.

Do not add the new composite `op_binary_static_triage` implementation directly
inside `MockReconProbeRunner`.

The Operator should produce normalized facts such as:

- file type
- architecture
- binary protections
- interesting strings
- imported symbols or static triage summary

Write BlackboardDelta records instead of mutating graph state directly.

### Task 6: Keep Planner Surface Clean

Update template metadata so LLM-facing choices remain semantic Operators, not
Atomic Actions.

Tests should assert that Atomic Actions are not exposed as PTT Action candidates
unless explicitly requested for debugging.

## Verification Commands

Before completion, run:

```text
python -m pytest -q
python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json
```

If adding new focused tests, run those individually first, then the full suite.

## Non-Goals For The Next Session

- Do not expose raw shell command execution.
- Do not let Agent generate raw Cypher.
- Do not implement full HITL approval UI.
- Do not add generic execution for `metasploit`, `hydra`, `pacu`, `frida`, or
  credential attack tooling.
- Do not rewrite Stage 1 planning behavior.
- Do not require Neo4j to be running for unit tests.
