"""Instagram / Facebook live-readiness: Graph version, public image URLs, pre-flight checks, AI label, account status.

No test here touches the network: Meta calls go through httpx.MockTransport, and the secrets are fakes.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.services.posting import meta
from app.services.posting import posting_service as ps
from app.services.posting.adapters import FacebookAdapter, InstagramAdapter, PostPayload

TOKEN = "EAAB-fake-token-1234567890"
SECRET = "fake-app-secret-abcdef"


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    meta.clear_status_cache()
    monkeypatch.setattr(settings, "META_ACCESS_TOKEN", TOKEN)
    monkeypatch.setattr(settings, "META_APP_SECRET", SECRET)
    monkeypatch.setattr(settings, "META_APP_ID", "1234567890")
    monkeypatch.setattr(settings, "META_IG_USER_ID", "17841000000000000")
    monkeypatch.setattr(settings, "META_PAGE_ID", "100000000000000")
    yield
    meta.clear_status_cache()


def _png(directory, name, size):
    path = directory / name
    Image.new("RGB", size, (120, 80, 200)).save(path)
    return path


# ── Graph version ─────────────────────────────────────────────────────────────

def test_graph_base_uses_the_configured_version(monkeypatch):
    monkeypatch.setattr(settings, "META_GRAPH_VERSION", "v26.0")
    assert meta.graph_base() == "https://graph.facebook.com/v26.0"
    monkeypatch.setattr(settings, "META_GRAPH_VERSION", "27.0")        # missing "v" is tolerated
    assert meta.graph_base() == "https://graph.facebook.com/v27.0"


def test_adapters_build_their_base_from_the_setting(monkeypatch):
    monkeypatch.setattr(settings, "META_GRAPH_VERSION", "v30.0")
    assert InstagramAdapter("t", "1")._base.endswith("/v30.0")
    assert FacebookAdapter("t", "1")._base.endswith("/v30.0")
    assert "v19.0" not in InstagramAdapter("t", "1")._base


# ── public image URL ──────────────────────────────────────────────────────────

def test_poster_url_is_readdressed_under_the_public_base(monkeypatch):
    monkeypatch.setattr(settings, "APP_API_KEY", "poster-media-test")
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "https://abc.trycloudflare.com/static/")
    url, err = meta.public_image_url("http://localhost:8000/static/posters/final_a1_lamp.png")
    assert err is None
    assert url.startswith("https://abc.trycloudflare.com/static/posters/final_a1_lamp.png?expires=")
    assert "&signature=" in url


@pytest.mark.parametrize("stored", [
    "http://localhost:8000/static/posters/x.png",
    "http://127.0.0.1:8000/static/posters/x.png",
    "http://192.168.1.20:8000/static/posters/x.png",
    "http://my-pc.local/static/posters/x.png",
])
def test_private_hosts_are_refused_when_no_public_base_is_set(monkeypatch, stored):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "")
    url, err = meta.public_image_url(stored)
    assert url is None and "not publicly reachable" in err and "Nothing was sent" in err


def test_a_public_base_that_is_itself_private_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "http://localhost:9000/static")
    url, err = meta.public_image_url("http://localhost:8000/static/posters/x.png")
    assert url is None and err


def test_plain_http_public_url_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "http://example.com/static")
    url, err = meta.public_image_url("http://localhost:8000/static/posters/x.png")
    assert url is None and "https" in err


def test_already_public_https_url_without_a_base_is_kept(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "")
    url, err = meta.public_image_url("https://cdn.example.com/static/posters/x.png")
    assert (url, err) == ("https://cdn.example.com/static/posters/x.png", None)


def test_no_image_is_not_an_error():
    assert meta.public_image_url(None) == (None, None)


# ── Instagram pre-flight ──────────────────────────────────────────────────────

def test_instagram_needs_an_image():
    assert "requires an image" in meta.preflight_error("instagram", "hi", None)


def test_instagram_caption_and_hashtag_limits():
    url = "https://x.example/static/posters/none.png"
    assert "2200" in meta.preflight_error("instagram", "a" * 2201, url)
    assert meta.preflight_error("instagram", "a" * 2200, url) is None
    many = " ".join(f"#tag{i}" for i in range(31))
    assert "30 hashtags" in meta.preflight_error("instagram", many, url)
    assert meta.preflight_error("instagram", " ".join(f"#tag{i}" for i in range(30)), url) is None


@pytest.mark.parametrize("size,ok", [
    ((1080, 1080), True),       # 1:1
    ((1080, 1350), True),       # 4:5
    ((1200, 630), True),        # 1.91:1
    ((1280, 720), True),        # 16:9 = 1.78
    ((1080, 1920), False),      # 9:16 story
    ((1900, 600), False),       # 3.17:1
    ((300, 300), False),        # too narrow
])
def test_instagram_image_shape(tmp_path, monkeypatch, size, ok):
    monkeypatch.setattr(settings, "POSTER_UPLOAD_DIR", str(tmp_path))
    _png(tmp_path, "p.png", size)
    result = meta.preflight_error("instagram", "caption", "https://x.example/static/posters/p.png")
    assert (result is None) is ok, result


def test_preflight_ignores_other_platforms_and_unmeasurable_images():
    assert meta.preflight_error("facebook", "a" * 5000, "https://x.example/p.png") is None
    assert meta.preflight_error("telegram", "x", None) is None
    assert meta.preflight_error("instagram", "ok", "https://x.example/static/posters/not-on-this-server.png") is None


# ── publish() integration (live mode, adapter faked, no network) ──────────────

@pytest.fixture
def live(monkeypatch, tmp_path):
    from app.services.posting.adapters import MockAdapter

    sent: list[PostPayload] = []

    def fake(platform):
        adapter = MockAdapter(platform)
        original = adapter.post

        async def post(payload):
            sent.append(payload)
            return await original(payload)

        adapter.post = post
        return adapter

    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(settings, "LIVE_PUBLISHING_ENABLED", True)
    monkeypatch.setattr(settings, "LIVE_POST_DAILY_CAP", -1)
    monkeypatch.setattr(settings, "LIVE_POST_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(settings, "POSTER_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(ps, "_credentials_present", lambda platform: True)
    monkeypatch.setattr(ps, "_get_adapter", fake)
    return sent


async def _post_row(platform):
    from app.db.session import AsyncSessionLocal
    from app.models.models import Campaign, SocialPost

    async with AsyncSessionLocal() as db:
        c = Campaign(name="Meta", product_name="Lamp", description="A smart lamp for desks",
                     offer="20% off", target_audience="Everyone", campaign_goal="sales", preferred_platform=platform)
        db.add(c)
        await db.flush()
        row = SocialPost(campaign_id=c.id, platform=platform, status="posting")
        db.add(row)
        await db.commit()
        return row.id


async def _publish(row_id, text, image_url):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, row_id)
        await ps.social_posting_service.publish(db, row, text, image_url)
        await db.refresh(row)
        return row.status, row.error_message, (row.response_payload or {})


@pytest.mark.asyncio
async def test_localhost_image_is_refused_before_the_adapter_is_called(live, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "")
    for platform in ("instagram", "facebook"):
        row = await _post_row(platform)
        status, error, payload = await _publish(row, "hello", "http://localhost:8000/static/posters/x.png")
        assert status == "failed" and "not publicly reachable" in error
        assert payload.get("delivery") != "unconfirmed"        # nothing was sent: a definite failure
    assert live == []


@pytest.mark.asyncio
async def test_public_url_is_what_the_adapter_receives(live, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_API_KEY", "poster-media-test")
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "https://pub.example.com/static")
    _png(tmp_path, "x.png", (1080, 1080))
    row = await _post_row("facebook")
    status, _error, _payload = await _publish(row, "hello", "http://localhost:8000/static/posters/x.png")
    assert status == "posted"
    assert len(live) == 1
    assert live[0].image_url.startswith("https://pub.example.com/static/posters/x.png?expires=")


@pytest.mark.asyncio
async def test_telegram_is_not_rewritten_or_refused(live, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "")
    row = await _post_row("telegram")
    status, _e, _p = await _publish(row, "hello", "http://localhost:8000/static/posters/x.png")
    assert status == "posted"
    assert [p.image_url for p in live] == ["http://localhost:8000/static/posters/x.png"]


@pytest.mark.asyncio
async def test_instagram_preflight_failure_sends_nothing(live, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_API_KEY", "poster-media-test")
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "https://pub.example.com/static")
    _png(tmp_path, "story.png", (1080, 1920))
    row = await _post_row("instagram")
    status, error, _p = await _publish(row, "hello", "http://localhost:8000/static/posters/story.png")
    assert status == "failed" and "ratio" in error
    assert live == []


@pytest.mark.asyncio
async def test_mock_mode_skips_all_of_this(monkeypatch):
    assert settings.SOCIAL_MODE == "mock"
    row = await _post_row("instagram")
    status, _e, _p = await _publish(row, "hello", "http://localhost:8000/static/posters/x.png")
    assert status == "posted"


# ── Instagram container parameters ────────────────────────────────────────────

def _mock_graph(monkeypatch, handler):
    real = httpx.AsyncClient

    class Patched(real):
        def __init__(self, *a, **k):
            k["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **k)

    monkeypatch.setattr(httpx, "AsyncClient", Patched)


@pytest.mark.asyncio
@pytest.mark.parametrize("label,expected", [(True, "true"), (False, None)])
async def test_instagram_container_carries_the_ai_label_when_enabled(monkeypatch, label, expected):
    monkeypatch.setattr(settings, "INSTAGRAM_AI_LABEL", label)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request):
        seen.append(request)
        path = request.url.path
        if path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "post1"})
        if path.endswith("/media"):
            return httpx.Response(200, json={"id": "container1"})
        if path.endswith("/container1"):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        return httpx.Response(200, json={"permalink": "https://www.instagram.com/p/abc/"})

    _mock_graph(monkeypatch, handler)
    adapter = InstagramAdapter(TOKEN, "17841000000000000")
    result = await adapter.post(PostPayload("caption", "https://pub.example.com/static/posters/x.png"))
    assert result.success, result.error
    create = next(r for r in seen if r.url.path.endswith("/media") and r.method == "POST")
    assert create.url.params.get("is_ai_generated") == expected
    assert create.url.params["image_url"] == "https://pub.example.com/static/posters/x.png"
    assert "/v26.0/" in str(create.url)


# ── connected-account status ──────────────────────────────────────────────────

def _graph_handler(valid=True, fail_page=False):
    def handler(request: httpx.Request):
        path = request.url.path
        if path.endswith("/debug_token"):
            return httpx.Response(200, json={"data": {"is_valid": valid, "expires_at": 0,
                                                      "scopes": ["pages_manage_posts", "instagram_content_publish"]}})
        if path.endswith("/content_publishing_limit"):
            return httpx.Response(200, json={"data": [{"quota_usage": 3, "config": {"quota_total": 50}}]})
        if "100000000000000" in path:
            if fail_page:
                return httpx.Response(400, json={"error": {"message": f"Invalid OAuth access token {TOKEN}"}})
            return httpx.Response(200, json={"id": "100000000000000", "name": "NexMarket Test Page"})
        return httpx.Response(200, json={"id": "17841000000000000", "username": "nexmarket_test"})

    return handler


@pytest.mark.asyncio
async def test_account_status_reports_account_token_and_quota_without_secrets(monkeypatch):
    _mock_graph(monkeypatch, _graph_handler())
    fb = await meta.account_status("facebook")
    ig = await meta.account_status("instagram")
    assert fb["account"]["name"] == "NexMarket Test Page"
    assert ig["account"]["username"] == "nexmarket_test"
    assert ig["publishing_quota"] == {"used": 3, "total": 50}
    assert ig["token"]["valid"] is True and ig["token"]["never_expires"] is True
    assert "instagram_content_publish" in ig["token"]["scopes"]
    blob = repr((fb, ig))
    assert TOKEN not in blob and SECRET not in blob


@pytest.mark.asyncio
async def test_account_status_errors_are_reported_and_redacted(monkeypatch):
    _mock_graph(monkeypatch, _graph_handler(fail_page=True))
    fb = await meta.account_status("facebook")
    assert "error" in fb and TOKEN not in repr(fb)


@pytest.mark.asyncio
async def test_account_status_is_cached(monkeypatch):
    calls = {"n": 0}
    inner = _graph_handler()

    def counting(request):
        calls["n"] += 1
        return inner(request)

    _mock_graph(monkeypatch, counting)
    await meta.account_status("facebook")
    first = calls["n"]
    await meta.account_status("facebook")
    assert calls["n"] == first
    await meta.account_status("facebook", force=True)
    assert calls["n"] > first


@pytest.mark.asyncio
async def test_without_app_credentials_token_details_are_explained(monkeypatch):
    monkeypatch.setattr(settings, "META_APP_SECRET", "")
    _mock_graph(monkeypatch, _graph_handler())
    fb = await meta.account_status("facebook")
    assert "token" not in fb and "META_APP_ID" in fb["token_note"]


@pytest.mark.asyncio
async def test_platform_status_includes_details_only_for_live_configured_meta_platforms(monkeypatch):
    _mock_graph(monkeypatch, _graph_handler())
    monkeypatch.setattr(settings, "SOCIAL_MODE", "live")
    monkeypatch.setattr(ps, "_credentials_present", lambda platform: platform in ("instagram", "facebook"))
    status = await ps.social_posting_service.platform_status()
    assert status["facebook"]["details"]["account"]["name"] == "NexMarket Test Page"
    assert status["instagram"]["details"]["account"]["username"] == "nexmarket_test"
    assert "details" not in status["telegram"]
    assert TOKEN not in repr(status)
