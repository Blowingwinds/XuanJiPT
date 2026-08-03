"""Controlled reconnaissance probe runner interfaces.

The default implementation is a deterministic mock probe. It models the shape
of tool-backed observations without running external commands.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..blackboard.delta import create_blackboard_delta


class ReconProbeRunner(Protocol):
    def run(self, action: dict[str, Any]) -> dict[str, Any]:
        ...


class MockReconProbeRunner:
    def run(self, action: dict[str, Any]) -> dict[str, Any]:
        operator_id = action.get("operator_id")
        if operator_id == "op_port_scan":
            return _verified_delta(
                action,
                tool_id="mock_port_scanner",
                facts_added=[
                    {
                        "type": "open_port",
                        "target": _target(action),
                        "port": 80,
                        "protocol": "tcp",
                        "state": "open",
                    }
                ],
            )
        if operator_id == "op_service_fingerprint":
            port = int(action.get("parameters", {}).get("port", action.get("port", 80)))
            service_name = "https" if port == 443 else "http"
            return _verified_delta(
                action,
                tool_id="mock_service_fingerprint",
                facts_added=[
                    {
                        "type": "service",
                        "target": _target(action),
                        "port": port,
                        "protocol": "tcp",
                        "service_name": service_name,
                        "version": f"mock-{service_name}-1.0",
                    }
                ],
            )
        return _verified_delta(
            action,
            tool_id="mock_recon_probe",
            facts_added=[
                {
                    "type": "fact",
                    "target": _target(action),
                    "name": f"{operator_id}_observed",
                    "value": True,
                }
            ],
        )


def _verified_delta(
    action: dict[str, Any],
    *,
    tool_id: str,
    facts_added: list[dict[str, Any]],
) -> dict[str, Any]:
    delta = create_blackboard_delta(_action_id(action), facts_added=facts_added)
    delta["verified"] = True
    delta["tool_result"] = {
        "tool_id": tool_id,
        "status": "success",
        "action_id": _action_id(action),
    }
    return delta


def _action_id(action: dict[str, Any]) -> str:
    return str(action.get("node_id") or action.get("action_id") or action.get("operator_id"))


def _target(action: dict[str, Any]) -> str:
    return str(action.get("target") or "unknown")
