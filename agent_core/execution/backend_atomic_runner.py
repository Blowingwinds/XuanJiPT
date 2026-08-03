"""Connect Atomic Action metadata to a Stage 4 Adapter and Backend."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from .operator_library import AtomicActionDefinition
from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.backend_router import BackendRouter
from tool_library.backends.base import ExecutionBackend
from tool_library.execution_models import AtomicActionResult, ToolHealth


class BackendAtomicActionRunner:
    def __init__(
        self,
        *,
        adapter_registry: AtomicAdapterRegistry,
        backend: ExecutionBackend | None = None,
        backend_router: BackendRouter | None = None,
        evidence_store: Any | None = None,
        default_context: dict[str, Any] | None = None,
    ) -> None:
        if (backend is None) == (backend_router is None):
            raise ValueError("provide exactly one of backend or backend_router")
        self.adapter_registry = adapter_registry
        self.backend = backend
        self.backend_router = backend_router
        self.evidence_store = evidence_store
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
        execution_context.pop("backend_id", None)
        execution_context.pop("backend_kind", None)
        if self.backend is not None:
            execution_context["backend_id"] = self.backend.backend_id
        try:
            normalized = adapter.validate(inputs, execution_context)
            spec = adapter.build_invocation(normalized, execution_context)
        except (OSError, TypeError, ValueError) as exc:
            return AtomicActionResult(
                status="rejected",
                error_code="invalid_adapter_input",
                error_message=str(exc),
            )

        backend = self.backend
        health: ToolHealth | None = None
        policy_trace: dict[str, Any] = {}
        if self.backend_router is not None:
            route = self.backend_router.route(
                adapter,
                {**execution_context, "_resolved_executable": spec.executable},
            )
            if not route.allowed or route.backend is None:
                return AtomicActionResult(
                    status="rejected",
                    backend_trace={"policy_decision": dict(route.policy_trace)},
                    error_code=route.error_code or "capability_disabled",
                    error_message=route.error_message,
                )
            backend = route.backend
            health = route.health
            policy_trace = dict(route.policy_trace)
        if backend is None:
            raise RuntimeError("execution backend was not selected")
        if health is None:
            health = backend.health_check(spec.executable)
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

        backend_result = backend.execute(spec)
        try:
            evidence_refs = self._persist_backend_streams(
                backend_result,
                execution_context,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            return AtomicActionResult(
                status="failed",
                error_code="evidence_persistence_failed",
                error_message=str(exc),
            )
        parsed = adapter.parse(backend_result, normalized)
        return replace(
            parsed,
            evidence_refs=list(
                dict.fromkeys([*parsed.evidence_refs, *evidence_refs])
            ),
            backend_trace={
                **parsed.backend_trace,
                "tool_health": health_trace,
                **(
                    {"policy_decision": policy_trace}
                    if policy_trace
                    else {}
                ),
            },
        )

    def _persist_backend_streams(
        self,
        result: Any,
        context: dict[str, Any],
    ) -> list[str]:
        if self.evidence_store is None:
            return []
        retention_deadline = str(
            context.get("evidence_retention_deadline")
            or (
                datetime.now(timezone.utc) + timedelta(days=30)
            ).isoformat()
        )
        references: list[str] = []
        for stream_name, payload in (
            ("stdout", bytes(result.stdout)),
            ("stderr", bytes(result.stderr)),
        ):
            if not payload:
                continue
            reference = self.evidence_store.put(
                payload,
                {
                    "flow_id": str(context.get("flow_id") or ""),
                    "task_id": str(context.get("task_id") or ""),
                    "action_id": str(context.get("action_id") or ""),
                    "media_type": "text/plain; charset=utf-8",
                    "retention_deadline": retention_deadline,
                    "truncated": bool(result.output_truncated),
                    "stream_name": stream_name,
                },
            )
            references.append(str(reference))
        return references
