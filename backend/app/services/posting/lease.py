"""Database-backed lease: at most one process owns a named singleton job.

Used so exactly one process polls Telegram `getUpdates`, whether the loops run
inside the API (WORKER_IN_PROCESS=true), in `python -m app.worker`, or both by
mistake, on one machine or several containers sharing the database.

Timestamps are naive UTC computed in Python, so owners only need roughly
synchronised clocks relative to the TTL (60s by default).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import WorkerLease


async def acquire_or_renew(
    db: AsyncSession,
    name: str,
    owner_id: str,
    ttl_seconds: int,
    now: Optional[datetime] = None,
) -> bool:
    """Take the lease if it is free, expired or already ours. True if we hold it."""
    now = now or datetime.utcnow()
    expires_at = now + timedelta(seconds=ttl_seconds)

    # One atomic statement: renew our own lease or take over an expired one.
    taken = await db.execute(
        update(WorkerLease)
        .where(WorkerLease.name == name)
        .where(or_(WorkerLease.owner_id == owner_id, WorkerLease.expires_at < now))
        .values(owner_id=owner_id, expires_at=expires_at)
    )
    if taken.rowcount == 1:
        await db.commit()
        return True

    exists = (await db.execute(select(WorkerLease.name).where(WorkerLease.name == name))).first()
    if exists is not None:
        await db.commit()
        return False  # held by someone else and still valid

    try:
        db.add(WorkerLease(name=name, owner_id=owner_id, expires_at=expires_at))
        await db.commit()
        return True
    except IntegrityError:
        # Two processes inserted at once; the loser does not hold the lease.
        await db.rollback()
        return False


async def release(db: AsyncSession, name: str, owner_id: str) -> None:
    """Give the lease up (only if we still own it) so another process can take over now."""
    await db.execute(
        delete(WorkerLease).where(WorkerLease.name == name).where(WorkerLease.owner_id == owner_id)
    )
    await db.commit()


async def current_owner(db: AsyncSession, name: str, now: Optional[datetime] = None) -> Optional[str]:
    now = now or datetime.utcnow()
    row = (
        await db.execute(
            select(WorkerLease.owner_id)
            .where(WorkerLease.name == name)
            .where(WorkerLease.expires_at >= now)
        )
    ).first()
    return row[0] if row else None
