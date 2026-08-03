"""Typed PentAGI vector-memory and Graphiti adapters."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from tool_library.backends.memory_service import GRAPHITI_TEMPLATES, MemoryServiceBackend
from tool_library.execution_models import AtomicActionResult


_SEARCH_TYPES = {
    "search_in_memory": None,
    "search_guide": "guide",
    "search_answer": "answer",
    "search_code": "code",
}
_STORE_TYPES = {
    "store_guide": "guide",
    "store_answer": "answer",
    "store_code": "code",
}


class MemoryToolAdapter:
    def __init__(self, tool_id: str, backend: MemoryServiceBackend) -> None:
        if tool_id not in {*_SEARCH_TYPES, *_STORE_TYPES}:
            raise ValueError(f"unsupported memory tool: {tool_id}")
        self.tool_id = tool_id
        self.backend = backend

    def validate(self, inputs: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        _reject_raw_query_fields(inputs)
        if self.tool_id in _SEARCH_TYPES:
            allowed = {"query", "queries", "task_ids", "language", "limit"}
            unknown = set(inputs) - allowed
            if unknown:
                raise ValueError(f"unknown memory search input: {sorted(unknown)[0]}")
            return {
                "queries": _queries(inputs),
                "task_ids": _string_tuple(inputs.get("task_ids") or (), "task_ids"),
                "language": _optional_string(inputs.get("language")),
                "limit": _limit(inputs.get("limit", 10)),
            }
        allowed = {
            "content", "source", "sensitivity", "redaction_state", "language",
            "visibility", "embedding_version", "retention_class",
        }
        unknown = set(inputs) - allowed
        if unknown:
            raise ValueError(f"unknown memory store input: {sorted(unknown)[0]}")
        content = str(inputs.get("content") or "").strip()
        source = str(inputs.get("source") or "").strip()
        if not content or not source:
            raise ValueError("content and source are required")
        sensitivity = str(inputs.get("sensitivity") or "internal")
        if sensitivity not in {"public", "internal", "sensitive"}:
            raise ValueError("sensitivity is invalid")
        redaction = str(inputs.get("redaction_state") or "not_required")
        if redaction not in {"not_required", "redacted", "unredacted"}:
            raise ValueError("redaction_state is invalid")
        visibility = str(inputs.get("visibility") or "private")
        if visibility not in {"private", "tenant"}:
            raise ValueError("visibility is invalid")
        return {
            **inputs,
            "content": content,
            "source": source,
            "sensitivity": sensitivity,
            "redaction_state": redaction,
            "visibility": visibility,
        }

    def execute(self, inputs: dict[str, Any], context: dict[str, Any]) -> AtomicActionResult:
        values = self.validate(inputs, context)
        if self.tool_id in _SEARCH_TYPES:
            return self.backend.search_vector(
                queries=values["queries"],
                task_ids=values["task_ids"],
                record_type=_SEARCH_TYPES[self.tool_id],
                language=values["language"],
                limit=values["limit"],
                context=context,
            )
        return self.backend.store(
            record_type=_STORE_TYPES[self.tool_id],
            values=values,
            context=context,
        )


class GraphitiSearchAdapter:
    tool_id = "graphiti_search"

    def __init__(self, backend: MemoryServiceBackend) -> None:
        self.backend = backend

    def validate(self, inputs: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        _reject_raw_query_fields(inputs)
        allowed = {
            "search_type", "query", "queries", "max_depth", "observed_after",
            "observed_before", "limit",
        }
        unknown = set(inputs) - allowed
        if unknown:
            raise ValueError(f"unknown Graphiti input: {sorted(unknown)[0]}")
        search_type = str(inputs.get("search_type") or "")
        if search_type not in GRAPHITI_TEMPLATES:
            raise ValueError("search_type is not one of the seven predefined modes")
        depth = int(inputs.get("max_depth", 1))
        if not 1 <= depth <= 3:
            raise ValueError("max_depth must be between 1 and 3")
        after = _timestamp(inputs.get("observed_after"))
        before = _timestamp(inputs.get("observed_before"))
        if after and before and after > before:
            raise ValueError("temporal window start must not follow end")
        return {
            "search_type": search_type,
            "queries": _queries(inputs),
            "max_depth": depth,
            "observed_after": after.isoformat() if after else None,
            "observed_before": before.isoformat() if before else None,
            "limit": _limit(inputs.get("limit", 10)),
        }

    def execute(self, inputs: dict[str, Any], context: dict[str, Any]) -> AtomicActionResult:
        values = self.validate(inputs, context)
        return self.backend.search_graph(context=context, **values)


def _queries(inputs: dict[str, Any]) -> tuple[str, ...]:
    raw = inputs.get("queries")
    if raw is None and inputs.get("query") is not None:
        raw = [inputs["query"]]
    if isinstance(raw, str) or not isinstance(raw, (list, tuple)):
        raise ValueError("queries must contain 1-5 strings")
    values = tuple(str(item).strip() for item in raw)
    if not 1 <= len(values) <= 5 or any(not item or len(item) > 500 for item in values):
        raise ValueError("queries must contain 1-5 non-empty strings")
    return values


def _string_tuple(value: Any, name: str) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list")
    return tuple(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def _optional_string(value: Any) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _limit(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("limit must be an integer")
    limit = int(value)
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    return limit


def _timestamp(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("temporal window values must be UTC timestamps") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("temporal window values must be UTC timestamps")
    return parsed


def _reject_raw_query_fields(inputs: dict[str, Any]) -> None:
    if {"sql", "cypher", "raw_query", "traversal"}.intersection(inputs):
        raise ValueError("raw SQL or Cypher queries are prohibited")
