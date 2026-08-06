# Kali Evidence Checkpoint

Date: 2026-08-04

The local Kali supply-chain evidence gate is complete. No Git commit was
created.

## Bound Development Candidate

- Image: `xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`.
- Base: `kalilinux/kali-rolling@sha256:3093a0bd1f1196f4b10ab8e4a671929a6cd0153768642e6aa20dfced5e4132c5`.
- Runtime: `linux/amd64`, user `65532:65532`.
- Offline bundle: `sha256:22fde788bab3b557d4978be8e862ba057c85f57936a22833eff60302d87b7ff4`.
- Tool lock: `sha256:5a79b275fd35fe3764081f615ffe05fa7ae670cc4069ae14fc7c28efa97606ef`.
- Complete package inventory: 101 packages.
- CycloneDX: 143 versioned components.
- Grype 0.116.1: 0 Critical, 1 High, 1 Medium, 0 Low, 0 Negligible, 0 Unknown.

The schema-v2 manifest binds the build definition, reproducibility record,
lock, complete package inventory, SBOM, Grype report, labels, direct packages,
and declared executables. The checked-in runtime policy carries the Kali image
identity while every real execution path remains disabled.

## Verification

- Kali supply-chain focus: `81 passed`.
- Stage 4 Docker runtime and lifecycle focus: `30 passed`.
- Standalone verifier: `verified=true`, `production_approved=false`.
- Full suite: `378 passed in 19.47s`.
- Compile and patch checks: exit 0.

## Manual Runtime Demonstration

The exact digest above completed a user-authorized, host-discovery-only Nmap
run against `192.168.10.1/24` in an auto-removed Docker container. The
successful command used Nmap's `--unprivileged` mode and retained the non-root
image user, read-only root filesystem, all-capability drop,
`no-new-privileges`, and bounded process, memory, and CPU settings.

Result: `256 IP addresses (0 hosts up) scanned in 104.16 seconds`. The first
invocation without `--unprivileged` failed before scanning because Nmap's
default discovery path required a raw socket unavailable to the restricted
container. No temporary container remained afterward.

This is manual Docker runtime evidence only. It made no code or policy change,
and the Agent, backends, capabilities, adapters, and tools remain disabled.

## Resume Here

1. Generate the complete executable inventory from this exact manifest and
   SBOM. Do not use a tag or the historical Debian prototype.
2. Assign every discovered executable exactly one disposition: `controlled`,
   `service_only`, `interactive_isolated`, `catalog_only`, or `prohibited`.
3. Add low-risk Operator families incrementally with typed inputs, fixed argv,
   parser fixtures, scope enforcement, evidence capture, and output limits.
4. Keep the default policy disabled throughout inventory and adapter work.
5. Do not begin production signing or approval while the High vulnerability,
   registry publication, live acceptance, and production ownership remain
   unresolved.
