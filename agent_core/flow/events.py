"""Persistent event recording and in-process replay/live delivery."""

from __future__ import annotations

from dataclasses import replace
from queue import Empty, Full, Queue
from threading import RLock
from typing import Any, Callable, Iterable, Mapping, Protocol

from .models import FlowEvent, NewFlowEvent
from .store import FlowStore, UnitOfWork


REDACTED = "[REDACTED]"
SENSITIVE_KEY_PARTS = (
    "password",
    "secret",
    "token",
    "credential",
    "authorization",
    "private_key",
    "cookie",
)

TERMINAL_FLOW_STATUSES = frozenset({"stopped", "finished", "failed"})
NATIVE_FLOW_TOOL_EVENT_TYPES = frozenset(
    {
        "flow.status_changed",
        "flow.subtasks_patch_requested",
        "input.received",
    }
)


class RuntimeEventSink(Protocol):
    def emit(self, event: NewFlowEvent) -> FlowEvent:
        ...


class SubscriptionClosed(RuntimeError):
    pass


class SubscriptionOverflow(SubscriptionClosed):
    def __init__(
        self,
        flow_id: str,
        *,
        last_delivered_sequence: int,
        overflow_sequence: int,
    ) -> None:
        self.flow_id = flow_id
        self.last_delivered_sequence = int(last_delivered_sequence)
        self.overflow_sequence = int(overflow_sequence)
        super().__init__(
            "subscriber_overflow: "
            f"flow_id={flow_id}, "
            f"last_delivered_sequence={last_delivered_sequence}, "
            f"overflow_sequence={overflow_sequence}"
        )


class EventSubscription:
    def __init__(
        self,
        flow_id: str,
        *,
        after_sequence: int,
        queue_size: int,
        on_close: Callable[[EventSubscription], None],
    ) -> None:
        if queue_size <= 0:
            raise ValueError("queue_size must be positive")
        self.flow_id = flow_id
        self.last_delivered_sequence = int(after_sequence)
        self._queue: Queue[FlowEvent] = Queue(maxsize=int(queue_size))
        self._on_close = on_close
        self._lock = RLock()
        self._closed = False
        self._diagnostic: SubscriptionClosed | None = None

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def diagnostic(self) -> SubscriptionClosed | None:
        with self._lock:
            return self._diagnostic

    def get(self, *, timeout: float | None = None) -> FlowEvent:
        try:
            return self._queue.get(timeout=timeout)
        except Empty as exc:
            with self._lock:
                if self._diagnostic is not None:
                    raise self._diagnostic
                if self._closed:
                    raise SubscriptionClosed(
                        f"event subscription is closed: {self.flow_id}"
                    ) from exc
            raise TimeoutError("no Flow event available") from exc

    def close(self) -> None:
        should_notify = False
        with self._lock:
            if not self._closed:
                self._closed = True
                should_notify = True
        if should_notify:
            self._on_close(self)

    def _deliver(self, event: FlowEvent) -> bool:
        should_notify = False
        with self._lock:
            if self._closed or event.sequence <= self.last_delivered_sequence:
                return False
            try:
                self._queue.put_nowait(event)
            except Full:
                self._diagnostic = SubscriptionOverflow(
                    self.flow_id,
                    last_delivered_sequence=self.last_delivered_sequence,
                    overflow_sequence=event.sequence,
                )
                self._closed = True
                should_notify = True
            else:
                self.last_delivered_sequence = event.sequence
                return True
        if should_notify:
            self._on_close(self)
        return False

    def __enter__(self) -> EventSubscription:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


class FlowEventBus:
    def __init__(
        self,
        store: FlowStore,
        *,
        default_queue_size: int = 256,
        replay_loader: Callable[[str, int], list[FlowEvent]] | None = None,
    ) -> None:
        if default_queue_size <= 0:
            raise ValueError("default_queue_size must be positive")
        self.store = store
        self.default_queue_size = int(default_queue_size)
        self._replay_loader = replay_loader or (
            lambda flow_id, after_sequence: store.read_events(
                flow_id,
                after_sequence=after_sequence,
            )
        )
        self._lock = RLock()
        self._subscriptions: dict[str, set[EventSubscription]] = {}
        self._closed = False

    def subscribe(
        self,
        flow_id: str,
        *,
        after_sequence: int = 0,
        queue_size: int | None = None,
    ) -> EventSubscription:
        if not str(flow_id).strip():
            raise ValueError("flow_id is required")
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        with self._lock:
            if self._closed:
                raise RuntimeError("FlowEventBus is closed")
            subscription = EventSubscription(
                str(flow_id),
                after_sequence=int(after_sequence),
                queue_size=queue_size or self.default_queue_size,
                on_close=self._remove,
            )
            self._subscriptions.setdefault(str(flow_id), set()).add(subscription)
            try:
                historical = self._replay_loader(str(flow_id), int(after_sequence))
                for event in historical:
                    subscription._deliver(event)
            except BaseException:
                subscription.close()
                raise
            return subscription

    def publish_many(self, events: Iterable[FlowEvent]) -> tuple[FlowEvent, ...]:
        ordered = tuple(sorted(events, key=lambda event: event.sequence))
        with self._lock:
            if self._closed:
                return ()
            for event in ordered:
                for subscription in tuple(
                    self._subscriptions.get(event.flow_id, ())
                ):
                    subscription._deliver(event)
        return ordered

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            subscriptions = [
                subscription
                for values in self._subscriptions.values()
                for subscription in values
            ]
            self._subscriptions.clear()
        for subscription in subscriptions:
            subscription.close()

    def _remove(self, subscription: EventSubscription) -> None:
        with self._lock:
            values = self._subscriptions.get(subscription.flow_id)
            if values is None:
                return
            values.discard(subscription)
            if not values:
                self._subscriptions.pop(subscription.flow_id, None)


class PersistentEventSink:
    def __init__(
        self,
        store: FlowStore,
        bus: FlowEventBus,
        *,
        max_text_chars: int = 4096,
        max_items: int = 100,
        max_depth: int = 8,
    ) -> None:
        self.store = store
        self.bus = bus
        self.max_text_chars = int(max_text_chars)
        self.max_items = int(max_items)
        self.max_depth = int(max_depth)

    def record(self, uow: UnitOfWork, event: NewFlowEvent) -> FlowEvent:
        sanitized = replace(
            event,
            payload=sanitize_payload(
                event.payload,
                max_text_chars=self.max_text_chars,
                max_items=self.max_items,
                max_depth=self.max_depth,
            ),
        )
        return uow.events.append(sanitized)

    def publish_committed(self, uow: UnitOfWork) -> tuple[FlowEvent, ...]:
        if uow._entered:
            raise RuntimeError("cannot publish Flow events before database commit")
        events = tuple(uow.committed_events)
        self.bus.publish_many(events)
        return events

    def emit(self, event: NewFlowEvent) -> FlowEvent:
        with self.store.unit_of_work() as uow:
            recorded = self.record(uow, event)
        self.publish_committed(uow)
        return recorded

    def emit_many(self, events: Iterable[NewFlowEvent]) -> tuple[FlowEvent, ...]:
        with self.store.unit_of_work() as uow:
            recorded = tuple(self.record(uow, event) for event in events)
        self.publish_committed(uow)
        return recorded


def sanitize_payload(
    value: Any,
    *,
    max_text_chars: int = 4096,
    max_items: int = 100,
    max_depth: int = 8,
    _depth: int = 0,
) -> Any:
    if _depth >= max_depth:
        return "[TRUNCATED:DEPTH]"
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        entries = list(value.items())
        for key, item in entries[: max(0, max_items)]:
            key_text = str(key).casefold()
            result[key] = (
                REDACTED
                if any(part in key_text for part in SENSITIVE_KEY_PARTS)
                else sanitize_payload(
                    item,
                    max_text_chars=max_text_chars,
                    max_items=max_items,
                    max_depth=max_depth,
                    _depth=_depth + 1,
                )
            )
        if len(entries) > max_items:
            result["_truncated_items"] = len(entries) - max_items
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [
            sanitize_payload(
                item,
                max_text_chars=max_text_chars,
                max_items=max_items,
                max_depth=max_depth,
                _depth=_depth + 1,
            )
            for item in items[: max(0, max_items)]
        ]
        if len(items) > max_items:
            result.append(f"[TRUNCATED:{len(items) - max_items} ITEMS]")
        return result
    if isinstance(value, str) and len(value) > max_text_chars:
        retained = value[: max(0, max_text_chars)]
        return f"{retained}[TRUNCATED:{len(value) - len(retained)}]"
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return sanitize_payload(
        repr(value),
        max_text_chars=max_text_chars,
        max_items=max_items,
        max_depth=max_depth,
        _depth=_depth + 1,
    )
