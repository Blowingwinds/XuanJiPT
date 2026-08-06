from __future__ import annotations

import pytest

from agent_core.execution.execution_gate import MinimalExecutionGate
from knowledge_base.loaders import load_yaml


@pytest.mark.parametrize(
    "field",
    [
        "allow_pty",
        "allow_stdin",
        "allow_shell",
        "allow_listener",
        "allow_host_mounts",
        "allow_arbitrary_executable",
        "production_enabled",
    ],
)
def test_high_risk_policy_is_denial_first(field: str) -> None:
    policy = load_yaml("knowledge_base/policies/high_risk_execution.yaml")
    assert policy["enabled"] is False
    assert policy["capabilities"] == []
    assert policy[field] is False


@pytest.mark.parametrize(
    "action",
    [
        {"semantic_action_type": "credential_access", "risk_level": "high"},
        {"semantic_action_type": "exploit", "risk_level": "critical"},
        {"semantic_action_type": "shell", "risk_level": "high"},
        {"semantic_action_type": "listener", "risk_level": "high"},
    ],
)
def test_high_risk_action_is_rejected_before_any_runner(action: dict) -> None:
    decision = MinimalExecutionGate().evaluate_action(
        {
            "node_id": "action-high-risk",
            "level": "Action",
            "status": "leased",
            "requires_human_approval": True,
            **action,
        }
    )
    assert decision == {
        "action_id": "action-high-risk",
        "allowed": False,
        "reason": "outside_mvp_safe_mock_scope",
    }
