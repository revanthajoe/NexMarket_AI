"""
ai/inference_manager.py
────────────────────────
High-level async interface between FastAPI endpoints and ModelManager.

Every public method:
  1. Acquires the GPU slot via ModelManager.session(key) — the model stays
     resident afterwards and is reused by later calls to the same key
  2. Runs inference in executor (blocking I/O won't block event loop)
  3. Releases the slot; ModelManager unloads only when the model changes

FastAPI endpoints should import inference_manager, never services directly.

This is the Dependency Injection boundary:
  API endpoint → InferenceManager → ModelManager → Service
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import List, Optional

from ai.gpu_guard import GpuGuard, gpu_guard
from ai.model_manager import model_manager
from ai.optimization.bandit_service import bandit_service

logger = logging.getLogger(__name__)
_sdxl_serial = GpuGuard(max_jobs=1)


class InferenceManager:
    """
    Singleton facade. Use inference_manager module-level instance below.
    """

    # ─────────────────────────────────────────────────────────────────────────
    # 1. POSTER GENERATION (priority 1 — SDXL)
    # ─────────────────────────────────────────────────────────────────────────

    async def generate_poster(
        self,
        prompt: str,
        product_name: str,
        variation: int = 0,
        negative_prompt: Optional[str] = None,
        width: int = 768,
        height: int = 768,
        seed: Optional[int] = None,
        lora_path: Optional[str] = None,
        model_version_id: Optional[str] = None,
    ) -> dict:
        """Generate one marketing poster image with SDXL."""
        async with _sdxl_serial.slot("sdxl"), gpu_guard.slot("sdxl"), model_manager.session(
            "sdxl",
            runtime_config={"lora_path": lora_path, "model_version_id": model_version_id},
        ) as svc:
            loop = asyncio.get_event_loop()
            inference = loop.run_in_executor(
                None, lambda: svc.generate(prompt, product_name, variation, negative_prompt, width, height, seed)
            )
            try:
                return await asyncio.shield(inference)
            except asyncio.CancelledError:
                # Cancelling the waiter does not stop CUDA work in the worker
                # thread. Keep the model lease and SDXL slot until it exits.
                while not inference.done():
                    try:
                        await asyncio.shield(inference)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not inference.cancelled():
                    inference.exception()
                raise

    # ─────────────────────────────────────────────────────────────────────────
    # 2. POSTER EVALUATION (priority 2 — Qwen2.5-VL)
    # ─────────────────────────────────────────────────────────────────────────

    async def evaluate_poster(
        self,
        image_url: str,
        system_prompt: str,
        user_prompt: str,
    ) -> dict:
        """Evaluate a poster image using Qwen2.5-VL-3B-Instruct, bounded in time.

        The decode loop enforces its own per-attempt and total deadlines. This adds an outer guard so
        the request still returns if the worker lags (e.g. a slow prefill): on expiry the loop is told
        to stop via a cancel flag and given a short grace period to finish. The GPU slot is only
        released after the thread has stopped (or the grace period is over), never while it is still
        generating, so a lagging evaluation cannot overlap another GPU job.
        """
        from ai.vision.evaluation_schema import REASON_TIMEOUT, unscored_evaluation
        from ai.vision.qwen_vl_service import _limits

        _, _, total = _limits()
        hard_limit, grace = total + 20.0, 20.0
        async with gpu_guard.slot("qwen_vl"), model_manager.session("qwen_vl") as svc:
            loop = asyncio.get_running_loop()
            cancel = threading.Event()
            fut = loop.run_in_executor(
                None, lambda: svc.evaluate(image_url, system_prompt, user_prompt, cancel=cancel)
            )
            try:
                return await asyncio.wait_for(asyncio.shield(fut), timeout=hard_limit)
            except asyncio.CancelledError:
                cancel.set()   # client went away: stop the decode loop so the slot is not held for minutes
                raise
            except asyncio.TimeoutError:
                logger.error("qwen_vl hard_timeout after %.0fs; stopping the decode loop", hard_limit)
                cancel.set()
                try:
                    await asyncio.wait_for(asyncio.shield(fut), timeout=grace)
                except Exception:
                    logger.error("qwen_vl worker still running %.0fs after cancel; releasing the slot", grace)
                return unscored_evaluation(REASON_TIMEOUT)

    # ─────────────────────────────────────────────────────────────────────────
    # 3. ADVERTISEMENT GENERATION (priority 3 — Qwen2.5-3B)
    # ─────────────────────────────────────────────────────────────────────────

    async def generate_ad_copy(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.7,
    ) -> dict:
        """Generate platform-specific ad copy with Qwen2.5-3B-Instruct."""
        async with gpu_guard.slot("qwen_llm"), model_manager.session("qwen_llm") as svc:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None, lambda: svc.generate_json(system_prompt, user_prompt, temperature)
            )

    async def generate_visual_spec(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.7,
    ) -> dict:
        """Generate structured visual spec with Qwen2.5-3B-Instruct."""
        async with gpu_guard.slot("qwen_llm"), model_manager.session("qwen_llm") as svc:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None, lambda: svc.generate_json(system_prompt, user_prompt, temperature)
            )

    # ─────────────────────────────────────────────────────────────────────────
    # 4. SENTIMENT ANALYSIS (priority 4 — DistilBERT)
    # ─────────────────────────────────────────────────────────────────────────

    async def analyze_sentiment(self, texts: List[str]) -> List[dict]:
        """Classify sentiment for a list of texts with DistilBERT."""
        async with model_manager.session("distilbert") as svc:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, lambda: svc.analyze(texts))

    # ─────────────────────────────────────────────────────────────────────────
    # 5. LEAD PREDICTION (priority 5 — XGBoost)
    # ─────────────────────────────────────────────────────────────────────────

    async def predict_lead(
        self,
        clicks: int,
        views: int,
        time_spent_seconds: int,
        prior_purchases: int,
        source_platform: str,
        device: str,
        age_group: str,
        location_tier: int,
    ) -> dict:
        """Score a lead with XGBoost."""
        async with model_manager.session("xgboost") as svc:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None,
                lambda: svc.predict(
                    clicks, views, time_spent_seconds, prior_purchases,
                    source_platform, device, age_group, location_tier,
                ),
            )

    # ─────────────────────────────────────────────────────────────────────────
    # 6. ENGAGEMENT FORECASTING (priority 6 — LSTM)
    # ─────────────────────────────────────────────────────────────────────────

    async def forecast_engagement(
        self,
        history_array,
        horizon_days: int = 7,
    ) -> dict:
        """Run LSTM engagement forecasting."""
        import numpy as np
        history = np.array(history_array, dtype=np.float32)

        async with model_manager.session("lstm") as svc:
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None, lambda: svc.forecast(history, horizon_days)
            )

    # ─────────────────────────────────────────────────────────────────────────
    # 7. CAMPAIGN OPTIMIZATION (Thompson Sampling — no GPU)
    # ─────────────────────────────────────────────────────────────────────────

    async def optimize_campaign(
        self,
        campaign_goal: Optional[str] = None,
        budget: Optional[float] = None,
        target_audience: Optional[str] = None,
        platform_history: Optional[dict] = None,
        platforms: Optional[List[str]] = None,
    ) -> dict:
        """Run Thompson Sampling bandit optimisation (CPU, DB load)."""
        return await bandit_service.select_arm(
            campaign_goal, budget, target_audience, platform_history=platform_history, platforms=platforms,
        )

    async def record_campaign_result(
        self, platform: str, clicked: bool, campaign_goal: str = None, target_audience: str = None,
        clicks: Optional[int] = None, impressions: Optional[int] = None,
        db=None,
    ) -> None:
        """Feed real-world click results back to the bandit (binomial when impressions are known)."""
        await bandit_service.record_reward(
            platform, clicked, campaign_goal, target_audience, clicks=clicks, impressions=impressions, db=db,
        )

    # ─────────────────────────────────────────────────────────────────────────
    # System status
    # ─────────────────────────────────────────────────────────────────────────

    def status(self) -> dict:
        return model_manager.status()

    async def health_check_all(self) -> dict:
        """Health-check every model (sequential — respects single-GPU rule)."""
        results = {}
        for key in ["distilbert", "xgboost", "lstm"]:  # lightweight first
            results[key] = await model_manager.health_check(key)
        # Heavy models: only check if GPU available
        from ai.device_manager import device_manager
        if device_manager.info.has_cuda or device_manager.info.has_mps:
            for key in ["qwen_llm", "qwen_vl", "sdxl"]:
                results[key] = await model_manager.health_check(key)
        return results


# Module-level singleton
inference_manager = InferenceManager()
