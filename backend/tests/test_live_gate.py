"""Server-side live-publishing gate. Default disabled; the frontend dialog is not a control.

With SOCIAL_MODE=live nothing may be sent unless LIVE_PUBLISHING_ENABLED is true, whichever path
asks (publish, campaign publish, retry, scheduled worker, n8n pipeline). The unattended n8n
pipeline additionally needs AUTO_PUBLISH_LIVE. Mock mode is not affected.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "Live Gate",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for the live gate",
    "offer": "50% off",
    "target_audience": "testers",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "telegram",
    "budget": 100.0,
}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture(autouse=True)
async def _no_backoff(monkeypatch):
    from app.services.posting import posting_service as ps

    real_sleep = asyncio.sleep

    async def fast(_s):
        await real_sleep(0)

    monkeypatch.setattr(ps.asyncio, "sleep", fast)


@pytest.fixture
def live_sends(monkeypatch):
    """Pretend credentials exist and count every adapter.post(), without touching any network."""
    from app.services.posting import posting_service as ps
    from app.services.posting.adapters import MockAdapter

    calls: list[str] = []

    def fake_adapter(platform):
        adapter = MockAdapter(platform)
        original = adapter.post

        async def post(payload):
            calls.append(platform)
            return await original(payload)

        adapter.post = post
        return adapter

    monkeypatch.setattr(ps, "_credentials_present", lambda platform: True)
    monkeypatch.setattr(ps, "_get_adapter", fake_adapter)
    monkeypatch.setattr(settings, "LIVE_POST_DAILY_CAP", -1)
    monkeypatch.setattr(settings, "LIVE_POST_MIN_INTERVAL_SECONDS", 0)
    return calls


async def _campaign(client) -> str:
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _rows(campaign_id: str):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(SocialPost).where(SocialPost.campaign_id == campaign_id)
        )).scalars().all()
        for row in rows:
            db.expunge(row)
        return rows


async def _insert_row(campaign_id: str, status: str, scheduled_at=None) -> str:
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        row = SocialPost(campaign_id=campaign_id, platform="telegram", status=status, scheduled_at=scheduled_at)
        db.add(row)
        await db.commit()
        return row.id


def test_gate_settings_default_to_disabled():
    assert settings.LIVE_PUBLISHING_ENABLED is False
    assert settings.AUTO_PUBLISH_LIVE is False


@pytest.mark.asyncio
async def test_live_mode_without_the_switch_rejects_every_publish_route(client, monkeypatch, live_sends):
    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    cid = await _campaign(client)

    single = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    campaign = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram", "whatsapp"]},
    )
    failed_id = await _insert_row(cid, "failed")
    retry = await client.post(f"/api/v1/posting/retry/{failed_id}")

    assert (single.status_code, campaign.status_code, retry.status_code) == (403, 403, 403), (
        single.text, campaign.text, retry.text,
    )
    assert "LIVE_PUBLISHING_ENABLED" in single.text
    assert live_sends == [], "a live send happened although the gate is closed"
    # Rejected before any row was created (only the row inserted by this test exists).
    assert [r.id for r in await _rows(cid)] == [failed_id]


@pytest.mark.asyncio
async def test_service_layer_refuses_even_if_an_endpoint_check_were_bypassed(client, monkeypatch, live_sends):
    """Defence in depth: SocialPostingService.publish itself must not send."""
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting.posting_service import social_posting_service

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    cid = await _campaign(client)
    row_id = await _insert_row(cid, "posting")
    async with AsyncSessionLocal() as db:
        post = await db.get(SocialPost, row_id)
        result = await social_posting_service.publish(db, post, "hello", None)
        assert result.status == "failed"
        assert "LIVE_PUBLISHING_ENABLED" in (result.error_message or "")
        # Nothing was sent, so this is a definite failure, not "delivery unconfirmed".
        assert (result.response_payload or {}).get("delivery") != "unconfirmed"
    assert live_sends == []


@pytest.mark.asyncio
async def test_scheduled_worker_does_not_send_while_gate_is_closed(client, monkeypatch, live_sends):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting.posting_service import social_posting_service

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    cid = await _campaign(client)
    row_id = await _insert_row(cid, "scheduled", scheduled_at=datetime.utcnow() - timedelta(minutes=1))

    async with AsyncSessionLocal() as db:
        await social_posting_service.publish_scheduled_due(db)
    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, row_id)
        assert row.status == "failed"
        assert "LIVE_PUBLISHING_ENABLED" in (row.error_message or "")
    assert live_sends == []

    # The n8n entry point goes through the same service.
    row2 = await _insert_row(cid, "scheduled", scheduled_at=datetime.utcnow() - timedelta(minutes=1))
    r = await client.post("/api/v1/posting/scheduled/run")
    assert r.status_code == 200, r.text
    assert live_sends == []
    async with AsyncSessionLocal() as db:
        assert (await db.get(SocialPost, row2)).status == "failed"


@pytest.mark.asyncio
async def test_with_the_switch_on_live_publishing_works(client, monkeypatch, live_sends):
    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)
    cid = await _campaign(client)

    r = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    assert r.status_code == 200, r.text
    assert live_sends == ["telegram"]
    assert [x.status for x in await _rows(cid)] == ["posted"]


@pytest.mark.asyncio
async def test_mock_mode_is_unaffected_by_the_gate(client, live_sends):
    assert settings.SOCIAL_MODE == "mock" and settings.LIVE_PUBLISHING_ENABLED is False
    cid = await _campaign(client)
    r = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    assert r.status_code == 200, r.text
    assert live_sends == ["telegram"]


@pytest.mark.asyncio
async def test_pipeline_post_step_needs_auto_publish_in_live_mode(client, monkeypatch, live_sends):
    from app.models.models import Campaign
    from app.db.session import AsyncSessionLocal
    from app.services.posting import posting_service as ps

    async def approved(*_):
        return True

    monkeypatch.setattr(ps, "creative_is_approved", approved)

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)   # master on, auto-publish still off
    cid = await _campaign(client)
    body = {"campaign_id": cid, "execution_id": "test-exec", "steps": ["post"], "platforms": ["telegram"]}

    r = await client.post("/api/v1/n8n/trigger/campaign", json=body)
    assert r.status_code == 200, r.text
    assert live_sends == [], "the unattended pipeline published live without AUTO_PUBLISH_LIVE"
    assert await _rows(cid) == []
    async with AsyncSessionLocal() as db:
        assert (await db.get(Campaign, cid)).status != "failed"

    monkeypatch.setattr(settings, "AUTO_PUBLISH_LIVE", True)
    r = await client.post("/api/v1/n8n/trigger/campaign", json=body)
    assert r.status_code == 200, r.text
    assert live_sends == ["telegram"]


@pytest.mark.asyncio
async def test_pipeline_in_mock_mode_still_publishes_without_the_flags(client, live_sends):
    cid = await _campaign(client)
    r = await client.post("/api/v1/n8n/trigger/campaign", json={
        "campaign_id": cid, "execution_id": "test-exec", "steps": ["post"], "platforms": ["telegram"],
    })
    assert r.status_code == 200, r.text
    assert live_sends == ["telegram"]


@pytest.mark.asyncio
async def test_unauthenticated_callers_are_still_rejected_before_the_gate(client, monkeypatch, live_sends):
    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)
    monkeypatch.setattr(settings, "ALLOW_INSECURE_DEV_AUTH", False)
    monkeypatch.setattr(settings, "APP_API_KEY", "k" * 40)
    cid = await _campaign_with_key(client)

    r = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    assert r.status_code == 401
    wrong = await client.post(
        "/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"},
        headers={"X-App-Api-Key": "wrong"},
    )
    assert wrong.status_code == 401
    assert live_sends == []


async def _campaign_with_key(client) -> str:
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD, headers={"X-App-Api-Key": "k" * 40})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]
