from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_core.execution.operator_library import OperatorLibrary
from tool_library.adapters import build_controlled_adapter_registry
from tool_library.adapters.recon_families import OpenSslTlsProbeAdapter
from tool_library.adapters.static_analysis_families import (
    ObjdumpCommandAdapter,
    ReadelfCommandAdapter,
)
from tool_library.execution_models import BackendResult


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "tool_outputs"


def _context(**overrides):
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "action_id": "action-001",
        "authorized_scope": ["example.test"],
        "timeout_seconds": 30,
        "output_limit_bytes": 1_048_576,
    }
    values.update(overrides)
    return values


def _success(name: str) -> BackendResult:
    return BackendResult(
        status="success",
        exit_code=0,
        stdout=(FIXTURES / name).read_bytes(),
        backend_trace={"sandbox_id": "container-flow-001"},
    )


def test_controlled_family_registry_matches_inventory_adapters() -> None:
    assert build_controlled_adapter_registry().tool_ids() == (
        "file",
        "nmap",
        "objdump",
        "openssl",
        "readelf",
        "strings",
    )


def test_openssl_tls_adapter_enforces_scope_and_builds_fixed_argv() -> None:
    adapter = OpenSslTlsProbeAdapter()
    inputs = adapter.validate({"host": "example.test", "port": 443}, _context())

    invocation = adapter.build_invocation(inputs, _context())

    assert invocation.executable == "openssl"
    assert invocation.argv == (
        "openssl",
        "s_client",
        "-connect",
        "example.test:443",
        "-servername",
        "example.test",
        "-brief",
        "-no_ign_eof",
    )
    assert invocation.output_limit_bytes == 262_144
    with pytest.raises(ValueError, match="authorized scope"):
        adapter.validate({"host": "outside.test", "port": 443}, _context())


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({"host": "example.test;id", "port": 443}, "host"),
        ({"host": "https://example.test", "port": 443}, "host"),
        ({"host": "-connect", "port": 443}, "host"),
        ({"host": "example.test", "port": 0}, "port"),
        ({"host": "example.test", "port": 65536}, "port"),
    ],
)
def test_openssl_tls_adapter_rejects_command_like_or_invalid_inputs(
    inputs: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        OpenSslTlsProbeAdapter().validate(inputs, _context())


def test_openssl_tls_adapter_parses_bounded_structured_fixture() -> None:
    parsed = OpenSslTlsProbeAdapter().parse(
        _success("openssl_s_client.txt"),
        {"host": "example.test", "port": 443},
    )

    assert parsed.status == "success"
    assert parsed.outputs == {
        "tls_endpoint": {"host": "example.test", "port": 443},
        "protocol": "TLSv1.3",
        "cipher": "TLS_AES_256_GCM_SHA384",
        "peer_subject": "CN = example.test",
        "verification": "OK",
    }
    assert "CONNECTION ESTABLISHED" not in repr(parsed.outputs)


def test_readelf_adapter_uses_work_path_and_parses_headers() -> None:
    adapter = ReadelfCommandAdapter()
    inputs = adapter.validate({"artifact_path": "/work/uploads/app"}, _context())
    invocation = adapter.build_invocation(inputs, _context())
    parsed = adapter.parse(_success("readelf_headers.txt"), inputs)

    assert invocation.argv == (
        "readelf",
        "--file-header",
        "--wide",
        "--",
        "/work/uploads/app",
    )
    assert parsed.outputs == {
        "artifact_path": "/work/uploads/app",
        "architecture": "Advanced Micro Devices X86-64",
        "elf_headers": {
            "class": "ELF64",
            "data": "2's complement, little endian",
            "type": "DYN (Position-Independent Executable file)",
            "entry_point": "0x1050",
        },
    }


def test_objdump_adapter_returns_only_bounded_imported_symbols() -> None:
    adapter = ObjdumpCommandAdapter()
    inputs = adapter.validate({"artifact_path": "/work/uploads/app"}, _context())
    invocation = adapter.build_invocation(inputs, _context())
    parsed = adapter.parse(_success("objdump_symbols.txt"), inputs)

    assert invocation.argv == (
        "objdump",
        "--dynamic-syms",
        "--wide",
        "--",
        "/work/uploads/app",
    )
    assert parsed.outputs == {
        "artifact_path": "/work/uploads/app",
        "imported_symbols": ["__libc_start_main", "puts"],
        "imported_symbol_count": 2,
        "symbols_truncated": False,
    }


def test_static_family_adapters_reject_paths_outside_work() -> None:
    for adapter in (ReadelfCommandAdapter(), ObjdumpCommandAdapter()):
        with pytest.raises(ValueError, match="/work"):
            adapter.validate({"artifact_path": "/etc/passwd"}, _context())
        with pytest.raises(ValueError, match="parent traversal"):
            adapter.validate({"artifact_path": "/work/../etc/passwd"}, _context())


def test_objdump_parser_caps_the_structured_symbol_list() -> None:
    lines = [
        f"0000000000000000 DF *UND* 0000000000000000 symbol_{index:04d}"
        for index in range(600)
    ]
    parsed = ObjdumpCommandAdapter().parse(
        BackendResult(
            status="success",
            exit_code=0,
            stdout=("\n".join(lines) + "\n").encode("utf-8"),
        ),
        {"artifact_path": "/work/uploads/app"},
    )

    assert len(parsed.outputs["imported_symbols"]) == 512
    assert parsed.outputs["imported_symbol_count"] == 600
    assert parsed.outputs["symbols_truncated"] is True


def test_operator_family_mapping_is_complete_and_conservatively_classified() -> None:
    mapping = yaml.safe_load(
        (PROJECT_ROOT / "knowledge_base" / "tools" / "operator_family_mapping.yaml")
        .read_text(encoding="utf-8")
    )
    families = {item["family_id"]: item for item in mapping["families"]}

    assert set(families) == {
        "binary_mobile_analysis",
        "cloud_review",
        "content_discovery",
        "credential_testing",
        "dependency_analysis",
        "exploitation",
        "post_exploitation",
        "recon",
        "secret_scanning",
        "tls_dns",
        "vulnerability_validation",
        "web_assessment",
    }
    controlled = {
        tool["tool_id"]
        for family in families.values()
        for tool in family["tools"]
        if tool["disposition"] == "controlled"
    }
    assert controlled == {"file", "nmap", "objdump", "openssl", "readelf", "strings"}
    for family_id in ("credential_testing", "exploitation", "post_exploitation"):
        assert all(
            tool["disposition"] in {"interactive_isolated", "prohibited"}
            for tool in families[family_id]["tools"]
        )


def test_default_policy_keeps_all_new_families_disabled() -> None:
    policy = yaml.safe_load(
        (PROJECT_ROOT / "knowledge_base" / "policies" / "execution_policy.yaml")
        .read_text(encoding="utf-8")
    )

    assert policy["real_execution"] == {
        "real_adapters_enabled": False,
        "enabled_real_tools": [],
    }
    assert policy["container"]["enabled"] is False
    assert policy["container"]["enabled_tools"] == []
    assert all(
        backend["enabled"] is False and backend["capabilities"] == []
        for backend in policy["capability_routing"]["backends"].values()
    )


def test_operator_metadata_preserves_structured_truncation_facts() -> None:
    library = OperatorLibrary.from_files(
        PROJECT_ROOT / "knowledge_base" / "operators" / "atomic_actions.yaml",
        PROJECT_ROOT / "knowledge_base" / "operators" / "operator_workflows.yaml",
    )

    assert {"open_service_count", "services_truncated"}.issubset(
        library.atomic_action("aa_nmap_port_scan").outputs
    )
    assert {"file_type_truncated"}.issubset(
        library.atomic_action("aa_file_type_detect").outputs
    )
    assert {"string_count", "strings_truncated"}.issubset(
        library.atomic_action("aa_strings_extract").outputs
    )
    assert {"open_service_count", "services_truncated"}.issubset(
        library.operator("op_port_scan").produces
    )
    assert {
        "file_type_truncated",
        "string_count",
        "strings_truncated",
    }.issubset(library.operator("op_binary_static_triage").produces)


def test_tls_family_uses_the_canonical_executable_operator_id() -> None:
    mapping = yaml.safe_load(
        (PROJECT_ROOT / "knowledge_base" / "tools" / "operator_family_mapping.yaml")
        .read_text(encoding="utf-8")
    )
    families = {item["family_id"]: item for item in mapping["families"]}
    library = OperatorLibrary.from_files(
        PROJECT_ROOT / "knowledge_base" / "operators" / "atomic_actions.yaml",
        PROJECT_ROOT / "knowledge_base" / "operators" / "operator_workflows.yaml",
    )

    assert families["tls_dns"]["operator_ids"] == ["op_tls_certificate"]
    assert library.operator("op_tls_certificate").workflow[0].atomic_action_id == (
        "aa_openssl_tls_probe"
    )
