"""Scope-filtered, evidence-backed memory shared between Flow Tasks."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Iterable, Mapping

from .events import PersistentEventSink
from .input import ScopePolicy, normalize_target, normalize_targets
from .models import (
    FlowMemorySnapshot,
    NewFlowEvent,
    public_serialize,
)
from .store import FlowStore


FACT_KINDS = {"asset", "service", "finding"}
PROVENANCE_FIELDS = (
    "source_task_id",
    "source_action_id",
    "evidence_ref",
    "observed_at",
    "confidence",
)


@dataclass(frozen=True, slots=True)
class MemoryExportResult:
    snapshot: FlowMemorySnapshot
    diagnostics: tuple[NewFlowEvent, ...] = ()
    created: bool = True


@dataclass(frozen=True, slots=True)
class FlowMemoryVisibility:
    """Tenant/Flow read boundary applied even after a backend has filtered."""

    tenant_id: str
    flow_id: str

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.flow_id:
            raise ValueError("tenant_id and flow_id are required for memory visibility")

    def can_read(self, record: Mapping[str, Any]) -> bool:
        if str(record.get("tenant_id") or "") != self.tenant_id:
            return False
        visibility = str(record.get("visibility") or "private")
        return visibility == "tenant" or (
            visibility == "private"
            and str(record.get("flow_id") or "") == self.flow_id
        )


class FlowMemoryExporter:
    def __init__(self, *, scope_policy: ScopePolicy | None = None) -> None:
        self.scope_policy = scope_policy or ScopePolicy()

    def export(
        self,
        *,
        flow_id: str,
        task_id: str,
        authorized_scope: tuple[str, ...] | list[str],
        task_result: Mapping[str, Any],
        previous: FlowMemorySnapshot | None = None,
    ) -> MemoryExportResult:
        if previous is not None and previous.task_id == task_id:
            return MemoryExportResult(snapshot=previous, created=False)
        roots = normalize_targets(authorized_scope)
        if not roots:
            raise ValueError("authorized_scope is required for memory export")
        diagnostics: list[NewFlowEvent] = []
        accepted: dict[str, list[dict[str, Any]]] = {
            "asset": [],
            "service": [],
            "finding": [],
        }
        for fact in task_result.get("verified_facts") or ():
            if not isinstance(fact, Mapping):
                continue
            kind = str(fact.get("kind") or "")
            target = str(fact.get("target") or "")
            if kind not in FACT_KINDS or fact.get("verified") is not True:
                diagnostics.append(
                    _excluded(flow_id, task_id, kind, target, "unverified")
                )
                continue
            if not _valid_provenance(fact, task_id):
                diagnostics.append(
                    _excluded(flow_id, task_id, kind, target, "missing_provenance")
                )
                continue
            try:
                normalized_target = normalize_target(target)
            except ValueError:
                diagnostics.append(
                    _excluded(flow_id, task_id, kind, target, "invalid_target")
                )
                continue
            if not self.scope_policy.contains(normalized_target, roots):
                diagnostics.append(
                    _excluded(
                        flow_id,
                        task_id,
                        kind,
                        normalized_target,
                        "out_of_scope",
                    )
                )
                continue
            value = fact.get("value")
            if not isinstance(value, Mapping):
                diagnostics.append(
                    _excluded(flow_id, task_id, kind, normalized_target, "invalid_value")
                )
                continue
            accepted[kind].append(
                {
                    **deepcopy(dict(value)),
                    "target": normalized_target,
                    **{
                        name: deepcopy(fact[name])
                        for name in PROVENANCE_FIELDS
                    },
                }
            )

        assets = _merge_records(
            previous.assets if previous else (),
            accepted["asset"],
            "asset",
        )
        services = _merge_records(
            previous.services if previous else (),
            accepted["service"],
            "service",
        )
        findings = _merge_records(
            previous.findings if previous else (),
            accepted["finding"],
            "finding",
        )
        evidence_refs = tuple(
            dict.fromkeys(
                [*(previous.evidence_refs if previous else ())]
                + [
                    str(record["evidence_ref"])
                    for records in accepted.values()
                    for record in records
                ]
            )
        )
        version = (previous.version if previous else 0) + 1
        summary = task_result.get("blackboard_summary_data")
        if not isinstance(summary, Mapping):
            summary = previous.blackboard_summary if previous else {}
        snapshot = FlowMemorySnapshot(
            id=f"memory-{flow_id}-{version}",
            flow_id=flow_id,
            task_id=task_id,
            version=version,
            authorized_scope_hash=_scope_hash(roots),
            assets=assets,
            services=services,
            findings=findings,
            evidence_refs=evidence_refs,
            blackboard_summary=deepcopy(dict(summary)),
        )
        return MemoryExportResult(
            snapshot=snapshot,
            diagnostics=tuple(diagnostics),
            created=True,
        )


class FlowMemoryImporter:
    def __init__(
        self,
        *,
        scope_policy: ScopePolicy | None = None,
        max_facts_per_kind: int = 50,
        max_context_chars: int = 32_000,
    ) -> None:
        if max_facts_per_kind <= 0:
            raise ValueError("max_facts_per_kind must be positive")
        if max_context_chars <= 0:
            raise ValueError("max_context_chars must be positive")
        self.scope_policy = scope_policy or ScopePolicy()
        self.max_facts_per_kind = int(max_facts_per_kind)
        self.max_context_chars = int(max_context_chars)

    def import_context(
        self,
        snapshot: FlowMemorySnapshot | None,
        *,
        authorized_scope: tuple[str, ...] | list[str],
    ) -> dict[str, Any]:
        if snapshot is None:
            return {
                "memory_version": 0,
                "assets": [],
                "services": [],
                "findings": [],
                "evidence_refs": [],
                "blackboard_summary": {},
            }
        roots = normalize_targets(authorized_scope)
        context = {
            "memory_version": snapshot.version,
            "assets": self._records(snapshot.assets, roots),
            "services": self._records(snapshot.services, roots),
            "findings": self._records(snapshot.findings, roots),
            "evidence_refs": list(snapshot.evidence_refs)[
                : self.max_facts_per_kind * 3
            ],
            "blackboard_summary": public_serialize(snapshot.blackboard_summary),
        }
        return _bound_context(context, self.max_context_chars)

    def _records(
        self,
        records: Iterable[Mapping[str, Any]],
        roots: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        accepted = [
            public_serialize(dict(record))
            for record in records
            if self.scope_policy.contains(str(record.get("target") or ""), roots)
        ]
        return accepted[: self.max_facts_per_kind]


class FlowMemoryManager:
    def __init__(
        self,
        store: FlowStore,
        *,
        exporter: FlowMemoryExporter | None = None,
        event_sink: PersistentEventSink | None = None,
    ) -> None:
        self.store = store
        self.exporter = exporter or FlowMemoryExporter()
        self.event_sink = event_sink

    def complete_task(
        self,
        *,
        flow_id: str,
        task_id: str,
        authorized_scope: tuple[str, ...] | list[str],
        task_result: Mapping[str, Any],
    ) -> MemoryExportResult:
        with self.store.unit_of_work() as uow:
            existing = uow.memory.for_task(flow_id, task_id)
            if existing is not None:
                return MemoryExportResult(snapshot=existing, created=False)
            previous = uow.memory.latest_for_flow(flow_id)
            result = self.exporter.export(
                flow_id=flow_id,
                task_id=task_id,
                authorized_scope=authorized_scope,
                task_result=task_result,
                previous=previous,
            )
            uow.memory.add(result.snapshot)
            events = [
                *result.diagnostics,
                NewFlowEvent(
                    flow_id=flow_id,
                    task_id=task_id,
                    event_type="memory.updated",
                    source="flow_memory",
                    payload={
                        "version": result.snapshot.version,
                        "asset_count": len(result.snapshot.assets),
                        "service_count": len(result.snapshot.services),
                        "finding_count": len(result.snapshot.findings),
                    },
                ),
            ]
            for event in events:
                if self.event_sink is not None:
                    self.event_sink.record(uow, event)
                else:
                    uow.events.append(event)
        if self.event_sink is not None:
            self.event_sink.publish_committed(uow)
        return result


def _valid_provenance(fact: Mapping[str, Any], task_id: str) -> bool:
    if any(name not in fact or fact[name] in (None, "") for name in PROVENANCE_FIELDS):
        return False
    if str(fact.get("source_task_id")) != task_id:
        return False
    try:
        confidence = float(fact["confidence"])
        observed = datetime.fromisoformat(
            str(fact["observed_at"]).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return False
    return (
        0.0 <= confidence <= 1.0
        and observed.tzinfo is not None
        and observed.utcoffset() == timezone.utc.utcoffset(observed)
    )


def _merge_records(
    previous: Iterable[Mapping[str, Any]],
    additions: Iterable[Mapping[str, Any]],
    kind: str,
) -> tuple[dict[str, Any], ...]:
    merged = [deepcopy(dict(record)) for record in previous]
    positions = {
        _identity(record, kind): index for index, record in enumerate(merged)
    }
    for addition_value in additions:
        addition = deepcopy(dict(addition_value))
        identity = _identity(addition, kind)
        if identity not in positions:
            positions[identity] = len(merged)
            merged.append(addition)
            continue
        index = positions[identity]
        current = merged[index]
        if _without_conflicts(current) == _without_conflicts(addition):
            continue
        conflicts = list(current.get("conflicts") or [])
        candidate = _without_conflicts(addition)
        if candidate not in conflicts:
            conflicts.append(candidate)
        current["conflicts"] = conflicts
    return tuple(merged)


def _identity(record: Mapping[str, Any], kind: str) -> tuple[Any, ...]:
    target = str(record.get("target") or "")
    if kind == "asset":
        return (target,)
    if kind == "service":
        return (
            target,
            str(record.get("protocol") or ""),
            str(record.get("port") or ""),
            str(record.get("name") or ""),
        )
    return (
        target,
        str(
            record.get("finding_id")
            or record.get("finding_type")
            or record.get("name")
            or "finding"
        ),
    )


def _without_conflicts(record: Mapping[str, Any]) -> dict[str, Any]:
    return {key: deepcopy(value) for key, value in record.items() if key != "conflicts"}


def _excluded(
    flow_id: str,
    task_id: str,
    kind: str,
    target: str,
    reason: str,
) -> NewFlowEvent:
    return NewFlowEvent(
        flow_id=flow_id,
        task_id=task_id,
        event_type="memory.fact_excluded",
        source="flow_memory",
        severity="warning",
        payload={"kind": kind, "target": target, "reason": reason},
    )


def _scope_hash(scope: tuple[str, ...]) -> str:
    encoded = json.dumps(sorted(scope), separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _bound_context(context: dict[str, Any], limit: int) -> dict[str, Any]:
    candidate = deepcopy(context)
    if len(json.dumps(candidate, ensure_ascii=False, sort_keys=True)) <= limit:
        return candidate
    for key in ("findings", "services", "assets"):
        while candidate[key] and len(
            json.dumps(candidate, ensure_ascii=False, sort_keys=True)
        ) > limit:
            candidate[key].pop()
    candidate["truncated"] = True
    if len(json.dumps(candidate, ensure_ascii=False, sort_keys=True)) > limit:
        candidate["blackboard_summary"] = {}
        candidate["evidence_refs"] = []
    return candidate
