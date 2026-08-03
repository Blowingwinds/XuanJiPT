"""Execution backend protocol used by the Atomic Action runner."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth


@runtime_checkable
class ExecutionBackend(Protocol):
    backend_id: str

    def health_check(self, executable: str) -> ToolHealth:
        ...

    def execute(self, spec: InvocationSpec) -> BackendResult:
        ...
