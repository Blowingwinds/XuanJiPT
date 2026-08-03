"""Task 0 characterization coverage for the sealed Stage 1-6 boundaries."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from agent_core.chat import InferredIntent, build_request_from_message
from agent_core.evidence import evidence_records_from_delta
from agent_core.lease_manager import InMemoryLeaseManager
from agent_core.mvp_runner import (
    MissingScopeError,
    _target_from_request,
    build_local_stage1_ptt_plan,
)
from agent_core.report_agent import build_assessment_report
from agent_core.stage6_runtime import Stage6Runtime, is_stage6_paused


def test_stage6_safe_invoke_preserves_current_node_order() -> None:
    runtime = Stage6Runtime(default_max_ticks=5)

    result = runtime.invoke(
        {
            "goal": "Triage a local binary artifact",
            "intent": "local_artifact_static_triage",
            "scope": ["samples/app.bin"],
            "artifact_path": "samples/app.bin",
            "constraints": {},
        },
        thread_id="characterization-safe-invoke",
    )

    assert result["node_trace"] == [
        "intent",
        "planner",
        "reviewer",
        "execute",
        "evidence",
        "memory",
        "report",
    ]
    assert result["stage6_status"] == "completed"
    assert result["terminal_status"] == "all_actions_terminal"
    assert result["stage3_state"]["validation_valid"] is True
    assert result["report_data"]["policy"]["raw_tool_output_included"] is False


def test_stage6_resume_preserves_truth_and_uses_the_same_checkpoint() -> None:
    runtime = Stage6Runtime(default_max_ticks=20)
    result = runtime.invoke(
        {
            "goal": "Assess the authorized target",
            "intent": "basic_security_assessment",
            "scope": ["192.168.56.10"],
            "constraints": {
                "allow_high_risk": True,
                "max_risk_level": "high",
                "enable_exploit_validation": True,
                "exploit_validation_mode": "mock",
            },
        },
        thread_id="characterization-approval-resume",
    )

    assert is_stage6_paused(result)
    truth_before = result["approval_request"]["truth_version"]
    action_id = result["approval_request"]["action_ids"][0]

    resumed = runtime.resume(
        [
            {
                "decision_id": "characterization-decision-001",
                "action_id": action_id,
                "decision": "approved",
                "reviewer": "characterization-reviewer",
                "reason": "authorized characterization",
            }
        ],
        thread_id="characterization-approval-resume",
    )

    assert resumed["stage3_state"]["stage3_runtime_results"][
        "resumed_from_truth_version"
    ] == truth_before
    assert resumed["stage3_state"]["truth_version"] >= truth_before
    assert "approval_gate" in resumed["node_trace"]


def test_lease_manager_rejects_conflict_and_stale_truth_version() -> None:
    now = datetime(2026, 7, 31, tzinfo=timezone.utc)
    manager = InMemoryLeaseManager(clock=lambda: now)
    request = {
        "action_id": "act-001",
        "agent_id": "characterization-agent",
        "target_id": "target-001",
        "resource_key": "target-001",
        "lease_type": "exclusive_write",
        "conflict_scope": "target",
        "risk_level": "low",
        "truth_version": 3,
    }

    acquired = manager.acquire(request, current_truth_version=3)
    conflict = manager.acquire(
        {**request, "action_id": "act-002"},
        current_truth_version=3,
    )
    stale = manager.acquire(
        {**request, "action_id": "act-003", "truth_version": 2},
        current_truth_version=3,
    )

    assert acquired["acquired"] is True
    assert conflict == {
        "acquired": False,
        "reason": "lease_conflict",
        "conflicts": [acquired["lease"]["lease_id"]],
        "lease": None,
    }
    assert stale["acquired"] is False
    assert stale["reason"] == "stale_truth_version"


def test_planner_rejects_missing_scope_instead_of_using_a_default_target() -> None:
    with pytest.raises(MissingScopeError, match="assessment target is required"):
        _target_from_request({})
    with pytest.raises(MissingScopeError, match="assessment target is required"):
        build_local_stage1_ptt_plan({})


def test_chat_does_not_synthesize_known_assets_from_user_targets() -> None:
    request = build_request_from_message(
        "Assess example.test",
        intent=InferredIntent(
            intent_class="penetration_test",
            assessment_intent="basic_security_assessment",
            reason="explicit target",
            extracted_targets=["example.test"],
        ),
    )

    assert request["scope"] == ["example.test"]
    assert "known_assets" not in request


def test_evidence_records_retain_action_operator_target_and_reference() -> None:
    records = evidence_records_from_delta(
        {
            "source_action_id": "act-001",
            "source_operator_id": "op-service-fingerprint",
            "target_id": "example.test",
            "truth_version_after": 4,
            "confidence": 0.9,
            "evidence_refs": ["sha256:evidence-001"],
            "facts_added": [{"name": "service", "target": "example.test"}],
        },
        delta_index=1,
    )

    assert len(records) == 1
    record = records[0]
    assert record.source_action_id == "act-001"
    assert record.source_operator_id == "op-service-fingerprint"
    assert record.target_id == "example.test"
    assert record.evidence_ref == "sha256:evidence-001"
    assert record.truth_version == 4


def test_report_shape_and_redaction_are_stable() -> None:
    report = build_assessment_report(
        {
            "validation_valid": True,
            "request": {
                "goal": "Assess example.test",
                "scope": ["example.test"],
            },
            "ptt_dag": {
                "selected_route_id": "route-basic",
                "nodes": [
                    {
                        "node_id": "act-001",
                        "level": "Action",
                        "operator_id": "op-port-scan",
                        "target": "example.test",
                        "status": "success",
                    }
                ],
                "edges": [],
            },
            "target_blackboard": {
                "truth_version": 1,
                "targets": {
                    "example.test": {
                        "asset": {
                            "host": "example.test",
                            "api_token": "must-not-leak",
                        },
                        "services": [],
                        "facts": {},
                        "findings": [],
                    }
                },
            },
            "stage3_runtime_results": {
                "reason": "all_actions_terminal",
                "tick_count": 1,
            },
        },
        generated_at="2026-07-31T00:00:00+00:00",
        report_id="report-characterization",
    )

    assert report["report_version"] == "stage5.v1"
    assert report["report_id"] == "report-characterization"
    assert report["status"] == "all_actions_terminal"
    assert report["truth_version"] == 1
    assert report["sections"]["blackboard_summary"]["targets"][0]["asset"][
        "api_token"
    ] == "[REDACTED]"
    assert report["policy"] == {
        "report_policy_id": "default_mvp_report_policy",
        "raw_tool_output_included": False,
        "redaction_enabled": True,
    }
