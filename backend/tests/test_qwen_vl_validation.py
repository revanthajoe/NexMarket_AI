"""Qwen-VL evaluation output must be structurally valid and in range, or the poster stays unscored.

A quantised Qwen-VL occasionally emits nothing but "!!!!..." (observed live). That must never become a score,
a retry must be bounded, and the failure state must be explicit and must never read as an approval.
"""
from __future__ import annotations

import json

import pytest

from ai.vision import qwen_vl_service as qvl

GOOD = {
    "overall_score": 71.5,
    "dimensions": {
        "readability": 70, "layout": 60, "branding": 75,
        "contrast": 80, "cta_visibility": 90, "visual_appeal": 70,
        "product_relevance": 66,
    },
    "strengths": ["clear call to action"],
    "weaknesses": ["busy background"],
    "suggestions": ["add whitespace"],
}


def _with(**changes):
    value = json.loads(json.dumps(GOOD))
    value.update(changes)
    return value


@pytest.mark.parametrize(
    "raw",
    [
        "!" * 400,
        "",
        "   ",
        "I think this poster is quite nice.",
        '{"overall_score": 80, "dimensions": {"readability": 7',          # truncated
        "[]",
        json.dumps([GOOD]),
        json.dumps(_with(overall_score=150)),
        json.dumps(_with(overall_score=-1)),
        json.dumps(_with(overall_score="high")),
        json.dumps(_with(overall_score=True)),
        '{"overall_score": NaN, "dimensions": {}}',
        json.dumps({k: v for k, v in GOOD.items() if k != "overall_score"}),
        json.dumps(_with(dimensions={"readability": 50})),                 # core dimensions missing
        json.dumps(_with(dimensions={**GOOD["dimensions"], "layout": 101})),
        json.dumps(_with(dimensions={**GOOD["dimensions"], "extra": "n/a"})),
        json.dumps(_with(strengths="not a list")),
        json.dumps(_with(suggestions=[1, 2])),
    ],
)
def test_malformed_or_out_of_range_output_is_rejected(raw):
    assert qvl.parse_evaluation(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps(GOOD),
        "```json\n" + json.dumps(GOOD) + "\n```",
        "Here is my evaluation:\n" + json.dumps(GOOD) + "\nHope that helps!",
    ],
)
def test_valid_output_is_accepted_even_inside_fences_or_prose(raw):
    parsed = qvl.parse_evaluation(raw)
    assert parsed["overall_score"] == 71.5
    assert parsed["strengths"] == ["clear call to action"]


def test_missing_text_lists_default_to_empty():
    sparse = {k: v for k, v in GOOD.items() if k not in ("strengths", "weaknesses", "suggestions")}
    parsed = qvl.parse_evaluation(json.dumps(sparse))
    assert parsed["strengths"] == parsed["weaknesses"] == parsed["suggestions"] == []


class _Replies:
    """generate(attempt, deadline) double that records every call; a reply may be (text, stop_reason)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, attempt, deadline):
        self.calls.append(attempt)
        reply = self.replies[len(self.calls) - 1]
        return reply if isinstance(reply, tuple) else (reply, None)


def test_valid_first_answer_needs_no_retry():
    gen = _Replies(json.dumps(GOOD))
    result = qvl.evaluate_with_retry(gen)
    assert gen.calls == [1]
    assert "fallback" not in result


def test_one_bounded_retry_can_recover():
    gen = _Replies("!" * 200, json.dumps(GOOD))
    result = qvl.evaluate_with_retry(gen)
    assert gen.calls == [1, 2], "the retry is told it is attempt 2 so it can use different settings"
    assert result["overall_score"] == 71.5 and "fallback" not in result


def test_two_failures_end_in_an_explicit_unscored_result_after_exactly_two_attempts():
    gen = _Replies("!" * 200, json.dumps({"overall_score": 999}))
    result = qvl.evaluate_with_retry(gen)
    assert len(gen.calls) == 2, "at most one retry"
    assert result["fallback"] is True and result["unscored"] is True
    assert result["overall_score"] == 0 and result["reason"] == "invalid_output"
    assert result is not qvl._FALLBACK_EVAL  # a copy


def test_unscored_result_is_never_an_approval():
    from app.services.ai.poster_evaluator import poster_evaluator
    from app.services.ai.poster_generator import _effective_score

    unscored = qvl.evaluate_with_retry(_Replies("!!!", "!!!"))
    normalized = poster_evaluator.normalize(unscored)

    assert normalized["is_fallback"] is True and normalized["source_type"] == "FALLBACK"
    assert normalized["overall_score"] == 0, "no plausible-looking number is stored for an unscored poster"
    assert _effective_score(unscored) < 0, "the generator treats a fallback as unknown, below any threshold"


def test_json_parse_helper_keeps_its_old_contract_for_callers():
    assert qvl._parse_json_eval(json.dumps(GOOD))["overall_score"] == 71.5
    broken = qvl._parse_json_eval("!!!!")
    assert broken["fallback"] is True and broken is not qvl._FALLBACK_EVAL
