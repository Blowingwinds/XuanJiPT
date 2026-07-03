"""Lightweight blackboard placeholder."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class Blackboard:
    assets: dict[str, Any] = field(default_factory=dict)
    services: dict[str, Any] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)
    action_results: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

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
