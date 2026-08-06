"""Controlled adapters for low-risk reconnaissance families."""

from __future__ import annotations

from ipaddress import ip_address
import re
from typing import Any

from tool_library.execution_models import AtomicActionResult, BackendResult, InvocationSpec

from .local_read import _failure_result, _invocation, _safe_trace


_DNS_NAME = re.compile(
    r"(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z"
)
_TLS_OUTPUT_LIMIT = 262_144


class OpenSslTlsProbeAdapter:
    """Perform one scoped TLS handshake with a fixed OpenSSL recipe."""

    tool_id = "openssl"

    def validate(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        host = str(inputs.get("host") or "").strip()
        if not _valid_host(host):
            raise ValueError("host must be one IP address or DNS name")
        authorized = {
            str(value).strip().casefold()
            for value in context.get("authorized_scope", ())
            if str(value).strip()
        }
        if not authorized or host.casefold() not in authorized:
            raise ValueError("host is outside the exact authorized scope")
        port_value = inputs.get("port", 443)
        if isinstance(port_value, bool):
            raise ValueError("port must be an integer")
        try:
            port = int(port_value)
        except (TypeError, ValueError) as exc:
            raise ValueError("port must be an integer") from exc
        if port < 1 or port > 65_535:
            raise ValueError("port must be between 1 and 65535")
        return {"host": host, "port": port}

    def build_invocation(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> InvocationSpec:
        host = str(inputs["host"])
        endpoint = f"[{host}]:{inputs['port']}" if _is_ipv6(host) else f"{host}:{inputs['port']}"
        bounded_context = {
            **context,
            "output_limit_bytes": min(
                int(context.get("output_limit_bytes", _TLS_OUTPUT_LIMIT)),
                _TLS_OUTPUT_LIMIT,
            ),
            "sandbox_profile": "network_read",
            "egress_targets": (host,),
        }
        return _invocation(
            "openssl",
            (
                "openssl",
                "s_client",
                "-connect",
                endpoint,
                "-servername",
                host,
                "-brief",
                "-no_ign_eof",
            ),
            bounded_context,
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        text = b"\n".join(part for part in (result.stdout, result.stderr) if part).decode(
            "utf-8", errors="replace"
        )
        fields: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            for prefix, key in (
                ("Protocol version:", "protocol"),
                ("Ciphersuite:", "cipher"),
                ("Peer certificate:", "peer_subject"),
                ("Verification:", "verification"),
            ):
                if line.startswith(prefix):
                    fields[key] = line[len(prefix) :].strip()[:2_048]
        if not fields.get("protocol") or not fields.get("cipher"):
            return AtomicActionResult(
                status="failed",
                outputs={},
                backend_trace=_safe_trace(result.backend_trace),
                error_code="openssl_tls_parse_error",
                error_message="OpenSSL output did not contain a protocol and cipher",
            )
        return AtomicActionResult(
            status="success",
            outputs={
                "tls_endpoint": {
                    "host": str(inputs["host"]),
                    "port": int(inputs["port"]),
                },
                "protocol": fields["protocol"],
                "cipher": fields["cipher"],
                "peer_subject": fields.get("peer_subject", ""),
                "verification": fields.get("verification", "unknown"),
            },
            backend_trace=_safe_trace(result.backend_trace),
        )


def _valid_host(value: str) -> bool:
    if not value or any(character.isspace() for character in value):
        return False
    try:
        ip_address(value)
        return True
    except ValueError:
        return bool(_DNS_NAME.fullmatch(value))


def _is_ipv6(value: str) -> bool:
    try:
        return ip_address(value).version == 6
    except ValueError:
        return False
