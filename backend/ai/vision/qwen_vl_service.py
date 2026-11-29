"""
ai/vision/qwen_vl_service.py
─────────────────────────────
Qwen2.5-VL-3B-Instruct — Poster evaluation service.

Accepts an image (URL or local file path) + text prompt.
Returns structured JSON evaluation.

Lifecycle:
  load()    → AutoProcessor + Qwen2VLForConditionalGeneration (4-bit NF4)
  evaluate()→ build message list with image → generate → parse JSON
  unload()  → purge model + processor
"""
from __future__ import annotations

import base64
import json
import math
import logging
import re
from pathlib import Path
from typing import Optional

import httpx

from ai.base_model import BaseModelService
from ai.quantization import get_bnb_4bit_config
from ai.device_manager import device_manager, model_input_device
from ai import memory_manager
from ai.model_registry import get_spec

logger = logging.getLogger(__name__)

_SPEC = get_spec("qwen_vl")
_MAX_NEW_TOKENS = 1024

# Synthetic evaluation used when vision inference cannot run at all: the
# helper is unavailable, the call fails, or the model returns unparsable JSON.
# It is always marked `fallback` so no consumer can mistake it for a real score.
_FALLBACK_EVAL = {
    # All zeros on purpose: this is "unscored", not a mediocre-but-passing 72. Consumers must check
    # `fallback` (the API/UI show the poster as Unscored and the generator treats it as unknown).
    "overall_score": 0,
    "dimensions": {
        "readability": 0, "layout": 0, "branding": 0,
        "contrast": 0, "cta_visibility": 0, "visual_appeal": 0,
    },
    "strengths":   [],
    "weaknesses":  [],
    "suggestions": [],
    "verdict": "unscored",
    "fallback": True,   # synthetic: vision inference did not produce a valid evaluation
    "unscored": True,
}


class QwenVLService(BaseModelService):

    def __init__(self) -> None:
        super().__init__("qwen_vl")

    # ── BaseModelService interface ────────────────────────────────────────────

    def _do_load(self) -> None:
        from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor

        bnb_config = get_bnb_4bit_config() if _SPEC.use_4bit else None
        
        # Use PyTorch's native SDPA instead of flash_attention_2 which requires custom compilation
        attn_impl  = "sdpa" if (_SPEC.flash_attn and device_manager.info.has_cuda) else "eager"

        logger.info("qwen_vl loading model_id=%s 4bit=%s attn=%s",
                    _SPEC.model_id, bnb_config is not None, attn_impl)

        try:
            self._processor = AutoProcessor.from_pretrained(
                _SPEC.model_id,
                trust_remote_code = _SPEC.trust_remote,
                local_files_only    = True,
            )
        except OSError:
            logger.warning("qwen_vl processor cache miss, downloading")
            self._processor = AutoProcessor.from_pretrained(
                _SPEC.model_id,
                trust_remote_code = _SPEC.trust_remote,
                local_files_only    = False,
            )

        load_kwargs: dict = dict(
            trust_remote_code   = _SPEC.trust_remote,
            attn_implementation = attn_impl,
            local_files_only    = True,
        )
        if bnb_config:
            load_kwargs["quantization_config"] = bnb_config
            load_kwargs["device_map"] = "auto"
        else:
            load_kwargs["torch_dtype"] = device_manager.compute_dtype()
            load_kwargs["device_map"]  = "auto" if device_manager.info.has_cuda else None

        try:
            self._model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                _SPEC.model_id,
                **load_kwargs,
            )
        except OSError:
            logger.warning("qwen_vl model cache miss, downloading")
            load_kwargs["local_files_only"] = False
            self._model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                _SPEC.model_id,
                **load_kwargs,
            )
        self._model.eval()

    def _do_unload(self) -> None:
        # Drop references BEFORE purging — purge() cannot free what is still
        # referenced when empty_cache()/gc.collect() run.
        self._model     = None
        self._processor = None
        memory_manager.purge()

    def health_check(self) -> bool:
        return self._model is not None and self._processor is not None

    # ── Public inference API ──────────────────────────────────────────────────

    def evaluate(self, image_url: str, system_prompt: str, user_prompt: str) -> dict:
        """
        Evaluate a marketing poster image.

        image_url: http(s) URL or local file path.
        Returns normalised evaluation dict.
        """
        try:
            img_b64, mime = _load_image_as_base64(image_url)
            return self._run_vision(img_b64, mime, system_prompt, user_prompt)
        except Exception as exc:
            logger.error("qwen_vl evaluate failed: %s", exc)
            return dict(_FALLBACK_EVAL)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _run_vision(
        self,
        img_b64: str,
        mime: str,
        system_prompt: str,
        user_prompt: str,
    ) -> dict:
        import torch

        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "image": f"data:{mime};base64,{img_b64}",
                    },
                    {"type": "text", "text": user_prompt},
                ],
            },
        ]

        try:
            from qwen_vl_utils import process_vision_info
        except ImportError:
            # Without qwen_vl_utils the image can never be prepared, so any
            # generation would score a poster the model never saw — a number
            # that reads as an evaluation but is grounded in nothing. Return the
            # clearly-marked synthetic fallback rather than guessing.
            logger.warning("qwen_vl qwen_vl_utils unavailable - returning fallback evaluation")
            return dict(_FALLBACK_EVAL)

        image_inputs, video_inputs = process_vision_info(messages)
        text = self._processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = self._processor(
            text          = [text],
            images        = image_inputs,
            videos        = video_inputs,
            return_tensors = "pt",
            padding       = True,
        ).to(model_input_device(self._model))

        def generate(sampled: bool) -> str:
            kwargs = dict(max_new_tokens=_MAX_NEW_TOKENS)
            if sampled:
                # The retry differs from the first (greedy) attempt, otherwise it would only repeat it.
                kwargs.update(do_sample=True, temperature=0.3, top_p=0.9)
            else:
                kwargs.update(do_sample=False)
            with torch.no_grad():
                output_ids = self._model.generate(**inputs, **kwargs)
            trimmed = [out[len(inp):] for inp, out in zip(inputs["input_ids"], output_ids)]
            return self._processor.batch_decode(trimmed, skip_special_tokens=True)[0].strip()

        return evaluate_with_retry(generate)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _load_image_as_base64(image_url: str) -> tuple[str, str]:
    """Return (base64_string, mime_type) for a URL or local path."""
    if image_url.startswith("http://") or image_url.startswith("https://"):
        # Download synchronously (called from thread executor)
        with httpx.Client(timeout=30) as client:
            resp = client.get(image_url)
            resp.raise_for_status()
            data = resp.content
    else:
        data = Path(image_url).read_bytes()

    ext  = image_url.rsplit(".", 1)[-1].lower()
    mime = {
        "jpg": "image/jpeg", "jpeg": "image/jpeg",
        "png": "image/png",  "svg": "image/svg+xml",
        "webp":"image/webp",
    }.get(ext, "image/png")
    return base64.b64encode(data).decode(), mime


_CORE_DIMENSIONS = ("readability", "layout", "branding", "contrast", "cta_visibility", "visual_appeal")
_TEXT_LISTS = ("strengths", "weaknesses", "suggestions")


def _is_score(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and 0 <= value <= 100
    )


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


def _outermost_object(text: str):
    start, end = text.find("{"), text.rfind("}")
    return text[start: end + 1] if start != -1 and end > start else None


def validate_evaluation(parsed) -> dict | None:
    """Return a cleaned evaluation, or None if the structure or any score is not trustworthy.

    A reply can be valid JSON and still be garbage (a list, a missing score, 150/100, "high"), and a
    quantised model sometimes emits only "!!!!..." tokens. Neither may be turned into a score.
    """
    if not isinstance(parsed, dict) or not _is_score(parsed.get("overall_score")):
        return None
    dims = parsed.get("dimensions")
    if not isinstance(dims, dict):
        return None
    for key in _CORE_DIMENSIONS:
        if not _is_score(dims.get(key)):
            return None
    for key, value in dims.items():  # any extra dimension that is present must also be sane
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


def evaluate_with_retry(generate) -> dict:
    """Run `generate(sampled)` and validate; at most ONE retry, then an explicit unscored result.

    The result of a failure is never a plausible number: it is the flagged all-zero `_FALLBACK_EVAL`.
    """
    for attempt, sampled in enumerate((False, True), start=1):
        raw = generate(sampled)
        parsed = parse_evaluation(raw)
        if parsed is not None:
            if attempt > 1:
                logger.info("qwen_vl valid evaluation on retry")
            return parsed
        logger.warning("qwen_vl invalid_evaluation attempt=%d raw_head=%r", attempt, raw[:120])
    return dict(_FALLBACK_EVAL)


def _parse_json_eval(raw: str) -> dict:
    """Validated evaluation from a model reply, else the unscored fallback (a copy: callers annotate it)."""
    return parse_evaluation(raw) or dict(_FALLBACK_EVAL)
