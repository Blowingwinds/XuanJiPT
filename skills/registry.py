"""Declarative skill registry for grouping operator templates."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OPERATOR_CATEGORY_MAPPING_FILE = PROJECT_ROOT / "skills" / "operator_category_mapping.json"
DEFAULT_EXPLOITATION_ALIGNMENT_FILE = PROJECT_ROOT / "skills" / "exploitation_alignment.json"


@dataclass(slots=True)
class SkillValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def load_operator_category_mapping(
    path: str | Path = DEFAULT_OPERATOR_CATEGORY_MAPPING_FILE,
) -> dict[str, Any]:
    mapping_path = Path(path)
    if not mapping_path.is_absolute():
        mapping_path = PROJECT_ROOT / mapping_path
    return json.loads(mapping_path.read_text(encoding="utf-8"))


def load_exploitation_alignment(
    path: str | Path = DEFAULT_EXPLOITATION_ALIGNMENT_FILE,
) -> dict[str, Any]:
    alignment_path = Path(path)
    if not alignment_path.is_absolute():
        alignment_path = PROJECT_ROOT / alignment_path
    return json.loads(alignment_path.read_text(encoding="utf-8"))


def validate_exploitation_alignment(
    alignment: dict[str, Any],
    category_mapping: dict[str, Any],
    operators: list[dict[str, Any]],
) -> SkillValidationResult:
    errors: list[str] = []
    operator_by_id = {operator["operator_id"]: operator for operator in operators}
    discovery_ids = _operator_ids_for_category(category_mapping, "vulnerability_discovery")
    exploitation_ids = _operator_ids_for_category(category_mapping, "exploitation")
    mapping = alignment.get("discovery_to_exploitation", {})
    if not isinstance(mapping, dict):
        return SkillValidationResult(
            valid=False,
            errors=["discovery_to_exploitation must be an object"],
        )

    missing_sources = sorted(discovery_ids - set(mapping))
    if missing_sources:
        errors.append(
            "vulnerability discovery operators missing exploitation mapping: "
            f"{', '.join(missing_sources)}"
        )

    extra_sources = sorted(set(mapping) - discovery_ids)
    if extra_sources:
        errors.append(
            "alignment contains non-vulnerability-discovery sources: "
            f"{', '.join(extra_sources)}"
        )

    for source_operator_id, target_operator_ids in mapping.items():
        if not isinstance(target_operator_ids, list) or not target_operator_ids:
            errors.append(f"{source_operator_id}: exploitation mapping must be a non-empty list")
            continue
        for target_operator_id in target_operator_ids:
            if target_operator_id not in operator_by_id:
                errors.append(f"{source_operator_id}: unknown target operator {target_operator_id}")
                continue
            if target_operator_id not in exploitation_ids:
                errors.append(
                    f"{source_operator_id}: target {target_operator_id} "
                    "is not in exploitation category"
                )
            operator = operator_by_id[target_operator_id]
            if operator.get("requires_human_approval") is not True:
                errors.append(f"{target_operator_id}: exploitation target must require approval")
            if operator.get("risk_level") not in {"high", "critical"}:
                errors.append(f"{target_operator_id}: exploitation target must be high or critical risk")

    return SkillValidationResult(valid=not errors, errors=errors)


def validate_operator_category_mapping(
    mapping: dict[str, Any],
    operators: list[dict[str, Any]],
) -> SkillValidationResult:
    errors: list[str] = []
    operator_categories = mapping.get("operator_categories", [])
    operator_to_category = mapping.get("operator_to_category", {})
    if not isinstance(operator_categories, list):
        errors.append("operator_categories must be a list")
        operator_categories = []
    if not isinstance(operator_to_category, dict):
        errors.append("operator_to_category must be an object")
        operator_to_category = {}

    operator_ids = {operator["operator_id"] for operator in operators}
    reporting_operator_ids = {
        operator["operator_id"]
        for operator in operators
        if operator.get("operator_type") == "reporting"
    }
    required_operator_ids = operator_ids - reporting_operator_ids

    assigned_by_operator: dict[str, list[str]] = {}
    for category in operator_categories:
        category_id = str(category.get("category_id", ""))
        category_operator_ids = list(category.get("operator_ids", []))
        if not category_id:
            errors.append("operator category missing category_id")
        if not category_operator_ids:
            errors.append(f"{category_id}: operator_ids is empty")
        unknown = sorted(set(category_operator_ids) - operator_ids)
        if unknown:
            errors.append(f"{category_id}: unknown operator_ids: {', '.join(unknown)}")
        for operator_id in category_operator_ids:
            assigned_by_operator.setdefault(operator_id, []).append(category_id)

    for operator_id, category_ids in assigned_by_operator.items():
        if len(category_ids) > 1:
            errors.append(
                f"{operator_id} is assigned to multiple categories: "
                f"{', '.join(category_ids)}"
            )

    assigned_operator_ids = set(assigned_by_operator)
    missing = sorted(required_operator_ids - assigned_operator_ids)
    if missing:
        errors.append(f"operators missing category assignment: {', '.join(missing)}")

    reporting_assigned = sorted(reporting_operator_ids & assigned_operator_ids)
    if reporting_assigned:
        errors.append(
            "reporting operators should remain outside operator categories: "
            f"{', '.join(reporting_assigned)}"
        )

    extra_operator_ids = sorted(set(operator_to_category) - assigned_operator_ids)
    if extra_operator_ids:
        errors.append(
            "operator_to_category contains operator_ids not declared in categories: "
            f"{', '.join(extra_operator_ids)}"
        )

    for operator_id, category_ids in assigned_by_operator.items():
        item = operator_to_category.get(operator_id)
        if item is None:
            errors.append(f"{operator_id}: missing from operator_to_category")
            continue
        expected_category_id = category_ids[0]
        if item.get("category_id") != expected_category_id:
            errors.append(
                f"{operator_id}: expected category_id {expected_category_id}, "
                f"got {item.get('category_id')}"
            )

    return SkillValidationResult(valid=not errors, errors=errors)


def _operator_ids_for_category(mapping: dict[str, Any], category_id: str) -> set[str]:
    for category in mapping.get("operator_categories", []):
        if category.get("category_id") == category_id:
            return set(category.get("operator_ids", []))
    return set()

