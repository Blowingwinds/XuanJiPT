from __future__ import annotations

from dataclasses import dataclass

import pytest

from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth


@dataclass
class StubAdapter:
    tool_id: str

    def validate(self, inputs, context):
        return dict(inputs)

    def build_invocation(self, inputs, context):
        raise NotImplementedError

    def parse(self, result, inputs):
        raise NotImplementedError


def test_invocation_requires_flow_task_and_action_identity() -> None:
    common = {
        "executable": "nmap",
        "argv": ("nmap", "--", "example.test"),
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
    }

    for field_name in ("flow_id", "task_id", "action_id"):
        values = {**common, field_name: "  "}
        with pytest.raises(ValueError, match=field_name):
            InvocationSpec(**values)


def test_invocation_is_structured_and_rejects_invalid_limits() -> None:
    with pytest.raises(ValueError, match="argv"):
        InvocationSpec(
            executable="nmap",
            argv=(),
            flow_id="flow-001",
            task_id="task-001",
            action_id="action-001",
        )
    with pytest.raises(ValueError, match="timeout_seconds"):
        InvocationSpec(
            executable="nmap",
            argv=("nmap",),
            flow_id="flow-001",
            task_id="task-001",
            action_id="action-001",
            timeout_seconds=0,
        )
    with pytest.raises(ValueError, match="output_limit_bytes"):
        InvocationSpec(
            executable="nmap",
            argv=("nmap",),
            flow_id="flow-001",
            task_id="task-001",
            action_id="action-001",
            output_limit_bytes=0,
        )


def test_invocation_defensively_freezes_environment() -> None:
    environment = {"LANG": "C"}
    spec = InvocationSpec(
        executable="nmap",
        argv=("nmap", "--", "example.test"),
        flow_id="flow-001",
        task_id="task-001",
        action_id="action-001",
        environment=environment,
    )

    environment["LANG"] = "changed"

    assert dict(spec.environment) == {"LANG": "C"}
    with pytest.raises(TypeError):
        spec.environment["LANG"] = "changed"


def test_registry_resolves_exact_tool_and_rejects_duplicates() -> None:
    adapter = StubAdapter("nmap")
    registry = AtomicAdapterRegistry([adapter])

    assert registry.adapter_for("nmap") is adapter
    with pytest.raises(KeyError, match="not registered"):
        registry.adapter_for("NMAP")
    with pytest.raises(ValueError, match="duplicate"):
        AtomicAdapterRegistry([StubAdapter("nmap"), StubAdapter("nmap")])
    with pytest.raises(ValueError, match="tool_id"):
        AtomicAdapterRegistry([StubAdapter(" ")])


def test_backend_value_objects_keep_binary_output_out_of_structured_outputs() -> None:
    health = ToolHealth(
        available=True,
        executable="nmap",
        resolved_path="/usr/bin/nmap",
        version="7.95",
    )
    result = BackendResult(
        status="success",
        exit_code=0,
        stdout=b"raw stdout",
        stderr=b"",
        duration_seconds=0.25,
        backend_trace={"container_id": "sandbox-001"},
    )

    assert health.available is True
    assert result.stdout == b"raw stdout"
    assert "stdout" not in result.backend_trace
