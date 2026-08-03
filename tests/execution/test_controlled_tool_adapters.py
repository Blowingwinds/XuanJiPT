from __future__ import annotations

import pytest

from tool_library.adapters.local_read import (
    FileTypeCommandAdapter,
    StringsCommandAdapter,
)
from tool_library.adapters.recon import NmapCommandAdapter
from tool_library.execution_models import BackendResult


NMAP_XML = b"""<?xml version="1.0"?>
<nmaprun>
  <host>
    <status state="up"/>
    <address addr="192.0.2.10" addrtype="ipv4"/>
    <ports>
      <port protocol="tcp" portid="22">
        <state state="closed"/>
      </port>
      <port protocol="tcp" portid="80">
        <state state="open"/>
        <service name="http" product="nginx" version="1.24.0"/>
      </port>
    </ports>
  </host>
</nmaprun>
"""


def _context(**overrides):
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "authorized_scope": ["192.0.2.10"],
        "timeout_seconds": 30,
        "output_limit_bytes": 4_096,
        "sandbox_profile": "network_read",
    }
    values.update(overrides)
    return values


def _success(stdout: bytes) -> BackendResult:
    return BackendResult(
        status="success",
        exit_code=0,
        stdout=stdout,
        backend_trace={"sandbox_id": "container-flow-001"},
    )


def test_nmap_adapter_builds_fixed_argv_for_scoped_host() -> None:
    adapter = NmapCommandAdapter()

    values = adapter.validate({"host": "192.0.2.10"}, _context())
    spec = adapter.build_invocation(values, _context())

    assert spec.argv == (
        "nmap",
        "-Pn",
        "-sT",
        "-sV",
        "-oX",
        "-",
        "--",
        "192.0.2.10",
    )
    assert spec.flow_id == "flow-001"
    assert spec.sandbox_profile == "network_read"


@pytest.mark.parametrize(
    "host",
    ["example.test; id", "https://example.test", "example.test:443", "-sS"],
)
def test_nmap_adapter_rejects_command_like_hosts(host: str) -> None:
    with pytest.raises(ValueError, match="host"):
        NmapCommandAdapter().validate({"host": host}, _context())


def test_nmap_adapter_enforces_exact_authorized_scope() -> None:
    with pytest.raises(ValueError, match="authorized scope"):
        NmapCommandAdapter().validate(
            {"host": "192.0.2.11"},
            _context(authorized_scope=["192.0.2.10"]),
        )


def test_nmap_adapter_parses_only_structured_open_service_facts() -> None:
    parsed = NmapCommandAdapter().parse(_success(NMAP_XML), {"host": "192.0.2.10"})

    assert parsed.status == "success"
    assert parsed.outputs == {
        "open_ports": [80],
        "service_fingerprints": [
            {
                "host": "192.0.2.10",
                "port": 80,
                "protocol": "tcp",
                "service": "http",
                "product": "nginx",
                "version": "1.24.0",
            }
        ],
    }
    assert "nmaprun" not in repr(parsed.outputs)
    assert "stdout" not in parsed.backend_trace


def test_nmap_adapter_converts_invalid_xml_to_parser_failure() -> None:
    parsed = NmapCommandAdapter().parse(_success(b"not XML"), {"host": "192.0.2.10"})

    assert parsed.status == "failed"
    assert parsed.error_code == "nmap_xml_parse_error"
    assert parsed.outputs == {}


def test_local_read_adapters_require_container_work_paths() -> None:
    for adapter in (FileTypeCommandAdapter(), StringsCommandAdapter()):
        with pytest.raises(ValueError, match="/work"):
            adapter.validate({"artifact_path": "/etc/passwd"}, _context())
        with pytest.raises(ValueError, match="artifact_path"):
            adapter.validate({"artifact_path": "/work/../etc/passwd"}, _context())


def test_file_adapter_builds_fixed_argv_and_parses_description() -> None:
    adapter = FileTypeCommandAdapter()
    inputs = adapter.validate({"artifact_path": "/work/uploads/app.bin"}, _context())
    spec = adapter.build_invocation(inputs, _context(sandbox_profile="local_read"))
    parsed = adapter.parse(_success(b"ELF 64-bit LSB pie executable\n"), inputs)

    assert spec.argv == ("file", "--brief", "--", "/work/uploads/app.bin")
    assert parsed.outputs == {
        "file_type": "ELF 64-bit LSB pie executable",
        "artifact_path": "/work/uploads/app.bin",
    }


def test_strings_adapter_uses_fixed_minimum_and_returns_bounded_lines() -> None:
    adapter = StringsCommandAdapter()
    inputs = adapter.validate(
        {"artifact_path": "/work/uploads/app.bin", "min_length": 6},
        _context(),
    )
    spec = adapter.build_invocation(inputs, _context(sandbox_profile="local_read"))
    parsed = adapter.parse(
        _success(b"hello world\nhttps://example.test\nAuthorization: token\n"),
        inputs,
    )

    assert spec.argv == (
        "strings",
        "--all",
        "--bytes=6",
        "--",
        "/work/uploads/app.bin",
    )
    assert parsed.outputs["interesting_strings"] == [
        "hello world",
        "https://example.test",
        "Authorization: token",
    ]
    assert parsed.outputs["string_indicators"] == ["url", "auth_header"]


def test_adapter_propagates_backend_failure_without_raw_output() -> None:
    failed = BackendResult(
        status="timeout",
        exit_code=124,
        stdout=b"partial raw output",
        stderr=b"timeout detail",
        backend_trace={"sandbox_id": "container-flow-001"},
        error_code="execution_timeout",
    )

    parsed = NmapCommandAdapter().parse(failed, {"host": "192.0.2.10"})

    assert parsed.status == "timeout"
    assert parsed.error_code == "execution_timeout"
    assert parsed.outputs == {}
    assert "partial raw output" not in repr(parsed)
