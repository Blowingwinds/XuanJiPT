"""ReplanAgent wrapper for constrained DAGPatchProposal application."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.dag_patch_applier import apply_dag_patch_proposal
from agent_core.dag_patch import action_nodes
from agent_core.execution.operator_instantiation import instantiate_action_from_context
from agent_core.blackboard.target import recent_blackboard_deltas
from knowledge_base.loaders import load_yaml

from .base import append_agent_trace


class ReplanAgent:
    name = "ReplanAgent"
    prompt_path = "prompts/agents/replan_agent_prompt.md"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        proposal = state.get("pending_dag_patch_proposal")
        if proposal is None:
            proposal = _build_delta_driven_proposal(state)
        if proposal is None:
            next_state = deepcopy(state)
            next_state["replan_skipped"] = True
            next_state["replan_required"] = False
            return append_agent_trace(next_state, self.name)

        next_state = apply_dag_patch_proposal(state, proposal)
        next_state.pop("pending_dag_patch_proposal", None)
        return append_agent_trace(next_state, self.name)


def _build_delta_driven_proposal(state: dict[str, Any]) -> dict[str, Any] | None:
    patches: list[dict[str, Any]] = []
    patches.extend(_pruning_patches(state))
    patches.extend(_missing_input_patches(state))
    if not patches:
        return None
    return {
        "type": "dag_patch_proposal",
        "truth_version_used": int(state.get("truth_version", 0)),
        "reason": "recent BlackboardDelta facts require a constrained DAG patch",
        "patches": patches,
    }


def _pruning_patches(state: dict[str, Any]) -> list[dict[str, Any]]:
    patches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for delta in _recent_deltas(state):
        for item in delta.get("suggested_pruning", []):
            action_id = str(item.get("action_id", ""))
            if not action_id or action_id in seen:
                continue
            patches.append(
                {
                    "op": "prune_action",
                    "action_id": action_id,
                    "reason": str(item.get("reason") or "suggested by BlackboardDelta"),
                }
            )
            seen.add(action_id)
    return patches


def _missing_input_patches(state: dict[str, Any]) -> list[dict[str, Any]]:
    dag = state.get("ptt_dag") or {}
    operators_by_id = {
        operator["operator_id"]: operator
        for operator in load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    }
    blackboard = state.get("target_blackboard") or {}
    graph_snapshot = state.get("graph_snapshot") or {}
    patches: list[dict[str, Any]] = []
    for action in action_nodes(dag):
        if action.get("status") in {
            "running",
            "leased",
            "success",
            "failed",
            "skipped",
            "pruned",
        }:
            continue
        if not action.get("missing_inputs"):
            continue
        operator = operators_by_id.get(action.get("operator_id"))
        if operator is None:
            continue
        result = instantiate_action_from_context(
            action,
            operator,
            blackboard,
            graph_snapshot,
        )
        if result.get("status") != "ready":
            continue
        patches.append(
            {
                "op": "update_action_inputs",
                "action_id": action["node_id"],
                "inputs": dict(result["parameters"]),
                "reason": "filled missing inputs from TargetBlackboard",
            }
        )
    return patches


def _recent_deltas(state: dict[str, Any]) -> list[dict[str, Any]]:
    if state.get("recent_blackboard_deltas"):
        return list(state["recent_blackboard_deltas"])
    blackboard = state.get("target_blackboard") or {}
    return recent_blackboard_deltas(blackboard)
