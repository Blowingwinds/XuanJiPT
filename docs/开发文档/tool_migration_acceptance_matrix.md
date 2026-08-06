# Preproduction Capability Acceptance Matrix

This document is the final handoff for the machine-readable matrix at
`docs/开发文档/tool_migration_acceptance_matrix.yaml`. Verify it with:

```text
python scripts/verify_preproduction_readiness.py --require-ready
```

## Decision

The preproduction test-only profile is accepted for one controlled Flow against
exactly `192.168.240.128`. The checked-in default execution and egress policies
remain disabled. Production is blocked and is not enabled by this handoff.

The scope excludes CIDR ranges, neighbor or peer discovery, any second target,
credentials, exploitation, writes, listeners, shell, arbitrary commands, and
real external Browser/Search/Provider traffic. Secrets must remain opaque
references issued by the local SecretBroker. Every network request must pass
the centralized egress policy. Failure injection uses local fakes only and
never stops the Docker daemon or VM.

## Evidence

- Full non-live regression: `python -m pytest -q` -> `481 passed, 7 skipped`.
- Failure-injection acceptance: `python -m pytest -m failure_injection -q -s`
  -> `10 passed, 469 deselected`; all ten fault plans use local fakes.
- Related recovery, job, lease, sandbox, audit, and egress tests: `65 passed`.
- Compile check: `python -m compileall -q agent_core tool_library tests scripts`
  -> passed.
- Image verification: `verified=true`, digest
  `sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`;
  `production_approved=false`.
- Agent-to-Docker live Flow: `tests/live/test_agent_planning_flow.py` ->
  `1 passed`; exact target only, with no external Provider calls.
- Low-risk Docker coverage: `tests/live/test_docker_low_risk_tools.py` ->
  `4 passed`; `file`, `strings`, `readelf`, and `objdump` used bounded artifact
  or ELF evidence, and `openssl` attempted only `192.168.240.128:443` and
  returned the controlled `process_exit_nonzero` result.
- Post-run managed Docker residue: `0` containers and `0` volumes.

Repository-scoped local image cleanup is also complete: the dry-run planner
protects the manifest, base, reproducibility, canonical development, and
Evidence-bound references and selects only disposable same-repository tags.
Host BuildKit cache cleanup remains outside this repository command.

The real-Agent CLI acceptance boundary has now executed successfully with an
explicit HTTPS Agent endpoint, expected peer, SecretBroker source environment
variable, and exact VM acknowledgement. The Flow used only the authorized
`192.168.240.128` target, completed the durable CLI `create` path, and left zero
managed containers and volumes. Browser/Search/Provider traffic remained off.

The ten local-fake fault plans are `container_death`, `daemon_unavailable`,
`worker_crash`, `sqlite_busy`, `lease_expired`, `stale_fence`, `cancelled`,
`timeout`, `output_overflow`, and `network_denied`. Terminal transitions are
bounded and idempotent; leases are released or expired, fake sandboxes are
removed, and raw output remains behind opaque Evidence references.

## Capability Status

| Capability | Acceptance status | Boundary |
| --- | --- | --- |
| `file`, `strings` | Accepted for preproduction test-only | Pinned Docker image; `/work` artifact only; bounded Evidence output |
| `readelf`, `objdump` | Accepted for preproduction test-only | Digest-checked ELF fixture; parser failures are bounded and evidenced |
| `nmap` | Accepted for preproduction test-only | One exact target, `192.168.240.128`; no CIDR or discovery |
| `openssl` | Accepted for preproduction test-only | One bounded attempt to `192.168.240.128:443`; no alternate host or port |
| Browser/Search/Provider | Fixture-only | No real external access or fallback |
| Agent intent/planning | Accepted for one controlled live CLI Flow | Explicit HTTPS endpoint/peer; output is revalidated against persisted scope |
| Persisted job/recovery | Accepted by local-fake matrix | Lease fencing, terminal transition, replay, and idempotent recovery |
| High-risk capabilities | Denial-only | Credentials, exploit, write, listener, shell, and arbitrary command remain prohibited |

Every row has a policy owner, rollback owner, image identity where applicable,
and residual-risk statement. All row-level `production_enabled` values are
`false`.

## Production Blockers

Production remains explicitly blocked because the current development image has
not received a final registry release approval or verified signature, and the
release package has no named release owner, named rollback owner, or complete
rollback bundle. The vulnerability gate is also not approved (`0 Critical,
1 High, 1 Medium`). These are release-governance blockers, not a request to
broaden the current preproduction scope.

## Stop And Cleanup

If a future live test observes that the VM is powered off or unavailable, stop
immediately and wait for the operator to restart it; do not retry or select a
different target. On every abnormal or terminal path, stop the run, release the
lease, remove managed containers and volumes, and record the bounded outcome.
