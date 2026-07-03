"""CLI entry point for the XuanJiPT phase-one mock assessment."""

from __future__ import annotations

import argparse

from .core.orchestrator import run_mock_assessment
from .outputs.report_generator import write_pdf_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a safe mock XuanJiPT assessment.")
    parser.add_argument(
        "--input",
        default="examples/input_basic_assessment.json",
        help="Assessment request JSON path.",
    )
    parser.add_argument(
        "--output",
        default="outputs/report.pdf",
        help="PDF report output path.",
    )
    args = parser.parse_args()

    summary = run_mock_assessment(args.input)
    output_path = write_pdf_report(summary, args.output)
    validation = "passed" if summary["validation_valid"] else "failed"
    print(f"PDF report: {output_path}")
    print(f"Validation: {validation}")
    print(f"Route: {summary.get('selected_route_id')}")


if __name__ == "__main__":
    main()
