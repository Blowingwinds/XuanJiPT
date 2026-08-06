from __future__ import annotations

import pytest

from agent_core.evidence.blob_store import EvidenceBlobStore
from agent_core.execution.backend_atomic_runner import BackendAtomicActionRunner
from agent_core.execution.operator_library import AtomicActionDefinition
from agent_core.execution.tool_call_store import ToolCallStatus
from agent_core.flow.models import Flow, FlowInput, InputStatus, InputType, Task
from agent_core.flow.store import FlowStore
from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.execution_models import AtomicActionResult, BackendResult, InvocationSpec, ToolHealth


def _transition(store, **overrides):
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "tool_call_id": "call-001",
        "tool_id": "nmap",
        "next_status": ToolCallStatus.QUEUED,
        "truth_version": 3,
        "lease_id": "lease-001",
        "fencing_token": 7,
        "summary": {"tool": "nmap", "phase": "scan"},
        "evidence_refs": (),
    }
    values.update(overrides)
    _seed(store)
    with store.unit_of_work() as uow:
        record = store.tool_calls.transition(uow, **values)
    return record


def _seed(store):
    with store.unit_of_work() as uow:
        if uow.flows.get("flow-001") is None:
            uow.flows.add(Flow(id="flow-001", title="test", authorized_scope=("192.0.2.10",)))
            uow.inputs.add(
                FlowInput(
                    id="input-001",
                    flow_id="flow-001",
                    input_type=InputType.TASK_REQUEST,
                    raw_text="test",
                    status=InputStatus.RECEIVED,
                    idempotency_key="idem-001",
                )
            )
            uow.tasks.add(
                Task(
                    id="task-001",
                    flow_id="flow-001",
                    origin_input_id="input-001",
                    title="test",
                    goal="test",
                    thread_id="thread-001",
                )
            )


def test_tool_call_transitions_are_ordered_and_duplicate_safe(tmp_path):
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        _seed(store)
        queued = _transition(store)
        started = _transition(store, next_status=ToolCallStatus.STARTED)
        output = _transition(
            store,
            next_status=ToolCallStatus.OUTPUT_AVAILABLE,
            summary={"tool": "nmap", "facts": ["443/tcp"]},
            evidence_refs=("sha256:evidence",),
        )
        completed = _transition(store, next_status=ToolCallStatus.COMPLETED)
        duplicate = _transition(store, next_status=ToolCallStatus.COMPLETED)

        assert [queued.status, started.status, output.status, completed.status] == [
            ToolCallStatus.QUEUED,
            ToolCallStatus.STARTED,
            ToolCallStatus.OUTPUT_AVAILABLE,
            ToolCallStatus.COMPLETED,
        ]
        assert duplicate == completed
        assert len(store.tool_calls.replay("flow-001")) == 4
        with store.unit_of_work() as uow:
            events = uow.events.list("flow-001")
        assert [event.event_type for event in events] == [
            "tool_call.queued",
            "tool_call.started",
            "tool_call.output_available",
            "tool_call.completed",
        ]
    finally:
        store.close()


def test_tool_call_rejects_illegal_transition_and_raw_fields(tmp_path):
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        _seed(store)
        _transition(store)
        with pytest.raises(ValueError, match="illegal tool call transition"):
            _transition(store, next_status=ToolCallStatus.COMPLETED)
        with pytest.raises(ValueError, match="raw tool output"):
            _transition(
                store,
                next_status=ToolCallStatus.STARTED,
                summary={"raw_stdout": "secret output"},
            )
    finally:
        store.close()


def test_tool_call_and_flow_event_rollback_together(tmp_path):
    store = FlowStore(tmp_path / "flow.sqlite")
    try:
        _seed(store)
        with pytest.raises(RuntimeError):
            with store.unit_of_work() as uow:
                store.tool_calls.transition(
                    uow,
                    flow_id="flow-001",
                    task_id="task-001",
                    action_id="action-001",
                    tool_call_id="call-001",
                    tool_id="nmap",
                    next_status=ToolCallStatus.QUEUED,
                    truth_version=3,
                    lease_id="lease-001",
                    fencing_token=7,
                    summary={"tool": "nmap"},
                )
                raise RuntimeError("rollback")
        assert store.tool_calls.replay("flow-001") == ()
        assert store.read_events("flow-001") == []
    finally:
        store.close()


class AuditedAdapter:
    tool_id = "nmap"

    def validate(self, inputs, context):
        return dict(inputs)

    def build_invocation(self, inputs, context):
        return InvocationSpec(
            executable="nmap",
            argv=("nmap", "--", "192.0.2.10"),
            flow_id=context["flow_id"],
            task_id=context["task_id"],
            action_id=context["action_id"],
            lease_id=context["lease_id"],
            truth_version=context["truth_version"],
            fencing_token=context["fencing_token"],
            authorized_scope=("192.0.2.10",),
        )

    def parse(self, result, inputs):
        return AtomicActionResult(status="success", outputs={"open_ports": [443]})


class AuditedBackend:
    backend_id = "fake-docker"

    def health_check(self, executable):
        return ToolHealth(available=True, executable=executable)

    def execute(self, spec):
        return BackendResult(status="success", exit_code=0, stdout=b"bounded raw output")


def test_backend_runner_persists_tool_events_after_evidence(tmp_path):
    store = FlowStore(tmp_path / "flow.sqlite")
    evidence = EvidenceBlobStore(
        tmp_path / "evidence",
        database_path=tmp_path / "evidence.sqlite",
    )
    try:
        _seed(store)
        runner = BackendAtomicActionRunner(
            adapter_registry=AtomicAdapterRegistry([AuditedAdapter()]),
            backend=AuditedBackend(),
            evidence_store=evidence,
            flow_store=store,
        )
        result = runner.run(
            AtomicActionDefinition(
                atomic_action_id="aa-nmap",
                tool_id="nmap",
                execution_mode="controlled",
                risk="low",
                inputs=["host"],
                outputs=["open_ports"],
            ),
            {"host": "192.0.2.10"},
            {
                "flow_id": "flow-001",
                "task_id": "task-001",
                "action_id": "action-001",
                "lease_id": "lease-001",
                "truth_version": 3,
                "fencing_token": 7,
            },
        )

        assert result.status == "success"
        assert len(result.evidence_refs) == 1
        transitions = store.tool_calls.replay("flow-001")
        assert [record.status for record in transitions] == [
            ToolCallStatus.QUEUED,
            ToolCallStatus.STARTED,
            ToolCallStatus.OUTPUT_AVAILABLE,
            ToolCallStatus.COMPLETED,
        ]
        assert transitions[2].evidence_refs == tuple(result.evidence_refs)
    finally:
        evidence.close()
        store.close()
