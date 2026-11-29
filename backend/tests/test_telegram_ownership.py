"""Telegram: one polling owner across processes, and fail-closed webhook credentials."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.core import security
from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.main import app
from app.models.models import WorkerLease
from app.services.posting import lease, worker


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── Webhook credentials ──────────────────────────────────────────────────────

def _webhook_settings(monkeypatch, *, secret="", env="development", insecure=False):
    monkeypatch.setattr(settings, "TELEGRAM_WEBHOOK_SECRET", secret)
    monkeypatch.setattr(settings, "APP_ENV", env)
    monkeypatch.setattr(settings, "ALLOW_INSECURE_WEBHOOKS", insecure)


@pytest.mark.asyncio
async def test_webhook_with_configured_secret_rejects_missing_and_invalid_accepts_valid(monkeypatch):
    _webhook_settings(monkeypatch, secret="s3cret-token-value")
    for supplied in (None, "", "wrong"):
        with pytest.raises(HTTPException) as exc:
            await security.require_telegram_webhook_secret(supplied)
        assert exc.value.status_code == 401
    await security.require_telegram_webhook_secret("s3cret-token-value")


@pytest.mark.asyncio
async def test_configured_secret_is_never_bypassed_by_the_insecure_flag(monkeypatch):
    _webhook_settings(monkeypatch, secret="s3cret-token-value", insecure=True)
    with pytest.raises(HTTPException):
        await security.require_telegram_webhook_secret(None)
    with pytest.raises(HTTPException):
        await security.require_telegram_webhook_secret("wrong")


@pytest.mark.asyncio
async def test_no_secret_fails_closed_unless_development_and_flag_are_both_set(monkeypatch):
    # development, no secret, flag OFF -> rejected (this used to be accepted)
    _webhook_settings(monkeypatch, secret="", env="development", insecure=False)
    with pytest.raises(HTTPException) as exc:
        await security.require_telegram_webhook_secret(None)
    assert exc.value.status_code == 401

    # development, no secret, flag ON -> explicit local opt-in
    _webhook_settings(monkeypatch, secret="", env="development", insecure=True)
    await security.require_telegram_webhook_secret(None)

    # the flag means nothing outside development
    for env in ("staging", "production"):
        _webhook_settings(monkeypatch, secret="", env=env, insecure=True)
        with pytest.raises(HTTPException):
            await security.require_telegram_webhook_secret(None)


@pytest.mark.asyncio
async def test_webhook_endpoint_enforces_credentials(client, monkeypatch):
    body = {"update_id": 1, "message": {"message_id": 1, "chat": {"id": -1}, "date": 1}}
    _webhook_settings(monkeypatch, secret="s3cret-token-value")

    assert (await client.post("/api/v1/posting/telegram/webhook", json=body)).status_code == 401
    bad = {"X-Telegram-Bot-Api-Secret-Token": "wrong"}
    assert (await client.post("/api/v1/posting/telegram/webhook", json=body, headers=bad)).status_code == 401
    good = {"X-Telegram-Bot-Api-Secret-Token": "s3cret-token-value"}
    assert (await client.post("/api/v1/posting/telegram/webhook", json=body, headers=good)).status_code == 200

    _webhook_settings(monkeypatch, secret="", env="development", insecure=False)
    assert (await client.post("/api/v1/posting/telegram/webhook", json=body)).status_code == 401


def test_production_rejects_the_insecure_webhook_flag():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="ALLOW_INSECURE_WEBHOOKS"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="s" * 40,
            N8N_API_KEY="n" * 40,
            TELEGRAM_WEBHOOK_SECRET="t" * 20,
            APP_API_KEY="a" * 40,
            ALLOW_INSECURE_DEV_AUTH=False,
            ALLOW_INSECURE_WEBHOOKS=True,
            USE_SQLITE_FALLBACK=False,
            _env_file=None,
        )


# ── Polling lease ────────────────────────────────────────────────────────────

async def _acquire(owner, ttl=60, now=None):
    async with AsyncSessionLocal() as db:
        return await lease.acquire_or_renew(db, "telegram-poller", owner, ttl, now=now)


@pytest.mark.asyncio
async def test_lease_has_a_single_owner_who_can_renew_and_release():
    assert await _acquire("owner-a") is True
    assert await _acquire("owner-b") is False          # held and still valid
    assert await _acquire("owner-a") is True           # the owner renews

    async with AsyncSessionLocal() as db:
        assert await lease.current_owner(db, "telegram-poller") == "owner-a"
        await lease.release(db, "telegram-poller", "owner-b")   # a non-owner cannot release it
        assert await lease.current_owner(db, "telegram-poller") == "owner-a"
        await lease.release(db, "telegram-poller", "owner-a")
        assert await lease.current_owner(db, "telegram-poller") is None

    assert await _acquire("owner-b") is True


@pytest.mark.asyncio
async def test_expired_lease_is_taken_over():
    past = datetime.utcnow() - timedelta(minutes=5)
    assert await _acquire("dead-owner", ttl=60, now=past) is True   # expired 4 minutes ago
    assert await _acquire("new-owner") is True
    async with AsyncSessionLocal() as db:
        assert await lease.current_owner(db, "telegram-poller") == "new-owner"


@pytest.mark.asyncio
async def test_concurrent_acquirers_produce_exactly_one_owner():
    results = await asyncio.gather(*[_acquire(f"owner-{i}") for i in range(6)])
    assert results.count(True) == 1


# ── The polling loop honours the lease ───────────────────────────────────────

class _FakeTelegram:
    instances: list = []

    def __init__(self, *_args):
        self.enable_calls = 0
        self.update_calls = 0
        _FakeTelegram.instances.append(self)

    async def enable_long_polling(self):
        self.enable_calls += 1

    async def get_updates(self, offset=None, timeout_seconds=20):
        self.update_calls += 1
        await asyncio.sleep(0)  # like a real long-poll: always yield to the event loop
        return []


@pytest.fixture
def fake_polling(monkeypatch):
    _FakeTelegram.instances = []
    monkeypatch.setattr(worker, "TelegramAdapter", _FakeTelegram)
    real_sleep = asyncio.sleep

    async def quick(_seconds):
        await real_sleep(0.01)

    monkeypatch.setattr(worker.asyncio, "sleep", quick)
    return real_sleep


async def _stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_process_that_does_not_hold_the_lease_never_polls(fake_polling):
    assert await _acquire("someone-else", ttl=3600) is True

    task = asyncio.create_task(worker._telegram_updates_loop())
    try:
        await fake_polling(0.3)
        (adapter,) = _FakeTelegram.instances
        assert adapter.enable_calls == 0 and adapter.update_calls == 0

        # The owner's lease expires; this process takes over and starts polling.
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(WorkerLease)
                .where(WorkerLease.name == "telegram-poller")
                .values(expires_at=datetime.utcnow() - timedelta(seconds=1))
            )
            await db.commit()
        await fake_polling(0.3)
        assert adapter.enable_calls == 1 and adapter.update_calls >= 1
    finally:
        await _stop(task)

    async with AsyncSessionLocal() as db:
        assert await lease.current_owner(db, "telegram-poller") is None, "released on shutdown"


@pytest.mark.asyncio
async def test_two_loops_in_one_database_poll_from_exactly_one_of_them(fake_polling):
    """In-process API loop and standalone worker loop: only one may poll."""
    first = asyncio.create_task(worker._telegram_updates_loop())
    second = asyncio.create_task(worker._telegram_updates_loop())
    try:
        await fake_polling(0.4)
        pollers = [a for a in _FakeTelegram.instances if a.update_calls > 0]
        assert len(_FakeTelegram.instances) == 2
        assert len(pollers) == 1, "two consumers would fight over Telegram updates"
    finally:
        await _stop(first)
        await _stop(second)
