from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Mapping, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tool_library.tool_image import main as tool_image_main
from tool_library.tool_image_release import (
    apply_local_image_cleanup,
    candidate_main,
    evidence_main,
    plan_local_image_cleanup,
)


def _list_local_image_refs(
    runner: Callable[..., Any] | None = None,
) -> tuple[Mapping[str, Any], ...]:
    execute = runner or subprocess.run
    completed = execute(
        ("docker", "image", "ls", "--format", "{{json .}}"),
        check=True,
        capture_output=True,
        text=True,
    )
    refs: list[Mapping[str, Any]] = []
    for raw_line in str(completed.stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        value = json.loads(line)
        if not isinstance(value, Mapping):
            raise ValueError("docker image ls returned a non-object record")
        refs.append(value)
    return tuple(refs)


def cleanup_main(
    argv: Sequence[str] | None = None,
    *,
    runner: Callable[..., Any] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Plan or explicitly apply repository-scoped local image cleanup."
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--reproducibility", type=Path, required=True)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Remove only the candidates in the generated plan.",
    )
    args = parser.parse_args(tuple(argv or ()))
    refs = _list_local_image_refs(runner)
    plan = plan_local_image_cleanup(
        args.manifest,
        args.reproducibility,
        refs,
    )
    result = apply_local_image_cleanup(plan, apply=args.apply, runner=runner)
    print(
        json.dumps(
            {"plan": plan.as_dict(), "result": result.as_dict()},
            sort_keys=True,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "cleanup-local":
        return cleanup_main(arguments[1:])
    if arguments and arguments[0] == "candidate":
        return candidate_main(arguments)
    if arguments and arguments[0] == "generate-evidence":
        return evidence_main(arguments)
    return tool_image_main(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
