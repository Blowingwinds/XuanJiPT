"""OperatorRuntime for fixed internal Atomic Action workflows."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from ..blackboard.delta import create_blackboard_delta
from .local_atomic_runner import LocalSafeAtomicActionRunner
from .operator_library import AtomicActionDefinition, OperatorLibrary
from tool_library.execution_models import AtomicActionResult, OperatorExecutionResult


class MockAtomicActionRunner:
    """Deterministic runner for metadata-backed Atomic Actions."""

    def run(
        self,
        action: AtomicActionDefinition,
        inputs: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artifact_path = str(inputs.get("artifact_path", "artifact"))
        if action.atomic_action_id == "aa_file_type_detect":
            return {
                "file_type": "ELF 64-bit LSB executable",
                "mime_type": "application/x-executable",
                "artifact_path": artifact_path,
            }
        if action.atomic_action_id == "aa_binary_protection_check":
            return {
                "binary_protections": {
                    "nx": True,
                    "pie": True,
                    "canary": True,
                    "relro": "full",
                }
            }
        if action.atomic_action_id == "aa_elf_header_parse":
            return {
                "architecture": "x86_64",
                "elf_headers": {
                    "class": "ELF64",
                    "endianness": "LSB",
                    "type": "executable",
                },
            }
        if action.atomic_action_id == "aa_strings_extract":
            return {
                "interesting_strings": [
                    "https://api.example.local",
                    "Authorization",
                    "/etc/passwd",
                ],
                "string_indicators": ["url", "auth_header", "unix_path"],
            }
        if action.atomic_action_id == "aa_symbol_table_extract":
            return {
                "imported_symbols": ["printf", "strcpy", "malloc"],
                "section_headers": [".text", ".data", ".rodata"],
            }
        return {output: f"mock_{output}" for output in action.outputs}


class HybridAtomicActionRunner:
    """Use safe local execution when possible, with deterministic mock fallback."""

    def __init__(self) -> None:
        self.local_runner = LocalSafeAtomicActionRunner()
        self.mock_runner = MockAtomicActionRunner()

    def run(
        self,
        action: AtomicActionDefinition,
        inputs: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        artifact_path = inputs.get("artifact_path")
        if artifact_path and Path(str(artifact_path)).exists():
            try:
                result = self.local_runner.run(action, inputs)
            except (OSError, ValueError):
                result = {"status": "unsupported"}
            if result.get("status") not in {"rejected", "unsupported"}:
                return result
        return self.mock_runner.run(action, inputs)


class OperatorRuntime:
    def __init__(
        self,
        library: OperatorLibrary,
        atomic_runner: Any | None = None,
    ) -> None:
        self.library = library
        self.atomic_runner = atomic_runner or HybridAtomicActionRunner()

    def execute(
        self,
        action: dict[str, Any],
        execution_context: dict[str, Any] | None = None,
    ) -> OperatorExecutionResult:
        operator_id = str(action.get("operator_id", ""))
        workflow = self.library.operator(operator_id)
        inputs = dict(action.get("parameters", {}))
        target = str(action.get("target") or inputs.get("artifact_path") or "unknown")
        action_id = str(action.get("node_id") or action.get("action_id") or operator_id)

        collected: dict[str, Any] = {}
        workflow_trace: list[dict[str, Any]] = []
        evidence_refs: list[str] = []
        observed_side_effects: list[dict[str, Any]] = []
        operator_status = "success"
        error_code = ""
        error_message = ""
        context = dict(execution_context or {})
        context.update(
            {
                "action_id": action_id,
                "operator_id": operator_id,
                "target": target,
            }
        )

        for step in workflow.workflow:
            atomic_action = self.library.atomic_action(step.atomic_action_id)
            raw_step_result = self.atomic_runner.run(
                atomic_action,
                {**inputs, **collected},
                context,
            )
            step_result = _normalize_atomic_result(raw_step_result)
            if step_result.status == "success":
                collected.update(step_result.outputs)
            for reference in step_result.evidence_refs:
                if reference not in evidence_refs:
                    evidence_refs.append(reference)
            if step_result.side_effects:
                observed_side_effects.append(
                    {
                        "atomic_action_id": step.atomic_action_id,
                        **deepcopy(step_result.side_effects),
                    }
                )
            workflow_trace.append(
                {
                    "step_id": step.step_id,
                    "atomic_action_id": step.atomic_action_id,
                    "tool_id": atomic_action.tool_id,
                    "status": step_result.status,
                    "optional": step.optional,
                    "outputs": sorted(step_result.outputs),
                    "evidence_refs": list(step_result.evidence_refs),
                    "backend_trace": deepcopy(step_result.backend_trace),
                    "error_code": step_result.error_code,
                    "error_message": step_result.error_message,
                }
            )
            if step_result.status == "success" or step.optional:
                continue
            operator_status = (
                "blocked"
                if step_result.status in {"unavailable", "rejected", "unsupported"}
                else "failed"
            )
            error_code = step_result.error_code or f"atomic_action_{step_result.status}"
            error_message = step_result.error_message
            break

        missing_required_outputs: list[str] = []
        if operator_status == "success":
            missing_required_outputs = [
                output_name
                for output_name in workflow.required_outputs
                if output_name not in collected
            ]
            if missing_required_outputs:
                operator_status = "failed"
                error_code = "required_outputs_missing"
                error_message = (
                    "Missing required Operator outputs: "
                    + ", ".join(missing_required_outputs)
                )

        delta = create_blackboard_delta(
            action_id,
            facts_added=_facts_from_outputs(target, workflow.produces, collected),
            findings=_findings_from_outputs(target, inputs, collected),
        )
        delta["verified"] = True
        delta["status"] = operator_status
        delta["source_operator_id"] = operator_id
        delta["evidence_refs"] = evidence_refs
        delta["side_effects"] = {"atomic_actions": observed_side_effects}
        delta["tool_result"] = {
            "operator_id": operator_id,
            "status": operator_status,
            "workflow_trace": deepcopy(workflow_trace),
            "error_code": error_code,
            "error_message": error_message,
            "missing_required_outputs": missing_required_outputs,
        }
        return OperatorExecutionResult(
            status=operator_status,
            blackboard_delta=delta,
            workflow_trace=workflow_trace,
            error_code=error_code,
            error_message=error_message,
        )

    def run(self, action: dict[str, Any]) -> dict[str, Any]:
        """Return only the Delta for sealed Stage 2 compatibility callers."""

        return self.execute(action).blackboard_delta


def _normalize_atomic_result(
    result: AtomicActionResult | dict[str, Any],
) -> AtomicActionResult:
    if isinstance(result, AtomicActionResult):
        return result
    status = str(result.get("status") or "success")
    if status not in {
        "success",
        "failed",
        "timeout",
        "cancelled",
        "unavailable",
        "rejected",
        "unsupported",
    }:
        status = "failed"
    outputs = {
        key: deepcopy(value)
        for key, value in result.items()
        if key not in {"status", "reason", "error_code", "error_message"}
    }
    return AtomicActionResult(
        status=status,
        outputs=outputs if status == "success" else {},
        error_code=str(result.get("error_code") or result.get("reason") or ""),
        error_message=str(result.get("error_message") or ""),
    )


def _facts_from_outputs(
    target: str,
    produces: list[str],
    collected: dict[str, Any],
) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    for name in produces:
        if name == "triage_findings":
            continue
        if name not in collected:
            continue
        facts.append(
            {
                "type": "fact",
                "target": target,
                "name": name,
                "value": deepcopy(collected[name]),
            }
        )
    return facts


def _findings_from_outputs(
    target: str,
    inputs: dict[str, Any],
    collected: dict[str, Any],
) -> list[dict[str, Any]]:
    if not {
        "file_type",
        "interesting_strings",
        "imported_symbols",
    }.issubset(collected):
        return []
    return [
        {
            "target": target,
            "finding_type": "binary_static_triage_summary",
            "severity": "info",
            "evidence": {
                "artifact_path": str(inputs.get("artifact_path", "")),
                "interesting_string_count": len(collected.get("interesting_strings", [])),
                "imported_symbol_count": len(collected.get("imported_symbols", [])),
            },
        }
    ]
