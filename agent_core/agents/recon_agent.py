"""ReconAgent boundary for reconnaissance-safe Action execution."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.execution.recon_probe_runner import MockReconProbeRunner, ReconProbeRunner
from agent_core.scheduler import ready_actions
from agent_core.blackboard.target import apply_blackboard_delta

from .base import append_agent_trace


RECON_SAFE_CATEGORIES = {"TA0043"}
RECON_SAFE_SEMANTIC_TYPES = {
    "port_scan",
    "service_fingerprint",
    "web_fingerprint",
    "cve_lookup",
    "apache_httpd_vuln_check",
}


class ReconAgent:
    name = "ReconAgent"
    prompt_path = "prompts/agents/recon_agent_prompt.md"

    def __init__(self, *, probe_runner: ReconProbeRunner | None = None) -> None:
        self.probe_runner = probe_runner or MockReconProbeRunner()

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        dag = next_state.get("ptt_dag")
        if not next_state.get("validation_valid") or not isinstance(dag, dict):
            next_state["recon_skipped"] = True
            next_state["recon_results"] = {
                "executed": False,
                "reason": "valid ptt_dag is required",
            }
            return append_agent_trace(next_state, self.name)

        schedulable_ids = {action.get("node_id") for action in ready_actions(dag)}
        selected: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for action in _ready_action_candidates(dag):
            if _is_recon_safe(action):
                if action.get("node_id") in schedulable_ids:
                    selected.append(action)
            else:
                skipped.append(action)

        target_blackboard = next_state.get("target_blackboard") or {
            "target": _target_from_actions(selected or skipped),
            "truth_version": 0,
            "targets": {},
            "blackboard_deltas": [],
        }
        deltas: list[dict[str, Any]] = []
        for action in selected:
            delta = self.probe_runner.run(action)
            target_blackboard = apply_blackboard_delta(target_blackboard, delta)
            deltas.append(delta)
            transition_action_status(action, "success", reason="recon_agent_observed")

        next_state["target_blackboard"] = target_blackboard
        next_state["blackboard_deltas"] = list(target_blackboard.get("blackboard_deltas", []))
        next_state["truth_version"] = target_blackboard.get("truth_version", 0)
        next_state["recon_skipped"] = False
        next_state["recon_results"] = {
            "executed": bool(selected),
            "selected_action_ids": [action["node_id"] for action in selected],
            "skipped_action_ids": [action["node_id"] for action in skipped],
            "delta_count": len(deltas),
        }
        return append_agent_trace(next_state, self.name)


def _is_recon_safe(action: dict[str, Any]) -> bool:
    category = action.get("category")
    semantic_action_type = action.get("semantic_action_type")
    return (
        category in RECON_SAFE_CATEGORIES
        or semantic_action_type in RECON_SAFE_SEMANTIC_TYPES
    )


def _ready_action_candidates(dag: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in dag.get("nodes", [])
        if node.get("level") == "Action" and node.get("status") == "ready"
    ]


def _target_from_actions(actions: list[dict[str, Any]]) -> str:
    for action in actions:
        if action.get("target"):
            return str(action["target"])
    return "unknown"
