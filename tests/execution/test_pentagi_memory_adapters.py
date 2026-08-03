from __future__ import annotations

from dataclasses import asdict

import pytest

from tool_library.adapters.memory import GraphitiSearchAdapter, MemoryToolAdapter
from tool_library.backends.memory_service import GRAPHITI_TEMPLATES, MemoryServiceBackend


class FakeVectorClient:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.search_requests = []
        self.stored = []

    def search(self, request):
        self.search_requests.append(request)
        return list(self.rows)

    def store(self, record):
        self.stored.append(record)
        return str(record["id"])


class FakeGraphClient:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.search_requests = []

    def search(self, request):
        self.search_requests.append(request)
        return list(self.rows)


def _context(**overrides):
    values = {
        "tenant_id": "tenant-001",
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "approval": {
            "decision": "approved",
            "flow_id": "flow-001",
            "action_id": "action-001",
        },
    }
    values.update(overrides)
    return values


def _record(record_id, **overrides):
    value = {
        "id": record_id,
        "tenant_id": "tenant-001",
        "flow_id": "flow-001",
        "task_id": "task-001",
        "visibility": "private",
        "record_type": "guide",
        "language": "python",
        "content": f"content-{record_id}",
        "source": "task",
        "sensitivity": "internal",
        "redaction_state": "not_required",
        "embedding_version": "v1",
        "retention_class": "flow",
        "observed_at": "2026-07-01T00:00:00+00:00",
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize("queries", [[], ["q1", "q2", "q3", "q4", "q5", "q6"]])
def test_memory_search_requires_between_one_and_five_queries(queries) -> None:
    adapter = MemoryToolAdapter("search_in_memory", MemoryServiceBackend(vector_client=FakeVectorClient(), graph_client=FakeGraphClient()))

    with pytest.raises(ValueError, match="1-5"):
        adapter.validate({"queries": queries}, _context())


def test_vector_search_enforces_task_language_type_and_flow_visibility() -> None:
    vector = FakeVectorClient(
        [
            _record("keep"),
            _record("other-task", task_id="task-002"),
            _record("other-language", language="go"),
            _record("other-type", record_type="answer"),
            _record("other-flow-private", flow_id="flow-999"),
            _record("tenant-visible", flow_id="flow-999", visibility="tenant"),
            _record("other-tenant", tenant_id="tenant-999", visibility="tenant"),
        ]
    )
    backend = MemoryServiceBackend(vector_client=vector, graph_client=FakeGraphClient())

    result = MemoryToolAdapter("search_guide", backend).execute(
        {
            "queries": ["one", "two"],
            "task_ids": ["task-001"],
            "language": "python",
            "limit": 10,
        },
        _context(),
    )

    assert [item["id"] for item in result.outputs["items"]] == ["keep", "tenant-visible"]
    request = asdict(vector.search_requests[0])
    assert request["queries"] == ("one", "two")
    assert request["task_ids"] == ("task-001",)
    assert request["record_type"] == "guide"
    assert request["language"] == "python"
    assert request["tenant_id"] == "tenant-001"


def test_vector_search_deduplicates_results() -> None:
    vector = FakeVectorClient([_record("same"), _record("same"), _record("other", content="content-same")])
    backend = MemoryServiceBackend(vector_client=vector, graph_client=FakeGraphClient())

    result = MemoryToolAdapter("search_in_memory", backend).execute(
        {"queries": ["q"]}, _context()
    )

    assert [item["id"] for item in result.outputs["items"]] == ["same"]


@pytest.mark.parametrize("search_type, template_id", sorted(GRAPHITI_TEMPLATES.items()))
def test_graphiti_maps_all_seven_search_types_to_predefined_templates(search_type, template_id) -> None:
    graph = FakeGraphClient([_record("node", record_type="graph")])
    backend = MemoryServiceBackend(vector_client=FakeVectorClient(), graph_client=graph)

    result = GraphitiSearchAdapter(backend).execute(
        {
            "search_type": search_type,
            "queries": ["target"],
            "max_depth": 2,
            "observed_after": "2026-06-01T00:00:00+00:00",
            "observed_before": "2026-08-01T00:00:00+00:00",
        },
        _context(),
    )

    assert result.status == "success"
    assert graph.search_requests[0].template_id == template_id
    assert graph.search_requests[0].max_depth == 2
    assert [item["id"] for item in result.outputs["items"]] == ["node"]


def test_graphiti_rejects_raw_queries_depth_overflow_and_bad_window() -> None:
    adapter = GraphitiSearchAdapter(
        MemoryServiceBackend(vector_client=FakeVectorClient(), graph_client=FakeGraphClient())
    )
    base = {"search_type": next(iter(GRAPHITI_TEMPLATES)), "queries": ["q"]}

    with pytest.raises(ValueError, match="raw SQL or Cypher"):
        adapter.validate({**base, "cypher": "MATCH (n) RETURN n"}, _context())
    with pytest.raises(ValueError, match="max_depth"):
        adapter.validate({**base, "max_depth": 4}, _context())
    with pytest.raises(ValueError, match="temporal window"):
        adapter.validate(
            {
                **base,
                "observed_after": "2026-08-01T00:00:00+00:00",
                "observed_before": "2026-07-01T00:00:00+00:00",
            },
            _context(),
        )


def test_sensitive_memory_cannot_be_stored_unredacted_and_is_audited() -> None:
    vector = FakeVectorClient()
    audit = []
    adapter = MemoryToolAdapter(
        "store_answer",
        MemoryServiceBackend(vector_client=vector, graph_client=FakeGraphClient(), audit_sink=audit.append),
    )

    result = adapter.execute(
        {
            "content": "api_key=super-secret",
            "source": "operator",
            "sensitivity": "sensitive",
            "redaction_state": "unredacted",
        },
        _context(),
    )

    assert result.status == "rejected"
    assert result.error_code == "memory_sensitive_unredacted"
    assert vector.stored == []
    assert audit[-1]["decision"] == "denied"
    assert "super-secret" not in repr(audit[-1])


def test_approved_redacted_store_persists_required_metadata_and_audit() -> None:
    vector = FakeVectorClient()
    audit = []
    adapter = MemoryToolAdapter(
        "store_code",
        MemoryServiceBackend(vector_client=vector, graph_client=FakeGraphClient(), audit_sink=audit.append),
    )

    result = adapter.execute(
        {
            "content": "token=[REDACTED]",
            "source": "operator",
            "sensitivity": "sensitive",
            "redaction_state": "redacted",
            "language": "python",
            "visibility": "private",
            "embedding_version": "embed-v2",
            "retention_class": "flow",
        },
        _context(),
    )

    assert result.status == "success"
    stored = vector.stored[0]
    for field in (
        "tenant_id", "flow_id", "visibility", "source", "sensitivity",
        "redaction_state", "embedding_version", "retention_class",
    ):
        assert stored[field]
    assert stored["record_type"] == "code"
    assert audit[-1]["decision"] == "allowed"


def test_memory_write_rejects_unbound_approval() -> None:
    vector = FakeVectorClient()
    adapter = MemoryToolAdapter(
        "store_guide",
        MemoryServiceBackend(vector_client=vector, graph_client=FakeGraphClient()),
    )

    result = adapter.execute(
        {"content": "guide", "source": "operator"},
        _context(approval={"decision": "approved", "flow_id": "flow-999", "action_id": "action-001"}),
    )

    assert result.status == "rejected"
    assert result.error_code == "memory_approval_invalid"
    assert vector.stored == []
