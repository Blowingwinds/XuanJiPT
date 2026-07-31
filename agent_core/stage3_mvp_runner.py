"""Deterministic local Stage 3 MVP runner and CLI."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from agent_core.environment_graph import InMemoryEnvironmentGraphStore
from agent_core.mvp_runner import build_local_stage1_ptt_plan
from agent_core.stage2_contract import accept_stage1_ptt_plan
from agent_core.stage3_runtime_loop import run_stage3_runtime_loop


DEFAULT_OUTPUT_PATH = Path("outputs/mvp/stage3-result.json")
DEFAULT_TASK_ID = "stage3-mvp-local-demo"


def run_stage3_mvp(
    request: dict[str, Any],
    approvals: list[dict[str, str]],
    *,
    max_ticks: int = 20,
) -> dict[str, Any]:
    stage1_plan = build_local_stage1_ptt_plan(request)
    state = accept_stage1_ptt_plan(stage1_plan)
    target = _target_from_request(stage1_plan.get("planning_request") or {})
    graph_store = InMemoryEnvironmentGraphStore(_seed_graph(target))

    if state["validation_valid"]:
        state = run_stage3_runtime_loop(
            state,
            approval_decisions=approvals,
            graph_store=graph_store,
            max_ticks=max_ticks,
            commit_verified_deltas=True,
            task_id=DEFAULT_TASK_ID,
        )

    return _summarize_result(
        stage1_plan,
        state,
        graph_store.get_target_snapshot(target),
    )


def write_stage3_mvp_result(
    result: dict[str, Any],
    output_path: str | Path,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local XuanJiPT Stage 3 flow.")
    parser.add_argument(
        "--input",
        default="inputs/examples/input_basic_assessment.json",
        help="Assessment request JSON path.",
    )
    parser.add_argument(
        "--approvals",
        help="Optional explicit Stage 3 approval decision JSON path.",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_PATH),
        help="JSON result output path.",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=20,
        help="Maximum Stage 3 runtime loop ticks.",
    )
    args = parser.parse_args(argv)

    request = _read_json_object(Path(args.input), label="Stage 3 input")
    approvals = (
        _read_json_list(Path(args.approvals), label="Stage 3 approvals")
        if args.approvals
        else []
    )
    result = run_stage3_mvp(request, approvals, max_ticks=args.max_ticks)
    output_path = write_stage3_mvp_result(result, args.output)

    print(f"Stage 3 result: {output_path}")
    print(f"Validation: {'passed' if result['validation_valid'] else 'failed'}")
    print(f"Actions: {result.get('final_action_statuses')}")
    print(f"Approval events: {len(result.get('approval_events') or [])}")
    print(f"Controlled mock findings: {result.get('controlled_mock_finding_count', 0)}")
    print(f"Active leases: {result.get('active_lease_count', 0)}")
    print(
        "Runtime reason: "
        f"{(result.get('stage3_runtime_results') or {}).get('reason')}"
    )
    return 0 if result["validation_valid"] else 1


def _read_json_object(path: Path, *, label: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{label} JSON must be an object")
    return payload


def _read_json_list(path: Path, *, label: str) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(
        isinstance(item, dict) for item in payload
    ):
        raise ValueError(f"{label} JSON must be an array of objects")
    return payload


def _summarize_result(
    stage1_plan: dict[str, Any],
    state: dict[str, Any],
    graph_snapshot: dict[str, Any],
) -> dict[str, Any]:
    actions = [
        node
        for node in (state.get("ptt_dag") or {}).get("nodes", [])
        if node.get("level") == "Action"
    ]
    deltas = list(state.get("blackboard_deltas") or [])
    controlled_findings = [
        finding
        for delta in deltas
        for finding in delta.get("findings", [])
        if finding.get("finding_type") == "mock_exploit_validation"
        and finding.get("validation_method") == "controlled_mock"
    ]
    unsafe_evidence = [
        finding
        for finding in controlled_findings
        if finding.get("evidence", {}).get("no_payload_generated") is not True
        or finding.get("evidence", {}).get("no_network_exploit_sent") is not True
    ]
    runtime_results = dict(state.get("stage3_runtime_results") or {})
    return {
        "input_type": "stage3_local_mvp",
        "stage1_plan": stage1_plan,
        "validation_valid": bool(state.get("validation_valid")),
        "validation_errors": list(state.get("validation_errors") or []),
        "selected_route_id": state.get("selected_route_id"),
        "stage3_runtime_results": runtime_results,
        "tick_count": int(runtime_results.get("tick_count", 0)),
        "final_action_statuses": {
            str(action.get("node_id") or ""): str(action.get("status") or "")
            for action in actions
        },
        "truth_version": int(state.get("truth_version", 0)),
        "blackboard_delta_count": len(deltas),
        "blackboard_deltas": deltas,
        "lease_events": list(state.get("lease_events") or []),
        "approval_queue": list(state.get("approval_queue") or []),
        "approval_events": list(state.get("approval_events") or []),
        "active_leases": dict(state.get("leases") or {}),
        "active_lease_count": len(state.get("leases") or {}),
        "controlled_mock_finding_count": len(controlled_findings),
        "unsafe_evidence_records": unsafe_evidence,
        "graph_commit": runtime_results.get("graph_commit"),
        "graph_snapshot": graph_snapshot,
    }


def _target_from_request(request: dict[str, Any]) -> str:
    scope = request.get("scope") or []
    if isinstance(scope, str):
        return scope
    if scope:
        return str(scope[0])
    return "192.168.15.3"


def _seed_graph(target: str) -> dict[str, Any]:
    return {
        "targets": {
            target: {
                "asset": {"host": target, "asset_type": "host"},
                "services": [
                    {
                        "port": 80,
                        "protocol": "tcp",
                        "service_name": "http",
                    }
                ],
                "facts": {},
                "findings": [],
            }
        }
    }


if __name__ == "__main__":
    raise SystemExit(main())

