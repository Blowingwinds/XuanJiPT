"""Stage 5 report assembly and legacy PDF compatibility."""

from .agent import ReportAgent, build_assessment_report
from .legacy_pdf import build_report_lines, generate_markdown_report, write_pdf_report
from .models import AssessmentReport
from .serializers import render_report, write_report

__all__ = [
    "AssessmentReport",
    "ReportAgent",
    "build_assessment_report",
    "build_report_lines",
    "generate_markdown_report",
    "render_report",
    "write_pdf_report",
    "write_report",
]
