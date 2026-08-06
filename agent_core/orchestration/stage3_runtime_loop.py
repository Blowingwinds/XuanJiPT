"""Standalone Stage 3 loop with lease arbitration and explicit HITL."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_core.agent_scheduler import (
    ActionParameterInstantiationAgent,
    AgentScheduleStep,
    GraphSnapshotInitAgent,
    run_agent_schedule,
)
from agent_core.agents import (
    ApprovalAgent,
    ArbiterAgent,
    LeasedExecutionAgent,
    ReplanAgent,
)
from agent_core.agents.replan_agent import supported_tool_ids_from_runtime
from agent_core.environment_graph import (
    EnvironmentGraphStore,
    InMemoryEnvironmentGraphStore,
)
from agent_core.execution.execution_gate import MinimalExecutionGate, apply_execution_gate
from agent_core.blackboard.graph_commit import commit_verified_task_deltas
from agent_core.governance.leases import InMemoryLeaseManager, LeaseManager
from agent_core.scheduler import release_ready_actions
from knowledge_base.loaders import load_yaml


TERMINAL_ACTION_STATUSES = {"success", "failed", "skipped", "pruned"}


def run_stage3_runtime_loop(
    initial_state: dict[str, Any],
    *,
    approval_decisions: list[dict[str, str]] | None = None,
    lease_manager: LeaseManager | None = None,
    graph_store: EnvironmentGraphStore | None = None,
    max_ticks: int = 20,
    commit_verified_deltas: bool = False,
    task_id: str = "stage3-runtime-task",
    execution_identity: dict[str, Any] | None = None,
    operator_runtime: Any | None = None,
) -> dict[str, Any]:
    state = deepcopy(initial_state)
    if execution_identity is not None:
        state["execution_identity"] = deepcopy(execution_identity)
    manager = lease_manager or InMemoryLeaseManager()
    store = graph_store or InMemoryEnvironmentGraphStore()
    approval_policy = load_yaml("knowledge_base/policies/approval_policy.yaml")

    _initialize_stage3_state(state, approval_decisions)
    if max_ticks <= 0:
        state["stage3_runtime_results"] = _result_summary(
            state,
            reason="max_ticks_reached",
            ticks=[],
        )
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
    _initialize_stage3_state(state, approval_decisions)

    arbiter = ArbiterAgent(manager, approval_policy=approval_policy)
    approval_agent = ApprovalAgent(manager, approval_policy=approval_policy)
    execution_agent = LeasedExecutionAgent(
        manager,
        operator_runtime=operator_runtime,
    )
    supported_tool_ids = supported_tool_ids_from_runtime(operator_runtime)
    gate = MinimalExecutionGate()
    ticks: list[dict[str, Any]] = []
    stop_reason = "max_ticks_reached"

    for tick_index in range(1, max_ticks + 1):
        expired = manager.expire_stale()
        _copy_lease_state(state, manager)
        released_before = release_ready_actions(state.get("ptt_dag") or {})

        state = run_agent_schedule(
            state,
            [
                AgentScheduleStep(
                    name="ActionParameterInstantiation",
                    agent=ActionParameterInstantiationAgent(),
                )
            ],
        )
        state = approval_agent.run(state)
        gate_result = apply_execution_gate(state.get("ptt_dag") or {}, gate)
        state = arbiter.run(state)
        if state.get("arbitration_result", {}).get("status") == "leased":
            state = execution_agent.run(state)
        state = run_agent_schedule(
            state,
            [
                AgentScheduleStep(
                    name="ReplanAgent",
                    agent=ReplanAgent(supported_tool_ids=supported_tool_ids),
                )
            ],
        )

        ticks.append(
            {
                "tick": tick_index,
                "expired_lease_ids": [lease["lease_id"] for lease in expired],
                "released_action_ids": released_before,
                "truth_version": _current_truth_version(state),
                "arbitration_result": deepcopy(
                    state.get("arbitration_result") or {}
                ),
                "execution_result": deepcopy(
                    state.get("stage3_execution_result") or {}
                ),
                "execution_gate": gate_result,
            }
        )

        actions = _actions(state)
        if actions and all(
            action.get("status") in TERMINAL_ACTION_STATUSES for action in actions
        ):
            stop_reason = _terminal_reason(actions)
            break
        if any(action.get("status") == "waiting_lease" for action in actions):
            stop_reason = "waiting_for_lease"
            break
        if any(action.get("status") == "waiting_approval" for action in actions):
            if not _has_processable_approval(state):
                stop_reason = "waiting_for_approval"
                break

    _copy_lease_state(state, manager)
    state["stage3_runtime_results"] = _result_summary(
        state,
        reason=stop_reason,
        ticks=ticks,
    )
    if commit_verified_deltas:
        state["stage3_runtime_results"]["graph_commit"] = (
            commit_verified_task_deltas(
                task_id,
                state.get("target_blackboard") or {},
                store,
            )
        )
    return state


def _initialize_stage3_state(
    state: dict[str, Any],
    approval_decisions: list[dict[str, str]] | None,
) -> None:
    state.setdefault("leases", {})
    state.setdefault("lease_events", [])
    state.setdefault("approval_queue", [])
    state.setdefault("approval_events", [])
    state.setdefault(
        "pending_approval_decisions",
        deepcopy(list(approval_decisions or [])),
    )
    state.setdefault("processed_approval_decision_ids", [])


def _copy_lease_state(state: dict[str, Any], manager: LeaseManager) -> None:
    state["leases"] = {
        lease["lease_id"]: lease for lease in manager.active_leases()
    }
    state["lease_events"] = manager.events()


def _actions(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
    ]


def _current_truth_version(state: dict[str, Any]) -> int:
    blackboard = state.get("target_blackboard") or {}
    return int(blackboard.get("truth_version", state.get("truth_version", 0)))


def _has_processable_approval(state: dict[str, Any]) -> bool:
    waiting_ids = {
        str(action.get("node_id") or "")
        for action in _actions(state)
        if action.get("status") == "waiting_approval"
    }
    processed = set(state.get("processed_approval_decision_ids") or [])
    return any(
        str(decision.get("action_id") or "") in waiting_ids
        and str(decision.get("decision_id") or "") not in processed
        for decision in state.get("pending_approval_decisions") or []
    )


def _terminal_reason(actions: list[dict[str, Any]]) -> str:
    statuses = {str(action.get("status") or "") for action in actions}
    if "failed" in statuses:
        return "terminal_with_failures"
    if statuses & {"skipped", "pruned"}:
        return "terminal_with_skips"
    return "all_actions_terminal"


def _result_summary(
    state: dict[str, Any],
    *,
    reason: str,
    ticks: list[dict[str, Any]],
) -> dict[str, Any]:
    actions = _actions(state)
    counts = {
        status: sum(action.get("status") == status for action in actions)
        for status in sorted(TERMINAL_ACTION_STATUSES)
    }
    blocked = [
        str(action.get("node_id") or "")
        for action in actions
        if action.get("status") not in TERMINAL_ACTION_STATUSES
    ]
    return {
        "completed": bool(actions) and not blocked,
        "reason": reason,
        "tick_count": len(ticks),
        "ticks": ticks,
        "blocked_action_ids": blocked,
        "terminal_action_counts": counts,
    }
