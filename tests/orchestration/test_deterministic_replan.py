from __future__ import annotations

from copy import deepcopy

from agent_core.agents.replan_agent import ReplanAgent
from agent_core.blackboard.delta import create_blackboard_delta
from agent_core.blackboard.target import (
    apply_blackboard_delta,
    initialize_target_blackboard,
)
from agent_core.dag_patch_validator import validate_dag_patch_proposal
from agent_core.mvp_runner import build_single_host_nmap_replan_stage1_plan
from agent_core.orchestration.stage2_contract import accept_stage1_ptt_plan


TARGET = "192.168.240.128"


def _state_after_nmap(services: list[dict]) -> dict:
    plan = build_single_host_nmap_replan_stage1_plan(
        {
            "goal": f"Assess {TARGET}",
            "intent": "basic_security_assessment",
            "scope": [TARGET],
            "constraints": {"non_destructive": True},
        }
    )
    state = accept_stage1_ptt_plan(plan)
    state["execution_identity"] = {
        "flow_id": "flow-replan",
        "task_id": "task-replan",
        "authorized_scope": [TARGET],
    }
    blackboard = initialize_target_blackboard(TARGET, {})
    delta = create_blackboard_delta(
        "act-port-scan",
        facts_added=[
            {
                "type": "fact",
                "target": TARGET,
                "name": "open_ports",
                "value": sorted({int(item["port"]) for item in services}),
            },
            {
                "type": "fact",
                "target": TARGET,
                "name": "service_fingerprints",
                "value": deepcopy(services),
            },
        ],
    )
    delta.update(
        {
            "verified": True,
            "status": "success",
            "source_operator_id": "op_port_scan",
            "evidence_refs": ["sha256:" + "a" * 64],
        }
    )
    blackboard = apply_blackboard_delta(blackboard, delta)
    state["target_blackboard"] = blackboard
    state["blackboard_deltas"] = list(blackboard["blackboard_deltas"])
    state["truth_version"] = blackboard["truth_version"]
    _action(state, "act-port-scan")["status"] = "success"
    return state


def _action(state: dict, action_id: str) -> dict:
    return next(
        node
        for node in state["ptt_dag"]["nodes"]
        if node.get("level") == "Action" and node.get("node_id") == action_id
    )


def test_nmap_facts_fill_same_host_http_and_tls_candidates() -> None:
    state = _state_after_nmap(
        [
            {
                "host": TARGET,
                "port": 80,
                "protocol": "tcp",
                "service": "http",
                "product": "Microsoft IIS httpd",
                "version": "7.5",
            },
            {
                "host": TARGET,
                "port": 443,
                "protocol": "tcp",
                "service": "https",
                "product": "nginx",
                "version": "1.24",
            },
        ]
    )

    result = ReplanAgent(supported_tool_ids={"curl", "openssl"}).run(state)

    assert _action(result, "act-service-fingerprint")["status"] == "pruned"
    assert _action(result, "act-web-header-analysis")["url"] == f"http://{TARGET}"
    assert _action(result, "act-tls-certificate")["host"] == TARGET
    assert _action(result, "act-tls-certificate")["port"] == 443
    assert result["replan_required"] is False
    assert result["replan_skipped"] is False
    assert len(result["dag_patch_proposals"]) == 1


def test_nmap_facts_prune_followups_when_services_or_tools_are_unavailable() -> None:
    state = _state_after_nmap(
        [
            {
                "host": TARGET,
                "port": 8080,
                "protocol": "tcp",
                "service": "http",
                "product": "GlassFish",
                "version": "4.0",
            }
        ]
    )

    result = ReplanAgent(supported_tool_ids={"openssl"}).run(state)

    service = _action(result, "act-service-fingerprint")
    web = _action(result, "act-web-header-analysis")
    tls = _action(result, "act-tls-certificate")
    assert service["status"] == "pruned"
    assert web["status"] == "pruned"
    assert web["status_reason"] == "required tool is not available: curl"
    assert tls["status"] == "pruned"
    assert tls["status_reason"] == "no TLS service in bounded Nmap facts"


def test_multiple_tls_endpoints_add_bounded_followup_actions() -> None:
    state = _state_after_nmap(
        [
            {"host": TARGET, "port": 443, "protocol": "tcp", "service": "https"},
            {"host": TARGET, "port": 8443, "protocol": "tcp", "service": "ssl/http"},
        ]
    )

    result = ReplanAgent(supported_tool_ids={"openssl"}).run(state)

    primary = _action(result, "act-tls-certificate")
    additional = _action(result, "act-tls-certificate-8443")
    assert (primary["target"], primary["port"]) == (TARGET, 443)
    assert (additional["target"], additional["port"]) == (TARGET, 8443)
    assert additional["depends_on"] == ["act-port-scan"]


def test_replan_is_idempotent_after_candidates_are_filled_or_pruned() -> None:
    state = _state_after_nmap(
        [{"host": TARGET, "port": 443, "protocol": "tcp", "service": "https"}]
    )
    first = ReplanAgent(supported_tool_ids={"openssl"}).run(state)

    second = ReplanAgent(supported_tool_ids={"openssl"}).run(first)

    assert len(second["dag_patch_proposals"]) == 1
    assert second["replan_skipped"] is True


def test_patch_scope_validation_allows_same_host_url_port_and_rejects_other_host() -> None:
    state = _state_after_nmap(
        [{"host": TARGET, "port": 8080, "protocol": "tcp", "service": "http"}]
    )
    allowed = {
        "type": "dag_patch_proposal",
        "truth_version_used": state["truth_version"],
        "patches": [
            {
                "op": "update_action_inputs",
                "action_id": "act-web-header-analysis",
                "inputs": {"url": f"http://{TARGET}:8080"},
            }
        ],
    }
    denied = deepcopy(allowed)
    denied["patches"][0]["inputs"]["url"] = "http://192.168.240.129:8080"

    assert validate_dag_patch_proposal(state, allowed).valid is True
    result = validate_dag_patch_proposal(state, denied)
    assert result.valid is False
    assert any("outside authorized scope" in error for error in result.errors)
