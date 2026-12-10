"""The optimiser ranks platforms by real click-through data and says when it has too little."""
from __future__ import annotations

import pytest

from ai.optimization import bandit_service as bs
from ai.optimization.bandit_service import BanditService, context_key


@pytest.fixture(autouse=True)
def no_pooled_state(monkeypatch):
    async def empty(self, key):
        return {}
    monkeypatch.setattr(BanditService, "_goal_counts", empty)


@pytest.mark.asyncio
async def test_without_data_it_is_exploring_and_scores_are_realistic_ctrs():
    out = await BanditService().select_arm("brand awareness", budget=1000, seed=1)
    assert out["status"] == "exploring"
    # Prior mean 2 % CTR, not the old 50 %.
    assert all(1.0 <= score <= 3.0 for score in out["platform_scores"].values())
    assert "Not enough real engagement data" in out["reasoning"]
    assert "based on prior campaign data" not in out["reasoning"]
    # Exploration spreads the budget: every platform keeps at least the floor.
    assert all(v >= 100.0 - 0.01 for v in out["budget_split"].values())
    assert abs(sum(out["budget_split"].values()) - 1000) < 0.05


@pytest.mark.asyncio
async def test_real_ctr_evidence_decides_the_winner():
    history = {
        "telegram":  {"impressions": 5000, "clicks": 250},   # 5 %
        "instagram": {"impressions": 5000, "clicks": 50},    # 1 %
        "facebook":  {"impressions": 5000, "clicks": 40},
        "whatsapp":  {"impressions": 5000, "clicks": 45},
    }
    out = await BanditService().select_arm("sales", budget=1000, platform_history=history, seed=2)
    assert out["status"] == "learned"
    assert out["recommended_platform"] == "telegram"
    assert out["confidence"] > 0.99
    assert 4.5 < out["platform_scores"]["telegram"] < 5.5
    lo, hi = out["score_intervals"]["telegram"]
    assert lo < out["platform_scores"]["telegram"] < hi
    assert "20000 impressions" in out["reasoning"]


@pytest.mark.asyncio
async def test_only_available_platforms_are_recommended():
    out = await BanditService().select_arm("sales", platforms=["telegram"], seed=3)
    assert out["recommended_platform"] == "telegram"
    assert set(out["platform_scores"]) == {"telegram"}


def test_context_pools_by_goal_not_free_text_audience():
    assert context_key("Brand Awareness") == context_key("brand_awareness") == "goal:brand_awareness"
    assert context_key(None) == "goal:general"


@pytest.mark.asyncio
async def test_reward_update_is_binomial():
    import uuid

    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.models import BanditState

    goal = f"binomial test {uuid.uuid4().hex[:8]}"
    await BanditService().record_reward("telegram", True, goal, clicks=30, impressions=1000)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(BanditState).where(BanditState.context_hash == context_key(goal))
        )).scalar_one()
    assert row.alpha == bs.PRIOR_ALPHA + 30
    assert row.beta == bs.PRIOR_BETA + 970


@pytest.mark.asyncio
async def test_single_connected_platform_is_explained_not_called_a_lucky_winner():
    out = await BanditService().select_arm("sales", platforms=["telegram"], seed=4)
    assert "only connected platform" in out["reasoning"]
    assert "by chance" not in out["reasoning"]
