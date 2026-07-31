"""Pure Stage 3 approval and lease-selection policy helpers."""

from __future__ import annotations

from typing import Any


MATERIAL_EFFECT_LEVELS = frozenset({"medium", "high", "critical"})
SENSITIVE_TARGET_LEVELS = frozenset({"high", "critical"})
MATERIAL_EFFECT_FIELDS = (
    "state_change",
    "credential_exposure",
    "service_disruption",
)


def approval_reasons(
    action: dict[str, Any],
    target_context: dict[str, Any],
    approval_policy: dict[str, Any],
) -> list[str]:
    """Return deterministic reasons why an Action requires Stage 3 HITL."""

    reasons: list[str] = []
    risk_level = str(action.get("risk_level") or "low")
    required_risk_levels = set(
        approval_policy.get("approval", {}).get("required_for_risk_levels", [])
    )
    if risk_level in required_risk_levels:
        reasons.append(f"risk_level:{risk_level}")
    if action.get("requires_human_approval") is True:
        reasons.append("requires_human_approval")

    side_effects = action.get("side_effects") or {}
    for field_name in MATERIAL_EFFECT_FIELDS:
        level = str(side_effects.get(field_name) or "none")
        if level in MATERIAL_EFFECT_LEVELS:
            reasons.append(f"side_effects.{field_name}:{level}")

    asset = target_context.get("asset") or {}
    sensitivity = str(asset.get("sensitivity") or "")
    if sensitivity in SENSITIVE_TARGET_LEVELS:
        reasons.append(f"target_sensitivity:{sensitivity}")
    business_criticality = str(asset.get("business_criticality") or "")
    if business_criticality in SENSITIVE_TARGET_LEVELS:
        reasons.append(f"business_criticality:{business_criticality}")
    return reasons


def requires_stage3_approval(
    action: dict[str, Any],
    target_context: dict[str, Any],
    approval_policy: dict[str, Any],
) -> bool:
    return bool(approval_reasons(action, target_context, approval_policy))


def lease_requirement_for_action(
    action: dict[str, Any],
    *,
    approval_granted: bool,
    approval_required: bool | None = None,
) -> dict[str, str]:
    """Choose the least permissive lease required by one Action."""

    target = str(action.get("target") or "unknown")
    port = (action.get("parameters") or {}).get("port", action.get("port"))
    if port not in (None, ""):
        resource_key = f"service:{target}:{port}"
        conflict_scope = "service"
    else:
        resource_key = f"host:{target}"
        conflict_scope = "target"

    needs_approval = (
        _action_requires_approval_without_context(action)
        if approval_required is None
        else approval_required
    )
    if needs_approval and not approval_granted:
        lease_type = "approval_locked"
    elif _has_material_side_effect(action):
        lease_type = "exclusive_write"
    elif str(action.get("risk_level") or "low") in {"high", "critical"}:
        lease_type = "exclusive_probe"
    elif (
        action.get("semantic_action_type") == "port_scan"
        or str(action.get("risk_level") or "low") == "medium"
    ):
        lease_type = "exclusive_probe"
    else:
        lease_type = "shared_read"

    return {
        "lease_type": lease_type,
        "target_id": target,
        "resource_key": resource_key,
        "conflict_scope": conflict_scope,
    }


def _action_requires_approval_without_context(action: dict[str, Any]) -> bool:
    return (
        action.get("requires_human_approval") is True
        or str(action.get("risk_level") or "low") in {"high", "critical"}
        or _has_material_side_effect(action)
    )


def _has_material_side_effect(action: dict[str, Any]) -> bool:
    side_effects = action.get("side_effects") or {}
    return any(
        str(side_effects.get(field_name) or "none") in MATERIAL_EFFECT_LEVELS
        for field_name in MATERIAL_EFFECT_FIELDS
    )
