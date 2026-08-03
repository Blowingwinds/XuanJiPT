"""Deployment and authorization policy for cataloged tool capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .pentagi_catalog import PentagiToolDisposition


@dataclass(frozen=True, slots=True)
class CapabilityDecision:
    allowed: bool
    reason_code: str = ""
    message: str = ""
    trace: Mapping[str, Any] = field(default_factory=dict)


class CapabilityPolicy:
    def __init__(self, deployment_policy: Mapping[str, Any]) -> None:
        self._deployment_policy = dict(deployment_policy)
        self._routing = dict(self._deployment_policy.get("capability_routing") or {})

    def evaluate(
        self,
        capability: PentagiToolDisposition,
        context: Mapping[str, Any],
    ) -> CapabilityDecision:
        trace = {
            "tool_id": capability.tool_id,
            "catalog_disposition": capability.disposition,
            "catalog_backend_kind": capability.backend_kind,
            "catalog_production_enabled": capability.production_enabled,
        }
        if capability.disposition == "policy_prohibited":
            return _deny(
                "catalog_policy_prohibited",
                f"capability is prohibited by catalog policy: {capability.tool_id}",
                trace,
            )
        if capability.disposition != "controlled_adapter":
            return _deny(
                "catalog_not_executable",
                f"capability is not an execution adapter: {capability.tool_id}",
                trace,
            )
        if not capability.production_enabled and not bool(
            self._routing.get("allow_preproduction", False)
        ):
            return _deny(
                "catalog_not_production_enabled",
                f"capability is not production-enabled: {capability.tool_id}",
                trace,
            )

        backend_policy = self._backend_policy(capability.backend_kind)
        trace["deployment_backend_enabled"] = bool(
            backend_policy.get("enabled", False)
        )
        if not trace["deployment_backend_enabled"]:
            return _deny(
                "deployment_backend_disabled",
                f"backend is disabled by deployment policy: {capability.backend_kind}",
                trace,
            )
        enabled_capabilities = {
            str(tool_id)
            for tool_id in backend_policy.get("capabilities", [])
            if str(tool_id)
        }
        if capability.tool_id not in enabled_capabilities:
            return _deny(
                "deployment_capability_disabled",
                f"capability is disabled by deployment policy: {capability.tool_id}",
                trace,
            )

        scope_error = _scope_error(capability.scope_kind, context)
        if scope_error:
            return _deny(scope_error, "required execution scope is missing", trace)

        approval_required = capability.approval_class == "required" or (
            capability.approval_class == "conditional"
            and bool(context.get("requires_approval", False))
        )
        if approval_required and not _approval_is_current(context):
            return _deny(
                "current_approval_required",
                "a current approval bound to the truth version is required",
                trace,
            )
        return CapabilityDecision(allowed=True, trace=trace)

    def _backend_policy(self, backend_kind: str) -> dict[str, Any]:
        configured = dict(self._routing.get("backends") or {}).get(backend_kind)
        if isinstance(configured, Mapping):
            return dict(configured)
        if backend_kind == "docker_flow":
            container = dict(self._deployment_policy.get("container") or {})
            return {
                "enabled": bool(container.get("enabled", False)),
                "capabilities": list(container.get("enabled_tools", [])),
            }
        return {}


def _deny(
    reason_code: str,
    message: str,
    trace: Mapping[str, Any],
) -> CapabilityDecision:
    return CapabilityDecision(
        allowed=False,
        reason_code=reason_code,
        message=message,
        trace=dict(trace),
    )


def _scope_error(scope_kind: str, context: Mapping[str, Any]) -> str:
    if not str(context.get("flow_id") or "").strip():
        return "flow_identity_required"
    if scope_kind == "task" and not str(context.get("task_id") or "").strip():
        return "task_identity_required"
    if scope_kind in {"authorized_scope", "service_egress"}:
        values = context.get("authorized_scope")
        if isinstance(values, (str, bytes)) or not values:
            return "authorized_scope_required"
    if scope_kind == "memory_visibility" and not str(
        context.get("task_id") or ""
    ).strip():
        return "task_identity_required"
    return ""


def _approval_is_current(context: Mapping[str, Any]) -> bool:
    if context.get("approval_granted") is not True:
        return False
    try:
        return int(context["approval_granted_truth_version"]) == int(
            context["truth_version"]
        )
    except (KeyError, TypeError, ValueError):
        return False
