from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.adapters.command_recipe import CommandRecipeAdapter
from tool_library.adapters.file_ops import ApprovedFileWriteAdapter, ScopedFileReadAdapter
from tool_library.command_recipe_registry import CommandRecipeRegistry


def _context(**overrides):
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "authorized_scope": ["/work/project"],
        "truth_version": 7,
        "approval": {
            "decision": "approved",
            "flow_id": "flow-001",
            "action_id": "action-001",
            "truth_version": 7,
        },
    }
    values.update(overrides)
    return values


def _store(tmp_path):
    return EvidenceBlobStore(
        tmp_path / "evidence",
        database_path=tmp_path / "state.sqlite",
    )


def _metadata_context(**overrides):
    values = _context()
    values["retention_deadline"] = (
        datetime.now(timezone.utc) + timedelta(days=1)
    ).isoformat()
    values.update(overrides)
    return values


def test_scoped_file_read_requires_work_path_and_captures_evidence(tmp_path) -> None:
    work = tmp_path / "work"
    (work / "project").mkdir(parents=True)
    (work / "project" / "note.txt").write_text("secret body", encoding="utf-8")
    adapter = ScopedFileReadAdapter(work_root=work, evidence_store=_store(tmp_path))

    result = adapter.execute({"path": "/work/project/note.txt"}, _metadata_context())

    assert result.status == "success"
    assert result.outputs == {
        "path": "/work/project/note.txt",
        "byte_count": 11,
        "media_type": "text/plain",
    }
    assert len(result.evidence_refs) == 1
    with pytest.raises(ValueError, match="below /work"):
        adapter.execute({"path": "/etc/passwd"}, _metadata_context())
    with pytest.raises(ValueError, match="authorized scope"):
        adapter.execute({"path": "/work/other/note.txt"}, _metadata_context())


def test_approved_file_write_is_atomic_and_checks_truth_version(tmp_path) -> None:
    work = tmp_path / "work"
    (work / "project").mkdir(parents=True)
    target = work / "project" / "result.txt"
    target.write_text("old", encoding="utf-8")
    current_version = {"value": 7}
    adapter = ApprovedFileWriteAdapter(
        work_root=work,
        evidence_store=_store(tmp_path),
        truth_version_reader=lambda flow_id: current_version["value"],
    )

    result = adapter.execute(
        {"path": "/work/project/result.txt", "content": "new value"},
        _metadata_context(),
    )

    assert result.status == "success"
    assert target.read_text(encoding="utf-8") == "new value"
    assert not list(target.parent.glob(".result.txt.*.tmp"))
    assert result.side_effects["atomic_replace"] is True
    assert len(result.evidence_refs) == 1

    current_version["value"] = 8
    with pytest.raises(PermissionError, match="truth version"):
        adapter.execute(
            {"path": "/work/project/result.txt", "content": "stale"},
            _metadata_context(),
        )
    assert target.read_text(encoding="utf-8") == "new value"


@pytest.mark.parametrize(
    "context",
    [
        _context(approval=None),
        _context(approval={"decision": "approved", "flow_id": "other", "action_id": "action-001", "truth_version": 7}),
        _context(approval={"decision": "approved", "flow_id": "flow-001", "action_id": "other", "truth_version": 7}),
    ],
)
def test_file_write_requires_bound_structured_approval(tmp_path, context) -> None:
    work = tmp_path / "work"
    (work / "project").mkdir(parents=True)
    adapter = ApprovedFileWriteAdapter(
        work_root=work,
        evidence_store=_store(tmp_path),
        truth_version_reader=lambda flow_id: 7,
    )

    with pytest.raises(PermissionError, match="approval"):
        adapter.execute(
            {"path": "/work/project/result.txt", "content": "value"},
            _metadata_context(**context),
        )


def test_command_recipe_builds_fixed_argv_from_typed_parameters() -> None:
    registry = CommandRecipeRegistry.load("knowledge_base/tools/command_recipes.yaml")
    adapter = CommandRecipeAdapter(registry)

    values = adapter.validate(
        {"recipe_id": "http_probe", "host": "example.test", "port": 443},
        _context(authorized_scope=["example.test"]),
    )
    spec = adapter.build_invocation(values, _context(authorized_scope=["example.test"]))

    assert spec.executable == "curl"
    assert spec.argv == (
        "curl",
        "--fail",
        "--silent",
        "--show-error",
        "--max-time",
        "20",
        "--",
        "https://example.test:443/",
    )
    assert spec.argv[0] == spec.executable


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"recipe_id": "http_probe", "command": "id"}, "raw command"),
        ({"recipe_id": "http_probe", "executable": "cmd.exe"}, "executable"),
        ({"recipe_id": "http_probe", "detach": True}, "detach"),
        ({"recipe_id": "http_probe", "host": "example.test;id", "port": 443}, "host"),
        ({"recipe_id": "missing", "host": "example.test", "port": 443}, "not registered"),
    ],
)
def test_command_recipe_rejects_uncontrolled_inputs(payload, message) -> None:
    registry = CommandRecipeRegistry.load("knowledge_base/tools/command_recipes.yaml")
    adapter = CommandRecipeAdapter(registry)

    with pytest.raises((KeyError, ValueError), match=message):
        adapter.validate(payload, _context(authorized_scope=["example.test"]))


def test_registry_rejects_recipe_whose_argv_does_not_start_with_executable() -> None:
    with pytest.raises(ValueError, match="argv\[0\]"):
        CommandRecipeRegistry.from_mapping(
            {
                "version": "1.0",
                "recipes": [
                    {
                        "recipe_id": "bad",
                        "executable": "curl",
                        "argv": ["wget"],
                        "parameters": {},
                        "timeout_seconds": {"minimum": 1, "maximum": 10, "default": 5},
                        "sandbox_profile": "network_read",
                        "side_effects": "none",
                        "parser": "text_summary",
                    }
                ],
            }
        )


def test_terminal_raw_shell_has_explicit_policy_result() -> None:
    registry = CommandRecipeRegistry.load("knowledge_base/tools/command_recipes.yaml")

    result = registry.terminal_compatibility_result()

    assert result.status == "rejected"
    assert result.error_code == "terminal_raw_shell_prohibited"
    assert "command" not in result.outputs
