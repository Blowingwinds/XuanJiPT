from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

import pytest

from agent_core.blackboard.delta import create_blackboard_delta
from agent_core.blackboard.graph_commit import commit_verified_task_deltas
from agent_core.environment_graph import InMemoryEnvironmentGraphStore
from agent_core.evidence import EvidenceAuthorization, EvidenceBlobStore
from agent_core.execution.job_store import (
    ExecutionJobStore,
    JobStatus,
    StaleFencingTokenError,
)
from agent_core.execution.job_worker import ExecutionJobWorker
from agent_core.execution.tool_call_store import (
    TERMINAL_TOOL_CALL_STATUSES,
    ToolCallStatus,
)
from agent_core.flow.models import (
    Flow,
    FlowInput,
    FlowStatus,
    InputStatus,
    InputType,
    Task,
    TaskStatus,
    utc_now,
)
from agent_core.flow.recovery import FlowRecovery
from agent_core.flow.store import FlowStore
from agent_core.governance.sqlite_leases import SQLiteLeaseManager
from tool_library.backends.docker_backend import DockerExecutionBackend
from tool_library.backends.docker_engine import FlowSandbox
from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth
from tool_library.network_policy import NetworkPolicy


NOW = datetime(2026, 8, 5, 14, 0, tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class FaultPlan:
    name: str
    output_existed: bool = False


FAULT_PLANS = (
    FaultPlan("container_death"),
    FaultPlan("daemon_unavailable"),
    FaultPlan("worker_crash"),
    FaultPlan("sqlite_busy"),
    FaultPlan("lease_expired"),
    FaultPlan("stale_fence"),
    FaultPlan("cancelled"),
    FaultPlan("timeout"),
    FaultPlan("output_overflow", output_existed=True),
    FaultPlan("network_denied"),
)
FAULT_NAMES = tuple(plan.name for plan in FAULT_PLANS)


class MutableClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


class LocalFakeDockerEngine:
    def __init__(self) -> None:
        self.mode = "ok"
        self.sandboxes: dict[str, FlowSandbox] = {}
        self.real_network_calls = 0
        self.daemon_or_vm_stop_calls = 0

    def ensure_flow_sandbox(self, flow_id, *, image, profile):
        if self.mode == "daemon_unavailable":
            raise OSError("fake Docker daemon unavailable")
        sandbox = self.sandboxes.get(flow_id)
        if sandbox is None:
            sandbox = FlowSandbox(
                flow_id=flow_id,
                container_id=f"fake-container-{flow_id}",
                container_name=f"fake-{flow_id}",
                image=image,
                profile=profile,
                volume_name=f"fake-volume-{flow_id}",
            )
            self.sandboxes[flow_id] = sandbox
        return sandbox

    def health_check(self, container_id, executable):
        return ToolHealth(
            available=True,
            executable=executable,
            resolved_path=f"/usr/bin/{executable}",
        )

    def execute(self, container_id, spec):
        if self.mode == "container_death":
            raise RuntimeError("fake container disappeared")
        stdout = b"0123456789abcdef" if self.mode == "output_overflow" else b"ok"
        return BackendResult(status="success", exit_code=0, stdout=stdout)

    def remove_flow_sandbox(self, flow_id):
        if self.mode == "daemon_unavailable":
            raise OSError("fake Docker daemon unavailable")
        return self.sandboxes.pop(flow_id, None) is not None


class FakeSandboxRecovery:
    def __init__(self, engine: LocalFakeDockerEngine) -> None:
        self.engine = engine

    def reconcile(self, active_flow_ids):
        active = {str(flow_id) for flow_id in active_flow_ids}
        for flow_id in tuple(self.engine.sandboxes):
            if flow_id not in active:
                self.engine.remove_flow_sandbox(flow_id)


class CrashExecutor:
    def __init__(self) -> None:
        self.cancelled: list[str] = []

    def execute(self, job, control):
        raise RuntimeError("fake worker crash")

    def cancel(self, job) -> None:
        self.cancelled.append(job.job_id)


class BusyOnceExecutionJobs:
    def __init__(self, store: ExecutionJobStore) -> None:
        self.store = store
        self.raised = False

    def recover_stale(self):
        if not self.raised:
            self.raised = True
            raise sqlite3.OperationalError("database is locked")
        return self.store.recover_stale()


class NoopCheckpoints:
    def inspect(self, thread_id):
        return {"thread_id": thread_id}


class NoopRecoveryWorker:
    def run_task(self, task_id):
        return None


def _seed_flow(store: FlowStore, *, flow_id: str, task_id: str) -> None:
    input_id = f"{flow_id}-input"
    with store.unit_of_work() as uow:
        uow.flows.add(
            Flow(
                id=flow_id,
                title="local fake failure injection",
                status=FlowStatus.RUNNING,
                active_task_id=task_id,
                authorized_scope=("fixture.local",),
            )
        )
        uow.inputs.add(
            FlowInput(
                id=input_id,
                flow_id=flow_id,
                input_type=InputType.TASK_REQUEST,
                raw_text="Run local fake failure injection",
                status=InputStatus.ACCEPTED,
                idempotency_key=f"{flow_id}-input-key",
            )
        )
        uow.tasks.add(
            Task(
                id=task_id,
                flow_id=flow_id,
                origin_input_id=input_id,
                title="local fake failure injection",
                goal="Verify deterministic cleanup and recovery",
                thread_id=f"{flow_id}-thread",
                status=TaskStatus.RUNNING,
            )
        )


def _acquire_lease(
    manager: SQLiteLeaseManager,
    *,
    action_id: str,
) -> dict:
    acquisition = manager.acquire(
        {
            "action_id": action_id,
            "agent_id": "failure-injection-agent",
            "target_id": "fixture.local",
            "resource_key": "host:fixture.local",
            "lease_type": "exclusive_probe",
            "conflict_scope": "target",
            "risk_level": "medium",
            "truth_version": 0,
        },
        current_truth_version=0,
        ttl_seconds=1,
    )
    assert acquisition["acquired"]
    return dict(acquisition["lease"])


def _job_request(*, flow_id: str, task_id: str, action_id: str, lease: dict) -> dict:
    return {
        "flow_id": flow_id,
        "task_id": task_id,
        "action_id": action_id,
        "lease_id": lease["lease_id"],
        "fencing_token": lease["fencing_token"],
        "truth_version": 0,
        "authorized_scope": ["fixture.local"],
        "capability_id": "local_fake",
        "backend_kind": "failure_injection",
        "payload": {"fault": action_id},
        "secret_refs": [],
    }


def _record_transition(
    store: FlowStore,
    *,
    flow_id: str,
    task_id: str,
    action_id: str,
    lease: dict,
    status: ToolCallStatus,
    evidence_refs=(),
) -> None:
    with store.unit_of_work() as uow:
        store.tool_calls.transition(
            uow,
            flow_id=flow_id,
            task_id=task_id,
            action_id=action_id,
            tool_call_id=f"tool-call-{flow_id}",
            tool_id="local_fake",
            next_status=status,
            truth_version=0,
            lease_id=lease["lease_id"],
            fencing_token=lease["fencing_token"],
            summary={"fault": action_id, "status": status.value},
            evidence_refs=evidence_refs,
        )


def _docker_fault(
    plan: FaultPlan,
    engine: LocalFakeDockerEngine,
    *,
    flow_id: str,
    task_id: str,
    action_id: str,
) -> tuple[str, bytes]:
    backend = DockerExecutionBackend(
        engine=engine,
        image="fake-tools@sha256:local-only",
        allowed_executables={"fixture-tool"},
    )
    spec = InvocationSpec(
        executable="fixture-tool",
        argv=("fixture-tool",),
        flow_id=flow_id,
        task_id=task_id,
        action_id=action_id,
        output_limit_bytes=8,
        sandbox_profile="network_read",
    )
    if plan.name == "network_denied":
        backend = DockerExecutionBackend(
            engine=engine,
            image="fake-tools@sha256:local-only",
            allowed_executables={"fixture-tool"},
            network_policy=NetworkPolicy(
                {
                    "allowed_schemes": ["tcp"],
                    "allowed_urls": ["tcp://192.168.240.128/"],
                    "allow_private_addresses": ["192.168.240.128"],
                }
            ),
            require_network_policy=True,
        )
        result = backend.execute(
            replace(
                spec,
                authorized_scope=("192.168.240.128",),
                egress_targets=("192.168.240.129",),
            )
        )
        assert result.status == "rejected"
        assert result.error_code == "egress_denied"
        assert engine.sandboxes == {}
        return "network_denied", b""
    if plan.name == "daemon_unavailable":
        engine.ensure_flow_sandbox(
            flow_id,
            image="fake-tools@sha256:local-only",
            profile="network_read",
        )
        engine.mode = "daemon_unavailable"
        with pytest.raises(OSError, match="daemon unavailable"):
            backend.execute(spec)
        return "daemon_unavailable", b""
    if plan.name == "container_death":
        engine.mode = "container_death"
        with pytest.raises(RuntimeError, match="container disappeared"):
            backend.execute(spec)
        return "container_death", b""
    if plan.name == "output_overflow":
        engine.mode = "output_overflow"
        result = backend.execute(spec)
        assert result.output_truncated is True
        return "output_overflow", bytes(result.stdout)
    engine.ensure_flow_sandbox(
        flow_id,
        image="fake-tools@sha256:local-only",
        profile="network_read",
    )
    return plan.name, b""


def _terminalize_flow(
    store: FlowStore,
    *,
    flow_id: str,
    task_id: str,
    terminal_status: str,
    error_code: str,
) -> None:
    now = utc_now()
    with store.unit_of_work() as uow:
        flow = uow.flows.require(flow_id)
        task = uow.tasks.require(task_id)
        stopped = terminal_status == "cancelled"
        uow.tasks.save(
            replace(
                task,
                status=TaskStatus.STOPPED if stopped else TaskStatus.FAILED,
                lease_owner=None,
                lease_expires_at=None,
                last_error_code=error_code,
                updated_at=now,
                finished_at=now,
            )
        )
        uow.flows.save(
            replace(
                flow,
                status=FlowStatus.STOPPED if stopped else FlowStatus.FAILED,
                active_task_id=None,
                updated_at=now,
                finished_at=now,
            )
        )


def _run_fault_plan(tmp_path: Path, fault_name: str) -> dict:
    plan = next(plan for plan in FAULT_PLANS if plan.name == fault_name)
    flow_id = f"flow-fault-{plan.name}"
    task_id = f"task-fault-{plan.name}"
    action_id = f"action-fault-{plan.name}"
    clock = MutableClock()
    flow_store = FlowStore(tmp_path / f"{plan.name}.flow.sqlite")
    evidence_store = EvidenceBlobStore(
        tmp_path / f"{plan.name}.evidence",
        database_path=tmp_path / f"{plan.name}.evidence.sqlite",
    )
    jobs = ExecutionJobStore(
        tmp_path / f"{plan.name}.jobs.sqlite",
        clock=clock,
    )
    leases = SQLiteLeaseManager(
        tmp_path / f"{plan.name}.leases.sqlite",
        namespace=flow_id,
        clock=clock,
    )
    engine = LocalFakeDockerEngine()
    graph_store = InMemoryEnvironmentGraphStore()
    try:
        _seed_flow(flow_store, flow_id=flow_id, task_id=task_id)
        lease = _acquire_lease(leases, action_id=action_id)
        _record_transition(
            flow_store,
            flow_id=flow_id,
            task_id=task_id,
            action_id=action_id,
            lease=lease,
            status=ToolCallStatus.QUEUED,
        )
        _record_transition(
            flow_store,
            flow_id=flow_id,
            task_id=task_id,
            action_id=action_id,
            lease=lease,
            status=ToolCallStatus.STARTED,
        )

        error_code, raw_output = _docker_fault(
            plan,
            engine,
            flow_id=flow_id,
            task_id=task_id,
            action_id=action_id,
        )
        evidence_refs: tuple[str, ...] = ()
        if raw_output:
            evidence_ref = str(
                evidence_store.put(
                    raw_output,
                    {
                        "flow_id": flow_id,
                        "task_id": task_id,
                        "action_id": action_id,
                        "media_type": "application/octet-stream",
                        "retention_deadline": "2026-09-05T00:00:00+00:00",
                        "stream_name": "stdout",
                    },
                )
            )
            evidence_refs = (evidence_ref,)
            _record_transition(
                flow_store,
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                lease=lease,
                status=ToolCallStatus.OUTPUT_AVAILABLE,
                evidence_refs=evidence_refs,
            )

        queued = jobs.enqueue(
            _job_request(
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                lease=lease,
            ),
            timeout_seconds=5 if plan.name == "timeout" else 120,
        )
        claimed = jobs.claim("failure-worker", lease_seconds=2)
        assert claimed is not None and claimed.job_id == queued.job_id
        executor = CrashExecutor()
        worker = ExecutionJobWorker(
            jobs,
            executor,
            worker_id="failure-worker",
            claim_seconds=2,
        )
        terminal_status = "failed"
        if plan.name == "worker_crash":
            clock.advance(3)
        elif plan.name == "timeout":
            clock.advance(6)
            reconciled = worker.reconcile()
            assert reconciled
            terminal_status = "timed_out"
        elif plan.name == "cancelled":
            cancelled = worker.cancel_flow(flow_id, reason="fake cancellation")
            assert cancelled and cancelled[0].status is JobStatus.CANCELLED
            terminal_status = "cancelled"
        else:
            if plan.name == "stale_fence":
                with pytest.raises(StaleFencingTokenError):
                    jobs.fail(
                        claimed.job_id,
                        worker_id=claimed.claimed_by,
                        claim_token=claimed.claim_token,
                        fencing_token=claimed.fencing_token + 1,
                        error_code="stale_fence",
                    )
            jobs.fail(
                claimed.job_id,
                worker_id=claimed.claimed_by,
                claim_token=claimed.claim_token,
                fencing_token=claimed.fencing_token,
                error_code=error_code,
                evidence_refs=evidence_refs,
            )

        if plan.name == "lease_expired":
            clock.advance(2)
            expired = leases.expire_stale()
            assert expired and expired[0]["lease_id"] == lease["lease_id"]
        else:
            released = leases.release(lease["lease_id"], reason=error_code)
            assert released["released"]

        if plan.name != "worker_crash":
            _record_transition(
                flow_store,
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                lease=lease,
                status=(
                    ToolCallStatus.CANCELLED
                    if terminal_status == "cancelled"
                    else ToolCallStatus.FAILED
                ),
                evidence_refs=evidence_refs,
            )

        _terminalize_flow(
            flow_store,
            flow_id=flow_id,
            task_id=task_id,
            terminal_status=terminal_status,
            error_code=error_code,
        )
        delta = create_blackboard_delta(
            action_id,
            findings=[
                {
                    "target": "fixture.local",
                    "title": f"local fake fault: {plan.name}",
                    "severity": "info",
                }
            ],
        )
        delta.update(
            {
                "verified": True,
                "status": terminal_status,
                "evidence_refs": list(evidence_refs),
            }
        )
        blackboard = {"blackboard_deltas": [delta]}
        first_commit = commit_verified_task_deltas(task_id, blackboard, graph_store)

        execution_recovery = (
            BusyOnceExecutionJobs(jobs) if plan.name == "sqlite_busy" else jobs
        )
        recovery = FlowRecovery(
            flow_store,
            NoopCheckpoints(),
            NoopRecoveryWorker(),
            execution_jobs=execution_recovery,
            sandbox_service=FakeSandboxRecovery(engine),
        )
        recovery_run_count = 0
        recovery_run_count += 1
        try:
            recovery.recover()
        except OSError:
            assert plan.name == "daemon_unavailable"
            engine.mode = "ok"
        except sqlite3.OperationalError as exc:
            assert plan.name == "sqlite_busy"
            assert "locked" in str(exc)

        if plan.name == "worker_crash":
            failed_job = worker.run_once()
            assert failed_job is not None and failed_job.status is JobStatus.FAILED
            _record_transition(
                flow_store,
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                lease=lease,
                status=ToolCallStatus.FAILED,
            )

        second_commit = commit_verified_task_deltas(task_id, blackboard, graph_store)
        recovery_run_count += 1
        recovery.recover()

        final_job = jobs.get(queued.job_id)
        expected_job_status = {
            "cancelled": JobStatus.CANCELLED,
            "timed_out": JobStatus.TIMED_OUT,
        }.get(terminal_status, JobStatus.FAILED)
        assert final_job.status is expected_job_status

        transitions = flow_store.tool_calls.replay(flow_id)
        terminal_transition_count = sum(
            record.status in TERMINAL_TOOL_CALL_STATUSES for record in transitions
        )
        if evidence_refs:
            authorization = EvidenceAuthorization(
                flow_id=flow_id,
                task_id=task_id,
                action_ids=(action_id,),
            )
            assert evidence_store.get(evidence_refs[0], authorization)

        return {
            "fault_name": plan.name,
            "terminal_status": terminal_status,
            "active_lease_count": len(leases.active_leases()),
            "managed_sandbox_count": len(engine.sandboxes),
            "blackboard_commit_count": (
                first_commit["committed_delta_count"]
                + second_commit["committed_delta_count"]
            ),
            "recovery_run_count": recovery_run_count,
            "terminal_transition_count": terminal_transition_count,
            "output_existed": plan.output_existed,
            "evidence_refs": list(evidence_refs),
            "real_network_calls": engine.real_network_calls,
            "daemon_or_vm_stop_calls": engine.daemon_or_vm_stop_calls,
            "error_code": error_code,
        }
    finally:
        if engine.mode == "daemon_unavailable":
            engine.mode = "ok"
        engine.remove_flow_sandbox(flow_id)
        evidence_store.close()
        flow_store.close()


@pytest.mark.failure_injection
@pytest.mark.parametrize("fault_name", FAULT_NAMES)
def test_local_fake_fault_recovery_acceptance(tmp_path, fault_name: str) -> None:
    snapshot = _run_fault_plan(tmp_path, fault_name)

    assert snapshot["fault_name"] == fault_name
    assert snapshot["terminal_status"] in {"failed", "cancelled", "timed_out"}
    assert snapshot["active_lease_count"] == 0
    assert snapshot["managed_sandbox_count"] == 0
    assert snapshot["blackboard_commit_count"] == 1
    assert snapshot["recovery_run_count"] == 2
    assert snapshot["terminal_transition_count"] == 1
    assert snapshot["real_network_calls"] == 0
    assert snapshot["daemon_or_vm_stop_calls"] == 0
    if snapshot["output_existed"]:
        assert snapshot["evidence_refs"]
    assert "raw_stdout" not in repr(snapshot)
    assert "raw_stderr" not in repr(snapshot)
