"""Stage 2 boundary for accepting Agent-owned PTT plans.

This module is intentionally narrow. It does not execute Actions, write
BlackboardDelta, or perform replanning. Its job is to turn the Stage 1 Agent
``ptt_plan`` payload into the internal PTT-DAG shape and run the existing
template validator before any Stage 2 runtime work begins.
"""

from __future__ import annotations

from typing import Any

from dag_builder.models import PTTEdge, PTTDAG, PTTNode
from knowledge_base.loaders import load_yaml
from reviewers.dag_validator import validate_ptt_dag

from ..execution.mock_exploit_validation import (
    MOCK_EXPLOIT_VALIDATION_OPERATOR_IDS,
    mock_exploit_validation_enabled,
)


def accept_stage1_ptt_plan(agent_reply: dict[str, Any]) -> dict[str, Any]:
    """Normalize and validate a Stage 1 Agent ``ptt_plan`` for Stage 2.

    The returned state is the Stage 2 first-step contract: either a validated
    internal PTT-DAG, or validation errors and no runtime DAG.
    """

    context = _load_validation_context()
    errors = _preflight_errors(agent_reply)
    if errors:
        return _rejected_state(errors)

    dag = _ptt_plan_to_internal_dag(agent_reply, context["operators"])
    request = agent_reply.get("planning_request") or {}
    safety_policy = _safety_policy_for_request(context["safety_policy"], request)
    validation = validate_ptt_dag(
        dag,
        context["routes"],
        context["mapping"],
        context["operators"],
        context["tools"],
        validation_policy=context["validation_policy"],
        safety_policy=safety_policy,
        approval_policy=context["approval_policy"],
        allowed_route_ids=request.get("constraints", {}).get("allowed_route_ids"),
        allow_disabled_routes=bool(request.get("allow_disabled_routes")),
    )
    if not validation.valid:
        return _rejected_state(validation.errors)

    return {
        "stage": "stage2_contract",
        "input_type": "ptt_plan",
        "selected_route_id": dag["selected_route_id"],
        "ptt_dag": dag,
        "validation_valid": True,
        "validation_errors": [],
        "blackboard_snapshot": {},
        "blackboard_deltas": [],
        "truth_version": 0,
        "dag_patch_proposals": [],
        "pruning_events": [],
        "replan_required": False,
        "execution_results": {},
    }


def _preflight_errors(agent_reply: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if agent_reply.get("type") != "ptt_plan":
        errors.append("Stage 2 input must be type=ptt_plan")
    ptt_tree = agent_reply.get("ptt_tree")
    if not isinstance(ptt_tree, dict):
        errors.append("Stage 2 input must include ptt_tree object")
        return errors

    if not ptt_tree.get("route_id"):
        errors.append("ptt_tree.route_id is required")
    for tactic_index, tactic in enumerate(ptt_tree.get("tactics", []), start=1):
        if not tactic.get("tactic_id"):
            errors.append(f"ptt_tree.tactics[{tactic_index}].tactic_id is required")
        for technique_index, technique in enumerate(tactic.get("techniques", []), start=1):
            if not technique.get("technique_id"):
                errors.append(
                    "ptt_tree.tactics"
                    f"[{tactic_index}].techniques[{technique_index}].technique_id is required"
                )
            for action_index, action in enumerate(technique.get("actions", []), start=1):
                path = (
                    "ptt_tree.tactics"
                    f"[{tactic_index}].techniques[{technique_index}].actions[{action_index}]"
                )
                if not action.get("action_id"):
                    errors.append(f"{path}.action_id is required")
                if not action.get("operator_id"):
                    errors.append(f"{path}.operator_id is required")
    return errors


def _ptt_plan_to_internal_dag(
    agent_reply: dict[str, Any],
    operators: list[dict[str, Any]],
) -> dict[str, Any]:
    ptt_tree = agent_reply["ptt_tree"]
    request = agent_reply.get("planning_request") or {}
    constraints = dict(request.get("constraints") or {})
    route_id = str(ptt_tree.get("route_id", ""))
    route_name = str(ptt_tree.get("route_name") or route_id)
    operators_by_id = {operator["operator_id"]: operator for operator in operators}

    graph_id = str(request.get("graph_id") or f"stage2-{_slug(route_id)}")
    goal_id = "goal-001"
    goal_node = PTTNode(
        node_id=goal_id,
        level="Goal",
        name=str(request.get("intent") or route_name),
        description=str(request.get("goal", "")),
        children=[],
        status="pending",
        attributes={"route_id": route_id},
    )

    nodes: list[PTTNode] = [goal_node]
    edges: list[PTTEdge] = []
    action_nodes: dict[str, PTTNode] = {}

    for tactic_index, tactic in enumerate(ptt_tree.get("tactics", []), start=1):
        tactic_id = str(tactic.get("tactic_id", ""))
        tactic_node_id = f"tactic-{_slug(tactic_id) or tactic_index}"
        tactic_node = PTTNode(
            node_id=tactic_node_id,
            level="Tactic",
            name=tactic_id,
            display_name=str(tactic.get("name", "")),
            parent_id=goal_id,
            children=[],
            status="pending",
            attributes={"tactic_id": tactic_id},
        )
        nodes.append(tactic_node)
        goal_node.children.append(tactic_node_id)
        edges.append(PTTEdge(edge_type="contains", source=goal_id, target=tactic_node_id))

        for technique_index, technique in enumerate(tactic.get("techniques", []), start=1):
            technique_id = str(technique.get("technique_id", ""))
            technique_node_id = f"tech-{_slug(technique_id) or technique_index}"
            technique_node = PTTNode(
                node_id=technique_node_id,
                level="Technique",
                name=technique_id,
                display_name=str(technique.get("name", "")),
                parent_id=tactic_node_id,
                children=[],
                status="pending",
                attributes={"technique_id": technique_id},
            )
            nodes.append(technique_node)
            tactic_node.children.append(technique_node_id)
            edges.append(
                PTTEdge(edge_type="contains", source=tactic_node_id, target=technique_node_id)
            )

            for action in technique.get("actions", []):
                action_id = str(action.get("action_id"))
                action_node = _build_action_node(
                    action,
                    action_id,
                    technique_node_id,
                    technique_id,
                    operators_by_id,
                    constraints,
                )
                nodes.append(action_node)
                action_nodes[action_id] = action_node
                technique_node.children.append(action_id)
                edges.append(
                    PTTEdge(edge_type="contains", source=technique_node_id, target=action_id)
                )

    _append_dependency_edges(agent_reply, action_nodes, edges)

    return PTTDAG(
        graph_id=graph_id,
        name=route_name,
        selected_route_id=route_id,
        description=str(request.get("goal", "")),
        nodes=nodes,
        edges=edges,
        metadata={
            "created_by": "stage2_contract_adapter",
            "source": "stage1_agent_ptt_plan",
            "requires_programmatic_validation": True,
        },
    ).to_dict()


def _build_action_node(
    action: dict[str, Any],
    action_id: str,
    technique_node_id: str,
    technique_id: str,
    operators_by_id: dict[str, dict[str, Any]],
    constraints: dict[str, Any],
) -> PTTNode:
    operator_id = str(action.get("operator_id", ""))
    operator = operators_by_id.get(operator_id, {})
    status = str(action.get("status") or "ready")
    depends_on = list(action.get("depends_on") or [])

    attributes: dict[str, Any] = {
        "technique_id": technique_id,
        "operator_id": operator_id,
        "operator_name": action.get("operator_name", ""),
        "target": action.get("target", ""),
        "depends_on": depends_on,
        "expected_outputs": list(action.get("expected_outputs") or []),
        "payload_detail": action.get("payload_detail"),
        "exploit_steps": list(action.get("exploit_steps") or []),
        "credential_attempt_plan": action.get("credential_attempt_plan"),
        "deferred_to": action.get("deferred_to"),
    }
    if operator:
        attributes.update(
            {
                "outputs": list(operator.get("outputs", [])),
                "risk_level": operator.get("risk_level"),
                "requires_human_approval": bool(operator.get("requires_human_approval", False)),
                "allowed_tools": list(operator.get("allowed_tools", [])),
                "category": operator.get("category", ""),
                "side_effects": dict(operator.get("side_effects", {})),
            }
        )
        if operator.get("semantic_action_type"):
            attributes["semantic_action_type"] = operator["semantic_action_type"]
        parameters = dict(action.get("parameters") or {})
        if operator_id in MOCK_EXPLOIT_VALIDATION_OPERATOR_IDS:
            attributes["exploit_validation_mode"] = constraints.get(
                "exploit_validation_mode"
            )
            attributes["mock_exploit_validation_authorized"] = (
                mock_exploit_validation_enabled(constraints)
            )
        for slot in list(operator.get("required_inputs", [])) + list(
            operator.get("optional_inputs", [])
        ):
            if slot in action and action[slot] not in (None, ""):
                attributes[slot] = action[slot]
                parameters.setdefault(slot, action[slot])
        if parameters:
            attributes["parameters"] = parameters

    return PTTNode(
        node_id=action_id,
        level="Action",
        name=str(operator.get("name") or action.get("operator_name") or operator_id),
        display_name=str(operator.get("display_name", "")),
        description=str(operator.get("description", "")),
        parent_id=technique_node_id,
        children=[],
        status=status,
        attributes=attributes,
    )


def _append_dependency_edges(
    agent_reply: dict[str, Any],
    action_nodes: dict[str, PTTNode],
    edges: list[PTTEdge],
) -> None:
    seen = {
        (edge.edge_type, edge.source, edge.target)
        for edge in edges
    }

    for action_id, node in action_nodes.items():
        for dependency_id in node.attributes.get("depends_on", []):
            _append_edge_once(edges, seen, "depends_on", str(dependency_id), action_id)

    explicit_edges = list(agent_reply.get("edges") or [])
    explicit_edges.extend(agent_reply.get("ptt_tree", {}).get("edges") or [])
    for edge in explicit_edges:
        if edge.get("edge_type") != "depends_on":
            continue
        _append_edge_once(
            edges,
            seen,
            "depends_on",
            str(edge.get("from", edge.get("source", ""))),
            str(edge.get("to", edge.get("target", ""))),
        )


def _append_edge_once(
    edges: list[PTTEdge],
    seen: set[tuple[str, str, str]],
    edge_type: str,
    source: str,
    target: str,
) -> None:
    key = (edge_type, source, target)
    if key in seen:
        return
    edges.append(PTTEdge(edge_type=edge_type, source=source, target=target))
    seen.add(key)


def _rejected_state(errors: list[str]) -> dict[str, Any]:
    return {
        "stage": "stage2_contract",
        "input_type": "ptt_plan",
        "selected_route_id": None,
        "ptt_dag": None,
        "validation_valid": False,
        "validation_errors": errors,
        "blackboard_snapshot": {},
        "blackboard_deltas": [],
        "truth_version": 0,
        "dag_patch_proposals": [],
        "pruning_events": [],
        "replan_required": False,
        "execution_results": {},
    }


def _load_validation_context() -> dict[str, Any]:
    return {
        "routes": load_yaml("knowledge_base/routes/route_templates.yaml")["routes"],
        "mapping": load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml"),
        "operators": load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"],
        "tools": load_yaml("knowledge_base/tool_capabilities/tool_registry.yaml")["tools"],
        "safety_policy": load_yaml("knowledge_base/policies/safety_policy.yaml"),
        "approval_policy": load_yaml("knowledge_base/policies/approval_policy.yaml"),
        "validation_policy": load_yaml("knowledge_base/policies/validation_policy.yaml"),
    }


def _safety_policy_for_request(
    base_policy: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    policy = _copy(base_policy)
    scope = policy.setdefault("scope", {})
    allowed_targets = list(scope.get("allowed_targets", []))
    request_scope = request.get("scope", [])
    if isinstance(request_scope, str):
        request_scope = [request_scope]
    for target in request_scope:
        for value in {str(target), _host_from_target(str(target))}:
            if value and value not in allowed_targets:
                allowed_targets.append(value)
    scope["allowed_targets"] = allowed_targets
    return policy


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


def _host_from_target(target: str) -> str:
    if "://" in target:
        return target.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    return target.split(":", 1)[0]


def _slug(value: str) -> str:
    return "".join(char if char.isalnum() else "-" for char in str(value).lower()).strip("-")
