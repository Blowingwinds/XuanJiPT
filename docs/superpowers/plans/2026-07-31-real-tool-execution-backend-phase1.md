# Real Tool Execution Backend Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first production-shaped real-tool execution slice: one reusable Docker sandbox per Flow, structured Atomic Action adapters, durable Action leases, and result routing through the existing OperatorRuntime and TargetBlackboard boundary.

**Architecture:** Keep the sealed planner, DAG, approval, Operator, and Blackboard contracts. Fill the missing `tool_library` boundary with typed invocation contracts, a backend router, a Flow-scoped Docker sandbox manager, and controlled adapters that build argv without accepting LLM-authored shell. Add a SQLite LeaseManager implementation without removing the deterministic in-memory implementation.

**Tech Stack:** Python 3.11, dataclasses, sqlite3, Docker Engine SDK for Python, pytest, existing LangGraph/Flow runtime.

## Global Constraints

- One long-lived execution sandbox per `flow_id`; never one sandbox per Agent.
- `LeasedExecutionAgent` remains the only Agent-side entry to `OperatorRuntime`.
- Tools never write TargetBlackboard directly; adapters return `AtomicActionResult`, and the existing runtime creates and merges `BlackboardDelta`.
- No raw LLM-authored shell command support in Phase 1.
- Raw stdout/stderr stays in backend results and evidence references, never in TargetBlackboard facts.
- Docker containers must not mount the Docker socket or the repository root.
- Keep real execution disabled by default until explicitly selected in policy.
- Do not modify or delete the user's untracked `docs/开发文档/pentagi_tool_execution_gap_report.md`.
- Do not create a git commit without an explicit user request.

---

## File Structure

- `tool_library/execution_models.py`: shared immutable invocation, health, backend, Atomic Action, and Operator result contracts.
- `tool_library/atomic_adapter.py`: Adapter protocol and duplicate-safe registry.
- `tool_library/backends/base.py`: backend protocol.
- `tool_library/backends/docker_backend.py`: Flow-aware container execution and output bounds.
- `tool_library/backends/docker_engine.py`: lazy Docker SDK wrapper and hardened Flow sandbox lifecycle.
- `tool_library/backends/__init__.py`: stable backend exports.
- `tool_library/adapters/recon.py`: controlled `nmap` adapter.
- `tool_library/adapters/local_read.py`: controlled `file` and `strings` adapters.
- `tool_library/adapters/__init__.py`: stable adapter exports.
- `agent_core/sqlite_lease_manager.py`: cross-process Action lease arbitration with fencing tokens.
- `agent_core/stage4_runtime.py`: policy-controlled Docker runtime construction.
- `knowledge_base/policies/execution_policy.yaml`: disabled-by-default Docker settings.
- `requirements-runtime.txt`: pinned-compatible Docker SDK dependency.
- `tests/test_tool_execution_contracts.py`: contract and registry coverage.
- `tests/test_docker_execution_backend.py`: fake-engine sandbox/reuse/argv/output tests.
- `tests/test_controlled_tool_adapters.py`: adapter validation/build/parse tests.
- `tests/test_sqlite_lease_manager.py`: persistence, conflict, expiry, and fencing tests.
- `tests/test_stage4_docker_runtime.py`: end-to-end Operator-to-Blackboard integration with a fake Docker engine.

### Task 1: Typed Execution Contracts And Adapter Registry

**Files:**
- Modify: `tool_library/execution_models.py`
- Create: `tool_library/atomic_adapter.py`
- Test: `tests/test_tool_execution_contracts.py`

**Interfaces:**
- Produces: `InvocationSpec`, `ToolHealth`, `BackendResult`, `AtomicActionAdapter`, and `AtomicAdapterRegistry`.
- `InvocationSpec` carries `executable`, argv, Flow/Task/Action identity, working directory, timeout, output limit, environment, and sandbox profile.

- [x] **Step 1: Write failing contract tests**

```python
def test_invocation_rejects_shell_text_and_requires_flow_identity():
    with pytest.raises(ValueError, match="flow_id"):
        InvocationSpec(executable="nmap", argv=("nmap", "example.test"), flow_id="")

def test_registry_rejects_duplicate_tool_ids():
    with pytest.raises(ValueError, match="duplicate"):
        AtomicAdapterRegistry([Adapter("nmap"), Adapter("nmap")])
```

- [x] **Step 2: Run RED verification**

Run: `python -m pytest tests/test_tool_execution_contracts.py -q`
Expected: collection fails because the contracts and registry do not exist.

- [x] **Step 3: Implement immutable contracts and registry**

```python
@dataclass(frozen=True, slots=True)
class InvocationSpec:
    executable: str
    argv: tuple[str, ...]
    flow_id: str
    task_id: str
    action_id: str
    cwd: str = "/work"
    timeout_seconds: float = 30.0
    output_limit_bytes: int = 1_048_576
    environment: dict[str, str] = field(default_factory=dict)
    sandbox_profile: str = "network_read"
```

The adapter registry indexes by exact `tool_id`, rejects blank or duplicate IDs, and raises `KeyError` for an unavailable tool.

- [x] **Step 4: Run GREEN verification**

Run: `python -m pytest tests/test_tool_execution_contracts.py -q`
Expected: all contract tests pass.

### Task 2: Flow-Scoped Docker Sandbox And Backend

**Files:**
- Create: `tool_library/backends/base.py`
- Create: `tool_library/backends/docker_engine.py`
- Create: `tool_library/backends/docker_backend.py`
- Create: `tool_library/backends/__init__.py`
- Test: `tests/test_docker_execution_backend.py`

**Interfaces:**
- Consumes: `InvocationSpec`, `ToolHealth`, and `BackendResult` from Task 1.
- Produces: `DockerEngine`, `DockerSdkEngine`, and `DockerExecutionBackend`.

- [x] **Step 1: Write failing fake-engine tests**

```python
def test_backend_reuses_one_sandbox_for_every_action_in_a_flow():
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(engine=engine, image="xuanji-tools@sha256:test")
    backend.execute(invocation(flow_id="flow-1", action_id="a1"))
    backend.execute(invocation(flow_id="flow-1", action_id="a2"))
    assert engine.created_flow_ids == ["flow-1"]

def test_backend_never_uses_shell_and_truncates_output():
    engine = FakeDockerEngine(stdout=b"x" * 32)
    result = DockerExecutionBackend(engine=engine, image="image").execute(
        invocation(argv=("nmap", "--", "example.test"), output_limit_bytes=8)
    )
    assert engine.executed_argv == [("nmap", "--", "example.test")]
    assert result.stdout == b"x" * 8
    assert result.output_truncated is True
```

- [x] **Step 2: Run RED verification**

Run: `python -m pytest tests/test_docker_execution_backend.py -q`
Expected: collection fails because the Docker backend does not exist.

- [x] **Step 3: Implement sandbox caching and hardened SDK creation**

`DockerExecutionBackend` calls `engine.ensure_flow_sandbox(flow_id, image, profile)` and then `engine.execute(container_id, spec)`. `DockerSdkEngine` lazily imports `docker`, creates a named volume and container labeled with `xuanjipt.managed`, `xuanjipt.flow_id`, and image identity, uses `tail -f /dev/null`, drops all capabilities before adding the profile allowlist, sets `no-new-privileges`, memory/PID/CPU limits, and never binds the Docker socket or host workspace.

- [x] **Step 4: Run GREEN verification**

Run: `python -m pytest tests/test_docker_execution_backend.py -q`
Expected: all fake-engine backend tests pass without requiring a local Docker daemon.

### Task 3: Controlled First Tool Adapters

**Files:**
- Create: `tool_library/adapters/local_read.py`
- Create: `tool_library/adapters/recon.py`
- Create: `tool_library/adapters/__init__.py`
- Test: `tests/test_controlled_tool_adapters.py`

**Interfaces:**
- Consumes: `AtomicActionAdapter`, `InvocationSpec`, and `BackendResult`.
- Produces: `FileTypeCommandAdapter`, `StringsCommandAdapter`, and `NmapCommandAdapter`.

- [x] **Step 1: Write failing validation and command-construction tests**

```python
def test_nmap_adapter_builds_fixed_argv_for_scoped_host():
    adapter = NmapCommandAdapter()
    values = adapter.validate({"host": "192.0.2.10"}, context())
    spec = adapter.build_invocation(values, context())
    assert spec.argv == ("nmap", "-Pn", "-sT", "-sV", "-oX", "-", "--", "192.0.2.10")

def test_nmap_adapter_rejects_shell_metacharacters():
    with pytest.raises(ValueError, match="host"):
        NmapCommandAdapter().validate({"host": "example.test; id"}, context())
```

- [x] **Step 2: Run RED verification**

Run: `python -m pytest tests/test_controlled_tool_adapters.py -q`
Expected: collection fails because the adapters do not exist.

- [x] **Step 3: Implement fixed argv builders and deterministic parsers**

`file` and `strings` accept only container artifact paths below `/work/`. `nmap` accepts one IP address or DNS hostname, emits a fixed connect/version scan argv, and parses Nmap XML into `open_ports` and `service_fingerprints`. No adapter accepts a full command string.

- [x] **Step 4: Run GREEN verification**

Run: `python -m pytest tests/test_controlled_tool_adapters.py -q`
Expected: all adapter tests pass.

### Task 4: Durable Action Lease Manager

**Files:**
- Create: `agent_core/sqlite_lease_manager.py`
- Test: `tests/test_sqlite_lease_manager.py`

**Interfaces:**
- Consumes: the existing `LeaseManager` abstract interface and conflict semantics.
- Produces: `SQLiteLeaseManager(database_path, namespace, clock=None)` with the same methods as `InMemoryLeaseManager`; acquired leases additionally contain a monotonic `fencing_token`.

- [x] **Step 1: Write failing persistence and conflict tests**

```python
def test_active_lease_is_visible_to_a_second_manager(tmp_path):
    first = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-1")
    second = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-1")
    acquired = first.acquire(request("shared_read"), current_truth_version=3)
    assert second.get(acquired["lease"]["lease_id"])["status"] == "active"

def test_exclusive_lease_conflicts_across_process_boundaries(tmp_path):
    first = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-1")
    second = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-1")
    first.acquire(request("exclusive_probe"), current_truth_version=3)
    assert second.acquire(request("shared_read"), current_truth_version=3)["reason"] == "lease_conflict"
```

- [x] **Step 2: Run RED verification**

Run: `python -m pytest tests/test_sqlite_lease_manager.py -q`
Expected: collection fails because `SQLiteLeaseManager` does not exist.

- [x] **Step 3: Implement SQLite transactions, expiry, events, and fencing**

Use WAL mode, `busy_timeout`, `BEGIN IMMEDIATE`, namespace-scoped rows, ISO UTC timestamps, and an integer primary key as the fencing token. Expire stale rows inside acquisition transactions before conflict checks. Preserve current shared-read compatibility and global/target/resource conflict behavior.

- [x] **Step 4: Run GREEN verification**

Run: `python -m pytest tests/test_sqlite_lease_manager.py -q`
Expected: all durable lease tests pass.

### Task 5: Stage 4 Wiring And Blackboard Integration

**Files:**
- Modify: `agent_core/stage4_runtime.py`
- Modify: `agent_core/agents/leased_execution_agent.py`
- Modify: `knowledge_base/policies/execution_policy.yaml`
- Modify: `requirements-runtime.txt`
- Test: `tests/test_stage4_docker_runtime.py`
- Modify: `README.md`
- Modify: `PROGRESS.md`

**Interfaces:**
- Consumes: Tasks 1-4 and existing `BackendAtomicActionRunner`/`OperatorRuntime`.
- Produces: `build_docker_operator_runtime(engine=None, execution_policy=None, library=None)` and Flow/Task identity propagation in execution context.

- [x] **Step 1: Write a failing end-to-end fake-Docker test**

```python
def test_leased_docker_operator_merges_only_structured_delta():
    runtime = build_docker_operator_runtime(engine=FakeDockerEngine(nmap_xml=XML), execution_policy=policy())
    state = LeasedExecutionAgent(manager, operator_runtime=runtime).run(leased_state())
    facts = state["target_blackboard"]["targets"]["192.0.2.10"]["facts"]
    assert facts["open_ports"] == [80]
    assert "stdout" not in repr(state["target_blackboard"])
```

- [x] **Step 2: Run RED verification**

Run: `python -m pytest tests/test_stage4_docker_runtime.py -q`
Expected: failure because the Docker runtime factory and identity propagation do not exist.

- [x] **Step 3: Wire policy-controlled Docker construction**

Add a disabled-by-default `container` policy containing image, limits, sandbox profile, and enabled adapters. Extend `_execution_context` with `flow_id`, `task_id`, `agent_id`, and authorized scope from state. Build an `AtomicAdapterRegistry`, `DockerExecutionBackend`, and `BackendAtomicActionRunner` without changing the Operator or Blackboard contracts.

- [x] **Step 4: Run focused GREEN verification**

Run: `python -m pytest tests/test_tool_execution_contracts.py tests/test_docker_execution_backend.py tests/test_controlled_tool_adapters.py tests/test_sqlite_lease_manager.py tests/test_stage4_docker_runtime.py -q`
Expected: all Phase 1 tests pass.

- [x] **Step 5: Run complete regression and compile verification**

Run: `python -m pytest -q`
Expected: no failures.

Run: `python -m compileall agent_core tool_library`
Expected: compilation succeeds.

- [x] **Step 6: Confirm default runtime remains non-Docker**

Run: `python -c "from agent_core.stage4_runtime import build_policy_controlled_operator_runtime; print(type(build_policy_controlled_operator_runtime().atomic_runner).__name__)"`
Expected: the default policy does not create or contact a Docker daemon.

## Deferred Follow-On Plans

- PentAGI browser and search-service adapters.
- Persistent evidence blob storage and streaming execution events.
- Container process cancellation/heartbeat and asynchronous execution jobs.
- Target/resource-level truth versions for parallel Blackboard merges.
- High-risk, state-changing, credential, exploitation, and raw-terminal Operators.
- Image SBOM generation and complete `vxcontrol/kali-linux` binary inventory.
