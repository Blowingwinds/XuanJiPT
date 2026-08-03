from __future__ import annotations

import pytest

from agent_core.orchestration.pentagi_native_tool_map import PentagiNativeToolMap
from tool_library.pentagi_catalog import PentagiToolCatalog


CATALOG = "knowledge_base/tools/pentagi_compatibility.yaml"
EXPECTED = {
    "done": "flow.complete",
    "ask": "flow.interrupt",
    "maintenance": "task.delegate.maintenance",
    "coder": "task.delegate.coder",
    "pentester": "task.delegate.pentester",
    "advice": "task.delegate.advice",
    "memorist": "task.delegate.memorist",
    "search": "task.delegate.search",
    "maintenance_result": "task.result.maintenance",
    "code_result": "task.result.code",
    "hack_result": "task.result.hack",
    "memorist_result": "task.result.memorist",
    "search_result": "task.result.search",
    "enricher_result": "task.result.enricher",
    "report_result": "report.result",
    "subtask_list": "task.barrier.status",
    "subtask_patch": "flow.patch_subtasks",
    "terminal": "policy.reject_raw_terminal",
    "get_flow_status": "flow.get_status",
    "stop_flow": "flow.stop",
    "submit_flow_input": "flow.submit_input",
    "patch_flow_subtasks": "flow.patch_subtasks",
    "wait_flow_completion": "flow.wait_completion",
}


class FakeFlowRuntime:
    def __init__(self):
        self.calls = []

    def invoke(self, name, inputs):
        self.calls.append((name, inputs))
        return type("Result", (), {"status": "accepted", "payload": {"native": name}, "error_code": "", "error_message": ""})()


def _map(*, action_status="success", verified=True, flow_runtime=None):
    return PentagiNativeToolMap(
        catalog=PentagiToolCatalog.load(CATALOG),
        flow_runtime=flow_runtime,
        action_resolver=lambda flow_id, action_id: {
            "action_id": action_id,
            "flow_id": flow_id,
            "task_id": "task-001",
            "status": action_status,
        },
        evidence_verifier=lambda evidence_ref, flow_id, task_id, action_id: verified,
    )


@pytest.mark.parametrize("tool_name, operation", sorted(EXPECTED.items()))
def test_every_non_adapter_catalog_name_has_exact_native_mapping(tool_name, operation) -> None:
    mapping = _map()

    binding = mapping.binding_for(tool_name)

    assert binding.operation == operation
    catalog_non_adapters = {
        record.tool_id
        for record in mapping.catalog
        if record.disposition != "controlled_adapter"
    }
    assert set(mapping.tool_names()) == catalog_non_adapters == set(EXPECTED)


def test_mapping_rejects_unknown_and_controlled_adapter_names() -> None:
    mapping = _map()

    with pytest.raises(KeyError, match="catalog"):
        mapping.binding_for("invented_tool")
    with pytest.raises(ValueError, match="controlled adapter"):
        mapping.binding_for("browser")


def test_result_tool_cannot_claim_success_before_terminal_action() -> None:
    mapping = _map(action_status="running")

    with pytest.raises(ValueError, match="terminal Action"):
        mapping.invoke(
            "maintenance_result",
            {"action_id": "action-001", "status": "success", "summary": "done", "evidence_refs": ["sha256:" + "a" * 64]},
            {"flow_id": "flow-001", "task_id": "task-001"},
        )


def test_result_tool_requires_verified_evidence_references() -> None:
    missing = _map(verified=False)

    with pytest.raises(ValueError, match="verified evidence"):
        missing.invoke(
            "code_result",
            {"action_id": "action-001", "status": "success", "summary": "done", "evidence_refs": ["sha256:" + "b" * 64]},
            {"flow_id": "flow-001", "task_id": "task-001"},
        )
    with pytest.raises(ValueError, match="evidence_refs"):
        _map().invoke(
            "code_result",
            {"action_id": "action-001", "status": "success", "summary": "done", "evidence_refs": []},
            {"flow_id": "flow-001", "task_id": "task-001"},
        )


def test_result_tool_ignores_no_caller_claims_and_emits_verified_event() -> None:
    mapping = _map()
    inputs = {
        "action_id": "action-001",
        "status": "success",
        "summary": "done",
        "evidence_refs": ["sha256:" + "c" * 64],
    }

    result = mapping.invoke(
        "hack_result",
        inputs,
        {"flow_id": "flow-001", "task_id": "task-001"},
    )

    assert result.status == "accepted"
    assert result.event.event_type == "task.result.verified"
    assert result.event.payload["action_status"] == "success"
    assert result.event.payload["evidence_refs"] == inputs["evidence_refs"]
    with pytest.raises(ValueError, match="authority"):
        mapping.invoke(
            "hack_result",
            {**inputs, "action_status": "success", "evidence_verified": True},
            {"flow_id": "flow-001", "task_id": "task-001"},
        )


def test_ask_and_specialist_delegation_produce_typed_events() -> None:
    mapping = _map()

    question = mapping.invoke(
        "ask",
        {"question": "Which host?"},
        {"flow_id": "flow-001", "task_id": "task-001"},
    )
    delegation = mapping.invoke(
        "coder",
        {"instruction": "Review parser", "depends_on": ["task-000"]},
        {"flow_id": "flow-001", "task_id": "task-001"},
    )

    assert question.event.event_type == "flow.interrupt.requested"
    assert delegation.event.event_type == "task.delegation.requested"
    assert delegation.event.payload["specialist"] == "coder"


def test_subtask_patch_and_flow_tools_route_through_flow_runtime() -> None:
    runtime = FakeFlowRuntime()
    mapping = _map(flow_runtime=runtime)
    proposal = {"type": "dag_patch_proposal", "truth_version_used": 1, "patches": []}

    mapping.invoke(
        "subtask_patch",
        {"task_id": "task-001", "proposal": proposal},
        {"flow_id": "flow-001", "task_id": "task-001"},
    )
    mapping.invoke(
        "get_flow_status",
        {"detail": "summary"},
        {"flow_id": "flow-001", "task_id": "task-001"},
    )

    assert runtime.calls == [
        ("patch_flow_subtasks", {"task_id": "task-001", "proposal": proposal}),
        ("get_flow_status", {"detail": "summary"}),
    ]


def test_terminal_mapping_is_always_policy_rejected() -> None:
    result = _map().invoke(
        "terminal",
        {"command": "whoami"},
        {"flow_id": "flow-001", "task_id": "task-001"},
    )

    assert result.status == "rejected"
    assert result.error_code == "terminal_raw_shell_prohibited"
