"""Schema-validated registry for fixed, typed command recipes."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any, Mapping

from jsonschema import Draft202012Validator
import yaml

from tool_library.execution_models import AtomicActionResult


_RECIPE_SCHEMA = Path(__file__).parents[1] / "knowledge_base" / "schemas" / "command_recipe.schema.json"
_UNSAFE_VALUE = re.compile(r"[\x00-\x1f;&|`$<>]")
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class CommandRecipe:
    recipe_id: str
    executable: str
    argv: tuple[str, ...]
    parameters: Mapping[str, Mapping[str, Any]]
    timeout_minimum: float
    timeout_maximum: float
    timeout_default: float
    sandbox_profile: str
    side_effects: str
    parser: str

    def validate_parameters(
        self,
        values: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> dict[str, Any]:
        unknown = set(values) - set(self.parameters)
        if unknown:
            raise ValueError(f"unknown recipe parameter: {sorted(unknown)[0]}")
        normalized: dict[str, Any] = {}
        for name, spec in self.parameters.items():
            if name not in values:
                if bool(spec.get("required")):
                    raise ValueError(f"{name} is required")
                continue
            value = values[name]
            value_type = str(spec["type"])
            if value_type == "integer":
                if isinstance(value, bool):
                    raise ValueError(f"{name} must be an integer")
                try:
                    item: Any = int(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{name} must be an integer") from exc
                if item < int(spec.get("minimum", item)) or item > int(spec.get("maximum", item)):
                    raise ValueError(f"{name} is outside the allowed range")
            else:
                item = str(value).strip()
                if not item or _UNSAFE_VALUE.search(item):
                    raise ValueError(f"{name} contains prohibited shell characters")
                if value_type == "enum" and item not in set(spec.get("values") or ()):
                    raise ValueError(f"{name} is not an allowed value")
                if value_type == "work_path":
                    item = _work_path(item, name)
                pattern = spec.get("pattern")
                if pattern and re.fullmatch(str(pattern), item) is None:
                    raise ValueError(f"{name} has an invalid format")
            if bool(spec.get("authorized_scope")):
                authorized = {
                    str(scope).strip().casefold()
                    for scope in context.get("authorized_scope", ())
                    if str(scope).strip()
                }
                if str(item).casefold() not in authorized:
                    raise ValueError(f"{name} is outside the authorized scope")
            normalized[name] = item
        return normalized

    def build_argv(self, values: Mapping[str, Any]) -> tuple[str, ...]:
        def render(template: str) -> str:
            names = _PLACEHOLDER.findall(template)
            if any(name not in values for name in names):
                raise ValueError("recipe argv references an absent typed parameter")
            return _PLACEHOLDER.sub(lambda match: str(values[match.group(1)]), template)

        argv = tuple(render(item) for item in self.argv)
        if not argv or argv[0] != self.executable:
            raise ValueError("recipe argv[0] must equal executable")
        return argv


class CommandRecipeRegistry:
    def __init__(self, recipes: Mapping[str, CommandRecipe]) -> None:
        self._recipes = dict(recipes)

    @classmethod
    def load(cls, path: str | Path) -> "CommandRecipeRegistry":
        source = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        schema = json.loads(_RECIPE_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(source)
        return cls.from_mapping(source)

    @classmethod
    def from_mapping(cls, source: Mapping[str, Any]) -> "CommandRecipeRegistry":
        recipes: dict[str, CommandRecipe] = {}
        for raw in source.get("recipes") or ():
            recipe_id = str(raw.get("recipe_id") or "").strip()
            executable = str(raw.get("executable") or "").strip()
            argv = tuple(str(item) for item in raw.get("argv") or ())
            if not recipe_id or not executable:
                raise ValueError("recipe_id and executable are required")
            if recipe_id in recipes:
                raise ValueError(f"duplicate command recipe: {recipe_id}")
            if not argv or argv[0] != executable:
                raise ValueError("recipe argv[0] must equal executable")
            timeout = dict(raw.get("timeout_seconds") or {})
            minimum = float(timeout.get("minimum", 0))
            maximum = float(timeout.get("maximum", 0))
            default = float(timeout.get("default", 0))
            if not 0 < minimum <= default <= maximum:
                raise ValueError("recipe timeout default must be within its range")
            parameters = dict(raw.get("parameters") or {})
            placeholders = {
                name for item in argv for name in _PLACEHOLDER.findall(item)
            }
            if not placeholders.issubset(parameters):
                raise ValueError("recipe argv contains an undeclared placeholder")
            recipes[recipe_id] = CommandRecipe(
                recipe_id=recipe_id,
                executable=executable,
                argv=argv,
                parameters=parameters,
                timeout_minimum=minimum,
                timeout_maximum=maximum,
                timeout_default=default,
                sandbox_profile=str(raw.get("sandbox_profile") or "").strip(),
                side_effects=str(raw.get("side_effects") or "none"),
                parser=str(raw.get("parser") or "text_summary"),
            )
        return cls(recipes)

    def require(self, recipe_id: str) -> CommandRecipe:
        try:
            return self._recipes[str(recipe_id)]
        except KeyError as exc:
            raise KeyError(f"command recipe is not registered: {recipe_id}") from exc

    def recipe_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._recipes))

    @staticmethod
    def terminal_compatibility_result() -> AtomicActionResult:
        return AtomicActionResult(
            status="rejected",
            outputs={"replacement": "registered_command_recipe"},
            error_code="terminal_raw_shell_prohibited",
            error_message="raw terminal commands are prohibited; use a registered recipe",
        )


def _work_path(value: str, name: str) -> str:
    path = PurePosixPath(value)
    if not path.is_absolute() or len(path.parts) < 3 or path.parts[1] != "work":
        raise ValueError(f"{name} must be below /work")
    if ".." in path.parts:
        raise ValueError(f"{name} cannot contain parent traversal")
    return str(path)
