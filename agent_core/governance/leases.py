"""Stage 3 lease lifecycle and in-memory conflict arbitration."""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import count
from typing import Any, Callable

from knowledge_base.loaders import load_yaml


class LeaseManager(ABC):
    @abstractmethod
    def acquire(
        self,
        request: dict[str, Any],
        *,
        current_truth_version: int,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        ...

    @abstractmethod
    def release(self, lease_id: str, *, reason: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def expire_stale(self) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    def get(self, lease_id: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    def active_leases(self) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    def events(self) -> list[dict[str, Any]]:
        ...


class InMemoryLeaseManager(LeaseManager):
    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
        lease_policy: dict[str, Any] | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        lease_id_sequence = count(1)
        self._id_factory = id_factory or (
            lambda: f"lease-{next(lease_id_sequence):04d}"
        )
        self._policy = lease_policy or load_yaml(
            "knowledge_base/policies/lease_policy.yaml"
        )
        self._leases: dict[str, dict[str, Any]] = {}
        self._events: list[dict[str, Any]] = []

    def acquire(
        self,
        request: dict[str, Any],
        *,
        current_truth_version: int,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        requested_truth_version = int(request.get("truth_version", -1))
        if requested_truth_version != int(current_truth_version):
            self._record_event(
                "lease_rejected",
                action_id=str(request.get("action_id") or ""),
                lease_id=None,
                details={
                    "requested_truth_version": requested_truth_version,
                    "current_truth_version": int(current_truth_version),
                },
            )
            return {
                "acquired": False,
                "reason": "stale_truth_version",
                "conflicts": [],
                "lease": None,
            }

        conflicting_ids = [
            lease["lease_id"]
            for lease in self._leases.values()
            if lease.get("status") == "active" and _leases_conflict(request, lease)
        ]
        if conflicting_ids:
            self._record_event(
                "lease_rejected",
                action_id=str(request.get("action_id") or ""),
                lease_id=None,
                details={
                    "reason": "lease_conflict",
                    "conflicts": conflicting_ids,
                },
            )
            return {
                "acquired": False,
                "reason": "lease_conflict",
                "conflicts": conflicting_ids,
                "lease": None,
            }

        now = _utc(self._clock())
        ttl = ttl_seconds if ttl_seconds is not None else self._default_ttl(request)
        lease_id = self._id_factory()
        lease = {
            "lease_id": lease_id,
            "action_id": str(request.get("action_id") or ""),
            "agent_id": str(request.get("agent_id") or ""),
            "target_id": str(request.get("target_id") or ""),
            "resource_key": str(request.get("resource_key") or ""),
            "lease_type": str(request.get("lease_type") or ""),
            "conflict_scope": str(request.get("conflict_scope") or ""),
            "risk_level": str(request.get("risk_level") or "low"),
            "truth_version": requested_truth_version,
            "acquired_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=int(ttl))).isoformat(),
            "status": "active",
        }
        self._leases[lease_id] = lease
        self._record_event(
            "lease_acquired",
            action_id=lease["action_id"],
            lease_id=lease_id,
            details={
                "lease_type": lease["lease_type"],
                "resource_key": lease["resource_key"],
                "truth_version": requested_truth_version,
            },
        )
        return {
            "acquired": True,
            "reason": "acquired",
            "conflicts": [],
            "lease": deepcopy(lease),
        }

    def release(self, lease_id: str, *, reason: str) -> dict[str, Any]:
        lease = self._leases.get(lease_id)
        if lease is None:
            return {"released": False, "reason": "unknown_lease", "lease": None}
        if lease.get("status") != "active":
            return {
                "released": False,
                "reason": "lease_not_active",
                "lease": deepcopy(lease),
            }

        lease["status"] = "released"
        lease["released_at"] = _utc(self._clock()).isoformat()
        lease["release_reason"] = reason
        self._record_event(
            "lease_released",
            action_id=lease["action_id"],
            lease_id=lease_id,
            details={"reason": reason},
        )
        return {"released": True, "reason": reason, "lease": deepcopy(lease)}

    def expire_stale(self) -> list[dict[str, Any]]:
        now = _utc(self._clock())
        expired: list[dict[str, Any]] = []
        for lease in self._leases.values():
            if lease.get("status") != "active":
                continue
            if datetime.fromisoformat(str(lease["expires_at"])) > now:
                continue
            lease["status"] = "expired"
            lease["expired_at"] = now.isoformat()
            expired.append(deepcopy(lease))
            self._record_event(
                "lease_expired",
                action_id=lease["action_id"],
                lease_id=lease["lease_id"],
                details={"expires_at": lease["expires_at"]},
            )
        return expired

    def get(self, lease_id: str) -> dict[str, Any] | None:
        lease = self._leases.get(lease_id)
        return deepcopy(lease) if lease is not None else None

    def active_leases(self) -> list[dict[str, Any]]:
        return [
            deepcopy(lease)
            for lease in self._leases.values()
            if lease.get("status") == "active"
        ]

    def events(self) -> list[dict[str, Any]]:
        return deepcopy(self._events)

    def _default_ttl(self, request: dict[str, Any]) -> int:
        lease_policy = self._policy.get("lease", {})
        if request.get("lease_type") == "approval_locked":
            return int(lease_policy.get("approval_lock_ttl_seconds", 300))
        return int(lease_policy.get("default_ttl_seconds", 30))

    def _record_event(
        self,
        event_type: str,
        *,
        action_id: str,
        lease_id: str | None,
        details: dict[str, Any],
    ) -> None:
        self._events.append(
            {
                "event_id": f"lease-event-{len(self._events) + 1:04d}",
                "event_type": event_type,
                "action_id": action_id,
                "lease_id": lease_id,
                "timestamp": _utc(self._clock()).isoformat(),
                "details": deepcopy(details),
            }
        )


def _leases_conflict(request: dict[str, Any], active: dict[str, Any]) -> bool:
    request_scope = str(request.get("conflict_scope") or "target")
    active_scope = str(active.get("conflict_scope") or "target")
    if "global" in {request_scope, active_scope}:
        return True
    if str(request.get("target_id") or "") != str(active.get("target_id") or ""):
        return False

    request_type = str(request.get("lease_type") or "")
    active_type = str(active.get("lease_type") or "")
    if request_type == active_type == "shared_read":
        return False

    if "target" in {request_scope, active_scope}:
        return True
    return str(request.get("resource_key") or "") == str(
        active.get("resource_key") or ""
    )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
