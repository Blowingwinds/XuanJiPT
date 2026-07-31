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
from agent_core.flow_cli import main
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
