from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.models import AdCopy, AnalyticsEvent, BanditState, Poster, SocialPost
from app.services.ai.lstm_forecast import lstm_forecast_service
from app.services.analytics_events import record_post_metrics
from app.services.posting import posting_service
from app.services.posting.adapters import MockAdapter, PostMetrics


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(settings, "N8N_WEBHOOK_BASE", "")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def create_campaign(client, **values):
    response = await client.post("/api/v1/campaigns/", json={
        "name": "Delivery test", "product_name": "Planner", "description": "A planner for small teams.",
        "offer": "Try it today", "target_audience": "Small agencies", "campaign_goal": "brand_awareness",
        "preferred_platform": "telegram", **values,
    })
    assert response.status_code == 201, response.text
    return response.json()


async def add_creative(campaign_id, *, provider="fixture"):
    async with AsyncSessionLocal() as db:
        ad = AdCopy(campaign_id=campaign_id, platform="telegram", headline="Approved headline", body="Saved caption.")
        poster = Poster(campaign_id=campaign_id, image_url="/static/posters/selected.png", provider=provider, variation_index=0)
        db.add_all([ad, poster])
        await db.commit()
        return ad.id, poster.id


@pytest.mark.anyio
async def test_post_only_pipeline_binds_existing_creative_and_requires_live_approval(client, monkeypatch):
    campaign = await create_campaign(client)
    ad_id, poster_id = await add_creative(campaign["id"])
    sent = []

    class CaptureAdapter(MockAdapter):
        async def post(self, payload):
            sent.append((payload.text, payload.image_url))
            return await super().post(payload)

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)
    monkeypatch.setattr(settings, "AUTO_PUBLISH_LIVE", True)
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "fixture")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "fixture")
    monkeypatch.setattr(posting_service, "_get_adapter", CaptureAdapter)
    trigger = {"campaign_id": campaign["id"], "steps": ["post"]}
    assert (await client.post("/api/v1/n8n/trigger/campaign", json=trigger)).status_code == 200
    assert sent == []
    response = await client.post(f'/api/v1/posting/campaign/{campaign["id"]}/approve', json={
        "platform": "telegram", "poster_id": poster_id, "ad_copy_id": ad_id,
    })
    assert response.status_code == 200
    assert (await client.post("/api/v1/n8n/trigger/campaign", json=trigger)).status_code == 200
    assert len(sent) == 1
    assert "Saved caption." in sent[0][0]
    assert sent[0][1] == "/static/posters/selected.png"
    async with AsyncSessionLocal() as db:
        post = await db.scalar(select(SocialPost).where(SocialPost.campaign_id == campaign["id"]))
        assert (post.poster_id, post.ad_copy_id, post.requires_approval) == (poster_id, ad_id, True)


@pytest.mark.anyio
async def test_workflow_handoff_reserves_a_run_and_forwards_requested_steps(client, monkeypatch):
    campaign = await create_campaign(client)
    monkeypatch.setattr(settings, "N8N_WEBHOOK_BASE", "http://workflow/webhook")
    seen = []

    async def accept(_client, _url, *, json, **_kwargs):
        seen.append(json)
        return httpx.Response(202, request=httpx.Request("POST", "http://workflow/webhook"))

    with monkeypatch.context() as patch:
        original = httpx.AsyncClient.post

        async def post(http_client, url, **kwargs):
            if url.startswith("http://workflow"):
                return await accept(http_client, url, **kwargs)
            return await original(http_client, url, **kwargs)

        patch.setattr(httpx.AsyncClient, "post", post)
        response = await client.post("/api/v1/n8n/trigger/campaign", json={
            "campaign_id": campaign["id"], "steps": ["analytics"],
        })
    run_id = response.json()["data"]["run_id"]
    assert seen[0]["steps"] == ["analytics"]
    assert seen[0]["run_id"] == run_id
    url = f'/api/v1/n8n/status/{campaign["id"]}'
    before = await client.get(url, params={"run_id": run_id})
    assert before.json()["current_step"] == "queued"
    for _ in range(2):
        callback = await client.post("/api/v1/n8n/trigger/campaign", json={**seen[0], "execution_id": "fixture"})
        assert callback.json()["data"]["run_id"] == run_id
    after = await client.get(url, params={"run_id": run_id})
    assert after.json()["pipeline_state"] == "completed"
    assert after.json()["posts"] == []
    newer = await client.post("/api/v1/n8n/trigger/campaign", json={
        "campaign_id": campaign["id"], "steps": ["analytics"], "execution_id": "newer",
    })
    assert newer.json()["data"]["run_id"] != run_id
    archived = await client.get(url, params={"run_id": run_id})
    assert archived.json() == after.json()
    assert (await client.get(url, params={"run_id": "unknown"})).status_code == 409


@pytest.mark.anyio
async def test_post_snapshots_keep_both_posts_and_deltas(client):
    campaign = await create_campaign(client)
    now = datetime.utcnow()
    async with AsyncSessionLocal() as db:
        posts = [SocialPost(campaign_id=campaign["id"], platform="telegram", platform_post_id=key) for key in ("one", "two")]
        db.add_all(posts)
        await db.flush()
        await record_post_metrics(db, posts[0], PostMetrics(impressions=100, clicks=10), now - timedelta(days=1))
        await record_post_metrics(db, posts[0], PostMetrics(impressions=130, clicks=15), now)
        await record_post_metrics(db, posts[0], PostMetrics(impressions=130, clicks=15), now)
        await record_post_metrics(db, posts[1], PostMetrics(impressions=200), now)
        await db.commit()
        events = (await db.scalars(select(AnalyticsEvent).where(
            AnalyticsEvent.campaign_id == campaign["id"],
        ).order_by(AnalyticsEvent.impressions))).all()
        assert [(e.impressions, e.clicks) for e in events] == [(30, 5), (100, 10), (200, None)]


@pytest.mark.anyio
async def test_ingest_replay_and_click_redirect_preserve_separate_counts(client):
    campaign = await create_campaign(client)
    cid = campaign["id"]
    event = {
        "campaign_id": cid, "platform": "telegram", "source_reference": "fixture-1",
        "impressions": 100, "clicks": 7, "source_type": "SIMULATED",
    }
    for _ in range(2):
        assert (await client.post("/api/v1/n8n/analytics/ingest", json=event)).status_code == 200
    async with AsyncSessionLocal() as db:
        post = SocialPost(campaign_id=cid, platform="telegram", status="posted", tracking_destination="https://example.com/campaign")
        db.add(post)
        await db.commit()
        post_id = post.id
    for headers in ({}, {}, {"Sec-Purpose": "prefetch"}):
        response = await client.get(f"/r/{post_id}", headers=headers)
        assert response.status_code == 302
        assert response.headers["location"] == "https://example.com/campaign"
    totals = (await client.get("/api/v1/analytics/engagement/platforms", params={"campaign_id": cid})).json()[0]
    assert (totals["impressions"], totals["clicks"], totals["tracked_clicks"], totals["ctr"]) == (100, 7, 2, 0.07)


@pytest.mark.anyio
async def test_event_can_only_update_one_recommendation(client):
    campaign = await create_campaign(client)
    cid = campaign["id"]
    # Keep a single candidate so both recommendations can observe the same event.
    from app.api.v1.endpoints import optimization
    import unittest.mock

    with unittest.mock.patch.object(optimization, "available_platforms", return_value=["telegram"]):
        ids = [(await client.post("/api/v1/optimize/", json={"campaign_id": cid})).json()["id"] for _ in range(2)]
    async with AsyncSessionLocal() as db:
        db.add(AnalyticsEvent(
            campaign_id=cid, platform="telegram", event_date=datetime.utcnow(), source_type="ACTUAL",
            impressions=80, clicks=5,
        ))
        await db.commit()
    replies = [(await client.post(f"/api/v1/optimize/{item}/reward")).json() for item in ids]
    assert [reply["bandit_updated"] for reply in replies] == [True, False]
    async with AsyncSessionLocal() as db:
        state = await db.scalar(select(BanditState))
        assert (state.alpha, state.beta) == (6, 124)


@pytest.mark.anyio
async def test_forecast_rejects_multiple_rows_from_one_day():
    day = datetime(2026, 10, 20)
    with pytest.raises(ValueError, match="14 distinct days"):
        await lstm_forecast_service.forecast("fixture", [
            dict(source_type="ACTUAL", event_date=day + timedelta(minutes=index),
                 likes=1, shares=2, comments=3, reach=4, ctr=0.05)
            for index in range(14)
        ])


@pytest.mark.anyio
async def test_campaign_schedule_edit_updates_approved_queue_and_paginates(client):
    first = datetime.utcnow() + timedelta(days=2)
    next_time = first + timedelta(days=1)
    campaign = await create_campaign(client, post_schedule=first.isoformat())
    cid = campaign["id"]
    assert datetime.fromisoformat(campaign["post_schedule"]) == first
    ad_id, poster_id = await add_creative(cid)
    approval = await client.post(f"/api/v1/posting/campaign/{cid}/approve", json={
        "platform": "telegram", "poster_id": poster_id, "ad_copy_id": ad_id,
    })
    assert len(approval.json()["scheduled_post_ids"]) == 1
    update = await client.patch(f"/api/v1/campaigns/{cid}", json={"name": "Edited", "post_schedule": next_time.isoformat()})
    assert update.json()["name"] == "Edited"
    posts = (await client.get(f"/api/v1/posting/campaign/{cid}")).json()
    assert datetime.fromisoformat(posts[0]["scheduled_at"]) == next_time
    assert (await client.patch(f"/api/v1/campaigns/{cid}", json={"post_schedule": None})).status_code == 200
    assert (await client.get(f"/api/v1/posting/campaign/{cid}")).json()[0]["status"] == "cancelled"
    assert (await client.get("/api/v1/campaigns/page?limit=1")).json()["items"][0]["name"] == "Edited"
    assert (await client.get("/api/v1/campaigns/page?limit=1&offset=1")).json() == {"items": [], "total": 1}
