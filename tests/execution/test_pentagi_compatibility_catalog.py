from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from tool_library.pentagi_catalog import PentagiToolCatalog


CATALOG_PATH = Path("knowledge_base/tools/pentagi_compatibility.yaml")
EXPECTED_TOOL_IDS = {
    "done",
    "ask",
    "maintenance",
    "coder",
    "pentester",
    "advice",
    "memorist",
    "search",
    "maintenance_result",
    "code_result",
    "hack_result",
    "memorist_result",
    "search_result",
    "enricher_result",
    "report_result",
    "subtask_list",
    "subtask_patch",
    "terminal",
    "file",
    "browser",
    "google",
    "duckduckgo",
    "tavily",
    "traversaal",
    "perplexity",
    "searxng",
    "sploitus",
    "search_in_memory",
    "search_guide",
    "store_guide",
    "search_answer",
    "store_answer",
    "search_code",
    "store_code",
    "graphiti_search",
    "get_flow_status",
    "stop_flow",
    "submit_flow_input",
    "patch_flow_subtasks",
    "wait_flow_completion",
}


def _valid_record(tool_id: str = "example") -> dict[str, object]:
    return {
        "tool_id": tool_id,
        "source_kind": "pentagi_registry_tool",
        "disposition": "controlled_adapter",
        "backend_kind": "docker_flow",
        "risk_level": "low",
        "approval_class": "none",
        "scope_kind": "flow",
        "operator_ids": ["example_operator"],
        "evidence_mode": "structured_summary",
        "production_enabled": False,
    }


def _write_catalog(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text(
        json.dumps({"version": "1.0", "tools": records}),
        encoding="utf-8",
    )


def test_catalog_contains_each_pentagi_registry_tool_exactly_once() -> None:
    catalog = PentagiToolCatalog.load(CATALOG_PATH)

    registry_ids = [
        record.tool_id
        for record in catalog
        if record.source_kind == "pentagi_registry_tool"
    ]
    assert len(registry_ids) == 40
    assert set(registry_ids) == EXPECTED_TOOL_IDS
    assert len(catalog.tool_ids()) == len(set(catalog.tool_ids()))
    assert catalog.coverage_report() == {
        "total": 42,
        "resolved": 42,
        "unresolved": (),
        "production_enabled": 0,
    }


def test_catalog_includes_phase_one_controlled_binaries() -> None:
    catalog = PentagiToolCatalog.load(CATALOG_PATH)

    for tool_id in ("nmap", "strings"):
        record = catalog.require(tool_id)
        assert record.source_kind == "kali_image_binary"
        assert record.disposition == "controlled_adapter"
        assert record.backend_kind == "docker_flow"


def test_catalog_records_are_immutable_and_support_exact_lookup() -> None:
    catalog = PentagiToolCatalog.load(CATALOG_PATH)

    terminal = catalog.require("terminal")
    assert terminal.disposition == "policy_prohibited"
    assert terminal.operator_ids == ("command_recipe",)
    with pytest.raises(FrozenInstanceError):
        terminal.disposition = "controlled_adapter"
    with pytest.raises(KeyError, match="unknown PentAGI tool_id"):
        catalog.require("Terminal")


def test_catalog_rejects_unknown_disposition(tmp_path: Path) -> None:
    record = _valid_record()
    record["disposition"] = "raw_shell"
    path = tmp_path / "catalog.yaml"
    _write_catalog(path, [record])

    with pytest.raises(ValueError, match="disposition"):
        PentagiToolCatalog.load(path)


@pytest.mark.parametrize("missing_field", ["backend_kind", "risk_level", "scope_kind"])
def test_catalog_rejects_executable_without_governance_declaration(
    tmp_path: Path,
    missing_field: str,
) -> None:
    record = _valid_record()
    record.pop(missing_field)
    path = tmp_path / f"missing-{missing_field}.yaml"
    _write_catalog(path, [record])

    with pytest.raises(ValueError, match=missing_field):
        PentagiToolCatalog.load(path)


def test_catalog_rejects_duplicate_tool_ids(tmp_path: Path) -> None:
    first = _valid_record("duplicate")
    second = {**first, "risk_level": "medium"}
    path = tmp_path / "duplicates.yaml"
    _write_catalog(path, [first, second])

    with pytest.raises(ValueError, match="duplicate tool_id: duplicate"):
        PentagiToolCatalog.load(path)
