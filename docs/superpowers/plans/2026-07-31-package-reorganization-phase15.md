# Package Reorganization Phase 1.5 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reorganize the current flat `agent_core` and `tests` trees into explicit domain packages without changing runtime behavior, public import compatibility, database contracts, or execution policy.

**Architecture:** Move implementation modules into `flow`, `governance`, `blackboard`, `execution`, `evidence`, `reporting`, and `orchestration` packages. Preserve current `agent_core.<old_module>` imports with thin re-export modules, while making the domain paths canonical for new work. Keep `tool_library` as the dependency-light adapter/backend package.

**Tech Stack:** Python 3.11, pytest, existing LangGraph/SQLite/Docker runtime.

## Global Constraints

- This is a structural refactor: no database schema, runtime state, policy, tool behavior, event payload, or CLI command changes.
- Preserve every import path used by the current passing tests.
- Preserve `_execute_node` compatibility for the observer regression tests.
- Do not restore or redesign the already-broken legacy mock modules during this refactor.
- Keep `tool_library` independent from `agent_core`.
- Preserve the user's untracked PentAGI gap report unchanged.
- Do not create a git commit without explicit user approval.

---

### Task 1: Characterize Package Boundaries

**Files:**
- Create: `tests/architecture/test_package_boundaries.py`

**Interfaces:**
- Requires canonical domain imports and legacy compatibility imports to resolve to the same exported objects.

- [x] Write tests for canonical Flow, governance, Blackboard, execution, evidence, reporting, and orchestration imports.
- [x] Write compatibility assertions for existing `agent_core.flow_models`, `lease_manager`, `target_blackboard`, `operator_runtime`, `evidence`, `report_agent`, and `stage6_runtime` paths.
- [x] Run `python -m pytest tests/architecture/test_package_boundaries.py -q` and confirm failure because the domain packages do not exist.

### Task 2: Move Flow Implementations

**Files:**
- Create: `agent_core/flow/__init__.py`
- Move: `agent_core/flow_models.py` -> `agent_core/flow/models.py`
- Move: `agent_core/flow_store.py` -> `agent_core/flow/store.py`
- Move: `agent_core/flow_service.py` -> `agent_core/flow/service.py`
- Move: `agent_core/flow_worker.py` -> `agent_core/flow/worker.py`
- Move: `agent_core/flow_recovery.py` -> `agent_core/flow/recovery.py`
- Move: `agent_core/flow_events.py` -> `agent_core/flow/events.py`
- Move: `agent_core/flow_checkpoint.py` -> `agent_core/flow/checkpoint.py`
- Move: `agent_core/flow_input.py` -> `agent_core/flow/input.py`
- Move: `agent_core/flow_memory.py` -> `agent_core/flow/memory.py`
- Move: `agent_core/flow_observers.py` -> `agent_core/flow/observers.py`
- Move: `agent_core/flow_cli.py` -> `agent_core/flow/cli.py`
- Recreate the old paths as thin compatibility exports.

**Interfaces:**
- Canonical imports use `agent_core.flow.*`; existing `agent_core.flow_*` imports remain valid.

- [x] Move the files and update only package-relative imports.
- [x] Add package boundaries and CLI `__main__` compatibility.
- [x] Run all Flow tests before and after Task 7 moves the test files.

### Task 3: Move Governance And Blackboard Implementations

**Files:**
- Create: `agent_core/governance/__init__.py`
- Move: `approval.py`, `lease_manager.py`, `sqlite_lease_manager.py`, `stage3_policy.py` into `agent_core/governance/` as `approval.py`, `leases.py`, `sqlite_leases.py`, `policy.py`.
- Create: `agent_core/blackboard/__init__.py`
- Move: `blackboard_delta.py`, `blackboard_summary.py`, `target_blackboard.py`, `graph_commit.py` into `agent_core/blackboard/` as `delta.py`, `summary.py`, `target.py`, `graph_commit.py`.
- Recreate the old paths as thin compatibility exports.

**Interfaces:**
- Governance exports `LeaseManager`, `InMemoryLeaseManager`, `SQLiteLeaseManager`, approval functions, and policy helpers.
- Blackboard exports delta creation/merge, target application, summary, and verified graph commit APIs.

- [x] Move governance modules and repair relative imports.
- [x] Move Blackboard modules and repair relative imports.
- [x] Run lease, approval, Blackboard, Stage 3, and Stage 4 focused tests.

### Task 4: Move Execution Implementations

**Files:**
- Create: `agent_core/execution/__init__.py`
- Move: `action_executor.py`, `backend_atomic_runner.py`, `execution_gate.py`, `local_atomic_runner.py`, `mock_exploit_validation.py`, `operator_instantiation.py`, `operator_library.py`, `operator_runtime.py`, `recon_probe_runner.py` into `agent_core/execution/` with their current basenames.
- Recreate the old paths as thin compatibility exports.

**Interfaces:**
- Canonical execution imports live below `agent_core.execution`; old module paths remain valid.

- [x] Move the nine active execution modules.
- [x] Repair relative imports to root scheduling/status and the new Blackboard package.
- [x] Run tool contracts, Docker backend, controlled adapter, and Stage 4 integration tests.

### Task 5: Convert Evidence And Reporting To Packages

**Files:**
- Move: `agent_core/evidence.py` -> `agent_core/evidence/records.py`
- Create: `agent_core/evidence/__init__.py`
- Move: `report_agent.py`, `report_models.py`, `report_serializers.py`, `reporting.py` into `agent_core/reporting/` as `agent.py`, `models.py`, `serializers.py`, `legacy_pdf.py`.
- Create: `agent_core/reporting/__init__.py`
- Recreate old report module paths as thin compatibility exports.

**Interfaces:**
- `agent_core.evidence` remains the public record/store API.
- `agent_core.reporting` preserves legacy PDF helpers while exposing Stage 5 report APIs from submodules.

- [x] Move Evidence and export its existing names from the package.
- [x] Move reporting modules and repair internal imports.
- [x] Run baseline characterization, Stage 5, and Stage 6 focused tests.

### Task 6: Move Stage Implementations Into Orchestration

**Files:**
- Create: `agent_core/orchestration/__init__.py`
- Move: `stage2_contract.py`, `stage2_runtime_loop.py`, `stage3_runtime_loop.py`, `stage3_mvp_runner.py`, `stage4_runtime.py`, `stage4_local_binary_runner.py`, `stage5_mvp_runner.py`, `stage6_runtime.py`, `stage6_cli.py` into `agent_core/orchestration/` with their current basenames.
- Recreate the old paths as thin compatibility exports, including `_execute_node` and CLI `__main__` behavior.

**Interfaces:**
- Canonical Stage imports live below `agent_core.orchestration`; current root Stage imports remain valid.

- [x] Move Stage modules and update relative imports to Flow, governance, reporting, and root agents.
- [x] Expose Stage implementations through canonical orchestration submodules without eager package imports.
- [x] Run Stage 3/4/6 and Flow integration tests.

### Task 7: Organize Tests By Domain

**Files:**
- Create: `tests/flow/`, `tests/execution/`, `tests/governance/`, and `tests/architecture/`.
- Move all `test_flow_*.py` into `tests/flow/`.
- Move tool execution, Docker, controlled adapter, and Stage 4 Docker tests into `tests/execution/`.
- Move SQLite lease tests into `tests/governance/`.

**Interfaces:**
- Pytest discovery remains controlled by `pytest.ini` and test behavior is unchanged.

- [x] Move tests without changing assertions.
- [x] Run each test directory independently.
- [x] Run `python -m pytest -q` for the complete regression.

### Task 8: Update Architecture And Migration Documentation

**Files:**
- Create: `docs/开发文档/package_architecture.md`
- Modify: `docs/superpowers/plans/2026-07-31-pentagi-full-tool-migration-roadmap.md`
- Modify: `README.md`
- Modify: `PROGRESS.md`

**Interfaces:**
- The migration roadmap references only the new canonical domain paths for future modules.

- [x] Document package ownership, dependency direction, canonical imports, and compatibility policy.
- [x] Replace future flat `agent_core` paths in the full migration roadmap with domain package paths.
- [x] Record the reorganization and fresh verification evidence.
- [x] Run placeholder and stale-path scans over both plan documents.

### Task 9: Final Verification

- [x] Run `python -m pytest -q`.
- [x] Run `python -m compileall -q agent_core tool_library`.
- [x] Import every canonical package and every legacy compatibility module used by tests.
- [x] Run `git diff --check` and inspect `git status --short`.
- [x] Confirm the PentAGI gap report is still untracked and unchanged.
