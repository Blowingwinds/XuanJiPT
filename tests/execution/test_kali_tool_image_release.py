from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from knowledge_base.loaders import load_yaml
from scripts.manage_tool_image import main as manage_tool_image_main
from tool_library.tool_image import ToolImageManifest
from tool_library.tool_image_release import (
    BaseImageApproval,
    KaliRepositorySnapshot,
    ToolImageBuildDefinition,
    base_candidate_scan_command,
    candidate_pull_command,
    publish_base,
    verify_base_signature,
    approve_base,
    lock_packages,
    bundle_tree_sha256,
    image_package_inventory_command,
    image_sbom_command,
    image_vulnerability_scan_command,
    generate_local_evidence,
    parse_dpkg_inventory,
    apply_local_image_cleanup,
    plan_local_image_cleanup,
    stable_reproducibility_tags,
    validate_local_package_bundle,
    resolve_base_candidate,
)


KALI_DIGEST = "a" * 64
PUBLISHED_DIGEST = "b" * 64
INSPECTION_DIGEST = "c" * 64
APPROVAL_FILE_DIGEST = "d" * 64
LOCAL_TOOL_IMAGE = f"xuanjipt-tools@sha256:{'e' * 64}"
BASE_IMAGE = f"kalilinux/kali-rolling@sha256:{'a' * 64}"


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def test_local_evidence_commands_target_one_immutable_image(
    tmp_path: Path,
) -> None:
    sbom_path = tmp_path / "tool-image.cdx.json"
    scan_path = tmp_path / "tool-image.grype.json"

    assert image_sbom_command(LOCAL_TOOL_IMAGE, sbom_path) == (
        "docker",
        "scout",
        "sbom",
        f"local://{LOCAL_TOOL_IMAGE}",
        "--format",
        "cyclonedx",
        "--output",
        str(sbom_path),
    )
    assert image_vulnerability_scan_command(LOCAL_TOOL_IMAGE, scan_path) == (
        "grype",
        f"docker:{LOCAL_TOOL_IMAGE}",
        "-o",
        "json",
        "--file",
        str(scan_path),
    )
    assert image_package_inventory_command(LOCAL_TOOL_IMAGE) == (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--entrypoint",
        "dpkg-query",
        LOCAL_TOOL_IMAGE,
        "-W",
        "-f=${Package}\\t${Version}\\n",
    )

    with pytest.raises(ValueError, match="digest"):
        image_sbom_command("xuanjipt-tools:latest", sbom_path)


def test_dpkg_inventory_is_sorted_and_rejects_ambiguous_records() -> None:
    assert parse_dpkg_inventory("nmap\t7.99\nfile\t1:5.47-4\n") == {
        "file": "1:5.47-4",
        "nmap": "7.99",
    }

    with pytest.raises(ValueError, match="duplicate package"):
        parse_dpkg_inventory("nmap\t7.99\nnmap\t7.98\n")
    with pytest.raises(ValueError, match="invalid package record"):
        parse_dpkg_inventory("nmap=7.99\n")


def test_generate_evidence_cli_routes_the_local_checkpoint(monkeypatch) -> None:
    captured = {}

    def generate(**kwargs):
        captured.update(kwargs)
        return {"image": LOCAL_TOOL_IMAGE, "schema_version": "tool-image-manifest.v2"}

    monkeypatch.setattr(
        "tool_library.tool_image_release.generate_local_evidence", generate
    )

    assert manage_tool_image_main(
        [
            "generate-evidence",
            "--reproducibility",
            "outputs/tool-image/kali-local-reproducibility.json",
            "--build-definition",
            "docker/tools/build-definition.json",
            "--lock",
            "docker/tools/kali-tool-versions.lock",
            "--policy",
            "knowledge_base/policies/execution_policy.yaml",
            "--sbom",
            "knowledge_base/tools/tool-image.cdx.json",
            "--scan",
            "knowledge_base/tools/tool-image.grype.json",
            "--packages",
            "knowledge_base/tools/tool-image.packages.json",
            "--manifest",
            "docker/tools/image-policy.json",
            "--development-policy",
            "outputs/tool-image/development-execution-policy.yaml",
        ]
    ) == 0

    assert captured["reproducibility_path"] == Path(
        "outputs/tool-image/kali-local-reproducibility.json"
    )
    assert captured["lock_path"] == Path("docker/tools/kali-tool-versions.lock")
    assert captured["package_inventory_path"] == Path(
        "knowledge_base/tools/tool-image.packages.json"
    )


def _cleanup_manifest_fixture(tmp_path: Path) -> tuple[Path, Path]:
    manifest_path = tmp_path / "docker" / "tools" / "image-policy.json"
    reproducibility_path = tmp_path / "outputs" / "tool-image" / "repro.json"
    _write_json(
        manifest_path,
        {
            "schema_version": "tool-image-manifest.v2",
            "image": LOCAL_TOOL_IMAGE,
            "base_image": BASE_IMAGE,
        },
    )
    _write_json(
        reproducibility_path,
        {
            "schema_version": "kali-local-reproducibility.v1",
            "reproducible": True,
            "first": {
                "image": LOCAL_TOOL_IMAGE,
                "tag": "xuanjipt-tools:kali-repro-i",
            },
            "second": {
                "image": LOCAL_TOOL_IMAGE,
                "tag": "xuanjipt-tools:kali-repro-j",
            },
        },
    )
    return manifest_path, reproducibility_path


def test_stable_reproducibility_tags_are_fixed_and_repository_scoped() -> None:
    assert stable_reproducibility_tags("xuanjipt-tools") == (
        "xuanjipt-tools:kali-repro-a",
        "xuanjipt-tools:kali-repro-b",
    )
    with pytest.raises(ValueError, match="repository"):
        stable_reproducibility_tags("xuanjipt-tools:latest")


def test_cleanup_plan_protects_manifest_base_repro_and_same_repo_only(
    tmp_path: Path,
) -> None:
    manifest_path, reproducibility_path = _cleanup_manifest_fixture(tmp_path)
    refs = [
        {"Repository": "xuanjipt-tools", "Tag": "old", "Digest": "<none>"},
        {
            "Repository": "xuanjipt-tools",
            "Tag": "kali-repro-i",
            "Digest": "sha256:" + "e" * 64,
        },
        {
            "Repository": "xuanjipt-tools",
            "Tag": "evidence-bound",
            "Digest": "sha256:" + "e" * 64,
        },
        {"Repository": "other", "Tag": "old", "Digest": "<none>"},
        {"Repository": "xuanjipt-tools", "Tag": "kali-dev", "Digest": "<none>"},
    ]

    plan = plan_local_image_cleanup(
        manifest_path,
        reproducibility_path,
        refs,
    )

    assert plan.candidates == ("xuanjipt-tools:old",)
    assert "xuanjipt-tools:kali-repro-i" in plan.protected_refs
    assert "xuanjipt-tools:kali-repro-j" in plan.protected_refs
    assert "xuanjipt-tools:kali-dev" in plan.protected_refs
    assert LOCAL_TOOL_IMAGE in plan.protected_refs
    assert BASE_IMAGE in plan.protected_refs
    assert plan.reproducibility_tags == (
        "xuanjipt-tools:kali-repro-a",
        "xuanjipt-tools:kali-repro-b",
    )


def test_cleanup_dry_run_is_non_destructive_and_apply_removes_only_candidates(
    tmp_path: Path,
) -> None:
    manifest_path, reproducibility_path = _cleanup_manifest_fixture(tmp_path)
    plan = plan_local_image_cleanup(
        manifest_path,
        reproducibility_path,
        [
            {"Repository": "xuanjipt-tools", "Tag": "old", "Digest": "<none>"},
            {"Repository": "xuanjipt-tools", "Tag": "other", "Digest": "<none>"},
        ],
    )
    calls: list[tuple[str, ...]] = []

    def runner(command, **kwargs):
        calls.append(tuple(command))
        return SimpleNamespace(returncode=0, stdout="")

    dry_run = apply_local_image_cleanup(plan, apply=False, runner=runner)
    assert dry_run.applied is False
    assert dry_run.removed == ()
    assert calls == []

    applied = apply_local_image_cleanup(plan, apply=True, runner=runner)
    assert applied.applied is True
    assert applied.removed == plan.candidates
    assert calls == [
        ("docker", "image", "rm", "xuanjipt-tools:old"),
        ("docker", "image", "rm", "xuanjipt-tools:other"),
    ]


def test_cleanup_apply_refuses_protected_or_canonical_candidate(tmp_path: Path) -> None:
    manifest_path, reproducibility_path = _cleanup_manifest_fixture(tmp_path)
    plan = plan_local_image_cleanup(
        manifest_path,
        reproducibility_path,
        [
            {"Repository": "xuanjipt-tools", "Tag": "kali-dev", "Digest": "<none>"},
        ],
    )
    assert plan.candidates == ()

    forged = plan.__class__(
        repository=plan.repository,
        protected_refs=plan.protected_refs,
        protected_digests=plan.protected_digests,
        candidates=("xuanjipt-tools:kali-dev",),
        canonical_tag=plan.canonical_tag,
        reproducibility_tags=plan.reproducibility_tags,
    )
    with pytest.raises(ValueError, match="protected"):
        apply_local_image_cleanup(forged, apply=True, runner=lambda *args, **kwargs: None)


def test_cleanup_cli_dry_run_emits_json_without_image_removal(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    manifest_path, reproducibility_path = _cleanup_manifest_fixture(tmp_path)
    calls: list[tuple[str, ...]] = []

    def runner(command, **kwargs):
        normalized = tuple(command)
        calls.append(normalized)
        if normalized[:3] == ("docker", "image", "ls"):
            return SimpleNamespace(
                stdout=(
                    '{"Repository":"xuanjipt-tools","Tag":"old",'
                    '"Digest":"<none>"}\n'
                    '{"Repository":"other","Tag":"old",'
                    '"Digest":"<none>"}\n'
                )
            )
        raise AssertionError("dry-run must not remove an image")

    monkeypatch.setattr("scripts.manage_tool_image.subprocess.run", runner)
    assert manage_tool_image_main(
        [
            "cleanup-local",
            "--manifest",
            str(manifest_path),
            "--reproducibility",
            str(reproducibility_path),
        ]
    ) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["plan"]["candidates"] == ["xuanjipt-tools:old"]
    assert payload["result"]["applied"] is False
    assert payload["result"]["removed"] == []
    assert calls == [("docker", "image", "ls", "--format", "{{json .}}")]


def test_generate_local_evidence_binds_artifacts_and_keeps_policy_disabled(
    tmp_path: Path,
    monkeypatch,
) -> None:
    image = LOCAL_TOOL_IMAGE
    base_image = f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}"
    packages = {
        "binutils": "2.46.90.20260712-1",
        "ca-certificates": "20260601",
        "file": "1:5.47-4",
        "nmap": "7.99+dfsg-1kali1",
        "openssl": "3.6.3-1",
    }
    tools = tmp_path / "docker" / "tools"
    bundle = tools / "kali-package-bundle"
    package_dir = bundle / "packages"
    package_dir.mkdir(parents=True)
    (bundle / "InRelease").write_text("signed metadata", encoding="utf-8")
    package_records = {}
    for name, version in packages.items():
        package_path = package_dir / f"{name}.deb"
        package_path.write_bytes(f"{name}={version}".encode("utf-8"))
        package_records[name] = {
            "version": version,
            "path": f"packages/{name}.deb",
            "sha256": f"sha256:{sha256(package_path.read_bytes()).hexdigest()}",
        }
    captured_inventory = bundle / "installed-packages.tsv"
    captured_inventory.write_text(
        "".join(f"{name}\t{version}\n" for name, version in packages.items()),
        encoding="utf-8",
    )
    _write_json(
        bundle / "bundle.json",
        {
            "schema_version": "kali-package-bundle.v1",
            "suite": "kali-rolling",
            "inrelease": {
                "path": "InRelease",
                "sha256": (
                    f"sha256:{sha256((bundle / 'InRelease').read_bytes()).hexdigest()}"
                ),
                "signed": True,
            },
            "packages": package_records,
        },
    )
    bundle_digest = bundle_tree_sha256(bundle)
    (bundle / "bundle.sha256").write_text(bundle_digest + "\n", encoding="utf-8")

    approval_path = tools / "base-image-approval.json"
    _write_json(
        approval_path,
        {
            "schema_version": "base-image-approval.v1",
            "source_tag": "kalilinux/kali-rolling",
            "source_image": base_image,
            "image": base_image,
            "platform": "linux/amd64",
            "inspection_sha256": f"sha256:{INSPECTION_DIGEST}",
            "approval": {
                "state": "approved",
                "scope": "development",
                "owner": "repository-maintainer",
                "approved_at": "2026-08-04T00:00:00Z",
                "signature": "",
            },
        },
    )
    definition_path = tools / "build-definition.json"
    required_labels = {
        "io.xuanjipt.tool-image": "true",
        "io.xuanjipt.base-image": base_image,
        "io.xuanjipt.distribution": "kali",
        "io.xuanjipt.platform": "linux/amd64",
    }
    _write_json(
        definition_path,
        {
            "schema_version": "tool-image-build.v2",
            "base_approval": "docker/tools/base-image-approval.json",
            "base_approval_sha256": (
                f"sha256:{sha256(approval_path.read_bytes()).hexdigest()}"
            ),
            "base_image": base_image,
            "platform": "linux/amd64",
            "repository": {
                "mode": "local_bundle",
                "path": "docker/tools/kali-package-bundle",
                "bundle_sha256": bundle_digest,
                "suite": "kali-rolling",
            },
            "packages": packages,
            "runtime_user": "65532:65532",
            "required_labels": required_labels,
        },
    )
    lock_path = tools / "kali-tool-versions.lock"
    _write_json(
        lock_path,
        {
            "schema_version": "tool-versions.v2",
            "distribution": "kali",
            "base_image": base_image,
            "platform": "linux/amd64",
            "repository": {
                "mode": "local_bundle",
                "path": "docker/tools/kali-package-bundle",
                "bundle_sha256": bundle_digest,
                "suite": "kali-rolling",
            },
            "packages": packages,
            "runtime_user": "65532:65532",
            "installed_packages": {
                "path": "docker/tools/kali-package-bundle/installed-packages.tsv",
                "sha256": (
                    f"sha256:{sha256(captured_inventory.read_bytes()).hexdigest()}"
                ),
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
            "first": {"image": image, "tag": "xuanjipt-tools:a"},
            "second": {"image": image, "tag": "xuanjipt-tools:b"},
            "runtime_user": "65532:65532",
            "tool_lock_sha256": f"sha256:{sha256(lock_path.read_bytes()).hexdigest()}",
            "kali_package_bundle_sha256": bundle_digest,
        },
    )
    policy_path = tmp_path / "knowledge_base" / "policies" / "execution_policy.yaml"
    policy_path.parent.mkdir(parents=True)
    policy_path.write_text(
        yaml.safe_dump(
            {
                "real_execution": {
                    "real_adapters_enabled": False,
                    "enabled_real_tools": [],
                },
                "capability_routing": {
                    "allow_preproduction": False,
                    "backends": {
                        "docker_flow": {"enabled": False, "capabilities": []},
                        "service": {"enabled": False, "capabilities": []},
                    },
                },
                "container": {
                    "enabled": False,
                    "image": f"xuanjipt-tools@sha256:{'f' * 64}",
                    "image_manifest": "docker/tools/image-policy.json",
                    "pull_policy": "never",
                    "required_image_label": "io.xuanjipt.tool-image=true",
                    "require_non_root": True,
                    "enabled_tools": [],
                    "user": "65532:65532",
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    sbom_path = tmp_path / "knowledge_base" / "tools" / "tool-image.cdx.json"
    scan_path = tmp_path / "knowledge_base" / "tools" / "tool-image.grype.json"
    inventory_path = (
        tmp_path / "knowledge_base" / "tools" / "tool-image.packages.json"
    )
    manifest_path = tools / "image-policy.json"
    development_policy_path = (
        tmp_path / "outputs" / "tool-image" / "development-policy.yaml"
    )
    commands = []

    def run(command, **kwargs):
        normalized = tuple(command)
        commands.append(normalized)
        if normalized[:3] == ("docker", "scout", "sbom"):
            _write_json(
                sbom_path,
                {
                    "bomFormat": "CycloneDX",
                    "specVersion": "1.6",
                    "metadata": {
                        "component": {
                            "name": "xuanjipt-tools",
                            "version": f"sha256:{'e' * 64}",
                        }
                    },
                    "components": [
                        {"type": "library", "name": name, "version": version}
                        for name, version in packages.items()
                    ],
                },
            )
            return SimpleNamespace(stdout="")
        if normalized[0] == "grype":
            _write_json(
                scan_path,
                {
                    "descriptor": {"name": "grype", "version": "0.116.1"},
                    "source": {
                        "type": "image",
                        "target": {"userInput": image},
                    },
                    "matches": [
                        {"vulnerability": {"severity": "High"}}
                    ],
                },
            )
            return SimpleNamespace(stdout="")
        return SimpleNamespace(stdout=captured_inventory.read_text(encoding="utf-8"))

    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)

    generated = generate_local_evidence(
        reproducibility_path=reproducibility_path,
        build_definition_path=definition_path,
        lock_path=lock_path,
        policy_path=policy_path,
        sbom_path=sbom_path,
        scan_path=scan_path,
        package_inventory_path=inventory_path,
        manifest_path=manifest_path,
        development_policy_path=development_policy_path,
        project_root=tmp_path,
    )

    manifest = ToolImageManifest.load(manifest_path, project_root=tmp_path)
    development_policy = load_yaml(development_policy_path)
    assert generated["image"] == image
    assert manifest.image == image
    assert manifest.platform == "linux/amd64"
    assert manifest.package_inventory_count == len(packages)
    assert manifest.vulnerability_scan["high"] == 1
    assert [(item.package, item.path) for item in manifest.declared_executables] == [
        ("file", "/usr/bin/file"),
        ("binutils", "/usr/bin/strings"),
        ("nmap", "/usr/bin/nmap"),
        ("binutils", "/usr/bin/objdump"),
        ("openssl", "/usr/bin/openssl"),
        ("binutils", "/usr/bin/readelf"),
    ]
    assert development_policy["capability_routing"]["allow_preproduction"] is True
    assert development_policy["real_execution"]["real_adapters_enabled"] is False
    assert development_policy["real_execution"]["enabled_real_tools"] == []
    assert development_policy["container"]["enabled"] is False
    assert development_policy["container"]["enabled_tools"] == []
    assert all(
        backend["enabled"] is False and backend["capabilities"] == []
        for backend in development_policy["capability_routing"]["backends"].values()
    )
    assert commands == [
        image_sbom_command(image, sbom_path),
        image_vulnerability_scan_command(image, scan_path),
        image_package_inventory_command(image),
    ]


def _base_approval_payload() -> dict:
    return {
        "schema_version": "base-image-approval.v1",
        "source_tag": "kalilinux/kali-rolling",
        "image": f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
        "platform": "linux/amd64",
        "inspection_sha256": f"sha256:{INSPECTION_DIGEST}",
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": "repository-maintainer",
            "approved_at": "2026-08-04T00:00:00Z",
            "signature": "",
        },
    }


def _repository_payload() -> dict:
    return {
        "snapshot_id": "2026-08-04T00:00:00Z",
        "uri": "https://snapshot.example/kali/2026-08-04/",
        "suite": "kali-rolling",
        "components": ["main", "contrib", "non-free", "non-free-firmware"],
        "inrelease_sha256": f"sha256:{APPROVAL_FILE_DIGEST}",
        "signing_key_fingerprint": "A" * 40,
    }


def _build_definition_fixture(tmp_path: Path) -> tuple[Path, dict, Path]:
    approval_path = tmp_path / "docker" / "tools" / "base-image-approval.json"
    approval_payload = _base_approval_payload()
    approval_payload["source_image"] = approval_payload["image"]
    approval_payload["image"] = (
        f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}"
    )
    _write_json(approval_path, approval_payload)

    relative_approval_path = "docker/tools/base-image-approval.json"
    payload = {
        "schema_version": "tool-image-build.v2",
        "base_approval": relative_approval_path,
        "base_approval_sha256": (
            f"sha256:{sha256(approval_path.read_bytes()).hexdigest()}"
        ),
        "base_image": approval_payload["image"],
        "platform": "linux/amd64",
        "repository": _repository_payload(),
        "packages": {
            "binutils": "2.44-3",
            "ca-certificates": "20250419",
            "file": "1:5.46-5",
            "nmap": "7.95+dfsg-3",
        },
        "runtime_user": "65532:65532",
        "required_labels": {
            "io.xuanjipt.tool-image": "true",
            "io.xuanjipt.base-image": approval_payload["image"],
        },
    }
    definition_path = tmp_path / "docker" / "tools" / "build-definition.json"
    _write_json(definition_path, payload)
    return definition_path, payload, approval_path


def test_base_approval_requires_kali_digest_platform_and_human_owner(
    tmp_path: Path,
) -> None:
    approval = _base_approval_payload()
    path = tmp_path / "base-image-approval.json"
    _write_json(path, approval)

    loaded = BaseImageApproval.load(path)

    assert loaded.image == approval["image"]
    assert loaded.source_image == approval["image"]
    assert loaded.platform == "linux/amd64"
    assert loaded.approval_scope == "development"


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda value: value.update(image="kalilinux/kali-rolling:latest"), "digest"),
        (
            lambda value: value.update(
                image=f"debian:bookworm@sha256:{KALI_DIGEST}"
            ),
            "Kali",
        ),
        (lambda value: value.update(platform="linux/arm64"), "linux/amd64"),
        (
            lambda value: value["approval"].update(owner=""),
            "owner",
        ),
        (lambda value: value.update(inspection_sha256=""), "inspection digest"),
        (
            lambda value: value["approval"].update(
                scope="production", signature=""
            ),
            "signature",
        ),
    ],
)
def test_base_approval_rejects_invalid_release_contract(
    tmp_path: Path,
    mutate,
    match: str,
) -> None:
    approval = _base_approval_payload()
    mutate(approval)
    path = tmp_path / "base-image-approval.json"
    _write_json(path, approval)

    with pytest.raises(ValueError, match=match):
        BaseImageApproval.load(path)


def test_base_approval_preserves_upstream_and_published_identities(
    tmp_path: Path,
) -> None:
    approval = _base_approval_payload()
    approval["source_image"] = approval["image"]
    approval["image"] = (
        f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}"
    )
    path = tmp_path / "base-image-approval.json"
    _write_json(path, approval)

    loaded = BaseImageApproval.load(path)

    assert loaded.source_image.startswith("kalilinux/kali-rolling@sha256:")
    assert loaded.image.startswith("registry.example/xuanjipt/kali-base@sha256:")


def test_kali_repository_snapshot_requires_immutable_signed_source() -> None:
    snapshot = KaliRepositorySnapshot.from_mapping(_repository_payload())

    assert snapshot.suite == "kali-rolling"
    assert snapshot.components == (
        "main",
        "contrib",
        "non-free",
        "non-free-firmware",
    )
    assert snapshot.inrelease_digest == f"sha256:{APPROVAL_FILE_DIGEST}"


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("snapshot_id", "latest", "snapshot id"),
        ("uri", "http://snapshot.example/kali", "HTTPS"),
        ("suite", "kali-last-snapshot", "kali-rolling"),
        ("components", ["main", "main"], "unique"),
        ("components", ["main", "experimental"], "component"),
        ("inrelease_sha256", "sha256:test", "InRelease digest"),
        ("signing_key_fingerprint", "", "fingerprint"),
    ],
)
def test_kali_repository_snapshot_rejects_mutable_or_unsigned_sources(
    field: str,
    value: object,
    match: str,
) -> None:
    payload = _repository_payload()
    payload[field] = value

    with pytest.raises(ValueError, match=match):
        KaliRepositorySnapshot.from_mapping(payload)


def test_local_bundle_snapshot_requires_immutable_repository_owned_bundle(
    tmp_path: Path,
) -> None:
    bundle = tmp_path / "kali-package-bundle"
    bundle.mkdir()
    (bundle / "InRelease").write_text("signed metadata", encoding="utf-8")
    package_path = bundle / "packages" / "binutils.deb"
    package_path.parent.mkdir()
    package_path.write_bytes(b"binutils package")
    package_digest = f"sha256:{sha256(package_path.read_bytes()).hexdigest()}"
    inrelease_digest = f"sha256:{sha256((bundle / 'InRelease').read_bytes()).hexdigest()}"
    manifest = {
        "schema_version": "kali-package-bundle.v1",
        "suite": "kali-rolling",
        "inrelease": {
            "path": "InRelease",
            "sha256": inrelease_digest,
            "signed": True,
        },
        "packages": {
            "binutils": {
                "version": "2.44-3",
                "path": "packages/binutils.deb",
                "sha256": package_digest,
            }
        },
    }
    _write_json(bundle / "bundle.json", manifest)
    bundle_digest = bundle_tree_sha256(bundle)

    snapshot = KaliRepositorySnapshot.from_mapping(
        {
            "mode": "local_bundle",
            "path": "kali-package-bundle",
            "bundle_sha256": bundle_digest,
        }
    )

    assert snapshot.mode == "local_bundle"
    assert snapshot.path == "kali-package-bundle"
    assert snapshot.bundle_sha256 == bundle_digest

    records = validate_local_package_bundle(
        bundle,
        expected_digest=bundle_digest,
        packages={"binutils": "2.44-3"},
    )
    assert records["binutils"]["version"] == "2.44-3"


def test_local_bundle_rejects_changed_package_and_does_not_use_network(
    tmp_path: Path,
) -> None:
    bundle = tmp_path / "kali-package-bundle"
    bundle.mkdir()
    package_path = bundle / "packages" / "nmap.deb"
    package_path.parent.mkdir()
    package_path.write_bytes(b"original package")
    package_digest = f"sha256:{sha256(package_path.read_bytes()).hexdigest()}"
    (bundle / "InRelease").write_text("signed metadata", encoding="utf-8")
    inrelease_digest = f"sha256:{sha256((bundle / 'InRelease').read_bytes()).hexdigest()}"
    _write_json(
        bundle / "bundle.json",
        {
            "schema_version": "kali-package-bundle.v1",
            "suite": "kali-rolling",
            "inrelease": {
                "path": "InRelease",
                "sha256": inrelease_digest,
                "signed": True,
            },
            "packages": {
                "nmap": {
                    "version": "7.95+dfsg-3",
                    "path": "packages/nmap.deb",
                    "sha256": package_digest,
                }
            },
        },
    )
    bundle_digest = bundle_tree_sha256(bundle)
    package_path.write_bytes(b"tampered package")

    with pytest.raises(ValueError, match="bundle digest"):
        validate_local_package_bundle(
            bundle,
            expected_digest=bundle_digest,
            packages={"nmap": "7.95+dfsg-3"},
        )


def test_local_kali_dockerfile_fixes_buildkit_timestamps_and_never_uses_network_apt() -> None:
    project_root = Path(__file__).resolve().parents[2]
    dockerfile = (
        project_root / "docker" / "tools" / "Dockerfile.kali.local"
    ).read_text(encoding="utf-8")

    assert "ARG SOURCE_DATE_EPOCH" in dockerfile
    assert "ENV SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}" in dockerfile
    assert "apt-get update" not in dockerfile
    assert "http.kali.org" not in dockerfile
    assert "kali.download" not in dockerfile
    assert "--no-download" in dockerfile
    assert "/var/cache/ldconfig/aux-cache" in dockerfile
    assert "/var/log/alternatives.log" in dockerfile
    assert "/var/log/dpkg.log" in dockerfile
    assert 'touch -h -d "@${SOURCE_DATE_EPOCH}"' in dockerfile
    assert "--mount=type=bind,source=kali-package-bundle" in dockerfile
    assert "--mount=type=bind,source=entrypoint.sh" in dockerfile
    assert "COPY kali-package-bundle" not in dockerfile
    assert "/etc/resolv.conf" in dockerfile
    assert "/etc/hosts" in dockerfile
    assert "/etc/hostname" in dockerfile


def test_build_definition_binds_base_approval_snapshot_and_exact_packages(
    tmp_path: Path,
) -> None:
    definition_path, payload, _ = _build_definition_fixture(tmp_path)

    loaded = ToolImageBuildDefinition.load(
        definition_path,
        project_root=tmp_path,
    )

    assert loaded.schema_version == "tool-image-build.v2"
    assert loaded.base_approval_path == payload["base_approval"]
    assert loaded.base_image == payload["base_image"]
    assert loaded.platform == "linux/amd64"
    assert loaded.packages == payload["packages"]
    assert loaded.runtime_user == "65532:65532"
    assert loaded.required_labels == payload["required_labels"]


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("base_approval_sha256", f"sha256:{'f' * 64}", "approval digest"),
        (
            "base_image",
            f"registry.example/xuanjipt/kali-base@sha256:{'e' * 64}",
            "base image",
        ),
        ("platform", "linux/arm64", "platform"),
        ("packages", {"nmap": ">=7.95"}, "exact package version"),
        ("runtime_user", "1000:1000", "65532:65532"),
    ],
)
def test_build_definition_rejects_unbound_or_mutable_inputs(
    tmp_path: Path,
    field: str,
    value: object,
    match: str,
) -> None:
    definition_path, payload, _ = _build_definition_fixture(tmp_path)
    payload[field] = value
    _write_json(definition_path, payload)

    with pytest.raises(ValueError, match=match):
        ToolImageBuildDefinition.load(definition_path, project_root=tmp_path)


@pytest.mark.parametrize(
    ("labels", "match"),
    [
        ({"io.xuanjipt.tool-image": "false"}, "tool-image label"),
        (
            {
                "io.xuanjipt.tool-image": "true",
                "io.xuanjipt.base-image": (
                    f"registry.example/xuanjipt/kali-base@sha256:{'e' * 64}"
                ),
            },
            "base-image label",
        ),
    ],
)
def test_build_definition_requires_identity_labels(
    tmp_path: Path,
    labels: dict[str, str],
    match: str,
) -> None:
    definition_path, payload, _ = _build_definition_fixture(tmp_path)
    payload["required_labels"] = labels
    _write_json(definition_path, payload)

    with pytest.raises(ValueError, match=match):
        ToolImageBuildDefinition.load(definition_path, project_root=tmp_path)


def _candidate_inspection() -> dict:
    return {
        "Id": f"sha256:{'e' * 64}",
        "RepoTags": ["kalilinux/kali-rolling:latest"],
        "RepoDigests": [
            f"registry.example/unrelated@sha256:{PUBLISHED_DIGEST}",
            f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
        ],
        "Created": "2026-08-03T12:34:56.000000000Z",
        "Architecture": "amd64",
        "Os": "linux",
        "Size": 123456789,
        "Config": {
            "User": "",
            "Env": ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin"],
            "Labels": {"org.opencontainers.image.title": "Kali Linux"},
        },
        "RootFS": {
            "Type": "layers",
            "Layers": [f"sha256:{'f' * 64}"],
        },
    }


def _candidate_scan_report(*, image: str | None = None) -> dict:
    return {
        "descriptor": {"name": "grype", "version": "0.116.1"},
        "source": {
            "type": "image",
            "target": {
                "userInput": image
                or f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}"
            },
        },
        "distro": {"name": "kali", "version": "kali-rolling"},
        "matches": [
            {"vulnerability": {"id": "CVE-CRITICAL", "severity": "Critical"}},
            {"vulnerability": {"id": "CVE-HIGH", "severity": "High"}},
            {"vulnerability": {"id": "CVE-MEDIUM", "severity": "Medium"}},
            {"vulnerability": {"id": "CVE-LOW", "severity": "Low"}},
            {
                "vulnerability": {
                    "id": "CVE-NEGLIGIBLE",
                    "severity": "Negligible",
                }
            },
            {"vulnerability": {"id": "CVE-UNKNOWN", "severity": "Unknown"}},
            {"vulnerability": {"id": "CVE-OTHER", "severity": "Experimental"}},
        ],
    }


def test_candidate_command_is_the_only_mutable_tag_pull_boundary() -> None:
    assert candidate_pull_command(
        "kalilinux/kali-rolling", "linux/amd64"
    ) == (
        "docker",
        "image",
        "pull",
        "--platform",
        "linux/amd64",
        "kalilinux/kali-rolling",
    )


@pytest.mark.parametrize(
    ("source", "platform", "match"),
    [
        ("kalilinux/kali-last-snapshot", "linux/amd64", "source tag"),
        ("debian:bookworm", "linux/amd64", "source tag"),
        ("kalilinux/kali-rolling", "linux/arm64", "linux/amd64"),
    ],
)
def test_candidate_command_rejects_other_mutable_boundaries(
    source: str,
    platform: str,
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        candidate_pull_command(source, platform)


def test_candidate_resolution_selects_one_kali_repository_digest() -> None:
    candidate = resolve_base_candidate(
        "kalilinux/kali-rolling",
        "linux/amd64",
        _candidate_inspection(),
    )

    assert candidate.image == (
        f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}"
    )
    assert candidate.platform == "linux/amd64"
    assert candidate.created == "2026-08-03T12:34:56.000000000Z"
    assert candidate.size_bytes == 123456789


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda value: value.update(RepoDigests=[]), "exactly one"),
        (
            lambda value: value.update(
                RepoDigests=[
                    f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
                    f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
                ]
            ),
            "exactly one",
        ),
        (
            lambda value: value.update(
                RepoDigests=[f"registry.example/kali@sha256:{KALI_DIGEST}"]
            ),
            "exactly one",
        ),
        (lambda value: value.update(Os="windows"), "operating system"),
        (lambda value: value.update(Architecture="arm64"), "architecture"),
        (lambda value: value.update(Id=""), "image ID"),
        (lambda value: value.update(Created=""), "creation timestamp"),
        (lambda value: value.update(Size=0), "size"),
    ],
)
def test_candidate_resolution_rejects_ambiguous_or_wrong_inspection(
    mutate,
    match: str,
) -> None:
    inspected = _candidate_inspection()
    mutate(inspected)

    with pytest.raises(ValueError, match=match):
        resolve_base_candidate(
            "kalilinux/kali-rolling",
            "linux/amd64",
            inspected,
        )


def test_candidate_scan_command_uses_immutable_repository_digest(
    tmp_path: Path,
) -> None:
    image = f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}"
    output = tmp_path / "kali-base.grype.json"

    assert base_candidate_scan_command(image, output) == (
        "grype",
        f"docker:{image}",
        "-o",
        "json",
        "--file",
        str(output),
    )

    with pytest.raises(ValueError, match="digest"):
        base_candidate_scan_command("kalilinux/kali-rolling:latest", output)


def test_candidate_cli_writes_bound_inspection_scan_and_pending_record(
    tmp_path: Path,
    monkeypatch,
) -> None:
    inspection = _candidate_inspection()
    report = _candidate_scan_report()
    inspection_path = tmp_path / "kali-base-inspection.json"
    scan_path = tmp_path / "kali-base.grype.json"
    output_path = tmp_path / "kali-base-candidate.json"
    commands: list[tuple[str, ...]] = []

    def run(command, **kwargs):
        normalized = tuple(command)
        commands.append(normalized)
        if normalized[:3] == ("docker", "image", "inspect"):
            return SimpleNamespace(stdout=json.dumps([inspection]))
        if normalized[0] == "grype":
            _write_json(scan_path, report)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)

    assert manage_tool_image_main(
        [
            "candidate",
            "--source",
            "kalilinux/kali-rolling",
            "--platform",
            "linux/amd64",
            "--inspection",
            str(inspection_path),
            "--scan",
            str(scan_path),
            "--output",
            str(output_path),
        ]
    ) == 0

    candidate = json.loads(output_path.read_text(encoding="utf-8"))
    assert json.loads(inspection_path.read_text(encoding="utf-8")) == inspection
    assert candidate["schema_version"] == "base-image-candidate.v1"
    assert candidate["source_tag"] == "kalilinux/kali-rolling"
    assert candidate["image"] == (
        f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}"
    )
    assert candidate["platform"] == "linux/amd64"
    assert candidate["inspection"] == {
        "path": inspection_path.as_posix(),
        "sha256": f"sha256:{sha256(inspection_path.read_bytes()).hexdigest()}",
    }
    assert candidate["scan"] == {
        "critical": 1,
        "high": 1,
        "low": 1,
        "medium": 1,
        "negligible": 1,
        "path": scan_path.as_posix(),
        "scanner": "grype/0.116.1",
        "sha256": f"sha256:{sha256(scan_path.read_bytes()).hexdigest()}",
        "unknown": 2,
    }
    assert candidate["approval"] == {"state": "pending"}
    assert commands == [
        candidate_pull_command("kalilinux/kali-rolling", "linux/amd64"),
        ("docker", "image", "inspect", "kalilinux/kali-rolling"),
        base_candidate_scan_command(candidate["image"], scan_path),
    ]


def test_candidate_cli_rejects_scan_for_a_different_image(
    tmp_path: Path,
    monkeypatch,
) -> None:
    inspection = _candidate_inspection()
    scan_path = tmp_path / "kali-base.grype.json"

    def run(command, **kwargs):
        normalized = tuple(command)
        if normalized[:3] == ("docker", "image", "inspect"):
            return SimpleNamespace(stdout=json.dumps([inspection]))
        if normalized[0] == "grype":
            _write_json(
                scan_path,
                _candidate_scan_report(
                    image=f"kalilinux/kali-rolling@sha256:{PUBLISHED_DIGEST}"
                ),
            )
        return SimpleNamespace(stdout="")

    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)

    with pytest.raises(ValueError, match="scan target"):
        manage_tool_image_main(
            [
                "candidate",
                "--inspection",
                str(tmp_path / "inspection.json"),
                "--scan",
                str(scan_path),
                "--output",
                str(tmp_path / "candidate.json"),
            ]
        )


def test_candidate_cli_rejects_non_image_scan_source(
    tmp_path: Path,
    monkeypatch,
) -> None:
    inspection = _candidate_inspection()
    scan_path = tmp_path / "kali-base.grype.json"

    def run(command, **kwargs):
        normalized = tuple(command)
        if normalized[:3] == ("docker", "image", "inspect"):
            return SimpleNamespace(stdout=json.dumps([inspection]))
        if normalized[0] == "grype":
            report = _candidate_scan_report()
            report["source"]["type"] = "directory"
            _write_json(scan_path, report)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)

    with pytest.raises(ValueError, match="source type"):
        manage_tool_image_main(
            [
                "candidate",
                "--inspection",
                str(tmp_path / "inspection.json"),
                "--scan",
                str(scan_path),
                "--output",
                str(tmp_path / "candidate.json"),
            ]
        )


def _write_candidate_fixture(tmp_path: Path) -> tuple[Path, Path, dict]:
    inspection_path = tmp_path / "inspection.json"
    inspection_path.write_text('{"Id":"sha256:' + "e" * 64 + '"}', encoding="utf-8")
    candidate = {
        "schema_version": "base-image-candidate.v1",
        "source_tag": "kalilinux/kali-rolling",
        "image": f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
        "platform": "linux/amd64",
        "inspection": {
            "path": inspection_path.as_posix(),
            "sha256": f"sha256:{sha256(inspection_path.read_bytes()).hexdigest()}",
        },
        "approval": {"state": "pending"},
    }
    candidate_path = tmp_path / "candidate.json"
    _write_json(candidate_path, candidate)
    return candidate_path, inspection_path, candidate


def test_publish_base_requires_explicit_approved_source(tmp_path: Path) -> None:
    candidate_path, _, _ = _write_candidate_fixture(tmp_path)

    with pytest.raises(ValueError, match="approved source"):
        publish_base(candidate_path, "registry.example/xuanjipt/kali-base", tmp_path / "published.json")


@pytest.mark.parametrize("approved_source", [
    "kalilinux/kali-rolling:latest",
    f"kalilinux/kali-rolling@sha256:{PUBLISHED_DIGEST}",
])
def test_publish_base_rejects_mutable_or_mismatched_approved_source(
    tmp_path: Path, approved_source: str
) -> None:
    candidate_path, _, _ = _write_candidate_fixture(tmp_path)

    with pytest.raises(ValueError, match="approved source"):
        publish_base(
            candidate_path,
            "registry.example/xuanjipt/kali-base",
            tmp_path / "published.json",
            approved_source=approved_source,
        )


def test_verify_base_signature_binds_exact_published_digest(tmp_path: Path, monkeypatch) -> None:
    published = {
        "schema_version": "base-image-publication.v1",
        "source_image": f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
        "image": f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}",
        "platform": "linux/amd64",
    }
    published_path = tmp_path / "published.json"
    output_path = tmp_path / "signature.json"
    _write_json(published_path, published)
    commands: list[tuple[str, ...]] = []

    def run(command, **kwargs):
        commands.append(tuple(command))
        return SimpleNamespace(
            stdout=json.dumps([{
                "critical": {"identity": "ci@example", "issuer": "https://issuer.example"}
            }])
        )

    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)
    verify_base_signature(
        published_path,
        "ci@example",
        "https://issuer.example",
        output_path,
    )
    signature = json.loads(output_path.read_text(encoding="utf-8"))
    assert signature["image"] == published["image"]
    assert signature["verified"] is True
    assert commands == [
        (
            "cosign",
            "verify",
            "--certificate-identity",
            "ci@example",
            "--certificate-oidc-issuer",
            "https://issuer.example",
            published["image"],
        )
    ]


def test_approve_base_rejects_changed_inspection_evidence(tmp_path: Path) -> None:
    candidate_path, inspection_path, candidate = _write_candidate_fixture(tmp_path)
    published_path = tmp_path / "published.json"
    signature_path = tmp_path / "signature.json"
    _write_json(published_path, {
        "schema_version": "base-image-publication.v1",
        "source_image": candidate["image"],
        "image": f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}",
        "platform": "linux/amd64",
    })
    _write_json(signature_path, {
        "schema_version": "base-image-signature.v1",
        "image": f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}",
        "verified": True,
        "verification_digest": f"sha256:{'f' * 64}",
        "identity": "ci@example",
        "issuer": "https://issuer.example",
    })
    inspection_path.write_text("changed", encoding="utf-8")

    with pytest.raises(ValueError, match="inspection"):
        approve_base(
            candidate_path,
            published_path,
            signature_path,
            "release-owner",
            "production",
            tmp_path / "approval.json",
        )


def _snapshot_env(monkeypatch, *, url="https://snapshot.example/kali/2026-08-04/") -> None:
    values = {
        "XUANJIPT_KALI_SNAPSHOT_URL": url,
        "XUANJIPT_KALI_SNAPSHOT_ID": "2026-08-04T00:00:00Z",
        "XUANJIPT_KALI_INRELEASE_SHA256": f"sha256:{'a' * 64}",
        "XUANJIPT_KALI_SIGNING_KEY_FINGERPRINT": "A" * 40,
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def _write_lock_approval(tmp_path: Path) -> Path:
    path = tmp_path / "base-image-approval.json"
    _write_json(path, {
        "schema_version": "base-image-approval.v1",
        "source_tag": "kalilinux/kali-rolling",
        "source_image": f"kalilinux/kali-rolling@sha256:{KALI_DIGEST}",
        "image": f"registry.example/xuanjipt/kali-base@sha256:{PUBLISHED_DIGEST}",
        "platform": "linux/amd64",
        "inspection_sha256": f"sha256:{INSPECTION_DIGEST}",
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": "release-owner",
            "approved_at": "2026-08-04T00:00:00Z",
            "signature": "",
        },
    })
    return path


def test_lock_packages_fails_closed_when_snapshot_configuration_is_missing(
    tmp_path: Path, monkeypatch
) -> None:
    for name in (
        "XUANJIPT_KALI_SNAPSHOT_URL",
        "XUANJIPT_KALI_SNAPSHOT_ID",
        "XUANJIPT_KALI_INRELEASE_SHA256",
        "XUANJIPT_KALI_SIGNING_KEY_FINGERPRINT",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError, match="snapshot"):
        lock_packages(
            tmp_path / "base-image-approval.json",
            ("binutils",),
            tmp_path / "tool-versions.lock",
            tmp_path / "build-definition.json",
        )


def test_lock_packages_rejects_live_or_unverified_inrelease(
    tmp_path: Path, monkeypatch
) -> None:
    _snapshot_env(monkeypatch, url="http://snapshot.example/kali/")
    approval_path = _write_lock_approval(tmp_path)

    with pytest.raises(ValueError, match="HTTPS"):
        lock_packages(
            approval_path,
            ("binutils",),
            tmp_path / "tool-versions.lock",
            tmp_path / "build-definition.json",
        )


def test_lock_packages_rejects_inrelease_digest_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    _snapshot_env(monkeypatch)
    approval_path = _write_lock_approval(tmp_path)
    monkeypatch.setattr(
        "tool_library.tool_image_release.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="signed inrelease", returncode=0),
    )
    with pytest.raises(ValueError, match="InRelease digest"):
        lock_packages(
            approval_path,
            ("binutils",),
            tmp_path / "tool-versions.lock",
            tmp_path / "build-definition.json",
        )


def test_lock_packages_rejects_unsigned_apt_metadata(
    tmp_path: Path, monkeypatch
) -> None:
    _snapshot_env(monkeypatch)
    approval_path = _write_lock_approval(tmp_path)
    inrelease = "signed inrelease"
    monkeypatch.setenv(
        "XUANJIPT_KALI_INRELEASE_SHA256",
        f"sha256:{sha256(inrelease.encode()).hexdigest()}",
    )
    def run(command, **kwargs):
        if command[0] == "curl":
            return SimpleNamespace(stdout=inrelease, returncode=0)
        return SimpleNamespace(stdout="", returncode=1)
    monkeypatch.setattr("tool_library.tool_image_release.subprocess.run", run)

    with pytest.raises(ValueError, match="signature"):
        lock_packages(
            approval_path,
            ("binutils",),
            tmp_path / "tool-versions.lock",
            tmp_path / "build-definition.json",
        )
