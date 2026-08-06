"""Execution backend that persists structured invocations as durable jobs."""

from __future__ import annotations

from agent_core.execution.job_store import ExecutionJobStore
from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth


class PersistedJobBackend:
    backend_id = "persisted_job"

    def __init__(
        self,
        store: ExecutionJobStore,
        *,
        capability_id: str,
        timeout_seconds: int,
        available: bool = True,
    ) -> None:
        self.store = store
        self.capability_id = str(capability_id).strip()
        if not self.capability_id:
            raise ValueError("capability_id is required")
        self.timeout_seconds = int(timeout_seconds)
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.available = bool(available)

    def health_check(self, executable: str) -> ToolHealth:
        return ToolHealth(
            available=self.available,
            executable=str(executable),
            error_code="" if self.available else "job_backend_unavailable",
            error_message="" if self.available else "persisted job backend is unavailable",
        )

    def execute(self, spec: InvocationSpec) -> BackendResult:
        health = self.health_check(spec.executable)
        if not health.available:
            return BackendResult(
                status="unavailable",
                exit_code=None,
                error_code=health.error_code,
                error_message=health.error_message,
            )
        if spec.argv[0] != spec.executable:
            return BackendResult(
                status="rejected",
                exit_code=None,
                error_code="executable_argv_mismatch",
                error_message="argv executable does not match the authorized executable",
            )
        missing = [
            name
            for name, value in (
                ("lease_id", spec.lease_id),
                ("truth_version", spec.truth_version),
                ("fencing_token", spec.fencing_token),
                ("authorized_scope", spec.authorized_scope),
            )
            if value is None or value == "" or value == ()
        ]
        if missing:
            return BackendResult(
                status="rejected",
                exit_code=None,
                error_code="execution_identity_incomplete",
                error_message="missing persisted job identity: " + ", ".join(missing),
            )
        job = self.store.enqueue(
            {
                "flow_id": spec.flow_id,
                "task_id": spec.task_id,
                "action_id": spec.action_id,
                "lease_id": spec.lease_id,
                "fencing_token": spec.fencing_token,
                "truth_version": spec.truth_version,
                "authorized_scope": spec.authorized_scope,
                "capability_id": self.capability_id,
                "backend_kind": "persisted_job",
                "payload": {
                    "executable": spec.executable,
                    "argv": list(spec.argv),
                    "cwd": spec.cwd,
                    "timeout_seconds": spec.timeout_seconds,
                    "output_limit_bytes": spec.output_limit_bytes,
                    "environment": dict(spec.environment),
                    "sandbox_profile": spec.sandbox_profile,
                },
                "secret_refs": (),
            },
            timeout_seconds=self.timeout_seconds,
        )
        return BackendResult(
            status="queued",
            exit_code=None,
            backend_trace={
                "backend_id": self.backend_id,
                "job_id": job.job_id,
                "tool_call_id": job.job_id,
                "flow_id": job.flow_id,
                "status": job.status.value,
            },
        )
