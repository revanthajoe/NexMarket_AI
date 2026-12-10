"""A busy GPU is a retryable 503 with Retry-After on every model endpoint, never a 500.

Regression for: posters.py caught `Exception` and turned GpuBusyError into 500; sentiment and leads
caught RuntimeError (GpuBusyError's base class) and answered 503 without Retry-After.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from ai.gpu_guard import GpuBusyError
from app.main import app

CAMPAIGN_PAYLOAD = {
    "name": "GPU Busy",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for GPU admission control",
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


async def _campaign(client) -> str:
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _poster(campaign_id: str, with_weakness: bool = False) -> str:
    from app.db.session import AsyncSessionLocal
    from app.models.models import Poster, PosterEvaluation

    async with AsyncSessionLocal() as db:
        poster = Poster(
            campaign_id=campaign_id, image_url="http://test/static/posters/x.png",
            prompt_used="p", provider="local-sdxl-designed", variation_index=0,
        )
        db.add(poster)
        await db.flush()
        if with_weakness:
            db.add(PosterEvaluation(
                poster_id=poster.id, overall_score=40.0,
                weaknesses=["text is hard to read"], suggestions=["increase contrast"],
                strengths=[], source_type="PREDICTED",
            ))
        await db.commit()
        return poster.id


def _busy(seconds: int = 23):
    async def busy(*_a, **_k):
        raise GpuBusyError("The GPU is busy", retry_after_seconds=seconds)

    return busy


def _assert_503(r, seconds: str = "23"):
    assert r.status_code == 503, f"{r.status_code}: {r.text}"
    assert r.headers.get("retry-after") == seconds


def _gen_ok(i=0):
    return {
        "image_url": f"http://test/static/posters/ok{i}.png", "prompt_used": "p",
        "provider": "local-sdxl-designed", "variation_index": i, "metadata_": {},
    }


@pytest.mark.asyncio
async def test_poster_generate_busy_is_503(client, monkeypatch):
    from app.api.v1.endpoints import posters

    monkeypatch.setattr(posters.poster_generator, "generate", _busy())
    cid = await _campaign(client)
    r = await client.post("/api/v1/posters/generate", json={"campaign_id": cid, "variations": 1})
    _assert_503(r)


@pytest.mark.asyncio
async def test_poster_generate_busy_after_a_success_returns_the_saved_poster(client, monkeypatch):
    from app.api.v1.endpoints import posters

    calls = {"n": 0}

    async def first_ok_then_busy(**_k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _gen_ok(0)
        raise GpuBusyError("The GPU is busy", retry_after_seconds=23)

    monkeypatch.setattr(posters.poster_generator, "generate", first_ok_then_busy)
    cid = await _campaign(client)
    r = await client.post("/api/v1/posters/generate", json={"campaign_id": cid, "variations": 2})
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1


@pytest.mark.asyncio
async def test_poster_generate_other_failures_are_still_500(client, monkeypatch):
    from app.api.v1.endpoints import posters

    async def broken(**_k):
        raise ValueError("boom")

    monkeypatch.setattr(posters.poster_generator, "generate", broken)
    cid = await _campaign(client)
    r = await client.post("/api/v1/posters/generate", json={"campaign_id": cid, "variations": 1})
    assert r.status_code == 500


@pytest.mark.asyncio
async def test_poster_evaluate_busy_is_503(client, monkeypatch):
    from app.api.v1.endpoints import posters

    monkeypatch.setattr(posters.poster_evaluator, "evaluate", _busy())
    pid = await _poster(await _campaign(client))
    _assert_503(await client.post(f"/api/v1/posters/{pid}/evaluate"))


@pytest.mark.asyncio
async def test_poster_regenerate_busy_during_generation_is_503(client, monkeypatch):
    from app.api.v1.endpoints import posters

    monkeypatch.setattr(posters.poster_generator, "generate", _busy())
    pid = await _poster(await _campaign(client), with_weakness=True)
    _assert_503(await client.post(f"/api/v1/posters/{pid}/regenerate"))


@pytest.mark.asyncio
async def test_poster_regenerate_busy_during_evaluation_is_503(client, monkeypatch):
    from app.api.v1.endpoints import posters

    async def gen(**_k):
        return _gen_ok(0)

    monkeypatch.setattr(posters.poster_generator, "generate", gen)
    monkeypatch.setattr(posters.poster_evaluator, "evaluate", _busy())
    pid = await _poster(await _campaign(client), with_weakness=True)
    _assert_503(await client.post(f"/api/v1/posters/{pid}/regenerate"))


@pytest.mark.asyncio
async def test_sentiment_busy_is_503_with_retry_after(client, monkeypatch):
    from app.api.v1.endpoints import sentiment

    monkeypatch.setattr(sentiment.sentiment_service, "analyze", _busy())
    r = await client.post("/api/v1/sentiment/analyze", json={"texts": ["great"], "source_type": "ACTUAL"})
    _assert_503(r)


@pytest.mark.asyncio
async def test_sentiment_model_unavailable_stays_503(client, monkeypatch):
    from app.api.v1.endpoints import sentiment

    async def unavailable(*_a, **_k):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(sentiment.sentiment_service, "analyze", unavailable)
    r = await client.post("/api/v1/sentiment/analyze", json={"texts": ["great"], "source_type": "ACTUAL"})
    assert r.status_code == 503 and "retry-after" not in r.headers


@pytest.mark.asyncio
async def test_leads_busy_is_503_with_retry_after(client, monkeypatch):
    from app.api.v1.endpoints import leads

    monkeypatch.setattr(leads.lead_prediction_service, "predict", _busy())
    cid = await _campaign(client)
    r = await client.post("/api/v1/leads/predict", json={"campaign_id": cid, "lead_identifier": "lead-1"})
    _assert_503(r)
