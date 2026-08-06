from __future__ import annotations

import importlib.util
from importlib import import_module
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


REQUIRED_API = (
    "build_executable_discovery_command",
    "build_inventory_document",
    "build_probe_command",
    "load_inventory_sources",
    "parse_dpkg_ownership",
    "parse_executable_paths",
    "parse_sha256s",
    "validate_inventory_document",
)


def test_kali_tool_inventory_generator_module_exists() -> None:
    assert importlib.util.find_spec("scripts.build_tool_inventory") is not None


def test_kali_tool_inventory_generator_exposes_validated_build_api() -> None:
    module = import_module("scripts.build_tool_inventory")

    missing = [name for name in REQUIRED_API if not callable(getattr(module, name, None))]

    assert missing == []


def _module():
    return import_module("scripts.build_tool_inventory")


def _manifest(sbom_path: str, sbom_sha256: str) -> dict[str, object]:
    return {
        "schema_version": "tool-image-manifest.v2",
        "image": "xuanjipt-tools@sha256:" + "a" * 64,
        "platform": "linux/amd64",
        "approval": {"scope": "development", "state": "approved"},
        "sbom": {
            "path": sbom_path,
            "sha256": sbom_sha256,
            "format": "CycloneDX",
        },
    }


def _sbom() -> dict[str, object]:
    return {
        "bomFormat": "CycloneDX",
        "components": [
            {
                "type": "application",
                "name": "nmap",
                "version": "7.99",
                "licenses": [{"license": {"id": "GPL-2.0-only"}}],
                "purl": "pkg:deb/kali/nmap@7.99",
            },
            {
                "type": "application",
                "name": "bash",
                "version": "5.3",
                "licenses": [{"license": {"id": "GPL-3.0-or-later"}}],
                "purl": "pkg:deb/kali/bash@5.3",
            },
        ],
    }


def test_load_inventory_sources_requires_immutable_image_and_bound_sbom(
    tmp_path: Path,
) -> None:
    sbom_path = tmp_path / "sbom.json"
    sbom_bytes = json.dumps(_sbom(), sort_keys=True).encode("utf-8")
    sbom_path.write_bytes(sbom_bytes)
    digest = "sha256:" + hashlib.sha256(sbom_bytes).hexdigest()
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest("sbom.json", digest)),
        encoding="utf-8",
    )

    manifest, sbom = _module().load_inventory_sources(
        manifest_path,
        project_root=tmp_path,
    )

    assert manifest["image"].endswith("a" * 64)
    assert sbom["bomFormat"] == "CycloneDX"

    mutable = _manifest("sbom.json", digest)
    mutable["image"] = "xuanjipt-tools:latest"
    manifest_path.write_text(json.dumps(mutable), encoding="utf-8")
    with pytest.raises(ValueError, match="immutable"):
        _module().load_inventory_sources(manifest_path, project_root=tmp_path)

    mutable["image"] = "xuanjipt-tools@sha256:" + "a" * 64
    mutable["sbom"]["sha256"] = "sha256:" + "b" * 64
    manifest_path.write_text(json.dumps(mutable), encoding="utf-8")
    with pytest.raises(ValueError, match="SBOM digest"):
        _module().load_inventory_sources(manifest_path, project_root=tmp_path)


def test_build_inventory_is_sorted_complete_and_classifies_shells_as_prohibited() -> None:
    manifest = _manifest("knowledge_base/tools/tool-image.cdx.json", "sha256:" + "c" * 64)

    inventory = _module().build_inventory_document(
        manifest=manifest,
        sbom=_sbom(),
        executable_paths=["/usr/bin/nmap", "/usr/bin/bash"],
        package_versions={"bash": "5.3", "nmap": "7.99"},
        ownership={"/usr/bin/bash": "bash", "/usr/bin/nmap": "nmap"},
        digests={"/usr/bin/bash": "b" * 64, "/usr/bin/nmap": "d" * 64},
    )

    assert inventory["image"] == manifest["image"]
    assert inventory["sbom"]["sha256"] == "sha256:" + "c" * 64
    assert inventory["executable_count"] == 2
    assert [item["path"] for item in inventory["executables"]] == [
        "/usr/bin/bash",
        "/usr/bin/nmap",
    ]
    assert inventory["executables"][0]["disposition"] == "prohibited"
    nmap = inventory["executables"][1]
    assert nmap == {
        "package": "nmap",
        "path": "/usr/bin/nmap",
        "version": "7.99",
        "digest": "sha256:" + "d" * 64,
        "license": ["GPL-2.0-only"],
        "capabilities": ["network_read"],
        "interaction_mode": "batch",
        "network_need": "authorized_target",
        "side_effect_class": "network_probe",
        "disposition": "controlled",
        "atomic_action_id": "aa_nmap_port_scan",
        "adapter": "nmap",
        "parser_fixture": "tests/fixtures/tool_outputs/nmap.xml",
        "risk_class": "active_read",
        "output_limit_bytes": 1048576,
        "scope_type": "host",
    }


def test_build_inventory_rejects_duplicate_or_unmapped_executables() -> None:
    kwargs = {
        "manifest": _manifest("sbom.json", "sha256:" + "c" * 64),
        "sbom": _sbom(),
        "package_versions": {"nmap": "7.99"},
        "ownership": {"/usr/bin/nmap": "nmap"},
        "digests": {"/usr/bin/nmap": "a" * 64},
    }

    with pytest.raises(ValueError, match="duplicate executable path"):
        _module().build_inventory_document(
            executable_paths=["/usr/bin/nmap", "/usr/bin/nmap"],
            **kwargs,
        )

    with pytest.raises(ValueError, match="package ownership"):
        _module().build_inventory_document(
            executable_paths=["/usr/local/bin/unowned"],
            **kwargs,
        )


def test_validate_inventory_requires_registered_adapter_and_existing_fixture(
    tmp_path: Path,
) -> None:
    inventory = _module().build_inventory_document(
        manifest=_manifest("sbom.json", "sha256:" + "c" * 64),
        sbom=_sbom(),
        executable_paths=["/usr/bin/nmap"],
        package_versions={"nmap": "7.99"},
        ownership={"/usr/bin/nmap": "nmap"},
        digests={"/usr/bin/nmap": "a" * 64},
    )
    fixture = tmp_path / "tests" / "fixtures" / "tool_outputs" / "nmap.xml"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("<nmaprun/>", encoding="utf-8")

    _module().validate_inventory_document(
        inventory,
        registered_adapter_ids={"nmap"},
        registered_atomic_action_ids={"aa_nmap_port_scan"},
        project_root=tmp_path,
    )

    with pytest.raises(ValueError, match="registered adapter"):
        _module().validate_inventory_document(
            inventory,
            registered_adapter_ids=set(),
            registered_atomic_action_ids={"aa_nmap_port_scan"},
            project_root=tmp_path,
        )
    with pytest.raises(ValueError, match="registered Atomic Action"):
        _module().validate_inventory_document(
            inventory,
            registered_adapter_ids={"nmap"},
            registered_atomic_action_ids=set(),
            project_root=tmp_path,
        )
    fixture.unlink()
    with pytest.raises(ValueError, match="parser fixture"):
        _module().validate_inventory_document(
            inventory,
            registered_adapter_ids={"nmap"},
            registered_atomic_action_ids={"aa_nmap_port_scan"},
            project_root=tmp_path,
        )


def test_executable_discovery_prunes_usrmerge_directory_aliases() -> None:
    image = "xuanjipt-tools@sha256:" + "a" * 64

    command = _module().build_executable_discovery_command(image)

    assert command == (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--platform",
        "linux/amd64",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "128",
        "--memory",
        "256m",
        "--cpus",
        "1.0",
        "--user",
        "0:0",
        "--entrypoint",
        "/usr/bin/find",
        image,
        "-L",
        "/",
        "-xdev",
        "(",
        "-path",
        "/bin",
        "-o",
        "-path",
        "/sbin",
        "-o",
        "-path",
        "/lib",
        "-o",
        "-path",
        "/lib64",
        ")",
        "-prune",
        "-o",
        "-type",
        "f",
        "-perm",
        "/111",
        "-print0",
    )
    assert "-L" in command
    assert "sh" not in command
    assert "-c" not in command


def test_inventory_probe_parsers_reject_duplicate_or_incomplete_results() -> None:
    assert _module().parse_executable_paths(b"/usr/bin/file\0/usr/bin/nmap\0") == (
        "/usr/bin/file",
        "/usr/bin/nmap",
    )
    with pytest.raises(ValueError, match="duplicate executable path"):
        _module().parse_executable_paths(b"/usr/bin/file\0/usr/bin/file\0")

    ownership = _module().parse_dpkg_ownership(
        "nmap: /usr/bin/nmap\nlibc6:amd64: /usr/lib/x86_64-linux-gnu/libc.so.6\n"
    )
    assert ownership == {
        "/usr/bin/nmap": "nmap",
        "/usr/lib/x86_64-linux-gnu/libc.so.6": "libc6",
    }
    assert _module().parse_sha256s(
        ("a" * 64) + "  /usr/bin/file\n" + ("b" * 64) + "  /usr/bin/nmap\n"
    ) == {
        "/usr/bin/file": "sha256:" + "a" * 64,
        "/usr/bin/nmap": "sha256:" + "b" * 64,
    }


def test_inventory_probe_records_image_owned_policy_helper(monkeypatch) -> None:
    module = _module()
    image = "xuanjipt-tools@sha256:" + "a" * 64

    def fake_run_probe(command, *, allowed_returncodes=None):
        entrypoint = command[command.index("--entrypoint") + 1]
        if entrypoint == "/usr/bin/find":
            stdout = b"/usr/sbin/policy-rc.d\0"
            returncode = 0
        elif entrypoint == "/usr/bin/dpkg-query" and "-W" in command:
            stdout = b"nmap\t7.99\n"
            returncode = 0
        elif entrypoint == "/usr/bin/dpkg-query":
            stdout = b""
            returncode = 1
        else:
            stdout = ("a" * 64 + "  /usr/sbin/policy-rc.d\n").encode()
            returncode = 0
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=b"")

    monkeypatch.setattr(module, "_run_probe", fake_run_probe)

    _, package_versions, ownership, _ = module.probe_image_inventory(image)

    assert ownership["/usr/sbin/policy-rc.d"] == "xuanjipt-tool-image"
    assert package_versions["xuanjipt-tool-image"] == image


def test_inventory_probe_derives_maintainer_script_package(monkeypatch) -> None:
    module = _module()
    image = "xuanjipt-tools@sha256:" + "a" * 64

    def fake_run_probe(command, *, allowed_returncodes=None):
        entrypoint = command[command.index("--entrypoint") + 1]
        if entrypoint == "/usr/bin/find":
            stdout = b"/var/lib/dpkg/info/apt.postinst\0"
        elif entrypoint == "/usr/bin/dpkg-query" and "-W" in command:
            stdout = b"apt\t3.2.0+kali1\n"
        elif entrypoint == "/usr/bin/dpkg-query":
            stdout = b""
        else:
            stdout = ("a" * 64 + "  /var/lib/dpkg/info/apt.postinst\n").encode()
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(module, "_run_probe", fake_run_probe)

    _, _, ownership, _ = module.probe_image_inventory(image)

    assert ownership["/var/lib/dpkg/info/apt.postinst"] == "apt"


def test_inventory_probe_resolves_unowned_symlink_to_packaged_target(
    monkeypatch,
) -> None:
    module = _module()
    image = "xuanjipt-tools@sha256:" + "a" * 64

    def fake_run_probe(command, *, allowed_returncodes=None):
        entrypoint = command[command.index("--entrypoint") + 1]
        if entrypoint == "/usr/bin/find":
            stdout = b"/usr/bin/awk\0"
            returncode = 0
        elif entrypoint == "/usr/bin/dpkg-query" and "-W" in command:
            stdout = b"mawk\t1.3.4\n"
            returncode = 0
        elif entrypoint == "/usr/bin/dpkg-query" and "/usr/bin/mawk" in command:
            stdout = b"mawk: /usr/bin/mawk\n"
            returncode = 0
        elif entrypoint == "/usr/bin/dpkg-query":
            stdout = b""
            returncode = 1
        elif entrypoint == "/usr/bin/readlink":
            stdout = b"/usr/bin/mawk\0"
            returncode = 0
        else:
            stdout = ("a" * 64 + "  /usr/bin/awk\n").encode()
            returncode = 0
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=b"")

    monkeypatch.setattr(module, "_run_probe", fake_run_probe)

    _, _, ownership, _ = module.probe_image_inventory(image)

    assert ownership["/usr/bin/awk"] == "mawk"
