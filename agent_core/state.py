"""Lightweight blackboard placeholder."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


SENSITIVE_FIELD_PARTS = ("password", "secret", "token", "credential", "key")


@dataclass(slots=True)
class Blackboard:
    assets: dict[str, Any] = field(default_factory=dict)
    services: dict[str, Any] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)
    action_results: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def merge_asset(self, target: str, facts: dict[str, Any]) -> None:
        asset = self.assets.setdefault(target, {})
        asset.update(dict(facts))

    def merge_service(self, target: str, service: dict[str, Any]) -> None:
        services = self.services.setdefault(target, [])
        normalized = dict(service)
        existing = next(
            (
                item
                for item in services
                if item.get("port") == normalized.get("port")
                and item.get("protocol") == normalized.get("protocol")
            ),
            None,
        )
        if existing is None:
            services.append(normalized)
        else:
            existing.update(normalized)

    def append_finding(self, finding: dict[str, Any]) -> None:
        self.findings.append(dict(finding))

    def record_action_result(self, action_id: str, result: dict[str, Any]) -> None:
        self.action_results[action_id] = dict(result)

    def record_event(
        self,
        event_type: str,
        action_id: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.events.append(
            {
                "event_id": f"event-{len(self.events) + 1:04d}",
                "event_type": event_type,
                "action_id": action_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "details": dict(details or {}),
            }
        )

    def snapshot(self, *, redact: bool = True) -> dict[str, Any]:
        data = {
            "assets": self.assets,
            "services": self.services,
            "findings": self.findings,
            "action_results": self.action_results,
            "events": self.events,
        }
        return _redact(data) if redact else _copy(data)


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if any(part in str(key).lower() for part in SENSITIVE_FIELD_PARTS):
                result[key] = "[REDACTED]"
            else:
                result[key] = _redact(item)
        return result
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value
