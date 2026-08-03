# XuanJiPT Development Progress

Last updated: 2026-07-31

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
