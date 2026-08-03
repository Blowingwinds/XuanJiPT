"""Deterministic restart reconciliation for durable Flow state."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Protocol

from .checkpoint import CheckpointCorruptError, CheckpointNotFoundError
from .events import PersistentEventSink
from .models import (
    Flow,
    FlowStatus,
    InputStatus,
    NewFlowEvent,
    RecoveryReport,
    Task,
    TaskStatus,
    utc_now,
)
from .store import FlowStore, UnitOfWork


class CheckpointInspector(Protocol):
    def inspect(self, thread_id: str) -> Any:
        ...


class RecoveryWorker(Protocol):
    def run_task(self, task_id: str) -> Any:
        ...


class ExecutionJobRecovery(Protocol):
    def recover_stale(self) -> Any:
        ...


class SandboxRecovery(Protocol):
    def reconcile(self, active_flow_ids) -> Any:
        ...


class FlowRecovery:
    def __init__(
        self,
        store: FlowStore,
        checkpoint_manager: CheckpointInspector,
        worker: RecoveryWorker,
        *,
        event_sink: PersistentEventSink | None = None,
        execution_jobs: ExecutionJobRecovery | None = None,
        sandbox_service: SandboxRecovery | None = None,
    ) -> None:
        self.store = store
        self.checkpoint_manager = checkpoint_manager
        self.worker = worker
        self.event_sink = event_sink
        self.execution_jobs = execution_jobs
        self.sandbox_service = sandbox_service

    def recover(self) -> RecoveryReport:
        if self.execution_jobs is not None:
            self.execution_jobs.recover_stale()
        with self.store.unit_of_work() as uow:
            flows = uow.flows.list_all()
            tasks = [
                task
                for flow in flows
                for task in uow.tasks.list_for_flow(flow.id)
            ]
            processing_inputs = [
                item
                for item in uow.inputs.list_all()
                if item.status is InputStatus.PROCESSING
            ]

        if self.sandbox_service is not None:
            self.sandbox_service.reconcile(
                flow.id
                for flow in flows
                if flow.status
                not in {FlowStatus.STOPPED, FlowStatus.FINISHED, FlowStatus.FAILED}
            )

        requeued: list[str] = []
        for flow_input in processing_inputs:
            if self._requeue_orphan(flow_input.flow_id, flow_input.id):
                requeued.append(flow_input.id)

        resumed: list[str] = []
        preserved_waiting: list[str] = []
        failed: list[str] = []
        unchanged: list[str] = []
        for snapshot in tasks:
            with self.store.unit_of_work() as uow:
                task = uow.tasks.require(snapshot.id)
                flow = uow.flows.require(task.flow_id)
                pending_approval = uow.approvals.pending_for_flow(flow.id)

            if task.status is TaskStatus.WAITING_APPROVAL:
                if pending_approval is not None and pending_approval.task_id == task.id:
                    preserved_waiting.append(task.id)
                else:
                    unchanged.append(task.id)
                continue
            if task.status in {TaskStatus.WAITING_INPUT, TaskStatus.STOPPING}:
                preserved_waiting.append(task.id)
                continue
            if task.status not in {
                TaskStatus.CREATED,
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
            }:
                continue
            if _lease_is_live(task):
                unchanged.append(task.id)
                continue

            if task.status is TaskStatus.RUNNING:
                try:
                    self.checkpoint_manager.inspect(task.thread_id)
                except CheckpointNotFoundError:
                    if self._fail_checkpoint(task.id, "checkpoint_missing"):
                        failed.append(task.id)
                    continue
                except CheckpointCorruptError:
                    if self._fail_checkpoint(task.id, "checkpoint_corrupt"):
                        failed.append(task.id)
                    continue

            try:
                result = self.worker.run_task(task.id)
            except Exception:
                with self.store.unit_of_work() as uow:
                    current = uow.tasks.require(task.id)
                if current.status is TaskStatus.FAILED:
                    failed.append(task.id)
                else:
                    unchanged.append(task.id)
                continue
            if result is None:
                unchanged.append(task.id)
            else:
                resumed.append(task.id)

        return RecoveryReport(
            resumed=tuple(resumed),
            preserved_waiting=tuple(preserved_waiting),
            requeued=tuple(requeued),
            failed=tuple(failed),
            unchanged=tuple(unchanged),
        )

    def _requeue_orphan(self, flow_id: str, input_id: str) -> bool:
        with self.store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            flow_input = uow.inputs.require(input_id)
            if flow_input.status is not InputStatus.PROCESSING:
                return False
            if uow.tasks.active_for_flow(flow.id) is not None:
                return False
            queue_sequence = flow_input.queue_sequence
            if queue_sequence <= 0:
                queue_sequence = uow.inputs.next_queue_sequence(flow.id)
            restored = replace(
                flow_input,
                status=InputStatus.QUEUED,
                queue_sequence=queue_sequence,
            )
            uow.inputs.save(restored)
            now = utc_now()
            waiting_flow = flow
            if flow.status not in {
                FlowStatus.FAILED,
                FlowStatus.STOPPED,
                FlowStatus.STOPPING,
            }:
                waiting_flow = replace(
                    flow,
                    status=FlowStatus.WAITING_INPUT,
                    active_task_id=None,
                    updated_at=now,
                    finished_at=None,
                )
            waiting_flow = self._record_events(
                uow,
                waiting_flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=flow_input.id,
                        event_type="input.queued",
                        source="flow_recovery",
                        payload={
                            "queue_sequence": restored.queue_sequence,
                            "reason": "orphan_processing_input",
                        },
                    ),
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=flow_input.id,
                        event_type="flow.recovered",
                        source="flow_recovery",
                        payload={
                            "correction": "input_requeued",
                            "input_id": flow_input.id,
                        },
                    ),
                ),
            )
        self._publish(uow)
        return True

    def _fail_checkpoint(self, task_id: str, error_code: str) -> bool:
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            if task.status is not TaskStatus.RUNNING:
                return False
            flow = uow.flows.require(task.flow_id)
            now = utc_now()
            failed_task = replace(
                task,
                status=TaskStatus.FAILED,
                last_error_code=error_code,
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
                finished_at=now,
            )
            uow.tasks.save(failed_task)
            failed_flow = replace(
                flow,
                status=FlowStatus.FAILED,
                active_task_id=None,
                updated_at=now,
                finished_at=now,
            )
            self._record_events(
                uow,
                failed_flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        task_id=task.id,
                        event_type="task.failed",
                        source="flow_recovery",
                        severity="error",
                        payload={"error_code": error_code},
                    ),
                    NewFlowEvent(
                        flow_id=flow.id,
                        task_id=task.id,
                        event_type="flow.recovered",
                        source="flow_recovery",
                        severity="error",
                        payload={
                            "correction": "task_failed",
                            "error_code": error_code,
                        },
                    ),
                ),
            )
        self._publish(uow)
        return True

    def _record_events(
        self,
        uow: UnitOfWork,
        flow: Flow,
        events: tuple[NewFlowEvent, ...],
    ) -> Flow:
        recorded = []
        for event in events:
            if self.event_sink is not None:
                recorded.append(self.event_sink.record(uow, event))
            else:
                recorded.append(uow.events.append(event))
        if recorded:
            flow = replace(flow, last_event_sequence=recorded[-1].sequence)
        uow.flows.save(flow)
        return flow

    def _publish(self, uow: UnitOfWork) -> None:
        if self.event_sink is not None:
            self.event_sink.publish_committed(uow)


def _lease_is_live(task: Task) -> bool:
    if task.lease_owner is None or task.lease_expires_at is None:
        return False
    try:
        expires_at = datetime.fromisoformat(task.lease_expires_at)
    except ValueError:
        return False
    return expires_at > datetime.now(timezone.utc)
