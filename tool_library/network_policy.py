"""Shared fail-closed DNS, peer, redirect, and target egress policy."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address
import socket
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit, urlunsplit


Resolver = Callable[[str], Iterable[str]]


@dataclass(frozen=True, slots=True)
class EgressRequest:
    flow_id: str
    task_id: str
    action_id: str
    backend_id: str
    url: str
    authorized_scope: tuple[str, ...]
    expected_peer: str | None = None
    proxy_url: str | None = None


@dataclass(frozen=True, slots=True)
class EgressDecision:
    allowed: bool
    reason_code: str
    normalized_url: str
    resolved_addresses: tuple[str, ...] = ()
    peer_address: str | None = None


class NetworkPolicy:
    def __init__(
        self,
        policy: Mapping[str, Any],
        *,
        resolver: Resolver | None = None,
    ) -> None:
        self.policy = dict(policy)
        self._resolver = resolver or _system_resolver

    def decide(
        self,
        request: EgressRequest,
        *,
        resolver: Resolver | None = None,
        peer_address: str | None = None,
    ) -> EgressDecision:
        if not all(
            str(value).strip()
            for value in (
                request.flow_id,
                request.task_id,
                request.action_id,
                request.backend_id,
            )
        ):
            return _deny(request.url, "identity_required")
        try:
            parsed = urlsplit(str(request.url).strip())
            normalized = _normalize(parsed)
        except ValueError as exc:
            return _deny(request.url, str(exc))
        if parsed.scheme.casefold() not in {
            str(value).casefold()
            for value in self.policy.get("allowed_schemes") or ("https",)
        }:
            return _deny(normalized, "scheme_denied")
        if parsed.username is not None or parsed.password is not None:
            return _deny(normalized, "credentials_in_url")
        if request.proxy_url and not bool(self.policy.get("allow_proxy", False)):
            return _deny(normalized, "proxy_denied")

        hostname = str(parsed.hostname or "").casefold().rstrip(".")
        if not hostname:
            return _deny(normalized, "hostname_required")
        if not _scope_allows(
            hostname,
            request.authorized_scope,
            self.policy.get("allowed_urls") or (),
            allow_subdomains=bool(self.policy.get("allow_subdomains", False)),
        ):
            return _deny(normalized, "scope_denied")

        literal = _literal_address(hostname)
        if literal is not None:
            addresses = (str(literal),)
        else:
            resolver_fn = resolver or self._resolver
            try:
                first = _normalize_addresses(resolver_fn(hostname))
                second = (
                    _normalize_addresses(resolver_fn(hostname))
                    if bool(self.policy.get("require_stable_dns", True))
                    else first
                )
            except (OSError, ValueError, StopIteration):
                return _deny(normalized, "dns_failed")
            if not first or first != second:
                return _deny(normalized, "dns_rebinding")
            addresses = first

        for address in addresses:
            if not _address_allowed(address, self.policy):
                return _deny(normalized, "address_denied", addresses=addresses)

        peer = peer_address or request.expected_peer
        if peer:
            try:
                normalized_peer = str(ip_address(peer))
            except ValueError:
                return _deny(normalized, "peer_invalid", addresses=addresses)
            if normalized_peer not in addresses:
                return _deny(
                    normalized,
                    "peer_mismatch",
                    addresses=addresses,
                    peer=normalized_peer,
                )
            peer = normalized_peer
        elif bool(self.policy.get("require_peer_match", False)):
            if literal is None:
                return _deny(normalized, "peer_required", addresses=addresses)
            peer = str(literal)

        return EgressDecision(
            allowed=True,
            reason_code="allowed",
            normalized_url=normalized,
            resolved_addresses=addresses,
            peer_address=peer,
        )


def _deny(
    url: str,
    reason_code: str,
    *,
    addresses: tuple[str, ...] = (),
    peer: str | None = None,
) -> EgressDecision:
    return EgressDecision(
        allowed=False,
        reason_code=reason_code,
        normalized_url=str(url),
        resolved_addresses=addresses,
        peer_address=peer,
    )


def _normalize(parsed) -> str:
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("url must include scheme and host")
    hostname = str(parsed.hostname or "").casefold().rstrip(".")
    if not hostname:
        raise ValueError("hostname_required")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("port_invalid") from exc
    host = f"[{hostname}]" if ":" in hostname else hostname
    authority = host if port is None else f"{host}:{port}"
    return urlunsplit((parsed.scheme.casefold(), authority, parsed.path or "/", parsed.query, ""))


def _scope_allows(
    hostname: str,
    authorized_scope: Iterable[str],
    allowed_urls: Iterable[Any],
    *,
    allow_subdomains: bool,
) -> bool:
    candidates = set()
    for value in authorized_scope:
        raw = str(value).strip()
        parsed = urlsplit(raw if "://" in raw else f"//{raw}")
        candidates.add(str(parsed.hostname or raw).casefold().rstrip("."))
    for value in allowed_urls:
        parsed = urlsplit(str(value).strip())
        if parsed.hostname:
            candidates.add(parsed.hostname.casefold().rstrip("."))
    if hostname in candidates:
        return True
    return allow_subdomains and any(hostname.endswith(f".{root}") for root in candidates)


def _literal_address(hostname: str) -> IPv4Address | IPv6Address | None:
    try:
        return ip_address(hostname)
    except ValueError:
        return None


def _normalize_addresses(values: Iterable[str]) -> tuple[str, ...]:
    addresses = tuple(sorted({str(ip_address(str(value))) for value in values}))
    return addresses


def _address_allowed(address: str, policy: Mapping[str, Any]) -> bool:
    parsed = ip_address(address)
    allowed_private = {
        str(ip_address(str(value)))
        for value in policy.get("allow_private_addresses") or ()
    }
    if str(parsed) in allowed_private:
        return True
    if parsed.is_loopback or parsed.is_link_local or parsed.is_multicast:
        return False
    if parsed.is_unspecified or parsed.is_reserved:
        return False
    if bool(policy.get("deny_private", True)) and parsed.is_private:
        return False
    return True


def _system_resolver(hostname: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                str(ip_address(item[4][0]))
                for item in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
            }
        )
    )
