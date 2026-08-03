"""Explicit Stage 3 human-approval queue processing."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.governance.approval import apply_approval_decision
from agent_core.governance.leases import LeaseManager
from agent_core.state import Blackboard


class ApprovalAgent:
    name = "ApprovalAgent"
    prompt_path = "prompts/agents/approval_agent_prompt.md"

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
        queue = list(next_state.get("approval_queue") or [])
        events = list(next_state.get("approval_events") or [])
        processed = list(next_state.get("processed_approval_decision_ids") or [])
        processed_set = set(processed)
        remaining: list[dict[str, Any]] = []

        for decision in next_state.get("pending_approval_decisions") or []:
            decision_id = str(decision.get("decision_id") or "")
            if decision_id in processed_set:
                continue
            queue_item = _matching_queue_item(queue, decision)
            if queue_item is None:
                remaining.append(decision)
                continue

            action = _action_by_id(dag, str(decision.get("action_id") or ""))
            if action is None or action.get("status") != "waiting_approval":
                remaining.append(decision)
                continue

            current_truth_version = _current_truth_version(next_state)
            requested_truth_version = int(queue_item["truth_version_requested"])
            if requested_truth_version != current_truth_version:
                self._validate_on_copy(dag, decision)
                transition_action_status(
                    action,
                    "ready",
                    reason="approval_stale_truth_version",
                )
                action.pop("approval_granted", None)
                action.pop("approval_granted_truth_version", None)
                queue_item["status"] = "stale"
                self._release_lock(queue_item, reason="approval_stale")
                events.append(
                    _stale_event(decision, current_truth_version)
                )
            else:
                result = apply_approval_decision(
                    dag,
                    str(decision.get("action_id") or ""),
                    str(decision.get("decision") or ""),
                    reviewer=str(decision.get("reviewer") or ""),
                    reason=str(decision.get("reason") or ""),
                    blackboard=Blackboard(),
                    approval_policy=self.approval_policy,
                )
                decision_value = str(decision.get("decision") or "")
                queue_item["status"] = decision_value
                if decision_value == "approved":
                    action["approval_granted"] = True
                    action["approval_granted_truth_version"] = current_truth_version
                else:
                    action.pop("approval_granted", None)
                    action.pop("approval_granted_truth_version", None)
                if decision_value in {"approved", "rejected"}:
                    self._release_lock(
                        queue_item,
                        reason=f"approval_{decision_value}",
                    )
                events.append(
                    _approval_event(
                        decision,
                        truth_version=current_truth_version,
                        next_status=result["status"],
                    )
                )

            processed.append(decision_id)
            processed_set.add(decision_id)

        next_state["approval_queue"] = queue
        next_state["approval_events"] = events
        next_state["pending_approval_decisions"] = remaining
        next_state["processed_approval_decision_ids"] = processed
        next_state["leases"] = {
            lease["lease_id"]: lease
            for lease in self.lease_manager.active_leases()
        }
        next_state["lease_events"] = self.lease_manager.events()
        return next_state

    def _validate_on_copy(
        self,
        dag: dict[str, Any],
        decision: dict[str, Any],
    ) -> None:
        apply_approval_decision(
            deepcopy(dag),
            str(decision.get("action_id") or ""),
            str(decision.get("decision") or ""),
            reviewer=str(decision.get("reviewer") or ""),
            reason=str(decision.get("reason") or ""),
            blackboard=Blackboard(),
            approval_policy=self.approval_policy,
        )

    def _release_lock(self, queue_item: dict[str, Any], *, reason: str) -> None:
        self.lease_manager.release(
            str(queue_item.get("approval_lock_lease_id") or ""),
            reason=reason,
        )


def _matching_queue_item(
    queue: list[dict[str, Any]],
    decision: dict[str, Any],
) -> dict[str, Any] | None:
    action_id = str(decision.get("action_id") or "")
    return next(
        (
            item
            for item in queue
            if item.get("action_id") == action_id
            and item.get("status") in {"pending", "hold"}
        ),
        None,
    )


def _action_by_id(
    dag: dict[str, Any],
    action_id: str,
) -> dict[str, Any] | None:
    return next(
        (
            node
            for node in dag.get("nodes", [])
            if node.get("level") == "Action" and node.get("node_id") == action_id
        ),
        None,
    )


def _current_truth_version(state: dict[str, Any]) -> int:
    blackboard = state.get("target_blackboard") or {}
    return int(blackboard.get("truth_version", state.get("truth_version", 0)))


def _approval_event(
    decision: dict[str, Any],
    *,
    truth_version: int,
    next_status: str,
) -> dict[str, Any]:
    return {
        "decision_id": str(decision.get("decision_id") or ""),
        "action_id": str(decision.get("action_id") or ""),
        "decision": str(decision.get("decision") or ""),
        "reviewer": str(decision.get("reviewer") or ""),
        "reason": str(decision.get("reason") or ""),
        "truth_version": truth_version,
        "next_status": next_status,
    }


def _stale_event(
    decision: dict[str, Any],
    truth_version: int,
) -> dict[str, Any]:
    event = _approval_event(
        decision,
        truth_version=truth_version,
        next_status="ready",
    )
    event["requested_decision"] = event["decision"]
    event["decision"] = "stale"
    return event
