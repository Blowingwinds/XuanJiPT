"""Domain values and explicit state transitions for the durable Flow runtime."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import datetime, timezone
from enum import Enum, StrEnum
from typing import Any, Mapping
from uuid import uuid4


REDACTED = "[REDACTED]"
SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "credential",
    "authorization",
)


class FlowStatus(StrEnum):
    CREATED = "created"
    WAITING_USER = "waiting_user"
    WAITING_INPUT = "waiting_input"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FINISHED = "finished"
    FAILED = "failed"


class InputType(StrEnum):
    TASK_REQUEST = "task_request"
    QUESTION_ANSWER = "question_answer"
    SCOPE_AMENDMENT = "scope_amendment"
    SYSTEM = "system"


class InputStatus(StrEnum):
    RECEIVED = "received"
    ANALYZING = "analyzing"
    QUEUED = "queued"
    ACCEPTED = "accepted"
    ANSWERED = "answered"
    REJECTED = "rejected"
    PROCESSING = "processing"
    FAILED = "failed"


class TaskStatus(StrEnum):
    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_INPUT = "waiting_input"
    WAITING_APPROVAL = "waiting_approval"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FINISHED = "finished"
    FAILED = "failed"


class FlowToolOperation(StrEnum):
    GET_STATUS = "get_flow_status"
    STOP = "stop_flow"
    SUBMIT_INPUT = "submit_flow_input"
    PATCH_SUBTASKS = "patch_flow_subtasks"
    WAIT_COMPLETION = "wait_flow_completion"


class QuestionKind(StrEnum):
    SCOPE_REQUIRED = "scope_required"
    SCOPE_EXPANSION_CONFIRMATION = "scope_expansion_confirmation"
    TASK_CLARIFICATION = "task_clarification"
    RUNTIME_QUESTION = "runtime_question"


class QuestionStatus(StrEnum):
    PENDING = "pending"
    ANSWERED = "answered"
    CANCELLED = "cancelled"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


FLOW_TRANSITIONS: Mapping[FlowStatus, frozenset[FlowStatus]] = {
    FlowStatus.CREATED: frozenset(
        {
            FlowStatus.WAITING_USER,
            FlowStatus.WAITING_INPUT,
            FlowStatus.RUNNING,
            FlowStatus.STOPPED,
            FlowStatus.FAILED,
        }
    ),
    FlowStatus.WAITING_USER: frozenset(
        {
            FlowStatus.WAITING_INPUT,
            FlowStatus.RUNNING,
            FlowStatus.STOPPING,
            FlowStatus.STOPPED,
            FlowStatus.FAILED,
        }
    ),
    FlowStatus.WAITING_INPUT: frozenset(
        {
            FlowStatus.RUNNING,
            FlowStatus.STOPPING,
            FlowStatus.STOPPED,
            FlowStatus.FINISHED,
            FlowStatus.FAILED,
        }
    ),
    FlowStatus.RUNNING: frozenset(
        {
            FlowStatus.WAITING_USER,
            FlowStatus.WAITING_INPUT,
            FlowStatus.WAITING_APPROVAL,
            FlowStatus.STOPPING,
            FlowStatus.FINISHED,
            FlowStatus.FAILED,
        }
    ),
    FlowStatus.WAITING_APPROVAL: frozenset(
        {
            FlowStatus.RUNNING,
            FlowStatus.WAITING_INPUT,
            FlowStatus.STOPPING,
            FlowStatus.STOPPED,
            FlowStatus.FAILED,
        }
    ),
    FlowStatus.STOPPING: frozenset({FlowStatus.STOPPED, FlowStatus.FAILED}),
    FlowStatus.STOPPED: frozenset(),
    FlowStatus.FINISHED: frozenset(),
    FlowStatus.FAILED: frozenset(),
}


TASK_TRANSITIONS: Mapping[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.CREATED: frozenset(
        {TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.STOPPED, TaskStatus.FAILED}
    ),
    TaskStatus.QUEUED: frozenset(
        {TaskStatus.RUNNING, TaskStatus.STOPPING, TaskStatus.STOPPED, TaskStatus.FAILED}
    ),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.WAITING_INPUT,
            TaskStatus.WAITING_APPROVAL,
            TaskStatus.STOPPING,
            TaskStatus.FINISHED,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.WAITING_INPUT: frozenset(
        {TaskStatus.RUNNING, TaskStatus.STOPPING, TaskStatus.STOPPED, TaskStatus.FAILED}
    ),
    TaskStatus.WAITING_APPROVAL: frozenset(
        {TaskStatus.RUNNING, TaskStatus.STOPPING, TaskStatus.STOPPED, TaskStatus.FAILED}
    ),
    TaskStatus.STOPPING: frozenset({TaskStatus.STOPPED, TaskStatus.FAILED}),
    TaskStatus.STOPPED: frozenset(),
    TaskStatus.FINISHED: frozenset(),
    TaskStatus.FAILED: frozenset(),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    _require_text(prefix, "prefix")
    return f"{prefix}-{uuid4().hex}"


@dataclass(frozen=True, slots=True)
class Flow:
    id: str
    title: str
    language: str = "und"
    status: FlowStatus = FlowStatus.CREATED
    default_provider: str | None = None
    active_task_id: str | None = None
    authorized_scope: tuple[str, ...] = ()
    memory_version: int = 0
    context_summary: str = ""
    last_event_sequence: int = 0
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    finished_at: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.id, "flow_id")
        _require_text(self.title, "title")
        _coerce_enum(self, "status", FlowStatus)
        object.__setattr__(self, "authorized_scope", _text_tuple(self.authorized_scope))
        _require_non_negative(self.memory_version, "memory_version")
        _require_non_negative(self.last_event_sequence, "last_event_sequence")
        _require_utc(self.created_at, "created_at")
        _require_utc(self.updated_at, "updated_at")
        _require_optional_utc(self.finished_at, "finished_at")
        _require_not_before(self.updated_at, self.created_at, "updated_at")


@dataclass(frozen=True, slots=True)
class FlowInput:
    id: str
    flow_id: str
    input_type: InputType
    raw_text: str
    status: InputStatus
    idempotency_key: str
    task_id: str | None = None
    question_id: str | None = None
    normalized_intent: dict[str, Any] | None = None
    resource_ids: tuple[str, ...] = ()
    queue_sequence: int = 0
    error_code: str = ""
    created_at: str = field(default_factory=utc_now)
    processed_at: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.id, "input_id")
        _require_text(self.flow_id, "flow_id")
        _require_text(self.raw_text, "raw_text")
        _require_text(self.idempotency_key, "idempotency_key")
        _coerce_enum(self, "input_type", InputType)
        _coerce_enum(self, "status", InputStatus)
        object.__setattr__(self, "resource_ids", _text_tuple(self.resource_ids))
        object.__setattr__(
            self,
            "normalized_intent",
            deepcopy(self.normalized_intent) if self.normalized_intent is not None else None,
        )
        _require_non_negative(self.queue_sequence, "queue_sequence")
        _require_utc(self.created_at, "created_at")
        _require_optional_utc(self.processed_at, "processed_at")


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    flow_id: str
    origin_input_id: str
    title: str
    goal: str
    thread_id: str
    status: TaskStatus = TaskStatus.CREATED
    memory_version_read: int = 0
    request_snapshot: dict[str, Any] = field(default_factory=dict)
    result_snapshot: dict[str, Any] = field(default_factory=dict)
    run_attempt: int = 0
    lease_owner: str | None = None
    lease_expires_at: str | None = None
    last_error_code: str = ""
    created_at: str = field(default_factory=utc_now)
    started_at: str | None = None
    updated_at: str = field(default_factory=utc_now)
    finished_at: str | None = None

    def __post_init__(self) -> None:
        for value, name in (
            (self.id, "task_id"),
            (self.flow_id, "flow_id"),
            (self.origin_input_id, "origin_input_id"),
            (self.title, "title"),
            (self.goal, "goal"),
            (self.thread_id, "thread_id"),
        ):
            _require_text(value, name)
        _coerce_enum(self, "status", TaskStatus)
        _require_non_negative(self.memory_version_read, "memory_version_read")
        _require_non_negative(self.run_attempt, "run_attempt")
        object.__setattr__(self, "request_snapshot", deepcopy(self.request_snapshot))
        object.__setattr__(self, "result_snapshot", deepcopy(self.result_snapshot))
        for value, name in (
            (self.created_at, "created_at"),
            (self.updated_at, "updated_at"),
        ):
            _require_utc(value, name)
        for value, name in (
            (self.started_at, "started_at"),
            (self.finished_at, "finished_at"),
            (self.lease_expires_at, "lease_expires_at"),
        ):
            _require_optional_utc(value, name)


@dataclass(frozen=True, slots=True)
class PendingQuestion:
    id: str
    flow_id: str
    kind: QuestionKind
    question: str
    expected_answer_schema: dict[str, Any]
    task_id: str | None = None
    action_id: str | None = None
    status: QuestionStatus = QuestionStatus.PENDING
    answer_input_id: str | None = None
    created_at: str = field(default_factory=utc_now)
    answered_at: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.id, "question_id")
        _require_text(self.flow_id, "flow_id")
        _require_text(self.question, "question")
        _coerce_enum(self, "kind", QuestionKind)
        _coerce_enum(self, "status", QuestionStatus)
        object.__setattr__(
            self, "expected_answer_schema", deepcopy(self.expected_answer_schema)
        )
        _require_utc(self.created_at, "created_at")
        _require_optional_utc(self.answered_at, "answered_at")


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    id: str
    flow_id: str
    task_id: str
    action_ids: tuple[str, ...]
    truth_version: int
    status: ApprovalStatus = ApprovalStatus.PENDING
    decision_schema: dict[str, Any] = field(default_factory=dict)
    decision_snapshot: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    resolved_at: str | None = None
    expires_at: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.id, "approval_request_id")
        _require_text(self.flow_id, "flow_id")
        _require_text(self.task_id, "task_id")
        action_ids = _text_tuple(self.action_ids)
        if not action_ids:
            raise ValueError("action_ids is required")
        object.__setattr__(self, "action_ids", action_ids)
        _require_non_negative(self.truth_version, "truth_version")
        _coerce_enum(self, "status", ApprovalStatus)
        object.__setattr__(self, "decision_schema", deepcopy(self.decision_schema))
        object.__setattr__(self, "decision_snapshot", deepcopy(self.decision_snapshot))
        _require_utc(self.created_at, "created_at")
        _require_optional_utc(self.resolved_at, "resolved_at")
        _require_optional_utc(self.expires_at, "expires_at")


@dataclass(frozen=True, slots=True)
class FlowMemorySnapshot:
    id: str
    flow_id: str
    task_id: str
    version: int
    authorized_scope_hash: str
    assets: tuple[dict[str, Any], ...] = ()
    services: tuple[dict[str, Any], ...] = ()
    findings: tuple[dict[str, Any], ...] = ()
    evidence_refs: tuple[str, ...] = ()
    blackboard_summary: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        for value, name in (
            (self.id, "memory_snapshot_id"),
            (self.flow_id, "flow_id"),
            (self.task_id, "task_id"),
            (self.authorized_scope_hash, "authorized_scope_hash"),
        ):
            _require_text(value, name)
        if int(self.version) <= 0:
            raise ValueError("version must be positive")
        object.__setattr__(self, "assets", _mapping_tuple(self.assets))
        object.__setattr__(self, "services", _mapping_tuple(self.services))
        object.__setattr__(self, "findings", _mapping_tuple(self.findings))
        object.__setattr__(self, "evidence_refs", _text_tuple(self.evidence_refs))
        object.__setattr__(self, "blackboard_summary", deepcopy(self.blackboard_summary))
        _require_utc(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class NewFlowEvent:
    flow_id: str
    event_type: str
    event_id: str = field(default_factory=lambda: new_id("event"))
    schema_version: int = 1
    task_id: str | None = None
    input_id: str | None = None
    action_id: str | None = None
    source: str = "flow_runtime"
    severity: str = "info"
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_text(self.flow_id, "flow_id")
        _require_text(self.event_type, "event_type")
        _require_text(self.event_id, "event_id")
        if int(self.schema_version) <= 0:
            raise ValueError("schema_version must be positive")
        object.__setattr__(self, "payload", deepcopy(self.payload))


@dataclass(frozen=True, slots=True)
class FlowEvent:
    sequence: int
    event_id: str
    flow_id: str
    event_type: str
    schema_version: int = 1
    task_id: str | None = None
    input_id: str | None = None
    action_id: str | None = None
    source: str = "flow_runtime"
    severity: str = "info"
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if int(self.sequence) <= 0:
            raise ValueError("sequence must be positive")
        _require_text(self.event_id, "event_id")
        _require_text(self.flow_id, "flow_id")
        _require_text(self.event_type, "event_type")
        if int(self.schema_version) <= 0:
            raise ValueError("schema_version must be positive")
        object.__setattr__(self, "payload", deepcopy(self.payload))
        _require_utc(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class FlowTaskRequest:
    flow_id: str
    task_id: str
    input_id: str
    thread_id: str
    raw_text: str
    goal: str
    intent: str
    authorized_scope: tuple[str, ...]
    constraints: dict[str, Any]
    memory_context: dict[str, Any]
    memory_version: int
    model_provider: str | None
    intent_class: str = "penetration_test"

    def __post_init__(self) -> None:
        for value, name in (
            (self.flow_id, "flow_id"),
            (self.task_id, "task_id"),
            (self.input_id, "input_id"),
            (self.thread_id, "thread_id"),
            (self.raw_text, "raw_text"),
            (self.goal, "goal"),
            (self.intent, "intent"),
            (self.intent_class, "intent_class"),
        ):
            _require_text(value, name)
        scope = _text_tuple(self.authorized_scope)
        if not scope:
            raise ValueError("authorized_scope is required for executable Task")
        object.__setattr__(self, "authorized_scope", scope)
        object.__setattr__(self, "constraints", deepcopy(self.constraints))
        object.__setattr__(self, "memory_context", deepcopy(self.memory_context))
        _require_non_negative(self.memory_version, "memory_version")

    def to_stage6_state(self) -> dict[str, Any]:
        scope = list(self.authorized_scope)
        return {
            "flow_id": self.flow_id,
            "task_id": self.task_id,
            "input_id": self.input_id,
            "thread_id": self.thread_id,
            "raw_input": self.raw_text,
            "normalized_intent": {
                "intent_class": self.intent_class,
                "assessment_intent": self.intent,
                "constraints": deepcopy(self.constraints),
            },
            "authorized_scope": scope,
            "memory_context": deepcopy(self.memory_context),
            "memory_version": self.memory_version,
            "request": {
                "goal": self.goal,
                "intent": self.intent,
                "scope": scope,
                "constraints": deepcopy(self.constraints),
                "memory_context": deepcopy(self.memory_context),
                "model_provider": self.model_provider,
            },
        }


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    action_id: str
    decision: str
    reason: str
    actor_id: str

    def __post_init__(self) -> None:
        _require_text(self.action_id, "action_id")
        if self.decision not in {"approved", "rejected"}:
            raise ValueError(f"unsupported approval decision: {self.decision}")
        _require_text(self.reason, "reason")
        _require_text(self.actor_id, "actor_id")


@dataclass(frozen=True, slots=True)
class ResumeTaskContext:
    flow_id: str
    task_id: str
    thread_id: str
    approval_request_id: str
    truth_version: int
    run_attempt: int

    def __post_init__(self) -> None:
        for value, name in (
            (self.flow_id, "flow_id"),
            (self.task_id, "task_id"),
            (self.thread_id, "thread_id"),
            (self.approval_request_id, "approval_request_id"),
        ):
            _require_text(value, name)
        _require_non_negative(self.truth_version, "truth_version")
        _require_non_negative(self.run_attempt, "run_attempt")


@dataclass(frozen=True, slots=True)
class FlowToolResult:
    operation: FlowToolOperation
    status: str
    payload: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""

    def __post_init__(self) -> None:
        _coerce_enum(self, "operation", FlowToolOperation)
        _require_text(self.status, "status")
        object.__setattr__(self, "payload", deepcopy(self.payload))


@dataclass(frozen=True, slots=True)
class FlowSubmission:
    flow_id: str
    status: str
    accepted_input_id: str
    last_committed_event_sequence: int
    task_id: str | None = None
    question_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.flow_id, "flow_id")
        _require_text(self.status, "status")
        _require_text(self.accepted_input_id, "accepted_input_id")
        _require_non_negative(
            self.last_committed_event_sequence,
            "last_committed_event_sequence",
        )


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    resumed: tuple[str, ...] = ()
    preserved_waiting: tuple[str, ...] = ()
    requeued: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()


def transition_flow(
    flow: Flow,
    destination: FlowStatus | str,
    *,
    active_task_id: str | None = None,
    now: str | None = None,
) -> Flow:
    target = FlowStatus(destination)
    if target not in FLOW_TRANSITIONS[flow.status]:
        raise ValueError(f"invalid Flow transition: {flow.status.value} -> {target.value}")
    timestamp = now or utc_now()
    _require_utc(timestamp, "updated_at")
    _require_not_before(timestamp, flow.updated_at, "updated_at")
    next_task_id = active_task_id if active_task_id is not None else flow.active_task_id
    if target is FlowStatus.RUNNING:
        _require_text(next_task_id or "", "active_task_id")
    if target in {FlowStatus.STOPPED, FlowStatus.FINISHED, FlowStatus.FAILED}:
        next_task_id = None
    return replace(
        flow,
        status=target,
        active_task_id=next_task_id,
        updated_at=timestamp,
        finished_at=(
            timestamp
            if target in {FlowStatus.STOPPED, FlowStatus.FINISHED, FlowStatus.FAILED}
            else None
        ),
    )


def transition_task(
    task: Task,
    destination: TaskStatus | str,
    *,
    now: str | None = None,
) -> Task:
    target = TaskStatus(destination)
    if target not in TASK_TRANSITIONS[task.status]:
        raise ValueError(f"invalid Task transition: {task.status.value} -> {target.value}")
    timestamp = now or utc_now()
    _require_utc(timestamp, "updated_at")
    _require_not_before(timestamp, task.updated_at, "updated_at")
    terminal = target in {TaskStatus.STOPPED, TaskStatus.FINISHED, TaskStatus.FAILED}
    return replace(
        task,
        status=target,
        started_at=task.started_at or (timestamp if target is TaskStatus.RUNNING else None),
        updated_at=timestamp,
        finished_at=timestamp if terminal else None,
        lease_owner=None if terminal else task.lease_owner,
        lease_expires_at=None if terminal else task.lease_expires_at,
    )


def public_serialize(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: public_serialize(getattr(value, item.name))
            for item in fields(value)
        }
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            key_text = str(key).casefold()
            result[key] = (
                REDACTED
                if any(part in key_text for part in SENSITIVE_KEY_PARTS)
                else public_serialize(item)
            )
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        return [public_serialize(item) for item in value]
    return value


def _require_text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")


def _require_non_negative(value: int, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{name} must be non-negative")


def _require_utc(value: str, name: str) -> None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be a UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{name} must be a UTC timestamp")


def _require_optional_utc(value: str | None, name: str) -> None:
    if value is not None:
        _require_utc(value, name)


def _require_not_before(value: str, earlier: str, name: str) -> None:
    current = datetime.fromisoformat(value.replace("Z", "+00:00"))
    previous = datetime.fromisoformat(earlier.replace("Z", "+00:00"))
    if current < previous:
        raise ValueError(f"{name} must be monotonic")


def _text_tuple(values: Any) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    result = tuple(str(value).strip() for value in values or () if str(value).strip())
    return tuple(dict.fromkeys(result))


def _mapping_tuple(values: Any) -> tuple[dict[str, Any], ...]:
    return tuple(deepcopy(dict(value)) for value in values or ())


def _coerce_enum(instance: Any, name: str, enum_type: type[StrEnum]) -> None:
    try:
        value = enum_type(getattr(instance, name))
    except ValueError as exc:
        raise ValueError(f"unsupported {name}: {getattr(instance, name)}") from exc
    object.__setattr__(instance, name, value)
