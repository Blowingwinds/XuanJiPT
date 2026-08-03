from __future__ import annotations

from importlib.metadata import version
from threading import Thread
from typing import TypedDict

import pytest
from langgraph.graph import END, START, StateGraph


class CounterState(TypedDict):
    value: int


def _graph(checkpointer):
    builder = StateGraph(CounterState)
    builder.add_node("increment", lambda state: {"value": state["value"] + 1})
    builder.add_edge(START, "increment")
    builder.add_edge("increment", END)
    return builder.compile(checkpointer=checkpointer)


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def test_exact_sqlite_checkpointer_package_and_api_are_available() -> None:
    from langgraph.checkpoint.sqlite import SqliteSaver

    assert version("langgraph-checkpoint-sqlite") == "3.1.1"
    assert hasattr(SqliteSaver, "setup")
    assert hasattr(SqliteSaver, "get_tuple")
    assert hasattr(SqliteSaver, "list")


def test_checkpoint_survives_close_and_reopen(tmp_path) -> None:
    from agent_core.flow_checkpoint import FlowCheckpointManager

    path = tmp_path / "checkpoint.sqlite"
    with FlowCheckpointManager(path) as manager:
        result = _graph(manager.saver).invoke({"value": 1}, _config("thread-001"))
        reference_before = manager.inspect("thread-001")

    with FlowCheckpointManager(path) as reopened:
        reference_after = reopened.inspect("thread-001")
        state = _graph(reopened.saver).get_state(_config("thread-001"))

    assert result == {"value": 2}
    assert state.values == {"value": 2}
    assert reference_after.checkpoint_id == reference_before.checkpoint_id
    assert reference_after.checkpoint_hash == reference_before.checkpoint_hash


def test_two_task_threads_are_isolated(tmp_path) -> None:
    from agent_core.flow_checkpoint import FlowCheckpointManager

    with FlowCheckpointManager(tmp_path / "checkpoint.sqlite") as manager:
        graph = _graph(manager.saver)
        graph.invoke({"value": 1}, _config("thread-001"))
        graph.invoke({"value": 10}, _config("thread-002"))

        first = graph.get_state(_config("thread-001"))
        second = graph.get_state(_config("thread-002"))
        first_ref = manager.inspect("thread-001")
        second_ref = manager.inspect("thread-002")

    assert first.values == {"value": 2}
    assert second.values == {"value": 11}
    assert first_ref.thread_id == "thread-001"
    assert second_ref.thread_id == "thread-002"
    assert first_ref.checkpoint_id != second_ref.checkpoint_id


def test_inspection_is_bounded_and_does_not_return_checkpoint_state(tmp_path) -> None:
    from agent_core.flow_checkpoint import FlowCheckpointManager

    with FlowCheckpointManager(tmp_path / "checkpoint.sqlite") as manager:
        _graph(manager.saver).invoke({"value": 1}, _config("thread-001"))
        reference = manager.inspect("thread-001")

    public = reference.to_dict()
    assert public["thread_id"] == "thread-001"
    assert "channel_values" not in public
    assert "checkpoint" not in public
    assert len(str(public)) < 1000


def test_missing_and_corrupt_checkpoints_map_to_typed_errors(tmp_path) -> None:
    from agent_core.flow_checkpoint import (
        CheckpointCorruptError,
        CheckpointNotFoundError,
        FlowCheckpointManager,
    )

    with FlowCheckpointManager(tmp_path / "checkpoint.sqlite") as manager:
        with pytest.raises(CheckpointNotFoundError, match="thread-missing"):
            manager.inspect("thread-missing")

    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not a sqlite database")
    with pytest.raises(CheckpointCorruptError):
        FlowCheckpointManager(corrupt)


def test_close_is_idempotent_and_concurrent_inspection_is_serialized(tmp_path) -> None:
    from agent_core.flow_checkpoint import (
        CheckpointClosedError,
        FlowCheckpointManager,
    )

    manager = FlowCheckpointManager(tmp_path / "checkpoint.sqlite")
    graph = _graph(manager.saver)
    graph.invoke({"value": 1}, _config("thread-001"))
    errors: list[BaseException] = []
    checkpoint_ids: list[str] = []

    def inspect() -> None:
        try:
            checkpoint_ids.append(manager.inspect("thread-001").checkpoint_id)
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    workers = [Thread(target=inspect) for _ in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=2)

    assert errors == []
    assert len(set(checkpoint_ids)) == 1
    assert manager.health_check()["ok"] is True
    manager.close()
    manager.close()
    assert manager.connection is None
    with pytest.raises(CheckpointClosedError):
        manager.inspect("thread-001")
