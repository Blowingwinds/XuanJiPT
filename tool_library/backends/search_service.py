"""Offline-testable provider backend for normalized Internet search."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

import httpx

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.execution_models import AtomicActionResult, ToolHealth
from tool_library.network_policy import EgressRequest, NetworkPolicy


SEARCH_PROVIDERS = (
    "google",
    "duckduckgo",
    "tavily",
    "traversaal",
    "perplexity",
    "searxng",
    "sploitus",
)


class SearchProviderError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class SearchServiceBackend:
    backend_id = "search_service"

    def __init__(
        self,
        *,
        policy: Mapping[str, Any],
        evidence_store: EvidenceBlobStore,
        transport: httpx.BaseTransport | None = None,
        secret_resolver: Callable[[str], str] | None = None,
        secret_broker: Any | None = None,
        network_policy: NetworkPolicy | None = None,
    ) -> None:
        self.policy = dict(policy)
        self.evidence_store = evidence_store
        self.secret_resolver = secret_resolver
        self.secret_broker = secret_broker
        self.network_policy = network_policy
        self._client = httpx.Client(
            transport=transport,
            timeout=float(self.policy.get("timeout_seconds", 20)),
            follow_redirects=False,
            trust_env=False,
        )

    def health_check(self, executable: str) -> ToolHealth:
        available = bool(self.policy.get("enabled", False)) and executable in SEARCH_PROVIDERS
        return ToolHealth(
            available=available,
            executable=executable,
            error_code="" if available else "search_policy_disabled",
        )

    def search(
        self,
        *,
        provider: str,
        query: str,
        max_results: int,
        context: Mapping[str, Any],
    ) -> AtomicActionResult:
        if not bool(self.policy.get("enabled", False)):
            return _failure("search_policy_disabled", "search service is disabled")
        configured = dict(self.policy.get("providers") or {})
        fallback = dict(self.policy.get("fallback_chains") or {})
        attempts = [provider, *(fallback.get(provider) or ())]
        evidence_refs: list[str] = []
        last_error: SearchProviderError | None = None
        for index, selected in enumerate(attempts):
            if selected not in SEARCH_PROVIDERS or selected not in configured:
                last_error = SearchProviderError(
                    "search_provider_not_configured",
                    f"search provider is not configured: {selected}",
                )
                break
            try:
                response = self._request(
                    selected,
                    configured[selected],
                    query,
                    max_results,
                    context=context,
                )
                reference = self.evidence_store.put(
                    response.content,
                    _evidence_metadata(context, selected),
                )
                evidence_refs.append(str(reference))
                _raise_for_status(response)
                try:
                    payload = response.json()
                except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
                    raise SearchProviderError(
                        "search_malformed_response", "provider returned malformed JSON"
                    ) from exc
                items, answer = _parse_provider(selected, payload)
                cap = min(max_results, int(self.policy.get("result_cap", 10)))
                normalized = []
                seen: set[str] = set()
                for item in items:
                    url = _safe_result_url(item.get("url"))
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    normalized.append(
                        {
                            "title": str(item.get("title") or "").strip(),
                            "url": url,
                            "snippet": str(item.get("snippet") or "").strip(),
                            "score": _optional_score(item.get("score")),
                            "published_at": _optional_text(item.get("published_at")),
                        }
                    )
                    if len(normalized) >= cap:
                        break
                outputs = {
                    "query": query,
                    "provider": selected,
                    "items": normalized,
                    "answer": _optional_text(answer),
                    "evidence_refs": list(evidence_refs),
                }
                return AtomicActionResult(
                    status="success",
                    outputs=outputs,
                    evidence_refs=evidence_refs,
                    backend_trace={
                        "backend_id": self.backend_id,
                        "provider": selected,
                        "attempt_count": index + 1,
                        "fallback_used": index > 0,
                    },
                )
            except httpx.TimeoutException as exc:
                last_error = SearchProviderError("search_timeout", str(exc))
            except httpx.NetworkError as exc:
                last_error = SearchProviderError("search_transport_error", str(exc))
            except SearchProviderError as exc:
                last_error = exc
            if index == len(attempts) - 1:
                break
        assert last_error is not None
        return _failure(
            last_error.code,
            str(last_error),
            evidence_refs=evidence_refs,
            attempt_count=len(attempts),
        )

    def close(self) -> None:
        self._client.close()

    def _request(
        self,
        provider: str,
        config: Mapping[str, Any],
        query: str,
        max_results: int,
        *,
        context: Mapping[str, Any],
    ) -> httpx.Response:
        endpoint = _provider_endpoint(config.get("endpoint"))
        if self.network_policy is not None:
            scope = tuple(str(value) for value in (context.get("authorized_scope") or ()))
            if not scope:
                scope = tuple(
                    str(value)
                    for value in (self.network_policy.policy.get("allowed_urls") or ())
                )
            decision = self.network_policy.decide(
                EgressRequest(
                    flow_id=str(context.get("flow_id") or ""),
                    task_id=str(context.get("task_id") or ""),
                    action_id=str(context.get("action_id") or ""),
                    backend_id=self.backend_id,
                    url=endpoint,
                    authorized_scope=scope,
                    expected_peer=(
                        str(context.get("peer_address") or context.get("expected_peer"))
                        if context.get("peer_address") or context.get("expected_peer")
                        else None
                    ),
                )
            )
            if not decision.allowed:
                raise SearchProviderError(
                    "search_egress_denied",
                    f"provider egress denied: {decision.reason_code}",
                )
        headers = {"accept": "application/json", "user-agent": "XuanJiPT-Search/1.0"}
        secret_ref = str(config.get("secret_ref") or "").strip()
        if secret_ref:
            if self.secret_broker is not None:
                try:
                    lease = self.secret_broker.resolve_for_job(
                        secret_ref,
                        flow_id=str(context.get("flow_id") or ""),
                        task_id=str(context.get("task_id") or ""),
                        action_id=str(context.get("action_id") or ""),
                        backend_id=self.backend_id,
                        field="authorization",
                    )
                    secret = lease.value
                except (TypeError, ValueError) as exc:
                    raise SearchProviderError(
                        "search_secret_denied", "provider credential unavailable"
                    ) from exc
            elif self.secret_resolver is not None:
                try:
                    secret = str(self.secret_resolver(secret_ref))
                except Exception as exc:
                    raise SearchProviderError(
                        "search_secret_denied", "provider credential unavailable"
                    ) from exc
            else:
                raise SearchProviderError("search_secret_unavailable", "secret resolver is not configured")
            if not secret:
                raise SearchProviderError("search_invalid_credentials", "provider credential is empty")
            headers["authorization"] = f"Bearer {secret}"
        payload = {"query": query, "max_results": max_results, "provider": provider}
        return self._client.post(endpoint, headers=headers, json=payload)


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise SearchProviderError("search_rate_limited", "provider rate limit exceeded")
    if response.status_code in {401, 403}:
        raise SearchProviderError("search_invalid_credentials", "provider rejected credentials")
    if response.status_code >= 500:
        raise SearchProviderError("search_provider_unavailable", f"provider returned {response.status_code}")
    if response.status_code >= 400:
        raise SearchProviderError("search_provider_error", f"provider returned {response.status_code}")


def _parse_provider(provider: str, payload: Any) -> tuple[list[dict[str, Any]], Any]:
    if not isinstance(payload, Mapping):
        raise SearchProviderError("search_malformed_response", "provider response must be an object")
    try:
        if provider == "google":
            rows = payload.get("items") or []
            return [
                {"title": row.get("title"), "url": row.get("link"), "snippet": row.get("snippet")}
                for row in rows
            ], None
        if provider == "duckduckgo":
            rows = payload.get("RelatedTopics") or []
            return [
                {"title": row.get("Text"), "url": row.get("FirstURL"), "snippet": row.get("Text")}
                for row in rows if isinstance(row, Mapping) and row.get("FirstURL")
            ], payload.get("AbstractText")
        if provider == "tavily":
            rows = payload.get("results") or []
            return [
                {
                    "title": row.get("title"), "url": row.get("url"),
                    "snippet": row.get("content"), "score": row.get("score"),
                    "published_at": row.get("published_date"),
                }
                for row in rows
            ], payload.get("answer")
        if provider == "traversaal":
            rows = payload.get("data") or []
            return [
                {
                    "title": row.get("title"), "url": row.get("url"),
                    "snippet": row.get("snippet"), "score": row.get("score"),
                }
                for row in rows
            ], payload.get("answer")
        if provider == "perplexity":
            citations = payload.get("citations") or []
            choices = payload.get("choices") or []
            answer = choices[0].get("message", {}).get("content") if choices else None
            return [
                {"title": str(url), "url": url, "snippet": "", "score": None}
                for url in citations
            ], answer
        if provider == "searxng":
            rows = payload.get("results") or []
            return [
                {
                    "title": row.get("title"), "url": row.get("url"),
                    "snippet": row.get("content"), "score": row.get("score"),
                    "published_at": row.get("publishedDate"),
                }
                for row in rows
            ], None
        rows = payload.get("exploits") or []
        return [
            {
                "title": row.get("title"), "url": row.get("href"),
                "snippet": row.get("description"), "score": row.get("score"),
            }
            for row in rows
        ], None
    except (AttributeError, IndexError, TypeError) as exc:
        raise SearchProviderError("search_malformed_response", "provider response shape is invalid") from exc


def _provider_endpoint(value: Any) -> str:
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError as exc:
        raise SearchProviderError("search_provider_not_configured", "provider endpoint is invalid") from exc
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise SearchProviderError("search_provider_not_configured", "provider endpoint must be credential-free HTTPS")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


def _safe_result_url(value: Any) -> str:
    try:
        parsed = urlsplit(str(value or ""))
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return ""
        if parsed.username is not None or parsed.password is not None:
            return ""
        return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
    except ValueError:
        return ""


def _optional_score(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _evidence_metadata(context: Mapping[str, Any], provider: str) -> dict[str, Any]:
    deadline = context.get("retention_deadline") or (
        datetime.now(timezone.utc) + timedelta(days=30)
    ).isoformat()
    return {
        "flow_id": str(context.get("flow_id") or ""),
        "task_id": str(context.get("task_id") or ""),
        "action_id": str(context.get("action_id") or ""),
        "media_type": "application/json",
        "retention_deadline": str(deadline),
        "stream_name": f"search_{provider}",
    }


def _failure(
    code: str,
    message: str,
    *,
    evidence_refs: list[str] | None = None,
    attempt_count: int = 0,
) -> AtomicActionResult:
    return AtomicActionResult(
        status="failed",
        evidence_refs=list(evidence_refs or ()),
        error_code=code,
        error_message=message,
        backend_trace={"backend_id": "search_service", "attempt_count": attempt_count},
    )
