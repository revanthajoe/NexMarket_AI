"""Campaign pipeline execution state: heartbeat, derivation and recovery.

`Campaign.status` (draft/generating/ready/posted/failed) is the business status
other code reads. Whether a pipeline is *actually executing* is a separate fact,
persisted per campaign and written only by the process that owns the run:

* ``pipeline_run_id``      identifies the run; only that run may finish it.
* ``pipeline_owner``       boot id of the owning process (see ``BOOT_ID``).
* ``last_heartbeat_at``    refreshed by an asyncio task on the event loop while
                           the run executes (GPU work runs in executor threads,
                           so the loop keeps beating through multi-minute steps).
* ``current_step``         the step the run is in.

States derived by ``derive_pipeline_state`` (pure, nothing is written):
idle | running | stalled | failed | completed. ``stalled`` is a warning only (no
heartbeat for ``PIPELINE_STALLED_SECONDS``); a later heartbeat makes it running
again. ``failed`` happens only when the run itself ends in error or when
recovery proves the owner is gone. Elapsed time alone never fails a campaign.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import or_, select, update

from app.core.config import settings
from app.core.logging import get_logger
from app.models.models import Campaign, PipelineRunResult, SocialPost

logger = get_logger(__name__)

# Unique per process start: a different value on a row means its owner restarted.
BOOT_ID = uuid.uuid4().hex

IDLE, RUNNING, STALLED, FAILED, COMPLETED = "idle", "running", "stalled", "failed", "completed"
INTERRUPTED_REASON = "interrupted by a server restart"


def _now() -> datetime:
    return datetime.utcnow()


def derive_pipeline_state(
    *,
    status: Optional[str],
    pipeline_state: Optional[str],
    started_at: Optional[datetime],
    last_heartbeat_at: Optional[datetime],
    now: datetime,
    stalled_seconds: float,
) -> str:
    """Single source of truth for the state shown to users and pollers."""
    if pipeline_state == "running":
        beat = last_heartbeat_at or started_at
        if beat is None or (now - beat).total_seconds() > stalled_seconds:
            return STALLED
        return RUNNING
    if pipeline_state == "failed":
        return FAILED
    if pipeline_state == "completed":
        return COMPLETED
    # No run recorded (never ran, or predates heartbeats): fall back to status.
    if status == "generating":
        return STALLED  # liveness unknown; recovery decides, never a poll
    if status == "failed":
        return FAILED
    if status in ("ready", "posted"):
        return COMPLETED
    return IDLE


def describe_pipeline(campaign: Any, now: Optional[datetime] = None) -> dict:
    """Read-only snapshot for the status endpoint."""
    now = now or _now()
    stalled_seconds = settings.PIPELINE_STALLED_SECONDS
    state = derive_pipeline_state(
        status=campaign.status,
        pipeline_state=campaign.pipeline_state,
        started_at=campaign.pipeline_started_at,
        last_heartbeat_at=campaign.last_heartbeat_at,
        now=now,
        stalled_seconds=stalled_seconds,
    )
    beat = campaign.last_heartbeat_at
    started = campaign.pipeline_started_at
    end = campaign.pipeline_finished_at or now
    return {
        "run_id": campaign.pipeline_run_id,
        "pipeline_state": state,
        "current_step": campaign.current_step if state in (RUNNING, STALLED) else None,
        "last_heartbeat_at": beat.isoformat() if beat else None,
        "seconds_since_heartbeat": round((now - beat).total_seconds()) if beat else None,
        "started_at": started.isoformat() if started else None,
        "finished_at": campaign.pipeline_finished_at.isoformat() if campaign.pipeline_finished_at else None,
        "elapsed_seconds": round((end - started).total_seconds()) if started else None,
        "failure_reason": campaign.failure_reason if state == FAILED else None,
        "stalled_after_seconds": stalled_seconds,
    }


async def pipeline_snapshot(db, campaign: Campaign) -> dict:
    posts = (await db.execute(select(SocialPost.platform, SocialPost.status, SocialPost.is_mock).where(
        SocialPost.campaign_id == campaign.id,
    ))).all()
    return {
        "campaign_id": campaign.id,
        "status": campaign.status,
        **describe_pipeline(campaign),
        "posts": [{"platform": platform, "status": status, "is_mock": is_mock} for platform, status, is_mock in posts],
    }


async def _archive_run(db, campaign: Campaign) -> None:
    if campaign.pipeline_run_id:
        db.add(PipelineRunResult(
            id=campaign.pipeline_run_id, campaign_id=campaign.id,
            snapshot=await pipeline_snapshot(db, campaign),
        ))


async def claim_run(campaign_id: str) -> Optional[str]:
    """Atomically become the run for this campaign; None if one is already alive."""
    from datetime import timedelta

    from app.db.session import AsyncSessionLocal

    now = _now()
    cutoff = now - timedelta(seconds=settings.PIPELINE_STALLED_SECONDS)
    run_id = uuid.uuid4().hex
    alive = (Campaign.pipeline_state == "running") & (Campaign.last_heartbeat_at >= cutoff)
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(Campaign)
            .where(Campaign.id == campaign_id)
            .where(or_(Campaign.pipeline_state.is_(None), ~alive, Campaign.last_heartbeat_at.is_(None)))
            .values(
                pipeline_run_id=run_id,
                pipeline_owner=BOOT_ID,
                pipeline_state="running",
                pipeline_started_at=now,
                last_heartbeat_at=now,
                current_step="queued",
                pipeline_finished_at=None,
                failure_reason=None,
            )
        )
        await db.commit()
    return run_id if result.rowcount else None


async def start_claimed_run(campaign_id: str, run_id: str) -> bool:
    """Start a queued run once, whether n8n responds or the local fallback takes over."""
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        result = await db.execute(update(Campaign).where(
            Campaign.id == campaign_id,
            Campaign.pipeline_run_id == run_id,
            Campaign.pipeline_state == RUNNING,
            Campaign.current_step == "queued",
        ).values(pipeline_owner=BOOT_ID, last_heartbeat_at=_now(), current_step="starting"))
        await db.commit()
        return bool(result.rowcount)


async def finish_run(
    campaign_id: str,
    run_id: str,
    state: str,
    *,
    reason: Optional[str] = None,
    final_status: Optional[str] = None,
    only_if_status_in: Optional[tuple] = None,
) -> bool:
    """End a run. Only the run that still owns the campaign may do so.

    Returns False (and writes nothing) when recovery or a newer run took over,
    so a late finisher can never resurrect a campaign declared failed.
    `final_status` updates Campaign.status; with `only_if_status_in` it is
    applied only while the current status is one of those values.
    """
    from app.db.session import AsyncSessionLocal

    now = _now()
    values: dict = {
        "pipeline_state": state,
        "pipeline_finished_at": now,
        "last_heartbeat_at": now,
        "current_step": None,
        "failure_reason": (reason or None) and reason[:500],
    }
    async with AsyncSessionLocal() as db:
        where = [
            Campaign.id == campaign_id,
            Campaign.pipeline_run_id == run_id,
            Campaign.pipeline_state == "running",
        ]
        if final_status is not None:
            if only_if_status_in is None:
                values["status"] = final_status
            else:
                # Status change guarded in the same atomic UPDATE.
                from sqlalchemy import case

                values["status"] = case(
                    (Campaign.status.in_(only_if_status_in), final_status), else_=Campaign.status
                )
        result = await db.execute(update(Campaign).where(*where).values(**values))
        if result.rowcount:
            campaign = await db.get(Campaign, campaign_id, populate_existing=True)
            await _archive_run(db, campaign)
        await db.commit()
    return bool(result.rowcount)


class PipelineHeartbeat:
    """Async context manager: beats while the block runs, always stops after."""

    def __init__(self, campaign_id: str, run_id: str, interval: Optional[float] = None):
        self.campaign_id = campaign_id
        self.run_id = run_id
        self.interval = interval if interval is not None else settings.PIPELINE_HEARTBEAT_INTERVAL_SECONDS
        self.step: Optional[str] = "starting"
        self.superseded = False
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    async def beat(self) -> None:
        """One heartbeat write; never raises (a failed beat must not kill a run)."""
        from app.db.session import AsyncSessionLocal

        try:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    update(Campaign)
                    .where(Campaign.id == self.campaign_id)
                    .where(Campaign.pipeline_run_id == self.run_id)
                    .where(Campaign.pipeline_state == "running")
                    .values(last_heartbeat_at=_now(), current_step=self.step)
                )
                await db.commit()
            if not result.rowcount and not self.superseded:
                self.superseded = True
                logger.warning(
                    "pipeline_heartbeat_superseded", campaign_id=self.campaign_id, run_id=self.run_id
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("pipeline_heartbeat_failed", campaign_id=self.campaign_id, error=str(exc))

    async def set_step(self, step: str) -> None:
        self.step = step
        await self.beat()

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
            except TimeoutError:
                await self.beat()

    async def __aenter__(self) -> "PipelineHeartbeat":
        await self.beat()
        self._task = asyncio.create_task(self._loop(), name=f"pipeline-heartbeat-{self.campaign_id}")
        return self

    async def __aexit__(self, *exc_info) -> None:
        task, self._task = self._task, None
        if task is not None:
            # Let a beat finish its database transaction before closing the loop.
            self._stop.set()
            await task


async def recover_orphaned_pipelines(db, *, now: Optional[datetime] = None, boot_id: Optional[str] = None) -> int:
    """Declare unrecoverable runs failed; never touch a run with a live owner.

    A run is orphaned when its owner is a different process (boot id) AND it has
    not beaten for PIPELINE_RECOVERY_SECONDS, or it is a legacy `generating`
    row with no run recorded at all. Runs owned by this process are skipped (a
    missed beat there is only "stalled"). Each fail is one atomic UPDATE guarded
    on the run id, so concurrent sweeps in several processes are safe.
    """
    from datetime import timedelta

    now = now or _now()
    boot_id = boot_id or BOOT_ID
    cutoff = now - timedelta(seconds=settings.PIPELINE_RECOVERY_SECONDS)
    rows = (await db.execute(
        select(Campaign).where(
            or_(
                Campaign.pipeline_state == "running",
                (Campaign.status == "generating") & Campaign.pipeline_run_id.is_(None),
            )
        )
    )).scalars().all()
    recovered = 0
    for c in rows:
        if c.pipeline_run_id is None:
            orphan = True
        else:
            beat = c.last_heartbeat_at or c.pipeline_started_at
            orphan = c.pipeline_owner != boot_id and (beat is None or beat < cutoff)
        if not orphan:
            continue
        guard = (
            Campaign.pipeline_run_id.is_(None)
            if c.pipeline_run_id is None
            else (Campaign.pipeline_run_id == c.pipeline_run_id) & (Campaign.pipeline_state == "running")
        )
        from sqlalchemy import case

        result = await db.execute(
            update(Campaign)
            .where(Campaign.id == c.id)
            .where(guard)
            .values(
                pipeline_state="failed",
                pipeline_finished_at=now,
                failure_reason=INTERRUPTED_REASON,
                current_step=None,
                status=case((Campaign.status == "generating", "failed"), else_=Campaign.status),
            )
        )
        if result.rowcount:
            recovered += 1
            await db.refresh(c)
            await _archive_run(db, c)
            logger.warning("pipeline_recovered_failed", campaign_id=c.id, run_id=c.pipeline_run_id)
    await db.commit()
    return recovered


async def recovery_loop() -> None:
    """Periodic sweep so a crashed API process is noticed without a restart."""
    from app.db.session import AsyncSessionLocal

    while True:
        await asyncio.sleep(settings.PIPELINE_RECOVERY_INTERVAL_SECONDS)
        try:
            async with AsyncSessionLocal() as db:
                await recover_orphaned_pipelines(db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("pipeline_recovery_failed", error=str(exc))
