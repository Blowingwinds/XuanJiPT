"""Sequential Agent scheduler for Stage 2 integration tests."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable

from knowledge_base.loaders import load_yaml

from .blackboard_delta import create_blackboard_delta
from .environment_graph import EnvironmentGraphStore, InMemoryEnvironmentGraphStore
from .operator_instantiation import bind_operator_inputs
from .target_blackboard import apply_blackboard_delta
from .target_blackboard import initialize_target_blackboard, recent_blackboard_deltas


SPECIALIST_ROLES = frozenset(
    {"maintenance", "coder", "pentester", "advice", "memorist", "search"}
)


def build_specialist_delegation_event(
    specialist: str,
    *,
    instruction: str,
    depends_on: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a scheduler-owned delegation request, never an executable tool call."""

    if specialist not in SPECIALIST_ROLES:
        raise ValueError(f"unknown specialist role: {specialist}")
    normalized_instruction = str(instruction).strip()
    if not normalized_instruction:
        raise ValueError("specialist instruction is required")
    dependencies = tuple(
        dict.fromkeys(str(value).strip() for value in depends_on if str(value).strip())
    )
    return {
        "event_type": "task.delegation.requested",
        "payload": {
            "specialist": specialist,
            "instruction": normalized_instruction,
            "depends_on": list(dependencies),
        },
    }


@dataclass(slots=True)
class AgentScheduleStep:
    name: str
    agent: Any
    when: Callable[[dict[str, Any]], bool] | None = None
    skip_reason: str | None = None


class GraphSnapshotInitAgent:
    name = "GraphSnapshotInit"
    prompt_path = ""

    def __init__(self, *, graph_store: EnvironmentGraphStore | None = None) -> None:
        self.graph_store = graph_store or InMemoryEnvironmentGraphStore()

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        target = _target_from_state(next_state)
        graph_snapshot = self.graph_store.get_target_snapshot(target)
        next_state["graph_snapshot"] = graph_snapshot
        next_state["target_blackboard"] = initialize_target_blackboard(target, graph_snapshot)
        next_state["truth_version"] = next_state["target_blackboard"]["truth_version"]
        return next_state


class ActionParameterInstantiationAgent:
    name = "ActionParameterInstantiation"
    prompt_path = ""

    def __init__(self, *, operators: list[dict[str, Any]] | None = None) -> None:
        self.operators = operators

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        dag = next_state.get("ptt_dag") or {}
        operators_by_id = {
            operator["operator_id"]: operator
            for operator in (
                self.operators
                or load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
            )
        }
        target_blackboard = next_state.get("target_blackboard") or {}
        graph_snapshot = next_state.get("graph_snapshot") or {}
        ready_action_ids: list[str] = []
        missing_inputs: list[dict[str, Any]] = []

        for action in dag.get("nodes", []):
            if action.get("level") != "Action":
                continue
            if action.get("status") not in {"pending", "ready", "suspended"}:
                continue
            operator = operators_by_id.get(action.get("operator_id"))
            if operator is None:
                continue
            result = bind_operator_inputs(
                action,
                operator,
                target_blackboard,
                graph_snapshot,
            )
            if result["status"] == "ready":
                action["parameters"] = result["bound_inputs"]
                action.update(result["bound_inputs"])
                action["instantiation_status"] = "ready"
                ready_action_ids.append(action["node_id"])
            else:
                action["instantiation_status"] = "missing_inputs"
                action["missing_inputs"] = list(result["missing_inputs"])
                missing_inputs.append(result)
                if target_blackboard:
                    delta = create_blackboard_delta(
                        action["node_id"],
                        missing_inputs=list(result["missing_inputs"]),
                    )
                    target_blackboard = apply_blackboard_delta(target_blackboard, delta)

        if target_blackboard:
            next_state["target_blackboard"] = target_blackboard
            next_state["blackboard_deltas"] = list(
                target_blackboard.get("blackboard_deltas", [])
            )
            next_state["truth_version"] = target_blackboard.get(
                "truth_version",
                next_state.get("truth_version", 0),
            )
        next_state["action_instantiation_results"] = {
            "ready_action_ids": ready_action_ids,
            "missing_inputs": missing_inputs,
        }
        return next_state


def run_agent_schedule(
    initial_state: dict[str, Any],
    steps: list[AgentScheduleStep],
) -> dict[str, Any]:
    state = deepcopy(initial_state)
    events = list(state.get("agent_events", []))

    for step in steps:
        sequence = len(events) + 1
        skip_reason = _skip_reason(state, step)
        if skip_reason:
            events.append(
                {
                    "sequence": sequence,
                    "agent": step.name,
                    "status": "skipped",
                    "reason": skip_reason,
                }
            )
            state["agent_events"] = events
            continue

        if step.name == "ReplanAgent":
            state = _state_for_replan(state)

        state = step.agent.run(state)
        events.append(
            {
                "sequence": sequence,
                "agent": step.name,
                "status": "completed",
            }
        )
        state["agent_events"] = events

    return state


def _skip_reason(state: dict[str, Any], step: AgentScheduleStep) -> str | None:
    if step.when is not None and not step.when(state):
        return step.skip_reason or "guard returned false"
    if step.name in {"GraphSnapshotInit", "ActionParameterInstantiation", "ReconAgent"}:
        if not state.get("validation_valid") or not isinstance(state.get("ptt_dag"), dict):
            return "valid ptt_dag is required"
    return None


def _state_for_replan(state: dict[str, Any]) -> dict[str, Any]:
    updated = deepcopy(state)
    blackboard = updated.get("target_blackboard") or {}
    updated["recent_blackboard_deltas"] = recent_blackboard_deltas(blackboard)
    updated["truth_version"] = blackboard.get("truth_version", updated.get("truth_version", 0))
    return updated


def _target_from_state(state: dict[str, Any]) -> str:
    request = state.get("planning_request") or state.get("request") or {}
    scope = request.get("scope") or []
    if scope:
        return str(scope[0])
    for node in state.get("ptt_dag", {}).get("nodes", []):
        if node.get("level") == "Action" and node.get("target"):
            return str(node["target"])
    return "unknown"
