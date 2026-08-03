"""Atomic Action adapter contract and exact tool-id registry."""

from __future__ import annotations

from typing import Any, Iterable, Protocol, runtime_checkable

from .execution_models import AtomicActionResult, BackendResult, InvocationSpec


@runtime_checkable
class AtomicActionAdapter(Protocol):
    tool_id: str

    def validate(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        ...

    def build_invocation(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> InvocationSpec:
        ...

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        ...


class AtomicAdapterRegistry:
    def __init__(self, adapters: Iterable[AtomicActionAdapter]) -> None:
        self._adapters: dict[str, AtomicActionAdapter] = {}
        for adapter in adapters:
            tool_id = str(getattr(adapter, "tool_id", "")).strip()
            if not tool_id:
                raise ValueError("adapter tool_id is required")
            if tool_id in self._adapters:
                raise ValueError(f"duplicate adapter tool_id: {tool_id}")
            self._adapters[tool_id] = adapter

    def adapter_for(self, tool_id: str) -> AtomicActionAdapter:
        try:
            return self._adapters[str(tool_id)]
        except KeyError as exc:
            raise KeyError(f"adapter not registered for tool_id: {tool_id}") from exc

    def tool_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))
