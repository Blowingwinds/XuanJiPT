"""Lifecycle wrapper for durable LangGraph SQLite checkpoints."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
from threading import RLock
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver


class CheckpointError(RuntimeError):
    pass


class CheckpointNotFoundError(CheckpointError):
    pass


class CheckpointCorruptError(CheckpointError):
    pass


class CheckpointClosedError(CheckpointError):
    pass


@dataclass(frozen=True, slots=True)
class CheckpointReference:
    thread_id: str
    checkpoint_id: str
    checkpoint_ns: str
    parent_checkpoint_id: str | None
    checkpoint_hash: str
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "checkpoint_id": self.checkpoint_id,
            "checkpoint_ns": self.checkpoint_ns,
            "parent_checkpoint_id": self.parent_checkpoint_id,
            "checkpoint_hash": self.checkpoint_hash,
            "metadata": dict(self.metadata),
        }


class FlowCheckpointManager:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.connection: sqlite3.Connection | None = None
        self._saver: SqliteSaver | None = None
        try:
            connection = sqlite3.connect(
                str(self.path),
                check_same_thread=False,
            )
            connection.execute("PRAGMA busy_timeout=5000")
            saver = SqliteSaver(connection)
            saver.setup()
        except sqlite3.DatabaseError as exc:
            try:
                connection.close()  # type: ignore[possibly-undefined]
            except (NameError, sqlite3.Error):
                pass
            raise CheckpointCorruptError(
                f"checkpoint database is corrupt: {self.path}"
            ) from exc
        self.connection = connection
        self._saver = saver

    @property
    def saver(self) -> SqliteSaver:
        self._ensure_open()
        assert self._saver is not None
        return self._saver

    def setup(self) -> None:
        with self._lock:
            self.saver.setup()

    def inspect(self, thread_id: str) -> CheckpointReference:
        if not str(thread_id).strip():
            raise ValueError("thread_id is required")
        with self._lock:
            saver = self.saver
            try:
                checkpoint_tuple = saver.get_tuple(
                    {"configurable": {"thread_id": str(thread_id)}}
                )
            except sqlite3.DatabaseError as exc:
                raise CheckpointCorruptError(
                    f"checkpoint read failed: {self.path}"
                ) from exc
            if checkpoint_tuple is None:
                raise CheckpointNotFoundError(
                    f"checkpoint not found for thread: {thread_id}"
                )
            configurable = checkpoint_tuple.config.get("configurable", {})
            parent = checkpoint_tuple.parent_config or {}
            parent_configurable = parent.get("configurable", {})
            return CheckpointReference(
                thread_id=str(configurable.get("thread_id") or thread_id),
                checkpoint_id=str(configurable.get("checkpoint_id") or ""),
                checkpoint_ns=str(configurable.get("checkpoint_ns") or ""),
                parent_checkpoint_id=(
                    str(parent_configurable.get("checkpoint_id"))
                    if parent_configurable.get("checkpoint_id")
                    else None
                ),
                checkpoint_hash=_checkpoint_hash(checkpoint_tuple.checkpoint),
                metadata=_bounded_metadata(checkpoint_tuple.metadata),
            )

    def health_check(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_open()
            assert self.connection is not None
            try:
                result = self.connection.execute("PRAGMA quick_check").fetchone()
                tables = {
                    str(row[0])
                    for row in self.connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            except sqlite3.DatabaseError as exc:
                raise CheckpointCorruptError(
                    f"checkpoint health check failed: {self.path}"
                ) from exc
            return {
                "ok": bool(result and result[0] == "ok")
                and {"checkpoints", "writes"} <= tables,
                "path": str(self.path),
            }

    def close(self) -> None:
        with self._lock:
            if self.connection is None:
                return
            self.connection.close()
            self.connection = None
            self._saver = None

    def __enter__(self) -> FlowCheckpointManager:
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self.connection is None or self._saver is None:
            raise CheckpointClosedError(
                f"checkpoint manager is closed: {self.path}"
            )


def _checkpoint_hash(checkpoint: dict[str, Any]) -> str:
    encoded = json.dumps(
        checkpoint,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=repr,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _bounded_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("source", "step"):
        value = metadata.get(key)
        if isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value
    return result
