# XuanJiPT Development Progress

Last updated: 2026-08-06

## 2026-08-06 GitHub Code-Only Workspace Synchronization

The working tree was manually organized and the application changes were
published without committing the locally generated Kali image payload:

- code-only commit `c9de51d` (`Complete preproduction Flow and tool migration
  gates`) is pushed to `origin/codex/flow-p0-realtime-overhaul`, and an
  independent `git ls-remote` check returned the same object ID;
- `docker/tools/kali-package-bundle/` remains available locally for offline
  Docker builds but is ignored by `.gitignore`, so its `.deb` packages and APT
  indexes are not part of the GitHub commit graph;
- `.env`, `outputs/`, pytest caches, and Python caches remain ignored and were
  not staged;
- fresh verification after the code-only cleanup: `481 passed, 7 skipped`,
  `python -m compileall -q agent_core tool_library tests scripts` passed, and
  `verify_preproduction_readiness.py --require-ready` returned
  `valid=true`, `full_flow_execution_ready=true`, with no readiness blockers;
- the default policy remains fail-closed and production execution remains
  disabled.

## 2026-08-06 Status Reconciliation And Fresh Baseline

The current working tree was rechecked before entering the next live gate:

- `python -m pytest -q` -> `480 passed, 7 skipped in 26.33s`;
- `python -m compileall -q agent_core tool_library tests scripts` -> passed;
- `git diff --check` -> passed, with only existing LF/CRLF conversion warnings;
- `python scripts/verify_preproduction_readiness.py --require-ready` ->
  `valid=true`, `full_flow_execution_ready=true`;
- the branch is `codex/flow-p0-realtime-overhaul`; the runtime, policy, test,
  image-definition, and documentation work is recorded in the code-only
  commit above, while the generated local Kali bundle remains outside Git.

Wave 2 deterministic replan, repository-scoped local image cleanup, and the
real natural-language CLI Flow are now accepted in the dated checkpoints below.
The remaining boundaries are external Browser/Search/Provider sandbox evidence,
optional low-risk Operator family expansion, and production release governance.

## 2026-08-06 Real Natural-Language CLI Live Acceptance

The durable natural-language CLI entry completed its acknowledged live Flow
against exactly `192.168.240.128`:

- `python -m pytest tests/live/test_agent_natural_language_cli_flow.py -m
  "agent_live and docker_live" -q -s` -> `1 passed, 1 deselected in 44.56s`;
- the run used the configured HTTPS Agent endpoint with an explicit expected
  peer, a one-shot SecretBroker grant, the test-only Docker Nmap policy, and
  planner `single_host_nmap_replan`;
- Flow/Task reached `finished`; ordered input/task/status events, report scope,
  Evidence ownership, structured Blackboard facts, empty leases, and cleanup
  assertions all passed;
- raw Nmap XML was read only through authorized Evidence and was absent from
  Blackboard/report state; no secret value or secret environment name entered
  the persisted snapshot;
- managed Docker container and volume checks returned zero after completion.

The first live attempt was denied before Agent transport because the endpoint's
explicit DNS peer was RFC1918 while the generated test policy had an empty
private allowlist. A RED/GREEN regression now allows only that explicitly
provided RFC1918 peer, while loopback, link-local, multicast, reserved, and
unspecified addresses remain denied. No second target or high-risk capability
was enabled.

Post-acceptance verification:

- `python -m pytest -q` -> `481 passed, 7 skipped in 27.22s`;
- compileall passed; image verification returned `verified=true` for digest
  `sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`;
- readiness returned `valid=true`, `full_flow_execution_ready=true`;
- production remains disabled and the checked-in policies remain fail-closed.

## 2026-08-05 Inline Execution Baseline

The current working tree baseline was re-run before continuing the roadmap:

- `python -m pytest -q` -> `475 passed, 7 skipped`;
- `python -m compileall -q agent_core tool_library tests scripts` -> passed;
- `git diff --check` -> passed, with only existing LF/CRLF conversion warnings;
- `python scripts/verify_preproduction_readiness.py --require-ready` ->
  `valid=true`, `full_flow_execution_ready=true`;
- the branch is `codex/flow-p0-realtime-overhaul`, ahead of its remote by one
  commit, with the existing runtime/policy/test work still uncommitted.

The VM prerequisite for the next live gate has been confirmed by the operator.
The remaining live prerequisites are the exact target acknowledgement,
Docker daemon, separately supplied HTTPS Agent endpoint/expected peer, and the
SecretBroker environment variable. The deterministic Wave 2 replan and the
real natural-language CLI Flow have not yet been run in this execution.

## 2026-08-05 Local Image Cleanup Gate

Repository-scoped local image cleanup is implemented and verified:

- `python -m pytest tests/execution/test_kali_tool_image_release.py -q` ->
  `62 passed`;
- dry-run selected only `xuanjipt-tools:kali-repro-g` and
  `xuanjipt-tools:kali-repro-h`;
- manifest/base/reproducibility/evidence-bound references and the canonical
  development tag were protected;
- no `docker image rm`, image prune, builder-cache prune, container removal,
  or volume removal was run;
- full non-live regression after the gate: `480 passed, 7 skipped`;
- compileall and readiness verification passed.

The remaining `Build Cache` reported by `docker system df` is intentionally
outside this repository command and requires separate host maintenance.

## 2026-08-05 Deterministic Wave 2 Replan Live Acceptance

The exact-target Wave 2 Flow completed against the operator-confirmed VM:

- Non-live replan/scope contract: `20 passed`;
- `python -m pytest tests/live/test_agent_planning_flow.py -m docker_live -q -s`
  with target and acknowledgement both `192.168.240.128`: `1 passed in 35.54s`;
- the harness used the real Docker Stage 4/Nmap path and a deterministic local
  Agent transport response, so no external Provider request was made;
- the Flow used `single_host_nmap_replan`, produced a bounded replan proposal,
  and left every follow-up Action terminal or pruned;
- persisted state contained only the authorized host; raw Nmap XML was read
  back through authorized Evidence and was absent from Blackboard/report data;
- lease state was empty at terminal completion and read-only Docker checks found
  zero managed containers and zero managed volumes.

This is Wave 2 preproduction test-only evidence. The real natural-language CLI
entry remains a separate pending live gate.

## 2026-08-05 Real Agent Entry And Natural-Language CLI Boundary

The first two development tasks are implemented without enabling checked-in
defaults or making a live request:

- `build_flow_application(...)` now accepts an explicit Agent policy, creates a
  per-identity one-shot SecretBroker grant, and routes Agent transport through
  `NetworkPolicy`.
- `flow_cli` now accepts `--agent-policy` and `--agent-secret-env`; plaintext
  secret material is used only to issue the in-memory grant and is not persisted.
- Added `tests/live/test_agent_natural_language_cli_flow.py`, which invokes the
  real CLI natural-language `create` path and asserts terminal status, ordered
  events, Evidence/Blackboard boundaries, lease release, and cleanup.
- Added fixture-only Agent policy
  `tests/fixtures/policies/agent_cli_test.yaml`; a real run must use a separate
  user-supplied HTTPS endpoint policy and expected peer.
- With no explicit Agent/VM prerequisites, the new live gate skips safely:
  `12 passed, 1 skipped` in the focused CLI/live selection.
- Agent/egress/CLI/readiness focused verification: `34 passed, 1 skipped`.
- Full non-live regression after the implementation: `475 passed, 7 skipped`.
- `python -m compileall -q agent_core tool_library tests scripts` and
  `git diff --check` passed. The readiness verifier returned `valid=true` and
  `full_flow_execution_ready=true`.
- Read-only Docker residue checks returned zero managed containers and zero
  managed volumes.

Implementation plan and execution record:
`docs/superpowers/plans/2026-08-05-real-natural-language-agent-cli-flow.md`.

The actual Agent endpoint plus Docker CLI Flow remains pending explicit
endpoint, expected-peer, SecretBroker environment, and VM acknowledgement.
No live request was made in this development step.

## 2026-08-05 Capability Acceptance Matrix And Final Handoff Refresh

The acceptance source and human handoff now reflect the completed preproduction
test-only evidence:

- Matrix: `docs/开发文档/tool_migration_acceptance_matrix.yaml`.
- Handoff: `docs/开发文档/tool_migration_acceptance_matrix.md`.
- Full non-live regression: `475 passed, 7 skipped`; compileall passed.
- Low-risk Docker coverage: `4 passed`; Agent-to-Docker Flow: `1 passed`.
- Local-fake failure injection: `10 passed`; all ten required fault plans,
  zero real network calls, and zero daemon/VM stop calls.
- Managed Docker residue: `0` containers and `0` volumes.
- Preproduction test-only is accepted for exactly `192.168.240.128`.
  Production remains blocked by release approval, vulnerability, signature,
  ownership, and rollback-bundle requirements.

The matrix verifier is the final readiness check:

```text
python scripts/verify_preproduction_readiness.py --require-ready
```

No additional live test is required for this handoff. If a future live run
finds the VM powered off or unavailable, stop immediately and wait for operator
restart; do not retry or switch targets.

## 2026-08-05 Local Fake Failure-Injection And Recovery Acceptance

The deterministic recovery matrix now runs entirely with local fakes. It does
not contact `192.168.240.128`, make external Provider/Browser/Search requests,
or stop the real Docker daemon or VM.

- `python -m pytest -m failure_injection -q -s` ->
  `10 passed, 469 deselected in 2.84s`.
- Covered fault plans: `container_death`, `daemon_unavailable`,
  `worker_crash`, `sqlite_busy`, `lease_expired`, `stale_fence`, `cancelled`,
  `timeout`, `output_overflow`, and `network_denied`.
- Every case reached `failed`, `cancelled`, or `timed_out`; released or expired
  its SQLite lease; removed all fake managed sandboxes; emitted exactly one
  durable terminal tool-call transition; and completed two recovery attempts
  without duplicating terminal state.
- The output-overflow case retained bounded bytes in owned Evidence and exposed
  only the opaque Evidence reference. Network denial occurred before fake
  sandbox creation. Daemon and SQLite unavailability were injected once and
  recovered on the deterministic retry.
- The RED matrix found that `InMemoryEnvironmentGraphStore` committed the same
  `(task_id, source_action_id, truth_version_after)` delta twice during retry.
  It now mirrors the Neo4j `MERGE` identity and reports only the first commit.
- Related recovery/job/lease/sandbox/audit/egress tests: `65 passed`.
- Full non-live regression: `473 passed, 6 skipped`; compileall and
  `git diff --check` passed, preproduction readiness remains `true`, and
  read-only Docker residue checks returned zero containers and zero volumes.

The capability acceptance matrix and final handoff were refreshed in the next
checkpoint above. Production enablement remains blocked.

## 2026-08-05 Low-Risk Docker Coverage Acceptance

The authorized low-risk Docker coverage was executed with the target and
acknowledgement both exactly `192.168.240.128`, test-only policy, and an
explicit TLS probe port of `443`:

- `python -m pytest tests/live/test_docker_low_risk_tools.py -m docker_live -q -s`
  -> `4 passed in 7.70s`.
- `file` and `strings` succeeded on the uploaded bounded artifact; malformed
  non-ELF `readelf` and `objdump` cases returned the expected bounded parser
  failures with Evidence references.
- Pinned-image ELF fixture parsing succeeded for `file`, `readelf`, and
  `objdump`, with structured outputs only and raw streams retained in
  Evidence.
- `openssl` attempted only `192.168.240.128:443` and returned a bounded
  `process_exit_nonzero` result with Evidence; no other target or port was
  selected.
- The live harness now seeds the minimum Flow/Task identity and acquires and
  releases SQLite leases with fencing tokens before direct audited runner
  calls. This preserves the durable tool-call audit contract.
- Post-run managed container and volume checks returned zero. Full non-live
  regression remains `461 passed, 6 skipped`; preproduction readiness remains
  `true` and production remains disabled.

Next action is local fake fault-injection and recovery acceptance. If a future
live run observes the authorized VM powered off or otherwise unavailable, stop
immediately and wait for operator restart; never retry against another target.

## 2026-08-05 Minimal Critical-Path Baseline

Before beginning the confirmed test-only preproduction critical path, the
current working tree was measured without reverting existing changes:

- Full regression: `423 passed, 6 skipped in 22.29s`. The skipped cases are
  opt-in live tests; no real external Provider traffic or daemon fault
  injection was run.
- `python -m compileall -q agent_core tool_library tests scripts` exited 0.
- `git diff --check` exited 0; Git reported only existing LF/CRLF conversion
  warnings.
- The development image verifier returned `verified=true` and
  `production_approved=false` for
  `xuanjipt-tools@sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`,
  runtime user `65532:65532`, five direct packages, and six declared
  executables.
- The checked-in execution policy remains disabled for all real adapters,
  backends, capabilities, and containers. The authorized live target remains
  exactly `192.168.240.128`.

This supersedes the older 408/5 and README 415/6 local count snapshots for
the current dirty working tree; the historical records remain unchanged.

## 2026-08-05 Preproduction Critical-Path Development Gate

The development required before the separately authorized complete real-system
Flow is implemented and locally verified. The complete Flow itself has not
been run in this gate.

- Full non-live regression: `461 passed, 6 skipped`. The six skips are the
  opt-in Docker live tests; no external Provider traffic or daemon/VM fault
  injection was performed.
- `python -m compileall -q agent_core tool_library tests scripts`: passed.
- Image verification: `verified=true`, `production_approved=false`, digest
  `sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`,
  runtime user `65532:65532`, six executables.
- Read-only Docker residue checks found zero managed containers and zero
  managed volumes.
- `python scripts/verify_preproduction_readiness.py --require-ready` passed;
  the acceptance matrix is
  `docs/开发文档/tool_migration_acceptance_matrix.yaml` and the human-readable
  handoff is `docs/开发文档/tool_migration_acceptance_matrix.md`.

Implemented gates include identity-bound Agent analysis, opaque one-shot
SecretBroker grants, centralized fail-closed DNS/peer/redirect/proxy Egress
decisions, explicit Docker `egress_targets`, durable redacted tool-call
transitions, denial-first high-risk policy, exact-target live harness checks,
local Browser/Search fixtures, and idempotent cleanup assertions. The checked-in
execution, egress, high-risk, Browser/Search, and Agent defaults remain
disabled or fixture-only; production remains disabled.

Next action is an explicit operator go/no-go for the separate complete Flow
run against exactly `192.168.240.128`. On any stop condition, terminate the
run, release the lease, and remove managed containers and volumes in `finally`.

## 2026-08-05 First Real LLM + Real-Host Flow

The first end-to-end Flow using the configured OpenAI-compatible Agent backend
and the explicitly authorized VMware host-only VM `192.168.240.128` completed
successfully. The checked-in default policy stayed disabled; the run used the
test-only Docker Nmap policy and the constrained `single_host_nmap` planner.

Run record:

- Agent endpoint: `https://6a.g-bits.com/v1`; model: `gpt-5.6-sol` (API key is
  read from `.env` and is not recorded here).
- Flow: `flow-a5a6f44d726351cda42bad58ce5cb27b`; Task:
  `task-e823c5c3420a4a78bf0ef80f98afd9af`.
- Terminal state: Flow/Task `finished`; 25 ordered events; memory version 1;
  no pending question or approval and no active lease.
- Stage 1 contained exactly one Action: `op_port_scan` against the authorized
  host. Nmap returned 15 open ports: `21, 22, 80, 135, 139, 445, 3306, 3389,
  8009, 8080, 49152, 49153, 49154, 49155, 49156`.
- Raw Nmap stdout was stored as encrypted, Flow/Task/Action-owned Evidence
  (`sha256:cc7c8ee9e2dfce93f6bc4ccaa39ebc701df45cfe32d908999ec588ba977caaa5`,
  5,245 bytes). Blackboard and report contain only parsed port/service facts
  and the Evidence reference; raw Nmap XML is absent from both.
- Persisted state contains no IPv4 target other than `192.168.240.128`.
  Read-only Docker checks after completion returned zero containers and zero
  volumes.

The optional `naabu` workflow step was unsupported because no adapter is
registered; the required Nmap step succeeded, so this does not affect the
single-host low-risk acceptance. The next wave is the deterministic,
scope-constrained replan from these Nmap facts.

## 2026-08-05 Real Single-Host Agent-to-Docker Flow Checkpoint

The first complete low-risk Flow was executed against the explicitly owned
VMware host-only Windows VM `192.168.240.128`. This checkpoint keeps the
checked-in default execution policy disabled and uses the test-only Nmap Docker
policy with the pinned development image.

Implemented for this gate:

- `build_flow_application(...)` accepts an explicit constrained Planner.
- Stage 6 rejects every planned `target`, `host`, and `url` outside the
  persisted Flow scope before reviewer or runtime execution.
- `build_single_host_nmap_stage1_plan(...)` emits exactly one real
  `op_port_scan` Action and no Mock follow-up Actions.
- Flow creation accepts an optional pre-authorized scope, so Agent intent
  output that proposes another host becomes a pending scope-expansion question.
- `flow_cli` accepts `--execution-policy`, `--planner single_host_nmap`, and a
  single `--scope` value for controlled live runs.
- The Agent intent prompt path now resolves to the checked-in
  `prompts/agents/intent_agent_prompt.md` asset; the previous missing path
  caused every default Agent intent call to fail before HTTP execution.

Live verification:

- `python -m pytest tests/live/test_agent_planning_flow.py -m docker_live -q -s`
  with both target variables exactly `192.168.240.128` -> `1 passed in 36.31s`.
- The test used the real OpenAI-compatible Agent backend boundary with a
  deterministic in-process HTTP response, the real Docker Stage 4 runtime and
  Nmap, Evidence-backed raw output, structured Blackboard facts, report
  generation, released leases, and zero managed sandboxes.
- No CIDR range, peer discovery, second host, credential action, exploit,
  provider call, or high-risk capability was used.

This proves one real single-host low-risk Flow, not full multi-Operator tool
coverage or production enablement. Browser/Search, secret/egress governance,
durable audit events, high-risk isolation, and failure-injection work remain
deferred as planned.

## 2026-08-04 Next Gate: Real-Environment Verification

The user confirmed that the next meaningful development gate is one controlled
test in a suitable real Docker environment. Do not continue expanding tool
capabilities on top of the unverified Task 3 draft before this gate.

Required order:

1. Generate `knowledge_base/tools/kali_tool_inventory.json` from the exact
   immutable Kali image and review every non-`catalog_only` disposition.
2. Run the focused inventory, adapter, and orchestration contracts.
3. Create a test-only policy fixture that enables only the Docker backend and
   Nmap with `allow_preproduction: true`; do not enable the checked-in default
   policy.
4. Run one Agent end-to-end Flow against an explicitly owned local test target:
   `Flow input -> planning -> lease/HITL -> Operator -> Docker Adapter ->
   Evidence -> Blackboard -> cleanup`.
5. Confirm raw output exists only in Evidence, Blackboard contains only bounded
   structured facts and references, execution identity and scope are retained,
   leases are released, and no managed container or volume remains.
6. Run the broader regression gate only after the focused live Flow succeeds.

Until an appropriate environment is available, keep every backend, real tool,
and capability disabled. Production signing, approval, rollout, and high-risk
execution remain outside this first live verification gate.

## 2026-08-05 Controlled Single-Host Live Flow Checkpoint

The first controlled Agent Flow was executed against the explicitly owned
Windows VM target `192.168.240.128` on the VMware host-only network. The test
used a test-only policy fixture under `tests/fixtures/policies/` and did not
modify the checked-in default policy.

Live path and safety boundary:

- Flow input used a deterministic scoped analyzer with exactly one private
  unicast target: `192.168.240.128`.
- Planning produced the normal basic exposure DAG; only the `op_port_scan`
  action used the real Docker Operator runtime. Other unsupported follow-up
  Operators remained mock/controlled runtime paths and did not create network
  adapters.
- The Nmap adapter now uses fixed `--unprivileged -Pn -sT -sV
  --version-light -n -T3 --top-ports 100 --max-retries 1 --host-timeout 120s`
  arguments, so it does not perform DNS lookups or accept a caller-authored
  command/target range.
- The image was the immutable Kali digest
  `xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`,
  running as `65532:65532` in the Docker Flow sandbox.

Observed result:

- `python -m pytest tests/live/test_docker_nmap_flow.py -m docker_live -q -s`
  -> `1 passed in 38.74s`;
- Flow id: `flow-bbffc35377735012b85e819eb1daee01`;
- 14 open ports were recorded: `21, 22, 80, 135, 139, 445, 3306, 3389,
  8009, 8080, 49152, 49153, 49154, 49155`;
- raw stdout was persisted as encrypted Evidence with Flow/Task/Action
  ownership; Blackboard contained only bounded parsed facts and no Nmap XML;
- execution identity and exact scope were retained, leases were empty at
  terminal state, and post-test managed container and volume counts were zero.

This is a successful preproduction single-host live acceptance. It does not
approve the image for production, enable the checked-in default policy, or
authorize scanning any other host or network range.

## 2026-08-05 Next Tasks: Low-Risk Docker Coverage And Full Acceptance

Status: in progress. The checked-in default execution policy remains disabled;
all live execution uses test-only policy fixtures and an explicitly acknowledged
single-host target. The authorized network target for this work is exactly
`192.168.240.128` on the VMware host-only network. No CIDR range, peer discovery,
or other host is in scope.

Required delivery order:

1. Expand real Docker coverage for the controlled low-risk adapters: `file`,
   `strings`, `readelf`, `objdump`, and an explicitly configured `openssl`
   TLS endpoint. Verify artifact upload/download, Flow sandbox reuse and
   cross-Flow isolation, non-root/read-only/no-host-mount constraints, bounded
   output, parser failures, Evidence ownership, and cleanup.
2. Exercise the real Agent/LLM intent and planning path, including constrained
   replanning and DAG patches. Agent output must not expand the exact authorized
   scope `192.168.240.128`.
3. Complete opaque secret grants and centralized DNS/redirect/egress policy;
   prove that plaintext secrets are absent from serialized state, events,
   Blackboard, Evidence previews, and reports.
4. Persist ordered, idempotent, redacted tool-call audit events and verify
   replay after worker/process restart and Flow recovery.
5. Add one-shot high-risk/interactive governance tests for approval, leases,
   fencing, cancellation, timeout, output limits, and default denial. Do not
   enable real credential or exploitation actions without separate approval.
6. Add failure-injection acceptance for container/daemon death, worker crash,
   SQLite contention, lease expiry, stale fencing, cancellation, timeout,
   output overflow, and network denial. Every terminal path must release leases
   and leave no managed container or volume.
7. Add explicit Browser/Search/Provider sandbox live tests; no implicit provider
   fallback or unscoped external network access.
8. Create the capability acceptance matrix with catalog/implementation/fake/live
   evidence, production enablement, policy owner, rollback owner, and residual
   risk. Production enablement remains blocked until the Kali image has a final
   registry digest, passing vulnerability gate, verified signature, named owner,
   and rollback bundle.

Item 1 is complete at the 2026-08-05 low-risk checkpoint below. The next
implementation wave starts with scoped build-artifact lifecycle management and
item 2's Agent planning boundary. `provider_live` and `failure_injection` are
not yet registered; skipped live tests do not satisfy the final acceptance
gate.

## 2026-08-05 Low-Risk Docker Adapter Live Expansion Checkpoint

The first low-risk artifact live wave now runs through the real Docker
`BackendAtomicActionRunner` and the pinned development image. It uses the
explicitly acknowledged scope `192.168.240.128` only as Flow scope; artifact
analysis itself does not send network traffic to the VM.

Verification evidence:

- `python -m pytest tests/live/test_docker_low_risk_tools.py -m docker_live -q -s`
  -> `2 passed in 2.97s`;
- `file` and `strings` executed successfully against the uploaded artifact;
- `readelf` and `objdump` executed in the real container and returned bounded,
  Evidence-backed parser failures for the intentionally non-ELF fixture;
- artifact upload/download SHA-256 verification passed;
- the same Flow reused one sandbox, distinct Flow IDs received distinct
  containers and volumes, and the live container was non-root with read-only
  rootfs, `cap_drop=ALL`, and only the managed `/work` volume;
- Evidence references retained Flow/Task/Action ownership and raw streams did
  not enter structured outputs;
- terminal cleanup left no managed sandbox.

The development image manifest now declares five executable paths: `file`,
`strings`, `nmap`, `readelf`, and `objdump`. `openssl` remains intentionally
blocked at the manifest gate because it is not yet a locked direct package;
enabling it requires a new exact package lock, reproducible image build, bound
SBOM/scan, and a new digest before any TLS live test. A valid ELF artifact
success case for `readelf`/`objdump` and that OpenSSL release wave remain open.

## 2026-08-05 Post-Restart Single-Host Live Rerun

After the owned Windows VM was restarted, the combined live gate was rerun with
the exact target acknowledgement:

```text
$env:XUANJIPT_DOCKER_LIVE_TARGET=192.168.240.128
$env:XUANJIPT_DOCKER_LIVE_ACK=192.168.240.128
python -m pytest tests/live/test_docker_nmap_flow.py tests/live/test_docker_low_risk_tools.py -m docker_live -q -s
```

Result: `3 passed in 39.43s`.

- Nmap Flow remained scoped to `192.168.240.128` and recorded ports `21`, `22`,
  `80`, `135`, `139`, `445`, `3306`, `3389`, `8009`, `8080`, and `49152-49155`.
- The Nmap Flow retained one Evidence reference, bounded Blackboard facts,
  terminal lease release, and no managed sandbox after cleanup.
- The low-risk artifact wave retained the same artifact SHA-256 and passed
  upload/download, Evidence ownership, non-root/read-only sandbox, same-Flow
  reuse, and cross-Flow isolation checks.
- The combined test created no request for any other host or network range.

## 2026-08-05 Remaining Low-Risk Docker Preparation Complete

The remaining low-risk image and live-test preparation is complete. This
checkpoint supersedes the open ELF/OpenSSL items in the earlier low-risk
checkpoint, but it does not complete the broader acceptance tasks below or
approve production execution.

Image and evidence results:

- Two uncached `linux/amd64` builds with `--pull=false --no-cache
  --provenance=false` produced the same immutable identity from tags
  `xuanjipt-tools:kali-repro-i` and `xuanjipt-tools:kali-repro-j`:
  `xuanjipt-tools@sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8`.
- The exact direct-package lock now contains `binutils`, `ca-certificates`,
  `file`, `nmap`, and `openssl=3.6.3-1`; its SHA-256 is
  `sha256:36f1e5ce73e7f549022e62a3f186a06490d80fd45456b78f998c9fdb4900fe92`.
- Repository evidence generation bound 101 installed packages, 143 CycloneDX
  components, and 6 declared executable paths. Grype still reports 0 Critical,
  1 High, and 1 Medium finding, so production approval remains blocked.
- The regenerated Kali inventory contains 536 executable paths: 311
  `catalog_only`, 6 `controlled`, 75 `interactive_isolated`, 117 `prohibited`,
  and 27 `service_only`. The controlled set is exactly `file`, `nmap`,
  `objdump`, `openssl`, `readelf`, and `strings`.
- The checked-in default policy points at the new digest but retains
  `container.enabled=false`, `real_adapters_enabled=false`, every backend
  disabled, and every capability/tool list empty. The generated development
  policy also enables no backend or tool.

Controlled live results against the explicitly owned VMware host-only Windows
VM, with target and acknowledgement both exactly `192.168.240.128`:

- The combined Nmap and low-risk suite completed with `5 passed in 43.34s`.
  Nmap used its fixed adapter arguments and recorded only the same 14 target
  ports: `21`, `22`, `80`, `135`, `139`, `445`, `3306`, `3389`, `8009`,
  `8080`, and `49152-49155`.
- A valid `/usr/bin/true` ELF copied from the pinned image was uploaded through
  the artifact boundary. `file`, `readelf`, and `objdump` all succeeded;
  `readelf` reported x86-64 and `objdump` reported 47 imported symbols, with 3
  owned Evidence records and no raw streams in structured output.
- OpenSSL was explicitly limited to target port `443`. The real adapter ran in
  Docker and returned the bounded, Evidence-backed failure
  `process_exit_nonzero`; no TLS handshake was established and no alternate
  port or host was attempted. The focused ELF/OpenSSL rerun completed with
  `2 passed in 4.48s`.
- Artifact upload/download, non-root user `65532:65532`, read-only rootfs,
  `cap_drop=ALL`, no host bind mounts, same-Flow sandbox reuse, cross-Flow
  isolation, Evidence ownership, bounded output, and terminal cleanup all
  passed. Post-test queries found zero managed containers and zero managed
  volumes.

Fresh local acceptance evidence:

- image release, policy, inventory, and Stage 4 Docker focus:
  `103 passed in 1.95s`;
- standalone disabled-development verifier: exit 0 with `verified=true`,
  `production_approved=false`, 5 direct packages, and 6 executables;
- full regression: `408 passed, 5 skipped in 19.55s`; the skipped tests are
  opt-in live cases and were executed separately with explicit target scope;
- `python -m compileall -q agent_core tool_library tests scripts`: exit 0.

No CIDR range, peer discovery, external target, credential action, exploit,
raw terminal, or high-risk capability was used. Items 2-8 in the broader
acceptance list remain future work and require their own safety gates.

## 2026-08-05 Ordered Next Development Tasks

Status: planned. Work must proceed in the order below because provider live
tests, high-risk governance, and staged enablement depend on secrets, egress,
and durable audit behavior. Each task is independently reviewable and remains
disabled by default. No task authorizes a commit, production rollout, external
provider call, credential action, exploit, or target beyond the exact owned VM
`192.168.240.128`.

### Task A: Bound Local Docker Image And Cache Growth

Purpose: stop routine reproducibility checks from accumulating alphabetically
numbered tags while preserving the current manifest image and explicit rollback
evidence.

Files:

- modify `tool_library/tool_image_release.py` and
  `scripts/manage_tool_image.py`;
- extend `tests/execution/test_kali_tool_image_release.py`;
- update `docs/开发文档/tool_image_operations.md`.

Implementation and acceptance:

- [ ] Add tests for stable temporary reproducibility tags, protected digests,
  repository scoping, dry-run output, and refusal to delete the manifest image,
  base image, or evidence-bound tags.
- [ ] Add a repository-owned cleanup command whose default is dry-run and whose
  destructive mode requires an explicit `--apply`; never run global image or
  builder pruning from the project command.
- [ ] Define the dry-run interface as
  `python scripts/manage_tool_image.py cleanup-local --manifest
  docker/tools/image-policy.json --reproducibility
  outputs/tool-image/kali-local-reproducibility.json`. The same command with
  `--apply` is destructive and must not run without explicit user approval.
- [ ] Reuse a fixed pair of verification tags on later builds and publish one
  canonical local development tag only after the two image digests match.
- [ ] Keep BuildKit cache reporting separate from image cleanup. Cache deletion
  remains a manual host-maintenance action because it affects future build
  speed and is not required for runtime correctness.
- [ ] Verify with
  `python -m pytest tests/execution/test_kali_tool_image_release.py -q`, the
  cleanup dry-run, `docker image ls`, `docker system df`, and
  `git diff --check`. Do not remove the current image during this task.

### Task B: Prove Scope-Safe Agent Intent, Planning, And Replanning

Purpose: replace the live Nmap test's deterministic scoped analyzer with the
real `AgentIntentAnalyzer`, Agent wrappers, Stage 6 planner, and constrained DAG
patch path without allowing model output to change execution scope.

Files:

- create `tests/live/test_agent_planning_flow.py`;
- extend `tests/flow/test_flow_safety_boundary.py` and
  `tests/flow/test_flow_stage6_integration.py`;
- modify only if the RED tests expose a gap:
  `agent_core/flow/cli.py`, `agent_core/agents/intent_agent.py`,
  `agent_core/agents/plan_agent.py`, `agent_core/agents/replan_agent.py`,
  `agent_core/dag_patch_validator.py`, and
  `agent_core/orchestration/stage6_runtime.py`.

Implementation and acceptance:

- [ ] First inject a deterministic OpenAI-compatible HTTP response into the
  real Agent backend. Cover valid single-host intent, malformed JSON, empty
  replies, a hallucinated second host, CIDR expansion, and a DAG patch that
  attempts to change scope.
- [ ] Require every planned and patched Action to remain a subset of the
  persisted authorized scope. Reject scope expansion before lease acquisition,
  adapter selection, Docker creation, or network traffic.
- [ ] Exercise one end-to-end Flow with exact scope `192.168.240.128`, one
  constrained replan, Evidence persistence, bounded Blackboard facts, terminal
  lease release, and zero managed containers/volumes.
- [ ] Keep actual external LLM/provider traffic out of this task. Register and
  run it later under `provider_live` only after Task C supplies secret and
  egress enforcement.
- [ ] Verify with
  `python -m pytest tests/flow/test_flow_safety_boundary.py
  tests/flow/test_flow_stage6_integration.py
  tests/live/test_agent_planning_flow.py -q`, then run the existing explicitly
  acknowledged `docker_live` command, `python -m pytest -q`,
  `python -m compileall -q agent_core tool_library tests scripts`, and
  `git diff --check`. The default execution policy must remain fully disabled.

### Task C: Add Opaque Secret Grants And One Egress Decision Path

Purpose: make credentials non-serializable outside the selected backend and
apply the same DNS, connected-peer, proxy, and redirect decision to Docker,
Agent/provider, Browser, and Search traffic.

Files:

- create `agent_core/governance/secret_broker.py`,
  `tool_library/network_policy.py`,
  `knowledge_base/policies/egress_policy.yaml`, and
  `tests/governance/test_secret_and_egress_policy.py`;
- integrate with `agent_core/agent_backend.py`,
  `tool_library/backends/docker_engine.py`,
  `tool_library/backends/browser_service.py`,
  `tool_library/backends/search_service.py`, and
  `agent_core/flow/events.py`.

Implementation and acceptance:

- [ ] Add RED tests for expiry, replay, wrong Flow/Task/Action/backend, DNS
  rebinding, redirect escape, proxy bypass, metadata/link-local/multicast
  denial, exact owned fixtures, and exact authorized-target exceptions.
- [ ] Persist only opaque `secret://` references. Resolve plaintext only inside
  the bound backend for the bound job and consume one-shot grants atomically.
- [ ] Prove seeded plaintext is absent from Flow state, jobs, events,
  Blackboard, Evidence previews, reports, exceptions, and test logs.
- [ ] Run
  `python -m pytest tests/governance/test_secret_and_egress_policy.py
  tests/execution/test_browser_service_backend.py
  tests/execution/test_search_provider_adapters.py
  tests/flow/test_flow_events.py tests/flow/test_flow_safety_boundary.py -q`,
  followed by `python -m pytest -q`. Network denial must fail closed without
  provider fallback.

### Task D: Persist Ordered, Redacted Tool-Call Audit Events

Purpose: make tool state replayable after retry, worker restart, and Flow
recovery without duplicating transitions or exposing raw streams and secrets.

Files:

- create `agent_core/execution/tool_call_store.py`,
  `agent_core/execution/events.py`, and
  `tests/execution/test_tool_execution_events.py`;
- integrate with `agent_core/execution/job_store.py`,
  `agent_core/execution/job_worker.py`, `agent_core/flow/store.py`,
  `agent_core/flow/events.py`, and `agent_core/flow/observers.py`.

Implementation and acceptance:

- [ ] Define idempotent `tool.queued`, `tool.started`,
  `tool.output_available`, `tool.completed`, `tool.failed`, `tool.cancelled`,
  and `tool.rejected` transitions keyed by Flow/Task/Action/tool-call identity.
- [ ] Commit each tool transition and corresponding Flow event atomically;
  transaction rollback must publish neither side.
- [ ] Cover legal ordering, duplicates, retries, cancellation, redaction,
  process restart, replay/live boundaries, and observer non-interference.
- [ ] Run
  `python -m pytest tests/execution/test_tool_execution_events.py
  tests/execution/test_execution_jobs.py tests/flow/test_flow_events.py
  tests/flow/test_flow_observers.py tests/flow/test_flow_recovery.py -q`, then
  `python -m pytest -q`. Replay must be deterministic with no missing or
  duplicate transition.

### Task E: Add Provider/Browser/Search Live Sandboxes

Purpose: validate controlled service backends only after Task C protects
provider credentials and all outbound destinations.

Files:

- register `provider_live` in `pytest.ini`;
- create `tests/live/test_agent_provider_smoke.py` and
  `tests/live/test_browser_search_smoke.py`;
- add test-only policies/fixtures below `tests/fixtures/` without enabling the
  checked-in default policy.

Implementation and acceptance:

- [ ] Require explicit endpoint, provider name, model, secret reference, and
  acknowledgement variables; missing prerequisites must produce a precise
  skip at test time, never import or collection failure.
- [ ] Use an owned HTTP fixture for Browser redirect behavior and an explicitly
  configured provider sandbox for Agent/Search. Forbid implicit provider
  fallback and unscoped external destinations.
- [ ] Verify redirect revalidation, peer-address enforcement, secret redaction,
  bounded results, Evidence ownership, timeout/cancellation, and cleanup.
- [ ] Run `python -m pytest -m provider_live -q -s`; a skipped suite does not
  count as acceptance evidence.

### Task F: Add One-Shot High-Risk Governance, Denial First

Purpose: test approval, lease, fencing, cancellation, and cleanup contracts
without authorizing real credential or exploit execution.

Files:

- create `tool_library/backends/isolated_job.py`,
  `tool_library/adapters/high_risk.py`,
  `knowledge_base/policies/high_risk_execution.yaml`, and
  `tests/execution/test_high_risk_execution.py`;
- integrate with `agent_core/governance/approval.py`,
  `agent_core/agents/leased_execution_agent.py`,
  `agent_core/execution/job_store.py`, and
  `agent_core/execution/job_worker.py`.

Implementation and acceptance:

- [ ] Start with rejection tests for missing/stale approval, changed truth,
  lost lease, stale fence, unauthorized target, expired secret, denied egress,
  concurrency conflict, timeout, Flow stop, and worker crash.
- [ ] Permit only finite typed adapter operations in a fresh one-shot container;
  prohibit general stdin, PTY, listener shell, arbitrary executable/argv, and
  open-ended framework sessions.
- [ ] Require Evidence-only raw streams, immutable parameters, exact scope,
  current approval, lease/fence identity, and unconditional terminal cleanup.
- [ ] Keep every high-risk capability disabled. A real credential or exploit
  live case requires separate user authorization after all denial tests pass.
- [ ] Verify with
  `python -m pytest tests/execution/test_high_risk_execution.py
  tests/execution/test_execution_jobs.py tests/governance
  tests/flow/test_flow_recovery.py -q`, followed by the full regression. The
  checked-in policy must still enable no high-risk capability.

### Task G: Failure Injection And Recovery Acceptance

Purpose: prove every abnormal terminal path releases leases and Docker
resources while preserving one coherent Evidence/Blackboard result.

Files:

- register `failure_injection` in `pytest.ini`;
- create `tests/live/test_failure_injection.py`;
- extend `tests/execution/test_docker_sandbox_lifecycle.py`,
  `tests/execution/test_execution_jobs.py`, and
  `tests/flow/test_flow_recovery.py` for deterministic fault injection before
  using a live daemon.

Implementation and acceptance:

- [ ] Inject container death, daemon unavailability, worker crash, SQLite
  contention, lease expiry, stale fencing, cancellation, timeout, output
  overflow, and network denial.
- [ ] Assert idempotent recovery, one Blackboard commit, valid Evidence
  ownership, no surviving process, and zero managed containers/volumes.
- [ ] Run `python -m pytest -m failure_injection -q -s`; skipped cases do not
  satisfy this gate.

### Task H: Capability Matrix And Release Decision

Purpose: turn test evidence into an explicit per-capability rollout decision;
this task does not imply that production requirements are currently met.

Files:

- create `docs/开发文档/tool_migration_acceptance_matrix.md`;
- update `README.md`, `PROGRESS.md`, and the relevant execution/egress policies.

Implementation and acceptance:

- [ ] Record for every capability: catalog status, implementation, fake/unit
  tests, live evidence, scope, approval, cancellation, image identity, policy
  owner, rollback owner, production enablement, and residual risk.
- [ ] Run full pytest, compileall, image verification, `docker_live`,
  `provider_live`, `failure_injection`, `git diff --check`, and Docker resource
  residue checks from a clean environment.
- [ ] Keep production enablement blocked until the image has an approved
  registry digest, resolved or excepted High finding, verified signature,
  named release/rollback owners, and a complete rollback bundle.

Immediate next task: Task A. After its focused tests and dry-run evidence pass,
continue with Task B. Do not skip directly to provider live tests or high-risk
adapter implementation.

## 2026-08-04 Task 3 Static Inventory And Low-Risk Family Draft (historical pre-live state)

Task 3 resumed from the Kali evidence checkpoint. The repository now contains
the static implementation draft for complete executable discovery,
classification, semantic Operator-family mapping, and the first additional
low-risk adapters. Verification is intentionally deferred because the user
identified the current environment as unsuitable for real testing.

Implemented draft scope:

- Added `scripts/build_tool_inventory.py` with an immutable-image and bound-SBOM
  gate, deterministic merge and classification logic, and fixed Docker argv
  for `find`, `dpkg-query`, and `sha256sum` probes.
- Inventory probe commands are shell-free, offline, read-only, capability-free,
  `no-new-privileges`, and bounded by PID, memory, and CPU limits.
- Added conservative dispositions for every discovered path:
  `controlled`, `service_only`, `interactive_isolated`, `catalog_only`, or
  `prohibited`. Raw shells, interpreters, package managers, maintainer scripts,
  and the image entrypoint cannot become controlled adapters.
- Added `knowledge_base/tools/operator_family_mapping.yaml` for recon, web,
  TLS/DNS, content discovery, secret scanning, dependency analysis,
  binary/mobile analysis, cloud review, vulnerability validation, credential
  testing, exploitation, and post-exploitation.
- Added fixed-argv adapters for scoped OpenSSL TLS handshakes and read-only
  `readelf`/`objdump` analysis, plus checked-in parser fixtures and static test
  contracts. Existing Nmap, file, and strings adapters remain the other three
  controlled inventory entries.
- Added parser-level structured-output bounds for all three existing adapters:
  file descriptions are capped at 4096 characters, strings at 1024 entries and
  4096 characters per entry, and Nmap at 1024 open-service records. Truncated
  results carry explicit counts and flags through Atomic Action and Operator
  metadata so Blackboard can record that the fact set is incomplete.
- Registered `aa_openssl_tls_probe` and `op_tls_certificate_review`, and added
  disabled PentAGI compatibility entries for OpenSSL, readelf, and objdump.
- The checked-in execution policy remains unchanged at the safety boundary:
  every backend is disabled, `real_adapters_enabled=false`, and both enabled
  tool lists are empty.

At the time of this draft, the following items were not complete or verified;
the inventory and first controlled live Flow were completed by the
2026-08-05 checkpoint above. The remaining production gates are still open.

Historical draft boundary:

- `knowledge_base/tools/kali_tool_inventory.json` had not yet been generated;
  no executable count or disposition count was claimed in this draft.
- The current development manifest still declares only `file`, `strings`, and
  `nmap`. OpenSSL, readelf, and objdump remain fail-closed at the manifest gate
  until the generated inventory is reviewed and the manifest is regenerated;
  their static adapter registration does not make them enableable.
- The expanded inventory, family, adapter, orchestration, and full regression
  tests had not been run after this draft.
- No compile check, CLI smoke, Docker probe, live adapter execution, policy
  enablement, or Git commit had been performed for this draft.

The following resume instructions describe the pre-live handoff and are now
superseded by the 2026-08-05 single-host live checkpoint. Keep all default
capabilities disabled while extending the remaining Operator families.

## 2026-08-04 Ephemeral Kali Nmap Runtime Checkpoint

The immutable Kali development candidate was exercised manually in an
auto-removed Docker container against the user-authorized private scope
`192.168.10.1/24`. This was a Docker-only operational smoke, not an Agent or
Operator execution-path test.

Runtime evidence:

- image:
  `xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`;
- isolation: image user `65532:65532`, read-only root filesystem,
  `--cap-drop ALL`, `no-new-privileges`, 64-process, 256 MiB, and one-CPU
  limits, with `--rm` lifecycle cleanup;
- the initial default Nmap host-discovery invocation exited before scanning
  because the non-root, capability-free container could not open a raw socket;
- adding only Nmap's `--unprivileged` mode allowed the discovery run to
  complete while retaining all container restrictions;
- command scope was host discovery only: `nmap --unprivileged -sn -n -T3
  --max-retries 1 --host-timeout 10s 192.168.10.1/24`;
- result: `256 IP addresses (0 hosts up) scanned in 104.16 seconds`;
- no stopped temporary container remained after the run.

This proves that the pinned image can execute Nmap in a tightly restricted
ephemeral container. It does not enable the checked-in Docker policy, register
an Nmap capability, or prove Agent orchestration. The current development
boundary remains the complete executable inventory and one-disposition-per-
executable classification, followed by incremental low-risk Operator adapter
work while all real execution paths stay disabled by default.

## 2026-08-04 Kali Evidence And Disabled Runtime Policy Checkpoint

The reproducible local Kali digest is now bound to a schema-v2 development
manifest, complete package inventory, CycloneDX SBOM, Grype report, and the
checked-in disabled runtime identity. The immutable image remains
`xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`.

Evidence results:

- the final `dpkg` inventory contains 101 packages and exactly matches the
  captured offline bundle inventory;
- Docker Scout recorded 143 versioned CycloneDX components;
- Grype 0.116.1 reports 0 Critical, 1 High, 1 Medium, and no other matches;
- the manifest binds the build definition, reproducibility record, v2 lock,
  package inventory, SBOM, scan, runtime labels, and three declared
  executables;
- the checked-in policy points to the Kali digest but keeps the container,
  every backend, every capability, every real adapter, and every tool disabled.

Fresh verification:

- Kali supply-chain focus: `81 passed`;
- Stage 4 Docker runtime and lifecycle focus: `30 passed`;
- standalone disabled-development verifier: exit 0 with `verified=true`,
  `production_approved=false`, 4 direct packages, and 3 executables;
- full regression: `378 passed in 19.47s`;
- compile and `git diff --check`: exit 0, with line-ending warnings only.

The image is not production approved: it has no registry identity or signature
and retains one High vulnerability match. The next implementation boundary is
the complete executable inventory and low-risk Operator-family classification;
do not enable any capability while that work is in progress. Detailed resume
instructions are in
`docs/superpowers/plans/2026-08-04-kali-evidence-checkpoint.md`.

## 2026-08-04 Kali Local Bundle Reproducibility Checkpoint

The local-development replacement path now has a repository-owned offline
Kali package bundle and a reproducible non-root image. The approved base is
`kalilinux/kali-rolling@sha256:3093a0bd1f1196f4b10ab8e4a671929a6cd0153768642e6aa20dfced5e4132c5`;
the bundle digest is
`sha256:22fde788bab3b557d4978be8e862ba057c85f57936a22833eff60302d87b7ff4`.

Two uncached builds produced the same local repository digest:
`xuanjipt-tools@sha256:ab2e1fdcc547db027e1f5ba3972ecf0ca1097c85a14bb06c0676cc7a95ec6cfd`.
The runtime user is `65532:65532`. Focused Kali release tests report 53 passed,
and the compile check exits 0.

This is not the final Kali release. SBOM generation, Grype scanning, final
package inventory binding, manifest/runtime-policy migration, and full
regression remain pending. Detailed resume instructions are in
`docs/superpowers/plans/2026-08-04-kali-local-bundle-checkpoint.md`.

## 2026-08-03 Kali Image Scope Correction

The user identified and confirmed a scope mismatch in the current Task 2
image work. All three local `xuanjipt-tools` tags are based on Debian 12
Bookworm Slim, not Kali Linux:

- `xuanjipt-tools:task17-prerequisite` is the initial Debian-based controlled
  execution smoke image at
  `sha256:7558e96b647c4ff46f599811fce82e28fd81cbb3ad7465894ec5d30c2d6f550e`.
- `xuanjipt-tools:task17-supply-chain-v1` is the Debian-based reproducible
  development image at
  `sha256:fc075331b8fefe3b1ffc8d4fd0cf1fdd78e5b0a432b47f5979f59ebc3de5a307`.
- `xuanjipt-tools:task17-repro-check` is only a second tag for the exact same
  `fc075331...5a307` image, created to prove reproducibility.

These images contain the minimal controlled `file`, `strings`/`binutils`, and
`nmap` tool set. They validate the Docker sandbox, immutable-image checks,
version lock, SBOM, vulnerability-report binding, and runtime manifest gate,
but they do not implement the requested PentAGI Kali tool-image migration.

Status correction:

- Treat the completed Task 2 code as a reusable supply-chain and sandbox
  framework prototype, not as the final Kali image deliverable.
- The current local image remains development-only, disabled by policy, and
  not production approved.
- Do not start the Kali executable inventory or claim Task 3 completion from
  the Debian image.
- Task 2 must be reopened for the image-content layer before Task 3 proceeds.

Required next work:

1. Select and pin an approved Kali base-image repository digest.
2. Select a reproducible Kali snapshot/repository strategy and exact package
   set matching the intended PentAGI tool coverage.
3. Rebuild the non-root image while preserving the existing sandbox and
   no-raw-shell constraints.
4. Regenerate and bind the Kali SBOM and vulnerability report, then repeat the
   two-build digest reproducibility check and standalone verification.
5. Generate the complete executable inventory only from that verified Kali
   digest.

## 2026-08-03 Task 2 Development Supply-Chain Checkpoint

The reproducible image, lock, SBOM, vulnerability-report, manifest, runtime
manifest gate, and standalone verification path are implemented for disabled
local development use.

Immutable build evidence:

- Final development image:
  `xuanjipt-tools@sha256:fc075331b8fefe3b1ffc8d4fd0cf1fdd78e5b0a432b47f5979f59ebc3de5a307`.
- Base image:
  `debian:bookworm-slim@sha256:7b140f374b289a7c2befc338f42ebe6441b7ea838a042bbd5acbfca6ec875818`.
- Debian snapshot: `20260713T000000Z`.
- Exact direct packages: `binutils=2.40-2`,
  `ca-certificates=20230311+deb12u1`, `file=1:5.44-3`, and
  `nmap=7.93+dfsg1-1`.
- The first reproducibility attempt exposed nondeterministic BuildKit
  provenance: identical image/config manifests produced different outer index
  digests. The build command now uses `--provenance=false`; two builds with
  different local tags then produced the same final repository digest above.
- The runtime remains non-root at `65532:65532`; verifier probe containers use
  `--pull=never --network none`.

Supply-chain evidence:

- Docker Scout 1.24.0 generated a CycloneDX 1.5 SBOM with 162 components at
  `knowledge_base/tools/tool-image.cdx.json`; SHA-256 is
  `94cee91b8dacdf3261e41232d4dea897812ebf32e47aa718ef542e7e3a02cff8`.
- Docker Scout exited 0 but twice warned that a host temporary image archive
  could not be deleted because Windows still had it open. The workspace SBOM
  was complete and independently hashed.
- Grype 0.116.1 generated the bound report
  `knowledge_base/tools/tool-image.grype.json`; SHA-256 is
  `6c50381acb6dae4e217da52e949bd7a3b92bf0e4b364382d338d806421de8504`.
- The report contains 633 dependency matches: 9 Critical, 29 High, 60 Medium,
  10 Low, 509 Negligible, and 16 Unknown. These are image dependency matches,
  not XuanJiPT source-code findings, and include duplicate CVE/package records.
- Production approval is blocked. The manifest is approved only for disabled
  local development, has no production signature, and reports
  `production_approved=false`.

Runtime and policy behavior:

- Stage 4 now requires a repository-relative approved image manifest before
  Docker engine verification or container creation.
- Policy image, runtime user, required label, and enabled executable names must
  match the manifest. A development-approved image additionally requires
  `allow_preproduction: true`.
- The checked-in policy carries the verified immutable development identity
  and manifest path but keeps `container.enabled: false`, every backend
  disabled, and every capability/tool list empty.

Fresh verification:

- `python -m pytest tests/execution/test_tool_image_policy.py -q` ->
  `20 passed in 0.22s`.
- Tool-image plus Stage 4 manifest focus -> `30 passed in 1.58s`.
- Standalone verifier -> exit 0 with `verified=true`,
  `production_approved=false`, 4 packages, and 3 declared executables.
- Full regression -> `317 passed in 20.54s`.
- `python -m compileall -q agent_core tool_library tests` -> exit 0.
- Flow CLI and Stage 6 compatibility CLI help -> exit 0.
- `git diff --check` -> exit 0 with line-ending conversion warnings only.

Operations, signing prerequisites, rotation, and rollback are documented in
`docs/开发文档/tool_image_operations.md`. No Task 2 commit was created.

## 2026-08-03 Narrow Flow Layer Reopen Decision

The user explicitly authorized reopening the sealed Flow layer only to repair
the nondeterministic FIFO ordering exposed by the Task 1 prerequisite gate.
The permitted scope is limited to `InputRepository.list_for_flow()` ordering
when multiple inputs share the same `created_at` value, plus a direct
regression test for that repository contract. No other Flow behavior or
contract is reopened.

The root cause was confirmed with 4 failures in 20 repetitions: the repository
ordered equal timestamps by random input ID instead of `queue_sequence`. A
direct repository regression test observed RED with IDs deliberately opposite
to FIFO order. `list_for_flow()` now orders by `created_at`, `queue_sequence`,
and `id`; the new test is GREEN and the original worker test passed 20 of 20
repetitions.

The Task 1 prerequisite gate is now deterministic:

- focused Docker gate: `46 passed in 1.47s`;
- full regression: `307 passed in 18.84s`;
- `python -m compileall -q agent_core tool_library tests`: exit 0;
- `git diff --check`: exit 0 with line-ending warnings only.

## 2026-08-03 Task 13A / Task 17 Prerequisite Live Checkpoint

The local immutable-image build, verification, and controlled Docker smoke
path is now operational on the Windows development host.

Environment and immutable image evidence:

- Enabled the Windows WSL and VirtualMachinePlatform features, then installed
  WSL runtime `2.7.11.0` without a user Linux distribution.
- Started Docker Desktop `4.84.0`; Docker Engine `29.6.2` reports
  `linux/x86_64` through the private `docker-desktop` WSL 2 distribution.
- Installed the repository-declared Python Docker SDK `7.2.0`.
- Built the digest-pinned, non-root image with:

```text
python scripts/manage_tool_image.py build --tag xuanjipt-tools:task17-prerequisite
```

- The build command now inspects the local tag, selects its matching
  `RepoDigests` entry, validates the required label and non-root user, and
  emits stable JSON. The verified local reference from this run is:

```text
xuanjipt-tools@sha256:7558e96b647c4ff46f599811fce82e28fd81cbb3ad7465894ec5d30c2d6f550e
```

- Independent `verify` reported `runtime_user=65532:65532`, required label
  `io.xuanjipt.tool-image=true`, and `verified=true`.
- Bare image IDs remain rejected. The runtime accepts only immutable
  `repository@sha256:<digest>` references and never pulls implicitly.

Live controlled smoke evidence:

- `build_docker_operator_runtime(...)` verified the image before constructing
  the backend.
- One Flow sandbox was reused across artifact upload and all tool calls.
- The sandbox used a read-only root filesystem and user `65532:65532`.
- `file`, `strings`, and `nmap` all returned successful structured results;
  raw stdout/stderr and Nmap XML did not enter the Atomic Action result.
- The temporary managed container and named work volume were removed;
  post-smoke counts were `managed_containers=0` and `managed_volumes=0`.

The first smoke exposed an artifact ownership bug: Docker archive extraction
created root-owned mode-`0600` files while tools execute as `65532:65532`.
The archive now records the sandbox's numeric non-root UID/GID and retains
mode `0600`. A regression test observed RED at `uid=0,gid=0` and GREEN at
`uid=65532,gid=65532`.

Fresh verification:

- Tool-image, Stage 4 Docker runtime/backend, and sandbox lifecycle selection:
  `46 passed in 1.42s`.
- Latest full-suite rerun after the explicitly authorized FIFO repair:
  `307 passed in 18.84s`.
- The prior intermittent Flow FIFO failure is closed under the narrow reopen
  decision recorded above.
- The checked-in execution policy remains disabled with a blank image and no
  enabled Docker capabilities.

Task 17 is not complete: exact package locks, reproducible attestation/SBOM,
signing, rotation, and production approval remain in the next plan task.

## 2026-08-03 Earlier Pause Checkpoint

This historical checkpoint is superseded by the live checkpoint above. Work
had paused after consolidating the migration baseline and starting the
Task 13A / Task 17 prerequisite slice.

Completed and committed baseline:

- Commit `ceebfb6` (`Reorganize runtime and migrate PentAGI tools`) contains
  Package Reorganization Phase 1.5, Real Tool Execution Backend Phase 1, and
  PentAGI migration Tasks 1-12.
- Pre-commit verification was fresh:
  - `python -m pytest -q` -> `290 passed in 19.26s`;
  - `python -m compileall -q agent_core tool_library tests` -> exit 0;
  - canonical Flow CLI and Stage 6 compatibility CLI help -> exit 0;
  - `git diff --check` -> exit 0 with line-ending conversion warnings only.
- The user-owned untracked
  `docs/开发文档/pentagi_tool_execution_gap_report.md` was intentionally not
  included in the commit and remains untouched.

Task 13A / Task 17 prerequisite status:

- TDD RED was completed with
  `python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_stage4_docker_runtime.py -q`.
  Collection failed for the expected reason: `tool_library.tool_image` did not
  exist yet.
- The official Docker Hub manifest-list digest for `debian:bookworm-slim` was
  read from the registry and pinned as
  `sha256:7b140f374b289a7c2befc338f42ebe6441b7ea838a042bbd5acbfca6ec875818`.
- A minimal GREEN implementation draft is now present and its focused tests
  pass:
  - strict immutable image reference/runtime policy validation in
    `tool_library/tool_image.py`;
  - local Docker image digest, required-label, and non-root verification;
  - explicit external `build`, `pull`, and `verify` commands through
    `scripts/manage_tool_image.py`;
  - digest-pinned, non-root definition under `docker/tools/`;
  - runtime verification wiring in `agent_core/orchestration/stage4_runtime.py`
    and `tool_library/backends/docker_engine.py`;
  - default policy changed to `pull_policy: never`, blank runtime image, and no
    enabled Docker capabilities;
  - focused tests added/updated under `tests/execution/`.
- Fresh verification completed after the draft:
  - focused tool-image and Stage 4 Docker runtime suite: `18 passed in 1.57s`;
  - full regression suite: `300 passed in 19.66s`;
  - `python -m compileall -q agent_core tool_library tests`: exit 0;
  - canonical Flow CLI and Stage 6 compatibility CLI help: exit 0;
  - `git diff --check`: exit 0 with line-ending conversion warnings only.
- Docker Desktop 4.84.0 and Docker CLI 29.6.2 were installed for local-only
  image operation. The current Windows logon token predates membership in the
  `docker-users` group, so daemon access remains blocked until sign-out or
  restart refreshes the token.

Important pause boundary:

- No live local image build, pull, inspect, or daemon smoke has been run yet.
- No Task 17 commit has been created.
- Resume after Windows sign-out or restart by confirming `docker version` and
  `docker info`, then build and verify the local-only image through the
  explicit management command. Keep runtime capabilities disabled until the
  resulting immutable digest is approved:

```text
python scripts/manage_tool_image.py build --tag xuanjipt-tools:local
```

## Package Reorganization Phase 1.5

The active runtime was reorganized into explicit domain packages without
changing Flow, execution, policy, database, event, or CLI behavior.

- Added canonical `agent_core.flow`, `governance`, `blackboard`, `execution`,
  `evidence`, `reporting`, and `orchestration` packages.
- Preserved existing flat `agent_core.*` imports with thin compatibility
  exports; compatibility modules contain no business logic.
- Grouped tests under `tests/flow`, `tests/execution`, `tests/governance`, and
  `tests/architecture`.
- Recorded ownership and dependency rules in
  `docs/开发文档/package_architecture.md`.
- Updated the PentAGI full-migration roadmap to place future modules in the
  canonical domain packages.

Focused verification after the move:

```text
tests/flow: 94 passed
tests/execution: 30 passed
tests/governance + tests/architecture: 17 passed
Full regression: 141 passed in 14.93s
python -m compileall -q agent_core tool_library: exit 0
Canonical and compatibility import smoke: 86 modules imported
Flow CLI and Stage 6 compatibility CLI help: exit 0
```

## Real Tool Execution Backend Phase 1

The first Flow-scoped Docker execution slice was implemented on 2026-07-31.

Implemented scope:

- Added typed structured invocation, tool-health, backend-result, and Adapter
  registry contracts under `tool_library`.
- Added a lazy Docker SDK engine and backend that reuse one labeled sandbox per
  Flow, pass argv without LLM-authored shell text, perform in-container tool
  health checks, and bound combined stdout/stderr.
- Added controlled `file`, `strings`, and `nmap` adapters. Nmap XML is parsed
  into port/service facts before any Blackboard merge.
- Added `SQLiteLeaseManager` with Flow namespaces, WAL transactions,
  cross-process conflict checks, expiry recovery, persisted events, and
  monotonic fencing tokens.
- Wired the durable Flow application to the SQLite Action lease database while
  preserving the in-memory manager for standalone deterministic runtimes.
- Propagated Flow, Task, scope, lease, truth-version, and fencing identity
  through `LeasedExecutionAgent` into the Atomic Action invocation.
- Added policy-controlled Docker runtime construction. Docker execution remains
  disabled by default and raw terminal/high-risk tools are not exposed.

Focused verification completed before full regression:

```text
Phase 1 + Stage 6/Flow CLI selection: 48 passed in 3.89s
Stage 4 identity and integration selection: 11 passed in 2.90s
Full regression: 132 passed in 15.15s
python -m compileall -q agent_core tool_library: exit 0
Default-policy runtime: HybridAtomicActionRunner
```

The Docker backend is covered with fake-engine unit and integration tests. A
live Docker daemon smoke test has not been run yet, and container execution
remains disabled by default.

Implementation checklist:
`docs/superpowers/plans/2026-07-31-real-tool-execution-backend-phase1.md`.

## System Flow P0 Closure Marker

The durable natural-language Flow runtime and realtime event overhaul closed on
2026-07-31.

Implemented scope:

- Natural-language input is the canonical entry and is committed before intent
  analysis or Stage 6 execution.
- One Flow supports multiple independently checkpointed Tasks, FIFO appended
  input, exact pending-question routing, and scoped cross-Task memory.
- Approval and scope expansion use separate typed commands; chat text cannot
  approve Actions or authorize a new root.
- SQLite persists Flow state, input, Tasks, questions, approvals, memory, worker
  leases, and a globally ordered event log. A separate SQLite database stores
  LangGraph checkpoints.
- Flow workers use lease compare-and-swap, bounded heartbeat events,
  cooperative stop, terminal queue drain, and crash-safe processing claims.
- Restart recovery preserves pending approval, validates expired running Tasks
  against their exact checkpoint thread, requeues orphan processing input, and
  fails missing/corrupt checkpoints explicitly.
- `agent_core.flow_cli` provides create/input/status/events/approve/stop/recover;
  interactive chat reuses one Flow; `agent_core.stage6_cli` remains the legacy
  JSON compatibility entry.
- Architecture and event contracts are recorded in
  `docs/开发文档/flow_runtime_architecture.md` and
  `docs/开发文档/flow_event_contract.md`.

Closure verification:

```text
Flow-focused suite: 82 passed in 5.63s
Complete available suite: 94 passed in 13.02s
python -m compileall agent_core: succeeded
python -m agent_core.flow_cli --help: succeeded
python -m agent_core.stage6_cli --help: succeeded
Protected orchestration kernel: all 43 Task 0 SHA-256 hashes matched
```

Offline restart acceptance used the real Flow Store, SQLite checkpointer, Stage
6 runtime, worker, typed approvals, event replay, and deterministic Analyzer:

```text
2 Analyzer calls; 2 Tasks; 2 distinct threads
6 typed approval requests per Task
23 events replayed after restart
231 total ordered events; max sequence 231
final Flow memory version 2
```

## Repository Cleanup And Release Preparation

Release preparation completed on 2026-07-31 for
`codex/flow-p0-realtime-overhaul`:

- Re-ran the complete suite with bytecode and pytest cache generation disabled:
  `94 passed in 13.02s`.
- Re-ran compilation, both CLI help smoke checks, and the protected-kernel hash
  comparison successfully.
- Removed generated Python/pytest caches and temporary test databases; no
  workspace file larger than 10 MiB remains outside Git metadata.
- Retained the Flow regression source modules under `tests/` so the 94-test
  acceptance boundary remains reproducible after cloning.
- Confirmed `.gitignore` excludes Python caches, pytest caches, local virtual
  environments, `.env`, generated outputs, and build artifacts.
- Release target: `origin/codex/flow-p0-realtime-overhaul`.

## Current Working Rule

For each architecture layer, follow this sequence:

1. Check current implementation.
2. Discuss the gap with the architecture document
   `langgraph_ptt_operator_runtime_architecture.md` under the docs development
   document directory.
3. Discuss the modification plan.
4. Modify code.
5. Run module tests.

## Layer Freeze Red Lines

These red lines apply from this point forward:

- Completed and sealed layers must not be modified unless the user explicitly
  reopens that layer.
- Do not change sealed-layer business logic to make a later layer easier.
- The input contract of each next layer must strictly align with the previous
  layer's output contract.
- Changes for a new layer must stay inside that layer and lower downstream
  layers.
- If a downstream layer needs a different upstream field, add an adapter or
  compatibility boundary in the current/downstream layer first; do not silently
  rewrite the sealed upstream layer.
- Prompt wording, schema shape, route/template semantics, and execution
  behavior of sealed layers are treated as frozen business contracts.
- Any exception requires an explicit layer-reopen decision recorded in this
  progress document before code changes are made.

## Architecture Discussion Progress

Current layer: Stage 6 and the System Flow P0 application/runtime boundary are
closed. Stage 1 through Stage 6 remain sealed as the controlled orchestration
kernel, with durable SQLite checkpoints, Flow state, recovery, and replayable
events implemented outside that kernel.

Stage 1 layer goal:

```text
User input -> intent analysis -> constrained planning -> PTT-DAG validation
```

This layer does not execute actions, schedule actions, acquire leases, write
BlackboardDelta, or generate reports.

## Stage 2 Closure Marker

Stage 2 closed on 2026-07-30.

Sealed Stage 2 scope:

- accept and structurally validate the sealed Stage 1 `ptt_plan` contract;
- normalize the plan into the internal PTT-DAG without trusting Agent-provided
  mock-execution authorization;
- initialize EnvironmentGraphStore and TargetBlackboard state;
- bind Operator inputs deterministically from Action, Blackboard, and graph
  facts;
- execute safe local workflows and explicitly authorized controlled mock
  validation through the Stage 2 execution boundary;
- record observations through BlackboardDelta and increment `truth_version`;
- let ReplanAgent propose constrained DAGPatchProposal changes, with validation
  before application and full DAG validation afterward;
- commit only verified, non-rejected, non-missing deltas into the environment
  graph;
- report stable terminal outcomes for success, skips, failures, blocked state,
  and tick exhaustion.

Stage 2 closure additions:

- centralized the trusted controlled-mock validation policy in
  `agent_core/mock_exploit_validation.py`;
- completed the six-Operator T1190 controlled mock-validation chain;
- added explicit `blocked_action_ids` and terminal Action counts;
- restored direct negative tests for the Stage 2 contract, DAG patches, and
  verified-only graph commits.

Verification completed on 2026-07-30:

```text
python -m pytest -q
47 passed

python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json --max-ticks 10
validation passed; 9 Actions succeeded; 6 controlled mock findings; 0 unsafe evidence records

python -m agent_core.mvp_runner --input inputs/examples/input_binary_static_triage.json --output outputs/mvp/binary-static-triage-result.json --max-ticks 3
validation passed; act-binary-triage succeeded; 1 verified delta committed
```

Deferred beyond Stage 2:

- LeaseManager and multi-agent resource arbitration;
- full HITL approval flow and UI;
- real external tool adapters;
- rich reporting and product UI.

Completed and sealed Stage 2 behavior must not be changed unless Stage 2 is
explicitly reopened in this document.

## Completed In Current Session

### Stage 1 Runtime Wrapper

Added:

- `agent_core/langgraph_runtime.py`

Main public functions:

- `create_initial_state(user_message)`
- `build_intent_state(state)`
- `build_planning_state(state)`
- `validate_planning_state(state)`
- `run_stage1_planning_graph(user_message)`

Current flow:

```text
run_stage1_planning_graph(user_message)
  -> create_initial_state
  -> build_intent_state
  -> build_planning_state
  -> validate_planning_state
```

Naming decision:

- Do not call these functions `IntentAgent`, `PlannerAgent`, or `ReviewerAgent`
  in code for now.
- Use engineering names because the current implementation is a deterministic
  state pipeline, not a true multi-agent runtime.

### Intent Analysis Behavior

Updated `agent_core/chat.py` behavior:

- User input is first classified before planning.
- Full user input is sent to the intent analysis boundary; the outer chat flow
  does not pre-split the user message before analysis.
- General chat does not enter PTT-DAG planning.
- A penetration-testing request without a target does not default to
  `127.0.0.1`.
- Missing target now returns `assessment target is required`.
- Explicit target requests can proceed to route selection, planning, and
  validation.
- Domain targets embedded in Chinese text, such as
  `测试一下baidu.com有无漏洞`, are recognized as penetration-testing requests
  with `baidu.com` as the target.
- IP host vulnerability requests, such as `测试一下主机192.168.15.3有无漏洞`,
  are classified as `basic_security_assessment`, not
  `web_security_assessment`.

Important boundary:

```text
Only requests classified as penetration_test and containing an authorized target
may proceed to PTT-DAG planning.
```

Future direction:

- `agent_core/intent_analysis.py` is currently a local deterministic
  implementation of the intent-analysis-agent contract.
- It loads `prompts/用户意图分析系统提示词.md` and accepts the full user message.
- It can later be replaced by an LLM-backed implementation while preserving the
  same downstream state contract.

### Prompt Files And Chat Boundary

The first layer now uses one integrated Chinese system prompt:

- `prompts/第一层系统提示词.md`

`knowledge_base/policies/settings.yaml` references it with the Chinese key
`第一层系统提示词`.

The terminal chat boundary is now a chat-room loop:

```text
chat init -> send 第一层系统提示词 to Agent
each user input -> send raw user message to Agent -> print Agent reply
```

The terminal no longer classifies user input in code and no longer directly
generates a PTT-DAG. The PTT-DAG planning helpers remain available as internal
capabilities for an Agent/tool layer to call after it has produced structured
intent/planning input.

### Agent Backend Configuration

Added:

- `agent_core/agent_backend.py`

The interactive chat now creates a real Agent sender by default:

```text
settings.yaml agent section -> .env -> OpenAI-compatible chat/completions API
```

Configured `.env` keys:

- `LLM_API_KEY`
- `LLM_BASE_URL`
- `LLM_MODEL`

The backend:

- reads `.env` directly using the key names configured in
  `knowledge_base/policies/settings.yaml`;
- accepts UTF-8 BOM `.env` files;
- stores the system prompt in chat history without making a network call;
- sends user messages to `<LLM_BASE_URL>/chat/completions` with the full message
  history;
- never prints the API key during tests or verification.

### Stage 2 Action Status Model

Compared current implementation with architecture document section
`13. Action Status Model`.

Gap found:

- The project only modeled seven Action statuses:
  `pending`, `ready`, `running`, `success`, `failed`, `skipped`,
  `waiting_approval`.
- The architecture requires the expanded set:
  `pending`, `ready`, `waiting_lease`, `leased`, `running`, `success`,
  `failed`, `waiting_approval`, `suspended`, `pruned`, `skipped`.
- Runtime paths directly assigned status strings without one guarded transition
  boundary.
- PTT-DAG validation did not reject unknown Action status strings.

Added:

- `agent_core/action_status.py`
- `tests/test_action_status_model.py`

Updated:

- `dag_builder/models.py`
- `agent_core/scheduler.py`
- `agent_core/execution_loop.py`
- `agent_core/approval.py`
- `reviewers/dag_validator.py`

Current behavior:

- `dag_builder.models.ACTION_STATUSES` defines the canonical architecture
  order for Action statuses.
- `NodeStatus` now includes `waiting_lease`, `leased`, `suspended`, and
  `pruned`.
- `transition_action_status(...)` guards core architecture rules:
  - `pending`, `ready`, `waiting_lease`, and `suspended` may become `pruned`.
  - `leased`, `running`, `success`, `failed`, `waiting_approval`, and
    `skipped` may not directly become `pruned`.
  - `success` and `failed` are historical states and are not rewritten.
  - `waiting_approval` may only become `ready`, `skipped`, or remain
    `waiting_approval`.
- Scheduler release, execution tick, and approval decisions now use the guarded
  transition helper.
- PTT-DAG validation now rejects unknown Action status values.

### Testing Execution Bypass

Updated `agent_core/orchestrator.py` for the current test stage.

Current default behavior of `run_mock_assessment(...)`:

- `testing_bypass=True` by default.
- Skips the PTT-DAG secondary validation call before execution.
- Skips human approval decision application.
- Converts `waiting_approval` Action nodes to `ready` with
  `status_reason=testing_bypass`.
- Sends the generated PTT task tree directly into the existing mock execution
  loop.
- Returns summary fields:
  - `testing_bypass_enabled`
  - `validation_skipped`
  - `approval_bypassed_action_ids`

Compatibility note:

- `ptt_orchestrator.core.orchestrator` re-exports `agent_core.orchestrator`, so
  the compatibility import path uses the same bypass behavior.

### Agent-Owned Initial PTT Planning

Updated the chat prompt boundary so local runtime does not generate the initial
PTT-DAG for the interactive chat flow.

Current behavior:

- `FirstLayerChatSession` still sends one system prompt and then forwards each
  user message to Agent.
- The default system prompt is now assembled by `agent_core/planning_prompt.py`.
- The prompt includes:
  - the base first-layer prompt;
  - an explicit Agent-owned initial PTT planning contract;
  - available Route Templates;
  - Technique to Operator candidate mappings;
  - minimal Operator Template metadata.
- The Agent is instructed to return JSON containing `ptt_tree` with:
  `route_id -> tactics -> techniques -> actions`.
- The Agent is explicitly told not to claim Route Template or Operator Template
  lists are unavailable because the local framework context is included in the
  system prompt.
- Default `agent.max_output_tokens` is now `4000` to reduce truncation risk for
  four-level PTT tree JSON.
- Testing-stage rule update:
  - validation, approval gates, and risk-level constraints are temporarily
    suspended;
  - Agent may include exploit-validation and credential-check Actions when
    matching Route/Technique/Operator templates exist;
  - initial PTT tree must include concrete tactic, technique, and operator
    Action nodes;
  - concrete payload values, exploit step details, and credential attempt plans
    stay empty/null and are deferred to `downstream_exploitation_agent`.

Added:

- `agent_core/planning_prompt.py`
- `tests/test_agent_planning_prompt.py`

Template mapping update:

- `T1190` now exposes existing exploit-validation Operator Templates as
  candidate operators:
  - `op_cve_exploitability_triage`
  - `op_config_risk_exploit_validation`
  - `op_apache_httpd_path_traversal_exploit_validation`
  - `op_apache_httpd_rewrite_proxy_exploit_validation`
  - `op_shiro_rememberme_deserialization_exploit_validation`
  - `op_public_app_exposure_exploit_validation`

Route template update:

- `route_basic_exposure_assessment` now includes `TA0001 / T1190` after
  vulnerability scanning.
- `route_web_service_risk_assessment` now includes `TA0001 / T1190` after
  vulnerability scanning.
- Agent prompt context no longer exposes route/operator `risk_level` or
  human-approval fields.
- Agent JSON schema no longer asks for Action `risk_level`.
- Local planner no longer filters Actions by risk level during this test stage.
- Local PTT-DAG validator no longer enforces risk/approval checks during this
  test stage.

### Agent Backend Response Compatibility

Fixed a CLI crash when an OpenAI-compatible backend returns
`choices[0].message` without a plain `content` field.

Current extraction behavior:

- Prefer string `message.content`.
- Join structured text content parts when `message.content` is a list.
- Fall back to `message.reasoning_content` when content is absent.
- If backend returns an empty assistant message such as
  `{"role": "assistant"}`, retry once with an explicit request for the required
  JSON response.
- If no text field exists, serialize the whole assistant message to JSON
  instead of crashing the interactive chat loop.

Added:

- `tests/test_agent_backend_response_formats.py`

### Agent Reply Display

Updated interactive chat display behavior.

Current behavior:

- `FirstLayerChatSession.send_user_message(...)` still returns the raw Agent
  JSON unchanged.
- `run_interactive_chat(...)` formats `type=ptt_plan` replies before printing.
- Printed output now shows a concise user-facing penetration route:
  - route;
  - tactic steps;
  - each tactic's Technique list;
  - English node names with Chinese annotations.
- Non-JSON replies and non-`ptt_plan` JSON replies are printed unchanged.

Added:

- `tests/test_agent_reply_display.py`

### Stage 1 Closure Marker

Stage 1 is considered complete for the current testing-stage objective.

Sealed Stage 1 scope:

- user input is forwarded to the Agent-backed first-layer chat boundary;
- local runtime does not generate the initial Agent-owned PTT tree in the
  interactive chat path;
- Agent prompt receives local Route/Technique/Operator framework context;
- Agent is instructed to return a four-level `ptt_tree`;
- testing-stage approval, secondary validation, and risk constraints are
  suspended;
- raw Agent JSON remains unchanged internally;
- terminal display renders a simplified penetration-step overview for users;
- backend response compatibility issues for empty or non-plain content replies
  are handled.

Stage 1 output contract for downstream layers:

```text
Agent reply JSON
  -> type=ptt_plan
  -> ptt_tree.route_id
  -> ptt_tree.tactics[].tactic_id
  -> ptt_tree.tactics[].techniques[].technique_id
  -> ptt_tree.tactics[].techniques[].actions[].operator_id
  -> edges / depends_on action references
```

Downstream layers must consume this contract as-is. They must not require
Stage 1 to change its business logic unless Stage 1 is explicitly reopened.

### Structural Validation Layer Marker

The planned Agent-output template conformance gate should be mounted at the
structure validation / approval-check boundary, not in the chat display layer.

Purpose:

- verify that Agent output uses only local Route Templates;
- verify tactics and techniques belong to the selected route;
- verify Action `operator_id` values are valid candidate operators for each
  technique;
- verify `depends_on` and `edges` reference existing Action IDs;
- reject or request regeneration when the Agent invents, renames, merges,
  splits, or synthesizes templates.

Important boundary:

- This gate is a structural/template-conformance check.
- It is allowed during the current testing stage.
- It must not re-enable risk-level gating, approval blocking, payload review, or
  secondary execution safety checks unless the user explicitly asks for those
  mechanisms to return.
- The first implementation should live in the validation/reviewer boundary so
  the architecture remains clear:

```text
Agent output
  -> structural template conformance gate
  -> accepted PTT planning payload
  -> downstream execution/planning layers
```

Current status:

- Marked here as the next validation-boundary task.
- No runtime code change has been made for this marker.

### Stage 2 First-Step Contract Discussion

Discussed and recorded the first Stage 2 boundary before implementation.

Stage 2 first-step flow:

```text
Stage 1 Agent ptt_plan
  -> structural template conformance gate
  -> normalized internal PTT-DAG
  -> mock Action execution
  -> BlackboardDelta
  -> TargetBlackboard merge_delta
  -> DAGPatchProposal
  -> DAGPatchEngine
  -> validate_ptt_dag
  -> updated Stage 2 runtime state
```

Decisions:

- Stage 1 prompt already strictly constrains the PTT tree format, but Stage 2
  still needs programmatic structure/template conformance before runtime use.
- The Stage 2 gate is not a second LLM planning pass and must not re-enable
  risk-level gating, approval blocking, payload review, or secondary execution
  safety checks during the current testing stage.
- Stage 2 must consume Stage 1 output as-is through a boundary adapter if
  needed; it must not require Stage 1 prompt wording or schema behavior to
  change.
- "Mock Action execution" in Stage 2 means deterministic simulated execution
  used only to produce controlled observations for BlackboardDelta. It does not
  mean real scanning, exploitation, credential testing, or external tool
  execution.
- ReplanAgent in Stage 2 does not regenerate the full PTT-DAG. It reads
  TargetBlackboard facts and recent deltas, then proposes constrained
  DAGPatchProposal changes such as pruning, suspension, resume, input updates,
  or template-backed additions.
- ReplanAgent must not directly mutate the DAG. Only DAGPatchEngine applies
  accepted patches, and every applied patch must be followed by
  `validate_ptt_dag`.

Added:

- `prompts/第二层/replan_agent_prompt.md`

The prompt is a contract placeholder for the future LLM-backed ReplanAgent. The
first runtime implementation may still use deterministic rules while preserving
the same DAGPatchProposal boundary.

Development status:

- Discussion complete.
- First runtime boundary implementation complete.
- Stage 2 now has a narrow code boundary for accepting Stage 1 Agent
  `ptt_plan` output before any mock execution, BlackboardDelta, or replanning
  work starts.

Added:

- `agent_core/stage2_contract.py`
- `tests/test_stage2_contract.py`

Current behavior:

- `accept_stage1_ptt_plan(...)` accepts only `type=ptt_plan` payloads.
- The boundary requires `ptt_tree.route_id`, tactic IDs, technique IDs, Action
  `action_id`, and Action `operator_id`; it does not synthesize missing Action
  IDs.
- The Stage 1 Agent `ptt_tree` is normalized into the internal PTT-DAG model
  with Goal / Tactic / Technique / Action nodes and `contains` /
  `depends_on` edges.
- The normalized DAG is passed through `validate_ptt_dag` with local Route,
  Technique, Operator, Tool, policy, and request-scope context.
- Invalid or hallucinated template references are rejected before runtime use;
  rejected results return `ptt_dag=None` and `validation_valid=False`.
- Accepted results initialize the Stage 2 runtime state fields:
  `blackboard_snapshot`, `blackboard_deltas`, `truth_version`,
  `dag_patch_proposals`, `pruning_events`, `replan_required`, and
  `execution_results`.

Current tests:

- Valid Stage 1 `ptt_plan` normalizes to an internal PTT-DAG.
- Agent-invented `operator_id` values are rejected.
- Missing `action_id` values are rejected instead of being synthesized.

## Test Directory Policy

The `tests/` directory has been cleaned.

Current policy:

- Keep only tests for the current architecture layer.
- Add one new focused test file per later layer.
- Old broad smoke/regression tests were removed from `tests/`.

Current retained test file:

- `tests/test_langgraph_stage1.py`
- `tests/test_action_status_model.py`
- `tests/test_testing_execution_bypass.py`
- `tests/test_agent_planning_prompt.py`

Current coverage in that file:

- Single integrated first-layer prompt is verified.
- Chat session sends the system prompt once and forwards each user input to
  Agent.
- Interactive chat prints Agent replies.
- Agent backend loads provider settings from `settings.yaml` and API values from
  `.env`.
- Agent backend sends OpenAI-compatible chat completion requests with full chat
  history.
- Code waits for Agent structured intent-analysis output before planning.
- Given Agent structured output, Stage 1 can still generate and validate a
  PTT-DAG.

Current Stage 2 test coverage:

- Expanded Action statuses match architecture section 13.
- New statuses round-trip through `PTTNode`.
- Pruning is allowed only from architecture-prunable statuses.
- Historical and approval states have guarded transitions.
- PTT-DAG validation rejects unknown Action status strings.
- Stage 1 Agent `ptt_plan` can be accepted at the Stage 2 boundary and
  normalized into an internal PTT-DAG.
- Stage 2 rejects invented `operator_id` values before runtime use.
- Stage 2 rejects missing Action IDs instead of synthesizing runtime IDs.
- Four-agent runtime wrappers preserve Stage 1 planning and Stage 2 patch
  boundaries without adding direct command execution.

Current testing-bypass coverage:

- A disabled high-risk approval-gated route can be selected in test mode.
- PTT-DAG validation is reported as skipped.
- Approval decisions are not applied.
- `waiting_approval` Actions are released to execution.
- All schedulable mock Actions finish with `success`.

Current Agent planning prompt coverage:

- Agent receives Route/Technique/Operator framework constraints.
- Agent system prompt requires Agent-generated initial PTT four-level tree.
- Agent system prompt allows template-backed exploit and credential Actions in
  testing stage while deferring concrete payload/step details.
- Default chat session sends the enriched framework prompt to Agent.

Last verified command:

```text
python -m pytest -q
```

Last verified result:

```text
29 passed
```

## Known Git Status Notes

The worktree already had many pre-existing changes before this session.

Relevant changes from this session include:

- Added `agent_core/langgraph_runtime.py`.
- Updated `agent_core/chat.py`.
- Added/rewrote `tests/test_langgraph_stage1.py`.
- Removed old test scripts from `tests/`.
- Removed `tests/__pycache__`.
- Added this progress file.
- Added `agent_core/action_status.py`.
- Updated `dag_builder/models.py` for the expanded Action status set.
- Updated scheduler, execution, and approval status assignments to use guarded
  transitions.
- Updated PTT-DAG validation to reject unknown Action status values.
- Added `tests/test_action_status_model.py`.
- Updated `agent_core/orchestrator.py` so test-stage mock assessments skip
  secondary validation and approval, then execute generated PTT Actions.
- Added `tests/test_testing_execution_bypass.py`.
- Added `agent_core/planning_prompt.py`.
- Updated `agent_core/chat.py` so the default Agent system prompt includes
  local framework constraints and asks Agent to generate `ptt_tree`.
- Updated `knowledge_base/policies/settings.yaml` default Agent output tokens
  to 4000.
- Added `tests/test_agent_planning_prompt.py`.
- Updated `knowledge_base/techniques/technique_operator_mapping.yaml` so
  `T1190` includes existing exploit-validation operators.
- Updated Agent planning prompt for testing-stage exploit/credential Action
  planning with downstream payload/detail fill-in.
- Updated `agent_core/agent_backend.py` to tolerate OpenAI-compatible responses
  that omit `choices[0].message.content`.
- Added `tests/test_agent_backend_response_formats.py`.
- Updated `agent_core/agent_backend.py` to retry once when the backend returns
  an empty assistant message.
- Updated base assessment route templates to include `TA0001 / T1190`.
- Removed risk-level fields from Agent planning prompt output/context.
- Suspended local planner risk filtering and PTT-DAG risk/approval validation
  for the current test stage.
- Updated `agent_core/chat.py` so interactive chat prints simplified
  user-readable penetration steps for Agent `ptt_plan` JSON.
- Added `tests/test_agent_reply_display.py`.

Do not revert unrelated existing worktree changes unless the user explicitly
asks for that.

## Four-Agent Runtime Framework

Task recorded: 2026-07-10
Completed: 2026-07-10

Root handoff file added:

- `FOUR_AGENT_CODING_PROMPT_AND_GUIDE.md`

Purpose:

- Provide a direct prompt and implementation guide for the next session to
  build the first XuanJiPT multi-agent runtime boundary.

Target agents:

1. `IntentAgent`
2. `PlanAgent`
3. `ExecutionAgent`
4. `ReplanAgent`

Implementation direction:

- Add a thin agent wrapper layer over the existing deterministic state
  functions first.
- Keep final authority in programmatic gates:
  - `validate_ptt_dag`
  - `validate_dag_patch_proposal`
  - `apply_dag_patch_proposal`
  - scheduler / policy / approval boundaries
- Do not introduce a T3MP3ST-style `ExploitAgent`.
- Do not allow any agent to execute commands from LLM text.
- Do not allow ReplanAgent to rewrite a full DAG directly.

Suggested files for next session:

- `agent_core/agents/__init__.py`
- `agent_core/agents/base.py`
- `agent_core/agents/intent_agent.py`
- `agent_core/agents/plan_agent.py`
- `agent_core/agents/execution_agent.py`
- `agent_core/agents/replan_agent.py`
- `agent_core/agent_runtime.py`
- `tests/test_four_agent_runtime.py`

Implemented files:

- `agent_core/agents/__init__.py`
- `agent_core/agents/base.py`
- `agent_core/agents/intent_agent.py`
- `agent_core/agents/plan_agent.py`
- `agent_core/agents/execution_agent.py`
- `agent_core/agents/replan_agent.py`
- `agent_core/agent_runtime.py`
- `tests/test_four_agent_runtime.py`

Prompt files added under `prompts/`:

- `prompts/agents/intent_agent_prompt.md`
- `prompts/agents/plan_agent_prompt.md`
- `prompts/agents/execution_agent_prompt.md`
- `prompts/agents/replan_agent_prompt.md`

Current behavior:

- `IntentAgent` wraps `build_intent_state` and does not generate a DAG,
  Actions, commands, payloads, or exploit details.
- `PlanAgent` wraps `build_planning_state` and `validate_planning_state`; final
  PTT-DAG authority remains `validate_ptt_dag`.
- `ExecutionAgent` defaults to no execution and does not mutate the DAG unless
  explicitly constructed with `execute=True`.
- `ExecutionAgent(execute=True)` uses the existing scheduler,
  `run_execution_tick`, `MockAdapter`, and `Blackboard`; it does not execute
  commands from LLM text.
- `ReplanAgent` only applies an explicit `pending_dag_patch_proposal` through
  `apply_dag_patch_proposal`, which internally validates via
  `validate_dag_patch_proposal` and revalidates the DAG.
- `run_four_agent_pipeline(...)` runs Intent + Plan by default, with optional
  execution and replanning controlled by `execute` and `replan` flags.

Required development style:

- Use TDD.
- Write `tests/test_four_agent_runtime.py` first.
- Verify the new tests fail before implementation.
- Implement the smallest wrapper layer needed to pass.
- Run `python -m pytest -q` before claiming completion.

TDD verification:

- Initial focused test run failed as expected with:

```text
ModuleNotFoundError: No module named 'agent_core.agent_runtime'
```

- After implementation:

```text
python -m pytest tests\test_four_agent_runtime.py -q
6 passed
```

- Full regression:

```text
python -m pytest -q
44 passed
```

## Project Directory Cleanup

Task recorded: 2026-07-10
Completed: 2026-07-10

Cleanup decisions:

- `ptt_orchestrator` remains as a compatibility import package, but old
  implementation bodies were removed from compatibility modules.
- Current source of truth stays in:
  - `agent_core/`
  - `dag_builder/`
  - `reviewers/`
  - `tool_library/`
  - `knowledge_base/`
  - `prompts/`
- Old `config/` and `data/` roots were removed because their contents have
  moved to `knowledge_base/policies`, `knowledge_base/routes`,
  `knowledge_base/techniques`, `knowledge_base/operators`, and
  `knowledge_base/tool_capabilities`.
- Old prompt files were already removed from root `prompts/`; active prompts
  are now under `prompts/第一层系统提示词.md`, `prompts/第二层/`, and
  `prompts/agents/`.
- Root handoff file `FOUR_AGENT_CODING_PROMPT_AND_GUIDE.md` was removed after
  the four-agent runtime framework was implemented and recorded here.
- Root legacy architecture file `系统架构.txt` was removed; current architecture
  discussion lives in `docs/开发文档/langgraph_ptt_operator_runtime_architecture.md`.
- Generated outputs and caches were removed:
  - `outputs/`
  - `logs/`
  - `pytest-cache-files-fwiu8y3c/`
  - Python `__pycache__/` directories
  - old `ptt_orchestrator/tool_semantics/configs/tools.yaml`

Compatibility shim cleanup:

- `ptt_orchestrator/core/*.py` now re-export current modules only.
- `ptt_orchestrator/adapters/*.py` now re-export
  `tool_library.legacy_adapters`.
- `ptt_orchestrator/tool_semantics/*.py` now re-export `tool_library`.
- `ptt_orchestrator/outputs/report_generator.py` now re-exports
  `agent_core.reporting`.
- Added `tests/test_compatibility_cleanup.py` to prevent old implementation
  bodies, old `config/` / `data/` references, and stale tool semantics config
  copies from returning.

Cleanup verification:

```text
python -m pytest tests\test_compatibility_cleanup.py -q
3 passed
```

Full regression after cleanup:

```text
python -m pytest -q
47 passed
```

Current prerequisite now available:

- Dynamic DAG patch modules exist:
  - `agent_core/dag_patch.py`
  - `agent_core/dag_patch_validator.py`
  - `agent_core/dag_patch_applier.py`
- Their current verification result in the previous session was:

```text
python -m pytest -q
38 passed
```

## Stage 2 Pending Development

Current pending task:

```text
Environment-aware ReconAgent, graph-backed parameter filling, and
BlackboardDelta short-term truth loop
```

Planning artifacts added:

- `MODULE_GRAPH.md`
- `FLOW_CHART.md`

Design decision:

- The upstream output remains a PTT four-level task tree.
- Downstream execution routes from the lowest Action layer through
  `Action.operator_id`.
- `EnvironmentGraphStore` is the long-term environment memory and should be
  introduced first as an interface with an in-memory implementation.
- Neo4j persistence is a later adapter behind the same graph-store interface.
- `TargetBlackboard` is the current-task short-term truth space.
- `BlackboardDelta` records action-caused increments during the task and is the
  short-term memory ReplanAgent reads while exploring and planning.
- At task end, verified deltas are committed back into the long-term graph
  store.

Required boundary rules:

- ReconAgent must be a controlled action scheduler, not a free scanner.
- ReconAgent may execute only existing reconnaissance `operator_id` values that
  pass Operator Template and policy checks.
- Action parameter filling must use structured facts from TargetBlackboard and
  EnvironmentGraphStore snapshots.
- Missing parameters produce a structured `missing_inputs` result or
  BlackboardDelta; they must not cause LLM-generated commands, payloads, or
  credential attempts.
- ReplanAgent must consume BlackboardDelta and TargetBlackboard state, then
  propose only `DAGPatchProposal`.
- Long-term graph writes happen only through a commit boundary after facts are
  verified.

Next coding task plan:

### Task 1: BlackboardDelta Data Contract

Files:

- Create `agent_core/blackboard_delta.py`
- Create `tests/test_blackboard_delta.py`

Interfaces:

- `create_blackboard_delta(source_action_id: str, *, facts_added: list[dict] | None = None, facts_updated: list[dict] | None = None, findings: list[dict] | None = None, invalidated_assumptions: list[dict] | None = None, suggested_pruning: list[dict] | None = None, missing_inputs: list[str] | None = None) -> dict`
- `merge_delta_into_snapshot(snapshot: dict, delta: dict) -> dict`

TDD steps:

- [x] Write a failing test that creates a delta from `act-service-fingerprint`
  with one service fact and asserts `truth_version_after` is absent until merge.
- [x] Write a failing test that merges the delta into an empty snapshot and
  asserts service facts are queryable by target.
- [x] Implement the minimal delta factory and snapshot merge.
- [x] Run `python -m pytest tests\test_blackboard_delta.py -q`.

### Task 2: EnvironmentGraphStore Interface

Files:

- Create `agent_core/environment_graph.py`
- Create `tests/test_environment_graph.py`

Interfaces:

- `class EnvironmentGraphStore`
- `get_target_snapshot(target: str) -> dict`
- `commit_blackboard_deltas(task_id: str, deltas: list[dict]) -> dict`
- `class InMemoryEnvironmentGraphStore(EnvironmentGraphStore)`

TDD steps:

- [x] Write a failing test that stores an asset with an HTTP service and returns
  it from `get_target_snapshot("192.168.15.3")`.
- [x] Write a failing test that commits a BlackboardDelta and updates the
  in-memory graph facts.
- [x] Implement the in-memory graph store only.
- [x] Run `python -m pytest tests\test_environment_graph.py -q`.

### Task 3: TargetBlackboard Short-Term Truth Space

Files:

- Create `agent_core/target_blackboard.py`
- Create `tests/test_target_blackboard.py`

Interfaces:

- `initialize_target_blackboard(target: str, graph_snapshot: dict) -> dict`
- `apply_blackboard_delta(blackboard: dict, delta: dict) -> dict`
- `recent_blackboard_deltas(blackboard: dict, limit: int = 5) -> list[dict]`

TDD steps:

- [x] Write a failing test that initializes a blackboard from a graph snapshot
  and preserves `baseline_graph_snapshot`.
- [x] Write a failing test that applying one delta increments `truth_version`
  and appends to `blackboard_deltas`.
- [x] Implement minimal blackboard initialization and delta application.
- [x] Run `python -m pytest tests\test_target_blackboard.py -q`.

### Task 4: Operator Parameter Instantiation

Files:

- Create `agent_core/operator_instantiation.py`
- Create `tests/test_operator_instantiation.py`

Interfaces:

- `instantiate_action_from_context(action: dict, operator_template: dict, blackboard_snapshot: dict, graph_snapshot: dict) -> dict`
- Successful output:
  `{"status": "ready", "action_id": ..., "operator_id": ..., "parameters": {...}}`
- Missing-input output:
  `{"status": "missing_inputs", "action_id": ..., "operator_id": ..., "missing_inputs": [...]}`

TDD steps:

- [x] Write a failing test for `op_apache_httpd_path_traversal_version_check`
  filling `service_name`, `version`, and `port` from TargetBlackboard service
  facts.
- [x] Write a failing test where the blackboard lacks `version` but the graph
  snapshot has it, and assert graph facts are used as fallback.
- [x] Write a failing test where both sources lack `version` and assert
  `status == "missing_inputs"`.
- [x] Implement the minimal slot-filling rules.
- [x] Run `python -m pytest tests\test_operator_instantiation.py -q`.

### Task 5: ReconAgent Boundary

Files:

- Create `agent_core/agents/recon_agent.py`
- Modify `agent_core/agents/__init__.py`
- Create `tests/test_recon_agent.py`
- Create `prompts/agents/recon_agent_prompt.md`

Interfaces:

- `class ReconAgent`
- `ReconAgent.run(state: dict) -> dict`

TDD steps:

- [x] Write a failing test that ReconAgent only selects ready Action nodes whose
  Operator Template category or semantic action type is reconnaissance-safe.
- [x] Write a failing test that ReconAgent writes structured BlackboardDelta
  records and does not mutate the DAG structure directly.
- [x] Implement ReconAgent using existing scheduler, Operator Templates, and
  mock/semantic tool runtime only.
- [x] Run `python -m pytest tests\test_recon_agent.py -q`.

### Task 6: Agent Scheduler Integration

Files:

- Modify `agent_core/agent_runtime.py`
- Create or extend `agent_core/agent_scheduler.py`
- Extend `tests/test_agent_scheduler.py`

Interfaces:

- `run_agent_schedule(initial_state: dict, steps: list[AgentScheduleStep]) -> dict`
- Scheduling order:
  `IntentAgent -> PlanAgent -> graph snapshot init -> ReconAgent -> ExecutionAgent -> ReplanAgent`

TDD steps:

- [x] Write a failing test that graph snapshot initialization happens after a
  valid PTT-DAG and before ReconAgent.
- [x] Write a failing test that ReconAgent is skipped when no valid PTT-DAG
  exists.
- [x] Write a failing test that ReplanAgent receives recent BlackboardDelta and
  current `truth_version`.
- [x] Implement the scheduler integration without adding concurrent execution.
- [x] Run `python -m pytest tests\test_agent_scheduler.py -q`.

### Task 7: End-of-Task Graph Commit Boundary

Files:

- Create `agent_core/graph_commit.py`
- Create `tests/test_graph_commit.py`

Interfaces:

- `commit_verified_task_deltas(task_id: str, blackboard: dict, graph_store: EnvironmentGraphStore) -> dict`

TDD steps:

- [x] Write a failing test that only deltas marked `verified=True` are committed.
- [x] Write a failing test that rejected or missing-input deltas are not
  committed to the graph store.
- [x] Implement the commit filter and graph-store call.
- [x] Run `python -m pytest tests\test_graph_commit.py -q`.

Verification before completing the next coding phase:

```text
python -m pytest tests\test_blackboard_delta.py -q
python -m pytest tests\test_environment_graph.py -q
python -m pytest tests\test_target_blackboard.py -q
python -m pytest tests\test_operator_instantiation.py -q
python -m pytest tests\test_recon_agent.py -q
python -m pytest tests\test_agent_scheduler.py -q
python -m pytest tests\test_graph_commit.py -q
python -m pytest -q
```

Completed on 2026-07-13:

- Added Stage 2 short-term truth modules:
  - `agent_core/blackboard_delta.py`
  - `agent_core/environment_graph.py`
  - `agent_core/target_blackboard.py`
  - `agent_core/operator_instantiation.py`
  - `agent_core/graph_commit.py`
- Added `agent_core/agents/recon_agent.py` and
  `prompts/agents/recon_agent_prompt.md`.
- Added `agent_core/agent_scheduler.py` with sequential scheduling,
  graph-snapshot initialization, ReconAgent skip guarding, and ReplanAgent
  blackboard context preparation.
- Updated `agent_core/agent_runtime.py` to use the scheduler while preserving
  the existing default IntentAgent -> PlanAgent behavior.
- Verification passed:
  - `python -m pytest tests\test_blackboard_delta.py -q`
  - `python -m pytest tests\test_environment_graph.py -q`
  - `python -m pytest tests\test_target_blackboard.py -q`
  - `python -m pytest tests\test_operator_instantiation.py -q`
  - `python -m pytest tests\test_recon_agent.py -q`
  - `python -m pytest tests\test_agent_scheduler.py -q`
  - `python -m pytest tests\test_graph_commit.py -q`
  - `python -m pytest -q`

Pre-Neo4j Stage 2 continuation completed on 2026-07-13:

- Rebuilt focused automatic pytest coverage for the next Stage 2 runtime slice:
  - `tests/test_stage2_pre_neo4j_runtime.py`
- Added `ActionParameterInstantiationAgent` to `agent_core/agent_scheduler.py`.
  It loads Operator Templates, fills Action parameters from TargetBlackboard
  first and EnvironmentGraphStore snapshots second, records ready/missing
  instantiation results, and writes missing-input BlackboardDelta records when
  needed.
- Extended `agent_core/operator_instantiation.py` so explicit
  `Action.missing_inputs` participate in slot filling in addition to Operator
  Template required inputs.
- Extended `ReplanAgent` so, when no external
  `pending_dag_patch_proposal` exists, it can generate and apply a constrained
  `DAGPatchProposal` from recent BlackboardDelta state:
  - `suggested_pruning` creates `prune_action` patches.
  - newly available structured service facts can create `update_action_inputs`
    patches for Actions with `missing_inputs`.
- Updated the Stage 2 manual module script to run:
  `GraphSnapshotInit -> ActionParameterInstantiation -> ReconAgent -> ReplanAgent`.
- Updated the Stage 2 manual module script output to include:
  - `action_instantiation_results`
  - `blackboard_delta_count`
  - `recent_delta_count`
  - `dag_patch_proposals`
  - `pruning_events`
- Verification passed:
  - `python -m py_compile tests\manual_stage1_agent_api_module_test.py tests\manual_stage2_agent_api_module_test.py`
  - `python -m pytest tests\test_stage2_pre_neo4j_runtime.py -q`
  - `python -m pytest -q`

Current pre-Neo4j Stage 2 status:

- Stage 2 can now accept a validated Agent-owned `ptt_plan`, initialize graph
  and target blackboard state, instantiate Action parameters from structured
  facts, run ReconAgent, and let ReplanAgent apply minimal BlackboardDelta-
  driven DAG updates.
- Neo4j persistence remains intentionally unimplemented.

Recommended next task before Neo4j:

- Broaden automatic regression coverage beyond the focused pre-Neo4j runtime
  slice if deleted legacy pytest files were not intentionally removed.
- Then implement a multi-tick Stage 2 runtime loop that repeats:
  parameter instantiation -> ready Action selection -> ReconAgent/ExecutionAgent
  -> BlackboardDelta -> ReplanAgent -> scheduler release.

Pre-Neo4j Stage 2 runtime loop completed on 2026-07-13:

- Added `agent_core/stage2_runtime_loop.py`.
- Added `run_stage2_runtime_loop(initial_state, *, graph_store=None, max_ticks=10)`.
- The loop now performs:
  - graph snapshot initialization;
  - Action dependency release;
  - Action parameter instantiation;
  - ReconAgent execution;
  - BlackboardDelta / TargetBlackboard truth updates;
  - ReplanAgent DAGPatchProposal application;
  - repeated ticks until all Action nodes are terminal/pruned, no ready Actions
    remain, or `max_ticks` is reached.
- ReconAgent now marks selected reconnaissance-safe Actions as `success` after
  writing their BlackboardDelta so downstream `depends_on` edges can be
  released by the scheduler.
- ReplanAgent now skips automatic missing-input update patches for historical
  or active Action statuses: `running`, `leased`, `success`, `failed`,
  `skipped`, and `pruned`.
- Added `tests/test_stage2_runtime_loop.py`.
- Updated `tests/manual_stage2_agent_api_module_test.py` to use
  `run_stage2_runtime_loop(...)` and print `stage2_runtime_results`.
- Verification passed:
  - `python -m pytest tests\test_stage2_runtime_loop.py -q`
  - `python -m py_compile tests\manual_stage1_agent_api_module_test.py tests\manual_stage2_agent_api_module_test.py`
  - `python -m pytest -q`

Current next implementation step:

- Stage 2 now has the in-memory runtime shape needed before persistence.
  The next major implementation step can be an `EnvironmentGraphStore` Neo4j
  adapter behind the existing graph-store interface, while keeping the
  in-memory implementation as the test double.

Neo4j EnvironmentGraphStore adapter completed on 2026-07-13:

- Local deployment assumption provided by user:
  - Neo4j Desktop on Windows.
  - `NEO4J_URI=neo4j://127.0.0.1:7687`
  - `NEO4J_DATABASE=neo4j`
  - Username/password may be blank if authentication is disabled.
  - If authentication is enabled, use `NEO4J_USERNAME=neo4j` and the database
    password configured in Neo4j Desktop.
- Added `agent_core/neo4j_environment_graph.py`.
- Added `Neo4jEnvironmentGraphStore(EnvironmentGraphStore)`.
- Supported constructors:
  - `Neo4jEnvironmentGraphStore.from_config(...)`
  - `Neo4jEnvironmentGraphStore.from_env(...)`
- Authentication behavior:
  - If both username and password are provided, adapter uses `(username,
    password)`.
  - If either is blank, adapter uses `auth=None` for no-auth local deployments.
- Added optional `ensure_constraints()`:
  - `Target.id`
  - `Service(target, port, protocol)`
  - `Task.task_id`
  - `Finding.finding_key`
  - `BlackboardDelta.delta_id`
- Implemented:
  - `get_target_snapshot(target)`
  - `commit_blackboard_deltas(task_id, deltas)`
- Data model written by the adapter:
  - `(:Target {id, host})`
  - `(:Service {target, port, protocol, ...})`
  - `(:Finding {finding_key, ...})`
  - `(:Task {task_id})`
  - `(:BlackboardDelta {delta_id, ...})`
  - `(:Target)-[:HAS_SERVICE]->(:Service)`
  - `(:Target)-[:HAS_FINDING]->(:Finding)`
  - `(:Task)-[:COMMITTED_DELTA]->(:BlackboardDelta)`
  - `(:BlackboardDelta)-[:ADDED_FACT]->(...)`
- Added `tests/test_neo4j_environment_graph.py` using a fake driver, so unit
  tests do not require a running Neo4j instance.
- Added `tests/manual_neo4j_environment_graph_test.py` for manual local smoke
  testing against Neo4j Desktop.
- Environment check:
  - Local Python has Neo4j driver `5.28.4`.
- Verification passed:
  - `python -m pytest tests\test_neo4j_environment_graph.py -q`
  - `python -m pytest -q`
  - `python -m py_compile tests\manual_stage1_agent_api_module_test.py tests\manual_stage2_agent_api_module_test.py tests\manual_neo4j_environment_graph_test.py`

Non-goals for the next coding session:

- Do not connect Neo4j directly in the first implementation.
- Do not add real external scanning tools.
- Do not generate shell commands, exploit payloads, or credential attempts.
- Do not let ReconAgent or ReplanAgent directly mutate the full PTT-DAG.
- Do not store short-term unverified task observations directly into the
  long-term graph.

Recon tool-backed environment modeling completed on 2026-07-13:

- Added the controlled probe-runner boundary:
  - `agent_core/recon_probe_runner.py`
  - `ReconProbeRunner`
  - `MockReconProbeRunner`
- Updated `ReconAgent` so it calls a `ReconProbeRunner` instead of producing
  hardcoded deltas inside the agent body.
- Current probe behavior remains safe and deterministic:
  - `op_port_scan` produces a verified `open_port` BlackboardDelta.
  - `op_service_fingerprint` produces a verified `service` BlackboardDelta.
  - Other reconnaissance-safe operators produce generic verified target facts.
- Updated `run_stage2_runtime_loop(...)` with:
  - `commit_verified_deltas`
  - `task_id`
  - graph-store reuse across initialization and commit.
- The Stage 2 runtime can now perform:

```text
validated ptt_plan
  -> GraphSnapshotInit
  -> ActionParameterInstantiation
  -> ReconAgent
  -> ReconProbeRunner
  -> BlackboardDelta
  -> TargetBlackboard merge
  -> ReplanAgent
  -> commit_verified_task_deltas
  -> EnvironmentGraphStore / Neo4j
```

- Hardened the Neo4j adapter:
  - `open_port` facts now map to `Service` nodes.
  - `Finding.finding_key` has a uniqueness constraint.
  - `BlackboardDelta.delta_id` has a uniqueness constraint.
- Added graph schema documentation:
  - `docs/开发文档/neo4j_environment_graph_schema.md`
- Added focused tests:
  - `tests/test_recon_probe_modeling.py`
  - extended `tests/test_neo4j_environment_graph.py`

Current Neo4j graph role:

- Neo4j is the long-term environment graph store.
- It is part of the target-blackboard system, but it is not the short-term
  `TargetBlackboard`.
- Only verified, committable BlackboardDeltas pass the graph commit boundary.

Minimal MVP ExecutionGate completed on 2026-07-13:

- Decision:
  - Skip the full HITL approval mechanism for the smallest MVP.
  - Do not implement LeaseManager or human approval UI yet.
  - Keep a narrow execution-gate extension point so Stage 3 can add lease
    arbitration and approval later without rewriting the Stage 2 loop.
- Added `agent_core/execution_gate.py`.
- Added `MinimalExecutionGate`.
- Added `apply_execution_gate(dag, gate=None)`.
- Current MVP policy:
  - allow ready Actions in the safe mock/recon scope;
  - reject Actions requiring human approval;
  - reject unknown/high-risk ready Actions as `skipped`;
  - record gate decisions in `stage2_runtime_results.ticks[*].execution_gate`.
- Updated `run_stage2_runtime_loop(...)` with optional `execution_gate`.
- Added `tests/test_execution_gate.py`.
- Extended `tests/test_stage2_runtime_loop.py`.
- Verification passed:
  - `python -m pytest tests\test_execution_gate.py -q`
  - `python -m pytest tests\test_stage2_runtime_loop.py -q`

Current next implementation step:

- Continue MVP without HITL by integrating the existing safe mock
  `ExecutionAgent` path behind the same gate, or add the next controlled
  `ReconProbeRunner` adapter while preserving the verified BlackboardDelta
  commit boundary.

P0 local MVP runner completed on 2026-07-13:

- User priority changed:
  - First ensure the program can run normally end to end.
  - Defer security-risk-control completeness such as HITL, LeaseManager, and
    real tool adapters.
- Added `agent_core/mvp_runner.py`.
- Added a stable local command that does not require Agent API, Neo4j, or real
  external tools:

```text
python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json
```

## 2026-07-31 PentAGI Tool Migration Tasks 7-12 Checkpoint

Plan source:

- `docs/superpowers/plans/2026-07-31-pentagi-full-tool-migration-roadmap.md`
- Tasks 7-12 and the deferred Task 4 browser/search evidence item are checked
  complete in the plan.

Completed capability groups:

- Task 7, controlled file and command-recipe adapters:
  - Flow-scoped reads below `/work` with EvidenceBlobStore capture.
  - Approval-bound, truth-version checked, atomic file replacement.
  - Schema-validated command recipes with fixed executable/argv ownership.
  - Raw command strings, arbitrary executables, detach requests, shell
    metacharacters, and unregistered recipes are rejected.
  - PentAGI `terminal` remains permanently rejected with
    `terminal_raw_shell_prohibited`.
- Task 8, browser service:
  - Typed `markdown`, `html`, and `links` modes over HTTPX.
  - URL/root normalization, redirect revalidation, MIME and response-size
    limits, credential URL rejection, public-IP checks, and DNS rebinding
    protection.
  - Full response bodies are persisted as encrypted evidence blobs before
    structured output is returned.
- Task 9, Internet search providers:
  - Offline-tested adapters for Google, DuckDuckGo, Tavily, Traversaal,
    Perplexity, SearXNG, and Sploitus.
  - Unified normalized results, secret-reference resolution, result caps,
    URL sanitization, typed failures, and explicit-only fallback chains.
  - Provider response payloads are stored in EvidenceBlobStore.
- Task 10, vector and Graphiti memory compatibility:
  - Typed vector/graph protocols with tenant, Flow, Task, language, type, and
    temporal filtering enforced again after backend return.
  - Seven bounded predefined Graphiti templates; raw SQL, Cypher, and arbitrary
    graph traversal inputs are prohibited.
  - Sensitive writes require redaction, Flow/Action-bound approval, and an
    audit sink.
- Task 11, native Flow tools:
  - `get_flow_status`, `stop_flow`, `submit_flow_input`,
    `patch_flow_subtasks`, and `wait_flow_completion` call FlowService directly.
  - Current-Flow ownership, structured stop confirmation, typed input, DAG
    patch validation, and bounded event-driven waiting are enforced.
- Task 12, native PentAGI mappings:
  - All 23 non-adapter compatibility names have exact native mappings.
  - Specialist delegation, interrupts, barriers, reports, results, and DAG
    patches emit typed native events instead of executable tool calls.
  - Result tools cannot report success without a terminal Action and verified
    evidence references; caller claims cannot impersonate either condition.

Fresh verification evidence:

- Tasks 7-12 focused suite: `99 passed`.
- Full repository suite: `290 passed in 20.98s`.
- `python -m compileall -q agent_core tool_library tests`: passed.
- `git diff --check`: no patch errors; only existing LF/CRLF conversion
  warnings were reported.
- No configured live search provider was available, so Task 9 verification was
  intentionally offline with HTTPX fake transports.
- No Git commit was created. Existing user/worktree changes were preserved.

Kali image supply finding:

- The repository contains no Kali Dockerfile, Compose definition, or image
  archive.
- Disabled policy currently references `vxcontrol/kali-linux:latest` for
  compatibility discovery only.
- Runtime calls `client.containers.run(image, ...)`; it does not build, pull, or
  verify an image digest.
- README requires an approved digest before real execution but does not provide
  a build/pull workflow.
- This workstation currently has neither the Docker CLI nor the Python
  `docker` package available, so live Docker verification cannot run here.

Next implementation boundary:

- Task 13 requires an approved immutable image digest before inventory can be
  generated, while the current roadmap places reproducible image/SBOM work in
  Task 17. Resolve this dependency first with a Task 13A/Task 17 prerequisite
  slice:
  - add a digest-pinned, non-root controlled tool image definition;
  - add an explicit build/pull/verify command outside Action execution;
  - reject tag-only, missing, or digest-mismatched runtime images;
  - document Docker Desktop/daemon and registry prerequisites;
  - keep runtime pull policy `never` and all real capabilities disabled.
- After an approved image is locally available, execute Task 13 to generate the
  complete Kali binary inventory, classify every executable, and add controlled
  Operator families incrementally.

## Stage 5 Closure Marker

Stage 5 local evidence and reporting MVP completed on 2026-07-31.

Implemented scope:

- Added `EvidenceRecord` and deterministic in-memory `EvidenceStore` with
  evidence-reference deduplication and Action/Operator/Target provenance.
- Added `EvidenceAgent` to normalize BlackboardDelta evidence and refresh a
  bounded, redacted Blackboard Summary.
- Added `build_blackboard_summary(...)` with Action status counts, findings,
  recent deltas, pruning events, blocked/waiting IDs, evidence refs, and
  `truth_version`.
- Added deterministic `stage5.v1` `ReportAgent` assembly for raw runtime state
  and Stage 3/Stage 4 runner results.
- Added JSON, Markdown, and dependency-free PDF report serializers.
- Added `agent_core.stage5_mvp_runner` for Stage 3 and Stage 4 report generation
  without modifying sealed runtime business logic.
- Enforced report-boundary redaction for secrets, credentials, cookies,
  authorization headers, raw tool output, commands, and payload details.

Verification on 2026-07-31:

- Stage 5 focused suite: `9 passed`.
- Complete regression suite: `128 passed in 9.61s`.
- Stage 3 no-approval report CLI: generated a `waiting_for_approval` report
  with `truth_version=11`.
- Stage 4 portable binary report CLI: generated an `execution_success` Markdown
  report with `truth_version=1` and one normalized finding.

Stage 5 constraints:

- Stage 1 through Stage 4 execution logic remains sealed.
- Reports consume normalized facts and evidence references only.
- Docker, remote HexStrike/MCP, distributed EvidenceStore, and LLM report
  polishing remain deferred.

## Stage 6 Closure Marker

Stage 6 unified local LangGraph runtime completed on 2026-07-31.

Implemented scope:

- Added pinned `langgraph==1.2.5` runtime dependency metadata.
- Added a real LangGraph `StateGraph` with Intent, Planner, Reviewer, sealed
  Stage 3 execution, approval gate, EvidenceAgent, and ReportAgent nodes.
- Added conditional routing from execution to approval interrupt or evidence.
- Added `InMemorySaver` checkpointing keyed by required `thread_id`.
- Added approval pause/resume using LangGraph `interrupt` and `Command`.
- Added a Stage 6 resume adapter that preserves the checkpointed
  TargetBlackboard and current truth version instead of rerunning graph
  initialization.
- Added `agent_core.stage6_cli` as the unified local JSON entry point.
- Preserved the sealed Stage 3 scheduling, lease, HITL, execution, and
  replanning business boundaries as one composite execution node.

Verification on 2026-07-31:

- Stage 6 focused suite: `6 passed in 5.88s`.
- Complete regression suite: `134 passed in 15.81s`.
- Safe binary CLI: `all_actions_terminal` and report generated.
- No-approval CLI: controlled `waiting_for_approval` pause with the requested
  Action IDs.
- Approval-complete CLI: `all_actions_terminal` and report generated.
- Programmatic checkpoint resume: truth version preserved at 17 and advanced
  to 23 after six new finding deltas were committed.
- Sequential partial approvals: six interrupt/resume cycles advanced truth
  version monotonically, cleared transient resume state after every cycle, and
  removed stale approval requests on terminal completion.

Deferred beyond the local Stage 6 MVP:

- Durable cross-process checkpoint storage.
- Approval Web/API UI.
- Distributed LeaseManager and Broadcast Bus.
- Docker and remote execution backends.

Stage 4 execution backend foundation added on 2026-07-30:

- Added typed `InvocationSpec`, `BackendResult`, `AtomicActionResult`, and
  `OperatorExecutionResult` contracts.
- Added deterministic `MockExecutionBackend` and an allowlisted,
  timeout-bounded `LocalProcessBackend` that invokes argv with `shell=False`.
- Added explicit local-read command adapters for `file`, `checksec`, `readelf`,
  `strings`, and `objdump`; raw process output is normalized into facts and
  SHA-256 evidence references.
- Added allowlisted tool health/version checks before every real invocation.
  Unavailable tools stop before Backend execution and never fall back to mock.
- Added Golden Fixture parsers for checksec JSON, readelf headers/dynamic
  symbols, and objdump sections/imported symbols.
- Added `BackendAtomicActionRunner` with no real-to-mock fallback.
- Extended `OperatorRuntime` with typed workflow status handling while
  preserving its Stage 2 `run() -> BlackboardDelta` compatibility boundary.
- Routed typed Operator outcomes through `LeasedExecutionAgent`; active lease
  and truth version are rechecked before result commit, and failed executions
  now produce a failure Delta and failed Action status.
- Added a policy-controlled Stage 4 runtime factory. Real adapters remain
  disabled by default and require an explicit enabled-tool allowlist.
- Added explicit required Operator outputs for `op_binary_static_triage`:
  `file_type`, `binary_protections`, and `interesting_strings`.
- Added a lease-bound complete five-Adapter workflow test using real parsers and
  fixture-backed process output. The current Windows host has none of the five
  external commands installed, so local health checks correctly report them as
  unavailable.
- Remote HexStrike/MCP and remote execution are not part of the selected project
  path. Docker remains deferred; broader local tool enablement may be added in
  later independently tested slices.
- Implementation and verification checklist:
  `docs/superpowers/plans/2026-07-30-stage4-execution-backend.md`.
  Batch 2 checklist:
  `docs/superpowers/plans/2026-07-30-stage4-binary-triage-real-adapters.md`.
- Verification evidence:
  - Stage 4 Batch 2 focused suite: `33 passed in 0.33s` on 2026-07-30.
  - Stage 4 Batch 2 complete regression: `107 passed in 8.20s` on 2026-07-30.
  - Stage 3 CLI regression after Batch 2: all 9 Actions succeeded, 6 approval
    events and 6 controlled mock findings were recorded, 0 active leases
    remained, and the terminal reason was `all_actions_terminal`.
  - Local tool health verification reported `file`, `checksec`, `readelf`,
    `strings`, and `objdump` unavailable as expected, without mock fallback.
  - Stage 4 focused suite: `22 passed`.
  - Earlier Stage 4 full-suite baseline: `96 passed`.
  - Stage 3 approval-complete CLI smoke: 9 Actions succeeded, 6 approval
    events, 6 controlled mock findings, 0 active leases, and terminal reason
    `all_actions_terminal`.

## Stage 4 Batch 3 Closure Marker

Stage 4 Batch 3 portable local execution closed on 2026-07-30.

Implemented scope:

- Added a repository-owned binary analysis CLI under
  `tool_library/local_tools/binary_triage.py`.
- Added five portable Adapters that retain the existing semantic tool IDs while
  constructing fixed invocations of the current Python interpreter.
- Added `build_portable_binary_operator_runtime(...)`; its
  `LocalProcessBackend` allowlists only the selected Python executable.
- Added `requirements-local-tools.txt` with the pinned `pefile` dependency.
- Added `agent_core/stage4_local_binary_runner.py`; it lets `ArbiterAgent`
  acquire the shared-read lease and executes only through
  `LeasedExecutionAgent`.
- The real local smoke artifact is the current Windows `python.exe`, so this
  path does not depend on a generated binary or parser Fixture.
- Remote HexStrike/MCP, WSL, Docker, Mock fallback, and Fixture fallback are
  explicitly outside this execution path.
- Implementation checklist:
  `docs/superpowers/plans/2026-07-30-stage4-local-real-tools.md`.
- Closure verification:
  - focused Stage 4 Batch 3 suite: `27 passed in 1.05s`;
  - complete regression suite: `119 passed in 8.91s`;
  - real local CLI analyzed the current Windows `python.exe` through five
    successful fixed subprocess steps and committed `file_type`, `architecture`,
    `binary_protections`, `interesting_strings`, and `imported_symbols` facts;
  - the real local CLI finished with Action `success`, `truth_version=1`, and
    0 active leases;
  - sealed Stage 3 regression retained 9 successful Actions, 6 approval events,
    6 controlled mock findings, 0 active leases, and terminal reason
    `all_actions_terminal`.

Stage 3 closure marker (2026-07-30):

- Stage 3 lease arbitration and explicit HITL are closed.
- Closed flow:
  `ready Action -> safe gate -> ArbiterAgent -> approval_locked/HITL when required -> execution lease -> LeasedExecutionAgent -> BlackboardDelta -> lease release`.
- `InMemoryLeaseManager` provides deterministic shared/exclusive conflict
  checks, truth-version validation, expiry, release, and audit events.
- Approval records require an explicit decision ID, reviewer, and reason; they
  remain valid only for the truth version that was reviewed.
- Verification evidence:
  - Stage 3 focused suite: `27 passed`.
  - Sealed Stage 2 regression selection: `17 passed`.
  - Full suite: `74 passed`.
  - Approval CLI smoke: 9 Actions success, 6 approved events, 6 controlled
    mock findings, 0 unsafe evidence records, and 0 active leases.
  - No-approval CLI smoke: safe reconnaissance succeeds and runtime pauses at
    `waiting_for_approval` without high-risk execution.
- Stage 1 and Stage 2 remain sealed. Stage 4 may add real low-risk adapters and
  execution backends, but must continue through the Stage 3 lease and HITL
  boundary.

Runtime readiness local v1 completed on 2026-07-14:

- Added a unified Stage 2 Action execution boundary:
  - `agent_core/action_executor.py`
  - Workflow-backed ready Actions can now execute through `OperatorRuntime`.
  - Existing `ReconAgent` remains as the compatibility execution path for
    current safe mock reconnaissance Operators.
- Extended `MinimalExecutionGate` so low-risk local workflow Operators such as
  `op_binary_static_triage` can run while approval-gated Actions remain
  rejected.
- Added an explicit Operator input binder contract:
  - `bind_operator_inputs(...)`
  - returns `bound_inputs`, `missing_inputs`, `resolution_trace`,
    `suggested_queries`, and `suggested_precondition_operators`.
- Added controlled graph context query infrastructure:
  - `agent_core/graph_query_templates.py`
  - `agent_core/graph_context_resolver.py`
  - raw Cypher is rejected; the first implementation reads from
    `InMemoryEnvironmentGraphStore` snapshots.
- Added safe local Atomic Action execution:
  - `agent_core/local_atomic_runner.py`
  - Supports local file type detection and strings extraction with Python
    stdlib only.
  - `OperatorRuntime` now uses safe local execution when possible and falls
    back to deterministic mock outputs when local execution is unsupported.
- Added local artifact static triage MVP mode:
  - `inputs/examples/input_binary_static_triage.json`
  - `samples/app.bin`
  - `op_binary_static_triage` is now accepted by the Stage 2 validation
    boundary and executed through the workflow-backed runtime path.
- Verification passed:
  - `python -m pytest -q` -> `33 passed`
  - `python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json`
  - `python -m agent_core.mvp_runner --input inputs/examples/input_binary_static_triage.json --output outputs/mvp/binary-static-triage-result.json`

Controlled exploit-validation chain enabled on 2026-07-14:

- The basic assessment MVP input now enables mock exploit validation with:
  - `constraints.enable_exploit_validation=true`
  - `constraints.exploit_validation_mode=mock`
  - `constraints.allow_high_risk=true`
- `build_local_stage1_ptt_plan(...)` appends:
  - `act-apache-exploit-validation`
  - `op_apache_httpd_path_traversal_exploit_validation`
  - Tactic `TA0001`
  - Technique `T1190`
- `MinimalExecutionGate` allows only explicitly authorized mock
  exploit-validation Actions. It still rejects unmarked high-risk or
  approval-gated Actions.
- `action_executor.execute_ready_actions(...)` records a controlled mock
  exploit-validation `BlackboardDelta`; it does not generate exploit payloads
  or send exploit traffic.
- Verification passed:
  - `python -m pytest tests\test_mvp_runner.py tests\test_execution_gate.py tests\test_action_executor.py -q` -> `10 passed`
  - `python -m pytest -q` -> `34 passed`
  - `python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json`
    produced `act-apache-exploit-validation: success`

- The command runs:

```text
local deterministic Stage 1 ptt_plan
  -> Stage 2 validation
  -> run_stage2_runtime_loop
  -> MinimalExecutionGate
  -> ReconAgent / MockReconProbeRunner
  -> BlackboardDelta
  -> in-memory graph commit
  -> JSON result
```

- JSON output includes:
  - validation status;
  - selected route;
  - agent events;
  - Stage 2 runtime tick results;
  - execution gate decisions;
  - final Action statuses;
  - BlackboardDelta count and records;
  - graph commit summary;
  - in-memory graph snapshot.
- Added `tests/test_mvp_runner.py`.
- Updated `README.md` to make the local MVP runner the preferred smoke entry.

Current next implementation step:

- Use the local MVP runner as the baseline smoke test before further changes.
- Then improve runtime completeness, starting with clearer blocked/terminal
  reasons or expanding mock probe coverage, while keeping HITL and real tools
  deferred.

Current implemented module map as of 2026-07-13:

- Local MVP entry:
  - `agent_core/mvp_runner.py`
  - Preferred smoke command:
    `python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json`
- Stage 1 planning boundary:
  - `agent_core/langgraph_runtime.py`
  - `agent_core/agent_runtime.py`
  - `agent_core/agents/intent_agent.py`
  - `agent_core/agents/plan_agent.py`
  - Local MVP currently uses a deterministic `ptt_plan` so it can run without
    a live Agent API.
- Stage 2 acceptance and validation boundary:
  - `agent_core/stage2_contract.py`
  - Converts Stage 1 `ptt_plan` payloads into internal PTT-DAG state and runs
    existing route/operator/template validation before runtime use.
- PTT-DAG scheduler and Action state model:
  - `agent_core/scheduler.py`
  - `agent_core/action_status.py`
  - Supports readiness release, dependency checks, and guarded Action status
    transitions.
- Stage 2 runtime loop:
  - `agent_core/stage2_runtime_loop.py`
  - Current loop:
    `ActionParameterInstantiation -> MinimalExecutionGate -> ReconAgent -> ReplanAgent`
    across multiple ticks.
- MVP execution gate:
  - `agent_core/execution_gate.py`
  - Allows current safe mock/recon Actions and marks unknown or approval-needed
    ready Actions as `skipped`.
- Recon runtime boundary:
  - `agent_core/agents/recon_agent.py`
  - `agent_core/recon_probe_runner.py`
  - Current deterministic mock probes cover `op_port_scan`,
    `op_service_fingerprint`, and generic recon-safe fact generation.
- Blackboard and fact flow:
  - `agent_core/blackboard_delta.py`
  - `agent_core/target_blackboard.py`
  - Structured facts, missing inputs, findings, pruning suggestions, and
    truth-version updates flow through BlackboardDelta records.
- Operator parameter instantiation:
  - `agent_core/operator_instantiation.py`
  - Fills Action parameters from TargetBlackboard first, then graph snapshots.
- Replan and DAG patching:
  - `agent_core/agents/replan_agent.py`
  - `agent_core/dag_patch.py`
  - `agent_core/dag_patch_validator.py`
  - `agent_core/dag_patch_applier.py`
  - Supports constrained input updates and pruning from BlackboardDelta state.
- Environment graph store:
  - `agent_core/environment_graph.py`
  - In-memory implementation is used by tests and the local MVP runner.
- Neo4j graph store adapter:
  - `agent_core/neo4j_environment_graph.py`
  - Implemented and unit-tested with a fake driver; not required for the local
    MVP smoke command.
- Verified graph commit boundary:
  - `agent_core/graph_commit.py`
  - Commits only verified BlackboardDelta records into the configured graph
    store.
- Legacy phase-one mock orchestration and reporting:
  - `agent_core/orchestrator.py`
  - `agent_core/execution_loop.py`
  - `agent_core/reporting.py`
  - `agent_core/app.py`
  - `ptt_orchestrator/app.py`
  - Kept as compatibility/legacy report path.
- Current automated test baseline:
  - `python -m pytest -q`
  - Last verified result: `18 passed`.

Deferred modules:

- Full HITL approval flow and UI.
- LeaseManager / multi-agent resource arbitration.
- Real external tool adapters.
- Unified `ExecutionAgent` routing behind `MinimalExecutionGate`.
- Rich report/UI layer for the new Stage 2 MVP runtime.

Operator execution and mapping architecture discussion recorded on 2026-07-13:

- User raised the key planning-granularity concern:
  - If the final PTT Action layer is split into command-like operations such as
    `read_file`, `run_strings`, or `curl_head`, the LLM planner will struggle to
    choose appropriate execution actions and the PTT tree will become too
    fragmented.
- Naming decision for the next module:
  - `Atomic Action` is the smallest executable step, usually one controlled
    tool call or deterministic local operation.
  - `Operator` is a high-quality semantic action set composed of one or more
    Atomic Actions.
  - `Operator Template` is the planner-facing description and input/output
    contract for an Operator.
  - `PTT Action Node` is a concrete task instance referencing an Operator with
    target, inputs, constraints, status, and expected outputs.
- Planning boundary decision:
  - The PTT four-level tree should stop at semantic Operators, not raw commands.
  - Atomic Actions are internal to Operator workflows, adapters, debug traces,
    and audit logs.
- Operator I/O decision:
  - LLM sees standardized Operator inputs and outputs.
  - LLM should not see every Atomic Action's parameter schema.
  - Operator implementations map heterogeneous Atomic Action outputs into
    normalized BlackboardDelta facts.
- Input binding decision:
  - Do not require the planning LLM to fill all concrete execution parameters.
  - Add/extend a deterministic `OperatorInputBinder` boundary that fills inputs
    from explicit PTT Action inputs, TargetBlackboard runtime facts,
    EnvironmentGraph facts, Operator defaults, and controlled payload templates
    when allowed.
  - Payload values, exploit parameters, and credential-like inputs must not be
    freely generated by the planner; they require a controlled provider and
    policy gate.
- Graph query decision:
  - Agent may choose a predefined graph query template and fill typed params.
  - Agent must not generate raw Cypher.
  - A `GraphContextResolver` should validate template ID and params, apply
    scope/read-only constraints, execute a predefined query, and return
    structured rows.
  - Initial graph query templates should include:
    `asset_by_ip`, `asset_by_host`, `services_by_asset`,
    `service_by_port`, `web_services_by_host`, `findings_by_asset`, and
    `latest_target_snapshot`.
- T3MP3ST reference tool catalog:
  - Source reviewed:
    `C:\projects\T3MP3ST\src\arsenal\catalog.ts`.
  - Actual `TOOL_ADAPTERS` count is 67, despite the milestone constant naming
    104.
  - Distribution:
    - 31 `safe_command`
    - 31 `receipt_required`
    - 4 `catalog_only`
    - 1 `import_only`
  - These tools should not become 67 one-to-one Operators.
  - They should be grouped under fewer semantic Operators such as
    `op_port_scan`, `op_web_fingerprint`, `op_web_content_discovery`,
    `op_secret_scan`, `op_dependency_vuln_scan`, `op_iac_misconfig_check`,
    `op_apk_decompile`, `op_mobile_static_scan`,
    `op_binary_static_triage`, `op_metadata_extract`, `op_yara_match`,
    `op_cloud_inventory_review`, and `op_cloud_misconfig_review`.
  - Dangerous/import-only tools such as `metasploit`, `hydra`, `pacu`,
    `frida`, and `bloodhound` should be cataloged or imported only until
    explicit narrow adapters and approval gates exist.

Next-session task prompt added:

- `NEXT_TASK_PROMPT_OPERATOR_EXECUTION_MAPPING.md`

Recommended next implementation step:

- Open `NEXT_TASK_PROMPT_OPERATOR_EXECUTION_MAPPING.md` in the next session and
  implement the action execution and mapping module task-by-task using TDD.
- Keep the local MVP runner as the smoke baseline:

```text
python -m agent_core.mvp_runner --input inputs/examples/input_basic_assessment.json --output outputs/mvp/mvp-result.json
```
