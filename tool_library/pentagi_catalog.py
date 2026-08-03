"""Validated compatibility catalog for PentAGI function tools."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterator, Mapping

import yaml
from jsonschema import Draft202012Validator


_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_SCHEMA_PATH = (
    _PROJECT_ROOT / "knowledge_base" / "schemas" / "pentagi_compatibility.schema.json"
)


@dataclass(frozen=True, slots=True)
class PentagiToolDisposition:
    tool_id: str
    source_kind: str
    disposition: str
    backend_kind: str
    risk_level: str
    approval_class: str
    scope_kind: str
    operator_ids: tuple[str, ...]
    evidence_mode: str
    production_enabled: bool


class PentagiToolCatalog:
    """Immutable, exact-ID index of validated PentAGI tool dispositions."""

    def __init__(
        self,
        records: tuple[PentagiToolDisposition, ...],
        *,
        version: str,
    ) -> None:
        indexed: dict[str, PentagiToolDisposition] = {}
        for record in records:
            if record.tool_id in indexed:
                raise ValueError(f"duplicate tool_id: {record.tool_id}")
            indexed[record.tool_id] = record
        self._records = records
        self._by_tool_id: Mapping[str, PentagiToolDisposition] = MappingProxyType(
            indexed
        )
        self.version = version

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        schema_path: str | Path = _DEFAULT_SCHEMA_PATH,
    ) -> "PentagiToolCatalog":
        catalog_path = Path(path)
        if not catalog_path.is_absolute():
            catalog_path = _PROJECT_ROOT / catalog_path
        resolved_schema_path = Path(schema_path)
        if not resolved_schema_path.is_absolute():
            resolved_schema_path = _PROJECT_ROOT / resolved_schema_path

        data = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
        schema = json.loads(resolved_schema_path.read_text(encoding="utf-8"))
        errors = sorted(
            Draft202012Validator(schema).iter_errors(data),
            key=lambda error: tuple(str(part) for part in error.absolute_path),
        )
        if errors:
            error = errors[0]
            location = ".".join(str(part) for part in error.absolute_path) or "root"
            raise ValueError(f"catalog validation failed at {location}: {error.message}")

        records = tuple(
            PentagiToolDisposition(
                tool_id=record["tool_id"],
                source_kind=record["source_kind"],
                disposition=record["disposition"],
                backend_kind=record["backend_kind"],
                risk_level=record["risk_level"],
                approval_class=record["approval_class"],
                scope_kind=record["scope_kind"],
                operator_ids=tuple(record["operator_ids"]),
                evidence_mode=record["evidence_mode"],
                production_enabled=record["production_enabled"],
            )
            for record in data["tools"]
        )
        return cls(records, version=data["version"])

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self) -> Iterator[PentagiToolDisposition]:
        return iter(self._records)

    def tool_ids(self) -> tuple[str, ...]:
        return tuple(record.tool_id for record in self._records)

    def require(self, tool_id: str) -> PentagiToolDisposition:
        try:
            return self._by_tool_id[tool_id]
        except KeyError as exc:
            raise KeyError(f"unknown PentAGI tool_id: {tool_id}") from exc

    def coverage_report(self) -> dict[str, Any]:
        unresolved = tuple(
            record.tool_id
            for record in self._records
            if record.disposition
            not in {
                "native_operation",
                "controlled_adapter",
                "result_event",
                "policy_prohibited",
            }
        )
        return {
            "total": len(self._records),
            "resolved": len(self._records) - len(unresolved),
            "unresolved": unresolved,
            "production_enabled": sum(
                record.production_enabled for record in self._records
            ),
        }
