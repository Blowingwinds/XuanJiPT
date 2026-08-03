"""Exact PentAGI non-adapter mappings to native Flow and orchestration events."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from agent_core.agent_scheduler import (
    SPECIALIST_ROLES,
    build_specialist_delegation_event,
)
from agent_core.reporting.agent import build_verified_native_result_payload
from tool_library.pentagi_catalog import PentagiToolCatalog


_OPERATIONS = {
    "done": "flow.complete",
    "ask": "flow.interrupt",
    "maintenance": "task.delegate.maintenance",
    "coder": "task.delegate.coder",
    "pentester": "task.delegate.pentester",
    "advice": "task.delegate.advice",
    "memorist": "task.delegate.memorist",
    "search": "task.delegate.search",
    "maintenance_result": "task.result.maintenance",
    "code_result": "task.result.code",
    "hack_result": "task.result.hack",
    "memorist_result": "task.result.memorist",
    "search_result": "task.result.search",
    "enricher_result": "task.result.enricher",
    "report_result": "report.result",
    "subtask_list": "task.barrier.status",
    "subtask_patch": "flow.patch_subtasks",
    "terminal": "policy.reject_raw_terminal",
    "get_flow_status": "flow.get_status",
    "stop_flow": "flow.stop",
    "submit_flow_input": "flow.submit_input",
    "patch_flow_subtasks": "flow.patch_subtasks",
    "wait_flow_completion": "flow.wait_completion",
}
_FLOW_RUNTIME_TOOLS = {
    "get_flow_status",
    "stop_flow",
    "submit_flow_input",
    "patch_flow_subtasks",
    "wait_flow_completion",
}
_RESULT_TOOLS = {
    "maintenance_result",
    "code_result",
    "hack_result",
    "memorist_result",
    "search_result",
    "enricher_result",
    "report_result",
}


@dataclass(frozen=True, slots=True)
class NativeToolBinding:
    tool_name: str
    operation: str
    disposition: str


@dataclass(frozen=True, slots=True)
class NativeToolEvent:
    event_type: str
    flow_id: str
    task_id: str
    operation: str
    payload: dict[str, Any] = field(default_factory=dict)
    action_id: str = ""


@dataclass(frozen=True, slots=True)
class NativeDispatchResult:
    status: str
    operation: str
    payload: dict[str, Any] = field(default_factory=dict)
    event: NativeToolEvent | None = None
    error_code: str = ""
    error_message: str = ""


class PentagiNativeToolMap:
    def __init__(
        self,
        *,
        catalog: PentagiToolCatalog,
        flow_runtime: Any | None = None,
        action_resolver: Callable[[str, str], Mapping[str, Any]] | None = None,
        evidence_verifier: Callable[[str, str, str, str], bool] | None = None,
    ) -> None:
        self.catalog = catalog
        self.flow_runtime = flow_runtime
        self.action_resolver = action_resolver
        self.evidence_verifier = evidence_verifier
        catalog_names = {
            record.tool_id
            for record in catalog
            if record.disposition != "controlled_adapter"
        }
        missing = catalog_names - set(_OPERATIONS)
        extra = set(_OPERATIONS) - catalog_names
        if missing or extra:
            raise ValueError(
                f"native mapping/catalog mismatch: missing={sorted(missing)}, extra={sorted(extra)}"
            )
        self._bindings = {
            name: NativeToolBinding(
                tool_name=name,
                operation=operation,
                disposition=catalog.require(name).disposition,
            )
            for name, operation in _OPERATIONS.items()
        }

    def binding_for(self, tool_name: str) -> NativeToolBinding:
        try:
            record = self.catalog.require(str(tool_name))
        except KeyError as exc:
            raise KeyError(f"tool has no catalog disposition: {tool_name}") from exc
        if record.disposition == "controlled_adapter":
            raise ValueError(f"tool is a controlled adapter, not a native operation: {tool_name}")
        try:
            return self._bindings[str(tool_name)]
        except KeyError as exc:
            raise KeyError(f"tool has no native mapping: {tool_name}") from exc

    def tool_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._bindings))

    def invoke(
        self,
        tool_name: str,
        inputs: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> NativeDispatchResult:
        binding = self.binding_for(tool_name)
        values = dict(inputs)
        flow_id = str(context.get("flow_id") or "").strip()
        task_id = str(context.get("task_id") or "").strip()
        if not flow_id or not task_id:
            raise ValueError("flow_id and task_id are required for native tools")
        if binding.disposition == "policy_prohibited":
            return NativeDispatchResult(
                status="rejected",
                operation=binding.operation,
                error_code="terminal_raw_shell_prohibited",
                error_message="raw terminal commands are prohibited",
            )
        if tool_name in _FLOW_RUNTIME_TOOLS:
            return self._invoke_flow_runtime(tool_name, binding, values)
        if tool_name == "subtask_patch":
            _only(values, {"task_id", "proposal"})
            return self._invoke_flow_runtime(
                "patch_flow_subtasks",
                binding,
                values,
            )
        if tool_name in _RESULT_TOOLS:
            return self._invoke_result(tool_name, binding, values, flow_id, task_id)
        if tool_name in SPECIALIST_ROLES:
            _only(values, {"instruction", "depends_on"})
            built = build_specialist_delegation_event(
                tool_name,
                instruction=str(values.get("instruction") or ""),
                depends_on=values.get("depends_on") or (),
            )
            return _event_result(binding, flow_id, task_id, built)
        if tool_name == "ask":
            _only(values, {"question", "expected_answer_schema"})
            question = str(values.get("question") or "").strip()
            if not question:
                raise ValueError("question is required")
            return _event_result(
                binding,
                flow_id,
                task_id,
                {
                    "event_type": "flow.interrupt.requested",
                    "payload": {
                        "question": question,
                        "expected_answer_schema": dict(values.get("expected_answer_schema") or {}),
                    },
                },
            )
        if tool_name == "done":
            _only(values, {"summary"})
            return _event_result(
                binding,
                flow_id,
                task_id,
                {"event_type": "flow.completion.requested", "payload": {"summary": str(values.get("summary") or "")}},
            )
        if tool_name == "subtask_list":
            _only(values, {"subtasks"})
            subtasks = values.get("subtasks") or []
            if not isinstance(subtasks, list):
                raise ValueError("subtasks must be a list")
            return _event_result(
                binding,
                flow_id,
                task_id,
                {"event_type": "task.barrier.observed", "payload": {"subtasks": subtasks}},
            )
        raise KeyError(f"native mapping has no dispatcher: {tool_name}")

    def _invoke_flow_runtime(
        self,
        tool_name: str,
        binding: NativeToolBinding,
        values: dict[str, Any],
    ) -> NativeDispatchResult:
        if self.flow_runtime is None:
            raise RuntimeError("FlowToolRuntime is required for this native operation")
        result = self.flow_runtime.invoke(tool_name, values)
        return NativeDispatchResult(
            status=str(result.status),
            operation=binding.operation,
            payload=dict(result.payload),
            error_code=str(getattr(result, "error_code", "")),
            error_message=str(getattr(result, "error_message", "")),
        )

    def _invoke_result(
        self,
        tool_name: str,
        binding: NativeToolBinding,
        values: dict[str, Any],
        flow_id: str,
        task_id: str,
    ) -> NativeDispatchResult:
        if {"action_status", "evidence_verified", "approval", "authority"}.intersection(values):
            raise ValueError("caller-supplied result authority fields are prohibited")
        _only(values, {"action_id", "status", "summary", "evidence_refs"})
        action_id = str(values.get("action_id") or "").strip()
        if not action_id or self.action_resolver is None:
            raise ValueError("action_id and action resolver are required")
        action = dict(self.action_resolver(flow_id, action_id))
        if str(action.get("flow_id") or "") != flow_id:
            raise PermissionError("Action does not belong to current Flow")
        if str(action.get("task_id") or "") != task_id:
            raise PermissionError("Action does not belong to current Task")
        refs = values.get("evidence_refs")
        if not isinstance(refs, list) or not refs or any(not str(ref).strip() for ref in refs):
            raise ValueError("result requires evidence_refs")
        if self.evidence_verifier is None or any(
            not self.evidence_verifier(str(ref), flow_id, task_id, action_id)
            for ref in refs
        ):
            raise ValueError("result requires verified evidence references")
        payload = build_verified_native_result_payload(
            action,
            requested_status=str(values.get("status") or "success"),
            summary=str(values.get("summary") or ""),
            evidence_refs=[str(ref) for ref in refs],
        )
        event = NativeToolEvent(
            event_type="task.result.verified",
            flow_id=flow_id,
            task_id=task_id,
            operation=binding.operation,
            action_id=action_id,
            payload={"tool_name": tool_name, **payload},
        )
        return NativeDispatchResult("accepted", binding.operation, payload, event)


def _only(values: Mapping[str, Any], allowed: set[str]) -> None:
    unknown = set(values) - allowed
    if unknown:
        raise ValueError(f"unknown native tool input: {sorted(unknown)[0]}")


def _event_result(
    binding: NativeToolBinding,
    flow_id: str,
    task_id: str,
    built: Mapping[str, Any],
) -> NativeDispatchResult:
    payload = dict(built.get("payload") or {})
    event = NativeToolEvent(
        event_type=str(built["event_type"]),
        flow_id=flow_id,
        task_id=task_id,
        operation=binding.operation,
        payload=payload,
    )
    return NativeDispatchResult("accepted", binding.operation, payload, event)
