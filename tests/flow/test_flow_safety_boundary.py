from __future__ import annotations

import pytest

from agent_core.chat import InferredIntent, build_request_from_message
from agent_core.mvp_runner import MissingScopeError, build_local_stage1_ptt_plan
from agent_core.stage2_contract import accept_stage1_ptt_plan


def test_flow_request_and_plan_never_manufacture_known_assets() -> None:
    request = build_request_from_message(
        "Assess example.test; port 443 is open and vulnerable",
        intent=InferredIntent(
            intent_class="penetration_test",
            assessment_intent="basic_security_assessment",
            reason="explicit target",
            extracted_targets=["example.test"],
        ),
    )

    plan = build_local_stage1_ptt_plan(request)
    accepted = accept_stage1_ptt_plan(plan)

    assert "known_assets" not in request
    assert "known_assets" not in plan["planning_request"]
    assert accepted["validation_valid"] is True
    assert accepted["blackboard_snapshot"] == {}
    assert accepted["blackboard_deltas"] == []


def test_legacy_known_assets_are_quarantined_as_unverified() -> None:
    plan = build_local_stage1_ptt_plan(
        {
            "goal": "Assess example.test",
            "intent": "basic_security_assessment",
            "scope": ["example.test"],
            "known_assets": [
                {
                    "host": "example.test",
                    "known_ports": [443],
                    "known_findings": ["claimed vulnerability"],
                }
            ],
        }
    )

    compatibility = plan["planning_request"]["compatibility"]
    assert "known_assets" not in plan["planning_request"]
    assert compatibility["unverified_known_assets"] == [
        {
            "host": "example.test",
            "known_ports": [443],
            "known_findings": ["claimed vulnerability"],
            "verification_status": "unverified",
            "usable_for_planning": False,
        }
    ]
    accepted = accept_stage1_ptt_plan(plan)
    assert accepted["validation_valid"] is True
    assert accepted["blackboard_snapshot"] == {}


def test_missing_scope_uses_typed_error() -> None:
    with pytest.raises(MissingScopeError, match="assessment target is required"):
        build_local_stage1_ptt_plan(
            {"goal": "Assess a target", "intent": "basic_security_assessment"}
        )


def test_valid_explicit_scope_preserves_existing_route() -> None:
    plan = build_local_stage1_ptt_plan(
        {
            "goal": "Assess example.test",
            "intent": "basic_security_assessment",
            "scope": ["example.test"],
            "constraints": {},
        }
    )

    assert plan["ptt_tree"]["route_id"] == "route_basic_exposure_assessment"
    assert accept_stage1_ptt_plan(plan)["validation_valid"] is True
