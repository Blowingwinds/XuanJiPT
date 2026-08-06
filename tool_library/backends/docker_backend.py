"""Atomic Action execution in a reusable Flow-scoped Docker sandbox."""

from __future__ import annotations

from dataclasses import replace
from ipaddress import ip_address
from typing import Iterable

from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth
from tool_library.network_policy import EgressRequest, NetworkPolicy

from .docker_engine import DockerEngine


class DockerExecutionBackend:
    backend_id = "docker"

    def __init__(
        self,
        *,
        engine: DockerEngine,
        image: str,
        allowed_executables: Iterable[str],
        network_policy: NetworkPolicy | None = None,
        require_network_policy: bool = False,
    ) -> None:
        self.engine = engine
        self.image = str(image).strip()
        if not self.image:
            raise ValueError("Docker image is required")
        self.allowed_executables = {
            str(executable).strip()
            for executable in allowed_executables
            if str(executable).strip()
        }
        self.network_policy = network_policy
        self.require_network_policy = bool(require_network_policy)

    def health_check(self, executable: str) -> ToolHealth:
        if executable not in self.allowed_executables:
            return ToolHealth(
                available=False,
                executable=executable,
                error_code="executable_not_allowed",
                error_message=f"executable is not allowlisted: {executable}",
            )
        return ToolHealth(available=True, executable=executable)

    def execute(self, spec: InvocationSpec) -> BackendResult:
        if spec.argv[0] != spec.executable:
            return BackendResult(
                status="rejected",
                exit_code=None,
                error_code="executable_argv_mismatch",
                error_message="argv executable does not match the authorized executable",
            )
        allowed = self.health_check(spec.executable)
        if not allowed.available:
            return BackendResult(
                status="rejected",
                exit_code=None,
                error_code=allowed.error_code,
                error_message=allowed.error_message,
            )
        egress_denial = self._authorize_egress(spec)
        if egress_denial is not None:
            return egress_denial
        sandbox = self.engine.ensure_flow_sandbox(
            spec.flow_id,
            image=self.image,
            profile=spec.sandbox_profile,
        )
        health = self.engine.health_check(sandbox.container_id, spec.executable)
        health_trace = {
            "available": health.available,
            "executable": health.executable,
            "resolved_path": health.resolved_path,
            "version": health.version,
            "error_code": health.error_code,
        }
        trace = {
            "backend_id": self.backend_id,
            "flow_id": spec.flow_id,
            "sandbox_id": sandbox.container_id,
            "sandbox_name": sandbox.container_name,
            "image": sandbox.image,
            "profile": sandbox.profile,
            "tool_health": health_trace,
        }
        if not health.available:
            return BackendResult(
                status="unavailable",
                exit_code=None,
                backend_trace=trace,
                error_code=health.error_code or "tool_unavailable",
                error_message=health.error_message,
            )

        raw = self.engine.execute(sandbox.container_id, spec)
        stdout, stderr, truncated = _bounded_output(
            raw.stdout,
            raw.stderr,
            spec.output_limit_bytes,
        )
        return replace(
            raw,
            stdout=stdout,
            stderr=stderr,
            output_truncated=raw.output_truncated or truncated,
            backend_trace={**raw.backend_trace, **trace},
        )

    def remove_flow_sandbox(self, flow_id: str) -> bool:
        return self.engine.remove_flow_sandbox(flow_id)

    def _authorize_egress(self, spec: InvocationSpec) -> BackendResult | None:
        if not spec.egress_targets:
            return None
        if self.network_policy is None:
            if not self.require_network_policy:
                return None
            return BackendResult(
                status="rejected",
                exit_code=None,
                error_code="egress_policy_required",
                error_message="network execution requires the shared egress policy",
            )
        for target in spec.egress_targets:
            literal = None
            try:
                literal = str(ip_address(target))
            except ValueError:
                pass
            host = f"[{target}]" if literal and ":" in literal else target
            decision = self.network_policy.decide(
                EgressRequest(
                    flow_id=spec.flow_id,
                    task_id=spec.task_id,
                    action_id=spec.action_id,
                    backend_id=self.backend_id,
                    url=f"tcp://{host}/",
                    authorized_scope=spec.authorized_scope,
                    expected_peer=literal,
                )
            )
            if not decision.allowed:
                return BackendResult(
                    status="rejected",
                    exit_code=None,
                    error_code="egress_denied",
                    error_message=f"network target denied: {decision.reason_code}",
                    backend_trace={"backend_id": self.backend_id},
                )
        return None


def _bounded_output(
    stdout: bytes,
    stderr: bytes,
    limit: int,
) -> tuple[bytes, bytes, bool]:
    stdout_bytes = bytes(stdout)
    stderr_bytes = bytes(stderr)
    if len(stdout_bytes) + len(stderr_bytes) <= limit:
        return stdout_bytes, stderr_bytes, False
    bounded_stdout = stdout_bytes[:limit]
    remaining = max(0, limit - len(bounded_stdout))
    return bounded_stdout, stderr_bytes[:remaining], True
