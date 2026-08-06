"""Capture a repository-owned, offline Kali package bundle from a pinned image."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import uuid

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tool_library.tool_image import PinnedImageReference, _require_exact_packages
from tool_library.tool_image_release import bundle_tree_sha256, validate_local_package_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--packages", nargs="+", required=True)
    args = parser.parse_args(argv)

    image = PinnedImageReference.parse(args.image)
    if image.name != "kalilinux/kali-rolling":
        raise ValueError("package capture requires the approved Kali repository")
    packages = tuple(sorted(_require_exact_packages({name: "placeholder" for name in args.packages})))
    output = args.output.resolve()
    if output.exists() and (output / "bundle.json").exists():
        raise ValueError(f"package bundle output is already materialized: {output}")
    output.mkdir(parents=True, exist_ok=True)

    container = f"xuanjipt-kali-capture-{uuid.uuid4().hex[:12]}"
    inner = (
        "set -eux; "
        "rm -rf /tmp/kali-bundle; "
        "mkdir -p /tmp/kali-bundle/packages /tmp/kali-bundle/metadata; "
        "apt-get update; "
        f"apt-get install --download-only -y --no-install-recommends {' '.join(packages)}; "
        "cp /var/cache/apt/archives/*.deb /tmp/kali-bundle/packages/; "
        f"DEBIAN_FRONTEND=noninteractive apt-get install --no-download -y --no-install-recommends {' '.join(packages)}; "
        "cp /var/lib/apt/lists/*InRelease /tmp/kali-bundle/InRelease; "
        "dpkg-query -W -f='${Package}\t${Version}\n' > /tmp/kali-bundle/installed-packages.tsv; "
        "for deb in /tmp/kali-bundle/packages/*.deb; do "
        '  printf "%s\\t%s\\n" "$(dpkg-deb -f "$deb" Package)" "$(dpkg-deb -f "$deb" Version)"; '
        "  sha256sum \"$deb\"; "
        "done > /tmp/kali-bundle/package-records.tsv; "
        "cp -a /var/lib/apt/lists/. /tmp/kali-bundle/metadata/"
    )
    try:
        subprocess.run(
            ("docker", "create", "--name", container, "--platform", "linux/amd64", "--network", "bridge", image.image, "sh", "-c", inner),
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(("docker", "start", "--attach", container), check=True)
        subprocess.run(("docker", "cp", f"{container}:/tmp/kali-bundle/.", str(output)), check=True)
    finally:
        subprocess.run(("docker", "rm", "--force", container), check=False, capture_output=True)

    records = _read_package_records(output / "package-records.tsv", output)
    inrelease_path = output / "InRelease"
    inrelease_digest = f"sha256:{sha256(inrelease_path.read_bytes()).hexdigest()}"
    manifest = {
        "schema_version": "kali-package-bundle.v1",
        "suite": "kali-rolling",
        "inrelease": {
            "path": "InRelease",
            "sha256": inrelease_digest,
            "signed": True,
        },
        "installed_packages_path": "installed-packages.tsv",
        "packages": records,
    }
    (output / "bundle.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2), encoding="utf-8"
    )
    direct_versions = _read_installed_versions(output / "installed-packages.tsv", packages)
    digest = bundle_tree_sha256(output)
    validate_local_package_bundle(
        output,
        expected_digest=digest,
        packages=direct_versions,
    )
    (output / "bundle.sha256").write_text(digest + "\n", encoding="ascii")
    print(json.dumps({"bundle": str(output), "bundle_sha256": digest, "packages": direct_versions}, sort_keys=True))
    return 0


def _read_package_records(path: Path, root: Path) -> dict[str, dict[str, str]]:
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(lines) % 2:
        raise ValueError("invalid captured package records")
    records: dict[str, dict[str, str]] = {}
    for index in range(0, len(lines), 2):
        name, version = lines[index].split("\t", 1)
        digest_line = lines[index + 1].split()
        if len(digest_line) != 2:
            raise ValueError("invalid captured package digest")
        package_path = next((item for item in (root / "packages").glob("*.deb") if item.name.startswith(name + "_") or item.name.startswith(name + ":")), None)
        if package_path is None:
            raise ValueError(f"captured package file missing for {name}")
        records[name] = {
            "version": version,
            "path": package_path.relative_to(root).as_posix(),
            "sha256": f"sha256:{digest_line[0]}",
        }
    return dict(sorted(records.items()))


def _read_installed_versions(path: Path, packages: tuple[str, ...]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" not in line:
            continue
        name, version = line.split("\t", 1)
        if name in packages:
            values[name] = version
    if set(values) != set(packages):
        raise ValueError("captured image did not install every requested package")
    return dict(sorted(values.items()))


if __name__ == "__main__":
    raise SystemExit(main())
