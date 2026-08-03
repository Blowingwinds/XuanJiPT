"""Deterministic Stage 3 lease arbitration without tool execution."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.governance.leases import LeaseManager
from agent_core.scheduler import ready_actions
from agent_core.governance.policy import (
    approval_reasons,
    lease_requirement_for_action,
)


class ArbiterAgent:
    name = "ArbiterAgent"
    prompt_path = "prompts/agents/arbiter_agent_prompt.md"

    def __init__(
        self,
        lease_manager: LeaseManager,
        *,
        approval_policy: dict[str, Any],
    ) -> None:
        self.lease_manager = lease_manager
        self.approval_policy = deepcopy(approval_policy)

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        dag = next_state.get("ptt_dag") or {}
        for action in dag.get("nodes", []):
            if action.get("level") == "Action" and action.get("status") == "waiting_lease":
                transition_action_status(action, "ready", reason="retry_lease_acquisition")

        selected = ready_actions(dag)
        if not selected:
            next_state["arbitration_result"] = {
                "status": "idle",
                "reason": "no_ready_action",
            }
            self._copy_lease_state(next_state)
            return next_state

        action = selected[0]
        action_id = str(action.get("node_id") or "")
        target = str(action.get("target") or "unknown")
        blackboard = next_state.get("target_blackboard") or {}
        current_truth_version = int(
            blackboard.get("truth_version", next_state.get("truth_version", 0))
        )
        target_context = (blackboard.get("targets") or {}).get(target, {})
        reasons = approval_reasons(action, target_context, self.approval_policy)
        approval_current = (
            action.get("approval_granted") is True
            and int(action.get("approval_granted_truth_version", -1))
            == current_truth_version
        )
        requirement = lease_requirement_for_action(
            action,
            approval_granted=approval_current,
            approval_required=bool(reasons),
        )
        requested_truth_version = int(
            action.get("truth_version", current_truth_version)
        )
        acquisition = self.lease_manager.acquire(
            {
                "action_id": action_id,
                "agent_id": self.name,
                **requirement,
                "risk_level": str(action.get("risk_level") or "low"),
                "truth_version": requested_truth_version,
            },
            current_truth_version=current_truth_version,
        )

        if not acquisition["acquired"]:
            self._handle_rejection(next_state, action, acquisition)
            self._copy_lease_state(next_state)
            return next_state

        lease = acquisition["lease"]
        if lease["lease_type"] == "approval_locked":
            action["approval_reasons"] = reasons
            action["truth_version"] = current_truth_version
            transition_action_status(action, "waiting_approval", reason="stage3_approval_required")
            self._enqueue_approval(next_state, action, lease)
            next_state["arbitration_result"] = {
                "status": "waiting_approval",
                "action_id": action_id,
                "lease_id": lease["lease_id"],
                "reason": "approval_required",
            }
        else:
            action["truth_version"] = current_truth_version
            transition_action_status(action, "leased", reason="lease_acquired")
            next_state["arbitration_result"] = {
                "status": "leased",
                "action_id": action_id,
                "leased_action_id": action_id,
                "lease_id": lease["lease_id"],
                "reason": "lease_acquired",
            }

        self._copy_lease_state(next_state)
        return next_state

    def _handle_rejection(
        self,
        state: dict[str, Any],
        action: dict[str, Any],
        acquisition: dict[str, Any],
    ) -> None:
        action_id = str(action.get("node_id") or "")
        reason = str(acquisition.get("reason") or "lease_rejected")
        if reason == "stale_truth_version":
            transition_action_status(action, "suspended", reason=reason)
            state["replan_required"] = True
            state["arbitration_result"] = {
                "status": "suspended",
                "action_id": action_id,
                "reason": reason,
            }
            return

        transition_action_status(action, "waiting_lease", reason=reason)
        state["arbitration_result"] = {
            "status": "waiting_lease",
            "action_id": action_id,
            "reason": reason,
            "conflicts": list(acquisition.get("conflicts") or []),
        }

    def _enqueue_approval(
        self,
        state: dict[str, Any],
        action: dict[str, Any],
        lease: dict[str, Any],
    ) -> None:
        queue = list(state.get("approval_queue") or [])
        action_id = str(action.get("node_id") or "")
        if not any(
            item.get("action_id") == action_id and item.get("status") == "pending"
            for item in queue
        ):
            queue.append(
                {
                    "action_id": action_id,
                    "operator_id": str(action.get("operator_id") or ""),
                    "target": str(action.get("target") or "unknown"),
                    "risk_level": str(action.get("risk_level") or "low"),
                    "truth_version_requested": int(lease["truth_version"]),
                    "approval_lock_lease_id": str(lease["lease_id"]),
                    "status": "pending",
                }
            )
        state["approval_queue"] = queue

    def _copy_lease_state(self, state: dict[str, Any]) -> None:
        state["leases"] = {
            lease["lease_id"]: lease
            for lease in self.lease_manager.active_leases()
        }
        state["lease_events"] = self.lease_manager.events()
