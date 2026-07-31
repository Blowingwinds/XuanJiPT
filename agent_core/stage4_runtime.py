"""Policy-controlled construction of the Stage 4 Operator runtime."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from knowledge_base.loaders import load_yaml
from agent_core.operator_library import OperatorLibrary
from agent_core.operator_runtime import OperatorRuntime


try:
    from tool_library.adapters.local_read import (
        FileTypeCommandAdapter,
        StringsCommandAdapter,
    )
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
    from tool_library.atomic_adapter import AtomicAdapterRegistry
    from tool_library.backends import LocalProcessBackend

    from agent_core.backend_atomic_runner import BackendAtomicActionRunner

    _TOOL_LIBRARY_IMPORT_ERROR: ModuleNotFoundError | None = None
    ADAPTER_TYPES = {
        "file": FileTypeCommandAdapter,
        "checksec": ChecksecCommandAdapter,
        "readelf": ReadelfCommandAdapter,
        "strings": StringsCommandAdapter,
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
    ADAPTER_TYPES = {}
    PORTABLE_BINARY_ADAPTER_TYPES = ()

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_policy_controlled_operator_runtime(
    *,
    execution_policy: dict[str, Any] | None = None,
    library: OperatorLibrary | None = None,
) -> OperatorRuntime:
    policy = execution_policy or load_yaml(
        "knowledge_base/policies/execution_policy.yaml"
    )
    operator_library = library or OperatorLibrary.from_files(
        "knowledge_base/operators/atomic_actions.yaml",
        "knowledge_base/operators/operator_workflows.yaml",
    )
    real_execution = policy.get("real_execution") or {}
    if not bool(real_execution.get("real_adapters_enabled", False)):
        return OperatorRuntime(operator_library)
    _require_tool_library()

    enabled_tools = [
        str(tool_id) for tool_id in real_execution.get("enabled_real_tools", [])
    ]
    unsupported = sorted(set(enabled_tools) - set(ADAPTER_TYPES))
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

    adapters = [ADAPTER_TYPES[tool_id]() for tool_id in enabled_tools]
    backend = LocalProcessBackend(
        allowed_executables=enabled_tools,
        inherited_env_names=local_policy.get("inherit_environment", ()),
    )
    runner = BackendAtomicActionRunner(
        adapter_registry=AtomicAdapterRegistry(adapters),
        backend=backend,
        default_context={
            "backend_id": backend.backend_id,
            "timeout_seconds": float(local_policy.get("timeout_seconds", 30)),
            "output_limit_bytes": int(
                local_policy.get("output_limit_bytes", 1_048_576)
            ),
        },
    )
    return OperatorRuntime(operator_library, atomic_runner=runner)


def build_portable_binary_operator_runtime(
    *,
    execution_policy: dict[str, Any] | None = None,
    library: OperatorLibrary | None = None,
    python_executable: str | None = None,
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
