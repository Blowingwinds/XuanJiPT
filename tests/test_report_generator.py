from pathlib import Path

from ptt_orchestrator.core.orchestrator import run_mock_assessment
from ptt_orchestrator.outputs.report_generator import (
    build_report_lines,
    write_pdf_report,
)


def test_build_report_lines_include_safe_summary_only() -> None:
    summary = run_mock_assessment("examples/input_basic_assessment.json")

    lines = build_report_lines(summary)
    text = "\n".join(lines).lower()

    assert "xuanjipt assessment report" in text
    assert "route_basic_exposure_assessment" in text
    assert "validation: passed" in text
    assert "command" not in text
    assert "payload" not in text
    assert "exploit" not in text


def test_write_pdf_report_creates_pdf_file(tmp_path: Path) -> None:
    summary = run_mock_assessment("examples/input_basic_assessment.json")
    output_path = tmp_path / "assessment_report.pdf"

    written = write_pdf_report(summary, output_path)
    content = written.read_bytes()

    assert written == output_path
    assert content.startswith(b"%PDF-")
    assert b"%%EOF" in content
    assert b"XuanJiPT Assessment Report" in content
    assert b"route_basic_exposure_assessment" in content


def test_write_pdf_report_creates_parent_directories(tmp_path: Path) -> None:
    summary = run_mock_assessment(
        {
            "goal": "out of scope test",
            "intent": "basic_security_assessment",
            "scope": ["10.0.0.1"],
            "constraints": {"allow_high_risk": False, "max_risk_level": "medium"},
        }
    )
    output_path = tmp_path / "nested" / "failed_validation.pdf"

    written = write_pdf_report(summary, output_path)
    content = written.read_bytes()

    assert written.exists()
    assert written == output_path
    assert b"Validation: failed" in content
    assert b"10.0.0.1" not in content
