"""Thin four-agent runtime wrappers."""

from typing import Any

from .base import StateAgent
from .arbiter_agent import ArbiterAgent
from .approval_agent import ApprovalAgent
from .leased_execution_agent import LeasedExecutionAgent
from .intent_agent import IntentAgent
from .plan_agent import PlanAgent
from .recon_agent import ReconAgent
from .replan_agent import ReplanAgent
from .evidence_agent import EvidenceAgent
from .report_agent import ReportAgent

__all__ = [
    "ArbiterAgent",
    "ApprovalAgent",
    "ExecutionAgent",
    "LeasedExecutionAgent",
    "IntentAgent",
    "PlanAgent",
    "ReconAgent",
    "ReplanAgent",
    "EvidenceAgent",
    "ReportAgent",
    "StateAgent",
]


def __getattr__(name: str) -> Any:
    if name == "ExecutionAgent":
        from .execution_agent import ExecutionAgent

        return ExecutionAgent
    raise AttributeError(name)
