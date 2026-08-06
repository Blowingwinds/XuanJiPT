from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from agent_core.governance.secret_broker import SecretBroker, SecretRef
from agent_core.agent_backend import AgentBackendConfig, OpenAICompatibleAgentBackend, AgentEgressDenied
from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.backends.browser_service import BrowserServiceBackend
from tool_library.backends.search_service import SearchServiceBackend
from tool_library.network_policy import EgressRequest, NetworkPolicy
import httpx


NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def _grant_identity() -> dict[str, str]:
    return {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "backend_id": "search_service",
        "field": "authorization",
    }


def test_secret_grant_is_opaque_bound_and_one_shot() -> None:
    clock = Clock()
    broker = SecretBroker(clock=clock)
    grant = broker.issue(value="marker-secret", ttl_seconds=30, **_grant_identity())

    lease = broker.resolve_for_job(grant.ref, **_grant_identity())

    assert isinstance(grant.ref, SecretRef)
    assert grant.ref.ref_id.startswith("secret://")
    assert lease.value == "marker-secret"
    assert "marker-secret" not in repr(grant)
    assert "marker-secret" not in repr(lease)
    with pytest.raises(ValueError, match="already consumed"):
        broker.resolve_for_job(grant.ref, **_grant_identity())


@pytest.mark.parametrize("field", ["flow_id", "task_id", "action_id", "backend_id", "field"])
def test_secret_grant_rejects_wrong_binding(field: str) -> None:
    broker = SecretBroker(clock=Clock())
    grant = broker.issue(value="marker-secret", ttl_seconds=30, **_grant_identity())
    identity = _grant_identity()
    identity[field] = "wrong-value"

    with pytest.raises(ValueError, match="binding mismatch"):
        broker.resolve_for_job(grant.ref, **identity)


def test_secret_grant_expiry_is_fail_closed() -> None:
    clock = Clock()
    broker = SecretBroker(clock=clock)
    grant = broker.issue(value="marker-secret", ttl_seconds=1, **_grant_identity())
    clock.advance(2)

    with pytest.raises(ValueError, match="expired"):
        broker.resolve_for_job(grant.ref, **_grant_identity())


def _network_policy() -> NetworkPolicy:
    return NetworkPolicy(
        {
            "allowed_schemes": ["http", "https"],
            "require_stable_dns": True,
            "require_peer_match": True,
            "deny_private": True,
            "allow_private_addresses": ["192.168.240.128"],
            "allowed_urls": ["https://agent.test/v1"],
        }
    )


def _egress(url: str, *, peer: str | None = None) -> EgressRequest:
    return EgressRequest(
        flow_id="flow-001",
        task_id="task-001",
        action_id="action-001",
        backend_id="browser_service",
        url=url,
        authorized_scope=("192.168.240.128",),
        expected_peer=peer,
    )


def test_egress_allows_exact_owned_private_ip() -> None:
    decision = _network_policy().decide(
        _egress("https://192.168.240.128:443/", peer="192.168.240.128")
    )

    assert decision.allowed is True
    assert decision.peer_address == "192.168.240.128"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://224.0.0.1/",
    ],
)
def test_egress_denies_dangerous_literal_addresses(url: str) -> None:
    decision = _network_policy().decide(_egress(url))
    assert decision.allowed is False


def test_egress_requires_stable_dns_and_matching_peer() -> None:
    answers = iter(
        [
            ("93.184.216.34",),
            ("127.0.0.1",),
        ]
    )
    decision = _network_policy().decide(
        _egress("https://agent.test/", peer="93.184.216.34"),
        resolver=lambda host: next(answers),
    )
    assert decision.allowed is False
    assert decision.reason_code == "dns_rebinding"


def test_egress_requires_observed_peer_for_dns_host() -> None:
    decision = _network_policy().decide(
        _egress("https://agent.test/"),
        resolver=lambda host: ("93.184.216.34",),
    )
    assert decision.allowed is False
    assert decision.reason_code == "peer_required"


def test_egress_denies_unknown_host_before_transport() -> None:
    decision = _network_policy().decide(
        _egress("https://outside.test/", peer="93.184.216.34"),
        resolver=lambda host: ("93.184.216.34",),
    )
    assert decision.allowed is False
    assert decision.reason_code == "scope_denied"


def test_agent_resolves_opaque_secret_and_checks_egress_before_fixture_transport(tmp_path) -> None:
    broker = SecretBroker(clock=Clock())
    grant = broker.issue(
        value="agent-secret",
        ttl_seconds=30,
        flow_id="flow-001",
        task_id="task-001",
        action_id="action-001",
        backend_id="agent",
        field="authorization",
    )
    policy = NetworkPolicy(
        {
            "allowed_schemes": ["https"],
            "allowed_urls": ["https://agent.test/v1"],
            "require_stable_dns": True,
            "require_peer_match": True,
        },
        resolver=lambda host: ("93.184.216.34",),
    )
    calls = []

    def http_post(url, headers, payload):
        calls.append((url, headers, payload))
        return {"choices": [{"message": {"role": "assistant", "content": "{}"}}]}

    backend = OpenAICompatibleAgentBackend(
        AgentBackendConfig(
            provider="openai_compatible",
            base_url="https://agent.test/v1",
            model="fixture",
            api_key_ref=grant.ref.ref_id,
        ),
        http_post=http_post,
        secret_broker=broker,
        network_policy=policy,
    )
    backend.send_with_context(
        {"role": "user", "content": "fixture"},
        flow_id="flow-001",
        task_id="task-001",
        action_id="action-001",
        authorized_scope=("agent.test",),
        expected_peer="93.184.216.34",
    )

    assert calls[0][1]["Authorization"] == "Bearer agent-secret"


def test_agent_egress_denial_reaches_no_transport() -> None:
    policy = NetworkPolicy(
        {"allowed_schemes": ["https"], "allowed_urls": ["https://agent.test/v1"]}
    )
    calls = []
    backend = OpenAICompatibleAgentBackend(
        AgentBackendConfig(
            provider="openai_compatible",
            base_url="https://outside.test/v1",
            model="fixture",
            api_key="fixture",
        ),
        http_post=lambda *args: calls.append(args),
        network_policy=policy,
    )
    with pytest.raises(AgentEgressDenied):
        backend.send_with_context(
            {"role": "user", "content": "fixture"},
            flow_id="flow-001",
            task_id="task-001",
            action_id="action-001",
            authorized_scope=("outside.test",),
        )
    assert calls == []


def test_browser_network_policy_allows_only_exact_owned_private_target(tmp_path) -> None:
    policy = NetworkPolicy(
        {
            "allowed_schemes": ["https"],
            "allowed_urls": ["https://192.168.240.128/"],
            "require_peer_match": True,
            "allow_private_addresses": ["192.168.240.128"],
        }
    )
    calls = []
    backend = BrowserServiceBackend(
        policy={"enabled": True, "allowed_schemes": ["https"], "allowed_mime_types": ["text/plain"]},
        evidence_store=EvidenceBlobStore(tmp_path / "evidence", database_path=tmp_path / "state.sqlite"),
        transport=httpx.MockTransport(
            lambda request: (calls.append(request.url.host) or httpx.Response(200, headers={"content-type": "text/plain"}, content=b"ok", request=request))
        ),
        network_policy=policy,
    )
    result = backend.fetch(
        url="https://192.168.240.128/health",
        mode="markdown",
        context={
            "flow_id": "flow-001",
            "task_id": "task-001",
            "action_id": "action-001",
            "authorized_scope": ("https://192.168.240.128/",),
            "expected_peer": "192.168.240.128",
        },
    )
    assert result.status == "success"
    assert calls == ["192.168.240.128"]
