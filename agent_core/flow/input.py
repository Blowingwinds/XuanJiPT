"""Natural-language intent adaptation and explicit authorization policy."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
import ipaddress
import json
import re
from typing import Any, Mapping, Protocol, runtime_checkable
from urllib.parse import urlsplit

from .models import (
    FlowTaskRequest,
    PendingQuestion,
    QuestionKind,
)
from ..intent_analysis import IntentAnalysisResult, parse_intent_analysis_result


HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class ScopeQuality(StrEnum):
    EXPLICIT = "explicit"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"


@runtime_checkable
class AnalyzerProtocol(Protocol):
    def analyze(self, raw_text: str) -> Mapping[str, Any] | str:
        ...


@dataclass(frozen=True, slots=True)
class NormalizedIntent:
    raw_text: str
    language: str
    title: str
    intent_class: str
    assessment_intent: str | None
    goal: str
    constraints: dict[str, Any]
    targets: tuple[str, ...]
    scope_quality: ScopeQuality
    reason: str

    def __post_init__(self) -> None:
        if not self.raw_text.strip():
            raise ValueError("raw_text is required")
        object.__setattr__(self, "constraints", deepcopy(self.constraints))
        object.__setattr__(self, "targets", tuple(self.targets))
        object.__setattr__(self, "scope_quality", ScopeQuality(self.scope_quality))

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "language": self.language,
            "title": self.title,
            "intent_class": self.intent_class,
            "assessment_intent": self.assessment_intent,
            "goal": self.goal,
            "constraints": deepcopy(self.constraints),
            "targets": list(self.targets),
            "scope_quality": self.scope_quality.value,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class FlowInputAnalysis:
    normalized_intent: NormalizedIntent | None = None
    task_request: FlowTaskRequest | None = None
    pending_question: PendingQuestion | None = None
    proposed_scope: tuple[str, ...] = ()
    error_code: str = ""


class ScopePolicy:
    """Validate exact roots and documented domain/CIDR derivations."""

    def __init__(self, *, allow_subdomains: bool = True) -> None:
        self.allow_subdomains = bool(allow_subdomains)

    def contains(
        self,
        candidate: str,
        authorized_roots: tuple[str, ...] | list[str],
        *,
        derivation: Mapping[str, Any] | None = None,
    ) -> bool:
        try:
            normalized_candidate = normalize_target(candidate)
            roots = normalize_targets(authorized_roots)
        except ValueError:
            return False
        if normalized_candidate in roots:
            return True

        candidate_ip = _ip_address(normalized_candidate)
        for root in roots:
            network = _ip_network(root)
            if candidate_ip is not None and network is not None:
                if candidate_ip in network:
                    return True
            if (
                self.allow_subdomains
                and _is_hostname(normalized_candidate)
                and _is_hostname(root)
                and normalized_candidate.endswith(f".{root}")
            ):
                return True

        if candidate_ip is None or not derivation:
            return False
        if str(derivation.get("kind") or "") != "dns_resolution":
            return False
        if not str(derivation.get("evidence_ref") or "").strip():
            return False
        parent = str(derivation.get("parent") or "")
        return bool(parent) and self.contains(parent, roots)


class NaturalLanguageInputAdapter:
    def __init__(
        self,
        analyzer: AnalyzerProtocol,
        *,
        scope_policy: ScopePolicy | None = None,
    ) -> None:
        self.analyzer = analyzer
        self.scope_policy = scope_policy or ScopePolicy()

    def analyze(
        self,
        raw_text: str,
        *,
        flow_id: str,
        input_id: str,
        task_id: str,
        thread_id: str,
        current_scope: tuple[str, ...] = (),
        memory_context: Mapping[str, Any] | None = None,
        memory_version: int = 0,
        model_provider: str | None = None,
    ) -> FlowInputAnalysis:
        if not str(raw_text).strip():
            return FlowInputAnalysis(error_code="input_empty")
        try:
            analyze_with_context = getattr(self.analyzer, "analyze_with_context", None)
            if callable(analyze_with_context):
                payload = analyze_with_context(
                    raw_text,
                    flow_id=flow_id,
                    task_id=task_id,
                    action_id="intent-analysis",
                )
            else:
                payload = self.analyzer.analyze(raw_text)
        except Exception:
            return FlowInputAnalysis(error_code="intent_analyzer_error")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                return FlowInputAnalysis(error_code="intent_malformed_json")
        if not isinstance(payload, Mapping):
            return FlowInputAnalysis(error_code="intent_invalid_payload")
        try:
            parsed = parse_intent_analysis_result(dict(payload))
            targets = normalize_targets(parsed.extracted_targets)
            roots = normalize_targets(current_scope)
            quality = ScopeQuality(parsed.scope_quality)
        except ValueError:
            return FlowInputAnalysis(error_code="intent_invalid_schema")

        normalized = _normalized(raw_text, parsed, targets, quality)
        if parsed.intent_class != "penetration_test":
            return FlowInputAnalysis(normalized_intent=normalized)

        if not targets and not roots:
            return FlowInputAnalysis(
                normalized_intent=normalized,
                pending_question=_scope_question(
                    flow_id=flow_id,
                    input_id=input_id,
                    kind=QuestionKind.SCOPE_REQUIRED,
                ),
            )

        proposed = tuple(
            target
            for target in targets
            if roots and not self.scope_policy.contains(target, roots)
        )
        if proposed:
            return FlowInputAnalysis(
                normalized_intent=normalized,
                pending_question=_scope_question(
                    flow_id=flow_id,
                    input_id=input_id,
                    kind=QuestionKind.SCOPE_EXPANSION_CONFIRMATION,
                ),
                proposed_scope=proposed,
            )

        authorized_scope = roots or targets
        request = FlowTaskRequest(
            flow_id=flow_id,
            task_id=task_id,
            input_id=input_id,
            thread_id=thread_id,
            raw_text=raw_text,
            goal=normalized.goal,
            intent=parsed.assessment_intent or "basic_security_assessment",
            authorized_scope=authorized_scope,
            constraints=parsed.constraints,
            memory_context=dict(memory_context or {}),
            memory_version=memory_version,
            model_provider=model_provider,
        )
        return FlowInputAnalysis(
            normalized_intent=normalized,
            task_request=request,
        )


def normalize_targets(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    normalized = tuple(normalize_target(value) for value in values)
    return tuple(dict.fromkeys(normalized))


def normalize_target(value: str) -> str:
    target = str(value).strip()
    if not target:
        raise ValueError("target is required")
    if "://" in target:
        parsed = urlsplit(target)
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"unsupported target URL: {target}")
        host = parsed.hostname.casefold().rstrip(".")
        if parsed.port and not (
            parsed.scheme.casefold() == "http" and parsed.port == 80
        ) and not (
            parsed.scheme.casefold() == "https" and parsed.port == 443
        ):
            host = f"{host}:{parsed.port}"
        return host
    try:
        if "/" in target and not _looks_like_path(target):
            return str(ipaddress.ip_network(target, strict=False))
        return str(ipaddress.ip_address(target))
    except ValueError:
        pass
    if _looks_like_path(target):
        return target.replace("\\", "/").rstrip("/")
    host = target.casefold().rstrip(".")
    if not _is_hostname(host):
        raise ValueError(f"invalid target: {target}")
    return host


def _normalized(
    raw_text: str,
    parsed: IntentAnalysisResult,
    targets: tuple[str, ...],
    quality: ScopeQuality,
) -> NormalizedIntent:
    return NormalizedIntent(
        raw_text=raw_text,
        language=parsed.language,
        title=parsed.title,
        intent_class=parsed.intent_class,
        assessment_intent=parsed.assessment_intent,
        goal=raw_text,
        constraints=parsed.constraints,
        targets=targets,
        scope_quality=quality,
        reason=parsed.reason,
    )


def _scope_question(
    *,
    flow_id: str,
    input_id: str,
    kind: QuestionKind,
) -> PendingQuestion:
    question = (
        "Please provide an explicit authorized target."
        if kind is QuestionKind.SCOPE_REQUIRED
        else "Confirm the proposed authorization scope expansion."
    )
    return PendingQuestion(
        id=f"question-{input_id}",
        flow_id=flow_id,
        kind=kind,
        question=question,
        expected_answer_schema={
            "type": "object",
            "required": ["targets"],
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"}},
                "confirmed": {"type": "boolean"},
            },
        },
    )


def _looks_like_path(value: str) -> bool:
    return "\\" in value or (
        "/" in value
        and not re.fullmatch(r"[0-9a-fA-F:.]+/[0-9]{1,3}", value)
    )


def _is_hostname(value: str) -> bool:
    host = value.rsplit(":", 1)[0] if value.count(":") == 1 else value
    if len(host) > 253 or "." not in host:
        return False
    return all(HOST_LABEL.fullmatch(label) for label in host.split("."))


def _ip_address(value: str):
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _ip_network(value: str):
    try:
        return ipaddress.ip_network(value, strict=False)
    except ValueError:
        return None
