"""Action status transition helpers for PTT-DAG runtime state."""

from __future__ import annotations

from typing import Any

from dag_builder.models import (
    ACTION_STATUSES,
    APPROVAL_RESOLUTION_STATUSES,
    HISTORICAL_ACTION_STATUSES,
    PRUNABLE_ACTION_STATUSES,
)


def transition_action_status(
    action: dict[str, Any],
    next_status: str,
    *,
    reason: str | None = None,
) -> None:
    """Apply a guarded status transition to one Action node."""

    if action.get("level") != "Action":
        raise ValueError("status transitions are only supported for Action nodes")

    current_status = action.get("status", "pending")
    _validate_status(current_status)
    _validate_status(next_status)
    _validate_transition(current_status, next_status)

    action["status"] = next_status
    if reason:
        action["status_reason"] = reason


def _validate_status(status: str) -> None:
    if status not in ACTION_STATUSES:
        raise ValueError(f"unknown Action status: {status}")


def _validate_transition(current_status: str, next_status: str) -> None:
    if current_status in HISTORICAL_ACTION_STATUSES and next_status != current_status:
        raise ValueError(
            f"historical Action status cannot transition: {current_status} -> {next_status}"
        )

    if next_status == "pruned" and current_status not in PRUNABLE_ACTION_STATUSES:
        raise ValueError(f"cannot transition Action status: {current_status} -> {next_status}")

    if (
        current_status == "waiting_approval"
        and next_status not in APPROVAL_RESOLUTION_STATUSES
    ):
        raise ValueError(
            "waiting_approval Action may only transition to ready, skipped, or waiting_approval"
        )
