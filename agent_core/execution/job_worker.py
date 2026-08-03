"""Bounded worker and cooperative control for persisted execution jobs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .job_store import ExecutionJob, ExecutionJobStore, JobStatus


class JobExecutor(Protocol):
    def execute(
        self,
        job: ExecutionJob,
        control: "ExecutionJobControl",
    ) -> Mapping[str, Any]:
        ...

    def cancel(self, job: ExecutionJob) -> None:
        ...


@dataclass(slots=True)
class ExecutionJobControl:
    store: ExecutionJobStore
    job: ExecutionJob
    claim_seconds: int

    def heartbeat(self) -> ExecutionJob:
        self.job = self.store.heartbeat(
            self.job.job_id,
            worker_id=self.job.claimed_by,
            claim_token=self.job.claim_token,
            lease_seconds=self.claim_seconds,
        )
        return self.job

    def cancel_requested(self) -> bool:
        return self.store.get(self.job.job_id).status is JobStatus.CANCEL_REQUESTED


class ExecutionJobWorker:
    def __init__(
        self,
        store: ExecutionJobStore,
        executor: JobExecutor,
        *,
        worker_id: str,
        claim_seconds: int = 30,
        max_concurrency: int = 4,
        max_concurrency_per_flow: int = 1,
    ) -> None:
        self.store = store
        self.executor = executor
        self.worker_id = str(worker_id).strip()
        if not self.worker_id:
            raise ValueError("worker_id is required")
        self.claim_seconds = _positive(claim_seconds, "claim_seconds")
        self.max_concurrency = _positive(max_concurrency, "max_concurrency")
        self.max_concurrency_per_flow = _positive(
            max_concurrency_per_flow,
            "max_concurrency_per_flow",
        )

    def run_once(self) -> ExecutionJob | None:
        job = self.store.claim(
            self.worker_id,
            lease_seconds=self.claim_seconds,
            max_running_total=self.max_concurrency,
            max_running_per_flow=self.max_concurrency_per_flow,
        )
        if job is None:
            return None
        control = ExecutionJobControl(self.store, job, self.claim_seconds)
        try:
            outcome = dict(self.executor.execute(job, control))
        except Exception as exc:
            current = self.store.get(job.job_id)
            if current.status is JobStatus.CANCEL_REQUESTED:
                self.executor.cancel(current)
                return self.store.acknowledge_cancel(
                    current.job_id,
                    worker_id=current.claimed_by,
                    claim_token=current.claim_token,
                )
            return self.store.fail(
                current.job_id,
                worker_id=current.claimed_by,
                claim_token=current.claim_token,
                fencing_token=current.fencing_token,
                error_code="job_executor_error",
                error_message=type(exc).__name__,
            )

        current = self.store.get(job.job_id)
        if current.status is JobStatus.CANCEL_REQUESTED:
            self.executor.cancel(current)
            return self.store.acknowledge_cancel(
                current.job_id,
                worker_id=current.claimed_by,
                claim_token=current.claim_token,
            )
        status = str(outcome.get("status") or "failed").casefold()
        summary = outcome.get("summary") or {}
        evidence_refs = outcome.get("evidence_refs") or ()
        if status == "success":
            return self.store.complete(
                current.job_id,
                worker_id=current.claimed_by,
                claim_token=current.claim_token,
                fencing_token=current.fencing_token,
                result_summary=summary,
                evidence_refs=evidence_refs,
            )
        return self.store.fail(
            current.job_id,
            worker_id=current.claimed_by,
            claim_token=current.claim_token,
            fencing_token=current.fencing_token,
            error_code=str(outcome.get("error_code") or "job_execution_failed"),
            error_message=str(outcome.get("error_message") or ""),
            result_summary=summary,
            evidence_refs=evidence_refs,
        )

    def cancel_flow(
        self,
        flow_id: str,
        *,
        reason: str,
    ) -> tuple[ExecutionJob, ...]:
        requested = self.store.cancel_flow(flow_id, reason=reason)
        cancelled: list[ExecutionJob] = []
        for job in requested:
            if job.status is JobStatus.CANCEL_REQUESTED:
                self.executor.cancel(job)
                job = self.store.acknowledge_cancel(
                    job.job_id,
                    worker_id=job.claimed_by,
                    claim_token=job.claim_token,
                )
            cancelled.append(job)
        return tuple(cancelled)

    def reconcile(self) -> tuple[ExecutionJob, ...]:
        changed: list[ExecutionJob] = []
        for job in self.store.escalate_timeouts():
            if job.status is JobStatus.CANCEL_REQUESTED:
                self.executor.cancel(job)
                job = self.store.mark_timed_out(
                    job.job_id,
                    worker_id=job.claimed_by,
                    claim_token=job.claim_token,
                )
            changed.append(job)
        changed.extend(self.store.recover_stale())
        return tuple(changed)


def _positive(value: int, name: str) -> int:
    normalized = int(value)
    if isinstance(value, bool) or normalized <= 0:
        raise ValueError(f"{name} must be positive")
    return normalized
