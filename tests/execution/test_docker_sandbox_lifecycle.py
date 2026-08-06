from __future__ import annotations

from dataclasses import dataclass
import hashlib
from io import BytesIO
from pathlib import PurePosixPath
import tarfile

import pytest

from agent_core.execution.sandbox_service import FlowSandboxService
from agent_core.flow.events import FlowEventBus, PersistentEventSink
from agent_core.flow.input import NaturalLanguageInputAdapter
from agent_core.flow.recovery import FlowRecovery
from agent_core.flow.service import FlowService
from agent_core.flow.store import FlowStore
from agent_core.flow.worker import FlowWorker
from tool_library.backends.docker_engine import DockerSdkEngine


@dataclass
class ExecResult:
    exit_code: int
    output: tuple[bytes, bytes]


class FakeVolume:
    def __init__(self, manager, name, labels) -> None:
        self.manager = manager
        self.name = name
        self.labels = dict(labels or {})
        self.removed = False

    def remove(self, force=False):
        self.removed = True
        self.manager.items.pop(self.name, None)


class FakeVolumes:
    def __init__(self) -> None:
        self.items = {}

    def create(self, *, name, labels):
        if name in self.items:
            raise RuntimeError("volume already exists")
        volume = FakeVolume(self, name, labels)
        self.items[name] = volume
        return volume

    def get(self, name):
        if name not in self.items:
            raise RuntimeError("volume not found")
        return self.items[name]

    def list(self, filters=None):
        return [
            volume
            for volume in self.items.values()
            if _matches_labels(volume.labels, filters)
        ]


class FakeContainer:
    def __init__(self, manager, identifier, name, labels, run_kwargs) -> None:
        self.manager = manager
        self.id = identifier
        self.name = name
        self.labels = dict(labels)
        self.run_kwargs = dict(run_kwargs)
        self.status = "running"
        self.start_count = 0
        self.stop_count = 0
        self.removed = False
        self.files: dict[str, bytes] = {}
        self.file_metadata: dict[str, dict[str, int]] = {}
        self.realpath_overrides: dict[str, str] = {}

    def reload(self):
        return None

    def start(self):
        self.status = "running"
        self.start_count += 1

    def stop(self, timeout=10):
        self.status = "exited"
        self.stop_count += 1

    def remove(self, force=False, v=False):
        self.removed = True
        self.manager.items.pop(self.id, None)

    def exec_run(self, command, **kwargs):
        if command[:3] == ["realpath", "-m", "--"]:
            path = command[3]
            resolved = self.realpath_overrides.get(path, path)
            return ExecResult(0, (f"{resolved}\n".encode(), b""))
        if command[:3] == ["mkdir", "-p", "--"]:
            return ExecResult(0, (b"", b""))
        if command[:2] == ["which", "--"]:
            return ExecResult(0, (f"/usr/bin/{command[2]}\n".encode(), b""))
        raise AssertionError(f"unexpected exec command: {command}")

    def put_archive(self, path, data):
        with tarfile.open(fileobj=BytesIO(bytes(data)), mode="r:") as archive:
            members = archive.getmembers()
            assert len(members) == 1
            member = members[0]
            extracted = archive.extractfile(member)
            assert extracted is not None
            target = str(PurePosixPath(path) / member.name)
            self.files[target] = extracted.read()
            self.file_metadata[target] = {
                "uid": int(member.uid),
                "gid": int(member.gid),
                "mode": int(member.mode),
            }
        return True

    def get_archive(self, path):
        if path not in self.files:
            raise RuntimeError("artifact not found")
        output = BytesIO()
        payload = self.files[path]
        with tarfile.open(fileobj=output, mode="w") as archive:
            info = tarfile.TarInfo(PurePosixPath(path).name)
            info.size = len(payload)
            archive.addfile(info, BytesIO(payload))
        return [output.getvalue()], {"size": len(payload), "name": path}


class FakeContainers:
    def __init__(self) -> None:
        self.items = {}
        self.run_calls = []
        self.next_id = 1

    def run(self, image, command, **kwargs):
        identifier = f"container-{self.next_id}"
        self.next_id += 1
        container = FakeContainer(
            self,
            identifier,
            kwargs["name"],
            kwargs["labels"],
            kwargs,
        )
        self.items[identifier] = container
        self.run_calls.append((image, command, kwargs))
        return container

    def get(self, identifier):
        if identifier not in self.items:
            raise RuntimeError("container not found")
        return self.items[identifier]

    def list(self, all=False, filters=None):
        return [
            container
            for container in self.items.values()
            if _matches_labels(container.labels, filters)
        ]


class FakeClient:
    def __init__(self) -> None:
        self.containers = FakeContainers()
        self.volumes = FakeVolumes()


def _matches_labels(labels, filters):
    requested = (filters or {}).get("label", [])
    return all(
        labels.get(name) == value
        for name, value in (item.split("=", 1) for item in requested)
    )


def _service(**overrides):
    client = FakeClient()
    engine_values = {
        "client": client,
        "network_mode": "bridge",
        "memory_limit": "512m",
        "nano_cpus": 500_000_000,
        "pids_limit": 64,
        "user": "65532:65532",
    }
    engine_values.update(overrides.pop("engine", {}))
    engine = DockerSdkEngine(**engine_values)
    service_values = {
        "engine": engine,
        "image": "xuanji-tools@sha256:test",
        "profile": "network_read",
        "max_artifact_bytes": 1024,
    }
    service_values.update(overrides)
    return client, engine, FlowSandboxService(**service_values)


def test_one_sandbox_is_reused_across_agents_and_tasks_with_safe_options() -> None:
    client, _, service = _service()

    first = service.ensure("flow-001")
    second = service.ensure("flow-001")

    assert first == second
    assert len(client.containers.run_calls) == 1
    _, command, options = client.containers.run_calls[0]
    assert command == ["tail", "-f", "/dev/null"]
    assert options["network_mode"] == "bridge"
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"]
    assert options["security_opt"] == ["no-new-privileges:true"]
    assert options["mem_limit"] == "512m"
    assert options["nano_cpus"] == 500_000_000
    assert options["pids_limit"] == 64
    assert options.get("privileged", False) is False
    assert all("docker.sock" not in name for name in options["volumes"])
    assert all(not name.startswith("C:") for name in options["volumes"])


def test_stopped_container_is_restarted_instead_of_replaced() -> None:
    client, _, service = _service()
    sandbox = service.ensure("flow-001")
    container = client.containers.get(sandbox.container_id)
    container.stop()

    reused = service.ensure("flow-001")

    assert reused.container_id == sandbox.container_id
    assert container.start_count == 1
    assert len(client.containers.run_calls) == 1


def test_artifact_upload_and_download_use_digest_checked_tar_exchange() -> None:
    client, _, service = _service()
    sandbox = service.ensure("flow-001")
    payload = b"artifact contents"
    digest = hashlib.sha256(payload).hexdigest()

    reference = service.put_artifact(
        "flow-001",
        "/work/uploads/sample.bin",
        payload,
        expected_sha256=digest,
    )
    downloaded = service.get_artifact(
        "flow-001",
        "/work/uploads/sample.bin",
        expected_sha256=digest,
    )

    assert reference.sha256 == digest
    assert reference.byte_count == len(payload)
    assert downloaded.reference == reference
    assert downloaded.data == payload
    container = client.containers.get(sandbox.container_id)
    assert container.file_metadata["/work/uploads/sample.bin"] == {
        "uid": 65532,
        "gid": 65532,
        "mode": 0o600,
    }


@pytest.mark.parametrize(
    "path",
    ["/etc/passwd", "/work/../etc/passwd", "relative/file", "/work"],
)
def test_artifact_paths_must_be_normalized_below_work(path: str) -> None:
    _, _, service = _service()
    service.ensure("flow-001")

    with pytest.raises(ValueError, match="/work"):
        service.put_artifact("flow-001", path, b"data")


def test_artifact_exchange_rejects_symlink_escape_size_and_digest_mismatch() -> None:
    client, _, service = _service(max_artifact_bytes=8)
    sandbox = service.ensure("flow-001")
    container = client.containers.get(sandbox.container_id)
    container.realpath_overrides["/work/link/passwd"] = "/etc/passwd"

    with pytest.raises(ValueError, match="symlink"):
        service.put_artifact("flow-001", "/work/link/passwd", b"data")
    with pytest.raises(ValueError, match="size"):
        service.put_artifact("flow-001", "/work/large.bin", b"012345678")
    with pytest.raises(ValueError, match="digest"):
        service.put_artifact(
            "flow-001",
            "/work/sample.bin",
            b"data",
            expected_sha256="0" * 64,
        )


def test_orphan_reconciliation_and_cleanup_are_idempotent() -> None:
    client, _, service = _service()
    kept = service.ensure("flow-kept")
    removed = service.ensure("flow-orphan")

    report = service.reconcile({"flow-kept"})

    assert report.kept_flow_ids == ("flow-kept",)
    assert report.removed_flow_ids == ("flow-orphan",)
    assert kept.container_id in client.containers.items
    assert removed.container_id not in client.containers.items
    assert service.remove("flow-kept") is True
    assert service.remove("flow-kept") is False
    assert client.containers.items == {}
    assert client.volumes.items == {}


@pytest.mark.parametrize(
    "overrides",
    [
        {"network_mode": "host"},
        {"memory_limit": ""},
        {"nano_cpus": 0},
        {"pids_limit": 0},
    ],
)
def test_unbounded_or_host_level_sandbox_configuration_is_rejected(overrides) -> None:
    with pytest.raises(ValueError):
        DockerSdkEngine(client=FakeClient(), **overrides)


@pytest.mark.parametrize(
    "user",
    [None, "app", "0:0", "65532:app"],
)
def test_artifact_owner_requires_numeric_non_root_user(user) -> None:
    with pytest.raises(ValueError, match="artifact owner"):
        _service(engine={"user": user})


class Analyzer:
    def analyze(self, raw_text):
        return {
            "intent_class": "penetration_test",
            "assessment_intent": "web_security_assessment",
            "requires_target": False,
            "extracted_targets": ["example.test"],
            "constraints": {},
            "reason": "explicit target",
            "language": "en",
            "title": "Assessment",
            "scope_quality": "explicit",
        }


class NoopHandoff:
    def start_task(self, request):
        return None

    def inspect(self, thread_id):
        return {}

    def resume_task(self, context, decisions):
        return None


class FinishingRunner(NoopHandoff):
    def invoke_task(self, request):
        return {"terminal_status": "finished"}


class RecordingSandboxLifecycle:
    def __init__(self) -> None:
        self.stopped = []
        self.removed = []
        self.reconciled = []

    def stop(self, flow_id):
        self.stopped.append(flow_id)
        return True

    def remove(self, flow_id):
        self.removed.append(flow_id)
        return True

    def reconcile(self, active_flow_ids):
        self.reconciled.append(tuple(sorted(active_flow_ids)))
        return None


def test_flow_stop_immediately_stops_its_sandbox(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    sandboxes = RecordingSandboxLifecycle()
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=NoopHandoff(),
        sandbox_service=sandboxes,
    )
    try:
        created = service.create_flow("Assess example.test", idempotency_key="create")
        service.stop(created.flow_id, reason="operator stop")
        assert sandboxes.stopped == [created.flow_id]
    finally:
        bus.close()
        store.close()


def test_terminal_flow_removes_sandbox_after_task_commit(tmp_path) -> None:
    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    sandboxes = RecordingSandboxLifecycle()
    worker = FlowWorker(
        store,
        FinishingRunner(),
        event_sink=sink,
        sandbox_service=sandboxes,
    )
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=worker,
        sandbox_service=sandboxes,
    )
    worker.bind_service(service)
    try:
        created = service.create_flow("Assess example.test", idempotency_key="create")
        assert sandboxes.removed == [created.flow_id]
    finally:
        bus.close()
        store.close()


def test_flow_recovery_reconciles_sandboxes_against_nonterminal_flows(
    tmp_path,
) -> None:
    class Checkpoints:
        def inspect(self, thread_id):
            return {}

    class RecoveryWorker:
        def run_task(self, task_id):
            return None

    store = FlowStore(tmp_path / "flow.sqlite")
    bus = FlowEventBus(store)
    sink = PersistentEventSink(store, bus)
    sandboxes = RecordingSandboxLifecycle()
    service = FlowService(
        store,
        NaturalLanguageInputAdapter(Analyzer()),
        event_sink=sink,
        task_handoff=NoopHandoff(),
    )
    try:
        created = service.create_flow("Assess example.test", idempotency_key="create")
        FlowRecovery(
            store,
            Checkpoints(),
            RecoveryWorker(),
            sandbox_service=sandboxes,
        ).recover()
        assert sandboxes.reconciled == [(created.flow_id,)]
    finally:
        bus.close()
        store.close()
