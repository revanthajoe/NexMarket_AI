"""Lead predictions say they are not validated on real data, and real outcomes can be recorded."""
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _campaign(client):
    r = await client.post("/api/v1/campaigns", json={
        "name": "Outcome test", "product_name": "Nizho OS", "description": "An immutable operating system",
        "offer": "Free download", "target_audience": "Students", "campaign_goal": "sales",
        "preferred_platform": "telegram",
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.asyncio
async def test_prediction_is_flagged_and_outcome_becomes_a_training_record(client, monkeypatch):
    from app.services.ai import lead_prediction

    async def fake_predict(**kw):
        return {"score": 80.0, "purchase_probability": 0.8, "category": "hot", "feature_importance": {},
                "source_type": "PREDICTED", "model_name": "XGBoost", "model_version": "lead_model.json",
                "is_fallback": False}

    monkeypatch.setattr(lead_prediction.lead_prediction_service, "predict", fake_predict)
    cid = await _campaign(client)
    r = await client.post("/api/v1/leads/predict", json={"campaign_id": cid, "lead_identifier": "lead-1", "clicks": 3})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["validated_on_real_data"] is False
    lead_id = body["id"]

    r = await client.post(f"/api/v1/leads/{lead_id}/outcome", json={"converted": True})
    assert r.status_code == 200, r.text
    assert r.json()["converted"] is True

    r = await client.get("/api/v1/leads/training-records")
    records = r.json()["records"]
    assert any(rec.get("lead_identifier") == "lead-1" and rec["converted"] is True for rec in records)


@pytest.mark.asyncio
async def test_outcome_for_unknown_lead_is_404(client):
    r = await client.post("/api/v1/leads/does-not-exist/outcome", json={"converted": False})
    assert r.status_code == 404
