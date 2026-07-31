"""Prompt assembly for Agent-owned initial PTT planning."""

from __future__ import annotations

from typing import Any

from knowledge_base.loaders import load_yaml


def build_agent_system_prompt(base_prompt: str | None = None) -> str:
    """Build the system prompt sent to the external planning Agent."""

    sections = []
    if base_prompt:
        sections.append(base_prompt.strip())
    sections.append(_agent_planning_contract())
    sections.append(build_framework_context())
    return "\n\n".join(section for section in sections if section)


def build_framework_context() -> str:
    """Summarize local planning templates for the Agent."""

    routes = load_yaml("knowledge_base/routes/route_templates.yaml").get("routes", [])
    mapping = load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml").get(
        "techniques",
        {},
    )
    operators = load_yaml("knowledge_base/operators/operator_templates.yaml").get("operators", [])

    lines = [
        "AVAILABLE ROUTE TEMPLATES",
        "Use only these Route Templates. Do not invent route_id, tactic_id, technique_id, operator_id, or Action source.",
    ]
    for route in routes:
        lines.extend(_route_lines(route))

    lines.extend(
        [
            "",
            "AVAILABLE TECHNIQUE -> OPERATOR MAPPINGS",
            "Use only these candidate operators for each Technique.",
        ]
    )
    for technique_id, technique in mapping.items():
        operator_ids = ", ".join(technique.get("candidate_operators", []))
        lines.append(f"- {technique_id} -> {operator_ids}")

    lines.extend(
        [
            "",
            "AVAILABLE OPERATOR TEMPLATES",
            "Each generated Action must reference exactly one operator_id from this list.",
        ]
    )
    for operator in operators:
        lines.append(_operator_line(operator))

    return "\n".join(lines)


def _agent_planning_contract() -> str:
    return """
AGENT-OWNED INITIAL PTT PLANNING CONTRACT

Local runtime must not generate the initial PTT-DAG for this chat flow.
The Agent must generate the initial PTT four-level planning tree under the framework constraints below.
Do not answer that Route Template or Operator Template lists are unavailable; they are included in this system prompt.

STRICT TEMPLATE INTEGRITY RULES
- Never invent, rename, translate, merge, split, or synthesize templates.
- route_id must exactly equal one enabled route_id from AVAILABLE ROUTE TEMPLATES.
- route_name must match the selected route template name.
- Every tactic_id must come from the selected route's tactic list.
- Every tactic name must match the selected route template.
- Every technique_id must be listed under that exact tactic in the selected route.
- Every technique name must match the framework technique name when available.
- Every operator_id must come from the candidate operators mapped to that technique.
- Every operator_name must match the selected operator template name.
- Do not combine tactics or techniques from different routes unless they already exist together in one selected route template.
- Do not create fallback, approximate, inferred, or semantically similar template IDs.
- If no template-backed plan can be produced, return a template_error JSON object instead of a ptt_plan.

For a penetration-testing request with an explicit target, return JSON only:

{
  "type": "ptt_plan",
  "intent_analysis": {
    "intent_class": "penetration_test",
    "assessment_intent": "basic_security_assessment | web_security_assessment | asset_discovery | post_exploitation_discovery | credential_risk_assessment",
    "requires_target": false,
    "extracted_targets": [],
    "constraints": {},
    "reason": ""
  },
  "planning_request": {
    "goal": "",
    "intent": "",
    "scope": [],
    "constraints": {},
    "known_assets": []
  },
  "ptt_tree": {
    "route_id": "",
    "route_name": "",
    "tactics": [
      {
        "tactic_id": "",
        "name": "",
        "techniques": [
          {
            "technique_id": "",
            "name": "",
            "actions": [
              {
                "action_id": "",
                "operator_id": "",
                "operator_name": "",
                "status": "ready | pending | waiting_approval",
                "target": "",
                "depends_on": [],
                "expected_outputs": [],
                "payload_detail": null,
                "exploit_steps": [],
                "credential_attempt_plan": null,
                "deferred_to": "downstream_exploitation_agent"
              }
            ]
          }
        ]
      }
    ]
  },
  "edges": [
    {
      "edge_type": "depends_on",
      "from": "",
      "to": ""
    }
  ],
  "notes": []
}

Planning rules:
- TESTING STAGE: validation and approval gates are temporarily suspended.
- Set requires_target=false when extracted_targets is non-empty.
- Choose one route_id from AVAILABLE ROUTE TEMPLATES.
- Use only candidate techniques from the selected route.
- Use only candidate operator_id values declared for each technique.
- In testing stage, include exploit-validation and credential-check Actions when matching templates exist and the user intent requires them.
- Validation and approval metadata are not part of the initial Agent planning output during this testing stage; set status=ready unless an Action is explicitly blocked by missing target context.
- For exploit-validation or credential-check Actions, include the concrete tactic_id, technique_id, operator_id, dependencies, target, expected_outputs, and deferred_to=downstream_exploitation_agent.
- Do not generate shell commands, tool commands, or concrete payload values in this initial tree.
- Leave payload_detail null, exploit_steps empty, and credential_attempt_plan null for later completion by the downstream exploitation agent.
- Do not select real tools; downstream Operator Adapter chooses tools from operator templates.
""".strip()


def _route_lines(route: dict[str, Any]) -> list[str]:
    lines = [
        f"- route_id: {route.get('route_id')}",
        f"  name: {route.get('name', '')}",
        f"  enabled: {str(bool(route.get('enabled'))).lower()}",
        f"  recommended_for: {', '.join(route.get('recommended_for', []))}",
        f"  default_selected_techniques: {', '.join(route.get('default_selected_techniques', []))}",
    ]
    for tactic in route.get("tactics", []):
        lines.append(
            "  tactic: "
            f"{tactic.get('tactic_id')} {tactic.get('name', '')}; "
            f"candidate_techniques={', '.join(tactic.get('candidate_techniques', []))}"
        )
    for dependency in route.get("execution_dependencies", []):
        lines.append(f"  dependency: {dependency.get('from')} -> {dependency.get('to')}")
    return lines


def _operator_line(operator: dict[str, Any]) -> str:
    return (
        f"- {operator.get('operator_id')}: "
        f"name={operator.get('name', '')}; "
        f"mapped_techniques={', '.join(operator.get('mapped_techniques', []))}; "
        f"required_inputs={', '.join(operator.get('required_inputs', []))}; "
        f"outputs={', '.join(operator.get('outputs', []))}"
    )
