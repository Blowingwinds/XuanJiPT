"""SQLite/WAL state machine for durable long-running execution jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel_requested"
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


TERMINAL_JOB_STATUSES = frozenset(
    {
        JobStatus.CANCELLED,
        JobStatus.SUCCEEDED,
        JobStatus.FAILED,
        JobStatus.TIMED_OUT,
    }
)


class StaleJobClaimError(RuntimeError):
    pass


class StaleFencingTokenError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ExecutionJob:
    queue_sequence: int
    job_id: str
    flow_id: str
    task_id: str
    action_id: str
    lease_id: str
    fencing_token: int
    truth_version: int
    authorized_scope: tuple[str, ...]
    capability_id: str
    backend_kind: str
    payload: dict[str, Any]
    secret_refs: tuple[str, ...]
    status: JobStatus
    created_at: str
    available_at: str
    timeout_at: str
    attempt: int = 0
    claimed_by: str = ""
    claim_token: str = ""
    heartbeat_at: str = ""
    claim_expires_at: str = ""
    cancel_reason: str = ""
    result_summary: dict[str, Any] = field(default_factory=dict)
    evidence_refs: tuple[str, ...] = ()
    error_code: str = ""
    error_message: str = ""
    finished_at: str = ""


class ExecutionJobStore:
    def __init__(
        self,
        database_path: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.database_path = Path(database_path).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        with self._connect() as connection:
            connection.executescript(_SCHEMA)
            columns = {
                str(row["name"])
                for row in connection.execute(
                    "PRAGMA table_info(execution_jobs)"
                ).fetchall()
            }
            if "queue_sequence" not in columns:
                connection.execute(
                    "ALTER TABLE execution_jobs ADD COLUMN queue_sequence INTEGER"
                )
                connection.execute(
                    "UPDATE execution_jobs SET queue_sequence=rowid"
                )
                connection.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS execution_jobs_queue_sequence
                    ON execution_jobs(queue_sequence)
                    """
                )

    def enqueue(
        self,
        request: Mapping[str, Any],
        *,
        timeout_seconds: int,
        available_at: datetime | str | None = None,
        job_id: str | None = None,
    ) -> ExecutionJob:
        timeout = _positive(timeout_seconds, "timeout_seconds")
        values = _normalize_request(request)
        now = _utc(self._clock(), "clock")
        available = _utc_value(available_at, "available_at") if available_at else now
        identifier = str(job_id or f"job-{uuid4().hex}").strip()
        if not identifier:
            raise ValueError("job_id is required")
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO execution_jobs (
                    job_id, flow_id, task_id, action_id, lease_id,
                    fencing_token, truth_version, authorized_scope_json,
                    capability_id, backend_kind, payload_json, secret_refs_json,
                    status, created_at, available_at, timeout_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)
                """,
                (
                    identifier,
                    values["flow_id"],
                    values["task_id"],
                    values["action_id"],
                    values["lease_id"],
                    values["fencing_token"],
                    values["truth_version"],
                    _json(values["authorized_scope"]),
                    values["capability_id"],
                    values["backend_kind"],
                    _json(values["payload"]),
                    _json(values["secret_refs"]),
                    now.isoformat(),
                    available.isoformat(),
                    (now + timedelta(seconds=timeout)).isoformat(),
                ),
            )
            self._event(connection, identifier, "job.queued", now, {})
            return self._require(connection, identifier)

    def claim(
        self,
        worker_id: str,
        *,
        lease_seconds: int,
        max_running_total: int | None = None,
        max_running_per_flow: int | None = None,
    ) -> ExecutionJob | None:
        owner = _required(worker_id, "worker_id")
        lease = _positive(lease_seconds, "lease_seconds")
        total_limit = _optional_positive(max_running_total, "max_running_total")
        flow_limit = _optional_positive(
            max_running_per_flow,
            "max_running_per_flow",
        )
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            running_total = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM execution_jobs
                    WHERE status IN ('running', 'cancel_requested')
                    """
                ).fetchone()[0]
            )
            if total_limit is not None and running_total >= total_limit:
                return None
            candidates = connection.execute(
                """
                SELECT * FROM execution_jobs
                WHERE status='queued' AND available_at<=?
                ORDER BY queue_sequence
                """,
                (now.isoformat(),),
            ).fetchall()
            selected: sqlite3.Row | None = None
            for candidate in candidates:
                if str(candidate["timeout_at"]) <= now.isoformat():
                    self._set_terminal(
                        connection,
                        str(candidate["job_id"]),
                        status=JobStatus.TIMED_OUT,
                        now=now,
                        error_code="job_timeout",
                        error_message="job timed out before claim",
                    )
                    continue
                if flow_limit is not None:
                    flow_running = int(
                        connection.execute(
                            """
                            SELECT COUNT(*) FROM execution_jobs
                            WHERE flow_id=?
                              AND status IN ('running', 'cancel_requested')
                            """,
                            (str(candidate["flow_id"]),),
                        ).fetchone()[0]
                    )
                    if flow_running >= flow_limit:
                        continue
                selected = candidate
                break
            if selected is None:
                return None
            claim_token = f"claim-{uuid4().hex}"
            cursor = connection.execute(
                """
                UPDATE execution_jobs
                SET status='running', claimed_by=?, claim_token=?,
                    heartbeat_at=?, claim_expires_at=?, attempt=attempt+1
                WHERE job_id=? AND status='queued'
                """,
                (
                    owner,
                    claim_token,
                    now.isoformat(),
                    (now + timedelta(seconds=lease)).isoformat(),
                    str(selected["job_id"]),
                ),
            )
            if cursor.rowcount != 1:
                return None
            self._event(
                connection,
                str(selected["job_id"]),
                "job.claimed",
                now,
                {"worker_id": owner},
            )
            return self._require(connection, str(selected["job_id"]))

    def heartbeat(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        lease_seconds: int,
    ) -> ExecutionJob:
        lease = _positive(lease_seconds, "lease_seconds")
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            job = self._assert_claim(
                connection,
                job_id,
                worker_id=worker_id,
                claim_token=claim_token,
                allowed_statuses={JobStatus.RUNNING, JobStatus.CANCEL_REQUESTED},
            )
            connection.execute(
                """
                UPDATE execution_jobs
                SET heartbeat_at=?, claim_expires_at=?
                WHERE job_id=?
                """,
                (
                    now.isoformat(),
                    (now + timedelta(seconds=lease)).isoformat(),
                    job.job_id,
                ),
            )
            self._event(connection, job.job_id, "job.heartbeat", now, {})
            return self._require(connection, job.job_id)

    def complete(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        fencing_token: int,
        result_summary: Mapping[str, Any],
        evidence_refs: Iterable[str] = (),
    ) -> ExecutionJob:
        summary = _safe_mapping(result_summary, "result_summary")
        references = _text_tuple(evidence_refs)
        return self._finish_claimed(
            job_id,
            worker_id=worker_id,
            claim_token=claim_token,
            fencing_token=fencing_token,
            status=JobStatus.SUCCEEDED,
            result_summary=summary,
            evidence_refs=references,
        )

    def fail(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        fencing_token: int,
        error_code: str,
        error_message: str = "",
        result_summary: Mapping[str, Any] | None = None,
        evidence_refs: Iterable[str] = (),
    ) -> ExecutionJob:
        return self._finish_claimed(
            job_id,
            worker_id=worker_id,
            claim_token=claim_token,
            fencing_token=fencing_token,
            status=JobStatus.FAILED,
            result_summary=_safe_mapping(result_summary or {}, "result_summary"),
            evidence_refs=_text_tuple(evidence_refs),
            error_code=_required(error_code, "error_code"),
            error_message=str(error_message),
        )

    def cancel(self, job_id: str, *, reason: str) -> ExecutionJob:
        cancellation_reason = _required(reason, "reason")
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            job = self._require(connection, job_id)
            if job.status in TERMINAL_JOB_STATUSES:
                return job
            if job.status is JobStatus.QUEUED:
                self._set_terminal(
                    connection,
                    job.job_id,
                    status=JobStatus.CANCELLED,
                    now=now,
                    cancel_reason=cancellation_reason,
                )
            else:
                connection.execute(
                    """
                    UPDATE execution_jobs
                    SET status='cancel_requested', cancel_reason=?
                    WHERE job_id=? AND status IN ('running', 'cancel_requested')
                    """,
                    (cancellation_reason, job.job_id),
                )
            self._event(
                connection,
                job.job_id,
                "job.cancel_requested",
                now,
                {"reason": cancellation_reason},
            )
            return self._require(connection, job.job_id)

    def cancel_flow(self, flow_id: str, *, reason: str) -> tuple[ExecutionJob, ...]:
        normalized_flow = _required(flow_id, "flow_id")
        with self._connect() as connection:
            job_ids = [
                str(row[0])
                for row in connection.execute(
                    """
                    SELECT job_id FROM execution_jobs
                    WHERE flow_id=?
                      AND status IN ('queued', 'running', 'cancel_requested')
                    ORDER BY queue_sequence
                    """,
                    (normalized_flow,),
                ).fetchall()
            ]
        return tuple(self.cancel(job_id, reason=reason) for job_id in job_ids)

    def acknowledge_cancel(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
    ) -> ExecutionJob:
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            job = self._assert_claim(
                connection,
                job_id,
                worker_id=worker_id,
                claim_token=claim_token,
                allowed_statuses={JobStatus.CANCEL_REQUESTED},
            )
            self._set_terminal(
                connection,
                job.job_id,
                status=JobStatus.CANCELLED,
                now=now,
                cancel_reason=job.cancel_reason,
            )
            self._event(connection, job.job_id, "job.cancelled", now, {})
            return self._require(connection, job.job_id)

    def mark_timed_out(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
    ) -> ExecutionJob:
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            job = self._assert_claim(
                connection,
                job_id,
                worker_id=worker_id,
                claim_token=claim_token,
                allowed_statuses={JobStatus.RUNNING, JobStatus.CANCEL_REQUESTED},
            )
            self._set_terminal(
                connection,
                job.job_id,
                status=JobStatus.TIMED_OUT,
                now=now,
                error_code="job_timeout",
                error_message="execution job exceeded its timeout",
            )
            self._event(connection, job.job_id, "job.timed_out", now, {})
            return self._require(connection, job.job_id)

    def escalate_timeouts(self) -> tuple[ExecutionJob, ...]:
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT job_id FROM execution_jobs
                WHERE timeout_at<=?
                  AND status IN ('queued', 'running', 'cancel_requested')
                ORDER BY queue_sequence
                """,
                (now.isoformat(),),
            ).fetchall()
            changed: list[ExecutionJob] = []
            for row in rows:
                job = self._require(connection, str(row[0]))
                if job.status is JobStatus.QUEUED:
                    self._set_terminal(
                        connection,
                        job.job_id,
                        status=JobStatus.TIMED_OUT,
                        now=now,
                        error_code="job_timeout",
                        error_message="job timed out before claim",
                    )
                else:
                    connection.execute(
                        """
                        UPDATE execution_jobs
                        SET status='cancel_requested', cancel_reason='job_timeout'
                        WHERE job_id=?
                        """,
                        (job.job_id,),
                    )
                changed.append(self._require(connection, job.job_id))
            return tuple(changed)

    def recover_stale(self) -> tuple[ExecutionJob, ...]:
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT job_id FROM execution_jobs
                WHERE (status IN ('running', 'cancel_requested') AND claim_expires_at<=?)
                   OR (status IN ('queued', 'running', 'cancel_requested') AND timeout_at<=?)
                ORDER BY queue_sequence
                """,
                (now.isoformat(), now.isoformat()),
            ).fetchall()
            recovered: list[ExecutionJob] = []
            for row in rows:
                job = self._require(connection, str(row[0]))
                if job.timeout_at <= now.isoformat():
                    self._set_terminal(
                        connection,
                        job.job_id,
                        status=JobStatus.TIMED_OUT,
                        now=now,
                        error_code="job_timeout",
                        error_message="stale job exceeded its timeout",
                    )
                elif job.status is JobStatus.CANCEL_REQUESTED:
                    self._set_terminal(
                        connection,
                        job.job_id,
                        status=JobStatus.CANCELLED,
                        now=now,
                        cancel_reason=job.cancel_reason,
                    )
                else:
                    connection.execute(
                        """
                        UPDATE execution_jobs
                        SET status='queued', claimed_by='', claim_token='',
                            heartbeat_at='', claim_expires_at=''
                        WHERE job_id=? AND status='running'
                        """,
                        (job.job_id,),
                    )
                self._event(connection, job.job_id, "job.recovered", now, {})
                recovered.append(self._require(connection, job.job_id))
            return tuple(recovered)

    def get(self, job_id: str) -> ExecutionJob:
        with self._connect() as connection:
            return self._require(connection, job_id)

    def list_flow(self, flow_id: str) -> tuple[ExecutionJob, ...]:
        with self._connect() as connection:
            return tuple(
                _job_from_row(row)
                for row in connection.execute(
                    """
                    SELECT * FROM execution_jobs
                    WHERE flow_id=? ORDER BY queue_sequence
                    """,
                    (_required(flow_id, "flow_id"),),
                ).fetchall()
            )

    def events(self, job_id: str) -> tuple[dict[str, Any], ...]:
        with self._connect() as connection:
            return tuple(
                {
                    "sequence": int(row["sequence"]),
                    "job_id": str(row["job_id"]),
                    "event_type": str(row["event_type"]),
                    "created_at": str(row["created_at"]),
                    "details": json.loads(str(row["details_json"])),
                }
                for row in connection.execute(
                    """
                    SELECT * FROM execution_job_events
                    WHERE job_id=? ORDER BY sequence
                    """,
                    (str(job_id),),
                ).fetchall()
            )

    def _finish_claimed(
        self,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        fencing_token: int,
        status: JobStatus,
        result_summary: Mapping[str, Any],
        evidence_refs: tuple[str, ...],
        error_code: str = "",
        error_message: str = "",
    ) -> ExecutionJob:
        now = _utc(self._clock(), "clock")
        with self._transaction() as connection:
            job = self._assert_claim(
                connection,
                job_id,
                worker_id=worker_id,
                claim_token=claim_token,
                allowed_statuses={JobStatus.RUNNING},
            )
            if int(fencing_token) != job.fencing_token:
                raise StaleFencingTokenError(
                    f"stale fencing token for job {job.job_id}"
                )
            self._set_terminal(
                connection,
                job.job_id,
                status=status,
                now=now,
                result_summary=result_summary,
                evidence_refs=evidence_refs,
                error_code=error_code,
                error_message=error_message,
            )
            self._event(connection, job.job_id, f"job.{status.value}", now, {})
            return self._require(connection, job.job_id)

    def _assert_claim(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        *,
        worker_id: str,
        claim_token: str,
        allowed_statuses: set[JobStatus],
    ) -> ExecutionJob:
        job = self._require(connection, job_id)
        if (
            job.claimed_by != str(worker_id)
            or job.claim_token != str(claim_token)
            or job.status not in allowed_statuses
        ):
            raise StaleJobClaimError(f"stale or lost claim for job {job.job_id}")
        return job

    def _set_terminal(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        *,
        status: JobStatus,
        now: datetime,
        cancel_reason: str = "",
        result_summary: Mapping[str, Any] | None = None,
        evidence_refs: tuple[str, ...] = (),
        error_code: str = "",
        error_message: str = "",
    ) -> None:
        connection.execute(
            """
            UPDATE execution_jobs
            SET status=?, cancel_reason=?, result_summary_json=?,
                evidence_refs_json=?, error_code=?, error_message=?,
                finished_at=?, claimed_by='', claim_token='',
                heartbeat_at='', claim_expires_at=''
            WHERE job_id=?
            """,
            (
                status.value,
                str(cancel_reason),
                _json(dict(result_summary or {})),
                _json(evidence_refs),
                str(error_code),
                str(error_message),
                now.isoformat(),
                str(job_id),
            ),
        )

    def _require(self, connection: sqlite3.Connection, job_id: str) -> ExecutionJob:
        row = connection.execute(
            "SELECT * FROM execution_jobs WHERE job_id=?",
            (str(job_id),),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown execution job: {job_id}")
        return _job_from_row(row)

    def _event(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        event_type: str,
        now: datetime,
        details: Mapping[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT INTO execution_job_events (
                job_id, event_type, created_at, details_json
            ) VALUES (?, ?, ?, ?)
            """,
            (str(job_id), str(event_type), now.isoformat(), _json(dict(details))),
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=30,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def _transaction(self) -> "_ImmediateTransaction":
        return _ImmediateTransaction(self._connect())


class _ImmediateTransaction:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def __enter__(self) -> sqlite3.Connection:
        self.connection.execute("BEGIN IMMEDIATE")
        return self.connection

    def __exit__(self, exc_type, exc, traceback) -> bool:
        try:
            if exc_type is None:
                self.connection.commit()
            else:
                self.connection.rollback()
        finally:
            self.connection.close()
        return False


def _normalize_request(request: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(request, Mapping):
        raise TypeError("execution job request must be a mapping")
    values: dict[str, Any] = {}
    for name in (
        "flow_id",
        "task_id",
        "action_id",
        "lease_id",
        "capability_id",
        "backend_kind",
    ):
        values[name] = _required(request.get(name), name)
    values["fencing_token"] = _non_negative(
        request.get("fencing_token"), "fencing_token"
    )
    values["truth_version"] = _non_negative(
        request.get("truth_version"), "truth_version"
    )
    scope = _text_tuple(request.get("authorized_scope") or ())
    if not scope:
        raise ValueError("authorized_scope is required")
    values["authorized_scope"] = scope
    values["payload"] = _safe_mapping(request.get("payload") or {}, "payload")
    secret_refs = _text_tuple(request.get("secret_refs") or ())
    if any(not reference.startswith("secret://") for reference in secret_refs):
        raise ValueError("secret reference must use secret:// opaque IDs")
    values["secret_refs"] = secret_refs
    return values


def _safe_mapping(value: Mapping[str, Any], name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    copied = json.loads(_json(dict(value)))
    if _contains_plaintext_secret(copied):
        raise ValueError(f"{name} cannot contain plaintext secrets")
    return copied


def _contains_plaintext_secret(value: Any, *, key: str = "") -> bool:
    sensitive = (
        "password",
        "passwd",
        "secret",
        "token",
        "credential",
        "authorization",
        "cookie",
        "private_key",
    )
    if isinstance(value, Mapping):
        return any(
            any(part in str(name).casefold() for part in sensitive)
            or _contains_plaintext_secret(item, key=str(name))
            for name, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_plaintext_secret(item, key=key) for item in value)
    return False


def _job_from_row(row: sqlite3.Row) -> ExecutionJob:
    return ExecutionJob(
        queue_sequence=int(row["queue_sequence"]),
        job_id=str(row["job_id"]),
        flow_id=str(row["flow_id"]),
        task_id=str(row["task_id"]),
        action_id=str(row["action_id"]),
        lease_id=str(row["lease_id"]),
        fencing_token=int(row["fencing_token"]),
        truth_version=int(row["truth_version"]),
        authorized_scope=tuple(json.loads(str(row["authorized_scope_json"]))),
        capability_id=str(row["capability_id"]),
        backend_kind=str(row["backend_kind"]),
        payload=dict(json.loads(str(row["payload_json"]))),
        secret_refs=tuple(json.loads(str(row["secret_refs_json"]))),
        status=JobStatus(str(row["status"])),
        created_at=str(row["created_at"]),
        available_at=str(row["available_at"]),
        timeout_at=str(row["timeout_at"]),
        attempt=int(row["attempt"]),
        claimed_by=str(row["claimed_by"]),
        claim_token=str(row["claim_token"]),
        heartbeat_at=str(row["heartbeat_at"]),
        claim_expires_at=str(row["claim_expires_at"]),
        cancel_reason=str(row["cancel_reason"]),
        result_summary=dict(json.loads(str(row["result_summary_json"]))),
        evidence_refs=tuple(json.loads(str(row["evidence_refs_json"]))),
        error_code=str(row["error_code"]),
        error_message=str(row["error_message"]),
        finished_at=str(row["finished_at"]),
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _required(value: Any, name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{name} is required")
    return normalized


def _text_tuple(values: Iterable[Any]) -> tuple[str, ...]:
    if isinstance(values, str):
        values = (values,)
    return tuple(
        dict.fromkeys(str(value).strip() for value in values if str(value).strip())
    )


def _non_negative(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be non-negative")
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be non-negative") from exc
    if normalized < 0:
        raise ValueError(f"{name} must be non-negative")
    return normalized


def _positive(value: Any, name: str) -> int:
    normalized = _non_negative(value, name)
    if normalized <= 0:
        raise ValueError(f"{name} must be positive")
    return normalized


def _optional_positive(value: Any, name: str) -> int | None:
    return None if value is None else _positive(value, name)


def _utc(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must return datetime")
    if value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _utc_value(value: datetime | str, name: str) -> datetime:
    if isinstance(value, datetime):
        return _utc(value, name)
    try:
        return _utc(
            datetime.fromisoformat(str(value).replace("Z", "+00:00")),
            name,
        )
    except ValueError as exc:
        raise ValueError(f"{name} must be a UTC timestamp") from exc


_SCHEMA = """
CREATE TABLE IF NOT EXISTS execution_jobs (
    queue_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    flow_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    action_id TEXT NOT NULL,
    lease_id TEXT NOT NULL,
    fencing_token INTEGER NOT NULL,
    truth_version INTEGER NOT NULL,
    authorized_scope_json TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    backend_kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    secret_refs_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    available_at TEXT NOT NULL,
    timeout_at TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    claimed_by TEXT NOT NULL DEFAULT '',
    claim_token TEXT NOT NULL DEFAULT '',
    heartbeat_at TEXT NOT NULL DEFAULT '',
    claim_expires_at TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    result_summary_json TEXT NOT NULL DEFAULT '{}',
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS execution_jobs_claimable
    ON execution_jobs(status, available_at, created_at);
CREATE INDEX IF NOT EXISTS execution_jobs_flow_status
    ON execution_jobs(flow_id, status);
CREATE INDEX IF NOT EXISTS execution_jobs_claim_expiry
    ON execution_jobs(status, claim_expires_at);
CREATE TABLE IF NOT EXISTS execution_job_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    details_json TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES execution_jobs(job_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS execution_job_events_job
    ON execution_job_events(job_id, sequence);
"""
