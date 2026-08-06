from __future__ import annotations

import json
import os
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

from agent_core.evidence import EvidenceAuthorization, EvidenceBlobStore
from agent_core.flow.cli import build_flow_application, main
from agent_core.flow.models import FlowStatus, TaskStatus
from agent_core.flow.store import FlowStore
from knowledge_base.loaders import load_yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_ENV = "XUANJIPT_DOCKER_LIVE_TARGET"
ACK_ENV = "XUANJIPT_DOCKER_LIVE_ACK"
AGENT_ENDPOINT_ENV = "XUANJIPT_AGENT_ENDPOINT"
AGENT_PEER_ENV = "XUANJIPT_AGENT_EXPECTED_PEER"
AGENT_SECRET_ENV = "XUANJIPT_AGENT_SECRET_ENV"
AGENT_MODEL_ENV = "XUANJIPT_AGENT_MODEL"
AUTHORIZED_TARGET = "192.168.240.128"


def _authorized_target() -> str:
    target = str(os.environ.get(TARGET_ENV) or "").strip()
    acknowledged = str(os.environ.get(ACK_ENV) or "").strip()
    if not target:
        pytest.skip(f"{TARGET_ENV} is not configured")
    if acknowledged != target:
        pytest.skip(f"{ACK_ENV} must exactly match {TARGET_ENV}")
    if target != AUTHORIZED_TARGET:
        pytest.fail(f"docker_live target must be exactly {AUTHORIZED_TARGET}")
    address = ip_address(target)
    if not address.is_private or address.is_loopback or address.is_multicast:
        pytest.fail("docker_live target must be one private unicast IP address")
    return str(address)


def _agent_policy(tmp_path: Path) -> tuple[Path, str]:
    endpoint = str(os.environ.get(AGENT_ENDPOINT_ENV) or "").strip()
    expected_peer = str(os.environ.get(AGENT_PEER_ENV) or "").strip()
    secret_env = str(os.environ.get(AGENT_SECRET_ENV) or "").strip()
    model = str(os.environ.get(AGENT_MODEL_ENV) or "").strip()
    if not endpoint or not expected_peer or not secret_env or not model:
        pytest.skip(
            f"{AGENT_ENDPOINT_ENV}, {AGENT_PEER_ENV}, {AGENT_SECRET_ENV}, and {AGENT_MODEL_ENV} are required"
        )
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.hostname:
        pytest.fail("Agent endpoint must be an HTTPS URL with a hostname")
    if not os.environ.get(secret_env):
        pytest.skip(f"Agent secret environment variable {secret_env} is not configured")
    settings = {
        "agent": {
            "provider": "openai_compatible",
            "base_url_env": "XUANJIPT_AGENT_UNSET_BASE_URL",
            "model_env": "XUANJIPT_AGENT_UNSET_MODEL",
            "default_base_url": endpoint,
            "default_model": model,
            "temperature": 0,
            "max_output_tokens": 1200,
        }
    }
    try:
        peer_address = ip_address(expected_peer)
    except ValueError:
        pytest.fail("Agent expected peer must be an IP address")
    allow_private_addresses = []
    if (
        peer_address.is_private
        and not peer_address.is_loopback
        and not peer_address.is_link_local
        and not peer_address.is_multicast
        and not peer_address.is_reserved
        and not peer_address.is_unspecified
    ):
        allow_private_addresses = [str(peer_address)]
    policy_path = tmp_path / "agent-live-policy.yaml"
    policy_path.write_text(
        yaml.safe_dump(
            {
                "agent": {
                    "settings": settings,
                    "secret_env": secret_env,
                    "secret_ttl_seconds": 180,
                    "expected_peer": expected_peer,
                    "egress": {
                        "allowed_schemes": ["https"],
                        "allowed_urls": [endpoint.rstrip("/")],
                        "allow_proxy": False,
                        "allow_subdomains": False,
                        "require_stable_dns": True,
                        "require_peer_match": True,
                        "deny_private": True,
                        "allow_private_addresses": allow_private_addresses,
                    },
                }
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return policy_path, secret_env


def test_agent_policy_allows_only_explicit_rfc1918_peer(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XUANJIPT_AGENT_ENDPOINT", "https://agent.test/v1")
    monkeypatch.setenv("XUANJIPT_AGENT_EXPECTED_PEER", "10.2.101.110")
    monkeypatch.setenv("XUANJIPT_AGENT_SECRET_ENV", "TEST_AGENT_SECRET")
    monkeypatch.setenv("XUANJIPT_AGENT_MODEL", "fixture-model")
    monkeypatch.setenv("TEST_AGENT_SECRET", "fixture-secret")

    policy_path, _ = _agent_policy(tmp_path)
    policy = yaml.safe_load(policy_path.read_text(encoding="utf-8"))

    assert policy["agent"]["egress"]["allow_private_addresses"] == [
        "10.2.101.110"
    ]


@pytest.mark.agent_live
@pytest.mark.docker_live
def test_real_natural_language_cli_flow_finishes_and_cleans(tmp_path) -> None:
    target = _authorized_target()
    agent_policy_path, secret_env = _agent_policy(tmp_path)
    execution_policy_path = (
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_nmap_live.yaml"
    )
    db_path = tmp_path / "natural-language-live.sqlite"
    output: list[str] = []
    applications = []

    def factory(path, **kwargs):
        application = build_flow_application(path, **kwargs)
        applications.append(application)
        return application

    result_code = main(
        [
            "create",
            "--input",
            (
                f"对 {target} 执行非破坏性、test-only 的单主机暴露检查，"
                "只使用低风险能力，完成后生成报告并清理资源"
            ),
            "--scope",
            target,
            "--execution-policy",
            str(execution_policy_path),
            "--agent-policy",
            str(agent_policy_path),
            "--agent-secret-env",
            secret_env,
            "--planner",
            "single_host_nmap_replan",
            "--idempotency-key",
            "real-natural-language-cli-flow",
            "--db",
            str(db_path),
        ],
        application_factory=factory,
        output_func=output.append,
    )
    assert result_code == 0
    submission = json.loads(output[-1])
    flow_id = submission["flow_id"]

    status_output: list[str] = []
    assert main(
        ["status", "--flow-id", flow_id, "--db", str(db_path)],
        application_factory=factory,
        output_func=status_output.append,
    ) == 0
    status = json.loads(status_output[-1])
    assert status["flow"]["status"] == FlowStatus.FINISHED.value
    assert status["flow"]["authorized_scope"] == [target]

    event_output: list[str] = []
    assert main(
        [
            "events",
            "--flow-id",
            flow_id,
            "--after-sequence",
            "0",
            "--db",
            str(db_path),
        ],
        application_factory=factory,
        output_func=event_output.append,
    ) == 0
    events = [json.loads(line) for line in event_output]
    event_types = [event["event_type"] for event in events]
    assert "input.received" in event_types
    assert "input.analyzed" in event_types
    assert "task.finished" in event_types
    assert event_types[-1] == "flow.status_changed"

    store = FlowStore(db_path)
    evidence = EvidenceBlobStore(db_path.with_name(f"{db_path.stem}.evidence"), database_path=db_path)
    try:
        with store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            task = uow.tasks.list_for_flow(flow_id)[-1]
        assert flow.status is FlowStatus.FINISHED
        assert task.status is TaskStatus.FINISHED
        result_snapshot = dict(task.result_snapshot or {})
        assert result_snapshot.get("report_data", {}).get("scope") == [target]
        stage3 = dict(result_snapshot.get("stage3_state") or {})
        assert stage3.get("leases") == {}
        blackboard = json.dumps(stage3.get("target_blackboard") or {}, sort_keys=True)
        assert target in blackboard
        assert "<nmaprun" not in blackboard
        deltas = list((stage3.get("target_blackboard") or {}).get("blackboard_deltas") or [])
        nmap_delta = next(
            delta
            for delta in deltas
            if delta.get("source_operator_id") == "op_port_scan"
        )
        evidence_refs = list(nmap_delta.get("evidence_refs") or [])
        assert evidence_refs
        raw_stdout = evidence.get(
            evidence_refs[0],
            EvidenceAuthorization(
                flow_id=flow_id,
                task_id=task.id,
                action_ids=("act-port-scan",),
            ),
        )
        assert b"<nmaprun" in raw_stdout
        assert "secret://" not in json.dumps(result_snapshot, sort_keys=True)
        assert secret_env not in json.dumps(result_snapshot, sort_keys=True)
    finally:
        evidence.close()
        store.close()

    for application in applications:
        sandbox_service = application.worker.sandbox_service
        if sandbox_service is not None:
            assert sandbox_service.engine.managed_sandboxes() == ()
