# Next Development Roadmap

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move XuanJiPT from the currently accepted test-only low-risk Flow to a cleanly checkpointed, repeatable preproduction profile without broadening target scope or enabling production/high-risk execution.

**Architecture:** Keep the durable Flow runtime, scoped planner boundary, Evidence store, SecretBroker, centralized egress policy, and Docker job runtime as the canonical path. Finish work in independent gates: repository/image hygiene, deterministic Wave 2 acceptance, natural-language CLI acceptance, then optional external-service sandboxes and release governance. Each gate must be independently testable and must leave the checked-in defaults fail-closed.

**Tech Stack:** Python 3.11, pytest, SQLite/WAL, LangGraph Flow runtime, Docker SDK, pinned non-root Kali image, YAML policy/catalog files, and the existing `agent_core`/`tool_library` package boundaries.

## Global Constraints

- The only authorized live network target is exactly `192.168.240.128`.
- No CIDR expansion, neighbor discovery, second target, credentials, exploit, writes, listeners, shell, arbitrary commands, or production enablement.
- Checked-in execution, egress, container, Agent, Browser/Search, and high-risk policies remain disabled or fixture-only.
- Raw tool/provider streams remain owned Evidence; Flow state, Blackboard, reports, and durable events contain bounded structured facts and opaque Evidence references only.
- Every network request passes the centralized fail-closed egress decision; every terminal path releases leases and removes managed sandboxes/volumes.
- Live tests require explicit prerequisites and acknowledgement; a skip is not acceptance evidence.
- Preserve unrelated worktree changes. Do not reset, checkout, or broadly delete files.

## Current Boundary

- Completed and verified: durable natural-language Flow runtime, scoped planning/replanning contracts, SecretBroker and egress governance, ordered redacted tool-call events, denial-first high-risk policy, local-fake recovery matrix, low-risk Docker adapters, and the preproduction acceptance matrix.
- Pending: any external Browser/Search/Provider sandbox evidence, low-risk Operator family expansion, and production release prerequisites. Repository-scoped image cleanup, the deterministic Wave 2 real-host replan, and the real natural-language CLI evidence are complete; host BuildKit cache maintenance remains outside the repository command.
- The current tree has a large uncommitted change set. Task 0 below is a required checkpoint before adding more implementation changes.

---

### Task 0: Reconcile The Working Tree And Progress Records

**Priority:** P0, no feature code.

**Files:**
- Modify: `PROGRESS.md` (top dated checkpoint and stale task checkboxes only)
- Modify: `README.md` (current test count and boundary wording only)
- Test: no new tests

**Interfaces:**
- Consumes: current `git status`, test output, readiness output, and existing acceptance matrix.
- Produces: a reproducible baseline record that distinguishes implemented local gates from unexecuted live gates.

- [ ] **Step 1: Capture the baseline without modifying code**

Run:

```text
git status --short --branch
python -m pytest -q
python -m compileall -q agent_core tool_library tests scripts
git diff --check
python scripts/verify_preproduction_readiness.py --require-ready
```

Expected: `475 passed, 7 skipped`, compileall exit 0, diff check exit 0 apart from line-ending warnings, and JSON fields `valid=true` and `full_flow_execution_ready=true`.

- [ ] **Step 2: Reconcile the documents**

Update only the top of `PROGRESS.md` and the Current Status section of `README.md` so they record the measured counts and explicitly label the following as pending: real CLI live acceptance, Wave 2 live replan, external provider/browser/search traffic, image cleanup, and production release approval. Do not mark historical Task A-H checkboxes complete without evidence.

- [ ] **Step 3: Review the diff boundary**

Use `git diff --stat` and `git status --short` to group the existing 94 worktree entries into runtime, policy, tests, generated evidence, and documentation. Do not stage or revert changes in this task.

- [ ] **Step 4: Verify the documentation-only checkpoint**

Run the baseline commands again and confirm that only the intended progress/README text changed. Record the final counts in the new dated checkpoint.

**Exit gate:** The repository has one authoritative status snapshot, and later tasks can be reviewed against a known test count.

---

### Task 1: Bound Local Docker Image And Cache Growth

**Priority:** P0, safe local implementation.

**Files:**
- Modify: `tool_library/tool_image_release.py`
- Modify: `scripts/manage_tool_image.py`
- Modify: `docs/开发文档/tool_image_operations.md`
- Test: `tests/execution/test_kali_tool_image_release.py`

**Interfaces:**
- Consumes: image manifest, reproducibility record, current Docker image references, and evidence-bound image refs.
- Produces: `plan_local_image_cleanup(manifest_path, reproducibility_path, image_refs) -> CleanupPlan` and `apply_local_image_cleanup(plan, apply, runner=None) -> CleanupResult`.
- CLI: `python scripts/manage_tool_image.py cleanup-local --manifest <path> --reproducibility <path> [--apply]`.

- [ ] **Step 1: Add RED tests for the cleanup plan**

Cover protection of the manifest digest, Kali base digest, both reproducibility tags, the canonical development tag, and evidence-bound refs. Cover same-repository filtering, stable temporary tags, duplicate image IDs, and refusal to select unrelated repositories.

- [ ] **Step 2: Add RED tests for dry-run and destructive boundaries**

Assert that dry-run returns a JSON plan and makes no `docker image rm` call. Assert that `--apply` is the only path allowed to remove candidates and that the command never invokes `docker image prune`, `docker system prune`, or builder-cache deletion.

- [ ] **Step 3: Implement the minimal cleanup planner and CLI**

Use fixed reproducibility tags `xuanjipt-tools:kali-repro-a` and `xuanjipt-tools:kali-repro-b`. Enumerate only same-repository tags, preserve every protected digest/ref, and publish `xuanjipt-tools:kali-dev` only after the two reproducibility digests match.

- [ ] **Step 4: Run the focused gate**

Run:

```text
python -m pytest tests/execution/test_kali_tool_image_release.py -q
python scripts/manage_tool_image.py cleanup-local --manifest docker/tools/image-policy.json --reproducibility outputs/tool-image/kali-local-reproducibility.json
git diff --check
```

Expected: focused tests pass, dry-run reports candidates without deleting anything, and diff check passes.

**Exit gate:** Image cleanup is repository-scoped, dry-run by default, and demonstrably cannot delete the current manifest/base/evidence image.

---

### Task 2: Execute And Record The Deterministic Wave 2 Replan

**Priority:** P0, live evidence only after explicit authorization.

**Files:**
- Modify only if a test exposes a gap: `agent_core/agents/replan_agent.py`, `agent_core/dag_patch_validator.py`, `agent_core/orchestration/stage3_runtime_loop.py`, `agent_core/orchestration/stage6_runtime.py`
- Test: `tests/orchestration/test_deterministic_replan.py`, `tests/live/test_agent_planning_flow.py`
- Evidence record: a new database such as `outputs/live-real-replan-flow.sqlite`; do not overwrite the Wave 1 database
- Modify: `PROGRESS.md` after evidence inspection

**Interfaces:**
- Planner: `build_single_host_nmap_replan_stage1_plan(request) -> dict[str, Any]`.
- Replanner: `ReplanAgent(*, supported_tool_ids: Iterable[str] | None = None).run(state) -> result`.
- Scope: every `target`, `host`, `url`, and nested `inputs` value must be checked against the persisted authorized scope before review, lease, adapter, Docker, or network work.

- [ ] **Step 1: Re-run the non-live Wave 2 contract**

Run:

```text
python -m pytest tests/orchestration/test_deterministic_replan.py tests/flow/test_flow_stage6_integration.py tests/flow/test_flow_safety_boundary.py -q
```

Expected: all selected tests pass, including no-service pruning, disabled-tool pruning, duplicate-delta suppression, multi-TLS selection, and out-of-scope patch rejection.

- [x] **Step 2: Confirm the VM prerequisite**

The operator has confirmed that the authorized VM is powered on. Do not spend a separate test step rechecking guest power state. Before any network action, still require the Docker daemon, exact target/acknowledgement values both equal to `192.168.240.128`, the test-only Nmap policy, and the separate Agent endpoint configuration required by the live harness. If a live probe itself reports the VM unavailable, stop and wait; do not retry another target.

- [ ] **Step 3: Run one isolated Wave 2 Flow**

Use planner `single_host_nmap_replan` and a fresh output database. Assert one exact target, a replan proposal, every follow-up either applied or explicitly pruned, terminal Flow/Task state, released leases, and zero managed containers/volumes.

- [ ] **Step 4: Inspect persisted boundaries without rescanning**

Verify that raw Nmap XML exists only in encrypted Evidence, reports contain the original goal/scope plus structured facts, no persisted IPv4 differs from `192.168.240.128`, and no duplicate terminal tool transition exists.

- [ ] **Step 5: Record the evidence**

Add Flow/Task IDs, applied/pruned Actions, Evidence references, exact test command/output, and unsupported tools to the top of `PROGRESS.md`. Never record API keys or raw streams.

**Exit gate:** Wave 2 is accepted for one exact host, or the run is cleanly skipped/stopped with a documented prerequisite reason.

---

### Task 3: Execute The Real Natural-Language CLI Acceptance

**Priority:** P0, live evidence only after explicit authorization.

**Files:**
- Test: `tests/live/test_agent_natural_language_cli_flow.py`
- Modify: `README.md`, `docs/开发文档/tool_migration_acceptance_matrix.md`, `PROGRESS.md` after the run
- Runtime code should change only if the acceptance test exposes a concrete contract failure in `agent_core/flow/cli.py` or `agent_core/flow/service.py`.

**Interfaces:**
- CLI: `python -m agent_core.flow_cli create --input ... --scope 192.168.240.128 --execution-policy ... --agent-policy ... --agent-secret-env ... --planner single_host_nmap_replan --db ...`.
- Required live configuration: separately supplied HTTPS Agent endpoint, expected peer, SecretBroker source environment variable, test-only Docker policy, and exact VM acknowledgement.

- [ ] **Step 1: Run the prerequisite-free boundary**

Run the focused CLI/live selection with prerequisites absent and verify it collects and skips cleanly rather than failing at import or collection.

- [ ] **Step 2: Run the acknowledged real CLI Flow**

Invoke the actual `create` path with a fresh SQLite database. Do not use the checked-in fixture endpoint as a production-like endpoint and do not persist the plaintext secret.

- [ ] **Step 3: Assert the durable result**

Check ordered events, terminal Flow/Task status, report, Evidence-only raw output, exact scope, empty leases, no pending approvals/questions, and zero managed sandboxes.

- [ ] **Step 4: Update the handoff**

Only after a successful run, add the bounded CLI evidence to the acceptance matrix and README. A skip remains a pending live gate.

**Exit gate:** The user-facing natural-language entry is proven end to end under the same safety boundary as the lower-level Flow test.

---

### Task 4: Add Controlled Browser/Search/Provider Sandbox Evidence

**Priority:** P1, depends on the existing SecretBroker and egress tests.

**Files:**
- Modify: `pytest.ini` (only marker/collection behavior if needed)
- Create: `tests/live/test_agent_provider_smoke.py`, `tests/live/test_browser_search_smoke.py`
- Create: test-only policies/fixtures below `tests/fixtures/`
- Modify: `tool_library/backends/browser_service.py`, `tool_library/backends/search_service.py`, `agent_core/agent_backend.py` only when a focused contract test fails

**Interfaces:**
- Every live test requires explicit endpoint/provider/model/secret/acknowledgement inputs.
- Browser redirect and peer checks reuse `NetworkPolicy.decide`.
- Provider/Search credentials are resolved as opaque `secret://` references and are absent from events, exceptions, reports, and logs.

- [ ] **Step 1: Add local fixture tests first**

Cover bounded responses, redirect escape, DNS/peer mismatch, proxy bypass, timeout/cancellation, secret redaction, and no implicit provider fallback.

- [ ] **Step 2: Add opt-in live tests with precise skip reasons**

Register/use `provider_live`; missing prerequisites must skip at test time. External Browser/Search/provider traffic must remain prohibited unless a separately approved sandbox is supplied.

- [ ] **Step 3: Run the focused and full suites**

Run the new live marker, the related governance/backend tests, then `python -m pytest -q`. A skipped live test is not acceptance evidence.

**Exit gate:** External service traffic is either proven inside an explicitly bounded sandbox or remains clearly fixture-only.

---

### Task 5: Expand Low-Risk Operator Coverage

**Priority:** P1, only after Tasks 1-4 remain green.

**Files:**
- Modify: `knowledge_base/operators/atomic_actions.yaml`, `knowledge_base/operators/operator_workflows.yaml`, `knowledge_base/tools/operator_family_mapping.yaml`
- Modify/create adapters under `tool_library/adapters/` for one bounded family at a time
- Test: corresponding `tests/execution/` and `tests/flow/` contract tests
- Modify: acceptance matrix after each family

**Interfaces:**
- Each Operator exposes typed inputs/outputs and maps raw streams to bounded structured facts plus Evidence references.
- No adapter may introduce raw shell, arbitrary argv, credentials, exploit, listener, or unscoped network access.

- [ ] **Step 1: Select one family from the inventory**

Choose the next low-risk family only when its tool image executable, policy row, adapter contract, and rollback behavior are all known.

- [ ] **Step 2: Write contract and denial tests before the adapter**

Cover exact scope, bounded output, Evidence ownership, disabled-policy behavior, timeout/cancellation, and cleanup.

- [ ] **Step 3: Implement one typed adapter and register it**

Keep the Operator semantic; Atomic Actions remain internal execution details.

- [ ] **Step 4: Run focused tests and refresh the capability row**

Do not batch multiple new families into one acceptance change.

**Exit gate:** Each new low-risk family is independently accepted or explicitly left disabled.

---

### Task 6: Production Release Gate (Governance, Not Runtime Broadening)

**Priority:** P2, depends on all desired preproduction capabilities being accepted.

**Files:**
- Modify: `docs/开发文档/tool_migration_acceptance_matrix.md` and YAML source
- Modify: image/release manifests under `docker/` and `knowledge_base/tools/`
- Add release evidence and rollback documentation under `docs/开发文档/`

**Interfaces:**
- Every capability row must include implementation status, tests, live evidence, exact scope, policy owner, rollback owner, image identity, production flag, and residual risk.
- `production_enabled` remains `false` until every blocker is resolved and independently verified.

- [ ] **Step 1: Obtain final image release approval and signature evidence**
- [ ] **Step 2: Resolve or formally except the `1 High, 1 Medium` vulnerability findings**
- [ ] **Step 3: Name release and rollback owners and publish a complete rollback bundle**
- [ ] **Step 4: Run the readiness verifier and review the matrix**

Expected: the matrix is internally consistent. The verifier passing alone does not authorize production; the release decision must explicitly record the owner approvals and rollback evidence.

**Exit gate:** Production remains disabled unless the governance evidence is complete; no task in this roadmap authorizes enabling high-risk capabilities.

---

## Recommended Order

1. Task 0: reconcile and checkpoint the current dirty tree.
2. Task 1: implement image/cache cleanup with dry-run evidence.
3. Task 2: run the deterministic Wave 2 real-host acceptance.
4. Task 3: run the real natural-language CLI acceptance.
5. Task 4: decide whether bounded external-service sandboxes are needed; keep fixture-only otherwise.
6. Task 5: expand low-risk Operators one family per acceptance cycle.
7. Task 6: close release governance; keep production disabled until all blockers are evidenced.

## Self-Review

- Scope coverage: image hygiene, Wave 2 replan, CLI boundary, external-service boundary, low-risk expansion, and production governance each have an independent task and exit gate.
- Dependency coverage: Tasks 2-4 depend on the existing SecretBroker/egress/audit contracts; Task 5 waits for those gates; Task 6 is last.
- No task authorizes a second target, production enablement, high-risk execution, or destructive image cleanup without an explicit `--apply` path.
