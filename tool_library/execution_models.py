"""Typed values shared by tool, Atomic Action, and Operator boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


class BackendKind(str, Enum):
    DOCKER_FLOW = "docker_flow"
    SERVICE = "service"
    PERSISTED_JOB = "persisted_job"
    NATIVE_FLOW = "native_flow"


@dataclass(frozen=True, slots=True)
class InvocationSpec:
    """A structured process invocation; it deliberately has no shell field."""

    executable: str
    argv: tuple[str, ...]
    flow_id: str
    task_id: str
    action_id: str
    lease_id: str = ""
    truth_version: int | None = None
    fencing_token: int | None = None
    authorized_scope: tuple[str, ...] = ()
    egress_targets: tuple[str, ...] = ()
    cwd: str = "/work"
    timeout_seconds: float = 30.0
    output_limit_bytes: int = 1_048_576
    environment: Mapping[str, str] = field(default_factory=dict)
    sandbox_profile: str = "network_read"

    def __post_init__(self) -> None:
        for field_name in ("executable", "flow_id", "task_id", "action_id"):
            if not str(getattr(self, field_name)).strip():
                raise ValueError(f"{field_name} is required")
        normalized_argv = tuple(str(value) for value in self.argv)
        if not normalized_argv or any("\x00" in value for value in normalized_argv):
            raise ValueError("argv must contain structured non-NUL arguments")
        if float(self.timeout_seconds) <= 0:
            raise ValueError("timeout_seconds must be positive")
        if int(self.output_limit_bytes) <= 0:
            raise ValueError("output_limit_bytes must be positive")
        if not str(self.cwd).startswith("/"):
            raise ValueError("cwd must be an absolute container path")
        if self.truth_version is not None and int(self.truth_version) < 0:
            raise ValueError("truth_version must be non-negative")
        if self.fencing_token is not None and int(self.fencing_token) < 0:
            raise ValueError("fencing_token must be non-negative")
        authorized_scope = tuple(
            dict.fromkeys(
                str(value).strip()
                for value in self.authorized_scope
                if str(value).strip()
            )
        )
        egress_targets = tuple(
            dict.fromkeys(
                str(value).strip()
                for value in self.egress_targets
                if str(value).strip()
            )
        )
        environment = {
            str(name): str(value) for name, value in dict(self.environment).items()
        }
        if any(not name or "\x00" in name or "=" in name for name in environment):
            raise ValueError("environment contains an invalid name")
        if any("\x00" in value for value in environment.values()):
            raise ValueError("environment contains an invalid value")
        object.__setattr__(self, "argv", normalized_argv)
        object.__setattr__(self, "authorized_scope", authorized_scope)
        object.__setattr__(self, "egress_targets", egress_targets)
        object.__setattr__(self, "environment", MappingProxyType(environment))


@dataclass(frozen=True, slots=True)
class ToolHealth:
    available: bool
    executable: str
    resolved_path: str = ""
    version: str = ""
    error_code: str = ""
    error_message: str = ""


@dataclass(frozen=True, slots=True)
class BackendResult:
    status: str
    exit_code: int | None
    stdout: bytes = b""
    stderr: bytes = b""
    duration_seconds: float = 0.0
    output_truncated: bool = False
    backend_trace: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""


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
