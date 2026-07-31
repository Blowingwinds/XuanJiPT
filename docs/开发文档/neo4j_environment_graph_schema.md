# Neo4j Environment Graph Schema

Last updated: 2026-07-13

## Role In The Project

Neo4j is the long-term environment graph store for target knowledge.

It is part of the broader target-blackboard system, but it is not the
short-term task blackboard itself:

```text
ReconAgent
  -> controlled probe runner
  -> BlackboardDelta
  -> TargetBlackboard for current task truth
  -> verified delta commit boundary
  -> Neo4j EnvironmentGraphStore
```

The runtime rule is:

- `TargetBlackboard` holds current-task observations, recent deltas, and
  `truth_version`.
- `BlackboardDelta` records what one Action observed or changed.
- Neo4j stores verified, committable environment facts for reuse by later
  tasks.
- Unverified deltas, missing-input deltas, rejected observations, exploit
  payloads, and credential attempts must not be written into Neo4j.

## Labels

### `Target`

Represents one authorized assessment target.

Identity:

- `id`: target identity, currently the host or IP string.

Core properties:

- `host`: host or IP string.
- Additional primitive facts may be attached when a generic target fact is
  committed.

Example:

```cypher
(:Target {id: "192.168.15.3", host: "192.168.15.3"})
```

### `Service`

Represents a network service or observed open port on a target.

Identity:

- `target`
- `port`
- `protocol`

Core properties:

- `target`: target identity.
- `port`: integer port.
- `protocol`: protocol such as `tcp`.
- `state`: optional state such as `open`.
- `service_name`: optional service name such as `http`.
- `version`: optional observed version or fingerprint.

`open_port` probe facts and `service` probe facts both map to `Service`.
An `open_port` fact may create the node first, then a later service
fingerprint can enrich it.

Example:

```cypher
(:Service {
  target: "192.168.15.3",
  port: 80,
  protocol: "tcp",
  state: "open",
  service_name: "http",
  version: "mock-http-1.0"
})
```

### `Finding`

Represents a structured security observation associated with a target.

Identity:

- `finding_key`: derived from `finding_id`, `cve_id`, or
  `<target>:<finding_type>`.

Typical properties:

- `finding_key`
- `target`
- `finding_id`
- `finding_type`
- `cve_id`
- `severity`
- `evidence`

Finding facts are intended for verified observations only. Speculative or
unverified analysis should remain in the current task blackboard.

### `Task`

Represents one Stage 2 runtime task that committed verified deltas.

Identity:

- `task_id`

Example:

```cypher
(:Task {task_id: "task-recon-modeling"})
```

### `BlackboardDelta`

Represents the commit record for one verified `BlackboardDelta`.

Identity:

- `delta_id`: generated as `<task_id>:<source_action_id>:<truth_version_after>`.

Stored properties are primitive fields from the delta, such as:

- `delta_id`
- `source_action_id`
- `truth_version_after`
- `verified`
- `status`

Nested lists and dictionaries stay in the short-term blackboard structure and
are not stored as scalar node properties.

## Relationships

### `(:Target)-[:HAS_SERVICE]->(:Service)`

Links a target to each observed open port or service.

Created when committing:

- `facts_added[].type == "open_port"`
- `facts_added[].type == "service"`
- `facts_updated[].type == "open_port"`
- `facts_updated[].type == "service"`

### `(:Target)-[:HAS_FINDING]->(:Finding)`

Links a target to verified findings.

Created when committing `delta.findings`.

### `(:Task)-[:COMMITTED_DELTA]->(:BlackboardDelta)`

Records which task committed a delta.

### `(:BlackboardDelta)-[:ADDED_FACT]->(:Service|:Target|:Finding)`

Links a committed delta to the graph entity it created or updated.

For now this relationship covers both added and updated structured facts. If
the project later needs audit-level precision, it can split into
`ADDED_FACT` and `UPDATED_FACT` without changing the store interface.

## Constraints

The adapter installs these constraints through `ensure_constraints()`:

```cypher
CREATE CONSTRAINT target_id IF NOT EXISTS
FOR (t:Target) REQUIRE t.id IS UNIQUE;

CREATE CONSTRAINT service_identity IF NOT EXISTS
FOR (s:Service) REQUIRE (s.target, s.port, s.protocol) IS UNIQUE;

CREATE CONSTRAINT task_id IF NOT EXISTS
FOR (task:Task) REQUIRE task.task_id IS UNIQUE;

CREATE CONSTRAINT finding_key IF NOT EXISTS
FOR (f:Finding) REQUIRE f.finding_key IS UNIQUE;

CREATE CONSTRAINT blackboard_delta_id IF NOT EXISTS
FOR (d:BlackboardDelta) REQUIRE d.delta_id IS UNIQUE;
```

## Runtime Lifecycle

1. Stage 2 initializes a target blackboard from
   `EnvironmentGraphStore.get_target_snapshot(target)`.
2. `ActionParameterInstantiationAgent` fills Action parameters from the
   target blackboard first and graph snapshot second.
3. `ReconAgent` selects ready reconnaissance-safe Actions only.
4. `ReconAgent` calls a `ReconProbeRunner` implementation.
5. The probe runner returns structured `BlackboardDelta` records, not shell
   commands or raw scanner output.
6. `TargetBlackboard` merges the deltas and increments `truth_version`.
7. `ReplanAgent` reads recent deltas and may propose constrained DAG patches.
8. At the commit boundary, `commit_verified_task_deltas(...)` filters for
   `verified=True` deltas and writes only committable facts to Neo4j.

## Current Probe Mapping

The current controlled probe runner is `MockReconProbeRunner`. It is a safe
test implementation of the tool interface and does not execute external
network commands.

Current mappings:

- `op_port_scan`
  - Produces `open_port`.
  - Neo4j node: `Service`.
  - Main properties: `target`, `port`, `protocol`, `state`.
- `op_service_fingerprint`
  - Produces `service`.
  - Neo4j node: `Service`.
  - Main properties: `target`, `port`, `protocol`, `service_name`, `version`.
- Other reconnaissance-safe operators
  - Produce generic target facts.
  - Neo4j node: `Target` property update.

Real probe adapters should be added behind `ReconProbeRunner`, not embedded
inside `ReconAgent`.
