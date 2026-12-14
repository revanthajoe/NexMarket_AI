"""
ai/gpu_guard.py
────────────────
Admission control for the VRAM-heavy models (SDXL, Qwen-VL, Qwen LLM).

ModelManager already serialises *use* of the GPU (one resident model, a per-model
lock, and a swap path that waits for in-flight users). What it does not do is
bound the *wait*: while a poster render holds the GPU, every other heavy request
just hangs behind it with no limit and no signal to the caller.

This guard adds that bound. At most `AI_MAX_CONCURRENT_GPU_JOBS` heavy jobs run
at once; a request that cannot get a slot within `AI_GPU_QUEUE_TIMEOUT_SECONDS`
raises GpuBusyError, which the API reports as 503 + Retry-After instead of an
indefinite hang. A timeout of 0 means wait without limit.

Do not call one guarded InferenceManager method from inside another: with the
default of one slot that would deadlock.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)


class GpuBusyError(RuntimeError):
    """No GPU slot became free within the queue timeout."""

    def __init__(self, message: str, retry_after_seconds: int = 30) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class GpuGuard:
    def __init__(self, max_jobs: Optional[int] = None) -> None:
        self._max_jobs = max_jobs
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._limit: Optional[int] = None
        self.waiting = 0
        self.running = 0

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        limit = self._max_jobs or max(1, int(settings.AI_MAX_CONCURRENT_GPU_JOBS))
        # Rebuilt if the event loop or the configured limit changed (tests,
        # reloads). Counters reset with it; in production neither ever changes.
        if self._semaphore is None or self._loop is not loop or self._limit != limit:
            self._semaphore = asyncio.Semaphore(limit)
            self._loop = loop
            self._limit = limit
            self.waiting = 0
            self.running = 0
        return self._semaphore

    @asynccontextmanager
    async def slot(self, job: str) -> AsyncIterator[None]:
        semaphore = self._get_semaphore()
        timeout = float(settings.AI_GPU_QUEUE_TIMEOUT_SECONDS) or None
        self.waiting += 1
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(
                "gpu_guard_busy job=%s waited=%ss running=%d waiting=%d",
                job, timeout, self.running, self.waiting - 1,
            )
            raise GpuBusyError(
                f"The GPU is busy; '{job}' waited {int(timeout or 0)}s for a free slot.",
                retry_after_seconds=30,
            ) from None
        finally:
            self.waiting -= 1
        self.running += 1
        try:
            yield
        finally:
            self.running -= 1
            semaphore.release()

    def status(self) -> dict:
        return {
            "running": self.running,
            "waiting": self.waiting,
            "max_concurrent": self._limit or self._max_jobs or int(settings.AI_MAX_CONCURRENT_GPU_JOBS),
        }


gpu_guard = GpuGuard()
