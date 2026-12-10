"""Server-side idempotency of campaign publishing, the n8n post step and retry.

Regression for: re-publishing a campaign re-sent rows that were already `posted`, in flight, or
whose delivery was unconfirmed, and concurrent requests created duplicate rows / double sends.

These tests do NOT claim exactly-once delivery: platforms offer no idempotency key. They prove the
service never sends a row it knows was sent, is in flight, or may already be live, and that two
simultaneous requests cannot both claim the same row.
"""
from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "Idempotent Publish",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for idempotent publishing",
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


@pytest_asyncio.fixture(autouse=True)
async def _no_backoff(monkeypatch):
    from app.services.posting import posting_service as ps

    real_sleep = asyncio.sleep

    async def fast(_s):
        await real_sleep(0)

    monkeypatch.setattr(ps.asyncio, "sleep", fast)


@pytest.fixture
def sends(monkeypatch):
    """Record every adapter.post() call as (platform, campaign_id)."""
    from app.services.posting import posting_service as ps

    calls: list[tuple[str, str]] = []
    real = ps._get_adapter

    def counting(platform):
        adapter = real(platform)
        original = adapter.post

        async def post(payload):
            calls.append((platform, payload.campaign_id))
            # Yield so concurrent requests really interleave inside the send.
            await asyncio.sleep(0)
            return await original(payload)

        adapter.post = post
        return adapter

    monkeypatch.setattr(ps, "_get_adapter", counting)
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


async def _insert_row(campaign_id: str, platform: str, status: str, payload=None, platform_post_id=None):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        row = SocialPost(
            campaign_id=campaign_id, platform=platform, status=status,
            response_payload=payload, platform_post_id=platform_post_id,
        )
        db.add(row)
        await db.commit()
        return row.id


UNCONFIRMED = {"delivery": "unconfirmed", "reason": "test"}


@pytest.mark.asyncio
async def test_repeated_campaign_publish_after_success_does_not_resend(client, sends):
    cid = await _campaign(client)
    body = {"platforms": ["telegram", "instagram"]}

    first = await client.post(f"/api/v1/posting/campaign/{cid}/publish", json=body)
    assert first.status_code == 200, first.text
    after_first = {r.platform: r for r in await _rows(cid)}
    assert {p: r.status for p, r in after_first.items()} == {"telegram": "posted", "instagram": "posted"}
    assert len(sends) == 2

    second = await client.post(f"/api/v1/posting/campaign/{cid}/publish", json=body)
    assert second.status_code == 200, second.text
    after_second = {r.platform: r for r in await _rows(cid)}

    assert len(sends) == 2, f"re-publish re-sent already posted rows: {sends}"
    assert {p: r.id for p, r in after_second.items()} == {p: r.id for p, r in after_first.items()}
    assert {p: r.platform_post_id for p, r in after_second.items()} == {
        p: r.platform_post_id for p, r in after_first.items()
    }
    assert {p: r.status for p, r in after_second.items()} == {"telegram": "posted", "instagram": "posted"}
    # The response still reports every platform's real state.
    assert {row["platform"]: row["status"] for row in second.json()} == {
        "telegram": "posted", "instagram": "posted",
    }


@pytest.mark.asyncio
async def test_concurrent_campaign_publishes_send_each_platform_once(client, sends):
    cid = await _campaign(client)
    body = {"platforms": ["telegram", "whatsapp"]}

    responses = await asyncio.gather(*[
        client.post(f"/api/v1/posting/campaign/{cid}/publish", json=body) for _ in range(5)
    ])
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]

    rows = await _rows(cid)
    assert sorted(r.platform for r in rows) == ["telegram", "whatsapp"], "duplicate rows were created"
    assert sorted(p for p, _ in sends) == ["telegram", "whatsapp"], f"double send: {sends}"
    assert all(r.status == "posted" for r in rows)


@pytest.mark.asyncio
async def test_unconfirmed_row_is_never_resent_by_campaign_publish(client, sends):
    cid = await _campaign(client)
    row_id = await _insert_row(cid, "telegram", "failed", payload=UNCONFIRMED)

    r = await client.post(f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram"]})
    assert r.status_code == 200, r.text

    assert sends == [], "a delivery-unconfirmed post was re-sent without acknowledgement"
    rows = await _rows(cid)
    assert [(x.id, x.status) for x in rows] == [(row_id, "failed")]
    assert rows[0].response_payload == UNCONFIRMED
    assert [(x["id"], x["status"]) for x in r.json()] == [(row_id, "failed")]

    # An explicit, acknowledged retry is still possible.
    refused = await client.post(f"/api/v1/posting/retry/{row_id}")
    assert refused.status_code == 409
    assert sends == []
    ok = await client.post(f"/api/v1/posting/retry/{row_id}?acknowledge_duplicate_risk=true")
    assert ok.status_code == 200, ok.text
    assert len(sends) == 1


@pytest.mark.asyncio
async def test_in_flight_and_posted_rows_are_not_reclaimed(client, sends):
    cid = await _campaign(client)
    posting_id = await _insert_row(cid, "telegram", "posting")
    posted_id = await _insert_row(cid, "whatsapp", "posted", platform_post_id="already-live-1")

    r = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram", "whatsapp"]},
    )
    assert r.status_code == 200, r.text
    assert sends == []
    by_id = {x.id: x for x in await _rows(cid)}
    assert by_id[posting_id].status == "posting"
    assert by_id[posted_id].status == "posted" and by_id[posted_id].platform_post_id == "already-live-1"


@pytest.mark.asyncio
async def test_plain_failed_row_is_retried_once(client, sends):
    cid = await _campaign(client)
    row_id = await _insert_row(cid, "telegram", "failed")

    r = await client.post(f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram"]})
    assert r.status_code == 200, r.text
    assert len(sends) == 1
    rows = await _rows(cid)
    assert [(x.id, x.status) for x in rows] == [(row_id, "posted")]


@pytest.mark.asyncio
async def test_duplicate_and_unknown_platforms_are_rejected_or_collapsed(client, sends):
    cid = await _campaign(client)

    r = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram"] * 8},
    )
    assert r.status_code == 200, r.text
    assert len(await _rows(cid)) == 1
    assert len(sends) == 1

    # An absurdly long list is refused outright instead of creating dozens of posts.
    too_many = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram"] * 40},
    )
    assert too_many.status_code == 422
    assert len(await _rows(cid)) == 1 and len(sends) == 1

    bad = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["telegram", "myspace"]},
    )
    assert bad.status_code == 422
    assert len(sends) == 1


@pytest.mark.asyncio
async def test_concurrent_retries_send_once(client, sends):
    cid = await _campaign(client)
    row_id = await _insert_row(cid, "telegram", "failed")

    responses = await asyncio.gather(*[client.post(f"/api/v1/posting/retry/{row_id}") for _ in range(4)])
    codes = sorted(r.status_code for r in responses)
    assert codes.count(200) == 1, codes
    assert all(code in (200, 400, 409) for code in codes), codes
    assert len(sends) == 1, f"concurrent retries double-sent: {sends}"


@pytest.mark.asyncio
async def test_pipeline_post_step_is_idempotent_and_skips_unconfirmed(client, sends):
    cid = await _campaign(client)
    unconfirmed_id = await _insert_row(cid, "whatsapp", "failed", payload=UNCONFIRMED)
    body = {
        "campaign_id": cid, "execution_id": "test-exec", "steps": ["post"],
        "platforms": ["telegram", "whatsapp"],
    }

    r1 = await client.post("/api/v1/n8n/trigger/campaign", json=body)
    assert r1.status_code == 200, r1.text
    r2 = await client.post("/api/v1/n8n/trigger/campaign", json=body)
    assert r2.status_code == 200, r2.text

    assert [p for p, _ in sends] == ["telegram"], f"pipeline re-sent: {sends}"
    rows = {r.platform: r for r in await _rows(cid)}
    assert rows["telegram"].status == "posted"
    assert rows["whatsapp"].id == unconfirmed_id and rows["whatsapp"].status == "failed"
    count = len(await _rows(cid))
    assert count == 2
