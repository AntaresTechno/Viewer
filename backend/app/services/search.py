"""Fair source scheduling and a common aggregate/stream search contract."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict, deque
from contextvars import copy_context
from weakref import WeakKeyDictionary

from ..core.config import settings
from .background import accepting, spawn
from .rule_interaction import with_human_timeout
from .rule_work import Operation, operation


class Scheduler:
    def __init__(self):
        self.queues = OrderedDict()
        self.running: dict[object, set[asyncio.Task]] = {}
        self.active = 0

    def submit(self, request, factory):
        future = asyncio.get_running_loop().create_future()
        self.queues.setdefault(request, deque()).append(
            (future, factory, copy_context())
        )
        self._pump()
        return future

    def _pump(self):
        if not accepting():
            for queue in self.queues.values():
                for future, _, _ in queue:
                    future.cancel()
            self.queues.clear()
            return
        while self.active < settings.search_global_concurrency and self.queues:
            selected = None
            for _ in range(len(self.queues)):
                request, queue = self.queues.popitem(last=False)
                if len(self.running.get(request, ())) < settings.search_concurrency:
                    selected = request, queue.popleft()
                if queue:
                    self.queues[request] = queue
                if selected:
                    break
            if selected is None:
                break
            request, item = selected
            task = spawn(self._run(request, item), context=item[2])
            self.active += 1
            self.running.setdefault(request, set()).add(task)

            def finished(done, request=request, future=item[0]):
                if not future.done():
                    future.cancel()
                self.active -= 1
                tasks = self.running.get(request)
                if tasks is not None:
                    tasks.discard(done)
                    if not tasks:
                        self.running.pop(request, None)
                self._pump()

            task.add_done_callback(finished)

    async def _run(self, request, item):
        future, factory, _ = item
        work = Operation()
        token = operation.set(work)
        try:
            result = await with_human_timeout(factory(), seconds=25)
            if not future.done():
                future.set_result(result)
        except asyncio.CancelledError:
            future.cancel()
            raise
        except Exception as exc:  # noqa: BLE001 - isolate one source
            if not future.done():
                future.set_result({"error": f"{type(exc).__name__}: {exc}"})
        finally:
            work.closed.set()
            await work.drain()
            operation.reset(token)

    def cancel(self, request):
        for future, _, _ in self.queues.pop(request, ()):
            future.cancel()
        for task in tuple(self.running.get(request, ())):
            task.cancel()


_schedulers: WeakKeyDictionary = WeakKeyDictionary()


def scheduler() -> Scheduler:
    loop = asyncio.get_running_loop()
    if loop not in _schedulers:
        _schedulers[loop] = Scheduler()
    return _schedulers[loop]


def aggregate(groups: dict, metadata: dict) -> dict:
    items, errors = [], []
    for index in sorted(groups):
        result = groups[index]
        items.extend(result["items"])
        errors.extend(result["errors"])
    return {"items": items[:200], "errors": errors, **metadata}


async def events(rows: list[dict], metadata: dict, key: str, page: int, engine_for):
    queue = asyncio.Queue()
    request = object()
    pool = scheduler()
    groups = {}
    try:
        yield "start", metadata
        for index, row in enumerate(rows):

            async def run(row=row):
                engine = engine_for(row["engine"])
                return {
                    "items": await engine.search_book(
                        json.loads(row["raw"]), key, max(1, page)
                    )
                }

            future = pool.submit(request, run)
            future.add_done_callback(
                lambda done, index=index: queue.put_nowait((index, done))
            )
        for completed in range(len(rows)):
            index, future = await queue.get()
            if future.cancelled():
                raise asyncio.CancelledError()
            value = future.result()
            row = rows[index]
            errors = []
            if "error" in value:
                errors = [
                    {
                        "_error": True,
                        "origin": row["url"],
                        "originName": row["name"],
                        "message": value["error"],
                    }
                ]
            items = []
            for item in value.get("items", []):
                (errors if item.get("_error") else items).append(item)
            result = {
                "index": index,
                "items": items,
                "errors": errors,
                "completed": completed + 1,
            }
            groups[index] = result
            yield "source", result
        yield "done", aggregate(groups, metadata)
    finally:
        pool.cancel(request)
