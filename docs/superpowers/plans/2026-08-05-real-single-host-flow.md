# Real Single-Host Flow Implementation Plan

> **For agentic workers:** Execute this plan task-by-task with test-first verification.

**Goal:** Run one explicitly authorized single-host assessment from natural-language input through constrained planning, real Docker Nmap execution, evidence, Blackboard, memory, report, and cleanup.

**Architecture:** Keep the default execution policy and deterministic MVP unchanged. Add an injectable Stage 6 planner boundary, reject any plan action outside the persisted Flow scope before review or execution, and provide a minimal real-plan builder containing only the already verified `op_port_scan` Operator. The production CLI can continue using the default planner; the live harness supplies the test-only policy and planner explicitly.

**Tech Stack:** Python 3.11, pytest, LangGraph Stage 6 runtime, SQLite Flow store, Docker SDK, pinned Kali image.

## Global Constraints

- The only network target in scope is the explicitly owned private VM `192.168.240.128`.
- No CIDR expansion, peer discovery, second host, credentials, exploit payload, raw shell, or high-risk action is allowed.
- The checked-in default execution policy remains disabled; live execution uses a test-only policy fixture.
- Raw tool streams remain in Evidence; Blackboard and reports receive structured results only.

### Task 1: Planner Injection And Scope Gate

**Files:**
- Modify: `agent_core/flow/cli.py`
- Modify: `agent_core/orchestration/stage6_runtime.py`
- Test: `tests/flow/test_flow_safety_boundary.py`
- Test: `tests/flow/test_flow_stage6_integration.py`

- [x] Add a failing test proving `build_flow_application(..., planner=...)` passes the planner into Stage 6.
- [x] Add a failing test proving a planner action targeting a second host is rejected before the reviewer/runtime is called.
- [x] Implement the optional planner parameter and a scope gate over every Action target and network input.
- [x] Run the focused tests and the existing Flow suite.

### Task 2: Minimal Real Nmap Plan

**Files:**
- Modify: `agent_core/mvp_runner.py`
- Test: `tests/flow/test_flow_stage6_integration.py`

- [x] Add a failing test for a plan builder that emits exactly one `op_port_scan` action for one authorized target.
- [x] Implement the builder with fixed non-destructive constraints and no Mock actions.
- [x] Run the focused planner and contract tests.

### Task 3: Controlled Live Harness

**Files:**
- Create: `tests/live/test_agent_planning_flow.py`
- Modify: `tests/fixtures/policies/docker_nmap_live.yaml`
- Modify: `PROGRESS.md`

- [x] Add a live-marked test using the real `AgentIntentAnalyzer` boundary with an injected OpenAI-compatible response for deterministic CI coverage.
- [x] Supply the minimal real Nmap planner and assert Flow, report, Evidence, structured Blackboard, exact scope, lease release, and Docker cleanup.
- [x] Keep the external-provider call optional; the operator can run the same harness with the default analyzer once LLM configuration is available.
- [x] Run the focused non-live tests, then the explicitly acknowledged `docker_live` command for `192.168.240.128`.

### Task 4: Verification And Handoff

- [x] Run `python -m pytest -q`.
- [x] Run `python -m compileall -q agent_core tool_library tests scripts`.
- [x] Run `git diff --check`.
- [x] Record exact live evidence and remaining non-blocking security work in `PROGRESS.md`.

## Completion Gate

- A single-host Flow can use the real Agent intent boundary and only the minimal real Nmap plan.
- Scope expansion is rejected before Docker creation or network traffic.
- The live result contains Evidence references, structured Blackboard facts, a report, released leases, and zero managed sandboxes.
- Default policy and all high-risk capabilities remain disabled.
