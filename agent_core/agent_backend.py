"""Config-driven Agent backend for the first-layer chat interface."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from knowledge_base.loaders import load_yaml
from tool_library.network_policy import EgressRequest, NetworkPolicy


HttpPost = Callable[[str, dict[str, str], dict[str, object]], dict[str, Any]]
EMPTY_REPLY_RETRY_PROMPT = (
    "The previous assistant response was empty. "
    "Return the required JSON response now. If this is a penetration-testing request, "
    "return a ptt_plan with ptt_tree. Do not return an empty assistant message."
)


class EmptyAgentReplyError(ValueError):
    """Raised when the backend returns an assistant message with no usable content."""


@dataclass(frozen=True, slots=True)
class AgentBackendConfig:
    provider: str
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    temperature: float = 0
    max_output_tokens: int = 1200
    api_key_ref: str | None = None


class AgentEgressDenied(ValueError):
    """Raised before an Agent transport when the shared egress policy denies it."""


class OpenAICompatibleAgentBackend:
    """Stateful sender for OpenAI-compatible chat completion APIs."""

    def __init__(
        self,
        config: AgentBackendConfig,
        *,
        http_post: HttpPost | None = None,
        secret_broker: Any | None = None,
        network_policy: NetworkPolicy | None = None,
    ) -> None:
        self.config = config
        self.http_post = http_post or _urllib_http_post
        self.secret_broker = secret_broker
        self.network_policy = network_policy
        self.messages: list[dict[str, str]] = []
        self._job_context: dict[str, Any] | None = None
        self._active_secret_value: str | None = None

    def send(self, message: dict[str, str]) -> str:
        role = message.get("role")
        content = message.get("content")
        if role not in {"system", "user", "assistant"}:
            raise ValueError(f"unsupported chat role: {role}")
        if not isinstance(content, str):
            raise ValueError("chat message content must be a string")

        normalized = {"role": role, "content": content}
        self.messages.append(normalized)
        if role == "system":
            return "system prompt accepted"

        reply = self._request_reply(self._job_context)
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    def send_with_context(
        self,
        message: dict[str, str],
        *,
        flow_id: str,
        task_id: str,
        action_id: str,
        authorized_scope: tuple[str, ...] = (),
        expected_peer: str | None = None,
    ) -> str:
        """Send one message with the identity required by secret and egress policy."""
        previous = self._job_context
        previous_secret = self._active_secret_value
        self._job_context = {
            "flow_id": str(flow_id),
            "task_id": str(task_id),
            "action_id": str(action_id),
            "authorized_scope": tuple(str(value) for value in authorized_scope),
            "expected_peer": expected_peer,
        }
        self._active_secret_value = None
        try:
            return self.send(message)
        finally:
            self._job_context = previous
            self._active_secret_value = previous_secret

    def _request_reply(self, context: Mapping[str, Any] | None = None) -> str:
        try:
            return _extract_chat_reply(self._post_chat_completion(context))
        except EmptyAgentReplyError:
            retry_message = {"role": "user", "content": EMPTY_REPLY_RETRY_PROMPT}
            self.messages.append(retry_message)
            try:
                return _extract_chat_reply(self._post_chat_completion(context))
            except EmptyAgentReplyError as exc:
                raise ValueError("agent backend returned an empty assistant message after retry") from exc

    def _post_chat_completion(self, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, object] = {
            "model": self.config.model,
            "messages": list(self.messages),
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_output_tokens,
        }
        endpoint = _chat_completions_url(self.config.base_url)
        if self.network_policy is not None:
            scope = tuple(str(value) for value in ((context or {}).get("authorized_scope") or ()))
            if not scope:
                scope = tuple(
                    str(value)
                    for value in (self.network_policy.policy.get("allowed_urls") or ())
                )
            decision = self.network_policy.decide(
                EgressRequest(
                    flow_id=str((context or {}).get("flow_id") or ""),
                    task_id=str((context or {}).get("task_id") or ""),
                    action_id=str((context or {}).get("action_id") or ""),
                    backend_id="agent",
                    url=endpoint,
                    authorized_scope=scope,
                    expected_peer=(context or {}).get("expected_peer"),
                )
            )
            if not decision.allowed:
                raise AgentEgressDenied(f"agent egress denied: {decision.reason_code}")
        api_key = self._resolve_api_key(context)
        return self.http_post(
            endpoint,
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            payload,
        )

    def _resolve_api_key(self, context: Mapping[str, Any] | None) -> str:
        if self.config.api_key_ref:
            if self._active_secret_value is not None:
                return self._active_secret_value
            if self.secret_broker is None:
                raise ValueError("agent secret broker is not configured")
            values = context or {}
            try:
                lease = self.secret_broker.resolve_for_job(
                    self.config.api_key_ref,
                    flow_id=str(values.get("flow_id") or ""),
                    task_id=str(values.get("task_id") or ""),
                    action_id=str(values.get("action_id") or ""),
                    backend_id="agent",
                    field="authorization",
                )
            except (TypeError, ValueError) as exc:
                raise ValueError("agent secret reference is unavailable") from exc
            self._active_secret_value = lease.value
            return self._active_secret_value
        if not self.config.api_key:
            raise ValueError("agent api key is not configured")
        return self.config.api_key


def create_agent_send_from_settings(
    *,
    settings: dict[str, Any] | None = None,
    settings_path: str | Path = "knowledge_base/policies/settings.yaml",
    env_path: str | Path = ".env",
    http_post: HttpPost | None = None,
    secret_broker: Any | None = None,
    network_policy: NetworkPolicy | None = None,
    job_context: Mapping[str, Any] | None = None,
) -> Callable[[dict[str, str]], str]:
    config = load_agent_config(settings=settings, settings_path=settings_path, env_path=env_path)
    if config.provider != "openai_compatible":
        raise ValueError(f"unsupported agent provider: {config.provider}")
    backend = OpenAICompatibleAgentBackend(
        config,
        http_post=http_post,
        secret_broker=secret_broker,
        network_policy=network_policy,
    )
    if job_context is not None:
        bound = dict(job_context)

        def send_with_context(message: dict[str, str]) -> str:
            return backend.send_with_context(
                message,
                flow_id=str(bound.get("flow_id") or ""),
                task_id=str(bound.get("task_id") or ""),
                action_id=str(bound.get("action_id") or ""),
                authorized_scope=tuple(bound.get("authorized_scope") or ()),
                expected_peer=bound.get("expected_peer"),
            )

        return send_with_context
    return backend.send


def load_agent_config(
    *,
    settings: dict[str, Any] | None = None,
    settings_path: str | Path = "knowledge_base/policies/settings.yaml",
    env_path: str | Path = ".env",
) -> AgentBackendConfig:
    loaded_settings = settings if settings is not None else load_yaml(settings_path)
    agent_settings = loaded_settings.get("agent") or {}
    env_values = _load_env_file(env_path)

    provider = str(agent_settings.get("provider") or "openai_compatible")
    api_key_env = str(agent_settings.get("api_key_env") or "LLM_API_KEY")
    base_url_env = str(agent_settings.get("base_url_env") or "LLM_BASE_URL")
    model_env = str(agent_settings.get("model_env") or "LLM_MODEL")

    api_key_ref = str(agent_settings.get("api_key_ref") or agent_settings.get("secret_ref") or "").strip() or None
    api_key = "" if api_key_ref else (_env_value(api_key_env, env_values) or "")
    if not api_key and api_key_ref is None:
        raise ValueError(f"agent api key is not configured: {api_key_env}")

    base_url = _env_value(base_url_env, env_values) or str(
        agent_settings.get("default_base_url") or "https://api.openai.com/v1"
    )
    model = _env_value(model_env, env_values) or str(
        agent_settings.get("default_model") or "gpt-4.1-mini"
    )

    return AgentBackendConfig(
        provider=provider,
        api_key=api_key,
        base_url=base_url.rstrip("/"),
        model=model,
        temperature=float(agent_settings.get("temperature", 0)),
        max_output_tokens=int(agent_settings.get("max_output_tokens", 1200)),
        api_key_ref=api_key_ref,
    )


def _load_env_file(env_path: str | Path) -> dict[str, str]:
    path = Path(env_path)
    if not path.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def load_agent_secret_value(env_name: str, *, env_path: str | Path = ".env") -> str:
    """Load one secret source for immediate SecretBroker issuance."""
    name = str(env_name).strip()
    if not name:
        raise ValueError("agent secret environment name is required")
    value = _env_value(name, _load_env_file(env_path))
    if not value:
        raise ValueError(f"agent secret is not configured: {name}")
    return value


def _env_value(key: str, env_values: dict[str, str]) -> str | None:
    return env_values.get(key) or os.environ.get(key)


def _chat_completions_url(base_url: str) -> str:
    normalized = base_url.rstrip("/")
    if normalized.endswith("/chat/completions"):
        return normalized
    return f"{normalized}/chat/completions"


def _extract_chat_reply(response: dict[str, Any]) -> str:
    try:
        choice = response["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("agent response does not contain choices[0].message") from exc
    if not isinstance(message, dict):
        raise ValueError("agent response choices[0].message must be an object")

    content = _message_text(message.get("content"))
    if content:
        return content

    reasoning_content = _message_text(message.get("reasoning_content"))
    if reasoning_content:
        return reasoning_content

    if _is_empty_assistant_message(message):
        raise EmptyAgentReplyError("agent response assistant message is empty")

    return json.dumps(message, ensure_ascii=False)


def _is_empty_assistant_message(message: dict[str, Any]) -> bool:
    return set(message) <= {"role"} and message.get("role") == "assistant"


def _message_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [_message_part_text(part) for part in value]
        return "\n".join(part for part in parts if part)
    return ""


def _message_part_text(part: Any) -> str:
    if isinstance(part, str):
        return part
    if not isinstance(part, dict):
        return ""
    text = part.get("text")
    if isinstance(text, str):
        return text
    nested_text = part.get("content")
    if isinstance(nested_text, str):
        return nested_text
    return ""


def _urllib_http_post(url: str, headers: dict[str, str], payload: dict[str, object]) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"agent backend HTTP {exc.code}: {detail}") from exc
    return json.loads(body)
