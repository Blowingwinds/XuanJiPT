from __future__ import annotations

from threading import Event, Thread

import pytest

from agent_core.flow_events import (
    FlowEventBus,
    PersistentEventSink,
    SubscriptionClosed,
    SubscriptionOverflow,
    sanitize_payload,
)
from agent_core.flow_models import Flow, NewFlowEvent
from agent_core.flow_store import FlowStore


def _store_with_flow(tmp_path) -> FlowStore:
    store = FlowStore(tmp_path / "flow.sqlite")
    with store.unit_of_work() as uow:
        uow.flows.add(Flow(id="flow-001", title="Assessment"))
    return store


def test_new_subscriber_replays_exactly_after_sequence(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    try:
        first = sink.emit(NewFlowEvent(flow_id="flow-001", event_type="flow.created"))
        second = sink.emit(
            NewFlowEvent(flow_id="flow-001", event_type="flow.status_changed")
        )

        subscription = bus.subscribe("flow-001", after_sequence=first.sequence)

        assert subscription.get(timeout=0.1) == second
        with pytest.raises(TimeoutError):
            subscription.get(timeout=0.01)
    finally:
        bus.close()
        store.close()


def test_event_committed_during_replay_is_delivered_once(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    replay_started = Event()
    event_committed = Event()
    worker_done = Event()
    bus: FlowEventBus

    def replay_loader(flow_id: str, after_sequence: int):
        replay_started.set()
        assert event_committed.wait(timeout=2)
        return store.read_events(flow_id, after_sequence=after_sequence)

    bus = FlowEventBus(store, replay_loader=replay_loader)
    sink = PersistentEventSink(store, bus)

    def commit_at_boundary() -> None:
        assert replay_started.wait(timeout=2)
        with store.unit_of_work() as uow:
            uow.events.append(
                NewFlowEvent(flow_id="flow-001", event_type="task.started")
            )
        event_committed.set()
        bus.publish_many(uow.committed_events)
        worker_done.set()

    worker = Thread(target=commit_at_boundary, daemon=True)
    worker.start()
    try:
        subscription = bus.subscribe("flow-001", after_sequence=0)
        assert worker_done.wait(timeout=2)

        event = subscription.get(timeout=0.1)
        assert event.event_type == "task.started"
        with pytest.raises(TimeoutError):
            subscription.get(timeout=0.01)
    finally:
        worker.join(timeout=2)
        bus.close()
        store.close()


def test_publishing_before_database_commit_is_rejected(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    subscription = bus.subscribe("flow-001", after_sequence=0)
    try:
        with store.unit_of_work() as uow:
            event = sink.record(
                uow,
                NewFlowEvent(flow_id="flow-001", event_type="task.created"),
            )
            with pytest.raises(RuntimeError, match="before database commit"):
                sink.publish_committed(uow)

        assert sink.publish_committed(uow) == (event,)
        assert subscription.get(timeout=0.1) == event
    finally:
        bus.close()
        store.close()


def test_subscriber_close_is_idempotent_and_stops_delivery(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    try:
        subscription = bus.subscribe("flow-001", after_sequence=0)
        subscription.close()
        subscription.close()

        sink.emit(NewFlowEvent(flow_id="flow-001", event_type="flow.finished"))

        assert subscription.closed is True
        with pytest.raises(SubscriptionClosed):
            subscription.get(timeout=0.01)
    finally:
        bus.close()
        store.close()


def test_queue_overflow_closes_with_diagnostic_and_preserves_replay(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    bus = FlowEventBus(store, default_queue_size=1)
    sink = PersistentEventSink(store, bus)
    try:
        subscription = bus.subscribe("flow-001", after_sequence=0)
        first = sink.emit(NewFlowEvent(flow_id="flow-001", event_type="task.started"))
        second = sink.emit(NewFlowEvent(flow_id="flow-001", event_type="task.finished"))

        assert subscription.closed is True
        assert isinstance(subscription.diagnostic, SubscriptionOverflow)
        assert subscription.diagnostic.last_delivered_sequence == first.sequence
        assert subscription.get(timeout=0.1) == first
        with pytest.raises(SubscriptionOverflow):
            subscription.get(timeout=0.01)

        replay = bus.subscribe(
            "flow-001",
            after_sequence=subscription.diagnostic.last_delivered_sequence,
        )
        assert replay.get(timeout=0.1) == second
    finally:
        bus.close()
        store.close()


def test_sensitive_payloads_are_redacted_and_large_output_is_truncated(tmp_path) -> None:
    store = _store_with_flow(tmp_path)
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus, max_text_chars=20)
    try:
        event = sink.emit(
            NewFlowEvent(
                flow_id="flow-001",
                event_type="tool.completed",
                payload={
                    "authorization": "Bearer must-not-leak",
                    "nested": {
                        "api_token": "must-not-leak",
                        "stdout": "x" * 100,
                        "safe": "visible",
                    },
                },
            )
        )

        assert event.payload["authorization"] == "[REDACTED]"
        assert event.payload["nested"]["api_token"] == "[REDACTED]"
        assert event.payload["nested"]["safe"] == "visible"
        assert len(event.payload["nested"]["stdout"]) <= 40
        assert "TRUNCATED" in event.payload["nested"]["stdout"]
        assert sanitize_payload({"credential": "secret"}) == {
            "credential": "[REDACTED]"
        }
    finally:
        bus.close()
        store.close()
