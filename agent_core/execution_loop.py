"""Safe mock execution loop for scheduled Action nodes."""

from __future__ import annotations

from typing import Any

from tool_library.integration import (
    abstract_action_from_node,
    has_semantic_candidate,
    semantic_result_to_core_result,
    sync_semantic_result_to_core_blackboard,
)
from tool_library.legacy_adapters.base import BaseToolAdapter

from .action_status import transition_action_status
from .scheduler import ready_actions
from .state import Blackboard


def run_execution_tick(
    dag: dict[str, Any],
    *,
    adapter: BaseToolAdapter,
    blackboard: Blackboard,
    execution_policy: dict[str, Any] | None = None,
    semantic_engine: Any | None = None,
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
        transition_action_status(action, "running")

        if semantic_engine is not None and has_semantic_candidate(action, semantic_engine):
            semantic_action = abstract_action_from_node(action)
            invocation_result = semantic_engine.invoke(semantic_action)
            result = semantic_result_to_core_result(invocation_result)
            sync_semantic_result_to_core_blackboard(blackboard, invocation_result)
        elif not adapter.supports(action.get("operator_id", "")):
            result = {"status": "failed", "error": "adapter does not support operator"}
        else:
            command = adapter.build_command(action)
            raw_result = adapter.execute(command)
            result = adapter.parse_result(raw_result)

        status = "success" if result.get("status") == "success" else "failed"
        transition_action_status(action, status)
        blackboard.record_action_result(action_id, result)
        blackboard.record_event(
            f"action_{status}",
            action_id,
            {"operator_id": action.get("operator_id"), "status": status},
        )
        summary["succeeded" if status == "success" else "failed"].append(action_id)

    return summary
