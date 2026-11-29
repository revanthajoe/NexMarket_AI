"""Regression tests for /posting/publish idempotency and failure recovery."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update

from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "Idempotency Test",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for posting idempotency",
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


async def _campaign(client) -> str:
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    return r.json()["id"]


async def _count_posts(campaign_id: str) -> int:
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        return (await db.execute(
            select(func.count()).select_from(SocialPost)
            .where(SocialPost.campaign_id == campaign_id)
        )).scalar_one()


async def _get_post(post_id: str):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, post_id)
        db.expunge(row)
        return row


@pytest.mark.asyncio
async def test_duplicate_immediate_publish_returns_same_post(client):
    cid = await _campaign(client)
    body = {"campaign_id": cid, "platform": "telegram"}
    first = await client.post("/api/v1/posting/publish", json=body)
    second = await client.post("/api/v1/posting/publish", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert await _count_posts(cid) == 1


@pytest.mark.asyncio
async def test_concurrent_identical_publishes_create_one_row(client):
    cid = await _campaign(client)
    body = {"campaign_id": cid, "platform": "telegram"}
    results = await asyncio.gather(
        *[client.post("/api/v1/posting/publish", json=body) for _ in range(4)]
    )
    assert all(r.status_code == 200 for r in results)
    assert len({r.json()["id"] for r in results}) == 1
    assert await _count_posts(cid) == 1


@pytest.mark.asyncio
async def test_fail_interrupted_posts_makes_stuck_rows_retryable(client):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting.posting_service import social_posting_service

    cid = await _campaign(client)
    async with AsyncSessionLocal() as db:
        stuck = SocialPost(campaign_id=cid, platform="telegram", status="posting")
        db.add(stuck)
        await db.commit()
        post_id = stuck.id

    # A row another process touched moments ago may still be publishing: leave it.
    async with AsyncSessionLocal() as db:
        assert await social_posting_service.fail_interrupted_posts(db) == 0
    assert (await _get_post(post_id)).status == "posting"

    # Age it past the staleness window (as a crashed worker's row would be).
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(SocialPost)
            .where(SocialPost.id == post_id)
            .values(updated_at=datetime.utcnow() - timedelta(hours=1))
        )
        await db.commit()

    async with AsyncSessionLocal() as db:
        assert await social_posting_service.fail_interrupted_posts(db) == 1

    row = await _get_post(post_id)
    assert row.status == "failed"
    assert "restart" in row.error_message

    # The interrupted attempt may have reached the platform, so the sweep marks
    # the row's delivery as unconfirmed and a retry needs explicit acknowledgement.
    assert row.response_payload["delivery"] == "unconfirmed"
    assert (await client.post(f"/api/v1/posting/retry/{post_id}")).status_code == 409

    retry = await client.post(f"/api/v1/posting/retry/{post_id}?acknowledge_duplicate_risk=true")
    assert retry.status_code == 200
    assert (await _get_post(post_id)).status == "posted"


@pytest.mark.asyncio
async def test_background_publish_exception_marks_row_failed(client, monkeypatch):
    from app.services.posting.posting_service import social_posting_service

    async def boom(*_a, **_k):
        raise RuntimeError("boom access_token=SECRET123")

    monkeypatch.setattr(social_posting_service, "publish", boom)

    cid = await _campaign(client)
    r = await client.post(
        "/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"}
    )
    assert r.status_code == 200

    row = await _get_post(r.json()["id"])
    assert row.status == "failed"
    assert "SECRET123" not in (row.error_message or "")


@pytest.mark.asyncio
async def test_republish_of_failed_row_with_missing_row_does_not_raise():
    from app.api.v1.endpoints.posting import _run_publish

    await _run_publish("does-not-exist", "text", None)  # must not raise


@pytest.mark.asyncio
async def test_concurrent_scheduler_runs_publish_a_due_post_once(client, monkeypatch):
    from datetime import datetime, timedelta

    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting import posting_service as ps
    from app.services.posting.adapters import MockAdapter

    calls = []

    class CountingAdapter(MockAdapter):
        async def post(self, payload):
            calls.append(payload.campaign_id)
            await asyncio.sleep(0.05)
            return await super().post(payload)

    monkeypatch.setattr(ps, "_get_adapter", lambda platform: CountingAdapter(platform))

    cid = await _campaign(client)
    async with AsyncSessionLocal() as db:
        due = SocialPost(
            campaign_id=cid, platform="telegram", status="scheduled",
            scheduled_at=datetime.utcnow() - timedelta(minutes=1),
        )
        db.add(due)
        await db.commit()
        post_id = due.id

    async def run_once():
        async with AsyncSessionLocal() as db:
            return await ps.social_posting_service.publish_scheduled_due(db)

    counts = await asyncio.gather(run_once(), run_once())

    assert len(calls) == 1
    assert sorted(counts) == [0, 1]
    assert (await _get_post(post_id)).status == "posted"


@pytest.mark.asyncio
async def test_scheduler_failure_on_one_post_does_not_block_the_rest(client, monkeypatch):
    from datetime import datetime, timedelta

    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting import posting_service as ps

    real_publish = ps.social_posting_service.publish
    state = {"n": 0}

    async def flaky(db, sp, text, image_url=None):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("boom access_token=SECRET123")
        return await real_publish(db, sp, text, image_url)

    monkeypatch.setattr(ps.social_posting_service, "publish", flaky)

    cid = await _campaign(client)
    ids = []
    async with AsyncSessionLocal() as db:
        for minutes in (2, 1):
            sp = SocialPost(
                campaign_id=cid, platform="telegram", status="scheduled",
                scheduled_at=datetime.utcnow() - timedelta(minutes=minutes),
            )
            db.add(sp)
            await db.flush()
            ids.append(sp.id)
        await db.commit()

    async with AsyncSessionLocal() as db:
        assert await ps.social_posting_service.publish_scheduled_due(db) == 2

    first, second = await _get_post(ids[0]), await _get_post(ids[1])
    assert first.status == "failed"
    assert "SECRET123" not in (first.error_message or "")
    assert second.status == "posted"


@pytest.mark.asyncio
async def test_worker_run_exits_immediately_when_scheduler_disabled(monkeypatch):
    from app import worker
    from app.services.posting import worker as posting_worker

    monkeypatch.setattr(worker.settings, "SCHEDULER_ENABLED", False)
    monkeypatch.setattr(
        posting_worker, "start_worker",
        lambda: (_ for _ in ()).throw(AssertionError("loops must not start")),
    )
    await asyncio.wait_for(worker.run(), timeout=5)


@pytest.mark.asyncio
async def test_worker_run_starts_loops_and_stops_on_event(monkeypatch):
    from app import worker
    from app.services.posting import worker as posting_worker

    started = asyncio.Event()

    async def fake_loop():
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(worker.settings, "SCHEDULER_ENABLED", True)
    monkeypatch.setattr(
        posting_worker, "start_worker",
        lambda: [asyncio.create_task(fake_loop(), name="fake")],
    )
    stop = asyncio.Event()
    runner = asyncio.create_task(worker.run(stop))
    await asyncio.wait_for(started.wait(), timeout=5)
    stop.set()
    await asyncio.wait_for(runner, timeout=5)


@pytest.mark.asyncio
async def test_lifespan_skips_in_process_loops_when_worker_is_external(monkeypatch):
    from app.core.config import settings
    from app.main import app as fastapi_app
    from app.services.posting import worker as posting_worker

    calls = []
    monkeypatch.setattr(posting_worker, "start_worker", lambda: calls.append(1) or [])
    monkeypatch.setattr(settings, "WORKER_IN_PROCESS", False)
    monkeypatch.setattr(settings, "USE_SQLITE_FALLBACK", True)
    monkeypatch.setattr(settings, "AI_PREWARM_ON_STARTUP", False)

    async with fastapi_app.router.lifespan_context(fastapi_app):
        pass
    assert calls == []


@pytest.mark.asyncio
async def test_publish_heartbeat_keeps_an_in_flight_post_from_being_swept(client, monkeypatch):
    """A long-running publish must look alive to another process's restart sweep."""
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting import posting_service as ps
    from app.services.posting.adapters import MockAdapter

    cid = await _campaign(client)
    async with AsyncSessionLocal() as db:
        row = SocialPost(campaign_id=cid, platform="telegram", status="posting")
        db.add(row)
        await db.commit()
        post_id = row.id
        # Claimed an hour ago (as a long retry sequence would be).
        await db.execute(
            update(SocialPost).where(SocialPost.id == post_id)
            .values(updated_at=datetime.utcnow() - timedelta(hours=1))
        )
        await db.commit()

    in_flight = asyncio.Event()
    release = asyncio.Event()

    class SlowAdapter(MockAdapter):
        async def post(self, payload):
            in_flight.set()
            await release.wait()
            return await super().post(payload)

    monkeypatch.setattr(ps, "_get_adapter", lambda platform: SlowAdapter(platform))

    async def run_publish():
        async with AsyncSessionLocal() as db:
            sp = await db.get(SocialPost, post_id)
            await ps.social_posting_service.publish(db, sp, "text", None)
            await db.commit()

    publisher = asyncio.create_task(run_publish())
    await asyncio.wait_for(in_flight.wait(), timeout=5)

    # Another process restarts and sweeps while the publish is mid-attempt.
    async with AsyncSessionLocal() as db:
        assert await ps.social_posting_service.fail_interrupted_posts(db, stale_after_seconds=60) == 0
    assert (await _get_post(post_id)).status == "posting"

    release.set()
    await asyncio.wait_for(publisher, timeout=10)
    assert (await _get_post(post_id)).status == "posted"
