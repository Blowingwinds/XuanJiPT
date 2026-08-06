# Tool Image Operations

## Current Status

The checked-in image manifest is approved only for disabled local development
verification. It is not production approved and no real Docker capability is
enabled by the default policy.

- Image: `xuanjipt-tools@sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`
- Base: `kalilinux/kali-rolling@sha256:3093a0bd1f1196f4b10ab8e4a671929a6cd0153768642e6aa20dfced5e4132c5`
- Offline package bundle: `sha256:22fde788bab3b557d4978be8e862ba057c85f57936a22833eff60302d87b7ff4`
- Runtime user: `65532:65532`
- Development approval owner: `repository-maintainer`
- Development approval date: `2026-08-04T00:00:00Z`
- Rotation predecessor: not assigned for the local Kali candidate
- Production signature: not created
- Production approval: blocked by vulnerability findings and the absence of a
  published registry identity and signature

The direct package lock is:

```text
binutils=2.46.90.20260712-1
ca-certificates=20260601
file=1:5.47-4
nmap=7.99+dfsg-1kali1
openssl=3.6.3-1
```

## Build And Reproduce

The local image consumes only `docker/tools/kali-package-bundle`; its Dockerfile
does not run APT update or use a live repository. Two builds used
`--platform linux/amd64 --pull=false --no-cache --provenance=false` and
`SOURCE_DATE_EPOCH=1785643558`, and produced the same repository digest shown
above.

Generate all bound evidence through the repository command:

```text
python scripts/manage_tool_image.py generate-evidence --reproducibility outputs/tool-image/kali-local-reproducibility.json --build-definition docker/tools/build-definition.json --lock docker/tools/kali-tool-versions.lock --policy knowledge_base/policies/execution_policy.yaml --sbom knowledge_base/tools/tool-image.cdx.json --scan knowledge_base/tools/tool-image.grype.json --packages knowledge_base/tools/tool-image.packages.json --manifest docker/tools/image-policy.json --development-policy outputs/tool-image/development-execution-policy.yaml
```

## Local Tag Cleanup

Routine reproducibility checks use the fixed temporary tags
`xuanjipt-tools:kali-repro-a` and `xuanjipt-tools:kali-repro-b`. The canonical
local development tag is `xuanjipt-tools:kali-dev` and is always protected.
Cleanup enumerates only tags in the manifest image repository and protects the
manifest digest, base digest, reproducibility evidence, canonical tag, and any
evidence-bound reference.

The command is a dry-run unless `--apply` is supplied:

```text
python scripts/manage_tool_image.py cleanup-local --manifest docker/tools/image-policy.json --reproducibility outputs/tool-image/kali-local-reproducibility.json
```

The JSON result lists `plan.candidates` and `result.removed`. The destructive
form executes only `docker image rm <candidate>` for those planned tags:

```text
python scripts/manage_tool_image.py cleanup-local --manifest docker/tools/image-policy.json --reproducibility outputs/tool-image/kali-local-reproducibility.json --apply
```

This project command never runs global image pruning, builder-cache pruning, or
container/volume deletion. Review the dry-run output and obtain explicit
operator approval before using `--apply`.

Docker Scout recorded 143 versioned components. The complete final `dpkg`
inventory contains 101 packages and exactly matches the captured offline-build
inventory. Grype 0.116.1 reports 0 Critical, 1 High, 1 Medium, and no Low,
Negligible, or Unknown matches. These are image dependency matches, not
XuanJiPT source findings. Production approval remains blocked until the High
finding is resolved or handled by an approved release exception.

Run the independent supply-chain verifier:

```text
python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml --manifest docker/tools/image-policy.json --allow-disabled-development
```

The verifier requires the policy, manifest, local repository digest, required
labels, non-root user, exact direct package versions, declared executable
paths, lock digest, SBOM digest/components, vulnerability report, and approval
scope to agree. Its Docker probes use `--pull=never --network none`.

## Production Approval And Signing

Do not change `approval.scope` to `production` until all of these conditions
are satisfied:

1. Publish the image to the approved registry and replace the local-only image
   identity with the resulting registry repository digest.
2. Triage the scan, rebuild from a newer fixed snapshot where possible, and
   produce a manifest status of `passed` with zero Critical and zero High
   findings or obtain the separately documented security exception required
   by release policy.
3. Sign the published immutable identity from the approved CI identity:

```text
cosign sign --yes <registry>/<repository>@sha256:<published-digest>
cosign verify <registry>/<repository>@sha256:<published-digest> --certificate-identity <approved-ci-identity> --certificate-oidc-issuer <approved-oidc-issuer>
```

4. Store the verified signature reference in `approval.signature`, name the
   human release owner and approval timestamp, run the standalone verifier and
   live acceptance gate, then enable capabilities individually.

Signing was not run for the current local-only development image.

## Rotation

For each rotation:

1. Update the approved base digest, offline bundle, and exact versions in
   `docker/tools/kali-tool-versions.lock`.
2. Update its digest in the manifest and rebuild twice to prove identical
   repository digests.
3. Regenerate the SBOM and vulnerability report for that digest and update
   their hashes and counts.
4. Keep `container.enabled: false` and all capability lists empty while the
   candidate is reviewed.
5. Publish, sign, verify, and record the previous approved registry digest as
   `rotation_predecessor`.
6. Run the focused, full, live Docker, cancellation, and failure-injection
   gates before staged enablement.

## Rollback

The immediate safe rollback is to set `container.enabled: false`, disable the
Docker routing capability, and stop/remove all managed Flow sandboxes. Do not
point the current manifest at the predecessor while retaining the current SBOM
or scan because the verifier will reject that mixed evidence.

Production rollbacks must restore the predecessor's complete signed release
bundle: manifest, lock, SBOM, vulnerability report, policy identity, and
signature. Explicitly pull that immutable registry digest, run the standalone
verifier and the live smoke gate, then re-enable only the capabilities that
were approved for that predecessor. If the complete predecessor bundle is not
available or does not verify, remain disabled.
