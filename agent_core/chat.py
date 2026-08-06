"""Interactive chat helpers for turning agent intent output into PTT-DAG plans."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from agent_core.agent_backend import create_agent_send_from_settings
from agent_core.intent_analysis import (
    build_intent_analysis_prompt,
    parse_intent_analysis_result,
)
from agent_core.flow.models import public_serialize
from agent_core.planning_prompt import build_agent_system_prompt
from dag_builder.planner import plan_from_route
from dag_builder.route_selector import select_route
from knowledge_base.loaders import load_yaml
from reviewers.dag_validator import validate_ptt_dag


FIRST_LAYER_SYSTEM_PROMPT_PATH = "prompts/agents/intent_agent_prompt.md"
AgentSend = Callable[[dict[str, str]], str]


@dataclass(slots=True)
class InferredIntent:
    intent_class: str
    assessment_intent: str | None
    reason: str
    requires_target: bool = False
    extracted_targets: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ChatResponse:
    text: str
    intent: InferredIntent
    request: dict[str, Any] | None = None
    dag: dict[str, Any] | None = None
    selected_route_id: str | None = None
    validation_valid: bool = False
    validation_errors: list[str] | None = None


class FirstLayerChatSession:
    """Thin chat-room wrapper that forwards messages to an external agent."""

    def __init__(
        self,
        *,
        agent_send: AgentSend,
        system_prompt: str | None = None,
    ) -> None:
        self.agent_send = agent_send
        self.system_prompt = (
            system_prompt
            if system_prompt is not None
            else build_agent_system_prompt(load_first_layer_system_prompt())
        )
        self.agent_send({"role": "system", "content": self.system_prompt})

    def send_user_message(self, message: str) -> str:
        return self.agent_send({"role": "user", "content": message})


def load_first_layer_system_prompt() -> str:
    return Path(FIRST_LAYER_SYSTEM_PROMPT_PATH).read_text(encoding="utf-8")


def _unconfigured_agent_send(message: dict[str, str]) -> str:
    if message["role"] == "system":
        return "system prompt accepted"
    return (
        "当前 CLI 尚未配置真实 Agent 后端。已完成聊天室转发层：初始化时发送第一层系统提示词，"
        "每轮用户输入会发送给 agent_send 并打印其返回。"
    )


def create_default_agent_send() -> AgentSend:
    return create_agent_send_from_settings()


def infer_user_intent(
    message: str,
    *,
    intent_analysis: dict[str, Any],
) -> InferredIntent:
    """Convert the agent's structured intent-analysis output into local state."""

    analysis = parse_intent_analysis_result(intent_analysis)
    return InferredIntent(
        intent_class=analysis.intent_class,
        assessment_intent=analysis.assessment_intent,
        reason=analysis.reason,
        requires_target=analysis.requires_target,
        extracted_targets=list(analysis.extracted_targets),
    )


def build_request_from_message(
    message: str,
    *,
    intent: InferredIntent,
) -> dict[str, Any]:
    targets = list(intent.extracted_targets)
    if not targets:
        raise ValueError("assessment target is required")

    return {
        "goal": message,
        "intent": intent.assessment_intent or "basic_security_assessment",
        "scope": targets,
        "constraints": {},
    }


def handle_chat_message(
    message: str,
    *,
    intent_analysis: dict[str, Any] | None = None,
) -> ChatResponse:
    if intent_analysis is None:
        prompt = build_intent_analysis_prompt(message)
        return ChatResponse(
            text=(
                "当前未提供意图分析 Agent 的结构化结果，第一层不会进入 PTT 规划。\n"
                f"请先将用户输入交给提示词 `{prompt['system_prompt_path']}`，"
                "并把返回 JSON 传入 intent_analysis。"
            ),
            intent=InferredIntent(
                intent_class="pending_intent_analysis",
                assessment_intent=None,
                reason="intent_analysis_result_required",
            ),
            validation_errors=["intent analysis result is required"],
        )

    intent = infer_user_intent(message, intent_analysis=intent_analysis)
    if intent.intent_class != "penetration_test":
        return ChatResponse(
            text="该输入未被意图分析 Agent 判定为渗透测试任务，因此不生成 PTT 规划。",
            intent=intent,
            validation_errors=["not a penetration testing request"],
        )
    if intent.requires_target:
        return ChatResponse(
            text="意图分析 Agent 判定该渗透测试任务缺少授权目标，因此不生成 PTT 规划。",
            intent=intent,
            validation_errors=["assessment target is required"],
        )

    request = build_request_from_message(message, intent=intent)
    routes = load_yaml("knowledge_base/routes/route_templates.yaml")["routes"]
    mapping = load_yaml("knowledge_base/techniques/technique_operator_mapping.yaml")
    operators = load_yaml("knowledge_base/operators/operator_templates.yaml")["operators"]
    tools = load_yaml("knowledge_base/tool_capabilities/tool_registry.yaml")["tools"]
    safety_policy = _safety_policy_for_request(
        load_yaml("knowledge_base/policies/safety_policy.yaml"),
        request,
    )
    approval_policy = load_yaml("knowledge_base/policies/approval_policy.yaml")
    validation_policy = load_yaml("knowledge_base/policies/validation_policy.yaml")

    route_selection = select_route(request, routes)
    if route_selection.route is None:
        return ChatResponse(
            text="未能根据 Agent 意图结果选择可用路线，因此不生成 PTT 规划。",
            intent=intent,
            request=request,
            validation_errors=["no route selected"],
        )

    dag = plan_from_route(
        request,
        route_selection.route,
        mapping,
        operators,
        safety_policy=safety_policy,
        approval_policy=approval_policy,
    )
    validation = validate_ptt_dag(
        dag,
        routes,
        mapping,
        operators,
        tools,
        validation_policy=validation_policy,
        safety_policy=safety_policy,
        approval_policy=approval_policy,
    )
    selected_route_id = route_selection.route["route_id"]
    if not validation.valid:
        text = (
            f"Intent: {intent.assessment_intent}\n"
            f"Selected route: {selected_route_id}\n"
            f"Validation failed: {'; '.join(validation.errors)}"
        )
    else:
        text = (
            f"Intent: {intent.assessment_intent}\n"
            f"Selected route: {selected_route_id}\n\n"
            f"{render_ptt_tree(dag)}"
        )
    return ChatResponse(
        text=text,
        intent=intent,
        request=request,
        dag=dag,
        selected_route_id=selected_route_id,
        validation_valid=validation.valid,
        validation_errors=validation.errors,
    )


def render_ptt_tree(dag: dict[str, Any] | None) -> str:
    if not dag:
        return "PTT four-level planning tree: unavailable"

    nodes_by_id = {node["node_id"]: node for node in dag.get("nodes", [])}
    roots = [node for node in dag.get("nodes", []) if node.get("level") == "Goal"]
    lines = ["PTT four-level planning tree:"]
    for root in roots:
        _append_tree_lines(root, nodes_by_id, lines, depth=0)
    return "\n".join(lines)


def run_interactive_chat(
    *,
    input_func: Callable[[str], str] = input,
    output_func: Callable[[str], None] = print,
    agent_send: AgentSend | None = None,
    system_prompt: str | None = None,
    flow_service: Any | None = None,
) -> None:
    if flow_service is not None:
        _run_interactive_flow_chat(
            flow_service,
            input_func=input_func,
            output_func=output_func,
        )
        return
    output_func("XuanJiPT first-layer chat")
    output_func("Type a message, or type exit to quit.")
    session = FirstLayerChatSession(
        agent_send=agent_send or create_default_agent_send(),
        system_prompt=system_prompt,
    )
    while True:
        try:
            message = input_func("you> ").strip()
        except (EOFError, StopIteration):
            output_func("Goodbye.")
            return
        if message.lower() in {"exit", "quit", "q"}:
            output_func("Goodbye.")
            return
        if not message:
            continue
        output_func(format_agent_reply_for_display(session.send_user_message(message)))


def _run_interactive_flow_chat(
    flow_service: Any,
    *,
    input_func: Callable[[str], str],
    output_func: Callable[[str], None],
) -> None:
    flow_id: str | None = None
    turn = 0
    while True:
        try:
            message = input_func("you> ").strip()
        except (EOFError, StopIteration):
            return
        if message.lower() in {"exit", "quit", "q"}:
            return
        if not message:
            continue
        turn += 1
        idempotency_key = f"chat-{turn}"
        if flow_id is None:
            submission = flow_service.create_flow(
                message,
                idempotency_key=idempotency_key,
            )
            flow_id = submission.flow_id
        else:
            submission = flow_service.submit_input(
                flow_id,
                message,
                idempotency_key=idempotency_key,
            )
        output_func(
            json.dumps(
                public_serialize(submission),
                ensure_ascii=False,
                sort_keys=True,
            )
        )


def format_agent_reply_for_display(reply: str) -> str:
    """Render Agent JSON plans as concise user-facing steps."""

    try:
        payload = json.loads(reply)
    except json.JSONDecodeError:
        return reply
    if not isinstance(payload, dict) or payload.get("type") != "ptt_plan":
        return reply

    ptt_tree = payload.get("ptt_tree")
    if not isinstance(ptt_tree, dict):
        return reply

    route_id = ptt_tree.get("route_id", "unknown_route")
    route_name = ptt_tree.get("route_name", "")
    lines = [
        "渗透步骤概览",
        f"Route: {route_id}（{route_name or route_id}）",
        "",
        "战术路线:",
    ]

    tactics = ptt_tree.get("tactics", [])
    if not isinstance(tactics, list):
        return "\n".join(lines)

    for index, tactic in enumerate(tactics, start=1):
        if not isinstance(tactic, dict):
            continue
        tactic_name = str(tactic.get("name") or tactic.get("tactic_id") or "Unknown Tactic")
        tactic_label = _english_with_chinese_note(tactic_name, TACTIC_CN_NOTES)
        lines.append(f"{index}. {tactic_label}")

        techniques = tactic.get("techniques", [])
        if not isinstance(techniques, list):
            continue
        for technique in techniques:
            if not isinstance(technique, dict):
                continue
            technique_id = str(technique.get("technique_id") or "")
            technique_name = str(technique.get("name") or technique_id or "Unknown Technique")
            technique_label = _english_with_chinese_note(technique_name, TECHNIQUE_CN_NOTES)
            prefix = f"{technique_id} " if technique_id else ""
            lines.append(f"   - {prefix}{technique_label}")
        lines.append("")

    return "\n".join(lines).rstrip()


TACTIC_CN_NOTES = {
    "Reconnaissance": "侦察",
    "Resource Development": "资源开发",
    "Initial Access": "初始访问",
    "Execution": "执行",
    "Persistence": "持久化",
    "Privilege Escalation": "权限提升",
    "Defense Evasion": "防御规避",
    "Credential Access": "凭据访问",
    "Discovery": "发现",
    "Lateral Movement": "横向移动",
    "Collection": "收集",
    "Command and Control": "命令与控制",
    "Exfiltration": "数据外传",
    "Impact": "影响",
}


TECHNIQUE_CN_NOTES = {
    "Active Scanning": "主动扫描",
    "Vulnerability Scanning": "漏洞扫描",
    "Gather Victim Host Information: Software": "收集受害主机信息：软件",
    "Search Open Technical Databases: Digital Certificates": "搜索开放技术数据库：数字证书",
    "Exploit Public-Facing Application": "利用面向公网的应用",
    "Network Service Discovery": "网络服务发现",
    "Remote System Discovery": "远程系统发现",
    "Valid Accounts": "有效账户",
    "Remote Services": "远程服务",
    "Exfiltration Over C2 Channel": "通过 C2 通道外传",
    "Brute Force: Password Guessing": "暴力破解：密码猜测",
}


def _english_with_chinese_note(name: str, notes: dict[str, str]) -> str:
    note = notes.get(name)
    return f"{name}（{note}）" if note else name


def _append_tree_lines(
    node: dict[str, Any],
    nodes_by_id: dict[str, dict[str, Any]],
    lines: list[str],
    *,
    depth: int,
) -> None:
    label = _node_label(node)
    lines.append(f"{'  ' * depth}{label}")
    for child_id in node.get("children", []):
        child = nodes_by_id.get(child_id)
        if child is not None:
            _append_tree_lines(child, nodes_by_id, lines, depth=depth + 1)


def _node_label(node: dict[str, Any]) -> str:
    level = node.get("level", "Node")
    name = node.get("display_name") or node.get("name") or node.get("node_id")
    suffix_parts = []
    if node.get("level") == "Action":
        suffix_parts.append(f"operator={node.get('operator_id', 'unknown')}")
        suffix_parts.append(f"status={node.get('status', 'unknown')}")
    elif node.get("level") == "Technique":
        suffix_parts.append(f"id={node.get('technique_id', node.get('name'))}")
    elif node.get("level") == "Tactic":
        suffix_parts.append(f"id={node.get('tactic_id', node.get('name'))}")
    suffix = f" ({', '.join(suffix_parts)})" if suffix_parts else ""
    return f"{level}: {name}{suffix}"


def _safety_policy_for_request(
    base_policy: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    policy = copy.deepcopy(base_policy)
    scope = policy.setdefault("scope", {})
    allowed_targets = list(scope.get("allowed_targets", []))
    for target in request.get("scope", []):
        for value in {target, _host_from_target(str(target))}:
            if value and value not in allowed_targets:
                allowed_targets.append(value)
    scope["allowed_targets"] = allowed_targets
    return policy


def _host_from_target(target: str) -> str:
    if "://" in target:
        parsed = urlparse(target)
        return parsed.hostname or target
    return target.split(":", 1)[0]
