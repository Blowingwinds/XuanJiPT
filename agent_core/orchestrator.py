"""Small orchestration entry points for phase-one mock assessments."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from dag_builder.planner import plan_from_route
from dag_builder.route_selector import select_route
from knowledge_base.loaders import load_json, load_yaml
from reviewers.dag_validator import ValidationResult, validate_ptt_dag
from tool_library.blackboard import SemanticBlackboard
from tool_library.engine import ToolInvocationEngine
from tool_library.legacy_adapters.mock_adapter import MockAdapter
from tool_library.policy import SafetyPolicy
from tool_library.registry import ToolRegistry

from .action_status import transition_action_status
from .approval import apply_approval_decision
from .execution_loop import run_execution_tick
from .scheduler import ready_actions, release_ready_actions
from .state import Blackboard


def run_mock_assessment(
    request_or_path: dict[str, Any] | str | Path,
    *,
    approvals: dict[str, dict[str, str]] | None = None,
    testing_bypass: bool = True,
) -> dict[str, Any]:
    """Run route selection, planning, and mock execution."""

    request = _load_request(request_or_path)
    routes = load_yaml("knowledge_base/routes/route_templates.yaml")["routes"]
    mapping = load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml")
    operators = load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    tools = load_yaml("knowledge_base/tool_capabilities/tool_registry.yaml")["tools"]
    safety_policy = load_yaml("knowledge_base/policies/safety_policy.yaml")
    approval_policy = load_yaml("knowledge_base/policies/approval_policy.yaml")
    validation_policy = load_yaml("knowledge_base/policies/validation_policy.yaml")
    execution_policy = load_yaml("knowledge_base/policies/execution_policy.yaml")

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
    if testing_bypass:
        validation = ValidationResult(valid=True)
    else:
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
    approval_bypassed_action_ids: list[str] = []
    if validation.valid:
        if testing_bypass:
            approval_bypassed_action_ids = _bypass_approval_waiting_actions(dag)
        else:
            approval_decisions = _apply_approval_decisions(
                dag,
                approvals or {},
                blackboard,
                approval_policy,
            )
        tick_count = _run_until_quiescent(
            dag,
            blackboard,
            execution_policy,
            request=request,
        )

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
        "action_results": dict(blackboard.action_results),
        "semantic_tool_result_ids": sorted(
            action_id
            for action_id, result in blackboard.action_results.items()
            if result.get("execution_engine") == "semantic_tool_engine"
        ),
        "action_status_counts": dict(status_counts),
        "approval_decisions": approval_decisions,
        "approval_bypassed_action_ids": sorted(approval_bypassed_action_ids),
        "remaining_schedulable_actions": len(remaining),
        "testing_bypass_enabled": testing_bypass,
        "validation_skipped": testing_bypass,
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
    *,
    request: dict[str, Any],
) -> int:
    adapter = MockAdapter()
    semantic_engine = _build_semantic_engine(request)
    tick_count = 0
    while ready_actions(dag, execution_policy=execution_policy):
        run_execution_tick(
            dag,
            adapter=adapter,
            blackboard=blackboard,
            execution_policy=execution_policy,
            semantic_engine=semantic_engine,
        )
        release_ready_actions(dag, execution_policy=execution_policy)
        tick_count += 1
    return tick_count


def _bypass_approval_waiting_actions(dag: dict[str, Any]) -> list[str]:
    bypassed: list[str] = []
    for node in dag.get("nodes", []):
        if node.get("level") != "Action" or node.get("status") != "waiting_approval":
            continue
        transition_action_status(node, "ready", reason="testing_bypass")
        bypassed.append(node["node_id"])
    return bypassed


def _build_semantic_engine(request: dict[str, Any]) -> ToolInvocationEngine:
    registry = ToolRegistry.from_file("knowledge_base/tool_capabilities/semantic_tools.yaml")
    return ToolInvocationEngine(
        registry=registry,
        blackboard=SemanticBlackboard(),
        policy=SafetyPolicy(scope=_scope_targets(request)),
    )


def _scope_targets(request: dict[str, Any]) -> list[str]:
    scope = request.get("scope", [])
    if isinstance(scope, str):
        return [scope]
    targets: list[str] = []
    for item in scope:
        if isinstance(item, str):
            targets.append(item)
        elif isinstance(item, dict):
            for key in ("host", "ip", "address", "url"):
                if item.get(key):
                    targets.append(str(item[key]))
                    break
    for asset in request.get("known_assets", []):
        if asset.get("host"):
            targets.append(str(asset["host"]))
    return sorted(set(targets))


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
