"""
ai/vision/evaluation_schema.py
──────────────────────────────
Dependency-free validation and the ONE unscored shape for poster evaluations.

Used by the Qwen-VL service (ai.vision.qwen_vl_service) and the API adapter
(app.services.ai.poster_evaluator) so both layers describe a failed evaluation identically:
all scores 0, `fallback` and `unscored` True, a machine-readable `reason`, no invented strengths
or a "good" verdict.
"""
from __future__ import annotations

import json
import math
import re

# Machine-readable reasons an evaluation is unscored.
REASON_INVALID_OUTPUT = "invalid_output"   # reply was not a valid evaluation
REASON_NAN_LOGITS = "nan_logits"           # NaN/inf logits during generation
REASON_DEGENERATE = "degenerate_output"    # one token repeated / output cannot become JSON
REASON_TIMEOUT = "timeout"                 # attempt or total deadline exceeded
REASON_UNAVAILABLE = "unavailable"         # helper missing / model call failed

_RAW_HEAD_CHARS = 120

# Synthetic evaluation used when vision inference cannot produce a valid evaluation. All zeros on
# purpose: "unscored", not a mediocre-but-passing number. Consumers must check `fallback`.
_FALLBACK_EVAL = {
    "overall_score": 0,
    "dimensions": {
        "readability": 0, "layout": 0, "branding": 0,
        "contrast": 0, "cta_visibility": 0, "visual_appeal": 0,
    },
    "strengths": [],
    "weaknesses": [],
    "suggestions": [],
    "verdict": "unscored",
    "fallback": True,
    "unscored": True,
    "reason": REASON_UNAVAILABLE,
}


def unscored_evaluation(reason: str = REASON_UNAVAILABLE, raw_head: str = "") -> dict:
    """A fresh unscored evaluation. `raw_head` (truncated model output) is for logs/diagnostics only."""
    result = json.loads(json.dumps(_FALLBACK_EVAL))
    result["reason"] = reason
    if raw_head:
        result["raw_head"] = raw_head[:_RAW_HEAD_CHARS]
    return result


_CORE_DIMENSIONS = ("readability", "layout", "branding", "contrast", "cta_visibility", "visual_appeal")
_TEXT_LISTS = ("strengths", "weaknesses", "suggestions")


def _is_score(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= 100
    )


def _outermost_object(text: str):
    start, end = text.find("{"), text.rfind("}")
    return text[start: end + 1] if start != -1 and end > start else None


def _extract_json(raw: str):
    """The JSON value in a model reply (code fences / prose around it tolerated), or None."""
    cleaned = re.sub(r"^```(?:json)?", "", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"```$", "", cleaned.strip()).strip()
    for candidate in (cleaned, _outermost_object(cleaned)):
        if candidate:
            try:
                return json.loads(candidate)
            except (json.JSONDecodeError, ValueError):
                continue
    return None


def validate_evaluation(parsed) -> dict | None:
    """Return a cleaned evaluation, or None if the structure or any score is not trustworthy.

    A reply can be valid JSON and still be garbage (a list, a missing score, 150/100, "high"), and a
    broken run emits only "!!!!..." tokens. Neither may be turned into a score.
    """
    if not isinstance(parsed, dict) or not _is_score(parsed.get("overall_score")):
        return None
    dims = parsed.get("dimensions")
    if not isinstance(dims, dict):
        return None
    for key in _CORE_DIMENSIONS:
        if not _is_score(dims.get(key)):
            return None
    for value in dims.values():  # any extra dimension that is present must also be sane
        if not _is_score(value):
            return None
    cleaned = {k: v for k, v in parsed.items() if k not in _TEXT_LISTS}
    for key in _TEXT_LISTS:
        value = parsed.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            return None
        cleaned[key] = value
    return cleaned


def parse_evaluation(raw: str) -> dict | None:
    return validate_evaluation(_extract_json(raw))
