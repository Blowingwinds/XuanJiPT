from __future__ import annotations

from dataclasses import replace

import pytest

from agent_core.flow_events import FlowEventBus, PersistentEventSink
from agent_core.flow_input import NaturalLanguageInputAdapter
from agent_core.flow_models import FlowStatus, InputStatus, TaskStatus
from agent_core.flow_service import FlowService
from agent_core.flow_store import FlowStore
from agent_core.flow_worker import FlowWorker


def _explicit_payload() -> dict:
    return {
        "intent_class": "penetration_test",
        "assessment_intent": "web_security_assessment",
        "requires_target": False,
        "extracted_targets": ["example.test"],
        "constraints": {"non_destructive": True},
        "reason": "explicit target",
        "language": "en",
        "title": "Assessment of example.test",
        "scope_quality": "explicit",
    }


class Analyzer:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def analyze(self, raw_text: str) -> dict:
        self.calls.append(raw_text)
        return _explicit_payload()


class ScriptedRunner:
    def __init__(self, results=None) -> None:
        self.results = list(results or [])
        self.calls = []
        self.before_return = None

    def invoke_task(self, request):
        self.calls.append(request)
        if self.before_return is not None:
            self.before_return(request)
        result = self.results.pop(0) if self.results else {"terminal_status": "finished"}
        if isinstance(result, BaseException):
            raise result
        return result

    def inspect(self, thread_id: str) -> dict:
        return {"thread_id": thread_id}

    def resume_task(self, context, decisions):
        return self.results.pop(0) if self.results else {"terminal_status": "finished"}


class NoopHandoff:
    def __init__(self) -> None:
        self.requests = []

    def start_task(self, request) -> None:
        self.requests.append(request)

    def inspect(self, thread_id: str) -> dict:
        return {}

    def resume_task(self, context, decisions) -> None:
        return None


def _runtime(tmp_path, runner, *, worker_id="worker-001"):
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    analyzer = Analyzer()
    worker = FlowWorker(
        store,
        runner,
        event_sink=sink,
        worker_id=worker_id,
        lease_seconds=60,
        heartbeat_event_interval=60,
    )
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(analyzer),
        event_sink=sink,
        task_handoff=worker,
    )
    worker.bind_service(service)
    return store, bus, analyzer, worker, service


def test_only_one_worker_claims_a_live_task_lease(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    handoff = NoopHandoff()
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=handoff,
    )
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="worker-claim",
        )
        first = FlowWorker(store, ScriptedRunner(), event_sink=sink, worker_id="one")
        second = FlowWorker(store, ScriptedRunner(), event_sink=sink, worker_id="two")

        assert first.claim_task(created.task_id) is not None
        assert second.claim_task(created.task_id) is None
    finally:
        bus.close()
        store.close()


def test_input_stays_queued_while_running_then_drains_fifo(tmp_path) -> None:
    runner = ScriptedRunner(
        [
            {"terminal_status": "finished"},
            {"terminal_status": "finished"},
            {"terminal_status": "finished"},
        ]
    )
    store, bus, analyzer, worker, service = _runtime(tmp_path, runner)
    observed_queue: list[tuple[str, int]] = []

    def queue_during_first_task(request) -> None:
        if len(runner.calls) != 1:
            return
        first = service.submit_input(
            request.flow_id,
            "Review login",
            idempotency_key="worker-queue-1",
        )
        second = service.submit_input(
            request.flow_id,
            "Review API",
            idempotency_key="worker-queue-2",
        )
        with store.unit_of_work() as uow:
            observed_queue.extend(
                (item.id, item.queue_sequence)
                for item in uow.inputs.list_for_flow(request.flow_id)
                if item.status is InputStatus.QUEUED
            )
        assert [item[0] for item in observed_queue] == [
            first.accepted_input_id,
            second.accepted_input_id,
        ]

    runner.before_return = queue_during_first_task
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="worker-drain",
        )

        assert observed_queue[0][1] < observed_queue[1][1]
        assert [request.raw_text for request in runner.calls] == [
            "Assess example.test",
            "Review login",
            "Review API",
        ]
        with store.unit_of_work() as uow:
            tasks = uow.tasks.list_for_flow(created.flow_id)
            assert len(tasks) == 3
            assert all(task.status is TaskStatus.FINISHED for task in tasks)
            assert all(task.lease_owner is None for task in tasks)
            assert uow.flows.require(created.flow_id).status is FlowStatus.FINISHED
    finally:
        bus.close()
        store.close()


def test_crash_after_task_creation_does_not_duplicate_or_rerun_live_lease(tmp_path) -> None:
    runner = ScriptedRunner([KeyboardInterrupt("simulated crash")])
    store, bus, analyzer, worker, service = _runtime(tmp_path, runner)
    try:
        with pytest.raises(KeyboardInterrupt, match="simulated crash"):
            service.create_flow(
                "Assess example.test",
                idempotency_key="worker-crash",
            )
        with store.unit_of_work() as uow:
            tasks = uow.tasks.list_for_flow(
                uow.inputs.list_all()[0].flow_id
            )
            assert len(tasks) == 1
            crashed = tasks[0]
            assert crashed.status is TaskStatus.RUNNING
            assert crashed.run_attempt == 1

        assert worker.run_task(crashed.id) is None
        assert len(runner.calls) == 1
        with store.unit_of_work() as uow:
            assert len(uow.tasks.list_for_flow(crashed.flow_id)) == 1
    finally:
        bus.close()
        store.close()


def test_cooperative_stop_preserves_checkpoint_and_skips_memory_export(tmp_path) -> None:
    runner = ScriptedRunner(
        [
            {
                "terminal_status": "finished",
                "verified_facts": [
                    {
                        "kind": "service",
                        "target": "example.test",
                        "verified": True,
                        "value": {"port": 443},
                        "source_task_id": "ignored",
                        "source_action_id": "act-001",
                        "evidence_ref": "sha256:evidence",
                        "observed_at": "2026-07-31T00:00:00+00:00",
                        "confidence": 0.9,
                    }
                ],
            }
        ]
    )
    store, bus, analyzer, worker, service = _runtime(tmp_path, runner)

    def request_stop(request) -> None:
        service.stop(request.flow_id, reason="operator_request")

    runner.before_return = request_stop
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="worker-stop",
        )
        with store.unit_of_work() as uow:
            assert uow.flows.require(created.flow_id).status is FlowStatus.STOPPED
            assert uow.tasks.require(created.task_id).status is TaskStatus.STOPPED
            assert uow.memory.latest_for_flow(created.flow_id) is None
        assert runner.inspect(runner.calls[0].thread_id) == {
            "thread_id": runner.calls[0].thread_id
        }
    finally:
        bus.close()
        store.close()


def test_heartbeat_renews_lease_but_emits_bounded_events(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=NoopHandoff(),
    )
    worker = FlowWorker(
        store,
        ScriptedRunner(),
        event_sink=sink,
        worker_id="heartbeat-worker",
        heartbeat_event_interval=60,
    )
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="worker-heartbeat",
        )
        claimed = worker.claim_task(created.task_id)
        assert claimed is not None
        assert worker.heartbeat(created.task_id) is True
        assert worker.heartbeat(created.task_id) is True

        with store.unit_of_work() as uow:
            task = uow.tasks.require(created.task_id)
            events = [
                event
                for event in uow.events.list(created.flow_id)
                if event.event_type == "worker.heartbeat"
            ]
            assert task.lease_owner == "heartbeat-worker"
            assert len(events) == 1
    finally:
        bus.close()
        store.close()


def test_stage6_approval_pause_uses_persisted_flow_context(tmp_path) -> None:
    runner = ScriptedRunner(
        [
            {
                "terminal_status": "waiting_for_approval",
                "approval_request": {
                    "id": "approval-stage6",
                    "action_ids": ["act-001"],
                    "truth_version": 3,
                },
            }
        ]
    )
    store, bus, analyzer, worker, service = _runtime(tmp_path, runner)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="worker-approval",
        )
        with store.unit_of_work() as uow:
            task = uow.tasks.require(created.task_id)
            flow = uow.flows.require(created.flow_id)
            approval = uow.approvals.require("approval-stage6")
            assert task.status is TaskStatus.WAITING_APPROVAL
            assert task.lease_owner is None
            assert flow.status is FlowStatus.WAITING_APPROVAL
            assert approval.flow_id == flow.id
            assert approval.task_id == task.id
    finally:
        bus.close()
        store.close()
