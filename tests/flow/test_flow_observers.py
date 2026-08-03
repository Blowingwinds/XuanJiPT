from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from agent_core.flow_models import FlowEvent, utc_now
from agent_core.flow_observers import (
    NoOpOrchestrationObserver,
    OrchestrationEventProjector,
    ProjectionContext,
)
from agent_core.stage6_runtime import _execute_node


class CollectingSink:
    def __init__(self) -> None:
        self.events: list[FlowEvent] = []

    def emit(self, value):
        event = FlowEvent(
            sequence=len(self.events) + 1,
            event_id=value.event_id,
            flow_id=value.flow_id,
            task_id=value.task_id,
            input_id=value.input_id,
            action_id=value.action_id,
            event_type=value.event_type,
            source=value.source,
            severity=value.severity,
            correlation_id=value.correlation_id,
            causation_id=value.causation_id,
            payload=value.payload,
            created_at=utc_now(),
        )
        self.events.append(event)
        return event


def _context() -> ProjectionContext:
    return ProjectionContext(
        flow_id="flow-001",
        task_id="task-001",
        input_id="input-001",
        truth_version=7,
        run_attempt=2,
    )


def _action(action_id: str, status: str, **values) -> dict:
    return {
        "node_id": action_id,
        "level": "Action",
        "operator_id": f"op-{action_id}",
        "target": "example.test",
        "status": status,
        **values,
    }


def test_projects_action_lifecycle_from_before_and_after_snapshots() -> None:
    before = {
        "ptt_dag": {
            "nodes": [
                _action("act-ready", "pending"),
                _action("act-leased", "ready"),
                _action("act-started", "leased"),
                _action("act-completed", "running"),
                _action("act-failed", "running"),
            ]
        }
    }
    after = {
        "ptt_dag": {
            "nodes": [
                _action("act-ready", "ready"),
                _action("act-leased", "leased", lease_id="lease-001"),
                _action("act-started", "running"),
                _action("act-completed", "success"),
                _action("act-failed", "failed", status_reason="tool_failed"),
            ]
        }
    }

    events = OrchestrationEventProjector().project(before, after, _context())

    assert {(event.action_id, event.event_type) for event in events} == {
        ("act-ready", "action.ready"),
        ("act-leased", "action.leased"),
        ("act-started", "action.started"),
        ("act-completed", "action.completed"),
        ("act-failed", "action.failed"),
    }
    assert all(event.payload["truth_version"] == 7 for event in events)
    assert all(event.payload["run_attempt"] == 2 for event in events)


def test_projects_approval_resolution_and_lease_retry_identifiers() -> None:
    before = {
        "ptt_dag": {"nodes": [_action("act-001", "ready")]},
        "approval_queue": [],
        "approval_events": [],
        "lease_events": [],
    }
    after = {
        "ptt_dag": {"nodes": [_action("act-001", "waiting_approval")]},
        "approval_queue": [
            {
                "action_id": "act-001",
                "truth_version_requested": 7,
                "approval_lock_lease_id": "lease-lock-001",
                "status": "pending",
            }
        ],
        "approval_events": [
            {
                "decision_id": "decision-001",
                "action_id": "act-001",
                "decision": "approved",
                "truth_version": 7,
                "next_status": "ready",
            }
        ],
        "lease_events": [
            {
                "event_id": "lease-event-001",
                "event_type": "lease_expired",
                "action_id": "act-001",
                "lease_id": "lease-001",
                "details": {"expires_at": "2026-07-31T00:00:00+00:00"},
            }
        ],
    }

    events = OrchestrationEventProjector().project(before, after, _context())

    required = next(event for event in events if event.event_type == "approval.required")
    resolved = next(event for event in events if event.event_type == "approval.resolved")
    retry = next(
        event
        for event in events
        if event.event_type == "action.ready"
        and event.payload.get("reason") == "lease_expired"
    )
    assert required.payload["approval_lock_lease_id"] == "lease-lock-001"
    assert required.payload["truth_version"] == 7
    assert resolved.payload["decision_id"] == "decision-001"
    assert resolved.payload["decision"] == "approved"
    assert retry.payload["lease_id"] == "lease-001"


def test_tool_projection_uses_only_existing_bounded_result_fields() -> None:
    before = {"ptt_dag": {"nodes": [_action("act-001", "running")]}}
    after = {
        "ptt_dag": {"nodes": [_action("act-001", "success")]},
        "stage3_execution_result": {
            "action_id": "act-001",
            "tool_result": {
                "adapter_name": "safe-http-probe",
                "status": "success",
                "evidence_hash": "sha256:evidence-001",
                "summary": "x" * 1000,
                "authorization": "must-not-leak",
                "raw_stdout": "must-not-leak",
            },
        },
    }

    events = OrchestrationEventProjector(max_summary_chars=80).project(
        before,
        after,
        _context(),
    )

    tool = next(event for event in events if event.event_type == "tool.completed")
    assert tool.payload["adapter_name"] == "safe-http-probe"
    assert tool.payload["status"] == "success"
    assert tool.payload["evidence_hash"] == "sha256:evidence-001"
    assert "TRUNCATED" in tool.payload["summary"]
    assert "authorization" not in tool.payload
    assert "raw_stdout" not in tool.payload


def test_projection_never_mutates_snapshots_and_deduplicates_retry() -> None:
    before = {"ptt_dag": {"nodes": [_action("act-001", "running")]}}
    after = {"ptt_dag": {"nodes": [_action("act-001", "success")]}}
    before_hash = _hash(before)
    after_hash = _hash(after)
    projector = OrchestrationEventProjector()

    first = projector.project(before, after, _context())
    second = projector.project(before, after, _context())

    assert len(first) == 1
    assert second == ()
    assert _hash(before) == before_hash
    assert _hash(after) == after_hash


def test_noop_observer_does_not_change_controlled_runtime_output() -> None:
    state = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "input_id": "input-001",
        "stage3_state": {
            "validation_valid": True,
            "ptt_dag": {"nodes": [_action("act-001", "ready")]},
        },
        "approval_decisions": [],
        "max_ticks": 1,
        "node_trace": [],
    }
    controlled_output = {
        "validation_valid": True,
        "truth_version": 1,
        "ptt_dag": {"nodes": [_action("act-001", "success")]},
        "stage3_runtime_results": {
            "reason": "all_actions_terminal",
            "tick_count": 1,
            "ticks": [],
        },
    }

    def deterministic_runner(initial_state: dict, **kwargs):
        return deepcopy(controlled_output)

    without_projection = _execute_node(
        deepcopy(state),
        default_max_ticks=1,
        stage3_runner=deterministic_runner,
        observer=NoOpOrchestrationObserver(),
        event_sink=None,
    )
    sink = CollectingSink()
    with_projection = _execute_node(
        deepcopy(state),
        default_max_ticks=1,
        stage3_runner=deterministic_runner,
        observer=OrchestrationEventProjector(),
        event_sink=sink,
    )

    assert json.dumps(with_projection, sort_keys=True) == json.dumps(
        without_projection,
        sort_keys=True,
    )
    assert any(event.event_type == "action.completed" for event in sink.events)


def _hash(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
