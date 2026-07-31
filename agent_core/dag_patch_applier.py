"""Apply validated DAG patch proposals to Stage 2 runtime state."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from dag_builder.models import PTTEdge, PTTNode
from knowledge_base.loaders import load_yaml
from reviewers.dag_validator import validate_ptt_dag

from .action_status import transition_action_status
from .dag_patch import action_by_id, technique_node_by_technique_id
from .dag_patch_validator import validate_dag_patch_proposal
from .scheduler import release_ready_actions


def apply_dag_patch_proposal(
    state: dict[str, Any],
    proposal: dict[str, Any],
) -> dict[str, Any]:
    """Validate and apply a constrained DAG patch proposal.

    The input state is not mutated.
    """

    validation = validate_dag_patch_proposal(state, proposal)
    if not validation.valid:
        raise ValueError("; ".join(validation.errors))
    if "duplicate dag patch proposal" in validation.warnings:
        next_state = deepcopy(state)
        next_state["dag_patch_warnings"] = validation.warnings
        next_state["replan_required"] = False
        return next_state

    next_state = deepcopy(state)
    dag = next_state["ptt_dag"]
    events = list(next_state.get("pruning_events", []))
    context = _load_runtime_context()

    for patch in proposal.get("patches", []):
        _apply_patch(dag, patch, context, events)

    release_ready_actions(dag, execution_policy=context["execution_policy"])
    safety_policy = _safety_policy_for_dag(context["safety_policy"], dag)
    dag_validation = validate_ptt_dag(
        dag,
        context["routes"],
        context["mapping"],
        context["operators"],
        context["tools"],
        validation_policy=context["validation_policy"],
        safety_policy=safety_policy,
        approval_policy=context["approval_policy"],
    )

    next_state["validation_valid"] = dag_validation.valid
    next_state["validation_errors"] = dag_validation.errors
    next_state["dag_patch_proposals"] = list(next_state.get("dag_patch_proposals", []))
    next_state["dag_patch_proposals"].append(deepcopy(proposal))
    next_state["pruning_events"] = events
    next_state["replan_required"] = False
    if validation.warnings:
        next_state["dag_patch_warnings"] = validation.warnings
    return next_state


def _apply_patch(
    dag: dict[str, Any],
    patch: dict[str, Any],
    context: dict[str, Any],
    events: list[dict[str, Any]],
) -> None:
    op = patch["op"]
    if op in {"prune_action", "suspend_action", "resume_action"}:
        target_status = {
            "prune_action": "pruned",
            "suspend_action": "suspended",
            "resume_action": "ready",
        }[op]
        action = action_by_id(dag, patch["action_id"])
        transition_action_status(action, target_status, reason=patch.get("reason"))
        _record_event(events, op, patch)
    elif op == "update_action_inputs":
        action = action_by_id(dag, patch["action_id"])
        action.update(dict(patch.get("inputs", {})))
        _record_event(events, op, patch)
    elif op == "add_operator_action_from_template":
        _add_operator_action(dag, patch, context)
        _record_event(events, op, patch)
    elif op == "replace_operator_action_from_template":
        action = action_by_id(dag, patch["action_id"])
        transition_action_status(action, "suspended", reason=patch.get("reason"))
        add_patch = dict(patch)
        add_patch["op"] = "add_operator_action_from_template"
        add_patch.setdefault("parent_technique_id", action.get("technique_id"))
        add_patch.setdefault("action_id", f"{patch['action_id']}-replacement")
        _add_operator_action(dag, add_patch, context)
        _record_event(events, op, patch)
    elif op in {"mark_assumption_invalid", "request_user_clarification"}:
        _record_event(events, op, patch)


def _add_operator_action(
    dag: dict[str, Any],
    patch: dict[str, Any],
    context: dict[str, Any],
) -> None:
    technique = technique_node_by_technique_id(dag, patch["parent_technique_id"])
    operator = context["operators_by_id"][patch["operator_id"]]
    action_id = patch["action_id"]
    depends_on = list(patch.get("depends_on") or [])
    required_inputs = {
        field: patch.get("inputs", {}).get(field, patch.get("target", ""))
        for field in operator.get("required_inputs", [])
    }
    status = "waiting_approval" if operator.get("requires_human_approval") else "ready"
    attributes: dict[str, Any] = {
        "technique_id": patch["parent_technique_id"],
        "operator_id": operator["operator_id"],
        "target": patch.get("target", ""),
        "inputs": required_inputs,
        "depends_on": depends_on,
        "outputs": list(operator.get("outputs", [])),
        "risk_level": operator.get("risk_level"),
        "requires_human_approval": bool(operator.get("requires_human_approval", False)),
        "allowed_tools": list(operator.get("allowed_tools", [])),
        "category": operator.get("category", ""),
        "side_effects": dict(operator.get("side_effects", {})),
        "patch_reason": patch.get("reason", ""),
    }
    attributes.update(dict(patch.get("inputs", {})))
    if operator.get("semantic_action_type"):
        attributes["semantic_action_type"] = operator["semantic_action_type"]

    action = PTTNode(
        node_id=action_id,
        level="Action",
        name=str(operator.get("name", operator["operator_id"])),
        display_name=str(operator.get("display_name", "")),
        description=str(operator.get("description", "")),
        parent_id=technique["node_id"],
        children=[],
        status=status,
        attributes=attributes,
    ).to_dict()

    dag["nodes"].append(action)
    technique.setdefault("children", []).append(action_id)
    _append_edge_once(dag, "contains", technique["node_id"], action_id)
    for dependency_id in depends_on:
        _append_edge_once(dag, "depends_on", dependency_id, action_id)


def _append_edge_once(
    dag: dict[str, Any],
    edge_type: str,
    source: str,
    target: str,
) -> None:
    key = (edge_type, source, target)
    existing = {
        (edge.get("edge_type"), edge.get("from", edge.get("source")), edge.get("to", edge.get("target")))
        for edge in dag.get("edges", [])
    }
    if key not in existing:
        dag.setdefault("edges", []).append(
            PTTEdge(edge_type=edge_type, source=source, target=target).to_dict()
        )


def _record_event(
    events: list[dict[str, Any]],
    op: str,
    patch: dict[str, Any],
) -> None:
    events.append(
        {
            "event_id": f"patch-event-{len(events) + 1:04d}",
            "op": op,
            "action_id": patch.get("action_id"),
            "operator_id": patch.get("operator_id"),
            "reason": patch.get("reason", ""),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )


def _load_runtime_context() -> dict[str, Any]:
    operators = load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    return {
        "routes": load_yaml("knowledge_base/routes/route_templates.yaml")["routes"],
        "mapping": load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml"),
        "operators": operators,
        "operators_by_id": {operator["operator_id"]: operator for operator in operators},
        "tools": load_yaml("knowledge_base/tool_capabilities/tool_registry.yaml")["tools"],
        "safety_policy": load_yaml("knowledge_base/policies/safety_policy.yaml"),
        "approval_policy": load_yaml("knowledge_base/policies/approval_policy.yaml"),
        "validation_policy": load_yaml("knowledge_base/policies/validation_policy.yaml"),
        "execution_policy": load_yaml("knowledge_base/policies/execution_policy.yaml"),
    }


def _safety_policy_for_dag(
    base_policy: dict[str, Any],
    dag: dict[str, Any],
) -> dict[str, Any]:
    policy = deepcopy(base_policy)
    scope = policy.setdefault("scope", {})
    allowed_targets = list(scope.get("allowed_targets", []))
    for node in dag.get("nodes", []):
        if not isinstance(node, dict) or node.get("level") != "Action":
            continue
        target = node.get("target")
        if not target:
            continue
        for value in {str(target), _host_from_target(str(target))}:
            if value and value not in allowed_targets:
                allowed_targets.append(value)
    scope["allowed_targets"] = allowed_targets
    return policy


def _host_from_target(target: str) -> str:
    if "://" in target:
        return target.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    return target.split(":", 1)[0]
