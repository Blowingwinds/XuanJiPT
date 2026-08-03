"""BlackboardDelta helpers for Stage 2 short-term truth updates."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def create_blackboard_delta(
    source_action_id: str,
    *,
    facts_added: list[dict[str, Any]] | None = None,
    facts_updated: list[dict[str, Any]] | None = None,
    findings: list[dict[str, Any]] | None = None,
    invalidated_assumptions: list[dict[str, Any]] | None = None,
    suggested_pruning: list[dict[str, Any]] | None = None,
    missing_inputs: list[str] | None = None,
) -> dict[str, Any]:
    delta = {
        "source_action_id": source_action_id,
        "facts_added": deepcopy(facts_added or []),
        "facts_updated": deepcopy(facts_updated or []),
        "findings": deepcopy(findings or []),
        "invalidated_assumptions": deepcopy(invalidated_assumptions or []),
        "suggested_pruning": deepcopy(suggested_pruning or []),
        "missing_inputs": list(missing_inputs or []),
    }
    if delta["missing_inputs"]:
        delta["status"] = "missing_inputs"
    return delta


def merge_delta_into_snapshot(snapshot: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    updated = _normalized_snapshot(snapshot)
    next_version = int(updated.get("truth_version", 0)) + 1

    for fact in list(delta.get("facts_added", [])) + list(delta.get("facts_updated", [])):
        _merge_fact(updated, fact)
    for finding in delta.get("findings", []):
        target = str(finding.get("target") or _target_from_delta(delta) or "unknown")
        target_state = _target_state(updated, target)
        target_state.setdefault("findings", []).append(deepcopy(finding))

    recorded_delta = deepcopy(delta)
    recorded_delta["truth_version_after"] = next_version
    updated["truth_version"] = next_version
    updated.setdefault("blackboard_deltas", []).append(recorded_delta)
    return updated


def _normalized_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    updated = deepcopy(snapshot or {})
    updated.setdefault("truth_version", 0)
    updated.setdefault("targets", {})
    updated.setdefault("blackboard_deltas", [])
    return updated


def _merge_fact(snapshot: dict[str, Any], fact: dict[str, Any]) -> None:
    target = str(fact.get("target") or "unknown")
    target_state = _target_state(snapshot, target)
    fact_type = fact.get("type")
    if fact_type == "service":
        _merge_service(target_state.setdefault("services", []), fact)
        return
    if fact_type == "open_port":
        open_ports = target_state.setdefault("facts", {}).setdefault("open_ports", [])
        port = fact.get("port")
        if port not in open_ports:
            open_ports.append(port)
        return

    facts = target_state.setdefault("facts", {})
    key = fact.get("name") or fact.get("key") or fact_type
    if key:
        facts[str(key)] = deepcopy(fact.get("value", fact))


def _merge_service(services: list[dict[str, Any]], service: dict[str, Any]) -> None:
    normalized = {
        key: deepcopy(value)
        for key, value in service.items()
        if key not in {"type", "target"}
    }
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


def _target_state(snapshot: dict[str, Any], target: str) -> dict[str, Any]:
    return snapshot.setdefault("targets", {}).setdefault(
        target,
        {"asset": {"host": target}, "services": [], "facts": {}, "findings": []},
    )


def _target_from_delta(delta: dict[str, Any]) -> str | None:
    for collection_name in ("facts_added", "facts_updated", "findings"):
        for item in delta.get(collection_name, []):
            if item.get("target"):
                return str(item["target"])
    return None
