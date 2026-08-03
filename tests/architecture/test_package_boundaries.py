from __future__ import annotations

from importlib import import_module

import pytest


@pytest.mark.parametrize(
    ("canonical_module", "compatibility_module", "export_name"),
    [
        ("agent_core.flow.models", "agent_core.flow_models", "Flow"),
        (
            "agent_core.governance.leases",
            "agent_core.lease_manager",
            "InMemoryLeaseManager",
        ),
        (
            "agent_core.governance.sqlite_leases",
            "agent_core.sqlite_lease_manager",
            "SQLiteLeaseManager",
        ),
        (
            "agent_core.blackboard.target",
            "agent_core.target_blackboard",
            "apply_blackboard_delta",
        ),
        (
            "agent_core.execution.operator_runtime",
            "agent_core.operator_runtime",
            "OperatorRuntime",
        ),
        ("agent_core.evidence.records", "agent_core.evidence", "EvidenceStore"),
        (
            "agent_core.reporting.agent",
            "agent_core.report_agent",
            "ReportAgent",
        ),
        (
            "agent_core.orchestration.stage6_runtime",
            "agent_core.stage6_runtime",
            "Stage6Runtime",
        ),
    ],
)
def test_canonical_and_compatibility_imports_export_the_same_object(
    canonical_module: str,
    compatibility_module: str,
    export_name: str,
) -> None:
    canonical = import_module(canonical_module)
    compatibility = import_module(compatibility_module)

    assert getattr(compatibility, export_name) is getattr(canonical, export_name)


def test_stage6_compatibility_module_preserves_private_observer_hook() -> None:
    canonical = import_module("agent_core.orchestration.stage6_runtime")
    compatibility = import_module("agent_core.stage6_runtime")

    assert compatibility._execute_node is canonical._execute_node
