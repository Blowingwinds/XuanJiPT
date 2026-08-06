from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_core.execution.job_store import (
    ExecutionJobStore,
    JobStatus,
    StaleFencingTokenError,
    StaleJobClaimError,
)
from agent_core.execution.job_worker import ExecutionJobWorker
from agent_core.flow.events import FlowEventBus, PersistentEventSink
from agent_core.flow.input import NaturalLanguageInputAdapter
from agent_core.flow.recovery import FlowRecovery
from agent_core.flow.service import FlowService
from agent_core.flow.store import FlowStore
from agent_core.flow.worker import FlowWorker
from tool_library.backends.job_backend import PersistedJobBackend
from tool_library.execution_models import InvocationSpec


NOW = datetime(2026, 7, 31, 9, 0, tzinfo=timezone.utc)


class MutableClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def _job(
    *,
    flow_id: str = "flow-001",
    action_id: str = "action-001",
    fencing_token: int = 7,
) -> dict:
    return {
        "flow_id": flow_id,
        "task_id": f"task-{flow_id}",
        "action_id": action_id,
        "lease_id": f"lease-{action_id}",
        "fencing_token": fencing_token,
        "truth_version": 3,
        "authorized_scope": ["192.0.2.10"],
        "capability_id": "nmap",
        "backend_kind": "persisted_job",
        "payload": {
            "recipe_id": "nmap_service_scan",
            "parameters": {"host": "192.0.2.10"},
        },
        "secret_refs": ["secret://flow-001/provider-token"],
    }


def _store(tmp_path: Path, clock: MutableClock) -> ExecutionJobStore:
    return ExecutionJobStore(tmp_path / "execution-jobs.sqlite", clock=clock)


def test_claim_is_exclusive_across_store_instances(tmp_path: Path) -> None:
    clock = MutableClock()
    first_store = _store(tmp_path, clock)
    second_store = _store(tmp_path, clock)
    queued = first_store.enqueue(_job(), timeout_seconds=120)

    first = first_store.claim("worker-one", lease_seconds=30)
    second = second_store.claim("worker-two", lease_seconds=30)

    assert first is not None and first.job_id == queued.job_id
    assert first.status is JobStatus.RUNNING
    assert first.claim_token
    assert second is None


def test_heartbeat_renews_claim_and_rejects_stale_claim_token(tmp_path: Path) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    store.enqueue(_job(), timeout_seconds=120)
    claimed = store.claim("worker-one", lease_seconds=10)
    assert claimed is not None
    original_expiry = claimed.claim_expires_at
    clock.advance(5)

    renewed = store.heartbeat(
        claimed.job_id,
        worker_id="worker-one",
        claim_token=claimed.claim_token,
        lease_seconds=20,
    )

    assert renewed.claim_expires_at > original_expiry
    with pytest.raises(StaleJobClaimError):
        store.heartbeat(
            claimed.job_id,
            worker_id="worker-one",
            claim_token="stale-token",
            lease_seconds=20,
        )


def test_completion_requires_current_claim_and_action_fencing_token(
    tmp_path: Path,
) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    store.enqueue(_job(fencing_token=11), timeout_seconds=120)
    claimed = store.claim("worker-one", lease_seconds=30)
    assert claimed is not None

    with pytest.raises(StaleFencingTokenError):
        store.complete(
            claimed.job_id,
            worker_id="worker-one",
            claim_token=claimed.claim_token,
            fencing_token=10,
            result_summary={"hosts": 1},
            evidence_refs=["sha256:evidence"],
        )

    completed = store.complete(
        claimed.job_id,
        worker_id="worker-one",
        claim_token=claimed.claim_token,
        fencing_token=11,
        result_summary={"hosts": 1},
        evidence_refs=["sha256:evidence"],
    )
    assert completed.status is JobStatus.SUCCEEDED
    assert completed.result_summary == {"hosts": 1}
    assert completed.evidence_refs == ("sha256:evidence",)


def test_stale_recovery_requeues_work_but_expired_timeout_is_escalated(
    tmp_path: Path,
) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    recoverable = store.enqueue(
        _job(action_id="recoverable"),
        timeout_seconds=120,
    )
    timed = store.enqueue(_job(action_id="timed"), timeout_seconds=5)
    first = store.claim("worker-one", lease_seconds=2)
    second = store.claim("worker-two", lease_seconds=30)
    assert first is not None and second is not None
    clock.advance(6)

    recovered = store.recover_stale()

    assert store.get(recoverable.job_id).status is JobStatus.QUEUED
    assert store.get(recoverable.job_id).claim_token == ""
    assert store.get(timed.job_id).status is JobStatus.TIMED_OUT
    assert {job.job_id for job in recovered} == {recoverable.job_id, timed.job_id}


def test_claim_limits_are_enforced_globally_and_per_flow(tmp_path: Path) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    store.enqueue(_job(flow_id="flow-001", action_id="one"), timeout_seconds=120)
    store.enqueue(_job(flow_id="flow-001", action_id="two"), timeout_seconds=120)
    store.enqueue(_job(flow_id="flow-002", action_id="three"), timeout_seconds=120)

    first = store.claim(
        "worker-one",
        lease_seconds=30,
        max_running_total=2,
        max_running_per_flow=1,
    )
    second = store.claim(
        "worker-two",
        lease_seconds=30,
        max_running_total=2,
        max_running_per_flow=1,
    )
    third = store.claim(
        "worker-three",
        lease_seconds=30,
        max_running_total=2,
        max_running_per_flow=1,
    )

    assert first is not None and first.flow_id == "flow-001"
    assert second is not None and second.flow_id == "flow-002"
    assert third is None


def test_job_payload_rejects_plaintext_secret_fields(tmp_path: Path) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    unsafe = _job()
    unsafe["payload"] = {"password": "plaintext"}
    with pytest.raises(ValueError, match="plaintext secrets"):
        store.enqueue(unsafe, timeout_seconds=120)

    invalid_ref = _job()
    invalid_ref["secret_refs"] = ["plaintext-token"]
    with pytest.raises(ValueError, match="secret reference"):
        store.enqueue(invalid_ref, timeout_seconds=120)


class CancellingExecutor:
    def __init__(self) -> None:
        self.cancelled: list[str] = []
        self.executed: list[str] = []

    def execute(self, job, control):
        self.executed.append(job.job_id)
        control.heartbeat()
        return {
            "status": "success",
            "summary": {"completed": True},
            "evidence_refs": ["sha256:job-evidence"],
        }

    def cancel(self, job) -> None:
        self.cancelled.append(job.job_id)


def test_job_worker_completes_cooperatively_and_kills_cancelled_jobs(
    tmp_path: Path,
) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    executor = CancellingExecutor()
    worker = ExecutionJobWorker(
        store,
        executor,
        worker_id="job-worker",
        claim_seconds=30,
        max_concurrency=2,
        max_concurrency_per_flow=1,
    )
    completed = store.enqueue(_job(action_id="complete"), timeout_seconds=120)

    result = worker.run_once()

    assert result is not None and result.status is JobStatus.SUCCEEDED
    assert store.get(completed.job_id).evidence_refs == ("sha256:job-evidence",)

    running = store.enqueue(_job(action_id="cancel"), timeout_seconds=120)
    claimed = store.claim("other-worker", lease_seconds=30)
    assert claimed is not None and claimed.job_id == running.job_id
    cancelled = worker.cancel_flow("flow-001", reason="flow_stopped")

    assert running.job_id in executor.cancelled
    assert store.get(running.job_id).status is JobStatus.CANCELLED
    assert {job.job_id for job in cancelled} == {running.job_id}


def test_persisted_job_backend_enqueues_complete_execution_identity(
    tmp_path: Path,
) -> None:
    clock = MutableClock()
    store = _store(tmp_path, clock)
    backend = PersistedJobBackend(store, capability_id="nmap", timeout_seconds=60)
    spec = InvocationSpec(
        executable="nmap",
        argv=("nmap", "-Pn", "--", "192.0.2.10"),
        flow_id="flow-001",
        task_id="task-001",
        action_id="action-001",
        lease_id="lease-001",
        truth_version=3,
        fencing_token=7,
        authorized_scope=("192.0.2.10",),
    )

    result = backend.execute(spec)
    job = store.get(result.backend_trace["job_id"])

    assert result.status == "queued"
    assert result.backend_trace["tool_call_id"] == job.job_id
    assert (job.flow_id, job.task_id, job.action_id) == (
        "flow-001",
        "task-001",
        "action-001",
    )
    assert (job.lease_id, job.truth_version, job.fencing_token) == (
        "lease-001",
        3,
        7,
    )
    assert job.authorized_scope == ("192.0.2.10",)


class Analyzer:
    def analyze(self, raw_text: str) -> dict:
        return {
            "intent_class": "penetration_test",
            "assessment_intent": "web_security_assessment",
            "requires_target": False,
            "extracted_targets": ["example.test"],
            "constraints": {},
            "reason": "explicit target",
            "language": "en",
            "title": "Assessment",
            "scope_quality": "explicit",
        }


class NoopRunner:
    def invoke_task(self, request):
        return {"terminal_status": "finished"}

    def inspect(self, thread_id):
        return {}

    def resume_task(self, context, decisions):
        return {"terminal_status": "finished"}


def test_stop_flow_cancels_jobs_without_deleting_evidence(tmp_path: Path) -> None:
    clock = MutableClock()
    jobs = _store(tmp_path, clock)
    executor = CancellingExecutor()
    job_worker = ExecutionJobWorker(jobs, executor, worker_id="jobs")
    flow_store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(flow_store)
    sink = PersistentEventSink(flow_store, bus)
    handoff = FlowWorker(
        flow_store,
        NoopRunner(),
        event_sink=sink,
        execution_job_worker=job_worker,
    )
    service = FlowService(
        flow_store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=handoff,
    )
    handoff.bind_service(service)
    evidence_file = tmp_path / "evidence.blob"
    evidence_file.write_bytes(b"encrypted evidence")
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-for-stop",
        )
        queued = jobs.enqueue(
            _job(flow_id=created.flow_id, action_id="long-job"),
            timeout_seconds=120,
        )
        claimed = jobs.claim("external-worker", lease_seconds=30)
        assert claimed is not None

        service.stop(created.flow_id, reason="operator stop")

        assert jobs.get(queued.job_id).status is JobStatus.CANCELLED
        assert queued.job_id in executor.cancelled
        assert evidence_file.read_bytes() == b"encrypted evidence"
    finally:
        bus.close()
        flow_store.close()


def test_flow_recovery_reconciles_stale_execution_jobs(tmp_path: Path) -> None:
    class JobRecovery:
        def __init__(self) -> None:
            self.calls = 0

        def recover_stale(self):
            self.calls += 1
            return ()

    class Checkpoints:
        def inspect(self, thread_id):
            return {}

    class Worker:
        def run_task(self, task_id):
            return None

    jobs = JobRecovery()
    flow_store = FlowStore(tmp_path / "flow.sqlite")
    try:
        FlowRecovery(
            flow_store,
            Checkpoints(),
            Worker(),
            execution_jobs=jobs,
        ).recover()
        assert jobs.calls == 1
    finally:
        flow_store.close()
