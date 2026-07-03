from copy import deepcopy

from ptt_orchestrator.core.scheduler import ready_actions, release_ready_actions


def _policy(max_parallel_actions: int = 2) -> dict:
    return {
        "scheduler": {
            "max_parallel_actions": max_parallel_actions,
            "ready_status": "ready",
            "terminal_statuses": ["success", "failed", "skipped", "waiting_approval"],
            "dependency_success_status": "success",
        }
    }


def _dag() -> dict:
    return {
        "graph_id": "ptt-dag-scheduler-test",
        "name": "scheduler test",
        "selected_route_id": "route_basic_exposure_assessment",
        "nodes": [
            {"node_id": "goal-001", "level": "Goal", "name": "goal", "status": "ready"},
            {
                "node_id": "act-ready",
                "level": "Action",
                "name": "ready action",
                "status": "ready",
                "depends_on": [],
            },
            {
                "node_id": "act-dependent",
                "level": "Action",
                "name": "dependent action",
                "status": "ready",
                "depends_on": ["act-ready"],
            },
        ],
        "edges": [
            {"edge_type": "depends_on", "from": "act-ready", "to": "act-dependent"},
        ],
    }


def test_action_with_no_dependencies_and_ready_status_is_schedulable() -> None:
    dag = _dag()

    selected = ready_actions(dag, execution_policy=_policy())

    assert [node["node_id"] for node in selected] == ["act-ready"]


def test_action_with_unmet_dependency_is_not_schedulable() -> None:
    dag = _dag()

    selected = ready_actions(dag, execution_policy=_policy())

    assert "act-dependent" not in {node["node_id"] for node in selected}


def test_action_becomes_schedulable_when_dependencies_succeed() -> None:
    dag = _dag()
    for node in dag["nodes"]:
        if node["node_id"] == "act-ready":
            node["status"] = "success"

    selected = ready_actions(dag, execution_policy=_policy())

    assert [node["node_id"] for node in selected] == ["act-dependent"]


def test_waiting_approval_is_never_schedulable() -> None:
    dag = _dag()
    dag["nodes"].append(
        {
            "node_id": "act-approval",
            "level": "Action",
            "name": "approval action",
            "status": "waiting_approval",
            "depends_on": [],
        }
    )

    selected = ready_actions(dag, execution_policy=_policy())

    assert "act-approval" not in {node["node_id"] for node in selected}


def test_max_parallel_actions_limits_selected_ready_actions() -> None:
    dag = _dag()
    dag["nodes"].append(
        {
            "node_id": "act-second-ready",
            "level": "Action",
            "name": "second ready action",
            "status": "ready",
            "depends_on": [],
        }
    )

    selected = ready_actions(dag, execution_policy=_policy(max_parallel_actions=1))

    assert [node["node_id"] for node in selected] == ["act-ready"]


def test_running_actions_count_against_parallel_limit() -> None:
    dag = _dag()
    dag["nodes"].append(
        {
            "node_id": "act-running",
            "level": "Action",
            "name": "running action",
            "status": "running",
            "depends_on": [],
        }
    )

    selected = ready_actions(dag, execution_policy=_policy(max_parallel_actions=1))

    assert selected == []


def test_non_action_nodes_are_ignored() -> None:
    dag = _dag()
    selected = ready_actions(dag, execution_policy=_policy())

    assert all(node["level"] == "Action" for node in selected)
    assert "goal-001" not in {node["node_id"] for node in selected}


def test_depends_on_edges_are_used_when_node_dependency_list_is_empty() -> None:
    dag = _dag()
    edge_only = deepcopy(dag)
    for node in edge_only["nodes"]:
        if node["node_id"] == "act-dependent":
            node["depends_on"] = []
        if node["node_id"] == "act-ready":
            node["status"] = "success"

    selected = ready_actions(edge_only, execution_policy=_policy())

    assert [node["node_id"] for node in selected] == ["act-dependent"]


def test_release_ready_actions_moves_pending_actions_when_dependencies_succeed() -> None:
    dag = _dag()
    for node in dag["nodes"]:
        if node["node_id"] == "act-ready":
            node["status"] = "success"
        if node["node_id"] == "act-dependent":
            node["status"] = "pending"

    released = release_ready_actions(dag, execution_policy=_policy())

    assert released == ["act-dependent"]
    assert next(node for node in dag["nodes"] if node["node_id"] == "act-dependent")[
        "status"
    ] == "ready"
