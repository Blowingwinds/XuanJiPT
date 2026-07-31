# LangGraph + PTT-DAG + Operator Runtime Architecture

Date: 2026-07-08

This document records the agreed architecture direction for XuanJiPT after the design discussion. It focuses on the next-stage system design, not the current implementation only.

## 1. Architecture Goal

XuanJiPT keeps its existing task-planning logic as the planning core:

```text
User intent -> Route -> Tactic -> Technique -> Operator -> Action -> PTT-DAG
```

The execution layer should learn from HexStrike-style execution platforms, but it must not expose coarse tool calls directly to the LLM. Instead, real tools should be wrapped behind fine-grained Operator Templates and Tool Adapters.

The target architecture is:

```text
LangGraph multi-agent orchestration
  -> XuanJiPT constrained PTT-DAG planning
  -> collaborative arbitration and lease control
  -> operator-based execution runtime
  -> Target Blackboard truth update
  -> dynamic pruning / DAG patching
  -> evidence and report generation
```

Core principle:

```text
The LLM may assist with intent understanding, explanation, and constrained planning,
but it must not directly generate commands or bypass Operator Templates, validators,
leases, approvals, or the Target Blackboard.
```

## 2. Layered System Design

```text
User Interaction Layer
  Chat UI / CLI / future Web API

LangGraph Multi-Agent Orchestration Layer
  IntentAgent
  PlannerAgent
  ReviewerAgent
  SchedulerAgent
  ArbiterAgent
  ApprovalAgent
  ExecutionAgent
  EvidenceAgent
  ReplanAgent
  ReportAgent

PTT-DAG Planning Layer
  Route Templates
  Technique Mapping
  Operator Templates
  PTT-DAG Planner
  DAG Validator
  Risk and Scope Policy

Collaborative Arbitration Layer
  Lease Manager
  Conflict Policy
  HITL Gate
  Action Queue
  Resource Locking

Operator Runtime Layer
  Operator Runtime
  Tool Capability Registry
  Tool Adapter
  HexStrike-style Process Backend
  Mock Backend

Target Blackboard Layer
  Target Blackboard
  Truth Store
  Delta Merger
  Evidence Store
  Broadcast Bus

Dynamic Feedback Layer
  Blackboard Summary
  Replan Agent
  DAG Patch Proposal
  DAG Patch Engine
  Patch Validator
```

## 3. LangGraph Agent Roles

### IntentAgent

Responsibilities:

- Parse user intent.
- Extract authorized targets.
- Extract constraints, scope, risk tolerance, and task type.
- Produce an internal assessment request.

Current code that can be wrapped:

```text
agent_core.chat.infer_user_intent
agent_core.chat.extract_targets
agent_core.chat.build_request_from_message
```

### PlannerAgent

Responsibilities:

- Select a route.
- Select Technique and Operator candidates only from local knowledge.
- Generate an initial PTT-DAG.

Current code that can be wrapped:

```text
dag_builder.route_selector.select_route
dag_builder.planner.plan_from_route
```

Boundary:

```text
PlannerAgent must not create arbitrary tools, commands, payloads, or unknown operators.
```

### ReviewerAgent

Responsibilities:

- Validate the PTT-DAG before scheduling or execution.
- Check route validity, Technique validity, Operator mapping, scope, risk, approval status, tool support, and DAG dependency structure.

Current code that can be wrapped:

```text
reviewers.dag_validator.validate_ptt_dag
```

### SchedulerAgent

Responsibilities:

- Select candidate Actions that are structurally ready.
- Respect dependency completion.
- Do not execute Actions.

Current code that can be wrapped:

```text
agent_core.scheduler.ready_actions
agent_core.scheduler.release_ready_actions
```

### ArbiterAgent

Responsibilities:

- Decide whether a structurally ready Action is executable at the current moment.
- Request leases from the Target Blackboard.
- Detect conflicts with other agents or active Actions.
- Check the latest truth version before execution.
- Route Actions to execution, waiting lease, approval, suspension, pruning, or replanning.

This is a new core role. It sits between scheduling and execution.

### ApprovalAgent

Responsibilities:

- Handle HITL approval for high-risk or state-changing Actions.
- Support `approved`, `rejected`, and `hold`.
- Write approval events back to the Blackboard.

Current code that can be wrapped:

```text
agent_core.approval.apply_approval_decision
```

### ExecutionAgent

Responsibilities:

- Execute only Actions that have passed validation, arbitration, lease acquisition, and approval checks.
- Invoke the Operator Runtime.
- Never call tools directly.

### EvidenceAgent

Responsibilities:

- Convert execution results into evidence and BlackboardDelta.
- Ensure every Action result produces structured feedback.
- Normalize observations before they are consumed by the LLM or ReplanAgent.

### ReplanAgent

Responsibilities:

- Read the latest Target Blackboard summary.
- Propose dynamic pruning, suspension, input updates, or constrained new Actions.
- Produce DAGPatchProposal, not direct DAG mutations.

### ReportAgent

Responsibilities:

- Generate final user-facing report or session summary.
- Include PTT-DAG status, evidence, pruned paths, validation status, and approval events.

## 4. LangGraph State Model

Recommended graph state:

```python
class XuanJiGraphState(TypedDict):
    user_message: str

    request: dict | None
    intent: dict | None

    ptt_dag: dict | None
    selected_route_id: str | None
    validation_valid: bool
    validation_errors: list[str]

    ready_actions: list[dict]
    blocked_actions: list[dict]
    suspended_actions: list[dict]
    skipped_actions: list[dict]
    pruned_actions: list[dict]

    leases: dict[str, dict]
    lease_events: list[dict]

    approval_queue: list[dict]
    approval_events: list[dict]

    blackboard_snapshot: dict
    blackboard_deltas: list[dict]
    blackboard_summary: str | None
    truth_version: int

    pruning_events: list[dict]
    dag_patch_proposals: list[dict]
    replan_required: bool

    execution_results: dict
    report: str | None
    final_response: str | None
```

The `truth_version` is required for multi-agent consistency. An Agent must not execute based on a stale local view.

## 5. Graph Flow

```text
START
  -> IntentAgent
  -> PlannerAgent
  -> ReviewerAgent
  -> SchedulerAgent
  -> ArbiterAgent
      -> if validation failed: ClarificationAgent or ReplanAgent
      -> if high risk: ApprovalAgent
      -> if lease conflict: waiting_lease or suspended
      -> if blackboard invalidates path: pruned
      -> if allowed: ExecutionAgent
  -> OperatorRuntime
  -> EvidenceAgent
  -> TargetBlackboard merge_delta
  -> BlackboardSummary
  -> ReplanAgent
  -> DAGPatchEngine
  -> ReviewerAgent
  -> SchedulerAgent
  -> ...
  -> ReportAgent
  -> END
```

ReviewerAgent guarantees that the plan is legal.

ArbiterAgent guarantees that the Action is executable at this moment.

TargetBlackboard guarantees shared truth.

ReplanAgent guarantees that the PTT-DAG can react to newly discovered facts.

## 6. Operator Runtime Design

The execution layer should not expose mature tools directly as coarse Actions.

Incorrect abstraction:

```text
Action = run_nmap
Action = run_sqlmap
Action = run_nuclei
```

Correct abstraction:

```text
Action = op_port_scan
Action = op_service_fingerprint
Action = op_web_header_analysis
Action = op_tls_certificate
Action = op_cve_lookup
```

Tools are execution backends for Operators:

```text
Operator: op_service_fingerprint
  semantic_action_type: service_fingerprint
  possible adapters:
    - nmap_adapter
    - httpx_adapter
    - mock_adapter
```

Execution chain:

```text
PTT Action
  -> OperatorRuntime
  -> ToolInvocationEngine
  -> ToolSelector
  -> ToolAdapter
  -> HexStrike-style backend or local process
  -> Parsed result
  -> BlackboardDelta
```

Design rule:

```text
The LLM and PTT-DAG can select only Operators. Tool commands can be created only by Adapters.
```

## 7. Collaborative Arbitration and Lease Control

Multi-Agent execution introduces conflicts. Two Agents may try to probe, mutate, or stress the same target service at the same time. To prevent logical and physical conflicts, the system needs a lease-based arbitration protocol.

### Lease Object

Recommended structure:

```python
class Lease(TypedDict):
    lease_id: str
    action_id: str
    agent_id: str
    target_id: str
    resource_key: str
    lease_type: str
    conflict_scope: str
    risk_level: str
    truth_version: int
    expires_at: str
    status: str
```

Field meaning:

```text
target_id
  Asset or service target, such as 192.168.1.10 or https://app.test.

resource_key
  Fine-grained resource, such as host:192.168.1.10 or service:192.168.1.10:3306.

lease_type
  shared_read / exclusive_probe / exclusive_write / approval_locked.

conflict_scope
  target / service / credential_domain / network_segment / global.
```

### Lease Selection by Action Type

```text
read-only lookup
  lease_type: shared_read

low-noise probe
  lease_type: shared_read or exclusive_probe

active scan
  lease_type: exclusive_probe

state-changing action
  lease_type: exclusive_write

high/critical action
  lease_type: approval_locked, then exclusive_write or exclusive_probe after HITL
```

Examples:

```text
op_cve_lookup
  shared_read on service scope

op_service_fingerprint
  shared_read or exclusive_probe on service scope

op_port_scan
  exclusive_probe on target scope

op_weak_credential_check
  approval_locked on service scope
```

### Arbitration Flow

```text
Action ready
  -> ArbiterAgent checks latest truth_version
  -> ConflictPolicy determines required lease
  -> LeaseManager attempts acquisition
  -> if acquired: Action status = leased
  -> if conflict: Action status = waiting_lease or suspended
  -> if high risk: Action status = waiting_approval
  -> if blackboard invalidates path: Action status = pruned
```

## 8. HITL Gate

HITL is required for high-risk or state-changing Actions.

The trigger should not be only `risk_level`. It should consider:

```text
risk_level
side_effects.state_change
side_effects.credential_exposure
side_effects.service_disruption
operator_type
target_sensitivity
business_criticality
```

State flow:

```text
waiting_approval
  -> approved -> ready_for_lease or ready
  -> rejected -> skipped
  -> hold -> waiting_approval
```

High-risk Actions must never skip:

```text
ReviewerAgent
ArbiterAgent
ApprovalAgent
LeaseManager
```

## 9. Target Blackboard as Truth Center

The Target Blackboard is the global source of truth for all Agents. It is not only a log store.

Recommended partitions:

```text
Target Profile
  assets, services, ports, technology stack, credential domains, business labels

Execution State
  Action states, leases, execution traces, failures

Evidence Store
  evidence records, findings, confidence, source Action

Constraint State
  scope, denied targets, risk policy, approval results

Topology State
  reachable paths, unreachable paths, service relationships

Pruning State
  pruned Actions, pruning reasons, affected nodes
```

Each merge must increase:

```text
truth_version += 1
```

Any Agent decision must include the truth version it used. If the current Target Blackboard truth version is newer, the Agent must refresh its view before executing.

## 10. BlackboardDelta

Every Action execution must produce a structured BlackboardDelta. Raw tool output should not be given directly to the LLM.

Recommended structure:

```python
class BlackboardDelta(TypedDict):
    delta_id: str
    source_agent_id: str
    source_action_id: str
    source_operator_id: str
    target_id: str
    truth_version_before: int
    delta_type: str
    facts_added: dict
    facts_updated: dict
    facts_removed: dict
    findings: list[dict]
    evidence_refs: list[str]
    side_effects: dict
    invalidated_assumptions: list[str]
    invalidated_paths: list[str]
    suggested_pruning: list[str]
    suggested_new_actions: list[dict]
    confidence: float
    timestamp: str
```

Example:

```json
{
  "delta_type": "service_state_update",
  "target_id": "192.168.1.10",
  "facts_added": {
    "tcp_80_open": true,
    "tcp_443_open": true,
    "tcp_3306_open": false
  },
  "invalidated_assumptions": [
    "mysql_service_available"
  ],
  "suggested_pruning": [
    "act-mysql-service-fingerprint-005",
    "act-mysql-default-credential-check-006"
  ],
  "confidence": 0.92
}
```

## 11. Blackboard-Driven Dynamic PTT-DAG Updates

The PTT-DAG must not be treated as a static one-shot plan. It should be dynamically updated as the Target Blackboard receives new truth.

Closed loop:

```text
Action execution
  -> ToolAdapter parses result
  -> EvidenceAgent creates BlackboardDelta
  -> TargetBlackboard merges Delta
  -> truth_version increments
  -> BlackboardSummarizer creates LLM-readable state
  -> ReplanAgent proposes DAGPatchProposal
  -> DAGPatchEngine applies allowed patch
  -> ReviewerAgent revalidates PTT-DAG
  -> SchedulerAgent continues
```

### Blackboard Summary for LLM

The LLM should read a controlled summary, not raw tool output.

Example summary:

```text
Current target state:
- 192.168.1.10 is reachable.
- TCP 80 and 443 are open.
- TCP 3306 is closed.
- HTTP service fingerprint: nginx 1.18.
- MySQL-related Actions are no longer applicable.
- No credential testing has been approved.

Recent changes:
- act-port-scan-002 invalidated mysql_service_available.
- act-web-header-analysis-004 found missing security headers.
```

## 12. DAGPatchProposal and Patch Engine

The LLM can propose DAG changes, but it must not directly mutate the DAG.

Allowed patch types:

```text
prune_action
suspend_action
resume_action
update_action_inputs
add_operator_action_from_template
replace_operator_action_from_template
mark_assumption_invalid
request_user_clarification
```

Forbidden patch types:

```text
add_arbitrary_command
add_unknown_operator
add_unknown_tool
add_payload
bypass_approval
lower_risk_level
remove_scope_check
disable_validator
```

Example:

```json
{
  "reason": "TCP 3306 is closed, so MySQL fingerprinting and credential checks are not applicable.",
  "patches": [
    {
      "op": "prune_action",
      "action_id": "act-mysql-service-fingerprint-005"
    },
    {
      "op": "prune_action",
      "action_id": "act-mysql-default-credential-check-006"
    }
  ]
}
```

After patching:

```text
validate_ptt_dag(updated_dag, ...)
```

must run again before scheduling continues.

## 13. Action Status Model

Recommended expanded Action statuses:

```text
pending
ready
waiting_lease
leased
running
success
failed
waiting_approval
suspended
pruned
skipped
```

Rules:

```text
pending / ready / waiting_lease / suspended
  may become pruned

running
  should not be directly pruned; it may request cancellation if backend supports safe cancellation

success / failed
  are historical states and should not be rewritten

waiting_approval
  may become ready, skipped, or remain waiting_approval
```

## 14. Docker Decision

Docker-based execution isolation is valuable, but it should not be implemented first.

Decision:

```text
Do not introduce Docker execution in the initial paper-stage implementation.
```

Rationale:

```text
The current research core is PTT-DAG planning, multi-agent orchestration,
lease arbitration, Target Blackboard truth synchronization, and dynamic DAG updates.
Docker sandboxing is an execution hardening layer and may distract from the core loop.
```

Still, the execution layer should be designed so Docker can be added later:

```text
OperatorRuntime
  -> BackendSelector
      -> MockExecutionBackend
      -> LocalProcessBackend
      -> ContainerExecutionBackend
      -> RemoteHexStrikeBackend
```

Available backend options:

```text
1. MockExecutionBackend
2. LocalProcessBackend for a very small set of low-risk tools
3. ContainerExecutionBackend after the architecture is stable, if needed
4. Remote execution backend only when a future deployment explicitly requires it
```

Current project decision recorded on 2026-07-30:

```text
XuanJiPT executes repository Operators and tools locally through
LocalProcessBackend. Remote HexStrike/MCP is not part of the selected runtime
path and is not a prerequisite for completing Stage 4. Docker remains optional
and postponed.
```

## 15. Implementation Roadmap

### Stage 1: LangGraph wrapper around current planning

Goal:

```text
User message -> IntentAgent -> PlannerAgent -> ReviewerAgent -> PTT tree output
```

No real execution.

### Stage 2: BlackboardDelta and dynamic PTT-DAG update

Goal:

```text
Mock Action execution -> BlackboardDelta -> TargetBlackboard -> ReplanAgent -> DAGPatchEngine
```

This is the most important research loop.

Stage 2 first-step contract:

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

Clarifications:

- The Stage 1 prompt already constrains the expected PTT tree format, but Stage
  2 still needs a programmatic structure/template conformance gate before
  runtime use. Prompt constraints are not a runtime trust boundary.
- Mock Action execution in Stage 2 does not mean real scanning, exploitation,
  credential testing, or external tool execution. It exists only to generate
  deterministic, controlled observations so the BlackboardDelta, Target
  Blackboard, pruning, patching, and revalidation loop can be verified before
  real adapters are introduced.
- ReplanAgent does not regenerate the full PTT-DAG from the user request. It
  reads the latest Blackboard summary and recent deltas, then proposes a
  constrained DAGPatchProposal such as pruning, suspension, resume, input
  updates, or template-backed additions.
- ReplanAgent must not directly mutate the DAG. DAG changes are applied only by
  DAGPatchEngine, and every applied patch must be followed by
  validate_ptt_dag.
- Stage 2 must not require Stage 1 prompt wording, schema shape, or planning
  behavior to change. Any adaptation from Stage 1 ptt_tree to internal PTT-DAG
  belongs at the Stage 2 boundary.

### Stage 3: Lease arbitration and HITL

Goal:

```text
ready Action -> ArbiterAgent -> LeaseManager -> HITL Gate -> ExecutionAgent
```

Status: closed on 2026-07-30.

Implemented boundary:

```text
ready Action
  -> MinimalExecutionGate
  -> ArbiterAgent
  -> approval_locked lease and explicit reviewer decision when required
  -> current-truth execution lease
  -> LeasedExecutionAgent
  -> verified BlackboardDelta
  -> lease release
```

The first implementation is deterministic and in-memory. Shared reads may
coexist, while exclusive probe/write and approval locks conflict at overlapping
scope. Approval decisions require reviewer and reason, become stale when the
TargetBlackboard truth version changes, and never contain Action parameters,
credentials, payloads, or raw commands. Waiting for approval or a lease is a
visible paused outcome rather than a runtime crash.

Closure evidence:

```text
27 Stage 3 tests
17 selected Stage 2 regression tests
74 total tests
approval-complete and no-approval CLI smoke paths
```

Stage 4 must use this boundary and may not call a new adapter or backend by
bypassing lease ownership, current-truth validation, or required HITL.

### Stage 4: Operator Runtime and local execution backend

Goal:

```text
Operator -> Adapter -> backend -> parsed result -> BlackboardDelta
```

Use only low-risk tools first.

### Stage 5: Reporting and evidence

Goal:

```text
PTT-DAG history + blackboard truth + pruning events + evidence -> report
```

### Stage 6: Unified LangGraph runtime

Goal:

```text
Intent -> Planner -> Reviewer -> Stage 3 execution cycle
  -> checkpointed approval interrupt/resume
  -> EvidenceAgent -> ReportAgent -> END
```

The sealed Stage 3 scheduler, arbitration, approval, execution, and replanning
loop is mounted as a composite execution node. Stage 6 does not duplicate or
rewrite its business rules. `thread_id` is required for checkpoint identity;
the local MVP uses LangGraph `InMemorySaver`, while durable cross-process
storage remains deferred.

## 16. Non-Negotiable Constraints

```text
LLM must not generate shell commands.
LLM must not directly select real tools.
LLM can only propose Route, Technique, Operator, or DAGPatchProposal.
Action must come from Operator Template.
Tool command must be built only by Adapter.
PTT-DAG must pass validation before execution.
High-risk Action must pass HITL.
Execution must pass LeaseManager arbitration.
Every Action result must produce BlackboardDelta.
TargetBlackboard is the only truth source.
Every DAG patch must be revalidated.
Dynamic pruning must not rewrite historical execution states.
Docker execution is postponed until the core architecture is stable.
```
