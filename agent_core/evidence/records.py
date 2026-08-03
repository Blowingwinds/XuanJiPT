"""Structured evidence records used by the Stage 5 reporting boundary."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """A redacted, traceable reference to an observation.

    EvidenceRecord intentionally stores references and normalized summaries,
    never raw process output.  ``evidence_ref`` is the stable deduplication key.
    """

    evidence_id: str
    evidence_ref: str
    evidence_kind: str
    source_action_id: str
    source_operator_id: str = ""
    target_id: str = ""
    truth_version: int = 0
    confidence: float = 0.0
    observed_at: str = ""
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.evidence_id:
            raise ValueError("evidence_id is required")
        if not self.evidence_ref:
            raise ValueError("evidence_ref is required")
        object.__setattr__(self, "evidence_ref", str(self.evidence_ref))
        if not self.source_action_id:
            raise ValueError("source_action_id is required")
        if not self.observed_at:
            object.__setattr__(
                self,
                "observed_at",
                datetime.now(timezone.utc).isoformat(),
            )
        object.__setattr__(
            self,
            "confidence",
            max(0.0, min(1.0, float(self.confidence))),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EvidenceStore:
    """Deterministic in-memory evidence index for the local MVP."""

    def __init__(self, records: Iterable[EvidenceRecord | dict[str, Any]] | None = None):
        self._records: dict[str, EvidenceRecord] = {}
        for record in records or ():
            self.add(record)

    def add(self, record: EvidenceRecord | dict[str, Any]) -> bool:
        normalized = (
            record
            if isinstance(record, EvidenceRecord)
            else EvidenceRecord(**dict(record))
        )
        if normalized.evidence_ref in self._records:
            return False
        self._records[normalized.evidence_ref] = normalized
        return True

    def extend(self, records: Iterable[EvidenceRecord | dict[str, Any]]) -> int:
        return sum(self.add(record) for record in records)

    def get(self, evidence_ref: str) -> EvidenceRecord | None:
        return self._records.get(str(evidence_ref))

    def snapshot(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self._records.values()]

    def for_target(self, target_id: str) -> list[dict[str, Any]]:
        return [
            record.to_dict()
            for record in self._records.values()
            if record.target_id == str(target_id)
        ]


def evidence_records_from_delta(
    delta: dict[str, Any],
    *,
    delta_index: int,
) -> list[EvidenceRecord]:
    """Create reference-only records from a normalized BlackboardDelta."""

    action_id = str(delta.get("source_action_id") or "unknown-action")
    operator_id = str(delta.get("source_operator_id") or "")
    target_id = str(
        delta.get("target_id")
        or _first_target(delta.get("facts_added"))
        or _first_target(delta.get("facts_updated"))
        or _first_target(delta.get("findings"))
        or ""
    )
    truth_version = int(delta.get("truth_version_after", delta.get("truth_version", 0)))
    refs = [str(item) for item in delta.get("evidence_refs", []) if str(item)]
    if not refs:
        refs = [f"internal:{action_id}:{delta_index}"]

    summary = _delta_summary(delta)
    return [
        EvidenceRecord(
            evidence_id=f"ev-{action_id}-{delta_index}-{index}",
            evidence_ref=reference,
            evidence_kind="tool_observation" if reference != f"internal:{action_id}:{delta_index}" else "action_observation",
            source_action_id=action_id,
            source_operator_id=operator_id,
            target_id=target_id,
            truth_version=truth_version,
            confidence=float(delta.get("confidence", 0.0) or 0.0),
            observed_at=str(delta.get("timestamp") or ""),
            summary=summary,
            metadata={
                "delta_id": str(delta.get("delta_id") or f"delta-{delta_index}"),
                "status": str(delta.get("status") or "observed"),
            },
        )
        for index, reference in enumerate(refs, start=1)
    ]


def _first_target(items: Any) -> str:
    if not isinstance(items, list):
        return ""
    for item in items:
        if isinstance(item, dict) and item.get("target"):
            return str(item["target"])
    return ""


def _delta_summary(delta: dict[str, Any]) -> str:
    names = [
        str(item.get("name") or item.get("finding_type") or item.get("type"))
        for key in ("facts_added", "facts_updated", "findings")
        for item in delta.get(key, [])
        if isinstance(item, dict)
        and (item.get("name") or item.get("finding_type") or item.get("type"))
    ]
    return ", ".join(dict.fromkeys(names))[:300]
