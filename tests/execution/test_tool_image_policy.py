from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pytest

from knowledge_base.loaders import load_yaml
from tool_library.tool_image import (
    PinnedImageReference,
    RuntimeImagePolicy,
    ToolImageDefinition,
    ToolImageManifest,
    ToolVersionLock,
    build_tool_image_command,
    built_image_reference,
    declared_executable_command,
    inspect_tool_image_command,
    inspect_unpinned_tool_image_command,
    main,
    pull_tool_image_command,
    query_installed_packages_command,
    verification_main,
    validate_disabled_development_verification,
    verify_inspected_image,
    verify_tool_image_supply_chain,
)
from tool_library.tool_image_release import ToolImageBuildDefinition
from tool_library.backends.docker_engine import DockerSdkEngine


DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
PINNED_IMAGE = f"registry.example/xuanji-tools@sha256:{DIGEST_A}"
REQUIRED_LABEL = "io.xuanjipt.tool-image=true"
LOCAL_TAG = "xuanjipt-tools:task17-prerequisite"
LOCAL_PINNED_IMAGE = f"xuanjipt-tools@sha256:{DIGEST_A}"


def test_pinned_image_reference_public_contract_is_preserved() -> None:
    reference = PinnedImageReference.parse(PINNED_IMAGE)

    assert reference.image == PINNED_IMAGE
    assert reference.name == "registry.example/xuanji-tools"
    assert reference.digest == f"sha256:{DIGEST_A}"


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def _supply_chain_fixture(tmp_path: Path) -> tuple[Path, dict, dict]:
    lock_payload = {
        "schema_version": "tool-versions.v1",
        "debian_snapshot": "20260713T000000Z",
        "base_image": f"debian:bookworm-slim@sha256:{DIGEST_B}",
        "packages": {
            "binutils": "2.40-2",
            "ca-certificates": "20230311+deb12u1",
            "file": "1:5.44-3",
            "nmap": "7.93+dfsg1-1",
        },
    }
    lock_path = tmp_path / "docker" / "tools" / "tool-versions.lock"
    _write_json(lock_path, lock_payload)
    lock_digest = sha256(lock_path.read_bytes()).hexdigest()
    sbom_payload = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "components": [
            {"type": "library", "name": name, "version": version}
            for name, version in lock_payload["packages"].items()
        ],
    }
    sbom_path = tmp_path / "knowledge_base" / "tools" / "tool-image.cdx.json"
    _write_json(sbom_path, sbom_payload)
    sbom_digest = sha256(sbom_path.read_bytes()).hexdigest()
    manifest_payload = {
        "schema_version": "tool-image-manifest.v1",
        "image": LOCAL_PINNED_IMAGE,
        "base_image": lock_payload["base_image"],
        "debian_snapshot": lock_payload["debian_snapshot"],
        "lock": {
            "path": "docker/tools/tool-versions.lock",
            "sha256": f"sha256:{lock_digest}",
        },
        "packages": lock_payload["packages"],
        "runtime": {"uid": 65532, "gid": 65532, "user": "65532:65532"},
        "required_labels": {
            "io.xuanjipt.tool-image": "true",
            "io.xuanjipt.base-image": lock_payload["base_image"],
            "io.xuanjipt.debian-snapshot": lock_payload["debian_snapshot"],
            "io.xuanjipt.tool-lock-sha256": f"sha256:{lock_digest}",
        },
        "declared_executables": [
            {"package": "file", "path": "/usr/bin/file"},
            {"package": "binutils", "path": "/usr/bin/strings"},
            {"package": "nmap", "path": "/usr/bin/nmap"},
        ],
        "sbom": {
            "format": "CycloneDX",
            "path": "knowledge_base/tools/tool-image.cdx.json",
            "sha256": f"sha256:{sbom_digest}",
        },
        "vulnerability_scan": {
            "scanner": "docker-scout/1.24.0",
            "status": "blocked_authentication",
            "critical": None,
            "high": None,
        },
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": "repository-maintainer",
            "approved_at": "2026-08-03T00:00:00Z",
            "signature": "",
            "rotation_predecessor": "",
        },
    }
    manifest_path = tmp_path / "docker" / "tools" / "image-policy.json"
    _write_json(manifest_path, manifest_payload)
    return manifest_path, manifest_payload, lock_payload


def _kali_supply_chain_fixture(tmp_path: Path) -> tuple[Path, dict, dict]:
    image = f"xuanjipt-tools@sha256:{DIGEST_A}"
    base_image = f"kalilinux/kali-rolling@sha256:{DIGEST_B}"
    packages = {
        "binutils": "2.46.90.20260712-1",
        "ca-certificates": "20260601",
        "file": "1:5.47-4",
        "nmap": "7.99+dfsg-1kali1",
    }
    captured_inventory_path = (
        tmp_path / "docker" / "tools" / "captured-packages.tsv"
    )
    captured_inventory_path.parent.mkdir(parents=True, exist_ok=True)
    captured_inventory_path.write_text(
        "".join(f"{name}\t{version}\n" for name, version in packages.items()),
        encoding="utf-8",
    )
    lock_payload = {
        "schema_version": "tool-versions.v2",
        "distribution": "kali",
        "base_image": base_image,
        "platform": "linux/amd64",
        "repository": {
            "mode": "local_bundle",
            "path": "docker/tools/kali-package-bundle",
            "bundle_sha256": f"sha256:{'c' * 64}",
            "suite": "kali-rolling",
        },
        "packages": packages,
        "runtime_user": "65532:65532",
        "installed_packages": {
            "path": "docker/tools/captured-packages.tsv",
            "sha256": (
                f"sha256:{sha256(captured_inventory_path.read_bytes()).hexdigest()}"
            ),
        },
    }
    lock_path = tmp_path / "docker" / "tools" / "kali-tool-versions.lock"
    _write_json(lock_path, lock_payload)

    definition_path = tmp_path / "docker" / "tools" / "build-definition.json"
    _write_json(
        definition_path,
        {
            "schema_version": "tool-image-build.v2",
            "base_image": base_image,
            "platform": "linux/amd64",
            "packages": packages,
            "required_labels": {
                "io.xuanjipt.tool-image": "true",
                "io.xuanjipt.base-image": base_image,
                "io.xuanjipt.distribution": "kali",
                "io.xuanjipt.platform": "linux/amd64",
            },
        },
    )
    reproducibility_path = tmp_path / "outputs" / "tool-image" / "repro.json"
    _write_json(
        reproducibility_path,
        {
            "schema_version": "kali-local-reproducibility.v1",
            "base_image": base_image,
            "reproducible": True,
            "first": {"image": image},
            "second": {"image": image},
            "runtime_user": "65532:65532",
            "tool_lock_sha256": (
                f"sha256:{sha256(lock_path.read_bytes()).hexdigest()}"
            ),
            "kali_package_bundle_sha256": lock_payload["repository"][
                "bundle_sha256"
            ],
        },
    )

    inventory_payload = {
        "schema_version": "tool-image-packages.v1",
        "image": image,
        "platform": "linux/amd64",
        "package_count": len(packages),
        "packages": packages,
    }
    inventory_path = (
        tmp_path / "knowledge_base" / "tools" / "tool-image.packages.json"
    )
    _write_json(inventory_path, inventory_payload)

    sbom_payload = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "metadata": {
            "component": {
                "name": "xuanjipt-tools",
                "version": f"sha256:{DIGEST_A}",
                "properties": [
                    {
                        "name": "syft:image:metadata:repoDigests",
                        "value": json.dumps([image]),
                    }
                ],
            }
        },
        "components": [
            {"type": "library", "name": name, "version": version}
            for name, version in packages.items()
        ],
    }
    sbom_path = tmp_path / "knowledge_base" / "tools" / "tool-image.cdx.json"
    _write_json(sbom_path, sbom_payload)

    scan_payload = {
        "descriptor": {"name": "grype", "version": "0.116.1"},
        "source": {"type": "image", "target": {"userInput": image}},
        "matches": [],
    }
    scan_path = tmp_path / "knowledge_base" / "tools" / "tool-image.grype.json"
    _write_json(scan_path, scan_payload)

    manifest_payload = {
        "schema_version": "tool-image-manifest.v2",
        "distribution": "kali",
        "platform": "linux/amd64",
        "image": image,
        "base_image": base_image,
        "build_definition": {
            "path": "docker/tools/build-definition.json",
            "sha256": (
                f"sha256:{sha256(definition_path.read_bytes()).hexdigest()}"
            ),
        },
        "reproducibility": {
            "path": "outputs/tool-image/repro.json",
            "sha256": (
                f"sha256:{sha256(reproducibility_path.read_bytes()).hexdigest()}"
            ),
        },
        "lock": {
            "path": "docker/tools/kali-tool-versions.lock",
            "sha256": f"sha256:{sha256(lock_path.read_bytes()).hexdigest()}",
        },
        "packages": packages,
        "package_inventory": {
            "path": "knowledge_base/tools/tool-image.packages.json",
            "sha256": f"sha256:{sha256(inventory_path.read_bytes()).hexdigest()}",
            "package_count": len(packages),
        },
        "runtime": {"uid": 65532, "gid": 65532, "user": "65532:65532"},
        "required_labels": {
            "io.xuanjipt.tool-image": "true",
            "io.xuanjipt.base-image": base_image,
            "io.xuanjipt.distribution": "kali",
            "io.xuanjipt.platform": "linux/amd64",
        },
        "declared_executables": [
            {"package": "file", "path": "/usr/bin/file"},
            {"package": "binutils", "path": "/usr/bin/strings"},
            {"package": "nmap", "path": "/usr/bin/nmap"},
        ],
        "sbom": {
            "format": "CycloneDX",
            "path": "knowledge_base/tools/tool-image.cdx.json",
            "sha256": f"sha256:{sha256(sbom_path.read_bytes()).hexdigest()}",
        },
        "vulnerability_scan": {
            "scanner": "grype/0.116.1",
            "status": "passed",
            "path": "knowledge_base/tools/tool-image.grype.json",
            "sha256": f"sha256:{sha256(scan_path.read_bytes()).hexdigest()}",
            "critical": 0,
            "high": 0,
            "medium": 0,
            "low": 0,
            "negligible": 0,
            "unknown": 0,
        },
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": "repository-maintainer",
            "approved_at": "2026-08-04T00:00:00Z",
            "signature": "",
            "rotation_predecessor": "",
        },
    }
    manifest_path = tmp_path / "docker" / "tools" / "image-policy.json"
    _write_json(manifest_path, manifest_payload)
    return manifest_path, manifest_payload, lock_payload


def test_kali_manifest_binds_v2_lock_inventory_and_image_targets(tmp_path) -> None:
    manifest_path, _, lock_payload = _kali_supply_chain_fixture(tmp_path)

    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)

    assert manifest.schema_version == "tool-image-manifest.v2"
    assert manifest.distribution == "kali"
    assert manifest.platform == "linux/amd64"
    assert manifest.packages == lock_payload["packages"]
    assert manifest.package_inventory_count == len(lock_payload["packages"])
    assert manifest.production_approved is False


def test_kali_manifest_rejects_changed_reproducibility_evidence(tmp_path) -> None:
    manifest_path, payload, _ = _kali_supply_chain_fixture(tmp_path)
    reproducibility_path = tmp_path / payload["reproducibility"]["path"]
    reproducibility_path.write_text("changed", encoding="utf-8")

    with pytest.raises(ValueError, match="reproducibility digest"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)


def test_tool_version_lock_requires_snapshot_and_exact_versions(tmp_path) -> None:
    manifest_path, _, lock_payload = _supply_chain_fixture(tmp_path)
    lock_path = manifest_path.with_name("tool-versions.lock")

    lock = ToolVersionLock.load(lock_path)

    assert lock.debian_snapshot == "20260713T000000Z"
    assert lock.packages == lock_payload["packages"]

    for invalid_version in ("", "latest", "2.40-*", ">=2.40"):
        invalid = {**lock_payload, "packages": {"binutils": invalid_version}}
        _write_json(lock_path, invalid)
        with pytest.raises(ValueError, match="exact package version"):
            ToolVersionLock.load(lock_path)


def test_manifest_binds_lock_sbom_and_declared_executables(tmp_path) -> None:
    manifest_path, payload, lock_payload = _supply_chain_fixture(tmp_path)

    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)

    assert manifest.image == LOCAL_PINNED_IMAGE
    assert manifest.base_image == lock_payload["base_image"]
    assert manifest.packages == lock_payload["packages"]
    assert manifest.runtime_user == "65532:65532"
    assert manifest.approval_scope == "development"

    payload["declared_executables"].append(
        {"package": "undeclared-package", "path": "/usr/bin/unknown"}
    )
    _write_json(manifest_path, payload)
    with pytest.raises(ValueError, match="locked package"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)


def test_manifest_rejects_sbom_digest_mismatch_and_missing_component(tmp_path) -> None:
    manifest_path, payload, _ = _supply_chain_fixture(tmp_path)
    sbom_path = tmp_path / payload["sbom"]["path"]

    payload["sbom"]["sha256"] = f"sha256:{DIGEST_B}"
    _write_json(manifest_path, payload)
    with pytest.raises(ValueError, match="SBOM digest"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)

    sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    sbom["components"] = [
        component
        for component in sbom["components"]
        if component["name"] != "nmap"
    ]
    _write_json(sbom_path, sbom)
    payload["sbom"]["sha256"] = f"sha256:{sha256(sbom_path.read_bytes()).hexdigest()}"
    _write_json(manifest_path, payload)
    with pytest.raises(ValueError, match="locked packages"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)


def test_supply_chain_verification_matches_policy_image_and_inspection(tmp_path) -> None:
    manifest_path, payload, lock_payload = _supply_chain_fixture(tmp_path)
    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)
    policy = {
        "container": {
            "enabled": False,
            "image": LOCAL_PINNED_IMAGE,
            "pull_policy": "never",
            "user": "65532:65532",
            "required_image_label": REQUIRED_LABEL,
            "enabled_tools": [],
        }
    }
    inspected = {
        "RepoDigests": [LOCAL_PINNED_IMAGE],
        "Config": {
            "User": "65532:65532",
            "Labels": payload["required_labels"],
        },
    }

    verified = verify_tool_image_supply_chain(
        policy,
        manifest,
        inspected,
        installed_packages=lock_payload["packages"],
        executable_paths={"/usr/bin/file", "/usr/bin/strings", "/usr/bin/nmap"},
    )

    assert verified.image == LOCAL_PINNED_IMAGE
    assert verified.production_approved is False

    with pytest.raises(ValueError, match="policy image"):
        verify_tool_image_supply_chain(
            {**policy, "container": {**policy["container"], "image": PINNED_IMAGE}},
            manifest,
            inspected,
            installed_packages=lock_payload["packages"],
            executable_paths={"/usr/bin/file", "/usr/bin/strings", "/usr/bin/nmap"},
        )


def test_production_approval_requires_scan_and_signature(tmp_path) -> None:
    manifest_path, payload, _ = _supply_chain_fixture(tmp_path)
    payload["approval"]["scope"] = "production"
    _write_json(manifest_path, payload)

    with pytest.raises(ValueError, match="vulnerability scan"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)


def test_manifest_binds_completed_vulnerability_report_to_image(tmp_path) -> None:
    manifest_path, payload, _ = _supply_chain_fixture(tmp_path)
    report_path = (
        tmp_path / "knowledge_base" / "tools" / "tool-image.grype.json"
    )
    report = {
        "descriptor": {"name": "grype", "version": "0.116.1"},
        "source": {
            "type": "image",
            "target": {"userInput": LOCAL_PINNED_IMAGE},
        },
        "matches": [
            {"vulnerability": {"id": "CVE-TEST", "severity": "High"}}
        ],
    }
    _write_json(report_path, report)
    payload["vulnerability_scan"] = {
        "scanner": "grype/0.116.1",
        "status": "completed_with_findings",
        "path": "knowledge_base/tools/tool-image.grype.json",
        "sha256": f"sha256:{sha256(report_path.read_bytes()).hexdigest()}",
        "critical": 0,
        "high": 1,
        "medium": 0,
        "low": 0,
        "negligible": 0,
        "unknown": 0,
    }
    _write_json(manifest_path, payload)

    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)
    assert manifest.vulnerability_scan["high"] == 1

    report["source"]["target"]["userInput"] = PINNED_IMAGE
    _write_json(report_path, report)
    payload["vulnerability_scan"]["sha256"] = (
        f"sha256:{sha256(report_path.read_bytes()).hexdigest()}"
    )
    _write_json(manifest_path, payload)
    with pytest.raises(ValueError, match="scan target"):
        ToolImageManifest.load(manifest_path, project_root=tmp_path)



@pytest.mark.parametrize(
    ("image", "match"),
    [
        ("", "image"),
        ("registry.example/xuanji-tools:latest", "digest"),
        ("registry.example/xuanji-tools@sha256:test", "digest"),
    ],
)
def test_runtime_policy_rejects_missing_or_tag_only_images(image, match) -> None:
    with pytest.raises(ValueError, match=match):
        RuntimeImagePolicy.from_mapping(
            {
                "image": image,
                "pull_policy": "never",
                "user": "65532:65532",
                "required_image_label": REQUIRED_LABEL,
            }
        )


def test_runtime_policy_requires_never_pull_and_non_root_user() -> None:
    with pytest.raises(ValueError, match="pull_policy"):
        RuntimeImagePolicy.from_mapping(
            {
                "image": PINNED_IMAGE,
                "pull_policy": "missing",
                "user": "65532:65532",
                "required_image_label": REQUIRED_LABEL,
            }
        )
    with pytest.raises(ValueError, match="non-root"):
        RuntimeImagePolicy.from_mapping(
            {
                "image": PINNED_IMAGE,
                "pull_policy": "never",
                "user": "root",
                "required_image_label": REQUIRED_LABEL,
            }
        )


def test_inspected_image_must_match_digest_label_and_non_root_user() -> None:
    verified = verify_inspected_image(
        PINNED_IMAGE,
        {
            "RepoDigests": [PINNED_IMAGE],
            "Config": {
                "User": "65532:65532",
                "Labels": {"io.xuanjipt.tool-image": "true"},
            },
        },
        required_label=REQUIRED_LABEL,
        require_non_root=True,
    )
    assert verified.image == PINNED_IMAGE
    assert verified.digest == f"sha256:{DIGEST_A}"
    assert verified.runtime_user == "65532:65532"

    with pytest.raises(ValueError, match="digest mismatch"):
        verify_inspected_image(
            PINNED_IMAGE,
            {
                "RepoDigests": [
                    f"registry.example/xuanji-tools@sha256:{DIGEST_B}"
                ],
                "Config": {
                    "User": "65532:65532",
                    "Labels": {"io.xuanjipt.tool-image": "true"},
                },
            },
            required_label=REQUIRED_LABEL,
            require_non_root=True,
        )
    with pytest.raises(ValueError, match="non-root"):
        verify_inspected_image(
            PINNED_IMAGE,
            {
                "RepoDigests": [PINNED_IMAGE],
                "Config": {
                    "User": "root",
                    "Labels": {"io.xuanjipt.tool-image": "true"},
                },
            },
            required_label=REQUIRED_LABEL,
            require_non_root=True,
        )
    with pytest.raises(ValueError, match="required image label"):
        verify_inspected_image(
            PINNED_IMAGE,
            {
                "RepoDigests": [PINNED_IMAGE],
                "Config": {"User": "65532:65532", "Labels": {}},
            },
            required_label=REQUIRED_LABEL,
            require_non_root=True,
        )


class _FakeImage:
    def __init__(self, attrs) -> None:
        self.attrs = attrs


class _FakeImages:
    def __init__(self, image) -> None:
        self.image = image
        self.get_calls = []
        self.pull_calls = []

    def get(self, image_ref):
        self.get_calls.append(image_ref)
        return self.image

    def pull(self, image_ref):
        self.pull_calls.append(image_ref)
        raise AssertionError("runtime verification must never pull")


class _FakeDockerClient:
    def __init__(self, image) -> None:
        self.images = _FakeImages(image)


def test_sdk_runtime_verification_reads_local_image_without_pulling() -> None:
    client = _FakeDockerClient(
        _FakeImage(
            {
                "RepoDigests": [PINNED_IMAGE],
                "Config": {
                    "User": "65532:65532",
                    "Labels": {"io.xuanjipt.tool-image": "true"},
                },
            }
        )
    )
    engine = DockerSdkEngine(client=client)

    verified = engine.verify_image(
        PINNED_IMAGE,
        required_label=REQUIRED_LABEL,
        require_non_root=True,
    )

    assert verified.digest == f"sha256:{DIGEST_A}"
    assert client.images.get_calls == [PINNED_IMAGE]
    assert client.images.pull_calls == []


def test_checked_in_definition_and_commands_are_digest_bound() -> None:
    project_root = Path(__file__).resolve().parents[2]
    definition_path = project_root / "docker" / "tools" / "build-definition.json"
    lock_path = project_root / "docker" / "tools" / "kali-tool-versions.lock"
    manifest_path = project_root / "docker" / "tools" / "image-policy.json"
    definition = ToolImageBuildDefinition.load(
        definition_path,
        project_root=project_root,
    )
    lock = ToolVersionLock.load(lock_path, project_root=project_root)
    manifest = ToolImageManifest.load(manifest_path, project_root=project_root)

    assert definition.base_image.startswith("kalilinux/kali-rolling@sha256:")
    assert definition.platform == lock.platform == manifest.platform
    assert definition.packages == lock.packages
    assert manifest.base_image == lock.base_image
    assert definition.runtime_user == "65532:65532"
    assert definition.required_labels["io.xuanjipt.tool-image"] == "true"
    assert manifest.lock_digest == f"sha256:{sha256(lock_path.read_bytes()).hexdigest()}"
    assert pull_tool_image_command(PINNED_IMAGE) == (
        "docker",
        "image",
        "pull",
        PINNED_IMAGE,
    )
    assert inspect_tool_image_command(PINNED_IMAGE) == (
        "docker",
        "image",
        "inspect",
        PINNED_IMAGE,
    )


def test_built_image_reference_uses_matching_repository_digest() -> None:
    attributes = {
        "Id": f"sha256:{DIGEST_B}",
        "RepoTags": [LOCAL_TAG],
        "RepoDigests": [
            f"other-tools@sha256:{DIGEST_B}",
            LOCAL_PINNED_IMAGE,
        ],
        "Config": {
            "User": "65532:65532",
            "Labels": {"io.xuanjipt.tool-image": "true"},
        },
    }

    assert built_image_reference(LOCAL_TAG, attributes) == LOCAL_PINNED_IMAGE
    assert inspect_unpinned_tool_image_command(LOCAL_TAG) == (
        "docker",
        "image",
        "inspect",
        LOCAL_TAG,
    )

    with pytest.raises(ValueError, match="repository digest"):
        built_image_reference(
            LOCAL_TAG,
            {**attributes, "RepoDigests": []},
        )


def test_build_command_outputs_verified_immutable_reference(
    monkeypatch,
    capsys,
) -> None:
    project_root = Path(__file__).resolve().parents[2]
    definition_path = project_root / "docker" / "tools" / "image-policy.json"
    attributes = {
        "Id": f"sha256:{DIGEST_B}",
        "RepoTags": [LOCAL_TAG],
        "RepoDigests": [LOCAL_PINNED_IMAGE],
        "Config": {
            "User": "65532:65532",
            "Labels": {"io.xuanjipt.tool-image": "true"},
        },
    }
    calls = []

    def run(command, **kwargs):
        calls.append((tuple(command), dict(kwargs)))
        if tuple(command) == inspect_unpinned_tool_image_command(LOCAL_TAG):
            return type(
                "Completed",
                (),
                {"stdout": json.dumps([attributes])},
            )()
        return type("Completed", (), {"stdout": ""})()

    monkeypatch.setattr("tool_library.tool_image.subprocess.run", run)

    assert main(
        [
            "--definition",
            str(definition_path),
            "build",
            "--tag",
            LOCAL_TAG,
        ]
    ) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "digest": f"sha256:{DIGEST_A}",
        "image": LOCAL_PINNED_IMAGE,
        "required_label": REQUIRED_LABEL,
        "runtime_user": "65532:65532",
        "tag": LOCAL_TAG,
        "verified": True,
    }
    assert calls[0][0][0:2] == ("docker", "build")
    assert calls[1] == (
        inspect_unpinned_tool_image_command(LOCAL_TAG),
        {"check": True, "capture_output": True, "text": True},
    )


def test_default_policy_keeps_every_real_container_capability_disabled() -> None:
    policy = load_yaml("knowledge_base/policies/execution_policy.yaml")
    project_root = Path(__file__).resolve().parents[2]
    manifest = ToolImageManifest.load(
        project_root / "docker" / "tools" / "image-policy.json",
        project_root=project_root,
    )

    assert policy["real_execution"] == {
        "real_adapters_enabled": False,
        "enabled_real_tools": [],
    }
    assert policy["container"]["enabled"] is False
    assert policy["container"]["image"] == manifest.image
    assert policy["container"]["pull_policy"] == "never"
    assert policy["container"]["enabled_tools"] == []
    assert policy["capability_routing"]["backends"]["docker_flow"] == {
        "enabled": False,
        "capabilities": [],
    }


def test_image_definition_is_valid_json_without_runtime_generated_state() -> None:
    project_root = Path(__file__).resolve().parents[2]
    path = project_root / "docker" / "tools" / "image-policy.json"
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["schema_version"] == "tool-image-manifest.v2"
    assert payload["distribution"] == "kali"
    assert payload["platform"] == "linux/amd64"
    assert payload["approval"]["scope"] == "development"
    assert "latest" not in payload["image"]


def test_disabled_development_verification_rejects_enabled_runtime() -> None:
    project_root = Path(__file__).resolve().parents[2]
    policy = load_yaml("knowledge_base/policies/execution_policy.yaml")
    manifest = ToolImageManifest.load(
        project_root / "docker" / "tools" / "image-policy.json",
        project_root=project_root,
    )

    validate_disabled_development_verification(
        policy,
        manifest,
        allow_disabled_development=True,
    )

    policy["container"]["enabled"] = True
    with pytest.raises(ValueError, match="disabled container"):
        validate_disabled_development_verification(
            policy,
            manifest,
            allow_disabled_development=True,
        )


def test_dockerfile_consumes_snapshot_and_exact_package_build_args() -> None:
    project_root = Path(__file__).resolve().parents[2]
    dockerfile = (project_root / "docker" / "tools" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    legacy_lock = json.loads(
        (project_root / "docker" / "tools" / "tool-versions.lock").read_text(
            encoding="utf-8"
        )
    )
    entrypoint = (
        project_root / "docker" / "tools" / "entrypoint.sh"
    ).read_text(encoding="utf-8")

    assert "snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}/" in dockerfile
    assert (
        "snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}/"
        in dockerfile
    )
    assert 'binutils="${BINUTILS_VERSION}"' in dockerfile
    assert 'ca-certificates="${CA_CERTIFICATES_VERSION}"' in dockerfile
    assert 'file="${FILE_VERSION}"' in dockerfile
    assert 'nmap="${NMAP_VERSION}"' in dockerfile
    assert 'io.xuanjipt.tool-lock-sha256="${TOOL_LOCK_SHA256}"' in dockerfile
    assert "apt-get upgrade" not in dockerfile
    assert "USER 65532:65532" in dockerfile
    assert 'ENTRYPOINT ["/usr/local/bin/xuanjipt-tool-entrypoint"]' in dockerfile
    assert 'exec "$@"' in entrypoint
    assert "sh -c" not in entrypoint
    assert "superseded Debian development prototype" in dockerfile
    assert legacy_lock["status"] == "superseded_by_kali_v2"


def test_supply_chain_verifier_has_a_standalone_entrypoint() -> None:
    project_root = Path(__file__).resolve().parents[2]
    script = project_root / "scripts" / "verify_tool_image.py"

    assert script.is_file()
    with pytest.raises(SystemExit) as exc_info:
        verification_main(["--help"])
    assert exc_info.value.code == 0


def test_supply_chain_probe_commands_never_pull(tmp_path) -> None:
    manifest_path, _, _ = _supply_chain_fixture(tmp_path)
    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)

    package_command = query_installed_packages_command(manifest)
    executable_command = declared_executable_command(manifest, "/usr/bin/file")

    assert package_command[:6] == (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
    )
    assert executable_command[:6] == package_command[:6]
