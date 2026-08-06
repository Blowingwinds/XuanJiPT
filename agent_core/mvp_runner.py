"""Local deterministic MVP runner for Stage 1 to Stage 2 smoke execution."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from agent_core.environment_graph import InMemoryEnvironmentGraphStore
from agent_core.execution.mock_exploit_validation import mock_exploit_validation_enabled
from agent_core.orchestration.stage2_contract import accept_stage1_ptt_plan
from agent_core.orchestration.stage2_runtime_loop import run_stage2_runtime_loop


DEFAULT_OUTPUT_PATH = Path("outputs/mvp/mvp-result.json")
DEFAULT_TARGET = "192.168.15.3"
DEFAULT_TASK_ID = "mvp-local-demo"
MOCK_EXPLOIT_ACTION_SPECS = (
    ("act-exploit-cve-triage", "op_cve_exploitability_triage"),
    ("act-exploit-config-risk", "op_config_risk_exploit_validation"),
    (
        "act-exploit-apache-path-traversal",
        "op_apache_httpd_path_traversal_exploit_validation",
    ),
    (
        "act-exploit-apache-rewrite-proxy",
        "op_apache_httpd_rewrite_proxy_exploit_validation",
    ),
    (
        "act-exploit-shiro-rememberme",
        "op_shiro_rememberme_deserialization_exploit_validation",
    ),
    (
        "act-exploit-public-app-exposure",
        "op_public_app_exposure_exploit_validation",
    ),
)


class MissingScopeError(ValueError):
    """Raised when an executable assessment request has no explicit scope."""


def build_local_stage1_ptt_plan(request: dict[str, Any]) -> dict[str, Any]:
    target = _target_from_request(request)
    goal = str(request.get("goal") or "Assess authorized target exposure")
    intent = str(request.get("intent") or "basic_security_assessment")
    constraints = dict(request.get("constraints") or {})
    enable_mock_exploit_validation = mock_exploit_validation_enabled(constraints)

    if intent == "local_artifact_static_triage":
        artifact_path = str(request.get("artifact_path") or target)
        return {
            "type": "ptt_plan",
            "planning_request": {
                "goal": goal,
                "intent": intent,
                "scope": [artifact_path],
                "constraints": constraints,
                **_legacy_compatibility_fields(request),
            },
            "ptt_tree": {
                "route_id": "route_basic_exposure_assessment",
                "route_name": "local_artifact_static_triage",
                "tactics": [
                    {
                        "tactic_id": "TA0043",
                        "name": "Reconnaissance",
                        "techniques": [
                            {
                                "technique_id": "T1592.002",
                                "name": "Gather Victim Host Information: Software",
                                "actions": [
                                    {
                                        "action_id": "act-binary-triage",
                                        "operator_id": "op_binary_static_triage",
                                        "operator_name": "binary_static_triage",
                                        "status": "ready",
                                        "target": artifact_path,
                                        "artifact_path": artifact_path,
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        }

    return {
        "type": "ptt_plan",
        "planning_request": {
            "goal": goal,
            "intent": intent,
            "scope": [target],
            "constraints": constraints,
            **_legacy_compatibility_fields(request),
        },
        "ptt_tree": {
            "route_id": "route_basic_exposure_assessment",
            "route_name": "basic_exposure_assessment",
            "tactics": [
                _basic_exposure_recon_tactic(target),
                *(
                    [_mock_exploit_validation_tactic(target)]
                    if enable_mock_exploit_validation
                    else []
                ),
            ],
        },
    }


def build_single_host_nmap_stage1_plan(request: dict[str, Any]) -> dict[str, Any]:
    """Build the minimal real-environment plan for one explicitly scoped host."""

    scope = request.get("scope") or []
    if isinstance(scope, str):
        scope = [scope]
    if len(scope) != 1:
        raise MissingScopeError("single-host live assessment requires exactly one target")
    target = str(scope[0])
    constraints = dict(request.get("constraints") or {})
    constraints.update(
        {
            "non_destructive": True,
            "allow_high_risk": False,
            "max_risk_level": "medium",
        }
    )
    return {
        "type": "ptt_plan",
        "planning_request": {
            "goal": str(request.get("goal") or f"Assess {target}"),
            "intent": str(request.get("intent") or "basic_security_assessment"),
            "scope": [target],
            "constraints": constraints,
            **_legacy_compatibility_fields(request),
        },
        "ptt_tree": {
            "route_id": "route_basic_exposure_assessment",
            "route_name": "single_host_nmap_live_assessment",
            "tactics": [
                {
                    "tactic_id": "TA0043",
                    "name": "Reconnaissance",
                    "techniques": [
                        {
                            "technique_id": "T1595",
                            "name": "Active Scanning",
                            "actions": [
                                {
                                    "action_id": "act-port-scan",
                                    "operator_id": "op_port_scan",
                                    "operator_name": "port_scan",
                                    "status": "ready",
                                    "target": target,
                                }
                            ],
                        }
                    ],
                }
            ],
        },
    }


def build_single_host_nmap_replan_stage1_plan(
    request: dict[str, Any],
) -> dict[str, Any]:
    """Build a single-host plan with dormant, fact-driven follow-up Actions."""

    base = build_single_host_nmap_stage1_plan(request)
    target = base["planning_request"]["scope"][0]
    base["ptt_tree"] = {
        "route_id": "route_web_service_risk_assessment",
        "route_name": "single_host_nmap_replan_live_assessment",
        "tactics": [
            {
                "tactic_id": "TA0043",
                "name": "Reconnaissance",
                "techniques": [
                    {
                        "technique_id": "T1595",
                        "name": "Active Scanning",
                        "actions": [
                            {
                                "action_id": "act-port-scan",
                                "operator_id": "op_port_scan",
                                "operator_name": "port_scan",
                                "status": "ready",
                                "target": target,
                            }
                        ],
                    },
                    {
                        "technique_id": "T1592.002",
                        "name": "Gather Victim Host Information: Software",
                        "actions": [
                            {
                                "action_id": "act-service-fingerprint",
                                "operator_id": "op_service_fingerprint",
                                "operator_name": "service_fingerprint",
                                "status": "pending",
                                "target": target,
                                "depends_on": ["act-port-scan"],
                            },
                            {
                                "action_id": "act-web-header-analysis",
                                "operator_id": "op_web_header_analysis",
                                "operator_name": "web_header_analysis",
                                "status": "pending",
                                "target": target,
                                "depends_on": ["act-port-scan"],
                            },
                        ],
                    },
                    {
                        "technique_id": "T1596.003",
                        "name": "Search Open Technical Databases: Digital Certificates",
                        "actions": [
                            {
                                "action_id": "act-tls-certificate",
                                "operator_id": "op_tls_certificate",
                                "operator_name": "tls_certificate",
                                "status": "pending",
                                "target": target,
                                "depends_on": ["act-port-scan"],
                            }
                        ],
                    },
                ],
            }
        ],
    }
    return base


def _basic_exposure_recon_tactic(target: str) -> dict[str, Any]:
    return {
        "tactic_id": "TA0043",
        "name": "Reconnaissance",
        "techniques": [
            {
                "technique_id": "T1595",
                "name": "Active Scanning",
                "actions": [
                    {
                        "action_id": "act-port-scan",
                        "operator_id": "op_port_scan",
                        "operator_name": "port_scan",
                        "status": "ready",
                        "target": target,
                    }
                ],
            },
            {
                "technique_id": "T1592.002",
                "name": "Gather Victim Host Information: Software",
                "actions": [
                    {
                        "action_id": "act-service-fingerprint",
                        "operator_id": "op_service_fingerprint",
                        "operator_name": "service_fingerprint",
                        "status": "pending",
                        "target": target,
                        "depends_on": ["act-port-scan"],
                    }
                ],
            },
            {
                "technique_id": "T1595.002",
                "name": "Vulnerability Scanning",
                "actions": [
                    {
                        "action_id": "act-apache-check",
                        "operator_id": (
                            "op_apache_httpd_path_traversal_version_check"
                        ),
                        "operator_name": (
                            "apache_httpd_path_traversal_version_check"
                        ),
                        "status": "pending",
                        "target": target,
                        "depends_on": ["act-service-fingerprint"],
                        "missing_inputs": ["service_name", "version"],
                    }
                ],
            },
        ],
    }


def _mock_exploit_validation_tactic(target: str) -> dict[str, Any]:
    actions: list[dict[str, Any]] = []
    for action_id, operator_id in MOCK_EXPLOIT_ACTION_SPECS:
        action = {
            "action_id": action_id,
            "operator_id": operator_id,
            "operator_name": operator_id.removeprefix("op_"),
            "status": "pending",
            "target": target,
            "depends_on": ["act-apache-check"],
            "exploit_validation_mode": "mock",
        }
        if operator_id == "op_public_app_exposure_exploit_validation":
            action["url"] = f"http://{target}"
        actions.append(action)

    return {
        "tactic_id": "TA0001",
        "name": "Initial Access",
        "techniques": [
            {
                "technique_id": "T1190",
                "name": "Exploit Public-Facing Application",
                "actions": actions,
            }
        ],
    }


def run_local_mvp(
    request: dict[str, Any],
    *,
    max_ticks: int = 10,
    task_id: str = DEFAULT_TASK_ID,
) -> dict[str, Any]:
    stage1_plan = build_local_stage1_ptt_plan(request)
    stage2_state = accept_stage1_ptt_plan(stage1_plan)
    target = _target_from_request(stage1_plan["planning_request"])
    graph_store = InMemoryEnvironmentGraphStore(_seed_graph(target))

    if stage2_state["validation_valid"]:
        stage2_state = run_stage2_runtime_loop(
            stage2_state,
            graph_store=graph_store,
            max_ticks=max_ticks,
            commit_verified_deltas=True,
            task_id=task_id,
        )

    return _summarize_result(
        stage1_plan,
        stage2_state,
        graph_store.get_target_snapshot(target),
    )


def write_mvp_result(result: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local XuanJiPT MVP smoke flow.")
    parser.add_argument(
        "--input",
        default="inputs/examples/input_basic_assessment.json",
        help="Assessment request JSON path.",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT_PATH),
        help="JSON result output path.",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=10,
        help="Maximum Stage 2 runtime loop ticks.",
    )
    args = parser.parse_args(argv)

    request = _read_request(Path(args.input))
    result = run_local_mvp(request, max_ticks=args.max_ticks)
    output_path = write_mvp_result(result, args.output)

    print(f"MVP result: {output_path}")
    print(f"Validation: {'passed' if result['validation_valid'] else 'failed'}")
    print(f"Route: {result.get('selected_route_id')}")
    print(f"Actions: {result.get('final_action_statuses')}")
    print(f"Blackboard deltas: {result.get('blackboard_delta_count')}")
    return 0 if result["validation_valid"] else 1


def _read_request(input_path: Path) -> dict[str, Any]:
    with input_path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise ValueError("MVP input JSON must be an object")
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
    runtime_results = state.get("stage2_runtime_results") or {}
    graph_commit = runtime_results.get("graph_commit")

    return {
        "input_type": "local_mvp",
        "stage1_plan": stage1_plan,
        "validation_valid": bool(state.get("validation_valid")),
        "validation_errors": list(state.get("validation_errors") or []),
        "selected_route_id": state.get("selected_route_id"),
        "agent_events": list(state.get("agent_events") or []),
        "stage2_runtime_results": runtime_results,
        "tick_count": int(runtime_results.get("tick_count", 0)),
        "final_action_statuses": {
            str(action["node_id"]): str(action.get("status"))
            for action in actions
        },
        "action_instantiation_results": dict(
            state.get("action_instantiation_results") or {}
        ),
        "recon_results": dict(state.get("recon_results") or {}),
        "truth_version": int(state.get("truth_version", 0)),
        "blackboard_delta_count": len(state.get("blackboard_deltas") or []),
        "blackboard_deltas": list(state.get("blackboard_deltas") or []),
        "graph_commit": graph_commit,
        "graph_snapshot": graph_snapshot,
    }


def _target_from_request(request: dict[str, Any]) -> str:
    scope = request.get("scope") or []
    if isinstance(scope, str):
        return scope
    if scope:
        return str(scope[0])
    raise MissingScopeError("assessment target is required")


def _legacy_compatibility_fields(request: dict[str, Any]) -> dict[str, Any]:
    legacy_assets = request.get("known_assets") or []
    if not legacy_assets:
        return {}
    quarantined = []
    for item in legacy_assets:
        value = deepcopy(dict(item)) if isinstance(item, dict) else {"value": deepcopy(item)}
        value["verification_status"] = "unverified"
        value["usable_for_planning"] = False
        quarantined.append(value)
    return {"compatibility": {"unverified_known_assets": quarantined}}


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
