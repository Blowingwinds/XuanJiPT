"""PlanAgent wrapper for constrained PTT-DAG planning and validation."""

from __future__ import annotations

from typing import Any

from agent_core.langgraph_runtime import build_planning_state, validate_planning_state

from .base import append_agent_trace


class PlanAgent:
    name = "PlanAgent"
    prompt_path = "prompts/agents/plan_agent_prompt.md"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = build_planning_state(state)
        next_state = validate_planning_state(next_state)
        return append_agent_trace(next_state, self.name)
