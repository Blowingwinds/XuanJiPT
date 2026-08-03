"""Typed references and authorization for persisted evidence blobs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class EvidenceAuthorization:
    flow_id: str
    task_id: str = ""
    action_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.flow_id).strip():
            raise ValueError("authorization flow_id is required")
        object.__setattr__(self, "flow_id", str(self.flow_id).strip())
        object.__setattr__(self, "task_id", str(self.task_id).strip())
        object.__setattr__(
            self,
            "action_ids",
            tuple(
                dict.fromkeys(
                    str(value).strip()
                    for value in self.action_ids
                    if str(value).strip()
                )
            ),
        )

    @classmethod
    def from_value(
        cls,
        value: "EvidenceAuthorization | Mapping[str, Any]",
    ) -> "EvidenceAuthorization":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise TypeError("evidence authorization must be a mapping")
        action_ids = value.get("action_ids") or ()
        if isinstance(action_ids, str):
            action_ids = (action_ids,)
        return cls(
            flow_id=str(value.get("flow_id") or ""),
            task_id=str(value.get("task_id") or ""),
            action_ids=tuple(action_ids),
        )


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    evidence_ref: str
    sha256: str
    media_type: str
    byte_count: int
    truncated: bool
    flow_id: str
    task_id: str
    action_id: str
    retention_deadline: str
    stream_name: str = ""

    def __post_init__(self) -> None:
        for name in (
            "evidence_ref",
            "sha256",
            "media_type",
            "flow_id",
            "task_id",
            "action_id",
            "retention_deadline",
        ):
            if not str(getattr(self, name)).strip():
                raise ValueError(f"{name} is required")
        if int(self.byte_count) < 0:
            raise ValueError("byte_count must be non-negative")

    def __str__(self) -> str:
        return self.evidence_ref

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
