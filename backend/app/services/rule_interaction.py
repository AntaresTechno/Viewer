"""Request-scoped human interaction; background rules have no UI authority."""

from __future__ import annotations

import asyncio
import re
import threading
from contextvars import ContextVar
from dataclasses import dataclass, field, replace

VERIFICATION_WAIT_SECONDS = 180


@dataclass
class Interaction:
    client: str
    owner: int | None = None
    permitted: bool = False
    closed: threading.Event = field(default_factory=threading.Event)
    waiting: threading.Event = field(default_factory=threading.Event)
    operation_closed: threading.Event = field(default_factory=threading.Event)

    def active(self):
        return (
            self.permitted
            and not self.closed.is_set()
            and not self.operation_closed.is_set()
        )


interaction: ContextVar[Interaction | None] = ContextVar(
    "rule_interaction", default=None
)


def authorize(user, permissions):
    scope = interaction.get()
    if scope is None:
        return

    def can(key):
        return user.is_superuser or any(
            p in permissions for p in ("*", key, key.split(".")[0] + ".*")
        )

    scope.owner = user.id
    scope.permitted = can("webview.use") and can("legado.login")


class InteractionMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        client = headers.get(b"x-viewer-interaction", b"").decode(
            "ascii", errors="ignore"
        )
        state = (
            Interaction(client)
            if re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", client)
            else None
        )
        token = interaction.set(state)
        queue = asyncio.Queue(maxsize=1)

        async def monitor():
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    state.closed.set()
                await queue.put(message)
                if message["type"] == "http.disconnect":
                    return

        watcher = asyncio.create_task(monitor()) if state else None

        async def incoming():
            if not state:
                return await receive()
            if state.closed.is_set() and queue.empty():
                return {"type": "http.disconnect"}
            return await queue.get()

        try:
            await self.app(scope, incoming, send)
        finally:
            if state:
                state.closed.set()
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            interaction.reset(token)


async def with_human_timeout(coro, seconds):
    """Keep search's ordinary budget while pausing it for an explicit UI wait."""
    parent = interaction.get()
    if parent is None or not parent.active():
        return await asyncio.wait_for(coro, seconds)
    child = replace(
        parent, waiting=threading.Event(), operation_closed=threading.Event()
    )
    token = interaction.set(child)
    try:
        task = asyncio.create_task(coro)
    finally:
        interaction.reset(token)
    elapsed = 0.0
    try:
        while elapsed < seconds:
            started = asyncio.get_running_loop().time()
            was_waiting = child.waiting.is_set()
            done, _ = await asyncio.wait({task}, timeout=min(0.2, seconds - elapsed))
            if done:
                return await task
            if not was_waiting and not child.waiting.is_set():
                elapsed += asyncio.get_running_loop().time() - started
        raise TimeoutError()
    finally:
        child.operation_closed.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
