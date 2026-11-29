"""Persistent, account-based login lockout (used by the frontend's owner login)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.core import security
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.models import LoginAttempt
from app.services import auth_attempts as svc

ACCT = "acct:" + "a" * 32


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _fail(keys, now=None):
    async with AsyncSessionLocal() as db:
        return await svc.record_failure(db, keys, now=now)


async def _check(keys, now=None):
    async with AsyncSessionLocal() as db:
        return await svc.check(db, keys, now=now)


@pytest.mark.asyncio
async def test_account_locks_after_the_limit_and_the_lock_expires():
    now = datetime.utcnow()
    for i in range(svc.MAX_FAILURES - 1):
        locked, _ = await _fail([ACCT], now=now)
        assert locked is False, f"attempt {i + 1} must not lock yet"
    locked, retry_after = await _fail([ACCT], now=now)
    assert locked is True
    assert 0 < retry_after <= svc.LOCK_SECONDS
    assert (await _check([ACCT], now=now))[0] is True

    later = now + timedelta(seconds=svc.LOCK_SECONDS + 1)
    assert (await _check([ACCT], now=later))[0] is False


@pytest.mark.asyncio
async def test_failures_outside_the_window_stop_counting():
    start = datetime.utcnow()
    for _ in range(svc.MAX_FAILURES - 1):
        await _fail([ACCT], now=start)
    # Long after the window, one more failure starts a fresh count instead of locking.
    locked, _ = await _fail([ACCT], now=start + timedelta(seconds=svc.WINDOW_SECONDS + 5))
    assert locked is False


@pytest.mark.asyncio
async def test_success_clears_account_and_client_counters_but_not_the_global_one():
    keys = [ACCT, "ip:10.0.0.1", "global"]
    for _ in range(3):
        await _fail(keys)
    async with AsyncSessionLocal() as db:
        await svc.record_success(db, keys)
        from sqlalchemy import select

        remaining = set((await db.execute(select(LoginAttempt.key))).scalars().all())
    assert remaining == {"global"}


@pytest.mark.asyncio
async def test_concurrent_failures_are_counted_atomically_across_callers():
    """Many instances failing at once must still reach the limit (no lost updates)."""
    results = await asyncio.gather(*[_fail([ACCT]) for _ in range(svc.MAX_FAILURES)])
    assert any(locked for locked, _ in results)
    assert (await _check([ACCT]))[0] is True


@pytest.mark.asyncio
async def test_global_ceiling_is_independent_of_any_one_account():
    for i in range(svc.GLOBAL_MAX_FAILURES):
        locked, _ = await _fail(["global", f"ip:10.0.{i // 250}.{i % 250 + 1}"])
    assert locked is True
    assert (await _check(["global"]))[0] is True
    assert (await _check([ACCT]))[0] is False  # an unrelated account key is not locked by itself


@pytest.mark.asyncio
async def test_lock_is_shared_state_not_per_process_memory():
    """A second 'instance' (fresh session, no shared memory) sees the same lock."""
    for _ in range(svc.MAX_FAILURES):
        await _fail([ACCT])
    async with AsyncSessionLocal() as other_instance:
        locked, _ = await svc.check(other_instance, [ACCT])
    assert locked is True


@pytest.mark.asyncio
async def test_old_idle_rows_are_pruned():
    async with AsyncSessionLocal() as db:
        db.add(LoginAttempt(key="ip:9.9.9.9", failures=2, window_started_at=datetime.utcnow() - timedelta(days=3)))
        await db.commit()
    await _fail([ACCT])
    async with AsyncSessionLocal() as db:
        from sqlalchemy import select

        keys = set((await db.execute(select(LoginAttempt.key))).scalars().all())
    assert "ip:9.9.9.9" not in keys


# ── HTTP surface ─────────────────────────────────────────────────────────────

def _auth(monkeypatch, key="app-secret"):
    monkeypatch.setattr(security.settings, "APP_ENV", "development")
    monkeypatch.setattr(security.settings, "APP_API_KEY", key)
    monkeypatch.setattr(security.settings, "ALLOW_INSECURE_DEV_AUTH", False)


@pytest.mark.asyncio
async def test_endpoints_require_the_app_key(client, monkeypatch):
    _auth(monkeypatch)
    for path in ("check", "failure", "success"):
        r = await client.post(f"/api/v1/auth/attempts/{path}", json={"keys": [ACCT]})
        assert r.status_code == 401
        r = await client.post(
            f"/api/v1/auth/attempts/{path}", json={"keys": [ACCT]}, headers={"X-App-API-Key": "wrong"}
        )
        assert r.status_code == 401


@pytest.mark.asyncio
async def test_endpoints_validate_keys_so_rows_cannot_be_created_freely(client, monkeypatch):
    _auth(monkeypatch)
    headers = {"X-App-API-Key": "app-secret"}
    for bad in (["not-a-key"], ["acct:UPPER-CASE"], ["ip:" + "1" * 60], [], ["global"] * 5, ["acct:" + "a" * 100]):
        r = await client.post("/api/v1/auth/attempts/failure", json={"keys": bad}, headers=headers)
        assert r.status_code == 422, bad


@pytest.mark.asyncio
async def test_http_flow_check_failure_lock_success(client, monkeypatch):
    _auth(monkeypatch)
    headers = {"X-App-API-Key": "app-secret"}
    body = {"keys": [ACCT, "global"]}

    assert (await client.post("/api/v1/auth/attempts/check", json=body, headers=headers)).json() == {
        "locked": False, "retry_after": 0,
    }
    for _ in range(svc.MAX_FAILURES - 1):
        assert (await client.post("/api/v1/auth/attempts/failure", json=body, headers=headers)).json()["locked"] is False
    locked = (await client.post("/api/v1/auth/attempts/failure", json=body, headers=headers)).json()
    assert locked["locked"] is True and locked["retry_after"] > 0
    assert (await client.post("/api/v1/auth/attempts/check", json=body, headers=headers)).json()["locked"] is True

    # Expire the lock the way time would, then a success wipes the account counter.
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(LoginAttempt).values(locked_until=datetime.utcnow() - timedelta(seconds=1))
        )
        await db.commit()
    assert (await client.post("/api/v1/auth/attempts/check", json=body, headers=headers)).json()["locked"] is False
    assert (await client.post("/api/v1/auth/attempts/success", json=body, headers=headers)).status_code == 200
