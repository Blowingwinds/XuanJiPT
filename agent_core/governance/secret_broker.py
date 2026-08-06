"""Opaque, identity-bound secrets for short-lived backend jobs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Callable
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class SecretRef:
    ref_id: str

    def __post_init__(self) -> None:
        value = str(self.ref_id).strip()
        if not value.startswith("secret://") or len(value) <= len("secret://"):
            raise ValueError("secret reference must use an opaque secret:// ID")
        object.__setattr__(self, "ref_id", value)

    def __str__(self) -> str:
        return self.ref_id


@dataclass(frozen=True, slots=True)
class SecretGrant:
    ref: SecretRef
    flow_id: str
    task_id: str
    action_id: str
    backend_id: str
    field: str
    expires_at: datetime
    one_shot: bool = True

    def __post_init__(self) -> None:
        for value, name in (
            (self.flow_id, "flow_id"),
            (self.task_id, "task_id"),
            (self.action_id, "action_id"),
            (self.backend_id, "backend_id"),
            (self.field, "field"),
        ):
            if not str(value).strip():
                raise ValueError(f"{name} is required")
        if self.expires_at.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")


@dataclass(frozen=True, slots=True, repr=False)
class SecretLease:
    ref: SecretRef
    value: str = field(repr=False)

    def __repr__(self) -> str:
        return f"SecretLease(ref={self.ref.ref_id!r}, value='[REDACTED]')"


@dataclass(slots=True)
class _SecretEntry:
    grant: SecretGrant
    value: str
    consumed: bool = False


class SecretBroker:
    """Process-local broker; plaintext never crosses a persistence boundary."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._entries: dict[str, _SecretEntry] = {}
        self._lock = RLock()

    def issue(
        self,
        *,
        value: str,
        flow_id: str,
        task_id: str,
        action_id: str,
        backend_id: str,
        field: str,
        ttl_seconds: int,
        one_shot: bool = True,
    ) -> SecretGrant:
        secret = str(value)
        if not secret:
            raise ValueError("secret value is required")
        ttl = int(ttl_seconds)
        if isinstance(ttl_seconds, bool) or ttl <= 0:
            raise ValueError("ttl_seconds must be positive")
        now = self._now()
        grant = SecretGrant(
            ref=SecretRef(f"secret://{uuid4().hex}"),
            flow_id=str(flow_id).strip(),
            task_id=str(task_id).strip(),
            action_id=str(action_id).strip(),
            backend_id=str(backend_id).strip(),
            field=str(field).strip(),
            expires_at=now + timedelta(seconds=ttl),
            one_shot=bool(one_shot),
        )
        with self._lock:
            self._entries[grant.ref.ref_id] = _SecretEntry(grant, secret)
        return grant

    def resolve_for_job(
        self,
        ref: SecretRef | str,
        *,
        flow_id: str,
        task_id: str,
        action_id: str,
        backend_id: str,
        field: str,
    ) -> SecretLease:
        reference = ref if isinstance(ref, SecretRef) else SecretRef(str(ref))
        identity = (
            str(flow_id),
            str(task_id),
            str(action_id),
            str(backend_id),
            str(field),
        )
        with self._lock:
            entry = self._entries.get(reference.ref_id)
            if entry is None:
                raise ValueError("unknown secret reference")
            grant = entry.grant
            expected = (
                grant.flow_id,
                grant.task_id,
                grant.action_id,
                grant.backend_id,
                grant.field,
            )
            if identity != expected:
                raise ValueError("secret binding mismatch")
            if self._now() >= grant.expires_at:
                raise ValueError("secret grant expired")
            if grant.one_shot and entry.consumed:
                raise ValueError("secret grant already consumed")
            if grant.one_shot:
                entry.consumed = True
            return SecretLease(reference, entry.value)

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("secret broker clock must be timezone-aware")
        return value.astimezone(timezone.utc)
