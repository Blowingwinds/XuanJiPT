from __future__ import annotations

import pytest

from agent_core.agents.leased_execution_agent import LeasedExecutionAgent
from agent_core.flow_cli import build_flow_application
from agent_core.lease_manager import InMemoryLeaseManager
from agent_core.sqlite_lease_manager import SQLiteLeaseManager
from agent_core.flow_models import FlowTaskRequest
from agent_core.stage3_runtime_loop import run_stage3_runtime_loop
from agent_core.stage4_runtime import (
    build_docker_operator_runtime,
    build_policy_controlled_operator_runtime,
)
from agent_core.stage6_runtime import Stage6Runtime
from agent_core.target_blackboard import initialize_target_blackboard
from tool_library.backends.docker_engine import FlowSandbox
from tool_library.execution_models import BackendResult, ToolHealth


NMAP_XML = b"""<?xml version="1.0"?>
<nmaprun><host><status state="up"/><ports>
  <port protocol="tcp" portid="80"><state state="open"/>
    <service name="http" product="nginx" version="1.24.0"/>
  </port>
</ports></host></nmaprun>
"""
PINNED_IMAGE = (
    "xuanjipt-tools@sha256:"
    "0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8"
)
REQUIRED_IMAGE_LABEL = "io.xuanjipt.tool-image=true"


class FakeDockerEngine:
    def __init__(self) -> None:
        self.user = "65532:65532"
        self.specs = []
        self.ensure_calls = []
        self.verify_calls = []

    def verify_image(self, image, *, required_label, require_non_root):
        self.verify_calls.append((image, required_label, require_non_root))
        return {
            "image": image,
            "required_label": required_label,
            "require_non_root": require_non_root,
        }

    def ensure_flow_sandbox(self, flow_id, *, image, profile):
        self.ensure_calls.append((flow_id, image, profile))
        return FlowSandbox(
            flow_id=flow_id,
            container_id="container-flow-001",
            container_name="xuanjipt-flow-test",
            image=image,
            profile=profile,
        )

    def health_check(self, container_id, executable):
        return ToolHealth(
            available=True,
            executable=executable,
            resolved_path=f"/usr/bin/{executable}",
        )

    def execute(self, container_id, spec):
        self.specs.append(spec)
        return BackendResult(
            status="success",
            exit_code=0,
            stdout=NMAP_XML,
            stderr=b"sensitive raw stderr that must not reach the blackboard",
            backend_trace={"container_id": container_id},
        )

    def remove_flow_sandbox(self, flow_id):
        return True


class RecordingEvidenceStore:
    def __init__(self) -> None:
        self.calls = []

    def put(self, stream, metadata):
        self.calls.append((bytes(stream), dict(metadata)))
        return f"sha256:evidence-{len(self.calls)}"


def _policy(**container_overrides):
    container = {
        "enabled": True,
        "image": PINNED_IMAGE,
        "image_manifest": "docker/tools/image-policy.json",
        "pull_policy": "never",
        "required_image_label": REQUIRED_IMAGE_LABEL,
        "require_non_root": True,
        "enabled_tools": ["nmap"],
        "sandbox_profile": "network_read",
        "network_mode": "bridge",
        "memory_limit": "1g",
        "nano_cpus": 1_000_000_000,
        "pids_limit": 128,
        "user": "65532:65532",
        "timeout_seconds": 30,
        "output_limit_bytes": 65_536,
    }
    container.update(container_overrides)
    return {
        "container": container,
        "capability_routing": {
            "allow_preproduction": True,
            "require_backend_health": True,
            "backends": {
                "docker_flow": {
                    "enabled": True,
                    "capabilities": list(container["enabled_tools"]),
                }
            },
        },
    }


def _leased_state(manager: InMemoryLeaseManager):
    target = "192.0.2.10"
    action_id = "action-port-scan"
    acquired = manager.acquire(
        {
            "action_id": action_id,
            "agent_id": "LeasedExecutionAgent",
            "target_id": target,
            "resource_key": f"host:{target}",
            "lease_type": "exclusive_probe",
            "conflict_scope": "target",
            "risk_level": "medium",
            "truth_version": 0,
        },
        current_truth_version=0,
    )
    return {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "authorized_scope": [target],
        "validation_valid": True,
        "ptt_dag": {
            "nodes": [
                {
                    "node_id": action_id,
                    "level": "Action",
                    "status": "leased",
                    "operator_id": "op_port_scan",
                    "semantic_action_type": "port_scan",
                    "category": "TA0043",
                    "risk_level": "medium",
                    "requires_human_approval": False,
                    "target": target,
                    "parameters": {"host": target},
                }
            ],
            "edges": [],
        },
        "target_blackboard": initialize_target_blackboard(target, {}),
        "truth_version": 0,
        "arbitration_result": {
            "status": "leased",
            "leased_action_id": action_id,
            "lease_id": acquired["lease"]["lease_id"],
        },
    }


def test_leased_docker_operator_merges_only_structured_delta() -> None:
    engine = FakeDockerEngine()
    runtime = build_docker_operator_runtime(engine=engine, execution_policy=_policy())
    manager = InMemoryLeaseManager()

    state = LeasedExecutionAgent(manager, operator_runtime=runtime).run(
        _leased_state(manager)
    )

    target = state["target_blackboard"]["targets"]["192.0.2.10"]
    assert target["facts"]["open_ports"] == [80]
    assert target["facts"]["service_fingerprints"] == [
        {
            "host": "192.0.2.10",
            "port": 80,
            "protocol": "tcp",
            "service": "http",
            "product": "nginx",
            "version": "1.24.0",
        }
    ]
    assert state["truth_version"] == 1
    assert state["stage3_execution_result"]["executed"] is True
    assert "nmaprun" not in repr(state["target_blackboard"])
    assert "sensitive raw stderr" not in repr(state["target_blackboard"])


def test_execution_identity_and_scope_reach_structured_invocation() -> None:
    engine = FakeDockerEngine()
    runtime = build_docker_operator_runtime(engine=engine, execution_policy=_policy())
    manager = InMemoryLeaseManager()

    LeasedExecutionAgent(manager, operator_runtime=runtime).run(_leased_state(manager))

    assert len(engine.specs) == 1
    spec = engine.specs[0]
    assert spec.flow_id == "flow-001"
    assert spec.task_id == "task-001"
    assert spec.action_id == "action-port-scan"
    assert spec.argv[-2:] == ("--", "192.0.2.10")


def test_docker_runtime_persists_process_streams_as_evidence() -> None:
    engine = FakeDockerEngine()
    evidence_store = RecordingEvidenceStore()
    runtime = build_docker_operator_runtime(
        engine=engine,
        execution_policy=_policy(),
        evidence_store=evidence_store,
    )
    manager = InMemoryLeaseManager()

    state = LeasedExecutionAgent(manager, operator_runtime=runtime).run(
        _leased_state(manager)
    )

    assert [metadata["stream_name"] for _, metadata in evidence_store.calls] == [
        "stdout",
        "stderr",
    ]
    assert state["stage3_execution_result"]["executed"] is True
    assert "sensitive raw stderr" not in repr(state["target_blackboard"])


def test_docker_runtime_rejects_unregistered_enabled_tool() -> None:
    try:
        build_docker_operator_runtime(
            engine=FakeDockerEngine(),
            execution_policy=_policy(enabled_tools=["raw-terminal"]),
        )
    except ValueError as exc:
        assert "No Docker adapter" in str(exc)
    else:
        raise AssertionError("unsupported Docker tool was accepted")


def test_docker_runtime_verifies_local_immutable_image_before_use() -> None:
    engine = FakeDockerEngine()

    build_docker_operator_runtime(engine=engine, execution_policy=_policy())

    assert engine.verify_calls == [
        (PINNED_IMAGE, REQUIRED_IMAGE_LABEL, True)
    ]


def test_docker_runtime_requires_an_approved_manifest() -> None:
    with pytest.raises(ValueError, match="image_manifest"):
        build_docker_operator_runtime(
            engine=FakeDockerEngine(),
            execution_policy=_policy(image_manifest=""),
        )

    policy = _policy()
    policy["capability_routing"]["allow_preproduction"] = False
    with pytest.raises(ValueError, match="preproduction"):
        build_docker_operator_runtime(
            engine=FakeDockerEngine(),
            execution_policy=policy,
        )


def test_default_policy_does_not_construct_docker_backend() -> None:
    runtime = build_policy_controlled_operator_runtime()

    assert type(runtime.atomic_runner).__name__ == "HybridAtomicActionRunner"


def test_stage6_passes_flow_execution_identity_into_stage3() -> None:
    captured = []

    def runner(state, **kwargs):
        captured.append(kwargs["execution_identity"])
        return run_stage3_runtime_loop(state, **kwargs)

    request = FlowTaskRequest(
        flow_id="flow-identity",
        task_id="task-identity",
        input_id="input-identity",
        thread_id="thread-identity",
        raw_text="Triage samples/app.bin",
        goal="Triage samples/app.bin",
        intent="local_artifact_static_triage",
        authorized_scope=("samples/app.bin",),
        constraints={"non_destructive": True},
        memory_context={},
        memory_version=0,
        model_provider="deterministic-test",
    )

    Stage6Runtime(stage3_runner=runner).invoke_task(request)

    assert captured == [
        {
            "flow_id": "flow-identity",
            "task_id": "task-identity",
            "authorized_scope": ["samples/app.bin"],
        }
    ]


def test_stage6_uses_injected_action_lease_manager_factory() -> None:
    captured = []

    def lease_manager_factory(identity):
        captured.append(identity)
        return InMemoryLeaseManager()

    request = FlowTaskRequest(
        flow_id="flow-leases",
        task_id="task-leases",
        input_id="input-leases",
        thread_id="thread-leases",
        raw_text="Triage samples/app.bin",
        goal="Triage samples/app.bin",
        intent="local_artifact_static_triage",
        authorized_scope=("samples/app.bin",),
        constraints={"non_destructive": True},
        memory_context={},
        memory_version=0,
        model_provider="deterministic-test",
    )

    Stage6Runtime(lease_manager_factory=lease_manager_factory).invoke_task(request)

    assert captured == [
        {
            "flow_id": "flow-leases",
            "task_id": "task-leases",
            "authorized_scope": ["samples/app.bin"],
        }
    ]


def test_flow_application_wires_durable_action_leases(tmp_path) -> None:
    application = build_flow_application(
        tmp_path / "flow.sqlite",
        analyzer=object(),
    )
    try:
        manager = application.runtime.lease_manager_factory(
            {"flow_id": "flow-001", "task_id": "task-001"}
        )
        assert isinstance(manager, SQLiteLeaseManager)
        assert manager.database_path == tmp_path / "flow.execution.sqlite"
        assert manager.namespace == "flow-001"
        assert application.evidence_store.database_path == (
            tmp_path / "flow.evidence.sqlite"
        )
        assert application.runtime.operator_runtime is not None
        assert application.execution_jobs.database_path == (
            tmp_path / "flow.jobs.sqlite"
        )
        assert application.worker.execution_jobs is application.execution_jobs
        assert application.recovery.execution_jobs is application.execution_jobs
    finally:
        application.close()


def test_flow_application_wires_docker_sandbox_lifecycle(tmp_path) -> None:
    engine = FakeDockerEngine()

    application = build_flow_application(
        tmp_path / "flow.sqlite",
        analyzer=object(),
        execution_policy=_policy(timeout_seconds=150),
        docker_engine=engine,
    )
    try:
        sandboxes = application.worker.sandbox_service
        assert sandboxes is not None
        assert application.service.sandbox_service is sandboxes
        assert application.recovery.sandbox_service is sandboxes
        assert sandboxes.engine is engine
    finally:
        application.close()
