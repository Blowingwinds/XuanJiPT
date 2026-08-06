"""Build the executable inventory for an immutable tool image."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any, Iterable, Mapping, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tool_library.tool_image import PinnedImageReference
from tool_library.tool_image_release import parse_dpkg_inventory


_SHA256 = re.compile(r"(?:sha256:)?([0-9a-f]{64})\Z")
_DISPOSITIONS = {
    "controlled",
    "service_only",
    "interactive_isolated",
    "catalog_only",
    "prohibited",
}
_BASE_FIELDS = {
    "package",
    "path",
    "version",
    "digest",
    "license",
    "capabilities",
    "interaction_mode",
    "network_need",
    "side_effect_class",
    "disposition",
}
_CONTROLLED_FIELDS = {
    "atomic_action_id",
    "adapter",
    "parser_fixture",
    "risk_class",
    "output_limit_bytes",
    "scope_type",
}
_CONTROLLED: dict[str, dict[str, Any]] = {
    "/usr/bin/nmap": {
        "capabilities": ["network_read"],
        "network_need": "authorized_target",
        "side_effect_class": "network_probe",
        "atomic_action_id": "aa_nmap_port_scan",
        "adapter": "nmap",
        "parser_fixture": "tests/fixtures/tool_outputs/nmap.xml",
        "risk_class": "active_read",
        "output_limit_bytes": 1_048_576,
        "scope_type": "host",
    },
    "/usr/bin/openssl": {
        "capabilities": ["network_read"],
        "network_need": "authorized_target",
        "side_effect_class": "tls_handshake",
        "atomic_action_id": "aa_openssl_tls_probe",
        "adapter": "openssl",
        "parser_fixture": "tests/fixtures/tool_outputs/openssl_s_client.txt",
        "risk_class": "active_read",
        "output_limit_bytes": 262_144,
        "scope_type": "host_port",
    },
    "/usr/bin/file": {
        "capabilities": ["artifact_read"],
        "network_need": "none",
        "side_effect_class": "local_read",
        "atomic_action_id": "aa_file_type_detect",
        "adapter": "file",
        "parser_fixture": "tests/fixtures/tool_outputs/file.txt",
        "risk_class": "local_read",
        "output_limit_bytes": 65_536,
        "scope_type": "artifact_path",
    },
    "/usr/bin/strings": {
        "capabilities": ["artifact_read"],
        "network_need": "none",
        "side_effect_class": "local_read",
        "atomic_action_id": "aa_strings_extract",
        "adapter": "strings",
        "parser_fixture": "tests/fixtures/tool_outputs/strings.txt",
        "risk_class": "local_read",
        "output_limit_bytes": 1_048_576,
        "scope_type": "artifact_path",
    },
    "/usr/bin/readelf": {
        "capabilities": ["artifact_read"],
        "network_need": "none",
        "side_effect_class": "local_read",
        "atomic_action_id": "aa_elf_header_parse",
        "adapter": "readelf",
        "parser_fixture": "tests/fixtures/tool_outputs/readelf_headers.txt",
        "risk_class": "local_read",
        "output_limit_bytes": 1_048_576,
        "scope_type": "artifact_path",
    },
    "/usr/bin/objdump": {
        "capabilities": ["artifact_read"],
        "network_need": "none",
        "side_effect_class": "local_read",
        "atomic_action_id": "aa_symbol_table_extract",
        "adapter": "objdump",
        "parser_fixture": "tests/fixtures/tool_outputs/objdump_symbols.txt",
        "risk_class": "local_read",
        "output_limit_bytes": 1_048_576,
        "scope_type": "artifact_path",
    },
}
_PROHIBITED_NAMES = {
    "apt",
    "apt-cdrom",
    "apt-get",
    "apt-mark",
    "bash",
    "chroot",
    "dash",
    "dpkg",
    "dpkg-deb",
    "dpkg-divert",
    "dpkg-statoverride",
    "dpkg-trigger",
    "login",
    "mawk",
    "mount",
    "nsenter",
    "perl",
    "perl5.40.1",
    "runuser",
    "sh",
    "su",
    "unshare",
    "update-alternatives",
    "xuanjipt-tool-entrypoint",
    ".dockerenv",
}
_INTERACTIVE_NAMES = {"gprofng", "nping", "openssl", "script", "scriptlive"}
_DPKG_INFO_SUFFIXES = (
    ".config",
    ".maintscript",
    ".postinst",
    ".postrm",
    ".preinst",
    ".prerm",
    ".templates",
)
_PROBE_CHUNK_SIZE = 48


def build_probe_command(
    image: str,
    *,
    entrypoint: str,
    argv: Sequence[str],
) -> tuple[str, ...]:
    reference = PinnedImageReference.parse(image)
    executable = str(entrypoint).strip()
    if not executable.startswith("/") or executable not in {
        "/usr/bin/dpkg-query",
        "/usr/bin/find",
        "/usr/bin/readlink",
        "/usr/bin/sha256sum",
    }:
        raise ValueError("inventory probe entrypoint is not repository-approved")
    arguments = tuple(str(value) for value in argv)
    if any("\x00" in value for value in arguments):
        raise ValueError("inventory probe argument contains NUL")
    return (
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
        executable,
        reference.image,
        *arguments,
    )


def build_executable_discovery_command(image: str) -> tuple[str, ...]:
    return build_probe_command(
        image,
        entrypoint="/usr/bin/find",
        argv=(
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
        ),
    )


def parse_executable_paths(output: bytes) -> tuple[str, ...]:
    try:
        values = [
            value
            for value in output.decode("utf-8", errors="strict").split("\x00")
            if value
        ]
    except UnicodeDecodeError as exc:
        raise ValueError("executable discovery output is not UTF-8") from exc
    for value in values:
        if not PurePosixPath(value).is_absolute() or "\n" in value:
            raise ValueError("executable discovery returned an invalid path")
    duplicates = sorted(path for path, count in Counter(values).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate executable path: {duplicates[0]}")
    if not values:
        raise ValueError("executable discovery returned no paths")
    return tuple(sorted(values))


def parse_dpkg_ownership(output: str) -> dict[str, str]:
    ownership: dict[str, str] = {}
    for raw_line in str(output or "").splitlines():
        line = raw_line.strip()
        if not line or ": /" not in line:
            continue
        package, path_suffix = line.split(": /", 1)
        path = "/" + path_suffix
        name = _normalize_package_name(package)
        if not name or not PurePosixPath(path).is_absolute():
            raise ValueError("dpkg-query returned an invalid ownership record")
        previous = ownership.get(path)
        if previous is not None and previous != name:
            raise ValueError(f"multiple packages own executable path: {path}")
        ownership[path] = name
    return dict(sorted(ownership.items()))


def parse_sha256s(output: str) -> dict[str, str]:
    digests: dict[str, str] = {}
    for raw_line in str(output or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "  /" not in line:
            raise ValueError("sha256sum returned an invalid executable digest record")
        digest, path_suffix = line.split("  /", 1)
        path = "/" + path_suffix
        if path in digests:
            raise ValueError(f"duplicate executable digest path: {path}")
        digests[path] = _normalized_digest(digest, f"digest for {path}")
    return dict(sorted(digests.items()))


def load_inventory_sources(
    manifest_path: str | Path,
    *,
    project_root: str | Path = PROJECT_ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    root = Path(project_root).resolve()
    manifest_file = _resolve_repository_path(root, manifest_path)
    manifest = _read_json_object(manifest_file, "tool image manifest")
    try:
        PinnedImageReference.parse(str(manifest.get("image") or ""))
    except ValueError as exc:
        raise ValueError("tool inventory requires an immutable image reference") from exc
    if str(manifest.get("platform") or "") != "linux/amd64":
        raise ValueError("tool inventory requires the linux/amd64 image")
    approval = manifest.get("approval")
    if not isinstance(approval, Mapping) or approval.get("state") != "approved":
        raise ValueError("tool image manifest is not approved")
    sbom_record = manifest.get("sbom")
    if not isinstance(sbom_record, Mapping):
        raise ValueError("tool image manifest SBOM record is required")
    sbom_file = _resolve_repository_path(root, sbom_record.get("path"))
    expected = _normalized_digest(sbom_record.get("sha256"), "SBOM digest")
    actual = "sha256:" + hashlib.sha256(sbom_file.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError("tool image manifest SBOM digest does not match the file")
    sbom = _read_json_object(sbom_file, "CycloneDX SBOM")
    if str(sbom.get("bomFormat") or "") != "CycloneDX":
        raise ValueError("tool inventory requires a CycloneDX SBOM")
    return manifest, sbom


def build_inventory_document(
    *,
    manifest: Mapping[str, Any],
    sbom: Mapping[str, Any],
    executable_paths: Iterable[str],
    package_versions: Mapping[str, str],
    ownership: Mapping[str, str],
    digests: Mapping[str, str],
) -> dict[str, Any]:
    PinnedImageReference.parse(str(manifest.get("image") or ""))
    if str(manifest.get("platform") or "") != "linux/amd64":
        raise ValueError("tool inventory requires the linux/amd64 image")
    paths = [str(path).strip() for path in executable_paths]
    if not paths:
        raise ValueError("executable discovery returned no paths")
    if any(not path or not PurePosixPath(path).is_absolute() for path in paths):
        raise ValueError("executable paths must be absolute")
    duplicates = sorted(path for path, count in Counter(paths).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate executable path: {duplicates[0]}")
    licenses = _sbom_licenses(sbom)
    records: list[dict[str, Any]] = []
    for path in sorted(paths):
        package = _normalize_package_name(ownership.get(path))
        if not package:
            raise ValueError(f"package ownership is missing for executable: {path}")
        version = str(package_versions.get(package) or "").strip()
        if not version:
            raise ValueError(f"package version is missing for executable: {path}")
        record = {
            "package": package,
            "path": path,
            "version": version,
            "digest": _normalized_digest(digests.get(path), f"digest for {path}"),
            "license": list(licenses.get(package) or ("NOASSERTION",)),
            **_classification(path),
        }
        records.append(record)
    counts = Counter(record["disposition"] for record in records)
    sbom_record = manifest.get("sbom")
    if not isinstance(sbom_record, Mapping):
        raise ValueError("tool image manifest SBOM record is required")
    return {
        "schema_version": "kali-tool-inventory.v1",
        "image": str(manifest.get("image") or ""),
        "platform": str(manifest.get("platform") or ""),
        "sbom": {
            "path": str(sbom_record.get("path") or ""),
            "sha256": _normalized_digest(sbom_record.get("sha256"), "SBOM digest"),
        },
        "executable_count": len(records),
        "disposition_counts": {
            disposition: counts.get(disposition, 0)
            for disposition in sorted(_DISPOSITIONS)
        },
        "executables": records,
    }


def validate_inventory_document(
    inventory: Mapping[str, Any],
    *,
    registered_adapter_ids: Iterable[str],
    registered_atomic_action_ids: Iterable[str],
    project_root: str | Path = PROJECT_ROOT,
) -> None:
    PinnedImageReference.parse(str(inventory.get("image") or ""))
    if inventory.get("schema_version") != "kali-tool-inventory.v1":
        raise ValueError("inventory schema version is unsupported")
    if inventory.get("platform") != "linux/amd64":
        raise ValueError("inventory platform must be linux/amd64")
    records = inventory.get("executables")
    if not isinstance(records, list):
        raise ValueError("inventory executables must be a list")
    if not records:
        raise ValueError("inventory contains no executable records")
    if inventory.get("executable_count") != len(records):
        raise ValueError("inventory executable count mismatch")
    paths = [str(record.get("path") or "") for record in records if isinstance(record, Mapping)]
    if len(paths) != len(records) or len(paths) != len(set(paths)):
        raise ValueError("inventory contains duplicate executable path")
    if paths != sorted(paths):
        raise ValueError("inventory executable paths must be sorted")
    if any(not path or not PurePosixPath(path).is_absolute() for path in paths):
        raise ValueError("inventory executable paths must be absolute")
    expected_counts = Counter(str(record.get("disposition") or "") for record in records)
    declared_counts = inventory.get("disposition_counts")
    if not isinstance(declared_counts, Mapping) or dict(declared_counts) != {
        disposition: expected_counts.get(disposition, 0)
        for disposition in sorted(_DISPOSITIONS)
    }:
        raise ValueError("inventory disposition counts do not match records")
    sbom_record = inventory.get("sbom")
    if not isinstance(sbom_record, Mapping):
        raise ValueError("inventory SBOM record is required")
    _normalized_digest(sbom_record.get("sha256"), "SBOM digest")
    adapters = {str(value) for value in registered_adapter_ids}
    atomic_actions = {str(value) for value in registered_atomic_action_ids}
    root = Path(project_root).resolve()
    for raw_record in records:
        if not isinstance(raw_record, Mapping):
            raise ValueError("inventory executable record must be an object")
        missing = sorted(_BASE_FIELDS - set(raw_record))
        if missing:
            raise ValueError(f"inventory executable record is missing {missing[0]}")
        _normalized_digest(raw_record.get("digest"), "executable digest")
        if not isinstance(raw_record.get("license"), list):
            raise ValueError("inventory executable license must be a list")
        if not isinstance(raw_record.get("capabilities"), list):
            raise ValueError("inventory executable capabilities must be a list")
        for field_name in ("package", "version", "interaction_mode", "network_need"):
            if not str(raw_record.get(field_name) or "").strip():
                raise ValueError(f"inventory executable {field_name} is required")
        disposition = str(raw_record.get("disposition") or "")
        if disposition not in _DISPOSITIONS:
            raise ValueError("inventory executable has an invalid disposition")
        if disposition != "controlled":
            unexpected = sorted(_CONTROLLED_FIELDS & set(raw_record))
            if unexpected:
                raise ValueError(
                    f"non-controlled executable carries {unexpected[0]} metadata"
                )
            continue
        missing = sorted(_CONTROLLED_FIELDS - set(raw_record))
        if missing:
            raise ValueError(f"controlled executable is missing {missing[0]}")
        adapter = str(raw_record.get("adapter") or "")
        if adapter not in adapters:
            raise ValueError(f"controlled executable has no registered adapter: {adapter}")
        atomic_action_id = str(raw_record.get("atomic_action_id") or "")
        if atomic_action_id not in atomic_actions:
            raise ValueError(
                "controlled executable has no registered Atomic Action: "
                f"{atomic_action_id}"
            )
        if int(raw_record.get("output_limit_bytes") or 0) <= 0:
            raise ValueError("controlled executable output limit must be positive")
        for field_name in ("risk_class", "scope_type"):
            if not str(raw_record.get(field_name) or "").strip():
                raise ValueError(f"controlled executable {field_name} is required")
        fixture = _resolve_repository_path(root, raw_record.get("parser_fixture"))
        if not fixture.is_file():
            raise ValueError(f"controlled executable parser fixture is missing: {fixture}")


def probe_image_inventory(
    image: str,
) -> tuple[tuple[str, ...], dict[str, str], dict[str, str], dict[str, str]]:
    discovered = _run_probe(build_executable_discovery_command(image))
    paths = parse_executable_paths(discovered.stdout)
    package_probe = _run_probe(
        build_probe_command(
            image,
            entrypoint="/usr/bin/dpkg-query",
            argv=("-W", "-f=${Package}\\t${Version}\\n"),
        )
    )
    package_versions = parse_dpkg_inventory(_decode_probe(package_probe.stdout))

    ownership: dict[str, str] = {}
    digests: dict[str, str] = {}
    for chunk in _chunks(paths, _PROBE_CHUNK_SIZE):
        ownership_probe = _run_probe(
            build_probe_command(
                image,
                entrypoint="/usr/bin/dpkg-query",
                argv=("-S", "--", *(_dpkg_search_pattern(path) for path in chunk)),
            ),
            allowed_returncodes={0, 1},
        )
        _merge_unique(
            ownership,
            parse_dpkg_ownership(_decode_probe(ownership_probe.stdout)),
            "package ownership",
        )
        digest_probe = _run_probe(
            build_probe_command(
                image,
                entrypoint="/usr/bin/sha256sum",
                argv=("--", *chunk),
            )
        )
        _merge_unique(
            digests,
            parse_sha256s(_decode_probe(digest_probe.stdout)),
            "executable digest",
        )

    reference = PinnedImageReference.parse(image)
    synthetic = {
        "/usr/local/bin/xuanjipt-tool-entrypoint": "xuanjipt-tool-image",
        "/usr/sbin/policy-rc.d": "xuanjipt-tool-image",
        "/.dockerenv": "container-runtime",
    }
    for path, package in synthetic.items():
        if path in paths and path not in ownership:
            ownership[path] = package
            package_versions[package] = reference.image
    for path in paths:
        if path in ownership or not path.startswith("/var/lib/dpkg/info/"):
            continue
        basename = PurePosixPath(path).name
        package = next(
            (
                _normalize_package_name(basename[: -len(suffix)])
                for suffix in _DPKG_INFO_SUFFIXES
                if basename.endswith(suffix)
            ),
            "",
        )
        if package and package in package_versions:
            ownership[path] = package
    missing_owners = sorted(set(paths) - set(ownership))
    for chunk in _chunks(missing_owners, _PROBE_CHUNK_SIZE):
        resolution_probe = _run_probe(
            build_probe_command(
                image,
                entrypoint="/usr/bin/readlink",
                argv=("-f", "-z", "--", *chunk),
            )
        )
        resolved = _parse_resolved_paths(resolution_probe.stdout, len(chunk))
        target_paths = sorted(set(resolved) - set(ownership))
        if target_paths:
            target_probe = _run_probe(
                build_probe_command(
                    image,
                    entrypoint="/usr/bin/dpkg-query",
                    argv=(
                        "-S",
                        "--",
                        *(_dpkg_search_pattern(path) for path in target_paths),
                    ),
                ),
                allowed_returncodes={0, 1},
            )
            _merge_unique(
                ownership,
                parse_dpkg_ownership(_decode_probe(target_probe.stdout)),
                "resolved package ownership",
            )
        for path, target in zip(chunk, resolved):
            package = ownership.get(target)
            if package:
                ownership[path] = package
    if missing_owners:
        missing_owners = sorted(set(paths) - set(ownership))
    if missing_owners:
        raise ValueError(
            f"package ownership is missing for executable: {missing_owners[0]}"
        )
    missing_digests = sorted(set(paths) - set(digests))
    if missing_digests:
        raise ValueError(f"digest is missing for executable: {missing_digests[0]}")
    return (
        paths,
        dict(sorted(package_versions.items())),
        dict(sorted(ownership.items())),
        dict(sorted(digests.items())),
    )


def generate_inventory(
    manifest_path: str | Path,
    *,
    project_root: str | Path = PROJECT_ROOT,
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    manifest, sbom = load_inventory_sources(manifest_path, project_root=root)
    paths, packages, ownership, digests = probe_image_inventory(str(manifest["image"]))
    inventory = build_inventory_document(
        manifest=manifest,
        sbom=sbom,
        executable_paths=paths,
        package_versions=packages,
        ownership=ownership,
        digests=digests,
    )
    manifest_file = _resolve_repository_path(root, manifest_path)
    inventory["manifest"] = {
        "path": _repository_relative(root, manifest_file),
        "sha256": "sha256:" + hashlib.sha256(manifest_file.read_bytes()).hexdigest(),
    }
    from tool_library.adapters import build_controlled_adapter_registry
    from agent_core.execution.operator_library import OperatorLibrary

    library = OperatorLibrary.from_files(
        root / "knowledge_base" / "operators" / "atomic_actions.yaml",
        root / "knowledge_base" / "operators" / "operator_workflows.yaml",
    )

    validate_inventory_document(
        inventory,
        registered_adapter_ids=build_controlled_adapter_registry().tool_ids(),
        registered_atomic_action_ids=library.atomic_actions_by_id,
        project_root=root,
    )
    return inventory


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a classified executable inventory from an immutable tool image."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    inventory = generate_inventory(arguments.manifest)
    output = arguments.output.resolve()
    try:
        output.relative_to(PROJECT_ROOT)
    except ValueError as exc:
        raise ValueError("inventory output must stay below the project root") from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(inventory, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


def _classification(path: str) -> dict[str, Any]:
    if path in _CONTROLLED:
        return {
            "capabilities": list(_CONTROLLED[path]["capabilities"]),
            "interaction_mode": "batch",
            "network_need": _CONTROLLED[path]["network_need"],
            "side_effect_class": _CONTROLLED[path]["side_effect_class"],
            "disposition": "controlled",
            **{
                name: value
                for name, value in _CONTROLLED[path].items()
                if name != "capabilities"
                and name not in {"network_need", "side_effect_class"}
            },
        }
    name = PurePosixPath(path).name
    if (
        name in _PROHIBITED_NAMES
        or path.startswith("/var/lib/dpkg/info/")
        or path.startswith("/etc/cron")
        or path.startswith("/etc/security/")
    ):
        disposition = "prohibited"
        interaction = "blocked"
    elif path.startswith(("/usr/lib/apt/", "/usr/lib/dpkg/", "/usr/libexec/")):
        disposition = "service_only"
        interaction = "service"
    elif name in _INTERACTIVE_NAMES or path.startswith("/usr/sbin/"):
        disposition = "interactive_isolated"
        interaction = "interactive"
    else:
        disposition = "catalog_only"
        interaction = "catalog"
    capabilities: list[str] = []
    network_need = "none"
    side_effect_class = "none"
    if disposition == "prohibited":
        side_effect_class = "prohibited"
    elif disposition == "service_only":
        capabilities = ["service_internal"]
        side_effect_class = "service_internal"
        if path.startswith("/usr/lib/apt/methods/"):
            network_need = "package_repository"
    elif disposition == "interactive_isolated":
        capabilities = ["interactive_session"]
        side_effect_class = "unbounded"
        if name == "nping":
            capabilities.append("network_raw")
            network_need = "authorized_target"
            side_effect_class = "packet_generation"
    return {
        "capabilities": capabilities,
        "interaction_mode": interaction,
        "network_need": network_need,
        "side_effect_class": side_effect_class,
        "disposition": disposition,
    }


def _sbom_licenses(sbom: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    result: dict[str, set[str]] = {}
    components = sbom.get("components")
    if not isinstance(components, list):
        raise ValueError("CycloneDX SBOM components must be a list")
    for component in components:
        if not isinstance(component, Mapping):
            continue
        purl = str(component.get("purl") or "")
        if not purl.startswith("pkg:deb/"):
            continue
        package = _normalize_package_name(component.get("name"))
        if not package:
            continue
        values = result.setdefault(package, set())
        raw_licenses = component.get("licenses")
        if not isinstance(raw_licenses, list):
            continue
        for raw in raw_licenses:
            if not isinstance(raw, Mapping):
                continue
            license_record = raw.get("license")
            if not isinstance(license_record, Mapping):
                continue
            value = str(license_record.get("id") or license_record.get("name") or "").strip()
            if value:
                values.add(value)
    return {name: tuple(sorted(values)) for name, values in result.items()}


def _normalize_package_name(value: Any) -> str:
    name = str(value or "").strip()
    if re.fullmatch(r"[^:]+:(?:amd64|all)", name):
        return name.rsplit(":", 1)[0]
    return name


def _normalized_digest(value: Any, label: str) -> str:
    match = _SHA256.fullmatch(str(value or "").strip().lower())
    if match is None:
        raise ValueError(f"{label} must be a SHA-256 digest")
    return "sha256:" + match.group(1)


def _read_json_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {label}: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _resolve_repository_path(root: Path, value: Any) -> Path:
    raw_value = str(value or "").strip()
    if not raw_value:
        raise ValueError("repository-relative path is required")
    raw = Path(raw_value)
    resolved = (root / raw).resolve() if not raw.is_absolute() else raw.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ValueError("repository path escapes the project root") from exc
    return resolved


def _run_probe(
    command: Sequence[str],
    *,
    allowed_returncodes: set[int] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        tuple(command),
        check=False,
        capture_output=True,
    )
    allowed = {0} if allowed_returncodes is None else set(allowed_returncodes)
    if completed.returncode not in allowed:
        message = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"tool inventory probe failed with exit {completed.returncode}: {message}"
        )
    return completed


def _decode_probe(value: bytes) -> str:
    try:
        return value.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("tool inventory probe output is not UTF-8") from exc


def _parse_resolved_paths(value: bytes, expected_count: int) -> tuple[str, ...]:
    try:
        paths = tuple(
            path
            for path in value.decode("utf-8", errors="strict").split("\x00")
            if path
        )
    except UnicodeDecodeError as exc:
        raise ValueError("resolved executable paths are not UTF-8") from exc
    if len(paths) != int(expected_count):
        raise ValueError("resolved executable path count mismatch")
    if any(not PurePosixPath(path).is_absolute() or "\n" in path for path in paths):
        raise ValueError("resolved executable path is invalid")
    return paths


def _chunks(values: Sequence[str], size: int) -> Iterable[tuple[str, ...]]:
    for index in range(0, len(values), size):
        yield tuple(values[index : index + size])


def _dpkg_search_pattern(path: str) -> str:
    return path.replace("[", "[[]").replace("?", "[?]").replace("*", "[*]")


def _merge_unique(target: dict[str, str], source: Mapping[str, str], label: str) -> None:
    for key, value in source.items():
        previous = target.get(key)
        if previous is not None and previous != value:
            raise ValueError(f"conflicting {label} for {key}")
        target[key] = value


def _repository_relative(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("repository path escapes the project root") from exc


if __name__ == "__main__":
    raise SystemExit(main())
