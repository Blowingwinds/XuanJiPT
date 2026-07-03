"""Safe mock execution loop for scheduled Action nodes."""

from __future__ import annotations

from typing import Any

from ptt_orchestrator.adapters.base import BaseToolAdapter

from .blackboard import Blackboard
from .scheduler import ready_actions


def run_execution_tick(
    dag: dict[str, Any],
    *,
    adapter: BaseToolAdapter,
    blackboard: Blackboard,
    execution_policy: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Run one scheduler/adapter/blackboard tick.

    This phase-one loop is intentionally narrow: it executes only the supplied
    adapter, stores structured mock results, and updates Action status.
    """

    selected = ready_actions(dag, execution_policy=execution_policy)
    summary: dict[str, list[str]] = {
        "selected": [action["node_id"] for action in selected],
        "succeeded": [],
        "failed": [],
    }

    for action in selected:
        action_id = action["node_id"]
        action["status"] = "running"

        if not adapter.supports(action.get("operator_id", "")):
            result = {"status": "failed", "error": "adapter does not support operator"}
        else:
            command = adapter.build_command(action)
            raw_result = adapter.execute(command)
            result = adapter.parse_result(raw_result)

        status = "success" if result.get("status") == "success" else "failed"
        action["status"] = status
        blackboard.record_action_result(action_id, result)
        blackboard.record_event(
            f"action_{status}",
            action_id,
            {"operator_id": action.get("operator_id"), "status": status},
        )
        summary["succeeded" if status == "success" else "failed"].append(action_id)

    return summary
