"""Formatters for the deterministic Stage 5 report model."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def render_report(report: dict[str, Any], output_format: str) -> str | bytes:
    normalized = str(output_format).casefold()
    if normalized == "json":
        return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if normalized in {"md", "markdown"}:
        return _render_markdown(report)
    if normalized == "pdf":
        return _build_pdf_bytes(_render_markdown(report).splitlines())
    raise ValueError(f"unsupported report format: {output_format}")


def write_report(
    report: dict[str, Any],
    output_path: str | Path,
    output_format: str | None = None,
) -> Path:
    path = Path(output_path)
    format_name = output_format or path.suffix.removeprefix(".") or "json"
    content = render_report(report, format_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def _render_markdown(report: dict[str, Any]) -> str:
    sections = report.get("sections") or {}
    dag = sections.get("ptt_dag") or {}
    lines = [
        "# XuanJiPT Assessment Report",
        "",
        f"- Report version: `{report.get('report_version', '')}`",
        f"- Report status: `{report.get('status', '')}`",
        f"- Truth version: `{report.get('truth_version', 0)}`",
        f"- Generated at: `{report.get('generated_at', '')}`",
        f"- Goal: {report.get('goal') or 'not provided'}",
        f"- Scope: {', '.join(report.get('scope') or []) or 'not provided'}",
        "",
        "## PTT-DAG",
        "",
        f"Route: `{dag.get('route_id') or 'none'}`",
        f"Validation: `{(dag.get('validation') or {}).get('valid', False)}`",
        "",
        "| Action | Operator | Status | Target |",
        "| --- | --- | --- | --- |",
    ]
    for action in dag.get("actions", []) or []:
        lines.append(
            f"| {action.get('action_id', '')} | {action.get('operator_id', '')} | "
            f"{action.get('status', '')} | {action.get('target', '')} |"
        )

    lines.extend(["", "## Findings", ""])
    findings = sections.get("findings") or []
    if findings:
        for finding in findings:
            lines.append(
                f"- `{finding.get('severity', 'unknown')}` "
                f"{finding.get('title') or finding.get('finding_type') or 'finding'} "
                f"(`{finding.get('finding_id', '')}`)"
            )
    else:
        lines.append("No findings recorded.")

    lines.extend(["", "## Evidence", ""])
    evidence = sections.get("evidence") or []
    if evidence:
        for item in evidence:
            lines.append(
                f"- `{item.get('evidence_ref', '')}` from "
                f"`{item.get('source_action_id', '')}` ({item.get('evidence_kind', '')})"
            )
    else:
        lines.append("No evidence references recorded.")

    lines.extend(["", "## Pruning Events", ""])
    for event in sections.get("pruning_events") or []:
        lines.append(f"- `{event.get('action_id', '')}`: {event.get('reason', '')}")
    if not sections.get("pruning_events"):
        lines.append("No pruning events recorded.")

    lines.extend(["", "## Approval Events", ""])
    for event in sections.get("approval_events") or []:
        lines.append(
            f"- `{event.get('action_id', '')}`: {event.get('decision', '')} "
            f"({event.get('reason', '')})"
        )
    if not sections.get("approval_events"):
        lines.append("No approval events recorded.")
    return "\n".join(lines) + "\n"


def _build_pdf_bytes(lines: list[str]) -> bytes:
    safe_lines = [_ascii(line) for line in lines]
    content = _page_content(safe_lines)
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
    commands = ["BT", "/F1 10 Tf", "72 740 Td"]
    for index, line in enumerate(lines[:58]):
        if index:
            commands.append("0 -13 Td")
        commands.append(f"({_escape(line)}) Tj")
    commands.append("ET")
    return "\n".join(commands).encode("ascii")


def _ascii(value: Any) -> str:
    return str(value).encode("ascii", errors="replace").decode("ascii")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
