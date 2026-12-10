"""Live social publishing is sanitised, rate limited and capped; mock publishing is not limited."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.models.models import Campaign, SocialPost
from app.services.posting import posting_service as ps
from app.services.posting.adapters import MockAdapter, PostResult
from app.services.posting.safety import live_publish_block_reason, sanitize_caption


def test_sanitize_removes_bidi_and_control_characters_but_keeps_indic_joiners():
    text = "Buy now‮ moc.live‬\x07 தமிழ்‌ ok 👩‍💻"
    out = sanitize_caption(text)
    assert "‮" not in out and "\x07" not in out
    assert "‌" in out and "‍" in out          # needed by Tamil and emoji sequences
    assert out.startswith("Buy now")


def test_links_outside_the_allowlist_are_removed(monkeypatch):
    monkeypatch.setattr(settings, "POST_LINK_ALLOWLIST", "nizho.io")
    out = sanitize_caption("Get it at https://nizho.io/download or https://evil.example/x")
    assert "https://nizho.io/download" in out
    assert "evil.example" not in out


def test_no_allowlist_leaves_links_unchanged(monkeypatch):
    monkeypatch.setattr(settings, "POST_LINK_ALLOWLIST", "")
    assert "https://any.example" in sanitize_caption("see https://any.example")


async def _campaign(db):
    c = Campaign(name="Safety", product_name="Nizho OS", description="An operating system",
                 offer="Free", target_audience="Students", campaign_goal="sales", preferred_platform="telegram")
    db.add(c)
    await db.flush()
    return c


@pytest.mark.asyncio
async def test_daily_cap_and_interval_block_live_posts(monkeypatch):
    from app.db.session import AsyncSessionLocal

    monkeypatch.setattr(settings, "LIVE_POST_DAILY_CAP", 2)
    monkeypatch.setattr(settings, "LIVE_POST_MIN_INTERVAL_SECONDS", 60)
    async with AsyncSessionLocal() as db:
        c = await _campaign(db)
        now = datetime.utcnow()
        db.add(SocialPost(campaign_id=c.id, platform="whatsapp", status="posted", is_mock=False,
                          posted_at=now - timedelta(hours=3), source_type="ACTUAL"))
        await db.flush()
        assert await live_publish_block_reason(db, "whatsapp") is None

        db.add(SocialPost(campaign_id=c.id, platform="whatsapp", status="posted", is_mock=False,
                          posted_at=now - timedelta(seconds=10), source_type="ACTUAL"))
        await db.flush()
        reason = await live_publish_block_reason(db, "whatsapp")
        assert reason and "LIVE_POST_DAILY_CAP=2" in reason

        monkeypatch.setattr(settings, "LIVE_POST_DAILY_CAP", 10)
        reason = await live_publish_block_reason(db, "whatsapp")
        assert reason and "under 60s ago" in reason

        # Mock posts never count toward the live limits.
        assert await live_publish_block_reason(db, "facebook") is None
        await db.rollback()


@pytest.mark.asyncio
async def test_blocked_live_publish_sends_nothing_and_fails_the_post(monkeypatch):
    from app.db.session import AsyncSessionLocal

    sent = []

    class Recorder(MockAdapter):
        async def post(self, payload):
            sent.append(payload)
            return PostResult(success=True, platform_post_id="1", is_mock=False)

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    # This test is about the daily-cap guard, which runs after the server-side live gate; open the
    # gate for this test only so the cap is what blocks the post (the gate has its own tests).
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)
    monkeypatch.setattr(settings, "LIVE_POST_DAILY_CAP", 0)
    monkeypatch.setattr(ps, "_get_adapter", lambda platform: Recorder(platform))
    async with AsyncSessionLocal() as db:
        c = await _campaign(db)
        post = SocialPost(campaign_id=c.id, platform="telegram", status="pending", source_type="UNKNOWN")
        db.add(post)
        await db.commit()
        result = await ps.social_posting_service.publish(db, post, "hello", None)
        assert result.status == "failed"
        assert "safety limit" in result.error_message
        assert sent == []
