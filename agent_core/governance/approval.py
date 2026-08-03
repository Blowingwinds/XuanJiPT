"""Human approval state transitions for blocked Action nodes."""

from __future__ import annotations

from typing import Any

from ..action_status import transition_action_status
from ..state import Blackboard


def apply_approval_decision(
    dag: dict[str, Any],
    action_id: str,
    decision: str,
    *,
    reviewer: str,
    reason: str,
    blackboard: Blackboard,
    approval_policy: dict[str, Any],
) -> dict[str, str]:
    """Apply a human approval decision to one waiting Action.

    This function does not execute tools and does not validate scope. It only
    performs the policy-defined approval state transition and audit recording.
    """

    action = _action_by_id(dag, action_id)
    if action is None:
        raise ValueError(f"unknown action_id: {action_id}")
    if action.get("status") != "waiting_approval":
        raise ValueError(f"action is not waiting for approval: {action_id}")

    _validate_record_fields(reviewer, reason, approval_policy)
    status = _next_status(decision, approval_policy)
    transition_action_status(action, status, reason=reason)

    if approval_policy.get("records", {}).get("store_approval_events", True):
        blackboard.record_event(
            f"approval_{decision}",
            action_id,
            {
                "decision": decision,
                "reviewer": reviewer,
                "reason": reason,
                "next_status": status,
            },
        )

    return {"action_id": action_id, "decision": decision, "status": status}


def _action_by_id(dag: dict[str, Any], action_id: str) -> dict[str, Any] | None:
    for node in dag.get("nodes", []):
        if node.get("node_id") == action_id and node.get("level") == "Action":
            return node
    return None


def _validate_record_fields(
    reviewer: str,
    reason: str,
    approval_policy: dict[str, Any],
) -> None:
    records_policy = approval_policy.get("records", {})
    if records_policy.get("require_reviewer", False) and not reviewer:
        raise ValueError("reviewer is required")
    if records_policy.get("require_reason", False) and not reason:
        raise ValueError("reason is required")


def _next_status(decision: str, approval_policy: dict[str, Any]) -> str:
    decisions_policy = approval_policy.get("decisions", {})
    allowed = set(decisions_policy.get("allowed_values", []))
    if decision not in allowed:
        raise ValueError(f"invalid approval decision: {decision}")
    if decision == "approved":
        return decisions_policy.get("approved_next_status", "ready")
    if decision == "rejected":
        return decisions_policy.get("rejected_next_status", "skipped")
    return decisions_policy.get("hold_next_status", "waiting_approval")
