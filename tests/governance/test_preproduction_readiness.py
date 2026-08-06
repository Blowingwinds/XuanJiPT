from __future__ import annotations

from copy import deepcopy

from scripts.verify_preproduction_readiness import validate_preproduction_manifest


REQUIRED = {
    "file",
    "strings",
    "nmap",
    "readelf",
    "objdump",
    "openssl",
    "browser",
    "search",
    "agent_intent",
    "persisted_job",
    "high_risk_denial",
}
DIGEST = "sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8"
FAULT_PLANS = {
    "container_death",
    "daemon_unavailable",
    "worker_crash",
    "sqlite_busy",
    "lease_expired",
    "stale_fence",
    "cancelled",
    "timeout",
    "output_overflow",
    "network_denied",
}


def _manifest():
    return {
        "schema_version": "preproduction-acceptance.v1",
        "full_flow_execution_ready": False,
        "readiness_blockers": ["complete_flow_not_yet_authorized"],
        "verification_summary": {
            "measured_at": "2026-08-05",
            "full_non_live_regression": {
                "command": "python -m pytest -q",
                "passed": 475,
                "skipped": 7,
            },
            "compileall_passed": True,
            "image_verified": True,
            "production_approved": False,
            "default_policy_disabled": True,
            "managed_docker_residue": {"containers": 0, "volumes": 0},
            "failure_injection": {
                "command": "python -m pytest -m failure_injection -q -s",
                "passed": 10,
                "local_fake_only": True,
                "real_network_calls": 0,
                "daemon_or_vm_stop_calls": 0,
                "fault_plans": sorted(FAULT_PLANS),
            },
        },
        "release_decision": {
            "environment": "preproduction",
            "preproduction_test_only_accepted": True,
            "production_enabled": False,
            "production_decision": "blocked",
            "production_blockers": ["final_registry_release_not_approved"],
        },
        "required_rows": sorted(REQUIRED),
        "rows": [
            {
                "tool_id": tool_id,
                "catalog_disposition": "controlled",
                "adapter": "adapter",
                "backend": "backend",
                "fake_evidence": [{"test": "tests/test_fixture.py", "result": "passed"}],
                "integration_evidence": [{"test": "tests/test_integration.py", "result": "passed"}],
                "live_evidence": [],
                "scope": "exact target or local fixture",
                "approval": "not applicable",
                "cancellation": "covered",
                "image_digest": DIGEST if tool_id in {"file", "strings", "nmap", "readelf", "objdump", "openssl"} else "not_applicable",
                "policy_owner": "execution policy",
                "rollback_owner": "Flow cleanup",
                "production_enabled": False,
                "residual_risk": "documented",
            }
            for tool_id in sorted(REQUIRED)
        ],
    }


def _execution_policy():
    return {
        "real_execution": {"real_adapters_enabled": False, "enabled_real_tools": []},
        "container": {"enabled": False, "enabled_tools": []},
        "capability_routing": {
            "allow_preproduction": False,
            "backends": {
                "docker_flow": {"enabled": False, "capabilities": []},
                "service": {"enabled": False, "capabilities": []},
            },
        },
    }


def _egress_policy():
    return {
        "enabled": False,
        "allowed_urls": [],
        "allow_private_addresses": [],
        "authorized_targets": [],
        "backends": {"agent": {"enabled": False, "allowed_urls": []}},
    }


def test_manifest_accepts_complete_rows_while_readiness_is_explicitly_blocked() -> None:
    result = validate_preproduction_manifest(
        _manifest(), _execution_policy(), _egress_policy()
    )
    assert result["valid"] is True
    assert result["full_flow_execution_ready"] is False


def test_manifest_rejects_enabled_defaults_and_skip_claimed_as_live_evidence() -> None:
    manifest = _manifest()
    manifest["rows"][0]["live_evidence"] = [
        {"test": "tests/live/test_x.py", "result": "skipped: missing target"}
    ]
    execution = deepcopy(_execution_policy())
    execution["container"]["enabled"] = True

    result = validate_preproduction_manifest(manifest, execution, _egress_policy())

    assert result["valid"] is False
    assert "default_container_enabled" in result["errors"]
    assert any("skipped_live_evidence" in error for error in result["errors"])


def test_manifest_rejects_missing_final_handoff_sections() -> None:
    manifest = _manifest()
    manifest.pop("verification_summary")
    manifest.pop("release_decision")

    result = validate_preproduction_manifest(
        manifest, _execution_policy(), _egress_policy()
    )

    assert result["valid"] is False
    assert "verification_summary_missing" in result["errors"]
    assert "release_decision_missing" in result["errors"]


def test_manifest_rejects_nonlocal_faults_and_unblocked_production() -> None:
    manifest = _manifest()
    manifest["verification_summary"]["failure_injection"]["local_fake_only"] = False
    manifest["verification_summary"]["failure_injection"]["fault_plans"] = [
        "worker_crash"
    ]
    manifest["release_decision"].update(
        {
            "production_enabled": True,
            "production_decision": "approved",
            "production_blockers": [],
        }
    )

    result = validate_preproduction_manifest(
        manifest, _execution_policy(), _egress_policy()
    )

    assert result["valid"] is False
    assert "failure_injection_not_local_fake" in result["errors"]
    assert "failure_injection_fault_matrix_incomplete" in result["errors"]
    assert "release_production_enabled" in result["errors"]
    assert "release_production_not_blocked" in result["errors"]
    assert "release_production_blockers_missing" in result["errors"]
