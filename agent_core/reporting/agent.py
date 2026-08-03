"""Deterministic Stage 5 report assembly."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import re
from typing import Any
from uuid import uuid4

from ..blackboard.summary import build_blackboard_summary
from ..evidence import EvidenceStore, evidence_records_from_delta


REPORT_VERSION = "stage5.v1"
TERMINAL_STATUSES = {"success", "failed", "skipped", "pruned"}
SENSITIVE_KEYS = (
    "password",
    "secret",
    "token",
    "credential",
    "authorization",
    "cookie",
    "set-cookie",
    "private_key",
)
SENSITIVE_TEXT = re.compile(r"(?i)(authorization|set-cookie|cookie)\s*:")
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


def build_verified_native_result_payload(
    action: dict[str, Any],
    *,
    requested_status: str,
    summary: str,
    evidence_refs: list[str],
) -> dict[str, Any]:
    """Build a result payload only from terminal runtime state and verified refs."""

    action_status = str(action.get("status") or "")
    if action_status not in TERMINAL_STATUSES:
        raise ValueError("result requires a terminal Action state")
    if requested_status == "success" and action_status != "success":
        raise ValueError("successful result requires a successful terminal Action")
    if not evidence_refs:
        raise ValueError("successful result requires evidence_refs")
    return {
        "action_id": str(action.get("action_id") or action.get("node_id") or ""),
        "action_status": action_status,
        "status": requested_status,
        "summary": str(summary).strip(),
        "evidence_refs": list(evidence_refs),
    }


def build_assessment_report(
    source: dict[str, Any],
    *,
    generated_at: str | None = None,
    report_id: str | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a stable, redacted report from raw runtime state or runner output."""

    state = _normalize_source(source)
    summary = build_blackboard_summary(state)
    evidence = _evidence_records(state)
    actions = _action_views(state)
    findings = _findings(state)
    validation = {
        "valid": bool(state.get("validation_valid")),
        "errors": list(state.get("validation_errors") or []),
    }
    runtime = dict(
        state.get("stage3_runtime_results")
        or state.get("stage2_runtime_results")
        or state.get("execution_result")
        or {}
    )
    report = {
        "report_version": REPORT_VERSION,
        "report_id": report_id or f"report-{uuid4().hex[:12]}",
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        "truth_version": int(summary.get("truth_version", 0)),
        "status": str(runtime.get("reason") or _overall_status(actions)),
        "goal": _goal(state),
        "scope": _scope(state),
        "sections": {
            "ptt_dag": {
                "route_id": _route_id(state),
                "validation": validation,
                "action_status_counts": summary.get("action_status_counts", {}),
                "actions": actions,
                "edges": deepcopy((state.get("ptt_dag") or {}).get("edges", [])),
            },
            "findings": findings,
            "evidence": evidence,
            "pruning_events": deepcopy(state.get("pruning_events") or []),
            "approval_events": deepcopy(state.get("approval_events") or []),
            "lease_events": _lease_events(state),
            "execution": {
                "runtime_reason": str(runtime.get("reason") or ""),
                "tick_count": int(runtime.get("tick_count", 0) or 0),
                "blocked_action_ids": list(
                    runtime.get("blocked_action_ids")
                    or summary.get("blocked_action_ids")
                    or []
                ),
            },
            "blackboard_summary": summary,
        },
        "policy": {
            "report_policy_id": str((policy or {}).get("policy_id") or "default_mvp_report_policy"),
            "raw_tool_output_included": False,
            "redaction_enabled": True,
        },
    }
    return _redact_report(report)


class ReportAgent:
    """Terminal report agent; it only reads state and writes report fields."""

    agent_id = "report-agent"

    def __init__(self, *, policy: dict[str, Any] | None = None):
        self.policy = dict(policy or {})

    def run(
        self,
        state: dict[str, Any],
        *,
        generated_at: str | None = None,
    ) -> dict[str, Any]:
        next_state = deepcopy(state)
        report = build_assessment_report(
            next_state,
            generated_at=generated_at,
            policy=self.policy,
        )
        next_state["report_data"] = report
        from .serializers import render_report

        next_state["report"] = render_report(report, "markdown")
        next_state["final_response"] = _final_response(report)
        next_state["report_agent_id"] = self.agent_id
        return next_state


def _normalize_source(source: dict[str, Any]) -> dict[str, Any]:
    if "stage1_plan" not in source:
        state = deepcopy(source)
        if "blackboard_deltas" not in state and state.get("blackboard_delta"):
            state["blackboard_deltas"] = [deepcopy(state["blackboard_delta"])]
        if "ptt_dag" not in state and state.get("action_status"):
            state["ptt_dag"] = {
                "selected_route_id": state.get("selected_route_id"),
                "nodes": [
                    {
                        "node_id": "act-stage4-local-binary-triage",
                        "level": "Action",
                        "operator_id": "op_binary_static_triage",
                        "target": state.get("artifact_path"),
                        "status": state.get("action_status"),
                    }
                ],
                "edges": [],
            }
        if not state.get("evidence_records"):
            state["evidence_records"] = _evidence_records(state)
        return state

    plan = source.get("stage1_plan") or {}
    request = plan.get("planning_request") or {}
    tree = plan.get("ptt_tree") or {}
    action_statuses = source.get("final_action_statuses") or {}
    nodes = []
    for action in _tree_actions(tree):
        action_id = str(action.get("action_id") or "")
        nodes.append(
            {
                "node_id": action_id,
                "level": "Action",
                "operator_id": action.get("operator_id"),
                "target": action.get("target"),
                "status": action_statuses.get(action_id, action.get("status", "pending")),
                "status_reason": action.get("status_reason"),
            }
        )
    normalized = {
        **deepcopy(source),
        "request": request,
        "selected_route_id": source.get("selected_route_id") or tree.get("route_id"),
        "ptt_dag": {
            "selected_route_id": tree.get("route_id"),
            "nodes": nodes,
            "edges": deepcopy(tree.get("edges") or []),
        },
        "target_blackboard": deepcopy(
            source.get("target_blackboard")
            or source.get("graph_snapshot")
            or {}
        ),
        "truth_version": int(source.get("truth_version", 0) or 0),
        "evidence_records": deepcopy(source.get("evidence_records") or []),
    }
    if not normalized["evidence_records"]:
        normalized["evidence_records"] = _evidence_records(normalized)
    return normalized


def _tree_actions(tree: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        action
        for tactic in tree.get("tactics", [])
        for technique in tactic.get("techniques", [])
        for action in technique.get("actions", [])
        if isinstance(action, dict)
    ]


def _action_views(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "action_id": str(node.get("node_id") or node.get("action_id") or ""),
            "operator_id": str(node.get("operator_id") or ""),
            "target": str(node.get("target") or ""),
            "status": str(node.get("status") or ""),
            "status_reason": str(node.get("status_reason") or ""),
        }
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if isinstance(node, dict) and node.get("level") == "Action"
    ]


def _findings(state: dict[str, Any]) -> list[dict[str, Any]]:
    blackboard = state.get("target_blackboard") or state.get("blackboard_snapshot") or {}
    findings: list[dict[str, Any]] = []
    for target_id, target in (blackboard.get("targets") or {}).items():
        if not isinstance(target, dict):
            continue
        for finding in target.get("findings", []) or []:
            if isinstance(finding, dict):
                item = deepcopy(finding)
                item.setdefault("target", target_id)
                findings.append(item)
    if findings:
        return findings
    for delta in state.get("blackboard_deltas") or []:
        for finding in delta.get("findings", []) or []:
            if isinstance(finding, dict):
                findings.append(deepcopy(finding))
    return findings


def _evidence_records(state: dict[str, Any]) -> list[dict[str, Any]]:
    store = EvidenceStore(state.get("evidence_records") or [])
    for index, delta in enumerate(state.get("blackboard_deltas") or [], start=1):
        if isinstance(delta, dict):
            store.extend(evidence_records_from_delta(delta, delta_index=index))
    return store.snapshot()


def _lease_events(state: dict[str, Any]) -> list[dict[str, Any]]:
    return deepcopy(state.get("lease_events") or state.get("leases") or [])


def _goal(state: dict[str, Any]) -> str:
    request = state.get("request") or {}
    if request.get("goal"):
        return str(request["goal"])
    plan = state.get("stage1_plan") or {}
    return str((plan.get("planning_request") or {}).get("goal") or "")


def _scope(state: dict[str, Any]) -> list[str]:
    request = state.get("request") or {}
    if not request:
        request = (state.get("stage1_plan") or {}).get("planning_request") or {}
    scope = request.get("scope") or []
    return [str(item) for item in (scope if isinstance(scope, list) else [scope])]


def _route_id(state: dict[str, Any]) -> str | None:
    return state.get("selected_route_id") or (state.get("ptt_dag") or {}).get("selected_route_id")


def _overall_status(actions: list[dict[str, Any]]) -> str:
    statuses = {action.get("status") for action in actions}
    if "failed" in statuses:
        return "terminal_with_failures"
    if statuses & {"skipped", "pruned"}:
        return "terminal_with_skips"
    if statuses - TERMINAL_STATUSES:
        return "incomplete"
    return "all_actions_terminal"


def _final_response(report: dict[str, Any]) -> str:
    sections = report["sections"]
    counts = sections["ptt_dag"].get("action_status_counts") or {}
    return (
        f"Assessment report generated: {report['status']}; "
        f"truth_version={report['truth_version']}; "
        f"actions={sum(counts.values())}; findings={len(sections['findings'])}."
    )


def _redact_report(value: Any, *, key: str = "") -> Any:
    if isinstance(value, dict):
        result = {}
        for name, item in value.items():
            name_text = str(name).casefold()
            result[name] = (
                "[REDACTED]"
                if name_text in FORBIDDEN_OUTPUT_KEYS
                or any(part in name_text for part in SENSITIVE_KEYS)
                else _redact_report(item, key=name_text)
            )
        return result
    if isinstance(value, list):
        return [_redact_report(item, key=key) for item in value]
    if isinstance(value, str) and (SENSITIVE_TEXT.search(value) or any(part in key for part in SENSITIVE_KEYS)):
        return "[REDACTED]"
    return value
