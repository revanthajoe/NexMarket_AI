"""Owned redirect with per-post click counts and unknown impressions."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import get_logger
from app.db.session import get_db
from app.models.models import AnalyticsEvent, SocialPost
from app.services.analytics_events import CLICK_SOURCE, event_key

router = APIRouter()
logger = get_logger(__name__)


@router.get("/r/{post_id}", include_in_schema=False)
async def redirect_to_campaign(post_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post or post.status != "posted" or post.is_mock or not post.tracking_destination:
        raise HTTPException(status_code=404, detail="Tracked post not found")
    destination = post.tracking_destination

    purpose = request.headers.get("sec-purpose", request.headers.get("purpose", ""))
    if "prefetch" not in purpose.lower():
        now = datetime.utcnow()
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        stmt = insert(AnalyticsEvent).values(
            event_key=event_key(CLICK_SOURCE, post.id, day.isoformat()),
            campaign_id=post.campaign_id, social_post_id=post.id, platform=post.platform,
            event_date=day, clicks=1, source_type="ACTUAL", source_system=CLICK_SOURCE,
            source_reference=post.id, synced_at=now,
        )
        try:
            await db.execute(stmt.on_conflict_do_update(index_elements=[AnalyticsEvent.event_key], set_={
                "clicks": func.coalesce(AnalyticsEvent.clicks, 0) + 1,
                "synced_at": now,
            }))
            await db.commit()
        except SQLAlchemyError:
            await db.rollback()
            logger.warning("tracked_click_write_failed", post_id=post_id)
    return RedirectResponse(destination, status_code=302, headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
    })
