"""Controlled network reconnaissance adapters."""

from __future__ import annotations

from ipaddress import ip_address
import re
from typing import Any
from xml.etree import ElementTree

from tool_library.execution_models import (
    AtomicActionResult,
    BackendResult,
    InvocationSpec,
)

from .local_read import _failure_result, _invocation, _safe_trace


_DNS_NAME = re.compile(
    r"(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z"
)
_NMAP_SERVICE_LIMIT = 1_024
_NMAP_PROTOCOL_LIMIT = 16
_NMAP_NAME_LIMIT = 128
_NMAP_PRODUCT_LIMIT = 256
_NMAP_VERSION_LIMIT = 256


class NmapCommandAdapter:
    tool_id = "nmap"

    def validate(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        host = str(inputs.get("host") or "").strip()
        if not _valid_host(host):
            raise ValueError("host must be one IP address or DNS name")
        authorized_scope = {
            str(item).strip().casefold()
            for item in context.get("authorized_scope", [])
            if str(item).strip()
        }
        if not authorized_scope or host.casefold() not in authorized_scope:
            raise ValueError("host is outside the exact authorized scope")
        return {"host": host}

    def build_invocation(
        self,
        inputs: dict[str, Any],
        context: dict[str, Any],
    ) -> InvocationSpec:
        return _invocation(
            "nmap",
            (
                "nmap",
                "--unprivileged",
                "-Pn",
                "-sT",
                "-sV",
                "--version-light",
                "-n",
                "-T3",
                "--top-ports",
                "100",
                "--max-retries",
                "1",
                "--host-timeout",
                "120s",
                "-oX",
                "-",
                "--",
                str(inputs["host"]),
            ),
            {
                **context,
                "sandbox_profile": "network_read",
                "egress_targets": (str(inputs["host"]),),
            },
        )

    def parse(
        self,
        result: BackendResult,
        inputs: dict[str, Any],
    ) -> AtomicActionResult:
        failure = _failure_result(result)
        if failure is not None:
            return failure
        try:
            root = ElementTree.fromstring(result.stdout)
        except ElementTree.ParseError as exc:
            return AtomicActionResult(
                status="failed",
                outputs={},
                backend_trace=_safe_trace(result.backend_trace),
                error_code="nmap_xml_parse_error",
                error_message=str(exc),
            )

        host_value = str(inputs["host"])
        open_ports: set[int] = set()
        services: list[dict[str, Any]] = []
        open_service_count = 0
        for port in root.findall("./host/ports/port"):
            state = port.find("state")
            if state is None or state.get("state") != "open":
                continue
            port_number = int(str(port.get("portid") or "0"))
            if port_number < 1 or port_number > 65_535:
                continue
            protocol = str(port.get("protocol") or "tcp")[:_NMAP_PROTOCOL_LIMIT]
            service = port.find("service")
            open_service_count += 1
            if len(open_ports) < _NMAP_SERVICE_LIMIT:
                open_ports.add(port_number)
            if len(services) < _NMAP_SERVICE_LIMIT:
                services.append(
                    {
                        "host": host_value,
                        "port": port_number,
                        "protocol": protocol,
                        "service": (
                            str(service.get("name") or "")[:_NMAP_NAME_LIMIT]
                            if service is not None
                            else ""
                        ),
                        "product": (
                            str(service.get("product") or "")[:_NMAP_PRODUCT_LIMIT]
                            if service is not None
                            else ""
                        ),
                        "version": (
                            str(service.get("version") or "")[:_NMAP_VERSION_LIMIT]
                            if service is not None
                            else ""
                        ),
                    }
                )
        outputs: dict[str, Any] = {
            "open_ports": sorted(open_ports),
            "service_fingerprints": services,
        }
        if open_service_count > _NMAP_SERVICE_LIMIT:
            outputs.update(
                {
                    "open_service_count": open_service_count,
                    "services_truncated": True,
                }
            )
        return AtomicActionResult(
            status="success",
            outputs=outputs,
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
