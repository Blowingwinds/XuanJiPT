from __future__ import annotations

import json

from agent_core.flow_cli import build_flow_application
from agent_core.flow_models import ApprovalDecision, FlowStatus, TaskStatus


class DeterministicAnalyzer:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def analyze(self, raw_text: str) -> dict:
        self.calls.append(raw_text)
        return {
            "intent_class": "penetration_test",
            "assessment_intent": "basic_security_assessment",
            "requires_target": False,
            "extracted_targets": ["192.168.56.10"],
            "constraints": {
                "allow_high_risk": True,
                "max_risk_level": "high",
                "enable_exploit_validation": True,
                "exploit_validation_mode": "mock",
            },
            "reason": "deterministic offline acceptance",
            "language": "en",
            "title": "Offline acceptance assessment",
            "scope_quality": "explicit",
        }


def _approve_pending(application, flow_id: str) -> str:
    with application.store.unit_of_work() as uow:
        approval = uow.approvals.pending_for_flow(flow_id)
        assert approval is not None
    application.service.resolve_approval(
        flow_id,
        approval.id,
        [
            ApprovalDecision(
                action_id=action_id,
                decision="approved",
                reason="offline acceptance authorization",
                actor_id="acceptance-reviewer",
            )
            for action_id in approval.action_ids
        ],
        truth_version=approval.truth_version,
    )
    return approval.id


def _approve_until_finished(application, flow_id: str, *, limit: int = 10) -> int:
    approvals = 0
    while approvals < limit:
        with application.store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            if flow.status is FlowStatus.FINISHED:
                return approvals
            assert flow.status is FlowStatus.WAITING_APPROVAL
        _approve_pending(application, flow_id)
        approvals += 1
    raise AssertionError("Flow did not finish within the approval limit")


def test_offline_restart_replay_approval_and_second_task_memory(tmp_path) -> None:
    db_path = tmp_path / "flow.sqlite"
    checkpoint_path = tmp_path / "checkpoint.sqlite"
    analyzer = DeterministicAnalyzer()

    first = build_flow_application(
        db_path,
        checkpoint_path=checkpoint_path,
        analyzer=analyzer,
        worker_id="offline-worker-before-restart",
    )
    created = first.service.create_flow(
        "Assess 192.168.56.10 with controlled validation",
        idempotency_key="offline-task-1",
    )
    replay_after = created.last_committed_event_sequence
    with first.store.unit_of_work() as uow:
        flow = uow.flows.require(created.flow_id)
        first_task = uow.tasks.require(created.task_id)
        first_approval = uow.approvals.pending_for_flow(flow.id)
        assert flow.status is FlowStatus.WAITING_APPROVAL
        assert first_task.status is TaskStatus.WAITING_APPROVAL
        assert first_approval is not None
    first_thread = first_task.thread_id
    first.close()

    reopened = build_flow_application(
        db_path,
        checkpoint_path=checkpoint_path,
        analyzer=analyzer,
        worker_id="offline-worker-after-restart",
    )
    try:
        replayed = reopened.store.read_events(
            created.flow_id,
            after_sequence=replay_after,
        )
        assert replayed
        assert [event.sequence for event in replayed] == sorted(
            event.sequence for event in replayed
        )
        assert any(event.event_type == "approval.required" for event in replayed)

        first_approval_count = _approve_until_finished(reopened, created.flow_id)
        assert first_approval_count >= 1
        with reopened.store.unit_of_work() as uow:
            flow_after_first = uow.flows.require(created.flow_id)
            assert flow_after_first.status is FlowStatus.FINISHED
            assert flow_after_first.memory_version == 1

        second = reopened.service.submit_input(
            created.flow_id,
            "Run a second assessment using verified Flow memory",
            idempotency_key="offline-task-2",
        )
        with reopened.store.unit_of_work() as uow:
            second_task = uow.tasks.require(second.task_id)
            assert second_task.thread_id != first_thread
            assert second_task.memory_version_read == 1
            assert second_task.request_snapshot["memory_context"]["memory_version"] == 1

        second_approval_count = _approve_until_finished(reopened, created.flow_id)
        assert second_approval_count >= 1
        with reopened.store.unit_of_work() as uow:
            final_flow = uow.flows.require(created.flow_id)
            final_task = uow.tasks.require(second.task_id)
            memories = uow.memory.latest_for_flow(created.flow_id)
            events = uow.events.list(created.flow_id)
            assert final_flow.status is FlowStatus.FINISHED
            assert final_flow.memory_version == 2
            assert final_task.status is TaskStatus.FINISHED
            assert memories is not None and memories.version == 2
            assert len(uow.tasks.list_for_flow(created.flow_id)) == 2
            assert len({event.sequence for event in events}) == len(events)
            summary = {
                "analyzer_calls": len(analyzer.calls),
                "event_count": len(events),
                "final_memory_version": final_flow.memory_version,
                "first_approval_count": first_approval_count,
                "max_event_sequence": events[-1].sequence,
                "replayed_count": len(replayed),
                "second_approval_count": second_approval_count,
                "task_count": len(uow.tasks.list_for_flow(created.flow_id)),
                "thread_count": len(
                    {
                        task.thread_id
                        for task in uow.tasks.list_for_flow(created.flow_id)
                    }
                ),
            }
    finally:
        reopened.close()

    assert analyzer.calls == [
        "Assess 192.168.56.10 with controlled validation",
        "Run a second assessment using verified Flow memory",
    ]
    print(json.dumps(summary, sort_keys=True))
