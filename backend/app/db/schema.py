"""Schema management: Alembic is the single authority for the database schema.

Previously SQLite dev databases were built with ``Base.metadata.create_all`` on
startup while PostgreSQL used Alembic, so the two could silently diverge (the
repeated FK / unique-constraint fixes were this drift surfacing). Now every
database goes through the migration chain.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Connection

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import Base

logger = get_logger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class SchemaError(RuntimeError):
    """The database schema cannot be reconciled with the migrations."""


def alembic_config() -> Config:
    cfg = Config(str(_BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    # env.py would otherwise reconfigure the application's logging.
    cfg.attributes["skip_logging_config"] = True
    return cfg


def schema_diffs(connection: Connection) -> list[Any]:
    """Differences between the live schema and the ORM metadata."""
    import app.models.models  # noqa: F401  (registers every table on Base)

    context = MigrationContext.configure(
        connection,
        opts={"compare_type": True, "compare_server_default": False},
    )
    return compare_metadata(context, Base.metadata)


def ensure_schema_sync(sync_url: str | None = None) -> str:
    """Bring the database to Alembic head. Returns what was done."""
    url = sync_url or settings.effective_sync_database_url
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            if "alembic_version" in tables:
                state = "versioned"
            elif tables:
                state = "unversioned"
            else:
                state = "empty"
            diffs = schema_diffs(connection) if state == "unversioned" else []
    finally:
        engine.dispose()

    cfg = alembic_config()
    # env.py reads the URL from settings; point it at the database we inspected.
    cfg.attributes["sqlalchemy_url_override"] = url
    if state == "unversioned":
        if diffs:
            raise SchemaError(
                f"The database has tables but no alembic_version and its schema "
                f"differs from the models ({len(diffs)} difference(s), first: "
                f"{diffs[0]!r}). It predates migration-managed schemas: delete the "
                f"database file to recreate it, or run `alembic upgrade head` "
                f"against a copy and migrate the data."
            )
        command.stamp(cfg, "head")
        logger.info("schema_stamped_head")
        return "stamped"

    command.upgrade(cfg, "head")
    logger.info("schema_upgraded_to_head", previous_state=state)
    return "upgraded"


async def ensure_schema() -> str:
    return await asyncio.to_thread(ensure_schema_sync)


async def require_postgres_schema() -> None:
    """Check PostgreSQL before application queries or background jobs run."""
    if settings.is_sqlite:
        return

    from app.db.session import engine

    expected = set(ScriptDirectory.from_config(alembic_config()).get_heads())
    async with engine.connect() as connection:
        installed = await connection.run_sync(
            lambda sync: MigrationContext.configure(sync).get_current_heads()
        )
    if set(installed) != expected:
        current = ", ".join(sorted(installed)) or "no Alembic revision"
        heads = ", ".join(sorted(expected))
        raise SchemaError(
            f"PostgreSQL schema is at {current}; expected {heads}. "
            "Back up the database and run `alembic upgrade head` before starting NexMarket."
        )
