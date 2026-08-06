"""Immutable tool-image policy and explicit Docker CLI operations."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any, Mapping, Sequence


_PINNED_IMAGE_RE = re.compile(
    r"^(?P<name>[^\s@]+)@(?P<digest>sha256:[0-9a-f]{64})$"
)
_DEFAULT_REQUIRED_LABEL = "io.xuanjipt.tool-image=true"
_SNAPSHOT_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class PinnedImageReference:
    image: str
    name: str
    digest: str

    @classmethod
    def parse(cls, value: object) -> "PinnedImageReference":
        image = str(value or "").strip()
        if not image:
            raise ValueError("Docker image is required")
        match = _PINNED_IMAGE_RE.fullmatch(image)
        if match is None:
            raise ValueError(
                "Docker image must use an immutable sha256 digest reference"
            )
        return cls(
            image=image,
            name=match.group("name"),
            digest=match.group("digest"),
        )


@dataclass(frozen=True, slots=True)
class RuntimeImagePolicy:
    image: str
    pull_policy: str
    runtime_user: str
    required_label: str
    require_non_root: bool

    @classmethod
    def from_mapping(cls, values: Mapping[str, Any]) -> "RuntimeImagePolicy":
        reference = PinnedImageReference.parse(values.get("image"))
        pull_policy = str(values.get("pull_policy") or "").strip().lower()
        if pull_policy != "never":
            raise ValueError("container pull_policy must be 'never'")
        runtime_user = str(values.get("user") or "").strip()
        require_non_root = bool(values.get("require_non_root", True))
        if require_non_root:
            _require_non_root_user(runtime_user)
        required_label = _require_label(
            values.get("required_image_label") or _DEFAULT_REQUIRED_LABEL
        )
        return cls(
            image=reference.image,
            pull_policy=pull_policy,
            runtime_user=runtime_user,
            required_label=required_label,
            require_non_root=require_non_root,
        )


@dataclass(frozen=True, slots=True)
class ToolVersionLock:
    schema_version: str
    debian_snapshot: str
    base_image: str
    packages: dict[str, str]
    distribution: str
    platform: str
    repository: dict[str, Any]
    runtime_user: str
    installed_packages_path: str
    installed_packages_digest: str

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        project_root: str | Path | None = None,
    ) -> "ToolVersionLock":
        payload = _load_json_object(path, "tool version lock")
        schema_version = str(payload.get("schema_version") or "").strip()
        if schema_version not in {"tool-versions.v1", "tool-versions.v2"}:
            raise ValueError("unsupported tool version lock schema")
        if schema_version == "tool-versions.v2":
            distribution = str(payload.get("distribution") or "").strip()
            if distribution != "kali":
                raise ValueError("Kali tool version lock distribution must be kali")
            platform = str(payload.get("platform") or "").strip()
            if platform != "linux/amd64":
                raise ValueError("Kali tool version lock platform must be linux/amd64")
            repository = dict(
                _require_mapping(payload.get("repository"), "Kali repository lock")
            )
            if str(repository.get("mode") or "").strip() != "local_bundle":
                raise ValueError("Kali tool version lock requires a local bundle")
            if str(repository.get("suite") or "").strip() != "kali-rolling":
                raise ValueError("Kali repository suite must be kali-rolling")
            _require_relative_path(
                repository.get("path"), "Kali package bundle path"
            )
            _require_sha256(
                repository.get("bundle_sha256"), "Kali package bundle digest"
            )
            runtime_user = _require_non_root_user(payload.get("runtime_user"))
            if runtime_user != "65532:65532":
                raise ValueError("Kali tool image runtime user must be 65532:65532")
            installed = _require_mapping(
                payload.get("installed_packages"), "captured package inventory"
            )
            inventory_path = _require_relative_path(
                installed.get("path"), "captured package inventory path"
            )
            inventory_digest = _require_sha256(
                installed.get("sha256"), "captured package inventory digest"
            )
            if project_root is not None:
                resolved_inventory = Path(project_root).resolve() / Path(inventory_path)
                if _file_sha256(resolved_inventory) != inventory_digest:
                    raise ValueError("captured package inventory digest mismatch")
            return cls(
                schema_version=schema_version,
                debian_snapshot="",
                base_image=PinnedImageReference.parse(payload.get("base_image")).image,
                packages=_require_exact_packages(payload.get("packages")),
                distribution=distribution,
                platform=platform,
                repository=repository,
                runtime_user=runtime_user,
                installed_packages_path=inventory_path,
                installed_packages_digest=inventory_digest,
            )

        snapshot = str(payload.get("debian_snapshot") or "").strip()
        if _SNAPSHOT_RE.fullmatch(snapshot) is None:
            raise ValueError("Debian snapshot must use YYYYMMDDTHHMMSSZ")
        packages = _require_exact_packages(payload.get("packages"))
        return cls(
            schema_version=schema_version,
            debian_snapshot=snapshot,
            base_image=PinnedImageReference.parse(payload.get("base_image")).image,
            packages=packages,
            distribution="debian",
            platform="linux/amd64",
            repository={},
            runtime_user="",
            installed_packages_path="",
            installed_packages_digest="",
        )


@dataclass(frozen=True, slots=True)
class DeclaredExecutable:
    package: str
    path: str


@dataclass(frozen=True, slots=True)
class ToolImageManifest:
    schema_version: str
    distribution: str
    platform: str
    image: str
    base_image: str
    build_definition_path: str
    build_definition_digest: str
    reproducibility_path: str
    reproducibility_digest: str
    debian_snapshot: str
    lock_path: str
    lock_digest: str
    packages: dict[str, str]
    package_inventory_path: str
    package_inventory_digest: str
    package_inventory_count: int
    runtime_user: str
    required_labels: dict[str, str]
    declared_executables: tuple[DeclaredExecutable, ...]
    sbom_path: str
    sbom_digest: str
    vulnerability_scan: dict[str, Any]
    approval_state: str
    approval_scope: str
    approval_owner: str
    approved_at: str
    signature: str
    rotation_predecessor: str

    @property
    def production_approved(self) -> bool:
        return self.approval_scope == "production"

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        project_root: str | Path | None = None,
    ) -> "ToolImageManifest":
        manifest_path = Path(path)
        payload = _load_json_object(manifest_path, "tool image manifest")
        schema_version = str(payload.get("schema_version") or "").strip()
        if schema_version not in {
            "tool-image-manifest.v1",
            "tool-image-manifest.v2",
        }:
            raise ValueError("unsupported tool image manifest schema")
        root = Path(project_root).resolve() if project_root else Path.cwd().resolve()

        image = PinnedImageReference.parse(payload.get("image")).image
        base_image = PinnedImageReference.parse(payload.get("base_image")).image
        if schema_version == "tool-image-manifest.v2":
            distribution = str(payload.get("distribution") or "").strip()
            if distribution != "kali":
                raise ValueError("Kali tool image distribution must be kali")
            platform = str(payload.get("platform") or "").strip()
            if platform != "linux/amd64":
                raise ValueError("Kali tool image platform must be linux/amd64")
            snapshot = ""
        else:
            distribution = "debian"
            platform = "linux/amd64"
            snapshot = str(payload.get("debian_snapshot") or "").strip()
            if _SNAPSHOT_RE.fullmatch(snapshot) is None:
                raise ValueError("Debian snapshot must use YYYYMMDDTHHMMSSZ")
        packages = _require_exact_packages(payload.get("packages"))

        build_definition_path = ""
        build_definition_digest = ""
        reproducibility_path = ""
        reproducibility_digest = ""
        reproducibility: Mapping[str, Any] = {}
        if schema_version == "tool-image-manifest.v2":
            build_values = _require_mapping(
                payload.get("build_definition"), "manifest build definition"
            )
            build_definition_path = _require_relative_path(
                build_values.get("path"), "build definition path"
            )
            build_definition_digest = _require_sha256(
                build_values.get("sha256"), "build definition digest"
            )
            resolved_definition = root / Path(build_definition_path)
            if _file_sha256(resolved_definition) != build_definition_digest:
                raise ValueError("build definition digest mismatch")
            build_definition = _load_json_object(
                resolved_definition, "tool image build definition"
            )
            if build_definition.get("schema_version") != "tool-image-build.v2":
                raise ValueError("unsupported tool image build definition schema")
            if (
                PinnedImageReference.parse(build_definition.get("base_image")).image
                != base_image
                or str(build_definition.get("platform") or "").strip()
                != platform
                or _require_exact_packages(build_definition.get("packages"))
                != packages
            ):
                raise ValueError("tool image manifest does not match build definition")

            reproducibility_values = _require_mapping(
                payload.get("reproducibility"), "manifest reproducibility evidence"
            )
            reproducibility_path = _require_relative_path(
                reproducibility_values.get("path"), "reproducibility path"
            )
            reproducibility_digest = _require_sha256(
                reproducibility_values.get("sha256"), "reproducibility digest"
            )
            resolved_reproducibility = root / Path(reproducibility_path)
            if _file_sha256(resolved_reproducibility) != reproducibility_digest:
                raise ValueError("reproducibility digest mismatch")
            reproducibility = _load_json_object(
                resolved_reproducibility, "Kali reproducibility evidence"
            )
            if (
                reproducibility.get("schema_version")
                != "kali-local-reproducibility.v1"
                or reproducibility.get("reproducible") is not True
            ):
                raise ValueError("Kali reproducibility evidence is not approved")
            first_build = _require_mapping(
                reproducibility.get("first"), "first reproducibility build"
            )
            second_build = _require_mapping(
                reproducibility.get("second"), "second reproducibility build"
            )
            if (
                PinnedImageReference.parse(first_build.get("image")).image != image
                or PinnedImageReference.parse(second_build.get("image")).image
                != image
                or PinnedImageReference.parse(
                    reproducibility.get("base_image")
                ).image
                != base_image
                or _require_non_root_user(reproducibility.get("runtime_user"))
                != "65532:65532"
            ):
                raise ValueError(
                    "Kali reproducibility evidence does not match manifest"
                )

        lock_values = _require_mapping(payload.get("lock"), "manifest lock")
        lock_path = _require_relative_path(lock_values.get("path"), "lock path")
        lock_digest = _require_sha256(lock_values.get("sha256"), "lock digest")
        resolved_lock = root / Path(lock_path)
        if _file_sha256(resolved_lock) != lock_digest:
            raise ValueError("tool version lock digest mismatch")
        lock = ToolVersionLock.load(resolved_lock, project_root=root)
        lock_mismatch = base_image != lock.base_image or packages != lock.packages
        if schema_version == "tool-image-manifest.v2":
            lock_mismatch = lock_mismatch or (
                lock.schema_version != "tool-versions.v2"
                or lock.distribution != distribution
                or lock.platform != platform
            )
        else:
            lock_mismatch = lock_mismatch or snapshot != lock.debian_snapshot
        if lock_mismatch:
            raise ValueError("tool image manifest does not match version lock")
        if schema_version == "tool-image-manifest.v2":
            if _require_sha256(
                reproducibility.get("tool_lock_sha256"),
                "reproducibility lock digest",
            ) != lock_digest:
                raise ValueError("Kali reproducibility lock digest mismatch")
            if _require_sha256(
                reproducibility.get("kali_package_bundle_sha256"),
                "reproducibility package bundle digest",
            ) != str(lock.repository.get("bundle_sha256") or ""):
                raise ValueError("Kali reproducibility package bundle mismatch")

        package_inventory_path = ""
        package_inventory_digest = ""
        package_inventory_count = 0
        if schema_version == "tool-image-manifest.v2":
            inventory_values = _require_mapping(
                payload.get("package_inventory"), "final package inventory"
            )
            package_inventory_path = _require_relative_path(
                inventory_values.get("path"), "final package inventory path"
            )
            package_inventory_digest = _require_sha256(
                inventory_values.get("sha256"), "final package inventory digest"
            )
            resolved_inventory = root / Path(package_inventory_path)
            if _file_sha256(resolved_inventory) != package_inventory_digest:
                raise ValueError("final package inventory digest mismatch")
            inventory = _load_json_object(
                resolved_inventory, "final package inventory"
            )
            if inventory.get("schema_version") != "tool-image-packages.v1":
                raise ValueError("unsupported final package inventory schema")
            if str(inventory.get("image") or "").strip() != image:
                raise ValueError("final package inventory image mismatch")
            if str(inventory.get("platform") or "").strip() != platform:
                raise ValueError("final package inventory platform mismatch")
            final_packages = _require_exact_packages(inventory.get("packages"))
            package_inventory_count = _require_positive_int(
                inventory_values.get("package_count"),
                "final package inventory count",
            )
            if (
                package_inventory_count != len(final_packages)
                or _require_positive_int(
                    inventory.get("package_count"),
                    "final package inventory payload count",
                )
                != len(final_packages)
            ):
                raise ValueError("final package inventory count mismatch")
            captured_packages = _load_tsv_packages(
                root / Path(lock.installed_packages_path)
            )
            if final_packages != captured_packages:
                raise ValueError(
                    "final package inventory does not match captured inventory"
                )
            mismatched_direct = sorted(
                name
                for name, version in packages.items()
                if final_packages.get(name) != version
            )
            if mismatched_direct:
                raise ValueError(
                    "final package inventory is missing locked packages: "
                    + ", ".join(mismatched_direct)
                )

        runtime = _require_mapping(payload.get("runtime"), "manifest runtime")
        uid = _require_positive_int(runtime.get("uid"), "runtime uid")
        gid = _require_positive_int(runtime.get("gid"), "runtime gid")
        runtime_user = _require_non_root_user(runtime.get("user"))
        if runtime_user != f"{uid}:{gid}":
            raise ValueError("runtime user must match runtime uid and gid")

        required_labels = _require_string_mapping(
            payload.get("required_labels"), "required image labels"
        )
        for name, value in required_labels.items():
            _require_label(f"{name}={value}")
        if required_labels.get("io.xuanjipt.tool-image") != "true":
            raise ValueError("required tool-image label is missing")

        declared_values = payload.get("declared_executables")
        if not isinstance(declared_values, list) or not declared_values:
            raise ValueError("declared executables are required")
        declared: list[DeclaredExecutable] = []
        seen_paths: set[str] = set()
        for value in declared_values:
            record = _require_mapping(value, "declared executable")
            package = str(record.get("package") or "").strip()
            if package not in packages:
                raise ValueError(
                    "declared executable must reference a locked package"
                )
            executable_path = _require_absolute_posix_path(
                record.get("path"), "declared executable path"
            )
            if executable_path in seen_paths:
                raise ValueError("declared executable paths must be unique")
            seen_paths.add(executable_path)
            declared.append(
                DeclaredExecutable(package=package, path=executable_path)
            )

        sbom_values = _require_mapping(payload.get("sbom"), "manifest SBOM")
        if str(sbom_values.get("format") or "").strip() != "CycloneDX":
            raise ValueError("tool image SBOM must use CycloneDX")
        sbom_path = _require_relative_path(sbom_values.get("path"), "SBOM path")
        sbom_digest = _require_sha256(sbom_values.get("sha256"), "SBOM digest")
        resolved_sbom = root / Path(sbom_path)
        if _file_sha256(resolved_sbom) != sbom_digest:
            raise ValueError("tool image SBOM digest mismatch")
        sbom = _load_json_object(resolved_sbom, "tool image SBOM")
        if str(sbom.get("bomFormat") or "") != "CycloneDX":
            raise ValueError("tool image SBOM must use CycloneDX")
        if schema_version == "tool-image-manifest.v2" and not _sbom_targets_image(
            sbom, image
        ):
            raise ValueError("tool image SBOM target does not match manifest image")
        components = _sbom_component_versions(sbom)
        missing_components = sorted(
            name
            for name, version in packages.items()
            if version not in components.get(name, set())
        )
        if missing_components:
            raise ValueError(
                "SBOM is missing locked packages: " + ", ".join(missing_components)
            )

        vulnerability_scan = dict(
            _require_mapping(
                payload.get("vulnerability_scan"), "vulnerability scan summary"
            )
        )
        if not str(vulnerability_scan.get("scanner") or "").strip():
            raise ValueError("vulnerability scan scanner is required")
        scan_status = str(vulnerability_scan.get("status") or "").strip()
        if scan_status not in {
            "passed",
            "completed_with_findings",
            "blocked_authentication",
            "not_run",
        }:
            raise ValueError("unsupported vulnerability scan status")
        if scan_status in {"passed", "completed_with_findings"}:
            _verify_vulnerability_scan(
                vulnerability_scan,
                image=image,
                project_root=root,
            )

        approval = _require_mapping(payload.get("approval"), "image approval")
        approval_state = str(approval.get("state") or "").strip()
        approval_scope = str(approval.get("scope") or "").strip()
        approval_owner = str(approval.get("owner") or "").strip()
        approved_at = str(approval.get("approved_at") or "").strip()
        signature = str(approval.get("signature") or "").strip()
        rotation_predecessor = str(
            approval.get("rotation_predecessor") or ""
        ).strip()
        if approval_state != "approved":
            raise ValueError("tool image manifest is not approved")
        if approval_scope not in {"development", "production"}:
            raise ValueError("image approval scope must be development or production")
        if not approval_owner or not approved_at:
            raise ValueError("image approval owner and timestamp are required")
        if approval_scope == "production":
            if scan_status != "passed":
                raise ValueError(
                    "production approval requires a passed vulnerability scan"
                )
            if not signature:
                raise ValueError("production approval requires an image signature")
        if rotation_predecessor:
            PinnedImageReference.parse(rotation_predecessor)

        return cls(
            schema_version=schema_version,
            distribution=distribution,
            platform=platform,
            image=image,
            base_image=base_image,
            build_definition_path=build_definition_path,
            build_definition_digest=build_definition_digest,
            reproducibility_path=reproducibility_path,
            reproducibility_digest=reproducibility_digest,
            debian_snapshot=snapshot,
            lock_path=lock_path,
            lock_digest=lock_digest,
            packages=packages,
            package_inventory_path=package_inventory_path,
            package_inventory_digest=package_inventory_digest,
            package_inventory_count=package_inventory_count,
            runtime_user=runtime_user,
            required_labels=required_labels,
            declared_executables=tuple(declared),
            sbom_path=sbom_path,
            sbom_digest=sbom_digest,
            vulnerability_scan=vulnerability_scan,
            approval_state=approval_state,
            approval_scope=approval_scope,
            approval_owner=approval_owner,
            approved_at=approved_at,
            signature=signature,
            rotation_predecessor=rotation_predecessor,
        )


@dataclass(frozen=True, slots=True)
class ToolImageDefinition:
    schema_version: str
    base_image: str
    debian_snapshot: str
    lock_digest: str
    packages: dict[str, str]
    runtime_user: str
    required_label: str

    @classmethod
    def load(cls, path: str | Path) -> "ToolImageDefinition":
        definition_path = Path(path).resolve()
        if len(definition_path.parents) < 3:
            raise ValueError("tool image definition must be inside a project")
        manifest = ToolImageManifest.load(
            definition_path,
            project_root=definition_path.parents[2],
        )
        required_label = _require_label(
            "io.xuanjipt.tool-image="
            + manifest.required_labels["io.xuanjipt.tool-image"]
        )
        return cls(
            schema_version=manifest.schema_version,
            base_image=manifest.base_image,
            debian_snapshot=manifest.debian_snapshot,
            lock_digest=manifest.lock_digest,
            packages=dict(manifest.packages),
            runtime_user=manifest.runtime_user,
            required_label=required_label,
        )


@dataclass(frozen=True, slots=True)
class VerifiedToolImage:
    image: str
    digest: str
    runtime_user: str
    required_label: str


@dataclass(frozen=True, slots=True)
class VerifiedToolImageSupplyChain:
    image: str
    digest: str
    runtime_user: str
    package_count: int
    executable_count: int
    approval_scope: str
    production_approved: bool


def load_runtime_tool_image_manifest(
    container_policy: Mapping[str, Any],
    *,
    allow_preproduction: bool,
    project_root: str | Path,
) -> ToolImageManifest:
    manifest_path = _require_relative_path(
        container_policy.get("image_manifest"), "image_manifest"
    )
    root = Path(project_root).resolve()
    resolved = (root / Path(manifest_path)).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError("image_manifest must remain inside the project") from exc
    manifest = ToolImageManifest.load(resolved, project_root=root)
    image_policy = RuntimeImagePolicy.from_mapping(container_policy)
    if image_policy.image != manifest.image:
        raise ValueError("container policy image does not match image manifest")
    if image_policy.runtime_user != manifest.runtime_user:
        raise ValueError("container policy user does not match image manifest")
    label_name, label_value = image_policy.required_label.split("=", 1)
    if manifest.required_labels.get(label_name) != label_value:
        raise ValueError("container policy label does not match image manifest")
    declared_names = {
        PurePosixPath(item.path).name for item in manifest.declared_executables
    }
    enabled_tools = {
        str(value).strip()
        for value in container_policy.get("enabled_tools", ())
        if str(value).strip()
    }
    undeclared = sorted(enabled_tools - declared_names)
    if undeclared:
        raise ValueError(
            "container policy enables undeclared executables: "
            + ", ".join(undeclared)
        )
    if manifest.approval_scope == "development" and not allow_preproduction:
        raise ValueError(
            "development-approved image requires allow_preproduction"
        )
    return manifest


def verify_tool_image_supply_chain(
    policy: Mapping[str, Any],
    manifest: ToolImageManifest,
    attributes: Mapping[str, Any],
    *,
    installed_packages: Mapping[str, str],
    executable_paths: set[str] | frozenset[str],
) -> VerifiedToolImageSupplyChain:
    container = _require_mapping(policy.get("container"), "container policy")
    policy_image = PinnedImageReference.parse(container.get("image")).image
    if policy_image != manifest.image:
        raise ValueError("container policy image does not match manifest image")
    if str(container.get("pull_policy") or "").strip().lower() != "never":
        raise ValueError("container pull_policy must be 'never'")
    policy_user = _require_non_root_user(container.get("user"))
    if policy_user != manifest.runtime_user:
        raise ValueError("container policy user does not match manifest runtime user")

    policy_label = _require_label(
        container.get("required_image_label") or _DEFAULT_REQUIRED_LABEL
    )
    label_name, label_value = policy_label.split("=", 1)
    if manifest.required_labels.get(label_name) != label_value:
        raise ValueError("container policy label does not match manifest labels")
    enabled_tools = {
        str(value).strip() for value in container.get("enabled_tools", ())
    }
    declared_names = {
        PurePosixPath(item.path).name for item in manifest.declared_executables
    }
    undeclared_tools = sorted(enabled_tools - declared_names)
    if undeclared_tools:
        raise ValueError(
            "container policy enables undeclared executables: "
            + ", ".join(undeclared_tools)
        )

    verified = verify_inspected_image(
        manifest.image,
        attributes,
        required_label=policy_label,
        require_non_root=True,
    )
    if verified.runtime_user != manifest.runtime_user:
        raise ValueError("inspected runtime user does not match manifest")
    config = _require_mapping(attributes.get("Config") or {}, "image config")
    inspected_labels = _require_mapping(config.get("Labels") or {}, "image labels")
    for name, value in manifest.required_labels.items():
        if str(inspected_labels.get(name) or "") != value:
            raise ValueError(f"inspected image label does not match manifest: {name}")

    mismatched_packages = sorted(
        name
        for name, version in manifest.packages.items()
        if str(installed_packages.get(name) or "") != version
    )
    if mismatched_packages:
        raise ValueError(
            "installed packages do not match manifest: "
            + ", ".join(mismatched_packages)
        )
    missing_executables = sorted(
        item.path
        for item in manifest.declared_executables
        if item.path not in executable_paths
    )
    if missing_executables:
        raise ValueError(
            "declared executables are missing from image: "
            + ", ".join(missing_executables)
        )
    return VerifiedToolImageSupplyChain(
        image=verified.image,
        digest=verified.digest,
        runtime_user=verified.runtime_user,
        package_count=len(manifest.packages),
        executable_count=len(manifest.declared_executables),
        approval_scope=manifest.approval_scope,
        production_approved=manifest.approval_scope == "production",
    )


def validate_disabled_development_verification(
    policy: Mapping[str, Any],
    manifest: ToolImageManifest,
    *,
    allow_disabled_development: bool,
) -> None:
    if not allow_disabled_development:
        return
    if manifest.approval_scope != "development":
        raise ValueError(
            "allow-disabled-development requires a development manifest"
        )
    real_execution = _require_mapping(
        policy.get("real_execution"), "real execution policy"
    )
    if real_execution.get("real_adapters_enabled") is not False or list(
        real_execution.get("enabled_real_tools") or []
    ):
        raise ValueError(
            "allow-disabled-development requires disabled real adapters"
        )
    routing = _require_mapping(
        policy.get("capability_routing"), "capability routing policy"
    )
    backends = _require_mapping(routing.get("backends"), "backend routing policy")
    for name, value in backends.items():
        backend = _require_mapping(value, f"backend policy {name}")
        if backend.get("enabled") is not False or list(
            backend.get("capabilities") or []
        ):
            raise ValueError(
                "allow-disabled-development requires disabled backends"
            )
    container = _require_mapping(policy.get("container"), "container policy")
    if container.get("enabled") is not False or list(
        container.get("enabled_tools") or []
    ):
        raise ValueError(
            "allow-disabled-development requires a disabled container"
        )


def verify_inspected_image(
    image_ref: str,
    attributes: Mapping[str, Any],
    *,
    required_label: str,
    require_non_root: bool,
) -> VerifiedToolImage:
    reference = PinnedImageReference.parse(image_ref)
    repo_digests = {
        str(value).strip()
        for value in attributes.get("RepoDigests", ())
        if str(value).strip()
    }
    if reference.image not in repo_digests:
        raise ValueError(
            f"local Docker image digest mismatch for {reference.image}"
        )
    config = attributes.get("Config") or {}
    runtime_user = str(config.get("User") or "").strip()
    if require_non_root:
        _require_non_root_user(runtime_user)
    label = _require_label(required_label)
    label_name, label_value = label.split("=", 1)
    labels = config.get("Labels") or {}
    if str(labels.get(label_name) or "") != label_value:
        raise ValueError(f"required image label is missing: {label}")
    return VerifiedToolImage(
        image=reference.image,
        digest=reference.digest,
        runtime_user=runtime_user,
        required_label=label,
    )


def build_tool_image_command(
    definition: ToolImageDefinition,
    *,
    tag: str,
    project_root: str | Path,
) -> tuple[str, ...]:
    normalized_tag = str(tag).strip()
    if not normalized_tag or any(char.isspace() for char in normalized_tag):
        raise ValueError("a local Docker image tag is required")
    root = Path(project_root)
    context = root / "docker" / "tools"
    command = [
        "docker",
        "build",
        "--pull=false",
        "--provenance=false",
        "--build-arg",
        f"BASE_IMAGE={definition.base_image}",
        "--build-arg",
        f"DEBIAN_SNAPSHOT={definition.debian_snapshot}",
        "--build-arg",
        f"TOOL_LOCK_SHA256={definition.lock_digest}",
    ]
    for package, version in sorted(definition.packages.items()):
        command.extend(
            (
                "--build-arg",
                f"{_package_build_arg(package)}={version}",
            )
        )
    command.extend(
        (
        "--tag",
        normalized_tag,
        "--file",
        str(context / "Dockerfile"),
        str(context),
        )
    )
    return tuple(command)


def pull_tool_image_command(image_ref: str) -> tuple[str, ...]:
    image = PinnedImageReference.parse(image_ref).image
    return "docker", "image", "pull", image


def inspect_tool_image_command(image_ref: str) -> tuple[str, ...]:
    image = PinnedImageReference.parse(image_ref).image
    return "docker", "image", "inspect", image


def inspect_unpinned_tool_image_command(image_ref: str) -> tuple[str, ...]:
    image = _require_image_argument(image_ref)
    return "docker", "image", "inspect", image


def query_installed_packages_command(
    manifest: ToolImageManifest,
) -> tuple[str, ...]:
    return (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--entrypoint",
        "dpkg-query",
        manifest.image,
        "-W",
        "-f=${Package}=${Version}\\n",
        *sorted(manifest.packages),
    )


def declared_executable_command(
    manifest: ToolImageManifest,
    executable_path: str,
) -> tuple[str, ...]:
    path = _require_absolute_posix_path(
        executable_path, "declared executable path"
    )
    if path not in {item.path for item in manifest.declared_executables}:
        raise ValueError("executable path is not declared in the image manifest")
    return (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--entrypoint",
        "/usr/bin/test",
        manifest.image,
        "-x",
        path,
    )


def built_image_reference(
    tag: str,
    attributes: Mapping[str, Any],
) -> str:
    repository = _repository_name(_require_image_argument(tag))
    matches: list[str] = []
    for value in attributes.get("RepoDigests", ()):
        try:
            reference = PinnedImageReference.parse(value)
        except ValueError:
            continue
        if reference.name == repository:
            matches.append(reference.image)
    if len(matches) != 1:
        raise ValueError(
            "built Docker image must expose exactly one matching "
            "repository digest"
        )
    return matches[0]


def main(argv: Sequence[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    default_definition = project_root / "docker" / "tools" / "image-policy.json"
    parser = argparse.ArgumentParser(
        description="Build, explicitly pull, or verify the XuanJiPT tool image."
    )
    parser.add_argument(
        "--definition",
        type=Path,
        default=default_definition,
        help="Tool image definition JSON path.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser = subparsers.add_parser("build", help="Build the local image.")
    build_parser.add_argument("--tag", required=True)
    pull_parser = subparsers.add_parser(
        "pull", help="Explicitly pull an immutable runtime image."
    )
    pull_parser.add_argument("--image", required=True)
    verify_parser = subparsers.add_parser(
        "verify", help="Verify a local immutable runtime image."
    )
    verify_parser.add_argument("--image", required=True)
    args = parser.parse_args(argv)
    definition = ToolImageDefinition.load(args.definition)

    if args.command == "build":
        subprocess.run(
            build_tool_image_command(
                definition,
                tag=args.tag,
                project_root=project_root,
            ),
            check=True,
        )
        inspected = _inspect_image(
            inspect_unpinned_tool_image_command(args.tag)
        )
        image_ref = built_image_reference(args.tag, inspected)
        verified = verify_inspected_image(
            image_ref,
            inspected,
            required_label=definition.required_label,
            require_non_root=True,
        )
        _print_verified_image(verified, tag=str(args.tag))
        return 0
    if args.command == "pull":
        subprocess.run(pull_tool_image_command(args.image), check=True)
        return 0

    inspected = _inspect_image(inspect_tool_image_command(args.image))
    verified = verify_inspected_image(
        args.image,
        inspected,
        required_label=definition.required_label,
        require_non_root=True,
    )
    _print_verified_image(verified)
    return 0


def verification_main(argv: Sequence[str] | None = None) -> int:
    from knowledge_base.loaders import load_yaml

    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="Verify the XuanJiPT tool-image supply-chain manifest."
    )
    parser.add_argument(
        "--policy",
        type=Path,
        default=project_root / "knowledge_base" / "policies" / "execution_policy.yaml",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=project_root / "docker" / "tools" / "image-policy.json",
    )
    parser.add_argument(
        "--allow-disabled-development",
        action="store_true",
        help=(
            "Allow verification of a development manifest only while every "
            "real execution path remains disabled."
        ),
    )
    args = parser.parse_args(argv)
    manifest = ToolImageManifest.load(args.manifest, project_root=project_root)
    policy = load_yaml(args.policy)
    validate_disabled_development_verification(
        policy,
        manifest,
        allow_disabled_development=args.allow_disabled_development,
    )
    inspected = _inspect_image(inspect_tool_image_command(manifest.image))
    installed_packages = _query_installed_packages(manifest)
    executable_paths = _inspect_declared_executables(manifest)
    verified = verify_tool_image_supply_chain(
        policy,
        manifest,
        inspected,
        installed_packages=installed_packages,
        executable_paths=executable_paths,
    )
    print(
        json.dumps(
            {
                "approval_scope": verified.approval_scope,
                "digest": verified.digest,
                "executable_count": verified.executable_count,
                "image": verified.image,
                "package_count": verified.package_count,
                "production_approved": verified.production_approved,
                "runtime_user": verified.runtime_user,
                "verified": True,
                "vulnerability_scan_status": manifest.vulnerability_scan["status"],
            },
            sort_keys=True,
        )
    )
    return 0


def _inspect_image(command: Sequence[str]) -> Mapping[str, Any]:
    completed = subprocess.run(
        tuple(command),
        check=True,
        capture_output=True,
        text=True,
    )
    inspected = json.loads(completed.stdout)
    if not isinstance(inspected, list) or len(inspected) != 1:
        raise ValueError("docker image inspect must return exactly one image")
    if not isinstance(inspected[0], Mapping):
        raise ValueError("docker image inspect result must be an object")
    return inspected[0]


def _print_verified_image(
    verified: VerifiedToolImage,
    *,
    tag: str | None = None,
) -> None:
    payload = {
        "image": verified.image,
        "digest": verified.digest,
        "runtime_user": verified.runtime_user,
        "required_label": verified.required_label,
        "verified": True,
    }
    if tag is not None:
        payload["tag"] = tag
    print(json.dumps(payload, sort_keys=True))


def _query_installed_packages(
    manifest: ToolImageManifest,
) -> dict[str, str]:
    completed = subprocess.run(
        query_installed_packages_command(manifest),
        check=True,
        capture_output=True,
        text=True,
    )
    installed: dict[str, str] = {}
    for line in completed.stdout.splitlines():
        if "=" not in line:
            raise ValueError("dpkg-query returned an invalid package record")
        name, version = line.split("=", 1)
        installed[name.strip()] = version.strip()
    return installed


def _inspect_declared_executables(
    manifest: ToolImageManifest,
) -> set[str]:
    available: set[str] = set()
    for declared in manifest.declared_executables:
        subprocess.run(
            declared_executable_command(manifest, declared.path),
            check=True,
            capture_output=True,
            text=True,
        )
        available.add(declared.path)
    return available


def _require_image_argument(value: object) -> str:
    image = str(value or "").strip()
    if not image or any(character.isspace() for character in image):
        raise ValueError("Docker image argument is required")
    return image


def _repository_name(value: str) -> str:
    without_digest = value.split("@", 1)[0]
    last_slash = without_digest.rfind("/")
    last_colon = without_digest.rfind(":")
    if last_colon > last_slash:
        return without_digest[:last_colon]
    return without_digest


def _package_build_arg(package: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "_", package).upper() + "_VERSION"


def _require_non_root_user(value: object) -> str:
    user = str(value or "").strip()
    primary = user.split(":", 1)[0].strip().lower()
    if not primary or primary in {"0", "root"}:
        raise ValueError("tool image must declare a non-root runtime user")
    return user


def _require_label(value: object) -> str:
    label = str(value or "").strip()
    if "=" not in label:
        raise ValueError("required image label must use name=value syntax")
    name, expected = label.split("=", 1)
    if not name.strip() or not expected.strip():
        raise ValueError("required image label must use name=value syntax")
    return f"{name.strip()}={expected.strip()}"


def _load_json_object(path: str | Path, name: str) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{name} file does not exist: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{name} must contain a JSON object")
    return payload


def _require_mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return value


def _require_string_mapping(value: object, name: str) -> dict[str, str]:
    values = _require_mapping(value, name)
    if not values:
        raise ValueError(f"{name} must not be empty")
    normalized: dict[str, str] = {}
    for raw_name, raw_value in values.items():
        key = str(raw_name or "").strip()
        item = str(raw_value or "").strip()
        if not key or not item:
            raise ValueError(f"{name} keys and values must be non-empty strings")
        normalized[key] = item
    return dict(sorted(normalized.items()))


def _require_exact_packages(value: object) -> dict[str, str]:
    packages = _require_mapping(value, "locked packages")
    if not packages:
        raise ValueError("at least one locked package is required")
    normalized: dict[str, str] = {}
    for raw_name, raw_version in sorted(packages.items()):
        name = str(raw_name or "").strip()
        version = str(raw_version or "").strip()
        if not name or any(character.isspace() for character in name):
            raise ValueError("locked package names must be non-empty")
        if (
            not version
            or version.casefold() == "latest"
            or any(token in version for token in ("*", "?", ">", "<", "="))
            or any(character.isspace() for character in version)
        ):
            raise ValueError(f"exact package version is required for {name}")
        normalized[name] = version
    return normalized


def _require_sha256(value: object, name: str) -> str:
    digest = str(value or "").strip()
    if _DIGEST_RE.fullmatch(digest) is None:
        raise ValueError(f"{name} must use sha256:<64 lowercase hex>")
    return digest


def _require_relative_path(value: object, name: str) -> str:
    raw_path = str(value or "").strip().replace("\\", "/")
    path = PurePosixPath(raw_path)
    if not raw_path or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{name} must be a repository-relative path")
    return path.as_posix()


def _require_absolute_posix_path(value: object, name: str) -> str:
    raw_path = str(value or "").strip()
    path = PurePosixPath(raw_path)
    if not raw_path or not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{name} must be an absolute normalized path")
    return path.as_posix()


def _require_positive_int(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if number <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return number


def _file_sha256(path: Path) -> str:
    try:
        payload = path.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"required supply-chain file does not exist: {path}") from exc
    return f"sha256:{sha256(payload).hexdigest()}"


def _sbom_component_versions(payload: Mapping[str, Any]) -> dict[str, set[str]]:
    values = payload.get("components")
    if not isinstance(values, list):
        raise ValueError("CycloneDX SBOM components must be a list")
    components: dict[str, set[str]] = {}
    for value in values:
        if not isinstance(value, Mapping):
            continue
        name = str(value.get("name") or "").strip()
        version = str(value.get("version") or "").strip()
        if name and version:
            components.setdefault(name, set()).add(version)
    return components


def _sbom_targets_image(payload: Mapping[str, Any], image: str) -> bool:
    metadata = payload.get("metadata")
    if not isinstance(metadata, Mapping):
        return False
    serialized = json.dumps(metadata, sort_keys=True, separators=(",", ":"))
    reference = PinnedImageReference.parse(image)
    return image in serialized or reference.digest in serialized


def _load_tsv_packages(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise ValueError(
            f"captured package inventory file does not exist: {path}"
        ) from exc
    packages: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.count("\t") != 1:
            raise ValueError("captured package inventory has an invalid record")
        name, version = (value.strip() for value in line.split("\t", 1))
        if not name or not version or name in packages:
            raise ValueError("captured package inventory has an invalid record")
        packages[name] = version
    if not packages:
        raise ValueError("captured package inventory is empty")
    return dict(sorted(packages.items()))


def _verify_vulnerability_scan(
    summary: Mapping[str, Any],
    *,
    image: str,
    project_root: Path,
) -> None:
    report_path = _require_relative_path(
        summary.get("path"), "vulnerability scan path"
    )
    report_digest = _require_sha256(
        summary.get("sha256"), "vulnerability scan digest"
    )
    resolved_report = project_root / Path(report_path)
    if _file_sha256(resolved_report) != report_digest:
        raise ValueError("vulnerability scan digest mismatch")
    report = _load_json_object(resolved_report, "vulnerability scan report")
    descriptor = _require_mapping(report.get("descriptor"), "scan descriptor")
    scanner = str(summary.get("scanner") or "").strip()
    expected_name, separator, expected_version = scanner.partition("/")
    if (
        not separator
        or str(descriptor.get("name") or "").strip() != expected_name
        or str(descriptor.get("version") or "").strip() != expected_version
    ):
        raise ValueError("vulnerability scanner identity does not match report")
    source = _require_mapping(report.get("source"), "scan source")
    target = _require_mapping(source.get("target"), "scan target")
    if str(target.get("userInput") or "").strip() != image:
        raise ValueError("vulnerability scan target does not match manifest image")
    matches = report.get("matches")
    if not isinstance(matches, list):
        raise ValueError("vulnerability scan matches must be a list")
    severity_names = ("critical", "high", "medium", "low", "negligible", "unknown")
    counts = {name: 0 for name in severity_names}
    for match in matches:
        if not isinstance(match, Mapping):
            continue
        vulnerability = match.get("vulnerability")
        if not isinstance(vulnerability, Mapping):
            continue
        severity = str(vulnerability.get("severity") or "unknown").strip().lower()
        counts[severity if severity in counts else "unknown"] += 1
    for severity, observed in counts.items():
        try:
            expected = int(summary.get(severity))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"vulnerability scan {severity} count must be an integer"
            ) from exc
        if expected != observed:
            raise ValueError(
                f"vulnerability scan {severity} count does not match report"
            )
    if str(summary.get("status") or "") == "passed" and (
        counts["critical"] or counts["high"]
    ):
        raise ValueError(
            "passed vulnerability scan cannot contain critical or high findings"
        )
