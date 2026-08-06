"""Read-only verifier for the preproduction capability acceptance matrix."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

import yaml


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = PROJECT_ROOT / "docs" / "开发文档" / "tool_migration_acceptance_matrix.yaml"
DEFAULT_EXECUTION_POLICY = PROJECT_ROOT / "knowledge_base" / "policies" / "execution_policy.yaml"
DEFAULT_EGRESS_POLICY = PROJECT_ROOT / "knowledge_base" / "policies" / "egress_policy.yaml"
DOCKER_TOOLS = frozenset({"file", "strings", "nmap", "readelf", "objdump", "openssl"})
REQUIRED_FAULT_PLANS = frozenset(
    {
        "container_death",
        "daemon_unavailable",
        "worker_crash",
        "sqlite_busy",
        "lease_expired",
        "stale_fence",
        "cancelled",
        "timeout",
        "output_overflow",
        "network_denied",
    }
)
REQUIRED_ROW_FIELDS = frozenset(
    {
        "tool_id",
        "catalog_disposition",
        "adapter",
        "backend",
        "fake_evidence",
        "integration_evidence",
        "live_evidence",
        "scope",
        "approval",
        "cancellation",
        "image_digest",
        "policy_owner",
        "rollback_owner",
        "production_enabled",
        "residual_risk",
    }
)


def validate_preproduction_manifest(
    manifest: Mapping[str, Any],
    execution_policy: Mapping[str, Any],
    egress_policy: Mapping[str, Any],
) -> dict[str, Any]:
    errors: list[str] = []
    if manifest.get("schema_version") != "preproduction-acceptance.v1":
        errors.append("manifest_schema_invalid")

    real_execution = dict(execution_policy.get("real_execution") or {})
    if bool(real_execution.get("real_adapters_enabled", False)):
        errors.append("default_real_adapters_enabled")
    if list(real_execution.get("enabled_real_tools") or []):
        errors.append("default_real_tools_not_empty")
    container = dict(execution_policy.get("container") or {})
    if bool(container.get("enabled", False)):
        errors.append("default_container_enabled")
    if list(container.get("enabled_tools") or []):
        errors.append("default_container_tools_not_empty")
    routing = dict(execution_policy.get("capability_routing") or {})
    if bool(routing.get("allow_preproduction", False)):
        errors.append("default_preproduction_enabled")
    for backend_id, config in dict(routing.get("backends") or {}).items():
        backend = dict(config or {})
        if bool(backend.get("enabled", False)) or list(backend.get("capabilities") or []):
            errors.append(f"default_backend_enabled:{backend_id}")

    if bool(egress_policy.get("enabled", False)):
        errors.append("default_egress_enabled")
    for field in ("allowed_urls", "allow_private_addresses", "authorized_targets"):
        if list(egress_policy.get(field) or []):
            errors.append(f"default_egress_{field}_not_empty")
    for backend_id, config in dict(egress_policy.get("backends") or {}).items():
        backend = dict(config or {})
        if bool(backend.get("enabled", False)) or list(backend.get("allowed_urls") or []):
            errors.append(f"default_egress_backend_enabled:{backend_id}")

    _validate_verification_summary(manifest.get("verification_summary"), errors)
    _validate_release_decision(manifest.get("release_decision"), errors)

    required = {str(value) for value in (manifest.get("required_rows") or [])}
    rows = list(manifest.get("rows") or [])
    row_ids: list[str] = []
    for index, raw_row in enumerate(rows):
        if not isinstance(raw_row, Mapping):
            errors.append(f"row_not_object:{index}")
            continue
        row = dict(raw_row)
        tool_id = str(row.get("tool_id") or "").strip()
        row_ids.append(tool_id)
        missing = sorted(REQUIRED_ROW_FIELDS - set(row))
        if missing:
            errors.append(f"row_missing_fields:{tool_id or index}:{','.join(missing)}")
        if row.get("production_enabled") is not False:
            errors.append(f"production_enabled:{tool_id or index}")
        if not str(row.get("policy_owner") or "").strip():
            errors.append(f"missing_policy_owner:{tool_id or index}")
        if not str(row.get("rollback_owner") or "").strip():
            errors.append(f"missing_rollback_owner:{tool_id or index}")
        digest = str(row.get("image_digest") or "")
        if tool_id in DOCKER_TOOLS and not _is_sha256(digest):
            errors.append(f"missing_image_digest:{tool_id}")
        for evidence in row.get("live_evidence") or []:
            result = str(dict(evidence or {}).get("result") or "").casefold()
            if "skip" in result:
                errors.append(f"skipped_live_evidence:{tool_id}")

    if len(row_ids) != len(set(row_ids)):
        errors.append("duplicate_tool_rows")
    missing_rows = sorted(required - set(row_ids))
    if missing_rows:
        errors.append("missing_required_rows:" + ",".join(missing_rows))
    unknown_required = sorted(set(row_ids) - required)
    if unknown_required:
        errors.append("undeclared_rows:" + ",".join(unknown_required))

    blockers = [str(value) for value in (manifest.get("readiness_blockers") or [])]
    declared_ready = manifest.get("full_flow_execution_ready") is True
    if declared_ready and blockers:
        errors.append("ready_with_blockers")
    return {
        "valid": not errors,
        "full_flow_execution_ready": bool(declared_ready and not blockers and not errors),
        "errors": errors,
        "readiness_blockers": blockers,
        "row_count": len(rows),
    }


def _validate_verification_summary(raw_summary: Any, errors: list[str]) -> None:
    if not isinstance(raw_summary, Mapping):
        errors.append("verification_summary_missing")
        return
    summary = dict(raw_summary)
    regression = summary.get("full_non_live_regression")
    if not isinstance(regression, Mapping):
        errors.append("verification_regression_missing")
    else:
        passed = dict(regression).get("passed")
        skipped = dict(regression).get("skipped")
        if isinstance(passed, bool) or not isinstance(passed, int) or passed <= 0:
            errors.append("verification_regression_passed_invalid")
        if isinstance(skipped, bool) or not isinstance(skipped, int) or skipped < 0:
            errors.append("verification_regression_skipped_invalid")
    for field in ("compileall_passed", "image_verified", "default_policy_disabled"):
        if summary.get(field) is not True:
            errors.append(f"verification_{field}_required")
    if summary.get("production_approved") is not False:
        errors.append("verification_production_approved")
    residue = summary.get("managed_docker_residue")
    if not isinstance(residue, Mapping):
        errors.append("verification_docker_residue_missing")
    else:
        residue_values = dict(residue)
        if residue_values.get("containers") != 0:
            errors.append("verification_managed_containers_not_zero")
        if residue_values.get("volumes") != 0:
            errors.append("verification_managed_volumes_not_zero")

    failure = summary.get("failure_injection")
    if not isinstance(failure, Mapping):
        errors.append("failure_injection_summary_missing")
        return
    failure_values = dict(failure)
    if failure_values.get("local_fake_only") is not True:
        errors.append("failure_injection_not_local_fake")
    if set(str(value) for value in failure_values.get("fault_plans") or []) != REQUIRED_FAULT_PLANS:
        errors.append("failure_injection_fault_matrix_incomplete")
    if failure_values.get("real_network_calls") != 0:
        errors.append("failure_injection_real_network_used")
    if failure_values.get("daemon_or_vm_stop_calls") != 0:
        errors.append("failure_injection_daemon_or_vm_stopped")
    passed = failure_values.get("passed")
    if isinstance(passed, bool) or not isinstance(passed, int) or passed <= 0:
        errors.append("failure_injection_passed_invalid")


def _validate_release_decision(raw_decision: Any, errors: list[str]) -> None:
    if not isinstance(raw_decision, Mapping):
        errors.append("release_decision_missing")
        return
    decision = dict(raw_decision)
    if decision.get("environment") != "preproduction":
        errors.append("release_environment_invalid")
    if decision.get("preproduction_test_only_accepted") is not True:
        errors.append("release_preproduction_not_accepted")
    if decision.get("production_enabled") is not False:
        errors.append("release_production_enabled")
    if decision.get("production_decision") != "blocked":
        errors.append("release_production_not_blocked")
    if not list(decision.get("production_blockers") or []):
        errors.append("release_production_blockers_missing")


def verify_files(
    manifest_path: str | Path = DEFAULT_MANIFEST,
    execution_policy_path: str | Path = DEFAULT_EXECUTION_POLICY,
    egress_policy_path: str | Path = DEFAULT_EGRESS_POLICY,
) -> dict[str, Any]:
    return validate_preproduction_manifest(
        _load_yaml(manifest_path),
        _load_yaml(execution_policy_path),
        _load_yaml(egress_policy_path),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--execution-policy", default=str(DEFAULT_EXECUTION_POLICY))
    parser.add_argument("--egress-policy", default=str(DEFAULT_EGRESS_POLICY))
    parser.add_argument("--require-ready", action="store_true")
    args = parser.parse_args(argv)
    result = verify_files(args.manifest, args.execution_policy, args.egress_policy)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if not result["valid"]:
        return 1
    if args.require_ready and not result["full_flow_execution_ready"]:
        return 2
    return 0


def _load_yaml(path: str | Path) -> dict[str, Any]:
    candidate = Path(path)
    data = yaml.safe_load(candidate.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError(f"YAML root must be an object: {candidate}")
    return dict(data)


def _is_sha256(value: str) -> bool:
    if not value.startswith("sha256:") or len(value) != 71:
        return False
    return all(character in "0123456789abcdef" for character in value[7:].casefold())


if __name__ == "__main__":
    raise SystemExit(main())
