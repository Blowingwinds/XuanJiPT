"""Cross-process Action lease arbitration backed by SQLite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable
from uuid import uuid4

from knowledge_base.loaders import load_yaml

from .leases import LeaseManager, _leases_conflict


_SCHEMA = """
CREATE TABLE IF NOT EXISTS action_leases (
    fencing_token INTEGER PRIMARY KEY AUTOINCREMENT,
    lease_id TEXT NOT NULL UNIQUE,
    namespace TEXT NOT NULL,
    action_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    lease_type TEXT NOT NULL,
    conflict_scope TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    truth_version INTEGER NOT NULL,
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL,
    released_at TEXT,
    release_reason TEXT,
    expired_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_action_leases_active
ON action_leases(namespace, status, target_id, resource_key, expires_at);

CREATE TABLE IF NOT EXISTS action_lease_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    namespace TEXT NOT NULL,
    event_type TEXT NOT NULL,
    action_id TEXT NOT NULL,
    lease_id TEXT,
    timestamp TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_action_lease_events_namespace
ON action_lease_events(namespace, sequence);
"""


class SQLiteLeaseManager(LeaseManager):
    def __init__(
        self,
        database_path: str | Path,
        *,
        namespace: str,
        clock: Callable[[], datetime] | None = None,
        lease_policy: dict[str, Any] | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.namespace = str(namespace).strip()
        if not self.namespace:
            raise ValueError("lease namespace is required")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._policy = lease_policy or load_yaml(
            "knowledge_base/policies/lease_policy.yaml"
        )
        with self._connect() as connection:
            connection.executescript(_SCHEMA)

    def acquire(
        self,
        request: dict[str, Any],
        *,
        current_truth_version: int,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        now = _utc(self._clock())
        requested_truth_version = int(request.get("truth_version", -1))
        with self._transaction() as connection:
            self._expire_stale_in_transaction(connection, now)
            if requested_truth_version != int(current_truth_version):
                self._record_event(
                    connection,
                    "lease_rejected",
                    action_id=str(request.get("action_id") or ""),
                    lease_id=None,
                    timestamp=now,
                    details={
                        "requested_truth_version": requested_truth_version,
                        "current_truth_version": int(current_truth_version),
                    },
                )
                return {
                    "acquired": False,
                    "reason": "stale_truth_version",
                    "conflicts": [],
                    "lease": None,
                }

            active = [
                _lease_from_row(row)
                for row in connection.execute(
                    """
                    SELECT * FROM action_leases
                    WHERE namespace=? AND status='active'
                    ORDER BY fencing_token
                    """,
                    (self.namespace,),
                ).fetchall()
            ]
            conflicting_ids = [
                lease["lease_id"]
                for lease in active
                if _leases_conflict(request, lease)
            ]
            if conflicting_ids:
                self._record_event(
                    connection,
                    "lease_rejected",
                    action_id=str(request.get("action_id") or ""),
                    lease_id=None,
                    timestamp=now,
                    details={
                        "reason": "lease_conflict",
                        "conflicts": conflicting_ids,
                    },
                )
                return {
                    "acquired": False,
                    "reason": "lease_conflict",
                    "conflicts": conflicting_ids,
                    "lease": None,
                }

            ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl(request)
            if int(ttl) <= 0:
                raise ValueError("ttl_seconds must be positive")
            lease_id = f"lease-{uuid4().hex}"
            acquired_at = now.isoformat()
            expires_at = (now + timedelta(seconds=int(ttl))).isoformat()
            cursor = connection.execute(
                """
                INSERT INTO action_leases (
                    lease_id, namespace, action_id, agent_id, target_id,
                    resource_key, lease_type, conflict_scope, risk_level,
                    truth_version, acquired_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active')
                """,
                (
                    lease_id,
                    self.namespace,
                    str(request.get("action_id") or ""),
                    str(request.get("agent_id") or ""),
                    str(request.get("target_id") or ""),
                    str(request.get("resource_key") or ""),
                    str(request.get("lease_type") or ""),
                    str(request.get("conflict_scope") or ""),
                    str(request.get("risk_level") or "low"),
                    requested_truth_version,
                    acquired_at,
                    expires_at,
                ),
            )
            fencing_token = int(cursor.lastrowid)
            lease = {
                "lease_id": lease_id,
                "fencing_token": fencing_token,
                "action_id": str(request.get("action_id") or ""),
                "agent_id": str(request.get("agent_id") or ""),
                "target_id": str(request.get("target_id") or ""),
                "resource_key": str(request.get("resource_key") or ""),
                "lease_type": str(request.get("lease_type") or ""),
                "conflict_scope": str(request.get("conflict_scope") or ""),
                "risk_level": str(request.get("risk_level") or "low"),
                "truth_version": requested_truth_version,
                "acquired_at": acquired_at,
                "expires_at": expires_at,
                "status": "active",
            }
            self._record_event(
                connection,
                "lease_acquired",
                action_id=lease["action_id"],
                lease_id=lease_id,
                timestamp=now,
                details={
                    "lease_type": lease["lease_type"],
                    "resource_key": lease["resource_key"],
                    "truth_version": requested_truth_version,
                    "fencing_token": fencing_token,
                },
            )
            return {
                "acquired": True,
                "reason": "acquired",
                "conflicts": [],
                "lease": lease,
            }

    def release(self, lease_id: str, *, reason: str) -> dict[str, Any]:
        now = _utc(self._clock())
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM action_leases WHERE namespace=? AND lease_id=?",
                (self.namespace, str(lease_id)),
            ).fetchone()
            if row is None:
                return {"released": False, "reason": "unknown_lease", "lease": None}
            lease = _lease_from_row(row)
            if lease["status"] != "active":
                return {
                    "released": False,
                    "reason": "lease_not_active",
                    "lease": lease,
                }
            connection.execute(
                """
                UPDATE action_leases
                SET status='released', released_at=?, release_reason=?
                WHERE namespace=? AND lease_id=? AND status='active'
                """,
                (now.isoformat(), str(reason), self.namespace, str(lease_id)),
            )
            self._record_event(
                connection,
                "lease_released",
                action_id=lease["action_id"],
                lease_id=str(lease_id),
                timestamp=now,
                details={"reason": str(reason)},
            )
            updated = connection.execute(
                "SELECT * FROM action_leases WHERE namespace=? AND lease_id=?",
                (self.namespace, str(lease_id)),
            ).fetchone()
            return {
                "released": True,
                "reason": str(reason),
                "lease": _lease_from_row(updated),
            }

    def expire_stale(self) -> list[dict[str, Any]]:
        with self._transaction() as connection:
            return self._expire_stale_in_transaction(
                connection,
                _utc(self._clock()),
            )

    def get(self, lease_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM action_leases WHERE namespace=? AND lease_id=?",
                (self.namespace, str(lease_id)),
            ).fetchone()
            return _lease_from_row(row) if row is not None else None

    def active_leases(self) -> list[dict[str, Any]]:
        self.expire_stale()
        with self._connect() as connection:
            return [
                _lease_from_row(row)
                for row in connection.execute(
                    """
                    SELECT * FROM action_leases
                    WHERE namespace=? AND status='active'
                    ORDER BY fencing_token
                    """,
                    (self.namespace,),
                ).fetchall()
            ]

    def events(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM action_lease_events
                WHERE namespace=? ORDER BY sequence
                """,
                (self.namespace,),
            ).fetchall()
            return [
                {
                    "event_id": f"lease-event-{int(row['sequence']):08d}",
                    "namespace": str(row["namespace"]),
                    "event_type": str(row["event_type"]),
                    "action_id": str(row["action_id"]),
                    "lease_id": row["lease_id"],
                    "timestamp": str(row["timestamp"]),
                    "details": json.loads(str(row["details_json"])),
                }
                for row in rows
            ]

    def _expire_stale_in_transaction(
        self,
        connection: sqlite3.Connection,
        now: datetime,
    ) -> list[dict[str, Any]]:
        rows = connection.execute(
            """
            SELECT * FROM action_leases
            WHERE namespace=? AND status='active' AND expires_at<=?
            ORDER BY fencing_token
            """,
            (self.namespace, now.isoformat()),
        ).fetchall()
        expired: list[dict[str, Any]] = []
        for row in rows:
            lease = _lease_from_row(row)
            connection.execute(
                """
                UPDATE action_leases SET status='expired', expired_at=?
                WHERE namespace=? AND lease_id=? AND status='active'
                """,
                (now.isoformat(), self.namespace, lease["lease_id"]),
            )
            lease["status"] = "expired"
            lease["expired_at"] = now.isoformat()
            expired.append(lease)
            self._record_event(
                connection,
                "lease_expired",
                action_id=lease["action_id"],
                lease_id=lease["lease_id"],
                timestamp=now,
                details={"expires_at": lease["expires_at"]},
            )
        return expired

    def _default_ttl(self, request: dict[str, Any]) -> int:
        policy = self._policy.get("lease", {})
        if request.get("lease_type") == "approval_locked":
            return int(policy.get("approval_lock_ttl_seconds", 300))
        return int(policy.get("default_ttl_seconds", 30))

    def _record_event(
        self,
        connection: sqlite3.Connection,
        event_type: str,
        *,
        action_id: str,
        lease_id: str | None,
        timestamp: datetime,
        details: dict[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT INTO action_lease_events (
                namespace, event_type, action_id, lease_id, timestamp, details_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                self.namespace,
                event_type,
                action_id,
                lease_id,
                timestamp.isoformat(),
                json.dumps(details, ensure_ascii=False, sort_keys=True),
            ),
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=5.0,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _transaction(self):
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


def _lease_from_row(row: sqlite3.Row) -> dict[str, Any]:
    lease = {
        "lease_id": str(row["lease_id"]),
        "fencing_token": int(row["fencing_token"]),
        "action_id": str(row["action_id"]),
        "agent_id": str(row["agent_id"]),
        "target_id": str(row["target_id"]),
        "resource_key": str(row["resource_key"]),
        "lease_type": str(row["lease_type"]),
        "conflict_scope": str(row["conflict_scope"]),
        "risk_level": str(row["risk_level"]),
        "truth_version": int(row["truth_version"]),
        "acquired_at": str(row["acquired_at"]),
        "expires_at": str(row["expires_at"]),
        "status": str(row["status"]),
    }
    for name in ("released_at", "release_reason", "expired_at"):
        if row[name] is not None:
            lease[name] = str(row[name])
    return lease


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
