"""Flow-owned Docker sandbox lifecycle and artifact facade."""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Iterable

from tool_library.backends.docker_artifacts import (
    ArtifactPayload,
    ArtifactRef,
    DockerArtifactExchange,
)
from tool_library.backends.docker_engine import DockerSdkEngine, FlowSandbox


@dataclass(frozen=True, slots=True)
class SandboxReconcileReport:
    kept_flow_ids: tuple[str, ...] = ()
    removed_flow_ids: tuple[str, ...] = ()
    duplicate_container_ids: tuple[str, ...] = ()


class FlowSandboxService:
    def __init__(
        self,
        *,
        engine: DockerSdkEngine,
        image: str,
        profile: str,
        max_artifact_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        self.engine = engine
        self.image = str(image).strip()
        self.profile = str(profile).strip()
        if not self.image:
            raise ValueError("Docker image is required")
        if not self.profile:
            raise ValueError("sandbox profile is required")
        user_parts = str(engine.user or "").split(":", 1)
        if not user_parts[0].isdigit() or (
            len(user_parts) == 2 and not user_parts[1].isdigit()
        ):
            raise ValueError("sandbox artifact owner must use a numeric user")
        file_uid = int(user_parts[0])
        file_gid = int(user_parts[1]) if len(user_parts) == 2 else file_uid
        if file_uid == 0 or file_gid == 0:
            raise ValueError("sandbox artifact owner must be non-root")
        self.artifacts = DockerArtifactExchange(
            engine,
            max_artifact_bytes=max_artifact_bytes,
            file_uid=file_uid,
            file_gid=file_gid,
        )
        self._lock = RLock()

    def ensure(self, flow_id: str) -> FlowSandbox:
        with self._lock:
            return self.engine.ensure_flow_sandbox(
                flow_id,
                image=self.image,
                profile=self.profile,
            )

    def put_artifact(
        self,
        flow_id: str,
        path: str,
        stream,
        *,
        expected_sha256: str | None = None,
        media_type: str = "application/octet-stream",
    ) -> ArtifactRef:
        with self._lock:
            sandbox = self.ensure(flow_id)
            return self.artifacts.put(
                flow_id=sandbox.flow_id,
                container_id=sandbox.container_id,
                path=path,
                stream=stream,
                expected_sha256=expected_sha256,
                media_type=media_type,
            )

    def get_artifact(
        self,
        flow_id: str,
        path: str,
        *,
        expected_sha256: str | None = None,
        media_type: str = "application/octet-stream",
    ) -> ArtifactPayload:
        with self._lock:
            sandbox = self.ensure(flow_id)
            return self.artifacts.get(
                flow_id=sandbox.flow_id,
                container_id=sandbox.container_id,
                path=path,
                expected_sha256=expected_sha256,
                media_type=media_type,
            )

    def stop(self, flow_id: str) -> bool:
        with self._lock:
            return self.engine.stop_flow_sandbox(flow_id)

    def remove(self, flow_id: str) -> bool:
        with self._lock:
            return self.engine.remove_flow_sandbox(flow_id)

    def reconcile(self, active_flow_ids: Iterable[str]) -> SandboxReconcileReport:
        active = {str(flow_id) for flow_id in active_flow_ids if str(flow_id)}
        kept: set[str] = set()
        removed: set[str] = set()
        duplicates: list[str] = []
        with self._lock:
            by_flow: dict[str, list[FlowSandbox]] = {}
            for sandbox in self.engine.managed_sandboxes():
                by_flow.setdefault(sandbox.flow_id, []).append(sandbox)
            for flow_id, sandboxes in by_flow.items():
                if flow_id not in active:
                    if self.engine.remove_flow_sandbox(flow_id):
                        removed.add(flow_id)
                    continue
                kept.add(flow_id)
                for duplicate in sandboxes[1:]:
                    self.engine.remove_exact_sandbox(duplicate, remove_volume=False)
                    duplicates.append(duplicate.container_id)
        return SandboxReconcileReport(
            kept_flow_ids=tuple(sorted(kept)),
            removed_flow_ids=tuple(sorted(removed)),
            duplicate_container_ids=tuple(sorted(duplicates)),
        )
