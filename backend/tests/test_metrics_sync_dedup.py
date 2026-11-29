"""Metrics sync keeps one AnalyticsEvent per campaign/platform/day, on SQLite AND PostgreSQL.

The PostgreSQL variant runs only when TEST_POSTGRES_ADMIN_URL is set (CI provides it). It exists because the
old query, `func.date(event_date) == "YYYY-MM-DD"`, passed every SQLite test but raised
"operator does not exist: date = character varying" on PostgreSQL, so every real metrics sync returned 500.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models.models import AnalyticsEvent, Campaign, SocialPost
from app.services.posting import posting_service as ps
from app.services.posting.adapters import MockAdapter, PostMetrics


class _FixedMetrics(MockAdapter):
    def __init__(self, impressions):
        super().__init__("telegram")
        self.impressions = impressions

    async def fetch_metrics(self, platform_post_id):
        return PostMetrics(impressions=self.impressions, clicks=3, likes=1, is_mock=False)


async def _two_syncs_one_row(session_factory, monkeypatch):
    async with session_factory() as db:
        campaign = Campaign(
            name="Dedup", product_name="P", description="A long enough description", offer="50% off",
            target_audience="everyone", campaign_goal="brand_awareness", preferred_platform="telegram", budget=1,
        )
        db.add(campaign)
        await db.flush()
        post = SocialPost(
            campaign_id=campaign.id, platform="telegram", status="posted", platform_post_id="42",
            source_type="ACTUAL",
        )
        db.add(post)
        await db.commit()
        campaign_id, post_id = campaign.id, post.id

    for impressions in (100, 250):
        monkeypatch.setattr(ps, "_get_adapter", lambda platform, n=impressions: _FixedMetrics(n))
        async with session_factory() as db:
            await ps.social_posting_service.sync_metrics(db, await db.get(SocialPost, post_id))
            await db.commit()

    async with session_factory() as db:
        events = (
            await db.execute(select(AnalyticsEvent).where(AnalyticsEvent.campaign_id == campaign_id))
        ).scalars().all()
    assert len(events) == 1, "a second sync on the same day must update the row, not add one"
    assert events[0].impressions == 250


@pytest.mark.asyncio
async def test_two_syncs_on_one_day_update_a_single_row_sqlite(monkeypatch):
    from app.db.session import AsyncSessionLocal

    await _two_syncs_one_row(AsyncSessionLocal, monkeypatch)


@pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_ADMIN_URL"),
    reason="set TEST_POSTGRES_ADMIN_URL (sync URL to the 'postgres' maintenance DB) to run",
)
@pytest.mark.asyncio
async def test_two_syncs_on_one_day_update_a_single_row_postgresql(monkeypatch):
    admin_url = make_url(os.environ["TEST_POSTGRES_ADMIN_URL"])
    scratch = f"nexmarket_synctest_{uuid.uuid4().hex[:10]}"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{scratch}"'))
    engine = None
    try:
        sync_url = admin_url.set(database=scratch)
        async_url = sync_url.set(drivername="postgresql+asyncpg")
        env = {
            **os.environ,
            "APP_ENV": "development",
            "USE_SQLITE_FALLBACK": "false",
            "SYNC_DATABASE_URL": sync_url.render_as_string(hide_password=False),
            "DATABASE_URL": async_url.render_as_string(hide_password=False),
        }
        migrated = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=os.path.dirname(os.path.dirname(__file__)), env=env, capture_output=True, text=True,
        )
        assert migrated.returncode == 0, migrated.stderr

        engine = create_async_engine(async_url)

        def factory():
            return AsyncSession(engine, expire_on_commit=False)

        await _two_syncs_one_row(factory, monkeypatch)
    finally:
        if engine is not None:
            await engine.dispose()
        with admin.connect() as connection:
            connection.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n AND pid <> pg_backend_pid()"),
                {"n": scratch},
            )
            connection.execute(text(f'DROP DATABASE IF EXISTS "{scratch}"'))
        admin.dispose()
