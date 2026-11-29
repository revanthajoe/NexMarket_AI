"""Persistent failed-login counters and lockout for the owner login.

Replaces an in-memory map in the frontend that was per-instance, lost on restart
and keyed on a client-controlled header. Counters live in the shared database,
so every frontend instance sees the same lock.

Keys (validated, bounded so an attacker cannot create unbounded rows):
  acct:<hash>   the configured owner account (hash of the lower-cased username)
  acct:other    every other username, pooled into one key
  ip:<addr>     a client address taken from a TRUSTED proxy hop (optional)
  global        a ceiling across all attempts, bounding distributed guessing

Trade-off, deliberate: an account lock means someone who keeps failing the
owner's login can lock the owner out for LOCK_SECONDS at a time. The lock is
short, expires by itself, and a successful login is impossible while it holds.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import case, delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import LoginAttempt

MAX_FAILURES = 8            # per account / per client address
GLOBAL_MAX_FAILURES = 60    # across everything
WINDOW_SECONDS = 15 * 60    # failures older than this stop counting
LOCK_SECONDS = 5 * 60
PRUNE_AFTER = timedelta(hours=24)

KEY_PATTERN = re.compile(r"^(acct:[0-9a-f]{16,64}|acct:other|ip:[0-9a-fA-F:.]{2,45}|global)$")


def valid_key(key: str) -> bool:
    return bool(KEY_PATTERN.match(key))


def _limit_for(key: str) -> int:
    return GLOBAL_MAX_FAILURES if key == "global" else MAX_FAILURES


async def check(db: AsyncSession, keys: list[str], now: Optional[datetime] = None) -> tuple[bool, int]:
    """(locked, retry_after_seconds) if any of `keys` is currently locked."""
    now = now or datetime.utcnow()
    rows = (
        await db.execute(select(LoginAttempt.locked_until).where(LoginAttempt.key.in_(keys)))
    ).scalars().all()
    latest = max((r for r in rows if r is not None and r > now), default=None)
    if latest is None:
        return False, 0
    return True, max(1, math.ceil((latest - now).total_seconds()))


async def record_failure(
    db: AsyncSession, keys: list[str], now: Optional[datetime] = None
) -> tuple[bool, int]:
    """Count one failed attempt against each key; lock keys that hit their limit."""
    now = now or datetime.utcnow()
    cutoff = now - timedelta(seconds=WINDOW_SECONDS)

    for key in keys:
        statement = (
            update(LoginAttempt)
            .where(LoginAttempt.key == key)
            .values(
                failures=case((LoginAttempt.window_started_at < cutoff, 1), else_=LoginAttempt.failures + 1),
                window_started_at=case(
                    (LoginAttempt.window_started_at < cutoff, now), else_=LoginAttempt.window_started_at
                ),
            )
        )
        if (await db.execute(statement)).rowcount == 0:
            try:
                db.add(LoginAttempt(key=key, failures=1, window_started_at=now))
                await db.flush()
            except IntegrityError:
                # Another instance created the row first: count against theirs.
                await db.rollback()
                await db.execute(statement)

        await db.execute(
            update(LoginAttempt)
            .where(LoginAttempt.key == key)
            .where(LoginAttempt.failures >= _limit_for(key))
            .values(locked_until=now + timedelta(seconds=LOCK_SECONDS), failures=0, window_started_at=now)
        )

    # Housekeeping: drop idle rows so the table cannot grow without bound.
    await db.execute(
        delete(LoginAttempt)
        .where(LoginAttempt.window_started_at < now - PRUNE_AFTER)
        .where((LoginAttempt.locked_until.is_(None)) | (LoginAttempt.locked_until < now))
    )
    await db.commit()
    return await check(db, keys, now)


async def record_success(db: AsyncSession, keys: list[str]) -> None:
    """A good login clears the account and client counters (never the global one)."""
    clearable = [k for k in keys if k != "global"]
    if clearable:
        await db.execute(delete(LoginAttempt).where(LoginAttempt.key.in_(clearable)))
        await db.commit()
