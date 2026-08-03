"""Synchronous durable worker with Task leases and FIFO Flow draining."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, Mapping, Protocol

from .events import PersistentEventSink
from .memory import FlowMemoryManager
from .models import (
    ApprovalDecision,
    ApprovalRequest,
    Flow,
    FlowStatus,
    FlowTaskRequest,
    NewFlowEvent,
    ResumeTaskContext,
    Task,
    TaskStatus,
    public_serialize,
    utc_now,
)
from .store import FlowStore, UnitOfWork


SUCCESS_TERMINALS = {
    "finished",
    "completed",
    "success",
    "all_actions_terminal",
    "terminal_with_skips",
}
FAILURE_TERMINALS = {
    "failed",
    "error",
    "validation_failed",
    "terminal_with_failures",
    "max_ticks_reached",
    "waiting_for_lease",
}


class TaskRunner(Protocol):
    def invoke_task(self, request: FlowTaskRequest) -> Mapping[str, Any]:
        ...

    def inspect(self, thread_id: str) -> dict[str, Any]:
        ...

    def resume_task(
        self,
        context: ResumeTaskContext,
        decisions: list[ApprovalDecision],
    ) -> Mapping[str, Any]:
        ...


class QueueConsumer(Protocol):
    def consume_claimed_input(self, flow_id: str, input_id: str) -> Any:
        ...


class FlowWorker:
    def __init__(
        self,
        store: FlowStore,
        task_runner: TaskRunner,
        *,
        event_sink: PersistentEventSink | None = None,
        memory_manager: FlowMemoryManager | None = None,
        worker_id: str = "flow-worker",
        lease_seconds: int = 60,
        heartbeat_event_interval: float = 30.0,
        execution_job_worker: Any | None = None,
        execution_jobs: Any | None = None,
        sandbox_service: Any | None = None,
    ) -> None:
        if not str(worker_id).strip():
            raise ValueError("worker_id is required")
        if int(lease_seconds) <= 0:
            raise ValueError("lease_seconds must be positive")
        if float(heartbeat_event_interval) <= 0:
            raise ValueError("heartbeat_event_interval must be positive")
        self.store = store
        self.task_runner = task_runner
        self.event_sink = event_sink
        self.memory_manager = memory_manager or FlowMemoryManager(
            store,
            event_sink=event_sink,
        )
        self.worker_id = str(worker_id)
        self.lease_seconds = int(lease_seconds)
        self.heartbeat_event_interval = float(heartbeat_event_interval)
        self.queue_consumer: QueueConsumer | None = None
        self._last_heartbeat_event: dict[str, float] = {}
        self.execution_job_worker = execution_job_worker
        self.execution_jobs = execution_jobs
        self.sandbox_service = sandbox_service

    def bind_service(self, service: QueueConsumer) -> None:
        self.queue_consumer = service

    def cancel_flow(self, flow_id: str, *, reason: str) -> Any:
        if self.execution_job_worker is not None:
            return self.execution_job_worker.cancel_flow(flow_id, reason=reason)
        if self.execution_jobs is not None:
            return self.execution_jobs.cancel_flow(flow_id, reason=reason)
        return ()

    def start_task(self, request: FlowTaskRequest) -> Mapping[str, Any] | None:
        return self.run_task(request.task_id, request=request)

    def run_task(
        self,
        task_id: str,
        *,
        request: FlowTaskRequest | None = None,
    ) -> Mapping[str, Any] | None:
        claimed = self.claim_task(task_id)
        if claimed is None:
            return None
        request = request or _request_from_task(claimed)
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            flow = uow.flows.require(task.flow_id)
            if task.lease_owner != self.worker_id:
                return None
            now = utc_now()
            running_task = replace(
                task,
                status=TaskStatus.RUNNING,
                run_attempt=task.run_attempt + 1,
                started_at=task.started_at or now,
                updated_at=now,
            )
            uow.tasks.save(running_task)
            running_flow = replace(
                flow,
                status=FlowStatus.RUNNING,
                active_task_id=task.id,
                updated_at=now,
                finished_at=None,
            )
            running_flow = self._record_events(
                uow,
                running_flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        task_id=task.id,
                        event_type="task.started",
                        source="flow_worker",
                        payload={
                            "worker_id": self.worker_id,
                            "run_attempt": running_task.run_attempt,
                        },
                    ),
                ),
            )
        self._publish(uow)

        try:
            result = dict(self.task_runner.invoke_task(request))
        except Exception as exc:
            self._fail_task(task_id, exc)
            raise
        return self._handle_result(task_id, result)

    def claim_task(self, task_id: str) -> Task | None:
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            flow = uow.flows.require(task.flow_id)
            if flow.active_task_id not in {None, task.id}:
                return None
            if task.status not in {
                TaskStatus.CREATED,
                TaskStatus.QUEUED,
                TaskStatus.RUNNING,
            }:
                return None
            if task.lease_owner is not None and _lease_is_live(task.lease_expires_at):
                return None
            return uow.tasks.claim(
                task.id,
                owner=self.worker_id,
                lease_expires_at=self._lease_expiry(),
            )

    def heartbeat(self, task_id: str) -> bool:
        emit_event = False
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            if task.lease_owner != self.worker_id:
                return False
            renewed = uow.tasks.claim(
                task.id,
                owner=self.worker_id,
                lease_expires_at=self._lease_expiry(),
            )
            if renewed is None:
                return False
            current = monotonic()
            last = self._last_heartbeat_event.get(task.id)
            emit_event = (
                last is None or current - last >= self.heartbeat_event_interval
            )
            if emit_event:
                flow = uow.flows.require(task.flow_id)
                self._record_events(
                    uow,
                    flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            task_id=task.id,
                            event_type="worker.heartbeat",
                            source="flow_worker",
                            payload={"worker_id": self.worker_id},
                        ),
                    ),
                )
        self._publish(uow)
        if emit_event:
            self._last_heartbeat_event[task_id] = current
        return True

    def inspect(self, thread_id: str) -> dict[str, Any]:
        return self.task_runner.inspect(thread_id)

    def resume_task(
        self,
        context: ResumeTaskContext,
        decisions: list[ApprovalDecision],
    ) -> Mapping[str, Any]:
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(context.task_id)
            claimed = uow.tasks.claim(
                task.id,
                owner=self.worker_id,
                lease_expires_at=self._lease_expiry(),
            )
            if claimed is None:
                raise RuntimeError("approval Task lease could not be acquired")
        result = dict(self.task_runner.resume_task(context, decisions))
        self._handle_result(context.task_id, result)
        return result

    def _handle_result(
        self,
        task_id: str,
        result: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            flow = uow.flows.require(task.flow_id)
            stopping = (
                task.status is TaskStatus.STOPPING
                or flow.status is FlowStatus.STOPPING
            )
        if stopping:
            self._finish_stopped(task_id, result)
            return result

        approval_payload = result.get("approval_request")
        if isinstance(approval_payload, Mapping) and approval_payload:
            self._wait_for_approval(task_id, approval_payload, result)
            return result

        terminal = str(result.get("terminal_status") or "").casefold()
        if terminal in SUCCESS_TERMINALS:
            with self.store.unit_of_work() as uow:
                task = uow.tasks.require(task_id)
                flow = uow.flows.require(task.flow_id)
            memory = self.memory_manager.complete_task(
                flow_id=flow.id,
                task_id=task.id,
                authorized_scope=flow.authorized_scope,
                task_result=result,
            )
            self._finish_terminal(
                task_id,
                result,
                task_status=TaskStatus.FINISHED,
                flow_status=FlowStatus.FINISHED,
                memory_version=memory.snapshot.version,
            )
        elif terminal in FAILURE_TERMINALS:
            self._finish_terminal(
                task_id,
                result,
                task_status=TaskStatus.FAILED,
                flow_status=FlowStatus.FAILED,
            )
        elif terminal in {"stopped", "cancelled"}:
            self._finish_stopped(task_id, result)
        return result

    def _wait_for_approval(
        self,
        task_id: str,
        payload: Mapping[str, Any],
        result: Mapping[str, Any],
    ) -> None:
        action_ids = tuple(str(item) for item in payload.get("action_ids") or ())
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            flow = uow.flows.require(task.flow_id)
            approval = ApprovalRequest(
                id=str(payload.get("id") or f"approval-{task_id}"),
                flow_id=flow.id,
                task_id=task_id,
                action_ids=action_ids,
                truth_version=int(payload.get("truth_version", 0)),
                decision_schema=dict(payload.get("decision_schema") or {}),
            )
            existing = uow.approvals.get(approval.id)
            if existing is None:
                uow.approvals.add(approval)
            now = utc_now()
            waiting_task = replace(
                task,
                status=TaskStatus.WAITING_APPROVAL,
                result_snapshot=public_serialize(result),
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
            )
            uow.tasks.save(waiting_task)
            waiting_flow = replace(
                flow,
                status=FlowStatus.WAITING_APPROVAL,
                active_task_id=task.id,
                updated_at=now,
            )
            self._record_events(
                uow,
                waiting_flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        task_id=task.id,
                        event_type="task.waiting_approval",
                        source="flow_worker",
                        payload={"approval_request_id": approval.id},
                    ),
                    NewFlowEvent(
                        flow_id=flow.id,
                        task_id=task.id,
                        event_type="approval.required",
                        source="flow_worker",
                        payload={
                            "approval_request_id": approval.id,
                            "action_ids": list(approval.action_ids),
                            "truth_version": approval.truth_version,
                        },
                    ),
                ),
            )
        self._publish(uow)

    def _finish_terminal(
        self,
        task_id: str,
        result: Mapping[str, Any],
        *,
        task_status: TaskStatus,
        flow_status: FlowStatus,
        memory_version: int | None = None,
    ) -> None:
        claimed_input = None
        remove_sandbox = False
        with self.store.unit_of_work() as uow:
            task = uow.tasks.require(task_id)
            flow = uow.flows.require(task.flow_id)
            now = utc_now()
            finished_task = replace(
                task,
                status=task_status,
                result_snapshot=public_serialize(result),
                lease_owner=None,
                lease_expires_at=None,
                updated_at=now,
                finished_at=now,
            )
            uow.tasks.save(finished_task)
            if task_status is TaskStatus.FINISHED:
                claimed_input = uow.inputs.claim_oldest_queued(flow.id)
            destination = (
                FlowStatus.WAITING_INPUT if claimed_input is not None else flow_status
            )
            remove_sandbox = destination in {
                FlowStatus.STOPPED,
                FlowStatus.FINISHED,
                FlowStatus.FAILED,
            }
            finished_flow = replace(
                flow,
                status=destination,
                active_task_id=None,
                memory_version=(
                    int(memory_version)
                    if memory_version is not None
                    else flow.memory_version
                ),
                updated_at=now,
                finished_at=now if destination is not FlowStatus.WAITING_INPUT else None,
            )
            event_type = {
                TaskStatus.FINISHED: "task.finished",
                TaskStatus.FAILED: "task.failed",
                TaskStatus.STOPPED: "task.stopped",
            }[task_status]
            events = [
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    event_type=event_type,
                    source="flow_worker",
                    severity="error" if task_status is TaskStatus.FAILED else "info",
                    payload={"run_attempt": task.run_attempt},
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    event_type="flow.status_changed",
                    source="flow_worker",
                    payload={"from": flow.status.value, "to": destination.value},
                ),
            ]
            if claimed_input is not None:
                events.append(
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=claimed_input.id,
                        event_type="input.processing",
                        source="flow_worker",
                        payload={"queue_sequence": claimed_input.queue_sequence},
                    )
                )
            self._record_events(uow, finished_flow, events)
        self._publish(uow)
        self._last_heartbeat_event.pop(task_id, None)
        if remove_sandbox and self.sandbox_service is not None:
            self.sandbox_service.remove(flow.id)
        if claimed_input is not None and self.queue_consumer is not None:
            self.queue_consumer.consume_claimed_input(flow.id, claimed_input.id)

    def _finish_stopped(
        self,
        task_id: str,
        result: Mapping[str, Any],
    ) -> None:
        self._finish_terminal(
            task_id,
            result,
            task_status=TaskStatus.STOPPED,
            flow_status=FlowStatus.STOPPED,
        )

    def _fail_task(self, task_id: str, error: Exception) -> None:
        self._finish_terminal(
            task_id,
            {"terminal_status": "failed", "error": type(error).__name__},
            task_status=TaskStatus.FAILED,
            flow_status=FlowStatus.FAILED,
        )

    def _record_events(
        self,
        uow: UnitOfWork,
        flow: Flow,
        events: tuple[NewFlowEvent, ...] | list[NewFlowEvent],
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

    def _lease_expiry(self) -> str:
        return (
            datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)
        ).isoformat()


def _lease_is_live(expires_at: str | None) -> bool:
    if expires_at is None:
        return False
    try:
        parsed = datetime.fromisoformat(expires_at)
    except ValueError:
        return False
    return parsed > datetime.now(timezone.utc)


def _request_from_task(task: Task) -> FlowTaskRequest:
    try:
        return FlowTaskRequest(**dict(task.request_snapshot))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"Task request snapshot is invalid: {task.id}") from exc
