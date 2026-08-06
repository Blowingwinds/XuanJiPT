"""Policy-controlled construction of the Stage 4 Operator runtime."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from knowledge_base.loaders import load_yaml
from agent_core.execution.backend_atomic_runner import BackendAtomicActionRunner
from agent_core.execution.operator_library import OperatorLibrary
from agent_core.execution.operator_runtime import OperatorRuntime
from tool_library.adapters import (
    FileTypeCommandAdapter,
    NmapCommandAdapter,
    ObjdumpCommandAdapter as DockerObjdumpCommandAdapter,
    OpenSslTlsProbeAdapter,
    ReadelfCommandAdapter as DockerReadelfCommandAdapter,
    StringsCommandAdapter,
)
from tool_library.atomic_adapter import AtomicAdapterRegistry
from tool_library.backend_router import BackendRouter
from tool_library.backends import DockerEngine, DockerExecutionBackend, DockerSdkEngine
from tool_library.execution_models import BackendKind
from tool_library.pentagi_catalog import PentagiToolCatalog
from tool_library.network_policy import NetworkPolicy
from tool_library.tool_image import (
    RuntimeImagePolicy,
    load_runtime_tool_image_manifest,
)


try:
    from tool_library.adapters.binary_triage import (
        ChecksecCommandAdapter,
        ObjdumpCommandAdapter,
        ReadelfCommandAdapter,
    )
    from tool_library.adapters.portable_binary import (
        PortableFileTypeAdapter,
        PortablePeHeadersAdapter,
        PortablePeProtectionAdapter,
        PortablePeSymbolsAdapter,
        PortableStringsAdapter,
    )
    from tool_library.backends import LocalProcessBackend

    _TOOL_LIBRARY_IMPORT_ERROR: ModuleNotFoundError | None = None
    LOCAL_ADAPTER_TYPES = {
        "checksec": ChecksecCommandAdapter,
        "readelf": ReadelfCommandAdapter,
        "objdump": ObjdumpCommandAdapter,
    }
    PORTABLE_BINARY_ADAPTER_TYPES = (
        PortableFileTypeAdapter,
        PortablePeProtectionAdapter,
        PortablePeHeadersAdapter,
        PortableStringsAdapter,
        PortablePeSymbolsAdapter,
    )
except ModuleNotFoundError as exc:
    _TOOL_LIBRARY_IMPORT_ERROR = exc
    LOCAL_ADAPTER_TYPES = {}
    PORTABLE_BINARY_ADAPTER_TYPES = ()

DOCKER_ADAPTER_TYPES = {
    "file": FileTypeCommandAdapter,
    "strings": StringsCommandAdapter,
    "nmap": NmapCommandAdapter,
    "openssl": OpenSslTlsProbeAdapter,
    "readelf": DockerReadelfCommandAdapter,
    "objdump": DockerObjdumpCommandAdapter,
}

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_policy_controlled_operator_runtime(
    *,
    execution_policy: dict[str, Any] | None = None,
    library: OperatorLibrary | None = None,
    evidence_store: Any | None = None,
    flow_store: Any | None = None,
    event_sink: Any | None = None,
) -> OperatorRuntime:
    policy = execution_policy or load_yaml(
        "knowledge_base/policies/execution_policy.yaml"
    )
    operator_library = library or OperatorLibrary.from_files(
        "knowledge_base/operators/atomic_actions.yaml",
        "knowledge_base/operators/operator_workflows.yaml",
    )
    container_policy = policy.get("container") or {}
    if bool(container_policy.get("enabled", False)):
        return build_docker_operator_runtime(
            execution_policy=policy,
            library=operator_library,
            evidence_store=evidence_store,
            flow_store=flow_store,
            event_sink=event_sink,
        )
    real_execution = policy.get("real_execution") or {}
    if not bool(real_execution.get("real_adapters_enabled", False)):
        return OperatorRuntime(operator_library)
    _require_tool_library()

    enabled_tools = [
        str(tool_id) for tool_id in real_execution.get("enabled_real_tools", [])
    ]
    adapter_types = {
        "file": FileTypeCommandAdapter,
        "strings": StringsCommandAdapter,
        **LOCAL_ADAPTER_TYPES,
    }
    unsupported = sorted(set(enabled_tools) - set(adapter_types))
    if unsupported:
        raise ValueError(
            "No Stage 4 adapter registered for enabled tools: "
            + ", ".join(unsupported)
        )

    local_policy = policy.get("local_process") or {}
    policy_allowlist = {
        str(executable)
        for executable in local_policy.get("allowed_executables", [])
    }
    not_allowlisted = sorted(set(enabled_tools) - policy_allowlist)
    if not_allowlisted:
        raise ValueError(
            "Enabled real tools are not in the local process allowlist: "
            + ", ".join(not_allowlisted)
        )

    adapters = [adapter_types[tool_id]() for tool_id in enabled_tools]
    backend = LocalProcessBackend(
        allowed_executables=enabled_tools,
        inherited_env_names=local_policy.get("inherit_environment", ()),
    )
    runner = BackendAtomicActionRunner(
        adapter_registry=AtomicAdapterRegistry(adapters),
        backend=backend,
        evidence_store=evidence_store,
        flow_store=flow_store,
        event_sink=event_sink,
        default_context={
            "backend_id": backend.backend_id,
            "timeout_seconds": float(local_policy.get("timeout_seconds", 30)),
            "output_limit_bytes": int(
                local_policy.get("output_limit_bytes", 1_048_576)
            ),
        },
    )
    return OperatorRuntime(operator_library, atomic_runner=runner)


def build_docker_operator_runtime(
    *,
    engine: DockerEngine | None = None,
    execution_policy: dict[str, Any] | None = None,
    library: OperatorLibrary | None = None,
    evidence_store: Any | None = None,
    network_policy: NetworkPolicy | None = None,
    flow_store: Any | None = None,
    event_sink: Any | None = None,
) -> OperatorRuntime:
    """Build the explicit Flow-scoped Docker Operator runtime."""

    policy = execution_policy or load_yaml(
        "knowledge_base/policies/execution_policy.yaml"
    )
    container_policy = policy.get("container") or {}
    if not bool(container_policy.get("enabled", False)):
        raise ValueError("Docker execution is not enabled by policy")
    image_policy = RuntimeImagePolicy.from_mapping(container_policy)
    operator_library = library or OperatorLibrary.from_files(
        "knowledge_base/operators/atomic_actions.yaml",
        "knowledge_base/operators/operator_workflows.yaml",
    )
    enabled_tools = [
        str(tool_id) for tool_id in container_policy.get("enabled_tools", [])
    ]
    if not enabled_tools:
        raise ValueError("Docker execution requires at least one enabled tool")
    unsupported = sorted(set(enabled_tools) - set(DOCKER_ADAPTER_TYPES))
    if unsupported:
        raise ValueError(
            "No Docker adapter registered for enabled tools: "
            + ", ".join(unsupported)
        )
    routing_policy = policy.get("capability_routing") or {}
    load_runtime_tool_image_manifest(
        container_policy,
        allow_preproduction=bool(
            routing_policy.get("allow_preproduction", False)
        ),
        project_root=Path(__file__).resolve().parents[2],
    )

    docker_engine = engine or DockerSdkEngine(
        network_mode=str(container_policy.get("network_mode") or "bridge"),
        memory_limit=str(container_policy.get("memory_limit") or "1g"),
        nano_cpus=int(container_policy.get("nano_cpus", 1_000_000_000)),
        pids_limit=int(container_policy.get("pids_limit", 256)),
        user=(
            str(container_policy["user"])
            if container_policy.get("user")
            else None
        ),
    )
    docker_engine.verify_image(
        image_policy.image,
        required_label=image_policy.required_label,
        require_non_root=image_policy.require_non_root,
    )
    egress_config = dict(policy.get("egress") or {})
    configured_network_policy = network_policy
    if configured_network_policy is None and bool(egress_config.get("enabled", False)):
        configured_network_policy = NetworkPolicy(egress_config)
    backend = DockerExecutionBackend(
        engine=docker_engine,
        image=image_policy.image,
        allowed_executables=enabled_tools,
        network_policy=configured_network_policy,
        require_network_policy=(
            configured_network_policy is not None
            or bool(egress_config.get("required_for_network_tools", False))
        ),
    )
    router = BackendRouter(
        catalog=PentagiToolCatalog.load(
            "knowledge_base/tools/pentagi_compatibility.yaml"
        ),
        deployment_policy=policy,
        backends=[(BackendKind.DOCKER_FLOW, backend)],
    )
    runner = BackendAtomicActionRunner(
        adapter_registry=AtomicAdapterRegistry(
            DOCKER_ADAPTER_TYPES[tool_id]() for tool_id in enabled_tools
        ),
        backend_router=router,
        evidence_store=evidence_store,
        flow_store=flow_store,
        event_sink=event_sink,
        default_context={
            "cwd": "/work",
            "timeout_seconds": float(
                container_policy.get("timeout_seconds", 30)
            ),
            "output_limit_bytes": int(
                container_policy.get("output_limit_bytes", 1_048_576)
            ),
            "sandbox_profile": str(
                container_policy.get("sandbox_profile") or "network_read"
            ),
        },
    )
    return OperatorRuntime(operator_library, atomic_runner=runner)


def build_portable_binary_operator_runtime(
    *,
    execution_policy: dict[str, Any] | None = None,
    library: OperatorLibrary | None = None,
    python_executable: str | None = None,
    evidence_store: Any | None = None,
) -> OperatorRuntime:
    """Build the explicit no-fallback local Python binary runtime."""

    _require_tool_library()
    policy = execution_policy or load_yaml(
        "knowledge_base/policies/execution_policy.yaml"
    )
    operator_library = library or OperatorLibrary.from_files(
        "knowledge_base/operators/atomic_actions.yaml",
        "knowledge_base/operators/operator_workflows.yaml",
    )
    executable = Path(python_executable or sys.executable).resolve(strict=True)
    if not executable.is_file():
        raise ValueError(f"python_executable is not a file: {executable}")

    portable_policy = policy.get("portable_python") or {}
    adapters = [adapter_type() for adapter_type in PORTABLE_BINARY_ADAPTER_TYPES]
    backend = LocalProcessBackend(
        allowed_executables={str(executable)},
        inherited_env_names=portable_policy.get("inherit_environment", ()),
    )
    runner = BackendAtomicActionRunner(
        adapter_registry=AtomicAdapterRegistry(adapters),
        backend=backend,
        evidence_store=evidence_store,
        default_context={
            "backend_id": backend.backend_id,
            "python_executable": str(executable),
            "module_root": str(PROJECT_ROOT),
            "cwd": str(PROJECT_ROOT),
            "timeout_seconds": float(
                portable_policy.get("timeout_seconds", 30)
            ),
            "output_limit_bytes": int(
                portable_policy.get("output_limit_bytes", 1_048_576)
            ),
        },
    )
    return OperatorRuntime(operator_library, atomic_runner=runner)


def _require_tool_library() -> None:
    if _TOOL_LIBRARY_IMPORT_ERROR is not None:
        raise RuntimeError(
            "real Stage 4 execution requires the complete tool_library package"
        ) from _TOOL_LIBRARY_IMPORT_ERROR
