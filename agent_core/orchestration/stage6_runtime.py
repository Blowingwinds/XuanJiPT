"""Unified LangGraph orchestration over the sealed Stage 3-5 boundaries."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from time import perf_counter
from typing import Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from knowledge_base.loaders import load_yaml

from ..agent_scheduler import (
    ActionParameterInstantiationAgent,
    AgentScheduleStep,
    run_agent_schedule,
)
from ..agents import ApprovalAgent, ArbiterAgent, LeasedExecutionAgent, ReplanAgent
from ..agents.replan_agent import supported_tool_ids_from_runtime
from ..agents.evidence_agent import EvidenceAgent
from ..execution.execution_gate import MinimalExecutionGate, apply_execution_gate
from ..flow.events import RuntimeEventSink
from ..flow.input import ScopePolicy
from ..flow.memory import FlowMemoryExporter
from ..flow.observers import (
    OrchestrationEventProjector,
    OrchestrationObserver,
    ProjectionContext,
)
from ..flow.models import (
    ApprovalDecision,
    FlowTaskRequest,
    NewFlowEvent,
    ResumeTaskContext,
    public_serialize,
)
from ..governance.leases import InMemoryLeaseManager, LeaseManager
from ..mvp_runner import build_local_stage1_ptt_plan
from ..dag_patch_applier import apply_dag_patch_proposal
from ..reporting.agent import ReportAgent
from ..scheduler import release_ready_actions
from .stage2_contract import accept_stage1_ptt_plan
from .stage3_runtime_loop import (
    _actions,
    _copy_lease_state,
    _has_processable_approval,
    _initialize_stage3_state,
    _result_summary,
    _terminal_reason,
    run_stage3_runtime_loop,
)


class Stage6GraphState(TypedDict, total=False):
    flow_id: str
    task_id: str
    input_id: str
    thread_id: str
    raw_input: str
    normalized_intent: dict[str, Any]
    authorized_scope: list[str]
    memory_context: dict[str, Any]
    memory_version: int
    request: dict[str, Any]
    intent_result: dict[str, Any]
    stage1_plan: dict[str, Any]
    approval_decisions: list[dict[str, str]]
    max_ticks: int
    stage3_state: dict[str, Any]
    stage6_status: str
    terminal_status: str
    approval_request: dict[str, Any]
    resume_requested: bool
    node_trace: list[str]
    evidence_records: list[dict[str, Any]]
    blackboard_summary: str
    memory_snapshot: dict[str, Any]
    report_data: dict[str, Any]
    report: str
    final_response: str
    native_tool_events: list[dict[str, Any]]


class ScopeExpansionError(ValueError):
    """Raised when a planner emits an Action outside the persisted Flow scope."""


class Stage6Runtime:
    """Checkpointed LangGraph facade for local deterministic execution."""

    def __init__(
        self,
        *,
        checkpointer: Any | None = None,
        default_max_ticks: int = 20,
        event_sink: RuntimeEventSink | None = None,
        memory_exporter: FlowMemoryExporter | None = None,
        planner: Callable[[dict[str, Any]], dict[str, Any]] = build_local_stage1_ptt_plan,
        reviewer: Callable[[dict[str, Any]], dict[str, Any]] = accept_stage1_ptt_plan,
        stage3_runner: Callable[..., dict[str, Any]] = run_stage3_runtime_loop,
        observer: OrchestrationObserver | None = None,
        lease_manager_factory: Callable[[dict[str, Any]], LeaseManager] | None = None,
        operator_runtime: Any | None = None,
    ) -> None:
        self.checkpointer = checkpointer or InMemorySaver()
        self.default_max_ticks = int(default_max_ticks)
        self.event_sink = event_sink
        self.memory_exporter = memory_exporter or FlowMemoryExporter()
        self.planner = planner
        self.reviewer = reviewer
        self.stage3_runner = stage3_runner
        self.observer = observer or OrchestrationEventProjector()
        self.lease_manager_factory = (
            lease_manager_factory or _in_memory_lease_manager_factory
        )
        self.operator_runtime = operator_runtime
        self.graph = build_stage6_graph(
            checkpointer=self.checkpointer,
            default_max_ticks=self.default_max_ticks,
            event_sink=self.event_sink,
            memory_exporter=self.memory_exporter,
            planner=self.planner,
            reviewer=self.reviewer,
            stage3_runner=self.stage3_runner,
            observer=self.observer,
            lease_manager_factory=self.lease_manager_factory,
            operator_runtime=self.operator_runtime,
        )

    def invoke_task(
        self,
        task_request: FlowTaskRequest,
        *,
        max_ticks: int | None = None,
    ) -> dict[str, Any]:
        state = task_request.to_stage6_state()
        state.update(
            {
                "approval_decisions": [],
                "max_ticks": int(max_ticks or self.default_max_ticks),
                "node_trace": [],
            }
        )
        return self.graph.invoke(state, config=_config(task_request.thread_id))

    def invoke(
        self,
        request: dict[str, Any],
        *,
        approvals: list[dict[str, str]] | None = None,
        thread_id: str,
        max_ticks: int | None = None,
    ) -> dict[str, Any]:
        config = _config(thread_id)
        scope = request.get("scope") or []
        if isinstance(scope, str):
            scope = [scope]
        task_id = f"stage6-{thread_id}"
        return self.graph.invoke(
            {
                "flow_id": f"legacy-flow-{thread_id}",
                "task_id": task_id,
                "input_id": f"legacy-input-{thread_id}",
                "thread_id": thread_id,
                "raw_input": str(request.get("goal") or "legacy Stage 6 request"),
                "normalized_intent": {
                    "intent_class": str(
                        request.get("intent_class") or "penetration_test"
                    ),
                    "assessment_intent": str(
                        request.get("intent") or "basic_security_assessment"
                    ),
                    "constraints": deepcopy(request.get("constraints") or {}),
                },
                "authorized_scope": [str(item) for item in scope],
                "memory_context": deepcopy(request.get("memory_context") or {}),
                "memory_version": int(request.get("memory_version", 0) or 0),
                "request": deepcopy(request),
                "approval_decisions": deepcopy(approvals or []),
                "max_ticks": int(max_ticks or self.default_max_ticks),
                "node_trace": [],
            },
            config=config,
        )

    def resume_task(
        self,
        task_context: ResumeTaskContext,
        decisions: list[ApprovalDecision],
    ) -> dict[str, Any]:
        state = self.graph.get_state(_config(task_context.thread_id))
        values = dict(state.values or {})
        approval_request = dict(values.get("approval_request") or {})
        if str(values.get("flow_id") or "") != task_context.flow_id:
            raise StaleApprovalDecisionError("approval Flow does not match checkpoint")
        if str(values.get("task_id") or "") != task_context.task_id:
            raise StaleApprovalDecisionError("approval Task does not match checkpoint")
        if str(approval_request.get("id") or "") != task_context.approval_request_id:
            raise StaleApprovalDecisionError("approval request does not match checkpoint")
        current_truth_version = int(approval_request.get("truth_version", -1))
        if current_truth_version != task_context.truth_version:
            raise StaleApprovalDecisionError(
                "approval truth version does not match checkpoint"
            )
        requested_action_ids = set(approval_request.get("action_ids") or [])
        if any(decision.action_id not in requested_action_ids for decision in decisions):
            raise StaleApprovalDecisionError("approval Action does not match request")
        payload = [
            {
                "decision_id": (
                    f"{task_context.approval_request_id}:"
                    f"{decision.action_id}:{task_context.run_attempt}"
                ),
                "action_id": decision.action_id,
                "decision": decision.decision,
                "reviewer": decision.actor_id,
                "reason": decision.reason,
            }
            for decision in decisions
        ]
        return self.resume(payload, thread_id=task_context.thread_id)

    def resume(
        self,
        approvals: list[dict[str, str]],
        *,
        thread_id: str,
    ) -> dict[str, Any]:
        return self.graph.invoke(
            Command(resume=deepcopy(approvals)),
            config=_config(thread_id),
        )

    def inspect(self, thread_id: str) -> dict[str, Any]:
        state = self.graph.get_state(_config(thread_id))
        values = dict(state.values or {})
        return {
            "thread_id": thread_id,
            "flow_id": values.get("flow_id"),
            "task_id": values.get("task_id"),
            "input_id": values.get("input_id"),
            "stage6_status": values.get("stage6_status"),
            "terminal_status": values.get("terminal_status"),
            "approval_request": deepcopy(values.get("approval_request") or {}),
            "memory_version": int(values.get("memory_version", 0) or 0),
            "next": list(state.next or ()),
        }

    def patch_task(
        self,
        flow_id: str,
        task_id: str,
        proposal: dict[str, Any],
        *,
        thread_id: str,
    ) -> dict[str, Any]:
        """Apply a validated patch to runtime state without reopening planner output."""

        config = _config(thread_id)
        snapshot = self.graph.get_state(config)
        values = dict(snapshot.values or {})
        if str(values.get("flow_id") or "") != str(flow_id):
            raise ValueError("DAG patch Flow does not match checkpoint")
        if str(values.get("task_id") or "") != str(task_id):
            raise ValueError("DAG patch Task does not match checkpoint")
        stage3_state = values.get("stage3_state")
        if not isinstance(stage3_state, dict):
            raise ValueError("DAG patch requires initialized Stage 3 state")
        patched = apply_dag_patch_proposal(stage3_state, deepcopy(proposal))
        events = list(values.get("native_tool_events") or ())
        events.append(
            {
                "event_type": "flow.subtasks_patch_applied",
                "task_id": task_id,
                "patch_count": len(proposal.get("patches") or ()),
            }
        )
        self.graph.update_state(
            config,
            {"stage3_state": patched, "native_tool_events": events},
        )
        return {
            "flow_id": flow_id,
            "task_id": task_id,
            "patch_count": len(proposal.get("patches") or ()),
            "truth_version": int(patched.get("truth_version", 0)),
        }


class StaleApprovalDecisionError(ValueError):
    pass


def build_stage6_graph(
    *,
    checkpointer: Any | None = None,
    default_max_ticks: int = 20,
    event_sink: RuntimeEventSink | None = None,
    memory_exporter: FlowMemoryExporter | None = None,
    planner: Callable[[dict[str, Any]], dict[str, Any]] = build_local_stage1_ptt_plan,
    reviewer: Callable[[dict[str, Any]], dict[str, Any]] = accept_stage1_ptt_plan,
    stage3_runner: Callable[..., dict[str, Any]] = run_stage3_runtime_loop,
    observer: OrchestrationObserver | None = None,
    lease_manager_factory: Callable[[dict[str, Any]], LeaseManager] | None = None,
    operator_runtime: Any | None = None,
):
    """Build and compile the Stage 6 graph with an explicit checkpoint boundary."""

    graph = StateGraph(Stage6GraphState)
    exporter = memory_exporter or FlowMemoryExporter()
    orchestration_observer = observer or OrchestrationEventProjector()
    manager_factory = lease_manager_factory or _in_memory_lease_manager_factory
    graph.add_node("intent", _instrument("intent", _intent_node, event_sink))
    graph.add_node(
        "planner",
        _instrument(
            "planner",
            lambda state: _planner_node(state, planner=planner),
            event_sink,
        ),
    )
    graph.add_node(
        "reviewer",
        _instrument(
            "reviewer",
            lambda state: _reviewer_node(state, reviewer=reviewer),
            event_sink,
        ),
    )
    graph.add_node(
        "execute",
        _instrument(
            "execute",
            lambda state: _execute_node(
                state,
                default_max_ticks=default_max_ticks,
                stage3_runner=stage3_runner,
                observer=orchestration_observer,
                event_sink=event_sink,
                lease_manager_factory=manager_factory,
                operator_runtime=operator_runtime,
            ),
            event_sink,
        ),
    )
    graph.add_node(
        "approval_gate",
        _instrument("approval_gate", _approval_gate_node, event_sink),
    )
    graph.add_node("evidence", _instrument("evidence", _evidence_node, event_sink))
    graph.add_node(
        "memory",
        _instrument(
            "memory",
            lambda state: _memory_node(
                state,
                memory_exporter=exporter,
                event_sink=event_sink,
            ),
            event_sink,
        ),
    )
    graph.add_node("report", _instrument("report", _report_node, event_sink))

    graph.add_edge(START, "intent")
    graph.add_edge("intent", "planner")
    graph.add_edge("planner", "reviewer")
    graph.add_edge("reviewer", "execute")
    graph.add_conditional_edges(
        "execute",
        _after_execute,
        {"approval_gate": "approval_gate", "evidence": "evidence"},
    )
    graph.add_conditional_edges(
        "approval_gate",
        _after_approval_gate,
        {"execute": "execute", "evidence": "evidence"},
    )
    graph.add_edge("evidence", "memory")
    graph.add_edge("memory", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer or InMemorySaver())


def is_stage6_paused(result: dict[str, Any]) -> bool:
    """Return whether a graph invocation is waiting on an approval interrupt."""

    return bool(result.get("__interrupt__")) or (
        result.get("stage6_status") == "waiting_for_approval"
        and "report_data" not in result
    )


def _intent_node(state: Stage6GraphState) -> dict[str, Any]:
    normalized = state.get("normalized_intent") or {}
    if not isinstance(normalized, dict):
        raise ValueError("normalized_intent must be an object")
    intent_class = str(normalized.get("intent_class") or "")
    assessment_intent = str(normalized.get("assessment_intent") or "")
    if not intent_class or not assessment_intent:
        raise ValueError("normalized_intent is incomplete")
    return {
        "intent_result": {
            "intent_class": intent_class,
            "assessment_intent": assessment_intent,
            "authorized_scope": list(state.get("authorized_scope") or []),
            "constraints": deepcopy(normalized.get("constraints") or {}),
        },
        "stage6_status": "intent_ready",
        "node_trace": _trace(state, "intent"),
    }


def _planner_node(
    state: Stage6GraphState,
    *,
    planner: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    plan = planner(deepcopy(dict(state.get("request") or {})))
    _validate_stage1_plan_scope(plan, tuple(state.get("authorized_scope") or ()))
    return {
        "stage1_plan": plan,
        "stage6_status": "plan_ready",
        "node_trace": _trace(state, "planner"),
    }


def _validate_stage1_plan_scope(
    plan: dict[str, Any],
    authorized_scope: tuple[str, ...],
) -> None:
    policy = ScopePolicy()
    for tactic in (plan.get("ptt_tree") or {}).get("tactics", ()):
        for technique in tactic.get("techniques", ()):
            for action in technique.get("actions", ()):
                action_id = str(action.get("action_id") or "unknown-action")
                values: list[tuple[str, str]] = []
                for field in ("target", "host", "url"):
                    value = action.get(field)
                    if isinstance(value, str) and value.strip():
                        values.append((field, value))
                parameters = action.get("parameters")
                if isinstance(parameters, dict):
                    for field in ("target", "host", "url"):
                        value = parameters.get(field)
                        if isinstance(value, str) and value.strip():
                            values.append((f"parameters.{field}", value))
                for field, value in values:
                    if not policy.contains(value, authorized_scope):
                        raise ScopeExpansionError(
                            f"planned Action {action_id} {field} {value!r} "
                            "is outside authorized scope"
                        )


def _reviewer_node(
    state: Stage6GraphState,
    *,
    reviewer: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    stage3_state = reviewer(deepcopy(dict(state.get("stage1_plan") or {})))
    return {
        "stage3_state": stage3_state,
        "stage6_status": (
            "reviewed" if stage3_state.get("validation_valid") else "validation_failed"
        ),
        "node_trace": _trace(state, "reviewer"),
    }


def _execute_node(
    state: Stage6GraphState,
    *,
    default_max_ticks: int,
    stage3_runner: Callable[..., dict[str, Any]],
    observer: OrchestrationObserver,
    event_sink: RuntimeEventSink | None,
    lease_manager_factory: Callable[[dict[str, Any]], LeaseManager] | None = None,
    operator_runtime: Any | None = None,
) -> dict[str, Any]:
    trace = _trace(state, "execute")
    stage3_state = deepcopy(state.get("stage3_state") or {})
    if not stage3_state.get("validation_valid"):
        return {
            "stage6_status": "validation_failed",
            "terminal_status": "validation_failed",
            "approval_request": {},
            "resume_requested": False,
            "node_trace": trace,
        }

    approvals = deepcopy(state.get("approval_decisions") or [])
    execution_identity = {
        "flow_id": str(state.get("flow_id") or ""),
        "task_id": str(state.get("task_id") or ""),
        "authorized_scope": [str(item) for item in state.get("authorized_scope") or []],
    }
    manager_factory = lease_manager_factory or _in_memory_lease_manager_factory
    lease_manager = manager_factory(deepcopy(execution_identity))
    before_controlled = deepcopy(stage3_state)
    # A resumed graph starts with the persisted Stage 3 state. Replace only the
    # pending approval input; all Blackboard truth and historical events remain.
    if stage3_state.get("stage3_runtime_results"):
        stage3_state["pending_approval_decisions"] = approvals
        stage3_state["processed_approval_decision_ids"] = []

    if stage3_state.get("stage3_runtime_results"):
        updated = _resume_stage3_state(
            stage3_state,
            approvals=approvals,
            max_ticks=int(state.get("max_ticks") or default_max_ticks),
            task_id=str(state.get("task_id") or "stage6-runtime-task"),
            execution_identity=execution_identity,
            lease_manager=lease_manager,
            operator_runtime=operator_runtime,
        )
    else:
        updated = stage3_runner(
            stage3_state,
            approval_decisions=approvals,
            max_ticks=int(state.get("max_ticks") or default_max_ticks),
            commit_verified_deltas=True,
            task_id=str(state.get("task_id") or "stage6-runtime-task"),
            execution_identity=execution_identity,
            lease_manager=lease_manager,
            operator_runtime=operator_runtime,
        )
    if event_sink is not None:
        blackboard = updated.get("target_blackboard") or {}
        context = ProjectionContext(
            flow_id=str(state.get("flow_id") or ""),
            task_id=str(state.get("task_id") or ""),
            input_id=str(state.get("input_id") or "") or None,
            truth_version=int(
                blackboard.get("truth_version", updated.get("truth_version", 0)) or 0
            ),
            run_attempt=int(state.get("run_attempt", 0) or 0),
        )
        for event in observer.project(before_controlled, deepcopy(updated), context):
            event_sink.emit(event)
    runtime = dict(updated.get("stage3_runtime_results") or {})
    reason = str(runtime.get("reason") or "")
    result: dict[str, Any] = {
        "stage3_state": updated,
        "terminal_status": reason,
        "stage6_status": (
            "waiting_for_approval"
            if reason == "waiting_for_approval"
            else "executed"
        ),
        "approval_request": {},
        "resume_requested": False,
        "node_trace": trace,
    }
    if reason == "waiting_for_approval":
        result["approval_request"] = {
            "id": (
                f"approval-{state.get('task_id')}-"
                f"{int(updated.get('truth_version', 0) or 0)}"
            ),
            "type": "approval_required",
            "action_ids": _waiting_action_ids(updated),
            "truth_version": int(updated.get("truth_version", 0) or 0),
        }
    return result


def _approval_gate_node(state: Stage6GraphState) -> dict[str, Any]:
    request = dict(
        state.get("approval_request")
        or {
            "type": "approval_required",
            "action_ids": _waiting_action_ids(state.get("stage3_state") or {}),
            "truth_version": int(
                state.get("stage3_state", {}).get("truth_version", 0) or 0
            ),
        }
    )
    resumed = interrupt(request)
    if isinstance(resumed, dict) and "approval_decisions" in resumed:
        approvals = resumed["approval_decisions"]
    else:
        approvals = resumed
    if not isinstance(approvals, list):
        raise ValueError("Stage 6 approval resume value must be a list")
    return {
        "approval_decisions": deepcopy(approvals),
        "stage6_status": "resuming",
        "node_trace": _trace(state, "approval_gate"),
        "resume_requested": True,
    }


def _evidence_node(state: Stage6GraphState) -> dict[str, Any]:
    stage3_state = EvidenceAgent().run(deepcopy(state.get("stage3_state") or {}))
    return {
        "stage3_state": stage3_state,
        "stage6_status": "evidence_recorded",
        "evidence_records": deepcopy(stage3_state.get("evidence_records") or []),
        "blackboard_summary": str(stage3_state.get("blackboard_summary") or ""),
        "node_trace": _trace(state, "evidence"),
    }


def _memory_node(
    state: Stage6GraphState,
    *,
    memory_exporter: FlowMemoryExporter,
    event_sink: RuntimeEventSink | None,
) -> dict[str, Any]:
    exported = memory_exporter.export(
        flow_id=str(state.get("flow_id") or ""),
        task_id=str(state.get("task_id") or ""),
        authorized_scope=tuple(state.get("authorized_scope") or ()),
        task_result=deepcopy(state.get("stage3_state") or {}),
    )
    expected_version = int(state.get("memory_version", 0) or 0) + 1
    snapshot = exported.snapshot
    if snapshot.version != expected_version:
        snapshot = replace(
            snapshot,
            id=f"memory-{snapshot.flow_id}-{expected_version}",
            version=expected_version,
        )
    if event_sink is not None:
        for diagnostic in exported.diagnostics:
            event_sink.emit(diagnostic)
    return {
        "memory_snapshot": public_serialize(snapshot),
        "memory_version": snapshot.version,
        "stage6_status": "memory_recorded",
        "node_trace": _trace(state, "memory"),
    }


def _report_node(state: Stage6GraphState) -> dict[str, Any]:
    stage3_state = deepcopy(state.get("stage3_state") or {})
    # Report assembly needs the persisted structured request for goal/scope;
    # raw input and raw tool streams remain outside the report context.
    stage3_state["request"] = deepcopy(state.get("request") or {})
    stage3_state = ReportAgent().run(stage3_state)
    report_data = deepcopy(stage3_state.get("report_data") or {})
    memory = deepcopy(state.get("memory_snapshot") or {})
    report_data["flow_memory"] = {
        "version": int(memory.get("version", state.get("memory_version", 0)) or 0),
        "asset_count": len(memory.get("assets") or []),
        "service_count": len(memory.get("services") or []),
        "finding_count": len(memory.get("findings") or []),
    }
    stage3_state["report_data"] = report_data
    return {
        "stage3_state": stage3_state,
        "stage6_status": "completed",
        "report_data": report_data,
        "report": str(stage3_state.get("report") or ""),
        "final_response": str(stage3_state.get("final_response") or ""),
        "node_trace": _trace(state, "report"),
    }


def _after_execute(state: Stage6GraphState) -> str:
    if state.get("terminal_status") == "waiting_for_approval":
        return "approval_gate"
    return "evidence"


def _after_approval_gate(state: Stage6GraphState) -> str:
    if state.get("resume_requested"):
        return "execute"
    return "evidence"


def _waiting_action_ids(state: dict[str, Any]) -> list[str]:
    return [
        str(node.get("node_id") or node.get("action_id") or "")
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
        and node.get("status") == "waiting_approval"
    ]


def _trace(state: dict[str, Any], node: str) -> list[str]:
    trace = list(state.get("node_trace") or [])
    if not trace or trace[-1] != node:
        trace.append(node)
    return trace


def _instrument(
    node: str,
    function: Callable[[Stage6GraphState], dict[str, Any]],
    event_sink: RuntimeEventSink | None,
) -> Callable[[Stage6GraphState], dict[str, Any]]:
    if event_sink is None:
        return function

    def wrapped(state: Stage6GraphState) -> dict[str, Any]:
        flow_id = str(state.get("flow_id") or "unknown-flow")
        task_id = str(state.get("task_id") or "") or None
        input_id = str(state.get("input_id") or "") or None
        correlation_id = f"{task_id or flow_id}:{node}"
        started = NewFlowEvent(
            flow_id=flow_id,
            task_id=task_id,
            input_id=input_id,
            event_type="graph.node_started",
            source="stage6_runtime",
            correlation_id=correlation_id,
            payload={"node": node},
        )
        event_sink.emit(started)
        start_time = perf_counter()
        try:
            result = function(state)
        except Exception as exc:
            event_sink.emit(
                NewFlowEvent(
                    flow_id=flow_id,
                    task_id=task_id,
                    input_id=input_id,
                    event_type="graph.node_failed",
                    source="stage6_runtime",
                    severity="error",
                    correlation_id=correlation_id,
                    causation_id=started.event_id,
                    payload={
                        "node": node,
                        "error_type": type(exc).__name__,
                        "duration_ms": round((perf_counter() - start_time) * 1000, 3),
                    },
                )
            )
            raise
        event_sink.emit(
            NewFlowEvent(
                flow_id=flow_id,
                task_id=task_id,
                input_id=input_id,
                event_type="graph.node_completed",
                source="stage6_runtime",
                correlation_id=correlation_id,
                causation_id=started.event_id,
                payload={
                    "node": node,
                    "duration_ms": round((perf_counter() - start_time) * 1000, 3),
                },
            )
        )
        return result

    return wrapped


def _config(thread_id: str) -> dict[str, Any]:
    if not str(thread_id).strip():
        raise ValueError("thread_id is required for Stage 6 checkpointing")
    return {"configurable": {"thread_id": str(thread_id)}}


def _resume_stage3_state(
    initial_state: dict[str, Any],
    *,
    approvals: list[dict[str, str]],
    max_ticks: int,
    task_id: str,
    execution_identity: dict[str, Any],
    lease_manager: LeaseManager,
    operator_runtime: Any | None = None,
) -> dict[str, Any]:
    """Continue Stage 3 without reinitializing the persisted TargetBlackboard."""

    state = deepcopy(initial_state)
    state["execution_identity"] = deepcopy(execution_identity)
    state["pending_approval_decisions"] = deepcopy(approvals)
    state["processed_approval_decision_ids"] = []
    manager = lease_manager
    approval_policy = load_yaml("knowledge_base/policies/approval_policy.yaml")
    _initialize_stage3_state(state, approvals)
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

        # The approval queue was created against the persisted truth version.
        # Consume it before parameter binding can add new missing-input deltas.
        if tick_index == 1:
            state = approval_agent.run(state)
        state = run_agent_schedule(
            state,
            [
                AgentScheduleStep(
                    name="ActionParameterInstantiation",
                    agent=ActionParameterInstantiationAgent(),
                )
            ],
        )
        if tick_index != 1:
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
                "arbitration_result": deepcopy(state.get("arbitration_result") or {}),
                "execution_result": deepcopy(
                    state.get("stage3_execution_result") or {}
                ),
                "execution_gate": gate_result,
            }
        )
        actions = _actions(state)
        if actions and all(
            action.get("status") in {"success", "failed", "skipped", "pruned"}
            for action in actions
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
    state["stage3_runtime_results"]["resumed_from_truth_version"] = int(
        initial_state.get("truth_version", 0) or 0
    )
    return state


def _current_truth_version(state: dict[str, Any]) -> int:
    blackboard = state.get("target_blackboard") or {}
    return int(blackboard.get("truth_version", state.get("truth_version", 0)) or 0)


def _in_memory_lease_manager_factory(
    execution_identity: dict[str, Any],
) -> LeaseManager:
    return InMemoryLeaseManager()
