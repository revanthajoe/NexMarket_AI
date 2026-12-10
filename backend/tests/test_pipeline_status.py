"""Campaign pipeline status reflects real execution (heartbeat), not elapsed time."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import app
from app.services import pipeline_state as ps

CAMPAIGN_PAYLOAD = {
    "name": "Test Summer Sale", "product_name": "CloudNotes Pro",
    "description": "AI-powered note-taking app for professionals",
    "offer": "50% off annual subscription", "target_audience": "remote workers and students",
    "campaign_goal": "brand_awareness", "preferred_platform": "instagram", "budget": 500.0,
}
NOW = datetime(2026, 12, 3, 12, 0, 0)


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _new_campaign(client) -> str:
    return (await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)).json()["id"]


async def _set(cid, **values):
    from app.db.session import AsyncSessionLocal
    from app.models.models import Campaign

    async with AsyncSessionLocal() as db:
        c = await db.get(Campaign, cid)
        for k, v in values.items():
            setattr(c, k, v)
        await db.commit()


async def _row(cid) -> dict:
    from app.db.session import AsyncSessionLocal
    from app.models.models import Campaign

    async with AsyncSessionLocal() as db:
        c = await db.get(Campaign, cid)
        return {col.name: getattr(c, col.name) for col in Campaign.__table__.columns}


# ── pure derivation ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "status,pstate,started,beat,expected",
    [
        ("draft", None, None, None, "idle"),
        ("generating", "running", NOW - timedelta(minutes=45), NOW - timedelta(seconds=10), "running"),
        ("generating", "running", NOW - timedelta(minutes=45), NOW - timedelta(minutes=10), "stalled"),
        ("generating", "running", NOW - timedelta(minutes=1), None, "running"),
        ("generating", "running", NOW - timedelta(minutes=30), None, "stalled"),
        ("generating", None, None, None, "stalled"),
        ("failed", "failed", NOW, NOW, "failed"),
        ("failed", None, None, None, "failed"),
        ("posted", "completed", NOW, NOW, "completed"),
        ("ready", None, None, None, "completed"),
    ],
)
def test_derive_pipeline_state_matrix(status, pstate, started, beat, expected):
    assert ps.derive_pipeline_state(
        status=status, pipeline_state=pstate, started_at=started,
        last_heartbeat_at=beat, now=NOW, stalled_seconds=180,
    ) == expected


# ── polling is read-only ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_polling_does_not_fail_long_running_campaign_with_fresh_heartbeat(client):
    cid = await _new_campaign(client)
    now = datetime.utcnow()
    await _set(
        cid, status="generating", pipeline_run_id="r1", pipeline_owner="x", pipeline_state="running",
        pipeline_started_at=now - timedelta(minutes=25), last_heartbeat_at=now - timedelta(seconds=5),
        current_step="evaluate", updated_at=now - timedelta(minutes=25),
    )
    before = await _row(cid)
    for _ in range(6):
        body = (await client.get(f"/api/v1/n8n/status/{cid}")).json()
        assert body["status"] == "generating"
        assert body["pipeline_state"] == "running"
        assert body["current_step"] == "evaluate"
        assert body["elapsed_seconds"] >= 25 * 60
    assert await _row(cid) == before


@pytest.mark.asyncio
async def test_stalled_is_a_warning_and_recovers_on_next_heartbeat(client):
    cid = await _new_campaign(client)
    now = datetime.utcnow()
    run_id = await ps.claim_run(cid)
    await _set(cid, status="generating", last_heartbeat_at=now - timedelta(minutes=10))
    before = await _row(cid)
    for _ in range(3):
        body = (await client.get(f"/api/v1/n8n/status/{cid}")).json()
        assert body["pipeline_state"] == "stalled"
        assert body["status"] == "generating"
    assert await _row(cid) == before

    hb = ps.PipelineHeartbeat(cid, run_id)
    hb.step = "evaluate"
    await hb.beat()
    body = (await client.get(f"/api/v1/n8n/status/{cid}")).json()
    assert body["pipeline_state"] == "running" and body["current_step"] == "evaluate"


# ── heartbeat task ───────────────────────────────────────────────────────────

async def _beat_of(cid):
    return (await _row(cid))["last_heartbeat_at"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "exception", "cancel"])
async def test_heartbeat_beats_during_long_step_and_stops_afterwards(client, outcome):
    cid = await _new_campaign(client)
    run_id = await ps.claim_run(cid)
    await _set(cid, last_heartbeat_at=datetime.utcnow() - timedelta(minutes=30))
    hb = ps.PipelineHeartbeat(cid, run_id, interval=0.05)

    async def long_step():
        async with hb:
            await hb.set_step("evaluate")
            first = await _beat_of(cid)
            await asyncio.sleep(0.4)  # a long step; the loop keeps beating
            assert await _beat_of(cid) > first
            if outcome == "exception":
                raise RuntimeError("boom")
            if outcome == "cancel":
                await asyncio.sleep(30)

    if outcome == "exception":
        with pytest.raises(RuntimeError):
            await long_step()
    elif outcome == "cancel":
        task = asyncio.create_task(long_step())
        await asyncio.sleep(0.6)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await long_step()

    assert hb._task is None
    stopped_at = await _beat_of(cid)
    await asyncio.sleep(0.3)
    assert await _beat_of(cid) == stopped_at


# ── recovery ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_recovery_fails_only_orphaned_runs(client):
    from app.db.session import AsyncSessionLocal

    now = datetime.utcnow()
    dead, fresh, mine, legacy, idle = [await _new_campaign(client) for _ in range(5)]
    run = dict(status="generating", pipeline_state="running", pipeline_started_at=now - timedelta(hours=1))
    await _set(dead, **run, pipeline_run_id="a", pipeline_owner="old-boot", last_heartbeat_at=now - timedelta(minutes=30))
    await _set(fresh, **run, pipeline_run_id="b", pipeline_owner="other-replica", last_heartbeat_at=now - timedelta(seconds=15))
    await _set(mine, **run, pipeline_run_id="c", pipeline_owner="this-boot", last_heartbeat_at=now - timedelta(minutes=30))
    await _set(legacy, status="generating")

    async with AsyncSessionLocal() as db:
        assert await ps.recover_orphaned_pipelines(db, now=now, boot_id="this-boot") == 2

    r = await _row(dead)
    assert (r["status"], r["pipeline_state"], r["failure_reason"]) == ("failed", "failed", "interrupted by a server restart")
    assert r["pipeline_finished_at"] is not None
    assert (await _row(legacy))["status"] == "failed"
    assert (await _row(fresh))["pipeline_state"] == "running"
    assert (await _row(mine))["pipeline_state"] == "running"
    assert (await _row(idle))["pipeline_state"] is None
    body = (await client.get(f"/api/v1/n8n/status/{dead}")).json()
    assert body["pipeline_state"] == "failed" and body["failure_reason"] == "interrupted by a server restart"


@pytest.mark.asyncio
async def test_finishing_after_recovery_does_not_resurrect(client):
    from app.db.session import AsyncSessionLocal

    cid = await _new_campaign(client)
    run_id = await ps.claim_run(cid)
    await _set(cid, status="generating", last_heartbeat_at=datetime.utcnow() - timedelta(hours=1))
    async with AsyncSessionLocal() as db:
        assert await ps.recover_orphaned_pipelines(db, boot_id="another-boot") == 1
    assert await ps.finish_run(cid, run_id, "completed", final_status="posted") is False
    r = await _row(cid)
    assert (r["status"], r["pipeline_state"]) == ("failed", "failed")


@pytest.mark.asyncio
async def test_finish_run_failed_keeps_published_campaign_published(client):
    cid = await _new_campaign(client)
    run_id = await ps.claim_run(cid)
    await _set(cid, status="posted")
    assert await ps.finish_run(
        cid, run_id, "failed", reason="boom", final_status="failed",
        only_if_status_in=("generating", "draft", "failed"),
    )
    r = await _row(cid)
    assert (r["status"], r["pipeline_state"], r["failure_reason"]) == ("posted", "failed", "boom")


# ── trigger ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_duplicate_trigger_while_running_does_not_start_second_run(client):
    cid = await _new_campaign(client)
    run_id = await ps.claim_run(cid)
    assert await ps.claim_run(cid) is None  # atomic claim refuses while alive
    r = await client.post("/api/v1/n8n/trigger/campaign", json={"campaign_id": cid, "steps": []})
    assert r.status_code == 200 and r.json()["data"]["already_running"] is True
    row = await _row(cid)
    assert row["pipeline_run_id"] == run_id and row["pipeline_state"] == "running"


@pytest.mark.asyncio
async def test_trigger_runs_to_completion_and_stalled_run_can_be_rerun(client):
    cid = await _new_campaign(client)
    old = await ps.claim_run(cid)
    await _set(cid, last_heartbeat_at=datetime.utcnow() - timedelta(minutes=10))  # stalled
    r = await client.post("/api/v1/n8n/trigger/campaign", json={"campaign_id": cid, "steps": []})
    assert r.json()["status"] == "accepted" and "already_running" not in (r.json()["data"] or {})
    row = await _row(cid)
    assert row["pipeline_run_id"] != old
    assert (row["pipeline_state"], row["status"]) == ("completed", "draft")
    body = (await client.get(f"/api/v1/n8n/status/{cid}")).json()
    assert body["pipeline_state"] == "completed" and body["status"] == "draft"
