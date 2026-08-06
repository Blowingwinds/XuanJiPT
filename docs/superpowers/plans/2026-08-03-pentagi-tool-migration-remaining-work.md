# PentAGI Tool Migration Remaining Work Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish PentAGI Tasks 13-18 from the verified Tasks 1-12 baseline, ending with an approved immutable tool image, complete executable inventory, governed low-risk and high-risk execution, durable audit events, and live acceptance evidence.

**Architecture:** Preserve `LeasedExecutionAgent -> OperatorRuntime -> AtomicActionAdapter -> ExecutionBackend -> BlackboardDelta` as the only executable path. Complete the image and inventory foundation before adding adapters, place secrets and network policy before high-risk execution, then make tool events durable before staged rollout. Ordinary read-only tools reuse one Flow sandbox; state-changing or high-risk tools use one-shot persisted jobs.

**Tech Stack:** Python 3.11, pytest, dataclasses, SQLite/WAL, Docker Desktop and Docker SDK 7.x, HTTPX, YAML/JSON policy files, CycloneDX or SPDX SBOM tooling.

## Global Constraints

- Preserve the completed Flow P0, package reorganization, Stage 1-6, and PentAGI Tasks 1-12 behavior.
- Keep real execution and every Docker capability disabled by default.
- Never accept LLM-authored shell text, `sh -c`, PowerShell, arbitrary executables, arbitrary argv, raw SQL, or raw Cypher.
- Carry Flow, Task, Action, authorized scope, approval, lease, truth version, and fencing identity through every execution boundary.
- Store raw process and service output in evidence blobs; only verified structured facts and evidence references may enter Blackboard or reports.
- Keep `terminal` permanently prohibited as a raw-shell tool.
- Do not modify `docs/开发文档/pentagi_tool_execution_gap_report.md`; it is an older user-owned investigation artifact.
- Do not enable high-risk capabilities until their focused live acceptance checks pass.
- Do not create commits unless the user explicitly authorizes commits during execution.

---

## Verified Baseline

- Branch: `codex/flow-p0-realtime-overhaul`, one commit ahead of its remote tracking branch.
- Committed baseline: `ceebfb6`, containing package reorganization, real execution backend phase 1, and PentAGI Tasks 1-12.
- Fresh regression on 2026-08-03: `python -m pytest -q` -> `300 passed in 40.59s`.
- Fresh compile check: `python -m compileall -q agent_core tool_library tests` -> exit 0.
- Both `python -m agent_core.flow_cli --help` and `python -m agent_core.stage6_cli --help` -> exit 0.
- Current worktree contains the uncommitted Task 13A/Task 17 prerequisite draft.
- WSL 2.7.11, Docker Desktop 4.84.0, Docker Engine 29.6.2, and Docker SDK 7.2.0 are installed; the `desktop-linux` daemon is operational.

## Delivery Order

1. Close the current immutable-image prerequisite with a real daemon test.
2. Complete the reproducible image, lock file, SBOM, and approval gate.
3. Generate the executable inventory and add low-risk Operator families in bounded waves.
4. Add opaque secret grants and centralized egress enforcement.
5. Persist tool-call state and publish redacted live audit events.
6. Add one-shot high-risk and bounded interactive jobs.
7. Run live acceptance, failure injection, staged enablement, and release documentation.

---

### Task 1: Close The Immutable-Image Prerequisite

**Files:**
- Modify: `tool_library/tool_image.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `tool_library/backends/docker_engine.py`
- Modify: `tool_library/backends/docker_artifacts.py`
- Modify: `agent_core/execution/sandbox_service.py`
- Modify: `agent_core/orchestration/stage4_runtime.py`
- Modify: `knowledge_base/policies/execution_policy.yaml`
- Modify: `docker/tools/Dockerfile`
- Modify: `docker/tools/image-policy.json`
- Modify: `tests/execution/test_tool_image_policy.py`
- Modify: `tests/execution/test_stage4_docker_runtime.py`
- Modify: `tests/execution/test_docker_sandbox_lifecycle.py`
- Modify: `README.md`
- Modify: `PROGRESS.md`

**Interfaces:**
- Consumes: the current `PinnedImageReference`, `RuntimeImagePolicy`, `ToolImageDefinition`, and `DockerEngine.verify_image(...)` draft.
- Produces: one verified immutable local repository digest and a runtime that never pulls implicitly.
- Production references use `registry/repository@sha256:<64 hex>`.
- Docker Desktop's containerd image store produces `xuanjipt-tools@sha256:<64 hex>` for the local tag. Bare image IDs remain rejected; absence or ambiguity of a matching `RepoDigests` entry fails the build command.

- [x] **Step 1: Start Docker Desktop and prove daemon access**

Run:

```powershell
docker desktop start
docker version
docker info
```

Expected: both client and Linux server sections are present; `docker info` exits 0. If Docker Desktop requires a sign-out or restart, perform that external prerequisite before changing code.

- [x] **Step 2: Add failing tests for the local-build identity gap**

Add coverage that requires the build command to inspect its mutable build tag,
select exactly one `RepoDigests` entry for the same repository, and verify that
immutable reference before printing it. Continue rejecting mutable tags and
bare image IDs at every runtime boundary:

```python
image = built_image_reference(
    "xuanjipt-tools:task17-prerequisite",
    {"RepoDigests": [f"xuanjipt-tools@sha256:{'a' * 64}"]},
)
assert image == f"xuanjipt-tools@sha256:{'a' * 64}"
```

Also require missing or ambiguous matching repository digests to fail closed,
and require `verify_inspected_image(...)` to compare only against
`attributes["RepoDigests"]`.

- [x] **Step 3: Run the focused suite and confirm RED**

Run:

```powershell
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_stage4_docker_runtime.py -q
```

Observed: collection failed because `built_image_reference` did not exist. The
artifact ownership regression separately observed uploaded archive metadata as
`uid=0,gid=0,mode=0600` before the implementation change.

- [x] **Step 4: Implement the minimal immutable repository-reference contract**

Keep `PinnedImageReference` strict to
`repository@sha256:<64 lowercase hex>`, reject bare image IDs, and keep
`pull_policy == "never"`. Make `build` inspect the tag, select its one matching
repository digest, verify the label and non-root user, and print stable JSON
containing `tag`, `image`, `digest`, `required_label`, `runtime_user`, and
`verified`.

- [x] **Step 5: Run the real build and verification path**

Run:

```powershell
python scripts/manage_tool_image.py build --tag xuanjipt-tools:task17-prerequisite
python scripts/manage_tool_image.py verify --image xuanjipt-tools@sha256:<digest-from-build-output>
```

Observed: both commands exited 0 for
`xuanjipt-tools@sha256:7558e96b647c4ff46f599811fce82e28fd81cbb3ad7465894ec5d30c2d6f550e`;
verification reported the non-root user `65532:65532` and label
`io.xuanjipt.tool-image=true`. The exact repository digest is recorded in
`PROGRESS.md`, while checked-in execution remains disabled.

- [x] **Step 6: Smoke the existing controlled adapters against the verified image**

Use a temporary policy fixture, not the checked-in default, to run `file`, `strings`, and `nmap` through `build_docker_operator_runtime(...)`.

Expected: one sandbox is reused for the same `flow_id`, parsed results reach the Atomic Action result, and raw stdout/stderr do not enter Blackboard facts.

Observed: `file`, `strings`, and `nmap` succeeded through one reused non-root,
read-only Flow sandbox. Artifact archives used `uid=65532,gid=65532,mode=0600`,
structured results excluded raw process output, and all managed containers and
volumes were cleaned up.

- [x] **Step 7: Re-run the prerequisite gate**

Run:

```powershell
python -m pytest tests/execution/test_tool_image_policy.py tests/execution/test_stage4_docker_runtime.py tests/execution/test_docker_execution_backend.py tests/execution/test_docker_sandbox_lifecycle.py -q
python -m pytest -q
python -m compileall -q agent_core tool_library tests
git diff --check
```

Expected: all commands exit 0; line-ending conversion warnings are acceptable, patch errors are not.

Observed: the user explicitly authorized a narrow Flow-layer reopen for the
FIFO defect. A direct repository regression test failed before the fix, the
original flaky worker test then passed 20 of 20 repetitions, the focused Docker
gate passed (`46 passed`), and the full suite passed (`307 passed`). Compile and
patch checks exited 0; patch output contained line-ending warnings only.

- [ ] **Step 8: Commit only when explicitly authorized**

```powershell
git add PROGRESS.md README.md agent_core/orchestration/stage4_runtime.py knowledge_base/policies/execution_policy.yaml tool_library/backends/docker_engine.py tool_library/tool_image.py scripts/manage_tool_image.py docker/tools/Dockerfile docker/tools/image-policy.json tests/execution/test_tool_image_policy.py tests/execution/test_stage4_docker_runtime.py
git commit -m "feat: verify immutable local tool images"
```

---

### Task 2: Complete The Reproducible Image And Supply-Chain Gate

**Files:**
- Create: `docker/tools/tool-versions.lock`
- Create: `docker/tools/entrypoint.sh`
- Create: `scripts/verify_tool_image.py`
- Create: `knowledge_base/tools/tool-image.cdx.json`
- Create: `docs/开发文档/tool_image_operations.md`
- Modify: `docker/tools/Dockerfile`
- Modify: `docker/tools/image-policy.json`
- Modify: `tool_library/tool_image.py`
- Modify: `tests/execution/test_tool_image_policy.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: the verified immutable-image identity from Task 1.
- Produces: `ToolImageManifest` with image digest, base digest, Debian snapshot, exact package versions, runtime UID/GID, required labels, SBOM path/digest, vulnerability-scan summary, approval state, and rotation predecessor.
- `scripts/verify_tool_image.py --policy ... --manifest ...` is the release gate; runtime startup consumes only an approved manifest whose image identity matches policy.

- [x] **Step 1: Write failing manifest and lock-file tests**

Require exact package pins, a fixed Debian snapshot, an SBOM digest, and equality among policy image identity, inspected image identity, and manifest identity. Reject missing SBOM components, undeclared executables, root users, mutable tags, and `latest`.

- [x] **Step 2: Run the focused tests and confirm RED**

```powershell
python -m pytest tests/execution/test_tool_image_policy.py -q
```

Expected: failure because the lock file, manifest loader, SBOM, and standalone verifier do not exist.

Observed: collection failed because `ToolImageManifest` did not exist. Later
TDD cycles separately observed RED for the checked-in manifest/verifier,
snapshot Dockerfile, bound Grype report, runtime manifest gate, explicit
`--pull=never`, and reproducible-build provenance controls.

- [x] **Step 3: Add the lock and manifest contracts**

Use a deterministic lock schema:

```json
{
  "schema_version": "tool-versions.v1",
  "debian_snapshot": "<UTC snapshot timestamp>",
  "base_image": "debian:bookworm-slim@sha256:<approved digest>",
  "packages": {"binutils": "<exact version>", "ca-certificates": "<exact version>", "file": "<exact version>", "nmap": "<exact version>"}
}
```

The values are captured from the successful Task 1 build and then checked in; no wildcard or minimum-version expression is accepted.

- [x] **Step 4: Make the Dockerfile consume the exact lock**

Use the fixed snapshot source and install every package as `name=version`. Keep `USER 65532:65532`, `/work`, the required label, no Docker client/socket, and no undeclared runtime package.

- [x] **Step 5: Generate and verify the SBOM**

Generate CycloneDX JSON for the built immutable image and write it to `knowledge_base/tools/tool-image.cdx.json`. Store its SHA-256 in the manifest and require all locked packages to appear as components.

- [x] **Step 6: Add the standalone verification command**

```powershell
python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml --manifest docker/tools/image-policy.json
```

Expected: exit 0 only when the local image, policy, lock, labels, non-root user, package set, and SBOM agree.

Observed: exit 0 for the development-approved immutable image. Output reported
`verified=true`, `production_approved=false`, 4 exact direct packages, 3
declared executables, and the bound `completed_with_findings` Grype status.

- [x] **Step 7: Document build, approval, signing, rotation, and rollback**

Record the exact build command, verifier command, immutable identity, approval owner/date, signing command, previous approved identity, and rollback procedure in `docs/开发文档/tool_image_operations.md` and link it from `README.md`.

- [x] **Step 8: Run Task 17 verification**

```powershell
python -m pytest tests/execution/test_tool_image_policy.py -q
python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml --manifest docker/tools/image-policy.json
python -m pytest -q
```

Expected: all commands exit 0.

Observed: tool-image focus `20 passed`, standalone verifier exit 0, and full
regression `317 passed`. Compile, both CLI help commands, and patch check also
exited 0. The image remains development-only because Grype reported 9 Critical
and 29 High dependency matches and no production signature exists.

- [ ] **Step 9: Commit only when explicitly authorized**

```powershell
git add docker/tools tool_library/tool_image.py scripts/verify_tool_image.py knowledge_base/tools/tool-image.cdx.json docs/开发文档/tool_image_operations.md tests/execution/test_tool_image_policy.py README.md
git commit -m "feat: add reproducible tool image supply-chain gate"
```

---

### Task 3: Generate The Tool Inventory And Add Low-Risk Operator Families

**Files:**
- Create: `scripts/build_tool_inventory.py`
- Create: `knowledge_base/tools/kali_tool_inventory.json`
- Create: `knowledge_base/tools/operator_family_mapping.yaml`
- Create: `tool_library/adapters/recon_families.py`
- Create: `tool_library/adapters/static_analysis_families.py`
- Create: `tests/execution/test_kali_tool_inventory.py`
- Create: `tests/execution/test_operator_families.py`
- Create: `tests/fixtures/tool_outputs/`
- Modify: `knowledge_base/operators/atomic_actions.yaml`
- Modify: `knowledge_base/operators/operator_workflows.yaml`
- Modify: `tool_library/adapters/__init__.py`

**Interfaces:**
- Consumes: the approved image manifest and SBOM from Task 2, `AtomicAdapterRegistry`, `CommandRecipeRegistry`, and existing Docker adapters.
- Produces: complete executable records with `package`, `path`, `version`, `digest`, `license`, `capabilities`, `interaction_mode`, `network_need`, `side_effect_class`, and one disposition from `controlled`, `service_only`, `interactive_isolated`, `catalog_only`, or `prohibited`.
- Planner-facing names remain semantic Operators; executable and argv details remain internal Atomic Actions.

- [x] **Step 1: Write failing inventory completeness tests**

Require every executable discovered from package metadata, filesystem enumeration, and SBOM data to have exactly one disposition. Require every `controlled` record to name an Atomic Action, registered adapter, parser fixture, risk class, output limit, and scope type.

- [ ] **Step 2: Run inventory tests and confirm RED**

```powershell
python -m pytest tests/execution/test_kali_tool_inventory.py -q
```

Expected: failure because the generator and inventory do not exist.

- [ ] **Step 3: Generate the inventory from the approved image**

Run the generator against the immutable identity, never a tag. It must execute only repository-owned fixed commands for package queries and executable discovery, merge the SBOM by package/path, sort output deterministically, and embed both image and SBOM digests.

```powershell
python scripts/build_tool_inventory.py --manifest docker/tools/image-policy.json --output knowledge_base/tools/kali_tool_inventory.json
```

Expected: deterministic JSON with no duplicate executable path and no unclassified record.

- [x] **Step 4: Define semantic Operator families**

Add mappings for recon, web assessment, TLS/DNS, content discovery, secret scanning, dependency analysis, binary/mobile analysis, cloud review, vulnerability validation, credential testing, exploitation, and post-exploitation. Only recon, TLS/DNS, content discovery, and read-only static analysis may be `controlled` in this task; credential, exploitation, post-exploitation, and unbounded interpreters remain `interactive_isolated` or `prohibited`.

Static draft note (2026-08-04): the generator, family mapping, OpenSSL TLS,
readelf, and objdump adapter drafts, fixtures, and test contracts are present.
Parser-level structured output bounds and truncation facts are also present for
the existing Nmap, file, and strings adapters.
Per user instruction, the expanded tests and real image probe were not run.
Steps 2, 3, 5, and 6 therefore remain open, and
`knowledge_base/tools/kali_tool_inventory.json` has not been generated.

- [ ] **Step 5: Add low-risk adapters one family at a time**

Each adapter exposes typed inputs, constructs fixed argv, enforces scope before execution, parses a checked-in fixture, limits output, stores raw output as evidence, and returns normalized facts. Add one failing parser/contract test before each adapter.

- [ ] **Step 6: Run the inventory and family gate**

```powershell
python -m pytest tests/execution/test_kali_tool_inventory.py tests/execution/test_operator_families.py tests/execution/test_controlled_tool_adapters.py -q
python -m pytest tests/orchestration tests/flow/test_flow_stage6_integration.py -q
python -m pytest -q
```

Expected: all commands exit 0; the default policy still enables no real capability.

- [ ] **Step 7: Commit bounded family waves only when explicitly authorized**

Use one commit per independently accepted family, for example:

```powershell
git commit -m "feat: add controlled tls and dns operator family"
```

---

### Task 4: Add Opaque Secret Grants And Centralized Egress Policy

**Files:**
- Create: `agent_core/governance/secret_broker.py`
- Create: `tool_library/network_policy.py`
- Create: `knowledge_base/policies/egress_policy.yaml`
- Create: `tests/governance/test_secret_and_egress_policy.py`
- Modify: `tool_library/backends/docker_engine.py`
- Modify: `tool_library/backends/browser_service.py`
- Modify: `tool_library/backends/search_service.py`
- Modify: `agent_core/flow/events.py`

**Interfaces:**
- Produces: `SecretRef`, `SecretGrant`, `SecretBroker.issue(...)`, `SecretBroker.resolve_for_job(...)`, `EgressRequest`, and `EgressDecision`.
- Secret grants bind to Flow, Task, Action, backend, permitted field, and expiry; only the selected backend can resolve plaintext.
- Egress policy checks the requested hostname/URL before resolution, every resolved address, the connected peer, and every redirect.

- [ ] **Step 1: Write failing secret and egress tests**

Cover expiry, wrong Flow/Task/Action/backend, replay, redaction, private/link-local/loopback destinations, DNS rebinding, redirect escape, proxy bypass, and allowed owned fixtures.

- [ ] **Step 2: Run the focused suite and confirm RED**

```powershell
python -m pytest tests/governance/test_secret_and_egress_policy.py -q
```

Expected: failure because the broker and central network policy do not exist.

- [ ] **Step 3: Implement opaque backend-bound grants**

Represent downstream values as `SecretRef(ref_id: str)` only. Persist no plaintext in Flow state, jobs, events, Blackboard, evidence previews, or reports. Make `resolve_for_job(...)` require exact identity match and atomically consume one-time grants.

- [ ] **Step 4: Apply one egress decision path to every network backend**

Docker, browser, and search backends must consume the same `EgressDecision`; local policy denies RFC1918, loopback, link-local, multicast, metadata endpoints, out-of-scope targets, and redirect escapes unless an exact capability rule permits them.

- [ ] **Step 5: Verify serialization contains no test secret**

```powershell
python -m pytest tests/governance/test_secret_and_egress_policy.py tests/execution/test_browser_service_backend.py tests/execution/test_search_provider_adapters.py -q
python -m pytest tests/flow/test_flow_events.py tests/flow/test_flow_safety_boundary.py -q
```

Expected: all commands exit 0 and serialized Flow/event fixtures contain none of the seeded plaintext markers.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add agent_core/governance/secret_broker.py tool_library/network_policy.py knowledge_base/policies/egress_policy.yaml tool_library/backends/docker_engine.py tool_library/backends/browser_service.py tool_library/backends/search_service.py agent_core/flow/events.py tests/governance/test_secret_and_egress_policy.py
git commit -m "feat: govern secrets and backend egress"
```

---

### Task 5: Persist Tool Calls And Publish Redacted Audit Events

**Files:**
- Create: `agent_core/execution/tool_call_store.py`
- Create: `agent_core/execution/events.py`
- Create: `tests/execution/test_tool_execution_events.py`
- Modify: `agent_core/flow/events.py`
- Modify: `agent_core/flow/observers.py`
- Modify: `agent_core/flow/store.py`
- Modify: `agent_core/execution/job_store.py`
- Modify: `agent_core/execution/job_worker.py`

**Interfaces:**
- Produces: persisted `tool.queued`, `tool.started`, `tool.output_available`, `tool.completed`, `tool.failed`, `tool.cancelled`, and `tool.rejected` events.
- Event identity is `(flow_id, task_id, action_id, tool_call_id, transition)` and is idempotent across retry and restart.
- Payloads contain status, parser summary, evidence refs, lease/fencing/truth metadata, and redacted policy decisions; they never contain raw output, secrets, or commands.

- [ ] **Step 1: Write failing event-order and replay tests**

Cover legal transition order, duplicate suppression, transaction rollback, restart replay, job retry, cancellation, redaction, and observer non-interference.

- [ ] **Step 2: Run the focused suite and confirm RED**

```powershell
python -m pytest tests/execution/test_tool_execution_events.py -q
```

Expected: failure because the tool-call store and event projector do not exist.

- [ ] **Step 3: Add the SQLite tool-call state machine**

Use WAL, `BEGIN IMMEDIATE`, compare-and-swap transitions, and a unique idempotency key. Commit the tool-call transition and its Flow event in one transaction boundary; a failed transaction publishes neither.

- [ ] **Step 4: Project events without changing runtime decisions**

Make the observer receive immutable summaries after controlled runtime decisions. Evidence availability is a separate event from Blackboard fact updates.

- [ ] **Step 5: Run event and recovery regression**

```powershell
python -m pytest tests/execution/test_tool_execution_events.py tests/execution/test_execution_jobs.py -q
python -m pytest tests/flow/test_flow_events.py tests/flow/test_flow_observers.py tests/flow/test_flow_recovery.py -q
python -m pytest -q
```

Expected: all commands exit 0 and event sequence replay is deterministic after restart.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add agent_core/execution/tool_call_store.py agent_core/execution/events.py agent_core/flow/events.py agent_core/flow/observers.py agent_core/flow/store.py agent_core/execution/job_store.py agent_core/execution/job_worker.py tests/execution/test_tool_execution_events.py
git commit -m "feat: persist tool calls and audit events"
```

---

### Task 6: Add One-Shot High-Risk And Bounded Interactive Jobs

**Files:**
- Create: `tool_library/backends/isolated_job.py`
- Create: `tool_library/adapters/high_risk.py`
- Create: `knowledge_base/policies/high_risk_execution.yaml`
- Create: `tests/execution/test_high_risk_execution.py`
- Modify: `agent_core/governance/policy.py`
- Modify: `agent_core/agents/leased_execution_agent.py`
- Modify: `agent_core/execution/job_store.py`
- Modify: `agent_core/execution/job_worker.py`

**Interfaces:**
- Consumes: Task 2 image approval, Task 4 secret/egress decisions, Task 5 persisted tool-call events, and existing Action leases/fencing.
- Produces: one-shot containers for finite approved credential checks or exploit validations; no reusable sandbox, general PTY, listener shell, or open-ended framework session.
- Execution requires immutable parameters, current approval at the current truth version, exclusive resource lease, current fencing token, authorized target, short-lived secret grant, and explicit egress decision.

- [ ] **Step 1: Write failing denial and cleanup tests**

Cover missing/stale approval, changed truth, lost lease, stale fence, unauthorized target, disallowed payload, concurrency conflict, expired secret, denied egress, timeout, Flow stop, and worker crash. Assert no process or container survives cancellation.

- [ ] **Step 2: Run the focused suite and confirm RED**

```powershell
python -m pytest tests/execution/test_high_risk_execution.py -q
```

Expected: failure because the isolated backend and adapter do not exist.

- [ ] **Step 3: Implement one-shot execution with evidence-only output**

Create a new immutable container identity per job, pass only typed adapter-owned argv, use a read-only root filesystem with a bounded scratch volume, apply exact egress, drop capabilities, and destroy the container on every terminal path. Store raw streams before parsing and expose only evidence references plus structured results.

- [ ] **Step 4: Model interactive tools as finite operations**

Expose named typed operations with maximum duration, maximum turns, fixed parser, and explicit terminal state. Do not expose general stdin/PTY forwarding or a raw command prompt.

- [ ] **Step 5: Run governance and cancellation regression**

```powershell
python -m pytest tests/execution/test_high_risk_execution.py tests/execution/test_execution_jobs.py -q
python -m pytest tests/governance tests/flow/test_flow_worker.py tests/flow/test_flow_recovery.py -q
```

Expected: all commands exit 0; high-risk policy remains disabled.

- [ ] **Step 6: Commit only when explicitly authorized**

```powershell
git add tool_library/backends/isolated_job.py tool_library/adapters/high_risk.py knowledge_base/policies/high_risk_execution.yaml agent_core/governance/policy.py agent_core/agents/leased_execution_agent.py agent_core/execution/job_store.py agent_core/execution/job_worker.py tests/execution/test_high_risk_execution.py
git commit -m "feat: add governed isolated execution jobs"
```

---

### Task 7: Live Acceptance, Failure Injection, And Staged Rollout

**Files:**
- Create: `tests/live/test_docker_tool_smoke.py`
- Create: `tests/live/test_browser_search_smoke.py`
- Create: `tests/live/test_job_cancellation.py`
- Create: `tests/live/test_high_risk_denials.py`
- Create: `docs/开发文档/tool_migration_acceptance_matrix.md`
- Modify: `pytest.ini`
- Modify: `knowledge_base/policies/execution_policy.yaml`
- Modify: `README.md`
- Modify: `PROGRESS.md`
- Modify: `docs/superpowers/plans/2026-07-31-pentagi-full-tool-migration-roadmap.md`

**Interfaces:**
- Produces: an acceptance row per capability with `cataloged`, `implemented`, `fake_tested`, `live_tested`, `production_enabled`, immutable image identity, policy owner, rollback owner, and residual risk.
- A capability can be enabled only when its row has complete scope, approval, cancellation, evidence, audit, image, and live-test evidence.

- [ ] **Step 1: Register explicit live-test markers**

Add `docker_live`, `provider_live`, and `failure_injection` markers to `pytest.ini`. Collection must work without Docker or external credentials; marked tests skip with an exact prerequisite reason rather than fail import or collection.

- [ ] **Step 2: Add ordinary Flow Docker smoke tests**

Exercise `file`, `strings`, `nmap`, artifact upload/download, sandbox reuse for one Flow, isolation between Flows, non-root execution, no host mount, and evidence capture against the approved immutable image.

- [ ] **Step 3: Add controlled service live tests**

Use owned HTTP fixtures for browser behavior and explicitly configured provider sandboxes for search. Verify secret redaction, redirect revalidation, result limits, evidence persistence, and no silent provider fallback.

- [ ] **Step 4: Add failure injection**

Inject container death, daemon restart, process timeout, output overflow, worker crash, SQLite contention, lease expiry, stale fence, Flow stop, and network denial. Verify recovery, evidence integrity, one Blackboard commit, and no surviving background process.

- [ ] **Step 5: Build the acceptance matrix and enable in waves**

Enable only complete rows, in this order: native Flow tools, read-only CLI, browser/search, memory reads, controlled writes, long jobs, then individually approved high-risk jobs. Keep `terminal` prohibited permanently.

- [ ] **Step 6: Run the release gate from a clean environment**

```powershell
python -m pytest -q
python -m compileall -q agent_core tool_library tests
python -m pytest -m docker_live -q
python -m pytest -m provider_live -q
python -m pytest -m failure_injection -q
python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml --manifest docker/tools/image-policy.json
git diff --check
```

Expected: every required command exits 0. Skipped live tests do not satisfy this gate; prerequisites must be configured and the selected live tests must execute.

- [ ] **Step 7: Reconcile documentation and roadmap status**

Update `README.md`, `PROGRESS.md`, the acceptance matrix, and Tasks 13-18 checkboxes with exact commands, pass counts, approved image identity, enabled capability list, rollback owner, and remaining risks. Do not rewrite the preserved historical gap report.

- [ ] **Step 8: Commit only when explicitly authorized**

```powershell
git add tests/live pytest.ini knowledge_base/policies/execution_policy.yaml docs/开发文档/tool_migration_acceptance_matrix.md docs/superpowers/plans/2026-07-31-pentagi-full-tool-migration-roadmap.md README.md PROGRESS.md
git commit -m "test: certify staged PentAGI tool rollout"
```

---

## Completion Gate

- [x] The Task 13A/Task 17 prerequisite is live-tested, not only fake-engine tested.
- [ ] The production image uses an approved repository digest; any local image ID is explicitly development-only.
- [x] Exact package versions, SBOM, image inspection, and policy all agree.
- [ ] Every discovered executable has exactly one tested disposition.
- [ ] Every controlled executable has a typed adapter, parser fixture, scope rule, output limit, and risk class.
- [ ] Secrets never appear in serialized state, jobs, events, Blackboard, evidence previews, or reports.
- [ ] Network access uses one DNS/redirect-safe egress policy across Docker, browser, and search backends.
- [ ] Tool-call events are durable, ordered, idempotent, redacted, and replayable after restart.
- [ ] High-risk jobs are one-shot, approved, fenced, cancellable, and disabled by default.
- [ ] Raw terminal, arbitrary command, arbitrary executable/argv, raw SQL, and raw Cypher paths remain absent.
- [ ] Full regression, compile checks, image verification, live Docker tests, provider tests, and failure injection pass.
- [ ] The acceptance matrix records production enablement and rollback ownership per capability.

## Self-Review Result

- Spec coverage: Tasks 13-18 from the existing migration roadmap are covered; the current Task 13A/Task 17 prerequisite is made explicit as Task 1.
- Dependency order: image -> inventory -> secrets/egress -> audit -> high-risk -> rollout; no high-risk task depends on unfinished governance or observability.
- Type consistency: immutable image identity, secret grant, egress decision, tool-call event, and isolated job contracts are introduced before downstream consumers.
- Scope split: each task ends with an independently testable disabled-by-default deliverable; low-risk Operator families are committed in separate waves.
