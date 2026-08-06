# Real System Preflight Development Plan

> For agentic workers: use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Finish the development and evidence gates required before one explicitly authorized complete real-system Flow execution.

**Architecture:** FlowService, FlowStore, FlowWorker, Stage6Runtime, and Stage3RuntimeLoop remain the canonical runtime. Typed adapters and policy-selected backends own execution. Raw streams remain encrypted Evidence; Blackboard, reports, and durable events contain bounded facts and references. The complete real-system run is outside this plan.

**Tech Stack:** Python 3.11, pytest, SQLite/WAL, LangGraph Stage 6, Docker SDK, httpx, YAML policy/catalog files, and the pinned non-root Kali image.

## Global Constraints

- The only authorized live network target is exactly 192.168.240.128 on the owned VMware host-only network.
- Checked-in execution stays disabled: container.enabled=false, real_execution.real_adapters_enabled=false, and no backend or capability enabled.
- No task authorizes a commit, production rollout, external provider call, credential action, exploit, CIDR expansion, peer discovery, raw terminal, or arbitrary command.
- Raw tool/provider output is Evidence only, never Flow state, Blackboard, reports, or audit payloads.
- Network backends fail closed for out-of-scope, dangerous address classes, DNS rebinding, redirect escape, proxy bypass, and missing identity.
- Every terminal path releases leases and removes managed containers and volumes; cleanup is idempotent.
- Opt-in live tests skip with an exact prerequisite reason; a skip is not evidence.
- Preserve existing worktree changes. Do not reset, checkout, or broadly delete files.

## Dependency Order

Task 0 baseline -> Task 1 image cleanup -> Task 2 planning boundary -> Task 3 secrets/egress -> Task 4 durable audit -> Task 5 service smoke -> Task 6 high-risk denial -> Task 7 recovery faults -> Task 8 matrix and handoff.

---

### Task 0: Reconcile The Baseline

**Files:** Read PROGRESS.md, README.md, docs/开发文档/flow_runtime_architecture.md, docs/开发文档/flow_event_contract.md. Modify only the dated top of PROGRESS.md.

- [ ] Run git status --short, python -m pytest -q, python -m compileall -q agent_core tool_library tests scripts, git diff --check, and scripts/verify_tool_image.py with the checked-in policy.
- [ ] Record measured counts and reconcile the README 415-passed/6-skipped versus PROGRESS 408-passed discrepancy without changing implementation.
- [ ] Re-run after the documentation-only update. No implementation task starts until reproducible.

### Task 1: Bound Local Docker Image And Cache Growth

**Files:** Modify tool_library/tool_image_release.py, scripts/manage_tool_image.py, tests/execution/test_kali_tool_image_release.py, docs/开发文档/tool_image_operations.md.

**Interfaces:** plan_local_image_cleanup(manifest_path, reproducibility_path, image_refs) -> CleanupPlan; apply_local_image_cleanup(plan, apply, runner=None) -> CleanupResult; cleanup-local CLI, dry-run by default, explicit --apply for deletion.

- [ ] Add RED tests for manifest/base/evidence protection, same-repository filtering, stable temporary tags, dry-run JSON, and canonical-tag refusal.
- [ ] Protect manifest digest, Kali base digest, both reproducibility tags, canonical development tag, and evidence-bound refs. Enumerate same-repository tags only; execute only docker image rm candidates; never prune image or builder cache.
- [ ] Use fixed xuanjipt-tools:kali-repro-a and xuanjipt-tools:kali-repro-b; publish xuanjipt-tools:kali-dev only after equal digests.
- [ ] Verify focused image tests, cleanup-local dry-run, docker image ls, docker system df, and git diff --check. Expected: no deletion.

### Task 2: Close Scope-Safe Agent Planning And Replanning

**Files:** Modify agent_core/flow/input.py, agent_core/flow/cli.py, agent_core/agent_backend.py, agent_core/agents/replan_agent.py, agent_core/dag_patch_validator.py, agent_core/orchestration/stage6_runtime.py, and existing planning tests/live harness.

**Interfaces:** Keep AgentIntentAnalyzer.analyze(raw_text) compatible; add analyze_with_context(raw_text, flow_id, task_id, action_id). ReplanAgent consumes only open_ports and service_fingerprints. Patch validation covers target, host, url, and nested inputs.

- [ ] Add RED cases for empty/malformed Agent JSON and a response proposing 192.168.240.129 while scope is 192.168.240.128. Assert pending scope question, no Task plan, and no runtime call.
- [ ] Use a fresh identity-bound Agent session; keep keys/raw replies out of errors; retain one-argument test doubles.
- [ ] Revalidate every patch before reviewer, lease, adapter, Docker, or network work. Prune unsupported curl/openssl with explicit reasons.
- [ ] Extend deterministic tests for duplicate deltas, no services, disabled tools, multiple TLS ports, nested out-of-scope inputs, and second invocation with replan_skipped=true.
- [ ] Verify flow/orchestration tests, existing live-marked test without external provider traffic, compileall, and git diff --check.

### Task 3: Opaque Secret Grants And One Central Egress Decision

**Files:** Create agent_core/governance/secret_broker.py, tool_library/network_policy.py, knowledge_base/policies/egress_policy.yaml, tests/governance/test_secret_and_egress_policy.py. Modify Agent, Flow input/events, Docker, Browser, Search backends and policies.

**Interfaces:** SecretRef(ref_id); SecretBroker.issue(value, exact Flow/Task/Action/backend/field, ttl_seconds, one_shot) -> SecretGrant; SecretBroker.resolve_for_job(ref, exact identity) -> SecretLease; EgressRequest; EgressDecision; NetworkPolicy.decide.

- [ ] Add RED tests for expiry, identity mismatch, replay, redaction, loopback/link-local/metadata/multicast denial, DNS rebinding, redirect escape, proxy bypass, missing scope, and the exact owned-host exception.
- [ ] Keep plaintext in a locked process-local map only. Persist secret:// references, consume one-shot grants atomically, and redact every representation/error path.
- [ ] Normalize authority, resolve twice, reject changed/disallowed answers, require exact scope or allow-list, require peer equality, and disable environment proxies.
- [ ] Integrate before every Browser request/redirect, selected Search provider, Agent key resolution, and Docker network action. Change search fixtures to secret://search/<provider>/api_key. Keep defaults disabled.
- [ ] Verify governance, Browser, Search, Flow event, safety, and full regression suites. Seeded secret must be absent from all serialized state and denied requests reach no transport.

### Task 4: Durable Ordered Redacted Tool-Call Events

**Files:** Create agent_core/execution/tool_call_store.py, agent_core/execution/events.py, tests/execution/test_tool_execution_events.py. Modify FlowStore, FlowEvent, observers, job store/worker, and job backend.

**Interfaces:** ToolCallStore.transition(active UnitOfWork, Flow/Task/Action/tool_call identity, next_status, truth/lease/fence, bounded summary, evidence refs) -> ToolCallRecord; replay(flow_id, after_sequence) -> records. Legal order: queued -> started -> output_available -> completed/failed/cancelled.

- [ ] Add RED tests for ordering, duplicate suppression, illegal transitions, rollback, restart replay, retry, cancellation, redaction, and observer non-interference. Reject raw_stdout, argv, command, and secrets.
- [ ] Set FlowStore schema version 2 and add tool_calls/tool_call_transitions with unique identity flow/task/action/tool-call/status; migrate version 1.
- [ ] Write each tool transition and Flow event in one UnitOfWork; duplicate returns current record and no event; rollback publishes neither.
- [ ] Give PersistedJobBackend a stable tool_call_id. JobWorker records queued, started, output_available, and one terminal transition. Source tool events durably.
- [ ] Verify tool/job/Flow store/event/observer/recovery suites and full regression. Expected: deterministic replay and no event on rollback.

### Task 5: Controlled Provider, Browser, And Search Coverage

**Files:** Modify pytest.ini and service/Agent backends. Create tests/live/test_agent_provider_smoke.py, tests/live/test_browser_search_smoke.py, tests/fixtures/policies/provider_live.yaml, tests/fixtures/policies/browser_search_live.yaml, tests/fixtures/http/.

- [ ] Register provider_live and failure_injection. Missing endpoint/provider/model/SecretRef/acknowledgement skips precisely and never fails collection.
- [ ] Add httpx fixtures for safe and redirect-escape Browser paths, Search caps/URL sanitization/one-provider/no-fallback, Evidence ownership, timeout, cancellation, and secret redaction.
- [ ] Require explicit Agent endpoint/model/provider/SecretRef; denied egress returns agent_egress_denied before transport; no default endpoint or environment proxy.
- [ ] Verify deterministic service suites and pytest collection. Real provider traffic is a later authorized gate.

### Task 6: One-Shot High-Risk Governance, Denial First

**Files:** Create tool_library/backends/isolated_job.py, tool_library/adapters/high_risk.py, knowledge_base/policies/high_risk_execution.yaml, tests/execution/test_high_risk_execution.py. Modify agent_core/governance/policy.py, agent_core/agents/leased_execution_agent.py, agent_core/execution/job_store.py, agent_core/execution/job_worker.py.

- [ ] Add denial tests for approval/truth/lease/fence mismatch, unauthorized target, arbitrary executable/argv, PTY/stdin, expired secret, denied egress, concurrency, timeout, Flow stop, worker crash, and output overflow. Assert no resource survives.
- [ ] Keep enabled=false, capabilities empty, current approval/truth/fence/exclusive lease required, one_shot=true, allow_pty=false, allow_shell=false, and finite limits.
- [ ] Accept only adapter-owned immutable argv, fresh labeled non-root read-only containers, dropped capabilities, bounded scratch, exact scope, and current identity. Reject shell/listener/host-mount/open-ended work before Docker creation. Clean in finally.
- [ ] Verify governance, jobs, recovery, and full regression. Expected: denial/cleanup passes and no credential or exploit capability enabled.

### Task 7: Deterministic Failure Injection And Recovery

**Files:** Modify pytest.ini, agent_core/execution/sandbox_service.py, tool_library/backends/docker_engine.py, agent_core/execution/job_worker.py, tests/execution/test_docker_sandbox_lifecycle.py, tests/execution/test_execution_jobs.py, tests/flow/test_flow_recovery.py. Create tests/live/test_failure_injection.py.

**Interfaces:** FaultPlan names: container_death, daemon_unavailable, worker_crash, sqlite_busy, lease_expired, stale_fence, cancelled, timeout, output_overflow, network_denied. FlowRecovery.recover and ExecutionJobWorker.reconcile are idempotent.

- [ ] Add a parametrized test asserting terminal status, empty active leases, zero managed sandboxes, and one Blackboard commit for each fault.
- [ ] Inject at Docker, worker, SQLite, mutable-clock, and policy boundaries; never use sleeps.
- [ ] Persist one redacted terminal tool transition and one Evidence reference when output exists. Recovery must not duplicate events or delete another Flow sandbox.
- [ ] Verify fault, Docker lifecycle, job, Flow recovery, full regression, compileall, and collection. No live daemon fault runs yet.

### Task 8: Capability Matrix And Preflight Handoff

**Files:** Create docs/开发文档/tool_migration_acceptance_matrix.md. Modify README.md, PROGRESS.md, and only policies needed to preserve disabled defaults.

**Interfaces:** Each row contains tool_id, catalog disposition, adapter, backend, fake/integration/live evidence, scope, approval, cancellation, image digest, policy owner, rollback owner, production_enabled, and residual risk. Readiness requires regression_green, compile_green, image_verified, default_policy_disabled, every_required_row_complete, and no_managed_docker_residue.

- [ ] Record rows for file, strings, nmap, readelf, objdump, openssl, browser, search, Agent/provider intent, persisted jobs, and high-risk denial. Keep production_enabled=false because the image has one High and one Medium finding.
- [ ] Bind rows to exact test paths/counts, image digest sha256:0493fe88319aa33b369d9cd6530b745679069ffdb07e6243ef8b1753ae9a6aa8, Evidence patterns, cleanup query, owners, and residual risks. Never record API keys/raw output.
- [ ] Add a read-only verifier that fails on missing rows, enabled defaults, live claims from skips, missing digest, or missing rollback owner.
- [ ] Run full non-live regression, compileall, image verifier, pytest collection, git diff --check, and Docker container/volume residue queries. Expected: all pass, production_approved=false, and no managed residue.
- [ ] Update PROGRESS.md with exact counts, image/policy identity, matrix path, unresolved risks, and next action: explicit authorization for the separate complete real-system Flow test.

## Excluded Final Test

Outside this plan are the separately authorized complete Flow through Agent/provider intent, Stage 6 planning and constrained replan, lease/HITL, controlled adapters, Evidence, Blackboard, report, restart/recovery, and Docker cleanup; production enablement; real credentials/exploitation; and any target other than 192.168.240.128.

The final test starts only when Task 8 records FULL_FLOW_EXECUTION_READY=true, all prerequisites are present, and the user explicitly authorizes the live run.

## Self-Review

- Tasks 0-8 cover every open item in the 2026-08-05 Ordered Next Development Tasks section.
- Completed low-risk image evidence and deterministic replan code are baselines; remaining work is tests, integrations, live prerequisites, and evidence recording.
- Every task names concrete files, interfaces, tests, commands, and expected outcomes; no placeholder remains.
- SecretRef/SecretGrant precede backend consumers; EgressRequest/EgressDecision precede network integration; ToolCallStore precedes job-worker projection; the matrix consumes prior evidence.
- The complete real-system Flow is excluded and requires separate user authorization.
