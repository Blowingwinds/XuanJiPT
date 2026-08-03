from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.adapters.search import SearchProviderAdapter
from tool_library.backends.search_service import SearchServiceBackend


FIXTURES = {
    "google": {"items": [{"title": "G", "link": "https://result.test/g", "snippet": "google"}]},
    "duckduckgo": {"RelatedTopics": [{"Text": "DDG", "FirstURL": "https://result.test/ddg"}]},
    "tavily": {"answer": "T answer", "results": [{"title": "T", "url": "https://result.test/t", "content": "tavily", "score": 0.9}]},
    "traversaal": {"data": [{"title": "TR", "url": "https://result.test/tr", "snippet": "traversaal", "score": 0.8}]},
    "perplexity": {"choices": [{"message": {"content": "P answer"}}], "citations": ["https://result.test/p"]},
    "searxng": {"results": [{"title": "S", "url": "https://result.test/s", "content": "searx", "score": 0.7, "publishedDate": "2026-07-01"}]},
    "sploitus": {"exploits": [{"title": "X", "href": "https://result.test/x", "description": "exploit", "score": 0.6}]},
}


def _context():
    return {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "authorized_scope": ["internet_search"],
        "retention_deadline": (
            datetime.now(timezone.utc) + timedelta(days=1)
        ).isoformat(),
    }


def _store(tmp_path):
    return EvidenceBlobStore(
        tmp_path / "evidence",
        database_path=tmp_path / "state.sqlite",
    )


def _policy(**overrides):
    value = {
        "enabled": True,
        "timeout_seconds": 2,
        "result_cap": 5,
        "providers": {
            provider: {
                "endpoint": f"https://search.test/{provider}",
                "secret_ref": f"search/{provider}",
            }
            for provider in FIXTURES
        },
        "fallback_chains": {},
    }
    value.update(overrides)
    return value


def _backend(tmp_path, handler, *, policy=None, secret_resolver=None):
    return SearchServiceBackend(
        policy=policy or _policy(),
        evidence_store=_store(tmp_path),
        transport=httpx.MockTransport(handler),
        secret_resolver=secret_resolver or (lambda reference: "redacted-api-key"),
    )


@pytest.mark.parametrize("provider", sorted(FIXTURES))
def test_each_search_provider_normalizes_recorded_fixture(tmp_path, provider) -> None:
    raw = json.dumps(FIXTURES[provider]).encode()
    backend = _backend(
        tmp_path,
        lambda request: httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=raw,
            request=request,
        ),
    )

    result = SearchProviderAdapter(provider, backend).execute(
        {"query": "example query", "max_results": 3},
        _context(),
    )

    assert result.status == "success"
    assert result.outputs["query"] == "example query"
    assert result.outputs["provider"] == provider
    assert 1 <= len(result.outputs["items"]) <= 3
    assert set(result.outputs["items"][0]) == {
        "title", "url", "snippet", "score", "published_at"
    }
    assert len(result.evidence_refs) == 1
    stored = backend.evidence_store.get(
        result.evidence_refs[0],
        {"flow_id": "flow-001", "task_id": "task-001", "action_ids": ["action-001"]},
    )
    assert stored == raw


def test_search_applies_result_cap_and_sanitizes_urls(tmp_path) -> None:
    fixture = {
        "results": [
            {"title": "bad", "url": "javascript:alert(1)", "content": "bad"},
            {"title": "creds", "url": "https://u:p@example.test/", "content": "bad"},
        ] + [
            {"title": f"safe-{index}", "url": f"https://safe.test/{index}#fragment", "content": "ok"}
            for index in range(5)
        ]
    }
    backend = _backend(
        tmp_path,
        lambda request: httpx.Response(200, json=fixture, request=request),
        policy=_policy(result_cap=2),
    )

    result = SearchProviderAdapter("searxng", backend).execute(
        {"query": "q", "max_results": 10}, _context()
    )

    assert len(result.outputs["items"]) == 2
    assert all("#" not in item["url"] for item in result.outputs["items"])
    assert all(item["url"].startswith("https://safe.test/") for item in result.outputs["items"])


@pytest.mark.parametrize(
    "response_factory, error_code",
    [
        (lambda request: httpx.Response(429, request=request), "search_rate_limited"),
        (lambda request: httpx.Response(401, request=request), "search_invalid_credentials"),
        (lambda request: httpx.Response(200, content=b"not-json", request=request), "search_malformed_response"),
    ],
)
def test_search_returns_typed_provider_failures(tmp_path, response_factory, error_code) -> None:
    backend = _backend(tmp_path, response_factory)

    result = SearchProviderAdapter("google", backend).execute({"query": "q"}, _context())

    assert result.status == "failed"
    assert result.error_code == error_code


def test_search_reports_provider_timeout(tmp_path) -> None:
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    result = SearchProviderAdapter("google", _backend(tmp_path, timeout)).execute(
        {"query": "q"}, _context()
    )

    assert result.status == "failed"
    assert result.error_code == "search_timeout"


def test_search_resolves_secret_reference_without_leaking_it_to_trace(tmp_path) -> None:
    captured = {}

    def handler(request):
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json=FIXTURES["tavily"], request=request)

    backend = _backend(
        tmp_path,
        handler,
        secret_resolver=lambda reference: "super-secret-value",
    )

    result = SearchProviderAdapter("tavily", backend).execute({"query": "q"}, _context())

    assert captured["authorization"] == "Bearer super-secret-value"
    assert "super-secret-value" not in repr(result)
    assert "authorization" not in repr(result.backend_trace).lower()


def test_search_uses_only_explicit_ordered_fallback_chain(tmp_path) -> None:
    attempts = []

    def handler(request):
        provider = request.url.path.rsplit("/", 1)[-1]
        attempts.append(provider)
        if provider == "google":
            return httpx.Response(503, request=request)
        return httpx.Response(200, json=FIXTURES[provider], request=request)

    policy = _policy(fallback_chains={"google": ["duckduckgo"]})
    result = SearchProviderAdapter("google", _backend(tmp_path, handler, policy=policy)).execute(
        {"query": "q"}, _context()
    )

    assert attempts == ["google", "duckduckgo"]
    assert result.status == "success"
    assert result.outputs["provider"] == "duckduckgo"
    assert result.backend_trace["fallback_used"] is True


def test_search_does_not_silently_fallback(tmp_path) -> None:
    attempts = []

    def handler(request):
        attempts.append(request.url.path)
        return httpx.Response(503, request=request)

    result = SearchProviderAdapter("google", _backend(tmp_path, handler)).execute(
        {"query": "q"}, _context()
    )

    assert attempts == ["/google"]
    assert result.status == "failed"
    assert result.error_code == "search_provider_unavailable"
