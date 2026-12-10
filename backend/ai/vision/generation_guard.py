"""
ai/vision/generation_guard.py
─────────────────────────────
Stopping criteria that keep one Qwen-VL generate() call bounded.

HF `generate` cannot be killed from outside, so every limit is checked inside the decode loop, once
per token: a wall-clock deadline, an external cancel flag, NaN/inf logits, one token repeated in a
row, and output that cannot become a JSON object. The first one that trips records `.reason`
(an evaluation_schema REASON_* value) and ends the run within a token or two.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import torch
from transformers import LogitsProcessor, StoppingCriteria

from ai.vision.evaluation_schema import (
    REASON_DEGENERATE, REASON_NAN_LOGITS, REASON_TIMEOUT,
)

REPEAT_RUN_LIMIT = 16       # identical consecutive tokens; JSON never needs this many
JSON_CHECK_AT = 12          # generated tokens after which the head must look like JSON


class NonFiniteLogitsDetector(LogitsProcessor):
    """Flags NaN/inf logits. HF passes `scores=None` to stopping criteria unless output_scores is on,
    so the check has to happen here, in a logits processor, and is read back by the guard."""

    def __init__(self) -> None:
        self.tripped = False

    def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor) -> torch.FloatTensor:
        if not self.tripped and not bool(torch.isfinite(scores).all()):
            self.tripped = True
        return scores


class GenerationGuard(StoppingCriteria):
    def __init__(
        self,
        prompt_len: int,
        deadline: float,
        decode: Optional[Callable[[list], str]] = None,
        cancel: Optional[threading.Event] = None,
        repeat_limit: int = REPEAT_RUN_LIMIT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.prompt_len = prompt_len
        self.deadline = deadline
        self.decode = decode
        self.cancel = cancel
        self.repeat_limit = repeat_limit
        self.clock = clock
        self.reason: Optional[str] = None
        self.steps = 0
        self.detector = NonFiniteLogitsDetector()

    def _trip(self, reason: str, input_ids: torch.LongTensor) -> torch.BoolTensor:
        if self.reason is None:
            self.reason = reason
        return torch.ones(input_ids.shape[0], dtype=torch.bool, device=input_ids.device)

    def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor, **kwargs) -> torch.BoolTensor:
        self.steps += 1
        if (self.cancel is not None and self.cancel.is_set()) or self.clock() >= self.deadline:
            return self._trip(REASON_TIMEOUT, input_ids)
        if self.detector.tripped or (scores is not None and not bool(torch.isfinite(scores).all())):
            return self._trip(REASON_NAN_LOGITS, input_ids)
        generated = input_ids[0, self.prompt_len:]
        n = int(generated.shape[0])
        if n >= self.repeat_limit and bool((generated[-self.repeat_limit:] == generated[-1]).all()):
            return self._trip(REASON_DEGENERATE, input_ids)
        if self.decode is not None and n == JSON_CHECK_AT:
            head = self.decode(generated.tolist()).lstrip()
            if not (head.startswith("{") or head.startswith("```")):
                return self._trip(REASON_DEGENERATE, input_ids)
        return torch.zeros(input_ids.shape[0], dtype=torch.bool, device=input_ids.device)
