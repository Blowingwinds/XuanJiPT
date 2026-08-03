"""Authorization decisions for PentAGI-compatible memory writes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class MemoryAuthorizationDecision:
    allowed: bool
    reason_code: str = ""
    message: str = ""


class MemoryAuthorizationPolicy:
    def authorize_store(
        self,
        record: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> MemoryAuthorizationDecision:
        approval = context.get("approval")
        if not isinstance(approval, Mapping) or approval.get("decision") != "approved":
            return _deny("memory_approval_invalid", "memory write requires structured approval")
        if any(
            str(approval.get(name) or "") != str(context.get(name) or "")
            for name in ("flow_id", "action_id")
        ):
            return _deny("memory_approval_invalid", "memory approval is not bound to the current Flow and Action")
        if (
            str(record.get("sensitivity")) == "sensitive"
            and str(record.get("redaction_state")) != "redacted"
        ):
            return _deny("memory_sensitive_unredacted", "sensitive memory must be redacted before storage")
        return MemoryAuthorizationDecision(allowed=True)


def _deny(code: str, message: str) -> MemoryAuthorizationDecision:
    return MemoryAuthorizationDecision(False, code, message)
