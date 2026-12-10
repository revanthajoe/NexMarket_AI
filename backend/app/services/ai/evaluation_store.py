"""
app/services/ai/evaluation_store.py
───────────────────────────────────
Persistence helpers that keep a poster evaluated exactly once.

The poster generator already evaluates every poster inside its attempt loop (full campaign context)
and returns that evaluation in `metadata_["evaluation"]`. These helpers store it as a
PosterEvaluation row when the poster row is created, and let the pipeline/endpoints ask whether a
real (non-fallback) evaluation already exists instead of running the vision model a second time.

Policy for a poster whose only evaluation is an unscored fallback: it is NOT re-evaluated
automatically (a failed run costs up to the bounded budget, and the same image fails the same way);
the user re-runs it explicitly with POST /posters/{id}/evaluate.
"""
from __future__ import annotations

import inspect
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import ModelVersion, Poster, PosterEvaluation
from app.services.model_metadata import active_model_version_id

_COLUMNS = {c.name for c in PosterEvaluation.__table__.columns}


async def evaluations_for(db: AsyncSession, poster_id: str) -> list[PosterEvaluation]:
    rows = await db.execute(select(PosterEvaluation).where(PosterEvaluation.poster_id == poster_id))
    return list(rows.scalars().all())


async def has_evaluation(db: AsyncSession, poster_id: str) -> bool:
    """True if any evaluation row exists (real or an unscored fallback)."""
    return bool(await evaluations_for(db, poster_id))


async def has_real_evaluation(db: AsyncSession, poster_id: str) -> bool:
    return any(not ev.is_fallback for ev in await evaluations_for(db, poster_id))


async def build_evaluation(db: AsyncSession, poster_id: str, norm: dict) -> PosterEvaluation:
    """A PosterEvaluation from a normalized evaluator dict (only real columns are copied)."""
    ev = PosterEvaluation(poster_id=poster_id, **{k: v for k, v in norm.items() if k in _COLUMNS and k not in ("id", "poster_id")})
    if norm.get("source_type") == "PREDICTED":
        candidate = active_model_version_id(db, "qwen_vl")
        if inspect.isawaitable(candidate):
            candidate = await candidate
        if candidate is not None and await db.get(ModelVersion, candidate) is not None:
            ev.model_version_id = candidate
    return ev


async def persist_generator_evaluation(db: AsyncSession, poster: Poster) -> Optional[PosterEvaluation]:
    """Store the generator's own evaluation for a freshly created poster (idempotent). Commits."""
    norm = (poster.metadata_ or {}).get("evaluation")
    if not isinstance(norm, dict) or not norm or "overall_score" not in norm:
        return None
    if await has_evaluation(db, poster.id):
        return None
    ev = await build_evaluation(db, poster.id, norm)
    db.add(ev)
    await db.commit()
    await db.refresh(poster)   # commit expires the caller's instance
    return ev
