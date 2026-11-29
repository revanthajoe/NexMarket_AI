"""Dev-bypass opt-in (bug 10) and analytics authentication (bug 8)."""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.core import security
from app.core.config import Settings
from app.main import app


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _keys(monkeypatch, *, app_key="", n8n_key="", flag=False, env="development"):
    monkeypatch.setattr(security.settings, "APP_ENV", env)
    monkeypatch.setattr(security.settings, "APP_API_KEY", app_key)
    monkeypatch.setattr(security.settings, "N8N_API_KEY", n8n_key)
    monkeypatch.setattr(security.settings, "ALLOW_INSECURE_DEV_AUTH", flag)


@pytest.mark.asyncio
async def test_dev_without_opt_in_flag_fails_closed(monkeypatch):
    _keys(monkeypatch, flag=False)
    for call in (
        lambda: security.require_app_api_key(None, None),
        lambda: security.require_n8n_access(None, None),
        lambda: security.require_app_or_n8n_access(None, None, None),
    ):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_dev_with_opt_in_flag_allows_keyless_access(monkeypatch):
    _keys(monkeypatch, flag=True)
    await security.require_app_api_key(None, None)
    await security.require_n8n_access(None, None)
    await security.require_app_or_n8n_access(None, None, None)


@pytest.mark.asyncio
async def test_flag_does_not_bypass_when_a_key_is_configured(monkeypatch):
    _keys(monkeypatch, app_key="expected", flag=True)
    with pytest.raises(HTTPException):
        await security.require_app_api_key(None, None)


def test_insecure_dev_auth_rejected_outside_development():
    with pytest.raises(ValueError, match="ALLOW_INSECURE_DEV_AUTH"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="s" * 40,
            N8N_API_KEY="n" * 40,
            TELEGRAM_WEBHOOK_SECRET="t" * 20,
            APP_API_KEY="a" * 40,
            ALLOW_INSECURE_DEV_AUTH=True,
            ALLOW_INSECURE_WEBHOOKS=False,
            USE_SQLITE_FALLBACK=False,
            _env_file=None,
        )


@pytest.mark.asyncio
async def test_analytics_requires_a_valid_key(client, monkeypatch):
    _keys(monkeypatch, app_key="app-secret", n8n_key="n8n-secret", flag=False)

    assert (await client.get("/api/v1/analytics/dashboard")).status_code == 401
    assert (await client.get(
        "/api/v1/analytics/dashboard", headers={"X-App-API-Key": "wrong"}
    )).status_code == 401
    assert (await client.get(
        "/api/v1/analytics/dashboard", headers={"X-App-API-Key": "app-secret"}
    )).status_code == 200
    assert (await client.get(
        "/api/v1/analytics/dashboard", headers={"X-N8N-API-Key": "n8n-secret"}
    )).status_code == 200
    assert (await client.get(
        "/api/v1/analytics/dashboard", headers={"Authorization": "Bearer app-secret"}
    )).status_code == 200


def test_every_api_route_declares_an_auth_dependency():
    """No /api/v1 route may be reachable without any credential check.

    Add a new route without a `require_*` dependency and this fails. The static
    poster mount (needed unauthenticated so Meta can fetch media) is not an API route.
    """
    from fastapi.routing import APIRoute

    unguarded = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/v1"):
            continue
        names = [getattr(d.call, "__name__", "") for d in route.dependant.dependencies]
        if not any(name.startswith("require_") for name in names):
            unguarded.append(f"{sorted(route.methods)} {route.path}")
    assert unguarded == [], f"routes without an auth dependency: {unguarded}"


@pytest.mark.asyncio
async def test_read_routes_reject_missing_key_and_accept_app_or_n8n_key(client, monkeypatch):
    _keys(monkeypatch, app_key="app-secret", n8n_key="n8n-secret", flag=False)
    for path in ("/api/v1/campaigns/", "/api/v1/posting/integrations/status"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers={"X-App-API-Key": "app-secret"})).status_code == 200
        assert (await client.get(path, headers={"X-N8N-API-Key": "n8n-secret"})).status_code == 200


@pytest.mark.asyncio
async def test_frontend_can_start_and_poll_a_pipeline_with_the_app_key(client, monkeypatch):
    """"Run Pipeline" in the UI sends the app key (via the proxy); it used to get 401 (n8n key only)."""
    _keys(monkeypatch, app_key="app-secret", n8n_key="n8n-secret", flag=False)
    body = {"campaign_id": "does-not-exist", "steps": ["post"], "execution_id": "t"}

    assert (await client.post("/api/v1/n8n/trigger/campaign", json=body)).status_code == 401
    for header in ({"X-App-API-Key": "app-secret"}, {"X-N8N-API-Key": "n8n-secret"}):
        # auth passes; the unknown campaign is then a 404 rather than a 401
        assert (await client.post("/api/v1/n8n/trigger/campaign", json=body, headers=header)).status_code == 404
        assert (await client.get("/api/v1/n8n/status/does-not-exist", headers=header)).status_code == 404
    assert (await client.get("/api/v1/n8n/status/does-not-exist")).status_code == 401
    # the genuinely n8n-only endpoints still reject the app key
    assert (
        await client.post("/api/v1/posting/scheduled/run", headers={"X-App-API-Key": "app-secret"})
    ).status_code == 401


@pytest.mark.asyncio
async def test_frontend_can_sync_engagement_metrics_with_the_app_key(client, monkeypatch):
    """The Analytics and Posting pages' "Sync Engagement" button sends the app key (it got 401)."""
    _keys(monkeypatch, app_key="app-secret", n8n_key="n8n-secret", flag=False)
    url = "/api/v1/posting/metrics/sync/does-not-exist"
    assert (await client.post(url)).status_code == 401
    assert (await client.post(url, headers={"X-App-API-Key": "app-secret"})).status_code == 404
    assert (await client.post(url, headers={"X-N8N-API-Key": "n8n-secret"})).status_code == 404

