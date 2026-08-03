"""Exact backend selection for cataloged controlled adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from tool_library.atomic_adapter import AtomicActionAdapter
from tool_library.backends.base import ExecutionBackend
from tool_library.execution_models import BackendKind, ToolHealth

from .capability_policy import CapabilityPolicy
from .pentagi_catalog import PentagiToolCatalog


@dataclass(frozen=True, slots=True)
class BackendRoute:
    allowed: bool
    backend_kind: BackendKind | None = None
    backend: ExecutionBackend | None = None
    health: ToolHealth | None = None
    error_code: str = ""
    reason_code: str = ""
    error_message: str = ""
    policy_trace: Mapping[str, Any] = field(default_factory=dict)


class BackendRouter:
    def __init__(
        self,
        *,
        catalog: PentagiToolCatalog,
        deployment_policy: Mapping[str, Any],
        backends: Iterable[tuple[BackendKind | str, ExecutionBackend]],
    ) -> None:
        self.catalog = catalog
        self.policy = CapabilityPolicy(deployment_policy)
        self._backends: dict[BackendKind, ExecutionBackend] = {}
        backend_ids: set[str] = set()
        for raw_kind, backend in backends:
            kind = BackendKind(raw_kind)
            if kind in self._backends:
                raise ValueError(f"duplicate backend kind: {kind.value}")
            backend_id = str(getattr(backend, "backend_id", "")).strip()
            if not backend_id:
                raise ValueError(f"backend_id is required for {kind.value}")
            if backend_id in backend_ids:
                raise ValueError(f"duplicate backend_id: {backend_id}")
            backend_ids.add(backend_id)
            self._backends[kind] = backend

    def route(
        self,
        adapter: AtomicActionAdapter,
        context: Mapping[str, Any],
    ) -> BackendRoute:
        tool_id = str(getattr(adapter, "tool_id", "")).strip()
        if not tool_id:
            return _disabled("catalog_entry_missing", "adapter tool_id is required")
        try:
            capability = self.catalog.require(tool_id)
        except KeyError:
            return _disabled(
                "catalog_entry_missing",
                f"capability is not present in the compatibility catalog: {tool_id}",
            )

        decision = self.policy.evaluate(capability, context)
        if not decision.allowed:
            return _disabled(
                decision.reason_code,
                decision.message,
                policy_trace=decision.trace,
            )

        backend_kind = BackendKind(capability.backend_kind)
        backend = self._backends.get(backend_kind)
        if backend is None:
            return BackendRoute(
                allowed=False,
                backend_kind=backend_kind,
                error_code="backend_not_registered",
                reason_code="backend_not_registered",
                error_message=f"no backend is registered for {backend_kind.value}",
                policy_trace=decision.trace,
            )

        executable = str(
            getattr(adapter, "executable", "")
            or context.get("_resolved_executable")
            or tool_id
        )
        try:
            health = backend.health_check(executable)
        except (OSError, RuntimeError, ValueError) as exc:
            return BackendRoute(
                allowed=False,
                backend_kind=backend_kind,
                error_code="backend_unhealthy",
                reason_code="backend_health_check_failed",
                error_message=str(exc),
                policy_trace=decision.trace,
            )
        if not health.available:
            return BackendRoute(
                allowed=False,
                backend_kind=backend_kind,
                health=health,
                error_code="backend_unhealthy",
                reason_code=health.error_code or "backend_unhealthy",
                error_message=health.error_message,
                policy_trace=decision.trace,
            )
        return BackendRoute(
            allowed=True,
            backend_kind=backend_kind,
            backend=backend,
            health=health,
            policy_trace=decision.trace,
        )


def _disabled(
    reason_code: str,
    message: str,
    *,
    policy_trace: Mapping[str, Any] | None = None,
) -> BackendRoute:
    return BackendRoute(
        allowed=False,
        error_code="capability_disabled",
        reason_code=reason_code,
        error_message=message,
        policy_trace=dict(policy_trace or {}),
    )
