"""Typed adapter for one explicitly selected search provider."""

from __future__ import annotations

from typing import Any

from tool_library.backends.search_service import SEARCH_PROVIDERS, SearchServiceBackend
from tool_library.execution_models import AtomicActionResult


class SearchProviderAdapter:
    def __init__(self, provider: str, backend: SearchServiceBackend) -> None:
        if provider not in SEARCH_PROVIDERS:
            raise ValueError(f"unsupported search provider: {provider}")
        self.tool_id = provider
        self.provider = provider
        self.backend = backend

    def validate(self, inputs: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unknown = set(inputs) - {"query", "max_results"}
        if unknown:
            raise ValueError(f"unknown search input: {sorted(unknown)[0]}")
        query = str(inputs.get("query") or "").strip()
        if not query or len(query) > 500:
            raise ValueError("query must contain 1-500 characters")
        maximum = inputs.get("max_results", 5)
        if isinstance(maximum, bool):
            raise ValueError("max_results must be an integer")
        maximum = int(maximum)
        if not 1 <= maximum <= 20:
            raise ValueError("max_results must be between 1 and 20")
        return {"query": query, "max_results": maximum}

    def execute(self, inputs: dict[str, Any], context: dict[str, Any]) -> AtomicActionResult:
        values = self.validate(inputs, context)
        return self.backend.search(
            provider=self.provider,
            query=values["query"],
            max_results=values["max_results"],
            context=context,
        )


def build_search_adapters(backend: SearchServiceBackend) -> tuple[SearchProviderAdapter, ...]:
    return tuple(SearchProviderAdapter(provider, backend) for provider in SEARCH_PROVIDERS)
