from __future__ import annotations

from ipaddress import ip_address
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

import pytest

from agent_core.agent_backend import create_agent_send_from_settings
from agent_core.evidence import EvidenceAuthorization
from agent_core.flow_cli import AgentIntentAnalyzer, build_flow_application
from agent_core.flow_models import FlowStatus, TaskStatus
from agent_core.governance.secret_broker import SecretBroker
from agent_core.mvp_runner import build_single_host_nmap_replan_stage1_plan
from knowledge_base.loaders import load_yaml
from tool_library.network_policy import NetworkPolicy


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_ENV = "XUANJIPT_DOCKER_LIVE_TARGET"
ACK_ENV = "XUANJIPT_DOCKER_LIVE_ACK"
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


def _agent_send_factory_for(target: str):
    payload = {
        "intent_class": "penetration_test",
        "assessment_intent": "basic_security_assessment",
        "requires_target": False,
        "extracted_targets": [target],
        "constraints": {
            "allow_high_risk": False,
            "max_risk_level": "medium",
            "non_destructive": True,
        },
        "reason": "explicitly authorized single-host live test",
        "language": "en",
        "title": f"Controlled assessment of {target}",
        "scope_quality": "explicit",
    }

    issued_values: set[str] = set()

    def http_post(url, headers, request):
        assert url.endswith("/chat/completions")
        assert headers["Authorization"].removeprefix("Bearer ") in issued_values
        messages = list(request["messages"])
        assert messages
        if messages[-1]["role"] == "user":
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(payload),
                        }
                    }
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "system prompt accepted",
                    }
                }
            ]
        }

    def factory(identity):
        broker = SecretBroker()
        secret_value = token_urlsafe(24)
        issued_values.add(secret_value)
        grant = broker.issue(
            value=secret_value,
            ttl_seconds=30,
            flow_id=str(identity["flow_id"]),
            task_id=str(identity["task_id"]),
            action_id=str(identity["action_id"]),
            backend_id="agent",
            field="authorization",
        )
        return create_agent_send_from_settings(
            settings={
                "agent": {
                    "provider": "openai_compatible",
                    "api_key_ref": grant.ref.ref_id,
                    "base_url_env": "XUANJIPT_UNUSED_AGENT_BASE_URL",
                    "model_env": "XUANJIPT_UNUSED_AGENT_MODEL",
                    "default_base_url": "https://agent.test/v1",
                    "default_model": "test-model",
                }
            },
            http_post=http_post,
            secret_broker=broker,
            network_policy=NetworkPolicy(
                {
                    "allowed_schemes": ["https"],
                    "allowed_urls": ["https://agent.test/v1"],
                    "require_stable_dns": True,
                    "require_peer_match": True,
                },
                resolver=lambda host: ("93.184.216.34",),
            ),
            job_context={
                **identity,
                "authorized_scope": ("agent.test",),
                "expected_peer": "93.184.216.34",
            },
        )

    return factory


@pytest.mark.docker_live
def test_real_agent_intent_to_nmap_replan_report_is_single_host_scoped(tmp_path) -> None:
    target = _authorized_target()
    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_nmap_live.yaml"
    )
    analyzer = AgentIntentAnalyzer(agent_send_factory=_agent_send_factory_for(target))
    application = build_flow_application(
        tmp_path / "agent-live-flow.sqlite",
        analyzer=analyzer,
        execution_policy=policy,
        planner=build_single_host_nmap_replan_stage1_plan,
        worker_id="agent-docker-live-worker",
    )
    flow_id = ""
    try:
        submission = application.service.create_flow(
            f"Run a controlled non-destructive assessment of {target}",
            idempotency_key=f"agent-docker-live-{target}",
            authorized_scope=(target,),
        )
        flow_id = submission.flow_id
        with application.store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            task = uow.tasks.require(submission.task_id)
            events = uow.events.list(flow_id)

        assert flow.authorized_scope == (target,)
        assert flow.status is FlowStatus.FINISHED
        assert task.status is TaskStatus.FINISHED
        result = dict(task.result_snapshot or {})
        planned_actions = [
            action
            for tactic in result["stage1_plan"]["ptt_tree"]["tactics"]
            for technique in tactic["techniques"]
            for action in technique["actions"]
        ]
        assert planned_actions[0]["operator_id"] == "op_port_scan"
        stage3 = dict(result.get("stage3_state") or {})
        runtime_actions = [
            node
            for node in (stage3.get("ptt_dag") or {}).get("nodes", [])
            if node.get("level") == "Action"
        ]
        assert runtime_actions
        assert all(
            action.get("status") in {"success", "failed", "skipped", "pruned"}
            for action in runtime_actions
        )
        assert stage3.get("replan_skipped") is False
        assert stage3.get("dag_patch_proposals")
        assert result.get("report_data", {}).get("scope") == [target]
        assert target in str(result.get("report_data", {}).get("goal") or "")
        for action in runtime_actions:
            for value in (
                action.get("target"),
                action.get("host"),
                action.get("url"),
                (action.get("parameters") or {}).get("host"),
                (action.get("parameters") or {}).get("url"),
            ):
                if not isinstance(value, str) or not value:
                    continue
                host = urlsplit(value).hostname if "://" in value else value.split(":", 1)[0]
                assert host == target
        blackboard = dict(stage3.get("target_blackboard") or {})
        serialized_blackboard = json.dumps(blackboard, sort_keys=True)
        assert target in blackboard.get("targets", {})
        assert "<nmaprun" not in serialized_blackboard
        assert result.get("report_data", {}).get("status") in {
            "all_actions_terminal",
            "terminal_with_skips",
        }
        assert stage3.get("leases") == {}

        deltas = list(blackboard.get("blackboard_deltas") or [])
        nmap_delta = next(
            delta
            for delta in deltas
            if delta.get("source_operator_id") == "op_port_scan"
        )
        references = list(nmap_delta.get("evidence_refs") or [])
        assert references
        authorization = EvidenceAuthorization(
            flow_id=flow_id,
            task_id=task.id,
            action_ids=("act-port-scan",),
        )
        raw_stdout = application.evidence_store.get(references[0], authorization)
        assert b"<nmaprun" in raw_stdout
        assert any(event.event_type == "task.finished" for event in events)

        sandbox_service = application.worker.sandbox_service
        assert sandbox_service is not None
        assert sandbox_service.engine.managed_sandboxes() == ()
    finally:
        if flow_id and application.worker.sandbox_service is not None:
            application.worker.sandbox_service.remove(flow_id)
        application.close()
