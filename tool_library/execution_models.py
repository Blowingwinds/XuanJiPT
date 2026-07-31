"""Typed results shared by Atomic Action and Operator execution boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class AtomicActionResult:
    status: str
    outputs: dict[str, Any] = field(default_factory=dict)
    evidence_refs: list[str] = field(default_factory=list)
    side_effects: dict[str, Any] = field(default_factory=dict)
    backend_trace: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""


@dataclass(frozen=True, slots=True)
class OperatorExecutionResult:
    status: str
    blackboard_delta: dict[str, Any]
    workflow_trace: list[dict[str, Any]] = field(default_factory=list)
    error_code: str = ""
    error_message: str = ""

