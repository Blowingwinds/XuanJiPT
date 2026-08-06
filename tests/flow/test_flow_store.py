from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from agent_core.flow_models import (
    ApprovalRequest,
    Flow,
    FlowInput,
    FlowMemorySnapshot,
    InputStatus,
    InputType,
    NewFlowEvent,
    PendingQuestion,
    QuestionKind,
    Task,
    TaskStatus,
)
from agent_core.flow_store import FlowStore


def _flow(flow_id: str = "flow-001") -> Flow:
    return Flow(
        id=flow_id,
        title="中文安全评估",
        language="zh-CN",
        authorized_scope=("example.test",),
    )


def _input(
    *,
    input_id: str = "input-001",
    flow_id: str = "flow-001",
    idempotency_key: str = "idem-001",
    status: InputStatus = InputStatus.RECEIVED,
) -> FlowInput:
    return FlowInput(
        id=input_id,
        flow_id=flow_id,
        input_type=InputType.TASK_REQUEST,
        raw_text="请评估 example.test",
        status=status,
        idempotency_key=idempotency_key,
        normalized_intent={"language": "zh-CN", "intent": "assessment"},
        resource_ids=("resource-001",),
    )


def _task(
    *,
    task_id: str = "task-001",
    flow_id: str = "flow-001",
    input_id: str = "input-001",
    status: TaskStatus = TaskStatus.CREATED,
) -> Task:
    return Task(
        id=task_id,
        flow_id=flow_id,
        origin_input_id=input_id,
        title="安全评估",
        goal="Assess example.test",
        thread_id=f"thread-{task_id}",
        status=status,
        request_snapshot={"scope": ["example.test"], "中文": "保留"},
    )


def test_migration_creates_schema_pragmas_indexes_and_foreign_keys(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        tables = store.table_names()
        indexes = store.index_names()

        assert {
            "flows",
            "flow_inputs",
            "tasks",
            "pending_questions",
            "approval_requests",
            "flow_memory_snapshots",
            "flow_events",
            "tool_calls",
            "tool_call_transitions",
            "schema_migrations",
        } <= tables
        assert {
            "uq_flow_inputs_idempotency",
            "uq_tasks_thread_id",
            "uq_flow_memory_version",
            "idx_flow_inputs_queue",
            "idx_tasks_status",
            "idx_flow_events_flow_sequence",
            "idx_flow_events_task_sequence",
            "idx_tool_call_transitions_flow_sequence",
        } <= indexes
        assert store.pragma("foreign_keys") == 1
        assert str(store.pragma("journal_mode")).casefold() == "wal"
        assert int(store.pragma("busy_timeout")) >= 5000
        assert store.schema_version == 2
        assert store.foreign_key_violations() == []
    finally:
        store.close()


def test_domain_values_round_trip_with_utf8_and_typed_json(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        flow = _flow()
        flow_input = _input()
        task = _task()
        question = PendingQuestion(
            id="question-001",
            flow_id=flow.id,
            task_id=task.id,
            kind=QuestionKind.TASK_CLARIFICATION,
            question="请确认测试深度",
            expected_answer_schema={"type": "string", "enum": ["浅", "深"]},
        )
        approval = ApprovalRequest(
            id="approval-001",
            flow_id=flow.id,
            task_id=task.id,
            action_ids=("act-001",),
            truth_version=2,
            decision_schema={"allowed": ["approved", "rejected"]},
        )
        memory = FlowMemorySnapshot(
            id="memory-001",
            flow_id=flow.id,
            task_id=task.id,
            version=1,
            authorized_scope_hash="scope-hash",
            assets=({"host": "example.test", "标签": "生产"},),
            evidence_refs=("sha256:evidence",),
            blackboard_summary={"摘要": "已验证"},
        )

        with store.unit_of_work() as uow:
            uow.flows.add(flow)
            stored_input, created = uow.inputs.add(flow_input)
            uow.tasks.add(task)
            uow.questions.add(question)
            uow.approvals.add(approval)
            uow.memory.add(memory)
            event = uow.events.append(
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    input_id=flow_input.id,
                    event_type="task.created",
                    payload={"标题": "安全评估"},
                )
            )

        assert created is True
        assert stored_input == flow_input
        assert event.sequence == 1
        assert uow.committed_events == (event,)

        with store.unit_of_work() as uow:
            assert uow.flows.require(flow.id) == flow
            assert uow.inputs.require(flow_input.id) == flow_input
            assert uow.tasks.require(task.id) == task
            assert uow.questions.require(question.id) == question
            assert uow.approvals.require(approval.id) == approval
            assert uow.memory.require(memory.id) == memory
            assert uow.events.list(flow.id)[0].payload == {"标题": "安全评估"}
    finally:
        store.close()


def test_duplicate_idempotency_returns_existing_input_without_extra_task(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        with store.unit_of_work() as uow:
            uow.flows.add(_flow())
            first, created = uow.inputs.add(_input())
            if created:
                uow.tasks.add(_task())

        with store.unit_of_work() as uow:
            duplicate, duplicate_created = uow.inputs.add(
                _input(input_id="input-duplicate", idempotency_key="idem-001")
            )
            if duplicate_created:
                uow.tasks.add(_task(task_id="task-duplicate", input_id=duplicate.id))

        assert duplicate == first
        assert duplicate_created is False
        with store.unit_of_work() as uow:
            assert len(uow.inputs.list_for_flow("flow-001")) == 1
            assert len(uow.tasks.list_for_flow("flow-001")) == 1
    finally:
        store.close()


def test_list_for_flow_preserves_fifo_for_equal_timestamps(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    created_at = "2026-08-03T09:00:00+00:00"
    first = replace(
        _input(
            input_id="input-z-first",
            idempotency_key="idem-first",
            status=InputStatus.QUEUED,
        ),
        queue_sequence=1,
        created_at=created_at,
    )
    second = replace(
        _input(
            input_id="input-a-second",
            idempotency_key="idem-second",
            status=InputStatus.QUEUED,
        ),
        queue_sequence=2,
        created_at=created_at,
    )
    try:
        with store.unit_of_work() as uow:
            uow.flows.add(_flow())
            uow.inputs.add(first)
            uow.inputs.add(second)

        with store.unit_of_work() as uow:
            assert [item.id for item in uow.inputs.list_for_flow("flow-001")] == [
                first.id,
                second.id,
            ]
    finally:
        store.close()


def test_transaction_failure_rolls_back_state_and_event(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        uow = store.unit_of_work()
        with pytest.raises(RuntimeError, match="force rollback"):
            with uow:
                uow.flows.add(_flow())
                uow.events.append(
                    NewFlowEvent(flow_id="flow-001", event_type="flow.created")
                )
                raise RuntimeError("force rollback")

        assert uow.committed_events == ()
        with store.unit_of_work() as check:
            assert check.flows.get("flow-001") is None
            assert check.events.list("flow-001") == []
    finally:
        store.close()


def test_event_sequence_remains_increasing_after_reopen(tmp_path) -> None:
    path = tmp_path / "flow.sqlite"
    store = FlowStore(path)
    with store.unit_of_work() as uow:
        uow.flows.add(_flow())
        first = uow.events.append(
            NewFlowEvent(flow_id="flow-001", event_type="flow.created")
        )
    store.close()

    reopened = FlowStore(path)
    try:
        with reopened.unit_of_work() as uow:
            second = uow.events.append(
                NewFlowEvent(flow_id="flow-001", event_type="flow.status_changed")
            )
        assert second.sequence == first.sequence + 1
        assert [event.sequence for event in uow.committed_events] == [2]
    finally:
        reopened.close()


def test_competing_claims_cannot_acquire_same_task_or_input(tmp_path) -> None:
    path = tmp_path / "flow.sqlite"
    first_store = FlowStore(path)
    second_store = FlowStore(path)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    try:
        with first_store.unit_of_work() as uow:
            uow.flows.add(_flow())
            uow.inputs.add(_input(status=InputStatus.QUEUED))
            uow.tasks.add(_task(status=TaskStatus.QUEUED))

        with first_store.unit_of_work() as uow:
            first_task_claim = uow.tasks.claim(
                "task-001",
                owner="worker-001",
                lease_expires_at=expires_at,
            )
            first_input_claim = uow.inputs.claim_oldest_queued("flow-001")

        with second_store.unit_of_work() as uow:
            second_task_claim = uow.tasks.claim(
                "task-001",
                owner="worker-002",
                lease_expires_at=expires_at,
            )
            second_input_claim = uow.inputs.claim_oldest_queued("flow-001")

        assert first_task_claim is not None
        assert first_task_claim.lease_owner == "worker-001"
        assert first_input_claim is not None
        assert first_input_claim.status is InputStatus.PROCESSING
        assert second_task_claim is None
        assert second_input_claim is None
    finally:
        first_store.close()
        second_store.close()


def test_nested_unit_of_work_is_rejected(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        with store.unit_of_work():
            with pytest.raises(RuntimeError, match="nested unit_of_work"):
                with store.unit_of_work():
                    pass
            with pytest.raises(RuntimeError, match="nested unit_of_work"):
                with store.unit_of_work():
                    pass
    finally:
        store.close()
