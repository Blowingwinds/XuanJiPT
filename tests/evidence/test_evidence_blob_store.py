from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
import hashlib
import json
from pathlib import Path

import pytest

from agent_core.evidence import EvidenceAuthorization, EvidenceBlobStore
from agent_core.execution.backend_atomic_runner import BackendAtomicActionRunner
from agent_core.execution.operator_library import AtomicActionDefinition
from agent_core.reporting.agent import build_assessment_report
from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.execution_models import (
    AtomicActionResult,
    BackendResult,
    InvocationSpec,
    ToolHealth,
)


NOW = datetime(2026, 7, 31, 8, 0, tzinfo=timezone.utc)


def _metadata(
    *,
    flow_id: str = "flow-001",
    task_id: str = "task-001",
    action_id: str = "action-001",
    deadline: datetime | None = None,
) -> dict[str, object]:
    return {
        "flow_id": flow_id,
        "task_id": task_id,
        "action_id": action_id,
        "media_type": "text/plain; charset=utf-8",
        "retention_deadline": (deadline or NOW + timedelta(days=7)).isoformat(),
    }


def _store(tmp_path: Path, **overrides) -> EvidenceBlobStore:
    values = {
        "evidence_root": tmp_path / "evidence",
        "database_path": tmp_path / "flow.sqlite",
        "clock": lambda: NOW,
    }
    values.update(overrides)
    return EvidenceBlobStore(**values)


def test_blob_storage_is_content_addressed_deduplicated_and_encrypted(
    tmp_path: Path,
) -> None:
    raw = b"Authorization: Bearer top-secret\nscan output"
    store = _store(tmp_path)
    try:
        first = store.put(BytesIO(raw), _metadata())
        second = store.put(raw, _metadata())
        metadata = store.metadata(
            first,
            EvidenceAuthorization(flow_id="flow-001", task_id="task-001"),
        )

        assert first == second
        assert first.evidence_ref == f"sha256:{hashlib.sha256(raw).hexdigest()}"
        assert first.byte_count == len(raw)
        assert first.truncated is False
        blob_files = list((tmp_path / "evidence" / "blobs").rglob("*.blob"))
        assert len(blob_files) == 1
        assert raw not in blob_files[0].read_bytes()
        assert metadata["encrypted_at_rest"] is True
        assert metadata["encrypted_location"].endswith(".blob")
    finally:
        store.close()


def test_flow_isolation_and_restart_persistence(tmp_path: Path) -> None:
    store = _store(tmp_path)
    reference = store.put(b"persistent body", _metadata())
    store.close()

    reopened = _store(tmp_path)
    try:
        assert reopened.get(
            reference.evidence_ref,
            {"flow_id": "flow-001", "task_id": "task-001"},
        ) == b"persistent body"
        with pytest.raises(PermissionError, match="not authorized"):
            reopened.get(reference, {"flow_id": "flow-002"})
    finally:
        reopened.close()


def test_redacted_preview_removes_credentials_and_bounds_text(tmp_path: Path) -> None:
    store = _store(tmp_path, preview_bytes=96)
    try:
        reference = store.put(
            b"Authorization: Bearer top-secret\npassword=hunter2\n" + b"x" * 200,
            _metadata(),
        )

        preview = store.redacted_preview(reference)

        assert "top-secret" not in preview
        assert "hunter2" not in preview
        assert "[REDACTED]" in preview
        assert len(preview) <= 120
    finally:
        store.close()


def test_writes_and_reads_are_bounded_and_report_truncation(tmp_path: Path) -> None:
    store = _store(tmp_path, max_blob_bytes=8, max_read_bytes=4)
    try:
        reference = store.put(b"0123456789", _metadata())

        assert reference.byte_count == 8
        assert reference.truncated is True
        assert store.get(reference, {"flow_id": "flow-001"}) == b"0123"
        with pytest.raises(ValueError, match="max_bytes"):
            store.get(reference, {"flow_id": "flow-001"}, max_bytes=5)
    finally:
        store.close()


def test_retention_and_flow_deletion_preserve_shared_content_until_unowned(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    try:
        expired = store.put(
            b"expired",
            _metadata(action_id="expired", deadline=NOW - timedelta(seconds=1)),
        )
        shared_one = store.put(b"shared", _metadata(flow_id="flow-001"))
        shared_two = store.put(
            b"shared",
            _metadata(flow_id="flow-002", task_id="task-002"),
        )

        assert store.delete_expired() == 1
        with pytest.raises(KeyError, match="evidence reference not found"):
            store.get(expired, {"flow_id": "flow-001"})
        assert store.delete_flow("flow-001") == 1
        with pytest.raises(PermissionError, match="not authorized"):
            store.get(shared_one, {"flow_id": "flow-001"})
        assert store.get(shared_two, {"flow_id": "flow-002"}) == b"shared"
        assert store.delete_flow("flow-002") == 1
        assert not list((tmp_path / "evidence" / "blobs").rglob("*.blob"))
    finally:
        store.close()


def test_raw_blob_content_never_enters_blackboard_or_report(tmp_path: Path) -> None:
    raw = b"raw-output-marker Authorization: Bearer report-secret"
    store = _store(tmp_path)
    try:
        reference = store.put(raw, _metadata())
        state = {
            "validation_valid": True,
            "request": {"goal": "test", "scope": ["example.test"]},
            "target_blackboard": {
                "truth_version": 1,
                "targets": {
                    "example.test": {
                        "asset": {"host": "example.test"},
                        "services": [],
                        "facts": {"evidence_ref": reference.evidence_ref},
                        "findings": [],
                    }
                },
                "blackboard_deltas": [
                    {
                        "source_action_id": "action-001",
                        "evidence_refs": [reference.evidence_ref],
                    }
                ],
            },
            "blackboard_deltas": [
                {
                    "source_action_id": "action-001",
                    "evidence_refs": [reference.evidence_ref],
                }
            ],
            "ptt_dag": {"nodes": [], "edges": []},
        }

        report = build_assessment_report(state)
        serialized = json.dumps(
            {"target_blackboard": state["target_blackboard"], "report": report}
        )

        assert "raw-output-marker" not in serialized
        assert "report-secret" not in serialized
        assert reference.evidence_ref in serialized
    finally:
        store.close()


class RecordingEvidenceStore:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, dict]] = []

    def put(self, stream, metadata):
        payload = bytes(stream)
        self.calls.append((payload, dict(metadata)))
        return f"sha256:recorded-{len(self.calls)}"


@dataclass
class OutputAdapter:
    evidence_store: RecordingEvidenceStore
    tool_id: str = "file"

    def validate(self, inputs, context):
        return dict(inputs)

    def build_invocation(self, inputs, context):
        return InvocationSpec(
            executable="file",
            argv=("file", "--brief", "--", "/work/sample.bin"),
            flow_id=context["flow_id"],
            task_id=context["task_id"],
            action_id=context["action_id"],
        )

    def parse(self, result, inputs):
        assert len(self.evidence_store.calls) == 2
        return AtomicActionResult(status="success", outputs={"file_type": "ELF"})


class OutputBackend:
    backend_id = "output-backend"

    def health_check(self, executable):
        return ToolHealth(available=True, executable=executable)

    def execute(self, spec):
        return BackendResult(
            status="success",
            exit_code=0,
            stdout=b"raw stdout marker",
            stderr=b"raw stderr marker",
        )


def test_backend_streams_are_persisted_before_parsing_and_only_refs_continue() -> None:
    evidence_store = RecordingEvidenceStore()
    runner = BackendAtomicActionRunner(
        adapter_registry=AtomicAdapterRegistry([OutputAdapter(evidence_store)]),
        backend=OutputBackend(),
        evidence_store=evidence_store,
    )
    action = AtomicActionDefinition(
        atomic_action_id="aa-file",
        tool_id="file",
        execution_mode="safe_command",
        risk="local_read",
        inputs=["artifact_path"],
        outputs=["file_type"],
    )

    result = runner.run(
        action,
        {"artifact_path": "/work/sample.bin"},
        {
            "flow_id": "flow-001",
            "task_id": "task-001",
            "action_id": "action-001",
            "evidence_retention_deadline": (NOW + timedelta(days=7)).isoformat(),
        },
    )

    assert [payload for payload, _ in evidence_store.calls] == [
        b"raw stdout marker",
        b"raw stderr marker",
    ]
    assert [metadata["stream_name"] for _, metadata in evidence_store.calls] == [
        "stdout",
        "stderr",
    ]
    assert result.evidence_refs == ["sha256:recorded-1", "sha256:recorded-2"]
    assert "raw stdout marker" not in repr(result)
    assert "raw stderr marker" not in repr(result)
