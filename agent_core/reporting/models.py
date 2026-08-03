"""Typed view of the serialized Stage 5 report contract."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AssessmentReport:
    report_version: str
    report_id: str
    generated_at: str
    truth_version: int
    status: str
    goal: str
    scope: list[str]
    sections: dict[str, Any]
    policy: dict[str, Any]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AssessmentReport":
        return cls(
            report_version=str(payload.get("report_version") or ""),
            report_id=str(payload.get("report_id") or ""),
            generated_at=str(payload.get("generated_at") or ""),
            truth_version=int(payload.get("truth_version", 0) or 0),
            status=str(payload.get("status") or ""),
            goal=str(payload.get("goal") or ""),
            scope=[str(item) for item in payload.get("scope") or []],
            sections=deepcopy(payload.get("sections") or {}),
            policy=deepcopy(payload.get("policy") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_version": self.report_version,
            "report_id": self.report_id,
            "generated_at": self.generated_at,
            "truth_version": self.truth_version,
            "status": self.status,
            "goal": self.goal,
            "scope": list(self.scope),
            "sections": deepcopy(self.sections),
            "policy": deepcopy(self.policy),
        }


__all__ = ["AssessmentReport"]
