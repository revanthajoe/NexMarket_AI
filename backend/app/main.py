"""
NexMarket AI — FastAPI Application Entry Point
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ai.gpu_guard import GpuBusyError
from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.core.poster_media import poster_file, valid_media_grant
from app.core.security import require_app_api_key
from app.core.slashes import TrailingSlashMiddleware
from app.api.v1.endpoints import (
    campaigns,
    posters,
    adcopy,
    posting,
    sentiment,
    leads,
    forecast,
    optimization,
    analytics,
    n8n_webhooks,
    auth_attempts,
    brand_kit,
    tracking,
)

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    logger.info("nexmarket_starting", env=settings.APP_ENV)

    if (
        settings.APP_ENV == "development"
        and settings.SOCIAL_MODE == "live"
        and len(settings.TELEGRAM_WEBHOOK_SECRET) < 16
    ):
        logger.warning(
            "telegram_webhook_secret_missing_or_weak",
            extra={"message": "Live Telegram mode is enabled without a strong webhook secret"},
        )

    if settings.APP_ENV == "development" and settings.ALLOW_INSECURE_DEV_AUTH:
        logger.warning(
            "insecure_dev_auth_enabled",
            message="ALLOW_INSECURE_DEV_AUTH is on: API key checks are skipped "
            "for any key that is not configured. Never use outside local development.",
        )

    if settings.APP_ENV == "development" and settings.ALLOW_INSECURE_WEBHOOKS:
        logger.warning(
            "insecure_webhooks_enabled",
            message="ALLOW_INSECURE_WEBHOOKS is on: the Telegram webhook accepts "
            "unauthenticated calls when no TELEGRAM_WEBHOOK_SECRET is set. "
            "Local development only.",
        )

    # Ensure upload directory exists
    import os
    os.makedirs(settings.POSTER_UPLOAD_DIR, exist_ok=True)

    from app.db.schema import ensure_schema, require_postgres_schema

    if settings.is_sqlite:
        # Alembic is the single schema authority (see app/db/schema.py). SQLite
        # dev databases used to be built with create_all, which let them drift
        # from the migrated PostgreSQL schema. WAL / synchronous / busy_timeout
        # are applied by the engine's "connect" listener in app.db.session.
        await ensure_schema()
    else:
        await require_postgres_schema()

    from app.db.session import AsyncSessionLocal
    from app.services.model_metadata import register_runtime_models
    async with AsyncSessionLocal() as metadata_db:
        await register_runtime_models(metadata_db)

    from app.services.posting.posting_service import social_posting_service
    async with AsyncSessionLocal() as posting_db:
        await social_posting_service.fail_unavailable_live_posts(posting_db)
        await social_posting_service.fail_interrupted_posts(posting_db)

    # Campaign pipelines whose owning process is gone (no heartbeat) are failed;
    # a run with a fresh heartbeat is never touched. The loop repeats the sweep.
    from app.services.pipeline_state import recover_orphaned_pipelines, recovery_loop
    async with AsyncSessionLocal() as pipeline_db:
        await recover_orphaned_pipelines(pipeline_db)

    # Pre-warm ML models in background (non-blocking)
    async def warm_models():
        # There are no `_load_*` helpers to import — both adapters go through
        # InferenceManager, which loads its model on the first call. The old
        # imports raised ImportError, `pass` swallowed it, and every first
        # sentiment/lead request paid the cold start instead.
        from app.services.ai.lead_prediction import lead_prediction_service
        from app.services.ai.sentiment import sentiment_service

        try:
            await lead_prediction_service.predict(
                clicks=0, views=1, time_spent_seconds=0, prior_purchases=0,
                source_platform="other", device="mobile", age_group="25-34",
                location_tier=1,
            )
        except Exception as exc:
            logger.info("warmup_lead_skipped reason=%s", exc)
        # DistilBERT is warmed last on purpose: only one model stays resident, so
        # the final warm-up is the one that survives, and its load (a HF
        # pipeline) is by far the expensive one. XGBoost just reads a booster file.
        try:
            await sentiment_service.analyze(["warm up"], source_type="ACTUAL")
        except Exception as exc:
            logger.info("warmup_sentiment_skipped reason=%s", exc)

    warmup = asyncio.create_task(warm_models(), name="model-warmup") if settings.AI_PREWARM_ON_STARTUP else None

    # Publishes due scheduled posts and syncs platform engagement.
    from app.services.posting.worker import start_worker
    if settings.WORKER_IN_PROCESS:
        worker_tasks = start_worker()
    else:
        worker_tasks = []
        logger.info("posting_worker_external", message="run `python -m app.worker`")

    worker_tasks = [*worker_tasks, asyncio.create_task(recovery_loop(), name="pipeline-recovery")]

    logger.info("nexmarket_started")
    if warmup is not None:
        worker_tasks.append(warmup)
    try:
        yield
    finally:
        for task in worker_tasks:
            task.cancel()
        await asyncio.gather(*worker_tasks, return_exceptions=True)
        from ai.inference_manager import inference_manager

        await inference_manager.drain()
        logger.info("nexmarket_shutting_down")


def _docs_enabled() -> bool:
    return settings.APP_ENV == "development"


app = FastAPI(
    title="NexMarket AI",
    description="AI-Powered Marketing Automation Platform",
    version="1.0.0",
    lifespan=lifespan,
    # Trailing slashes are handled by TrailingSlashMiddleware (no 307 redirects).
    redirect_slashes=False,
    docs_url="/docs" if _docs_enabled() else None,
    redoc_url="/redoc" if _docs_enabled() else None,
)

# ── Trailing slashes: serve /x and /x/ identically, never redirect ───────────
app.add_middleware(TrailingSlashMiddleware)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Static Files (poster images) ──────────────────────────────────────────────
import os
os.makedirs(settings.POSTER_UPLOAD_DIR, exist_ok=True)

def poster_media_response(name: str) -> FileResponse:
    path = poster_file(settings.POSTER_UPLOAD_DIR, name)
    if path is None:
        raise HTTPException(status_code=404, detail="Poster media not found")
    return FileResponse(path, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@app.api_route("/api/v1/poster-media/{name}", methods=["GET", "HEAD"], dependencies=[Depends(require_app_api_key)])
async def read_poster_media(name: str):
    return poster_media_response(name)


@app.api_route("/static/posters/{name}", methods=["GET", "HEAD"], include_in_schema=False)
async def read_delivery_media(name: str, request: Request):
    query = request.query_params
    # The ASGI server builds its access log from this scope.
    request.scope["query_string"] = b""
    if not valid_media_grant(settings.APP_API_KEY, name, query.get("expires", ""), query.get("signature", "")):
        raise HTTPException(status_code=404, detail="Poster media not found")
    return poster_media_response(name)

# ── API Routers ───────────────────────────────────────────────────────────────
PREFIX = "/api/v1"


@app.exception_handler(GpuBusyError)
async def gpu_busy_handler(_request: Request, exc: GpuBusyError) -> JSONResponse:
    """A heavy model job could not get a GPU slot in time: ask the caller to retry."""
    return JSONResponse(
        status_code=503,
        content={"detail": str(exc)},
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


app.include_router(campaigns.router, prefix=PREFIX)
app.include_router(posters.router, prefix=PREFIX)
app.include_router(adcopy.router, prefix=PREFIX)
app.include_router(posting.router, prefix=PREFIX)
app.include_router(sentiment.router, prefix=PREFIX)
app.include_router(leads.router, prefix=PREFIX)
app.include_router(forecast.router, prefix=PREFIX)
app.include_router(optimization.router, prefix=PREFIX)
app.include_router(analytics.router, prefix=PREFIX)
app.include_router(n8n_webhooks.router, prefix=PREFIX)
app.include_router(brand_kit.router, prefix=PREFIX)
app.include_router(tracking.router)
app.include_router(auth_attempts.router, prefix=PREFIX)


@app.get("/health")
async def health():
    if not _docs_enabled():
        return {"status": "healthy"}
    return {
        "status": "healthy",
        "env": settings.APP_ENV,
        "social_mode": settings.SOCIAL_MODE,
        "llm_provider": settings.LLM_PROVIDER,
        "image_provider": settings.IMAGE_PROVIDER,
    }


@app.get("/ready")
async def readiness():
    from app.db.session import engine

    try:
        async with asyncio.timeout(3):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, TimeoutError, OSError):
        return JSONResponse(status_code=503, content={"status": "database_unavailable"})
    return {"status": "ready"}
