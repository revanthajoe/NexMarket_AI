"""Social posting endpoints — publish + schedule + status."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select, text as sql_text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import get_db
from app.models.models import Campaign, CreativeApproval, SocialPost
from app.services.posting.adapters import redact_credentials
from app.schemas.schemas import CampaignPublishRequest, CreativeApprovalRequest, PostRequest, PostStatusRead
from app.services.posting.posting_service import (
    SUPPORTED_PLATFORMS,
    UNCONFIRMED_NOTE,
    is_delivery_unconfirmed,
    live_publishing_blocked,
    resolve_post_image,
    resolve_post_text,
    select_post_creative,
    social_posting_service,
)
from app.core.security import (
    require_app_api_key,
    require_app_or_n8n_access,
    require_n8n_access,
    require_telegram_webhook_secret,
)

router = APIRouter(prefix="/posting", tags=["Social Posting"])
logger = get_logger(__name__)


async def _run_publish(post_id: str, text: str, image_url: str | None) -> None:
    """Background publish that can never leave a row stuck in "posting".

    Uses its own session. A vanished row is logged and skipped; any exception
    marks the row failed (with credentials redacted) so it stays retryable.
    """
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as bg_db:
            sp = await bg_db.get(SocialPost, post_id)
            if sp is None:
                logger.warning("background_publish_post_missing", post_id=post_id)
                return
            await social_posting_service.publish(bg_db, sp, text, image_url)
            await bg_db.commit()
    except Exception as exc:
        error = redact_credentials(str(exc))
        logger.error("background_publish_failed", post_id=post_id, error=error)
        try:
            async with AsyncSessionLocal() as err_db:
                sp = await err_db.get(SocialPost, post_id)
                if sp is not None and sp.status != "posted":
                    sp.status = "failed"
                    sp.error_message = error
                    await err_db.commit()
        except Exception as inner:
            logger.error(
                "background_publish_mark_failed_error",
                post_id=post_id,
                error=redact_credentials(str(inner)),
            )


def _require_live_gate_open() -> None:
    """Server-side live gate: refuse before any row or background task is created."""
    blocked = live_publishing_blocked()
    if blocked:
        raise HTTPException(status_code=403, detail=blocked)


@router.post("/publish", response_model=PostStatusRead)
async def publish_post(
    payload: PostRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    _require_live_gate_open()
    # Serialize concurrent publishes of the same campaign so the dedupe lookup
    # below cannot race. SQLite has no row locks, but this UPDATE opens a write
    # transaction that holds the (single) write lock until commit, which has the
    # same effect there; other dialects use SELECT ... FOR UPDATE.
    if db.get_bind().dialect.name == "sqlite":
        lock_result = await db.execute(
            sql_text("UPDATE campaigns SET id = id WHERE id = :campaign_id"),
            {"campaign_id": payload.campaign_id},
        )
        campaign = (
            await db.get(Campaign, payload.campaign_id)
            if lock_result.rowcount else None
        )
    else:
        campaign = (
            await db.execute(
                select(Campaign)
                .where(Campaign.id == payload.campaign_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    try:
        ad, poster = await select_post_creative(
            db, campaign.id, payload.platform, payload.ad_copy_id, payload.poster_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = payload.model_copy(update={"ad_copy_id": ad.id if ad else None, "poster_id": poster.id if poster else None})

    existing = (
        await db.execute(
            select(SocialPost)
            .where(SocialPost.campaign_id == payload.campaign_id)
            .where(SocialPost.platform == payload.platform)
            .where(SocialPost.ad_copy_id == payload.ad_copy_id)
            .where(SocialPost.poster_id == payload.poster_id)
            .where(SocialPost.scheduled_at == payload.scheduled_at)
            .order_by(SocialPost.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        # An unconfirmed post may already be live on the platform: never re-send
        # it from a duplicate publish request. Retry it explicitly instead
        # (POST /posting/retry/{id}?acknowledge_duplicate_risk=true).
        if existing.status in ("failed", "pending") and not is_delivery_unconfirmed(existing):
            text = await _resolve_text(db, payload)
            image_url = await _resolve_image(db, payload)
            existing.status = "posting"
            await db.commit()
            await db.refresh(existing)
            background_tasks.add_task(_run_publish, existing.id, text, image_url)
        return existing

    # Build the social post record
    social_post = SocialPost(
        campaign_id=payload.campaign_id,
        platform=payload.platform,
        ad_copy_id=payload.ad_copy_id,
        poster_id=payload.poster_id,
        scheduled_at=payload.scheduled_at,
        status="pending",
    )
    db.add(social_post)
    await db.flush()
    await db.refresh(social_post)

    # Resolve text + image
    text = await _resolve_text(db, payload)
    image_url = await _resolve_image(db, payload)

    if payload.scheduled_at and payload.scheduled_at > datetime.utcnow():
        # Schedule: mark as scheduled, worker picks it up
        await social_posting_service.schedule(db, social_post)
    else:
        # Mark "posting" BEFORE committing. Assigning it after the commit (as
        # this did originally) leaves the attribute dirty on this request's
        # session, and get_db()'s post-yield commit then flushes it — reverting
        # the background task's "posted" if the task got there first. Verified:
        # rows sat at `posting` with a populated platform_post_id, i.e.
        # published but permanently reported as in-flight, which also meant the
        # retry endpoint saw them as unfinished.
        social_post.status = "posting"

        # Commit now so the row is visible to the background task's own DB
        # session — BackgroundTasks can run before get_db()'s post-yield
        # commit, otherwise bg_db.get(SocialPost, ...) races and returns None.
        await db.commit()
        await db.refresh(social_post)

        # Post immediately in background (non-blocking response)
        background_tasks.add_task(_run_publish, social_post.id, text, image_url)

    return social_post


@router.post("/campaign/{campaign_id}/publish", response_model=List[PostStatusRead])
async def publish_campaign_to_platforms(
    campaign_id: str,
    payload: CampaignPublishRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    """
    Publish one campaign to several platforms in a single call.

    Each platform gets its own `SocialPost` row and is published independently,
    so one platform failing cannot fail the others — Instagram can end up
    `failed` while Telegram and Facebook are `posted`. That independence is a
    property of the per-row model and the per-task publish below, not of any
    aggregate status, which is why no combined status is returned.
    """
    _require_live_gate_open()
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")

    unknown = [p for p in payload.platforms if p not in SUPPORTED_PLATFORMS]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unsupported platform(s): {', '.join(unknown)}. "
                f"Supported: {', '.join(SUPPORTED_PLATFORMS)}"
            ),
        )

    try:
        posts, claimed = await social_posting_service.claim_posts_for_platforms(
            db, campaign_id, payload.platforms, payload.ad_copy_id, payload.poster_id, payload.scheduled_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    post_ids = [sp.id for sp in claimed]

    async def publish_all():
        from app.db.session import AsyncSessionLocal
        async with AsyncSessionLocal() as bg_db:
            sps = []
            for pid in post_ids:
                sp = await bg_db.get(SocialPost, pid)
                if sp is not None:
                    sps.append(sp)
            await social_posting_service.publish_platforms(bg_db, sps)

    if post_ids:
        background_tasks.add_task(publish_all)
    return posts


@router.post("/campaign/{campaign_id}/approve")
async def approve_creative(
    campaign_id: str,
    payload: CreativeApprovalRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    if not await social_posting_service._lock_campaign(db, campaign_id):
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign = await db.get(Campaign, campaign_id)
    try:
        ad, poster = await select_post_creative(db, campaign_id, payload.platform, payload.ad_copy_id, payload.poster_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if ad.fallback or ad.platform != payload.platform or poster.provider == "mock":
        raise HTTPException(status_code=422, detail="Select a generated poster and non-fallback copy for this platform")
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    stmt = insert(CreativeApproval).values(platform=payload.platform, poster_id=poster.id, ad_copy_id=ad.id)
    await db.execute(stmt.on_conflict_do_nothing(index_elements=["platform", "poster_id", "ad_copy_id"]))

    scheduled = []
    if campaign.post_schedule and campaign.post_schedule > datetime.utcnow():
        await db.execute(update(SocialPost).where(
            SocialPost.campaign_id == campaign.id,
            SocialPost.platform == payload.platform,
            SocialPost.requires_approval.is_(True),
            SocialPost.status == "scheduled",
            SocialPost.scheduled_at == campaign.post_schedule,
            (SocialPost.poster_id.is_distinct_from(poster.id) | SocialPost.ad_copy_id.is_distinct_from(ad.id)),
        ).values(status="cancelled"))
        rows, _ = await social_posting_service.claim_posts_for_platforms(
            db, campaign.id, [payload.platform], ad.id, poster.id, campaign.post_schedule,
            requires_approval=True,
        )
        scheduled = [row.id for row in rows if row.status == "scheduled"]
    else:
        await db.commit()
    return {"approved": True, "scheduled_post_ids": scheduled}


@router.get("/campaign/{campaign_id}", response_model=List[PostStatusRead], dependencies=[Depends(require_app_or_n8n_access)])
async def get_posts_for_campaign(campaign_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(SocialPost)
        .where(SocialPost.campaign_id == campaign_id)
        .order_by(SocialPost.created_at.desc())
    )
    return result.scalars().all()


@router.get("/{post_id}", response_model=PostStatusRead, dependencies=[Depends(require_app_or_n8n_access)])
async def get_post_status(post_id: str, db: AsyncSession = Depends(get_db)):
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


@router.post("/retry/{post_id}", response_model=PostStatusRead)
async def retry_post(
    post_id: str,
    background_tasks: BackgroundTasks,
    acknowledge_duplicate_risk: bool = False,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_api_key),
):
    _require_live_gate_open()
    post = await db.get(SocialPost, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.status not in ("failed", "pending"):
        raise HTTPException(status_code=400, detail=f"Cannot retry post in status '{post.status}'")
    if is_delivery_unconfirmed(post) and not acknowledge_duplicate_risk:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{UNCONFIRMED_NOTE} To retry anyway, repeat the request with "
                "acknowledge_duplicate_risk=true."
            ),
        )

    # Re-resolve the real content. This used to build "[Retry] " plus
    # response_payload["text"] — nothing ever wrote that key, so every retry
    # re-posted the literal placeholder string instead of the campaign copy,
    # and it passed no image_url so the poster was silently dropped.
    text = await resolve_post_text(db, post.campaign_id, post.ad_copy_id, post.platform)
    image_url = await resolve_post_image(db, post.poster_id, post.campaign_id)

    # Set the status and COMMIT before scheduling the task, exactly as
    # publish_post() does above. Assigning it after add_task() leaves the
    # attribute dirty on this request's session, so get_db()'s post-yield
    # commit flushes "posting" over the background task's "posted" — the row
    # ends up published but permanently reported as in-flight.
    # Atomic claim: of several concurrent retries only one flips failed/pending -> posting; the
    # others see rowcount 0 and must not send.
    claim = await db.execute(
        update(SocialPost)
        .where(SocialPost.id == post_id)
        .where(SocialPost.status.in_(("failed", "pending")))
        .values(status="posting", retry_count=0)
    )
    if claim.rowcount != 1:
        await db.rollback()
        raise HTTPException(status_code=409, detail="This post is already being sent or has been sent.")
    await db.commit()
    await db.refresh(post)

    background_tasks.add_task(_run_publish, post_id, text, image_url)
    return post


@router.get("/health/live-gate", dependencies=[Depends(require_app_or_n8n_access)])
async def live_gate_status():
    """Whether real publishing is allowed on this server (the server-side gate, not a UI setting)."""
    return {
        "social_mode": settings.SOCIAL_MODE,
        "live_publishing_enabled": settings.LIVE_PUBLISHING_ENABLED,
        "auto_publish_live": settings.AUTO_PUBLISH_LIVE,
        "publishing_blocked": live_publishing_blocked(),
    }


@router.get("/health/platforms", dependencies=[Depends(require_app_or_n8n_access)])
async def platform_health():
    """Boolean-per-platform view, kept for existing callers."""
    return await social_posting_service.health_check_all()


@router.get("/integrations/status", dependencies=[Depends(require_app_or_n8n_access)])
async def integrations_status():
    """Full integration state per platform: configured / healthy / live-or-mock."""
    return await social_posting_service.platform_status()


@router.post("/metrics/sync/{campaign_id}")
async def sync_campaign_metrics(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_app_or_n8n_access),
):
    """Pull engagement back from each platform into AnalyticsEvent rows."""
    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return await social_posting_service.sync_campaign_metrics(db, campaign_id)


@router.post("/telegram/webhook")
async def telegram_webhook(
    data: Dict[str, Any],
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_telegram_webhook_secret),
):
    """Receive Telegram Bot API updates for post metrics and replies."""
    return await social_posting_service.ingest_telegram_update(db, data)


@router.post("/scheduled/run")
async def run_scheduled_posts(
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_n8n_access),
):
    """Publish every scheduled post that is now due (called by n8n or the worker)."""
    count = await social_posting_service.publish_scheduled_due(db)
    return {"status": "ok", "published": count}


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _resolve_text(db: AsyncSession, payload: PostRequest) -> str:
    return await resolve_post_text(db, payload.campaign_id, payload.ad_copy_id, payload.platform)


async def _resolve_image(db: AsyncSession, payload: PostRequest):
    return await resolve_post_image(db, payload.poster_id, payload.campaign_id)
