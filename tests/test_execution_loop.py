from ptt_orchestrator.adapters.mock_adapter import MockAdapter
from ptt_orchestrator.core.blackboard import Blackboard
from ptt_orchestrator.core.execution_loop import run_execution_tick


def _policy(max_parallel_actions: int = 1) -> dict:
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
        "graph_id": "ptt-dag-execution-test",
        "name": "execution test",
        "selected_route_id": "route_basic_exposure_assessment",
        "nodes": [
            {"node_id": "goal-001", "level": "Goal", "name": "goal", "status": "pending"},
            {
                "node_id": "act-ready",
                "level": "Action",
                "name": "host_discovery",
                "operator_id": "op_host_discovery",
                "status": "ready",
                "depends_on": [],
            },
            {
                "node_id": "act-dependent",
                "level": "Action",
                "name": "port_scan",
                "operator_id": "op_port_scan",
                "status": "ready",
                "depends_on": ["act-ready"],
            },
            {
                "node_id": "act-approval",
                "level": "Action",
                "name": "weak_credential_check",
                "operator_id": "op_weak_credential_check",
                "status": "waiting_approval",
                "depends_on": [],
            },
        ],
        "edges": [
            {"edge_type": "depends_on", "from": "act-ready", "to": "act-dependent"},
        ],
        "metadata": {},
    }


def _node(dag: dict, node_id: str) -> dict:
    return next(node for node in dag["nodes"] if node["node_id"] == node_id)


def test_execution_tick_runs_one_ready_action_and_stores_result() -> None:
    dag = _dag()
    blackboard = Blackboard()

    summary = run_execution_tick(
        dag,
        adapter=MockAdapter(),
        blackboard=blackboard,
        execution_policy=_policy(max_parallel_actions=1),
    )

    assert summary == {"selected": ["act-ready"], "succeeded": ["act-ready"], "failed": []}
    assert _node(dag, "act-ready")["status"] == "success"
    assert blackboard.action_results["act-ready"]["status"] == "success"
    assert blackboard.action_results["act-ready"]["mock"] is True
    assert blackboard.events[-1]["event_type"] == "action_success"


def test_execution_tick_releases_dependent_action_after_prior_success() -> None:
    dag = _dag()
    blackboard = Blackboard()
    run_execution_tick(
        dag,
        adapter=MockAdapter(),
        blackboard=blackboard,
        execution_policy=_policy(max_parallel_actions=1),
    )

    summary = run_execution_tick(
        dag,
        adapter=MockAdapter(),
        blackboard=blackboard,
        execution_policy=_policy(max_parallel_actions=1),
    )

    assert summary["selected"] == ["act-dependent"]
    assert _node(dag, "act-dependent")["status"] == "success"
    assert blackboard.action_results["act-dependent"]["status"] == "success"


def test_execution_tick_leaves_waiting_approval_untouched() -> None:
    dag = _dag()
    blackboard = Blackboard()

    run_execution_tick(
        dag,
        adapter=MockAdapter(),
        blackboard=blackboard,
        execution_policy=_policy(max_parallel_actions=2),
    )

    assert _node(dag, "act-approval")["status"] == "waiting_approval"
    assert "act-approval" not in blackboard.action_results


class FailingAdapter(MockAdapter):
    def execute(self, command: dict) -> dict:
        return {"status": "failed", "command": command, "mock": True, "error": "mock failure"}


def test_execution_tick_records_failed_adapter_result() -> None:
    dag = _dag()
    blackboard = Blackboard()

    summary = run_execution_tick(
        dag,
        adapter=FailingAdapter(),
        blackboard=blackboard,
        execution_policy=_policy(max_parallel_actions=1),
    )

    assert summary == {"selected": ["act-ready"], "succeeded": [], "failed": ["act-ready"]}
    assert _node(dag, "act-ready")["status"] == "failed"
    assert blackboard.action_results["act-ready"]["status"] == "failed"
    assert blackboard.events[-1]["event_type"] == "action_failed"
