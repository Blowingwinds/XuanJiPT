from __future__ import annotations

from ipaddress import ip_address
from io import BytesIO
import json
import os
from pathlib import Path
import tarfile

import pytest

from agent_core.evidence import EvidenceAuthorization
from agent_core.flow_cli import build_flow_application
from agent_core.governance.sqlite_leases import SQLiteLeaseManager
from agent_core.flow.models import Flow, FlowInput, InputStatus, InputType, Task
from knowledge_base.loaders import load_yaml


PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_ENV = "XUANJIPT_DOCKER_LIVE_TARGET"
ACK_ENV = "XUANJIPT_DOCKER_LIVE_ACK"
TLS_PORT_ENV = "XUANJIPT_DOCKER_LIVE_TLS_PORT"
AUTHORIZED_TARGET = "192.168.240.128"


def _authorized_target() -> str:
    target = str(os.environ.get(TARGET_ENV) or "").strip()
    acknowledged = str(os.environ.get(ACK_ENV) or "").strip()
    if not target:
        pytest.skip(f"{TARGET_ENV} is not configured")
    if acknowledged != target:
        pytest.skip(f"{ACK_ENV} must exactly match {TARGET_ENV}")
    if target != AUTHORIZED_TARGET:
        pytest.fail(f"docker_live target must be exactly {AUTHORIZED_TARGET}")
    address = ip_address(target)
    if not address.is_private or address.is_loopback or address.is_multicast:
        pytest.fail("docker_live target must be one private unicast IP address")
    return str(address)


def _context(
    *,
    flow_id: str,
    task_id: str,
    action_id: str,
    target: str,
    sandbox_profile: str = "local_read",
    timeout_seconds: int = 30,
) -> dict:
    return {
        "flow_id": flow_id,
        "task_id": task_id,
        "action_id": action_id,
        "authorized_scope": [target],
        "truth_version": 0,
        "timeout_seconds": timeout_seconds,
        "output_limit_bytes": 1_048_576,
        "sandbox_profile": sandbox_profile,
    }


def _run_with_lease(
    lease_manager: SQLiteLeaseManager,
    runner,
    action,
    inputs: dict,
    *,
    flow_id: str,
    task_id: str,
    action_id: str,
    target: str,
    sandbox_profile: str = "local_read",
    timeout_seconds: int = 30,
):
    acquisition = lease_manager.acquire(
        {
            "action_id": action_id,
            "agent_id": "docker-low-risk-live-test",
            "target_id": target,
            "resource_key": f"host:{target}",
            "lease_type": (
                "exclusive_probe"
                if sandbox_profile == "network_read"
                else "shared_read"
            ),
            "conflict_scope": "target",
            "risk_level": "medium" if sandbox_profile == "network_read" else "low",
            "truth_version": 0,
        },
        current_truth_version=0,
    )
    assert acquisition["acquired"]
    lease = acquisition["lease"]
    context = _context(
        flow_id=flow_id,
        task_id=task_id,
        action_id=action_id,
        target=target,
        sandbox_profile=sandbox_profile,
        timeout_seconds=timeout_seconds,
    )
    context.update(
        {
            "lease_id": lease["lease_id"],
            "fencing_token": lease["fencing_token"],
        }
    )
    try:
        return runner.run(action, inputs, context)
    finally:
        released = lease_manager.release(
            lease["lease_id"], reason="live_low_risk_action_complete"
        )
        assert released["released"]


def _seed_flow_identity(application, *, flow_id: str, task_id: str) -> None:
    input_id = f"{flow_id}-input"
    with application.store.unit_of_work() as uow:
        if uow.flows.get(flow_id) is not None:
            return
        uow.flows.add(
            Flow(
                id=flow_id,
                title="low-risk Docker live acceptance",
                authorized_scope=(AUTHORIZED_TARGET,),
            )
        )
        uow.inputs.add(
            FlowInput(
                id=input_id,
                flow_id=flow_id,
                input_type=InputType.TASK_REQUEST,
                raw_text=f"Run low-risk Docker checks against {AUTHORIZED_TARGET}",
                status=InputStatus.RECEIVED,
                idempotency_key=f"{flow_id}-idempotency",
            )
        )
        uow.tasks.add(
            Task(
                id=task_id,
                flow_id=flow_id,
                origin_input_id=input_id,
                title="low-risk Docker live acceptance",
                goal="Validate bounded Docker adapters",
                thread_id=f"{flow_id}-thread",
            )
        )


def _image_file_bytes(container, path: str) -> bytes:
    chunks, _ = container.get_archive(path)
    with tarfile.open(fileobj=BytesIO(b"".join(chunks)), mode="r:*") as archive:
        members = archive.getmembers()
        assert len(members) == 1
        member = members[0]
        assert member.isfile()
        source = archive.extractfile(member)
        assert source is not None
        return source.read()


@pytest.mark.docker_live
def test_low_risk_artifact_adapters_run_in_one_real_sandbox(tmp_path) -> None:
    target = _authorized_target()
    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_low_risk_live.yaml"
    )
    application = build_flow_application(
        tmp_path / "low-risk-flow.sqlite",
        analyzer=object(),
        execution_policy=policy,
        worker_id="docker-low-risk-worker",
    )
    flow_id = "flow-low-risk-artifact"
    task_id = "task-low-risk-artifact"
    references: list[str] = []
    lease_manager = SQLiteLeaseManager(
        tmp_path / "low-risk-flow.execution.sqlite",
        namespace=flow_id,
    )
    try:
        _seed_flow_identity(application, flow_id=flow_id, task_id=task_id)
        sandbox_service = application.worker.sandbox_service
        assert sandbox_service is not None
        sandbox = sandbox_service.ensure(flow_id)
        container = sandbox_service.engine._client().containers.get(  # noqa: SLF001
            sandbox.container_id
        )
        host_config = dict(container.attrs.get("HostConfig") or {})
        mounts = list(container.attrs.get("Mounts") or [])
        assert str((container.attrs.get("Config") or {}).get("User") or "") == (
            "65532:65532"
        )
        assert host_config.get("ReadonlyRootfs") is True
        assert "ALL" in set(host_config.get("CapDrop") or [])
        assert all(
            str(mount.get("Type") or "") == "volume"
            and str(mount.get("Destination") or "") == "/work"
            for mount in mounts
        )
        artifact = (PROJECT_ROOT / "samples" / "app.bin").read_bytes()
        artifact_ref = sandbox_service.put_artifact(
            flow_id,
            "/work/uploads/app.bin",
            artifact,
            media_type="application/octet-stream",
        )
        downloaded = sandbox_service.get_artifact(
            flow_id,
            "/work/uploads/app.bin",
            expected_sha256=artifact_ref.sha256,
        )
        assert downloaded.data == artifact

        operator_runtime = application.runtime.operator_runtime
        assert operator_runtime is not None
        runner = operator_runtime.atomic_runner
        library = operator_runtime.library
        inputs = {"artifact_path": "/work/uploads/app.bin", "min_length": 4}
        checks = (
            ("aa_file_type_detect", "file", "success"),
            ("aa_strings_extract", "strings", "success"),
            # app.bin is intentionally a bounded non-ELF fixture. These two
            # checks prove real invocation and safe parser failure handling.
            ("aa_elf_header_parse", "readelf", "failed"),
            ("aa_symbol_table_extract", "objdump", "failed"),
        )
        results = {}
        for atomic_id, tool_id, expected_status in checks:
            action_id = f"action-low-risk-{tool_id}"
            result = _run_with_lease(
                lease_manager,
                runner,
                library.atomic_action(atomic_id),
                inputs,
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                target=target,
            )
            results[tool_id] = {
                "status": result.status,
                "error_code": result.error_code,
                "evidence_refs": list(result.evidence_refs),
            }
            assert result.status == expected_status
            assert result.evidence_refs, f"{tool_id} did not persist Evidence"
            references.extend(result.evidence_refs)
            assert tool_id in str(result.backend_trace.get("tool_health", {}))
            assert "stdout" not in repr(result.outputs)
            assert "stderr" not in repr(result.outputs)

        file_result = _run_with_lease(
            lease_manager,
            runner,
            library.atomic_action("aa_file_type_detect"),
            inputs,
            flow_id=flow_id,
            task_id=task_id,
            action_id="action-low-risk-file-repeat",
            target=target,
        )
        assert file_result.status == "success"
        assert file_result.outputs["artifact_path"] == "/work/uploads/app.bin"
        assert application.worker.sandbox_service.engine.managed_sandboxes()
        assert len(application.worker.sandbox_service.engine.managed_sandboxes()) == 1

        authorization = EvidenceAuthorization(
            flow_id=flow_id,
            task_id=task_id,
            action_ids=tuple(
                [
                    "action-low-risk-file",
                    "action-low-risk-strings",
                    "action-low-risk-readelf",
                    "action-low-risk-objdump",
                ]
            ),
        )
        for reference in references:
            metadata = application.evidence_store.metadata(reference, authorization)
            assert metadata["flow_id"] == flow_id
            assert metadata["task_id"] == task_id
            assert metadata["action_id"].startswith("action-low-risk-")
            assert application.evidence_store.get(reference, authorization)

        print(
            json.dumps(
                {
                    "artifact_sha256": artifact_ref.sha256,
                    "sandbox_id": sandbox.container_id,
                    "results": results,
                    "target_scope": [target],
                },
                sort_keys=True,
            )
        )
    finally:
        application.worker.sandbox_service.remove(flow_id)
        application.close()
    assert application.worker.sandbox_service.engine.managed_sandboxes() == ()


@pytest.mark.docker_live
def test_low_risk_docker_flows_use_distinct_sandboxes(tmp_path) -> None:
    _authorized_target()
    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_low_risk_live.yaml"
    )
    application = build_flow_application(
        tmp_path / "low-risk-isolation.sqlite",
        analyzer=object(),
        execution_policy=policy,
        worker_id="docker-low-risk-isolation-worker",
    )
    flow_ids = ("flow-low-risk-isolation-a", "flow-low-risk-isolation-b")
    try:
        sandbox_service = application.worker.sandbox_service
        assert sandbox_service is not None
        first = sandbox_service.ensure(flow_ids[0])
        second = sandbox_service.ensure(flow_ids[1])
        assert first.container_id != second.container_id
        assert first.volume_name != second.volume_name
        assert {
            sandbox.flow_id
            for sandbox in sandbox_service.engine.managed_sandboxes()
        } == set(flow_ids)
    finally:
        for flow_id in flow_ids:
            application.worker.sandbox_service.remove(flow_id)
        application.close()
    assert application.worker.sandbox_service.engine.managed_sandboxes() == ()


@pytest.mark.docker_live
def test_static_adapters_parse_an_elf_from_the_pinned_image(tmp_path) -> None:
    target = _authorized_target()
    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_low_risk_live.yaml"
    )
    application = build_flow_application(
        tmp_path / "low-risk-elf.sqlite",
        analyzer=object(),
        execution_policy=policy,
        worker_id="docker-low-risk-elf-worker",
    )
    flow_id = "flow-low-risk-elf"
    task_id = "task-low-risk-elf"
    action_ids = (
        "action-low-risk-elf-file",
        "action-low-risk-elf-readelf",
        "action-low-risk-elf-objdump",
    )
    references: list[str] = []
    lease_manager = SQLiteLeaseManager(
        tmp_path / "low-risk-elf.execution.sqlite",
        namespace=flow_id,
    )
    try:
        _seed_flow_identity(application, flow_id=flow_id, task_id=task_id)
        sandbox_service = application.worker.sandbox_service
        assert sandbox_service is not None
        sandbox = sandbox_service.ensure(flow_id)
        container = sandbox_service.engine._client().containers.get(  # noqa: SLF001
            sandbox.container_id
        )
        elf_bytes = _image_file_bytes(container, "/usr/bin/true")
        artifact_ref = sandbox_service.put_artifact(
            flow_id,
            "/work/uploads/true",
            elf_bytes,
            expected_sha256=None,
            media_type="application/x-elf",
        )
        operator_runtime = application.runtime.operator_runtime
        assert operator_runtime is not None
        runner = operator_runtime.atomic_runner
        library = operator_runtime.library
        checks = (
            ("aa_file_type_detect", "file", action_ids[0]),
            ("aa_elf_header_parse", "readelf", action_ids[1]),
            ("aa_symbol_table_extract", "objdump", action_ids[2]),
        )
        results = {}
        for atomic_id, tool_id, action_id in checks:
            result = _run_with_lease(
                lease_manager,
                runner,
                library.atomic_action(atomic_id),
                {"artifact_path": "/work/uploads/true"},
                flow_id=flow_id,
                task_id=task_id,
                action_id=action_id,
                target=target,
            )
            assert result.status == "success"
            assert result.evidence_refs
            references.extend(result.evidence_refs)
            assert "stdout" not in repr(result.outputs)
            assert "stderr" not in repr(result.outputs)
            results[tool_id] = result.outputs

        assert results["file"]["file_type"]
        assert results["readelf"]["elf_headers"]["class"]
        assert results["readelf"]["architecture"]
        assert results["objdump"]["imported_symbol_count"] >= 0
        authorization = EvidenceAuthorization(
            flow_id=flow_id,
            task_id=task_id,
            action_ids=action_ids,
        )
        for reference in references:
            metadata = application.evidence_store.metadata(reference, authorization)
            assert metadata["flow_id"] == flow_id
            assert metadata["task_id"] == task_id
            assert metadata["action_id"] in action_ids
            assert application.evidence_store.get(reference, authorization)
        assert artifact_ref.byte_count == len(elf_bytes)
        print(
            json.dumps(
                {
                    "architecture": results["readelf"]["architecture"],
                    "artifact_sha256": artifact_ref.sha256,
                    "evidence_count": len(references),
                    "imported_symbol_count": results["objdump"][
                        "imported_symbol_count"
                    ],
                    "target_scope": [target],
                },
                sort_keys=True,
            )
        )
    finally:
        application.worker.sandbox_service.remove(flow_id)
        application.close()
    assert application.worker.sandbox_service.engine.managed_sandboxes() == ()


@pytest.mark.docker_live
def test_openssl_live_probe_requires_explicit_tls_port(tmp_path) -> None:
    target = _authorized_target()
    port_text = str(os.environ.get(TLS_PORT_ENV) or "").strip()
    if not port_text:
        pytest.skip(f"{TLS_PORT_ENV} is not configured; no TLS traffic was attempted")
    try:
        port = int(port_text)
    except ValueError:
        pytest.fail(f"{TLS_PORT_ENV} must be an integer")
    if not 1 <= port <= 65_535:
        pytest.fail(f"{TLS_PORT_ENV} must be between 1 and 65535")

    policy = load_yaml(
        PROJECT_ROOT / "tests" / "fixtures" / "policies" / "docker_low_risk_live.yaml"
    )
    application = build_flow_application(
        tmp_path / "low-risk-tls.sqlite",
        analyzer=object(),
        execution_policy=policy,
        worker_id="docker-low-risk-tls-worker",
    )
    flow_id = "flow-low-risk-tls"
    lease_manager = SQLiteLeaseManager(
        tmp_path / "low-risk-tls.execution.sqlite",
        namespace=flow_id,
    )
    try:
        _seed_flow_identity(application, flow_id=flow_id, task_id="task-low-risk-tls")
        operator_runtime = application.runtime.operator_runtime
        assert operator_runtime is not None
        runner = operator_runtime.atomic_runner
        library = operator_runtime.library
        result = _run_with_lease(
            lease_manager,
            runner,
            library.atomic_action("aa_openssl_tls_probe"),
            {"host": target, "port": port},
            flow_id=flow_id,
            task_id="task-low-risk-tls",
            action_id="action-low-risk-openssl",
            target=target,
            sandbox_profile="network_read",
            timeout_seconds=15,
        )
        assert result.status in {"success", "failed", "timeout"}
        assert result.status != "rejected"
        assert result.evidence_refs
        assert "stdout" not in repr(result.outputs)
        assert "stderr" not in repr(result.outputs)
        print(
            json.dumps(
                {
                    "error_code": result.error_code,
                    "evidence_refs": list(result.evidence_refs),
                    "port": port,
                    "status": result.status,
                    "target": target,
                },
                sort_keys=True,
            )
        )
    finally:
        application.worker.sandbox_service.remove(flow_id)
        application.close()
    assert application.worker.sandbox_service.engine.managed_sandboxes() == ()
