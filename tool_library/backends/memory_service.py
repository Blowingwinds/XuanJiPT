"""Typed vector and graph memory service boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable
from uuid import uuid4

from agent_core.flow.memory import FlowMemoryVisibility
from agent_core.governance.memory_authorization import MemoryAuthorizationPolicy
from tool_library.execution_models import AtomicActionResult


GRAPHITI_TEMPLATES = {
    "node_similarity": "graphiti.node_similarity",
    "fact_similarity": "graphiti.fact_similarity",
    "episode_similarity": "graphiti.episode_similarity",
    "community_summary": "graphiti.community_summary",
    "entity_neighbors": "graphiti.entity_neighbors",
    "path_between_entities": "graphiti.path_between_entities",
    "temporal_facts": "graphiti.temporal_facts",
}


@dataclass(frozen=True, slots=True)
class VectorSearchRequest:
    queries: tuple[str, ...]
    tenant_id: str
    flow_id: str
    task_ids: tuple[str, ...] = ()
    record_type: str | None = None
    language: str | None = None
    limit: int = 10


@dataclass(frozen=True, slots=True)
class GraphSearchRequest:
    template_id: str
    queries: tuple[str, ...]
    tenant_id: str
    flow_id: str
    max_depth: int
    observed_after: str | None = None
    observed_before: str | None = None
    limit: int = 10


@runtime_checkable
class VectorMemoryClient(Protocol):
    def search(self, request: VectorSearchRequest) -> Sequence[Mapping[str, Any]]:
        ...

    def store(self, record: Mapping[str, Any]) -> str:
        ...


@runtime_checkable
class GraphMemoryClient(Protocol):
    def search(self, request: GraphSearchRequest) -> Sequence[Mapping[str, Any]]:
        ...


class MemoryServiceBackend:
    backend_id = "memory_service"

    def __init__(
        self,
        *,
        vector_client: VectorMemoryClient,
        graph_client: GraphMemoryClient,
        authorization_policy: MemoryAuthorizationPolicy | None = None,
        audit_sink: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.vector_client = vector_client
        self.graph_client = graph_client
        self.authorization_policy = authorization_policy or MemoryAuthorizationPolicy()
        self.audit_sink = audit_sink or (lambda event: None)

    def search_vector(
        self,
        *,
        queries: tuple[str, ...],
        task_ids: tuple[str, ...],
        record_type: str | None,
        language: str | None,
        limit: int,
        context: Mapping[str, Any],
    ) -> AtomicActionResult:
        visibility = _visibility(context)
        request = VectorSearchRequest(
            queries=queries,
            tenant_id=visibility.tenant_id,
            flow_id=visibility.flow_id,
            task_ids=task_ids,
            record_type=record_type,
            language=language,
            limit=limit,
        )
        rows = self.vector_client.search(request)
        accepted = [
            dict(row)
            for row in rows
            if visibility.can_read(row)
            and (not task_ids or str(row.get("task_id")) in task_ids)
            and (record_type is None or str(row.get("record_type")) == record_type)
            and (language is None or str(row.get("language")) == language)
        ]
        return AtomicActionResult(
            status="success",
            outputs={"items": _deduplicate(accepted, limit), "queries": list(queries)},
            backend_trace={"backend_id": self.backend_id, "operation": "vector_search"},
        )

    def search_graph(
        self,
        *,
        search_type: str,
        queries: tuple[str, ...],
        max_depth: int,
        observed_after: str | None,
        observed_before: str | None,
        limit: int,
        context: Mapping[str, Any],
    ) -> AtomicActionResult:
        visibility = _visibility(context)
        template_id = GRAPHITI_TEMPLATES[search_type]
        request = GraphSearchRequest(
            template_id=template_id,
            queries=queries,
            tenant_id=visibility.tenant_id,
            flow_id=visibility.flow_id,
            max_depth=max_depth,
            observed_after=observed_after,
            observed_before=observed_before,
            limit=limit,
        )
        rows = self.graph_client.search(request)
        accepted = [
            dict(row)
            for row in rows
            if visibility.can_read(row)
            and _within_window(row.get("observed_at"), observed_after, observed_before)
        ]
        return AtomicActionResult(
            status="success",
            outputs={
                "search_type": search_type,
                "template_id": template_id,
                "items": _deduplicate(accepted, limit),
            },
            backend_trace={"backend_id": self.backend_id, "operation": "graph_search"},
        )

    def store(
        self,
        *,
        record_type: str,
        values: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> AtomicActionResult:
        visibility = _visibility(context)
        record = {
            "id": f"memory-{uuid4().hex}",
            "tenant_id": visibility.tenant_id,
            "flow_id": visibility.flow_id,
            "task_id": str(context.get("task_id") or ""),
            "visibility": str(values.get("visibility") or "private"),
            "record_type": record_type,
            "language": str(values.get("language") or ""),
            "content": str(values.get("content") or ""),
            "source": str(values.get("source") or ""),
            "sensitivity": str(values.get("sensitivity") or "internal"),
            "redaction_state": str(values.get("redaction_state") or "not_required"),
            "embedding_version": str(values.get("embedding_version") or "default"),
            "retention_class": str(values.get("retention_class") or "flow"),
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        decision = self.authorization_policy.authorize_store(record, context)
        audit = {
            "event_type": "memory.write_authorization",
            "flow_id": visibility.flow_id,
            "task_id": record["task_id"],
            "action_id": str(context.get("action_id") or ""),
            "record_type": record_type,
            "sensitivity": record["sensitivity"],
            "redaction_state": record["redaction_state"],
            "decision": "allowed" if decision.allowed else "denied",
            "reason_code": decision.reason_code,
        }
        self.audit_sink(audit)
        if not decision.allowed:
            return AtomicActionResult(
                status="rejected",
                error_code=decision.reason_code,
                error_message=decision.message,
                backend_trace={"backend_id": self.backend_id, "operation": "vector_store"},
            )
        stored_id = self.vector_client.store(record)
        return AtomicActionResult(
            status="success",
            outputs={"record_id": stored_id, "record_type": record_type},
            side_effects={"memory_write": True, "visibility": record["visibility"]},
            backend_trace={"backend_id": self.backend_id, "operation": "vector_store"},
        )


def _visibility(context: Mapping[str, Any]) -> FlowMemoryVisibility:
    return FlowMemoryVisibility(
        tenant_id=str(context.get("tenant_id") or ""),
        flow_id=str(context.get("flow_id") or ""),
    )


def _deduplicate(rows: Sequence[Mapping[str, Any]], limit: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    identities: set[str] = set()
    contents: set[str] = set()
    for raw in rows:
        row = dict(raw)
        identity = str(row.get("id") or "")
        content_hash = hashlib.sha256(str(row.get("content") or "").encode()).hexdigest()
        if (identity and identity in identities) or content_hash in contents:
            continue
        if identity:
            identities.add(identity)
        contents.add(content_hash)
        result.append(row)
        if len(result) >= limit:
            break
    return result


def _within_window(value: Any, after: str | None, before: str | None) -> bool:
    if not after and not before:
        return True
    try:
        observed = _utc_datetime(str(value))
    except ValueError:
        return False
    return (not after or observed >= _utc_datetime(after)) and (
        not before or observed <= _utc_datetime(before)
    )


def _utc_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("timestamp must be ISO-8601 UTC") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError("timestamp must be ISO-8601 UTC")
    return parsed
