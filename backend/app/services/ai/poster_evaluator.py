"""
app/services/ai/poster_evaluator.py
─────────────────────────────────────
Adapter: routes poster evaluation to the local Qwen-VL inference manager.

Normalises the raw evaluation dict into the standard schema
expected by the API endpoint and ORM model.

"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from ai.gpu_guard import GpuBusyError
from ai.vision.evaluation_schema import REASON_UNAVAILABLE, unscored_evaluation, validate_evaluation
from app.core.config import settings
from app.core.logging import get_logger
from app.prompts.templates import VISION_EVALUATION_SYSTEM_PROMPT, VISION_EVALUATION_USER_PROMPT

logger = get_logger(__name__)

# The single unscored shape lives with the validator; a failed evaluation is never given invented
# dimensions, strengths or a "good" verdict. `_FALLBACK_EVALUATION` stays as a read-only alias.
_FALLBACK_EVALUATION = unscored_evaluation(REASON_UNAVAILABLE)


class PosterEvaluatorService:

    async def evaluate(self, image_url: str, context: str = "") -> dict:
        provider = settings.AI_TEXT_PROVIDER
        logger.info("poster_evaluate url=%s provider=%s", image_url, provider)

        try:
            from app.prompts.templates import (
                VISION_EVALUATION_SYSTEM_PROMPT,
                build_vision_evaluation_prompt,
            )
            user_prompt = build_vision_evaluation_prompt(context)

            # Generated URLs are also used by browsers and social services. Read
            # our own static poster from disk so internal inference needs no DNS
            # or access to the browser-facing URL.
            static = urlsplit(settings.STATIC_BASE_URL)
            image = urlsplit(image_url)
            prefix = f"{static.path.rstrip('/')}/posters/"
            if image.netloc == static.netloc and image.scheme == static.scheme and image.path.startswith(prefix):
                filename = image.path[len(prefix):]
                root = Path(settings.POSTER_UPLOAD_DIR).resolve()
                local = (root / filename).resolve()
                if local.parent != root or not local.is_file():
                    return self.normalize(unscored_evaluation(REASON_UNAVAILABLE))
                image_url = str(local)

            from ai.inference_manager import inference_manager
            raw = await inference_manager.evaluate_poster(
                image_url, VISION_EVALUATION_SYSTEM_PROMPT, user_prompt,
            )
            if raw:
                # Already-unscored results pass through; anything else is re-validated so a service
                # that returned a malformed dict can never become a score.
                if raw.get("fallback") or validate_evaluation(raw) is not None:
                    return self.normalize(raw)
                logger.warning("poster_evaluate_invalid_result keys=%s", sorted(raw)[:8])
                return self.normalize(unscored_evaluation("invalid_output"))
        except GpuBusyError:
            raise  # busy is not a bad poster; let the API answer 503
        except Exception as exc:
            logger.warning("poster_evaluate_fallback error=%s", exc)

        return self.normalize(unscored_evaluation(REASON_UNAVAILABLE))

    def normalize(self, raw: dict) -> dict:
        """Flatten raw dict into the schema expected by the ORM."""
        dims = raw.get("dimensions", {})
        issues = raw.get("issues", [])
        recommendations = raw.get("recommendations", [])
        return {
            "overall_score":       raw.get("overall_score", 0),
            "product_relevance_score": dims.get("product_relevance", raw.get("product_relevance", 0)),
            "campaign_relevance_score": dims.get("campaign_relevance", raw.get("campaign_relevance", 0)),
            "audience_relevance_score": dims.get("audience_relevance", raw.get("audience_relevance", 0)),
            "visual_quality_score": dims.get("visual_quality", raw.get("visual_quality", 0)),
            "composition_quality_score": dims.get("composition_quality", raw.get("composition_quality", 0)),
            "marketing_quality_score": dims.get("marketing_quality", raw.get("marketing_quality", 0)),
            "readability_score":   dims.get("readability", 0),
            "layout_score":        dims.get("layout", 0),
            "branding_score":      dims.get("branding", 0),
            "contrast_score":      dims.get("contrast", 0),
            "cta_score":           dims.get("cta_visibility", 0),
            "visual_appeal_score": dims.get("visual_appeal", 0),
            "strengths":           raw.get("strengths", []),
            "weaknesses":          raw.get("weaknesses", []),
            "suggestions":         raw.get("suggestions", []),
            "generic_template_detected": bool(raw.get("generic_template_detected", False)),
            "duplicate_content_detected": bool(raw.get("duplicate_content_detected", False)),
            "issues":              issues if isinstance(issues, list) else [],
            "recommendations":     recommendations if isinstance(recommendations, list) else [],
            "fallback":            bool(raw.get("fallback", False)),
            "unscored":            bool(raw.get("fallback", False)),
            "reason":              raw.get("reason"),
            "source_type":          "FALLBACK" if raw.get("fallback", False) else "PREDICTED",
            "source_system":        "local_qwen_vl",
            "model_name":           None if raw.get("fallback", False) else "Qwen/Qwen2.5-VL-3B-Instruct",
            "model_version":        None,
            "is_fallback":          bool(raw.get("fallback", False)),
            "raw_response":        raw,
        }


poster_evaluator = PosterEvaluatorService()
