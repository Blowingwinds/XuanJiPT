"""Environment graph store boundary for Stage 2."""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any

from .blackboard_delta import merge_delta_into_snapshot


class EnvironmentGraphStore(ABC):
    @abstractmethod
    def get_target_snapshot(self, target: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def commit_blackboard_deltas(
        self,
        task_id: str,
        deltas: list[dict[str, Any]],
    ) -> dict[str, Any]:
        ...


class InMemoryEnvironmentGraphStore(EnvironmentGraphStore):
    def __init__(self, initial_graph: dict[str, Any] | None = None) -> None:
        self._snapshot = deepcopy(initial_graph or {})
        self._snapshot.setdefault("truth_version", 0)
        self._snapshot.setdefault("targets", {})
        self._snapshot.setdefault("blackboard_deltas", [])
        self._committed_delta_ids: set[str] = set()

    def get_target_snapshot(self, target: str) -> dict[str, Any]:
        target = str(target)
        state = deepcopy(
            self._snapshot.get("targets", {}).get(
                target,
                {
                    "asset": {"host": target},
                    "services": [],
                    "facts": {},
                    "findings": [],
                },
            )
        )
        state.setdefault("asset", {"host": target})
        state.setdefault("services", [])
        state.setdefault("facts", {})
        state.setdefault("findings", [])
        return {
            "target": target,
            "asset": state["asset"],
            "services": state["services"],
            "facts": state["facts"],
            "findings": state["findings"],
        }

    def commit_blackboard_deltas(
        self,
        task_id: str,
        deltas: list[dict[str, Any]],
    ) -> dict[str, Any]:
        committed = 0
        for delta in deltas:
            delta_id = _delta_id(task_id, delta)
            if delta_id in self._committed_delta_ids:
                continue
            self._snapshot = merge_delta_into_snapshot(self._snapshot, delta)
            self._committed_delta_ids.add(delta_id)
            committed += 1
        return {"task_id": task_id, "committed_delta_count": committed}


def _delta_id(task_id: str, delta: dict[str, Any]) -> str:
    source = str(delta.get("source_action_id") or "unknown")
    version = delta.get("truth_version_after", "pending")
    return f"{task_id}:{source}:{version}"
