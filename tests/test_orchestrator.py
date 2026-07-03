from ptt_orchestrator.core.orchestrator import run_mock_assessment


def test_run_mock_assessment_executes_basic_example_to_terminal_statuses() -> None:
    result = run_mock_assessment("examples/input_basic_assessment.json")

    assert result["selected_route_id"] == "route_basic_exposure_assessment"
    assert result["route_selection_reason"] == "intent_matched:basic_security_assessment"
    assert result["validation_valid"] is True
    assert result["tick_count"] > 0
    assert result["remaining_schedulable_actions"] == 0
    assert result["action_status_counts"]["success"] == len(result["action_result_ids"])
    assert result["action_status_counts"].get("waiting_approval", 0) == 0


def test_run_mock_assessment_executes_web_example_with_web_route() -> None:
    result = run_mock_assessment("examples/input_web_assessment.json")

    assert result["selected_route_id"] == "route_web_service_risk_assessment"
    assert result["validation_valid"] is True
    assert result["action_status_counts"]["success"] == len(result["action_result_ids"])
    assert result["action_status_counts"].get("pending", 0) == 0
    assert any("web-title" in action_id for action_id in result["action_result_ids"])


def test_run_mock_assessment_rejects_invalid_generated_dag_before_execution() -> None:
    result = run_mock_assessment(
        {
            "goal": "out of scope test",
            "intent": "basic_security_assessment",
            "scope": ["10.0.0.1"],
            "constraints": {"allow_high_risk": False, "max_risk_level": "medium"},
        }
    )

    assert result["validation_valid"] is False
    assert result["tick_count"] == 0
    assert result["action_result_ids"] == []
    assert result["validation_errors"]


def test_run_mock_assessment_applies_approval_before_execution() -> None:
    result = run_mock_assessment(
        {
            "goal": "credential approval placeholder",
            "intent": "credential_risk_assessment",
            "scope": ["192.168.56.10"],
            "allow_disabled_routes": True,
            "constraints": {
                "allow_high_risk": True,
                "max_risk_level": "high",
                "allowed_route_ids": ["route_credential_risk_assessment"],
            },
            "known_assets": [
                {
                    "asset_id": "asset-001",
                    "host": "192.168.56.10",
                    "known_ports": [22],
                    "known_services": [{"service_name": "ssh", "version": "unknown"}],
                }
            ],
            "selected_techniques_by_tactic": [
                {"tactic_id": "TA0006", "selected_techniques": ["T1110.001"]}
            ],
        },
        approvals={
            "act-weak-credential-check-001": {
                "decision": "approved",
                "reviewer": "alice",
                "reason": "authorized lab scope",
            }
        },
    )

    assert result["validation_valid"] is True
    assert result["approval_decisions"] == [
        {
            "action_id": "act-weak-credential-check-001",
            "decision": "approved",
            "status": "ready",
        }
    ]
    assert result["action_status_counts"]["success"] == 1
    assert result["action_result_ids"] == ["act-weak-credential-check-001"]


def test_run_mock_assessment_can_reject_waiting_approval_action() -> None:
    result = run_mock_assessment(
        {
            "goal": "credential approval placeholder",
            "intent": "credential_risk_assessment",
            "scope": ["192.168.56.10"],
            "allow_disabled_routes": True,
            "constraints": {
                "allow_high_risk": True,
                "max_risk_level": "high",
                "allowed_route_ids": ["route_credential_risk_assessment"],
            },
            "known_assets": [{"asset_id": "asset-001", "host": "192.168.56.10"}],
            "selected_techniques_by_tactic": [
                {"tactic_id": "TA0006", "selected_techniques": ["T1110.001"]}
            ],
        },
        approvals={
            "act-weak-credential-check-001": {
                "decision": "rejected",
                "reviewer": "alice",
                "reason": "not authorized",
            }
        },
    )

    assert result["approval_decisions"][0]["status"] == "skipped"
    assert result["action_status_counts"]["skipped"] == 1
    assert result["action_result_ids"] == []
