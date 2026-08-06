"""SQLite persistence and transaction boundary for durable Flow state."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from threading import RLock
from typing import Any, Callable, Generic, TypeVar

from .models import (
    ApprovalRequest,
    ApprovalStatus,
    Flow,
    FlowEvent,
    FlowInput,
    FlowMemorySnapshot,
    FlowStatus,
    InputStatus,
    InputType,
    NewFlowEvent,
    PendingQuestion,
    QuestionKind,
    QuestionStatus,
    Task,
    TaskStatus,
    utc_now,
)


SCHEMA_VERSION = 2


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flows (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    language TEXT NOT NULL,
    status TEXT NOT NULL,
    default_provider TEXT,
    active_task_id TEXT,
    authorized_scope_json TEXT NOT NULL,
    memory_version INTEGER NOT NULL,
    context_summary TEXT NOT NULL,
    last_event_sequence INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS flow_inputs (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT,
    question_id TEXT,
    input_type TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    normalized_intent_json TEXT,
    resource_ids_json TEXT NOT NULL,
    status TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    queue_sequence INTEGER NOT NULL,
    error_code TEXT NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    origin_input_id TEXT NOT NULL REFERENCES flow_inputs(id),
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    memory_version_read INTEGER NOT NULL,
    request_snapshot_json TEXT NOT NULL,
    result_snapshot_json TEXT NOT NULL,
    run_attempt INTEGER NOT NULL,
    lease_owner TEXT,
    lease_expires_at TEXT,
    last_error_code TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS pending_questions (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    action_id TEXT,
    kind TEXT NOT NULL,
    question TEXT NOT NULL,
    expected_answer_schema_json TEXT NOT NULL,
    status TEXT NOT NULL,
    answer_input_id TEXT REFERENCES flow_inputs(id),
    created_at TEXT NOT NULL,
    answered_at TEXT
);

CREATE TABLE IF NOT EXISTS approval_requests (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    action_ids_json TEXT NOT NULL,
    truth_version INTEGER NOT NULL,
    status TEXT NOT NULL,
    decision_schema_json TEXT NOT NULL,
    decision_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS flow_memory_snapshots (
    id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    authorized_scope_hash TEXT NOT NULL,
    assets_json TEXT NOT NULL,
    services_json TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    blackboard_summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flow_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    schema_version INTEGER NOT NULL,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT,
    input_id TEXT,
    action_id TEXT,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    severity TEXT NOT NULL,
    correlation_id TEXT,
    causation_id TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_calls (
    tool_call_id TEXT PRIMARY KEY,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    action_id TEXT NOT NULL,
    tool_id TEXT NOT NULL,
    status TEXT NOT NULL,
    truth_version INTEGER NOT NULL,
    lease_id TEXT NOT NULL,
    fencing_token INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_call_transitions (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_call_id TEXT NOT NULL REFERENCES tool_calls(tool_call_id) ON DELETE CASCADE,
    flow_id TEXT NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    action_id TEXT NOT NULL,
    tool_id TEXT NOT NULL,
    status TEXT NOT NULL,
    truth_version INTEGER NOT NULL,
    lease_id TEXT NOT NULL,
    fencing_token INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tool_call_id, status)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_inputs_idempotency
    ON flow_inputs(flow_id, idempotency_key);
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_thread_id ON tasks(thread_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_memory_version
    ON flow_memory_snapshots(flow_id, version);
CREATE UNIQUE INDEX IF NOT EXISTS uq_flow_memory_task
    ON flow_memory_snapshots(flow_id, task_id);
CREATE INDEX IF NOT EXISTS idx_flow_inputs_queue
    ON flow_inputs(flow_id, status, queue_sequence);
CREATE INDEX IF NOT EXISTS idx_tasks_status
    ON tasks(flow_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_flow_events_flow_sequence
    ON flow_events(flow_id, sequence);
CREATE INDEX IF NOT EXISTS idx_flow_events_task_sequence
    ON flow_events(task_id, sequence);
CREATE INDEX IF NOT EXISTS idx_tool_call_transitions_flow_sequence
    ON tool_call_transitions(flow_id, sequence);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pending_approval_per_task
    ON approval_requests(task_id) WHERE status = 'pending';
"""


class FlowStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._active_uow = False
        self._closed = False
        self.connection = sqlite3.connect(
            self.path,
            isolation_level=None,
            check_same_thread=False,
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA busy_timeout=5000")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self._migrate()
        from ..execution.tool_call_store import ToolCallStore

        self.tool_calls = ToolCallStore(self)

    def _migrate(self) -> None:
        with self._lock:
            self.connection.executescript(SCHEMA_SQL)
            self.connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, utc_now()),
            )
            violations = self.foreign_key_violations()
            if violations:
                raise RuntimeError(f"foreign key violations after migration: {violations}")

    @property
    def schema_version(self) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
        ).fetchone()
        return int(row["version"])

    def pragma(self, name: str) -> Any:
        if name not in {"foreign_keys", "journal_mode", "busy_timeout"}:
            raise ValueError(f"unsupported pragma: {name}")
        row = self.connection.execute(f"PRAGMA {name}").fetchone()
        return row[0]

    def table_names(self) -> set[str]:
        rows = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        return {str(row["name"]) for row in rows}

    def index_names(self) -> set[str]:
        rows = self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
        return {str(row["name"]) for row in rows}

    def foreign_key_violations(self) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in self.connection.execute("PRAGMA foreign_key_check")]

    def unit_of_work(self) -> UnitOfWork:
        self._ensure_open()
        return UnitOfWork(self)

    def read_events(
        self,
        flow_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> list[FlowEvent]:
        """Read committed events without participating in the writer lock."""

        self._ensure_open()
        sql = (
            "SELECT * FROM flow_events "
            "WHERE flow_id=? AND sequence>? ORDER BY sequence"
        )
        parameters: list[Any] = [flow_id, int(after_sequence)]
        if limit is not None:
            sql += " LIMIT ?"
            parameters.append(max(0, int(limit)))
        if self.path == ":memory:":
            with self._lock:
                rows = self.connection.execute(sql, parameters).fetchall()
                return [_event_from_row(row) for row in rows]
        connection = sqlite3.connect(self.path, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            rows = connection.execute(sql, parameters).fetchall()
            return [_event_from_row(row) for row in rows]
        finally:
            connection.close()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._active_uow:
                raise RuntimeError("cannot close FlowStore during active unit_of_work")
            self.connection.close()
            self._closed = True

    def __enter__(self) -> FlowStore:
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("FlowStore is closed")


class UnitOfWork:
    def __init__(self, store: FlowStore) -> None:
        self.store = store
        self.connection = store.connection
        self.flows = FlowRepository(self)
        self.inputs = InputRepository(self)
        self.tasks = TaskRepository(self)
        self.questions = QuestionRepository(self)
        self.approvals = ApprovalRepository(self)
        self.memory = MemoryRepository(self)
        self.events = EventRepository(self)
        self.tool_calls = store.tool_calls
        self.committed_events: tuple[FlowEvent, ...] = ()
        self._pending_events: list[FlowEvent] = []
        self._entered = False

    def __enter__(self) -> UnitOfWork:
        self.store._lock.acquire()
        claimed_active = False
        try:
            self.store._ensure_open()
            if self.store._active_uow:
                raise RuntimeError("nested unit_of_work is not supported")
            self.store._active_uow = True
            claimed_active = True
            self.connection.execute("BEGIN IMMEDIATE")
            self._entered = True
            return self
        except BaseException:
            if claimed_active:
                self.store._active_uow = False
            self.store._lock.release()
            raise

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if not self._entered:
            return False
        try:
            if exc_type is not None:
                self.connection.rollback()
                self.committed_events = ()
                self._pending_events.clear()
                return False
            try:
                self.connection.commit()
            except BaseException:
                self.connection.rollback()
                self.committed_events = ()
                self._pending_events.clear()
                raise
            self.committed_events = tuple(self._pending_events)
            return False
        finally:
            self._entered = False
            self.store._active_uow = False
            self.store._lock.release()

    def ensure_active(self) -> None:
        if not self._entered:
            raise RuntimeError("repository operation requires active unit_of_work")


T = TypeVar("T")


class Repository(Generic[T]):
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow
        self.connection = uow.connection

    def _require(self, value: T | None, label: str, value_id: str) -> T:
        if value is None:
            raise KeyError(f"{label} not found: {value_id}")
        return value


class FlowRepository(Repository[Flow]):
    def add(self, value: Flow) -> Flow:
        self.uow.ensure_active()
        self.connection.execute(
            """
            INSERT INTO flows(
                id, title, language, status, default_provider, active_task_id,
                authorized_scope_json, memory_version, context_summary,
                last_event_sequence, created_at, updated_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.title,
                value.language,
                value.status.value,
                value.default_provider,
                value.active_task_id,
                _json(value.authorized_scope),
                value.memory_version,
                value.context_summary,
                value.last_event_sequence,
                value.created_at,
                value.updated_at,
                value.finished_at,
            ),
        )
        return value

    def get(self, flow_id: str) -> Flow | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM flows WHERE id=?", (flow_id,)
        ).fetchone()
        return _flow_from_row(row) if row else None

    def require(self, flow_id: str) -> Flow:
        return self._require(self.get(flow_id), "Flow", flow_id)

    def list_all(self) -> list[Flow]:
        self.uow.ensure_active()
        rows = self.connection.execute(
            "SELECT * FROM flows ORDER BY created_at, id"
        ).fetchall()
        return [_flow_from_row(row) for row in rows]

    def save(self, value: Flow) -> Flow:
        self.uow.ensure_active()
        changed = self.connection.execute(
            """
            UPDATE flows
            SET title=?, language=?, status=?, default_provider=?,
                active_task_id=?, authorized_scope_json=?, memory_version=?,
                context_summary=?, last_event_sequence=?, created_at=?,
                updated_at=?, finished_at=?
            WHERE id=?
            """,
            (
                value.title,
                value.language,
                value.status.value,
                value.default_provider,
                value.active_task_id,
                _json(value.authorized_scope),
                value.memory_version,
                value.context_summary,
                value.last_event_sequence,
                value.created_at,
                value.updated_at,
                value.finished_at,
                value.id,
            ),
        ).rowcount
        if changed != 1:
            raise KeyError(f"Flow not found: {value.id}")
        return value


class InputRepository(Repository[FlowInput]):
    def add(self, value: FlowInput) -> tuple[FlowInput, bool]:
        self.uow.ensure_active()
        existing = self.connection.execute(
            "SELECT * FROM flow_inputs WHERE flow_id=? AND idempotency_key=?",
            (value.flow_id, value.idempotency_key),
        ).fetchone()
        if existing:
            return _input_from_row(existing), False
        self.connection.execute(
            """
            INSERT INTO flow_inputs(
                id, flow_id, task_id, question_id, input_type, raw_text,
                normalized_intent_json, resource_ids_json, status,
                idempotency_key, queue_sequence, error_code, created_at,
                processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.flow_id,
                value.task_id,
                value.question_id,
                value.input_type.value,
                value.raw_text,
                _json(value.normalized_intent) if value.normalized_intent is not None else None,
                _json(value.resource_ids),
                value.status.value,
                value.idempotency_key,
                value.queue_sequence,
                value.error_code,
                value.created_at,
                value.processed_at,
            ),
        )
        return value, True

    def get(self, input_id: str) -> FlowInput | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM flow_inputs WHERE id=?", (input_id,)
        ).fetchone()
        return _input_from_row(row) if row else None

    def require(self, input_id: str) -> FlowInput:
        return self._require(self.get(input_id), "FlowInput", input_id)

    def get_by_idempotency(
        self,
        flow_id: str,
        idempotency_key: str,
    ) -> FlowInput | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM flow_inputs WHERE flow_id=? AND idempotency_key=?",
            (flow_id, idempotency_key),
        ).fetchone()
        return _input_from_row(row) if row else None

    def save(self, value: FlowInput) -> FlowInput:
        self.uow.ensure_active()
        changed = self.connection.execute(
            """
            UPDATE flow_inputs
            SET flow_id=?, task_id=?, question_id=?, input_type=?, raw_text=?,
                normalized_intent_json=?, resource_ids_json=?, status=?,
                idempotency_key=?, queue_sequence=?, error_code=?, created_at=?,
                processed_at=?
            WHERE id=?
            """,
            (
                value.flow_id,
                value.task_id,
                value.question_id,
                value.input_type.value,
                value.raw_text,
                _json(value.normalized_intent)
                if value.normalized_intent is not None
                else None,
                _json(value.resource_ids),
                value.status.value,
                value.idempotency_key,
                value.queue_sequence,
                value.error_code,
                value.created_at,
                value.processed_at,
                value.id,
            ),
        ).rowcount
        if changed != 1:
            raise KeyError(f"FlowInput not found: {value.id}")
        return value

    def list_all(self) -> list[FlowInput]:
        self.uow.ensure_active()
        rows = self.connection.execute(
            "SELECT * FROM flow_inputs ORDER BY created_at, id"
        ).fetchall()
        return [_input_from_row(row) for row in rows]

    def list_for_flow(self, flow_id: str) -> list[FlowInput]:
        self.uow.ensure_active()
        rows = self.connection.execute(
            """
            SELECT * FROM flow_inputs
            WHERE flow_id=?
            ORDER BY created_at, queue_sequence, id
            """,
            (flow_id,),
        ).fetchall()
        return [_input_from_row(row) for row in rows]

    def next_queue_sequence(self, flow_id: str) -> int:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT COALESCE(MAX(queue_sequence), 0) + 1 AS next_sequence
            FROM flow_inputs WHERE flow_id=?
            """,
            (flow_id,),
        ).fetchone()
        return int(row["next_sequence"])

    def claim_oldest_queued(self, flow_id: str) -> FlowInput | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM flow_inputs
            WHERE flow_id=? AND status='queued'
            ORDER BY queue_sequence, created_at, id
            LIMIT 1
            """,
            (flow_id,),
        ).fetchone()
        if row is None:
            return None
        changed = self.connection.execute(
            "UPDATE flow_inputs SET status='processing' WHERE id=? AND status='queued'",
            (row["id"],),
        ).rowcount
        if changed != 1:
            return None
        return replace(_input_from_row(row), status=InputStatus.PROCESSING)


class TaskRepository(Repository[Task]):
    def add(self, value: Task) -> Task:
        self.uow.ensure_active()
        self.connection.execute(
            """
            INSERT INTO tasks(
                id, flow_id, origin_input_id, title, goal, status, thread_id,
                memory_version_read, request_snapshot_json, result_snapshot_json,
                run_attempt, lease_owner, lease_expires_at, last_error_code,
                created_at, started_at, updated_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.flow_id,
                value.origin_input_id,
                value.title,
                value.goal,
                value.status.value,
                value.thread_id,
                value.memory_version_read,
                _json(value.request_snapshot),
                _json(value.result_snapshot),
                value.run_attempt,
                value.lease_owner,
                value.lease_expires_at,
                value.last_error_code,
                value.created_at,
                value.started_at,
                value.updated_at,
                value.finished_at,
            ),
        )
        return value

    def get(self, task_id: str) -> Task | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM tasks WHERE id=?", (task_id,)
        ).fetchone()
        return _task_from_row(row) if row else None

    def require(self, task_id: str) -> Task:
        return self._require(self.get(task_id), "Task", task_id)

    def save(self, value: Task) -> Task:
        self.uow.ensure_active()
        changed = self.connection.execute(
            """
            UPDATE tasks
            SET flow_id=?, origin_input_id=?, title=?, goal=?, status=?,
                thread_id=?, memory_version_read=?, request_snapshot_json=?,
                result_snapshot_json=?, run_attempt=?, lease_owner=?,
                lease_expires_at=?, last_error_code=?, created_at=?, started_at=?,
                updated_at=?, finished_at=?
            WHERE id=?
            """,
            (
                value.flow_id,
                value.origin_input_id,
                value.title,
                value.goal,
                value.status.value,
                value.thread_id,
                value.memory_version_read,
                _json(value.request_snapshot),
                _json(value.result_snapshot),
                value.run_attempt,
                value.lease_owner,
                value.lease_expires_at,
                value.last_error_code,
                value.created_at,
                value.started_at,
                value.updated_at,
                value.finished_at,
                value.id,
            ),
        ).rowcount
        if changed != 1:
            raise KeyError(f"Task not found: {value.id}")
        return value

    def list_for_flow(self, flow_id: str) -> list[Task]:
        self.uow.ensure_active()
        rows = self.connection.execute(
            "SELECT * FROM tasks WHERE flow_id=? ORDER BY created_at, id",
            (flow_id,),
        ).fetchall()
        return [_task_from_row(row) for row in rows]

    def active_for_flow(self, flow_id: str) -> Task | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM tasks
            WHERE flow_id=?
              AND status IN (
                  'created', 'queued', 'running', 'waiting_input',
                  'waiting_approval', 'stopping'
              )
            ORDER BY created_at DESC, id DESC LIMIT 1
            """,
            (flow_id,),
        ).fetchone()
        return _task_from_row(row) if row else None

    def claim(
        self,
        task_id: str,
        *,
        owner: str,
        lease_expires_at: str,
    ) -> Task | None:
        self.uow.ensure_active()
        now = utc_now()
        changed = self.connection.execute(
            """
            UPDATE tasks
            SET lease_owner=?, lease_expires_at=?, updated_at=?
            WHERE id=?
              AND status IN ('created', 'queued', 'running')
              AND (
                  lease_owner IS NULL OR lease_expires_at IS NULL
                  OR lease_expires_at <= ? OR lease_owner=?
              )
            """,
            (owner, lease_expires_at, now, task_id, now, owner),
        ).rowcount
        return self.get(task_id) if changed == 1 else None


class QuestionRepository(Repository[PendingQuestion]):
    def add(self, value: PendingQuestion) -> PendingQuestion:
        self.uow.ensure_active()
        self.connection.execute(
            """
            INSERT INTO pending_questions(
                id, flow_id, task_id, action_id, kind, question,
                expected_answer_schema_json, status, answer_input_id,
                created_at, answered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.flow_id,
                value.task_id,
                value.action_id,
                value.kind.value,
                value.question,
                _json(value.expected_answer_schema),
                value.status.value,
                value.answer_input_id,
                value.created_at,
                value.answered_at,
            ),
        )
        return value

    def get(self, question_id: str) -> PendingQuestion | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM pending_questions WHERE id=?", (question_id,)
        ).fetchone()
        return _question_from_row(row) if row else None

    def require(self, question_id: str) -> PendingQuestion:
        return self._require(self.get(question_id), "PendingQuestion", question_id)

    def save(self, value: PendingQuestion) -> PendingQuestion:
        self.uow.ensure_active()
        changed = self.connection.execute(
            """
            UPDATE pending_questions
            SET flow_id=?, task_id=?, action_id=?, kind=?, question=?,
                expected_answer_schema_json=?, status=?, answer_input_id=?,
                created_at=?, answered_at=?
            WHERE id=?
            """,
            (
                value.flow_id,
                value.task_id,
                value.action_id,
                value.kind.value,
                value.question,
                _json(value.expected_answer_schema),
                value.status.value,
                value.answer_input_id,
                value.created_at,
                value.answered_at,
                value.id,
            ),
        ).rowcount
        if changed != 1:
            raise KeyError(f"PendingQuestion not found: {value.id}")
        return value

    def pending_for_flow(self, flow_id: str) -> PendingQuestion | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM pending_questions
            WHERE flow_id=? AND status='pending'
            ORDER BY created_at, id LIMIT 1
            """,
            (flow_id,),
        ).fetchone()
        return _question_from_row(row) if row else None


class ApprovalRepository(Repository[ApprovalRequest]):
    def add(self, value: ApprovalRequest) -> ApprovalRequest:
        self.uow.ensure_active()
        self.connection.execute(
            """
            INSERT INTO approval_requests(
                id, flow_id, task_id, action_ids_json, truth_version, status,
                decision_schema_json, decision_snapshot_json, created_at,
                resolved_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.flow_id,
                value.task_id,
                _json(value.action_ids),
                value.truth_version,
                value.status.value,
                _json(value.decision_schema),
                _json(value.decision_snapshot),
                value.created_at,
                value.resolved_at,
                value.expires_at,
            ),
        )
        return value

    def get(self, approval_id: str) -> ApprovalRequest | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM approval_requests WHERE id=?", (approval_id,)
        ).fetchone()
        return _approval_from_row(row) if row else None

    def require(self, approval_id: str) -> ApprovalRequest:
        return self._require(self.get(approval_id), "ApprovalRequest", approval_id)

    def save(self, value: ApprovalRequest) -> ApprovalRequest:
        self.uow.ensure_active()
        changed = self.connection.execute(
            """
            UPDATE approval_requests
            SET flow_id=?, task_id=?, action_ids_json=?, truth_version=?,
                status=?, decision_schema_json=?, decision_snapshot_json=?,
                created_at=?, resolved_at=?, expires_at=?
            WHERE id=?
            """,
            (
                value.flow_id,
                value.task_id,
                _json(value.action_ids),
                value.truth_version,
                value.status.value,
                _json(value.decision_schema),
                _json(value.decision_snapshot),
                value.created_at,
                value.resolved_at,
                value.expires_at,
                value.id,
            ),
        ).rowcount
        if changed != 1:
            raise KeyError(f"ApprovalRequest not found: {value.id}")
        return value

    def pending_for_flow(self, flow_id: str) -> ApprovalRequest | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM approval_requests
            WHERE flow_id=? AND status='pending'
            ORDER BY created_at, id LIMIT 1
            """,
            (flow_id,),
        ).fetchone()
        return _approval_from_row(row) if row else None


class MemoryRepository(Repository[FlowMemorySnapshot]):
    def add(self, value: FlowMemorySnapshot) -> FlowMemorySnapshot:
        self.uow.ensure_active()
        self.connection.execute(
            """
            INSERT INTO flow_memory_snapshots(
                id, flow_id, task_id, version, authorized_scope_hash,
                assets_json, services_json, findings_json, evidence_refs_json,
                blackboard_summary_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.id,
                value.flow_id,
                value.task_id,
                value.version,
                value.authorized_scope_hash,
                _json(value.assets),
                _json(value.services),
                _json(value.findings),
                _json(value.evidence_refs),
                _json(value.blackboard_summary),
                value.created_at,
            ),
        )
        return value

    def get(self, memory_id: str) -> FlowMemorySnapshot | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT * FROM flow_memory_snapshots WHERE id=?", (memory_id,)
        ).fetchone()
        return _memory_from_row(row) if row else None

    def require(self, memory_id: str) -> FlowMemorySnapshot:
        return self._require(self.get(memory_id), "FlowMemorySnapshot", memory_id)

    def latest_for_flow(self, flow_id: str) -> FlowMemorySnapshot | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM flow_memory_snapshots
            WHERE flow_id=? ORDER BY version DESC LIMIT 1
            """,
            (flow_id,),
        ).fetchone()
        return _memory_from_row(row) if row else None

    def for_task(self, flow_id: str, task_id: str) -> FlowMemorySnapshot | None:
        self.uow.ensure_active()
        row = self.connection.execute(
            """
            SELECT * FROM flow_memory_snapshots
            WHERE flow_id=? AND task_id=? LIMIT 1
            """,
            (flow_id, task_id),
        ).fetchone()
        return _memory_from_row(row) if row else None


class EventRepository(Repository[FlowEvent]):
    def append(self, value: NewFlowEvent) -> FlowEvent:
        self.uow.ensure_active()
        created_at = utc_now()
        cursor = self.connection.execute(
            """
            INSERT INTO flow_events(
                event_id, schema_version, flow_id, task_id, input_id, action_id,
                event_type, source, severity, correlation_id, causation_id,
                payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                value.event_id,
                value.schema_version,
                value.flow_id,
                value.task_id,
                value.input_id,
                value.action_id,
                value.event_type,
                value.source,
                value.severity,
                value.correlation_id,
                value.causation_id,
                _json(value.payload),
                created_at,
            ),
        )
        event = FlowEvent(
            sequence=int(cursor.lastrowid),
            event_id=value.event_id,
            schema_version=value.schema_version,
            flow_id=value.flow_id,
            task_id=value.task_id,
            input_id=value.input_id,
            action_id=value.action_id,
            event_type=value.event_type,
            source=value.source,
            severity=value.severity,
            correlation_id=value.correlation_id,
            causation_id=value.causation_id,
            payload=value.payload,
            created_at=created_at,
        )
        self.uow._pending_events.append(event)
        return event

    def list(
        self,
        flow_id: str,
        *,
        after_sequence: int = 0,
        limit: int | None = None,
    ) -> list[FlowEvent]:
        self.uow.ensure_active()
        sql = (
            "SELECT * FROM flow_events "
            "WHERE flow_id=? AND sequence>? ORDER BY sequence"
        )
        parameters: list[Any] = [flow_id, int(after_sequence)]
        if limit is not None:
            sql += " LIMIT ?"
            parameters.append(max(0, int(limit)))
        rows = self.connection.execute(sql, parameters).fetchall()
        return [_event_from_row(row) for row in rows]

    def latest_sequence(self, flow_id: str) -> int:
        self.uow.ensure_active()
        row = self.connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS sequence FROM flow_events WHERE flow_id=?",
            (flow_id,),
        ).fetchone()
        return int(row["sequence"])


def _flow_from_row(row: sqlite3.Row) -> Flow:
    return Flow(
        id=row["id"],
        title=row["title"],
        language=row["language"],
        status=FlowStatus(row["status"]),
        default_provider=row["default_provider"],
        active_task_id=row["active_task_id"],
        authorized_scope=tuple(_from_json(row["authorized_scope_json"])),
        memory_version=row["memory_version"],
        context_summary=row["context_summary"],
        last_event_sequence=row["last_event_sequence"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
    )


def _input_from_row(row: sqlite3.Row) -> FlowInput:
    return FlowInput(
        id=row["id"],
        flow_id=row["flow_id"],
        task_id=row["task_id"],
        question_id=row["question_id"],
        input_type=InputType(row["input_type"]),
        raw_text=row["raw_text"],
        normalized_intent=(
            _from_json(row["normalized_intent_json"])
            if row["normalized_intent_json"] is not None
            else None
        ),
        resource_ids=tuple(_from_json(row["resource_ids_json"])),
        status=InputStatus(row["status"]),
        idempotency_key=row["idempotency_key"],
        queue_sequence=row["queue_sequence"],
        error_code=row["error_code"],
        created_at=row["created_at"],
        processed_at=row["processed_at"],
    )


def _task_from_row(row: sqlite3.Row) -> Task:
    return Task(
        id=row["id"],
        flow_id=row["flow_id"],
        origin_input_id=row["origin_input_id"],
        title=row["title"],
        goal=row["goal"],
        status=TaskStatus(row["status"]),
        thread_id=row["thread_id"],
        memory_version_read=row["memory_version_read"],
        request_snapshot=_from_json(row["request_snapshot_json"]),
        result_snapshot=_from_json(row["result_snapshot_json"]),
        run_attempt=row["run_attempt"],
        lease_owner=row["lease_owner"],
        lease_expires_at=row["lease_expires_at"],
        last_error_code=row["last_error_code"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
    )


def _question_from_row(row: sqlite3.Row) -> PendingQuestion:
    return PendingQuestion(
        id=row["id"],
        flow_id=row["flow_id"],
        task_id=row["task_id"],
        action_id=row["action_id"],
        kind=QuestionKind(row["kind"]),
        question=row["question"],
        expected_answer_schema=_from_json(row["expected_answer_schema_json"]),
        status=QuestionStatus(row["status"]),
        answer_input_id=row["answer_input_id"],
        created_at=row["created_at"],
        answered_at=row["answered_at"],
    )


def _approval_from_row(row: sqlite3.Row) -> ApprovalRequest:
    return ApprovalRequest(
        id=row["id"],
        flow_id=row["flow_id"],
        task_id=row["task_id"],
        action_ids=tuple(_from_json(row["action_ids_json"])),
        truth_version=row["truth_version"],
        status=ApprovalStatus(row["status"]),
        decision_schema=_from_json(row["decision_schema_json"]),
        decision_snapshot=_from_json(row["decision_snapshot_json"]),
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
        expires_at=row["expires_at"],
    )


def _memory_from_row(row: sqlite3.Row) -> FlowMemorySnapshot:
    return FlowMemorySnapshot(
        id=row["id"],
        flow_id=row["flow_id"],
        task_id=row["task_id"],
        version=row["version"],
        authorized_scope_hash=row["authorized_scope_hash"],
        assets=tuple(_from_json(row["assets_json"])),
        services=tuple(_from_json(row["services_json"])),
        findings=tuple(_from_json(row["findings_json"])),
        evidence_refs=tuple(_from_json(row["evidence_refs_json"])),
        blackboard_summary=_from_json(row["blackboard_summary_json"]),
        created_at=row["created_at"],
    )


def _event_from_row(row: sqlite3.Row) -> FlowEvent:
    return FlowEvent(
        sequence=row["sequence"],
        event_id=row["event_id"],
        schema_version=row["schema_version"],
        flow_id=row["flow_id"],
        task_id=row["task_id"],
        input_id=row["input_id"],
        action_id=row["action_id"],
        event_type=row["event_type"],
        source=row["source"],
        severity=row["severity"],
        correlation_id=row["correlation_id"],
        causation_id=row["causation_id"],
        payload=_from_json(row["payload_json"]),
        created_at=row["created_at"],
    )


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _from_json(value: str) -> Any:
    return json.loads(value)
