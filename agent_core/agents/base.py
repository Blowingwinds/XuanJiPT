"""Shared interfaces for thin state-agent wrappers."""

from __future__ import annotations

from typing import Any, Protocol


class StateAgent(Protocol):
    name: str
    prompt_path: str

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        ...


def append_agent_trace(state: dict[str, Any], agent_name: str) -> dict[str, Any]:
    trace = list(state.get("agent_trace", []))
    trace.append(agent_name)
    state["agent_trace"] = trace
    return state
