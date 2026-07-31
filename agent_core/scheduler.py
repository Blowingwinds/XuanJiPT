"""Action readiness selection for validated PTT-DAGs."""

from __future__ import annotations

from typing import Any

from .action_status import transition_action_status


DEFAULT_SCHEDULER_POLICY = {
    "max_parallel_actions": 1,
    "ready_status": "ready",
    "dependency_success_status": "success",
}


def ready_actions(
    dag: dict[str, Any],
    *,
    execution_policy: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return Action nodes ready to be handed to an adapter.

    The scheduler only selects candidates. It does not mutate the DAG, perform
    approval transitions, or execute tools.
    """

    policy = _scheduler_policy(execution_policy)
    max_parallel = int(policy.get("max_parallel_actions", 1))
    if max_parallel <= 0:
        return []

    nodes = list(dag.get("nodes", []))
    node_by_id = {
        node.get("node_id"): node
        for node in nodes
        if isinstance(node, dict) and node.get("node_id")
    }
    dependencies_by_target = _dependencies_by_target(dag)
    running_count = sum(
        1
        for node in nodes
        if node.get("level") == "Action" and node.get("status") == "running"
    )
    remaining_slots = max_parallel - running_count
    if remaining_slots <= 0:
        return []

    ready_status = policy.get("ready_status", "ready")
    selected: list[dict[str, Any]] = []
    for node in nodes:
        if node.get("level") != "Action":
            continue
        if node.get("status") != ready_status:
            continue
        if not _dependencies_satisfied(node, dependencies_by_target, node_by_id, policy):
            continue

        selected.append(node)
        if len(selected) >= remaining_slots:
            break

    return selected


def release_ready_actions(
    dag: dict[str, Any],
    *,
    execution_policy: dict[str, Any] | None = None,
) -> list[str]:
    """Move pending Actions with satisfied dependencies to ready status."""

    policy = _scheduler_policy(execution_policy)
    dependencies_by_target = _dependencies_by_target(dag)
    node_by_id = {
        node.get("node_id"): node
        for node in dag.get("nodes", [])
        if isinstance(node, dict) and node.get("node_id")
    }
    released: list[str] = []

    for node in dag.get("nodes", []):
        if node.get("level") != "Action" or node.get("status") != "pending":
            continue
        dependencies = set(node.get("depends_on", []))
        dependencies.update(dependencies_by_target.get(node.get("node_id"), []))
        if not dependencies:
            continue
        if _dependencies_satisfied(node, dependencies_by_target, node_by_id, policy):
            transition_action_status(node, policy.get("ready_status", "ready"))
            released.append(node["node_id"])

    return released


def _scheduler_policy(execution_policy: dict[str, Any] | None) -> dict[str, Any]:
    policy = dict(DEFAULT_SCHEDULER_POLICY)
    policy.update((execution_policy or {}).get("scheduler", {}))
    return policy


def _dependencies_by_target(dag: dict[str, Any]) -> dict[str, list[str]]:
    dependencies: dict[str, list[str]] = {}
    for edge in dag.get("edges", []):
        if edge.get("edge_type") != "depends_on":
            continue
        source = edge.get("from", edge.get("source"))
        target = edge.get("to", edge.get("target"))
        if source and target:
            dependencies.setdefault(target, []).append(source)
    return dependencies


def _dependencies_satisfied(
    node: dict[str, Any],
    dependencies_by_target: dict[str, list[str]],
    node_by_id: dict[str, dict[str, Any]],
    policy: dict[str, Any],
) -> bool:
    node_id = node.get("node_id")
    dependencies = set(node.get("depends_on", []))
    dependencies.update(dependencies_by_target.get(node_id, []))
    dependency_success_status = policy.get("dependency_success_status", "success")

    for dependency_id in dependencies:
        dependency = node_by_id.get(dependency_id)
        if dependency is None or dependency.get("status") != dependency_success_status:
            return False
    return True
