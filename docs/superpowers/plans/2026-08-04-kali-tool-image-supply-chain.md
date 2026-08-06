# Kali Tool Image Supply Chain Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Debian development prototype with a digest-pinned Kali `linux/amd64` tool image whose base approval, immutable package source, exact package lock, reproducible build, SBOM, vulnerability report, registry identity, signature, and runtime policy are verified as one release bundle.

**Architecture:** Keep `PinnedImageReference` and the existing disabled-by-default Stage 4 runtime boundary. Separate pre-build inputs from post-build release evidence so a candidate can be built before its final digest, SBOM, and scan exist. Treat `kalilinux/kali-rolling` only as a candidate discovery tag; approved builds consume a reviewed base digest and an immutable Kali APT snapshot with no live-repository fallback.

**Tech Stack:** Python 3.11, pytest, Docker Desktop/BuildKit, Docker SDK 7.x, Kali `dpkg`/APT metadata, CycloneDX via Docker Scout, Grype JSON, Cosign, JSON and YAML policy files.

## Global Constraints

- Target platform is exactly `linux/amd64` for this release; multi-platform publication is a separate release.
- Never build production candidates from a mutable image tag or a live `kali-rolling` APT endpoint.
- The only permitted candidate discovery tag is `kalilinux/kali-rolling`; after discovery every command uses `repository@sha256:<64 lowercase hex>`.
- Base-image approval and final tool-image approval are separate records with separate owners, timestamps, and signatures.
- Base-image publication uses the repository named by `XUANJIPT_BASE_REGISTRY`; final tool-image publication uses `XUANJIPT_TOOL_REGISTRY`.
- Signature verification uses `XUANJIPT_COSIGN_IDENTITY` and `XUANJIPT_COSIGN_ISSUER`; approval records use `XUANJIPT_RELEASE_OWNER`.
- `docker/tools/build-definition.json` contains only pre-build inputs; `docker/tools/image-policy.json` contains post-build evidence and runtime approval.
- The immutable Kali APT snapshot must provide a stable URI, suite, components, signed `InRelease`, SHA-256 digest, and signing-key fingerprint. Missing snapshot configuration fails closed.
- Package versions are exact. `latest`, ranges, globs, `apt-get upgrade`, and unconstrained Kali metapackages are prohibited.
- Build commands use `--platform linux/amd64 --pull=false --no-cache --provenance=false`.
- Runtime remains `65532:65532`, non-root, read-only, capability-disabled by default, and `pull_policy: never`.
- Raw terminal, arbitrary executable/argv, `sh -c`, raw SQL, and raw Cypher remain prohibited runtime interfaces.
- SBOM and vulnerability reports are generated against the final registry repository digest, never a tag or bare image ID.
- Production approval requires a signed final registry digest, a passed vulnerability gate, a named human owner, and completed live acceptance evidence.
- Do not change `container.enabled`, `real_adapters_enabled`, or backend capability lists during this plan.
- Do not commit unless the user explicitly authorizes the commit at the relevant checkpoint.

## File Map

- Create `tool_library/tool_image_release.py`: candidate discovery, base approval loading, reproducibility orchestration, evidence commands, and release-manifest materialization.
- Modify `tool_library/tool_image.py`: schema-v2 build and runtime contracts while preserving immutable runtime verification.
- Modify `scripts/manage_tool_image.py`: expose candidate, build, reproduce, evidence, and approval subcommands through repository-owned code.
- Modify `scripts/verify_tool_image.py`: retain the standalone wrapper and verify schema-v2 release bundles.
- Create `docker/tools/base-image-approval.json`: reviewed Kali base digest and provenance record generated after the human checkpoint.
- Create `docker/tools/build-definition.json`: approved base, immutable APT snapshot, exact package set, platform, labels, and runtime identity.
- Modify `docker/tools/tool-versions.lock`: schema-v2 distribution, repository snapshot, exact direct packages, and complete installed-package inventory digest.
- Modify `docker/tools/Dockerfile`: Kali snapshot source, exact package installation, deterministic cleanup, and new labels.
- Create `docker/tools/kali.sources.template`: one deb822 source template rendered only from validated build-definition values.
- Modify `docker/tools/image-policy.json`: final Kali digest, release evidence, scan result, signature, and approval state.
- Create `knowledge_base/tools/tool-image.packages.json`: complete installed `dpkg` inventory bound to the final image digest.
- Modify `knowledge_base/policies/execution_policy.yaml`: replace only the disabled container image identity after release verification.
- Modify `tests/execution/test_tool_image_policy.py`: schema-v2, approval, snapshot, package, evidence, and runtime policy coverage.
- Create `tests/execution/test_kali_tool_image_release.py`: candidate resolution, build command, reproducibility, evidence, and promotion tests.
- Modify `docs/开发文档/tool_image_operations.md`: Kali capture, rotation, signing, rollback, and failure recovery.
- Modify `README.md`: current disabled Kali candidate status and commands.
- Modify `PROGRESS.md`: exact digest, package, SBOM, scan, reproducibility, and approval evidence.

---

### Task 1: Add Schema-V2 Base Approval And Build Contracts

**Files:**
- Create: `tool_library/tool_image_release.py`
- Modify: `tool_library/tool_image.py`
- Modify: `tests/execution/test_tool_image_policy.py`
- Create: `tests/execution/test_kali_tool_image_release.py`

**Interfaces:**
- Produces: `BaseImageApproval.load(path) -> BaseImageApproval`.
- Produces: `KaliRepositorySnapshot.from_mapping(values) -> KaliRepositorySnapshot`.
- Produces: `ToolImageBuildDefinition.load(path, project_root) -> ToolImageBuildDefinition`.
- Preserves the public imports and current behavior of `PinnedImageReference`, `RuntimeImagePolicy`, and `ToolImageManifest`.

- [ ] **Step 1: Write failing base-approval tests**

Add tests using fixed fake digests so they do not require Docker:

```python
def test_base_approval_requires_kali_digest_platform_and_human_owner(tmp_path):
    approval = {
        "schema_version": "base-image-approval.v1",
        "source_tag": "kalilinux/kali-rolling",
        "image": f"kalilinux/kali-rolling@sha256:{'a' * 64}",
        "platform": "linux/amd64",
        "inspection_sha256": f"sha256:{'b' * 64}",
        "approval": {
            "state": "approved",
            "scope": "development",
            "owner": "repository-maintainer",
            "approved_at": "2026-08-04T00:00:00Z",
            "signature": "",
        },
    }
    path = tmp_path / "base-image-approval.json"
    path.write_text(json.dumps(approval), encoding="utf-8")

    loaded = BaseImageApproval.load(path)

    assert loaded.image == approval["image"]
    assert loaded.platform == "linux/amd64"
    assert loaded.approval_scope == "development"
```

Also test rejection of `:latest`, non-Kali repositories, `linux/arm64`, empty owner, missing inspection digest, and production scope without signature.

- [ ] **Step 2: Run the focused tests and confirm RED**

Run:

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py -q
```

Expected: collection fails because `tool_library.tool_image_release` and `BaseImageApproval` do not exist.

- [ ] **Step 3: Implement the base and snapshot value objects**

Implement immutable dataclasses with these fields:

```python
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

@dataclass(frozen=True, slots=True)
class KaliRepositorySnapshot:
    snapshot_id: str
    uri: str
    suite: str
    components: tuple[str, ...]
    inrelease_digest: str
    signing_key_fingerprint: str
```

Validation must require `source_tag == "kalilinux/kali-rolling"`, an immutable Kali repository digest, `platform == "linux/amd64"`, HTTPS for production snapshot URIs, `suite == "kali-rolling"`, unique components drawn from `main`, `contrib`, `non-free`, and `non-free-firmware`, and a SHA-256 `InRelease` digest.

- [ ] **Step 4: Add the build-definition contract**

Implement:

```python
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
        approval = BaseImageApproval.load(root / approval_path)
        repository = KaliRepositorySnapshot.from_mapping(
            _require_mapping(payload.get("repository"), "Kali repository")
        )
        packages = _require_exact_packages(payload.get("packages"))
        runtime_user = _require_non_root_user(payload.get("runtime_user"))
        if runtime_user != "65532:65532":
            raise ValueError("Kali tool image runtime user must be 65532:65532")
        return cls(
            schema_version="tool-image-build.v2",
            base_approval_path=approval_path,
            base_image=approval.image,
            platform=approval.platform,
            repository=repository,
            packages=packages,
            runtime_user=runtime_user,
            required_labels=_require_string_mapping(
                payload.get("required_labels"), "required labels"
            ),
        )
```

The implementation must hash and load the referenced base approval, require the same base digest and platform, reject package ranges through the existing exact-version validator, and require `65532:65532`.

- [ ] **Step 5: Run schema tests and existing policy regression**

Run:

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py tests/execution/test_tool_image_policy.py -q
```

Expected: all selected tests pass; existing immutable runtime reference tests remain green.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add tool_library/tool_image.py tool_library/tool_image_release.py tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py
git commit -m "refactor: add Kali image supply-chain contracts"
```

---

### Task 2: Resolve And Download The Kali Base Candidate

**Files:**
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `tests/execution/test_kali_tool_image_release.py`
- Runtime output: `outputs/tool-image/kali-base-candidate.json`
- Runtime output: `outputs/tool-image/kali-base-inspection.json`
- Runtime output: `outputs/tool-image/kali-base.grype.json`

**Interfaces:**
- Produces: `candidate_pull_command(source_tag, platform) -> tuple[str, ...]`.
- Produces: `resolve_base_candidate(source_tag, platform, inspected) -> BaseImageCandidate`.
- Produces: `base_candidate_scan_command(image, output_path) -> tuple[str, ...]`.
- Produces CLI: `python scripts/manage_tool_image.py candidate --source kalilinux/kali-rolling --platform linux/amd64 --inspection outputs/tool-image/kali-base-inspection.json --scan outputs/tool-image/kali-base.grype.json --output outputs/tool-image/kali-base-candidate.json`.

- [ ] **Step 1: Write failing command and inspection tests**

```python
def test_candidate_command_is_the_only_mutable_tag_pull_boundary():
    assert candidate_pull_command(
        "kalilinux/kali-rolling", "linux/amd64"
    ) == (
        "docker", "image", "pull", "--platform", "linux/amd64",
        "kalilinux/kali-rolling",
    )

def test_candidate_resolution_selects_one_kali_repository_digest():
    digest = "a" * 64
    candidate = resolve_base_candidate(
        "kalilinux/kali-rolling",
        "linux/amd64",
        {
            "RepoDigests": [f"kalilinux/kali-rolling@sha256:{digest}"],
            "Os": "linux",
            "Architecture": "amd64",
            "Config": {"User": ""},
        },
    )
    assert candidate.image.endswith(digest)
    assert candidate.platform == "linux/amd64"
```

Cover missing, duplicate, wrong-repository, wrong-OS, and wrong-architecture inspection results.

Also require the Grype command to target the resolved immutable repository digest and require the candidate JSON to bind the scan file digest and parsed severity counts.

- [ ] **Step 2: Run tests and confirm RED**

Run:

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py -q
```

Expected: failure because candidate command construction and resolution are absent.

- [ ] **Step 3: Implement the candidate CLI**

The CLI must:

1. Permit exactly `kalilinux/kali-rolling` at this mutable-tag boundary.
2. Pull exactly `linux/amd64`.
3. Inspect the local tag.
4. Select exactly one matching `RepoDigests` entry.
5. Write the complete inspection JSON and its SHA-256.
6. Run Grype against the resolved immutable identity, verify the report target, and hash the report.
7. Write stable candidate JSON containing source tag, immutable image, platform, inspection path/digest, scan path/digest/counts, and `approval.state = "pending"`.

Use structured `json.dump(payload, stream, sort_keys=True, indent=2)` output; do not parse Docker text output.

- [ ] **Step 4: Run the focused tests**

Run:

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py -q
```

Expected: all candidate-resolution tests pass without network or Docker.

- [ ] **Step 5: Download the real candidate**

Run:

```powershell
python scripts/manage_tool_image.py candidate --source kalilinux/kali-rolling --platform linux/amd64 --inspection outputs/tool-image/kali-base-inspection.json --scan outputs/tool-image/kali-base.grype.json --output outputs/tool-image/kali-base-candidate.json
```

Expected: exit 0; the output JSON contains one immutable `kalilinux/kali-rolling@sha256:` identity and `approval.state` remains `pending`.

- [ ] **Step 6: Stop for the base-image approval checkpoint**

Report the exact digest, platform, image creation metadata, download size, and initial scan summary to the user. Do not create `docker/tools/base-image-approval.json` until the user explicitly approves that exact digest.

- [ ] **Step 7: Commit only when explicitly authorized**

Do not add files below `outputs/`. When authorized:

```powershell
git add tool_library/tool_image_release.py scripts/manage_tool_image.py tests/execution/test_kali_tool_image_release.py
git commit -m "feat: resolve immutable Kali base candidates"
```

---

### Task 3: Record Base Approval And Immutable Kali Repository Snapshot

**Files:**
- Create: `docker/tools/base-image-approval.json`
- Create: `docker/tools/build-definition.json`
- Create: `docker/tools/kali.sources.template`
- Modify: `docker/tools/tool-versions.lock`
- Modify: `tool_library/tool_image_release.py`
- Modify: `tests/execution/test_kali_tool_image_release.py`

**Interfaces:**
- Consumes: approved `outputs/tool-image/kali-base-candidate.json` from Task 2.
- Consumes environment: `XUANJIPT_BASE_REGISTRY`, `XUANJIPT_COSIGN_IDENTITY`, `XUANJIPT_COSIGN_ISSUER`, `XUANJIPT_RELEASE_OWNER`, `XUANJIPT_KALI_SNAPSHOT_URL`, `XUANJIPT_KALI_SNAPSHOT_ID`, `XUANJIPT_KALI_INRELEASE_SHA256`, and `XUANJIPT_KALI_SIGNING_KEY_FINGERPRINT`.
- Produces CLI: `publish-base`, `verify-base-signature`, and `approve-base` write the approved internal base identity and checked-in approval record.
- Produces CLI: `lock-packages` queries the immutable snapshot and writes the exact lock and build definition.

- [ ] **Step 1: Write failing approval and snapshot tests**

Require `publish-base` to copy only the reviewed immutable source candidate into `XUANJIPT_BASE_REGISTRY`. Require `approve-base` to preserve the source and published identities, inspection digest, signature verification digest, approval owner, and timestamp, and refuse a candidate whose inspection file hash changed.

Require `lock-packages` to fail when any snapshot environment value is absent, when the URL is not HTTPS, when `InRelease` does not match its expected SHA-256, or when APT metadata is unsigned.

- [ ] **Step 2: Run tests and confirm RED**

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py -q
```

Expected: approval and snapshot cases fail because the subcommands do not exist.

- [ ] **Step 3: Publish and sign the approved base digest**

Copy the user-approved source digest into the approved base repository, then sign and verify the registry-returned digest:

```powershell
python scripts/manage_tool_image.py publish-base --candidate outputs/tool-image/kali-base-candidate.json --repository $env:XUANJIPT_BASE_REGISTRY --output outputs/tool-image/kali-published-base.json
cosign sign --yes ((Get-Content outputs/tool-image/kali-published-base.json -Raw | ConvertFrom-Json).image)
python scripts/manage_tool_image.py verify-base-signature --published outputs/tool-image/kali-published-base.json --identity $env:XUANJIPT_COSIGN_IDENTITY --issuer $env:XUANJIPT_COSIGN_ISSUER --output outputs/tool-image/kali-base-signature-verification.json
```

Expected: the published record contains both the immutable upstream source identity and the immutable approved-registry identity; signature verification targets the approved-registry identity exactly.

- [ ] **Step 4: Materialize production base approval**

Expose:

```powershell
python scripts/manage_tool_image.py approve-base --candidate outputs/tool-image/kali-base-candidate.json --published outputs/tool-image/kali-published-base.json --signature outputs/tool-image/kali-base-signature-verification.json --owner $env:XUANJIPT_RELEASE_OWNER --scope production --output docker/tools/base-image-approval.json
```

The command must accept only the user-reviewed candidate digest, recalculate the inspection and signature evidence hashes, require source and published records to agree, set `approval.state = "approved"`, and refuse production scope without a verified signature reference.

- [ ] **Step 5: Add the deb822 source template**

Create exactly:

```text
Types: deb
URIs: ${KALI_SNAPSHOT_URL}
Suites: kali-rolling
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/kali-archive-keyring.gpg
Check-Valid-Until: no
```

Only the validated snapshot URL may replace `${KALI_SNAPSHOT_URL}`. No `http.kali.org`, `kali.download`, or alternate source may appear in the rendered file.

- [ ] **Step 6: Generate the initial exact package lock**

The first Kali candidate retains the currently proven direct packages only:

```text
binutils
ca-certificates
file
nmap
```

Run the repository command against the immutable snapshot:

```powershell
python scripts/manage_tool_image.py lock-packages --base-approval docker/tools/base-image-approval.json --packages binutils ca-certificates file nmap --output docker/tools/tool-versions.lock --build-definition docker/tools/build-definition.json
```

Expected: exact Kali versions, repository evidence, base approval digest, platform, and `65532:65532` are written with stable key ordering. No tool capability is enabled.

- [ ] **Step 7: Run lock and schema verification**

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py tests/execution/test_tool_image_policy.py -q
```

Expected: all tests pass and mutation of any base, repository, or package field invalidates the build definition.

- [ ] **Step 8: Commit only when explicitly authorized**

```powershell
git add docker/tools/base-image-approval.json docker/tools/build-definition.json docker/tools/kali.sources.template docker/tools/tool-versions.lock tool_library/tool_image_release.py tests/execution/test_kali_tool_image_release.py
git commit -m "build: approve Kali base and lock snapshot packages"
```

---

### Task 4: Convert The Dockerfile And Build Command To Kali

**Files:**
- Modify: `docker/tools/Dockerfile`
- Modify: `tool_library/tool_image.py`
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `tests/execution/test_tool_image_policy.py`
- Modify: `tests/execution/test_kali_tool_image_release.py`

**Interfaces:**
- Consumes: `ToolImageBuildDefinition` from Task 1.
- Produces: `build_kali_tool_image_command(definition, tag, project_root, no_cache=True) -> tuple[str, ...]`.
- Produces CLI: `build --definition docker/tools/build-definition.json --tag xuanjipt-tools:kali-candidate-a`.

- [ ] **Step 1: Replace Debian-specific tests with failing Kali assertions**

Assert the generated command contains:

```python
assert "--platform" in command
assert "linux/amd64" in command
assert "--pull=false" in command
assert "--no-cache" in command
assert "--provenance=false" in command
assert not any("DEBIAN_SNAPSHOT" in value for value in command)
```

Assert the Dockerfile contains Kali repository labels, exact package build arguments, `SOURCE_DATE_EPOCH`, non-root execution, and no live Kali URL, `apt-get upgrade`, Docker socket, or raw runtime shell entrypoint.

- [ ] **Step 2: Run focused tests and confirm RED**

```powershell
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py -q
```

Expected: failures identify `DEBIAN_SNAPSHOT` and Debian source lines in the current implementation.

- [ ] **Step 3: Implement the Kali Dockerfile**

Use this deterministic structure:

```dockerfile
# syntax=docker/dockerfile:1.7
ARG BASE_IMAGE
FROM ${BASE_IMAGE}

ARG BASE_IMAGE
ARG KALI_SNAPSHOT_URL
ARG KALI_SNAPSHOT_ID
ARG KALI_INRELEASE_SHA256
ARG TOOL_LOCK_SHA256
ARG SOURCE_DATE_EPOCH
ARG BINUTILS_VERSION
ARG CA_CERTIFICATES_VERSION
ARG FILE_VERSION
ARG NMAP_VERSION

LABEL io.xuanjipt.tool-image="true" \
      io.xuanjipt.distribution="kali" \
      io.xuanjipt.platform="linux/amd64" \
      io.xuanjipt.base-image="${BASE_IMAGE}" \
      io.xuanjipt.kali-snapshot="${KALI_SNAPSHOT_ID}" \
      io.xuanjipt.kali-inrelease-sha256="${KALI_INRELEASE_SHA256}" \
      io.xuanjipt.tool-lock-sha256="${TOOL_LOCK_SHA256}"

ENV SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH} \
    PYTHONDONTWRITEBYTECODE=1

COPY kali.sources /etc/apt/sources.list.d/kali.sources

RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/kali.list \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       binutils="${BINUTILS_VERSION}" \
       ca-certificates="${CA_CERTIFICATES_VERSION}" \
       file="${FILE_VERSION}" \
       nmap="${NMAP_VERSION}" \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/* /tmp/* \
    && mkdir -p /work \
    && chown 65532:65532 /work

COPY --chmod=0755 entrypoint.sh /usr/local/bin/xuanjipt-tool-entrypoint
WORKDIR /work
USER 65532:65532
ENTRYPOINT ["/usr/local/bin/xuanjipt-tool-entrypoint"]
CMD ["tail", "-f", "/dev/null"]
```

The release helper renders `kali.sources` into a temporary build context only after validating the snapshot values. It must verify the downloaded `InRelease` digest before invoking Docker.

- [ ] **Step 4: Implement generic build arguments**

Remove `debian_snapshot` from `ToolImageDefinition` and generate `KALI_SNAPSHOT_URL`, `KALI_SNAPSHOT_ID`, `KALI_INRELEASE_SHA256`, `SOURCE_DATE_EPOCH`, the lock digest, and sorted package version arguments from `ToolImageBuildDefinition`.

- [ ] **Step 5: Run focused tests**

```powershell
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py -q
```

Expected: all selected tests pass and no Debian-specific build contract remains outside preserved historical documentation.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add docker/tools/Dockerfile tool_library/tool_image.py tool_library/tool_image_release.py scripts/manage_tool_image.py tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py
git commit -m "build: construct the tool image from Kali"
```

---

### Task 5: Prove Reproducibility With Two Uncached Builds

**Files:**
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `tests/execution/test_kali_tool_image_release.py`
- Runtime output: `outputs/tool-image/kali-reproducibility.json`

**Interfaces:**
- Produces: `verify_reproducible_build(first, second) -> ReproducibilityResult`.
- Produces CLI: `reproduce --definition docker/tools/build-definition.json --tag-a xuanjipt-tools:kali-repro-a --tag-b xuanjipt-tools:kali-repro-b --output outputs/tool-image/kali-reproducibility.json`.

- [ ] **Step 1: Write failing digest-comparison tests**

```python
def test_reproducibility_requires_identical_repository_digests():
    digest = "a" * 64
    result = verify_reproducible_build(
        {"image": f"xuanjipt-tools@sha256:{digest}", "cache_used": False},
        {"image": f"xuanjipt-tools@sha256:{digest}", "cache_used": False},
    )
    assert result.reproducible is True

    with pytest.raises(ValueError, match="not reproducible"):
        verify_reproducible_build(
            {"image": f"xuanjipt-tools@sha256:{'a' * 64}", "cache_used": False},
            {"image": f"xuanjipt-tools@sha256:{'b' * 64}", "cache_used": False},
        )
```

Also reject reused tags, missing `--no-cache` evidence, different build-definition digests, and different platforms.

- [ ] **Step 2: Run tests and confirm RED**

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py -q
```

Expected: reproducibility tests fail because the result contract is absent.

- [ ] **Step 3: Implement the reproduce command**

The command must run two separately tagged uncached builds, inspect both tags, compare their repository digests, and write stable JSON containing platform, build-definition digest, lock digest, first image, second image, command policy flags, and `reproducible: true`.

- [ ] **Step 4: Run the real reproducibility gate**

```powershell
python scripts/manage_tool_image.py reproduce --definition docker/tools/build-definition.json --tag-a xuanjipt-tools:kali-repro-a --tag-b xuanjipt-tools:kali-repro-b --output outputs/tool-image/kali-reproducibility.json
```

Expected: exit 0 and identical immutable repository digests. A mismatch stops this plan; inspect changed files, package maintainer scripts, timestamps, compression, and snapshot content before proceeding.

- [ ] **Step 5: Verify non-root and offline runtime probes**

```powershell
python scripts/manage_tool_image.py verify --definition docker/tools/build-definition.json --image ((Get-Content outputs/tool-image/kali-reproducibility.json -Raw | ConvertFrom-Json).first_image)
```

Expected: required labels match, runtime user is `65532:65532`, and verification uses `--pull=never --network none`.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add tool_library/tool_image_release.py scripts/manage_tool_image.py tests/execution/test_kali_tool_image_release.py
git commit -m "test: prove reproducible Kali tool image builds"
```

---

### Task 6: Publish The Candidate And Generate Bound Evidence

**Files:**
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `docker/tools/image-policy.json`
- Create: `knowledge_base/tools/tool-image.packages.json`
- Modify: `knowledge_base/tools/tool-image.cdx.json`
- Modify: `knowledge_base/tools/tool-image.grype.json`
- Modify: `tests/execution/test_tool_image_policy.py`
- Modify: `tests/execution/test_kali_tool_image_release.py`
- Runtime output: `outputs/tool-image/development-execution-policy.yaml`

**Interfaces:**
- Consumes environment: `XUANJIPT_TOOL_REGISTRY` containing the approved repository name without a tag.
- Produces CLI: `publish-candidate` prints the final registry digest.
- Produces CLI: `generate-evidence` writes CycloneDX, Grype, and a development-scoped release manifest.
- Produces verifier option: `--allow-disabled-development`, valid only when the policy keeps every real backend and capability disabled.

- [ ] **Step 1: Write failing publication and evidence tests**

Require the registry value to be a repository name, reject tags and digest suffixes, require the published identity to use that exact repository, and require SBOM and Grype commands to target the same immutable registry identity.

Require the release manifest to bind:

```python
assert manifest.image == scan_target == sbom_target
assert manifest.base_image == build_definition.base_image
assert manifest.platform == "linux/amd64"
assert manifest.approval_scope == "development"
assert manifest.production_approved is False
```

Require the generated development policy to differ from the checked-in policy only in candidate image identity and `allow_preproduction: true`; every real adapter, backend, capability, and enabled-tool list remains disabled or empty.

- [ ] **Step 2: Run tests and confirm RED**

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py tests/execution/test_tool_image_policy.py -q
```

Expected: publication/evidence tests fail because the new commands and schema-v2 manifest fields are absent.

- [ ] **Step 3: Implement candidate publication**

The command must retag the reproducible local digest, push it, inspect the registry result, and print the registry-returned repository digest. The registry digest, not the local tag, becomes authoritative.

Run:

```powershell
python scripts/manage_tool_image.py publish-candidate --reproducibility outputs/tool-image/kali-reproducibility.json --repository $env:XUANJIPT_TOOL_REGISTRY --output outputs/tool-image/kali-published-candidate.json
```

Expected: stable JSON contains one immutable registry repository digest and `published: true`.

- [ ] **Step 4: Implement evidence generation**

Run Docker Scout, Grype, and an offline `dpkg-query -W` probe as argument arrays. Verify their exit codes, write the complete sorted package inventory to `knowledge_base/tools/tool-image.packages.json`, hash all three files, parse their JSON, count Grype severities, verify all locked direct packages are represented in CycloneDX and the package inventory, write schema-v2 `docker/tools/image-policy.json` with development approval only, and write a temporary disabled candidate policy below `outputs/tool-image/`.

Run:

```powershell
python scripts/manage_tool_image.py generate-evidence --published outputs/tool-image/kali-published-candidate.json --build-definition docker/tools/build-definition.json --sbom knowledge_base/tools/tool-image.cdx.json --scan knowledge_base/tools/tool-image.grype.json --packages knowledge_base/tools/tool-image.packages.json --manifest docker/tools/image-policy.json --development-policy outputs/tool-image/development-execution-policy.yaml
```

Expected: manifest image, scan target, SBOM metadata, base approval, build definition, lock, package set, executable declarations, platform, and all hashes agree.

- [ ] **Step 5: Run the standalone development verifier**

Keep the checked-in policy unchanged and run the supply-chain verifier against the generated disabled candidate policy:

```powershell
python scripts/verify_tool_image.py --policy outputs/tool-image/development-execution-policy.yaml --manifest docker/tools/image-policy.json --allow-disabled-development
```

Expected: `verified=true`, `production_approved=false`, exact package count, exact executable count, and parsed severity counts.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add tool_library/tool_image_release.py scripts/manage_tool_image.py docker/tools/image-policy.json knowledge_base/tools/tool-image.packages.json knowledge_base/tools/tool-image.cdx.json knowledge_base/tools/tool-image.grype.json tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py
git commit -m "build: bind Kali image SBOM and vulnerability evidence"
```

---

### Task 7: Add Production Signing And Approval Gate

**Files:**
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `docker/tools/image-policy.json`
- Modify: `tests/execution/test_kali_tool_image_release.py`
- Modify: `tests/execution/test_tool_image_policy.py`

**Interfaces:**
- Consumes environment: `XUANJIPT_COSIGN_IDENTITY` and `XUANJIPT_COSIGN_ISSUER`.
- Produces: `SignatureVerification(identity, issuer, image, bundle_digest)`.
- Produces CLI: `verify-signature` and `approve-release`.

- [ ] **Step 1: Write failing signature and vulnerability-gate tests**

Cover missing identity, issuer mismatch, signature bound to another digest, mutable signature target, non-passed scan status, any nonzero Critical or High count, missing approval owner, and changed evidence after signature verification.

- [ ] **Step 2: Run tests and confirm RED**

```powershell
python -m pytest tests/execution/test_kali_tool_image_release.py tests/execution/test_tool_image_policy.py -q
```

Expected: production approval cases fail because signature verification and release approval commands are absent.

- [ ] **Step 3: Sign and verify the final registry digest**

After security review confirms the scan meets the documented threshold, run:

```powershell
cosign sign --yes ((Get-Content outputs/tool-image/kali-published-candidate.json -Raw | ConvertFrom-Json).image)
python scripts/manage_tool_image.py verify-signature --published outputs/tool-image/kali-published-candidate.json --identity $env:XUANJIPT_COSIGN_IDENTITY --issuer $env:XUANJIPT_COSIGN_ISSUER --output outputs/tool-image/kali-signature-verification.json
```

Expected: signature verification is bound to the exact final digest and stored as hashed evidence.

- [ ] **Step 4: Materialize production approval**

Run only after an explicit user approval of the exact final digest and scan summary:

```powershell
python scripts/manage_tool_image.py approve-release --manifest docker/tools/image-policy.json --signature outputs/tool-image/kali-signature-verification.json --owner $env:XUANJIPT_RELEASE_OWNER --output docker/tools/image-policy.json
```

Expected: `approval.scope = "production"`, `approval.state = "approved"`, a non-empty signature reference, named owner, timestamp, and unchanged release evidence hashes.

- [ ] **Step 5: Run focused production policy tests**

```powershell
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py tests/execution/test_stage4_docker_runtime.py -q
```

Expected: production manifest accepted; changed image, signature, scan, base approval, lock, SBOM, or package evidence rejected.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add docker/tools/base-image-approval.json docker/tools/image-policy.json tool_library/tool_image_release.py scripts/manage_tool_image.py tests/execution/test_kali_tool_image_release.py tests/execution/test_tool_image_policy.py
git commit -m "build: approve the signed Kali tool image"
```

---

### Task 8: Update Disabled Runtime Identity And Run Release Verification

**Files:**
- Modify: `knowledge_base/policies/execution_policy.yaml`
- Modify: `docs/开发文档/tool_image_operations.md`
- Modify: `README.md`
- Modify: `PROGRESS.md`
- Modify: `docs/superpowers/plans/2026-08-03-pentagi-tool-migration-remaining-work.md`

**Interfaces:**
- Consumes: production-approved `docker/tools/image-policy.json`.
- Produces: disabled runtime policy pointing at the approved Kali digest.
- Produces: the verified prerequisite for executable inventory and low-risk Operator family work.

- [ ] **Step 1: Update only the disabled image identity**

Set `container.image` to the final registry digest and retain exactly:

```yaml
real_execution:
  real_adapters_enabled: false
  enabled_real_tools: []

capability_routing:
  allow_preproduction: false

container:
  enabled: false
  pull_policy: never
  enabled_tools: []
```

All backend `enabled` fields and capability arrays remain disabled and empty.

- [ ] **Step 2: Run focused supply-chain verification**

```powershell
python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml --manifest docker/tools/image-policy.json
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_kali_tool_image_release.py tests/execution/test_stage4_docker_runtime.py tests/execution/test_docker_sandbox_lifecycle.py -q
```

Expected: verifier reports `verified=true` and `production_approved=true`; all selected tests pass.

- [ ] **Step 3: Run the complete regression gate**

```powershell
python -m pytest -q
python -m compileall -q agent_core tool_library tests
python -m agent_core.flow_cli --help
python -m agent_core.stage6_cli --help
git diff --check
```

Expected: every command exits 0. Line-ending warnings are acceptable only when `git diff --check` reports no whitespace errors.

- [ ] **Step 4: Run the live controlled adapter smoke**

Use a temporary policy fixture to enable only `file`, `strings`, and `nmap` against owned inputs. Verify one non-root read-only Flow sandbox is reused, raw stdout/stderr remains in evidence, Blackboard receives only parsed facts and references, and cleanup leaves zero managed containers and volumes.

- [ ] **Step 5: Reconcile documentation and task status**

Record the exact base digest, final image digest, platform, snapshot ID, lock digest, package versions, two-build evidence, SBOM digest/component count, scan digest/severity counts, signature identity, approval owner, focused/full/live test results, rollback predecessor, and the fact that all runtime capabilities remain disabled.

Mark only the Kali image-content and supply-chain prerequisite complete. Do not mark executable inventory, secret/egress, audit events, high-risk jobs, or staged rollout complete.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add knowledge_base/policies/execution_policy.yaml docs/开发文档/tool_image_operations.md README.md PROGRESS.md docs/superpowers/plans/2026-08-03-pentagi-tool-migration-remaining-work.md
git commit -m "docs: certify the disabled Kali tool image"
```

---

## Completion Gate

- [ ] The downloaded base candidate is `kalilinux/kali-rolling` for `linux/amd64` and is referenced only by repository digest after discovery.
- [ ] A user approved the exact base digest after reviewing its inspection and initial scan summary.
- [ ] The base approval record binds digest, platform, inspection evidence, owner, timestamp, and signature policy.
- [ ] The Kali APT source is an immutable signed snapshot with recorded `InRelease` digest and no live-source fallback.
- [ ] Direct package versions are exact and the complete installed package inventory is hashed.
- [ ] Two uncached builds from the same inputs produce the same repository digest.
- [ ] The final image is published under the approved registry repository and the registry-returned digest is authoritative.
- [ ] CycloneDX and Grype evidence target that exact final registry digest and match their manifest hashes and counts.
- [ ] Critical and High findings are zero; security exceptions are outside this plan and cannot silently bypass the gate.
- [ ] Base and final image signatures verify against the approved identities and issuers.
- [ ] Standalone verification, focused tests, full regression, compile checks, and live Docker smoke all pass.
- [ ] Runtime policy points at the approved digest while every real capability remains disabled.
- [ ] Rollback restores the predecessor's complete signed bundle rather than mixing old and new evidence.

## Self-Review Result

- Spec coverage: base download, digest pinning, human approval, Kali repository freezing, exact lock generation, deterministic build, SBOM, vulnerability scan, publication, signing, runtime policy, verification, documentation, and rollback are each assigned to a task.
- Boundary check: this plan ends at the disabled approved Kali image. Executable inventory and Operator-family implementation remain in the existing Tasks 13-18 plan.
- Placeholder scan: execution-time external values are named environment interfaces with fail-closed validation; no mutable tag, unspecified fallback, or silent default is permitted in a production path.
- Type consistency: base approval feeds build definition; build definition and lock feed reproducibility; published digest feeds evidence; evidence and signature feed release approval; release manifest feeds runtime policy.
