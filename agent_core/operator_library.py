"""Internal Atomic Action and Operator workflow metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True, slots=True)
class AtomicActionDefinition:
    atomic_action_id: str
    tool_id: str
    execution_mode: str
    risk: str
    inputs: list[str]
    outputs: list[str]
    category: str = ""
    source_catalog: str = "T3MP3ST"
    raw: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AtomicActionDefinition":
        required = [
            "atomic_action_id",
            "tool_id",
            "execution_mode",
            "risk",
            "inputs",
            "outputs",
        ]
        missing = [name for name in required if name not in data]
        if missing:
            raise ValueError(
                "Atomic Action definition missing required fields: "
                + ", ".join(missing)
            )
        return cls(
            atomic_action_id=str(data["atomic_action_id"]),
            tool_id=str(data["tool_id"]),
            execution_mode=str(data["execution_mode"]),
            risk=str(data["risk"]),
            inputs=list(data.get("inputs", [])),
            outputs=list(data.get("outputs", [])),
            category=str(data.get("category", "")),
            source_catalog=str(data.get("source_catalog", "T3MP3ST")),
            raw=dict(data),
        )


@dataclass(frozen=True, slots=True)
class OperatorWorkflowStep:
    step_id: str
    atomic_action_id: str
    optional: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OperatorWorkflowStep":
        for field_name in ["step_id", "atomic_action_id"]:
            if field_name not in data:
                raise ValueError(f"Operator workflow step missing required field: {field_name}")
        return cls(
            step_id=str(data["step_id"]),
            atomic_action_id=str(data["atomic_action_id"]),
            optional=bool(data.get("optional", False)),
        )


@dataclass(frozen=True, slots=True)
class OperatorWorkflowDefinition:
    operator_id: str
    required_inputs: dict[str, Any]
    produces: list[str]
    workflow: list[OperatorWorkflowStep]
    required_outputs: list[str]
    description: str = ""
    category: str = ""
    risk_level: str = "low"
    planner_visible: bool = True
    raw: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OperatorWorkflowDefinition":
        required = ["operator_id", "required_inputs", "produces", "workflow"]
        missing = [name for name in required if name not in data]
        if missing:
            raise ValueError(
                "Operator workflow definition missing required fields: "
                + ", ".join(missing)
            )
        return cls(
            operator_id=str(data["operator_id"]),
            required_inputs=dict(data.get("required_inputs", {})),
            produces=list(data.get("produces", [])),
            workflow=[OperatorWorkflowStep.from_dict(step) for step in data["workflow"]],
            required_outputs=list(data.get("required_outputs", [])),
            description=str(data.get("description", "")),
            category=str(data.get("category", "")),
            risk_level=str(data.get("risk_level", "low")),
            planner_visible=bool(data.get("planner_visible", True)),
            raw=dict(data),
        )


class OperatorLibrary:
    def __init__(
        self,
        atomic_actions: list[AtomicActionDefinition],
        operators: list[OperatorWorkflowDefinition],
    ) -> None:
        self.atomic_actions_by_id: dict[str, AtomicActionDefinition] = {}
        self.operators_by_id: dict[str, OperatorWorkflowDefinition] = {}
        for action in atomic_actions:
            if action.atomic_action_id in self.atomic_actions_by_id:
                raise ValueError(f"Duplicate atomic_action_id: {action.atomic_action_id}")
            self.atomic_actions_by_id[action.atomic_action_id] = action
        for operator in operators:
            if operator.operator_id in self.operators_by_id:
                raise ValueError(f"Duplicate operator_id: {operator.operator_id}")
            for step in operator.workflow:
                if step.atomic_action_id not in self.atomic_actions_by_id:
                    raise ValueError(
                        f"{operator.operator_id} references unknown atomic action "
                        f"{step.atomic_action_id}"
                    )
            self.operators_by_id[operator.operator_id] = operator

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OperatorLibrary":
        return cls(
            atomic_actions=[
                AtomicActionDefinition.from_dict(item)
                for item in data.get("atomic_actions", [])
            ],
            operators=[
                OperatorWorkflowDefinition.from_dict(item)
                for item in data.get("operators", [])
            ],
        )

    @classmethod
    def from_files(
        cls,
        atomic_path: str | Path,
        operator_path: str | Path,
    ) -> "OperatorLibrary":
        atomic_data = _load_yaml(atomic_path)
        operator_data = _load_yaml(operator_path)
        return cls.from_dict(
            {
                "atomic_actions": atomic_data.get("atomic_actions", []),
                "operators": operator_data.get("operators", []),
            }
        )

    def operator(self, operator_id: str) -> OperatorWorkflowDefinition:
        try:
            return self.operators_by_id[operator_id]
        except KeyError as exc:
            raise KeyError(f"Unknown operator_id: {operator_id}") from exc

    def atomic_action(self, atomic_action_id: str) -> AtomicActionDefinition:
        try:
            return self.atomic_actions_by_id[atomic_action_id]
        except KeyError as exc:
            raise KeyError(f"Unknown atomic_action_id: {atomic_action_id}") from exc

    def planner_operator_templates(self) -> list[dict[str, Any]]:
        return [
            {
                "operator_id": operator.operator_id,
                "required_inputs": operator.required_inputs,
                "produces": operator.produces,
            }
            for operator in self.operators_by_id.values()
            if operator.planner_visible
        ]


def _load_yaml(path: str | Path) -> dict[str, Any]:
    resolved = Path(path)
    with resolved.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}
