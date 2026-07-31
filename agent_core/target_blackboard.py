"""TargetBlackboard short-term truth space helpers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .blackboard_delta import merge_delta_into_snapshot


def initialize_target_blackboard(target: str, graph_snapshot: dict[str, Any]) -> dict[str, Any]:
    target = str(target)
    snapshot = deepcopy(graph_snapshot or {})
    target_state = {
        "asset": deepcopy(snapshot.get("asset", {"host": target})),
        "services": deepcopy(snapshot.get("services", [])),
        "facts": deepcopy(snapshot.get("facts", {})),
        "findings": deepcopy(snapshot.get("findings", [])),
    }
    return {
        "target": target,
        "truth_version": 0,
        "baseline_graph_snapshot": snapshot,
        "targets": {target: target_state},
        "blackboard_deltas": [],
    }


def apply_blackboard_delta(blackboard: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    baseline = deepcopy((blackboard or {}).get("baseline_graph_snapshot", {}))
    target = (blackboard or {}).get("target")
    updated = merge_delta_into_snapshot(blackboard, delta)
    if baseline:
        updated["baseline_graph_snapshot"] = baseline
    if target:
        updated["target"] = target
    return updated


def recent_blackboard_deltas(
    blackboard: dict[str, Any],
    limit: int = 5,
) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    return deepcopy(list((blackboard or {}).get("blackboard_deltas", []))[-limit:])
