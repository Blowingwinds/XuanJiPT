"""Unified execution boundary for ready Stage 2 Actions."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.mock_exploit_validation import (
    build_mock_exploit_validation_delta,
    is_authorized_mock_exploit_validation,
)
from agent_core.operator_library import OperatorLibrary
from agent_core.operator_runtime import OperatorRuntime
from agent_core.scheduler import ready_actions
from agent_core.target_blackboard import apply_blackboard_delta

def execute_ready_actions(
    state: dict[str, Any],
    *,
    operator_runtime: OperatorRuntime | None = None,
) -> dict[str, Any]:
    next_state = deepcopy(state)
    dag = next_state.get("ptt_dag") or {}
    runtime = operator_runtime or _default_operator_runtime()
    target_blackboard = next_state.get("target_blackboard") or {
        "target": _target_from_dag(dag),
        "truth_version": 0,
        "targets": {},
        "blackboard_deltas": [],
    }

    executed_action_ids: list[str] = []
    skipped_action_ids: list[str] = []
    for action in ready_actions(dag):
        operator_id = str(action.get("operator_id") or "")
        if is_authorized_mock_exploit_validation(action):
            delta = build_mock_exploit_validation_delta(action)
            target_blackboard = apply_blackboard_delta(target_blackboard, delta)
            transition_action_status(action, "success", reason="mock_exploit_validation")
            executed_action_ids.append(str(action.get("node_id")))
            continue
        if operator_id not in runtime.library.operators_by_id:
            skipped_action_ids.append(str(action.get("node_id")))
            continue
        delta = runtime.run(action)
        target_blackboard = apply_blackboard_delta(target_blackboard, delta)
        transition_action_status(action, "success", reason="operator_runtime_observed")
        executed_action_ids.append(str(action.get("node_id")))

    next_state["target_blackboard"] = target_blackboard
    next_state["blackboard_deltas"] = list(target_blackboard.get("blackboard_deltas", []))
    next_state["truth_version"] = int(target_blackboard.get("truth_version", 0))
    next_state["action_executor_results"] = {
        "executed_action_ids": executed_action_ids,
        "skipped_action_ids": skipped_action_ids,
    }
    return next_state


def _default_operator_runtime() -> OperatorRuntime:
    library = OperatorLibrary.from_files(
        "knowledge_base/operators/atomic_actions.yaml",
        "knowledge_base/operators/operator_workflows.yaml",
    )
    return OperatorRuntime(library)


def _target_from_dag(dag: dict[str, Any]) -> str:
    for node in dag.get("nodes", []):
        if node.get("level") == "Action" and node.get("target"):
            return str(node["target"])
    return "unknown"
