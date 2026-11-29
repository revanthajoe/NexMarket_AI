"""
n8n Webhook endpoints — n8n calls these to trigger backend operations.
Backend does ALL AI logic; n8n is purely the orchestrator.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.models import AdCopy, Campaign, Poster, SocialPost
from app.schemas.schemas import AnalyticsIngestRequest, N8nTriggerCampaign, N8nWebhookResponse
from app.services.ai.ad_generator import ad_copy_generator
from app.services.ai.lead_prediction import lead_prediction_service
from app.services.ai.lstm_forecast import lstm_forecast_service
from app.services.ai.poster_evaluator import poster_evaluator
from app.services.ai.poster_generator import poster_generator
from app.services.ai.sentiment import sentiment_service
from app.services.optimization.optimizer import campaign_optimizer
from app.services.posting.posting_service import available_platforms, social_posting_service
from app.services.model_metadata import active_model_version_id
from app.services.sdxl_lora import active_sdxl_runtime
from app.core.security import require_app_or_n8n_access, require_n8n_access

router = APIRouter(prefix="/n8n", tags=["n8n Webhooks"])


@router.post("/trigger/campaign", response_model=N8nWebhookResponse)
async def n8n_trigger_campaign(
    payload: N8nTriggerCampaign,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_or_n8n_access),
):
    """
    Main entry point called by n8n to kick off the full campaign pipeline.
    Runs all steps async in a background task; each step is idempotent
    (skips if results already exist) to prevent duplicate DB rows.
    """
    import logging
    from app.core.config import settings
    log = logging.getLogger(__name__)

    campaign = await db.get(Campaign, payload.campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    # If this is from the frontend/CLI (no execution_id) and n8n is configured,
    # forward it to the real n8n webhook so n8n orchestrates the run.
    if not payload.execution_id and settings.N8N_WEBHOOK_BASE:
        import httpx
        url = f"{settings.N8N_WEBHOOK_BASE.rstrip('/')}/nexmarket-campaign"
        try:
            async with httpx.AsyncClient() as client:
                headers = (
                    {"X-N8N-API-Key": settings.N8N_API_KEY}
                    if settings.N8N_API_KEY else {}
                )
                r = await client.post(url, json={
                    "campaign_id": payload.campaign_id,
                    "platforms": payload.platforms,
                    "force_poster": payload.force_poster,
                }, headers=headers, timeout=5.0)
                r.raise_for_status()
            log.info("Handed off campaign %s to n8n webhook", payload.campaign_id)
            return N8nWebhookResponse(
                status="accepted",
                message=f"Campaign pipeline handed off to n8n for {payload.campaign_id}",
                data={"steps": payload.steps},
            )
        except Exception as e:
            log.warning("Failed to reach n8n webhook (%s). Falling back to local orchestration. Error: %s", url, e)

    # A campaign that is already published stays published when analytics/learning
    # steps are re-run on it (the recurring n8n analytics job does exactly that).
    prior_status = campaign.status
    if campaign.status not in {"posted", "failed"} or any(
        step in payload.steps for step in ("poster", "evaluate", "adcopy", "optimize", "post")
    ):
        campaign.status = "generating"
    # Commit before scheduling: the background task writes the final status on
    # its own session, and this request's post-yield commit would otherwise land
    # afterwards and clobber it back to "generating".
    await db.commit()

    async def run_pipeline(
        campaign_id: str,
        steps: list,
        platforms: list | None,
        execution_id: str | None,
        force_poster: bool,
        prior_status: str | None = None,
    ):
        import logging
        from app.db.session import AsyncSessionLocal

        log = logging.getLogger(__name__)

        # Use a completely independent session — NullPool guarantees no
        # connection sharing with the request that spawned this task. The SQLite
        # pragmas are applied by the engine's connect listener, so this session
        # gets WAL and the 30s busy timeout without asking.
        async with AsyncSessionLocal() as bg_db:
            try:
                c = await bg_db.get(Campaign, campaign_id)
                if not c:
                    log.error("pipeline_abort campaign_id=%s not found", campaign_id)
                    return

                results: dict = {}
                log.info(
                    "pipeline_start campaign_id=%s execution_id=%s steps=%s",
                    campaign_id, execution_id, steps,
                )

                # ── Poster ────────────────────────────────────────────────
                if "poster" in steps:
                    # Idempotency: skip if poster already exists, unless upgrading from mock
                    existing_posters = (await bg_db.execute(
                        select(Poster).where(Poster.campaign_id == campaign_id).order_by(Poster.created_at.desc()).limit(1)
                    )).scalars().all()

                    from app.core.config import settings
                    is_mock_upgrade = existing_posters and existing_posters[0].provider == "mock" and settings.IMAGE_PROVIDER != "mock"

                    if existing_posters and not is_mock_upgrade and not force_poster:
                        log.info("pipeline_skip_poster campaign_id=%s already has posters", campaign_id)
                        results["poster_id"] = existing_posters[0].id
                    else:
                        try:
                            if settings.IMAGE_PROVIDER == "local":
                                sdxl_model_version_id, sdxl_lora_path = await active_sdxl_runtime(bg_db)
                            else:
                                sdxl_model_version_id, sdxl_lora_path = None, None
                            gen = await poster_generator.generate(
                                campaign_name=c.name,
                                product_name=c.product_name,
                                description=c.description,
                                offer=c.offer,
                                target_audience=c.target_audience,
                                campaign_goal=c.campaign_goal,
                                brand_style=c.brand_style,
                                platform=c.preferred_platform or "instagram",
                                campaign_id=c.id,
                                variation=0,
                                sdxl_model_version_id=sdxl_model_version_id,
                                sdxl_lora_path=sdxl_lora_path,
                            )
                            latest_version = (await bg_db.execute(
                                select(Poster.version)
                                .where(Poster.campaign_id == c.id)
                                .order_by(Poster.version.desc())
                                .limit(1)
                            )).scalar_one_or_none()
                            poster = Poster(
                                campaign_id=c.id,
                                parent_poster_id=existing_posters[0].id if force_poster and existing_posters else None,
                                version=(latest_version or 0) + 1,
                                generation_reason="pipeline_regeneration" if force_poster and existing_posters else None,
                                image_url=gen["image_url"],
                                prompt_used=gen.get("prompt_used"),
                                provider=gen.get("provider", "mock"),
                                variation_index=gen.get("variation_index", 0),
                                model_version_id=gen.get("model_version_id", sdxl_model_version_id),
                                metadata_=gen.get("metadata_"),
                            )
                            bg_db.add(poster)
                            # Commit, not flush: a flush opens the single SQLite
                            # write transaction and holds it through every
                            # remaining step — minutes of GPU time during which
                            # no other request can write. One short transaction
                            # per step instead, same convention as the poster
                            # endpoint's commit-per-variation.
                            await bg_db.commit()
                            await bg_db.refresh(poster)
                            results["poster_id"] = poster.id
                            log.info("pipeline_poster_done id=%s", poster.id)
                        except Exception as exc:
                            log.error("pipeline_poster_failed: %s", exc, exc_info=True)
                            raise

                # ── Evaluate ──────────────────────────────────────────────
                # A sibling of the poster step, not a child of it: a run that
                # requests `evaluate` without `poster` still has to score the
                # campaign's existing poster. Nested, it never did.
                if "evaluate" in steps:
                    try:
                        poster_id = results.get("poster_id") or (await bg_db.execute(
                            select(Poster.id)
                            .where(Poster.campaign_id == campaign_id)
                            .order_by(Poster.created_at.desc())
                            .limit(1)
                        )).scalar_one_or_none()
                        poster_obj = await bg_db.get(Poster, poster_id) if poster_id else None
                        if poster_obj:
                            # Two stacked bugs lived here:
                            #  1. evaluate() already returns the normalized,
                            #     schema-ready dict. Calling normalize() on
                            #     it again read sub-scores from a nested
                            #     "dimensions" key it no longer has, zeroing
                            #     every dimension.
                            #  2. normalize() also returns "fallback", which
                            #     is not a column, so PosterEvaluation(**norm)
                            #     raised TypeError — swallowed by the except
                            #     below, meaning this step never actually
                            #     persisted an evaluation at all.
                            # Build from the model's own columns instead.
                            from app.models.models import PosterEvaluation
                            norm = await poster_evaluator.evaluate(poster_obj.image_url)
                            columns = {c.name for c in PosterEvaluation.__table__.columns}
                            ev = PosterEvaluation(
                                poster_id=poster_obj.id,
                                **{k: v for k, v in norm.items() if k in columns},
                            )
                            if norm.get("source_type") == "PREDICTED":
                                ev.model_version_id = await active_model_version_id(bg_db, "qwen_vl")
                            bg_db.add(ev)
                            await bg_db.commit()
                            log.info("pipeline_evaluate_done poster_id=%s", poster_obj.id)
                    except Exception as exc:
                        log.error("pipeline_evaluate_failed: %s", exc, exc_info=True)

                # ── Ad Copy ───────────────────────────────────────────────
                if "adcopy" in steps:
                    # Idempotency: skip if ad copies already exist
                    existing_copies = (await bg_db.execute(
                        select(AdCopy).where(AdCopy.campaign_id == campaign_id).limit(1)
                    )).scalars().all()

                    if existing_copies:
                        log.info("pipeline_skip_adcopy campaign_id=%s already has copies", campaign_id)
                    else:
                        try:
                            platforms = (
                                [c.preferred_platform]
                                if c.preferred_platform != "all"
                                else ["instagram", "facebook", "telegram", "whatsapp"]
                            )
                            from app.services.ai.brand_kit import get_brand_kit
                            copies = await ad_copy_generator.generate(
                                c.product_name, c.description, c.offer,
                                c.target_audience, c.campaign_goal,
                                platforms=platforms,
                                language=get_brand_kit(c.id).language,
                            )
                            for platform, data in copies.items():
                                is_fallback = data.get("fallback", False)
                                ad = AdCopy(
                                    campaign_id=c.id,
                                    platform=platform,
                                    headline=data.get("headline"),
                                    body=data.get("body", ""),
                                    cta_variants=data.get("cta_variants"),
                                    hashtags=data.get("hashtags"),
                                    fallback=is_fallback,
                                    source_type="FALLBACK" if is_fallback else "PREDICTED",
                                    source_system="template" if is_fallback else "local_qwen",
                                    model_name=None if is_fallback else "Qwen/Qwen2.5-3B-Instruct",
                                    model_version_id=None if is_fallback else await active_model_version_id(bg_db, "qwen_llm"),
                                )
                                bg_db.add(ad)
                            await bg_db.commit()
                            log.info("pipeline_adcopy_done count=%d", len(copies))
                        except Exception as exc:
                            log.error("pipeline_adcopy_failed: %s", exc, exc_info=True)
                            raise

                # ── Optimize ──────────────────────────────────────────────
                if "optimize" in steps:
                    from app.models.models import OptimizationResult
                    existing_opt = (await bg_db.execute(
                        select(OptimizationResult)
                        .where(OptimizationResult.campaign_id == campaign_id)
                        .limit(1)
                    )).scalars().all()

                    if existing_opt:
                        log.info("pipeline_skip_optimize campaign_id=%s already optimized", campaign_id)
                        results["optimization"] = {
                            "recommended_platform": existing_opt[0].recommended_platform,
                            "recommended_time": existing_opt[0].recommended_time,
                            "recommended_budget": existing_opt[0].recommended_budget,
                            "confidence": existing_opt[0].confidence,
                            "reasoning": existing_opt[0].reasoning,
                            "platform_scores": existing_opt[0].platform_scores,
                        }
                    else:
                        try:
                            opt = await campaign_optimizer.optimize(
                                campaign_goal=c.campaign_goal,
                                target_audience=c.target_audience,
                                budget=c.budget,
                            )
                            results["optimization"] = opt

                            opt_record = OptimizationResult(
                                campaign_id=campaign_id,
                                recommended_platform=opt.get("recommended_platform", c.preferred_platform or "instagram"),
                                recommended_time=opt.get("recommended_time"),
                                recommended_budget=opt.get("recommended_budget"),
                                confidence=opt.get("confidence", 0.0),
                                reasoning=opt.get("reasoning"),
                                platform_scores=opt.get("platform_scores"),
                                source_type="RECOMMENDATION",
                                algorithm="Thompson Sampling",
                                policy_version=opt.get("policy_version"),
                                reward_source=opt.get("reward_source", "UNKNOWN"),
                                analytics_reference=f"campaign:{campaign_id}:events",
                            )
                            bg_db.add(opt_record)
                            await bg_db.commit()

                            log.info("pipeline_optimize_done platform=%s", opt.get("recommended_platform"))
                        except Exception as exc:
                            log.error("pipeline_optimize_failed: %s", exc, exc_info=True)
                            raise

                # ── Post ──────────────────────────────────────────────────
                # Publishes to every platform in `platforms` independently —
                # see SocialPostingService.publish_platforms(). This used to
                # publish to exactly one platform (the optimizer's pick, or
                # preferred_platform) and `raise` on failure, which propagated
                # to the outer handler and marked the ENTIRE campaign "failed"
                # even when poster/adcopy/evaluate/forecast/optimize had all
                # succeeded. A platform failing now lives on its own
                # SocialPost.status row, exactly like the standalone
                # /posting/campaign/{id}/publish endpoint — this step must
                # never raise for a publish failure.
                if "post" in steps:
                    configured_platforms = available_platforms()
                    configured_platform_set = set(configured_platforms)
                    if platforms is not None:
                        requested_platforms = platforms
                    elif c.preferred_platform == "all":
                        requested_platforms = configured_platforms
                    else:
                        requested_platforms = [c.preferred_platform]
                    target_platforms = list(dict.fromkeys(
                        platform for platform in requested_platforms
                        if platform in configured_platform_set
                    ))
                    unavailable_platforms = sorted(set(requested_platforms) - configured_platform_set)
                    if unavailable_platforms:
                        log.warning(
                            "pipeline_skip_unconfigured_platforms campaign_id=%s platforms=%s",
                            campaign_id, unavailable_platforms,
                        )

                    # Idempotency: skip already posted platforms
                    existing_posts = (await bg_db.execute(
                        select(SocialPost)
                        .where(SocialPost.campaign_id == campaign_id)
                        .where(SocialPost.status == "posted")
                    )).scalars().all()
                    posted_platforms = {p.platform for p in existing_posts}
                    platforms_to_post = [p for p in target_platforms if p not in posted_platforms]

                    if not platforms_to_post:
                        log.info("pipeline_skip_post campaign_id=%s no new eligible platforms", campaign_id)
                        posts = []
                    else:
                        posts = await social_posting_service.create_posts_for_platforms(
                            bg_db, c.id, platforms_to_post,
                            ad_copy_id=None, poster_id=results.get("poster_id"),
                        )

                    text_content = f"{c.product_name} — {c.offer}"
                    image_url = None
                    if results.get("poster_id"):
                        poster_obj = await bg_db.get(Poster, results["poster_id"])
                        image_url = poster_obj.image_url if poster_obj else None

                    await social_posting_service.publish_platforms(bg_db, posts, text_content, image_url)
                    log.info("pipeline_post_done platforms=%s", platforms_to_post)

                # ── Analytics sync ────────────────────────────────────────────
                # Pull live platform metrics into ACTUAL AnalyticsEvent rows when
                # a post has actually been published. This is the only legitimate
                # real-world observation source for the learning loop.
                if "analytics" in steps:
                    try:
                        metrics = await social_posting_service.sync_campaign_metrics(bg_db, campaign_id)
                        log.info(
                            "pipeline_analytics_done campaign_id=%s synced=%s failed=%s mock=%s",
                            campaign_id,
                            metrics.get("synced", 0),
                            metrics.get("failed", 0),
                            metrics.get("mock_sourced", 0),
                        )
                    except Exception as exc:
                        log.error("pipeline_analytics_failed: %s", exc, exc_info=True)

                # ── Sentiment ─────────────────────────────────────────────
                # Only actual user text is eligible for the real sentiment path.
                # Synthetic campaign-copy sentiment is deliberately skipped so the
                # provenance boundary is preserved.
                if "sentiment" in steps:
                    from app.models.models import SentimentResult
                    existing_sentiment = (await bg_db.execute(
                        select(SentimentResult)
                        .where(SentimentResult.campaign_id == campaign_id)
                        .where(SentimentResult.source_type == "PREDICTED")
                        .limit(1)
                    )).scalars().all()

                    if existing_sentiment:
                        log.info("pipeline_skip_sentiment campaign_id=%s already analysed", campaign_id)
                    else:
                        try:
                            actual_texts = [
                                row.text for row in (
                                    await bg_db.execute(
                                        select(SentimentResult)
                                        .where(SentimentResult.campaign_id == campaign_id)
                                        .where(SentimentResult.source_type == "ACTUAL")
                                    )
                                ).scalars().all()
                                if row.text and row.text.strip()
                            ]
                            if not actual_texts:
                                log.info("pipeline_skip_sentiment campaign_id=%s no_actual_comment_text", campaign_id)
                            else:
                                analysis = await sentiment_service.analyze(
                                    actual_texts,
                                    campaign_id,
                                    source_type="ACTUAL",
                                    source_system="actual_user_text",
                                )
                                for r in analysis["results"]:
                                    record = SentimentResult(
                                        campaign_id=campaign_id,
                                        text=r["text"],
                                        label=r["label"],
                                        positive_score=r["positive_score"],
                                        negative_score=r["negative_score"],
                                        neutral_score=r.get("neutral_score", 0.0),
                                        confidence=r["confidence"],
                                        model_used=r["model_used"],
                                        source_type=r.get("source_type", "PREDICTED"),
                                        input_source_type=r.get("input_source_type", "ACTUAL"),
                                        source_system=r.get("source_system"),
                                        source_reference=r.get("source_reference"),
                                        model_name=r.get("model_name"),
                                        model_version=r.get("model_version"),
                                        model_version_id=(
                                            await active_model_version_id(bg_db, "distilbert")
                                            if r.get("source_type") == "PREDICTED" else None
                                        ),
                                    )
                                    bg_db.add(record)
                                await bg_db.commit()
                                log.info(
                                    "pipeline_sentiment_done campaign_id=%s texts=%d summary=%s",
                                    campaign_id, len(actual_texts), analysis["summary"],
                                )
                        except Exception as exc:
                            log.error("pipeline_sentiment_failed: %s", exc, exc_info=True)

                # ── Lead Prediction ────────────────────────────────────────
                # Use only eligible ACTUAL analytics features. If no actual signal
                # exists, do not generate a synthetic lead score.
                if "lead_prediction" in steps:
                    from app.models.models import AnalyticsEvent, LeadScore
                    existing_leads = (await bg_db.execute(
                        select(LeadScore)
                        .where(LeadScore.campaign_id == campaign_id)
                        .where(LeadScore.source_type == "PREDICTED")
                        .limit(1)
                    )).scalars().all()

                    if existing_leads:
                        log.info("pipeline_skip_lead_prediction campaign_id=%s already scored", campaign_id)
                    else:
                        try:
                            actual_events = (await bg_db.execute(
                                select(AnalyticsEvent)
                                .where(AnalyticsEvent.campaign_id == campaign_id)
                                .where(AnalyticsEvent.source_type == "ACTUAL")
                                .order_by(AnalyticsEvent.event_date.asc())
                            )).scalars().all()
                            if not actual_events:
                                log.info("pipeline_skip_lead_prediction campaign_id=%s no_actual_analytics", campaign_id)
                            else:
                                platform = actual_events[0].platform
                                # clicks/impressions are nullable (Telegram ingestion
                                # never sets clicks); summing a None raises TypeError.
                                total_clicks = int(sum(event.clicks or 0 for event in actual_events))
                                total_views = int(sum(event.impressions or 0 for event in actual_events))
                                if total_views <= 0:
                                    log.info("pipeline_skip_lead_prediction campaign_id=%s no_eligible_actual_features", campaign_id)
                                else:
                                    result = await lead_prediction_service.predict(
                                        clicks=total_clicks,
                                        views=total_views,
                                        time_spent_seconds=0,
                                        prior_purchases=0,
                                        source_platform=platform,
                                        device="unknown",
                                        age_group="unknown",
                                        location_tier=0,
                                        campaign_id=campaign_id,
                                        lead_identifier="pipeline_actual_signal",
                                    )
                                    lead_record = LeadScore(
                                        campaign_id=campaign_id,
                                        lead_identifier="pipeline_actual_signal",
                                        score=result["score"],
                                        purchase_probability=result["purchase_probability"],
                                        category=result["category"],
                                        feature_importance=result.get("feature_importance", {}),
                                        input_features={
                                            "clicks": total_clicks,
                                            "views": total_views,
                                            "time_spent_seconds": 0,
                                            "prior_purchases": 0,
                                            "source_platform": platform,
                                            "device": "unknown",
                                            "age_group": "unknown",
                                            "location_tier": 0,
                                        },
                                        source_type=result.get("source_type", "UNKNOWN"),
                                        source_system=result.get("source_system"),
                                        model_name=result.get("model_name"),
                                        model_version=result.get("model_version"),
                                        is_fallback=result.get("is_fallback"),
                                        model_version_id=(
                                            await active_model_version_id(bg_db, "xgboost")
                                            if result.get("source_type") == "PREDICTED" else None
                                        ),
                                    )
                                    bg_db.add(lead_record)
                                    await bg_db.commit()
                                    log.info(
                                        "pipeline_lead_prediction_done campaign_id=%s score=%.1f category=%s",
                                        campaign_id, result["score"], result["category"],
                                    )
                        except Exception as exc:
                            log.error("pipeline_lead_prediction_failed: %s", exc, exc_info=True)

                # ── Forecast ───────────────────────────────────────────────
                # Runs the LSTM engagement forecast.  Requires at least 14
                # ACTUAL AnalyticsEvent rows for this campaign; the LSTM
                # service raises ValueError("INSUFFICIENT_DATA...") rather
                # than falling back to a synthetic baseline, so a brand-new
                # campaign simply has no forecast yet.  Idempotent: skipped
                # when a forecast already exists for this campaign.
                if "forecast" in steps:
                    from app.models.models import AnalyticsEvent, EngagementForecast
                    existing_forecast = (await bg_db.execute(
                        select(EngagementForecast)
                        .where(EngagementForecast.campaign_id == campaign_id)
                        .limit(1)
                    )).scalars().all()

                    if existing_forecast:
                        log.info("pipeline_skip_forecast campaign_id=%s already forecasted", campaign_id)
                    else:
                        try:
                            events_r = await bg_db.execute(
                                select(AnalyticsEvent)
                                .where(AnalyticsEvent.campaign_id == campaign_id)
                                .where(AnalyticsEvent.source_type == "ACTUAL")
                                .order_by(AnalyticsEvent.event_date.asc())
                            )
                            history = [
                                {
                                    "likes": e.likes,
                                    "shares": e.shares,
                                    "comments": e.comments,
                                    "ctr": e.ctr,
                                    "reach": e.reach,
                                    "source_type": e.source_type,
                                    "event_date": e.event_date,
                                }
                                for e in events_r.scalars().all()
                            ]
                            forecast_data = await lstm_forecast_service.forecast(
                                campaign_id=campaign_id,
                                analytics_rows=history,
                                horizon_days=7,
                            )
                            forecast_record = EngagementForecast(
                                campaign_id=campaign_id,
                                forecast_horizon_days=7,
                                predicted_likes=forecast_data.get("predicted_likes"),
                                predicted_shares=forecast_data.get("predicted_shares"),
                                predicted_comments=forecast_data.get("predicted_comments"),
                                predicted_ctr=forecast_data.get("predicted_ctr"),
                                predicted_reach=forecast_data.get("predicted_reach"),
                                confidence_intervals=forecast_data.get("confidence_intervals"),
                                model_version=forecast_data.get("model_version", "UNKNOWN"),
                                source_type=forecast_data.get("source_type", "UNKNOWN"),
                                history_source=forecast_data.get("history_source", "UNKNOWN"),
                                source_reference=f"analytics_events:{len(history)}",
                                is_fallback=forecast_data.get("is_fallback"),
                                model_version_id=(
                                    await active_model_version_id(bg_db, "lstm")
                                    if forecast_data.get("source_type") == "FORECAST" else None
                                ),
                            )
                            bg_db.add(forecast_record)
                            await bg_db.commit()
                            log.info(
                                "pipeline_forecast_done campaign_id=%s horizon=7",
                                campaign_id,
                            )
                        except Exception as exc:
                            log.error("pipeline_forecast_failed: %s", exc, exc_info=True)

                # ── Reward sync ─────────────────────────────────────────────
                # Reuse the same idempotent ACTUAL-outcome reward path as the
                # optimization endpoint; do not create a second reward engine.
                if "reward_sync" in steps:
                    from app.models.models import AnalyticsEvent, OptimizationResult
                    opt_rows = (await bg_db.execute(
                        select(OptimizationResult)
                        .where(OptimizationResult.campaign_id == campaign_id)
                        .order_by(OptimizationResult.created_at.desc())
                    )).scalars().all()
                    for opt in opt_rows:
                        if opt.bandit_updated:
                            continue
                        if opt.source_type != "RECOMMENDATION":
                            continue
                        event = (await bg_db.execute(
                            select(AnalyticsEvent)
                            .where(AnalyticsEvent.campaign_id == campaign_id)
                            .where(AnalyticsEvent.platform == opt.recommended_platform)
                            .where(AnalyticsEvent.source_type == "ACTUAL")
                            .order_by(AnalyticsEvent.event_date.desc())
                            .limit(1)
                        )).scalar_one_or_none()
                        if event is None:
                            opt.reward_source = "UNKNOWN"
                            opt.reward = None
                            opt.analytics_reference = None
                            continue
                        # clicks is nullable (Telegram ingestion never sets
                        # it); comparing None to 0 raises TypeError.
                        reward = 1.0 if (event.clicks or 0) > 0 else 0.0
                        await campaign_optimizer.record_result(
                            opt.recommended_platform,
                            clicked=reward > 0,
                            campaign_goal=c.campaign_goal,
                            target_audience=c.target_audience
                        )
                        opt.reward = reward
                        opt.reward_source = "ACTUAL"
                        opt.analytics_reference = f"analytics_event:{event.id}"
                        opt.bandit_updated = True
                    await bg_db.commit()

                # ── Finalise ──────────────────────────────────────────────
                if "post" in steps:
                    posted = (await bg_db.execute(
                        select(SocialPost.id)
                        .where(SocialPost.campaign_id == campaign_id)
                        .where(SocialPost.status == "posted")
                        .limit(1)
                    )).first()
                    c.status = "posted" if posted else "ready"
                elif prior_status == "posted":
                    # Re-running learning steps ("optimize" marks the campaign
                    # "generating" while it runs) must not un-publish it.
                    c.status = "posted"
                elif c.status not in {"posted", "failed"}:
                    c.status = "ready"
                await bg_db.commit()
                log.info("pipeline_finished campaign_id=%s status=%s", campaign_id, c.status)

            except Exception as exc:
                log.error("pipeline_unhandled_error campaign_id=%s: %s", campaign_id, exc, exc_info=True)
                # Rolls back only the step that failed — earlier steps committed
                # on their own. That is deliberate: a poster that cost minutes of
                # GPU time is kept even if ad copy later fails, and the campaign
                # is still marked "failed" below so the UI stays accurate.
                await bg_db.rollback()
                # Mark campaign as failed so the UI can reflect it, unless it already succeeded
                async with AsyncSessionLocal() as err_db:
                    failed_c = await err_db.get(Campaign, campaign_id)
                    if failed_c and failed_c.status not in ("posted", "ready"):
                        # A failed re-run of learning steps leaves a published campaign published.
                        failed_c.status = "posted" if prior_status == "posted" else "failed"
                        await err_db.commit()

    background_tasks.add_task(
        run_pipeline,
        payload.campaign_id,
        payload.steps,
        payload.platforms,
        payload.execution_id,
        payload.force_poster,
        prior_status,
    )
    return N8nWebhookResponse(
        status="accepted",
        message=f"Campaign pipeline started for {payload.campaign_id}",
        data={"steps": payload.steps},
    )


# A pipeline that's still "generating" after this long didn't crash cleanly —
# it was orphaned (e.g. the dev server restarted mid-task, which silently
# kills the BackgroundTasks coroutine before it can mark the campaign
# "failed"). Without this the frontend polls forever with nothing to make it
# stop, since nothing else ever updates the row.
STALE_GENERATING_TIMEOUT_SECONDS = 20 * 60


@router.get("/status/{campaign_id}", response_model=Dict[str, Any])
async def n8n_campaign_status(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_or_n8n_access),
):
    """n8n polls this to check pipeline progress."""
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    if campaign.status == "generating" and campaign.updated_at:
        age = (datetime.utcnow() - campaign.updated_at).total_seconds()
        if age > STALE_GENERATING_TIMEOUT_SECONDS:
            campaign.status = "failed"
            await db.commit()
            await db.refresh(campaign)

    posts_r = await db.execute(
        select(SocialPost).where(SocialPost.campaign_id == campaign_id)
    )
    posts = posts_r.scalars().all()

    return {
        "campaign_id": campaign_id,
        "status": campaign.status,
        "posts": [
            {"platform": p.platform, "status": p.status, "is_mock": p.is_mock}
            for p in posts
        ],
    }


@router.post("/analytics/ingest")
async def n8n_ingest_analytics(
    data: AnalyticsIngestRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_n8n_access),
):
    """n8n calls this to push analytics events from platform APIs."""
    from app.models.models import AnalyticsEvent

    campaign_id = data.campaign_id
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    requested_source_type = data.source_type

    from app.core.config import settings
    # Direct n8n ingestion is untrusted. Real ACTUAL provenance is assigned
    # only by the configured platform adapters in sync_metrics(); a client
    # cannot promote an arbitrary payload by setting source_type=ACTUAL.
    if requested_source_type == "ACTUAL":
        source_type = "SIMULATED" if settings.SOCIAL_MODE == "mock" else "UNKNOWN"
    else:
        source_type = requested_source_type

    event = AnalyticsEvent(
        campaign_id=campaign_id,
        platform=data.platform,
        event_date=data.event_date,
        impressions=data.impressions,
        clicks=data.clicks,
        likes=data.likes,
        shares=data.shares,
        comments=data.comments,
        reach=data.reach,
        reactions=data.reactions,
        ctr=data.ctr,
        spend=data.spend,
        is_mock=source_type == "SIMULATED",
        source_type=source_type,
        source_system=data.source_system or "n8n",
        source_reference=data.source_reference,
        synced_at=datetime.utcnow(),
    )
    db.add(event)
    return {"status": "ok"}


@router.post("/report/trigger")
async def n8n_trigger_report(
    data: Dict[str, Any],
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_n8n_access),
):
    """n8n triggers a report generation."""
    campaign_id = data.get("campaign_id")
    return {
        "status": "ok",
        "message": f"Report generation triggered for {campaign_id}",
        "report_url": f"/api/v1/analytics/{campaign_id}/report",
    }
