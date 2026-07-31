"""Load JSON, YAML, and text files from the reorganized knowledge layout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]

LEGACY_PATH_ALIASES = {
    "data/route_templates.yaml": "knowledge_base/routes/route_templates.yaml",
    "data/technique_operator_mapping.yaml": "knowledge_base/techniques/technique_operator_mapping.yaml",
    "data/operator_templates.yaml": "knowledge_base/operators/operator_templates.yaml",
    "data/tool_registry.yaml": "knowledge_base/tool_capabilities/tool_registry.yaml",
    "ptt_orchestrator/tool_semantics/configs/tools.yaml": "knowledge_base/tool_capabilities/semantic_tools.yaml",
    "examples/input_basic_assessment.json": "inputs/examples/input_basic_assessment.json",
    "examples/input_web_assessment.json": "inputs/examples/input_web_assessment.json",
}


def load_json(path: str | Path) -> dict[str, Any]:
    resolved = _resolve_project_path(path)
    return json.loads(resolved.read_text(encoding="utf-8"))


def load_yaml(path: str | Path) -> dict[str, Any]:
    resolved = _resolve_project_path(path)
    data = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    return data or {}


def load_text(path: str | Path) -> str:
    resolved = _resolve_project_path(path)
    return resolved.read_text(encoding="utf-8")


def load_file(path: str | Path) -> Any:
    resolved = _resolve_project_path(path)
    suffix = resolved.suffix.lower()
    if suffix == ".json":
        return json.loads(resolved.read_text(encoding="utf-8"))
    if suffix in {".yaml", ".yml"}:
        return yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    return resolved.read_text(encoding="utf-8")


def _resolve_project_path(path: str | Path) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        normalized = candidate.as_posix()
        if normalized.startswith("config/"):
            candidate = Path("knowledge_base/policies") / candidate.name
        else:
            candidate = Path(LEGACY_PATH_ALIASES.get(normalized, normalized))
        candidate = PROJECT_ROOT / candidate
    if not candidate.exists():
        raise FileNotFoundError(f"File does not exist: {candidate}")
    if not candidate.is_file():
        raise IsADirectoryError(f"Expected a file path, got directory: {candidate}")
    return candidate
