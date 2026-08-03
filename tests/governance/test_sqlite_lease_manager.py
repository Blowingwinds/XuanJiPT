from __future__ import annotations

from datetime import datetime, timedelta, timezone

from agent_core.sqlite_lease_manager import SQLiteLeaseManager


class MutableClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 7, 31, 8, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now += timedelta(seconds=seconds)


def _request(
    lease_type: str,
    *,
    action_id: str = "action-001",
    target_id: str = "192.0.2.10",
    resource_key: str = "host:192.0.2.10",
    conflict_scope: str = "target",
    truth_version: int = 3,
):
    return {
        "action_id": action_id,
        "agent_id": "ExecutionAgent",
        "target_id": target_id,
        "resource_key": resource_key,
        "lease_type": lease_type,
        "conflict_scope": conflict_scope,
        "risk_level": "medium",
        "truth_version": truth_version,
    }


def test_active_lease_is_visible_to_a_second_manager(tmp_path) -> None:
    path = tmp_path / "leases.sqlite"
    first = SQLiteLeaseManager(path, namespace="flow-001")
    second = SQLiteLeaseManager(path, namespace="flow-001")

    acquired = first.acquire(_request("shared_read"), current_truth_version=3)
    observed = second.get(acquired["lease"]["lease_id"])

    assert acquired["acquired"] is True
    assert observed is not None
    assert observed["status"] == "active"
    assert observed["fencing_token"] == acquired["lease"]["fencing_token"]


def test_exclusive_lease_conflicts_across_manager_instances(tmp_path) -> None:
    path = tmp_path / "leases.sqlite"
    first = SQLiteLeaseManager(path, namespace="flow-001")
    second = SQLiteLeaseManager(path, namespace="flow-001")

    active = first.acquire(_request("exclusive_probe"), current_truth_version=3)
    rejected = second.acquire(
        _request("shared_read", action_id="action-002"),
        current_truth_version=3,
    )

    assert rejected["acquired"] is False
    assert rejected["reason"] == "lease_conflict"
    assert rejected["conflicts"] == [active["lease"]["lease_id"]]


def test_shared_reads_are_compatible_and_fencing_tokens_increase(tmp_path) -> None:
    manager = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-001")

    first = manager.acquire(_request("shared_read"), current_truth_version=3)
    second = manager.acquire(
        _request("shared_read", action_id="action-002"),
        current_truth_version=3,
    )

    assert second["acquired"] is True
    assert second["lease"]["fencing_token"] > first["lease"]["fencing_token"]


def test_namespaces_isolate_identical_target_leases(tmp_path) -> None:
    path = tmp_path / "leases.sqlite"
    first_flow = SQLiteLeaseManager(path, namespace="flow-001")
    second_flow = SQLiteLeaseManager(path, namespace="flow-002")

    first_flow.acquire(_request("exclusive_write"), current_truth_version=3)
    acquired = second_flow.acquire(_request("exclusive_write"), current_truth_version=3)

    assert acquired["acquired"] is True


def test_stale_truth_version_is_rejected_and_audited(tmp_path) -> None:
    manager = SQLiteLeaseManager(tmp_path / "leases.sqlite", namespace="flow-001")

    rejected = manager.acquire(
        _request("shared_read", truth_version=2),
        current_truth_version=3,
    )

    assert rejected == {
        "acquired": False,
        "reason": "stale_truth_version",
        "conflicts": [],
        "lease": None,
    }
    assert manager.events()[-1]["event_type"] == "lease_rejected"
    assert manager.events()[-1]["details"] == {
        "requested_truth_version": 2,
        "current_truth_version": 3,
    }


def test_release_is_visible_to_other_manager_and_allows_next_acquire(tmp_path) -> None:
    path = tmp_path / "leases.sqlite"
    first = SQLiteLeaseManager(path, namespace="flow-001")
    second = SQLiteLeaseManager(path, namespace="flow-001")
    acquired = first.acquire(_request("exclusive_write"), current_truth_version=3)

    released = second.release(acquired["lease"]["lease_id"], reason="complete")
    replacement = first.acquire(
        _request("exclusive_write", action_id="action-002"),
        current_truth_version=3,
    )

    assert released["released"] is True
    assert first.get(acquired["lease"]["lease_id"])["status"] == "released"
    assert replacement["acquired"] is True


def test_expired_lease_is_recovered_transactionally_before_acquire(tmp_path) -> None:
    clock = MutableClock()
    path = tmp_path / "leases.sqlite"
    first = SQLiteLeaseManager(path, namespace="flow-001", clock=clock)
    second = SQLiteLeaseManager(path, namespace="flow-001", clock=clock)
    expired = first.acquire(
        _request("exclusive_probe"),
        current_truth_version=3,
        ttl_seconds=5,
    )
    clock.advance(6)

    replacement = second.acquire(
        _request("exclusive_probe", action_id="action-002"),
        current_truth_version=3,
    )

    assert replacement["acquired"] is True
    assert first.get(expired["lease"]["lease_id"])["status"] == "expired"
    assert any(event["event_type"] == "lease_expired" for event in first.events())


def test_active_leases_and_events_are_namespace_scoped(tmp_path) -> None:
    path = tmp_path / "leases.sqlite"
    first = SQLiteLeaseManager(path, namespace="flow-001")
    second = SQLiteLeaseManager(path, namespace="flow-002")

    first.acquire(_request("shared_read"), current_truth_version=3)
    second.acquire(_request("shared_read"), current_truth_version=3)

    assert len(first.active_leases()) == 1
    assert len(second.active_leases()) == 1
    assert all(event["namespace"] == "flow-001" for event in first.events())
    assert all(event["namespace"] == "flow-002" for event in second.events())
