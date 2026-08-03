"""Bounded text previews for evidence without credential disclosure."""

from __future__ import annotations

import re


_HEADER_SECRET = re.compile(
    r"(?im)\b(authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]*"
)
_KEY_VALUE_SECRET = re.compile(
    r"(?im)\b(password|passwd|secret|api[_-]?key|access[_-]?token|token)"
    r"\s*[:=]\s*[^\s,;&]+"
)
_BEARER_SECRET = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*")


def redact_preview(data: bytes, media_type: str, *, max_chars: int) -> str:
    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if not _is_text(media_type):
        return f"[BINARY {min(len(data), max_chars)} BYTES]"
    text = bytes(data).decode("utf-8", errors="replace")
    text = _HEADER_SECRET.sub(lambda match: f"{match.group(1)}: [REDACTED]", text)
    text = _KEY_VALUE_SECRET.sub(
        lambda match: f"{match.group(1)}=[REDACTED]",
        text,
    )
    text = _BEARER_SECRET.sub("Bearer [REDACTED]", text)
    return text[:max_chars]


def _is_text(media_type: str) -> bool:
    normalized = str(media_type).casefold()
    return normalized.startswith("text/") or any(
        marker in normalized
        for marker in ("json", "xml", "yaml", "javascript", "markdown")
    )
