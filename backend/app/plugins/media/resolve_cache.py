"""Bounded, short-lived chapter snapshots shared by concurrent image requests."""

from __future__ import annotations

import asyncio
import time

_cache: dict[tuple, tuple[float, object]] = {}
_pending: dict[tuple, asyncio.Task] = {}
TTL_SECONDS = 120
MAX_ENTRIES = 128


async def resolve_cached(key: tuple, loader, *, refresh: bool = False):
    key = (id(asyncio.get_running_loop()), *key)
    now = time.monotonic()
    cached = _cache.get(key)
    if not refresh and cached and cached[0] > now:
        return cached[1]
    task = _pending.get(key)
    if task is None:

        async def load():
            value = await loader()
            if value.images or value.streams:
                for old, (expires, _) in list(_cache.items()):
                    if expires <= time.monotonic():
                        _cache.pop(old, None)
                if len(_cache) >= MAX_ENTRIES:
                    _cache.pop(next(iter(_cache)))
                _cache[key] = (time.monotonic() + TTL_SECONDS, value)
            return value

        task = asyncio.create_task(load())
        _pending[key] = task

        def finished(done):
            if _pending.get(key) is done:
                _pending.pop(key, None)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
    return await asyncio.shield(task)
