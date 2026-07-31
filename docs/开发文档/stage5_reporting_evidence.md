# Stage 5 Reporting and Evidence

Stage 5 is a read-only terminal aggregation layer over the sealed Stage 2,
Stage 3, and Stage 4 runtimes.

```text
PTT-DAG history
TargetBlackboard truth
BlackboardDelta records
Lease and approval events
    -> EvidenceAgent
    -> controlled Blackboard Summary
    -> ReportAgent
    -> JSON / Markdown / PDF
```

## Evidence Boundary

`agent_core/evidence.py` defines `EvidenceRecord` and the in-memory
`EvidenceStore`. Evidence is deduplicated by `evidence_ref` and retains only
provenance, normalized summaries, confidence, and truth-version metadata.
Raw process output is never stored in the evidence model.

`agent_core/agents/evidence_agent.py` converts `BlackboardDelta` records into
evidence records and refreshes the bounded `blackboard_summary` field.

## Summary Boundary

`agent_core/blackboard_summary.py` exposes only bounded, redacted facts:

- target assets, services, and normalized facts;
- findings and evidence references;
- Action status counts and blocked/waiting IDs;
- recent deltas and pruning events;
- the current `truth_version`.

The summary is suitable for ReplanAgent and ReportAgent consumption. It is not
a raw execution log.

## Report Boundary

`agent_core/report_agent.py` builds the `stage5.v1` report model. It accepts a
raw runtime state or the JSON result produced by the Stage 3/4 runners. The
report includes PTT-DAG status, findings, evidence, pruning, approval, lease,
validation, and execution sections.

`agent_core/report_serializers.py` supports JSON, Markdown, and dependency-free
PDF output. Redaction is always enabled at the report boundary, even when a
policy file accidentally requests raw output.

## CLI

```text
python -m agent_core.stage5_mvp_runner --format json
python -m agent_core.stage5_mvp_runner --format markdown
python -m agent_core.stage5_mvp_runner --format pdf
python -m agent_core.stage5_mvp_runner --mode stage4
python -m agent_core.stage5_mvp_runner --mode stage4 --artifact <path>
```

Stage 5 does not add Docker, remote execution, a distributed evidence store, or
LLM report polishing. Those concerns remain outside the current local MVP.
