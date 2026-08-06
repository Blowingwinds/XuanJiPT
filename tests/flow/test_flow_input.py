from __future__ import annotations

import pytest

from agent_core.flow_input import (
    AnalyzerProtocol,
    NaturalLanguageInputAdapter,
    ScopePolicy,
    ScopeQuality,
    normalize_targets,
)
from agent_core.flow_models import QuestionKind
from agent_core.intent_analysis import (
    build_intent_analysis_prompt,
    parse_intent_analysis_result,
)


class FakeAnalyzer:
    def __init__(self, payload):
        self.payload = payload
        self.calls: list[str] = []

    def analyze(self, raw_text: str):
        self.calls.append(raw_text)
        return self.payload


def test_real_intent_prompt_resolves_from_checked_in_prompt_assets() -> None:
    prompt = build_intent_analysis_prompt("Assess 192.168.240.128")

    assert prompt["system_prompt_path"] == "prompts/agents/intent_agent_prompt.md"
    assert str(prompt["system_prompt"]).strip()


@pytest.mark.parametrize(
    ("raw_text", "language", "title", "target"),
    [
        (
            "请对 https://Example.TEST 做非破坏性安全评估",
            "zh-CN",
            "Example 安全评估",
            "https://Example.TEST",
        ),
        (
            "Assess https://Example.TEST with non-destructive checks",
            "en",
            "Example security assessment",
            "https://Example.TEST",
        ),
    ],
)
def test_chinese_and_english_inputs_preserve_structured_intent(
    raw_text: str,
    language: str,
    title: str,
    target: str,
) -> None:
    analyzer = FakeAnalyzer(
        {
            "intent_class": "penetration_test",
            "assessment_intent": "web_security_assessment",
            "requires_target": False,
            "extracted_targets": [target],
            "constraints": {"non_destructive": True},
            "reason": "explicit authorized target",
            "language": language,
            "title": title,
            "scope_quality": "explicit",
        }
    )
    adapter = NaturalLanguageInputAdapter(analyzer)

    result = adapter.analyze(
        raw_text,
        flow_id="flow-001",
        input_id="input-001",
        task_id="task-001",
        thread_id="thread-001",
    )

    assert analyzer.calls == [raw_text]
    assert result.error_code == ""
    assert result.normalized_intent is not None
    assert result.normalized_intent.raw_text == raw_text
    assert result.normalized_intent.language == language
    assert result.normalized_intent.title == title
    assert result.normalized_intent.assessment_intent == "web_security_assessment"
    assert result.normalized_intent.constraints == {"non_destructive": True}
    assert result.normalized_intent.targets == ("example.test",)
    assert result.task_request is not None
    assert result.task_request.authorized_scope == ("example.test",)


def test_missing_or_ambiguous_scope_creates_question_without_task() -> None:
    for quality in ("missing", "ambiguous"):
        adapter = NaturalLanguageInputAdapter(
            FakeAnalyzer(
                {
                    "intent_class": "penetration_test",
                    "assessment_intent": "basic_security_assessment",
                    "requires_target": True,
                    "extracted_targets": [],
                    "constraints": {},
                    "reason": "target is not explicit",
                    "language": "en",
                    "title": "Security assessment",
                    "scope_quality": quality,
                }
            )
        )

        result = adapter.analyze(
            "Assess my system",
            flow_id=f"flow-{quality}",
            input_id=f"input-{quality}",
            task_id=f"task-{quality}",
            thread_id=f"thread-{quality}",
        )

        assert result.task_request is None
        assert result.pending_question is not None
        assert result.pending_question.kind is QuestionKind.SCOPE_REQUIRED
        assert result.normalized_intent.scope_quality is ScopeQuality(quality)


def test_duplicate_url_and_host_targets_normalize_without_asset_facts() -> None:
    analyzer = FakeAnalyzer(
        {
            "intent_class": "penetration_test",
            "assessment_intent": "web_security_assessment",
            "requires_target": False,
            "extracted_targets": [
                "https://Example.TEST/",
                "example.test",
                "HTTPS://example.test/login",
            ],
            "constraints": {},
            "reason": "explicit",
            "scope_quality": "explicit",
        }
    )

    result = NaturalLanguageInputAdapter(analyzer).analyze(
        "Assess example.test",
        flow_id="flow-001",
        input_id="input-001",
        task_id="task-001",
        thread_id="thread-001",
    )

    assert normalize_targets(analyzer.payload["extracted_targets"]) == (
        "example.test",
    )
    state = result.task_request.to_stage6_state()
    assert state["request"]["scope"] == ["example.test"]
    assert "known_assets" not in state["request"]
    assert "assets" not in result.normalized_intent.to_dict()


def test_new_root_on_existing_flow_requires_scope_expansion_confirmation() -> None:
    adapter = NaturalLanguageInputAdapter(
        FakeAnalyzer(
            {
                "intent_class": "penetration_test",
                "assessment_intent": "web_security_assessment",
                "requires_target": False,
                "extracted_targets": ["other.test"],
                "constraints": {},
                "reason": "new target",
                "scope_quality": "explicit",
            }
        )
    )

    result = adapter.analyze(
        "Also assess other.test",
        flow_id="flow-001",
        input_id="input-002",
        task_id="task-002",
        thread_id="thread-002",
        current_scope=("example.test",),
    )

    assert result.task_request is None
    assert result.pending_question is not None
    assert (
        result.pending_question.kind
        is QuestionKind.SCOPE_EXPANSION_CONFIRMATION
    )
    assert result.proposed_scope == ("other.test",)


def test_later_task_without_targets_inherits_existing_authorized_scope() -> None:
    adapter = NaturalLanguageInputAdapter(
        FakeAnalyzer(
            {
                "intent_class": "penetration_test",
                "assessment_intent": "web_security_assessment",
                "requires_target": True,
                "extracted_targets": [],
                "constraints": {"focus": "login"},
                "reason": "follow-up instruction",
                "scope_quality": "missing",
            }
        )
    )

    result = adapter.analyze(
        "Also review the login endpoint",
        flow_id="flow-001",
        input_id="input-002",
        task_id="task-002",
        thread_id="thread-002",
        current_scope=("example.test",),
    )

    assert result.pending_question is None
    assert result.task_request is not None
    assert result.task_request.authorized_scope == ("example.test",)


def test_scope_policy_accepts_only_documented_derivation_rules() -> None:
    policy = ScopePolicy()

    assert policy.contains("api.example.test", ("example.test",))
    assert policy.contains("10.10.1.7", ("10.10.0.0/16",))
    assert not policy.contains("other.test", ("example.test",))
    assert not policy.contains("203.0.113.10", ("example.test",))
    assert policy.contains(
        "203.0.113.10",
        ("example.test",),
        derivation={
            "kind": "dns_resolution",
            "parent": "example.test",
            "evidence_ref": "sha256:dns-evidence",
        },
    )
    assert not policy.contains(
        "203.0.113.10",
        ("example.test",),
        derivation={"kind": "dns_resolution", "parent": "example.test"},
    )


def test_malformed_model_json_fails_closed_with_stable_error_code() -> None:
    adapter = NaturalLanguageInputAdapter(FakeAnalyzer("{not valid json"))

    result = adapter.analyze(
        "Assess example.test",
        flow_id="flow-001",
        input_id="input-001",
        task_id="task-001",
        thread_id="thread-001",
    )

    assert result.error_code == "intent_malformed_json"
    assert result.task_request is None
    assert result.pending_question is None
    assert result.normalized_intent is None


def test_existing_intent_parser_remains_backward_compatible() -> None:
    parsed = parse_intent_analysis_result(
        {
            "intent_class": "penetration_test",
            "assessment_intent": "basic_security_assessment",
            "requires_target": False,
            "extracted_targets": ["example.test"],
            "reason": "legacy payload",
        }
    )

    assert parsed.language == "und"
    assert parsed.title == "basic_security_assessment"
    assert parsed.scope_quality == "explicit"
    assert isinstance(FakeAnalyzer({}), AnalyzerProtocol)
