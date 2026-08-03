"""Commit verified short-term facts into the environment graph."""

from __future__ import annotations

from typing import Any

from ..environment_graph import EnvironmentGraphStore


def commit_verified_task_deltas(
    task_id: str,
    blackboard: dict[str, Any],
    graph_store: EnvironmentGraphStore,
) -> dict[str, Any]:
    deltas = [
        delta
        for delta in blackboard.get("blackboard_deltas", [])
        if _is_committable(delta)
    ]
    return graph_store.commit_blackboard_deltas(task_id, deltas)


def _is_committable(delta: dict[str, Any]) -> bool:
    if not delta.get("verified"):
        return False
    if delta.get("status") in {"rejected", "missing_inputs"}:
        return False
    if delta.get("missing_inputs"):
        return False
    return True
