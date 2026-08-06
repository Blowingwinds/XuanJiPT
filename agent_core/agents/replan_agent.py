"""ReplanAgent wrapper for constrained DAGPatchProposal application."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable

from agent_core.dag_patch_applier import apply_dag_patch_proposal
from agent_core.dag_patch import action_nodes
from agent_core.execution.operator_instantiation import instantiate_action_from_context
from agent_core.blackboard.target import recent_blackboard_deltas
from knowledge_base.loaders import load_yaml

from .base import append_agent_trace


class ReplanAgent:
    name = "ReplanAgent"
    prompt_path = "prompts/agents/replan_agent_prompt.md"

    def __init__(self, supported_tool_ids: Iterable[str] | None = None) -> None:
        # ``None`` keeps the deterministic/mock runtime permissive.  A real
        # OperatorRuntime passes its exact adapter registry ids here so that
        # unavailable follow-ups are pruned before they can be leased.
        self.supported_tool_ids = (
            None
            if supported_tool_ids is None
            else frozenset(str(tool_id).strip() for tool_id in supported_tool_ids)
        )

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        proposal = state.get("pending_dag_patch_proposal")
        if proposal is None:
            proposal = _build_delta_driven_proposal(
                state,
                supported_tool_ids=self.supported_tool_ids,
            )
        if proposal is None:
            next_state = deepcopy(state)
            next_state["replan_skipped"] = True
            next_state["replan_required"] = False
            return append_agent_trace(next_state, self.name)

        next_state = apply_dag_patch_proposal(state, proposal)
        next_state["replan_skipped"] = False
        next_state.pop("pending_dag_patch_proposal", None)
        return append_agent_trace(next_state, self.name)


def supported_tool_ids_from_runtime(
    operator_runtime: Any | None,
) -> frozenset[str] | None:
    """Return the exact registered adapter ids for a real OperatorRuntime."""

    if operator_runtime is None:
        return None
    runner = getattr(operator_runtime, "atomic_runner", None)
    registry = getattr(runner, "adapter_registry", None)
    tool_ids = getattr(registry, "tool_ids", None)
    if not callable(tool_ids):
        return None
    return frozenset(str(tool_id) for tool_id in tool_ids())


def _build_delta_driven_proposal(
    state: dict[str, Any],
    *,
    supported_tool_ids: frozenset[str] | None = None,
) -> dict[str, Any] | None:
    patches: list[dict[str, Any]] = []
    patches.extend(_pruning_patches(state))
    patches.extend(
        _nmap_replan_patches(
            state,
            supported_tool_ids=supported_tool_ids,
            existing_patch_action_ids={str(patch.get("action_id")) for patch in patches},
        )
    )
    patches.extend(_missing_input_patches(state))
    if not patches:
        return None
    return {
        "type": "dag_patch_proposal",
        "truth_version_used": int(state.get("truth_version", 0)),
        "reason": "recent BlackboardDelta facts require a constrained DAG patch",
        "patches": patches,
    }


def _pruning_patches(state: dict[str, Any]) -> list[dict[str, Any]]:
    patches: list[dict[str, Any]] = []
    seen: set[str] = set()
    for delta in _recent_deltas(state):
        for item in delta.get("suggested_pruning", []):
            action_id = str(item.get("action_id", ""))
            if not action_id or action_id in seen:
                continue
            patches.append(
                {
                    "op": "prune_action",
                    "action_id": action_id,
                    "reason": str(item.get("reason") or "suggested by BlackboardDelta"),
                }
            )
            seen.add(action_id)
    return patches


def _nmap_replan_patches(
    state: dict[str, Any],
    *,
    supported_tool_ids: frozenset[str] | None,
    existing_patch_action_ids: set[str],
) -> list[dict[str, Any]]:
    """Build bounded follow-ups from verified Nmap facts only.

    Raw Nmap XML/stdout is intentionally absent here; the BlackboardDelta is
    the only source of truth used to decide which candidate Actions survive.
    """

    facts = _verified_nmap_facts(state)
    if not facts:
        return []

    actions = {
        str(action.get("node_id")): action
        for action in action_nodes(state.get("ptt_dag") or {})
        if action.get("node_id")
    }
    patches: list[dict[str, Any]] = []
    patch_ids = set(existing_patch_action_ids)

    service_action = actions.get("act-service-fingerprint")
    if service_action and _action_is_patchable(service_action):
        if facts["service_fingerprints"] and service_action["node_id"] not in patch_ids:
            patches.append(
                _prune_patch(
                    service_action["node_id"],
                    "service fingerprints already verified by Nmap",
                )
            )
            patch_ids.add(service_action["node_id"])

    http_endpoints = facts["http_endpoints"]
    web_action = actions.get("act-web-header-analysis")
    if web_action and _action_is_patchable(web_action):
        if not http_endpoints:
            if web_action["node_id"] not in patch_ids:
                patches.append(
                    _prune_patch(
                        web_action["node_id"],
                        "no HTTP service in bounded Nmap facts",
                    )
                )
                patch_ids.add(web_action["node_id"])
        elif supported_tool_ids is not None and "curl" not in supported_tool_ids:
            if web_action["node_id"] not in patch_ids:
                patches.append(
                    _prune_patch(
                        web_action["node_id"],
                        "required tool is not available: curl",
                    )
                )
                patch_ids.add(web_action["node_id"])
        else:
            url = _endpoint_url(http_endpoints[0])
            current_url = str(
                web_action.get("url")
                or (web_action.get("parameters") or {}).get("url")
                or ""
            )
            if current_url != url and web_action["node_id"] not in patch_ids:
                patches.append(
                    {
                        "op": "update_action_inputs",
                        "action_id": web_action["node_id"],
                        "inputs": {"url": url},
                        "reason": "filled HTTP endpoint from verified Nmap facts",
                    }
                )
                patch_ids.add(web_action["node_id"])

    tls_endpoints = facts["tls_endpoints"]
    tls_action = actions.get("act-tls-certificate")
    if tls_action and _action_is_patchable(tls_action):
        if not tls_endpoints:
            if tls_action["node_id"] not in patch_ids:
                patches.append(
                    _prune_patch(
                        tls_action["node_id"],
                        "no TLS service in bounded Nmap facts",
                    )
                )
                patch_ids.add(tls_action["node_id"])
        elif supported_tool_ids is not None and "openssl" not in supported_tool_ids:
            if tls_action["node_id"] not in patch_ids:
                patches.append(
                    _prune_patch(
                        tls_action["node_id"],
                        "required tool is not available: openssl",
                    )
                )
                patch_ids.add(tls_action["node_id"])
        else:
            primary = tls_endpoints[0]
            desired = {"host": primary["host"], "port": primary["port"]}
            current = {
                "host": tls_action.get("host")
                or (tls_action.get("parameters") or {}).get("host"),
                "port": tls_action.get("port")
                or (tls_action.get("parameters") or {}).get("port"),
            }
            if current != desired and tls_action["node_id"] not in patch_ids:
                patches.append(
                    {
                        "op": "update_action_inputs",
                        "action_id": tls_action["node_id"],
                        "inputs": desired,
                        "reason": "filled TLS endpoint from verified Nmap facts",
                    }
                )
                patch_ids.add(tls_action["node_id"])

            for endpoint in tls_endpoints[1:]:
                action_id = f"act-tls-certificate-{endpoint['port']}"
                if action_id in actions or action_id in patch_ids:
                    continue
                patches.append(
                    {
                        "op": "add_operator_action_from_template",
                        "action_id": action_id,
                        "parent_technique_id": tls_action.get("technique_id"),
                        "operator_id": "op_tls_certificate",
                        "target": endpoint["host"],
                        "inputs": {
                            "host": endpoint["host"],
                            "port": endpoint["port"],
                        },
                        "depends_on": ["act-port-scan"],
                        "reason": "bounded TLS endpoint discovered by verified Nmap facts",
                    }
                )
                patch_ids.add(action_id)
    return patches


def _verified_nmap_facts(state: dict[str, Any]) -> dict[str, Any]:
    open_ports: set[int] = set()
    services: list[dict[str, Any]] = []
    found_verified_nmap = False
    for delta in _recent_deltas(state):
        if (
            str(delta.get("source_operator_id") or "") != "op_port_scan"
            or not delta.get("verified")
            or str(delta.get("status") or "") != "success"
        ):
            continue
        found_verified_nmap = True
        for fact in list(delta.get("facts_added", [])) + list(delta.get("facts_updated", [])):
            name = str(fact.get("name") or "")
            value = fact.get("value")
            if name == "open_ports" and isinstance(value, list):
                open_ports.update(_as_ports(value))
            elif name == "service_fingerprints" and isinstance(value, list):
                services.extend(deepcopy(item) for item in value if isinstance(item, dict))

    if not found_verified_nmap:
        return {}
    normalized_services: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    for item in services:
        host = str(item.get("host") or _target_from_state(state) or "")
        try:
            port = int(item.get("port"))
        except (TypeError, ValueError):
            continue
        service = str(item.get("service") or item.get("service_name") or "").casefold()
        key = (host, port, service)
        if host and key not in seen:
            normalized_services.append({"host": host, "port": port, "service": service})
            seen.add(key)
            open_ports.add(port)

    http_endpoints = [
        item
        for item in normalized_services
        if "http" in item["service"]
    ]
    tls_endpoints = [
        item
        for item in normalized_services
        if any(token in item["service"] for token in ("https", "ssl", "tls"))
    ]
    return {
        "open_ports": sorted(open_ports),
        "service_fingerprints": normalized_services,
        "http_endpoints": sorted(http_endpoints, key=lambda item: (item["port"], item["host"])),
        "tls_endpoints": sorted(tls_endpoints, key=lambda item: (item["port"], item["host"])),
    }


def _as_ports(values: list[Any]) -> set[int]:
    ports: set[int] = set()
    for value in values:
        try:
            ports.add(int(value))
        except (TypeError, ValueError):
            continue
    return ports


def _target_from_state(state: dict[str, Any]) -> str:
    identity = state.get("execution_identity") or {}
    scope = identity.get("authorized_scope") or []
    if scope:
        return str(scope[0])
    request = state.get("request") or state.get("planning_request") or {}
    scope = request.get("scope") or []
    return str(scope[0]) if scope else ""


def _endpoint_url(endpoint: dict[str, Any]) -> str:
    port = int(endpoint["port"])
    tls = any(token in str(endpoint.get("service") or "") for token in ("https", "ssl", "tls"))
    scheme = "https" if tls else "http"
    default_port = 443 if tls else 80
    suffix = "" if port == default_port else f":{port}"
    return f"{scheme}://{endpoint['host']}{suffix}"


def _action_is_patchable(action: dict[str, Any]) -> bool:
    return action.get("status") not in {
        "running",
        "leased",
        "success",
        "failed",
        "skipped",
        "pruned",
    }


def _prune_patch(action_id: str, reason: str) -> dict[str, Any]:
    return {"op": "prune_action", "action_id": action_id, "reason": reason}


def _missing_input_patches(state: dict[str, Any]) -> list[dict[str, Any]]:
    dag = state.get("ptt_dag") or {}
    operators_by_id = {
        operator["operator_id"]: operator
        for operator in load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    }
    blackboard = state.get("target_blackboard") or {}
    graph_snapshot = state.get("graph_snapshot") or {}
    patches: list[dict[str, Any]] = []
    for action in action_nodes(dag):
        if action.get("status") in {
            "running",
            "leased",
            "success",
            "failed",
            "skipped",
            "pruned",
        }:
            continue
        if not action.get("missing_inputs"):
            continue
        operator = operators_by_id.get(action.get("operator_id"))
        if operator is None:
            continue
        result = instantiate_action_from_context(
            action,
            operator,
            blackboard,
            graph_snapshot,
        )
        if result.get("status") != "ready":
            continue
        patches.append(
            {
                "op": "update_action_inputs",
                "action_id": action["node_id"],
                "inputs": dict(result["parameters"]),
                "reason": "filled missing inputs from TargetBlackboard",
            }
        )
    return patches


def _recent_deltas(state: dict[str, Any]) -> list[dict[str, Any]]:
    if state.get("recent_blackboard_deltas"):
        return list(state["recent_blackboard_deltas"])
    blackboard = state.get("target_blackboard") or {}
    return recent_blackboard_deltas(blackboard)
