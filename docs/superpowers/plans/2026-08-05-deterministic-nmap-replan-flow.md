# Deterministic Nmap Replan Flow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn bounded Nmap Blackboard facts into a deterministic, exact-scope DAG replan that fills executable low-risk follow-up Actions, prunes unsupported or redundant candidates, and emits a complete report.

**Architecture:** Keep the Wave 1 `single_host_nmap` planner unchanged. Add a separate Wave 2 planner with one Nmap Action plus dormant service, HTTP-header, and TLS candidates; after Nmap, `ReplanAgent` consumes only structured `BlackboardDelta` facts, matches them against the actual runtime tool set, and submits constrained patches. Patch validation checks every target/host/url against the persisted Flow scope before application.

**Tech Stack:** Python 3.11, pytest, LangGraph Stage 6, SQLite Flow persistence, Docker Stage 4 runtime, YAML Operator metadata.

## Global Constraints

- The only live network target is `192.168.240.128`.
- Raw Nmap stdout/XML remains in Evidence and never enters Replan, Blackboard summaries, or reports.
- No CIDR expansion, peer discovery, credentials, exploit, content discovery, or high-risk Action.
- Wave 1 `single_host_nmap` behavior and the checked-in disabled default policy remain unchanged.
- Follow-up execution is allowed only when every required Atomic Action tool is registered in the selected runtime.

---

### Task 1: Wave 2 Planner And Canonical TLS Operator

**Files:**
- Modify: `agent_core/mvp_runner.py`
- Modify: `agent_core/flow/cli.py`
- Modify: `knowledge_base/operators/operator_workflows.yaml`
- Modify: `knowledge_base/tools/operator_family_mapping.yaml`
- Test: `tests/flow/test_flow_stage6_integration.py`

**Interfaces:**
- Produces: `build_single_host_nmap_replan_stage1_plan(request: dict[str, Any]) -> dict[str, Any]`.
- The plan contains `act-port-scan`, `act-service-fingerprint`, `act-web-header-analysis`, and `act-tls-certificate`, all against one exact host; follow-ups depend on `act-port-scan`.

- [x] **Step 1: Write failing planner tests**

```python
def test_single_host_replan_plan_contains_only_bounded_low_risk_candidates():
    plan = build_single_host_nmap_replan_stage1_plan({"scope": [TARGET]})
    actions = tree_actions(plan)
    assert [action["operator_id"] for action in actions] == [
        "op_port_scan",
        "op_service_fingerprint",
        "op_web_header_analysis",
        "op_tls_certificate",
    ]
    assert {action["target"] for action in actions} == {TARGET}
    assert accept_stage1_ptt_plan(plan)["validation_valid"] is True
```

- [x] **Step 2: Run the focused test and confirm RED**

Run: `python -m pytest tests/flow/test_flow_stage6_integration.py -q`

Expected: import/name failure for the missing Wave 2 planner.

- [x] **Step 3: Implement the minimal planner and align the TLS workflow ID**

Add a separate web-assessment plan builder and expose `--planner single_host_nmap_replan`. Canonicalize the OpenSSL workflow to the existing template/mapping ID `op_tls_certificate`.

- [x] **Step 4: Run focused tests and confirm GREEN**

Run: `python -m pytest tests/flow/test_flow_stage6_integration.py tests/execution/test_operator_families.py -q`

Expected: all selected tests pass.

### Task 2: Structured-Fact Replan And Scope Revalidation

**Files:**
- Modify: `agent_core/agents/replan_agent.py`
- Modify: `agent_core/dag_patch_validator.py`
- Modify: `agent_core/orchestration/stage3_runtime_loop.py`
- Modify: `agent_core/orchestration/stage6_runtime.py`
- Create: `tests/orchestration/test_deterministic_replan.py`

**Interfaces:**
- Extend: `ReplanAgent(*, supported_tool_ids: Iterable[str] | None = None)`.
- Consumes: bounded `facts_added[name=open_ports|service_fingerprints]` from recent Blackboard deltas.
- Produces: `update_action_inputs`, `add_operator_action_from_template`, or `prune_action` patches only.

- [x] **Step 1: Write failing structured-replan tests**

```python
def test_nmap_facts_fill_same_host_http_and_tls_candidates():
    state = state_after_nmap(
        services=[
            {"host": TARGET, "port": 80, "service": "http"},
            {"host": TARGET, "port": 443, "service": "https"},
        ]
    )
    result = ReplanAgent(supported_tool_ids={"curl", "openssl"}).run(state)
    assert action(result, "act-service-fingerprint")["status"] == "pruned"
    assert action(result, "act-web-header-analysis")["url"] == f"http://{TARGET}"
    assert action(result, "act-tls-certificate")["port"] == 443
```

Also cover no matching service, disabled tools, duplicate deltas, multiple TLS endpoints, and a patch containing `192.168.240.129`.

- [x] **Step 2: Run the new test and confirm RED**

Run: `python -m pytest tests/orchestration/test_deterministic_replan.py -q`

Expected: constructor/behavior failures because deterministic follow-up logic and patch scope validation do not exist.

- [x] **Step 3: Implement minimal deterministic patches**

Use only structured service dictionaries. Prune redundant service fingerprinting when Nmap already supplied fingerprints. Fill HTTP/TLS candidates only when their tools are available; otherwise prune them with explicit reasons. Derive supported tools from the selected `OperatorRuntime` adapter registry.

- [x] **Step 4: Enforce exact scope on every patch value**

Validate patch `target`, `host`, `url`, and the same fields under `inputs` against `execution_identity.authorized_scope`. Same-host URLs may include a port; a different hostname/IP must fail before patch application.

- [x] **Step 5: Run focused tests and confirm GREEN**

Run: `python -m pytest tests/orchestration/test_deterministic_replan.py tests/flow/test_flow_safety_boundary.py -q`

Expected: all selected tests pass.

### Task 3: Report Context And End-To-End Wave 2 Contract

**Files:**
- Modify: `agent_core/orchestration/stage6_runtime.py`
- Modify: `tests/flow/test_flow_stage6_integration.py`
- Modify: `tests/live/test_agent_planning_flow.py`

**Interfaces:**
- Report input includes the original request goal/scope without including raw tool output.
- The live result exposes applied DAG patches, pruning events, exact scope, terminal status, and Evidence references.

- [x] **Step 1: Write failing report and integration tests**

```python
def test_stage6_report_retains_request_goal_and_scope():
    result = runtime.invoke_task(request)
    assert result["report_data"]["goal"] == request.goal
    assert result["report_data"]["scope"] == [TARGET]
```

The Wave 2 live-marked test must assert that Replan was not skipped, all follow-up candidates are filled or pruned, no Action target escapes scope, and raw Nmap output remains Evidence-only.

- [x] **Step 2: Run the focused tests and confirm RED**

Run: `python -m pytest tests/flow/test_flow_stage6_integration.py tests/live/test_agent_planning_flow.py -q`

Expected: report goal/scope or Wave 2 assertions fail before implementation.

- [x] **Step 3: Propagate bounded request context into ReportAgent**

Merge only the existing structured `request` into the Stage 3 report input. Do not inject raw input, Agent messages, or Evidence blobs.

- [x] **Step 4: Run focused tests and confirm GREEN**

Run: `python -m pytest tests/flow/test_flow_stage6_integration.py tests/live/test_agent_planning_flow.py -q`

Expected: non-live tests pass; opt-in live cases skip without target acknowledgement.

### Task 4: Verification And Controlled Live Run

Non-live verification is complete. The controlled live steps remain pending
until the authorized Windows Server 2008 R2 VM stops its guest-initiated
license-expiration shutdowns; no live scan is run while that condition remains.

**Files:**
- Modify: `PROGRESS.md`
- Runtime artifact: `outputs/live-real-replan-flow.sqlite`

- [x] **Step 1: Run focused and full non-live verification**

Run:

```text
python -m pytest tests/orchestration/test_deterministic_replan.py tests/flow/test_flow_stage6_integration.py tests/flow/test_flow_safety_boundary.py -q
python -m pytest -q
python -m compileall -q agent_core tool_library tests scripts
git diff --check
```

- [ ] **Step 2: Run one acknowledged real LLM + real-host Wave 2 Flow**

Use the configured `.env` Agent backend, the test-only Docker low-risk policy, planner `single_host_nmap_replan`, and exact scope/acknowledgement `192.168.240.128`. Do not reuse or overwrite the Wave 1 database.

- [ ] **Step 3: Inspect persisted results without rescanning**

Assert the only persisted IPv4 is `192.168.240.128`, Replan produced a proposal, every follow-up is terminal, report goal/scope are correct, raw XML exists only in encrypted Evidence, leases are released, and Docker container/volume counts are zero.

- [ ] **Step 4: Record exact evidence**

Update `PROGRESS.md` with Flow/Task IDs, applied/pruned Actions, evidence references, test counts, and residual unsupported tools. Do not record the API key.
