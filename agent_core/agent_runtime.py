"""Four-agent runtime entry point for the current deterministic boundaries."""

from __future__ import annotations

from typing import Any

from agent_core.agent_scheduler import AgentScheduleStep, run_agent_schedule
from agent_core.agents import ExecutionAgent, IntentAgent, PlanAgent, ReplanAgent
from agent_core.langgraph_runtime import create_initial_state


def run_four_agent_pipeline(
    user_message: str,
    *,
    intent_analysis: dict[str, Any] | None = None,
    execute: bool | None = None,
    replan: bool | None = None,
) -> dict[str, Any]:
    state = create_initial_state(user_message)
    if intent_analysis is not None:
        state["intent_analysis"] = intent_analysis

    steps = [
        AgentScheduleStep(name="IntentAgent", agent=IntentAgent()),
        AgentScheduleStep(
            name="PlanAgent",
            agent=PlanAgent(),
            when=lambda current: current.get("request") is not None,
            skip_reason="request is required",
        ),
    ]

    if execute is not None:
        steps.append(
            AgentScheduleStep(
                name="ExecutionAgent",
                agent=ExecutionAgent(execute=True),
                when=lambda _: bool(execute),
                skip_reason="execution disabled",
            )
        )
    if replan is not None:
        steps.append(
            AgentScheduleStep(
                name="ReplanAgent",
                agent=ReplanAgent(),
                when=lambda _: bool(replan),
                skip_reason="replan disabled",
            )
        )

    return run_agent_schedule(state, steps)
