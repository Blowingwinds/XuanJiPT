"""CLI entry point for the XuanJiPT phase-one mock assessment."""

from __future__ import annotations

import argparse
from typing import Callable

from agent_core.chat import run_interactive_chat
from agent_core.flow.cli import build_flow_application
from agent_core.orchestrator import run_mock_assessment
from agent_core.reporting import write_pdf_report


def main(
    argv: list[str] | None = None,
    *,
    input_func: Callable[[str], str] = input,
) -> None:
    parser = argparse.ArgumentParser(description="Run XuanJiPT.")
    parser.add_argument(
        "--input",
        default=None,
        help="Assessment request JSON path.",
    )
    parser.add_argument(
        "--output",
        default="outputs/reports/report.pdf",
        help="PDF report output path.",
    )
    parser.add_argument(
        "--chat",
        action="store_true",
        help="Start the interactive agent chat interface.",
    )
    parser.add_argument(
        "--db",
        default="outputs/flow.sqlite",
        help="Durable Flow SQLite path used by interactive chat.",
    )
    args = parser.parse_args(argv)

    if args.chat or args.input is None:
        application = build_flow_application(args.db)
        try:
            run_interactive_chat(
                input_func=input_func,
                flow_service=application.service,
            )
        finally:
            application.close()
        return

    summary = run_mock_assessment(args.input)
    output_path = write_pdf_report(summary, args.output)
    validation = "passed" if summary["validation_valid"] else "failed"
    print(f"PDF report: {output_path}")
    print(f"Validation: {validation}")
    print(f"Route: {summary.get('selected_route_id')}")


if __name__ == "__main__":
    main()
