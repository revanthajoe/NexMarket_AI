"""Keep model resources leased until blocking work has actually exited."""
from __future__ import annotations

import asyncio


async def settle(future: asyncio.Future) -> None:
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            continue
        except Exception:
            break
    if not future.cancelled():
        future.exception()


async def retain(future: asyncio.Future):
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        await settle(future)
        raise


async def run_blocking(operation, *args):
    return await retain(asyncio.get_running_loop().run_in_executor(None, operation, *args))
