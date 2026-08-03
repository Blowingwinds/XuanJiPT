# XuanJiPT Package Architecture

## Purpose

This document defines the canonical package ownership after the Phase 1.5
reorganization. Compatibility modules remain at older `agent_core.*` paths,
but new implementation work must use the domain packages below.

## Canonical Domains

```text
agent_core/
  flow/             durable Flow models, storage, service, worker, recovery
  governance/       approvals, leases, conflict policy, fencing
  blackboard/       BlackboardDelta, TargetBlackboard, summaries, graph commit
  execution/        Operator/Action runtime, gates, binders, local runners
  evidence/         reference-only evidence records and future blob storage
  reporting/        Stage 5 report assembly, models, serializers, legacy PDF
  orchestration/    Stage 2-6 runtime composition and compatibility CLIs
  agents/           Agent implementations

tool_library/
  adapters/         controlled typed tool adapters
  backends/         Docker/service/job execution implementations
  execution_models.py
  atomic_adapter.py

tests/
  architecture/     import and package-boundary contracts
  flow/             Flow application behavior
  governance/       lease, approval, and conflict behavior
  execution/        adapters, backends, and Operator integration
  live/             future real-service and Docker-daemon acceptance tests
```

## Dependency Direction

```text
Flow / Orchestration / Agents
  -> Governance + Blackboard + Execution
  -> tool_library contracts and backends

Reporting
  -> Evidence + Blackboard

tool_library
  -> Python standard library and tool-library contracts only
```

`tool_library` must not import `agent_core`. Adapters and backends do not write
Flow state or TargetBlackboard. They return typed results to the governed
execution boundary.

## Compatibility Policy

Existing imports such as `agent_core.flow_service`,
`agent_core.lease_manager`, `agent_core.operator_runtime`, and
`agent_core.stage6_runtime` are compatibility facades. They re-export objects
from the canonical domain modules so current callers continue to work.

New code must import canonical paths, for example:

```python
from agent_core.flow.service import FlowService
from agent_core.governance.leases import LeaseManager
from agent_core.execution.operator_runtime import OperatorRuntime
from agent_core.orchestration.stage6_runtime import Stage6Runtime
```

Compatibility facades contain no business logic. They may be removed only in
a separately versioned migration after all external callers have moved.

## Legacy Boundary

The old mock `execution_loop.py`, `orchestrator.py`, and
`agents/execution_agent.py` still reference retired `tool_library` modules.
They are not production entry points and were deliberately not redesigned as
part of this structural refactor. Future cleanup must characterize or remove
that legacy path separately; full tool migration must not depend on it.

## Placement Rules For Full Tool Migration

- Flow-native commands go under `agent_core/flow/`.
- Approval, secret, lease, scope, and egress decisions go under
  `agent_core/governance/`.
- Job state and governed execution coordination go under
  `agent_core/execution/`.
- Evidence metadata and blobs go under `agent_core/evidence/`.
- Stage composition and PentAGI native-operation mappings go under
  `agent_core/orchestration/`.
- Tool adapters, backend clients, parsers, recipes, and catalogs stay under
  `tool_library/`.
- New tests go into the matching domain directory, not directly under
  `tests/`.
