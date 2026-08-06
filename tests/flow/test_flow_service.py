from __future__ import annotations

from dataclasses import replace

import pytest

from agent_core.flow_events import FlowEventBus, PersistentEventSink
from agent_core.flow_input import NaturalLanguageInputAdapter
from agent_core.flow_models import (
    ApprovalDecision,
    ApprovalRequest,
    FlowMemorySnapshot,
    FlowStatus,
    InputStatus,
    InputType,
    TaskStatus,
)
from agent_core.flow_service import ApprovalResolutionError, FlowService
from agent_core.flow_store import FlowStore


def _explicit_payload(target: str = "example.test") -> dict:
    return {
        "intent_class": "penetration_test",
        "assessment_intent": "web_security_assessment",
        "requires_target": False,
        "extracted_targets": [target],
        "constraints": {"non_destructive": True},
        "reason": "explicit target",
        "language": "en",
        "title": f"Assessment of {target}",
        "scope_quality": "explicit",
    }


def _missing_payload() -> dict:
    return {
        "intent_class": "penetration_test",
        "assessment_intent": "web_security_assessment",
        "requires_target": True,
        "extracted_targets": [],
        "constraints": {},
        "reason": "missing target",
        "language": "en",
        "title": "Security assessment",
        "scope_quality": "missing",
    }


class SequenceAnalyzer:
    def __init__(self, payloads, *, before_return=None) -> None:
        self.payloads = list(payloads)
        self.before_return = before_return
        self.calls: list[str] = []

    def analyze(self, raw_text: str):
        self.calls.append(raw_text)
        if self.before_return is not None:
            self.before_return(raw_text)
        return self.payloads.pop(0)


class FakeHandoff:
    def __init__(self) -> None:
        self.started = []
        self.resumed = []
        self.inspections: dict[str, dict] = {}

    def start_task(self, request) -> None:
        self.started.append(request)

    def inspect(self, thread_id: str) -> dict:
        return self.inspections[thread_id]

    def resume_task(self, context, decisions) -> None:
        self.resumed.append((context, decisions))


def _build_service(tmp_path, analyzer):
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    handoff = FakeHandoff()
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(analyzer),
        event_sink=sink,
        task_handoff=handoff,
    )
    return store, bus, handoff, service


def test_create_persists_raw_input_before_analyzer_and_starts_one_task(tmp_path) -> None:
    observed_input_ids: list[str] = []
    store_holder = {}

    def assert_persisted(raw_text: str) -> None:
        store = store_holder["store"]
        with store.unit_of_work() as uow:
            inputs = uow.inputs.list_all()
            assert len(inputs) == 1
            assert inputs[0].raw_text == raw_text
            assert inputs[0].status is InputStatus.RECEIVED
            observed_input_ids.append(inputs[0].id)

    analyzer = SequenceAnalyzer([_explicit_payload()], before_return=assert_persisted)
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    store_holder["store"] = store
    try:
        submission = service.create_flow(
            "Assess example.test",
            idempotency_key="create-001",
        )

        assert observed_input_ids == [submission.accepted_input_id]
        assert submission.task_id is not None
        assert len(handoff.started) == 1
        assert handoff.started[0].task_id == submission.task_id
        with store.unit_of_work() as uow:
            flow = uow.flows.require(submission.flow_id)
            task = uow.tasks.require(submission.task_id)
            assert flow.status is FlowStatus.RUNNING
            assert flow.authorized_scope == ("example.test",)
            assert task.status is TaskStatus.QUEUED
    finally:
        bus.close()
        store.close()


def test_create_without_scope_persists_question_and_never_handoffs(tmp_path) -> None:
    store, bus, handoff, service = _build_service(
        tmp_path,
        SequenceAnalyzer([_missing_payload()]),
    )
    try:
        submission = service.create_flow(
            "Assess my system",
            idempotency_key="create-missing",
        )

        assert submission.task_id is None
        assert submission.question_id is not None
        assert handoff.started == []
        with store.unit_of_work() as uow:
            flow = uow.flows.require(submission.flow_id)
            assert flow.status is FlowStatus.WAITING_USER
            assert uow.tasks.list_for_flow(flow.id) == []
            assert uow.questions.require(submission.question_id).status.value == "pending"
    finally:
        bus.close()
        store.close()


def test_pre_authorized_scope_blocks_agent_scope_expansion(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload("192.168.240.129")])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        submission = service.create_flow(
            "Assess 192.168.240.128",
            idempotency_key="create-preauthorized-scope",
            authorized_scope=("192.168.240.128",),
        )

        assert submission.task_id is None
        assert submission.question_id is not None
        assert handoff.started == []
        with store.unit_of_work() as uow:
            flow = uow.flows.require(submission.flow_id)
            assert flow.authorized_scope == ("192.168.240.128",)
    finally:
        bus.close()
        store.close()


def test_pending_scope_question_consumes_answer_before_task_creation(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_missing_payload(), _explicit_payload()])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        first = service.create_flow(
            "Assess my system",
            idempotency_key="create-question",
        )
        answer = service.submit_input(
            first.flow_id,
            "example.test",
            idempotency_key="answer-question",
        )

        assert answer.task_id is not None
        assert len(handoff.started) == 1
        with store.unit_of_work() as uow:
            answered_input = uow.inputs.require(answer.accepted_input_id)
            question = uow.questions.require(first.question_id)
            assert answered_input.input_type is InputType.QUESTION_ANSWER
            assert answered_input.question_id == first.question_id
            assert question.status.value == "answered"
            assert question.answer_input_id == answer.accepted_input_id
            assert len(uow.tasks.list_for_flow(first.flow_id)) == 1
    finally:
        bus.close()
        store.close()


def test_active_flow_queues_additional_input_fifo_without_analyzing(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload()])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-running",
        )
        first = service.submit_input(
            created.flow_id,
            "Review login",
            idempotency_key="queue-001",
        )
        second = service.submit_input(
            created.flow_id,
            "Review API",
            idempotency_key="queue-002",
        )

        assert analyzer.calls == ["Assess example.test"]
        with store.unit_of_work() as uow:
            queued = [
                item
                for item in uow.inputs.list_for_flow(created.flow_id)
                if item.status is InputStatus.QUEUED
            ]
            assert [item.id for item in queued] == [
                first.accepted_input_id,
                second.accepted_input_id,
            ]
            assert [item.queue_sequence for item in queued] == [1, 2]
    finally:
        bus.close()
        store.close()


def test_natural_language_cannot_resolve_pending_approval(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload()])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-approval",
        )
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            task = uow.tasks.require(created.task_id)
            uow.flows.save(replace(flow, status=FlowStatus.WAITING_APPROVAL))
            uow.tasks.save(replace(task, status=TaskStatus.WAITING_APPROVAL))
            uow.approvals.add(
                ApprovalRequest(
                    id="approval-001",
                    flow_id=flow.id,
                    task_id=task.id,
                    action_ids=("act-001",),
                    truth_version=4,
                )
            )

        submission = service.submit_input(
            created.flow_id,
            "approve and continue",
            idempotency_key="text-approval",
        )

        with store.unit_of_work() as uow:
            assert uow.approvals.require("approval-001").status.value == "pending"
            assert uow.inputs.require(submission.accepted_input_id).status is InputStatus.QUEUED
        assert handoff.resumed == []
    finally:
        bus.close()
        store.close()


def test_typed_approval_resumes_exact_task_and_stale_decision_fails_closed(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload()])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-typed-approval",
        )
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            task = uow.tasks.require(created.task_id)
            uow.flows.save(replace(flow, status=FlowStatus.WAITING_APPROVAL))
            uow.tasks.save(replace(task, status=TaskStatus.WAITING_APPROVAL))
            approval = ApprovalRequest(
                id="approval-typed",
                flow_id=flow.id,
                task_id=task.id,
                action_ids=("act-001",),
                truth_version=4,
            )
            uow.approvals.add(approval)
        handoff.inspections[task.thread_id] = {
            "flow_id": flow.id,
            "task_id": task.id,
            "approval_request": {
                "id": approval.id,
                "action_ids": ["act-001"],
                "truth_version": 4,
            },
        }

        with pytest.raises(ApprovalResolutionError, match="truth version"):
            service.resolve_approval(
                flow.id,
                approval.id,
                [
                    ApprovalDecision(
                        action_id="act-001",
                        decision="approved",
                        reason="stale",
                        actor_id="reviewer-001",
                    )
                ],
                truth_version=3,
            )
        with store.unit_of_work() as uow:
            assert uow.approvals.require(approval.id).status.value == "pending"

        service.resolve_approval(
            flow.id,
            approval.id,
            [
                ApprovalDecision(
                    action_id="act-001",
                    decision="approved",
                    reason="authorized",
                    actor_id="reviewer-001",
                )
            ],
            truth_version=4,
        )

        assert len(handoff.resumed) == 1
        context, decisions = handoff.resumed[0]
        assert context.task_id == task.id
        assert context.thread_id == task.thread_id
        assert decisions[0].action_id == "act-001"
        with store.unit_of_work() as uow:
            assert uow.approvals.require(approval.id).status.value == "approved"
            assert uow.tasks.require(task.id).status is TaskStatus.RUNNING
    finally:
        bus.close()
        store.close()


def test_finished_flow_accepts_second_task_with_new_thread_and_latest_memory(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload(), _missing_payload()])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-finished",
        )
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            task = uow.tasks.require(created.task_id)
            uow.tasks.save(replace(task, status=TaskStatus.FINISHED, finished_at=task.updated_at))
            uow.flows.save(
                replace(
                    flow,
                    status=FlowStatus.FINISHED,
                    active_task_id=None,
                    finished_at=flow.updated_at,
                    memory_version=1,
                )
            )
            uow.memory.add(
                FlowMemorySnapshot(
                    id="memory-001",
                    flow_id=flow.id,
                    task_id=task.id,
                    version=1,
                    authorized_scope_hash="scope-hash",
                    services=(
                        {
                            "target": "example.test",
                            "port": 443,
                            "protocol": "tcp",
                            "source_task_id": task.id,
                            "source_action_id": "act-001",
                            "evidence_ref": "sha256:evidence",
                            "observed_at": "2026-07-31T00:00:00+00:00",
                            "confidence": 0.9,
                        },
                    ),
                )
            )

        second = service.submit_input(
            created.flow_id,
            "Also review login",
            idempotency_key="second-task",
        )

        assert second.task_id is not None
        assert len(handoff.started) == 2
        assert handoff.started[0].thread_id != handoff.started[1].thread_id
        assert handoff.started[1].memory_version == 1
        assert handoff.started[1].memory_context["services"][0]["port"] == 443
    finally:
        bus.close()
        store.close()


def test_duplicate_submission_and_out_of_scope_request_have_no_side_effects(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload(), _explicit_payload("other.test")])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-idempotent",
        )
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            task = uow.tasks.require(created.task_id)
            uow.tasks.save(replace(task, status=TaskStatus.FINISHED, finished_at=task.updated_at))
            uow.flows.save(
                replace(
                    flow,
                    status=FlowStatus.WAITING_INPUT,
                    active_task_id=None,
                )
            )

        first = service.submit_input(
            created.flow_id,
            "Assess other.test",
            idempotency_key="out-of-scope",
        )
        with store.unit_of_work() as uow:
            event_count = len(uow.events.list(created.flow_id))
            scope_before = uow.flows.require(created.flow_id).authorized_scope
        duplicate = service.submit_input(
            created.flow_id,
            "Assess other.test",
            idempotency_key="out-of-scope",
        )

        assert duplicate.accepted_input_id == first.accepted_input_id
        assert duplicate.question_id == first.question_id
        with store.unit_of_work() as uow:
            assert len(uow.events.list(created.flow_id)) == event_count
            assert uow.flows.require(created.flow_id).authorized_scope == scope_before
        assert len(handoff.started) == 1
    finally:
        bus.close()
        store.close()


def test_typed_scope_amendment_resumes_original_request_without_reanalyzing(tmp_path) -> None:
    analyzer = SequenceAnalyzer([_explicit_payload(), _explicit_payload("other.test")])
    store, bus, handoff, service = _build_service(tmp_path, analyzer)
    try:
        created = service.create_flow(
            "Assess example.test",
            idempotency_key="create-scope-amendment",
        )
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            task = uow.tasks.require(created.task_id)
            uow.tasks.save(replace(task, status=TaskStatus.FINISHED, finished_at=task.updated_at))
            uow.flows.save(
                replace(
                    flow,
                    status=FlowStatus.WAITING_INPUT,
                    active_task_id=None,
                )
            )

        proposed = service.submit_input(
            created.flow_id,
            "Assess other.test",
            idempotency_key="propose-other-scope",
        )
        amended = service.amend_scope(
            created.flow_id,
            proposed.question_id,
            ("other.test",),
            confirmed=True,
            idempotency_key="confirm-other-scope",
        )

        assert amended.task_id is not None
        assert analyzer.calls == ["Assess example.test", "Assess other.test"]
        assert len(handoff.started) == 2
        with store.unit_of_work() as uow:
            flow = uow.flows.require(created.flow_id)
            amendment = uow.inputs.require(amended.accepted_input_id)
            question = uow.questions.require(proposed.question_id)
            assert flow.authorized_scope == ("example.test", "other.test")
            assert amendment.input_type is InputType.SCOPE_AMENDMENT
            assert amendment.status is InputStatus.ANSWERED
            assert amendment.task_id == amended.task_id
            assert question.status.value == "answered"
            assert question.answer_input_id == amendment.id
            assert len(uow.tasks.list_for_flow(created.flow_id)) == 2
    finally:
        bus.close()
        store.close()
