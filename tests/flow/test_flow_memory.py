from __future__ import annotations

from agent_core.flow_events import FlowEventBus, PersistentEventSink
from agent_core.flow_memory import (
    FlowMemoryExporter,
    FlowMemoryImporter,
    FlowMemoryManager,
)
from agent_core.flow_models import Flow, FlowInput, InputStatus, InputType, Task
from agent_core.flow_store import FlowStore


OBSERVED_AT = "2026-07-31T00:00:00+00:00"


def _fact(
    *,
    kind: str,
    target: str = "example.test",
    value: dict | None = None,
    task_id: str = "task-001",
    action_id: str = "act-001",
    evidence_ref: str = "sha256:evidence-001",
) -> dict:
    return {
        "kind": kind,
        "target": target,
        "value": value or {"host": target},
        "verified": True,
        "source_task_id": task_id,
        "source_action_id": action_id,
        "evidence_ref": evidence_ref,
        "observed_at": OBSERVED_AT,
        "confidence": 0.9,
    }


def test_export_accepts_verified_facts_and_rejects_missing_provenance() -> None:
    exporter = FlowMemoryExporter()
    valid = _fact(kind="asset")
    invalid = _fact(kind="service", value={"port": 443, "protocol": "tcp"})
    invalid.pop("source_action_id")

    result = exporter.export(
        flow_id="flow-001",
        task_id="task-001",
        authorized_scope=("example.test",),
        task_result={"verified_facts": [valid, invalid]},
    )

    assert result.created is True
    assert len(result.snapshot.assets) == 1
    assert result.snapshot.assets[0]["source_action_id"] == "act-001"
    assert result.snapshot.services == ()
    assert any(
        event.payload.get("reason") == "missing_provenance"
        for event in result.diagnostics
    )


def test_export_excludes_out_of_scope_facts_with_diagnostic() -> None:
    result = FlowMemoryExporter().export(
        flow_id="flow-001",
        task_id="task-001",
        authorized_scope=("example.test",),
        task_result={
            "verified_facts": [
                _fact(kind="asset", target="other.test", value={"host": "other.test"})
            ]
        },
    )

    assert result.snapshot.assets == ()
    assert len(result.diagnostics) == 1
    assert result.diagnostics[0].event_type == "memory.fact_excluded"
    assert result.diagnostics[0].payload == {
        "kind": "asset",
        "target": "other.test",
        "reason": "out_of_scope",
    }


def test_snapshot_version_increases_once_per_completed_task(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    manager = FlowMemoryManager(store, event_sink=sink)
    try:
        with store.unit_of_work() as uow:
            uow.flows.add(
                Flow(
                    id="flow-001",
                    title="Assessment",
                    authorized_scope=("example.test",),
                )
            )
            for index in (1, 2):
                input_id = f"input-00{index}"
                task_id = f"task-00{index}"
                uow.inputs.add(
                    FlowInput(
                        id=input_id,
                        flow_id="flow-001",
                        input_type=InputType.TASK_REQUEST,
                        raw_text=f"Task {index}",
                        status=InputStatus.ACCEPTED,
                        idempotency_key=f"idem-00{index}",
                    )
                )
                uow.tasks.add(
                    Task(
                        id=task_id,
                        flow_id="flow-001",
                        origin_input_id=input_id,
                        title=f"Task {index}",
                        goal=f"Task {index}",
                        thread_id=f"thread-00{index}",
                    )
                )

        first = manager.complete_task(
            flow_id="flow-001",
            task_id="task-001",
            authorized_scope=("example.test",),
            task_result={"verified_facts": [_fact(kind="asset")]},
        )
        duplicate = manager.complete_task(
            flow_id="flow-001",
            task_id="task-001",
            authorized_scope=("example.test",),
            task_result={"verified_facts": [_fact(kind="asset")]},
        )
        second = manager.complete_task(
            flow_id="flow-001",
            task_id="task-002",
            authorized_scope=("example.test",),
            task_result={
                "verified_facts": [
                    _fact(
                        kind="service",
                        task_id="task-002",
                        action_id="act-002",
                        evidence_ref="sha256:evidence-002",
                        value={"port": 443, "protocol": "tcp", "name": "https"},
                    )
                ]
            },
        )

        assert first.created is True
        assert first.snapshot.version == 1
        assert duplicate.created is False
        assert duplicate.snapshot.id == first.snapshot.id
        assert second.created is True
        assert second.snapshot.version == 2
        with store.unit_of_work() as uow:
            assert uow.memory.latest_for_flow("flow-001").version == 2
    finally:
        bus.close()
        store.close()


def test_two_tasks_merge_services_and_preserve_conflicts() -> None:
    exporter = FlowMemoryExporter()
    first = exporter.export(
        flow_id="flow-001",
        task_id="task-001",
        authorized_scope=("example.test",),
        task_result={
            "verified_facts": [
                _fact(
                    kind="service",
                    value={
                        "port": 443,
                        "protocol": "tcp",
                        "name": "https",
                        "version": "1.0",
                    },
                )
            ]
        },
    )
    second = exporter.export(
        flow_id="flow-001",
        task_id="task-002",
        authorized_scope=("example.test",),
        previous=first.snapshot,
        task_result={
            "verified_facts": [
                _fact(
                    kind="service",
                    task_id="task-002",
                    action_id="act-002",
                    evidence_ref="sha256:evidence-002",
                    value={
                        "port": 80,
                        "protocol": "tcp",
                        "name": "http",
                        "version": "2.0",
                    },
                ),
                _fact(
                    kind="service",
                    task_id="task-002",
                    action_id="act-003",
                    evidence_ref="sha256:evidence-003",
                    value={
                        "port": 443,
                        "protocol": "tcp",
                        "name": "https",
                        "version": "1.1",
                    },
                ),
            ]
        },
    )

    assert len(second.snapshot.services) == 2
    https = next(item for item in second.snapshot.services if item["port"] == 443)
    assert https["version"] == "1.0"
    assert https["conflicts"][0]["version"] == "1.1"
    assert https["conflicts"][0]["source_task_id"] == "task-002"


def test_import_is_bounded_scope_filtered_and_redacted() -> None:
    exporter = FlowMemoryExporter()
    exported = exporter.export(
        flow_id="flow-001",
        task_id="task-001",
        authorized_scope=("example.test",),
        task_result={
            "verified_facts": [
                _fact(
                    kind="asset",
                    value={
                        "host": "example.test",
                        "credential": "must-not-leak",
                    },
                ),
                _fact(
                    kind="service",
                    action_id="act-002",
                    evidence_ref="sha256:evidence-002",
                    value={"port": 443, "protocol": "tcp", "name": "https"},
                ),
            ]
        },
    )

    context = FlowMemoryImporter(max_facts_per_kind=1).import_context(
        exported.snapshot,
        authorized_scope=("example.test",),
    )

    assert context["memory_version"] == 1
    assert len(context["assets"]) == 1
    assert len(context["services"]) == 1
    assert context["assets"][0]["credential"] == "[REDACTED]"


def test_raw_input_alone_cannot_create_memory_assets() -> None:
    result = FlowMemoryExporter().export(
        flow_id="flow-001",
        task_id="task-001",
        authorized_scope=("example.test",),
        task_result={
            "raw_input": "example.test has port 443 open and admin:password",
            "request": {"scope": ["example.test"]},
        },
    )

    assert result.snapshot.assets == ()
    assert result.snapshot.services == ()
    assert result.snapshot.findings == ()
