"""Unified Stage 6 LangGraph command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .stage6_runtime import Stage6Runtime, is_stage6_paused


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the legacy JSON compatibility entry for the XuanJiPT "
            "LangGraph runtime; use agent_core.flow_cli for new Flows."
        )
    )
    parser.add_argument(
        "--input",
        default="inputs/examples/input_basic_assessment.json",
        help="Assessment request JSON path.",
    )
    parser.add_argument(
        "--approvals",
        help="Optional approval decisions JSON path for one-shot execution.",
    )
    parser.add_argument(
        "--thread-id",
        default="stage6-cli-local",
        help="LangGraph checkpoint thread ID.",
    )
    parser.add_argument(
        "--output",
        default="outputs/mvp/stage6-result.json",
        help="JSON result output path.",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=20,
        help="Maximum ticks for each Stage 3 execution segment.",
    )
    args = parser.parse_args(argv)

    request = _read_object(Path(args.input), label="Stage 6 input")
    approvals = (
        _read_list(Path(args.approvals), label="Stage 6 approvals")
        if args.approvals
        else []
    )
    result = Stage6Runtime(default_max_ticks=args.max_ticks).invoke(
        request,
        approvals=approvals,
        thread_id=args.thread_id,
        max_ticks=args.max_ticks,
    )
    output = _serializable_result(result)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    if is_stage6_paused(result):
        print(f"Stage 6 paused for approval: {path}")
        print(f"Actions: {result.get('approval_request', {}).get('action_ids', [])}")
    else:
        print(f"Stage 6 result: {path}")
        print(f"Status: {result.get('stage6_status')}")
        print(f"Runtime reason: {result.get('terminal_status')}")
    return 0


def _serializable_result(result: dict[str, Any]) -> dict[str, Any]:
    output = dict(result)
    output.pop("__interrupt__", None)
    output["stage6_paused"] = is_stage6_paused(result)
    return output


def _read_object(path: Path, *, label: str) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{label} JSON must be an object")
    return payload


def _read_list(path: Path, *, label: str) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(
        isinstance(item, dict) for item in payload
    ):
        raise ValueError(f"{label} JSON must be an array of objects")
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
