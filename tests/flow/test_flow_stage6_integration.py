from __future__ import annotations

from copy import deepcopy

import pytest

from agent_core.flow_checkpoint import FlowCheckpointManager
from agent_core.flow_models import (
    ApprovalDecision,
    FlowEvent,
    FlowTaskRequest,
    ResumeTaskContext,
    utc_now,
)
from agent_core.mvp_runner import (
    build_local_stage1_ptt_plan,
    build_single_host_nmap_replan_stage1_plan,
    build_single_host_nmap_stage1_plan,
)
from agent_core.stage2_contract import accept_stage1_ptt_plan
from agent_core.stage3_runtime_loop import run_stage3_runtime_loop
from agent_core.stage6_runtime import (
    ScopeExpansionError,
    Stage6Runtime,
    is_stage6_paused,
)


class CollectingSink:
    def __init__(self) -> None:
        self.events: list[FlowEvent] = []

    def emit(self, value):
        event = FlowEvent(
            sequence=len(self.events) + 1,
            event_id=value.event_id,
            schema_version=value.schema_version,
            flow_id=value.flow_id,
            task_id=value.task_id,
            input_id=value.input_id,
            action_id=value.action_id,
            event_type=value.event_type,
            source=value.source,
            severity=value.severity,
            correlation_id=value.correlation_id,
            causation_id=value.causation_id,
            payload=value.payload,
            created_at=utc_now(),
        )
        self.events.append(event)
        return event


def _safe_request(**overrides) -> FlowTaskRequest:
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "input_id": "input-001",
        "thread_id": "thread-001",
        "raw_text": "Triage samples/app.bin",
        "goal": "Triage samples/app.bin",
        "intent": "local_artifact_static_triage",
        "authorized_scope": ("samples/app.bin",),
        "constraints": {"non_destructive": True},
        "memory_context": {"services": [{"port": 443}]},
        "memory_version": 2,
        "model_provider": "deterministic-test",
    }
    values.update(overrides)
    return FlowTaskRequest(**values)


def _approval_request(**overrides) -> FlowTaskRequest:
    values = {
        "flow_id": "flow-approval",
        "task_id": "task-approval",
        "input_id": "input-approval",
        "thread_id": "thread-approval",
        "raw_text": "Assess 192.168.56.10",
        "goal": "Assess 192.168.56.10",
        "intent": "basic_security_assessment",
        "authorized_scope": ("192.168.56.10",),
        "constraints": {
            "allow_high_risk": True,
            "max_risk_level": "high",
            "enable_exploit_validation": True,
            "exploit_validation_mode": "mock",
        },
        "memory_context": {},
        "memory_version": 0,
        "model_provider": None,
    }
    values.update(overrides)
    return FlowTaskRequest(**values)


def test_invoke_task_carries_context_and_emits_every_node_boundary() -> None:
    sink = CollectingSink()
    planner_inputs: list[dict] = []

    def planner(request: dict):
        planner_inputs.append(deepcopy(request))
        return build_local_stage1_ptt_plan(request)

    runtime = Stage6Runtime(event_sink=sink, planner=planner)

    result = runtime.invoke_task(_safe_request())

    assert result["flow_id"] == "flow-001"
    assert result["task_id"] == "task-001"
    assert result["input_id"] == "input-001"
    assert result["thread_id"] == "thread-001"
    assert result["intent_result"]["intent_class"] == "penetration_test"
    assert (
        result["intent_result"]["assessment_intent"]
        == "local_artifact_static_triage"
    )
    assert planner_inputs == [
        {
            "goal": "Triage samples/app.bin",
            "intent": "local_artifact_static_triage",
            "scope": ["samples/app.bin"],
            "constraints": {"non_destructive": True},
            "memory_context": {"services": [{"port": 443}]},
            "model_provider": "deterministic-test",
        }
    ]
    assert "known_assets" not in planner_inputs[0]
    assert result["memory_snapshot"]["version"] == 3
    assert result["report_data"]["flow_memory"]["version"] == 3
    assert result["node_trace"] == [
        "intent",
        "planner",
        "reviewer",
        "execute",
        "evidence",
        "memory",
        "report",
    ]

    pairs = [
        (event.event_type, event.payload["node"])
        for event in sink.events
        if event.event_type.startswith("graph.")
    ]
    for node in result["node_trace"]:
        assert ("graph.node_started", node) in pairs
        assert ("graph.node_completed", node) in pairs
    assert all(event.flow_id == "flow-001" for event in sink.events)
    assert all(event.task_id == "task-001" for event in sink.events)
    assert all(event.input_id == "input-001" for event in sink.events)
    assert all(event.correlation_id for event in sink.events)


def test_report_receives_structured_request_context() -> None:
    request = _safe_request(thread_id="thread-report-context")

    result = Stage6Runtime().invoke_task(request)

    assert result["report_data"]["goal"] == request.goal
    assert result["report_data"]["scope"] == list(request.authorized_scope)


def test_approval_interrupt_survives_sqlite_saver_reopen(tmp_path) -> None:
    path = tmp_path / "checkpoint.sqlite"
    request = _approval_request()
    with FlowCheckpointManager(path) as manager:
        first_runtime = Stage6Runtime(checkpointer=manager.saver)
        paused = first_runtime.invoke_task(request)
        inspected = first_runtime.inspect(request.thread_id)

    assert is_stage6_paused(paused)
    assert inspected["approval_request"] == paused["approval_request"]
    action_id = paused["approval_request"]["action_ids"][0]
    truth_version = paused["approval_request"]["truth_version"]

    with FlowCheckpointManager(path) as reopened:
        second_runtime = Stage6Runtime(checkpointer=reopened.saver)
        resumed = second_runtime.resume_task(
            ResumeTaskContext(
                flow_id=request.flow_id,
                task_id=request.task_id,
                thread_id=request.thread_id,
                approval_request_id=paused["approval_request"]["id"],
                truth_version=truth_version,
                run_attempt=0,
            ),
            [
                ApprovalDecision(
                    action_id=action_id,
                    decision="approved",
                    reason="authorized test decision",
                    actor_id="reviewer-001",
                )
            ],
        )

    assert resumed["flow_id"] == request.flow_id
    assert resumed["task_id"] == request.task_id
    assert resumed["stage3_state"]["stage3_runtime_results"][
        "resumed_from_truth_version"
    ] == truth_version


def test_stale_typed_approval_is_rejected_before_resume(tmp_path) -> None:
    from agent_core.stage6_runtime import StaleApprovalDecisionError

    path = tmp_path / "checkpoint.sqlite"
    request = _approval_request(thread_id="thread-stale")
    with FlowCheckpointManager(path) as manager:
        runtime = Stage6Runtime(checkpointer=manager.saver)
        paused = runtime.invoke_task(request)
        action_id = paused["approval_request"]["action_ids"][0]

        with pytest.raises(StaleApprovalDecisionError, match="truth version"):
            runtime.resume_task(
                ResumeTaskContext(
                    flow_id=request.flow_id,
                    task_id=request.task_id,
                    thread_id=request.thread_id,
                    approval_request_id=paused["approval_request"]["id"],
                    truth_version=paused["approval_request"]["truth_version"] + 1,
                    run_attempt=0,
                ),
                [
                    ApprovalDecision(
                        action_id=action_id,
                        decision="approved",
                        reason="stale test decision",
                        actor_id="reviewer-001",
                    )
                ],
            )


def test_controlled_boundaries_receive_unchanged_contracts() -> None:
    reviewer_inputs: list[dict] = []
    runner_inputs: list[dict] = []

    def reviewer(plan: dict):
        reviewer_inputs.append(deepcopy(plan))
        return accept_stage1_ptt_plan(plan)

    def runner(state: dict, **kwargs):
        runner_inputs.append(deepcopy(state))
        return run_stage3_runtime_loop(state, **kwargs)

    runtime = Stage6Runtime(reviewer=reviewer, stage3_runner=runner)
    result = runtime.invoke_task(_safe_request(thread_id="thread-boundary"))

    expected_plan = build_local_stage1_ptt_plan(
        _safe_request(thread_id="thread-boundary").to_stage6_state()["request"]
    )
    expected_stage3 = accept_stage1_ptt_plan(expected_plan)
    assert reviewer_inputs == [expected_plan]
    assert runner_inputs == [expected_stage3]
    assert result["stage3_state"]["validation_valid"] is True


def test_stage6_passes_injected_operator_runtime_to_stage3() -> None:
    captured = []
    sentinel_runtime = object()

    def runner(state: dict, **kwargs):
        captured.append(kwargs.pop("operator_runtime"))
        return run_stage3_runtime_loop(state, **kwargs)

    runtime = Stage6Runtime(
        stage3_runner=runner,
        operator_runtime=sentinel_runtime,
    )

    runtime.invoke_task(_safe_request(thread_id="thread-operator-runtime"))

    assert captured == [sentinel_runtime]


def test_single_host_replan_plan_contains_only_bounded_low_risk_candidates() -> None:
    target = "192.168.240.128"
    request = _safe_request(
        flow_id="flow-replan-plan",
        task_id="task-replan-plan",
        input_id="input-replan-plan",
        thread_id="thread-replan-plan",
        raw_text=f"Assess {target}",
        goal=f"Assess {target}",
        intent="basic_security_assessment",
        authorized_scope=(target,),
        constraints={"non_destructive": True, "max_risk_level": "medium"},
    )

    plan = build_single_host_nmap_replan_stage1_plan(
        request.to_stage6_state()["request"]
    )
    actions = [
        action
        for tactic in plan["ptt_tree"]["tactics"]
        for technique in tactic["techniques"]
        for action in technique["actions"]
    ]

    assert [action["operator_id"] for action in actions] == [
        "op_port_scan",
        "op_service_fingerprint",
        "op_web_header_analysis",
        "op_tls_certificate",
    ]
    assert {action["target"] for action in actions} == {target}
    assert actions[0]["status"] == "ready"
    assert all(
        action["status"] == "pending"
        and action["depends_on"] == ["act-port-scan"]
        for action in actions[1:]
    )
    assert accept_stage1_ptt_plan(plan)["validation_valid"] is True


def test_stage6_rejects_plan_target_outside_authorized_scope_before_review() -> None:
    request = _safe_request(
        flow_id="flow-scope-gate",
        task_id="task-scope-gate",
        input_id="input-scope-gate",
        thread_id="thread-scope-gate",
        raw_text="Assess 192.168.240.128",
        goal="Assess 192.168.240.128",
        intent="basic_security_assessment",
        authorized_scope=("192.168.240.128",),
        constraints={"non_destructive": True, "max_risk_level": "medium"},
    )
    plan = build_single_host_nmap_stage1_plan(request.to_stage6_state()["request"])
    plan["ptt_tree"]["tactics"][0]["techniques"][0]["actions"][0]["target"] = (
        "192.168.240.129"
    )
    calls = {"reviewer": 0, "runner": 0}

    def planner(_: dict) -> dict:
        return deepcopy(plan)

    def reviewer(_: dict) -> dict:
        calls["reviewer"] += 1
        return accept_stage1_ptt_plan(plan)

    def runner(state: dict, **kwargs):
        calls["runner"] += 1
        return run_stage3_runtime_loop(state, **kwargs)

    runtime = Stage6Runtime(planner=planner, reviewer=reviewer, stage3_runner=runner)
    with pytest.raises(ScopeExpansionError, match="192.168.240.129"):
        runtime.invoke_task(request)
    assert calls == {"reviewer": 0, "runner": 0}


def test_node_failure_emits_failed_event_and_reraises() -> None:
    sink = CollectingSink()

    def failing_planner(request: dict):
        raise RuntimeError("planner failed")

    runtime = Stage6Runtime(event_sink=sink, planner=failing_planner)

    with pytest.raises(RuntimeError, match="planner failed"):
        runtime.invoke_task(_safe_request(thread_id="thread-failure"))

    assert any(
        event.event_type == "graph.node_failed"
        and event.payload["node"] == "planner"
        for event in sink.events
    )


def test_deprecated_legacy_invoke_remains_compatible_with_explicit_scope() -> None:
    result = Stage6Runtime().invoke(
        {
            "goal": "Triage samples/app.bin",
            "intent": "local_artifact_static_triage",
            "scope": ["samples/app.bin"],
            "artifact_path": "samples/app.bin",
            "constraints": {},
        },
        thread_id="legacy-explicit-scope",
    )

    assert result["stage6_status"] == "completed"
    assert result["terminal_status"] == "all_actions_terminal"
