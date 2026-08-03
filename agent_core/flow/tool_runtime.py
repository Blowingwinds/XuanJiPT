"""Native PentAGI Flow tools that call FlowService without an execution backend."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from threading import Event
from time import monotonic
from typing import Any, Mapping

from .events import TERMINAL_FLOW_STATUSES
from .models import FlowToolOperation, FlowToolResult, public_serialize


class FlowToolRuntime:
    def __init__(
        self,
        *,
        service: Any,
        current_flow_id: str,
        event_bus: Any | None = None,
        max_wait_seconds: float = 30,
    ) -> None:
        if not str(current_flow_id).strip():
            raise ValueError("current_flow_id is required")
        if float(max_wait_seconds) <= 0:
            raise ValueError("max_wait_seconds must be positive")
        self.service = service
        self.current_flow_id = str(current_flow_id)
        sink = getattr(service, "event_sink", None)
        self.event_bus = event_bus or getattr(sink, "bus", None)
        self.max_wait_seconds = float(max_wait_seconds)

    def invoke(self, tool_name: str, inputs: Mapping[str, Any] | None = None) -> FlowToolResult:
        try:
            operation = FlowToolOperation(str(tool_name))
        except ValueError as exc:
            raise KeyError(f"unknown native Flow tool: {tool_name}") from exc
        values = dict(inputs or {})
        if {"role", "approved", "authority", "capabilities"}.intersection(values):
            raise ValueError("caller-supplied authority fields are prohibited")
        self._require_owned_flow(values.pop("flow_id", self.current_flow_id))
        handlers = {
            FlowToolOperation.GET_STATUS: self._get_status,
            FlowToolOperation.STOP: self._stop,
            FlowToolOperation.SUBMIT_INPUT: self._submit_input,
            FlowToolOperation.PATCH_SUBTASKS: self._patch_subtasks,
            FlowToolOperation.WAIT_COMPLETION: self._wait_completion,
        }
        return handlers[operation](values)

    def _get_status(self, inputs: dict[str, Any]) -> FlowToolResult:
        _only(inputs, {"detail"}, "status")
        detail = str(inputs.get("detail") or "summary")
        if detail not in {"summary", "tasks", "full"}:
            raise ValueError("detail must be summary, tasks, or full")
        full = self.service.status(self.current_flow_id)
        flow = _flow_summary(full["flow"])
        if detail == "summary":
            payload = {"flow": flow}
        elif detail == "tasks":
            payload = {"flow": flow, "tasks": full.get("tasks", [])}
        else:
            payload = full
        return FlowToolResult(FlowToolOperation.GET_STATUS, "success", payload)

    def _stop(self, inputs: dict[str, Any]) -> FlowToolResult:
        _only(inputs, {"confirmed", "reason"}, "stop")
        confirmed = inputs.get("confirmed", False)
        if not isinstance(confirmed, bool):
            raise ValueError("confirmed must be a boolean")
        if not confirmed:
            return FlowToolResult(
                FlowToolOperation.STOP,
                "confirmation_required",
                {"flow_id": self.current_flow_id},
            )
        reason = str(inputs.get("reason") or "").strip()
        if not reason:
            raise ValueError("reason is required")
        stopped = self.service.stop(self.current_flow_id, reason=reason)
        return FlowToolResult(FlowToolOperation.STOP, "success", _mapping(stopped))

    def _submit_input(self, inputs: dict[str, Any]) -> FlowToolResult:
        _only(inputs, {"text", "idempotency_key"}, "submit input")
        text = str(inputs.get("text") or "").strip()
        key = str(inputs.get("idempotency_key") or "").strip()
        if not text or not key:
            raise ValueError("text and idempotency_key are required")
        submission = self.service.submit_input(
            self.current_flow_id,
            text,
            idempotency_key=key,
        )
        return FlowToolResult(
            FlowToolOperation.SUBMIT_INPUT,
            "accepted",
            _mapping(submission),
        )

    def _patch_subtasks(self, inputs: dict[str, Any]) -> FlowToolResult:
        _only(inputs, {"task_id", "proposal"}, "DAG patch")
        task_id = str(inputs.get("task_id") or "").strip()
        proposal = inputs.get("proposal")
        if not task_id:
            raise ValueError("task_id is required")
        if not isinstance(proposal, dict) or proposal.get("type") != "dag_patch_proposal":
            raise ValueError("proposal must be a dag_patch_proposal")
        if not isinstance(proposal.get("patches"), list):
            raise ValueError("dag_patch_proposal patches must be a list")
        result = self.service.patch_subtasks(self.current_flow_id, task_id, proposal)
        return FlowToolResult(
            FlowToolOperation.PATCH_SUBTASKS,
            "accepted",
            _mapping(result),
        )

    def _wait_completion(self, inputs: dict[str, Any]) -> FlowToolResult:
        _only(inputs, {"timeout_seconds"}, "wait")
        timeout = inputs.get("timeout_seconds", self.max_wait_seconds)
        if isinstance(timeout, bool):
            raise ValueError("timeout_seconds must be numeric")
        timeout = float(timeout)
        if not 0 < timeout <= self.max_wait_seconds:
            raise ValueError("timeout_seconds must be positive and bounded")
        status = self.service.status(self.current_flow_id)
        if _status_value(status) in TERMINAL_FLOW_STATUSES:
            return FlowToolResult(FlowToolOperation.WAIT_COMPLETION, "completed", status)
        deadline = monotonic() + timeout
        if self.event_bus is not None:
            after_sequence = int(status.get("flow", {}).get("last_event_sequence", 0))
            subscription = self.event_bus.subscribe(
                self.current_flow_id,
                after_sequence=after_sequence,
            )
            try:
                while True:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        break
                    try:
                        subscription.get(timeout=remaining)
                    except TimeoutError:
                        break
                    status = self.service.status(self.current_flow_id)
                    if _status_value(status) in TERMINAL_FLOW_STATUSES:
                        return FlowToolResult(FlowToolOperation.WAIT_COMPLETION, "completed", status)
            finally:
                subscription.close()
        else:
            wake = Event()
            while monotonic() < deadline:
                wake.wait(min(0.1, max(0.0, deadline - monotonic())))
                status = self.service.status(self.current_flow_id)
                if _status_value(status) in TERMINAL_FLOW_STATUSES:
                    return FlowToolResult(FlowToolOperation.WAIT_COMPLETION, "completed", status)
        return FlowToolResult(
            FlowToolOperation.WAIT_COMPLETION,
            "timeout",
            {"flow": _flow_summary(status["flow"]), "timeout_seconds": timeout},
        )

    def _require_owned_flow(self, requested_flow_id: Any) -> None:
        if str(requested_flow_id) != self.current_flow_id:
            raise PermissionError("native Flow tools are restricted to the current Flow")


def _only(inputs: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = set(inputs) - allowed
    if unknown:
        raise ValueError(f"unknown {label} input: {sorted(unknown)[0]}")


def _flow_summary(flow: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: flow.get(key)
        for key in ("id", "status", "title", "active_task_id", "last_event_sequence")
    }


def _status_value(status: Mapping[str, Any]) -> str:
    return str(status.get("flow", {}).get("status") or "")


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return public_serialize(value)
    if is_dataclass(value):
        return public_serialize(asdict(value))
    raise TypeError("native Flow operation returned a non-structured value")
