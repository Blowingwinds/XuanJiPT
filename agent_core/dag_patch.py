"""Constrained patch model helpers for dynamic PTT-DAG replanning."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


PATCH_TYPES = frozenset(
    {
        "prune_action",
        "suspend_action",
        "resume_action",
        "update_action_inputs",
        "mark_assumption_invalid",
        "add_operator_action_from_template",
        "replace_operator_action_from_template",
        "request_user_clarification",
    }
)


@dataclass(slots=True)
class PatchValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def proposal_patch_key(proposal: dict[str, Any]) -> tuple[Any, ...]:
    """Return a stable coarse key for deduplicating proposal history."""

    return (
        proposal.get("type"),
        proposal.get("truth_version_used"),
        tuple(
            (
                patch.get("op"),
                patch.get("action_id"),
                patch.get("operator_id"),
                patch.get("parent_technique_id"),
            )
            for patch in proposal.get("patches", [])
            if isinstance(patch, dict)
        ),
    )


def action_nodes(dag: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in dag.get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
    ]


def node_by_id(dag: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        node["node_id"]: node
        for node in dag.get("nodes", [])
        if isinstance(node, dict) and node.get("node_id")
    }


def action_by_id(dag: dict[str, Any], action_id: str) -> dict[str, Any] | None:
    node = node_by_id(dag).get(action_id)
    if node is None or node.get("level") != "Action":
        return None
    return node


def technique_node_by_technique_id(
    dag: dict[str, Any],
    technique_id: str,
) -> dict[str, Any] | None:
    for node in dag.get("nodes", []):
        if (
            isinstance(node, dict)
            and node.get("level") == "Technique"
            and node.get("technique_id") == technique_id
        ):
            return node
    return None
