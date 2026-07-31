"""IntentAgent wrapper for the existing intent-analysis state boundary."""

from __future__ import annotations

from typing import Any

from agent_core.langgraph_runtime import build_intent_state

from .base import append_agent_trace


class IntentAgent:
    name = "IntentAgent"
    prompt_path = "prompts/agents/intent_agent_prompt.md"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = build_intent_state(state)
        return append_agent_trace(next_state, self.name)
