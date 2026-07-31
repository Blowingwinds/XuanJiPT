"""ExecutionAgent wrapper for safe mock Action execution."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from knowledge_base.loaders import load_yaml
from tool_library.legacy_adapters.mock_adapter import MockAdapter

from agent_core.execution_loop import run_execution_tick
from agent_core.scheduler import ready_actions, release_ready_actions
from agent_core.state import Blackboard

from .base import append_agent_trace


class ExecutionAgent:
    name = "ExecutionAgent"
    prompt_path = "prompts/agents/execution_agent_prompt.md"

    def __init__(self, *, execute: bool = False) -> None:
        self.execute = execute

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        if not self.execute:
            next_state["execution_skipped"] = True
            next_state["execution_results"] = {
                "executed": False,
                "reason": "execution disabled",
            }
            return append_agent_trace(next_state, self.name)

        dag = next_state.get("ptt_dag")
        if not next_state.get("validation_valid") or not isinstance(dag, dict):
            next_state["execution_skipped"] = True
            next_state["execution_results"] = {
                "executed": False,
                "reason": "validated ptt_dag is required",
            }
            return append_agent_trace(next_state, self.name)

        execution_policy = load_yaml("knowledge_base/policies/execution_policy.yaml")
        blackboard = Blackboard()
        adapter = MockAdapter()
        tick_summaries: list[dict[str, list[str]]] = []

        while ready_actions(dag, execution_policy=execution_policy):
            tick_summaries.append(
                run_execution_tick(
                    dag,
                    adapter=adapter,
                    blackboard=blackboard,
                    execution_policy=execution_policy,
                )
            )
            release_ready_actions(dag, execution_policy=execution_policy)

        snapshot = blackboard.snapshot()
        next_state["execution_skipped"] = False
        next_state["blackboard_snapshot"] = snapshot
        next_state["execution_results"] = {
            "executed": True,
            "tick_count": len(tick_summaries),
            "ticks": tick_summaries,
            "action_result_ids": sorted(blackboard.action_results),
            "action_results": dict(blackboard.action_results),
        }
        return append_agent_trace(next_state, self.name)
