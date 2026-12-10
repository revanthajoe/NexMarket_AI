"""The n8n pipeline's `post` step must honour the caller's `platforms`.

Regression for: the `adcopy` step reused the name `platforms` for its own per-campaign list, which
overwrote the run_pipeline argument, so a run with both steps posted to the campaign's preferred
platform instead of the requested ones.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "Pipeline Platforms",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for platform preservation",
    "offer": "50% off",
    "target_audience": "testers",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram",
    "budget": 100.0,
}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def stub_ad_copy(monkeypatch):
    """No model: return template copy for exactly the platforms the adcopy step asks for."""
    from app.api.v1.endpoints import n8n_webhooks

    asked: list[list[str]] = []

    async def fake_generate(product, description, offer, audience, goal, platforms=None, language=None, **_k):
        asked.append(list(platforms))
        return {
            p: {"headline": f"{product} on {p}", "body": "body", "cta_variants": ["Go"], "hashtags": [], "fallback": True}
            for p in platforms
        }

    monkeypatch.setattr(n8n_webhooks.ad_copy_generator, "generate", fake_generate)
    return asked


async def _campaign(client, **overrides) -> str:
    r = await client.post("/api/v1/campaigns/", json={**CAMPAIGN_PAYLOAD, **overrides})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _posted_platforms(campaign_id: str) -> list[str]:
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(SocialPost).where(SocialPost.campaign_id == campaign_id)
        )).scalars().all()
        return sorted(r.platform for r in rows if r.status == "posted")


async def _run(client, cid: str, steps, platforms):
    body = {"campaign_id": cid, "execution_id": "test-exec", "steps": steps}
    if platforms is not None:
        body["platforms"] = platforms
    r = await client.post("/api/v1/n8n/trigger/campaign", json=body)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_adcopy_and_post_in_one_run_keep_the_requested_platforms(client):
    cid = await _campaign(client)          # preferred platform: instagram
    await _run(client, cid, ["adcopy", "post"], ["telegram", "whatsapp"])
    assert await _posted_platforms(cid) == ["telegram", "whatsapp"]


@pytest.mark.asyncio
async def test_three_selected_platforms_all_survive_the_full_pipeline(client):
    cid = await _campaign(client)
    await _run(client, cid, ["adcopy", "optimize", "post"], ["facebook", "telegram", "whatsapp"])
    assert await _posted_platforms(cid) == ["facebook", "telegram", "whatsapp"]


@pytest.mark.asyncio
async def test_adcopy_generates_for_the_requested_platform(client, stub_ad_copy):
    cid = await _campaign(client)
    await _run(client, cid, ["adcopy", "post"], ["telegram"])
    assert stub_ad_copy == [["telegram"]]
    assert await _posted_platforms(cid) == ["telegram"]


@pytest.mark.asyncio
async def test_without_platforms_the_preferred_platform_is_used(client):
    cid = await _campaign(client)
    await _run(client, cid, ["adcopy", "post"], None)
    assert await _posted_platforms(cid) == ["instagram"]


@pytest.mark.asyncio
async def test_preferred_all_without_platforms_posts_everywhere(client):
    cid = await _campaign(client, preferred_platform="all")
    await _run(client, cid, ["adcopy", "post"], None)
    assert await _posted_platforms(cid) == ["facebook", "instagram", "telegram", "whatsapp"]
