"""Controlled read-only adapters for static analysis families."""

from __future__ import annotations

from typing import Any

from tool_library.execution_models import AtomicActionResult, BackendResult, InvocationSpec

from .local_read import _failure_result, _invocation, _safe_trace, _work_path


_STATIC_OUTPUT_LIMIT = 1_048_576
_SYMBOL_LIMIT = 512


class ReadelfCommandAdapter:
    tool_id = "readelf"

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
            "readelf",
            ("readelf", "--file-header", "--wide", "--", path),
            _static_context(context),
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        values: dict[str, str] = {}
        for raw_line in result.stdout.decode("utf-8", errors="replace").splitlines():
            if ":" not in raw_line:
                continue
            name, value = raw_line.split(":", 1)
            values[name.strip()] = value.strip()[:2_048]
        required = ("Class", "Data", "Type", "Machine", "Entry point address")
        if any(not values.get(name) for name in required):
            return AtomicActionResult(
                status="failed",
                outputs={},
                backend_trace=_safe_trace(result.backend_trace),
                error_code="readelf_header_parse_error",
                error_message="readelf output did not contain the required ELF headers",
            )
        return AtomicActionResult(
            status="success",
            outputs={
                "artifact_path": str(inputs["artifact_path"]),
                "architecture": values["Machine"],
                "elf_headers": {
                    "class": values["Class"],
                    "data": values["Data"],
                    "type": values["Type"],
                    "entry_point": values["Entry point address"],
                },
            },
            backend_trace=_safe_trace(result.backend_trace),
        )


class ObjdumpCommandAdapter:
    tool_id = "objdump"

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
            "objdump",
            ("objdump", "--dynamic-syms", "--wide", "--", path),
            _static_context(context),
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        names: list[str] = []
        for raw_line in result.stdout.decode("utf-8", errors="replace").splitlines():
            if "*UND*" not in raw_line:
                continue
            columns = raw_line.split()
            if columns:
                name = columns[-1][:1_024]
                if name and name not in names:
                    names.append(name)
        total = len(names)
        bounded = sorted(names)[:_SYMBOL_LIMIT]
        return AtomicActionResult(
            status="success",
            outputs={
                "artifact_path": str(inputs["artifact_path"]),
                "imported_symbols": bounded,
                "imported_symbol_count": total,
                "symbols_truncated": total > len(bounded),
            },
            backend_trace=_safe_trace(result.backend_trace),
        )


def _static_context(context: dict[str, Any]) -> dict[str, Any]:
    return {
        **context,
        "output_limit_bytes": min(
            int(context.get("output_limit_bytes", _STATIC_OUTPUT_LIMIT)),
            _STATIC_OUTPUT_LIMIT,
        ),
        "sandbox_profile": "local_read",
    }
