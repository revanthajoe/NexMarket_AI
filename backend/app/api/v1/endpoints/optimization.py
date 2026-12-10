"""Campaign optimization endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.core.security import require_app_api_key
from app.models.models import Campaign, OptimizationResult
from app.schemas.schemas import OptimizationRead, OptimizationRequest
from app.services.optimization.optimizer import campaign_optimizer
from app.services.posting.posting_service import available_platforms

router = APIRouter(prefix="/optimize", tags=["Optimization"])


@router.post("/", response_model=OptimizationRead)
async def optimize_campaign(
    payload: OptimizationRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    campaign = await db.get(Campaign, payload.campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    opt = await campaign_optimizer.optimize(
        campaign_goal=campaign.campaign_goal,
        target_audience=campaign.target_audience,
        platform_history=await campaign_optimizer.platform_history(db, campaign.id),
        budget=payload.budget if payload.budget is not None else campaign.budget,
        # Only platforms that can actually publish (live mode: configured accounts).
        platforms=available_platforms(),
    )

    record = OptimizationResult(
        campaign_id=campaign.id,
        recommended_platform=opt["recommended_platform"],
        recommended_time=opt.get("recommended_time"),
        recommended_budget=opt.get("recommended_budget"),
        confidence=opt.get("confidence", 0),
        reasoning=opt.get("reasoning"),
        platform_scores=opt.get("platform_scores"),
        source_type="RECOMMENDATION",
        algorithm="Thompson Sampling",
        policy_version=opt.get("policy_version"),
        reward_source=opt.get("reward_source", "UNKNOWN"),
        analytics_reference=None,
        reward=None,
        bandit_updated=False,
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)
    # The evidence/exploration details are computed per request and returned alongside the row.
    return {
        **OptimizationRead.model_validate(record).model_dump(),
        **{key: opt.get(key) for key in _LIVE_FIELDS},
    }


_LIVE_FIELDS = ("status", "score_intervals", "win_probabilities", "budget_split", "evidence")


@router.post("/{optimization_id}/reward", response_model=OptimizationRead)
async def sync_optimization_reward(
    optimization_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    """Update Thompson Sampling only from a matching ACTUAL analytics event."""
    record = await db.get(OptimizationResult, optimization_id)
    if not record:
        raise HTTPException(status_code=404, detail="Optimization result not found")
    campaign = await db.get(Campaign, record.campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    await campaign_optimizer.consume_reward(db, campaign, record)
    await db.commit()
    await db.refresh(record)
    return record
