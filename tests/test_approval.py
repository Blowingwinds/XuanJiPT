import pytest

from ptt_orchestrator.core.approval import apply_approval_decision
from ptt_orchestrator.core.blackboard import Blackboard


def _approval_policy() -> dict:
    return {
        "decisions": {
            "allowed_values": ["approved", "rejected", "hold"],
            "approved_next_status": "ready",
            "rejected_next_status": "skipped",
            "hold_next_status": "waiting_approval",
        },
        "records": {
            "require_reviewer": True,
            "require_reason": True,
            "store_approval_events": True,
        },
    }


def _dag() -> dict:
    return {
        "graph_id": "ptt-dag-approval-test",
        "nodes": [
            {
                "node_id": "act-approval",
                "level": "Action",
                "name": "weak_credential_check",
                "operator_id": "op_weak_credential_check",
                "status": "waiting_approval",
                "requires_human_approval": True,
            },
            {
                "node_id": "act-ready",
                "level": "Action",
                "name": "host_discovery",
                "operator_id": "op_host_discovery",
                "status": "ready",
                "requires_human_approval": False,
            },
        ],
    }


def _node(dag: dict, node_id: str) -> dict:
    return next(node for node in dag["nodes"] if node["node_id"] == node_id)


def test_approved_decision_moves_waiting_action_to_ready_and_records_event() -> None:
    dag = _dag()
    blackboard = Blackboard()

    result = apply_approval_decision(
        dag,
        "act-approval",
        "approved",
        reviewer="alice",
        reason="authorized lab scope",
        blackboard=blackboard,
        approval_policy=_approval_policy(),
    )

    assert result == {"action_id": "act-approval", "decision": "approved", "status": "ready"}
    assert _node(dag, "act-approval")["status"] == "ready"
    assert blackboard.events[-1]["event_type"] == "approval_approved"
    assert blackboard.events[-1]["details"]["reviewer"] == "alice"
    assert blackboard.events[-1]["details"]["reason"] == "authorized lab scope"


def test_rejected_decision_moves_waiting_action_to_skipped() -> None:
    dag = _dag()

    result = apply_approval_decision(
        dag,
        "act-approval",
        "rejected",
        reviewer="alice",
        reason="not authorized",
        blackboard=Blackboard(),
        approval_policy=_approval_policy(),
    )

    assert result["status"] == "skipped"
    assert _node(dag, "act-approval")["status"] == "skipped"


def test_hold_decision_keeps_waiting_action_in_waiting_approval() -> None:
    dag = _dag()

    result = apply_approval_decision(
        dag,
        "act-approval",
        "hold",
        reviewer="alice",
        reason="needs more review",
        blackboard=Blackboard(),
        approval_policy=_approval_policy(),
    )

    assert result["status"] == "waiting_approval"
    assert _node(dag, "act-approval")["status"] == "waiting_approval"


def test_non_waiting_action_cannot_be_approved() -> None:
    with pytest.raises(ValueError, match="not waiting for approval"):
        apply_approval_decision(
            _dag(),
            "act-ready",
            "approved",
            reviewer="alice",
            reason="authorized",
            blackboard=Blackboard(),
            approval_policy=_approval_policy(),
        )


def test_unknown_action_id_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown action_id"):
        apply_approval_decision(
            _dag(),
            "missing",
            "approved",
            reviewer="alice",
            reason="authorized",
            blackboard=Blackboard(),
            approval_policy=_approval_policy(),
        )


def test_invalid_decision_is_rejected() -> None:
    with pytest.raises(ValueError, match="invalid approval decision"):
        apply_approval_decision(
            _dag(),
            "act-approval",
            "defer",
            reviewer="alice",
            reason="authorized",
            blackboard=Blackboard(),
            approval_policy=_approval_policy(),
        )


def test_missing_reviewer_is_rejected_when_required() -> None:
    with pytest.raises(ValueError, match="reviewer is required"):
        apply_approval_decision(
            _dag(),
            "act-approval",
            "approved",
            reviewer="",
            reason="authorized",
            blackboard=Blackboard(),
            approval_policy=_approval_policy(),
        )


def test_missing_reason_is_rejected_when_required() -> None:
    with pytest.raises(ValueError, match="reason is required"):
        apply_approval_decision(
            _dag(),
            "act-approval",
            "approved",
            reviewer="alice",
            reason="",
            blackboard=Blackboard(),
            approval_policy=_approval_policy(),
        )
