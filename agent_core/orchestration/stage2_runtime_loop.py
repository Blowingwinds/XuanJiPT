"""Multi-tick Stage 2 runtime loop before Neo4j persistence."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.execution.action_executor import execute_ready_actions
from agent_core.agent_scheduler import (
    ActionParameterInstantiationAgent,
    AgentScheduleStep,
    GraphSnapshotInitAgent,
    run_agent_schedule,
)
from agent_core.agents import ReconAgent, ReplanAgent
from agent_core.environment_graph import EnvironmentGraphStore, InMemoryEnvironmentGraphStore
from agent_core.execution.execution_gate import MinimalExecutionGate, apply_execution_gate
from agent_core.blackboard.graph_commit import commit_verified_task_deltas
from agent_core.scheduler import ready_actions, release_ready_actions


def run_stage2_runtime_loop(
    initial_state: dict[str, Any],
    *,
    graph_store: EnvironmentGraphStore | None = None,
    max_ticks: int = 10,
    commit_verified_deltas: bool = False,
    task_id: str = "stage2-runtime-task",
    execution_gate: MinimalExecutionGate | None = None,
) -> dict[str, Any]:
    state = deepcopy(initial_state)
    store = graph_store or InMemoryEnvironmentGraphStore()
    if max_ticks <= 0:
        state["stage2_runtime_results"] = {
            "completed": False,
            "reason": "max_ticks must be positive",
            "tick_count": 0,
            "ticks": [],
        }
        return state

    state = run_agent_schedule(
        state,
        [
            AgentScheduleStep(
                name="GraphSnapshotInit",
                agent=GraphSnapshotInitAgent(graph_store=store),
            )
        ],
    )

    ticks: list[dict[str, Any]] = []
    stop_reason = "max_ticks_reached"
    for tick_index in range(1, max_ticks + 1):
        release_ready_actions(state["ptt_dag"])
        selected_before = [
            action["node_id"]
            for action in ready_actions(state["ptt_dag"])
        ]
        if not selected_before:
            stop_reason = "blocked_no_ready_actions"
            break

        gate_result = apply_execution_gate(
            state["ptt_dag"],
            execution_gate or MinimalExecutionGate(),
        )
        selected_after_gate = [
            action["node_id"]
            for action in ready_actions(state["ptt_dag"])
        ]
        if not selected_after_gate:
            ticks.append(
                {
                    "tick": tick_index,
                    "selected_action_ids": selected_before,
                    "released_action_ids": [],
                    "truth_version": state.get("truth_version", 0),
                    "recon_results": dict(state.get("recon_results", {})),
                    "action_instantiation_results": dict(
                        state.get("action_instantiation_results", {})
                    ),
                    "execution_gate": gate_result,
                }
            )
            break

        state = run_agent_schedule(
            state,
            [
                AgentScheduleStep(
                    name="ActionParameterInstantiation",
                    agent=ActionParameterInstantiationAgent(),
                ),
            ],
        )
        state = execute_ready_actions(state)
        state = run_agent_schedule(
            state,
            [
                AgentScheduleStep(name="ReconAgent", agent=ReconAgent()),
                AgentScheduleStep(name="ReplanAgent", agent=ReplanAgent()),
            ],
        )
        released_after = release_ready_actions(state["ptt_dag"])
        ticks.append(
            {
                "tick": tick_index,
                "selected_action_ids": selected_before,
                "released_action_ids": released_after,
                "truth_version": state.get("truth_version", 0),
                "recon_results": dict(state.get("recon_results", {})),
                "action_instantiation_results": dict(
                    state.get("action_instantiation_results", {})
                ),
                "execution_gate": gate_result,
            }
        )

    completed, reason, blocked_action_ids, terminal_action_counts = _runtime_outcome(
        state.get("ptt_dag", {}),
        stop_reason=stop_reason,
    )
    state["stage2_runtime_results"] = {
        "completed": completed,
        "reason": reason,
        "tick_count": len(ticks),
        "ticks": ticks,
        "blocked_action_ids": blocked_action_ids,
        "terminal_action_counts": terminal_action_counts,
    }
    if commit_verified_deltas:
        state["stage2_runtime_results"]["graph_commit"] = commit_verified_task_deltas(
            task_id,
            state.get("target_blackboard", {}),
            store,
        )
    return state


def _runtime_outcome(
    dag: dict[str, Any],
    *,
    stop_reason: str,
) -> tuple[bool, str, list[str], dict[str, int]]:
    terminal = {"success", "failed", "skipped", "pruned"}
    actions = [
        node
        for node in dag.get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
    ]
    counts = {
        status: sum(action.get("status") == status for action in actions)
        for status in sorted(terminal)
    }
    blocked = [
        str(action["node_id"])
        for action in actions
        if action.get("status") not in terminal
    ]
    completed = bool(actions) and not blocked
    if completed and counts["failed"]:
        return True, "terminal_with_failures", [], counts
    if completed and counts["skipped"]:
        return True, "terminal_with_skips", [], counts
    if completed:
        return True, "all_actions_terminal", [], counts
    return False, stop_reason, blocked, counts
