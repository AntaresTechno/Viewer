"""Application-owned tasks independent of HTTP request lifetimes."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any
from weakref import WeakKeyDictionary

_tasks: WeakKeyDictionary = WeakKeyDictionary()
_stopping: WeakKeyDictionary = WeakKeyDictionary()


def start() -> None:
    _stopping[asyncio.get_running_loop()] = False


def accepting() -> bool:
    return not _stopping.get(asyncio.get_running_loop(), False)


def spawn(
    coro: Coroutine[Any, Any, Any], *, background: bool = False, context=None
) -> asyncio.Task:
    loop = asyncio.get_running_loop()
    if _stopping.get(loop, False):
        coro.close()
        raise RuntimeError("应用正在停止，不能创建新任务")
    from .rule_interaction import interaction
    from .rule_work import Operation, operation

    started = False

    async def run():
        nonlocal started
        started = True
        work = Operation()
        work_token = operation.set(work)
        try:
            return await coro
        finally:
            work.closed.set()
            await work.drain()
            operation.reset(work_token)

    token = interaction.set(None) if background else None
    try:
        task = loop.create_task(run(), context=context)
    finally:
        if token is not None:
            interaction.reset(token)
    owned = _tasks.setdefault(loop, set())
    owned.add(task)

    def finished(done: asyncio.Task) -> None:
        if not started:
            coro.close()
        owned.discard(done)
        if not done.cancelled():
            done.exception()

    task.add_done_callback(finished)
    return task


async def shutdown() -> None:
    loop = asyncio.get_running_loop()
    _stopping[loop] = True
    tasks = list(_tasks.get(loop, ()))
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    # Task callbacks release scheduler slots and cancel remaining queues.
    await asyncio.sleep(0)
    _tasks.pop(loop, None)
