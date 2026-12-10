"""Campaign CRUD endpoints."""
from __future__ import annotations

from typing import List, Literal
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.core.security import require_app_api_key, require_app_or_n8n_access
from app.models.models import Campaign, SocialPost
from app.schemas.schemas import CampaignCreate, CampaignPage, CampaignRead, CampaignSummary, CampaignUpdate

router = APIRouter(prefix="/campaigns", tags=["Campaigns"])


@router.post("/", response_model=CampaignRead, status_code=status.HTTP_201_CREATED)
async def create_campaign(
    payload: CampaignCreate,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    _check_schedule(payload.post_schedule)
    campaign = Campaign(**payload.model_dump())
    db.add(campaign)
    await db.flush()
    await db.refresh(campaign)
    return campaign


@router.get("/", response_model=List[CampaignSummary], dependencies=[Depends(require_app_or_n8n_access)])
async def list_campaigns(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Campaign).order_by(Campaign.created_at.desc()).limit(100)
    )
    return result.scalars().all()


@router.get("/page", response_model=CampaignPage, dependencies=[Depends(require_app_or_n8n_access)])
async def get_campaign_page(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    items = (await db.scalars(select(Campaign).order_by(
        Campaign.created_at.desc(), Campaign.id.desc(),
    ).offset(offset).limit(limit))).all()
    total = await db.scalar(select(func.count()).select_from(Campaign))
    return CampaignPage(items=[CampaignSummary.model_validate(item) for item in items], total=total or 0)


def _check_schedule(value):
    if value is not None and value <= datetime.utcnow():
        raise HTTPException(status_code=422, detail="Campaign schedule must be in the future")


@router.get("/{campaign_id}", response_model=CampaignRead, dependencies=[Depends(require_app_or_n8n_access)])
async def get_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


@router.patch("/{campaign_id}", response_model=CampaignRead)
async def edit_campaign(
    campaign_id: str,
    payload: CampaignUpdate,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    from app.services.posting.posting_service import social_posting_service

    if not await social_posting_service._lock_campaign(db, campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign = await db.get(Campaign, campaign_id)
    values = payload.model_dump(exclude_unset=True)
    if "post_schedule" in values and values["post_schedule"] != campaign.post_schedule:
        schedule = values["post_schedule"]
        _check_schedule(schedule)
        changes = {"status": "cancelled"} if schedule is None else {"scheduled_at": schedule}
        await db.execute(update(SocialPost).where(
            SocialPost.campaign_id == campaign_id,
            SocialPost.requires_approval.is_(True),
            SocialPost.status == "scheduled",
            SocialPost.scheduled_at == campaign.post_schedule,
        ).values(**changes))
    for field, value in values.items():
        setattr(campaign, field, value)
    await db.flush()
    await db.refresh(campaign)
    return campaign


@router.patch("/{campaign_id}/status")
async def update_status(
    campaign_id: str,
    status_val: Literal["draft", "generating", "ready", "posted", "archived", "failed"],
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign.status = status_val
    return {"id": campaign_id, "status": status_val}


@router.delete("/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    await db.delete(campaign)
