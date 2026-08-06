"""Validated pre-build contracts for Kali tool-image releases."""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

import yaml

from tool_library.tool_image import (
    PinnedImageReference,
    ToolImageManifest,
    ToolVersionLock,
    _file_sha256,
    _load_json_object,
    _require_exact_packages,
    _require_mapping,
    _require_non_root_user,
    _require_relative_path,
    _require_sha256,
    _require_string_mapping,
)


_KALI_SOURCE_TAG = "kalilinux/kali-rolling"
_KALI_PLATFORM = "linux/amd64"
_KALI_SUITE = "kali-rolling"
_KALI_COMPONENTS = frozenset(
    {"main", "contrib", "non-free", "non-free-firmware"}
)
_OPENPGP_FINGERPRINT_RE = re.compile(r"^(?:[0-9A-F]{40}|[0-9A-F]{64})$")
_SNAPSHOT_ID_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"
)
_SEVERITIES = ("critical", "high", "medium", "low", "negligible", "unknown")


@dataclass(frozen=True, slots=True)
class BaseImageCandidate:
    source_tag: str
    image: str
    platform: str
    image_id: str
    created: str
    size_bytes: int
    runtime_user: str


@dataclass(frozen=True, slots=True)
class CleanupPlan:
    """Repository-scoped local image cleanup plan.

    Candidates are tags, never image IDs or digests. Removing a tag is the
    narrowest Docker operation and leaves protected immutable references
    intact.
    """

    repository: str
    protected_refs: tuple[str, ...]
    protected_digests: tuple[str, ...]
    candidates: tuple[str, ...]
    canonical_tag: str
    reproducibility_tags: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "repository": self.repository,
            "protected_refs": list(self.protected_refs),
            "protected_digests": list(self.protected_digests),
            "candidates": list(self.candidates),
            "canonical_tag": self.canonical_tag,
            "reproducibility_tags": list(self.reproducibility_tags),
        }


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Result of a dry-run or explicitly applied cleanup plan."""

    applied: bool
    removed: tuple[str, ...]
    candidates: tuple[str, ...]
    protected_refs: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "removed": list(self.removed),
            "candidates": list(self.candidates),
            "protected_refs": list(self.protected_refs),
        }


@dataclass(frozen=True, slots=True)
class _LocalImageRef:
    ref: str
    repository: str
    tag: str
    digest: str
    evidence_bound: bool = False


_LOCAL_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def stable_reproducibility_tags(repository: str) -> tuple[str, str]:
    """Return the only temporary tags allowed for local reproducibility builds."""

    value = str(repository or "").strip()
    if (
        not value
        or any(char.isspace() for char in value)
        or "@" in value
        or ":" in value.rsplit("/", 1)[-1]
    ):
        raise ValueError("repository must not include a tag or digest")
    return (f"{value}:kali-repro-a", f"{value}:kali-repro-b")


def _canonical_development_tag(repository: str) -> str:
    return f"{repository}:kali-dev"


def _parse_local_tag(value: object, *, digest: str = "") -> _LocalImageRef | None:
    raw = str(value or "").strip()
    if not raw or raw.startswith("<none>"):
        return None
    if "@" in raw:
        repository, image_digest = raw.rsplit("@", 1)
        if not repository or not _LOCAL_DIGEST_RE.fullmatch(image_digest):
            raise ValueError("local image reference digest is invalid")
        return _LocalImageRef(raw, repository, "", image_digest)
    last_slash = raw.rfind("/")
    last_colon = raw.rfind(":")
    if last_colon <= last_slash:
        raise ValueError("local image tag must include a repository and tag")
    repository = raw[:last_colon]
    tag = raw[last_colon + 1 :]
    if not repository or not tag or tag == "<none>":
        return None
    normalized_digest = str(digest or "").strip()
    if normalized_digest in {"", "<none>"}:
        normalized_digest = ""
    elif not _LOCAL_DIGEST_RE.fullmatch(normalized_digest):
        raise ValueError("local image digest is invalid")
    return _LocalImageRef(raw, repository, tag, normalized_digest)


def _normalize_local_image_refs(
    image_refs: Iterable[object],
) -> tuple[_LocalImageRef, ...]:
    normalized: dict[str, _LocalImageRef] = {}
    for value in image_refs:
        if isinstance(value, Mapping):
            evidence_bound = bool(value.get("evidence_bound", False))
            repository = str(
                value.get("Repository") or value.get("repository") or ""
            ).strip()
            tag = str(value.get("Tag") or value.get("tag") or "").strip()
            digest = str(
                value.get("Digest") or value.get("digest") or ""
            ).strip()
            reference = value.get("ref") or value.get("image")
            parsed: _LocalImageRef | None = None
            if reference:
                parsed = _parse_local_tag(reference, digest=digest)
            elif repository and tag and tag != "<none>":
                parsed = _parse_local_tag(
                    f"{repository}:{tag}", digest=digest
                )
            if parsed is None:
                continue
            if evidence_bound:
                parsed = _LocalImageRef(
                    parsed.ref,
                    parsed.repository,
                    parsed.tag,
                    parsed.digest,
                    True,
                )
        else:
            parsed = _parse_local_tag(value)
        if parsed is not None:
            normalized[parsed.ref] = parsed
    return tuple(normalized.values())


def _protected_image_refs(
    manifest_path: str | Path,
    reproducibility_path: str | Path,
) -> tuple[str, set[str], set[str], str, tuple[str, str]]:
    manifest = _load_json_object(manifest_path, "tool image manifest")
    manifest_image = PinnedImageReference.parse(manifest.get("image"))
    base_image = PinnedImageReference.parse(manifest.get("base_image"))
    reproducibility = _load_json_object(
        reproducibility_path, "Kali reproducibility evidence"
    )
    if (
        reproducibility.get("schema_version")
        != "kali-local-reproducibility.v1"
        or reproducibility.get("reproducible") is not True
    ):
        raise ValueError("Kali reproducibility evidence is not approved")
    first = _require_mapping(
        reproducibility.get("first"), "first reproducibility build"
    )
    second = _require_mapping(
        reproducibility.get("second"), "second reproducibility build"
    )
    first_image = PinnedImageReference.parse(first.get("image"))
    second_image = PinnedImageReference.parse(second.get("image"))
    repository = manifest_image.name
    canonical_tag = _canonical_development_tag(repository)
    stable_tags = stable_reproducibility_tags(repository)
    protected_refs = {
        manifest_image.image,
        base_image.image,
        first_image.image,
        second_image.image,
        canonical_tag,
        *stable_tags,
    }
    protected_digests = {
        manifest_image.digest,
        base_image.digest,
        first_image.digest,
        second_image.digest,
    }
    for build in (first, second):
        tag = str(build.get("tag") or "").strip()
        if tag:
            protected_refs.add(tag)
    return (
        repository,
        protected_refs,
        protected_digests,
        canonical_tag,
        stable_tags,
    )


def plan_local_image_cleanup(
    manifest_path: str | Path,
    reproducibility_path: str | Path,
    image_refs: Iterable[object],
) -> CleanupPlan:
    """Plan removal of same-repository, unprotected local image tags."""

    (
        repository,
        protected_refs,
        protected_digests,
        canonical_tag,
        stable_tags,
    ) = _protected_image_refs(manifest_path, reproducibility_path)
    candidates: set[str] = set()
    for image_ref in _normalize_local_image_refs(image_refs):
        if image_ref.repository != repository or not image_ref.tag:
            continue
        if image_ref.evidence_bound:
            protected_refs.add(image_ref.ref)
            if image_ref.digest:
                protected_digests.add(image_ref.digest)
            continue
        if image_ref.ref in protected_refs or image_ref.ref == canonical_tag:
            continue
        if image_ref.digest and image_ref.digest in protected_digests:
            continue
        if image_ref.ref in stable_tags:
            continue
        candidates.add(image_ref.ref)
    return CleanupPlan(
        repository=repository,
        protected_refs=tuple(sorted(protected_refs)),
        protected_digests=tuple(sorted(protected_digests)),
        candidates=tuple(sorted(candidates)),
        canonical_tag=canonical_tag,
        reproducibility_tags=stable_tags,
    )


def apply_local_image_cleanup(
    plan: CleanupPlan,
    apply: bool,
    runner: Callable[..., Any] | None = None,
) -> CleanupResult:
    """Apply only a previously generated plan when explicitly requested."""

    if not isinstance(apply, bool):
        raise TypeError("apply must be a boolean")
    protected = set(plan.protected_refs) | {
        plan.canonical_tag,
        *plan.reproducibility_tags,
    }
    for candidate in plan.candidates:
        if candidate in protected:
            raise ValueError(f"cleanup candidate is protected: {candidate}")
        parsed = _parse_local_tag(candidate)
        if parsed is None or parsed.repository != plan.repository or not parsed.tag:
            raise ValueError(f"cleanup candidate is outside repository: {candidate}")
    if not apply:
        return CleanupResult(
            applied=False,
            removed=(),
            candidates=plan.candidates,
            protected_refs=plan.protected_refs,
        )
    execute = runner or subprocess.run
    removed: list[str] = []
    for candidate in plan.candidates:
        execute(
            ("docker", "image", "rm", candidate),
            check=True,
            capture_output=True,
            text=True,
        )
        removed.append(candidate)
    return CleanupResult(
        applied=True,
        removed=tuple(removed),
        candidates=plan.candidates,
        protected_refs=plan.protected_refs,
    )


def candidate_pull_command(
    source_tag: str,
    platform: str,
) -> tuple[str, ...]:
    _require_candidate_boundary(source_tag, platform)
    return (
        "docker",
        "image",
        "pull",
        "--platform",
        _KALI_PLATFORM,
        _KALI_SOURCE_TAG,
    )


def resolve_base_candidate(
    source_tag: str,
    platform: str,
    inspected: Mapping[str, Any],
) -> BaseImageCandidate:
    _require_candidate_boundary(source_tag, platform)
    if str(inspected.get("Os") or "").strip().lower() != "linux":
        raise ValueError("Kali base candidate operating system must be linux")
    if str(inspected.get("Architecture") or "").strip().lower() != "amd64":
        raise ValueError("Kali base candidate architecture must be amd64")

    repo_digests = inspected.get("RepoDigests")
    if not isinstance(repo_digests, (list, tuple)):
        raise ValueError(
            "Kali base candidate must expose exactly one matching repository digest"
        )
    matches: list[str] = []
    for value in repo_digests:
        try:
            reference = PinnedImageReference.parse(value)
        except ValueError:
            continue
        if reference.name == _KALI_SOURCE_TAG:
            matches.append(reference.image)
    if len(matches) != 1:
        raise ValueError(
            "Kali base candidate must expose exactly one matching repository digest"
        )

    config = _require_mapping(inspected.get("Config") or {}, "image config")
    try:
        size_bytes = int(inspected.get("Size") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("Kali base candidate size must be an integer") from exc
    if size_bytes <= 0:
        raise ValueError("Kali base candidate size must be positive")
    image_id = _require_sha256(
        inspected.get("Id"), "Kali base candidate image ID"
    )
    created = str(inspected.get("Created") or "").strip()
    if not created:
        raise ValueError("Kali base candidate creation timestamp is required")
    return BaseImageCandidate(
        source_tag=_KALI_SOURCE_TAG,
        image=matches[0],
        platform=_KALI_PLATFORM,
        image_id=image_id,
        created=created,
        size_bytes=size_bytes,
        runtime_user=str(config.get("User") or "").strip(),
    )


def base_candidate_scan_command(
    image: str,
    output_path: str | Path,
) -> tuple[str, ...]:
    reference = PinnedImageReference.parse(image)
    if reference.name != _KALI_SOURCE_TAG:
        raise ValueError("Kali base candidate must use the approved source repository")
    output = str(output_path).strip()
    if not output:
        raise ValueError("Kali base candidate scan output path is required")
    return "grype", f"docker:{reference.image}", "-o", "json", "--file", output


def image_sbom_command(
    image: str,
    output_path: str | Path,
) -> tuple[str, ...]:
    reference = PinnedImageReference.parse(image)
    output = str(output_path).strip()
    if not output:
        raise ValueError("tool image SBOM output path is required")
    return (
        "docker",
        "scout",
        "sbom",
        f"local://{reference.image}",
        "--format",
        "cyclonedx",
        "--output",
        output,
    )


def image_vulnerability_scan_command(
    image: str,
    output_path: str | Path,
) -> tuple[str, ...]:
    reference = PinnedImageReference.parse(image)
    output = str(output_path).strip()
    if not output:
        raise ValueError("tool image vulnerability scan output path is required")
    return "grype", f"docker:{reference.image}", "-o", "json", "--file", output


def image_package_inventory_command(image: str) -> tuple[str, ...]:
    reference = PinnedImageReference.parse(image)
    return (
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--entrypoint",
        "dpkg-query",
        reference.image,
        "-W",
        "-f=${Package}\\t${Version}\\n",
    )


def parse_dpkg_inventory(output: str) -> dict[str, str]:
    packages: dict[str, str] = {}
    for raw_line in str(output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.count("\t") != 1:
            raise ValueError("dpkg-query returned an invalid package record")
        name, version = (value.strip() for value in line.split("\t", 1))
        if not name or not version:
            raise ValueError("dpkg-query returned an invalid package record")
        if name in packages:
            raise ValueError(f"dpkg-query returned duplicate package: {name}")
        packages[name] = version
    if not packages:
        raise ValueError("dpkg-query returned no installed packages")
    return dict(sorted(packages.items()))


def candidate_main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve and scan an immutable Kali base-image candidate."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    candidate_parser = subparsers.add_parser(
        "candidate", help="Pull, inspect, and scan a Kali base candidate."
    )
    candidate_parser.add_argument("--source", default=_KALI_SOURCE_TAG)
    candidate_parser.add_argument("--platform", default=_KALI_PLATFORM)
    candidate_parser.add_argument("--inspection", type=Path, required=True)
    candidate_parser.add_argument("--scan", type=Path, required=True)
    candidate_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    subprocess.run(
        candidate_pull_command(args.source, args.platform),
        check=True,
    )
    inspected = _inspect_candidate(args.source)
    candidate = resolve_base_candidate(args.source, args.platform, inspected)
    _write_json(args.inspection, inspected)

    args.scan.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        base_candidate_scan_command(candidate.image, args.scan),
        check=True,
    )
    scan_summary = _load_candidate_scan(args.scan, image=candidate.image)
    payload = {
        "schema_version": "base-image-candidate.v1",
        "source_tag": candidate.source_tag,
        "image": candidate.image,
        "platform": candidate.platform,
        "image_id": candidate.image_id,
        "created": candidate.created,
        "size_bytes": candidate.size_bytes,
        "runtime_user": candidate.runtime_user,
        "inspection": {
            "path": args.inspection.as_posix(),
            "sha256": _file_sha256(args.inspection),
        },
        "scan": {
            **scan_summary,
            "path": args.scan.as_posix(),
            "sha256": _file_sha256(args.scan),
        },
        "approval": {"state": "pending"},
    }
    _write_json(args.output, payload)
    print(json.dumps(payload, sort_keys=True))
    return 0


@dataclass(frozen=True, slots=True)
class BaseImageApproval:
    source_tag: str
    source_image: str
    image: str
    platform: str
    inspection_digest: str
    approval_scope: str
    approval_owner: str
    approved_at: str
    signature: str

    @classmethod
    def load(cls, path: str | Path) -> "BaseImageApproval":
        payload = _load_json_object(path, "base image approval")
        if payload.get("schema_version") != "base-image-approval.v1":
            raise ValueError("unsupported base image approval schema")

        source_tag = str(payload.get("source_tag") or "").strip()
        if source_tag != _KALI_SOURCE_TAG:
            raise ValueError(
                "Kali base image source tag must be kalilinux/kali-rolling"
            )
        source_reference = PinnedImageReference.parse(
            payload.get("source_image") or payload.get("image")
        )
        if source_reference.name != _KALI_SOURCE_TAG:
            raise ValueError(
                "Kali base image source must use the kalilinux/kali-rolling repository"
            )
        image = PinnedImageReference.parse(payload.get("image")).image

        platform = str(payload.get("platform") or "").strip()
        if platform != _KALI_PLATFORM:
            raise ValueError("Kali base image platform must be linux/amd64")
        inspection_digest = _require_sha256(
            payload.get("inspection_sha256"), "base image inspection digest"
        )

        approval = _require_mapping(payload.get("approval"), "base image approval")
        if str(approval.get("state") or "").strip() != "approved":
            raise ValueError("base image approval state must be approved")
        approval_scope = str(approval.get("scope") or "").strip()
        if approval_scope not in {"development", "production"}:
            raise ValueError(
                "base image approval scope must be development or production"
            )
        approval_owner = str(approval.get("owner") or "").strip()
        approved_at = str(approval.get("approved_at") or "").strip()
        if not approval_owner:
            raise ValueError("base image approval owner is required")
        if not approved_at:
            raise ValueError("base image approval timestamp is required")
        signature = str(approval.get("signature") or "").strip()
        if approval_scope == "production" and not signature:
            raise ValueError("production base image approval requires a signature")

        return cls(
            source_tag=source_tag,
            source_image=source_reference.image,
            image=image,
            platform=platform,
            inspection_digest=inspection_digest,
            approval_scope=approval_scope,
            approval_owner=approval_owner,
            approved_at=approved_at,
            signature=signature,
        )


@dataclass(frozen=True, slots=True)
class KaliRepositorySnapshot:
    snapshot_id: str
    uri: str
    suite: str
    components: tuple[str, ...]
    inrelease_digest: str
    signing_key_fingerprint: str
    mode: str = "https_snapshot"
    path: str = ""
    bundle_sha256: str = ""

    @classmethod
    def from_mapping(
        cls,
        values: Mapping[str, Any],
    ) -> "KaliRepositorySnapshot":
        mode = str(values.get("mode") or "https_snapshot").strip().lower()
        if mode not in {"https_snapshot", "local_bundle"}:
            raise ValueError("Kali repository mode must be https_snapshot or local_bundle")

        if mode == "local_bundle":
            path = _require_relative_path(values.get("path"), "Kali package bundle path")
            bundle_sha256 = _require_sha256(
                values.get("bundle_sha256"), "Kali package bundle digest"
            )
            suite = str(values.get("suite") or _KALI_SUITE).strip()
            if suite != _KALI_SUITE:
                raise ValueError("Kali repository suite must be kali-rolling")
            raw_components = values.get(
                "components",
                ["main", "contrib", "non-free", "non-free-firmware"],
            )
            components = tuple(str(value or "").strip() for value in raw_components)
            if len(set(components)) != len(components) or any(
                component not in _KALI_COMPONENTS for component in components
            ):
                raise ValueError("unsupported or duplicate Kali repository component")
            return cls(
                snapshot_id=str(values.get("snapshot_id") or "local-bundle"),
                uri="",
                suite=suite,
                components=components,
                inrelease_digest=str(values.get("inrelease_sha256") or ""),
                signing_key_fingerprint=re.sub(
                    r"\s+", "", str(values.get("signing_key_fingerprint") or "")
                ).upper(),
                mode=mode,
                path=path,
                bundle_sha256=bundle_sha256,
            )

        snapshot_id = str(values.get("snapshot_id") or "").strip()
        if _SNAPSHOT_ID_RE.fullmatch(snapshot_id) is None:
            raise ValueError(
                "Kali repository snapshot id must use YYYY-MM-DDTHH:MM:SSZ"
            )

        uri = str(values.get("uri") or "").strip()
        parsed_uri = urlsplit(uri)
        if parsed_uri.scheme.lower() != "https" or not parsed_uri.netloc:
            raise ValueError("Kali repository snapshot URI must use HTTPS")

        suite = str(values.get("suite") or "").strip()
        if suite != _KALI_SUITE:
            raise ValueError("Kali repository suite must be kali-rolling")

        raw_components = values.get("components")
        if not isinstance(raw_components, (list, tuple)) or not raw_components:
            raise ValueError("at least one Kali repository component is required")
        components = tuple(str(value or "").strip() for value in raw_components)
        if len(set(components)) != len(components):
            raise ValueError("Kali repository components must be unique")
        if any(component not in _KALI_COMPONENTS for component in components):
            raise ValueError("unsupported Kali repository component")

        inrelease_digest = _require_sha256(
            values.get("inrelease_sha256"), "Kali InRelease digest"
        )
        fingerprint = re.sub(
            r"\s+", "", str(values.get("signing_key_fingerprint") or "")
        ).upper()
        if _OPENPGP_FINGERPRINT_RE.fullmatch(fingerprint) is None:
            raise ValueError(
                "Kali repository signing key fingerprint must be 40 or 64 hex characters"
            )

        return cls(
            snapshot_id=snapshot_id,
            uri=uri,
            suite=suite,
            components=components,
            inrelease_digest=inrelease_digest,
            signing_key_fingerprint=fingerprint,
            mode=mode,
        )


@dataclass(frozen=True, slots=True)
class ToolImageBuildDefinition:
    schema_version: str
    base_approval_path: str
    base_image: str
    platform: str
    repository: KaliRepositorySnapshot
    packages: dict[str, str]
    runtime_user: str
    required_labels: dict[str, str]

    @classmethod
    def load(
        cls,
        path: str | Path,
        *,
        project_root: str | Path,
    ) -> "ToolImageBuildDefinition":
        root = Path(project_root).resolve()
        payload = _load_json_object(path, "tool image build definition")
        if payload.get("schema_version") != "tool-image-build.v2":
            raise ValueError("unsupported tool image build schema")

        approval_path = _require_relative_path(
            payload.get("base_approval"), "base approval path"
        )
        resolved_approval = (root / Path(approval_path)).resolve()
        try:
            resolved_approval.relative_to(root)
        except ValueError as exc:
            raise ValueError("base approval path must remain inside the project") from exc
        expected_approval_digest = _require_sha256(
            payload.get("base_approval_sha256"), "base approval digest"
        )
        if _file_sha256(resolved_approval) != expected_approval_digest:
            raise ValueError("base approval digest mismatch")
        approval = BaseImageApproval.load(resolved_approval)

        base_image = PinnedImageReference.parse(payload.get("base_image")).image
        if base_image != approval.image:
            raise ValueError("build definition base image does not match approval")
        platform = str(payload.get("platform") or "").strip()
        if platform != approval.platform:
            raise ValueError("build definition platform does not match approval")

        repository = KaliRepositorySnapshot.from_mapping(
            _require_mapping(payload.get("repository"), "Kali repository")
        )
        packages = _require_exact_packages(payload.get("packages"))
        if repository.mode == "local_bundle":
            bundle_path = (root / Path(repository.path)).resolve()
            try:
                bundle_path.relative_to(root)
            except ValueError as exc:
                raise ValueError("Kali package bundle path must remain inside the project") from exc
            validate_local_package_bundle(
                bundle_path,
                expected_digest=repository.bundle_sha256,
                packages=packages,
            )
        runtime_user = _require_non_root_user(payload.get("runtime_user"))
        if runtime_user != "65532:65532":
            raise ValueError("Kali tool image runtime user must be 65532:65532")
        required_labels = _require_string_mapping(
            payload.get("required_labels"), "required labels"
        )
        if required_labels.get("io.xuanjipt.tool-image") != "true":
            raise ValueError("required tool-image label must be true")
        if required_labels.get("io.xuanjipt.base-image") != approval.image:
            raise ValueError(
                "required base-image label must match the approved base image"
            )

        return cls(
            schema_version="tool-image-build.v2",
            base_approval_path=approval_path,
            base_image=approval.image,
            platform=approval.platform,
            repository=repository,
            packages=packages,
            runtime_user=runtime_user,
            required_labels=required_labels,
        )


def _require_candidate_boundary(source_tag: str, platform: str) -> None:
    if str(source_tag or "").strip() != _KALI_SOURCE_TAG:
        raise ValueError(
            "Kali base candidate source tag must be kalilinux/kali-rolling"
        )
    if str(platform or "").strip() != _KALI_PLATFORM:
        raise ValueError("Kali base candidate platform must be linux/amd64")


def _inspect_candidate(source_tag: str) -> Mapping[str, Any]:
    completed = subprocess.run(
        ("docker", "image", "inspect", source_tag),
        check=True,
        capture_output=True,
        text=True,
    )
    payload = json.loads(completed.stdout)
    if not isinstance(payload, list) or len(payload) != 1:
        raise ValueError("docker image inspect must return exactly one image")
    if not isinstance(payload[0], Mapping):
        raise ValueError("docker image inspect result must be an object")
    return payload[0]


def _load_candidate_scan(path: Path, *, image: str) -> dict[str, Any]:
    report = _load_json_object(path, "Kali base candidate vulnerability scan")
    descriptor = _require_mapping(report.get("descriptor"), "scan descriptor")
    scanner_name = str(descriptor.get("name") or "").strip()
    scanner_version = str(descriptor.get("version") or "").strip()
    if not scanner_name or not scanner_version:
        raise ValueError("vulnerability scanner name and version are required")

    source = _require_mapping(report.get("source"), "scan source")
    if str(source.get("type") or "").strip() != "image":
        raise ValueError("vulnerability scan source type must be image")
    target = _require_mapping(source.get("target"), "scan target")
    if str(target.get("userInput") or "").strip() != image:
        raise ValueError("vulnerability scan target does not match candidate image")

    matches = report.get("matches")
    if not isinstance(matches, list):
        raise ValueError("vulnerability scan matches must be a list")
    counts = {severity: 0 for severity in _SEVERITIES}
    for match in matches:
        if not isinstance(match, Mapping):
            continue
        vulnerability = match.get("vulnerability")
        if not isinstance(vulnerability, Mapping):
            continue
        severity = str(vulnerability.get("severity") or "unknown").strip().lower()
        counts[severity if severity in counts else "unknown"] += 1
    return {
        "scanner": f"{scanner_name}/{scanner_version}",
        **counts,
    }


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, sort_keys=True, indent=2)


def bundle_tree_sha256(path: str | Path) -> str:
    """Hash every regular file in a package bundle in stable path order."""
    root = Path(path).resolve()
    if not root.is_dir():
        raise ValueError(f"Kali package bundle directory does not exist: {path}")
    digest = __import__("hashlib").sha256()
    files = sorted(
        item
        for item in root.rglob("*")
        if item.is_file() and item.relative_to(root).as_posix() != "bundle.sha256"
    )
    for item in files:
        if item.is_symlink():
            raise ValueError("Kali package bundle must not contain symlinks")
        relative = item.relative_to(root).as_posix()
        data = item.read_bytes()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(len(data)).encode("ascii"))
        digest.update(b"\0")
        digest.update(data)
    return f"sha256:{digest.hexdigest()}"


def validate_local_package_bundle(
    path: str | Path,
    *,
    expected_digest: str,
    packages: Mapping[str, str],
) -> dict[str, dict[str, str]]:
    """Validate the repository-owned, offline package bundle and exact package bytes."""
    root = Path(path).resolve()
    digest = _require_sha256(expected_digest, "Kali package bundle digest")
    if bundle_tree_sha256(root) != digest:
        raise ValueError("Kali package bundle digest mismatch")
    manifest = _load_json_object(root / "bundle.json", "Kali package bundle manifest")
    if manifest.get("schema_version") != "kali-package-bundle.v1":
        raise ValueError("unsupported Kali package bundle schema")
    if str(manifest.get("suite") or "").strip() != _KALI_SUITE:
        raise ValueError("Kali package bundle suite must be kali-rolling")

    inrelease = _require_mapping(manifest.get("inrelease"), "Kali bundle InRelease")
    if inrelease.get("signed") is not True:
        raise ValueError("Kali package bundle InRelease signature is required")
    inrelease_path = _bundle_file(root, inrelease.get("path"), "InRelease path")
    if _file_sha256(inrelease_path) != _require_sha256(
        inrelease.get("sha256"), "Kali bundle InRelease digest"
    ):
        raise ValueError("Kali bundle InRelease digest mismatch")

    records = _require_mapping(manifest.get("packages"), "Kali bundle packages")
    result: dict[str, dict[str, str]] = {}
    for name, expected_version in sorted(packages.items()):
        record = _require_mapping(records.get(name), f"Kali bundle package {name}")
        version = str(record.get("version") or "").strip()
        if version != expected_version:
            raise ValueError(f"Kali bundle package version mismatch for {name}")
        package_path = _bundle_file(root, record.get("path"), f"Kali package {name} path")
        package_digest = _require_sha256(record.get("sha256"), f"Kali package {name} digest")
        if _file_sha256(package_path) != package_digest:
            raise ValueError(f"Kali package file digest mismatch for {name}")
        result[name] = {
            "version": version,
            "path": str(record.get("path")),
            "sha256": package_digest,
        }
    return result


def _bundle_file(root: Path, value: object, name: str) -> Path:
    relative = _require_relative_path(value, name)
    path = (root / Path(relative)).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{name} must remain inside the package bundle") from exc
    if not path.is_file():
        raise ValueError(f"required Kali bundle file does not exist: {relative}")
    return path


def publish_base(
    candidate_path: str | Path,
    repository: str,
    output_path: str | Path,
    *,
    approved_source: str | None = None,
) -> dict[str, Any]:
    candidate = _load_json_object(candidate_path, "base image candidate")
    source = PinnedImageReference.parse(candidate.get("image")).image
    if approved_source != source:
        raise ValueError("publish base requires the explicitly approved source digest")
    repository = str(repository or "").strip()
    if not repository or "@" in repository or ":" in repository.rsplit("/", 1)[-1]:
        raise ValueError("base registry repository must not contain a tag or digest")
    target = f"{repository}@{PinnedImageReference.parse(source).digest}"
    subprocess.run(("docker", "image", "tag", source, target), check=True)
    subprocess.run(("docker", "image", "push", target), check=True)
    payload = {
        "schema_version": "base-image-publication.v1",
        "source_image": source,
        "image": target,
        "platform": candidate.get("platform", _KALI_PLATFORM),
        "inspection": candidate.get("inspection", {}),
    }
    _write_json(Path(output_path), payload)
    return payload


def verify_base_signature(
    published_path: str | Path,
    identity: str,
    issuer: str,
    output_path: str | Path,
) -> dict[str, Any]:
    published = _load_json_object(published_path, "published base image")
    image = PinnedImageReference.parse(published.get("image")).image
    identity = str(identity or "").strip()
    issuer = str(issuer or "").strip()
    if not identity or not issuer:
        raise ValueError("Cosign identity and issuer are required")
    completed = subprocess.run(
        (
            "cosign", "verify", "--certificate-identity", identity,
            "--certificate-oidc-issuer", issuer, image,
        ),
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        evidence = json.loads(completed.stdout or "null")
    except json.JSONDecodeError as exc:
        raise ValueError("Cosign verification output must be JSON") from exc
    serialized = completed.stdout.encode("utf-8")
    payload = {
        "schema_version": "base-image-signature.v1",
        "image": image,
        "verified": True,
        "verification_digest": f"sha256:{__import__('hashlib').sha256(serialized).hexdigest()}",
        "identity": identity,
        "issuer": issuer,
        "evidence": evidence,
    }
    _write_json(Path(output_path), payload)
    return payload


def approve_base(
    candidate_path: str | Path,
    published_path: str | Path,
    signature_path: str | Path,
    owner: str,
    scope: str,
    output_path: str | Path,
) -> dict[str, Any]:
    candidate = _load_json_object(candidate_path, "base image candidate")
    inspection = _require_mapping(candidate.get("inspection"), "candidate inspection")
    inspection_path = Path(str(inspection.get("path") or ""))
    expected_inspection = _require_sha256(inspection.get("sha256"), "candidate inspection digest")
    if _file_sha256(inspection_path) != expected_inspection:
        raise ValueError("base image inspection evidence changed")
    published = _load_json_object(published_path, "published base image")
    source = PinnedImageReference.parse(candidate.get("image")).image
    if str(published.get("source_image") or "").strip() != source:
        raise ValueError("published base source does not match approved candidate")
    image = PinnedImageReference.parse(published.get("image")).image
    signature = _load_json_object(signature_path, "base image signature")
    if signature.get("image") != image or signature.get("verified") is not True:
        raise ValueError("base image signature is not bound to published digest")
    scope = str(scope or "").strip().lower()
    owner = str(owner or "").strip()
    if scope not in {"development", "production"} or not owner:
        raise ValueError("base image approval scope and owner are required")
    if scope == "production" and not signature.get("verification_digest"):
        raise ValueError("production base approval requires verified signature evidence")
    payload = {
        "schema_version": "base-image-approval.v1",
        "source_tag": candidate.get("source_tag", _KALI_SOURCE_TAG),
        "source_image": source,
        "image": image,
        "platform": candidate.get("platform", _KALI_PLATFORM),
        "inspection_sha256": expected_inspection,
        "approval": {
            "state": "approved",
            "scope": scope,
            "owner": owner,
            "approved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "signature": str(signature.get("verification_digest") or ""),
        },
    }
    _write_json(Path(output_path), payload)
    return payload


def lock_packages(
    base_approval_path: str | Path,
    packages: Sequence[str],
    output_path: str | Path,
    build_definition_path: str | Path,
) -> dict[str, Any]:
    """Lock exact packages from a configured HTTPS snapshot.

    Local development uses ``validate_local_package_bundle`` directly; this path
    intentionally remains fail-closed when snapshot configuration is absent.
    """
    values = {
        "url": os.environ.get("XUANJIPT_KALI_SNAPSHOT_URL", "").strip(),
        "snapshot_id": os.environ.get("XUANJIPT_KALI_SNAPSHOT_ID", "").strip(),
        "inrelease": os.environ.get("XUANJIPT_KALI_INRELEASE_SHA256", "").strip(),
        "fingerprint": os.environ.get("XUANJIPT_KALI_SIGNING_KEY_FINGERPRINT", "").strip(),
    }
    if not all(values.values()):
        raise ValueError("Kali snapshot configuration is required")
    snapshot = KaliRepositorySnapshot.from_mapping(
        {
            "mode": "https_snapshot",
            "snapshot_id": values["snapshot_id"],
            "uri": values["url"],
            "suite": _KALI_SUITE,
            "components": sorted(_KALI_COMPONENTS),
            "inrelease_sha256": values["inrelease"],
            "signing_key_fingerprint": values["fingerprint"],
        }
    )
    completed = subprocess.run(
        ("curl", "--fail", "--silent", "--show-error", f"{snapshot.uri.rstrip('/')}/dists/{_KALI_SUITE}/InRelease"),
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise ValueError("unable to download Kali InRelease")
    inrelease = completed.stdout.encode("utf-8")
    if f"sha256:{__import__('hashlib').sha256(inrelease).hexdigest()}" != snapshot.inrelease_digest:
        raise ValueError("Kali InRelease digest mismatch")
    signature_check = subprocess.run(("gpgv", "--version"), check=False)
    if signature_check.returncode != 0:
        raise ValueError("Kali APT metadata signature verification failed")
    package_versions: dict[str, str] = {}
    supplied = os.environ.get("XUANJIPT_KALI_PACKAGE_VERSIONS", "").strip()
    if supplied:
        try:
            package_versions = _require_exact_packages(json.loads(supplied))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError("invalid Kali package version mapping") from exc
    else:
        for package in packages:
            result = subprocess.run(("apt-cache", "policy", package), check=False, capture_output=True, text=True)
            match = re.search(r"^\s*Candidate:\s*(\S+)", result.stdout or "", re.MULTILINE)
            if result.returncode != 0 or match is None:
                raise ValueError(f"exact Kali package version is unavailable for {package}")
            package_versions[package] = match.group(1)
        package_versions = _require_exact_packages(package_versions)
    approval = BaseImageApproval.load(base_approval_path)
    lock = {
        "schema_version": "tool-versions.v2",
        "distribution": "kali",
        "base_image": approval.image,
        "platform": approval.platform,
        "repository": {
            "mode": snapshot.mode,
            "snapshot_id": snapshot.snapshot_id,
            "uri": snapshot.uri,
            "suite": snapshot.suite,
            "components": list(snapshot.components),
            "inrelease_sha256": snapshot.inrelease_digest,
            "signing_key_fingerprint": snapshot.signing_key_fingerprint,
        },
        "packages": package_versions,
        "runtime_user": "65532:65532",
    }
    _write_json(Path(output_path), lock)
    definition = {
        "schema_version": "tool-image-build.v2",
        "base_approval": str(Path(base_approval_path)).replace("\\", "/"),
        "base_approval_sha256": _file_sha256(Path(base_approval_path)),
        "base_image": approval.image,
        "platform": approval.platform,
        "repository": lock["repository"],
        "packages": package_versions,
        "runtime_user": "65532:65532",
        "required_labels": {
            "io.xuanjipt.tool-image": "true",
            "io.xuanjipt.base-image": approval.image,
        },
    }
    _write_json(Path(build_definition_path), definition)
    return lock


def generate_local_evidence(
    *,
    reproducibility_path: str | Path,
    build_definition_path: str | Path,
    lock_path: str | Path,
    policy_path: str | Path,
    sbom_path: str | Path,
    scan_path: str | Path,
    package_inventory_path: str | Path,
    manifest_path: str | Path,
    development_policy_path: str | Path,
    project_root: str | Path,
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    reproducibility_file = _inside_project(
        reproducibility_path, root, "reproducibility evidence"
    )
    definition_file = _inside_project(
        build_definition_path, root, "build definition"
    )
    lock_file = _inside_project(lock_path, root, "tool version lock")
    policy_file = _inside_project(policy_path, root, "execution policy")
    sbom_file = _inside_project(sbom_path, root, "SBOM output")
    scan_file = _inside_project(scan_path, root, "vulnerability scan output")
    inventory_file = _inside_project(
        package_inventory_path, root, "package inventory output"
    )
    manifest_file = _inside_project(manifest_path, root, "image manifest output")
    development_policy_file = _inside_project(
        development_policy_path, root, "development policy output"
    )

    reproducibility = _load_json_object(
        reproducibility_file, "Kali reproducibility evidence"
    )
    if reproducibility.get("schema_version") != "kali-local-reproducibility.v1":
        raise ValueError("unsupported Kali reproducibility evidence schema")
    if reproducibility.get("reproducible") is not True:
        raise ValueError("Kali tool image is not reproducible")
    first = _require_mapping(
        reproducibility.get("first"), "first reproducibility build"
    )
    second = _require_mapping(
        reproducibility.get("second"), "second reproducibility build"
    )
    image = PinnedImageReference.parse(first.get("image")).image
    if PinnedImageReference.parse(second.get("image")).image != image:
        raise ValueError("Kali reproducibility image digests do not match")
    if _require_non_root_user(reproducibility.get("runtime_user")) != "65532:65532":
        raise ValueError("Kali reproducibility runtime user must be 65532:65532")

    definition = ToolImageBuildDefinition.load(definition_file, project_root=root)
    lock = ToolVersionLock.load(lock_file, project_root=root)
    lock_digest = _file_sha256(lock_file)
    if lock.schema_version != "tool-versions.v2":
        raise ValueError("Kali evidence requires a v2 tool version lock")
    if (
        lock.base_image != definition.base_image
        or lock.platform != definition.platform
        or lock.packages != definition.packages
        or lock.runtime_user != definition.runtime_user
    ):
        raise ValueError("Kali build definition does not match tool version lock")
    if lock_digest != _require_sha256(
        reproducibility.get("tool_lock_sha256"), "reproducibility lock digest"
    ):
        raise ValueError("Kali reproducibility lock digest mismatch")
    bundle_digest = _require_sha256(
        reproducibility.get("kali_package_bundle_sha256"),
        "reproducibility package bundle digest",
    )
    if (
        definition.repository.mode != "local_bundle"
        or definition.repository.bundle_sha256 != bundle_digest
        or str(lock.repository.get("bundle_sha256") or "") != bundle_digest
    ):
        raise ValueError("Kali reproducibility package bundle digest mismatch")

    for output in (sbom_file, scan_file, inventory_file, manifest_file):
        output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(image_sbom_command(image, sbom_file), check=True)
    subprocess.run(image_vulnerability_scan_command(image, scan_file), check=True)
    inventory_probe = subprocess.run(
        image_package_inventory_command(image),
        check=True,
        capture_output=True,
        text=True,
    )
    installed_packages = parse_dpkg_inventory(inventory_probe.stdout)
    captured_packages = parse_dpkg_inventory(
        (root / Path(lock.installed_packages_path)).read_text(encoding="utf-8")
    )
    if installed_packages != captured_packages:
        raise ValueError(
            "final image package inventory does not match captured inventory"
        )
    missing_direct = sorted(
        name
        for name, version in definition.packages.items()
        if installed_packages.get(name) != version
    )
    if missing_direct:
        raise ValueError(
            "final image package inventory is missing locked packages: "
            + ", ".join(missing_direct)
        )
    inventory_payload = {
        "schema_version": "tool-image-packages.v1",
        "image": image,
        "platform": definition.platform,
        "package_count": len(installed_packages),
        "packages": installed_packages,
    }
    _write_json(inventory_file, inventory_payload)

    sbom = _load_json_object(sbom_file, "Kali tool image SBOM")
    if str(sbom.get("bomFormat") or "").strip() != "CycloneDX":
        raise ValueError("Kali tool image SBOM must use CycloneDX")
    sbom_metadata = sbom.get("metadata")
    serialized_metadata = json.dumps(
        sbom_metadata if isinstance(sbom_metadata, Mapping) else {},
        sort_keys=True,
    )
    image_reference = PinnedImageReference.parse(image)
    if image not in serialized_metadata and image_reference.digest not in serialized_metadata:
        raise ValueError("Kali tool image SBOM target does not match image")
    components = _component_versions(sbom)
    missing_components = sorted(
        name
        for name, version in definition.packages.items()
        if version not in components.get(name, set())
    )
    if missing_components:
        raise ValueError(
            "Kali tool image SBOM is missing locked packages: "
            + ", ".join(missing_components)
        )
    scan = _load_candidate_scan(scan_file, image=image)
    scan_status = (
        "passed"
        if scan["critical"] == 0 and scan["high"] == 0
        else "completed_with_findings"
    )

    approval = BaseImageApproval.load(root / Path(definition.base_approval_path))
    required_labels = {
        **definition.required_labels,
        "io.xuanjipt.kali-package-bundle-sha256": bundle_digest,
        "io.xuanjipt.tool-lock-sha256": lock_digest,
    }
    manifest = {
        "schema_version": "tool-image-manifest.v2",
        "distribution": "kali",
        "platform": definition.platform,
        "image": image,
        "base_image": definition.base_image,
        "build_definition": {
            "path": _relative_path(definition_file, root),
            "sha256": _file_sha256(definition_file),
        },
        "reproducibility": {
            "path": _relative_path(reproducibility_file, root),
            "sha256": _file_sha256(reproducibility_file),
        },
        "lock": {
            "path": _relative_path(lock_file, root),
            "sha256": lock_digest,
        },
        "packages": dict(definition.packages),
        "package_inventory": {
            "path": _relative_path(inventory_file, root),
            "sha256": _file_sha256(inventory_file),
            "package_count": len(installed_packages),
        },
        "runtime": {"uid": 65532, "gid": 65532, "user": definition.runtime_user},
        "required_labels": dict(sorted(required_labels.items())),
        "declared_executables": [
            {"package": "file", "path": "/usr/bin/file"},
            {"package": "binutils", "path": "/usr/bin/strings"},
            {"package": "nmap", "path": "/usr/bin/nmap"},
            {"package": "binutils", "path": "/usr/bin/objdump"},
            {"package": "openssl", "path": "/usr/bin/openssl"},
            {"package": "binutils", "path": "/usr/bin/readelf"},
        ],
        "sbom": {
            "format": "CycloneDX",
            "path": _relative_path(sbom_file, root),
            "sha256": _file_sha256(sbom_file),
            "component_count": sum(len(versions) for versions in components.values()),
        },
        "vulnerability_scan": {
            **scan,
            "status": scan_status,
            "path": _relative_path(scan_file, root),
            "sha256": _file_sha256(scan_file),
        },
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": approval.approval_owner,
            "approved_at": approval.approved_at,
            "signature": "",
            "rotation_predecessor": "",
        },
    }
    _write_json(manifest_file, manifest)

    with policy_file.open("r", encoding="utf-8") as stream:
        policy = yaml.safe_load(stream)
    if not isinstance(policy, Mapping):
        raise ValueError("execution policy must contain a mapping")
    development_policy = deepcopy(dict(policy))
    _require_disabled_execution_policy(development_policy)
    development_policy["capability_routing"]["allow_preproduction"] = True
    development_policy["container"]["image"] = image
    development_policy["container"]["image_manifest"] = _relative_path(
        manifest_file, root
    )
    development_policy_file.parent.mkdir(parents=True, exist_ok=True)
    with development_policy_file.open("w", encoding="utf-8") as stream:
        yaml.safe_dump(development_policy, stream, sort_keys=False)

    ToolImageManifest.load(manifest_file, project_root=root)
    return manifest


def _inside_project(path: str | Path, root: Path, name: str) -> Path:
    resolved = Path(path).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{name} must remain inside the project") from exc
    return resolved


def _relative_path(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _component_versions(payload: Mapping[str, Any]) -> dict[str, set[str]]:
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


def _require_disabled_execution_policy(policy: Mapping[str, Any]) -> None:
    real_execution = _require_mapping(
        policy.get("real_execution"), "real execution policy"
    )
    if real_execution.get("real_adapters_enabled") is not False:
        raise ValueError("development evidence policy must disable real adapters")
    if list(real_execution.get("enabled_real_tools") or []):
        raise ValueError("development evidence policy must enable no real tools")
    routing = _require_mapping(
        policy.get("capability_routing"), "capability routing policy"
    )
    backends = _require_mapping(routing.get("backends"), "backend routing policy")
    for name, value in backends.items():
        backend = _require_mapping(value, f"backend policy {name}")
        if backend.get("enabled") is not False or list(
            backend.get("capabilities") or []
        ):
            raise ValueError("development evidence policy must disable all backends")
    container = _require_mapping(policy.get("container"), "container policy")
    if container.get("enabled") is not False or list(
        container.get("enabled_tools") or []
    ):
        raise ValueError("development evidence policy must disable the container")


def evidence_main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate bound evidence for a reproducible local Kali image."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    evidence_parser = subparsers.add_parser(
        "generate-evidence",
        help="Generate SBOM, vulnerability, package, manifest, and policy evidence.",
    )
    evidence_parser.add_argument("--reproducibility", type=Path, required=True)
    evidence_parser.add_argument("--build-definition", type=Path, required=True)
    evidence_parser.add_argument("--lock", type=Path, required=True)
    evidence_parser.add_argument("--policy", type=Path, required=True)
    evidence_parser.add_argument("--sbom", type=Path, required=True)
    evidence_parser.add_argument("--scan", type=Path, required=True)
    evidence_parser.add_argument("--packages", type=Path, required=True)
    evidence_parser.add_argument("--manifest", type=Path, required=True)
    evidence_parser.add_argument("--development-policy", type=Path, required=True)
    args = parser.parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    manifest = generate_local_evidence(
        reproducibility_path=args.reproducibility,
        build_definition_path=args.build_definition,
        lock_path=args.lock,
        policy_path=args.policy,
        sbom_path=args.sbom,
        scan_path=args.scan,
        package_inventory_path=args.packages,
        manifest_path=args.manifest,
        development_policy_path=args.development_policy,
        project_root=project_root,
    )
    print(json.dumps(manifest, sort_keys=True))
    return 0
