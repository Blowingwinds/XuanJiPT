from __future__ import annotations

from dataclasses import dataclass

import pytest

from tool_library.backend_router import BackendRouter
from tool_library.execution_models import BackendKind, BackendResult, ToolHealth
from tool_library.pentagi_catalog import PentagiToolCatalog


CATALOG_PATH = "knowledge_base/tools/pentagi_compatibility.yaml"


@dataclass
class StubAdapter:
    tool_id: str


class StubBackend:
    def __init__(self, backend_id: str, *, available: bool = True) -> None:
        self.backend_id = backend_id
        self.available = available

    def health_check(self, executable: str) -> ToolHealth:
        return ToolHealth(
            available=self.available,
            executable=executable,
            error_code="" if self.available else "backend_down",
        )

    def execute(self, spec) -> BackendResult:
        return BackendResult(status="success", exit_code=0)


def _policy(
    *,
    docker_tools: tuple[str, ...] = ("file",),
    service_tools: tuple[str, ...] = (),
    allow_preproduction: bool = True,
) -> dict:
    return {
        "capability_routing": {
            "allow_preproduction": allow_preproduction,
            "require_backend_health": True,
            "backends": {
                "docker_flow": {
                    "enabled": True,
                    "capabilities": list(docker_tools),
                },
                "service": {
                    "enabled": True,
                    "capabilities": list(service_tools),
                },
            },
        }
    }


def _context(**overrides) -> dict:
    values = {
        "flow_id": "flow-001",
        "task_id": "task-001",
        "authorized_scope": ["/work/sample.bin"],
        "_resolved_executable": "file",
    }
    values.update(overrides)
    return values


def _router(*, policy=None, docker=None, service=None) -> BackendRouter:
    backends = []
    if docker is not None:
        backends.append((BackendKind.DOCKER_FLOW, docker))
    if service is not None:
        backends.append((BackendKind.SERVICE, service))
    return BackendRouter(
        catalog=PentagiToolCatalog.load(CATALOG_PATH),
        deployment_policy=policy or _policy(),
        backends=backends,
    )


def test_router_selects_the_exact_cataloged_backend() -> None:
    docker = StubBackend("docker")
    service = StubBackend("service")
    router = _router(docker=docker, service=service)

    route = router.route(StubAdapter("file"), _context())

    assert route.allowed is True
    assert route.backend_kind is BackendKind.DOCKER_FLOW
    assert route.backend is docker
    assert route.health is not None and route.health.available is True


def test_runtime_context_cannot_override_cataloged_backend_kind() -> None:
    docker = StubBackend("docker")
    service = StubBackend("service")
    router = _router(docker=docker, service=service)

    route = router.route(
        StubAdapter("file"),
        _context(backend_kind="service", backend_id="service"),
    )

    assert route.allowed is True
    assert route.backend_kind is BackendKind.DOCKER_FLOW
    assert route.backend is docker


def test_disabled_capability_returns_structured_rejection() -> None:
    router = _router(
        docker=StubBackend("docker"),
        policy=_policy(allow_preproduction=False),
    )

    route = router.route(StubAdapter("file"), _context())

    assert route.allowed is False
    assert route.error_code == "capability_disabled"
    assert route.reason_code == "catalog_not_production_enabled"
    assert route.backend is None


def test_router_never_falls_back_to_another_or_mock_backend() -> None:
    router = _router(
        docker=StubBackend("docker"),
        policy=_policy(service_tools=("browser",)),
    )

    route = router.route(
        StubAdapter("browser"),
        _context(_resolved_executable="browser"),
    )

    assert route.allowed is False
    assert route.error_code == "backend_not_registered"
    assert route.backend is None


def test_router_rejects_duplicate_backend_ids_and_kinds() -> None:
    catalog = PentagiToolCatalog.load(CATALOG_PATH)
    with pytest.raises(ValueError, match="duplicate backend_id"):
        BackendRouter(
            catalog=catalog,
            deployment_policy=_policy(),
            backends=[
                (BackendKind.DOCKER_FLOW, StubBackend("same")),
                (BackendKind.SERVICE, StubBackend("same")),
            ],
        )
    with pytest.raises(ValueError, match="duplicate backend kind"):
        BackendRouter(
            catalog=catalog,
            deployment_policy=_policy(),
            backends=[
                (BackendKind.DOCKER_FLOW, StubBackend("one")),
                (BackendKind.DOCKER_FLOW, StubBackend("two")),
            ],
        )


def test_policy_requires_authorized_scope_and_healthy_backend() -> None:
    no_scope = _router(docker=StubBackend("docker")).route(
        StubAdapter("file"),
        _context(authorized_scope=[]),
    )
    unhealthy = _router(docker=StubBackend("docker", available=False)).route(
        StubAdapter("file"),
        _context(),
    )

    assert no_scope.error_code == "capability_disabled"
    assert no_scope.reason_code == "authorized_scope_required"
    assert unhealthy.error_code == "backend_unhealthy"
    assert unhealthy.reason_code == "backend_down"


def test_unknown_or_prohibited_capability_has_no_backend() -> None:
    router = _router(docker=StubBackend("docker"))

    unknown = router.route(StubAdapter("raw_shell"), _context())
    prohibited = router.route(StubAdapter("terminal"), _context())

    assert unknown.error_code == "capability_disabled"
    assert unknown.reason_code == "catalog_entry_missing"
    assert prohibited.error_code == "capability_disabled"
    assert prohibited.reason_code == "catalog_policy_prohibited"
