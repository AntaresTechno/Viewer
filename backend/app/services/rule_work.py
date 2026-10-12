"""Track blocking engine work after its awaiting HTTP operation is cancelled."""

from __future__ import annotations

import asyncio
import threading
from contextvars import ContextVar
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

_threads: WeakKeyDictionary = WeakKeyDictionary()


async def drain_all() -> None:
    """Keep clients alive until blocking calls have actually returned."""
    owned = _threads.get(asyncio.get_running_loop(), set())
    while owned:
        owned.difference_update(task for task in tuple(owned) if task.done())
        if not owned:
            break
        await asyncio.shield(asyncio.gather(*tuple(owned), return_exceptions=True))


@dataclass
class Operation:
    closed: threading.Event = field(default_factory=threading.Event)
    threads: set[asyncio.Task] = field(default_factory=set)

    async def drain(self) -> None:
        while self.threads:
            self.threads.difference_update(
                task for task in tuple(self.threads) if task.done()
            )
            if not self.threads:
                break
            group = asyncio.gather(*tuple(self.threads), return_exceptions=True)
            while not group.done():
                try:
                    await asyncio.shield(group)
                except asyncio.CancelledError:
                    # Repeated request/shutdown cancellation must not release a
                    # source's capacity while its synchronous worker is running.
                    continue


operation: ContextVar[Operation | None] = ContextVar("rule_operation", default=None)


def check() -> None:
    current = operation.get()
    if current is not None and current.closed.is_set():
        raise RuntimeError("规则操作已取消")


async def to_thread(function, /, *args, **kwargs):
    check()
    current = operation.get()
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    owned = _threads.setdefault(asyncio.get_running_loop(), set())
    owned.add(task)
    if current is not None:
        current.threads.add(task)

    def finished(done):
        owned.discard(done)
        if current is not None:
            current.threads.discard(done)
        if not done.cancelled():
            done.exception()

    task.add_done_callback(finished)
    return await asyncio.shield(task)
