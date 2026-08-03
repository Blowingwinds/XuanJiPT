"""Safe report generation for phase-one mock assessment output."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def generate_markdown_report(state: dict[str, Any]) -> str:
    graph_id = state.get("graph_id", "unknown")
    return f"# PTT-DAG Report\n\nGraph: `{graph_id}`\n"


def build_report_lines(summary: dict[str, Any]) -> list[str]:
    validation_label = "passed" if summary.get("validation_valid") else "failed"
    status_counts = summary.get("action_status_counts", {})
    result_ids = summary.get("action_result_ids", [])

    lines = [
        "XuanJiPT Assessment Report",
        "",
        f"Graph: {summary.get('graph_id', 'unknown')}",
        f"Route: {summary.get('selected_route_id', 'none')}",
        f"Route selection: {summary.get('route_selection_reason', 'unknown')}",
        f"Validation: {validation_label}",
        f"Mock execution ticks: {summary.get('tick_count', 0)}",
        f"Nodes: {summary.get('node_count', 0)}",
        f"Edges: {summary.get('edge_count', 0)}",
        "",
        "Action status counts:",
    ]
    if status_counts:
        for status, count in sorted(status_counts.items()):
            lines.append(f"- {status}: {count}")
    else:
        lines.append("- none: 0")

    lines.extend(["", "Recorded mock action results:"])
    if result_ids:
        for action_id in result_ids:
            lines.append(f"- {action_id}")
    else:
        lines.append("- none")

    if not summary.get("validation_valid") and summary.get("validation_errors"):
        lines.extend(["", "Validation errors:"])
        for index, _error in enumerate(summary["validation_errors"], start=1):
            lines.append(f"- validation_error_{index}")

    lines.extend(
        [
            "",
            "Safety note:",
            "This report contains only structured mock assessment summaries.",
            "Raw adapter output and sensitive execution details are intentionally omitted.",
        ]
    )
    return [_sanitize_line(line) for line in lines]


def write_pdf_report(summary: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = build_report_lines(summary)
    path.write_bytes(_build_pdf_bytes(lines))
    return path


def _build_pdf_bytes(lines: list[str]) -> bytes:
    content = _page_content(lines)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"\nendstream",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii"))
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(pdf)


def _page_content(lines: list[str]) -> bytes:
    commands = ["BT", "/F1 12 Tf", "72 740 Td"]
    for index, line in enumerate(lines[:44]):
        if index:
            commands.append("0 -16 Td")
        commands.append(f"({_escape_pdf_text(line)}) Tj")
    commands.append("ET")
    return "\n".join(commands).encode("ascii")


def _sanitize_line(value: Any) -> str:
    text = str(value)
    for forbidden in ("command", "payload", "exploit"):
        text = text.replace(forbidden, "[redacted]")
        text = text.replace(forbidden.upper(), "[redacted]")
        text = text.replace(forbidden.title(), "[redacted]")
    return text.encode("ascii", errors="replace").decode("ascii")


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
