from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.adapters.browser import BrowserFetchAdapter
from tool_library.backends.browser_service import BrowserServiceBackend


HTML = b"""<html><head><title>Example</title><script>alert(1)</script></head>
<body onload="bad()"><h1>Hello</h1><a href="/docs">Docs</a></body></html>"""


def _context(**overrides):
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "authorized_scope": ["https://example.test/"],
        "retention_deadline": (
            datetime.now(timezone.utc) + timedelta(days=1)
        ).isoformat(),
    }
    values.update(overrides)
    return values


def _store(tmp_path):
    return EvidenceBlobStore(
        tmp_path / "evidence",
        database_path=tmp_path / "state.sqlite",
    )


def _resolver(host: str):
    return ("93.184.216.34",)


def _adapter(tmp_path, handler, **policy_overrides):
    policy = {
        "enabled": True,
        "allowed_schemes": ["https"],
        "max_redirects": 2,
        "max_response_bytes": 4096,
        "summary_chars": 1000,
        "allowed_mime_types": ["text/html", "text/plain"],
    }
    policy.update(policy_overrides)
    backend = BrowserServiceBackend(
        policy=policy,
        evidence_store=_store(tmp_path),
        transport=httpx.MockTransport(handler),
        resolver=_resolver,
    )
    return BrowserFetchAdapter(backend), backend


@pytest.mark.parametrize("mode", ["markdown", "html", "links"])
def test_browser_supports_all_typed_modes_and_stores_full_body(tmp_path, mode) -> None:
    adapter, backend = _adapter(
        tmp_path,
        lambda request: httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=HTML,
            request=request,
        ),
    )

    result = adapter.execute({"url": "https://example.test/start", "mode": mode}, _context())

    assert result.status == "success"
    assert result.outputs["mode"] == mode
    assert "alert(1)" not in repr(result.outputs)
    assert "onload" not in repr(result.outputs)
    if mode == "links":
        assert result.outputs["links"] == [
            {"text": "Docs", "url": "https://example.test/docs"}
        ]
    elif mode == "markdown":
        assert "Hello" in result.outputs["markdown"]
    else:
        assert "<h1>Hello</h1>" in result.outputs["html"]
    assert len(result.evidence_refs) == 1
    stored = backend.evidence_store.get(
        result.evidence_refs[0],
        {"flow_id": "flow-001", "task_id": "task-001", "action_ids": ["action-001"]},
    )
    assert stored == HTML


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/",
        "https://[::1]/",
        "https://user:password@example.test/",
    ],
)
def test_browser_rejects_ssrf_and_credential_urls(tmp_path, url) -> None:
    adapter, _ = _adapter(
        tmp_path,
        lambda request: pytest.fail("blocked request reached the HTTP transport"),
    )

    result = adapter.execute(
        {"url": url, "mode": "markdown"},
        _context(authorized_scope=[url]),
    )

    assert result.status == "rejected"
    assert result.error_code.startswith("browser_")


def test_browser_rejects_dns_rebinding(tmp_path) -> None:
    answers = iter([("93.184.216.34",), ("127.0.0.1",)])
    backend = BrowserServiceBackend(
        policy={
            "enabled": True,
            "allowed_schemes": ["https"],
            "max_redirects": 1,
            "max_response_bytes": 4096,
            "allowed_mime_types": ["text/html"],
        },
        evidence_store=_store(tmp_path),
        transport=httpx.MockTransport(
            lambda request: pytest.fail("rebound request reached transport")
        ),
        resolver=lambda host: next(answers),
    )

    result = BrowserFetchAdapter(backend).execute(
        {"url": "https://example.test/", "mode": "html"},
        _context(),
    )

    assert result.status == "rejected"
    assert result.error_code == "browser_dns_rebinding"


def test_browser_revalidates_redirect_scope(tmp_path) -> None:
    def handler(request):
        return httpx.Response(
            302,
            headers={"location": "https://outside.test/private"},
            request=request,
        )

    adapter, _ = _adapter(tmp_path, handler)

    result = adapter.execute(
        {"url": "https://example.test/start", "mode": "markdown"},
        _context(),
    )

    assert result.status == "rejected"
    assert result.error_code == "browser_scope_denied"


@pytest.mark.parametrize(
    "headers, body, error_code",
    [
        ({"content-type": "application/octet-stream"}, b"abc", "browser_mime_denied"),
        ({"content-type": "text/html", "content-length": "5000"}, b"abc", "browser_response_too_large"),
        ({"content-type": "text/html"}, b"x" * 5000, "browser_response_too_large"),
    ],
)
def test_browser_enforces_mime_and_response_limits(tmp_path, headers, body, error_code) -> None:
    adapter, _ = _adapter(
        tmp_path,
        lambda request: httpx.Response(200, headers=headers, content=body, request=request),
    )

    result = adapter.execute(
        {"url": "https://example.test/start", "mode": "html"},
        _context(),
    )

    assert result.status == "rejected"
    assert result.error_code == error_code


def test_browser_policy_can_disable_service_without_network(tmp_path) -> None:
    adapter, _ = _adapter(
        tmp_path,
        lambda request: pytest.fail("disabled service reached transport"),
        enabled=False,
    )

    result = adapter.execute(
        {"url": "https://example.test/", "mode": "links"},
        _context(),
    )

    assert result.status == "rejected"
    assert result.error_code == "browser_policy_disabled"
