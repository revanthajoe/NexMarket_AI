"""
Background posting worker.

Two loops, both started from the app lifespan:

  * scheduler     — publishes `scheduled` posts once `scheduled_at` has passed.
                    Without this nothing ever picked those rows up again.
  * metrics sync  — pulls engagement back from each platform into
                    AnalyticsEvent rows, so the analytics tab reflects what
                    actually happened rather than only what was ingested by hand.

Both are best-effort: an exception in one cycle is logged and the loop keeps
running, because a transient platform outage must not kill the worker.
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import get_logger
from app.models.models import SocialPost
from app.services.posting.adapters import TelegramAdapter, redact_credentials
from app.services.posting.posting_service import social_posting_service

logger = get_logger(__name__)


async def _scheduler_loop() -> None:
    from app.db.session import AsyncSessionLocal

    while True:
        await asyncio.sleep(settings.SCHEDULER_INTERVAL_SECONDS)
        try:
            async with AsyncSessionLocal() as db:
                published = await social_posting_service.publish_scheduled_due(db)
                if published:
                    logger.info("scheduler_cycle", published=published)
        except Exception as exc:
            logger.error("scheduler_cycle_failed", error=redact_credentials(str(exc)))


async def _metrics_loop() -> None:
    from app.db.session import AsyncSessionLocal

    while True:
        await asyncio.sleep(settings.METRICS_SYNC_INTERVAL_SECONDS)
        try:
            async with AsyncSessionLocal() as db:
                campaign_ids = (
                    await db.execute(
                        select(SocialPost.campaign_id)
                        .where(SocialPost.status == "posted")
                        .distinct()
                    )
                ).scalars().all()

                for campaign_id in campaign_ids:
                    await social_posting_service.sync_campaign_metrics(db, campaign_id)

                if campaign_ids:
                    logger.info("metrics_cycle", campaigns=len(campaign_ids))
        except Exception as exc:
            logger.error("metrics_cycle_failed", error=redact_credentials(str(exc)))


async def poll_telegram_updates_once(adapter: TelegramAdapter, offset: int | None) -> int | None:
    """Ingest one Telegram long-poll batch and return its next update offset."""
    from app.db.session import AsyncSessionLocal

    updates = await adapter.get_updates(
        offset=offset,
        timeout_seconds=settings.TELEGRAM_POLL_TIMEOUT_SECONDS,
    )
    next_offset = offset
    for update in updates:
        async with AsyncSessionLocal() as db:
            await social_posting_service.ingest_telegram_update(db, update)
        update_id = update.get("update_id")
        if isinstance(update_id, int):
            next_offset = max(next_offset or 0, update_id + 1)
    return next_offset


TELEGRAM_POLLER_LEASE = "telegram-poller"


def _lease_owner_id() -> str:
    import os
    import socket
    import uuid

    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


async def _hold_poll_lease(owner_id: str) -> bool:
    from app.db.session import AsyncSessionLocal
    from app.services.posting.lease import acquire_or_renew

    async with AsyncSessionLocal() as db:
        return await acquire_or_renew(
            db, TELEGRAM_POLLER_LEASE, owner_id, settings.TELEGRAM_LEASE_TTL_SECONDS
        )


async def _release_poll_lease(owner_id: str) -> None:
    from app.db.session import AsyncSessionLocal
    from app.services.posting.lease import release

    try:
        async with AsyncSessionLocal() as db:
            await release(db, TELEGRAM_POLLER_LEASE, owner_id)
    except Exception as exc:
        logger.warning("telegram_poll_lease_release_failed", error=type(exc).__name__)


async def _telegram_updates_loop() -> None:
    """Long-poll Telegram, but only while this process holds the polling lease.

    Telegram allows one getUpdates consumer per bot token (a second one gets 409
    and steals updates). Every process that starts this loop competes for one
    database lease, so in-process and standalone-worker modes can never poll
    together; a process that is not the owner idles and retries.
    """
    adapter = TelegramAdapter(settings.TELEGRAM_BOT_TOKEN, settings.TELEGRAM_CHAT_ID)
    owner_id = _lease_owner_id()
    offset = None
    polling_enabled = False
    announced_wait = False
    try:
        while True:
            try:
                if not await _hold_poll_lease(owner_id):
                    if polling_enabled:
                        logger.warning("telegram_poll_lease_lost")
                    polling_enabled = False  # re-run enable_long_polling when we win it back
                    if not announced_wait:
                        logger.info("telegram_poll_waiting_for_lease", owner=owner_id)
                        announced_wait = True
                    await asyncio.sleep(max(5, settings.TELEGRAM_LEASE_TTL_SECONDS // 3))
                    continue
                announced_wait = False
                if not polling_enabled:
                    await adapter.enable_long_polling()
                    polling_enabled = True
                    logger.info("telegram_long_polling_enabled", owner=owner_id)
                offset = await poll_telegram_updates_once(adapter, offset)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                message = str(exc).lower()
                if "webhook" in message:
                    logger.warning("telegram_poll_blocked_by_webhook")
                else:
                    logger.warning("telegram_update_poll_failed", error=type(exc).__name__)
                await asyncio.sleep(5)
    finally:
        # Free the lease immediately on shutdown instead of making a replacement
        # wait for the TTL. Shielded: this runs while the task is being cancelled.
        await asyncio.shield(_release_poll_lease(owner_id))


def start_worker() -> list[asyncio.Task]:
    """Start both loops. Returns the tasks so the caller can cancel them."""
    if not settings.SCHEDULER_ENABLED:
        logger.info("posting_worker_disabled")
        return []

    tasks = [
        asyncio.create_task(_scheduler_loop(), name="posting-scheduler"),
        asyncio.create_task(_metrics_loop(), name="posting-metrics-sync"),
    ]
    if (
        settings.SOCIAL_MODE == "live"
        and settings.TELEGRAM_BOT_TOKEN
        and settings.TELEGRAM_CHAT_ID
    ):
        tasks.append(asyncio.create_task(_telegram_updates_loop(), name="telegram-updates"))
    logger.info(
        "posting_worker_started",
        scheduler_interval=settings.SCHEDULER_INTERVAL_SECONDS,
        metrics_interval=settings.METRICS_SYNC_INTERVAL_SECONDS,
        telegram_polling=any(task.get_name() == "telegram-updates" for task in tasks),
    )
    return tasks
