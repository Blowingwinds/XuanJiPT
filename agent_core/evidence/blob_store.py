"""Encrypted, content-addressed evidence blobs with Flow ownership metadata."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sqlite3
from threading import RLock
from typing import Any, BinaryIO, Callable, Iterable, Mapping
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from .blob_models import EvidenceAuthorization, EvidenceRef
from .redaction import redact_preview as redact_evidence_preview


_REFERENCE = re.compile(r"^sha256:([0-9a-f]{64})$")


class EvidenceBlobStore:
    def __init__(
        self,
        evidence_root: str | Path,
        *,
        database_path: str | Path,
        encryption_key: bytes | str | None = None,
        max_blob_bytes: int = 10 * 1024 * 1024,
        max_read_bytes: int = 1024 * 1024,
        preview_bytes: int = 4096,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.evidence_root = Path(evidence_root).resolve()
        self.evidence_root.mkdir(parents=True, exist_ok=True)
        self._blob_root = self.evidence_root / "blobs"
        self._blob_root.mkdir(parents=True, exist_ok=True)
        source_database = Path(database_path)
        self.database_path = (
            source_database
            if source_database.name.endswith(".evidence.sqlite")
            else source_database.with_name(f"{source_database.stem}.evidence.sqlite")
        ).resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_blob_bytes = _positive(max_blob_bytes, "max_blob_bytes")
        self.max_read_bytes = _positive(max_read_bytes, "max_read_bytes")
        self.preview_bytes = _positive(preview_bytes, "preview_bytes")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._fernet = Fernet(self._load_or_create_key(encryption_key))
        self._connection = sqlite3.connect(
            str(self.database_path),
            timeout=30,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA foreign_keys=ON")
        self._connection.execute("PRAGMA busy_timeout=30000")
        self._initialize_schema()

    def put(
        self,
        stream: bytes | bytearray | memoryview | BinaryIO | Iterable[bytes],
        metadata: Mapping[str, Any],
    ) -> EvidenceRef:
        values = _normalize_metadata(metadata)
        payload, bounded = _read_bounded(stream, self.max_blob_bytes)
        digest = hashlib.sha256(payload).hexdigest()
        evidence_ref = f"sha256:{digest}"
        truncated = bool(values["truncated"] or bounded)
        relative_location = Path("blobs") / digest[:2] / f"{digest}.blob"
        location = self.evidence_root / relative_location
        encrypted = self._fernet.encrypt(payload)

        with self._lock:
            if not location.exists():
                location.parent.mkdir(parents=True, exist_ok=True)
                temporary = location.with_name(f".{location.name}.{uuid4().hex}.tmp")
                try:
                    temporary.write_bytes(encrypted)
                    os.replace(temporary, location)
                finally:
                    with suppress(FileNotFoundError):
                        temporary.unlink()
            created_at = _utc_iso(self._clock(), "clock")
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                self._connection.execute(
                    """
                    INSERT OR IGNORE INTO evidence_blobs (
                        evidence_ref, sha256, encrypted_location,
                        encrypted_byte_count, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        evidence_ref,
                        digest,
                        relative_location.as_posix(),
                        len(encrypted),
                        created_at,
                    ),
                )
                self._connection.execute(
                    """
                    INSERT INTO evidence_owners (
                        evidence_ref, flow_id, task_id, action_id, stream_name,
                        media_type, byte_count, truncated, retention_deadline,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(evidence_ref, flow_id, task_id, action_id, stream_name)
                    DO UPDATE SET
                        media_type = excluded.media_type,
                        byte_count = excluded.byte_count,
                        truncated = MAX(evidence_owners.truncated, excluded.truncated),
                        retention_deadline = CASE
                            WHEN evidence_owners.retention_deadline > excluded.retention_deadline
                            THEN evidence_owners.retention_deadline
                            ELSE excluded.retention_deadline
                        END
                    """,
                    (
                        evidence_ref,
                        values["flow_id"],
                        values["task_id"],
                        values["action_id"],
                        values["stream_name"],
                        values["media_type"],
                        len(payload),
                        int(truncated),
                        values["retention_deadline"],
                        created_at,
                    ),
                )
                self._connection.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.Error):
                    self._connection.execute("ROLLBACK")
                raise

        return EvidenceRef(
            evidence_ref=evidence_ref,
            sha256=digest,
            media_type=values["media_type"],
            byte_count=len(payload),
            truncated=truncated,
            flow_id=values["flow_id"],
            task_id=values["task_id"],
            action_id=values["action_id"],
            retention_deadline=values["retention_deadline"],
            stream_name=values["stream_name"],
        )

    def get(
        self,
        reference: EvidenceRef | str,
        authorization: EvidenceAuthorization | Mapping[str, Any],
        *,
        max_bytes: int | None = None,
    ) -> bytes:
        limit = self.max_read_bytes if max_bytes is None else _positive(
            max_bytes, "max_bytes"
        )
        if limit > self.max_read_bytes:
            raise ValueError(
                f"max_bytes cannot exceed configured limit {self.max_read_bytes}"
            )
        row = self._authorized_row(reference, authorization)
        location = self._resolve_location(str(row["encrypted_location"]))
        try:
            encrypted = location.read_bytes()
        except FileNotFoundError as exc:
            raise KeyError(f"evidence reference not found: {row['evidence_ref']}") from exc
        try:
            payload = self._fernet.decrypt(encrypted)
        except InvalidToken as exc:
            raise ValueError("evidence blob integrity check failed") from exc
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sha256"]:
            raise ValueError("evidence blob digest mismatch")
        return payload[:limit]

    def metadata(
        self,
        reference: EvidenceRef | str,
        authorization: EvidenceAuthorization | Mapping[str, Any],
    ) -> dict[str, Any]:
        row = self._authorized_row(reference, authorization)
        return {
            "evidence_ref": str(row["evidence_ref"]),
            "sha256": str(row["sha256"]),
            "media_type": str(row["media_type"]),
            "byte_count": int(row["byte_count"]),
            "truncated": bool(row["truncated"]),
            "flow_id": str(row["flow_id"]),
            "task_id": str(row["task_id"]),
            "action_id": str(row["action_id"]),
            "stream_name": str(row["stream_name"]),
            "retention_deadline": str(row["retention_deadline"]),
            "encrypted_at_rest": True,
            "encrypted_location": str(row["encrypted_location"]),
        }

    def redacted_preview(
        self,
        reference: EvidenceRef | str,
        authorization: EvidenceAuthorization | Mapping[str, Any] | None = None,
    ) -> str:
        if authorization is None:
            if not isinstance(reference, EvidenceRef):
                raise ValueError(
                    "authorization is required when previewing a string reference"
                )
            authorization = EvidenceAuthorization(
                flow_id=reference.flow_id,
                task_id=reference.task_id,
                action_ids=(reference.action_id,),
            )
        row = self._authorized_row(reference, authorization)
        payload = self.get(
            reference,
            authorization,
            max_bytes=min(self.preview_bytes, self.max_read_bytes),
        )
        return redact_evidence_preview(
            payload,
            str(row["media_type"]),
            max_chars=self.preview_bytes,
        )

    def delete_flow(self, flow_id: str) -> int:
        normalized_flow_id = str(flow_id).strip()
        if not normalized_flow_id:
            raise ValueError("flow_id is required")
        with self._lock:
            rows = self._connection.execute(
                "SELECT DISTINCT evidence_ref FROM evidence_owners WHERE flow_id = ?",
                (normalized_flow_id,),
            ).fetchall()
            count = int(
                self._connection.execute(
                    "SELECT COUNT(*) FROM evidence_owners WHERE flow_id = ?",
                    (normalized_flow_id,),
                ).fetchone()[0]
            )
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                self._connection.execute(
                    "DELETE FROM evidence_owners WHERE flow_id = ?",
                    (normalized_flow_id,),
                )
                locations = self._delete_unowned_metadata(
                    tuple(str(row[0]) for row in rows)
                )
                self._connection.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.Error):
                    self._connection.execute("ROLLBACK")
                raise
            self._unlink_locations(locations)
            return count

    def delete_expired(self, *, now: datetime | None = None) -> int:
        timestamp = _utc_iso(now or self._clock(), "now")
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT DISTINCT evidence_ref
                FROM evidence_owners
                WHERE retention_deadline <= ?
                """,
                (timestamp,),
            ).fetchall()
            count = int(
                self._connection.execute(
                    "SELECT COUNT(*) FROM evidence_owners WHERE retention_deadline <= ?",
                    (timestamp,),
                ).fetchone()[0]
            )
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                self._connection.execute(
                    "DELETE FROM evidence_owners WHERE retention_deadline <= ?",
                    (timestamp,),
                )
                locations = self._delete_unowned_metadata(
                    tuple(str(row[0]) for row in rows)
                )
                self._connection.execute("COMMIT")
            except Exception:
                with suppress(sqlite3.Error):
                    self._connection.execute("ROLLBACK")
                raise
            self._unlink_locations(locations)
            return count

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "EvidenceBlobStore":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _authorized_row(
        self,
        reference: EvidenceRef | str,
        authorization: EvidenceAuthorization | Mapping[str, Any],
    ) -> sqlite3.Row:
        evidence_ref, stream_name = _normalize_reference(reference)
        auth = EvidenceAuthorization.from_value(authorization)
        with self._lock:
            exists = self._connection.execute(
                "SELECT 1 FROM evidence_blobs WHERE evidence_ref = ?",
                (evidence_ref,),
            ).fetchone()
            if exists is None:
                raise KeyError(f"evidence reference not found: {evidence_ref}")
            clauses = ["owner.evidence_ref = ?", "owner.flow_id = ?"]
            parameters: list[Any] = [evidence_ref, auth.flow_id]
            if auth.task_id:
                clauses.append("owner.task_id = ?")
                parameters.append(auth.task_id)
            if auth.action_ids:
                placeholders = ",".join("?" for _ in auth.action_ids)
                clauses.append(f"owner.action_id IN ({placeholders})")
                parameters.extend(auth.action_ids)
            if stream_name:
                clauses.append("owner.stream_name = ?")
                parameters.append(stream_name)
            row = self._connection.execute(
                f"""
                SELECT owner.*, blob.sha256, blob.encrypted_location
                FROM evidence_owners AS owner
                JOIN evidence_blobs AS blob USING (evidence_ref)
                WHERE {' AND '.join(clauses)}
                ORDER BY owner.created_at, owner.stream_name
                LIMIT 1
                """,
                tuple(parameters),
            ).fetchone()
            if row is None:
                raise PermissionError(
                    f"not authorized for evidence reference: {evidence_ref}"
                )
            if str(row["retention_deadline"]) <= _utc_iso(self._clock(), "clock"):
                self.delete_expired()
                raise KeyError(f"evidence reference not found: {evidence_ref}")
            return row

    def _delete_unowned_metadata(
        self,
        evidence_refs: tuple[str, ...],
    ) -> tuple[str, ...]:
        locations: list[str] = []
        for evidence_ref in evidence_refs:
            owned = self._connection.execute(
                "SELECT 1 FROM evidence_owners WHERE evidence_ref = ? LIMIT 1",
                (evidence_ref,),
            ).fetchone()
            if owned is not None:
                continue
            blob = self._connection.execute(
                """
                SELECT encrypted_location FROM evidence_blobs
                WHERE evidence_ref = ?
                """,
                (evidence_ref,),
            ).fetchone()
            self._connection.execute(
                "DELETE FROM evidence_blobs WHERE evidence_ref = ?",
                (evidence_ref,),
            )
            if blob is not None:
                locations.append(str(blob[0]))
        return tuple(locations)

    def _unlink_locations(self, locations: tuple[str, ...]) -> None:
        for relative_location in locations:
            with suppress(FileNotFoundError):
                self._resolve_location(relative_location).unlink()

    def _resolve_location(self, relative_location: str) -> Path:
        location = (self.evidence_root / relative_location).resolve()
        if self.evidence_root not in location.parents:
            raise ValueError("evidence location escapes configured root")
        return location

    def _load_or_create_key(self, provided: bytes | str | None) -> bytes:
        if provided is not None:
            return provided.encode("ascii") if isinstance(provided, str) else bytes(provided)
        key_path = self.evidence_root / ".evidence.key"
        try:
            descriptor = os.open(
                key_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError:
            return key_path.read_bytes().strip()
        key = Fernet.generate_key()
        try:
            os.write(descriptor, key)
        finally:
            os.close(descriptor)
        return key

    def _initialize_schema(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS evidence_blobs (
                evidence_ref TEXT PRIMARY KEY,
                sha256 TEXT NOT NULL UNIQUE,
                encrypted_location TEXT NOT NULL UNIQUE,
                encrypted_byte_count INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS evidence_owners (
                evidence_ref TEXT NOT NULL,
                flow_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                stream_name TEXT NOT NULL DEFAULT '',
                media_type TEXT NOT NULL,
                byte_count INTEGER NOT NULL,
                truncated INTEGER NOT NULL CHECK (truncated IN (0, 1)),
                retention_deadline TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (
                    evidence_ref, flow_id, task_id, action_id, stream_name
                ),
                FOREIGN KEY (evidence_ref)
                    REFERENCES evidence_blobs(evidence_ref) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS evidence_owners_flow
                ON evidence_owners(flow_id);
            CREATE INDEX IF NOT EXISTS evidence_owners_retention
                ON evidence_owners(retention_deadline);
            """
        )


def _normalize_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(metadata, Mapping):
        raise TypeError("evidence metadata must be a mapping")
    result: dict[str, Any] = {}
    for name in ("flow_id", "task_id", "action_id", "media_type"):
        value = str(metadata.get(name) or "").strip()
        if not value:
            raise ValueError(f"{name} is required")
        result[name] = value
    deadline = _parse_utc(metadata.get("retention_deadline"), "retention_deadline")
    result["retention_deadline"] = deadline.isoformat()
    result["truncated"] = bool(metadata.get("truncated", False))
    result["stream_name"] = str(metadata.get("stream_name") or "").strip()
    return result


def _normalize_reference(reference: EvidenceRef | str) -> tuple[str, str]:
    stream_name = reference.stream_name if isinstance(reference, EvidenceRef) else ""
    value = str(reference)
    if _REFERENCE.fullmatch(value) is None:
        raise ValueError("evidence reference must be sha256:<64 lowercase hex>")
    return value, stream_name


def _read_bounded(
    stream: bytes | bytearray | memoryview | BinaryIO | Iterable[bytes],
    limit: int,
) -> tuple[bytes, bool]:
    if isinstance(stream, (bytes, bytearray, memoryview)):
        raw = bytes(stream)
        return raw[:limit], len(raw) > limit
    chunks: list[bytes] = []
    total = 0
    if hasattr(stream, "read"):
        while total <= limit:
            chunk = stream.read(min(65536, limit + 1 - total))
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise TypeError("evidence stream must produce bytes")
            value = bytes(chunk)
            chunks.append(value)
            total += len(value)
    else:
        for chunk in stream:
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise TypeError("evidence stream must produce bytes")
            value = bytes(chunk)
            remaining = limit + 1 - total
            if remaining <= 0:
                break
            chunks.append(value[:remaining])
            total += min(len(value), remaining)
            if len(value) > remaining:
                break
    raw = b"".join(chunks)
    return raw[:limit], len(raw) > limit


def _parse_utc(value: Any, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be a UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{name} must be a UTC timestamp")
    return parsed


def _utc_iso(value: datetime, name: str) -> str:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must return datetime")
    if value.tzinfo is None or value.utcoffset() != timezone.utc.utcoffset(value):
        raise ValueError(f"{name} must be UTC")
    return value.isoformat()


def _positive(value: int, name: str) -> int:
    normalized = int(value)
    if isinstance(value, bool) or normalized <= 0:
        raise ValueError(f"{name} must be positive")
    return normalized
