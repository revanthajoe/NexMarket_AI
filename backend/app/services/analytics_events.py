"""Stable identities for ingested events and cumulative post observations."""

import hashlib
import json

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy import select

from app.models.models import AnalyticsEvent

CLICK_SOURCE = "first_party_clicks"


def event_key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


async def upsert_event(db, key: str, values: dict) -> None:
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    stmt = insert(AnalyticsEvent).values(**values, event_key=key)
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[AnalyticsEvent.event_key],
        set_={field: stmt.excluded[field] for field in values},
        where=AnalyticsEvent.reward_consumed_at.is_(None),
    ))


async def record_post_metrics(db, post, metrics, observed_at) -> None:
    day = observed_at.replace(hour=0, minute=0, second=0, microsecond=0)
    source = f"{post.platform}_adapter"
    fields = ("impressions", "clicks", "likes", "shares", "comments", "reach", "spend")
    events = (await db.scalars(
        select(AnalyticsEvent).where(
            AnalyticsEvent.campaign_id == post.campaign_id,
            AnalyticsEvent.platform == post.platform,
            AnalyticsEvent.source_system == source,
            AnalyticsEvent.source_reference == post.platform_post_id,
        ).order_by(AnalyticsEvent.event_date.desc())
    )).all()
    baseline = {}
    for event in reversed(events):
        if event.event_date.date() < day.date():
            counters = event.provider_snapshot or {field: getattr(event, field) for field in fields}
            for field, value in counters.items():
                if value is not None:
                    baseline[field] = max(value, baseline.get(field, 0))
    current = next((event for event in events if event.event_date.date() == day.date()), None)
    snapshot = dict(current.provider_snapshot or {}) if current else {}
    for field in fields:
        value = getattr(metrics, field)
        if value is not None:
            snapshot[field] = max(value, snapshot.get(field, 0))
    daily = {
        field: max(snapshot[field] - baseline.get(field, 0), 0) if field in snapshot else None
        for field in fields
    }
    ctr = daily["clicks"] / daily["impressions"] if daily["impressions"] and daily["clicks"] is not None else None
    values = dict(
        **daily, campaign_id=post.campaign_id, social_post_id=post.id, platform=post.platform,
        event_date=day, ctr=ctr, is_mock=metrics.is_mock,
        source_type="SIMULATED" if metrics.is_mock else "ACTUAL",
        source_system=source, source_reference=post.platform_post_id,
        provider_snapshot=snapshot, synced_at=observed_at,
    )
    key = event_key("provider", post.id, source, post.platform_post_id, day.isoformat())
    if current is not None and current.event_key is None and current.reward_consumed_at is None:
        # Adopt today's legacy row for this same provider post.
        current.event_key = key
        for field, value in values.items():
            setattr(current, field, value)
        await db.flush()
    elif current is None or current.event_key is not None:
        await upsert_event(db, key, values)
