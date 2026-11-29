"""Structured logging setup — JSON in production, pretty in dev."""
from __future__ import annotations

import logging
import sys

import structlog

from app.core.config import settings


def setup_logging() -> None:
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if settings.APP_ENV == "production":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=shared_processors + [renderer],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # structlog hands events to the stdlib logging system, whose root logger defaults to WARNING with no
    # handler: without this every INFO event (worker started, pipeline finished, ...) was silently dropped in
    # production containers. basicConfig is a no-op when handlers exist (uvicorn, pytest); the level is set anyway.
    logging.basicConfig(level=log_level, format="%(message)s", stream=sys.stdout)
    logging.getLogger().setLevel(log_level)

    # Silence noisy third-party libraries
    for noisy in ("httpx", "httpcore", "transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.BoundLogger:
    return structlog.get_logger(name)
