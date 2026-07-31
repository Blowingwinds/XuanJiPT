"""Connect Atomic Action metadata to a Stage 4 Adapter and Backend."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from agent_core.operator_library import AtomicActionDefinition
from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.backends.base import ExecutionBackend
from tool_library.execution_models import AtomicActionResult


class BackendAtomicActionRunner:
    def __init__(
        self,
        *,
        adapter_registry: AtomicAdapterRegistry,
        backend: ExecutionBackend,
        default_context: dict[str, Any] | None = None,
    ) -> None:
        self.adapter_registry = adapter_registry
        self.backend = backend
        self.default_context = dict(default_context or {})

    def run(
        self,
        action: AtomicActionDefinition,
        inputs: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> AtomicActionResult:
        try:
            adapter = self.adapter_registry.adapter_for(action.tool_id)
        except KeyError as exc:
            return AtomicActionResult(
                status="unsupported",
                error_code="adapter_not_registered",
                error_message=str(exc),
            )

        execution_context = dict(self.default_context)
        execution_context.update(context or {})
        execution_context["atomic_action_id"] = action.atomic_action_id
        execution_context.setdefault("backend_id", self.backend.backend_id)
        try:
            normalized = adapter.validate(inputs, execution_context)
            spec = adapter.build_invocation(normalized, execution_context)
        except (OSError, TypeError, ValueError) as exc:
            return AtomicActionResult(
                status="rejected",
                error_code="invalid_adapter_input",
                error_message=str(exc),
            )

        health = self.backend.health_check(spec.executable)
        health_trace = {
            "available": health.available,
            "executable": health.executable,
            "resolved_path": health.resolved_path,
            "version": health.version,
            "error_code": health.error_code,
        }
        if not health.available:
            return AtomicActionResult(
                status="unavailable",
                backend_trace={"tool_health": health_trace},
                error_code=health.error_code or "tool_unavailable",
                error_message=health.error_message,
            )

        backend_result = self.backend.execute(spec)
        parsed = adapter.parse(backend_result, normalized)
        return replace(
            parsed,
            backend_trace={
                **parsed.backend_trace,
                "tool_health": health_trace,
            },
        )
