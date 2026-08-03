"""Atomic adapter for a registered command recipe, never a raw shell command."""

from __future__ import annotations

from typing import Any

from tool_library.command_recipe_registry import CommandRecipeRegistry
from tool_library.execution_models import AtomicActionResult, BackendResult, InvocationSpec

from .local_read import _failure_result, _invocation, _safe_trace


class CommandRecipeAdapter:
    tool_id = "command_recipe"
    _FORBIDDEN_INPUTS = {"command", "command_line", "raw_command", "shell"}

    def __init__(self, registry: CommandRecipeRegistry) -> None:
        self.registry = registry

    def validate(self, inputs: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        forbidden = self._FORBIDDEN_INPUTS.intersection(inputs)
        if forbidden:
            raise ValueError("raw command strings are prohibited")
        if "executable" in inputs:
            raise ValueError("executable is owned by the registered recipe")
        if inputs.get("detach") or "detach" in inputs:
            raise ValueError("detach requests are prohibited")
        recipe_id = str(inputs.get("recipe_id") or "").strip()
        recipe = self.registry.require(recipe_id)
        parameters = {
            key: value
            for key, value in inputs.items()
            if key not in {"recipe_id", "timeout_seconds"}
        }
        values = recipe.validate_parameters(parameters, context)
        timeout = float(inputs.get("timeout_seconds", recipe.timeout_default))
        if not recipe.timeout_minimum <= timeout <= recipe.timeout_maximum:
            raise ValueError("timeout_seconds is outside the recipe range")
        return {"recipe_id": recipe_id, "parameters": values, "timeout_seconds": timeout}

    def build_invocation(self, inputs: dict[str, Any], context: dict[str, Any]) -> InvocationSpec:
        recipe = self.registry.require(str(inputs["recipe_id"]))
        argv = recipe.build_argv(dict(inputs["parameters"]))
        if argv[0] != recipe.executable:
            raise ValueError("recipe argv[0] must equal executable")
        return _invocation(
            recipe.executable,
            argv,
            {
                **context,
                "timeout_seconds": float(inputs["timeout_seconds"]),
                "sandbox_profile": recipe.sandbox_profile,
            },
        )

    def parse(self, result: BackendResult, inputs: dict[str, Any]) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        recipe = self.registry.require(str(inputs["recipe_id"]))
        raw = result.stdout.decode("utf-8", errors="replace")
        if recipe.parser == "lines":
            outputs: dict[str, Any] = {"lines": raw.splitlines()}
        else:
            outputs = {"summary": raw.strip()}
        return AtomicActionResult(
            status="success",
            outputs=outputs,
            backend_trace=_safe_trace(result.backend_trace),
        )
