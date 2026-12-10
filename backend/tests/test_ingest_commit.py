"""POST /n8n/analytics/ingest must only answer ok after the row is committed.

Regression for: the endpoint only did `db.add()` and relied on get_db()'s post-yield commit, which
runs AFTER the response is sent. A failing commit (PostgreSQL rejects aware datetimes and
over-length strings) therefore still returned 200 {"status": "ok"} with nothing stored.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "Ingest Commit",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for ingest commit ordering",
    "offer": "50% off",
    "target_audience": "testers",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram",
    "budget": 100.0,
}


@pytest_asyncio.fixture
async def client():
    # raise_app_exceptions=False: report what the client would really have received.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _campaign(client) -> str:
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _events(campaign_id: str):
    from app.db.session import AsyncSessionLocal
    from app.models.models import AnalyticsEvent

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(AnalyticsEvent).where(AnalyticsEvent.campaign_id == campaign_id)
        )).scalars().all()
        for row in rows:
            db.expunge(row)
        return rows


def _body(campaign_id: str, **extra) -> dict:
    return {"campaign_id": campaign_id, "platform": "telegram", "impressions": 10, "clicks": 1, **extra}


@pytest.mark.asyncio
async def test_ok_response_only_after_commit(monkeypatch):
    """Event order, observed at the ASGI boundary: commit happens before the response body is sent."""
    events: list[str] = []
    real_commit = AsyncSession.commit

    async def recording_commit(self, *a, **k):
        events.append("commit")
        return await real_commit(self, *a, **k)

    monkeypatch.setattr(AsyncSession, "commit", recording_commit)

    async def recording_app(scope, receive, send):
        async def recording_send(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                events.append("response_sent")
            await send(message)

        await app(scope, receive, recording_send)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        cid = await _campaign(c)
    events.clear()
    async with AsyncClient(transport=ASGITransport(app=recording_app), base_url="http://test") as c:
        r = await c.post("/api/v1/n8n/analytics/ingest", json=_body(cid))
    assert r.status_code == 200, r.text
    assert "commit" in events and "response_sent" in events, events
    assert events.index("commit") < events.index("response_sent"), (
        f"response was sent before the row was committed: {events}"
    )
    assert len(await _events(cid)) == 1


@pytest.mark.asyncio
async def test_commit_failure_is_an_error_and_nothing_is_stored(client, monkeypatch):
    cid = await _campaign(client)

    real_commit = AsyncSession.commit
    state = {"fail": True}

    async def failing_commit(self, *a, **k):
        if state["fail"]:
            raise OperationalError("COMMIT", {}, Exception("simulated commit failure"))
        return await real_commit(self, *a, **k)

    monkeypatch.setattr(AsyncSession, "commit", failing_commit)
    r = await client.post("/api/v1/n8n/analytics/ingest", json=_body(cid))
    state["fail"] = False

    assert r.status_code >= 500, f"commit failed but the client was told: {r.status_code} {r.text}"
    assert "ok" not in r.text.lower().replace("rollback", "")
    assert await _events(cid) == [], "a row was persisted although its commit failed"


@pytest.mark.asyncio
async def test_aware_event_date_is_stored_as_naive_utc(client):
    cid = await _campaign(client)
    r = await client.post(
        "/api/v1/n8n/analytics/ingest", json=_body(cid, event_date="2026-12-01T10:00:00+05:30"),
    )
    assert r.status_code == 200, r.text
    (event,) = await _events(cid)
    assert event.event_date.isoformat() == "2026-12-01T04:30:00"
    assert event.event_date.tzinfo is None


@pytest.mark.asyncio
async def test_naive_event_date_is_kept_as_utc(client):
    cid = await _campaign(client)
    r = await client.post(
        "/api/v1/n8n/analytics/ingest", json=_body(cid, event_date="2026-12-01T10:00:00"),
    )
    assert r.status_code == 200, r.text
    (event,) = await _events(cid)
    assert event.event_date.isoformat() == "2026-12-01T10:00:00"


@pytest.mark.asyncio
async def test_over_length_fields_are_rejected_not_silently_dropped(client):
    cid = await _campaign(client)
    too_long_system = await client.post(
        "/api/v1/n8n/analytics/ingest", json=_body(cid, source_system="x" * 300),
    )
    assert too_long_system.status_code == 422, too_long_system.text
    too_long_ref = await client.post(
        "/api/v1/n8n/analytics/ingest", json=_body(cid, source_reference="y" * 600),
    )
    assert too_long_ref.status_code == 422, too_long_ref.text
    assert await _events(cid) == []


@pytest.mark.asyncio
async def test_unknown_campaign_is_still_404(client):
    r = await client.post("/api/v1/n8n/analytics/ingest", json=_body("does-not-exist"))
    assert r.status_code == 404
