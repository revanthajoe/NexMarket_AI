"""Opt-in art-directed route through the existing local SDXL and compositor."""
from __future__ import annotations

import asyncio
from copy import copy
from dataclasses import asdict, replace
import logging
from pathlib import Path
import uuid

from PIL import Image

from app.core.config import settings
from app.services.ai.brochure_composer import PosterCreativeSpec, PosterLayoutError
from app.services.ai.poster_art_direction import (
    Category, SourceStrategy, build_prompt, choose_source, classify_category, make_direction,
)
from app.services.ai.poster_background import (
    Verdict, available_subject_position, check_background, layout_prompt, resolve_assets, save_local_background,
)
from app.services.ai.stage_timer import StageTimer

logger = logging.getLogger(__name__)
_MATTE = {
    Category.SOFTWARE: "#293744", Category.PRODUCT: "#ded1c3", Category.FOOD: "#46342e",
    Category.HEALTH: "#dce4e2", Category.SERVICE: "#444843", Category.PROPERTY: "#534c46",
    Category.EVENT: "#312f46", Category.EDUCATION: "#364958",
}


async def render_art_directed(*, brief, kit, brand_snapshot, composer, fmt, preset, language,
                              variation, seed, cta, changes, revision, instruction, source,
                              reuse_path, legacy_layout, lora_path, model_version_id, upload, visual_source=None):
    from ai.device_manager import device_manager
    from ai.inference_manager import inference_manager
    from ai.gpu_guard import GpuBusyError
    from ai.vision.evaluation_schema import unscored_evaluation
    from app.services.ai.poster_evaluator import poster_evaluator
    from torch.cuda import OutOfMemoryError

    timer = StageTimer()
    product = brief["product_name"]
    category = classify_category(product, brief["description"])
    device = device_manager.info
    gpu_available = device.has_cuda and (visual_source is None or device.vram_total_gb >= 5.5)
    replacing_art = bool(instruction and reuse_path is None)
    strategy = choose_source(category, kit, reuse=reuse_path is not None,
                             replace_background=replacing_art, visual_source=visual_source,
                             gpu_available=gpu_available)
    if visual_source == "asset" and strategy == SourceStrategy.DRAFT:
        raise PosterLayoutError("Upload a product photo, screenshot, cutout, or approved image first.")
    if (visual_source == "generate" or replacing_art and visual_source) and not gpu_available and not reuse_path:
        raise PosterLayoutError("New SDXL artwork requires a supported CUDA GPU with 6 GB of VRAM. Use saved brand assets to render on CPU.")
    sources = resolve_assets(kit, category, strategy, reuse_path=reuse_path)
    # The foreground goes in the original P0 cutout slot. Its path can be a
    # transparent product, an opaque product photograph or a screenshot.
    render_kit = copy(kit)
    render_kit.product_cutout_path = sources.foreground
    source_photo = sources.background
    approved_as_hero = strategy == SourceStrategy.APPROVED or (
        strategy == SourceStrategy.REUSE and source.get("approved_photo_as_hero")
    )
    if visual_source and approved_as_hero and not sources.foreground:
        render_kit.product_cutout_path = kit.approved_background_path
        if strategy == SourceStrategy.APPROVED:
            source_photo = None
    else:
        approved_as_hero = False
    original = source.get("creative_spec")
    layout_name = ("hero_focused", "offer_focused", "lifestyle", "minimal")[variation % 4]
    # Preserve earlier rendered copy when a poster already has it.
    if original:
        creative = PosterCreativeSpec(**original)
    else:
        old = source.get("brochure_spec") or {}

        def saved_copy(key, fallback=""):
            return ((old.get(f"{key}_local") if language != "en" else None)
                    or old.get(f"{key}_en") or fallback)

        creative = PosterCreativeSpec(
            campaign_objective=brief["campaign_goal"], product_name=product,
            target_audience=brief["target_audience"], brand_name=product,
            headline=saved_copy("headline", brief["campaign_name"] or product),
            subheadline=saved_copy("subheadline"), offer=saved_copy("offer", brief["offer"]),
            supporting_message=saved_copy("why_title"), cta=old.get("cta") or cta,
            visual_subject=product, visual_style="", color_direction="",
            composition_strategy=layout_name, platform=fmt.platform,
            aspect_ratio=fmt.aspect_ratio, variation_index=variation, brand_color_hex=kit.brand_color_hex or "",
        )
    layout_name = revision.get("layout") or creative.composition_strategy
    if reuse_path and legacy_layout:
        layout_name = "offer_focused" if layout_name == "hero_focused" else "hero_focused"
    creative = replace(creative, **changes, composition_strategy=layout_name)
    with timer.stage("plan"):
        try:
            plan = await asyncio.to_thread(composer.plan_dynamic, creative, render_kit, fmt.width,
                                           fmt.height, fmt.safe_margin_pct)
        except OSError as exc:
            raise PosterLayoutError("A supplied poster asset could not be read.") from exc
        direction = make_direction(product, brief["description"], brief["campaign_goal"],
                                   brief["target_audience"], fmt.aspect_ratio, strategy,
                                   boxes=plan.protected_regions,
                                   subject_position=f"{available_subject_position(plan)}; {layout_prompt(plan)}")
    if not original or revision.get("visual_style"):
        creative = replace(creative, visual_style=revision.get("visual_style") or direction.visual_style,
                           color_direction=direction.color_direction)
    logger.info("poster_art_direction category=%s source=%s prompt_version=%s composition=%s",
                category.value, strategy.value, direction.prompt_version, direction.composition)

    art_change = ", ".join(revision.get(key) for key in ("visual_style", "background") if revision.get(key))
    if not revision and not reuse_path:
        art_change = instruction or ""
    sd_size = tuple(max(512, dim // 8 * 8) for dim in (fmt.sdxl_width, fmt.sdxl_height))
    is_generation_route = strategy in {SourceStrategy.GENERATE, SourceStrategy.PRODUCT}
    expected = sd_size if is_generation_route else (fmt.width, fmt.height)
    chosen = None
    correction = ""
    failure = None
    attempts = []
    if is_generation_route and gpu_available:
        expected = sd_size
        oom_retried = False
        normal_limit = 1 + settings.POSTER_BACKGROUND_RETRIES
        for attempt in range(1, normal_limit + 2):
            prompt = build_prompt(direction, revision=art_change, correction=correction, trigger=bool(lora_path))
            try:
                with timer.stage("sdxl", attempt=attempt):
                    result = await inference_manager.generate_poster(
                        prompt=prompt, negative_prompt=direction.negative_prompt,
                        product_name=product, variation=variation, width=expected[0], height=expected[1],
                        seed=seed + attempt - 1, lora_path=lora_path, model_version_id=model_version_id,
                    )
                visual_path = upload / Path(result["image_url"]).name
                with timer.stage("background_check", attempt=attempt):
                    check = await asyncio.to_thread(check_background, visual_path, expected, plan,
                                                    generated=True, authoritative_asset=bool(render_kit.product_cutout_path))
            except GpuBusyError:
                raise
            except OutOfMemoryError:
                failure = "cuda_out_of_memory"
                attempts.append({"attempt": attempt, "seed": seed + attempt - 1, "error": failure,
                                 "width": expected[0], "height": expected[1]})
                if oom_retried:
                    break
                oom_retried = True
                expected = tuple(max(384, round(dim * .75 / 8) * 8) for dim in sd_size)
                continue
            except Exception as exc:
                failure = type(exc).__name__
                logger.warning("poster_art_sdxl_failed category=%s error=%s", category.value, failure)
                break
            attempts.append({"attempt": attempt, "seed": result.get("seed", seed + attempt - 1),
                             "prompt": prompt, "check": check.model_dump(mode="json")})
            if check.verdict != Verdict.REJECTED:
                candidate = (attempt, visual_path, prompt, result, check)
                if chosen is None or (not check.regenerate, check.score) > (not chosen[4].regenerate, chosen[4].score):
                    chosen = candidate
            if not check.regenerate or attempt >= normal_limit or oom_retried:
                break
            correction = check.recommended_correction
    elif is_generation_route:
        failure = "cuda_unavailable"

    if chosen:
        selected, visual_path, prompt, result, quality = chosen
        used_model_version = model_version_id
        provider = "local-sdxl-art-directed"
    else:
        selected = None
        result = {}
        used_model_version = None
        provider = "local-composed-art-directed"
        expected = (fmt.width, fmt.height)
        if strategy == SourceStrategy.REUSE:
            visual_path = Path(reuse_path)
            with Image.open(visual_path) as image:
                expected = image.size
            prompt = source.get("source_prompt")
            used_model_version = source.get("sdxl_model_version_id")
            result = {"seed": source.get("seed"), "lora_loaded": source.get("sdxl_lora_loaded", False)}
        else:
            visual_path = upload / f"background_{uuid.uuid4().hex}.png"
            prompt = None
            try:
                await asyncio.to_thread(save_local_background, visual_path, expected,
                                        _MATTE[category], source_photo)
            except (OSError, ValueError):
                failure = "unreadable_approved_photo"
                await asyncio.to_thread(save_local_background, visual_path, expected, _MATTE[category])
        quality = await asyncio.to_thread(check_background, visual_path, expected, plan,
                                          generated=False, authoritative_asset=bool(render_kit.product_cutout_path))
        if quality.verdict == Verdict.REJECTED:
            raise PosterLayoutError("The saved background is invalid. Request a new background.")
        if strategy == SourceStrategy.DRAFT:
            failure = "no_visual_source"
        if failure or (is_generation_route and chosen is None):
            quality.verdict = Verdict.REVIEW
            quality.defects.append(failure or "generated_background_rejected")
            quality.recommended_correction = "review the local fallback or supply an approved photo"

    final_name = f"final_p2_{uuid.uuid4().hex}.png"
    final_path = upload / final_name
    kept_generated_visual = bool(chosen and visual_source and not render_kit.product_cutout_path)
    contain_visual = kept_generated_visual or bool(reuse_path and source.get("contain_visual"))
    with timer.stage("compose"):
        await asyncio.to_thread(composer.compose_dynamic, creative, str(visual_path), render_kit,
                                str(final_path), fmt.width, fmt.height, fmt.safe_margin_pct, layout=plan,
                                **({"contain_visual": True} if contain_visual else {}))
    evaluation = poster_evaluator.normalize(unscored_evaluation("art_direction_review_required"))
    if settings.POSTER_ART_DIRECTION_VISION and chosen:
        with timer.stage("vl_eval"):
            try:
                evaluation = await poster_evaluator.evaluate(
                    str(final_path), context=f"Category: {category.value}. Product: {product}. "
                                             f"Goal: {brief['campaign_goal']}. Offer: {creative.offer}. Language: {language}.",
                )
            except Exception as exc:
                logger.warning("poster_art_optional_vision_unavailable error=%s", type(exc).__name__)
    logger.info("poster_background_quality verdict=%s score=%.1f defects=%s",
                quality.verdict.value, quality.score, quality.defects)
    root = f"{settings.STATIC_BASE_URL}/posters"
    return {
        "image_url": f"{root}/{final_name}", "prompt_used": prompt, "provider": provider,
        "variation_index": variation, "model_version_id": used_model_version,
        "metadata_": {
            "visual_url": f"{root}/{visual_path.name}", "campaign_brief": brief,
            "creative_spec": asdict(creative), "brand_snapshot": brand_snapshot,
            "format": f"{fmt.width}x{fmt.height}", "format_preset": preset, "platform": fmt.platform,
            "language": language, "background_reused": bool(reuse_path),
            "requested_visual_source": visual_source,
            "visual_source": (source.get("visual_source") if reuse_path else "generate" if chosen else
                              "asset" if render_kit.product_cutout_path or source_photo else "text_only"),
            "contain_visual": contain_visual, "approved_photo_as_hero": approved_as_hero,
            "source_image_strategy": strategy.value, "fallback_reason": failure or (
                "generated_background_rejected" if is_generation_route and not chosen else None),
            "art_direction": direction.model_dump(mode="json"), "foreground_region": plan.asset_region,
            "layout_regions": plan.regions, "safe_margin": plan.safe_margin,
            "focal_region": plan.focal_region,
            "background_evaluation": quality.model_dump(mode="json"), "evaluation": evaluation,
            "selected_attempt": selected, "attempts": len(attempts), "background_attempts": attempts,
            "seed": result.get("seed"), "sdxl_lora_loaded": result.get("lora_loaded", False),
            "sdxl_model_version_id": used_model_version, "improvement_instruction": instruction,
            "timings": timer.snapshot(),
        },
    }
