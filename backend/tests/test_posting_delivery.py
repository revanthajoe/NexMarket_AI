"""Ambiguous publish outcomes: reconcile where the platform allows, never blindly re-send.

An ambiguous failure is one where the platform may already have published the post
(a timeout reading its answer, a 5xx, a crash after the request was sent). None of
these platforms guarantees exactly-once publishing; these tests pin the behaviour we
do promise: no automatic duplicate after an unresolved ambiguous outcome.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services.posting import posting_service as ps
from app.services.posting.adapters import (
    FacebookAdapter,
    InstagramAdapter,
    MockAdapter,
    TelegramAdapter,
)

CAMPAIGN_PAYLOAD = {
    "name": "Delivery Test",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for ambiguous delivery handling",
    "offer": "50% off",
    "target_audience": "testers",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram",
    "budget": 100.0,
}
TEXT = "Launch day: CloudNotes Pro is 50% off"


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def _no_sleeping(monkeypatch):
    real_sleep = asyncio.sleep

    async def fast(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(ps.asyncio, "sleep", fast)


_REAL_ASYNC_CLIENT = httpx.AsyncClient  # captured once: _serve may be called repeatedly


def _serve(monkeypatch, handler):
    """Route every httpx.AsyncClient the adapters create through `handler`."""

    def factory(**kwargs):
        kwargs.pop("transport", None)
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


async def _new_post(client, platform):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    created = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = created.json()["id"]
    async with AsyncSessionLocal() as db:
        row = SocialPost(campaign_id=cid, platform=platform, status="posting")
        db.add(row)
        await db.commit()
        return row.id


async def _publish(post_id, adapter, monkeypatch, image_url="https://example.com/p.png"):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    monkeypatch.setattr(ps, "_get_adapter", lambda platform: adapter)
    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, post_id)
        await ps.social_posting_service.publish(db, row, TEXT, image_url)
        await db.commit()
    return await _load(post_id)


async def _load(post_id):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost

    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, post_id)
        db.expunge(row)
        return row


class _CountingAdapter(MockAdapter):
    """Mock adapter whose post() raises a chosen exception and counts calls."""

    def __init__(self, error):
        super().__init__("telegram")
        self.error = error
        self.calls = 0

    async def post(self, payload):
        self.calls += 1
        raise self.error


# ── Exceptions: which are ambiguous? ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_read_timeout_after_send_is_not_retried_and_is_marked_unconfirmed(client, monkeypatch):
    adapter = _CountingAdapter(httpx.ReadTimeout("response never arrived"))
    row = await _publish(await _new_post(client, "telegram"), adapter, monkeypatch)

    assert adapter.calls == 1, "an ambiguous outcome must not be retried automatically"
    assert row.status == "failed"
    assert row.response_payload["delivery"] == "unconfirmed"
    assert "unconfirmed" in row.error_message.lower()


@pytest.mark.asyncio
async def test_connect_error_means_nothing_was_sent_so_it_is_retried(client, monkeypatch):
    adapter = _CountingAdapter(httpx.ConnectError("refused"))
    row = await _publish(await _new_post(client, "telegram"), adapter, monkeypatch)

    assert adapter.calls == ps.MAX_RETRIES + 1
    assert row.status == "failed"
    assert (row.response_payload or {}).get("delivery") != "unconfirmed"


@pytest.mark.asyncio
async def test_http_5xx_is_ambiguous_but_4xx_is_a_definite_rejection(client, monkeypatch):
    calls = {"n": 0}

    def server_error(request):
        calls["n"] += 1
        return httpx.Response(502, json={"ok": False, "description": "bad gateway"})

    _serve(monkeypatch, server_error)
    row = await _publish(
        await _new_post(client, "telegram"), TelegramAdapter("tok", "1"), monkeypatch, image_url=None
    )
    assert calls["n"] == 1
    assert row.response_payload["delivery"] == "unconfirmed"

    calls["n"] = 0

    def rejected(request):
        calls["n"] += 1
        return httpx.Response(400, json={"ok": False, "description": "chat not found"})

    _serve(monkeypatch, rejected)
    row = await _publish(
        await _new_post(client, "telegram"), TelegramAdapter("tok", "1"), monkeypatch, image_url=None
    )
    assert calls["n"] == ps.MAX_RETRIES + 1
    assert (row.response_payload or {}).get("delivery") != "unconfirmed"


# ── Instagram: the two-step flow ─────────────────────────────────────────────

class _InstagramServer:
    """Minimal Graph API double with switches for the failure we want to simulate."""

    def __init__(self, publish_outcomes, status_after_failure="FINISHED", status_fails=False,
                 permalink_fails=False):
        self.publish_outcomes = list(publish_outcomes)  # "ok" | "lost" (published, answer lost) | "timeout"
        self.status_after_failure = status_after_failure
        self.status_fails = status_fails
        self.permalink_fails = permalink_fails
        self.containers_created = 0
        self.publish_calls = 0
        self.published = False

    def __call__(self, request):
        path = request.url.path
        if request.method == "POST" and path.endswith("/media"):
            self.containers_created += 1
            return httpx.Response(200, json={"id": f"container-{self.containers_created}"})
        if request.method == "POST" and path.endswith("/media_publish"):
            self.publish_calls += 1
            outcome = self.publish_outcomes.pop(0)
            if outcome == "ok":
                self.published = True
                return httpx.Response(200, json={"id": "media-1"})
            if outcome == "lost":
                self.published = True
            raise httpx.ReadTimeout("answer lost", request=request)
        if path.endswith("/media") and request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "media-77", "caption": TEXT, "permalink": "https://instagram.com/p/xyz"},
            ]})
        if "/container-" in path and request.method == "GET":
            if self.status_fails and self.publish_calls:
                return httpx.Response(500, json={"error": {"message": "boom"}})
            if self.published:
                return httpx.Response(200, json={"status_code": "PUBLISHED"})
            if not self.publish_calls or not path.endswith("/container-1"):
                return httpx.Response(200, json={"status_code": "FINISHED"})
            # Only the first container is affected by the simulated failure.
            return httpx.Response(200, json={"status_code": self.status_after_failure})
        if path.endswith("/media-1") and request.method == "GET":
            if self.permalink_fails:
                raise httpx.ReadTimeout("slow permalink", request=request)
            return httpx.Response(200, json={"permalink": "https://instagram.com/p/abc"})
        return httpx.Response(404, json={"error": {"message": f"unexpected {request.method} {path}"}})


@pytest.mark.asyncio
async def test_instagram_permalink_failure_after_publish_does_not_cause_a_duplicate(client, monkeypatch):
    server = _InstagramServer(["ok"], permalink_fails=True)
    _serve(monkeypatch, server)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert row.status == "posted"
    assert server.publish_calls == 1
    assert row.platform_post_id == "media-1"


@pytest.mark.asyncio
async def test_instagram_lost_publish_answer_is_reconciled_from_container_status(client, monkeypatch):
    server = _InstagramServer(["lost"])  # Meta published, but we never saw the answer
    _serve(monkeypatch, server)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert row.status == "posted"
    assert server.publish_calls == 1, "reconciled instead of publishing again"
    assert row.platform_post_id == "media-77"
    assert row.response_payload.get("reconciled") is True


@pytest.mark.asyncio
async def test_instagram_unpublished_container_is_reused_not_recreated_on_retry(client, monkeypatch):
    server = _InstagramServer(["timeout", "ok"], status_after_failure="FINISHED")
    _serve(monkeypatch, server)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert row.status == "posted"
    assert server.containers_created == 1
    assert server.publish_calls == 2


@pytest.mark.asyncio
async def test_instagram_expired_container_gets_a_fresh_one_on_retry(client, monkeypatch):
    server = _InstagramServer(["timeout", "ok"], status_after_failure="EXPIRED")
    _serve(monkeypatch, server)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert row.status == "posted"
    assert server.containers_created == 2


@pytest.mark.asyncio
async def test_instagram_unanswered_status_lookup_stops_retries_as_unconfirmed(client, monkeypatch):
    server = _InstagramServer(["timeout", "ok"], status_fails=True)
    _serve(monkeypatch, server)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert server.publish_calls == 1
    assert row.status == "failed"
    assert row.response_payload["delivery"] == "unconfirmed"


@pytest.mark.asyncio
async def test_instagram_failure_before_publish_is_safe_to_retry(client, monkeypatch):
    attempts = {"n": 0}

    def handler(request):
        path = request.url.path
        if request.method == "POST" and path.endswith("/media"):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise httpx.ReadTimeout("container create timed out", request=request)
            return httpx.Response(200, json={"id": "container-1"})
        if request.method == "POST" and path.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "media-1"})
        if "/container-" in path:
            return httpx.Response(200, json={"status_code": "FINISHED"})
        return httpx.Response(200, json={"permalink": "https://instagram.com/p/abc"})

    _serve(monkeypatch, handler)
    row = await _publish(
        await _new_post(client, "instagram"), InstagramAdapter("tok", "ig1"), monkeypatch
    )
    assert row.status == "posted", "nothing could have been published before media_publish"
    assert attempts["n"] == 2


# ── Facebook: best-effort lookup ─────────────────────────────────────────────

def _facebook_server(found, calls):
    def handler(request):
        if request.method == "POST":
            calls["posts"] += 1
            raise httpx.ReadTimeout("answer lost", request=request)
        data = [{"id": "page_1_2", "message": TEXT, "created_time": "2999-01-01T00:00:00+0000"}] if found else []
        return httpx.Response(200, json={"data": data})

    return handler


@pytest.mark.asyncio
async def test_facebook_matching_page_post_is_reconciled_as_published(client, monkeypatch):
    calls = {"posts": 0}
    _serve(monkeypatch, _facebook_server(True, calls))
    row = await _publish(
        await _new_post(client, "facebook"), FacebookAdapter("tok", "page1"), monkeypatch, image_url=None
    )
    assert row.status == "posted"
    assert row.platform_post_id == "page_1_2"
    assert calls["posts"] == 1


@pytest.mark.asyncio
async def test_facebook_absence_cannot_be_proven_so_it_stays_unconfirmed(client, monkeypatch):
    calls = {"posts": 0}
    _serve(monkeypatch, _facebook_server(False, calls))
    row = await _publish(
        await _new_post(client, "facebook"), FacebookAdapter("tok", "page1"), monkeypatch, image_url=None
    )
    assert calls["posts"] == 1
    assert row.status == "failed"
    assert row.response_payload["delivery"] == "unconfirmed"


# ── API guards: nothing silently re-sends an unconfirmed post ────────────────

@pytest.mark.asyncio
async def test_retry_endpoint_requires_acknowledgement_for_unconfirmed_posts(client, monkeypatch):
    adapter = _CountingAdapter(httpx.ReadTimeout("answer lost"))
    post_id = await _new_post(client, "telegram")
    await _publish(post_id, adapter, monkeypatch)
    assert adapter.calls == 1

    refused = await client.post(f"/api/v1/posting/retry/{post_id}")
    assert refused.status_code == 409
    assert "acknowledge_duplicate_risk" in refused.json()["detail"]
    assert adapter.calls == 1

    monkeypatch.setattr(ps, "_get_adapter", lambda platform: MockAdapter(platform))
    accepted = await client.post(f"/api/v1/posting/retry/{post_id}?acknowledge_duplicate_risk=true")
    assert accepted.status_code == 200
    assert (await _load(post_id)).status == "posted"


@pytest.mark.asyncio
async def test_duplicate_publish_request_does_not_resend_an_unconfirmed_post(client, monkeypatch):
    created = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = created.json()["id"]
    adapter = _CountingAdapter(httpx.ReadTimeout("answer lost"))
    monkeypatch.setattr(ps, "_get_adapter", lambda platform: adapter)

    first = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    assert first.status_code == 200
    assert adapter.calls == 1
    assert (await _load(first.json()["id"])).response_payload["delivery"] == "unconfirmed"

    second = await client.post("/api/v1/posting/publish", json={"campaign_id": cid, "platform": "telegram"})
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert adapter.calls == 1, "the duplicate request must not trigger another send"
