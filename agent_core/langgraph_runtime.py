"""Stage-one state pipeline around current planning functions.

This module intentionally does not depend on the external ``langgraph`` package.
It exposes small state transformation functions so the project can stabilize
the planning boundary before adding real graph execution.
"""

from __future__ import annotations

from typing import Any, TypedDict

from dag_builder.planner import plan_from_route
from dag_builder.route_selector import select_route
from knowledge_base.loaders import load_yaml
from reviewers.dag_validator import validate_ptt_dag

from .chat import InferredIntent, build_request_from_message, infer_user_intent
from .intent_analysis import build_intent_analysis_prompt


class XuanJiGraphState(TypedDict, total=False):
    user_message: str
    request: dict[str, Any] | None
    intent: dict[str, Any] | None
    intent_analysis: dict[str, Any]
    intent_analysis_prompt: dict[str, Any]
    ptt_dag: dict[str, Any] | None
    selected_route_id: str | None
    validation_valid: bool
    validation_errors: list[str]
    ready_actions: list[dict[str, Any]]
    blocked_actions: list[dict[str, Any]]
    suspended_actions: list[dict[str, Any]]
    skipped_actions: list[dict[str, Any]]
    pruned_actions: list[dict[str, Any]]
    leases: dict[str, dict[str, Any]]
    lease_events: list[dict[str, Any]]
    approval_queue: list[dict[str, Any]]
    approval_events: list[dict[str, Any]]
    blackboard_snapshot: dict[str, Any]
    blackboard_deltas: list[dict[str, Any]]
    blackboard_summary: str | None
    truth_version: int
    pruning_events: list[dict[str, Any]]
    dag_patch_proposals: list[dict[str, Any]]
    replan_required: bool
    execution_results: dict[str, Any]
    report: str | None
    final_response: str | None


def create_initial_state(user_message: str) -> XuanJiGraphState:
    return {
        "user_message": user_message,
        "request": None,
        "intent": None,
        "ptt_dag": None,
        "selected_route_id": None,
        "validation_valid": False,
        "validation_errors": [],
        "ready_actions": [],
        "blocked_actions": [],
        "suspended_actions": [],
        "skipped_actions": [],
        "pruned_actions": [],
        "leases": {},
        "lease_events": [],
        "approval_queue": [],
        "approval_events": [],
        "blackboard_snapshot": {},
        "blackboard_deltas": [],
        "blackboard_summary": None,
        "truth_version": 0,
        "pruning_events": [],
        "dag_patch_proposals": [],
        "replan_required": False,
        "execution_results": {},
        "report": None,
        "final_response": None,
    }


def build_intent_state(state: XuanJiGraphState | dict[str, Any]) -> XuanJiGraphState:
    next_state = _state_with_defaults(state)
    message = str(next_state.get("user_message", ""))
    intent_analysis = next_state.get("intent_analysis")
    if intent_analysis is None:
        next_state["intent_analysis_prompt"] = build_intent_analysis_prompt(message)
        next_state["request"] = None
        next_state["validation_valid"] = False
        next_state["validation_errors"] = ["intent analysis result is required"]
        return next_state

    intent = infer_user_intent(message, intent_analysis=intent_analysis)
    next_state["intent"] = {
        "intent_class": intent.intent_class,
        "assessment_intent": intent.assessment_intent,
        "reason": intent.reason,
        "requires_target": intent.requires_target,
        "extracted_targets": list(intent.extracted_targets),
    }
    if intent.intent_class != "penetration_test":
        next_state["request"] = None
        next_state["validation_valid"] = False
        next_state["validation_errors"] = ["not a penetration testing request"]
        return next_state
    if intent.requires_target:
        next_state["request"] = None
        next_state["validation_valid"] = False
        next_state["validation_errors"] = ["assessment target is required"]
        return next_state

    next_state["request"] = build_request_from_message(message, intent=intent)
    next_state["validation_errors"] = []
    return next_state


def build_planning_state(state: XuanJiGraphState | dict[str, Any]) -> XuanJiGraphState:
    next_state = _state_with_defaults(state)
    request = next_state.get("request")
    if request is None:
        return next_state

    context = _load_planning_context()
    route_selection = select_route(request, context["routes"])
    if route_selection.route is None:
        next_state["selected_route_id"] = None
        next_state["ptt_dag"] = None
        next_state["validation_valid"] = False
        next_state["validation_errors"] = ["no route selected"]
        return next_state

    route = route_selection.route
    safety_policy = _safety_policy_for_request(context["safety_policy"], request)
    dag = plan_from_route(
        request,
        route,
        context["mapping"],
        context["operators"],
        safety_policy=safety_policy,
        approval_policy=context["approval_policy"],
    )
    next_state["selected_route_id"] = route["route_id"]
    next_state["ptt_dag"] = dag
    next_state["_planning_context"] = {**context, "safety_policy": safety_policy}
    return next_state


def validate_planning_state(state: XuanJiGraphState | dict[str, Any]) -> XuanJiGraphState:
    next_state = _state_with_defaults(state)
    dag = next_state.get("ptt_dag")
    request = next_state.get("request") or {}
    if dag is None:
        return next_state

    context = next_state.get("_planning_context") or _load_planning_context()
    safety_policy = context.get("safety_policy") or _safety_policy_for_request(
        context["safety_policy"],
        request,
    )
    validation = validate_ptt_dag(
        dag,
        context["routes"],
        context["mapping"],
        context["operators"],
        context["tools"],
        validation_policy=context["validation_policy"],
        safety_policy=safety_policy,
        approval_policy=context["approval_policy"],
        allowed_route_ids=request.get("constraints", {}).get("allowed_route_ids"),
        allow_disabled_routes=bool(request.get("allow_disabled_routes")),
    )
    next_state["validation_valid"] = validation.valid
    next_state["validation_errors"] = validation.errors
    next_state.pop("_planning_context", None)
    return next_state


def run_stage1_planning_graph(
    user_message: str,
    *,
    intent_analysis: dict[str, Any] | None = None,
) -> XuanJiGraphState:
    state = create_initial_state(user_message)
    if intent_analysis is not None:
        state["intent_analysis"] = intent_analysis
    state = build_intent_state(state)
    state = build_planning_state(state)
    return validate_planning_state(state)


def _load_planning_context() -> dict[str, Any]:
    return {
        "routes": load_yaml("knowledge_base/routes/route_templates.yaml")["routes"],
        "mapping": load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml"),
        "operators": load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"],
        "tools": load_yaml("knowledge_base/tool_capabilities/tool_registry.yaml")["tools"],
        "safety_policy": load_yaml("knowledge_base/policies/safety_policy.yaml"),
        "approval_policy": load_yaml("knowledge_base/policies/approval_policy.yaml"),
        "validation_policy": load_yaml("knowledge_base/policies/validation_policy.yaml"),
    }


def _state_with_defaults(state: XuanJiGraphState | dict[str, Any]) -> XuanJiGraphState:
    merged = create_initial_state(str(state.get("user_message", "")))
    merged.update(state)
    return merged


def _safety_policy_for_request(
    base_policy: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    policy = _copy(base_policy)
    scope = policy.setdefault("scope", {})
    allowed_targets = list(scope.get("allowed_targets", []))
    for target in request.get("scope", []):
        for value in {str(target), _host_from_target(str(target))}:
            if value and value not in allowed_targets:
                allowed_targets.append(value)
    scope["allowed_targets"] = allowed_targets
    return policy


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    return value


def _host_from_target(target: str) -> str:
    if "://" in target:
        return target.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
    return target.split(":", 1)[0]
