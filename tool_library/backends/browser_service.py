"""Typed HTTP browser service with SSRF controls and evidence persistence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
from ipaddress import ip_address
import socket
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from agent_core.evidence.blob_store import EvidenceBlobStore
from tool_library.execution_models import AtomicActionResult, ToolHealth
from tool_library.network_policy import EgressRequest, NetworkPolicy


class BrowserPolicyError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class BrowserServiceBackend:
    backend_id = "browser_service"

    def __init__(
        self,
        *,
        policy: Mapping[str, Any],
        evidence_store: EvidenceBlobStore,
        transport: httpx.BaseTransport | None = None,
        resolver: Callable[[str], Iterable[str]] | None = None,
        network_policy: NetworkPolicy | None = None,
    ) -> None:
        self.policy = dict(policy)
        self.evidence_store = evidence_store
        self._resolver = resolver or _system_resolver
        self.network_policy = network_policy
        client_options: dict[str, Any] = {
            "transport": transport,
            "follow_redirects": False,
            "timeout": float(self.policy.get("timeout_seconds", 20)),
            "trust_env": False,
        }
        proxy = self.policy.get("proxy")
        if proxy:
            client_options["proxy"] = str(proxy)
        self._client = httpx.Client(**client_options)

    def health_check(self, executable: str) -> ToolHealth:
        enabled = bool(self.policy.get("enabled", False)) and executable == "browser"
        return ToolHealth(
            available=enabled,
            executable=executable,
            error_code="" if enabled else "browser_policy_disabled",
        )

    def fetch(
        self,
        *,
        url: str,
        mode: str,
        context: Mapping[str, Any],
    ) -> AtomicActionResult:
        if not bool(self.policy.get("enabled", False)):
            return _rejected("browser_policy_disabled", "browser service is disabled")
        try:
            current = _normalize_url(url, self.policy)
            redirects = 0
            while True:
                _require_authorized_root(current, context.get("authorized_scope") or ())
                self._authorize_egress(current, context)
                response = self._client.get(
                    current,
                    headers={"accept": "text/html,text/plain;q=0.9", "user-agent": "XuanJiPT-Browser/1.0"},
                )
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise BrowserPolicyError("browser_redirect_invalid", "redirect has no location")
                    redirects += 1
                    if redirects > int(self.policy.get("max_redirects", 3)):
                        raise BrowserPolicyError("browser_redirect_limit", "redirect limit exceeded")
                    current = _normalize_url(urljoin(current, location), self.policy)
                    continue
                break
            if response.status_code >= 400:
                raise BrowserPolicyError("browser_http_error", f"HTTP status {response.status_code}")
            body, media_type = self._bounded_body(response)
            reference = self.evidence_store.put(
                body,
                _evidence_metadata(context, media_type),
            )
            outputs = _render_mode(
                body,
                media_type=media_type,
                base_url=current,
                mode=mode,
                limit=int(self.policy.get("summary_chars", 20_000)),
            )
            outputs.update({"url": current, "mode": mode, "status_code": response.status_code})
            return AtomicActionResult(
                status="success",
                outputs=outputs,
                evidence_refs=[str(reference)],
                backend_trace={"backend_id": self.backend_id, "redirect_count": redirects},
            )
        except BrowserPolicyError as exc:
            return _rejected(exc.code, str(exc))
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return AtomicActionResult(
                status="failed",
                error_code="browser_transport_error",
                error_message=str(exc),
                backend_trace={"backend_id": self.backend_id},
            )

    def close(self) -> None:
        self._client.close()

    def _validate_dns(self, url: str) -> None:
        hostname = urlsplit(url).hostname or ""
        literal = _literal_address(hostname)
        if literal is not None:
            _require_public(literal)
            return
        first = tuple(sorted(set(str(value) for value in self._resolver(hostname))))
        if not first:
            raise BrowserPolicyError("browser_dns_failed", "hostname did not resolve")
        for value in first:
            _require_public(ip_address(value))
        second = tuple(sorted(set(str(value) for value in self._resolver(hostname))))
        try:
            second_addresses = tuple(ip_address(value) for value in second)
        except ValueError as exc:
            raise BrowserPolicyError("browser_dns_rebinding", "DNS answer changed") from exc
        if first != second or any(not _is_public(value) for value in second_addresses):
            raise BrowserPolicyError("browser_dns_rebinding", "DNS answer changed before request")

    def _authorize_egress(self, url: str, context: Mapping[str, Any]) -> None:
        if self.network_policy is None:
            self._validate_dns(url)
            return
        scope = tuple(str(value) for value in (context.get("authorized_scope") or ()))
        if not scope:
            scope = tuple(str(value) for value in (self.network_policy.policy.get("allowed_urls") or ()))
        decision = self.network_policy.decide(
            EgressRequest(
                flow_id=str(context.get("flow_id") or ""),
                task_id=str(context.get("task_id") or ""),
                action_id=str(context.get("action_id") or ""),
                backend_id=self.backend_id,
                url=url,
                authorized_scope=scope,
                expected_peer=(
                    str(context.get("peer_address") or context.get("expected_peer"))
                    if context.get("peer_address") or context.get("expected_peer")
                    else None
                ),
                proxy_url=str(self.policy.get("proxy")) if self.policy.get("proxy") else None,
            ),
            resolver=self._resolver,
        )
        if not decision.allowed:
            raise BrowserPolicyError(
                "browser_egress_denied",
                f"egress denied: {decision.reason_code}",
            )

    def _bounded_body(self, response: httpx.Response) -> tuple[bytes, str]:
        maximum = int(self.policy.get("max_response_bytes", 2_097_152))
        declared = response.headers.get("content-length")
        if declared:
            try:
                declared_size = int(declared)
            except ValueError as exc:
                raise BrowserPolicyError("browser_response_invalid", "invalid Content-Length") from exc
            if declared_size > maximum:
                raise BrowserPolicyError("browser_response_too_large", "declared response exceeds limit")
        body = response.content
        if len(body) > maximum:
            raise BrowserPolicyError("browser_response_too_large", "response exceeds limit")
        media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        allowed = {str(value).lower() for value in self.policy.get("allowed_mime_types") or ()}
        if media_type not in allowed:
            raise BrowserPolicyError("browser_mime_denied", f"response MIME type is not allowed: {media_type}")
        return body, media_type


class _DocumentParser(HTMLParser):
    _ALLOWED_TAGS = {
        "html", "head", "title", "body", "h1", "h2", "h3", "h4", "h5", "h6",
        "p", "ul", "ol", "li", "a", "strong", "em", "code", "pre", "blockquote", "br",
    }
    _BLOCKED_TAGS = {"script", "style", "iframe", "object", "embed"}

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.html_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict[str, str]] = []
        self._blocked_depth = 0
        self._link_href = ""
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in self._BLOCKED_TAGS:
            self._blocked_depth += 1
            return
        if self._blocked_depth or tag not in self._ALLOWED_TAGS:
            return
        safe_attrs: list[str] = []
        if tag == "a":
            href = next((value for name, value in attrs if name.lower() == "href"), None)
            self._link_href = _safe_link(urljoin(self.base_url, href or ""))
            self._link_text = []
            if self._link_href:
                safe_attrs.append(f'href="{escape(self._link_href, quote=True)}"')
        suffix = f" {' '.join(safe_attrs)}" if safe_attrs else ""
        self.html_parts.append(f"<{tag}{suffix}>")
        if tag in {"p", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6"}:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self._BLOCKED_TAGS:
            self._blocked_depth = max(0, self._blocked_depth - 1)
            return
        if self._blocked_depth or tag not in self._ALLOWED_TAGS or tag == "br":
            return
        self.html_parts.append(f"</{tag}>")
        if tag == "a" and self._link_href:
            text = " ".join("".join(self._link_text).split())
            self.links.append({"text": text, "url": self._link_href})
            self._link_href = ""
            self._link_text = []

    def handle_data(self, data: str) -> None:
        if self._blocked_depth:
            return
        self.html_parts.append(escape(data))
        self.text_parts.append(data)
        if self._link_href:
            self._link_text.append(data)


def _render_mode(body: bytes, *, media_type: str, base_url: str, mode: str, limit: int) -> dict[str, Any]:
    text = body.decode("utf-8", errors="replace")
    if media_type == "text/plain":
        if mode == "links":
            return {"links": []}
        return {mode: text[:limit]}
    parser = _DocumentParser(base_url)
    parser.feed(text)
    if mode == "links":
        return {"links": parser.links[:100]}
    if mode == "html":
        return {"html": "".join(parser.html_parts)[:limit]}
    markdown = "\n".join(line.strip() for line in "".join(parser.text_parts).splitlines() if line.strip())
    return {"markdown": markdown[:limit]}


def _normalize_url(value: str, policy: Mapping[str, Any]) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(char) < 32 for char in value):
        raise BrowserPolicyError("browser_url_invalid", "URL is invalid")
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as exc:
        raise BrowserPolicyError("browser_url_invalid", "URL is invalid") from exc
    schemes = {str(item).lower() for item in policy.get("allowed_schemes") or ("https",)}
    if parsed.scheme.lower() not in schemes or not parsed.hostname:
        raise BrowserPolicyError("browser_url_invalid", "URL scheme or host is not allowed")
    if parsed.username is not None or parsed.password is not None:
        raise BrowserPolicyError("browser_credentials_prohibited", "credential-bearing URLs are prohibited")
    host = parsed.hostname.lower()
    display_host = f"[{host}]" if ":" in host else host
    netloc = f"{display_host}:{port}" if port is not None else display_host
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme.lower(), netloc, path, parsed.query, ""))


def _require_authorized_root(url: str, roots: Iterable[Any]) -> None:
    target = urlsplit(url)
    for raw_root in roots:
        try:
            raw = str(raw_root).strip()
            root = urlsplit(raw if "://" in raw else f"//{raw}")
            root_port = root.port
        except ValueError:
            continue
        same_origin = (
            target.scheme.lower(), target.hostname, target.port
        ) == (root.scheme.lower(), root.hostname, root_port)
        root_path = (root.path or "/").rstrip("/")
        target_path = target.path or "/"
        if same_origin and (not root_path or target_path == root_path or target_path.startswith(root_path + "/")):
            return
        if same_origin and root_path == "/":
            return
    raise BrowserPolicyError("browser_scope_denied", "URL is outside authorized roots")


def _system_resolver(hostname: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                item[4][0]
                for item in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
            }
        )
    )


def _literal_address(hostname: str):
    try:
        return ip_address(hostname)
    except ValueError:
        return None


def _is_public(address) -> bool:
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _require_public(address) -> None:
    if not _is_public(address):
        raise BrowserPolicyError("browser_ssrf_denied", "URL resolves to a non-public address")


def _safe_link(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return ""
        if parsed.username is not None or parsed.password is not None:
            return ""
        return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
    except ValueError:
        return ""


def _evidence_metadata(context: Mapping[str, Any], media_type: str) -> dict[str, Any]:
    deadline = context.get("retention_deadline") or (
        datetime.now(timezone.utc) + timedelta(days=30)
    ).isoformat()
    return {
        "flow_id": str(context.get("flow_id") or ""),
        "task_id": str(context.get("task_id") or ""),
        "action_id": str(context.get("action_id") or ""),
        "media_type": media_type,
        "retention_deadline": str(deadline),
        "stream_name": "browser_body",
    }


def _rejected(code: str, message: str) -> AtomicActionResult:
    return AtomicActionResult(
        status="rejected",
        error_code=code,
        error_message=message,
        backend_trace={"backend_id": "browser_service"},
    )
