"""Safe local Atomic Action runner implemented with Python stdlib only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent_core.operator_library import AtomicActionDefinition


class LocalSafeAtomicActionRunner:
    def run(
        self,
        action: AtomicActionDefinition,
        inputs: dict[str, Any],
    ) -> dict[str, Any]:
        rejection = _rejection_reason(action)
        if rejection:
            return {"status": "rejected", "reason": rejection}
        if action.atomic_action_id == "aa_file_type_detect":
            return _detect_file_type(_artifact_path(inputs))
        if action.atomic_action_id == "aa_strings_extract":
            return _extract_strings(
                _artifact_path(inputs),
                min_length=int(inputs.get("min_length", 4)),
            )
        return {"status": "unsupported", "reason": "unsupported_local_atomic_action"}


def _rejection_reason(action: AtomicActionDefinition) -> str | None:
    raw = action.raw or {}
    if action.execution_mode != "safe_command":
        return "execution_mode_not_safe_command"
    if action.risk != "local_read":
        return "risk_not_local_read"
    if bool(raw.get("networked", False)):
        return "networked_action_not_allowed"
    return None


def _artifact_path(inputs: dict[str, Any]) -> Path:
    value = inputs.get("artifact_path")
    if not value:
        raise ValueError("artifact_path is required")
    return Path(str(value))


def _detect_file_type(path: Path) -> dict[str, Any]:
    data = path.read_bytes()[:16]
    if data.startswith(b"\x7fELF"):
        file_type = "ELF binary"
    elif data.startswith(b"PK\x03\x04"):
        file_type = "ZIP archive"
    elif data.startswith(b"MZ"):
        file_type = "PE binary"
    else:
        file_type = "data"
    return {
        "file_type": file_type,
        "mime_type": "application/octet-stream",
        "artifact_path": str(path),
    }


def _extract_strings(path: Path, *, min_length: int = 4) -> dict[str, Any]:
    data = path.read_bytes()
    strings: list[str] = []
    current = bytearray()
    for byte in data:
        if 32 <= byte <= 126:
            current.append(byte)
            continue
        if len(current) >= min_length:
            strings.append(current.decode("ascii", errors="ignore"))
        current = bytearray()
    if len(current) >= min_length:
        strings.append(current.decode("ascii", errors="ignore"))
    return {
        "interesting_strings": strings,
        "string_indicators": _string_indicators(strings),
    }


def _string_indicators(strings: list[str]) -> list[str]:
    indicators: list[str] = []
    joined = "\n".join(strings).lower()
    if "http://" in joined or "https://" in joined:
        indicators.append("url")
    if "authorization" in joined:
        indicators.append("auth_header")
    if "/etc/" in joined:
        indicators.append("unix_path")
    return indicators
