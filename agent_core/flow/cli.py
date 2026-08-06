"""Operational command-line interface for the durable Flow runtime."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol
from urllib.parse import urlsplit

from knowledge_base.loaders import load_yaml
from tool_library.backends import DockerEngine, DockerSdkEngine

from ..agent_backend import HttpPost, create_agent_send_from_settings, load_agent_secret_value
from ..evidence import EvidenceBlobStore
from ..execution.sandbox_service import FlowSandboxService
from ..execution.job_store import ExecutionJobStore
from ..governance.secret_broker import SecretBroker
from ..governance.sqlite_leases import SQLiteLeaseManager
from ..intent_analysis import build_intent_analysis_prompt
from ..mvp_runner import (
    build_single_host_nmap_replan_stage1_plan,
    build_single_host_nmap_stage1_plan,
)
from ..orchestration.stage6_runtime import Stage6Runtime
from ..orchestration.stage4_runtime import (
    build_docker_operator_runtime,
    build_policy_controlled_operator_runtime,
)
from tool_library.network_policy import NetworkPolicy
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

    def __init__(
        self,
        agent_send: Callable[[dict[str, str]], str] | None = None,
        *,
        agent_send_factory: Callable[[dict[str, str]], Callable[[dict[str, str]], str]]
        | None = None,
    ) -> None:
        if agent_send is not None and agent_send_factory is not None:
            raise ValueError("agent_send and agent_send_factory are mutually exclusive")
        self._agent_send = agent_send
        self._agent_send_factory = agent_send_factory
        self._initialized = False

    def analyze(self, raw_text: str) -> dict[str, Any]:
        return self._analyze(raw_text)

    def analyze_with_context(
        self,
        raw_text: str,
        *,
        flow_id: str,
        task_id: str,
        action_id: str,
    ) -> dict[str, Any]:
        if self._agent_send_factory is not None:
            self._agent_send = self._agent_send_factory(
                {
                    "flow_id": str(flow_id),
                    "task_id": str(task_id),
                    "action_id": str(action_id),
                }
            )
            self._initialized = False
        return self._analyze(raw_text)

    def _analyze(self, raw_text: str) -> dict[str, Any]:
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
    execution_policy: dict[str, Any] | None = None,
    docker_engine: DockerEngine | None = None,
    planner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    agent_policy: Mapping[str, Any] | None = None,
    agent_secret_provider: Callable[[], str] | None = None,
    agent_secret_env: str | None = None,
    agent_secret_broker: SecretBroker | None = None,
    agent_http_post: HttpPost | None = None,
    agent_resolver: Callable[[str], Iterable[str]] | None = None,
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
    sandbox_service = None
    if runtime is None:
        policy = execution_policy or load_yaml(
            "knowledge_base/policies/execution_policy.yaml"
        )
        container_policy = policy.get("container") or {}
        if bool(container_policy.get("enabled", False)):
            engine = docker_engine or DockerSdkEngine(
                network_mode=str(container_policy.get("network_mode") or "bridge"),
                memory_limit=str(container_policy.get("memory_limit") or "1g"),
                nano_cpus=int(
                    container_policy.get("nano_cpus", 1_000_000_000)
                ),
                pids_limit=int(container_policy.get("pids_limit", 256)),
                user=(
                    str(container_policy["user"])
                    if container_policy.get("user")
                    else None
                ),
            )
            operator_runtime = build_docker_operator_runtime(
                engine=engine,
                execution_policy=policy,
                evidence_store=evidence_store,
                flow_store=store,
                event_sink=sink,
            )
            sandbox_service = FlowSandboxService(
                engine=engine,
                image=str(container_policy.get("image") or ""),
                profile=str(
                    container_policy.get("sandbox_profile") or "network_read"
                ),
            )
        else:
            operator_runtime = build_policy_controlled_operator_runtime(
                execution_policy=policy,
                evidence_store=evidence_store,
                flow_store=store,
                event_sink=sink,
            )
        runtime_kwargs: dict[str, Any] = {
            "checkpointer": checkpoint_manager.saver,
            "event_sink": sink,
            "lease_manager_factory": lambda identity: SQLiteLeaseManager(
                execution_database,
                namespace=str(identity.get("flow_id") or "unknown-flow"),
            ),
            "operator_runtime": operator_runtime,
        }
        if planner is not None:
            runtime_kwargs["planner"] = planner
        runtime = Stage6Runtime(**runtime_kwargs)
    worker = FlowWorker(
        store,
        runtime,
        event_sink=sink,
        worker_id=worker_id,
        execution_jobs=execution_jobs,
        sandbox_service=sandbox_service,
    )
    configured_analyzer = analyzer
    if configured_analyzer is None and agent_policy is not None:
        configured_analyzer = build_agent_intent_analyzer(
            agent_policy,
            secret_provider=agent_secret_provider,
            secret_env=agent_secret_env,
            secret_broker=agent_secret_broker,
            http_post=agent_http_post,
            resolver=agent_resolver,
        )
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(configured_analyzer or AgentIntentAnalyzer()),
        event_sink=sink,
        task_handoff=worker,
        sandbox_service=sandbox_service,
    )
    worker.bind_service(service)
    recovery = FlowRecovery(
        store,
        checkpoint_manager,
        worker,
        event_sink=sink,
        execution_jobs=execution_jobs,
        sandbox_service=sandbox_service,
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


def build_agent_intent_analyzer(
    agent_policy: Mapping[str, Any],
    *,
    secret_provider: Callable[[], str] | None = None,
    secret_env: str | None = None,
    secret_broker: SecretBroker | None = None,
    http_post: HttpPost | None = None,
    resolver: Callable[[str], Iterable[str]] | None = None,
) -> AgentIntentAnalyzer:
    """Build an identity-bound Agent analyzer for an explicit test policy."""
    config = dict(agent_policy.get("agent") or agent_policy)
    secret_env = secret_env or str(config.get("secret_env") or "").strip() or None
    egress = dict(config.get("egress") or {})
    allowed_urls = tuple(str(value) for value in egress.get("allowed_urls") or ())
    if not allowed_urls:
        raise ValueError("agent policy must declare egress.allowed_urls")
    if secret_provider is None:
        if not secret_env:
            raise ValueError("agent secret provider or secret env is required")
        secret_provider = lambda: load_agent_secret_value(secret_env)
    broker = secret_broker or SecretBroker()
    settings = deepcopy(config.get("settings") or load_yaml("knowledge_base/policies/settings.yaml"))
    if "agent" not in settings:
        settings = {"agent": settings}
    agent_settings = dict(settings.get("agent") or {})
    ttl_seconds = int(config.get("secret_ttl_seconds", 120))
    expected_peer = config.get("expected_peer")
    authorized_scope = tuple(
        str(value)
        for value in (config.get("authorized_scope") or _agent_hosts(allowed_urls))
    )

    def factory(identity: dict[str, str]):
        value = str(secret_provider() or "")
        if not value:
            raise ValueError("agent secret source is empty")
        grant = broker.issue(
            value=value,
            ttl_seconds=ttl_seconds,
            flow_id=str(identity["flow_id"]),
            task_id=str(identity["task_id"]),
            action_id=str(identity["action_id"]),
            backend_id="agent",
            field="authorization",
        )
        bound_settings = deepcopy(settings)
        bound_agent = dict(agent_settings)
        bound_agent.pop("api_key", None)
        bound_agent["api_key_ref"] = grant.ref.ref_id
        bound_settings["agent"] = bound_agent
        return create_agent_send_from_settings(
            settings=bound_settings,
            http_post=http_post,
            secret_broker=broker,
            network_policy=NetworkPolicy(egress, resolver=resolver),
            job_context={
                **identity,
                "authorized_scope": authorized_scope,
                "expected_peer": expected_peer,
            },
        )

    return AgentIntentAnalyzer(agent_send_factory=factory)


def _agent_hosts(allowed_urls: Iterable[str]) -> tuple[str, ...]:
    hosts: list[str] = []
    for value in allowed_urls:
        parsed = urlsplit(str(value))
        if parsed.hostname:
            hosts.append(parsed.hostname)
    return tuple(dict.fromkeys(hosts))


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
        application_kwargs: dict[str, Any] = {}
        execution_policy_path = getattr(args, "execution_policy", None)
        if execution_policy_path:
            application_kwargs["execution_policy"] = load_yaml(execution_policy_path)
        agent_policy_path = getattr(args, "agent_policy", None)
        if agent_policy_path:
            application_kwargs["agent_policy"] = load_yaml(agent_policy_path)
        agent_secret_env = getattr(args, "agent_secret_env", None)
        if agent_secret_env:
            application_kwargs["agent_secret_env"] = agent_secret_env
        planner_name = getattr(args, "planner", None)
        if planner_name == "single_host_nmap":
            application_kwargs["planner"] = build_single_host_nmap_stage1_plan
        elif planner_name == "single_host_nmap_replan":
            application_kwargs["planner"] = build_single_host_nmap_replan_stage1_plan
        application = (
            application_factory(args.db, **application_kwargs)
            if application_kwargs
            else application_factory(args.db)
        )
        if args.command == "create":
            authorized_scope = (
                (args.scope,) if getattr(args, "scope", None) else None
            )
            result = application.service.create_flow(
                args.input,
                idempotency_key=args.idempotency_key or new_id("cli-create"),
                default_provider=args.provider,
                authorized_scope=authorized_scope,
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
    create.add_argument(
        "--scope",
        help="Pre-authorize one exact target before Agent intent analysis.",
    )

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
    parser.add_argument(
        "--execution-policy",
        help="Explicit policy YAML for a controlled deployment or live test.",
    )
    parser.add_argument(
        "--planner",
        choices=("single_host_nmap", "single_host_nmap_replan"),
        help="Explicit constrained planner for a controlled live test.",
    )
    parser.add_argument(
        "--agent-policy",
        help="Explicit Agent endpoint, egress, and secret-source policy.",
    )
    parser.add_argument(
        "--agent-secret-env",
        help="Environment variable containing the Agent secret source; it is issued into SecretBroker and never persisted.",
    )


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
