"""Lead scoring endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ai.gpu_guard import GpuBusyError
from app.db.session import get_db
from app.core.security import require_app_api_key, require_app_or_n8n_access
from app.models.models import Campaign, LeadScore
from datetime import datetime

from app.schemas.schemas import LeadOutcomeRequest, LeadScoreRead, LeadScoreRequest
from app.services.ai.lead_prediction import lead_prediction_service
from app.services.model_metadata import active_model_version_id

router = APIRouter(prefix="/leads", tags=["Lead Scoring"])


@router.post("/predict", response_model=LeadScoreRead)
async def predict_lead(
    payload: LeadScoreRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    campaign = await db.get(Campaign, payload.campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    try:
        result = await lead_prediction_service.predict(**payload.model_dump())
    except GpuBusyError:
        raise  # 503 + Retry-After via the global handler (a RuntimeError subclass, so it must come first)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    model_version_id = None
    if result.get("source_type") == "PREDICTED":
        model_version_id = await active_model_version_id(db, "xgboost")

    record = LeadScore(
        campaign_id=payload.campaign_id,
        lead_identifier=payload.lead_identifier,
        score=result["score"],
        purchase_probability=result["purchase_probability"],
        category=result["category"],
        feature_importance=result["feature_importance"],
        input_features=payload.model_dump(),
        source_type=result.get("source_type", "UNKNOWN"),
        source_system=result.get("source_system"),
        model_name=result.get("model_name"),
        model_version=result.get("model_version"),
        is_fallback=result.get("is_fallback"),
        model_version_id=model_version_id,
    )
    db.add(record)
    await db.flush()
    return {**result, "id": record.id, "validated_on_real_data": False}


@router.post("/{lead_id}/outcome", response_model=LeadScoreRead)
async def record_lead_outcome(
    lead_id: str,
    payload: LeadOutcomeRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    """Record whether the lead actually converted: the ACTUAL label future retraining uses."""
    lead = await db.get(LeadScore, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    lead.converted = payload.converted
    lead.outcome_recorded_at = datetime.utcnow()
    await db.flush()
    await db.refresh(lead)
    return lead


@router.get("/training-records", dependencies=[Depends(require_app_or_n8n_access)])
async def lead_training_records(db: AsyncSession = Depends(get_db)):
    """Leads with a recorded real outcome, in the shape `eligible_training_records` accepts."""
    from sqlalchemy import select

    from ai.lead.xgboost_service import eligible_training_records

    rows = (await db.scalars(select(LeadScore).where(
        LeadScore.converted.is_not(None), LeadScore.lead_identifier != "manual-lead",
    ).order_by(LeadScore.outcome_recorded_at.desc(), LeadScore.created_at.desc()))).all()
    records = {}
    for row in rows:
        if row.input_features:
            records.setdefault((row.campaign_id, row.lead_identifier), {
                **row.input_features, "converted": row.converted, "source_type": "ACTUAL",
            })
    eligible = eligible_training_records(list(records.values()))
    return {"count": len(eligible), "records": eligible, "minimum_recommended": 500}


@router.get("/campaign/{campaign_id}", dependencies=[Depends(require_app_or_n8n_access)])
async def get_campaign_leads(campaign_id: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select
    result = await db.execute(
        select(LeadScore)
        .where(LeadScore.campaign_id == campaign_id)
        .order_by(LeadScore.created_at.desc())
    )
    leads = result.scalars().all()
    return {
        "leads": leads,
        "total": len(leads),
        "hot": sum(1 for l in leads if l.category == "hot"),
        "warm": sum(1 for l in leads if l.category == "warm"),
        "cold": sum(1 for l in leads if l.category == "cold"),
    }
