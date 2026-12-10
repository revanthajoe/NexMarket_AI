"""
ai/optimization/bandit_service.py
──────────────────────────────────
Thompson Sampling over posting platforms, driven by real click-through data.

Model per platform: CTR ~ Beta(alpha, beta).

* Prior: the same weak prior for every platform, mean 2 % CTR with the weight of 50 impressions
  (Beta(1, 49)). The old Beta(2, 2) prior meant "50 % CTR", which is why every platform scored
  ~50 and the ranking was coin-flip noise. No platform gets an invented head start.
* Evidence, binomial: `alpha += clicks`, `beta += impressions - clicks`. The old update added one
  Bernoulli trial per analytics event, so 30 clicks out of 1 000 impressions counted the same as
  1 click out of 2.
* Pooling: learning is stored per campaign goal (not per free-text audience, which made every
  campaign a new context that never learned). The campaign's own ACTUAL analytics are added on top
  at recommendation time.
* Honesty: below `MIN_EVIDENCE_IMPRESSIONS` the result says `status="exploring"`, the reasoning
  states how little data exists, and the budget is spread to gather data instead of pretending a
  winner is known.

No ML model loaded and no GPU; does not go through ModelManager.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, Iterable, Optional

import numpy as np

logger = logging.getLogger(__name__)

PLATFORMS = ("instagram", "facebook", "telegram", "whatsapp")

# Kept for import compatibility (posting/tests refer to the arm set through it).
_PRIORS = {platform: [1.0, 49.0] for platform in PLATFORMS}
PRIOR_ALPHA, PRIOR_BETA = 1.0, 49.0

# Below this many impressions (campaign + pooled goal data) the ranking is mostly the prior.
MIN_EVIDENCE_IMPRESSIONS = 1000
# Exploration floor: every available platform keeps at least this budget share while exploring.
EXPLORATION_FLOOR = 0.10

# Typical engagement windows. These are industry heuristics, not learned from this data, and the
# response labels them as such.
_TIME_HINTS = {
    "instagram": "18:00–21:00 local (industry heuristic)",
    "facebook":  "13:00–16:00 local (industry heuristic)",
    "telegram":  "09:00–11:00 local (industry heuristic)",
    "whatsapp":  "10:00–12:00 local (industry heuristic)",
}


def context_key(campaign_goal: Optional[str]) -> str:
    goal = re.sub(r"[^a-z0-9]+", "_", (campaign_goal or "general").lower()).strip("_") or "general"
    return f"goal:{goal}"[:100]


class BanditService:
    """Thompson Sampling platform optimiser. Pooled per-goal state is persisted in `bandit_states`."""

    async def _goal_counts(self, key: str) -> Dict[str, tuple[float, float]]:
        """Clicks and non-clicks learned for this goal (posterior minus prior)."""
        from sqlalchemy import select

        from app.db.session import AsyncSessionLocal
        from app.models.models import BanditState

        counts: Dict[str, tuple[float, float]] = {}
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(select(BanditState).where(BanditState.context_hash == key))).scalars().all()
        for row in rows:
            if row.arm_id in PLATFORMS:
                counts[row.arm_id] = (max(row.alpha - PRIOR_ALPHA, 0.0), max(row.beta - PRIOR_BETA, 0.0))
        return counts

    async def select_arm(
        self,
        campaign_goal:      Optional[str] = None,
        budget:             Optional[float] = None,
        target_audience:    Optional[str] = None,
        n_samples:          int = 4000,
        platform_history:   Optional[dict] = None,
        platforms:          Optional[Iterable[str]] = None,
        seed:               Optional[int] = None,
    ) -> dict:
        """Rank the available platforms by posterior CTR and say how much real data backs it."""
        arms = [p for p in (platforms or PLATFORMS) if p in PLATFORMS] or list(PLATFORMS)
        pooled = await self._goal_counts(context_key(campaign_goal))

        evidence: Dict[str, dict] = {}
        posterior: Dict[str, tuple[float, float]] = {}
        for arm in arms:
            history = (platform_history or {}).get(arm) or {}
            impressions = max(float(history.get("impressions") or 0), 0.0)
            clicks = min(max(float(history.get("clicks") or 0), 0.0), impressions)
            g_clicks, g_misses = pooled.get(arm, (0.0, 0.0))
            a = PRIOR_ALPHA + clicks + g_clicks
            b = PRIOR_BETA + (impressions - clicks) + g_misses
            posterior[arm] = (a, b)
            evidence[arm] = {
                "campaign_impressions": int(impressions),
                "campaign_clicks": int(clicks),
                "pooled_impressions": int(g_clicks + g_misses),
                "pooled_clicks": int(g_clicks),
            }

        rng = np.random.default_rng(seed)
        draws = np.stack([rng.beta(a, b, size=n_samples) for a, b in posterior.values()], axis=0)
        best_idx = draws.argmax(axis=0)
        win_prob = {arm: float((best_idx == i).mean()) for i, arm in enumerate(posterior)}
        best_arm = max(win_prob, key=win_prob.__getitem__)

        scores, intervals = {}, {}
        for i, (arm, (a, b)) in enumerate(posterior.items()):
            scores[arm] = round(100.0 * a / (a + b), 2)                  # estimated CTR, %
            lo, hi = np.quantile(draws[i], [0.05, 0.95])
            intervals[arm] = [round(100.0 * float(lo), 2), round(100.0 * float(hi), 2)]

        total_impressions = sum(e["campaign_impressions"] + e["pooled_impressions"] for e in evidence.values())
        total_clicks = sum(e["campaign_clicks"] + e["pooled_clicks"] for e in evidence.values())
        status = "learned" if total_impressions >= MIN_EVIDENCE_IMPRESSIONS else "exploring"

        split = _budget_split(win_prob, status)
        rec_budget = round(budget * split[best_arm], 2) if budget else None
        budget_split = {arm: round(budget * share, 2) for arm, share in split.items()} if budget else None

        reasoning = _build_reasoning(
            best_arm, win_prob[best_arm], scores[best_arm], intervals[best_arm],
            status, total_impressions, total_clicks, campaign_goal, len(arms),
        )
        logger.info(
            "bandit recommend=%s p_best=%.2f status=%s impressions=%d scores=%s",
            best_arm, win_prob[best_arm], status, total_impressions, scores,
        )
        return {
            "recommended_platform": best_arm,
            "recommended_time":     _TIME_HINTS.get(best_arm),
            "recommended_budget":   rec_budget,
            "confidence":           round(win_prob[best_arm], 4),
            "reasoning":            reasoning,
            "platform_scores":      scores,
            "status":               status,
            "score_intervals":      intervals,
            "win_probabilities":    {arm: round(p, 4) for arm, p in win_prob.items()},
            "budget_split":         budget_split,
            "evidence":             {"impressions": total_impressions, "clicks": total_clicks, "per_platform": evidence},
            "policy_version":       "bandit-v2",
        }

    async def record_reward(
        self,
        platform: str,
        clicked: bool,
        campaign_goal: Optional[str] = None,
        target_audience: Optional[str] = None,
        clicks: Optional[int] = None,
        impressions: Optional[int] = None,
        db=None,
    ) -> None:
        """Add observed ACTUAL outcomes to the goal's pooled state.

        With `impressions` the update is binomial (`clicks` successes out of `impressions`); without
        it, one Bernoulli trial (`clicked`), kept for callers that only know whether a click happened.
        """
        if platform not in PLATFORMS:
            return
        if impressions is not None and impressions > 0:
            successes = float(min(max(clicks or 0, 0), impressions))
            failures = float(impressions) - successes
        else:
            successes, failures = (1.0, 0.0) if clicked else (0.0, 1.0)

        from app.db.session import AsyncSessionLocal
        from app.models.models import BanditState
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        if db is None:
            async with AsyncSessionLocal() as session:
                await self.record_reward(
                    platform, clicked, campaign_goal, target_audience, clicks, impressions, db=session,
                )
                await session.commit()
            return

        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        stmt = insert(BanditState).values(
            context_hash=context_key(campaign_goal), arm_id=platform,
            alpha=PRIOR_ALPHA + successes, beta=PRIOR_BETA + failures, version="2.0",
        )
        await db.execute(stmt.on_conflict_do_update(
            index_elements=[BanditState.context_hash, BanditState.arm_id],
            set_={"alpha": BanditState.alpha + successes, "beta": BanditState.beta + failures},
        ))

    async def arm_stats(self, campaign_goal: Optional[str] = None, target_audience: Optional[str] = None) -> dict:
        """Posterior mean CTR per platform for a goal (pooled state only)."""
        pooled = await self._goal_counts(context_key(campaign_goal))
        stats = {}
        for arm in PLATFORMS:
            s, f = pooled.get(arm, (0.0, 0.0))
            a, b = PRIOR_ALPHA + s, PRIOR_BETA + f
            stats[arm] = round(a / (a + b), 4)
        return stats


def _budget_split(win_prob: Dict[str, float], status: str) -> Dict[str, float]:
    """Thompson allocation: budget share proportional to P(best); while exploring, a floor per platform."""
    arms = list(win_prob)
    if status == "exploring":
        floor = min(EXPLORATION_FLOOR, 1.0 / len(arms))
        free = 1.0 - floor * len(arms)
        return {arm: floor + free * win_prob[arm] for arm in arms}
    return dict(win_prob)


def _build_reasoning(
    best_arm: str,
    p_best: float,
    ctr: float,
    interval: list[float],
    status: str,
    impressions: int,
    clicks: int,
    goal: Optional[str],
    n_platforms: int = 2,
) -> str:
    goal_str = (goal or "general marketing").replace("_", " ")
    if n_platforms == 1:
        return (
            f"{best_arm} is the only connected platform, so there is nothing to compare yet "
            f"({impressions} impressions and {clicks} clicks of ACTUAL data, estimated CTR {ctr:.2f}%). "
            "Connect more platforms to let the optimizer compare them."
        )
    if status == "exploring":
        return (
            f"Not enough real engagement data yet for '{goal_str}' campaigns: {impressions} impressions and "
            f"{clicks} clicks recorded. The ranking is still close to the neutral prior, so "
            f"{best_arm} leads only by chance ({p_best:.0%} probability of being best). Spread the budget "
            f"across platforms and sync engagement; the recommendation sharpens after about "
            f"{MIN_EVIDENCE_IMPRESSIONS} impressions."
        )
    return (
        f"Based on {impressions} impressions and {clicks} clicks of ACTUAL engagement for '{goal_str}' "
        f"campaigns, {best_arm} has the highest estimated click-through rate ({ctr:.2f}%, 90% interval "
        f"{interval[0]:.2f}–{interval[1]:.2f}%), with a {p_best:.0%} probability of being the best platform."
    )


# Module-level singleton (stateless statistically, shared across requests)
bandit_service = BanditService()
