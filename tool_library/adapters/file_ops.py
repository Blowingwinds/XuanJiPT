"""Flow-scoped file operations with evidence and commit-time authority checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import mimetypes
import os
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Callable, Mapping

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.execution_models import AtomicActionResult


class ScopedFileReadAdapter:
    tool_id = "file_read_scoped"

    def __init__(self, *, work_root: str | Path, evidence_store: EvidenceBlobStore) -> None:
        self.work_root = Path(work_root).resolve()
        self.evidence_store = evidence_store

    def execute(self, inputs: Mapping[str, Any], context: Mapping[str, Any]) -> AtomicActionResult:
        virtual, target = _authorized_target(inputs.get("path"), context, self.work_root)
        if not target.is_file():
            raise ValueError("path must identify a regular file")
        payload = target.read_bytes()
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        reference = self.evidence_store.put(
            payload,
            _evidence_metadata(context, media_type=media_type, stream_name="file_read"),
        )
        return AtomicActionResult(
            status="success",
            outputs={"path": virtual, "byte_count": len(payload), "media_type": media_type},
            evidence_refs=[str(reference)],
        )


class ApprovedFileWriteAdapter:
    tool_id = "file_write_approved"

    def __init__(
        self,
        *,
        work_root: str | Path,
        evidence_store: EvidenceBlobStore,
        truth_version_reader: Callable[[str], int],
    ) -> None:
        self.work_root = Path(work_root).resolve()
        self.evidence_store = evidence_store
        self.truth_version_reader = truth_version_reader

    def execute(self, inputs: Mapping[str, Any], context: Mapping[str, Any]) -> AtomicActionResult:
        virtual, target = _authorized_target(inputs.get("path"), context, self.work_root)
        expected_version = _require_approval(context)
        _require_truth_version(context, self.truth_version_reader, expected_version)
        content = inputs.get("content")
        if isinstance(content, str):
            payload = content.encode(str(inputs.get("encoding") or "utf-8"))
        elif isinstance(content, (bytes, bytearray, memoryview)):
            payload = bytes(content)
        else:
            raise ValueError("content must be text or bytes")
        target.parent.mkdir(parents=True, exist_ok=True)
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        reference = self.evidence_store.put(
            payload,
            _evidence_metadata(context, media_type=media_type, stream_name="file_write"),
        )
        temporary_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
                delete=False,
            ) as temporary:
                temporary.write(payload)
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary_name = temporary.name
            _require_truth_version(context, self.truth_version_reader, expected_version)
            os.replace(temporary_name, target)
            temporary_name = ""
        finally:
            if temporary_name:
                try:
                    Path(temporary_name).unlink()
                except FileNotFoundError:
                    pass
        return AtomicActionResult(
            status="success",
            outputs={"path": virtual, "byte_count": len(payload), "media_type": media_type},
            evidence_refs=[str(reference)],
            side_effects={"workspace_write": virtual, "atomic_replace": True},
        )


def _authorized_target(
    value: Any,
    context: Mapping[str, Any],
    work_root: Path,
) -> tuple[str, Path]:
    virtual_path = PurePosixPath(str(value or ""))
    if not virtual_path.is_absolute() or len(virtual_path.parts) < 3 or virtual_path.parts[1] != "work":
        raise ValueError("path must be below /work")
    if ".." in virtual_path.parts:
        raise ValueError("path cannot contain parent traversal")
    virtual = str(virtual_path)
    scopes = [str(scope).rstrip("/") for scope in context.get("authorized_scope", ())]
    if not any(virtual == scope or virtual.startswith(f"{scope}/") for scope in scopes):
        raise ValueError("path is outside the authorized scope")
    target = (work_root / Path(*virtual_path.parts[2:])).resolve()
    if target != work_root and work_root not in target.parents:
        raise ValueError("path escapes the configured /work root")
    return virtual, target


def _require_approval(context: Mapping[str, Any]) -> int:
    approval = context.get("approval")
    if not isinstance(approval, Mapping) or str(approval.get("decision")) != "approved":
        raise PermissionError("a structured approval is required")
    for name in ("flow_id", "action_id"):
        if str(approval.get(name) or "") != str(context.get(name) or ""):
            raise PermissionError(f"approval is not bound to the current {name}")
    expected = int(context.get("truth_version", -1))
    if int(approval.get("truth_version", -2)) != expected:
        raise PermissionError("approval truth version is stale")
    return expected


def _require_truth_version(
    context: Mapping[str, Any],
    reader: Callable[[str], int],
    expected: int,
) -> None:
    if int(reader(str(context.get("flow_id") or ""))) != expected:
        raise PermissionError("truth version changed before file commit")


def _evidence_metadata(
    context: Mapping[str, Any],
    *,
    media_type: str,
    stream_name: str,
) -> dict[str, Any]:
    deadline = context.get("retention_deadline") or (
        datetime.now(timezone.utc) + timedelta(days=30)
    ).isoformat()
    return {
        "flow_id": str(context.get("flow_id") or ""),
        "task_id": str(context.get("task_id") or ""),
        "action_id": str(context.get("action_id") or ""),
        "media_type": media_type,
        "retention_deadline": str(deadline),
        "stream_name": stream_name,
    }
