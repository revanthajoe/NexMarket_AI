"""Standalone background worker: ``python -m app.worker``.

Runs the posting scheduler, engagement-metrics sync and (in live mode) Telegram
long-polling outside the API process, so an API restart or scale-out never
interrupts or duplicates them. Run exactly one replica. The API owns schema
migrations; start this after the API has come up.

Set WORKER_IN_PROCESS=false on the API when using this process.
"""
from __future__ import annotations

import asyncio
import signal

from app.core.config import settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)


async def run(stop: asyncio.Event | None = None) -> None:
    """Run the worker loops until cancelled or `stop` is set."""
    from app.db.schema import require_postgres_schema
    from app.db.session import AsyncSessionLocal
    from app.services.posting.posting_service import social_posting_service
    from app.services.posting.worker import start_worker

    if not settings.SCHEDULER_ENABLED:
        logger.info("posting_worker_disabled")
        return

    await require_postgres_schema()

    async with AsyncSessionLocal() as db:
        await social_posting_service.fail_unavailable_live_posts(db)
        await social_posting_service.fail_interrupted_posts(db)

    tasks = start_worker()
    if not tasks:
        return

    stop = stop or asyncio.Event()
    stopper = asyncio.create_task(stop.wait(), name="worker-stop")
    try:
        await asyncio.wait({*tasks, stopper}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (*tasks, stopper):
            task.cancel()
        await asyncio.gather(*tasks, stopper, return_exceptions=True)
        logger.info("posting_worker_stopped")


async def _main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops: Ctrl+C raises instead
            pass
    await run(stop)


def main() -> None:
    setup_logging()
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
