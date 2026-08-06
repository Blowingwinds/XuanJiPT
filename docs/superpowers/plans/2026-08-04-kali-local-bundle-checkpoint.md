# Kali Local Bundle Checkpoint

Date: 2026-08-04

This checkpoint pauses the local-development variant of Task 3 after the
offline package bundle and reproducibility gate. No Git commit was created.

## Completed

- Approved development base:
  `kalilinux/kali-rolling@sha256:3093a0bd1f1196f4b10ab8e4a671929a6cd0153768642e6aa20dfced5e4132c5`.
- Captured 22 exact `.deb` files for the four direct packages and their
  transitive dependencies under `docker/tools/kali-package-bundle`.
- Captured the signed `InRelease`, APT package metadata, exact installed
  package inventory, per-package SHA-256 records, and a stable bundle manifest.
- Package-bundle digest:
  `sha256:22fde788bab3b557d4978be8e862ba057c85f57936a22833eff60302d87b7ff4`.
- Exact direct packages:
  `binutils=2.46.90.20260712-1`, `ca-certificates=20260601`,
  `file=1:5.47-4`, and `nmap=7.99+dfsg-1kali1`.
- Local lock digest:
  `sha256:5a79b275fd35fe3764081f615ffe05fa7ae670cc4069ae14fc7c28efa97606ef`.
- `ToolImageBuildDefinition` validates the repository-owned local bundle and
  refuses missing, changed, or version-mismatched package files.
- `Dockerfile.kali.local` performs no APT update and installs only from the
  verified local package bundle.
- BuildKit timestamps and package-maintainer outputs were normalized. Two
  independent builds used `--pull=false --no-cache --provenance=false`,
  `linux/amd64`, and `SOURCE_DATE_EPOCH=1785643558`.
- Both builds produced:
  `xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`.
- The image is non-root at `65532:65532`; size is `126149995` bytes.
- Focused verification: `53 passed`; Python compile check exited 0.

## Important Boundary

The checked-in legacy `docker/tools/Dockerfile`, `tool-versions.lock`,
`image-policy.json`, and runtime execution policy still describe the disabled
Debian development prototype. The local Kali work is isolated in
`Dockerfile.kali.local`, `kali-tool-versions.lock`, `build-definition.json`,
and `base-image-approval.json`. Do not switch the runtime policy until the Kali
SBOM, vulnerability report, package inventory, and manifest are bound to the
reproducible digest.

## Resume Here

1. Generate CycloneDX SBOM for the immutable local digest.
2. Run Grype against the same digest and record severity counts.
3. Export the complete installed package inventory from the final image and
   compare it to the captured bundle inventory.
4. Materialize a development-only Kali image manifest and keep all real
   capabilities disabled.
5. Run standalone supply-chain verification, focused runtime tests, the full
   pytest suite, compile checks, and `git diff --check`.
6. Reconcile or replace the legacy Debian Dockerfile/lock only after those
   gates pass.

Runtime evidence is stored in
`outputs/tool-image/kali-local-reproducibility.json`.

## Handoff Verification

- Re-ran with the repository root on `PYTHONPATH`: Kali release tests passed
  (`53 passed`), and release plus policy tests passed (`74 passed`).
- `python -m compileall -q tool_library scripts tests/execution` passed.
- `git diff --check` passed; only Git line-ending normalization warnings were
  emitted.
- The Docker API was unavailable in this session, so no new image inspection
  was attempted. The recorded immutable digest and two-build evidence above
  remain the source of truth until Docker is available again.
