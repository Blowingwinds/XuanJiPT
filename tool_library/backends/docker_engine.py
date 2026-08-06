"""Flow-scoped Docker sandbox lifecycle behind a small testable interface."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from math import ceil
from threading import RLock
from time import perf_counter
from typing import Any, Protocol, runtime_checkable

from tool_library.execution_models import BackendResult, InvocationSpec, ToolHealth


@dataclass(frozen=True, slots=True)
class FlowSandbox:
    flow_id: str
    container_id: str
    container_name: str
    image: str
    profile: str
    volume_name: str = ""


@runtime_checkable
class DockerEngine(Protocol):
    def verify_image(
        self,
        image: str,
        *,
        required_label: str,
        require_non_root: bool,
    ) -> Any:
        ...

    def ensure_flow_sandbox(
        self,
        flow_id: str,
        *,
        image: str,
        profile: str,
    ) -> FlowSandbox:
        ...

    def health_check(self, container_id: str, executable: str) -> ToolHealth:
        ...

    def execute(self, container_id: str, spec: InvocationSpec) -> BackendResult:
        ...

    def remove_flow_sandbox(self, flow_id: str) -> bool:
        ...


class DockerSdkEngine:
    """Docker SDK implementation with one labeled sandbox per Flow."""

    _PROFILE_CAPABILITIES = {
        "local_read": (),
        "network_read": ("NET_RAW",),
    }

    def __init__(
        self,
        *,
        client: Any | None = None,
        network_mode: str = "bridge",
        memory_limit: str = "1g",
        nano_cpus: int = 1_000_000_000,
        pids_limit: int = 256,
        user: str | None = "65532:65532",
    ) -> None:
        if not str(network_mode).strip() or network_mode == "host":
            raise ValueError("host network mode is not allowed")
        if not str(memory_limit).strip():
            raise ValueError("memory_limit is required")
        if int(nano_cpus) <= 0:
            raise ValueError("nano_cpus must be positive")
        if int(pids_limit) <= 0:
            raise ValueError("pids_limit must be positive")
        self._docker_client = client
        self.network_mode = str(network_mode)
        self.memory_limit = str(memory_limit)
        self.nano_cpus = int(nano_cpus)
        self.pids_limit = int(pids_limit)
        self.user = str(user) if user else None
        self._sandboxes: dict[str, FlowSandbox] = {}
        self._lock = RLock()

    def verify_image(
        self,
        image: str,
        *,
        required_label: str,
        require_non_root: bool,
    ) -> Any:
        from tool_library.tool_image import verify_inspected_image

        try:
            local_image = self._client().images.get(str(image))
        except Exception as exc:
            raise RuntimeError(
                "approved Docker image is not available locally; "
                "runtime pull_policy is never"
            ) from exc
        return verify_inspected_image(
            str(image),
            local_image.attrs,
            required_label=required_label,
            require_non_root=require_non_root,
        )

    def ensure_flow_sandbox(
        self,
        flow_id: str,
        *,
        image: str,
        profile: str,
    ) -> FlowSandbox:
        normalized_flow_id = str(flow_id).strip()
        if not normalized_flow_id:
            raise ValueError("flow_id is required")
        if profile not in self._PROFILE_CAPABILITIES:
            raise ValueError(f"unsupported sandbox profile: {profile}")
        if not str(image).strip():
            raise ValueError("Docker image is required")

        with self._lock:
            cached = self._sandboxes.get(normalized_flow_id)
            if cached is not None:
                self._require_same_configuration(cached, image, profile)
                if self._is_running(cached.container_id):
                    return cached

            discovered = self._discover(normalized_flow_id)
            if discovered is not None:
                self._require_same_configuration(discovered, image, profile)
                if not self._is_running(discovered.container_id):
                    container = self._client().containers.get(discovered.container_id)
                    container.start()
                self._sandboxes[normalized_flow_id] = discovered
                return discovered

            sandbox = self._create(normalized_flow_id, image=image, profile=profile)
            self._sandboxes[normalized_flow_id] = sandbox
            return sandbox

    def health_check(self, container_id: str, executable: str) -> ToolHealth:
        container = self._client().containers.get(container_id)
        result = container.exec_run(
            ["which", "--", executable],
            demux=True,
            tty=False,
        )
        stdout, stderr = _demux(result.output)
        path = stdout.decode("utf-8", errors="replace").strip()
        if int(result.exit_code) == 0 and path:
            return ToolHealth(
                available=True,
                executable=executable,
                resolved_path=path,
            )
        return ToolHealth(
            available=False,
            executable=executable,
            error_code="tool_not_found",
            error_message=stderr.decode("utf-8", errors="replace").strip(),
        )

    def execute(self, container_id: str, spec: InvocationSpec) -> BackendResult:
        container = self._client().containers.get(container_id)
        timeout_seconds = max(1, ceil(float(spec.timeout_seconds)))
        command = [
            "timeout",
            "--signal=TERM",
            "--kill-after=5s",
            f"{timeout_seconds}s",
            *spec.argv,
        ]
        started = perf_counter()
        try:
            result = container.exec_run(
                command,
                workdir=spec.cwd,
                environment=dict(spec.environment),
                user=self.user,
                demux=True,
                tty=False,
            )
        except Exception as exc:
            return BackendResult(
                status="failed",
                exit_code=None,
                duration_seconds=perf_counter() - started,
                error_code="docker_exec_failed",
                error_message=str(exc),
                backend_trace={"container_id": container_id},
            )

        stdout, stderr = _demux(result.output)
        exit_code = int(result.exit_code)
        status = "success" if exit_code == 0 else "failed"
        error_code = ""
        if exit_code in {124, 137}:
            status = "timeout"
            error_code = "execution_timeout"
        elif exit_code != 0:
            error_code = "process_exit_nonzero"
        return BackendResult(
            status=status,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=perf_counter() - started,
            backend_trace={"container_id": container_id},
            error_code=error_code,
        )

    def remove_flow_sandbox(self, flow_id: str) -> bool:
        with self._lock:
            normalized_flow_id = str(flow_id).strip()
            sandboxes = self._discover_all(normalized_flow_id)
            cached = self._sandboxes.pop(normalized_flow_id, None)
            if cached is not None and all(
                item.container_id != cached.container_id for item in sandboxes
            ):
                sandboxes.append(cached)
            removed = False
            volume_names = {item.volume_name for item in sandboxes if item.volume_name}
            for sandbox in sandboxes:
                removed = self.remove_exact_sandbox(
                    sandbox,
                    remove_volume=False,
                ) or removed
            for volume in self._volumes_for_flow(normalized_flow_id):
                volume_names.add(str(volume.name))
            for volume_name in volume_names:
                try:
                    self._client().volumes.get(volume_name).remove(force=True)
                    removed = True
                except Exception:
                    continue
            return removed

    def stop_flow_sandbox(self, flow_id: str) -> bool:
        with self._lock:
            sandboxes = self._discover_all(str(flow_id).strip())
            stopped = False
            for sandbox in sandboxes:
                try:
                    container = self._client().containers.get(sandbox.container_id)
                    container.reload()
                    if str(container.status) == "running":
                        container.stop(timeout=10)
                    stopped = True
                except Exception:
                    continue
            return stopped

    def managed_sandboxes(self) -> tuple[FlowSandbox, ...]:
        with self._lock:
            return tuple(self._discover_all())

    def remove_exact_sandbox(
        self,
        sandbox: FlowSandbox,
        *,
        remove_volume: bool,
    ) -> bool:
        removed = False
        try:
            container = self._client().containers.get(sandbox.container_id)
            container.remove(force=True, v=False)
            removed = True
        except Exception:
            pass
        cached = self._sandboxes.get(sandbox.flow_id)
        if cached is not None and cached.container_id == sandbox.container_id:
            self._sandboxes.pop(sandbox.flow_id, None)
        if remove_volume and sandbox.volume_name:
            try:
                self._client().volumes.get(sandbox.volume_name).remove(force=True)
                removed = True
            except Exception:
                pass
        return removed

    def resolve_container_path(self, container_id: str, path: str) -> str:
        container = self._client().containers.get(container_id)
        result = container.exec_run(
            ["realpath", "-m", "--", str(path)],
            demux=True,
            tty=False,
        )
        stdout, stderr = _demux(result.output)
        if int(result.exit_code) != 0:
            raise ValueError(
                "container path resolution failed: "
                + stderr.decode("utf-8", errors="replace").strip()
            )
        return stdout.decode("utf-8", errors="strict").strip()

    def ensure_container_directory(self, container_id: str, path: str) -> None:
        container = self._client().containers.get(container_id)
        result = container.exec_run(
            ["mkdir", "-p", "--", str(path)],
            user=self.user,
            demux=True,
            tty=False,
        )
        if int(result.exit_code) != 0:
            _, stderr = _demux(result.output)
            raise RuntimeError(
                "container directory creation failed: "
                + stderr.decode("utf-8", errors="replace").strip()
            )

    def put_archive(self, container_id: str, path: str, data: bytes) -> bool:
        container = self._client().containers.get(container_id)
        return bool(container.put_archive(str(path), bytes(data)))

    def get_archive(self, container_id: str, path: str):
        container = self._client().containers.get(container_id)
        return container.get_archive(str(path))

    def _create(self, flow_id: str, *, image: str, profile: str) -> FlowSandbox:
        suffix = sha256(flow_id.encode("utf-8")).hexdigest()[:16]
        container_name = f"xuanjipt-flow-{suffix}"
        volume_name = f"xuanjipt-flow-{suffix}-work"
        client = self._client()
        try:
            client.volumes.get(volume_name)
        except Exception:
            client.volumes.create(
                name=volume_name,
                labels={"xuanjipt.managed": "true", "xuanjipt.flow_id": flow_id},
            )
        labels = {
            "xuanjipt.managed": "true",
            "xuanjipt.flow_id": flow_id,
            "xuanjipt.image": image,
            "xuanjipt.profile": profile,
            "xuanjipt.volume_name": volume_name,
        }
        container = client.containers.run(
            image,
            ["tail", "-f", "/dev/null"],
            name=container_name,
            detach=True,
            labels=labels,
            working_dir="/work",
            volumes={volume_name: {"bind": "/work", "mode": "rw"}},
            network_mode=self.network_mode,
            cap_drop=["ALL"],
            cap_add=list(self._PROFILE_CAPABILITIES[profile]),
            security_opt=["no-new-privileges:true"],
            mem_limit=self.memory_limit,
            nano_cpus=self.nano_cpus,
            pids_limit=self.pids_limit,
            read_only=True,
            tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"},
            user=self.user,
        )
        return FlowSandbox(
            flow_id=flow_id,
            container_id=str(container.id),
            container_name=container_name,
            image=image,
            profile=profile,
            volume_name=volume_name,
        )

    def _discover(self, flow_id: str) -> FlowSandbox | None:
        sandboxes = self._discover_all(flow_id)
        return sandboxes[0] if sandboxes else None

    def _discover_all(self, flow_id: str | None = None) -> list[FlowSandbox]:
        labels = ["xuanjipt.managed=true"]
        if flow_id:
            labels.append(f"xuanjipt.flow_id={flow_id}")
        containers = self._client().containers.list(
            all=True,
            filters={"label": labels},
        )
        sandboxes = []
        for container in containers:
            container_labels = dict(container.labels or {})
            sandboxes.append(
                FlowSandbox(
                    flow_id=str(container_labels.get("xuanjipt.flow_id") or ""),
                    container_id=str(container.id),
                    container_name=str(container.name),
                    image=str(container_labels.get("xuanjipt.image") or ""),
                    profile=str(container_labels.get("xuanjipt.profile") or ""),
                    volume_name=str(
                        container_labels.get("xuanjipt.volume_name") or ""
                    ),
                )
            )
        return sandboxes

    def _volumes_for_flow(self, flow_id: str):
        try:
            return self._client().volumes.list(
                filters={
                    "label": [
                        "xuanjipt.managed=true",
                        f"xuanjipt.flow_id={flow_id}",
                    ]
                }
            )
        except Exception:
            return []

    def _is_running(self, container_id: str) -> bool:
        try:
            container = self._client().containers.get(container_id)
            container.reload()
            return str(container.status) == "running"
        except Exception:
            return False

    @staticmethod
    def _require_same_configuration(
        sandbox: FlowSandbox,
        image: str,
        profile: str,
    ) -> None:
        if sandbox.image != image or sandbox.profile != profile:
            raise RuntimeError(
                "an existing Flow sandbox cannot change image or privilege profile"
            )

    def _client(self):
        if self._docker_client is None:
            try:
                import docker
            except ModuleNotFoundError as exc:
                raise RuntimeError(
                    "Docker execution requires the 'docker' Python package"
                ) from exc
            self._docker_client = docker.from_env()
            self._docker_client.ping()
        return self._docker_client


def _demux(output: Any) -> tuple[bytes, bytes]:
    if isinstance(output, tuple):
        stdout, stderr = output
        return bytes(stdout or b""), bytes(stderr or b"")
    return bytes(output or b""), b""
