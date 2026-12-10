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
import logging
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import httpx

from ai.base_model import BaseModelService
from ai.quantization import get_bnb_4bit_config
from ai.device_manager import device_manager, model_input_device
from ai import memory_manager
from ai.model_registry import get_spec
from ai.vision.evaluation_schema import (  # noqa: F401  (re-exported: callers and tests import them from here)
    REASON_DEGENERATE, REASON_INVALID_OUTPUT, REASON_NAN_LOGITS, REASON_TIMEOUT, REASON_UNAVAILABLE,
    _CORE_DIMENSIONS, _FALLBACK_EVAL, _TEXT_LISTS, _extract_json, _is_score,
    parse_evaluation, unscored_evaluation, validate_evaluation,
)

logger = logging.getLogger(__name__)

_SPEC = get_spec("qwen_vl")

# Bounds come from settings (QWEN_VL_*), read lazily so this module stays importable without them.
_DEFAULT_MAX_NEW_TOKENS = 512
_DEFAULT_ATTEMPT_TIMEOUT = 150.0
_DEFAULT_TOTAL_TIMEOUT = 260.0
# A reduced image budget for the single retry (pixels): fewer visual tokens, different numerics.
_RETRY_MAX_PIXELS = 448 * 448


def _compute_dtype():
    """bfloat16 by default. In fp16 the Qwen2.5-VL vision tower overflows to inf/NaN on some images
    (observed: Hindi/Devanagari posters), which turns every logit into NaN and the output into '!!!!'.
    Falls back to fp16 when the GPU has no bfloat16 or QWEN_VL_COMPUTE_DTYPE=float16."""
    import torch
    try:
        from app.core.config import settings
        wanted = settings.QWEN_VL_COMPUTE_DTYPE
    except Exception:
        wanted = "bfloat16"
    if wanted == "bfloat16" and device_manager.info.has_cuda and torch.cuda.is_bf16_supported():
        return torch.bfloat16
    return torch.float16


def _limits() -> tuple[int, float, float]:
    try:
        from app.core.config import settings
        return (int(settings.QWEN_VL_MAX_NEW_TOKENS),
                float(settings.QWEN_VL_ATTEMPT_TIMEOUT_SECONDS),
                float(settings.QWEN_VL_TOTAL_TIMEOUT_SECONDS))
    except Exception:
        return _DEFAULT_MAX_NEW_TOKENS, _DEFAULT_ATTEMPT_TIMEOUT, _DEFAULT_TOTAL_TIMEOUT


class QwenVLService(BaseModelService):

    def __init__(self) -> None:
        super().__init__("qwen_vl")

    # ── BaseModelService interface ────────────────────────────────────────────

    def _do_load(self) -> None:
        from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor

        dtype = _compute_dtype()
        bnb_config = get_bnb_4bit_config(dtype) if _SPEC.use_4bit else None
        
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
            # The non-quantised parts (vision tower, norms, lm_head) load in this dtype too.
            load_kwargs["torch_dtype"] = dtype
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

    def evaluate(
        self,
        image_url: str,
        system_prompt: str,
        user_prompt: str,
        cancel: Optional[threading.Event] = None,
    ) -> dict:
        """
        Evaluate a marketing poster image.

        image_url: http(s) URL or local file path.
        Returns a validated evaluation dict, or the unscored shape (never raises, never invents a score).
        `cancel` lets the async caller stop the decode loop within a token.
        """
        try:
            img_b64, mime = _load_image_as_base64(image_url)
            return self._run_vision(img_b64, mime, system_prompt, user_prompt, cancel)
        except Exception as exc:
            logger.error("qwen_vl evaluate failed: %s", exc)
            return unscored_evaluation(REASON_UNAVAILABLE)

    # ── Internal ──────────────────────────────────────────────────────────────

    def _run_vision(
        self,
        img_b64: str,
        mime: str,
        system_prompt: str,
        user_prompt: str,
        cancel: Optional[threading.Event] = None,
    ) -> dict:
        import torch
        from ai.vision.generation_guard import GenerationGuard
        from transformers import LogitsProcessorList, StoppingCriteriaList

        try:
            from qwen_vl_utils import process_vision_info
        except ImportError:
            # Without qwen_vl_utils the image can never be prepared, so any generation would score a
            # poster the model never saw. Return the clearly-marked unscored result instead.
            logger.warning("qwen_vl qwen_vl_utils unavailable - returning unscored evaluation")
            return unscored_evaluation(REASON_UNAVAILABLE)

        def build_inputs(max_pixels: Optional[int]):
            image = {"type": "image", "image": f"data:{mime};base64,{img_b64}"}
            if max_pixels:
                image["max_pixels"] = max_pixels
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": [image, {"type": "text", "text": user_prompt}]},
            ]
            image_inputs, video_inputs = process_vision_info(messages)
            text = self._processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            return self._processor(
                text=[text], images=image_inputs, videos=video_inputs,
                return_tensors="pt", padding=True,
            ).to(model_input_device(self._model))

        max_new_tokens, _, _ = _limits()

        def generate(attempt: int, deadline: float) -> tuple[str, Optional[str]]:
            """One bounded greedy generate(). Returns (text, stop_reason); the reason is a REASON_* or None."""
            inputs = build_inputs(_RETRY_MAX_PIXELS if attempt > 1 else None)
            prompt_len = inputs["input_ids"].shape[1]
            tokenizer = self._processor.tokenizer
            guard = GenerationGuard(
                prompt_len, deadline,
                decode=lambda ids: tokenizer.decode(ids, skip_special_tokens=True),
                cancel=cancel,
            )
            try:
                with torch.no_grad():
                    # Greedy only. Sampling raises ("probability tensor contains inf/nan") when the
                    # logits are broken, which is exactly the case a retry has to survive.
                    output_ids = self._model.generate(
                        **inputs, max_new_tokens=max_new_tokens, do_sample=False,
                        stopping_criteria=StoppingCriteriaList([guard]),
                        logits_processor=LogitsProcessorList([guard.detector]),
                    )
            finally:
                del inputs
                # Return the allocator cache between attempts: on a 6 GB card a cache that has grown
                # past physical VRAM spills into shared memory and every later step crawls.
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            trimmed = output_ids[0][prompt_len:]
            text = self._processor.batch_decode([trimmed], skip_special_tokens=True)[0].strip()
            return text, guard.reason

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


def evaluate_with_retry(
    generate: Callable[[int, float], tuple],
    attempt_timeout: Optional[float] = None,
    total_timeout: Optional[float] = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Run `generate(attempt, deadline)` and validate it; at most ONE retry, then an unscored result.

    `generate` returns (text, stop_reason) where stop_reason is None or a REASON_* (the run was ended
    by the generation guard). Policy:
      * every attempt gets deadline = min(now + attempt_timeout, start + total_timeout);
      * a timeout is never retried (a second run would only burn the same time again);
      * a retry is attempted only if the budget still has room for a meaningful run;
      * exhaustion returns the unscored shape with the reason of the LAST failure.
    """
    d_attempt, d_total = _limits()[1], _limits()[2]
    attempt_timeout = d_attempt if attempt_timeout is None else attempt_timeout
    total_timeout = d_total if total_timeout is None else total_timeout
    start = clock()
    reason = REASON_INVALID_OUTPUT
    raw_head = ""
    for attempt in (1, 2):
        now = clock()
        if attempt > 1 and (start + total_timeout) - now < 10:
            logger.warning("qwen_vl retry skipped: total budget %.0fs exhausted", total_timeout)
            break
        deadline = min(now + attempt_timeout, start + total_timeout)
        try:
            raw, stop = generate(attempt, deadline)
        except Exception as exc:
            logger.warning("qwen_vl generate_error attempt=%d error=%s", attempt, exc)
            raw, stop = "", REASON_UNAVAILABLE
        parsed = None if stop else parse_evaluation(raw)
        if parsed is not None:
            if attempt > 1:
                logger.info("qwen_vl valid evaluation on retry")
            return parsed
        reason = stop or REASON_INVALID_OUTPUT
        raw_head = raw
        logger.warning(
            "qwen_vl invalid_evaluation attempt=%d reason=%s elapsed=%.1fs raw_head=%r",
            attempt, reason, clock() - start, raw[:120],
        )
        if reason in (REASON_TIMEOUT, REASON_UNAVAILABLE):
            break   # same cost again, same outcome
    return unscored_evaluation(reason, raw_head)


def _parse_json_eval(raw: str) -> dict:
    """Validated evaluation from a model reply, else the unscored result (a fresh dict: callers annotate it)."""
    return parse_evaluation(raw) or unscored_evaluation(REASON_INVALID_OUTPUT, raw)
