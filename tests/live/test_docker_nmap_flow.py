from __future__ import annotations

from ipaddress import ip_address
import json
import os
from pathlib import Path

import pytest

from agent_core.evidence import EvidenceAuthorization
from agent_core.flow_cli import build_flow_application
from agent_core.flow_models import FlowStatus, TaskStatus
from knowledge_base.loaders import load_yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_ENV = "XUANJIPT_DOCKER_LIVE_TARGET"
ACK_ENV = "XUANJIPT_DOCKER_LIVE_ACK"
AUTHORIZED_TARGET = "192.168.240.128"


class ScopedAnalyzer:
    def __init__(self, target: str) -> None:
        self.target = target

    def analyze(self, raw_text: str) -> dict:
        return {
            "intent_class": "penetration_test",
            "assessment_intent": "basic_security_assessment",
            "requires_target": False,
            "extracted_targets": [self.target],
            "constraints": {
                "allow_high_risk": False,
                "max_risk_level": "medium",
                "non_destructive": True,
            },
            "reason": "explicitly authorized single-host Docker live test",
            "language": "en",
            "title": f"Controlled assessment of {self.target}",
            "scope_quality": "explicit",
        }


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


@pytest.mark.docker_live
def test_owned_host_nmap_flow_is_scoped_evidenced_and_cleaned(tmp_path) -> None:
    target = _authorized_target()
    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_nmap_live.yaml"
    )
    application = build_flow_application(
        tmp_path / "live-flow.sqlite",
        analyzer=ScopedAnalyzer(target),
        execution_policy=policy,
        worker_id="docker-live-worker",
    )
    flow_id = ""
    try:
        submission = application.service.create_flow(
            f"Run a controlled, non-destructive assessment of {target}",
            idempotency_key=f"docker-live-{target}",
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
        stage3 = dict(result.get("stage3_state") or {})
        blackboard = dict(stage3.get("target_blackboard") or {})
        serialized_blackboard = json.dumps(blackboard, sort_keys=True)
        assert target in blackboard.get("targets", {})
        assert "<nmaprun" not in serialized_blackboard
        assert "Nmap scan report" not in serialized_blackboard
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
        metadata = application.evidence_store.metadata(
            references[0], authorization
        )
        raw_stdout = application.evidence_store.get(
            references[0], authorization
        )
        assert metadata["flow_id"] == flow_id
        assert metadata["task_id"] == task.id
        assert metadata["action_id"] == "act-port-scan"
        assert metadata["stream_name"] == "stdout"
        assert b"<nmaprun" in raw_stdout
        assert any(event.event_type == "task.finished" for event in events)

        sandbox_service = application.worker.sandbox_service
        assert sandbox_service is not None
        assert sandbox_service.engine.managed_sandboxes() == ()
        print(
            json.dumps(
                {
                    "event_count": len(events),
                    "evidence_refs": references,
                    "flow_id": flow_id,
                    "open_ports": (
                        blackboard["targets"][target].get("facts", {}).get(
                            "open_ports", []
                        )
                    ),
                    "target": target,
                    "terminal_status": result.get("terminal_status"),
                },
                sort_keys=True,
            )
        )
    finally:
        if flow_id and application.worker.sandbox_service is not None:
            application.worker.sandbox_service.remove(flow_id)
        application.close()
