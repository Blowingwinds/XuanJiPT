"""Evidence normalization agent for the Stage 5 reporting boundary."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..blackboard_summary import build_blackboard_summary, render_blackboard_summary
from ..evidence import EvidenceStore, evidence_records_from_delta


class EvidenceAgent:
    """Archive normalized Delta evidence and refresh the controlled summary."""

    agent_id = "evidence-agent"

    def run(self, state: dict[str, Any]) -> dict[str, Any]:
        next_state = deepcopy(state)
        if "blackboard_deltas" not in next_state and next_state.get("blackboard_delta"):
            next_state["blackboard_deltas"] = [deepcopy(next_state["blackboard_delta"])]
        store = EvidenceStore(next_state.get("evidence_records") or [])
        for index, delta in enumerate(next_state.get("blackboard_deltas") or [], start=1):
            if not isinstance(delta, dict):
                continue
            store.extend(evidence_records_from_delta(delta, delta_index=index))

        next_state["evidence_records"] = store.snapshot()
        next_state["evidence_refs"] = [
            record["evidence_ref"] for record in next_state["evidence_records"]
        ]
        summary = build_blackboard_summary(next_state)
        next_state["blackboard_summary_data"] = summary
        next_state["blackboard_summary"] = render_blackboard_summary(summary)
        next_state["evidence_agent_id"] = self.agent_id
        return next_state
