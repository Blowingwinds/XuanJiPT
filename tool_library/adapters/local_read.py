"""Controlled adapters for read-only files inside a Flow work volume."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any

from tool_library.execution_models import (
    AtomicActionResult,
    BackendResult,
    InvocationSpec,
)


_FILE_DESCRIPTION_LIMIT = 4_096
_STRING_LINE_LIMIT = 1_024
_STRING_VALUE_LIMIT = 4_096


class FileTypeCommandAdapter:
    tool_id = "file"

    def validate(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        return {"artifact_path": _work_path(inputs.get("artifact_path"))}

    def build_invocation(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> InvocationSpec:
        path = str(inputs["artifact_path"])
        return _invocation(
            "file",
            ("file", "--brief", "--", path),
            context,
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        description = result.stdout.decode("utf-8", errors="replace").strip()
        if not description:
            return AtomicActionResult(
                status="failed",
                error_code="file_output_empty",
                backend_trace=_safe_trace(result.backend_trace),
            )
        truncated = len(description) > _FILE_DESCRIPTION_LIMIT
        outputs = {
            "file_type": description[:_FILE_DESCRIPTION_LIMIT],
            "artifact_path": str(inputs["artifact_path"]),
        }
        if truncated:
            outputs["file_type_truncated"] = True
        return AtomicActionResult(
            status="success",
            outputs=outputs,
            backend_trace=_safe_trace(result.backend_trace),
        )


class StringsCommandAdapter:
    tool_id = "strings"

    def validate(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        minimum = int(inputs.get("min_length", 4))
        if minimum < 4 or minimum > 64:
            raise ValueError("min_length must be between 4 and 64")
        return {
            "artifact_path": _work_path(inputs.get("artifact_path")),
            "min_length": minimum,
        }

    def build_invocation(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> InvocationSpec:
        path = str(inputs["artifact_path"])
        minimum = int(inputs["min_length"])
        return _invocation(
            "strings",
            ("strings", "--all", f"--bytes={minimum}", "--", path),
            context,
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        lines = [
            line
            for line in result.stdout.decode("utf-8", errors="replace").splitlines()
            if line
        ]
        bounded_lines = [
            line[:_STRING_VALUE_LIMIT]
            for line in lines[:_STRING_LINE_LIMIT]
        ]
        truncated = (
            len(lines) > _STRING_LINE_LIMIT
            or any(len(line) > _STRING_VALUE_LIMIT for line in lines[:_STRING_LINE_LIMIT])
        )
        outputs = {
            "interesting_strings": bounded_lines,
            "string_indicators": _string_indicators(lines),
        }
        if truncated:
            outputs.update(
                {
                    "string_count": len(lines),
                    "strings_truncated": True,
                }
            )
        return AtomicActionResult(
            status="success",
            outputs=outputs,
            backend_trace=_safe_trace(result.backend_trace),
        )


def _work_path(value: Any) -> str:
    if not value:
        raise ValueError("artifact_path is required")
    path = PurePosixPath(str(value))
    if not path.is_absolute() or len(path.parts) < 3 or path.parts[1] != "work":
        raise ValueError("artifact_path must be below /work")
    if ".." in path.parts:
        raise ValueError("artifact_path cannot contain parent traversal")
    return str(path)


def _invocation(
    executable: str,
    argv: tuple[str, ...],
    context: dict[str, Any],
) -> InvocationSpec:
    return InvocationSpec(
        executable=executable,
        argv=argv,
        flow_id=str(context.get("flow_id") or ""),
        task_id=str(context.get("task_id") or ""),
        action_id=str(context.get("action_id") or ""),
        lease_id=str(context.get("lease_id") or ""),
        truth_version=(
            int(context["truth_version"])
            if context.get("truth_version") is not None
            else None
        ),
        fencing_token=(
            int(context["fencing_token"])
            if context.get("fencing_token") is not None
            else None
        ),
        authorized_scope=tuple(context.get("authorized_scope") or ()),
        egress_targets=tuple(context.get("egress_targets") or ()),
        cwd=str(context.get("cwd") or "/work"),
        timeout_seconds=float(context.get("timeout_seconds", 30)),
        output_limit_bytes=int(context.get("output_limit_bytes", 1_048_576)),
        environment=dict(context.get("environment") or {}),
        sandbox_profile=str(context.get("sandbox_profile") or "local_read"),
    )


def _failure_result(result: BackendResult) -> AtomicActionResult | None:
    if result.status == "success":
        return None
    return AtomicActionResult(
        status=result.status,
        outputs={},
        backend_trace=_safe_trace(result.backend_trace),
        error_code=result.error_code or "backend_execution_failed",
        error_message=result.error_message,
    )


def _safe_trace(trace: dict[str, Any]) -> dict[str, Any]:
    forbidden = {"stdout", "stderr", "raw_output", "command", "payload"}
    return {key: value for key, value in dict(trace).items() if key not in forbidden}


def _string_indicators(strings: list[str]) -> list[str]:
    joined = "\n".join(strings).lower()
    indicators: list[str] = []
    if "http://" in joined or "https://" in joined:
        indicators.append("url")
    if "authorization" in joined:
        indicators.append("auth_header")
    if "/etc/" in joined:
        indicators.append("unix_path")
    return indicators
