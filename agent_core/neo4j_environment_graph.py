"""Neo4j-backed EnvironmentGraphStore adapter."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from .environment_graph import EnvironmentGraphStore


DriverFactory = Callable[..., Any]


class Neo4jEnvironmentGraphStore(EnvironmentGraphStore):
    def __init__(
        self,
        *,
        driver: Any,
        database: str = "neo4j",
    ) -> None:
        self.driver = driver
        self.database = database or "neo4j"

    @classmethod
    def from_config(
        cls,
        *,
        uri: str,
        username: str | None = None,
        password: str | None = None,
        database: str = "neo4j",
        driver_factory: DriverFactory | None = None,
    ) -> "Neo4jEnvironmentGraphStore":
        if not uri:
            raise ValueError("Neo4j URI is required")
        factory = driver_factory or _default_driver_factory()
        auth = (username, password) if username and password else None
        return cls(driver=factory(uri, auth=auth), database=database)

    @classmethod
    def from_env(
        cls,
        *,
        env_path: str | Path = ".env",
        driver_factory: DriverFactory | None = None,
    ) -> "Neo4jEnvironmentGraphStore":
        env_values = _load_env_file(env_path)
        return cls.from_config(
            uri=_env_value("NEO4J_URI", env_values) or "neo4j://127.0.0.1:7687",
            username=_env_value("NEO4J_USERNAME", env_values),
            password=_env_value("NEO4J_PASSWORD", env_values),
            database=_env_value("NEO4J_DATABASE", env_values) or "neo4j",
            driver_factory=driver_factory,
        )

    def ensure_constraints(self) -> None:
        with self.driver.session(database=self.database) as session:
            for statement in CONSTRAINT_STATEMENTS:
                session.run(statement)

    def get_target_snapshot(self, target: str) -> dict[str, Any]:
        target = str(target)
        with self.driver.session(database=self.database) as session:
            record = session.execute_read(_read_target_snapshot, target)
        if not record:
            return {
                "target": target,
                "asset": {"host": target},
                "services": [],
                "facts": {},
                "findings": [],
            }
        asset = dict(record.get("asset") or {"host": target})
        services = [dict(item) for item in record.get("services", []) if item]
        findings = [dict(item) for item in record.get("findings", []) if item]
        facts = dict(record.get("facts") or {})
        return {
            "target": target,
            "asset": asset,
            "services": services,
            "facts": facts,
            "findings": findings,
        }

    def commit_blackboard_deltas(
        self,
        task_id: str,
        deltas: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with self.driver.session(database=self.database) as session:
            for delta in deltas:
                session.execute_write(_commit_delta, task_id, delta)
        return {"task_id": task_id, "committed_delta_count": len(deltas)}


CONSTRAINT_STATEMENTS = (
    "CREATE CONSTRAINT target_id IF NOT EXISTS FOR (t:Target) REQUIRE t.id IS UNIQUE",
    (
        "CREATE CONSTRAINT service_identity IF NOT EXISTS "
        "FOR (s:Service) REQUIRE (s.target, s.port, s.protocol) IS UNIQUE"
    ),
    (
        "CREATE CONSTRAINT task_id IF NOT EXISTS "
        "FOR (task:Task) REQUIRE task.task_id IS UNIQUE"
    ),
    (
        "CREATE CONSTRAINT finding_key IF NOT EXISTS "
        "FOR (f:Finding) REQUIRE f.finding_key IS UNIQUE"
    ),
    (
        "CREATE CONSTRAINT blackboard_delta_id IF NOT EXISTS "
        "FOR (d:BlackboardDelta) REQUIRE d.delta_id IS UNIQUE"
    ),
)


def _read_target_snapshot(tx: Any, target: str) -> dict[str, Any] | None:
    result = tx.run(
        """
        MATCH (t:Target {id: $target})
        OPTIONAL MATCH (t)-[:HAS_SERVICE]->(s:Service)
        OPTIONAL MATCH (t)-[:HAS_FINDING]->(f:Finding)
        RETURN t {.*} AS asset,
               [item IN collect(DISTINCT s {.*}) WHERE item IS NOT NULL] AS services,
               [item IN collect(DISTINCT f {.*}) WHERE item IS NOT NULL] AS findings,
               coalesce(t.facts, {}) AS facts
        """,
        target=target,
    )
    return result.single()


def _commit_delta(tx: Any, task_id: str, delta: dict[str, Any]) -> None:
    delta_id = _delta_id(task_id, delta)
    tx.run(
        """
        MERGE (task:Task {task_id: $task_id})
        MERGE (d:BlackboardDelta {delta_id: $delta_id})
        SET d += $delta_props
        MERGE (task)-[:COMMITTED_DELTA]->(d)
        """,
        task_id=task_id,
        delta_id=delta_id,
        delta_props=_safe_props(delta),
    )
    for fact in list(delta.get("facts_added", [])) + list(delta.get("facts_updated", [])):
        if fact.get("type") in {"service", "open_port"}:
            _merge_service_fact(tx, delta_id, fact)
        elif fact.get("type") == "fact":
            _merge_target_fact(tx, delta_id, fact)
    for finding in delta.get("findings", []):
        _merge_finding(tx, delta_id, finding)


def _merge_service_fact(tx: Any, delta_id: str, fact: dict[str, Any]) -> None:
    target = str(fact.get("target") or "unknown")
    protocol = str(fact.get("protocol") or "tcp")
    port = int(fact.get("port") or 0)
    service_props = {
        key: value
        for key, value in fact.items()
        if key not in {"type", "target"} and value is not None
    }
    tx.run(
        """
        MERGE (t:Target {id: $target})
        SET t.host = coalesce(t.host, $target)
        MERGE (s:Service {target: $target, port: $port, protocol: $protocol})
        SET s += $service_props
        MERGE (t)-[:HAS_SERVICE]->(s)
        WITH s
        MATCH (d:BlackboardDelta {delta_id: $delta_id})
        MERGE (d)-[:ADDED_FACT]->(s)
        """,
        target=target,
        port=port,
        protocol=protocol,
        service_props=service_props,
        delta_id=delta_id,
    )


def _merge_target_fact(tx: Any, delta_id: str, fact: dict[str, Any]) -> None:
    target = str(fact.get("target") or "unknown")
    key = str(fact.get("name") or fact.get("key") or "fact")
    value = fact.get("value")
    tx.run(
        """
        MERGE (t:Target {id: $target})
        SET t += $target_props
        WITH t
        MATCH (d:BlackboardDelta {delta_id: $delta_id})
        MERGE (d)-[:ADDED_FACT]->(t)
        """,
        target=target,
        target_props={key: value},
        delta_id=delta_id,
    )


def _merge_finding(tx: Any, delta_id: str, finding: dict[str, Any]) -> None:
    target = str(finding.get("target") or "unknown")
    finding_key = str(
        finding.get("finding_id")
        or finding.get("cve_id")
        or f"{target}:{finding.get('finding_type', 'finding')}"
    )
    tx.run(
        """
        MERGE (t:Target {id: $target})
        MERGE (f:Finding {finding_key: $finding_key})
        SET f += $finding_props
        MERGE (t)-[:HAS_FINDING]->(f)
        WITH f
        MATCH (d:BlackboardDelta {delta_id: $delta_id})
        MERGE (d)-[:ADDED_FACT]->(f)
        """,
        target=target,
        finding_key=finding_key,
        finding_props=_safe_props(finding),
        delta_id=delta_id,
    )


def _delta_id(task_id: str, delta: dict[str, Any]) -> str:
    source = str(delta.get("source_action_id") or "unknown")
    version = delta.get("truth_version_after", "pending")
    return f"{task_id}:{source}:{version}"


def _safe_props(data: dict[str, Any]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            props[key] = value
    return props


def _default_driver_factory() -> DriverFactory:
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:
        raise RuntimeError(
            "Neo4j Python driver is not installed. Install it with: pip install neo4j"
        ) from exc
    return GraphDatabase.driver


def _load_env_file(env_path: str | Path) -> dict[str, str]:
    path = Path(env_path)
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _env_value(key: str, env_values: dict[str, str]) -> str | None:
    return env_values.get(key) or os.environ.get(key)
