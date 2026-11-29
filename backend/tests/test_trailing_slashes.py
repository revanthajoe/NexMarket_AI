"""Routes answer with or without a trailing slash and never redirect."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest_asyncio.fixture
async def client():
    # follow_redirects stays False so any 307 would be visible.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/v1/campaigns", "/api/v1/campaigns/"])
async def test_collection_route_works_with_and_without_slash(client, path):
    r = await client.get(path)
    assert r.status_code == 200
    assert "location" not in r.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/v1/analytics/dashboard", "/api/v1/analytics/dashboard/"])
async def test_route_declared_without_slash_also_accepts_one(client, path):
    r = await client.get(path)
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_post_without_slash_reaches_the_handler_with_its_body(client):
    payload = {
        "name": "Slash Test",
        "product_name": "CloudNotes Pro",
        "description": "A campaign used to test slash handling",
        "offer": "50% off",
        "target_audience": "testers",
        "campaign_goal": "brand_awareness",
        "preferred_platform": "instagram",
        "budget": 10.0,
    }
    r = await client.post("/api/v1/campaigns", json=payload)  # no trailing slash
    assert r.status_code in (200, 201), r.text
    assert r.json()["name"] == "Slash Test"


@pytest.mark.asyncio
async def test_unknown_paths_still_404_and_wrong_method_still_405(client):
    assert (await client.get("/api/v1/definitely-not-a-route")).status_code == 404
    assert (await client.get("/api/v1/definitely-not-a-route/")).status_code == 404
    assert (await client.delete("/api/v1/analytics/dashboard")).status_code == 405


@pytest.mark.asyncio
async def test_static_mount_is_unaffected(client):
    assert (await client.get("/static/posters/nope.png")).status_code == 404
