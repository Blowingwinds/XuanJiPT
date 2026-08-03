"""Instantiate Action parameters from blackboard and graph snapshots."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def instantiate_action_from_context(
    action: dict[str, Any],
    operator_template: dict[str, Any],
    blackboard_snapshot: dict[str, Any],
    graph_snapshot: dict[str, Any],
) -> dict[str, Any]:
    bound = bind_operator_inputs(
        action,
        operator_template,
        blackboard_snapshot,
        graph_snapshot,
    )
    if bound["status"] == "missing_inputs":
        return {
            "status": "missing_inputs",
            "action_id": bound["action_id"],
            "operator_id": bound["operator_id"],
            "missing_inputs": bound["missing_inputs"],
        }
    return {
        "status": "ready",
        "action_id": bound["action_id"],
        "operator_id": bound["operator_id"],
        "parameters": dict(bound["bound_inputs"]),
    }


def bind_operator_inputs(
    action: dict[str, Any],
    operator_template: dict[str, Any],
    blackboard_snapshot: dict[str, Any],
    graph_snapshot: dict[str, Any],
) -> dict[str, Any]:
    action_id = str(action.get("action_id") or action.get("node_id") or "")
    operator_id = str(action.get("operator_id") or operator_template.get("operator_id") or "")
    target = str(action.get("target") or _single_target(blackboard_snapshot) or graph_snapshot.get("target") or "")
    required_inputs = _required_inputs(action, operator_template)
    parameters = dict(action.get("parameters", {}))
    resolution_trace: list[dict[str, Any]] = []

    for slot in required_inputs:
        if slot in parameters and parameters[slot] not in (None, ""):
            resolution_trace.append(
                {"input": slot, "source": "parameters", "value": deepcopy(parameters[slot])}
            )
            continue
        if slot in action and action[slot] not in (None, ""):
            parameters[slot] = deepcopy(action[slot])
            resolution_trace.append(
                {"input": slot, "source": "action", "value": deepcopy(action[slot])}
            )
            continue
        value = _lookup_slot(slot, target, blackboard_snapshot)
        source = "target_blackboard"
        if value in (None, ""):
            value = _lookup_slot(slot, target, graph_snapshot)
            source = "graph_snapshot"
        if value not in (None, ""):
            parameters[slot] = deepcopy(value)
            resolution_trace.append(
                {"input": slot, "source": source, "value": deepcopy(value)}
            )

    missing = [slot for slot in required_inputs if parameters.get(slot) in (None, "")]
    if missing:
        return {
            "status": "missing_inputs",
            "action_id": action_id,
            "operator_id": operator_id,
            "missing_inputs": missing,
            "bound_inputs": {
                slot: parameters[slot]
                for slot in required_inputs
                if parameters.get(slot) not in (None, "")
            },
            "resolution_trace": resolution_trace,
            "suggested_queries": [],
            "suggested_precondition_operators": [],
        }

    return {
        "status": "ready",
        "action_id": action_id,
        "operator_id": operator_id,
        "bound_inputs": {slot: parameters[slot] for slot in required_inputs},
        "missing_inputs": [],
        "resolution_trace": resolution_trace,
        "suggested_queries": [],
        "suggested_precondition_operators": [],
    }


def _lookup_slot(slot: str, target: str, snapshot: dict[str, Any]) -> Any:
    if not snapshot:
        return None
    target_state = _target_state(target, snapshot)
    facts = target_state.get("facts", {})
    if slot in facts:
        return facts[slot]
    for service in target_state.get("services", []):
        if slot in service and service[slot] not in (None, ""):
            return service[slot]
    if slot == "host" and target:
        return target
    return None


def _required_inputs(
    action: dict[str, Any],
    operator_template: dict[str, Any],
) -> list[str]:
    required: list[str] = []
    for slot in list(operator_template.get("required_inputs", [])) + list(
        action.get("missing_inputs", [])
    ):
        if slot not in required:
            required.append(slot)
    return required


def _target_state(target: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    if "targets" in snapshot:
        targets = snapshot.get("targets", {})
        return targets.get(target) or next(iter(targets.values()), {})
    return snapshot


def _single_target(snapshot: dict[str, Any]) -> str | None:
    targets = (snapshot or {}).get("targets", {})
    if len(targets) == 1:
        return next(iter(targets))
    return None
