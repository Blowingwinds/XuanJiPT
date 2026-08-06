from __future__ import annotations

import json

import pytest

from agent_core.chat import run_interactive_chat
from agent_core.flow_events import FlowEventBus, PersistentEventSink
from agent_core.flow_input import NaturalLanguageInputAdapter
from agent_core.flow_models import FlowSubmission, RecoveryReport
from agent_core.flow_recovery import FlowRecovery
from agent_core.flow_service import FlowService
from agent_core.flow_store import FlowStore
from agent_core.flow_cli import AgentIntentAnalyzer, build_flow_application, main
from agent_core import stage6_cli


class Analyzer:
    def analyze(self, raw_text: str) -> dict:
        return {
            "intent_class": "penetration_test",
            "assessment_intent": "web_security_assessment",
            "requires_target": False,
            "extracted_targets": ["example.test"],
            "constraints": {"api_token": "top-secret"},
            "reason": "explicit target",
            "language": "en",
            "title": "Assessment of example.test",
            "scope_quality": "explicit",
        }


class NoopHandoff:
    def start_task(self, request) -> None:
        return None

    def inspect(self, thread_id: str) -> dict:
        return {}

    def resume_task(self, context, decisions) -> None:
        return None

    def run_task(self, task_id: str):
        return None


class Checkpoints:
    def inspect(self, thread_id: str):
        return {"thread_id": thread_id}


def test_agent_intent_context_factory_receives_execution_identity() -> None:
    payload = {
        "intent_class": "penetration_test",
        "assessment_intent": "basic_security_assessment",
        "requires_target": False,
        "extracted_targets": ["192.168.240.128"],
        "constraints": {"non_destructive": True},
        "reason": "explicit target",
        "language": "en",
        "title": "Single host assessment",
        "scope_quality": "explicit",
    }
    identities: list[dict[str, str]] = []

    def factory(identity: dict[str, str]):
        identities.append(dict(identity))

        def send(message: dict[str, str]) -> str:
            return "system prompt accepted" if message["role"] == "system" else json.dumps(payload)

        return send

    analyzer = AgentIntentAnalyzer(agent_send_factory=factory)
    result = analyzer.analyze_with_context(
        "Assess 192.168.240.128",
        flow_id="flow-001",
        task_id="task-001",
        action_id="intent-analysis",
    )

    assert result == payload
    assert identities == [{
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "intent-analysis",
    }]


def test_input_adapter_uses_identity_bound_agent_analysis() -> None:
    payload = {
        "intent_class": "penetration_test",
        "assessment_intent": "basic_security_assessment",
        "requires_target": False,
        "extracted_targets": ["192.168.240.128"],
        "constraints": {},
        "reason": "explicit target",
        "language": "en",
        "title": "Single host assessment",
        "scope_quality": "explicit",
    }
    identities: list[dict[str, str]] = []

    def factory(identity: dict[str, str]):
        identities.append(dict(identity))

        def send(message: dict[str, str]) -> str:
            return "system prompt accepted" if message["role"] == "system" else json.dumps(payload)

        return send

    result = NaturalLanguageInputAdapter(
        AgentIntentAnalyzer(agent_send_factory=factory)
    ).analyze(
        "Assess 192.168.240.128",
        flow_id="flow-001",
        input_id="input-001",
        task_id="task-001",
        thread_id="thread-001",
    )

    assert result.task_request is not None
    assert identities == [{
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "intent-analysis",
    }]


class Application:
    def __init__(self, db_path) -> None:
        self.store = FlowStore(db_path)
        self.bus = FlowEventBus(self.store)
        self.sink = PersistentEventSink(self.store, self.bus)
        self.handoff = NoopHandoff()
        self.service = FlowService(
            self.store,
            NaturalLanguageInputAdapter(Analyzer()),
            event_sink=self.sink,
            task_handoff=self.handoff,
        )
        self.recovery = FlowRecovery(
            self.store,
            Checkpoints(),
            self.handoff,
            event_sink=self.sink,
        )

    def close(self) -> None:
        self.bus.close()
        self.store.close()


def test_build_flow_application_injects_explicit_planner(tmp_path) -> None:
    planner = lambda request: {
        "type": "ptt_plan",
        "planning_request": request,
        "ptt_tree": {"route_id": "route_basic_exposure_assessment", "tactics": []},
    }
    application = build_flow_application(tmp_path / "planner.sqlite", planner=planner)
    try:
        assert application.runtime.planner is planner
    finally:
        application.close()


def test_build_flow_application_wires_scoped_agent_secret_and_egress(tmp_path) -> None:
    calls: list[tuple[str, dict[str, str], dict[str, object]]] = []
    payload = {
        "intent_class": "penetration_test",
        "assessment_intent": "basic_security_assessment",
        "requires_target": False,
        "extracted_targets": ["192.168.240.128"],
        "constraints": {"non_destructive": True},
        "reason": "explicit target",
        "language": "en",
        "title": "Single host assessment",
        "scope_quality": "explicit",
    }

    def http_post(url, headers, request):
        calls.append((url, headers, request))
        if request["messages"][-1]["role"] == "user":
            return {"choices": [{"message": {"content": json.dumps(payload)}}]}
        return {"choices": [{"message": {"content": "system prompt accepted"}}]}

    application = build_flow_application(
        tmp_path / "agent-policy.sqlite",
        agent_policy={
            "settings": {
                "agent": {
                    "provider": "openai_compatible",
                    "base_url_env": "XUANJIPT_UNUSED_AGENT_BASE_URL",
                    "model_env": "XUANJIPT_UNUSED_AGENT_MODEL",
                    "default_base_url": "https://agent.test/v1",
                    "default_model": "fixture-model",
                }
            },
            "secret_ttl_seconds": 30,
            "expected_peer": "93.184.216.34",
            "egress": {
                "allowed_schemes": ["https"],
                "allowed_urls": ["https://agent.test/v1"],
                "require_stable_dns": True,
                "require_peer_match": True,
            },
        },
        agent_secret_provider=lambda: "opaque-test-secret-source",
        agent_http_post=http_post,
        agent_resolver=lambda host: ("93.184.216.34",),
    )
    try:
        analyzer = application.service.input_adapter.analyzer
        result = analyzer.analyze_with_context(
            "Assess 192.168.240.128",
            flow_id="flow-001",
            task_id="task-001",
            action_id="intent-analysis",
        )
        assert result == payload
        assert calls[0][1]["Authorization"] == "Bearer opaque-test-secret-source"
        serialized = json.dumps(calls[0][2], sort_keys=True)
        assert "opaque-test-secret-source" not in serialized
    finally:
        application.close()


def test_cli_forwards_explicit_agent_policy_and_secret_env(tmp_path) -> None:
    captured: dict[str, object] = {}

    def factory(path, **kwargs):
        captured.update(kwargs)
        return Application(path)

    policy_path = tmp_path / "agent-policy.yaml"
    policy_path.write_text("policy_id: agent-live-test\n", encoding="utf-8")
    output: list[str] = []

    assert main(
        [
            "recover",
            "--db",
            str(tmp_path / "flow.sqlite"),
            "--agent-policy",
            str(policy_path),
            "--agent-secret-env",
            "XUANJIPT_AGENT_SECRET",
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    assert captured["agent_policy"] == {"policy_id": "agent-live-test"}
    assert captured["agent_secret_env"] == "XUANJIPT_AGENT_SECRET"


def test_cli_forwards_live_policy_and_single_host_planner(tmp_path) -> None:
    captured: dict[str, object] = {}

    def factory(path, **kwargs):
        captured.update(kwargs)
        return Application(path)

    policy_path = tmp_path / "live-policy.yaml"
    policy_path.write_text("policy_id: live-test\n", encoding="utf-8")
    output: list[str] = []

    assert main(
        [
            "recover",
            "--db",
            str(tmp_path / "flow.sqlite"),
            "--execution-policy",
            str(policy_path),
            "--planner",
            "single_host_nmap",
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    assert captured["execution_policy"] == {"policy_id": "live-test"}
    assert getattr(captured["planner"], "__name__", "") == (
        "build_single_host_nmap_stage1_plan"
    )


def test_cli_create_binds_explicit_single_host_scope(tmp_path) -> None:
    output: list[str] = []
    factory = lambda path: Application(path)
    db_path = tmp_path / "scoped-flow.sqlite"

    assert main(
        [
            "create",
            "--input",
            "Assess 192.168.240.128",
            "--scope",
            "192.168.240.128",
            "--db",
            str(db_path),
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    created = json.loads(output.pop())
    assert main(
        ["status", "--flow-id", created["flow_id"], "--db", str(db_path)],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    status = json.loads(output.pop())
    assert status["flow"]["authorized_scope"] == ["192.168.240.128"]


def test_cli_natural_language_create_input_status_and_ordered_follow(tmp_path) -> None:
    db_path = tmp_path / "flow.sqlite"
    output: list[str] = []
    factory = lambda path: Application(path)

    assert main(
        [
            "create",
            "--input",
            "Assess example.test using top-secret",
            "--db",
            str(db_path),
            "--idempotency-key",
            "cli-create",
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    created = json.loads(output.pop())
    flow_id = created["flow_id"]

    assert main(
        [
            "input",
            "--flow-id",
            flow_id,
            "--input",
            "Review login",
            "--db",
            str(db_path),
            "--idempotency-key",
            "cli-input",
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    queued = json.loads(output.pop())
    assert queued["status"] == "running"

    assert main(
        ["status", "--flow-id", flow_id, "--db", str(db_path)],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    status_line = output.pop()
    assert "top-secret" not in status_line
    assert json.loads(status_line)["flow"]["id"] == flow_id

    assert main(
        [
            "events",
            "--flow-id",
            flow_id,
            "--after-sequence",
            "0",
            "--follow",
            "--max-events",
            "4",
            "--db",
            str(db_path),
        ],
        application_factory=factory,
        output_func=output.append,
    ) == 0
    events = [json.loads(line) for line in output]
    assert len(events) == 4
    assert [event["sequence"] for event in events] == sorted(
        event["sequence"] for event in events
    )
    assert events[0]["event_type"] == "flow.created"


def test_cli_approve_requires_typed_decision_file(tmp_path) -> None:
    output: list[str] = []

    assert main(
        [
            "approve",
            "--flow-id",
            "flow-001",
            "--approval-id",
            "approval-001",
            "--db",
            str(tmp_path / "flow.sqlite"),
        ],
        application_factory=lambda path: Application(path),
        output_func=output.append,
    ) == 2
    error = json.loads(output[-1])["error"]
    assert error["code"] == "usage_error"
    assert "decisions" in error["message"]


def test_cli_recover_returns_nonzero_when_records_fail(tmp_path) -> None:
    class FailedRecovery:
        def recover(self):
            return RecoveryReport(failed=("task-001",))

    class FailedApplication(Application):
        def __init__(self, db_path) -> None:
            super().__init__(db_path)
            self.recovery = FailedRecovery()

    output: list[str] = []
    code = main(
        ["recover", "--db", str(tmp_path / "flow.sqlite")],
        application_factory=lambda path: FailedApplication(path),
        output_func=output.append,
    )

    assert code == 2
    assert json.loads(output[-1])["failed"] == ["task-001"]


def test_interactive_flow_chat_reuses_one_flow() -> None:
    class ChatService:
        def __init__(self) -> None:
            self.created = []
            self.submitted = []

        def create_flow(self, raw_text, *, idempotency_key):
            self.created.append(raw_text)
            return FlowSubmission(
                flow_id="flow-chat",
                task_id="task-001",
                status="running",
                accepted_input_id="input-001",
                last_committed_event_sequence=2,
            )

        def submit_input(self, flow_id, raw_text, *, idempotency_key):
            self.submitted.append((flow_id, raw_text))
            return FlowSubmission(
                flow_id=flow_id,
                status="running",
                accepted_input_id="input-002",
                last_committed_event_sequence=3,
            )

    service = ChatService()
    messages = iter(["Assess example.test", "Review login", "exit"])
    output: list[str] = []

    run_interactive_chat(
        input_func=lambda prompt: next(messages),
        output_func=output.append,
        flow_service=service,
    )

    assert service.created == ["Assess example.test"]
    assert service.submitted == [("flow-chat", "Review login")]
    assert any("flow-chat" in line for line in output)


def test_legacy_stage6_cli_help_remains_available(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        stage6_cli.main(["--help"])

    assert exc_info.value.code == 0
    assert "legacy" in capsys.readouterr().out.casefold()
