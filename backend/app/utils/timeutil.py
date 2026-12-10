"""One rule for incoming timestamps: the database stores naive UTC.

A browser sends "2026-11-29T21:00:00+05:30" or "...Z"; comparing that offset-aware value with a
naive `datetime.utcnow()` raised TypeError, and a naive *local* time was silently treated as UTC
(a post scheduled for 21:00 in India went out at 02:30 the next day). Aware values are converted
to UTC; naive values are taken to already be UTC, which is the documented API contract.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


def to_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
