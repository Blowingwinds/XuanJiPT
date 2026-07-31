"""Stage 5 report runner composing sealed Stage 3/4 runtimes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from agent_core.report_agent import build_assessment_report
from agent_core.report_serializers import write_report
from agent_core.stage3_mvp_runner import run_stage3_mvp
from agent_core.stage4_local_binary_runner import run_local_binary_triage
from agent_core.agents.evidence_agent import EvidenceAgent
from knowledge_base.loaders import load_yaml


DEFAULT_OUTPUT_PATH = Path("outputs/reports/stage5-report.json")


def run_stage5_mvp(
    request: dict[str, Any] | None = None,
    approvals: list[dict[str, str]] | None = None,
    *,
    output_path: str | Path | None = None,
    output_format: str = "json",
    max_ticks: int = 20,
    mode: str = "stage3",
    artifact_path: str | Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Run a sealed runtime, then generate the Stage 5 report artifact."""

    if mode == "stage4":
        runtime_result = run_local_binary_triage(
            artifact_path or _artifact_from_request(request)
        )
    elif mode == "stage3":
        runtime_result = run_stage3_mvp(request or {}, approvals or [], max_ticks=max_ticks)
    else:
        raise ValueError(f"unsupported Stage 5 mode: {mode}")

    runtime_result = EvidenceAgent().run(runtime_result)
    policy = load_yaml("knowledge_base/policies/report_policy.yaml")
    report = build_assessment_report(
        runtime_result,
        generated_at=generated_at,
        policy=policy,
    )
    result = dict(runtime_result)
    result["report"] = report
    if output_path is not None:
        written = write_report(report, output_path, output_format)
        result["report_path"] = str(written)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a Stage 5 XuanJiPT report.")
    parser.add_argument("--input", default="inputs/examples/input_basic_assessment.json")
    parser.add_argument("--approvals")
    parser.add_argument("--mode", choices=("stage3", "stage4"), default="stage3")
    parser.add_argument(
        "--artifact",
        default=sys.executable,
        help="Stage 4 local binary artifact path; defaults to the current Python executable.",
    )
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH))
    parser.add_argument("--format", choices=("json", "markdown", "pdf"), default="json")
    parser.add_argument("--max-ticks", type=int, default=20)
    args = parser.parse_args(argv)

    request = _read_object(Path(args.input)) if args.mode == "stage3" else None
    approvals = _read_list(Path(args.approvals)) if args.approvals else []
    result = run_stage5_mvp(
        request,
        approvals,
        output_path=args.output,
        output_format=args.format,
        max_ticks=args.max_ticks,
        mode=args.mode,
        artifact_path=args.artifact,
    )
    report = result["report"]
    print(f"Stage 5 report: {result['report_path']}")
    print(f"Status: {report['status']}")
    print(f"Truth version: {report['truth_version']}")
    print(f"Findings: {len(report['sections']['findings'])}")
    return 0


def _read_object(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Stage 5 input JSON must be an object")
    return payload


def _read_list(path: Path) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
        raise ValueError("Stage 5 approvals JSON must be an array of objects")
    return payload


def _artifact_from_request(request: dict[str, Any] | None) -> str:
    if request and request.get("artifact_path"):
        return str(request["artifact_path"])
    return sys.executable


if __name__ == "__main__":
    raise SystemExit(main())
