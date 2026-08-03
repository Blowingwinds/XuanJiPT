"""PentAGI-compatible typed browser adapter."""

from __future__ import annotations

from typing import Any

from tool_library.backends.browser_service import BrowserServiceBackend
from tool_library.execution_models import AtomicActionResult


class BrowserFetchAdapter:
    tool_id = "browser"
    _MODES = {"markdown", "html", "links"}

    def __init__(self, backend: BrowserServiceBackend) -> None:
        self.backend = backend

    def validate(self, inputs: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        unknown = set(inputs) - {"url", "mode"}
        if unknown:
            raise ValueError(f"unknown browser input: {sorted(unknown)[0]}")
        url = str(inputs.get("url") or "").strip()
        if not url:
            raise ValueError("url is required")
        mode = str(inputs.get("mode") or "markdown").strip().lower()
        if mode not in self._MODES:
            raise ValueError("mode must be markdown, html, or links")
        return {"url": url, "mode": mode}

    def execute(self, inputs: dict[str, Any], context: dict[str, Any]) -> AtomicActionResult:
        values = self.validate(inputs, context)
        return self.backend.fetch(url=values["url"], mode=values["mode"], context=context)
