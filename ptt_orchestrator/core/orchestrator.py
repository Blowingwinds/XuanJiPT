"""Small orchestration entry points for phase-one mock assessments."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from ptt_orchestrator.adapters.mock_adapter import MockAdapter

from .approval import apply_approval_decision
from .blackboard import Blackboard
from .execution_loop import run_execution_tick
from .loaders import load_json, load_yaml
from .planner import plan_from_route
from .route_selector import select_route
from .scheduler import ready_actions, release_ready_actions
from .validator import validate_ptt_dag


def run_mock_assessment(
    request_or_path: dict[str, Any] | str | Path,
    *,
    approvals: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run route selection, planning, validation, and mock execution."""

    request = _load_request(request_or_path)
    routes = load_yaml("data/route_templates.yaml")["routes"]
    mapping = load_yaml("data/technique_operator_mapping.yaml")
    operators = load_yaml("data/operator_templates.yaml")["operators"]
    tools = load_yaml("data/tool_registry.yaml")["tools"]
    safety_policy = load_yaml("config/safety_policy.yaml")
    approval_policy = load_yaml("config/approval_policy.yaml")
    validation_policy = load_yaml("config/validation_policy.yaml")
    execution_policy = load_yaml("config/execution_policy.yaml")

    route_selection = select_route(request, routes)
    if route_selection.route is None:
        return {
            "selected_route_id": None,
            "route_selection_reason": route_selection.reason,
            "validation_valid": False,
            "validation_errors": ["no route selected"],
            "tick_count": 0,
            "action_result_ids": [],
            "action_status_counts": {},
            "approval_decisions": [],
            "remaining_schedulable_actions": 0,
        }

    dag = plan_from_route(
        request,
        route_selection.route,
        mapping,
        operators,
        safety_policy=safety_policy,
        approval_policy=approval_policy,
    )
    validation = validate_ptt_dag(
        dag,
        routes,
        mapping,
        operators,
        tools,
        validation_policy=validation_policy,
        safety_policy=safety_policy,
        approval_policy=approval_policy,
        allowed_route_ids=request.get("constraints", {}).get("allowed_route_ids"),
        allow_disabled_routes=bool(request.get("allow_disabled_routes")),
    )

    blackboard = Blackboard()
    tick_count = 0
    approval_decisions: list[dict[str, str]] = []
    if validation.valid:
        approval_decisions = _apply_approval_decisions(
            dag,
            approvals or {},
            blackboard,
            approval_policy,
        )
        tick_count = _run_until_quiescent(dag, blackboard, execution_policy)

    action_nodes = [node for node in dag["nodes"] if node.get("level") == "Action"]
    status_counts = Counter(node.get("status", "unknown") for node in action_nodes)
    remaining = ready_actions(dag, execution_policy=execution_policy) if validation.valid else []

    return {
        "selected_route_id": route_selection.route["route_id"],
        "route_selection_reason": route_selection.reason,
        "validation_valid": validation.valid,
        "validation_errors": validation.errors,
        "tick_count": tick_count,
        "action_result_ids": sorted(blackboard.action_results),
        "action_status_counts": dict(status_counts),
        "approval_decisions": approval_decisions,
        "remaining_schedulable_actions": len(remaining),
        "graph_id": dag["graph_id"],
        "node_count": len(dag["nodes"]),
        "edge_count": len(dag["edges"]),
    }


def _load_request(request_or_path: dict[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(request_or_path, dict):
        return dict(request_or_path)
    return load_json(request_or_path)


def _run_until_quiescent(
    dag: dict[str, Any],
    blackboard: Blackboard,
    execution_policy: dict[str, Any],
) -> int:
    adapter = MockAdapter()
    tick_count = 0
    while ready_actions(dag, execution_policy=execution_policy):
        run_execution_tick(
            dag,
            adapter=adapter,
            blackboard=blackboard,
            execution_policy=execution_policy,
        )
        release_ready_actions(dag, execution_policy=execution_policy)
        tick_count += 1
    return tick_count


def _apply_approval_decisions(
    dag: dict[str, Any],
    approvals: dict[str, dict[str, str]],
    blackboard: Blackboard,
    approval_policy: dict[str, Any],
) -> list[dict[str, str]]:
    decisions: list[dict[str, str]] = []
    for action_id, approval in approvals.items():
        decisions.append(
            apply_approval_decision(
                dag,
                action_id,
                approval.get("decision", ""),
                reviewer=approval.get("reviewer", ""),
                reason=approval.get("reason", ""),
                blackboard=blackboard,
                approval_policy=approval_policy,
            )
        )
    return decisions
