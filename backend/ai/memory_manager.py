"""
ai/memory_manager.py
─────────────────────
Handles GPU / system memory cleanup after every model inference.

Public API:
  purge()          – full cleanup: delete refs, empty CUDA cache, GC
  log_vram()       – log current VRAM usage
  vram_free_gb()   – return available VRAM in GB
"""
from __future__ import annotations

import ctypes
import gc
import logging
import sys
from typing import Any

import torch

from app.core.config import settings
from ai.device_manager import device_manager

logger = logging.getLogger(__name__)


def purge(*objects: Any) -> None:
    """
    Synchronise CUDA, empty the allocator cache, and run GC.

    IMPORTANT: callers must drop their own references BEFORE calling this::

        self._model     = None
        self._tokenizer = None
        memory_manager.purge()

    Passing objects in does NOT free them — a function cannot delete its
    caller's attribute, and holding them as arguments here actively keeps them
    alive across the empty_cache()/gc.collect() below. `*objects` is accepted
    only for backwards compatibility and is deliberately ignored.
    """
    # 2. Move CUDA to synchronise all pending kernels first
    if device_manager.info.has_cuda:
        try:
            torch.cuda.synchronize()
        except Exception:
            logger.warning("cuda_synchronize_failed", exc_info=True)

    # 3. Empty CUDA cache
    if device_manager.info.has_cuda:
        try:
            torch.cuda.empty_cache()
        except Exception:
            logger.warning("cuda_empty_cache_failed", exc_info=True)
        try:
            torch.cuda.ipc_collect()
        except Exception:
            logger.warning("cuda_ipc_collect_failed", exc_info=True)

    # 4. Python garbage collection (two passes)
    gc.collect()
    gc.collect()

    # 5. Hand the freed CPU heap back to the OS. gc.collect() frees the weights inside glibc's allocator, but glibc
    #    keeps those pages mapped, so after unloading SDXL the process still holds ~7 GB. In a memory-limited
    #    container (Docker Desktop VM ~8 GB) the next model load then pushes the cgroup past its limit and the
    #    kernel OOM-kills the API. Measured: 6853 MiB resident after unload, 727 MiB after malloc_trim.
    _release_heap_to_os()

    _log_vram_internal()


def log_vram(label: str = "") -> None:
    """Log VRAM usage; no-op if not on CUDA."""
    _log_vram_internal(label)


def vram_free_gb() -> float:
    """Return free VRAM in GB; zero on CPU/MPS."""
    if not device_manager.info.has_cuda:
        return 0.0
    return device_manager.refresh_vram()[1]


def vram_budget_gb() -> float:
    """Return free VRAM available for model loads after preserving the reserve."""
    return max(vram_free_gb() - settings.AI_VRAM_RESERVE_GB, 0.0)


def vram_allocated_gb() -> float:
    """Return currently allocated VRAM in GB."""
    if not device_manager.info.has_cuda:
        return 0.0
    return torch.cuda.memory_allocated(0) / 1024 ** 3


# ── Internal ──────────────────────────────────────────────────────────────────

def _release_heap_to_os() -> None:
    """Return free heap pages to the OS (glibc `malloc_trim`). No-op where unavailable; never raises."""
    if not sys.platform.startswith("linux"):
        return
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        # musl/other libc without malloc_trim: nothing to release, and failing a model unload over it would be worse.
        logger.debug("malloc_trim unavailable", exc_info=True)


def _log_vram_internal(label: str = "") -> None:
    if not device_manager.info.has_cuda:
        return
    alloc = vram_allocated_gb()
    free  = vram_free_gb()
    total, _ = device_manager.refresh_vram()
    logger.debug(
        "VRAM %s — allocated=%.2fGB free=%.2fGB total=%.2fGB",
        label, alloc, free, total,
    )
