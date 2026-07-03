# 玄机 XuanJiPT Development Progress

Date: 2026-07-03
Workspace: `C:\XuanJiPT`

## Project Goal

Build 玄机 XuanJiPT, a paper-oriented PTT-DAG penetration testing task planning prototype based on constrained LLM selection and knowledge-backed validation.

Core flow:

```text
User goal / environment profile
  -> fixed route template
  -> LLM or rule-based tactic-grouped Technique selection
  -> Technique to Operator Template mapping
  -> Operator-instantiated Action
  -> PTT-DAG generation
  -> Validator checks
  -> Scheduler / Adapter / Blackboard / Reporter execution loop
```

Key constraints:

- LLM must not freely generate a full attack chain.
- LLM must not generate tool commands, payloads, exploit steps, or credential guessing steps.
- LLM may only select from candidate routes, tactics, techniques, and registered operators.
- Every Action must come from `data/operator_templates.yaml`.
- Generated PTT-DAGs must pass programmatic validation before downstream use.
- High-risk Actions must enter `waiting_approval` and must not auto-execute.

## Completed Before This Pause

### Config / Data / Prompt / Docs Baseline

The following areas already exist and are aligned with the constrained PTT-DAG design:

- `config/`
  - `settings.yaml`
  - `safety_policy.yaml`
  - `execution_policy.yaml`
  - `approval_policy.yaml`
  - `validation_policy.yaml`
  - `llm_policy.yaml`
  - `blackboard_policy.yaml`
  - `report_policy.yaml`
- `data/`
  - `route_templates.yaml`
  - `technique_operator_mapping.yaml`
  - `operator_templates.yaml`
  - `tool_registry.yaml`
- `prompts/`
  - Route selection
  - Tactic-grouped Technique selection
  - PTT-DAG generation
  - Validation explanation
  - Report summary
- `docs/`
  - File inventory
  - LLM PTT-DAG constraint report
  - Schema notes under `docs/schemas/`

### Implemented Python Modules

- `ptt_orchestrator/core/loaders.py`
  - Generic YAML / JSON / text loading.
- `ptt_orchestrator/core/models.py`
  - `PTTNode`, `PTTEdge`, `PTTDAG`, `OperatorTemplate`, `ToolSpec`.
- `ptt_orchestrator/core/operator_registry.py`
  - Operator registry, lookup, static rules, Technique mapping consistency.
- `ptt_orchestrator/core/route_selector.py`
  - Enabled route filtering, allowed route restriction, route lookup, candidate Technique extraction.
- `ptt_orchestrator/core/validator.py`
  - Implemented this session.
  - Validates route selection.
  - Validates tactic-grouped Technique selection.
  - Rejects flat `selected_techniques` only format.
  - Validates PTT-DAG route, Technique, Operator, Action, edge hierarchy, dependencies, acyclicity, tools, scope, risk, and approval status.
- `ptt_orchestrator/core/planner.py`
  - Implemented this session.
  - Generates rule-first PTT-DAGs from a selected route, Technique selection, Technique-Operator mapping, and Operator Templates.
  - Defaults to route `default_selected_techniques` when no grouped Technique selection is supplied.
  - Rejects disabled routes unless explicitly allowed.
  - Rejects legacy flat Technique selection.
  - Expands route Technique dependencies into Action `depends_on` edges.
  - Sets high-risk Actions to `waiting_approval` when high-risk planning is explicitly allowed.

## Tests

Last full test run:

```text
python -m pytest
98 passed
```

New tests added this session:

- `tests/test_validator.py`
  - 12 tests for route selection, Technique selection, DAG structure, dependencies, tools, scope, and approval.
- `tests/test_planner.py`
  - 7 tests for basic route planning, grouped Technique selection, legacy format rejection, dependency expansion, web route planning, disabled route rejection, and high-risk approval state.
- `tests/test_scheduler.py`
  - 9 tests for ready Action selection, dependency gating, waiting approval exclusion, running Action capacity, edge-based dependencies, max parallel limits, non-Action filtering, and pending Action release.
- `tests/test_execution_loop.py`
  - 4 tests for one execution tick, MockAdapter result storage, dependency release after success, waiting approval exclusion, and failed adapter result recording.
- `tests/test_orchestrator.py`
  - 3 tests for basic example orchestration, web example orchestration, and validation failure preventing execution.
- `tests/test_report_generator.py`
  - 3 tests for safe report lines, PDF file generation, parent directory creation, and validation-failed PDF output.
- `tests/test_approval.py`
  - 8 tests for approved/rejected/hold decisions, unknown Actions, invalid decisions, reviewer/reason requirements, and audit events.
- `tests/test_route_selector.py`
  - Added explicit disabled-route selection coverage when `allow_disabled_routes` and `allowed_route_ids` are both present.
- `tests/test_orchestrator.py`
  - Added approval-before-execution coverage for approved and rejected high-risk Actions.

## Important Current Interfaces

### Planner

```python
plan_from_route(
    request,
    route,
    technique_mapping,
    operator_templates,
    safety_policy=safety_policy,
    approval_policy=approval_policy,
)
```

Returns a PTT-DAG dictionary.

### Validator

```python
validate_route_selection(...)
validate_technique_selection(...)
validate_ptt_dag(...)
```

`validate_ptt_dag` should be called before scheduler / adapter use.

### Scheduler

```python
ready_actions(dag, execution_policy=execution_policy)
```

Returns schedulable Action node dictionaries without mutating the DAG or executing tools.

Implemented scope:

- Selects ready Action nodes from a validated PTT-DAG.
- Only schedules nodes with `level == "Action"`.
- Respects `config/execution_policy.yaml`:
  - `scheduler.ready_status`
  - `scheduler.max_parallel_actions`
  - `scheduler.dependency_success_status`
- Does not schedule `waiting_approval`.
- Does not execute tools.
- Uses both Action `depends_on` fields and `depends_on` edges to determine readiness.
- Counts already `running` Actions against the parallel capacity.

### Execution Loop / Blackboard

```python
run_execution_tick(
    dag,
    adapter=MockAdapter(),
    blackboard=blackboard,
    execution_policy=execution_policy,
)
```

Implemented scope:

- Calls Scheduler to select ready Actions.
- Marks selected Actions as `running` before adapter handoff.
- Uses the supplied Adapter; current tests use `MockAdapter`.
- Converts adapter results into Action `success` / `failed` status updates.
- Stores Action results in `Blackboard.action_results`.
- Records timestamped Action events in `Blackboard.events`.
- Leaves `waiting_approval` Actions untouched.
- Allows dependency release on subsequent ticks after upstream Action success.

### Orchestrator

```python
run_mock_assessment("examples/input_basic_assessment.json", approvals={...})
```

Implemented scope:

- Loads request, config, route templates, technique mappings, operator templates, and tools.
- Selects a route with `select_route`.
- Generates a PTT-DAG with `plan_from_route`.
- Calls `validate_ptt_dag` before execution.
- Applies explicit approval decisions after validation and before mock execution.
- Runs mock execution ticks only when validation passes.
- Releases pending Actions when dependencies reach `success`.
- Returns a structured summary with route, validation, status counts, result ids, node count, and edge count.
- Rejects invalid generated DAGs before any mock execution.

### Approval Engine

```python
apply_approval_decision(
    dag,
    action_id,
    decision,
    reviewer=reviewer,
    reason=reason,
    blackboard=blackboard,
    approval_policy=approval_policy,
)
```

Implemented scope:

- Only processes Action nodes currently in `waiting_approval`.
- Supports policy-defined `approved`, `rejected`, and `hold` decisions.
- Maps `approved -> ready`, `rejected -> skipped`, and `hold -> waiting_approval`.
- Enforces reviewer and reason requirements from `config/approval_policy.yaml`.
- Records approval audit events in `Blackboard.events`.
- Keeps Scheduler and Execution Loop free of approval decisions.
- Allows disabled high-risk routes only when both `allow_disabled_routes` and matching `allowed_route_ids` are explicit.

### PDF Report Generator

```python
write_pdf_report(summary, "outputs/report.pdf")
```

Implemented scope:

- Builds a safe text summary from orchestrator output.
- Writes a basic PDF file without external runtime dependencies.
- Uses PDF as the default report format in `config/report_policy.yaml`.
- Omits raw adapter output and sensitive execution details.
- Redacts forbidden terms such as command, payload, and exploit from report lines.
- Supports validation-failed summaries without exposing out-of-scope targets.

CLI:

```text
python -m ptt_orchestrator.app --input examples/input_basic_assessment.json --output outputs/report.pdf
```

## Suggested Next Step

Improve approval operations:

- Add CLI/API input for approval decision files.
- Add approval event summaries to report output later.
- Add optional approval record persistence/export.
- Add tests for invalid approval files and partial approval batches.

## Files Changed In This Session

- `ptt_orchestrator/core/validator.py`
- `ptt_orchestrator/core/planner.py`
- `tests/test_validator.py`
- `tests/test_planner.py`
- `ptt_orchestrator/core/scheduler.py`
- `tests/test_scheduler.py`
- `ptt_orchestrator/core/blackboard.py`
- `ptt_orchestrator/core/execution_loop.py`
- `tests/test_execution_loop.py`
- `ptt_orchestrator/core/orchestrator.py`
- `tests/test_orchestrator.py`
- `ptt_orchestrator/outputs/report_generator.py`
- `tests/test_report_generator.py`
- `config/report_policy.yaml`
- `ptt_orchestrator/app.py`
- `ptt_orchestrator/core/approval.py`
- `tests/test_approval.py`
- `DEVELOPMENT_PROGRESS.md`
