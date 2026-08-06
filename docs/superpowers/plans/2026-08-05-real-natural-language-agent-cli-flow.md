# Real Natural-Language Agent CLI Flow Implementation Plan

> **For agentic workers:** Execute this plan inline in the current workspace. Do not create a commit.

**Goal:** Make the controlled preproduction Flow runnable from the real CLI natural-language entry with a real Agent transport, opaque SecretBroker usage, centralized Agent egress checks, and a durable end-to-end acceptance test boundary.

**Architecture:** Keep the checked-in defaults fail-closed. A separately supplied Agent policy enables only one explicitly configured Agent endpoint for a test-only run; the CLI reads the secret source only to issue an identity-bound one-shot SecretBroker grant, and the backend receives only the resulting opaque reference. The first real Flow keeps the planner rule-first and scope-constrained, then executes the existing pinned Docker Nmap path and verifies durable terminal state, Evidence ownership, report output, lease release, and sandbox cleanup.

**Tech Stack:** Python, pytest, SQLite Flow runtime, local SecretBroker, `NetworkPolicy`, OpenAI-compatible Agent backend, Docker test-only policy.

## Global Constraints

- Target is exactly `192.168.240.128`; no CIDR, neighbor discovery, second target, credentials in serialized state, Exploit, writes, listeners, Shell, or arbitrary commands.
- Browser/Search/Provider remain local-fixture-only. Only the explicitly configured Agent endpoint may use real egress for this task.
- All Agent and Docker network requests pass a centralized fail-closed egress decision.
- Real Docker daemon and VM are never stopped. If the VM is unavailable during a future live run, stop immediately and wait for operator restart.
- Checked-in default execution, egress, container, and capability policies remain disabled.
- Every terminal path releases leases and removes managed containers and volumes.

### Task 1: Wire Test-Only Real Agent Configuration

**Files:**
- Modify: `agent_core/flow/cli.py`
- Modify: `tests/flow/test_flow_cli.py`
- Create: `tests/fixtures/policies/agent_cli_test.yaml`

**Interfaces:**
- Add optional `agent_policy`, `agent_secret_provider`, `agent_secret_broker`, and `agent_http_post` inputs to `build_flow_application(...)`.
- Add `--agent-policy` and `--agent-secret-env` to the shared Flow CLI options.
- Produce an `AgentIntentAnalyzer` whose factory issues a per-identity one-shot `secret://` grant and constructs `create_agent_send_from_settings(...)` with a `NetworkPolicy`.

- [x] Write a failing test that supplies a test-only Agent policy and secret provider to `build_flow_application(...)`, invokes `analyze_with_context(...)`, and asserts the transport receives the secret value only as an Authorization header while the configured policy denies an unlisted endpoint before transport.
- [x] Run the focused test and confirm it fails because `build_flow_application(...)` has no Agent wiring.
- [x] Write a failing CLI forwarding test for `--agent-policy` and `--agent-secret-env`.
- [x] Run the CLI test and confirm the parser/forwarding behavior fails before implementation.
- [x] Implement the minimal scoped Agent factory, SecretBroker issuance, policy construction, and CLI options. Never persist the plaintext secret or static secret value in settings.
- [x] Run the focused tests and confirm they pass (`12 passed`).

### Task 2: Add CLI Natural-Language End-to-End Acceptance Boundary

**Files:**
- Create: `tests/live/test_agent_natural_language_cli_flow.py`
- Modify: `pytest.ini`
- Modify: `README.md`
- Modify: `docs/开发文档/tool_migration_acceptance_matrix.md`

**Interfaces:**
- The live test invokes `agent_core.flow_cli.main(...)` with a natural-language `create` request, exact `--scope`, test-only Docker policy, test-only Agent policy, and `--planner single_host_nmap_replan`.
- The test asserts the persisted Flow/Task event sequence, terminal report, bounded Evidence, exact target scope, empty leases, and zero managed Docker residue.

- [x] Write the live acceptance test first with the configured Agent transport and the real Docker test policy; require exact target/acknowledgement environment variables and skip cleanly when the endpoint, daemon, or target is not configured.
- [x] Run the new test with prerequisites absent and confirm it skips rather than importing or collecting as a failure (`1 skipped`).
- [x] Implement only the CLI invocation and post-run assertions needed by the test; preserve the existing direct-service live test as a lower-level contract.
- [x] Run the new test under explicit `docker_live` acknowledgement when the user authorizes the run; stop immediately if the VM is unavailable.
- [x] Run the non-live CLI/governance suites, full regression, compileall, readiness verifier, `git diff --check`, and Docker residue checks.
- [x] Update the final handoff with the CLI evidence only after the controlled live run completes.
