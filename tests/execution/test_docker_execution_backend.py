from __future__ import annotations

from dataclasses import dataclass

from tool_library.backends.docker_backend import DockerExecutionBackend
from tool_library.backends.docker_engine import FlowSandbox
from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth
from tool_library.network_policy import NetworkPolicy


@dataclass
class FakeDockerEngine:
    stdout: bytes = b"ok"
    stderr: bytes = b""
    exit_code: int = 0
    tool_available: bool = True

    def __post_init__(self) -> None:
        self.sandboxes: dict[str, FlowSandbox] = {}
        self.created_flow_ids: list[str] = []
        self.ensure_calls: list[tuple[str, str, str]] = []
        self.executed_argv: list[tuple[str, ...]] = []
        self.health_calls: list[tuple[str, str]] = []

    def ensure_flow_sandbox(self, flow_id, *, image, profile):
        self.ensure_calls.append((flow_id, image, profile))
        if flow_id not in self.sandboxes:
            self.created_flow_ids.append(flow_id)
            self.sandboxes[flow_id] = FlowSandbox(
                flow_id=flow_id,
                container_id=f"container-{flow_id}",
                container_name=f"xuanjipt-{flow_id}",
                image=image,
                profile=profile,
            )
        return self.sandboxes[flow_id]

    def health_check(self, container_id, executable):
        self.health_calls.append((container_id, executable))
        return ToolHealth(
            available=self.tool_available,
            executable=executable,
            resolved_path=f"/usr/bin/{executable}" if self.tool_available else "",
            error_code="" if self.tool_available else "tool_not_found",
        )

    def execute(self, container_id, spec):
        self.executed_argv.append(spec.argv)
        return BackendResult(
            status="success" if self.exit_code == 0 else "failed",
            exit_code=self.exit_code,
            stdout=self.stdout,
            stderr=self.stderr,
            duration_seconds=0.1,
            backend_trace={"container_id": container_id},
        )

    def remove_flow_sandbox(self, flow_id):
        return self.sandboxes.pop(flow_id, None) is not None


def _invocation(**overrides) -> InvocationSpec:
    values = {
        "executable": "nmap",
        "argv": ("nmap", "--", "example.test"),
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "output_limit_bytes": 1_024,
        "sandbox_profile": "network_read",
    }
    values.update(overrides)
    return InvocationSpec(**values)


def test_backend_reuses_one_sandbox_for_every_action_in_a_flow() -> None:
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    backend.execute(_invocation(action_id="action-001"))
    backend.execute(_invocation(action_id="action-002"))

    assert engine.created_flow_ids == ["flow-001"]
    assert len(engine.ensure_calls) == 2
    assert engine.health_calls == [
        ("container-flow-001", "nmap"),
        ("container-flow-001", "nmap"),
    ]


def test_backend_uses_distinct_sandboxes_for_distinct_flows() -> None:
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    backend.execute(_invocation(flow_id="flow-001"))
    backend.execute(_invocation(flow_id="flow-002"))

    assert engine.created_flow_ids == ["flow-001", "flow-002"]


def test_backend_passes_structured_argv_and_bounds_combined_output() -> None:
    engine = FakeDockerEngine(stdout=b"abcdefgh", stderr=b"12345678")
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    result = backend.execute(
        _invocation(
            argv=("nmap", "-Pn", "--", "example.test"),
            output_limit_bytes=10,
        )
    )

    assert engine.executed_argv == [("nmap", "-Pn", "--", "example.test")]
    assert result.stdout == b"abcdefgh"
    assert result.stderr == b"12"
    assert result.output_truncated is True
    assert "stdout" not in result.backend_trace
    assert "stderr" not in result.backend_trace


def test_backend_rejects_executable_outside_allowlist_without_container() -> None:
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    health = backend.health_check("sh")

    assert health.available is False
    assert health.error_code == "executable_not_allowed"
    assert engine.created_flow_ids == []


def test_backend_rejects_argv_executable_mismatch_without_container() -> None:
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    result = backend.execute(
        _invocation(argv=("sh", "-c", "id")),
    )

    assert result.status == "rejected"
    assert result.error_code == "executable_argv_mismatch"
    assert engine.created_flow_ids == []
    assert engine.executed_argv == []


def test_backend_returns_unavailable_when_tool_is_missing_in_sandbox() -> None:
    engine = FakeDockerEngine(tool_available=False)
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
    )

    result = backend.execute(_invocation())

    assert result.status == "unavailable"
    assert result.error_code == "tool_not_found"
    assert engine.executed_argv == []


def test_network_egress_is_denied_before_sandbox_creation() -> None:
    engine = FakeDockerEngine()
    backend = DockerExecutionBackend(
        engine=engine,
        image="xuanji-tools@sha256:test",
        allowed_executables={"nmap"},
        network_policy=NetworkPolicy(
            {
                "allowed_schemes": ["tcp"],
                "allow_private_addresses": ["192.168.240.128"],
                "allowed_urls": ["tcp://192.168.240.128/"],
            }
        ),
        require_network_policy=True,
    )

    result = backend.execute(
        _invocation(
            authorized_scope=("192.168.240.128",),
            egress_targets=("192.168.240.129",),
        )
    )

    assert result.status == "rejected"
    assert result.error_code == "egress_denied"
    assert engine.ensure_calls == []
    assert engine.executed_argv == []
