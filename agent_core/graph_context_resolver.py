"""Resolve controlled graph query intents against environment graph snapshots."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.environment_graph import EnvironmentGraphStore
from agent_core.graph_query_templates import GraphQueryTemplateRegistry


class GraphContextResolver:
    def __init__(
        self,
        graph_store: EnvironmentGraphStore,
        *,
        registry: GraphQueryTemplateRegistry | None = None,
    ) -> None:
        self.graph_store = graph_store
        self.registry = registry or GraphQueryTemplateRegistry.default()

    def resolve(self, intent: dict[str, Any]) -> dict[str, Any]:
        if "cypher" in intent:
            return {"status": "rejected", "reason": "raw_cypher_not_allowed"}

        validation = self.registry.validate_intent(intent)
        if not validation["valid"]:
            return {
                "status": "rejected",
                "reason": validation["reason"],
                **{
                    key: value
                    for key, value in validation.items()
                    if key not in {"valid", "reason"}
                },
            }

        template = validation["template"]
        params = validation["params"]
        rows = self._resolve_rows(template.template_id, params)
        return {
            "status": "ok",
            "template_id": template.template_id,
            "requested_by_action_id": intent.get("requested_by_action_id"),
            "rows": rows[: template.result_limit],
        }

    def _resolve_rows(self, template_id: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if template_id == "asset_by_ip":
            snapshot = self.graph_store.get_target_snapshot(str(params["ip"]))
            return [deepcopy(snapshot.get("asset", {}))]
        if template_id == "asset_by_host":
            snapshot = self.graph_store.get_target_snapshot(str(params["host"]))
            return [deepcopy(snapshot.get("asset", {}))]
        if template_id == "services_by_asset":
            snapshot = self.graph_store.get_target_snapshot(str(params["target"]))
            return deepcopy(list(snapshot.get("services", [])))
        if template_id == "service_by_port":
            snapshot = self.graph_store.get_target_snapshot(str(params["target"]))
            requested_port = int(params["port"])
            return [
                deepcopy(service)
                for service in snapshot.get("services", [])
                if int(service.get("port", -1)) == requested_port
            ]
        if template_id == "web_services_by_host":
            snapshot = self.graph_store.get_target_snapshot(str(params["host"]))
            return [
                deepcopy(service)
                for service in snapshot.get("services", [])
                if _is_web_service(service)
            ]
        if template_id == "findings_by_asset":
            snapshot = self.graph_store.get_target_snapshot(str(params["target"]))
            return deepcopy(list(snapshot.get("findings", [])))
        if template_id == "latest_target_snapshot":
            return [self.graph_store.get_target_snapshot(str(params["target"]))]
        return []


def _is_web_service(service: dict[str, Any]) -> bool:
    service_name = str(service.get("service_name") or "").lower()
    port = int(service.get("port", -1))
    return service_name in {"http", "https"} or port in {80, 443, 8080, 8443}
