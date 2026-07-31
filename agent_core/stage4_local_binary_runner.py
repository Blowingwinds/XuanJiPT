"""Run real local PE triage through the sealed Stage 3 lease boundary."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Any

from agent_core.agents import ArbiterAgent, LeasedExecutionAgent
from agent_core.lease_manager import InMemoryLeaseManager
from agent_core.stage4_runtime import build_portable_binary_operator_runtime
from knowledge_base.loaders import load_yaml


DEFAULT_OUTPUT_PATH = Path("outputs/mvp/stage4-local-binary-result.json")


def run_local_binary_triage(artifact_path: str | Path) -> dict[str, Any]:
    artifact = _validated_artifact(artifact_path)
    action = _binary_triage_action(artifact)
    state = _initial_state(action)
    manager = InMemoryLeaseManager()
    arbiter = ArbiterAgent(
        manager,
        approval_policy=load_yaml("knowledge_base/policies/approval_policy.yaml"),
    )

    state = arbiter.run(state)
    arbitration_result = deepcopy(state.get("arbitration_result") or {})
    if arbitration_result.get("status") == "leased":
        state = LeasedExecutionAgent(
            manager,
            operator_runtime=build_portable_binary_operator_runtime(),
        ).run(state)

    final_action = next(
        node
        for node in state["ptt_dag"]["nodes"]
        if node.get("node_id") == action["node_id"]
    )
    deltas = list(state.get("blackboard_deltas") or [])
    return {
        "input_type": "stage4_local_binary_triage",
        "artifact_path": str(artifact),
        "action_status": str(final_action.get("status") or ""),
        "arbitration_result": arbitration_result,
        "execution_result": deepcopy(state.get("stage3_execution_result") or {}),
        "blackboard_delta": deepcopy(deltas[-1] if deltas else {}),
        "truth_version": int(state.get("truth_version", 0)),
        "lease_events": list(state.get("lease_events") or []),
        "active_lease_count": len(manager.active_leases()),
    }


def write_local_binary_result(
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
    parser = argparse.ArgumentParser(
        description="Run real local binary triage through Stage 3 leases."
    )
    parser.add_argument(
        "--artifact",
        default=sys.executable,
        help="Local PE artifact path; defaults to the current Python executable.",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_PATH),
        help="JSON result output path.",
    )
    args = parser.parse_args(argv)

    result = run_local_binary_triage(args.artifact)
    output_path = write_local_binary_result(result, args.output)
    print(f"Stage 4 local result: {output_path}")
    print(f"Artifact: {result['artifact_path']}")
    print(f"Action: {result['action_status']}")
    print(f"Active leases: {result['active_lease_count']}")
    return 0 if result["action_status"] == "success" else 1


def _validated_artifact(artifact_path: str | Path) -> Path:
    path = Path(artifact_path)
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError(f"artifact_path does not exist: {path}") from exc
    if not resolved.is_file():
        raise ValueError(f"artifact_path is not a file: {resolved}")
    return resolved


def _binary_triage_action(artifact: Path) -> dict[str, Any]:
    return {
        "node_id": "act-stage4-local-binary-triage",
        "level": "Action",
        "status": "ready",
        "operator_id": "op_binary_static_triage",
        "semantic_action_type": "binary_static_triage",
        "category": "reverse",
        "target": str(artifact),
        "parameters": {"artifact_path": str(artifact)},
        "risk_level": "low",
        "requires_human_approval": False,
        "side_effects": {
            "state_change": "none",
            "credential_exposure": "none",
            "service_disruption": "none",
        },
        "truth_version": 0,
    }


def _initial_state(action: dict[str, Any]) -> dict[str, Any]:
    target = str(action["target"])
    return {
        "validation_valid": True,
        "ptt_dag": {"nodes": [deepcopy(action)], "edges": []},
        "target_blackboard": {
            "target": target,
            "truth_version": 0,
            "targets": {target: {}},
            "blackboard_deltas": [],
        },
        "blackboard_deltas": [],
        "truth_version": 0,
        "leases": {},
        "lease_events": [],
        "approval_queue": [],
        "approval_events": [],
    }


if __name__ == "__main__":
    raise SystemExit(main())
