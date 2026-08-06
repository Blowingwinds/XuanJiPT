"""Durable, redacted tool-call state transitions bound to Flow identity."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
import json
from typing import Any, Iterable, Mapping

from ..flow.models import NewFlowEvent


class ToolCallStatus(StrEnum):
    QUEUED = "queued"
    STARTED = "started"
    OUTPUT_AVAILABLE = "output_available"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_TOOL_CALL_STATUSES = frozenset(
    {
        ToolCallStatus.COMPLETED,
        ToolCallStatus.FAILED,
        ToolCallStatus.CANCELLED,
    }
)

_LEGAL_TRANSITIONS = {
    ToolCallStatus.QUEUED: frozenset({ToolCallStatus.STARTED}),
    ToolCallStatus.STARTED: frozenset({ToolCallStatus.OUTPUT_AVAILABLE, *TERMINAL_TOOL_CALL_STATUSES}),
    ToolCallStatus.OUTPUT_AVAILABLE: frozenset(TERMINAL_TOOL_CALL_STATUSES),
}
_FORBIDDEN_SUMMARY_KEYS = {
    "raw_stdout",
    "raw_stderr",
    "stdout",
    "stderr",
    "argv",
    "command",
    "shell",
    "secret",
    "token",
    "password",
    "credential",
    "authorization",
}


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    sequence: int
    flow_id: str
    task_id: str
    action_id: str
    tool_call_id: str
    tool_id: str
    status: ToolCallStatus
    truth_version: int
    lease_id: str
    fencing_token: int
    summary: dict[str, Any]
    evidence_refs: tuple[str, ...]
    created_at: str
    updated_at: str


class ToolCallStore:
    """A small repository that must be used inside an active Flow UnitOfWork."""

    def __init__(self, flow_store: Any) -> None:
        self.store = flow_store

    def transition(
        self,
        uow: Any,
        *,
        flow_id: str,
        task_id: str,
        action_id: str,
        tool_call_id: str,
        tool_id: str,
        next_status: ToolCallStatus | str,
        truth_version: int,
        lease_id: str,
        fencing_token: int,
        summary: Mapping[str, Any] | None = None,
        evidence_refs: Iterable[str] = (),
    ) -> ToolCallRecord:
        uow.ensure_active()
        identity = _identity(flow_id, task_id, action_id, tool_call_id, tool_id, lease_id)
        status = _status(next_status)
        if int(truth_version) < 0 or isinstance(truth_version, bool):
            raise ValueError("truth_version must be non-negative")
        if int(fencing_token) < 0 or isinstance(fencing_token, bool):
            raise ValueError("fencing_token must be non-negative")
        normalized_summary = _safe_summary(summary or {})
        references = _references(evidence_refs)
        connection = uow.connection
        current = connection.execute(
            "SELECT * FROM tool_calls WHERE tool_call_id=?",
            (identity[3],),
        ).fetchone()
        if current is not None:
            current_record = _record_from_row(current)
            if (
                current_record.flow_id,
                current_record.task_id,
                current_record.action_id,
                current_record.tool_id,
                current_record.lease_id,
            ) != (identity[0], identity[1], identity[2], identity[4], identity[5]):
                raise ValueError("tool call identity mismatch")
            if (
                current_record.truth_version != int(truth_version)
                or current_record.fencing_token != int(fencing_token)
            ):
                raise ValueError("stale tool call truth or fencing token")
            if current_record.status is status:
                return current_record
            if status not in _LEGAL_TRANSITIONS.get(current_record.status, frozenset()):
                raise ValueError(
                    f"illegal tool call transition: {current_record.status.value}->{status.value}"
                )
        elif status is not ToolCallStatus.QUEUED:
            raise ValueError(f"illegal tool call transition: missing->%s" % status.value)

        now = _now()
        if current is None:
            connection.execute(
                """
                INSERT INTO tool_calls(
                    tool_call_id, flow_id, task_id, action_id, tool_id, status,
                    truth_version, lease_id, fencing_token, summary_json,
                    evidence_refs_json, sequence, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    identity[3], identity[0], identity[1], identity[2], identity[4],
                    status.value, int(truth_version), identity[5], int(fencing_token),
                    _json(normalized_summary), _json(references), now, now,
                ),
            )
        cursor = connection.execute(
            """
            INSERT INTO tool_call_transitions(
                tool_call_id, flow_id, task_id, action_id, tool_id, status,
                truth_version, lease_id, fencing_token, summary_json,
                evidence_refs_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                identity[3], identity[0], identity[1], identity[2], identity[4],
                status.value, int(truth_version), identity[5], int(fencing_token),
                _json(normalized_summary), _json(references), now,
            ),
        )
        sequence = int(cursor.lastrowid)
        connection.execute(
            """
            UPDATE tool_calls
            SET status=?, summary_json=?, evidence_refs_json=?, sequence=?, updated_at=?
            WHERE tool_call_id=?
            """,
            (
                status.value,
                _json(normalized_summary),
                _json(references),
                sequence,
                now,
                identity[3],
            ),
        )
        uow.events.append(
            NewFlowEvent(
                flow_id=identity[0],
                task_id=identity[1],
                action_id=identity[2],
                event_type=f"tool_call.{status.value}",
                source="tool_call_store",
                payload={
                    "tool_call_id": identity[3],
                    "tool_id": identity[4],
                    "status": status.value,
                    "truth_version": int(truth_version),
                    "lease_id": identity[5],
                    "fencing_token": int(fencing_token),
                    "summary": deepcopy(normalized_summary),
                    "evidence_refs": list(references),
                },
            )
        )
        return ToolCallRecord(
            sequence=sequence,
            flow_id=identity[0],
            task_id=identity[1],
            action_id=identity[2],
            tool_call_id=identity[3],
            tool_id=identity[4],
            status=status,
            truth_version=int(truth_version),
            lease_id=identity[5],
            fencing_token=int(fencing_token),
            summary=deepcopy(normalized_summary),
            evidence_refs=references,
            created_at=_created_at_for(connection, identity[3]),
            updated_at=now,
        )

    def replay(self, flow_id: str, *, after_sequence: int = 0) -> tuple[ToolCallRecord, ...]:
        normalized = _required(flow_id, "flow_id")
        with self.store._lock:
            self.store._ensure_open()
            rows = self.store.connection.execute(
                """
                SELECT * FROM tool_call_transitions
                WHERE flow_id=? AND sequence>? ORDER BY sequence
                """,
                (normalized, int(after_sequence)),
            ).fetchall()
            return tuple(_record_from_transition(row) for row in rows)


def _identity(flow_id: str, task_id: str, action_id: str, tool_call_id: str, tool_id: str, lease_id: str) -> tuple[str, ...]:
    values = tuple(str(value).strip() for value in (flow_id, task_id, action_id, tool_call_id, tool_id, lease_id))
    if not all(values):
        raise ValueError("tool call identity is required")
    return values


def _status(value: ToolCallStatus | str) -> ToolCallStatus:
    try:
        return value if isinstance(value, ToolCallStatus) else ToolCallStatus(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"unsupported tool call status: {value}") from exc


def _safe_summary(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("summary must be an object")

    def walk(item: Any) -> Any:
        if isinstance(item, Mapping):
            result: dict[str, Any] = {}
            for key, nested in item.items():
                key_text = str(key)
                if any(part in key_text.casefold() for part in _FORBIDDEN_SUMMARY_KEYS):
                    raise ValueError("raw tool output or secret fields are not allowed")
                result[key_text] = walk(nested)
            return result
        if isinstance(item, (list, tuple)):
            return [walk(nested) for nested in item[:100]]
        if isinstance(item, str):
            if len(item) > 4096:
                return f"{item[:4096]}[TRUNCATED]"
            return item
        if item is None or isinstance(item, (bool, int, float)):
            return item
        raise ValueError("summary contains unsupported value")

    return walk(value)


def _references(values: Iterable[str]) -> tuple[str, ...]:
    result = tuple(str(value).strip() for value in values if str(value).strip())
    if any(not value.startswith(("sha256:", "evidence://")) for value in result):
        raise ValueError("evidence references must be opaque evidence refs")
    return tuple(dict.fromkeys(result))


def _record_from_row(row: Any) -> ToolCallRecord:
    return ToolCallRecord(
        sequence=int(row["sequence"]),
        flow_id=str(row["flow_id"]),
        task_id=str(row["task_id"]),
        action_id=str(row["action_id"]),
        tool_call_id=str(row["tool_call_id"]),
        tool_id=str(row["tool_id"]),
        status=ToolCallStatus(str(row["status"])),
        truth_version=int(row["truth_version"]),
        lease_id=str(row["lease_id"]),
        fencing_token=int(row["fencing_token"]),
        summary=json.loads(str(row["summary_json"])),
        evidence_refs=tuple(json.loads(str(row["evidence_refs_json"]))),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _record_from_transition(row: Any) -> ToolCallRecord:
    record = _record_from_row_with_transition(row)
    return record


def _record_from_row_with_transition(row: Any) -> ToolCallRecord:
    return ToolCallRecord(
        sequence=int(row["sequence"]),
        flow_id=str(row["flow_id"]),
        task_id=str(row["task_id"]),
        action_id=str(row["action_id"]),
        tool_call_id=str(row["tool_call_id"]),
        tool_id=str(row["tool_id"]),
        status=ToolCallStatus(str(row["status"])),
        truth_version=int(row["truth_version"]),
        lease_id=str(row["lease_id"]),
        fencing_token=int(row["fencing_token"]),
        summary=json.loads(str(row["summary_json"])),
        evidence_refs=tuple(json.loads(str(row["evidence_refs_json"]))),
        created_at=str(row["created_at"]),
        updated_at=str(row["created_at"]),
    )


def _created_at_for(connection: Any, tool_call_id: str) -> str:
    row = connection.execute(
        "SELECT created_at FROM tool_calls WHERE tool_call_id=?",
        (tool_call_id,),
    ).fetchone()
    return str(row["created_at"])


def _required(value: Any, label: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise ValueError(f"{label} is required")
    return normalized


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
