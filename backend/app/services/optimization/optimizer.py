"""
app/services/optimization/optimizer.py
─────────────────────────────────────────
Adapter: routes campaign optimization to BanditService.
BanditService is not managed by ModelManager (no GPU needed).
"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func, or_, select, update

from app.core.logging import get_logger
from app.models.models import AnalyticsEvent, OptimizationResult
from app.services.analytics_events import CLICK_SOURCE

logger = get_logger(__name__)


class CampaignOptimizerService:

    async def platform_history(self, db, campaign_id: str) -> dict:
        """Only unconsumed observations belong here. The bandit already pools consumed rewards."""
        rows = (await db.execute(select(
            AnalyticsEvent.platform, func.sum(AnalyticsEvent.clicks), func.sum(AnalyticsEvent.impressions),
        ).where(
            AnalyticsEvent.campaign_id == campaign_id,
            AnalyticsEvent.source_type == "ACTUAL",
            AnalyticsEvent.reward_consumed_at.is_(None),
            AnalyticsEvent.clicks.is_not(None),
            AnalyticsEvent.impressions > 0,
        ).group_by(AnalyticsEvent.platform))).all()
        return {
            platform: {"clicks": clicks, "impressions": impressions, "ctr": clicks / impressions}
            for platform, clicks, impressions in rows
        }

    async def optimize(
        self,
        campaign_id: str = None,
        campaign_goal: str = None,
        budget: float = None,
        target_audience: str = None,
        platform_history: dict = None,
        platforms: list = None,
    ) -> dict:
        logger.info("optimize campaign=%s goal=%s budget=%s", campaign_id, campaign_goal, budget)

        from ai.inference_manager import inference_manager
        result = await inference_manager.optimize_campaign(
            campaign_goal=campaign_goal,
            budget=budget,
            target_audience=target_audience,
            platform_history=platform_history,
            platforms=platforms,
        )
        result["campaign_id"] = campaign_id
        result.setdefault("policy_version", "bandit-v2")
        result.setdefault("reward_source", "UNKNOWN")
        return result

    async def record_result(
        self, platform: str, clicked: bool, campaign_goal: str = None, target_audience: str = None,
        clicks: int = None, impressions: int = None, db=None,
    ) -> None:
        from ai.inference_manager import inference_manager
        await inference_manager.record_campaign_result(
            platform, clicked, campaign_goal, target_audience, clicks=clicks, impressions=impressions, db=db,
        )

    async def consume_reward(self, db, campaign, record: OptimizationResult) -> None:
        if record.bandit_updated or record.source_type != "RECOMMENDATION":
            return
        claimed = await db.execute(
            update(OptimizationResult).where(
                OptimizationResult.id == record.id,
                OptimizationResult.bandit_updated.is_(False),
            ).values(bandit_updated=False)
        )
        if not claimed.rowcount:
            await db.refresh(record)
            return

        now = datetime.utcnow()
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        event = await db.scalar(select(AnalyticsEvent).where(
            AnalyticsEvent.campaign_id == campaign.id,
            AnalyticsEvent.platform == record.recommended_platform,
            AnalyticsEvent.source_type == "ACTUAL",
            AnalyticsEvent.source_system.is_distinct_from(CLICK_SOURCE),
            AnalyticsEvent.clicks.is_not(None),
            or_(AnalyticsEvent.impressions > 0, AnalyticsEvent.clicks > 0),
            AnalyticsEvent.reward_consumed_at.is_(None),
            or_(AnalyticsEvent.social_post_id.is_(None), AnalyticsEvent.event_date < today),
        ).order_by(AnalyticsEvent.event_date.desc(), AnalyticsEvent.id).limit(1))
        if event is None:
            return
        consumption = await db.execute(update(AnalyticsEvent).where(
            AnalyticsEvent.id == event.id, AnalyticsEvent.reward_consumed_at.is_(None),
        ).values(reward_consumed_at=now))
        if not consumption.rowcount:
            return

        await self.record_result(
            record.recommended_platform, clicked=event.clicks > 0,
            campaign_goal=campaign.campaign_goal, target_audience=campaign.target_audience,
            clicks=event.clicks, impressions=event.impressions or 0, db=db,
        )
        record.reward = float(event.clicks > 0)
        record.reward_source = "ACTUAL"
        record.analytics_reference = f"analytics_event:{event.id}"
        record.bandit_updated = True
        await db.flush()


campaign_optimizer = CampaignOptimizerService()
