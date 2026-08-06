"""Intent-analysis prompt contract for the stage-one planning pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from knowledge_base.loaders import load_text


SYSTEM_PROMPT_PATH = "prompts/agents/intent_agent_prompt.md"

ALLOWED_INTENT_CLASSES = {"general_chat", "penetration_test"}
ALLOWED_ASSESSMENT_INTENTS = {
    None,
    "web_security_assessment",
    "asset_discovery",
    "post_exploitation_discovery",
    "basic_security_assessment",
}
ALLOWED_SCOPE_QUALITIES = {"explicit", "missing", "ambiguous"}

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "intent_class",
        "assessment_intent",
        "requires_target",
        "extracted_targets",
        "reason",
    ],
    "properties": {
        "intent_class": {"enum": sorted(ALLOWED_INTENT_CLASSES)},
        "assessment_intent": {
            "enum": [
                "web_security_assessment",
                "asset_discovery",
                "post_exploitation_discovery",
                "basic_security_assessment",
                None,
            ]
        },
        "requires_target": {"type": "boolean"},
        "extracted_targets": {"type": "array", "items": {"type": "string"}},
        "constraints": {"type": "object"},
        "language": {"type": "string"},
        "title": {"type": "string"},
        "scope_quality": {"enum": sorted(ALLOWED_SCOPE_QUALITIES)},
        "reason": {"type": "string"},
    },
}


@dataclass(slots=True)
class IntentAnalysisResult:
    intent_class: str
    assessment_intent: str | None
    reason: str
    requires_target: bool = False
    extracted_targets: list[str] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)
    language: str = "und"
    title: str = ""
    scope_quality: str = "missing"
    raw: dict[str, Any] = field(default_factory=dict)


def build_intent_analysis_prompt(user_message: str) -> dict[str, Any]:
    """Build the full prompt package that should be sent to the analysis agent."""

    return {
        "system_prompt_path": SYSTEM_PROMPT_PATH,
        "system_prompt": load_text(SYSTEM_PROMPT_PATH),
        "user_message": user_message,
        "response_schema": RESPONSE_SCHEMA,
    }


def parse_intent_analysis_result(payload: dict[str, Any]) -> IntentAnalysisResult:
    """Validate and normalize the agent's structured intent-analysis output."""

    missing = [field for field in RESPONSE_SCHEMA["required"] if field not in payload]
    if missing:
        raise ValueError(f"intent analysis result missing required fields: {', '.join(missing)}")

    intent_class = payload["intent_class"]
    if intent_class not in ALLOWED_INTENT_CLASSES:
        raise ValueError(f"unsupported intent_class: {intent_class}")

    assessment_intent = payload.get("assessment_intent")
    if assessment_intent not in ALLOWED_ASSESSMENT_INTENTS:
        raise ValueError(f"unsupported assessment_intent: {assessment_intent}")

    extracted_targets = payload.get("extracted_targets")
    if not isinstance(extracted_targets, list) or not all(
        isinstance(target, str) for target in extracted_targets
    ):
        raise ValueError("extracted_targets must be a list of strings")

    requires_target = payload["requires_target"]
    if not isinstance(requires_target, bool):
        raise ValueError("requires_target must be a boolean")

    if intent_class == "penetration_test" and not requires_target and not extracted_targets:
        raise ValueError("penetration_test intent requires extracted_targets unless requires_target is true")

    constraints = payload.get("constraints") or {}
    if not isinstance(constraints, dict):
        raise ValueError("constraints must be an object when provided")

    reason = payload["reason"]
    if not isinstance(reason, str):
        raise ValueError("reason must be a string")

    language = payload.get("language") or "und"
    if not isinstance(language, str):
        raise ValueError("language must be a string when provided")
    title = payload.get("title") or assessment_intent or intent_class
    if not isinstance(title, str):
        raise ValueError("title must be a string when provided")
    scope_quality = payload.get("scope_quality") or (
        "explicit" if extracted_targets else "missing"
    )
    if scope_quality not in ALLOWED_SCOPE_QUALITIES:
        raise ValueError(f"unsupported scope_quality: {scope_quality}")

    return IntentAnalysisResult(
        intent_class=intent_class,
        assessment_intent=assessment_intent,
        reason=reason,
        requires_target=requires_target,
        extracted_targets=list(extracted_targets),
        constraints=dict(constraints),
        language=language,
        title=title,
        scope_quality=scope_quality,
        raw=dict(payload),
    )
