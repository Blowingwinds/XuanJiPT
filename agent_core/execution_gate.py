"""Controlled runtime gate used before Stage 3 lease arbitration and HITL."""

from __future__ import annotations

from typing import Any

from agent_core.action_status import transition_action_status
from agent_core.mock_exploit_validation import (
    is_authorized_mock_exploit_validation,
)


MVP_SAFE_RECON_CATEGORIES = {"TA0043"}
MVP_SAFE_RECON_SEMANTIC_TYPES = {
    "port_scan",
    "service_fingerprint",
    "web_fingerprint",
    "cve_lookup",
    "apache_httpd_vuln_check",
}
MVP_SAFE_LOCAL_WORKFLOW_OPERATORS = {
    "op_binary_static_triage",
    "op_secret_scan",
    "op_dependency_vuln_scan",
    "op_iac_misconfig_check",
    "op_metadata_extract",
    "op_yara_match",
    "op_apk_decompile",
    "op_mobile_static_scan",
}
class MinimalExecutionGate:
    """Compatibility gate for the current controlled runtime scope."""

    def evaluate_action(self, action: dict[str, Any]) -> dict[str, Any]:
        action_id = str(action.get("node_id", ""))
        if _is_safe_mock_recon_action(action):
            return {
                "action_id": action_id,
                "allowed": True,
                "reason": "safe_mock_recon_action",
            }
        return {
            "action_id": action_id,
            "allowed": False,
            "reason": "outside_mvp_safe_mock_scope",
        }


def apply_execution_gate(
    dag: dict[str, Any],
    gate: MinimalExecutionGate | None = None,
) -> dict[str, Any]:
    active_gate = gate or MinimalExecutionGate()
    decisions: list[dict[str, Any]] = []
    allowed_action_ids: list[str] = []
    rejected_action_ids: list[str] = []

    for action in dag.get("nodes", []):
        if action.get("level") != "Action" or action.get("status") != "ready":
            continue
        decision = active_gate.evaluate_action(action)
        decisions.append(decision)
        if decision["allowed"]:
            allowed_action_ids.append(decision["action_id"])
            continue
        transition_action_status(action, "skipped", reason=decision["reason"])
        rejected_action_ids.append(decision["action_id"])

    return {
        "allowed_action_ids": allowed_action_ids,
        "rejected_action_ids": rejected_action_ids,
        "decisions": decisions,
    }


def _is_safe_mock_recon_action(action: dict[str, Any]) -> bool:
    operator_id = action.get("operator_id")
    if is_authorized_mock_exploit_validation(action):
        return True
    if action.get("requires_human_approval"):
        return False
    semantic_action_type = action.get("semantic_action_type")
    category = action.get("category")
    risk_level = str(action.get("risk_level") or "low")
    return (
        semantic_action_type in MVP_SAFE_RECON_SEMANTIC_TYPES
        or category in MVP_SAFE_RECON_CATEGORIES
        or (
            operator_id in MVP_SAFE_LOCAL_WORKFLOW_OPERATORS
            and risk_level in {"low", "info"}
        )
    )
