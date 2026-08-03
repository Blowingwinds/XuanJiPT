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
                "-Pn",
                "-sT",
                "-sV",
                "-oX",
                "-",
                "--",
                str(inputs["host"]),
            ),
            {**context, "sandbox_profile": "network_read"},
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
        open_ports: list[int] = []
        services: list[dict[str, Any]] = []
        for port in root.findall("./host/ports/port"):
            state = port.find("state")
            if state is None or state.get("state") != "open":
                continue
            port_number = int(str(port.get("portid") or "0"))
            protocol = str(port.get("protocol") or "tcp")
            service = port.find("service")
            open_ports.append(port_number)
            services.append(
                {
                    "host": host_value,
                    "port": port_number,
                    "protocol": protocol,
                    "service": str(service.get("name") or "") if service is not None else "",
                    "product": str(service.get("product") or "") if service is not None else "",
                    "version": str(service.get("version") or "") if service is not None else "",
                }
            )
        return AtomicActionResult(
            status="success",
            outputs={
                "open_ports": sorted(set(open_ports)),
                "service_fingerprints": services,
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
