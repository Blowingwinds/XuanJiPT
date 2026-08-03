from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from agent_core.flow_models import (
    ApprovalDecision,
    Flow,
    FlowEvent,
    FlowInput,
    FlowMemorySnapshot,
    FlowStatus,
    FlowTaskRequest,
    InputStatus,
    InputType,
    NewFlowEvent,
    Task,
    TaskStatus,
    public_serialize,
    transition_flow,
    transition_task,
    utc_now,
)


def test_invalid_flow_transition_names_source_and_destination() -> None:
    flow = Flow(id="flow-001", title="Assessment")

    with pytest.raises(
        ValueError,
        match="invalid Flow transition: created -> finished",
    ):
        transition_flow(flow, FlowStatus.FINISHED)


def test_invalid_task_transition_names_source_and_destination() -> None:
    task = Task(
        id="task-001",
        flow_id="flow-001",
        origin_input_id="input-001",
        title="Assessment",
        goal="Assess example.test",
        thread_id="thread-001",
    )

    with pytest.raises(
        ValueError,
        match="invalid Task transition: created -> finished",
    ):
        transition_task(task, TaskStatus.FINISHED)


def test_valid_transitions_return_new_frozen_values() -> None:
    flow = Flow(id="flow-001", title="Assessment")
    task = Task(
        id="task-001",
        flow_id=flow.id,
        origin_input_id="input-001",
        title="Assessment",
        goal="Assess example.test",
        thread_id="thread-001",
    )

    running_flow = transition_flow(
        flow,
        FlowStatus.RUNNING,
        active_task_id=task.id,
    )
    queued_task = transition_task(task, TaskStatus.QUEUED)
    running_task = transition_task(queued_task, TaskStatus.RUNNING)

    assert flow.status is FlowStatus.CREATED
    assert running_flow.status is FlowStatus.RUNNING
    assert running_flow.active_task_id == task.id
    assert running_task.started_at
    with pytest.raises(FrozenInstanceError):
        running_flow.title = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("factory", "message"),
    [
        (
            lambda: FlowInput(
                id="input-001",
                flow_id="flow-001",
                input_type=InputType.TASK_REQUEST,
                raw_text="",
                status=InputStatus.RECEIVED,
                idempotency_key="idem-001",
            ),
            "raw_text is required",
        ),
        (
            lambda: FlowInput(
                id="input-001",
                flow_id="flow-001",
                input_type=InputType.TASK_REQUEST,
                raw_text="Assess example.test",
                status=InputStatus.RECEIVED,
                idempotency_key=" ",
            ),
            "idempotency_key is required",
        ),
        (
            lambda: NewFlowEvent(flow_id="", event_type="flow.created"),
            "flow_id is required",
        ),
        (
            lambda: NewFlowEvent(flow_id="flow-001", event_type=""),
            "event_type is required",
        ),
    ],
)
def test_empty_required_domain_values_are_rejected(factory, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        factory()


def test_executable_task_request_requires_authorized_scope() -> None:
    with pytest.raises(ValueError, match="authorized_scope is required"):
        FlowTaskRequest(
            flow_id="flow-001",
            task_id="task-001",
            input_id="input-001",
            thread_id="thread-001",
            raw_text="Assess the target",
            goal="Assess the target",
            intent="basic_security_assessment",
            authorized_scope=(),
            constraints={},
            memory_context={},
            memory_version=0,
            model_provider=None,
        )


def test_stage6_state_uses_explicit_scope_and_never_synthesizes_assets() -> None:
    request = FlowTaskRequest(
        flow_id="flow-001",
        task_id="task-001",
        input_id="input-001",
        thread_id="thread-001",
        raw_text="Assess example.test",
        goal="Assess example.test",
        intent="basic_security_assessment",
        authorized_scope=("example.test",),
        constraints={"non_destructive": True},
        memory_context={"services": []},
        memory_version=2,
        model_provider="local-test",
    )

    state = request.to_stage6_state()

    assert state["flow_id"] == "flow-001"
    assert state["thread_id"] == "thread-001"
    assert state["authorized_scope"] == ["example.test"]
    assert state["memory_version"] == 2
    assert state["request"]["scope"] == ["example.test"]
    assert "known_assets" not in state["request"]


def test_public_serialization_redacts_sensitive_nested_keys() -> None:
    payload = public_serialize(
        {
            "password": "p",
            "nested": {
                "api_token": "t",
                "credential_value": "c",
                "Authorization": "Bearer secret",
                "safe": "visible",
            },
        }
    )

    assert payload == {
        "password": "[REDACTED]",
        "nested": {
            "api_token": "[REDACTED]",
            "credential_value": "[REDACTED]",
            "Authorization": "[REDACTED]",
            "safe": "visible",
        },
    }


def test_timestamps_are_utc_and_memory_versions_are_validated() -> None:
    timestamp = utc_now()
    parsed = datetime.fromisoformat(timestamp)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timezone.utc.utcoffset(parsed)

    with pytest.raises(ValueError, match="created_at must be a UTC timestamp"):
        Flow(
            id="flow-001",
            title="Assessment",
            created_at="2026-07-31T10:00:00",
        )

    with pytest.raises(ValueError, match="memory_version must be non-negative"):
        Flow(id="flow-001", title="Assessment", memory_version=-1)

    with pytest.raises(ValueError, match="version must be positive"):
        FlowMemorySnapshot(
            id="memory-001",
            flow_id="flow-001",
            task_id="task-001",
            version=0,
            authorized_scope_hash="scope-hash",
        )


def test_event_and_approval_values_validate_sequence_and_decision() -> None:
    with pytest.raises(ValueError, match="sequence must be positive"):
        FlowEvent(
            sequence=0,
            event_id="event-001",
            flow_id="flow-001",
            event_type="flow.created",
        )

    with pytest.raises(ValueError, match="unsupported approval decision"):
        ApprovalDecision(
            action_id="act-001",
            decision="continue",
            reason="natural language is not approval",
            actor_id="user-001",
        )
