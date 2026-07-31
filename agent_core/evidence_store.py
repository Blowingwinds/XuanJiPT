"""Compatibility exports for the Stage 5 local evidence store."""

from .evidence import EvidenceStore, evidence_records_from_delta

__all__ = ["EvidenceStore", "evidence_records_from_delta"]
