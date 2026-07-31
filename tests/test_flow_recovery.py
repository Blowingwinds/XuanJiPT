from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from agent_core.flow_checkpoint import (
    CheckpointCorruptError,
    CheckpointNotFoundError,
)
from agent_core.flow_events import FlowEventBus, PersistentEventSink
from agent_core.flow_input import NaturalLanguageInputAdapter
from agent_core.flow_models import (
    ApprovalRequest,
    FlowInput,
    FlowStatus,
    InputStatus,
    InputType,
    TaskStatus,
)
from agent_core.flow_recovery import FlowRecovery
from agent_core.flow_service import FlowService
from agent_core.flow_store import FlowStore
from agent_core.flow_worker import FlowWorker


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
            "title": "Assessment of example.test",
            "scope_quality": "explicit",
        }


class NoopHandoff:
    def start_task(self, request) -> None:
        return None

    def inspect(self, thread_id: str) -> dict:
        return {}

    def resume_task(self, context, decisions) -> None:
        return None


class FinishingRunner:
    def __init__(self) -> None:
        self.requests = []

    def invoke_task(self, request) -> dict:
        self.requests.append(request)
        return {"terminal_status": "finished"}

    def inspect(self, thread_id: str) -> dict:
        return {"thread_id": thread_id}

    def resume_task(self, context, decisions) -> dict:
        return {"terminal_status": "finished"}


class Checkpoints:
    def __init__(self, errors=None) -> None:
        self.errors = dict(errors or {})
        self.calls: list[str] = []

    def inspect(self, thread_id: str):
        self.calls.append(thread_id)
        error = self.errors.get(thread_id)
        if error is not None:
            raise error
        return {"thread_id": thread_id, "checkpoint_id": "checkpoint-001"}


def _create_queued(store, sink):
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=NoopHandoff(),
    )
    return service.create_flow(
        "Assess example.test",
        idempotency_key="recovery-origin",
    )


def _expired() -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()


def test_pending_approval_survives_store_reopen_and_is_preserved(tmp_path) -> None:
    path = tmp_path / "flow.sqlite"
    store = FlowStore(path)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    created = _create_queued(store, sink)
    with store.unit_of_work() as uow:
        flow = uow.flows.require(created.flow_id)
        task = uow.tasks.require(created.task_id)
        uow.tasks.save(replace(task, status=TaskStatus.WAITING_APPROVAL))
        uow.flows.save(replace(flow, status=FlowStatus.WAITING_APPROVAL))
        uow.approvals.add(
            ApprovalRequest(
                id="approval-recovery",
                flow_id=flow.id,
                task_id=task.id,
                action_ids=("act-001",),
                truth_version=2,
            )
        )
    bus.close()
    store.close()

    reopened = FlowStore(path)
    reopened_bus = FlowEventBus(reopened)
    reopened_sink = PersistentEventSink(reopened, reopened_bus)
    runner = FinishingRunner()
    worker = FlowWorker(reopened, runner, event_sink=reopened_sink)
    try:
        report = FlowRecovery(
            reopened,
            Checkpoints(),
            worker,
            event_sink=reopened_sink,
        ).recover()

        assert report.preserved_waiting == (created.task_id,)
        assert runner.requests == []
        with reopened.unit_of_work() as uow:
            assert uow.approvals.require("approval-recovery").status.value == "pending"
            assert uow.tasks.require(created.task_id).status is TaskStatus.WAITING_APPROVAL
    finally:
        reopened_bus.close()
        reopened.close()


def test_expired_running_task_resumes_same_thread_once(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    created = _create_queued(store, sink)
    with store.unit_of_work() as uow:
        flow = uow.flows.require(created.flow_id)
        task = uow.tasks.require(created.task_id)
        uow.tasks.save(
            replace(
                task,
                status=TaskStatus.RUNNING,
                run_attempt=1,
                lease_owner="dead-worker",
                lease_expires_at=_expired(),
            )
        )
        uow.flows.save(replace(flow, status=FlowStatus.RUNNING))

    runner = FinishingRunner()
    checkpoints = Checkpoints()
    worker = FlowWorker(store, runner, event_sink=sink, worker_id="recovery-worker")
    recovery = FlowRecovery(store, checkpoints, worker, event_sink=sink)
    try:
        first = recovery.recover()
        second = recovery.recover()

        assert first.resumed == (created.task_id,)
        assert second.resumed == ()
        assert second.requeued == ()
        assert second.failed == ()
        assert len(runner.requests) == 1
        assert runner.requests[0].thread_id == uow_task_thread(store, created.task_id)
        with store.unit_of_work() as uow:
            task = uow.tasks.require(created.task_id)
            assert task.status is TaskStatus.FINISHED
            assert task.run_attempt == 2
    finally:
        bus.close()
        store.close()


@pytest.mark.parametrize(
    "checkpoint_error,error_code",
    [
        (CheckpointNotFoundError("missing"), "checkpoint_missing"),
        (CheckpointCorruptError("corrupt"), "checkpoint_corrupt"),
    ],
)
def test_bad_checkpoint_fails_running_task_with_diagnostic(
    tmp_path,
    checkpoint_error,
    error_code,
) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    created = _create_queued(store, sink)
    with store.unit_of_work() as uow:
        flow = uow.flows.require(created.flow_id)
        task = uow.tasks.require(created.task_id)
        uow.tasks.save(
            replace(
                task,
                status=TaskStatus.RUNNING,
                lease_owner="dead-worker",
                lease_expires_at=_expired(),
            )
        )
        uow.flows.save(replace(flow, status=FlowStatus.RUNNING))

    runner = FinishingRunner()
    checkpoints = Checkpoints({task.thread_id: checkpoint_error})
    worker = FlowWorker(store, runner, event_sink=sink)
    try:
        report = FlowRecovery(
            store,
            checkpoints,
            worker,
            event_sink=sink,
        ).recover()

        assert report.failed == (created.task_id,)
        assert runner.requests == []
        with store.unit_of_work() as uow:
            failed = uow.tasks.require(created.task_id)
            flow = uow.flows.require(created.flow_id)
            diagnostics = [
                event
                for event in uow.events.list(created.flow_id)
                if event.event_type == "flow.recovered"
            ]
            assert failed.status is TaskStatus.FAILED
            assert failed.last_error_code == error_code
            assert flow.status is FlowStatus.FAILED
            assert diagnostics[-1].payload["error_code"] == error_code
    finally:
        bus.close()
        store.close()


def test_orphan_processing_input_is_requeued_once(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    created = _create_queued(store, sink)
    with store.unit_of_work() as uow:
        flow = uow.flows.require(created.flow_id)
        task = uow.tasks.require(created.task_id)
        uow.tasks.save(replace(task, status=TaskStatus.FINISHED, finished_at=task.updated_at))
        uow.flows.save(
            replace(flow, status=FlowStatus.WAITING_INPUT, active_task_id=None)
        )
        orphan = FlowInput(
            id="input-orphan",
            flow_id=flow.id,
            input_type=InputType.TASK_REQUEST,
            raw_text="Review login",
            status=InputStatus.PROCESSING,
            idempotency_key="orphan-processing",
            queue_sequence=4,
        )
        uow.inputs.add(orphan)

    worker = FlowWorker(store, FinishingRunner(), event_sink=sink)
    recovery = FlowRecovery(store, Checkpoints(), worker, event_sink=sink)
    try:
        first = recovery.recover()
        with store.unit_of_work() as uow:
            event_count = len(uow.events.list(created.flow_id))
            restored = uow.inputs.require(orphan.id)
            assert restored.status is InputStatus.QUEUED
            assert restored.queue_sequence == 4
        second = recovery.recover()

        assert first.requeued == (orphan.id,)
        assert second.requeued == ()
        with store.unit_of_work() as uow:
            assert len(uow.events.list(created.flow_id)) == event_count
    finally:
        bus.close()
        store.close()


def uow_task_thread(store: FlowStore, task_id: str) -> str:
    with store.unit_of_work() as uow:
        return uow.tasks.require(task_id).thread_id
