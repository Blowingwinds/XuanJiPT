"""Bounded, redacted summaries for replanning and final reporting."""

from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from typing import Any

SENSITIVE_PARTS = (
    "password",
    "secret",
    "token",
    "credential",
    "authorization",
    "cookie",
    "set-cookie",
    "private_key",
)
FORBIDDEN_OUTPUT_KEYS = {
    "stdout",
    "stderr",
    "raw_output",
    "raw_stdout",
    "raw_stderr",
    "command",
    "commands",
    "argv",
    "payload",
}


def build_blackboard_summary(
    state: dict[str, Any],
    *,
    max_targets: int = 25,
    max_findings: int = 100,
    max_deltas: int = 50,
    max_text_chars: int | None = None,
) -> dict[str, Any]:
    """Build a bounded structured view without raw tool output."""

    blackboard = state.get("target_blackboard") or state.get("blackboard_snapshot") or {}
    truth_version = int(
        blackboard.get("truth_version", state.get("truth_version", 0)) or 0
    )
    actions = _actions(state)
    action_views = [
        {
            "action_id": str(action.get("node_id") or action.get("action_id") or ""),
            "operator_id": str(action.get("operator_id") or ""),
            "target": str(action.get("target") or ""),
            "status": str(action.get("status") or ""),
            "status_reason": str(action.get("status_reason") or ""),
        }
        for action in actions
    ]
    targets = []
    for target_id, target in list((blackboard.get("targets") or {}).items())[:max_targets]:
        target = target if isinstance(target, dict) else {}
        targets.append(
            {
                "target_id": str(target_id),
                "asset": _redact(target.get("asset") or {}),
                "services": _bounded_list(_redact(target.get("services") or []), 50),
                "facts": _redact(target.get("facts") or {}),
                "findings": _bounded_list(_redact(target.get("findings") or []), max_findings),
            }
        )

    findings = [
        finding
        for target in targets
        for finding in target.get("findings", [])
        if isinstance(finding, dict)
    ][:max_findings]
    pruning_events = _bounded_list(_redact(state.get("pruning_events") or []), max_deltas)
    summary = {
        "truth_version": truth_version,
        "target_count": len(targets),
        "targets": targets,
        "actions": action_views,
        "action_status_counts": dict(Counter(view["status"] for view in action_views)),
        "blocked_action_ids": [
            view["action_id"]
            for view in action_views
            if view["status"] not in {"success", "failed", "skipped", "pruned"}
        ],
        "waiting_approval_action_ids": [
            view["action_id"] for view in action_views if view["status"] == "waiting_approval"
        ],
        "findings": findings,
        "recent_deltas": _bounded_list(
            _redact(blackboard.get("blackboard_deltas") or state.get("blackboard_deltas") or []),
            max_deltas,
        ),
        "pruning_events": pruning_events,
        "evidence_refs": [
            str(item.get("evidence_ref"))
            for item in state.get("evidence_records", [])
            if isinstance(item, dict) and item.get("evidence_ref")
        ],
    }
    if max_text_chars is not None:
        summary = _bound_summary(summary, max_text_chars)
    return summary


def render_blackboard_summary(summary: dict[str, Any]) -> str:
    lines = [f"truth_version={summary.get('truth_version', 0)}"]
    counts = summary.get("action_status_counts") or {}
    if counts:
        lines.append("action_status_counts=" + json.dumps(counts, sort_keys=True))
    for action in summary.get("actions", []):
        action_id = action.get("action_id") or "unknown-action"
        status = action.get("status") or "unknown"
        reason = action.get("status_reason")
        lines.append(f"{action_id}: {status}" + (f" ({reason})" if reason else ""))
    for finding in summary.get("findings", []):
        lines.append(
            f"finding: {finding.get('finding_id') or finding.get('finding_type') or 'finding'}"
        )
    return "\n".join(lines)


def _actions(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        node
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
    ]


def _bounded_list(items: Any, limit: int) -> list[Any]:
    return list(items)[: max(0, int(limit))] if isinstance(items, list) else []


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key).casefold()
            if key_text in FORBIDDEN_OUTPUT_KEYS:
                result[key] = "[REDACTED]"
            elif any(part in key_text for part in SENSITIVE_PARTS):
                result[key] = "[REDACTED]"
            else:
                result[key] = _redact(item)
        return result
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, tuple):
        return [_redact(item) for item in value]
    return value


def _bound_summary(summary: dict[str, Any], max_text_chars: int) -> dict[str, Any]:
    if max_text_chars <= 0:
        return {"truth_version": summary.get("truth_version", 0), "truncated": True}
    candidate = deepcopy(summary)
    if len(json.dumps(candidate, ensure_ascii=False)) <= max_text_chars:
        return candidate
    candidate["recent_deltas"] = []
    candidate["findings"] = candidate.get("findings", [])[:10]
    for target in candidate.get("targets", []):
        target["facts"] = {key: value for key, value in list(target.get("facts", {}).items())[:20]}
        target["findings"] = target.get("findings", [])[:10]
    candidate["truncated"] = True
    encoded = json.dumps(candidate, ensure_ascii=False)
    if len(encoded) <= max_text_chars:
        return candidate
    candidate["targets"] = []
    candidate["findings"] = []
    candidate["truncated"] = True
    candidate["redaction_notice"] = "[REDACTED]"
    if len(json.dumps(candidate, ensure_ascii=False)) > max_text_chars:
        return {
            "truth_version": summary.get("truth_version", 0),
            "truncated": True,
            "redaction_notice": "[REDACTED]",
        }
    return candidate
