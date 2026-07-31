"""Read-only projection of controlled orchestration snapshots into events."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from threading import RLock
from typing import Any, Mapping, Protocol

from .flow_events import sanitize_payload
from .flow_models import NewFlowEvent


ACTION_EVENT_TYPES = {
    "ready": "action.ready",
    "leased": "action.leased",
    "running": "action.started",
    "success": "action.completed",
    "failed": "action.failed",
    "waiting_approval": "action.waiting_approval",
}


@dataclass(frozen=True, slots=True)
class ProjectionContext:
    flow_id: str
    task_id: str
    input_id: str | None
    truth_version: int
    run_attempt: int


class OrchestrationObserver(Protocol):
    def project(
        self,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        context: ProjectionContext,
    ) -> tuple[NewFlowEvent, ...]:
        ...


class NoOpOrchestrationObserver:
    def project(
        self,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        context: ProjectionContext,
    ) -> tuple[NewFlowEvent, ...]:
        return ()


class OrchestrationEventProjector:
    def __init__(self, *, max_summary_chars: int = 300) -> None:
        if max_summary_chars <= 0:
            raise ValueError("max_summary_chars must be positive")
        self.max_summary_chars = int(max_summary_chars)
        self._seen: set[tuple[Any, ...]] = set()
        self._lock = RLock()

    def project(
        self,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        context: ProjectionContext,
    ) -> tuple[NewFlowEvent, ...]:
        before_copy = deepcopy(dict(before))
        after_copy = deepcopy(dict(after))
        candidates: list[tuple[tuple[Any, ...], NewFlowEvent]] = []
        before_actions = _actions(before_copy)
        after_actions = _actions(after_copy)
        for action_id, action in after_actions.items():
            previous_status = str(before_actions.get(action_id, {}).get("status") or "")
            status = str(action.get("status") or "")
            event_type = ACTION_EVENT_TYPES.get(status)
            if not event_type or status == previous_status:
                continue
            payload = _base_payload(action, previous_status, status, context)
            lease_id = action.get("lease_id")
            arbitration = after_copy.get("arbitration_result") or {}
            if not lease_id and arbitration.get("action_id") == action_id:
                lease_id = arbitration.get("lease_id")
            if lease_id:
                payload["lease_id"] = str(lease_id)
            candidates.append(
                (
                    _key(context, action_id, event_type, status),
                    _event(context, action_id, event_type, payload),
                )
            )

        before_queue = {
            (str(item.get("action_id") or ""), str(item.get("status") or ""))
            for item in before_copy.get("approval_queue") or []
            if isinstance(item, Mapping)
        }
        for item in after_copy.get("approval_queue") or []:
            if not isinstance(item, Mapping) or item.get("status") != "pending":
                continue
            action_id = str(item.get("action_id") or "")
            marker = (action_id, "pending")
            if not action_id or marker in before_queue:
                continue
            payload = {
                "status": "pending",
                "truth_version": int(
                    item.get("truth_version_requested", context.truth_version)
                ),
                "run_attempt": context.run_attempt,
                "approval_lock_lease_id": str(
                    item.get("approval_lock_lease_id") or ""
                ),
            }
            candidates.append(
                (
                    _key(context, action_id, "approval.required", "pending"),
                    _event(context, action_id, "approval.required", payload),
                )
            )

        before_decisions = {
            str(item.get("decision_id") or "")
            for item in before_copy.get("approval_events") or []
            if isinstance(item, Mapping)
        }
        for item in after_copy.get("approval_events") or []:
            if not isinstance(item, Mapping):
                continue
            decision_id = str(item.get("decision_id") or "")
            action_id = str(item.get("action_id") or "")
            if not decision_id or decision_id in before_decisions or not action_id:
                continue
            payload = {
                "decision_id": decision_id,
                "decision": str(item.get("decision") or ""),
                "next_status": str(item.get("next_status") or ""),
                "truth_version": int(item.get("truth_version", context.truth_version)),
                "run_attempt": context.run_attempt,
            }
            candidates.append(
                (
                    _key(
                        context,
                        action_id,
                        "approval.resolved",
                        payload["decision"],
                        decision_id,
                    ),
                    _event(context, action_id, "approval.resolved", payload),
                )
            )

        before_leases = {
            str(item.get("event_id") or "")
            for item in before_copy.get("lease_events") or []
            if isinstance(item, Mapping)
        }
        for item in after_copy.get("lease_events") or []:
            if not isinstance(item, Mapping) or item.get("event_type") != "lease_expired":
                continue
            lease_event_id = str(item.get("event_id") or "")
            action_id = str(item.get("action_id") or "")
            if not action_id or lease_event_id in before_leases:
                continue
            payload = {
                "status": "ready",
                "reason": "lease_expired",
                "lease_id": str(item.get("lease_id") or ""),
                "truth_version": context.truth_version,
                "run_attempt": context.run_attempt,
            }
            candidates.append(
                (
                    _key(
                        context,
                        action_id,
                        "action.ready",
                        "lease_expired",
                        lease_event_id,
                    ),
                    _event(context, action_id, "action.ready", payload),
                )
            )

        tool_candidate = _tool_event(after_copy, context, self.max_summary_chars)
        if tool_candidate is not None:
            candidates.append(tool_candidate)

        with self._lock:
            projected = []
            for key, event in candidates:
                if key in self._seen:
                    continue
                self._seen.add(key)
                projected.append(event)
            return tuple(projected)


def _actions(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(node.get("node_id") or node.get("action_id") or ""): deepcopy(dict(node))
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if isinstance(node, Mapping)
        and node.get("level") == "Action"
        and (node.get("node_id") or node.get("action_id"))
    }


def _base_payload(
    action: Mapping[str, Any],
    previous_status: str,
    status: str,
    context: ProjectionContext,
) -> dict[str, Any]:
    return {
        "status": status,
        "previous_status": previous_status,
        "operator_id": str(action.get("operator_id") or ""),
        "target": str(action.get("target") or ""),
        "reason": str(action.get("status_reason") or ""),
        "truth_version": context.truth_version,
        "run_attempt": context.run_attempt,
    }


def _tool_event(
    state: Mapping[str, Any],
    context: ProjectionContext,
    max_summary_chars: int,
) -> tuple[tuple[Any, ...], NewFlowEvent] | None:
    execution = state.get("stage3_execution_result") or {}
    if not isinstance(execution, Mapping):
        return None
    tool = execution.get("tool_result") or {}
    if not isinstance(tool, Mapping) or not tool:
        return None
    action_id = str(execution.get("action_id") or tool.get("action_id") or "")
    status = str(tool.get("status") or "")
    if not action_id or not status:
        return None
    event_type = "tool.completed" if status == "success" else "tool.failed"
    payload: dict[str, Any] = {"status": status}
    for key in ("adapter_name", "tool_id", "operator_id", "evidence_hash"):
        if tool.get(key) not in (None, ""):
            payload[key] = str(tool[key])
    if tool.get("summary") not in (None, ""):
        payload["summary"] = sanitize_payload(
            str(tool["summary"]),
            max_text_chars=max_summary_chars,
        )
    payload["truth_version"] = context.truth_version
    payload["run_attempt"] = context.run_attempt
    return (
        _key(context, action_id, event_type, status),
        _event(context, action_id, event_type, payload),
    )


def _event(
    context: ProjectionContext,
    action_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> NewFlowEvent:
    return NewFlowEvent(
        flow_id=context.flow_id,
        task_id=context.task_id,
        input_id=context.input_id,
        action_id=action_id,
        event_type=event_type,
        source="orchestration_observer",
        correlation_id=f"{context.task_id}:{action_id}",
        payload=payload,
    )


def _key(
    context: ProjectionContext,
    action_id: str,
    event_type: str,
    status: str,
    discriminator: str = "",
) -> tuple[Any, ...]:
    return (
        context.task_id,
        action_id,
        event_type,
        status,
        context.truth_version,
        context.run_attempt,
        discriminator,
    )
