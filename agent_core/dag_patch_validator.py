"""Validation for constrained DAG patch proposals."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from dag_builder.models import ACTION_STATUSES
from knowledge_base.loaders import load_yaml

from .action_status import transition_action_status
from .flow.input import ScopePolicy
from .dag_patch import (
    PATCH_TYPES,
    PatchValidationResult,
    action_by_id,
    node_by_id,
    proposal_patch_key,
    technique_node_by_technique_id,
)


TERMINAL_OR_ACTIVE_STATUSES = frozenset({"running", "leased", "success", "failed", "skipped"})


def validate_dag_patch_proposal(
    state: dict[str, Any],
    proposal: dict[str, Any],
    *,
    allowed_patch_types: set[str] | list[str] | tuple[str, ...] | None = None,
) -> PatchValidationResult:
    errors: list[str] = []
    warnings: list[str] = []

    dag = state.get("ptt_dag")
    if not isinstance(dag, dict):
        return PatchValidationResult(False, ["state.ptt_dag is required"])

    if proposal.get("type") != "dag_patch_proposal":
        errors.append("proposal.type must be dag_patch_proposal")

    current_truth = int(state.get("truth_version", 0))
    used_truth = proposal.get("truth_version_used")
    if used_truth != current_truth:
        errors.append(
            f"truth_version mismatch: proposal used {used_truth} but current is {current_truth}"
        )

    patches = proposal.get("patches")
    if not isinstance(patches, list):
        errors.append("proposal.patches must be a list")
        patches = []

    history_keys = {
        proposal_patch_key(existing)
        for existing in state.get("dag_patch_proposals", [])
        if isinstance(existing, dict)
    }
    if proposal_patch_key(proposal) in history_keys:
        warnings.append("duplicate dag patch proposal")

    allowed = set(allowed_patch_types or PATCH_TYPES)
    context = _load_patch_context()
    authorized_scope = tuple(
        str(item)
        for item in (state.get("execution_identity") or {}).get("authorized_scope", ())
    )
    for index, patch in enumerate(patches):
        if not isinstance(patch, dict):
            errors.append(f"patches[{index}] must be an object")
            continue
        _validate_patch(
            patch,
            dag,
            allowed,
            context,
            errors,
            authorized_scope=authorized_scope,
        )

    return PatchValidationResult(valid=not errors, errors=errors, warnings=warnings)


def _validate_patch(
    patch: dict[str, Any],
    dag: dict[str, Any],
    allowed_patch_types: set[str],
    context: dict[str, Any],
    errors: list[str],
    *,
    authorized_scope: tuple[str, ...],
) -> None:
    op = patch.get("op")
    if op not in PATCH_TYPES:
        errors.append(f"unknown patch op: {op}")
        return
    if op not in allowed_patch_types:
        errors.append(f"patch op is not allowed: {op}")
        return

    _validate_patch_scope(patch, authorized_scope, errors)

    if op in {"prune_action", "suspend_action", "resume_action"}:
        _validate_status_patch(patch, dag, errors)
    elif op == "add_operator_action_from_template":
        _validate_add_operator_action(patch, dag, context, errors)
    elif op == "replace_operator_action_from_template":
        _validate_replace_operator_action(patch, dag, context, errors)
    elif op == "update_action_inputs":
        _validate_update_inputs(patch, dag, errors)
    elif op == "mark_assumption_invalid":
        if not patch.get("reason"):
            errors.append("mark_assumption_invalid requires reason")
    elif op == "request_user_clarification":
        if not patch.get("question"):
            errors.append("request_user_clarification requires question")


def _validate_patch_scope(
    patch: dict[str, Any],
    authorized_scope: tuple[str, ...],
    errors: list[str],
) -> None:
    if not authorized_scope:
        return
    policy = ScopePolicy()
    values: list[tuple[str, Any]] = []
    for field in ("target", "host", "url"):
        if field in patch:
            values.append((field, patch.get(field)))
        inputs = patch.get("inputs")
        if isinstance(inputs, dict) and field in inputs:
            values.append((f"inputs.{field}", inputs.get(field)))
    for field, value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        candidate = _scope_host(value)
        if not policy.contains(candidate, authorized_scope):
            errors.append(
                f"patch {patch.get('op')} {field} {value!r} is outside authorized scope"
            )


def _scope_host(value: str) -> str:
    """Extract the host from a URL or host:port without widening scope."""

    text = str(value).strip()
    try:
        parsed = urlsplit(text if "://" in text else f"//{text}")
        if parsed.hostname:
            return parsed.hostname
    except ValueError:
        pass
    return text


def _validate_status_patch(
    patch: dict[str, Any],
    dag: dict[str, Any],
    errors: list[str],
) -> None:
    action = action_by_id(dag, str(patch.get("action_id", "")))
    if action is None:
        errors.append(f"unknown action_id: {patch.get('action_id')}")
        return
    target_status = {
        "prune_action": "pruned",
        "suspend_action": "suspended",
        "resume_action": "ready",
    }[patch["op"]]
    try:
        probe = deepcopy(action)
        transition_action_status(probe, target_status, reason=str(patch.get("reason", "")))
    except ValueError as exc:
        errors.append(str(exc))


def _validate_update_inputs(
    patch: dict[str, Any],
    dag: dict[str, Any],
    errors: list[str],
) -> None:
    action = action_by_id(dag, str(patch.get("action_id", "")))
    if action is None:
        errors.append(f"unknown action_id: {patch.get('action_id')}")
        return
    if action.get("status") in TERMINAL_OR_ACTIVE_STATUSES:
        errors.append(f"cannot update inputs for Action status: {action.get('status')}")
    if not isinstance(patch.get("inputs"), dict):
        errors.append("update_action_inputs requires inputs object")


def _validate_add_operator_action(
    patch: dict[str, Any],
    dag: dict[str, Any],
    context: dict[str, Any],
    errors: list[str],
) -> None:
    action_id = str(patch.get("action_id", ""))
    if not action_id:
        errors.append("add_operator_action_from_template requires action_id")
    elif action_id in node_by_id(dag):
        errors.append(f"action_id already exists: {action_id}")

    technique_id = str(patch.get("parent_technique_id", ""))
    if technique_node_by_technique_id(dag, technique_id) is None:
        errors.append(f"unknown parent_technique_id in current DAG: {technique_id}")

    operator_id = str(patch.get("operator_id", ""))
    operator = context["operators_by_id"].get(operator_id)
    if operator is None:
        errors.append(f"unknown operator_id: {operator_id}")
        return

    candidate_ids = set(
        context["mapping"]
        .get("techniques", {})
        .get(technique_id, {})
        .get("candidate_operators", [])
    )
    if operator_id not in candidate_ids:
        errors.append(
            f"operator_id {operator_id} is not a candidate for technique {technique_id}"
        )

    for dependency_id in patch.get("depends_on", []) or []:
        dependency = action_by_id(dag, str(dependency_id))
        if dependency is None:
            errors.append(f"depends_on references unknown Action: {dependency_id}")


def _validate_replace_operator_action(
    patch: dict[str, Any],
    dag: dict[str, Any],
    context: dict[str, Any],
    errors: list[str],
) -> None:
    original = action_by_id(dag, str(patch.get("action_id", "")))
    if original is None:
        errors.append(f"unknown action_id: {patch.get('action_id')}")
        return
    if original.get("status") in TERMINAL_OR_ACTIVE_STATUSES:
        errors.append(f"cannot replace Action status: {original.get('status')}")
        return
    add_patch = dict(patch)
    add_patch["op"] = "add_operator_action_from_template"
    add_patch.setdefault("parent_technique_id", original.get("technique_id"))
    add_patch.setdefault("action_id", f"{patch.get('action_id')}-replacement")
    _validate_add_operator_action(add_patch, dag, context, errors)


def validate_action_status(status: str) -> bool:
    return status in ACTION_STATUSES


def _load_patch_context() -> dict[str, Any]:
    operators = load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    return {
        "operators_by_id": {operator["operator_id"]: operator for operator in operators},
        "mapping": load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml"),
    }
