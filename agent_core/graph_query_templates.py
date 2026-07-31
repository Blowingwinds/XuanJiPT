"""Read-only graph query template registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class GraphQueryTemplate:
    template_id: str
    required_params: tuple[str, ...]
    result_limit: int = 100


class GraphQueryTemplateRegistry:
    def __init__(self, templates: list[GraphQueryTemplate]) -> None:
        self._templates = {template.template_id: template for template in templates}

    @classmethod
    def default(cls) -> "GraphQueryTemplateRegistry":
        return cls(
            [
                GraphQueryTemplate("asset_by_ip", ("ip",), 1),
                GraphQueryTemplate("asset_by_host", ("host",), 1),
                GraphQueryTemplate("services_by_asset", ("target",), 100),
                GraphQueryTemplate("service_by_port", ("target", "port"), 10),
                GraphQueryTemplate("web_services_by_host", ("host",), 100),
                GraphQueryTemplate("findings_by_asset", ("target",), 100),
                GraphQueryTemplate("latest_target_snapshot", ("target",), 1),
            ]
        )

    def get(self, template_id: str) -> GraphQueryTemplate | None:
        return self._templates.get(template_id)

    def validate_intent(self, intent: dict[str, Any]) -> dict[str, Any]:
        template_id = str(intent.get("template_id") or "")
        template = self.get(template_id)
        if template is None:
            return {"valid": False, "reason": "unknown_template_id"}
        params = intent.get("params") or {}
        if not isinstance(params, dict):
            return {"valid": False, "reason": "params_must_be_object"}
        missing = [name for name in template.required_params if name not in params]
        if missing:
            return {"valid": False, "reason": "missing_params", "missing_params": missing}
        return {"valid": True, "template": template, "params": params}
