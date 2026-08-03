# PentAGI Full Tool Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cover every PentAGI function tool and every executable capability selected from its Kali image with an explicit XuanJiPT disposition, then enable the safe subset through governed, testable backends without exposing LLM-authored raw shell.

**Architecture:** Keep `LeasedExecutionAgent -> OperatorRuntime -> AtomicActionAdapter -> ExecutionBackend -> BlackboardDelta` as the only execution path. Route controlled CLI tools to one reusable Docker sandbox per Flow, route browser/search/memory tools to typed service backends, and route long-running or high-risk operations to isolated persisted jobs. Every PentAGI tool must map to a native orchestration operation, a controlled adapter, a result event, or an explicit policy prohibition.

**Tech Stack:** Python 3.11, dataclasses, SQLite/WAL, Docker SDK 7.x, HTTPX, pytest, existing LangGraph Flow runtime, CycloneDX/SPDX SBOM tooling.

## Global Constraints

- Reuse one ordinary CLI Docker sandbox per `flow_id`; never create a container per Agent.
- Do not add an LLM-authored `sh -c`, PowerShell, raw terminal, arbitrary executable, or arbitrary argv entry point.
- `LeasedExecutionAgent` remains the only Agent-side entry to `OperatorRuntime`.
- Every execution must carry Flow, Task, Action, authorized scope, lease ID, truth version, and fencing token.
- Tools return typed results; only verified `BlackboardDelta` records may update `TargetBlackboard`.
- Raw stdout/stderr and large browser/search bodies go to evidence blobs, never Blackboard facts or report traces.
- State-changing, credential, exploitation, persistence, disruption, and external-write operations require explicit policy and current HITL approval.
- Secrets are referenced by opaque IDs and resolved only inside the selected backend; they never enter planner prompts, Blackboard facts, or event payloads.
- Docker containers may not mount the Docker socket or repository root and may not use host networking.
- Production-enabled images must use an approved digest; tags such as `latest` are discovery-only.
- Real execution remains disabled by default until the acceptance matrix for that capability is green.
- Preserve `docs/开发文档/pentagi_tool_execution_gap_report.md` unchanged.
- Do not create a git commit unless the user explicitly requests one.

---

## Definition Of Full Migration

Full migration has three separate completion levels:

1. **Catalog coverage:** every PentAGI registry tool and selected image binary has an owner, risk class, backend kind, input/output schema, and disposition.
2. **Compatibility coverage:** every catalog entry resolves to a native XuanJiPT operation, controlled adapter, result event, or explicit policy rejection. No entry silently falls back to mock or raw shell.
3. **Production enablement:** only entries with live backend tests, image/version evidence, scope enforcement, approval tests, cancellation behavior, and audit coverage are enabled.

## PentAGI Function-Tool Coverage Matrix

| Group | PentAGI names | Required XuanJiPT disposition |
|---|---|---|
| Barrier/control | `done`, `ask` | Native terminal-state and HITL question operations; not execution adapters |
| Specialist delegation | `maintenance`, `coder`, `pentester`, `advice`, `memorist`, `search` | Native typed Agent/Task delegation through Flow runtime |
| Specialist results | `maintenance_result`, `code_result`, `hack_result`, `memorist_result`, `search_result`, `enricher_result`, `report_result`, `subtask_list`, `subtask_patch` | Native result, evidence, report, or DAG-patch events |
| Environment | `terminal`, `file` | `terminal` becomes controlled command recipes only; `file` splits into scoped read and approval-gated write adapters |
| Browser/search | `browser`, `google`, `duckduckgo`, `tavily`, `traversaal`, `perplexity`, `searxng`, `sploitus` | Typed service adapters with egress, credential, size, and evidence controls |
| Vector/graph memory | `search_in_memory`, `search_guide`, `store_guide`, `search_answer`, `store_answer`, `search_code`, `store_code`, `graphiti_search` | Typed memory/graph backends with Flow scope and write policy |
| Flow management | `get_flow_status`, `stop_flow`, `submit_flow_input`, `patch_flow_subtasks`, `wait_flow_completion` | Native `FlowService` commands and state queries; never Docker tools |

### Task 1: Phase 1 Governed Execution Foundation

**Status:** Completed on 2026-07-31.

**Files:**
- Existing: `tool_library/execution_models.py`
- Existing: `tool_library/atomic_adapter.py`
- Existing: `tool_library/backends/docker_backend.py`
- Existing: `tool_library/backends/docker_engine.py`
- Existing: `agent_core/governance/sqlite_leases.py`
- Existing: `agent_core/orchestration/stage4_runtime.py`
- Existing: `agent_core/orchestration/stage6_runtime.py`

**Interfaces:**
- Produces: `InvocationSpec`, `AtomicAdapterRegistry`, `DockerExecutionBackend`, `DockerSdkEngine`, `SQLiteLeaseManager`, and `build_docker_operator_runtime(...)`.

- [x] Add typed invocation/backend/result contracts.
- [x] Add one reusable labeled Docker sandbox per Flow.
- [x] Add controlled `file`, `strings`, and `nmap` adapters.
- [x] Add durable SQLite Action leases, conflict arbitration, expiry, and fencing tokens.
- [x] Propagate Flow/Task/scope/lease/truth/fencing identity to adapters.
- [x] Preserve BlackboardDelta-only writes and disabled-by-default policy.
- [x] Verify the baseline: `python -m pytest -q` -> `132 passed`.

### Task 2: Canonical PentAGI Compatibility Catalog

**Status:** Completed on 2026-07-31.

**Files:**
- Create: `knowledge_base/tools/pentagi_compatibility.yaml`
- Create: `knowledge_base/schemas/pentagi_compatibility.schema.json`
- Create: `tool_library/pentagi_catalog.py`
- Create: `tests/execution/test_pentagi_compatibility_catalog.py`

**Interfaces:**
- Produces: `PentagiToolDisposition`, `PentagiToolCatalog.load(path)`, `catalog.require(tool_id)`, and `catalog.coverage_report()`.
- Each record contains `tool_id`, `source_kind`, `disposition`, `backend_kind`, `risk_level`, `approval_class`, `scope_kind`, `operator_ids`, `evidence_mode`, and `production_enabled`.

- [x] Write a failing test asserting that the exact 40 PentAGI registry names in the matrix are present once and only once.
- [x] Write a failing test rejecting unknown disposition values and any executable entry without a backend/risk/scope declaration.
- [x] Run `python -m pytest tests/execution/test_pentagi_compatibility_catalog.py -q`; confirm failure because the catalog loader does not exist.
- [x] Implement the immutable catalog loader and JSON Schema validation.
- [x] Populate all 40 records with one of `native_operation`, `controlled_adapter`, `result_event`, or `policy_prohibited`.
- [x] Mark `terminal` as `policy_prohibited` for raw input and link it to the controlled recipe catalog created in Task 7.
- [x] Run the focused test and require complete coverage with no duplicate or unresolved names.

### Task 3: Backend Router And Capability Policy

**Status:** Completed on 2026-07-31.

**Files:**
- Create: `tool_library/backend_router.py`
- Create: `tool_library/capability_policy.py`
- Modify: `tool_library/execution_models.py`
- Modify: `agent_core/execution/backend_atomic_runner.py`
- Modify: `knowledge_base/policies/execution_policy.yaml`
- Create: `tests/execution/test_backend_router.py`

**Interfaces:**
- Produces: `BackendKind = docker_flow | service | persisted_job | native_flow`, `BackendRoute`, and `BackendRouter.route(adapter, context)`.
- Consumes the compatibility catalog and returns one exact backend or a structured `capability_disabled` rejection.

- [x] Write failing tests for exact backend selection, disabled capability rejection, and absence of mock fallback.
- [x] Write a failing test proving an adapter cannot override its cataloged backend kind through runtime context.
- [x] Run `python -m pytest tests/execution/test_backend_router.py -q`; confirm RED.
- [x] Implement backend registration with duplicate IDs rejected at startup.
- [x] Enforce policy intersection: catalog capability, deployment policy, authorized scope, approval class, and backend health must all allow execution.
- [x] Route the existing Docker adapters through `BackendRouter` without changing their result schema.
- [x] Run `python -m pytest tests/execution/test_backend_router.py tests/execution/test_stage4_docker_runtime.py -q`.

### Task 4: Persistent Evidence Blob Store

**Status:** Foundation completed on 2026-07-31; browser/search integration remains in Tasks 8-9.

**Files:**
- Create: `agent_core/evidence/blob_store.py`
- Create: `agent_core/evidence/blob_models.py`
- Create: `agent_core/evidence/redaction.py`
- Modify: `agent_core/evidence/records.py`
- Modify: `agent_core/flow/cli.py`
- Create: `tests/evidence/test_evidence_blob_store.py`

**Interfaces:**
- Produces: `EvidenceBlobStore.put(stream, metadata) -> EvidenceRef`, `get(ref, authorization)`, `delete_flow(flow_id)`, and `redacted_preview(ref)`.
- Stores SHA-256, media type, byte count, truncation state, Flow/Task/Action identity, retention deadline, and encrypted-at-rest location.

- [x] Write failing tests for content-addressed storage, Flow isolation, redacted previews, bounded reads, retention deletion, and restart persistence.
- [x] Write a failing test proving raw output never appears in `TargetBlackboard`, Flow status JSON, or report output.
- [x] Run `python -m pytest tests/evidence/test_evidence_blob_store.py -q`; confirm RED.
- [x] Implement filesystem-backed blobs below a configured evidence root and SQLite metadata in `<db-stem>.evidence.sqlite`.
- [x] Store backend stdout/stderr as evidence blobs before adapter parsing.
- [x] Store browser bodies and search payloads as evidence blobs when the Task 8-9 service backends are implemented.
- [x] Return only opaque evidence references and structured summaries downstream.
- [x] Run the focused evidence and Stage 5 report tests.

### Task 5: Persisted Execution Jobs, Heartbeats, And Cancellation

**Status:** Completed on 2026-07-31.

**Files:**
- Create: `agent_core/execution/job_store.py`
- Create: `agent_core/execution/job_worker.py`
- Create: `tool_library/backends/job_backend.py`
- Modify: `agent_core/flow/worker.py`
- Modify: `agent_core/flow/recovery.py`
- Create: `tests/execution/test_execution_jobs.py`

**Interfaces:**
- Produces: `ExecutionJobStore.enqueue`, `claim`, `heartbeat`, `complete`, `fail`, `cancel`, `recover_stale`, plus `PersistedJobBackend.execute`.
- Job identity contains Flow/Task/Action/lease/fencing/truth fields and never embeds plaintext secrets.

- [x] Write failing tests for exclusive claim, heartbeat renewal, cooperative cancellation, timeout escalation, stale recovery, and fencing rejection.
- [x] Write a failing test proving `stop_flow` cancels outstanding jobs and kills their container processes without deleting evidence.
- [x] Run `python -m pytest tests/execution/test_execution_jobs.py -q`; confirm RED.
- [x] Implement the SQLite/WAL job state machine using `BEGIN IMMEDIATE` and compare-and-swap transitions.
- [x] Add bounded worker concurrency per deployment and per Flow.
- [x] Connect Flow recovery to stale job reconciliation.
- [x] Run focused tests plus `tests/flow/test_flow_worker.py` and `tests/flow/test_flow_recovery.py`.

### Task 6: Docker Sandbox Lifecycle And Artifact Exchange

**Status:** Completed on 2026-07-31.

**Files:**
- Modify: `tool_library/backends/docker_engine.py`
- Create: `tool_library/backends/docker_artifacts.py`
- Create: `agent_core/execution/sandbox_service.py`
- Modify: `agent_core/flow/service.py`
- Create: `tests/execution/test_docker_sandbox_lifecycle.py`

**Interfaces:**
- Produces: `FlowSandboxService.ensure`, `put_artifact`, `get_artifact`, `stop`, `remove`, and `reconcile`.
- Artifact operations accept normalized `/work/...` paths and enforce Flow ownership, size limits, and digests.

- [x] Write fake-client tests for one sandbox per Flow across multiple Agents and Tasks.
- [x] Write tests for path traversal, symlink escape, oversized upload, digest mismatch, stopped-container reuse, orphan reconciliation, and idempotent cleanup.
- [x] Run `python -m pytest tests/execution/test_docker_sandbox_lifecycle.py -q`; confirm RED.
- [x] Implement explicit artifact copy APIs without host workspace mounts.
- [x] Add Flow terminal cleanup and crash-recovery reconciliation while preserving evidence according to retention policy.
- [x] Verify no Docker socket, repository bind, host network, privileged mode, or unbounded resource configuration can be selected.

### Task 7: Replace PentAGI Raw Terminal And File Tool

**Files:**
- Create: `knowledge_base/tools/command_recipes.yaml`
- Create: `knowledge_base/schemas/command_recipe.schema.json`
- Create: `tool_library/adapters/file_ops.py`
- Create: `tool_library/adapters/command_recipe.py`
- Create: `tool_library/command_recipe_registry.py`
- Modify: `knowledge_base/policies/approval_policy.yaml`
- Create: `tests/execution/test_file_and_command_recipe_adapters.py`

**Interfaces:**
- Produces: `ScopedFileReadAdapter`, `ApprovedFileWriteAdapter`, `CommandRecipeAdapter`, and `CommandRecipeRegistry`.
- A command recipe owns the executable, fixed flags, typed parameters, separators, timeout range, sandbox profile, side effects, and parser. It has no free-form command field.

- [x] Write failing tests for scoped file reads and approval-gated writes below `/work`.
- [x] Write failing tests rejecting raw command strings, arbitrary executable names, shell metacharacter payloads, detach requests, and unregistered recipes.
- [x] Run `python -m pytest tests/execution/test_file_and_command_recipe_adapters.py -q`; confirm RED.
- [x] Implement file read/write adapters with atomic replacement, evidence capture, and truth-version commit checks.
- [x] Implement recipe loading and fixed argv construction; require `argv[0] == executable` at both registry and backend boundaries.
- [x] Add an explicit `terminal_raw_shell_prohibited` compatibility result for PentAGI `terminal` calls.
- [x] Run focused tests and confirm no code path calls `sh -c` or accepts a full command string.

### Task 8: Browser Service Backend

**Files:**
- Create: `tool_library/backends/browser_service.py`
- Create: `tool_library/adapters/browser.py`
- Create: `knowledge_base/policies/browser_policy.yaml`
- Modify: `requirements-runtime.txt`
- Create: `tests/execution/test_browser_service_backend.py`

**Interfaces:**
- Produces: `BrowserFetchAdapter` with `markdown`, `html`, and `links` modes matching PentAGI's typed Browser schema.
- Backend enforces URL normalization, authorized roots, redirect limits, DNS/IP checks, response limits, MIME checks, and evidence storage.

- [x] Write failing tests for all three modes using a local fake HTTP transport.
- [x] Add SSRF tests covering loopback, link-local, private ranges, IPv6, DNS rebinding, credential-bearing URLs, and redirects outside scope.
- [x] Run `python -m pytest tests/execution/test_browser_service_backend.py -q`; confirm RED.
- [x] Implement HTTPX-based fetches with deployment proxy support and no browser-generated shell commands.
- [x] Parse structured links and sanitized Markdown/HTML summaries; store full bodies in EvidenceBlobStore.
- [x] Run focused tests and one policy-disabled integration test.

### Task 9: Internet Search Provider Adapters

**Files:**
- Create: `tool_library/backends/search_service.py`
- Create: `tool_library/adapters/search.py`
- Create: `knowledge_base/policies/search_policy.yaml`
- Create: `tests/execution/test_search_provider_adapters.py`

**Interfaces:**
- Produces adapters for `google`, `duckduckgo`, `tavily`, `traversaal`, `perplexity`, `searxng`, and `sploitus`.
- Normalized result: `query`, `provider`, `items[{title,url,snippet,score,published_at}]`, optional `answer`, and `evidence_refs`.

- [x] Write one contract test per provider from PentAGI fixtures or recorded redacted fixtures.
- [x] Write tests for result caps, provider timeout, rate limiting, invalid credentials, malformed response, and URL sanitization.
- [x] Run `python -m pytest tests/execution/test_search_provider_adapters.py -q`; confirm RED.
- [x] Implement provider-specific request/response modules behind one `SearchServiceBackend`.
- [x] Resolve API credentials by secret reference and redact headers/query secrets from traces.
- [x] Implement provider fallback only when policy explicitly lists the ordered fallback chain; never silently switch providers.
- [x] Run the focused suite without network, then run separately marked live tests for configured providers. (No live provider is configured in this workspace.)

### Task 10: Vector Memory And Graphiti Compatibility

**Files:**
- Create: `tool_library/backends/memory_service.py`
- Create: `tool_library/adapters/memory.py`
- Create: `agent_core/governance/memory_authorization.py`
- Modify: `agent_core/flow/memory.py`
- Create: `tests/execution/test_pentagi_memory_adapters.py`

**Interfaces:**
- Produces typed operations for `search_in_memory`, guide/answer/code search and store, plus `graphiti_search`'s seven declared search types.
- Every record includes tenant/Flow visibility, source, sensitivity, redaction state, embedding version, and retention class.

- [x] Write failing tests for 1-5 query validation, hard Task filters, language/type filters, graph depth caps, temporal windows, and result deduplication.
- [x] Write failing tests proving cross-Flow private memory cannot be read and sensitive values cannot be stored unredacted.
- [x] Run `python -m pytest tests/execution/test_pentagi_memory_adapters.py -q`; confirm RED.
- [x] Implement typed vector and graph service protocols; do not allow raw SQL, Cypher, or arbitrary graph traversals.
- [x] Map Graphiti modes to predefined query templates and bounded typed parameters.
- [x] Route all store operations through approval/sensitivity policy and persist audit events.
- [x] Run focused tests with fake vector and graph clients.

### Task 11: Flow Management Native Tools

**Files:**
- Create: `agent_core/flow/tool_runtime.py`
- Modify: `agent_core/flow/service.py`
- Modify: `agent_core/flow/models.py`
- Modify: `agent_core/flow/events.py`
- Create: `tests/flow/test_flow_tool_runtime.py`

**Interfaces:**
- Produces typed native operations for `get_flow_status`, `stop_flow`, `submit_flow_input`, `patch_flow_subtasks`, and `wait_flow_completion`.
- These operations call `FlowService` directly and never route through Docker or accept authority outside the current Flow.

- [x] Write failing tests for all status detail modes, current-Flow ownership, stop idempotency, typed input submission, DAG patch validation, and bounded wait.
- [x] Write tests proving natural-language text cannot impersonate approval or expand authorized scope.
- [x] Run `python -m pytest tests/flow/test_flow_tool_runtime.py -q`; confirm RED.
- [x] Implement native handlers using existing Flow commands and event subscriptions.
- [x] Require stop confirmation before accepting a state-changing follow-up operation against a formerly running Flow.
- [x] Run focused tests plus existing Flow service, worker, observer, and recovery suites.

### Task 12: Specialist Delegation, Barrier, And Result Mappings

**Files:**
- Create: `agent_core/orchestration/pentagi_native_tool_map.py`
- Modify: `agent_core/agent_scheduler.py`
- Modify: `agent_core/orchestration/stage6_runtime.py`
- Modify: `agent_core/reporting/agent.py`
- Create: `tests/orchestration/test_pentagi_native_tool_map.py`

**Interfaces:**
- Maps `done`, `ask`, specialist delegation tools, specialist result tools, `subtask_list`, and `subtask_patch` to native Task, interrupt, result, report, and DAG-patch operations.
- Produces typed events rather than pretending these operations are external executable tools.

- [x] Write a table-driven failing test covering every non-adapter name in the compatibility matrix.
- [x] Write tests proving result tools cannot mark success without terminal Action state and verified evidence references.
- [x] Run `python -m pytest tests/orchestration/test_pentagi_native_tool_map.py -q`; confirm RED.
- [x] Implement exact native mappings and reject any name with no catalog disposition.
- [x] Preserve current approval interrupts, sealed planner boundaries, and DAG patch validation.
- [x] Run focused tests plus Stage 6 integration tests.

### Task 13: Kali Image Binary Inventory And Controlled Operator Families

**Files:**
- Create: `scripts/build_tool_inventory.py`
- Create: `knowledge_base/tools/kali_tool_inventory.json`
- Create: `knowledge_base/tools/operator_family_mapping.yaml`
- Create: `tests/execution/test_kali_tool_inventory.py`
- Modify: `knowledge_base/operators/atomic_actions.yaml`
- Modify: `knowledge_base/operators/operator_workflows.yaml`

**Interfaces:**
- Inventory records contain package, executable path, version, digest, license, capabilities, interaction mode, network need, side-effect class, and migration disposition.
- Operator families group binaries by semantic outcome; the planner never sees a flat binary catalog or raw command schemas.

- [ ] Build the inventory from the approved image digest using package-manager metadata, executable discovery, and SBOM data.
- [ ] Write a failing coverage test requiring every discovered executable to be classified as `controlled`, `service_only`, `interactive_isolated`, `catalog_only`, or `prohibited`.
- [ ] Write consistency tests requiring every `controlled` executable to reference an Atomic Action adapter and parser test.
- [ ] Run `python -m pytest tests/execution/test_kali_tool_inventory.py -q`; confirm RED before adding the generated inventory.
- [ ] Define semantic families for recon, web assessment, TLS/DNS, content discovery, secret scanning, dependency analysis, binary/mobile analysis, cloud review, vulnerability validation, credential testing, exploitation, and post-exploitation.
- [ ] Add controlled adapters family by family; each adapter gets fixed argv, typed scope, parser fixtures, output limits, and risk metadata.
- [ ] Keep interactive frameworks and unbounded interpreters out of the ordinary Flow sandbox.

### Task 14: High-Risk And Interactive Isolated Jobs

**Files:**
- Create: `tool_library/backends/isolated_job.py`
- Create: `tool_library/adapters/high_risk.py`
- Create: `knowledge_base/policies/high_risk_execution.yaml`
- Modify: `agent_core/governance/policy.py`
- Modify: `agent_core/agents/leased_execution_agent.py`
- Create: `tests/execution/test_high_risk_execution.py`

**Interfaces:**
- Produces one-shot isolated jobs for explicitly approved credential tests, exploit validation, listeners, and interactive frameworks.
- Requires immutable action parameters, current approval truth version, exclusive lease, target/resource lock, short-lived credential grants, and disposable filesystem/network identity.

- [ ] Write failing tests for missing/stale approval, lost lease, changed truth, stale fencing token, unauthorized target, disallowed payload, and concurrency conflict.
- [ ] Write cancellation and cleanup tests proving no background process survives Flow stop or job timeout.
- [ ] Run `python -m pytest tests/execution/test_high_risk_execution.py -q`; confirm RED.
- [ ] Implement one-shot containers with no reuse, explicit egress, immutable image digest, and evidence-only output.
- [ ] Do not expose general PTY input; model interactive frameworks as finite typed operations with bounded sessions.
- [ ] Enable no high-risk adapter until its individual live acceptance test and approval review are complete.

### Task 15: Secrets, Egress, And Network Policy

**Files:**
- Create: `agent_core/governance/secret_broker.py`
- Create: `tool_library/network_policy.py`
- Create: `knowledge_base/policies/egress_policy.yaml`
- Modify: `tool_library/backends/docker_engine.py`
- Modify: `tool_library/backends/search_service.py`
- Create: `tests/governance/test_secret_and_egress_policy.py`

**Interfaces:**
- Produces `SecretRef`, `SecretBroker.resolve_for_job`, `EgressDecision`, DNS pinning, and per-capability destination rules.

- [ ] Write failing tests for secret redaction, grant expiry, backend-only resolution, scope mismatch, DNS rebinding, proxy bypass, and forbidden RFC1918/link-local destinations.
- [ ] Run `python -m pytest tests/governance/test_secret_and_egress_policy.py -q`; confirm RED.
- [ ] Implement opaque secret references with short-lived grants bound to Flow/Task/Action/backend.
- [ ] Apply network rules before DNS resolution, after resolution, and after redirects.
- [ ] Record redacted policy decisions in execution events without recording secret values.
- [ ] Run focused tests and scan serialized Flow state for known test-secret markers.

### Task 16: Tool Calls, Execution Events, And Live Audit Stream

**Files:**
- Create: `agent_core/execution/tool_call_store.py`
- Create: `agent_core/execution/events.py`
- Modify: `agent_core/flow/events.py`
- Modify: `agent_core/flow/observers.py`
- Modify: `agent_core/flow/store.py`
- Create: `tests/execution/test_tool_execution_events.py`

**Interfaces:**
- Produces persisted `tool.queued`, `tool.started`, `tool.output_available`, `tool.completed`, `tool.failed`, `tool.cancelled`, and `tool.rejected` events.
- Event payloads contain IDs, timestamps, status, parser summary, evidence refs, lease/fencing/truth metadata, and redacted policy decisions.

- [ ] Write failing ordering, restart replay, duplicate suppression, and redaction tests.
- [ ] Write a failing observer test proving observation does not change controlled runtime output.
- [ ] Run `python -m pytest tests/execution/test_tool_execution_events.py -q`; confirm RED.
- [ ] Persist tool-call state transactionally with Flow event publication.
- [ ] Publish evidence availability separately from Blackboard fact updates.
- [ ] Run focused tests plus existing Flow event and observer suites.

### Task 17: Reproducible Tool Image, SBOM, And Supply-Chain Gate

**Files:**
- Create: `docker/tools/Dockerfile`
- Create: `docker/tools/tool-versions.lock`
- Create: `docker/tools/entrypoint.sh`
- Create: `scripts/verify_tool_image.py`
- Create: `knowledge_base/tools/tool-image.cdx.json`
- Create: `tests/execution/test_tool_image_policy.py`
- Modify: `README.md`

**Interfaces:**
- Produces a non-root, digest-pinned runtime image and machine-readable image manifest consumed by Docker policy checks.

- [ ] Define exact base-image digest and pinned package/tool versions in `tool-versions.lock`.
- [ ] Build with a read-only root filesystem expectation, non-root UID, no Docker client/socket, and only declared runtime packages.
- [ ] Generate CycloneDX or SPDX SBOM and vulnerability scan output for the built digest.
- [ ] Write tests rejecting tag-only production images, inventory/image digest mismatch, missing SBOM components, and undeclared executables.
- [ ] Run `python -m pytest tests/execution/test_tool_image_policy.py -q` and `python scripts/verify_tool_image.py --policy knowledge_base/policies/execution_policy.yaml`.
- [ ] Document image build, approval, signing, rotation, and rollback procedures.

### Task 18: Live Acceptance, Failure Injection, And Staged Rollout

**Files:**
- Create: `tests/live/test_docker_tool_smoke.py`
- Create: `tests/live/test_browser_search_smoke.py`
- Create: `tests/live/test_job_cancellation.py`
- Create: `tests/live/test_high_risk_denials.py`
- Create: `docs/开发文档/tool_migration_acceptance_matrix.md`
- Modify: `PROGRESS.md`

**Interfaces:**
- Produces the final capability matrix with `cataloged`, `implemented`, `fake-tested`, `live-tested`, `production-enabled`, and rollback-owner fields.

- [ ] Run ordinary Flow smoke tests against the approved Docker daemon and pinned image for `file`, `strings`, `nmap`, artifact exchange, and sandbox reuse.
- [ ] Run browser/search live tests only against owned fixtures or configured provider sandboxes.
- [ ] Inject container death, daemon restart, process timeout, output overflow, job-worker crash, SQLite contention, lease expiry, stale fencing, Flow stop, and network denial.
- [ ] Verify restart recovery, evidence integrity, no duplicate Blackboard commit, and no surviving background process.
- [ ] Run `python -m pytest -q`, `python -m compileall -q agent_core tool_library`, and `python -m pytest -m docker_live -q` in separate fresh commands.
- [ ] Enable capabilities in waves: native Flow tools, read-only CLI, browser/search, memory reads, controlled writes, long jobs, then individually approved high-risk jobs.
- [ ] Keep raw terminal permanently prohibited and record that decision in the acceptance matrix.
- [ ] Update `README.md` and `PROGRESS.md` with exact test evidence, enabled capability list, image digest, and known residual risks.

## Completion Gate

The full migration is complete only when all of the following are true:

- [ ] All 40 PentAGI function names have tested dispositions with no unresolved or duplicate records.
- [ ] Every selected image executable has a tested inventory disposition.
- [ ] No runtime path accepts raw shell, arbitrary executable, arbitrary argv, raw SQL, or raw Cypher.
- [ ] Ordinary CLI execution reuses one sandbox per Flow and never one per Agent.
- [ ] Long-running and high-risk jobs are persisted, cancellable, recoverable, and fenced.
- [ ] Blackboard contains only parsed verified facts and evidence references.
- [ ] All external bodies and process streams use bounded persistent evidence storage.
- [ ] Approval, scope, lease, truth-version, and fencing checks are covered before execution and before commit.
- [ ] Production-enabled tools use an approved image digest, SBOM, secrets policy, egress policy, and live acceptance evidence.
- [ ] Full regression, compile verification, live Docker smoke, and failure-injection suites pass from a clean environment.

## Recommended Execution Order

Execute Tasks 2-6 first as shared infrastructure. Tasks 7-12 can then proceed by capability group, followed by the image-wide inventory in Task 13. Tasks 14-17 are mandatory before enabling state-changing or high-risk capabilities. Task 18 is the release gate and must not be replaced by fake-engine tests.
