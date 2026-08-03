"""Operational command-line interface for the durable Flow runtime."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Callable, Protocol

from ..agent_backend import create_agent_send_from_settings
from ..evidence import EvidenceBlobStore
from ..execution.job_store import ExecutionJobStore
from ..governance.sqlite_leases import SQLiteLeaseManager
from ..intent_analysis import build_intent_analysis_prompt
from ..orchestration.stage6_runtime import Stage6Runtime
from ..orchestration.stage4_runtime import build_policy_controlled_operator_runtime
from .checkpoint import FlowCheckpointManager
from .events import FlowEventBus, PersistentEventSink
from .input import NaturalLanguageInputAdapter
from .models import ApprovalDecision, new_id, public_serialize
from .recovery import FlowRecovery
from .service import FlowService
from .store import FlowStore
from .worker import FlowWorker


class CliUsageError(ValueError):
    pass


class ApplicationFactory(Protocol):
    def __call__(self, db_path: str | Path):
        ...


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CliUsageError(message)


class AgentIntentAnalyzer:
    """Lazily call the configured Agent backend for structured intent JSON."""

    def __init__(self, agent_send: Callable[[dict[str, str]], str] | None = None) -> None:
        self._agent_send = agent_send
        self._initialized = False

    def analyze(self, raw_text: str) -> dict[str, Any]:
        if self._agent_send is None:
            self._agent_send = create_agent_send_from_settings()
        prompt = build_intent_analysis_prompt(raw_text)
        if not self._initialized:
            self._agent_send(
                {"role": "system", "content": str(prompt["system_prompt"])}
            )
            self._initialized = True
        reply = self._agent_send(
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "instruction": "Return only one JSON object matching response_schema.",
                        "user_message": raw_text,
                        "response_schema": prompt["response_schema"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )
        payload = json.loads(_json_text(reply))
        if not isinstance(payload, dict):
            raise ValueError("intent Agent response must be a JSON object")
        return payload


@dataclass(slots=True)
class FlowApplication:
    store: FlowStore
    bus: FlowEventBus
    sink: PersistentEventSink
    checkpoint_manager: FlowCheckpointManager
    runtime: Stage6Runtime
    worker: FlowWorker
    service: FlowService
    recovery: FlowRecovery
    evidence_store: EvidenceBlobStore
    execution_jobs: ExecutionJobStore

    def close(self) -> None:
        self.bus.close()
        self.checkpoint_manager.close()
        self.store.close()
        self.evidence_store.close()


def build_flow_application(
    db_path: str | Path,
    *,
    checkpoint_path: str | Path | None = None,
    analyzer: Any | None = None,
    task_runner: Any | None = None,
    worker_id: str = "flow-cli-worker",
) -> FlowApplication:
    database = Path(db_path)
    checkpoints = Path(checkpoint_path) if checkpoint_path else database.with_name(
        f"{database.stem}.checkpoints.sqlite"
    )
    execution_database = database.with_name(f"{database.stem}.execution.sqlite")
    evidence_store = EvidenceBlobStore(
        database.with_name(f"{database.stem}.evidence"),
        database_path=database,
    )
    execution_jobs = ExecutionJobStore(
        database.with_name(f"{database.stem}.jobs.sqlite")
    )
    store = FlowStore(database)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    checkpoint_manager = FlowCheckpointManager(checkpoints)
    runtime = task_runner
    if runtime is None:
        operator_runtime = build_policy_controlled_operator_runtime(
            evidence_store=evidence_store
        )
        runtime = Stage6Runtime(
            checkpointer=checkpoint_manager.saver,
            event_sink=sink,
            lease_manager_factory=lambda identity: SQLiteLeaseManager(
                execution_database,
                namespace=str(identity.get("flow_id") or "unknown-flow"),
            ),
            operator_runtime=operator_runtime,
        )
    worker = FlowWorker(
        store,
        runtime,
        event_sink=sink,
        worker_id=worker_id,
        execution_jobs=execution_jobs,
    )
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(analyzer or AgentIntentAnalyzer()),
        event_sink=sink,
        task_handoff=worker,
    )
    worker.bind_service(service)
    recovery = FlowRecovery(
        store,
        checkpoint_manager,
        worker,
        event_sink=sink,
        execution_jobs=execution_jobs,
    )
    return FlowApplication(
        store=store,
        bus=bus,
        sink=sink,
        checkpoint_manager=checkpoint_manager,
        runtime=runtime,
        worker=worker,
        service=service,
        recovery=recovery,
        evidence_store=evidence_store,
        execution_jobs=execution_jobs,
    )


def main(
    argv: list[str] | None = None,
    *,
    application_factory: ApplicationFactory = build_flow_application,
    output_func: Callable[[str], None] = print,
) -> int:
    try:
        args = _parser().parse_args(argv)
    except CliUsageError as exc:
        _error(output_func, "usage_error", str(exc))
        return 2

    application = None
    try:
        application = application_factory(args.db)
        if args.command == "create":
            result = application.service.create_flow(
                args.input,
                idempotency_key=args.idempotency_key or new_id("cli-create"),
                default_provider=args.provider,
            )
            _write_json(output_func, result)
            return 0
        if args.command == "input":
            result = application.service.submit_input(
                args.flow_id,
                args.input,
                idempotency_key=args.idempotency_key or new_id("cli-input"),
            )
            _write_json(output_func, result)
            return 0
        if args.command == "status":
            _write_json(output_func, application.service.status(args.flow_id))
            return 0
        if args.command == "events":
            return _events(application, args, output_func)
        if args.command == "approve":
            truth_version, decisions = _read_decisions(Path(args.decisions))
            result = application.service.resolve_approval(
                args.flow_id,
                args.approval_id,
                decisions,
                truth_version=truth_version,
            )
            _write_json(output_func, result)
            return 0
        if args.command == "stop":
            _write_json(
                output_func,
                application.service.stop(args.flow_id, reason=args.reason),
            )
            return 0
        if args.command == "recover":
            report = application.recovery.recover()
            _write_json(output_func, report)
            return 2 if report.failed else 0
        raise CliUsageError(f"unsupported command: {args.command}")
    except (CliUsageError, ValueError) as exc:
        _error(output_func, "invalid_request", str(exc))
        return 2
    except KeyError as exc:
        _error(output_func, "not_found", str(exc))
        return 3
    except Exception as exc:
        _error(output_func, "runtime_error", str(exc))
        return 1
    finally:
        if application is not None:
            application.close()


def _parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        description="Operate durable natural-language XuanJiPT Flows."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="Create a Flow from natural language.")
    _db(create)
    create.add_argument("--input", required=True)
    create.add_argument("--idempotency-key")
    create.add_argument("--provider")

    submit = commands.add_parser("input", help="Append natural language to a Flow.")
    _db(submit)
    submit.add_argument("--flow-id", required=True)
    submit.add_argument("--input", required=True)
    submit.add_argument("--idempotency-key")

    status = commands.add_parser("status", help="Inspect redacted Flow status.")
    _db(status)
    status.add_argument("--flow-id", required=True)

    events = commands.add_parser("events", help="Replay or follow ordered events.")
    _db(events)
    events.add_argument("--flow-id", required=True)
    events.add_argument("--after-sequence", type=int, default=0)
    events.add_argument("--follow", action="store_true")
    events.add_argument("--max-events", type=int)
    events.add_argument("--follow-timeout", type=float)

    approve = commands.add_parser("approve", help="Resolve a typed approval request.")
    _db(approve)
    approve.add_argument("--flow-id", required=True)
    approve.add_argument("--approval-id", required=True)
    approve.add_argument("--decisions", required=True)

    stop = commands.add_parser("stop", help="Request cooperative Flow stop.")
    _db(stop)
    stop.add_argument("--flow-id", required=True)
    stop.add_argument("--reason", required=True)

    recover = commands.add_parser("recover", help="Reconcile state after restart.")
    _db(recover)
    return parser


def _db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", default="outputs/flow.sqlite")


def _events(application, args, output_func: Callable[[str], None]) -> int:
    if args.after_sequence < 0:
        raise CliUsageError("after-sequence must be non-negative")
    if args.max_events is not None and args.max_events <= 0:
        raise CliUsageError("max-events must be positive")
    delivered = 0
    if not args.follow:
        for event in application.store.read_events(
            args.flow_id,
            after_sequence=args.after_sequence,
            limit=args.max_events,
        ):
            _write_json(output_func, event)
        return 0

    with application.bus.subscribe(
        args.flow_id,
        after_sequence=args.after_sequence,
    ) as subscription:
        while args.max_events is None or delivered < args.max_events:
            try:
                event = subscription.get(timeout=args.follow_timeout)
            except TimeoutError:
                if args.follow_timeout is not None:
                    break
                continue
            _write_json(output_func, event)
            delivered += 1
    return 0


def _read_decisions(path: Path) -> tuple[int, list[ApprovalDecision]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise CliUsageError("approval decisions JSON must be an object")
    truth_version = payload.get("truth_version")
    values = payload.get("decisions")
    if not isinstance(truth_version, int) or truth_version < 0:
        raise CliUsageError("approval truth_version must be a non-negative integer")
    if not isinstance(values, list):
        raise CliUsageError("approval decisions must be an array")
    try:
        decisions = [ApprovalDecision(**dict(item)) for item in values]
    except (TypeError, ValueError) as exc:
        raise CliUsageError("approval decision entry is invalid") from exc
    return truth_version, decisions


def _write_json(output_func: Callable[[str], None], value: Any) -> None:
    output_func(
        json.dumps(
            public_serialize(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _error(output_func: Callable[[str], None], code: str, message: str) -> None:
    _write_json(output_func, {"error": {"code": code, "message": message}})


def _json_text(reply: str) -> str:
    text = str(reply).strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1])
    return text


if __name__ == "__main__":
    raise SystemExit(main())
