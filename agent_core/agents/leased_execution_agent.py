"""Single-Action Stage 3 execution boundary guarded by an active lease."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.execution.execution_gate import MinimalExecutionGate
from agent_core.governance.leases import LeaseManager
from agent_core.execution.mock_exploit_validation import (
    build_mock_exploit_validation_delta,
    is_authorized_mock_exploit_validation,
)
from agent_core.execution.operator_runtime import OperatorRuntime
from agent_core.execution.recon_probe_runner import MockReconProbeRunner, ReconProbeRunner
from agent_core.orchestration.stage4_runtime import build_policy_controlled_operator_runtime
from agent_core.governance.policy import MATERIAL_EFFECT_FIELDS, MATERIAL_EFFECT_LEVELS
from agent_core.blackboard.target import apply_blackboard_delta


class LeasedExecutionAgent:
    name = "LeasedExecutionAgent"
    prompt_path = "prompts/agents/leased_execution_agent_prompt.md"

    def __init__(
        self,
        lease_manager: LeaseManager,
        *,
        operator_runtime: OperatorRuntime | None = None,
        probe_runner: ReconProbeRunner | None = None,
    ) -> None:
        self.lease_manager = lease_manager
        self.operator_runtime = operator_runtime or _default_operator_runtime()
        self.probe_runner = probe_runner or MockReconProbeRunner()
        self.execution_gate = MinimalExecutionGate()

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        arbitration = next_state.get("arbitration_result") or {}
        action_id = str(arbitration.get("leased_action_id") or "")
        lease_id = str(arbitration.get("lease_id") or "")
        dag = next_state.get("ptt_dag")

        if not next_state.get("validation_valid") or not isinstance(dag, dict):
            return self._reject(
                next_state,
                action_id=action_id,
                lease_id=lease_id,
                reason="validated_ptt_dag_required",
            )
        action = _action_by_id(dag, action_id)
        if action is None:
            return self._reject(
                next_state,
                action_id=action_id,
                lease_id=lease_id,
                reason="leased_action_not_found",
            )
        if action.get("status") != "leased":
            return self._reject(
                next_state,
                action_id=action_id,
                lease_id=lease_id,
                reason="action_not_leased",
            )

        lease = self.lease_manager.get(lease_id)
        if lease is None or lease.get("status") != "active":
            return self._reject(
                next_state,
                action_id=action_id,
                lease_id=lease_id,
                reason="inactive_or_missing_lease",
            )
        if lease.get("action_id") != action_id:
            return self._reject(
                next_state,
                action_id=action_id,
                lease_id=lease_id,
                reason="lease_action_mismatch",
            )

        try:
            current_truth_version = _current_truth_version(next_state)
            if int(lease.get("truth_version", -1)) != current_truth_version:
                return self._reject(
                    next_state,
                    action_id=action_id,
                    lease_id=lease_id,
                    reason="lease_truth_version_mismatch",
                )
            if _requires_current_approval(action) and not _approval_is_current(
                action,
                current_truth_version,
            ):
                return self._reject(
                    next_state,
                    action_id=action_id,
                    lease_id=lease_id,
                    reason="approval_not_current",
                )

            gate_decision = self.execution_gate.evaluate_action(action)
            if not gate_decision["allowed"]:
                return self._reject(
                    next_state,
                    action_id=action_id,
                    lease_id=lease_id,
                    reason=str(gate_decision["reason"]),
                )

            runner = self._select_runner(action)
            if runner is None:
                return self._reject(
                    next_state,
                    action_id=action_id,
                    lease_id=lease_id,
                    reason="no_safe_execution_runner",
                )

            transition_action_status(action, "running", reason="active_lease_verified")
            try:
                operator_id = str(action.get("operator_id") or "")
                operator_result = None
                if operator_id in self.operator_runtime.library.operators_by_id:
                    operator_result = self.operator_runtime.execute(
                        action,
                        execution_context=_execution_context(
                            next_state,
                            action,
                            lease_id=lease_id,
                            truth_version=current_truth_version,
                            fencing_token=lease.get("fencing_token"),
                        ),
                    )
                    delta = operator_result.blackboard_delta
                else:
                    delta = runner(action)

                current_lease = self.lease_manager.get(lease_id)
                if current_lease is None or current_lease.get("status") != "active":
                    transition_action_status(
                        action,
                        "failed",
                        reason="lease_lost_before_result_commit",
                    )
                    next_state["stage3_execution_result"] = {
                        "executed": False,
                        "action_id": action_id,
                        "lease_id": lease_id,
                        "reason": "lease_lost_before_result_commit",
                        "transitions": ["leased", "running", "failed"],
                    }
                    return next_state
                if _current_truth_version(next_state) != current_truth_version:
                    transition_action_status(
                        action,
                        "failed",
                        reason="truth_changed_before_result_commit",
                    )
                    next_state["stage3_execution_result"] = {
                        "executed": False,
                        "action_id": action_id,
                        "lease_id": lease_id,
                        "reason": "truth_changed_before_result_commit",
                        "transitions": ["leased", "running", "failed"],
                    }
                    return next_state

                target_blackboard = next_state.get("target_blackboard") or {
                    "target": str(action.get("target") or "unknown"),
                    "truth_version": current_truth_version,
                    "targets": {},
                    "blackboard_deltas": [],
                }
                target_blackboard = apply_blackboard_delta(target_blackboard, delta)
                next_state["target_blackboard"] = target_blackboard
                next_state["blackboard_deltas"] = list(
                    target_blackboard.get("blackboard_deltas", [])
                )
                next_state["truth_version"] = int(
                    target_blackboard.get("truth_version", current_truth_version)
                )
                if operator_result is not None and operator_result.status != "success":
                    transition_action_status(
                        action,
                        "failed",
                        reason="leased_execution_failed",
                    )
                    next_state["stage3_execution_result"] = {
                        "executed": False,
                        "action_id": action_id,
                        "lease_id": lease_id,
                        "reason": "execution_failed",
                        "operator_status": operator_result.status,
                        "error_code": operator_result.error_code,
                        "error": operator_result.error_message,
                        "transitions": ["leased", "running", "failed"],
                        "truth_version_after": next_state["truth_version"],
                    }
                else:
                    transition_action_status(
                        action,
                        "success",
                        reason="leased_execution_complete",
                    )
                    next_state["stage3_execution_result"] = {
                        "executed": True,
                        "action_id": action_id,
                        "lease_id": lease_id,
                        "reason": "execution_success",
                        "transitions": ["leased", "running", "success"],
                        "truth_version_after": next_state["truth_version"],
                    }
            except Exception as exc:
                transition_action_status(action, "failed", reason="leased_execution_failed")
                next_state["stage3_execution_result"] = {
                    "executed": False,
                    "action_id": action_id,
                    "lease_id": lease_id,
                    "reason": "runner_error",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "transitions": ["leased", "running", "failed"],
                }
            return next_state
        finally:
            self.lease_manager.release(lease_id, reason="execution_boundary_complete")
            self._copy_lease_state(next_state)

    def _select_runner(self, action: dict[str, Any]):
        if is_authorized_mock_exploit_validation(action):
            return build_mock_exploit_validation_delta
        return self.probe_runner.run

    def _reject(
        self,
        state: dict[str, Any],
        *,
        action_id: str,
        lease_id: str,
        reason: str,
    ) -> dict[str, Any]:
        state["stage3_execution_result"] = {
            "executed": False,
            "action_id": action_id,
            "lease_id": lease_id,
            "reason": reason,
        }
        self._copy_lease_state(state)
        return state

    def _copy_lease_state(self, state: dict[str, Any]) -> None:
        state["leases"] = {
            lease["lease_id"]: lease
            for lease in self.lease_manager.active_leases()
        }
        state["lease_events"] = self.lease_manager.events()


def _default_operator_runtime() -> OperatorRuntime:
    return build_policy_controlled_operator_runtime()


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


def _requires_current_approval(action: dict[str, Any]) -> bool:
    side_effects = action.get("side_effects") or {}
    return (
        action.get("requires_human_approval") is True
        or str(action.get("risk_level") or "low") in {"high", "critical"}
        or bool(action.get("approval_reasons"))
        or any(
            str(side_effects.get(field_name) or "none") in MATERIAL_EFFECT_LEVELS
            for field_name in MATERIAL_EFFECT_FIELDS
        )
    )


def _approval_is_current(action: dict[str, Any], truth_version: int) -> bool:
    return (
        action.get("approval_granted") is True
        and int(action.get("approval_granted_truth_version", -1)) == truth_version
    )


def _execution_context(
    state: dict[str, Any],
    action: dict[str, Any],
    *,
    lease_id: str,
    truth_version: int,
    fencing_token: Any = None,
) -> dict[str, Any]:
    identity = dict(state.get("execution_identity") or {})
    request = dict(state.get("request") or {})
    authorized_scope = (
        identity.get("authorized_scope")
        or state.get("authorized_scope")
        or request.get("scope")
        or []
    )
    context: dict[str, Any] = {
        "lease_id": lease_id,
        "truth_version": truth_version,
        "flow_id": str(identity.get("flow_id") or state.get("flow_id") or ""),
        "task_id": str(identity.get("task_id") or state.get("task_id") or ""),
        "agent_id": LeasedExecutionAgent.name,
        "authorized_scope": [str(item) for item in authorized_scope],
    }
    if fencing_token is not None:
        context["fencing_token"] = int(fencing_token)
    artifact_path = (action.get("parameters") or {}).get("artifact_path")
    if artifact_path:
        context["allowed_paths"] = [str(artifact_path)]
    return context
