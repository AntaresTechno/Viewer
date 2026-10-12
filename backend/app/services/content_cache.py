"""Loop-local chapter LRU and cancellation-safe shared fetches."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

from ..core.config import settings
from .background import spawn

_MAX_ENTRIES = 200
_cache: OrderedDict[str, str] = OrderedDict()


@dataclass
class _State:
    cache: OrderedDict = field(default_factory=OrderedDict)
    inflight: dict = field(default_factory=dict)
    slots: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(max(1, settings.prefetch_concurrency))
    )


_states: WeakKeyDictionary = WeakKeyDictionary()


def _state() -> _State:
    global _cache
    for loop in list(_states):
        if loop.is_closed():
            _states.pop(loop, None)
    loop = asyncio.get_running_loop()
    if loop not in _states:
        _states[loop] = _State()
    state = _states[loop]
    _cache = state.cache
    return state


def cache_key(
    source_url: str,
    url: str,
    *,
    base: str = "",
    title: str = "",
    next_chapter_url: str = "",
    is_volume: bool = False,
    book_url: str = "",
    source: dict | None = None,
) -> str:
    fingerprint = hashlib.sha256(
        json.dumps(source or {}, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return "\x1f".join(
        [
            source_url,
            url,
            base,
            title,
            next_chapter_url,
            "1" if is_volume else "0",
            book_url,
            fingerprint,
        ]
    )


def _fetch(
    state: _State, key: str, factory: Callable[[], Awaitable[str]], *, prefetch: bool
) -> asyncio.Task:
    async def run() -> str:
        if prefetch:
            async with state.slots:
                text = await factory()
        else:
            text = await factory()
        state.cache[key] = text
        state.cache.move_to_end(key)
        while len(state.cache) > _MAX_ENTRIES:
            state.cache.popitem(last=False)
        return text

    task = spawn(run(), background=prefetch)
    state.inflight[key] = task

    def finished(done: asyncio.Task) -> None:
        if state.inflight.get(key) is done:
            state.inflight.pop(key, None)

    task.add_done_callback(finished)
    return task


async def get_or_fetch(
    key: str, factory: Callable[[], Awaitable[str]]
) -> tuple[str, bool]:
    state = _state()
    if key in state.cache:
        state.cache.move_to_end(key)
        return state.cache[key], True
    task = state.inflight.get(key) or _fetch(state, key, factory, prefetch=False)
    return await asyncio.shield(task), False


async def peek(key: str) -> str | None:
    state = _state()
    if key in state.cache:
        state.cache.move_to_end(key)
    return state.cache.get(key)


async def spawn_prefetch(key: str, factory: Callable[[], Awaitable[str]]) -> bool:
    state = _state()
    if key in state.cache or key in state.inflight:
        return False
    _fetch(state, key, factory, prefetch=True)
    return True


def clear() -> None:
    _cache.clear()
    for state in _states.values():
        state.cache.clear()
