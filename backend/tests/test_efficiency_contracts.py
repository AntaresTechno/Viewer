"""Observable cancellation, persistence, session and streaming contracts."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import db as core_db
from app.core import deps
from app.models import Base, BookChapter, BookChapterContent, BookSourceRow, TocJob
from app.plugins import registry
from app.plugins.books import plugin
from app.services import background, content_cache, image_cache, search
from app.services.http_clients import AsyncClient, SyncClient, cookie_scope
from app.services.rule_interaction import interaction


def test_cancelled_content_waiter_does_not_cancel_others():
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch():
            entered.set()
            await release.wait()
            return "body"

        first = asyncio.create_task(content_cache.get_or_fetch("cancel", fetch))
        await entered.wait()
        second = asyncio.create_task(content_cache.get_or_fetch("cancel", fetch))
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        release.set()
        assert await second == ("body", False)
        await background.shutdown()

    asyncio.run(run())


def test_image_leader_cancel_and_failure_retry(monkeypatch, tmp_path):
    monkeypatch.setattr(image_cache, "CACHE_DIR", tmp_path)

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch(*args, **kwargs):
            entered.set()
            await release.wait()
            return b"image", "image/png"

        first = asyncio.create_task(
            image_cache.get_image("https://image.test/a", _fetcher=fetch)
        )
        await entered.wait()
        second = asyncio.create_task(
            image_cache.get_image("https://image.test/a", _fetcher=fetch)
        )
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        release.set()
        assert await asyncio.wait_for(second, 2) == (b"image", "image/png")
        calls = 0

        async def flaky(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError("temporary")
            return b"image", "image/png"

        with pytest.raises(ValueError):
            await image_cache.get_image("https://image.test/retry", _fetcher=flaky)
        assert await image_cache.get_image(
            "https://image.test/retry", _fetcher=flaky
        ) == (b"image", "image/png")
        await background.shutdown()
        await image_cache.close_clients()

    asyncio.run(run())


def test_cookie_disabled_does_not_reuse_cookie_and_enabled_redirect_keeps_chain():
    seen = []

    def handle(request):
        seen.append(request.headers.get("cookie", ""))
        if request.url.path == "/set":
            return httpx.Response(
                302,
                headers={"set-cookie": "synthetic=one; Path=/", "location": "/final"},
            )
        return httpx.Response(200)

    with SyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        with cookie_scope(False):
            client.get("https://cookie.test/set")
        assert seen == ["", ""]
        seen.clear()
        with cookie_scope(True):
            client.get("https://cookie.test/set")
        assert seen == ["", "synthetic=one"]
        with cookie_scope(False):
            client.get("https://cookie.test/final")
        assert seen[-1] == ""


def test_parallel_async_cookie_chains_are_isolated():
    async def run():
        seen = []

        async def handle(request):
            if request.url.path in ("/a", "/b"):
                await asyncio.sleep(0)
                return httpx.Response(
                    302,
                    headers={
                        "set-cookie": f"id={request.url.path[1:]}; Path=/",
                        "location": request.url.path + "/final",
                    },
                )
            seen.append((request.url.path, request.headers.get("cookie")))
            return httpx.Response(200)

        async with AsyncClient(
            transport=httpx.MockTransport(handle), follow_redirects=True
        ) as client:

            async def one(path):
                with cookie_scope(True):
                    await client.get("https://cookie.test" + path)

            await asyncio.gather(one("/a"), one("/b"))
        assert sorted(seen) == [("/a/final", "id=a"), ("/b/final", "id=b")]

    asyncio.run(run())


@pytest.fixture
def books_app(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core_db.db, "engine", engine)
    monkeypatch.setattr(core_db.db, "session_factory", factory)

    async def user():
        return SimpleNamespace(id=1, is_superuser=True), ["*"]

    monkeypatch.setattr(deps, "get_current_user", user)
    monkeypatch.setattr(deps, "require_perm", lambda _: user)

    async def fetch(source, book, chapter, next_url, **kwargs):
        assert interaction.get() is None
        await asyncio.sleep(0.01)
        chapter["variableMap"] = json.dumps({"chapter": chapter["url"]})
        chapter["title"] = "updated"
        return "body"

    monkeypatch.setattr(
        registry, "get_engine", lambda *args: SimpleNamespace(get_content=fetch)
    )
    monkeypatch.setattr(registry, "plugin_enabled", lambda _: False)
    app = FastAPI()
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add(
                BookSourceRow(
                    source_url="https://source.test",
                    source_name="source",
                    raw_json=json.dumps({"bookSourceUrl": "https://source.test"}),
                )
            )
            for i in range(3):
                session.add(
                    BookChapter(
                        source_url="https://source.test",
                        book_url="https://source.test/book",
                        url=f"https://source.test/{i}",
                        title="old",
                        idx=i,
                    )
                )
            await session.commit()

    return app, factory, engine, seed


def test_prefetch_returns_then_persists_independent_chapter_states(books_app):
    app, factory, engine, seed = books_app

    async def run():
        await seed()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/books/content/prefetch",
                json={
                    "source_url": "https://source.test",
                    "book_url": "https://source.test/book",
                    "items": [
                        {"url": f"https://source.test/{i}", "title": "old"}
                        for i in range(3)
                    ],
                },
            )
            assert response.status_code == 200
            assert response.json()["queued"] == 3
            tasks = list(background._tasks[asyncio.get_running_loop()])
            await asyncio.gather(*tasks)
        async with factory() as session:
            chapters = (await session.execute(select(BookChapter))).scalars().all()
            assert all(
                ch.title == "updated"
                and json.loads(ch.variable_map)["chapter"] == ch.url
                for ch in chapters
            )
        await background.shutdown()
        await engine.dispose()

    asyncio.run(run())


def test_download_persists_title_variables_and_body(books_app):
    app, factory, engine, seed = books_app
    plugin._DL_JOBS.clear()

    async def run():
        await seed()
        async with factory() as session:
            session.add(
                BookChapterContent(
                    source_url="https://source.test",
                    book_url="https://source.test/book",
                    url="https://source.test/0",
                    title="old",
                    content="",
                )
            )
            await session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/books/library/download",
                json={
                    "sourceUrl": "https://source.test",
                    "bookUrl": "https://source.test/book",
                },
            )
            assert response.status_code == 200
            await asyncio.gather(*list(background._tasks[asyncio.get_running_loop()]))
        async with factory() as session:
            chapters = (await session.execute(select(BookChapter))).scalars().all()
            bodies = (await session.execute(select(BookChapterContent))).scalars().all()
            assert len(bodies) == 3
            assert all(
                body.title == "updated" and body.content == "body" for body in bodies
            )
            assert all(ch.title == "updated" and ch.variable_map for ch in chapters)
        assert next(iter(plugin._DL_JOBS.values()))["done"] == 3
        await background.shutdown()
        await engine.dispose()

    asyncio.run(run())
    plugin._DL_JOBS.clear()


def test_search_fast_source_streams_before_slow_and_final_order_is_stable():
    async def run():
        release = asyncio.Event()

        async def find(src, key, page):
            if src["slow"]:
                await release.wait()
            return [{"name": str(src["index"])}] * 150

        engine = SimpleNamespace(search_book=find)
        rows = [
            {
                "raw": json.dumps({"index": i, "slow": i == 0}),
                "engine": "legado",
                "url": str(i),
                "name": str(i),
            }
            for i in range(2)
        ]
        stream = search.events(
            rows,
            {"sourceCount": 2, "totalSources": 2, "sourceLimit": 60},
            "key",
            1,
            lambda _: engine,
        )
        assert (await anext(stream))[0] == "start"
        event, data = await asyncio.wait_for(anext(stream), 2)
        assert event == "source" and data["index"] == 1
        release.set()
        assert (await anext(stream))[0] == "source"
        event, data = await anext(stream)
        assert event == "done"
        assert len(data["items"]) == 200
        assert data["items"][0]["name"] == "0" and data["items"][-1]["name"] == "1"
        await stream.aclose()
        await background.shutdown()

    asyncio.run(run())


def test_recover_interrupted_and_queued_toc_jobs(books_app, monkeypatch):
    from app.services import toc_queue

    _, factory, engine, seed = books_app
    handled = []

    async def process(job_id):
        handled.append(job_id)

    monkeypatch.setattr(toc_queue, "process_job", process)

    async def run():
        await seed()
        async with factory() as session:
            queued = TocJob(source_url="s", book_url="b", status="queued")
            session.add_all(
                [queued, TocJob(source_url="s", book_url="c", status="running")]
            )
            await session.commit()
            queued_id = queued.id
        queue = toc_queue.TocQueue()
        await queue.recover()
        await queue._q.join()
        assert handled == [queued_id]
        async with factory() as session:
            running = await session.scalar(select(TocJob).where(TocJob.book_url == "c"))
            assert running.status == "error"
        await queue.shutdown()
        await engine.dispose()

    asyncio.run(run())


def test_body_failure_cleans_shared_task_and_next_request_retries():
    async def run():
        calls = 0

        async def fetch():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ValueError("temporary")
            return "body"

        with pytest.raises(ValueError):
            await content_cache.get_or_fetch("retry-body", fetch)
        assert await content_cache.get_or_fetch("retry-body", fetch) == ("body", False)
        assert calls == 2
        await background.shutdown()

    asyncio.run(run())


def test_cache_is_loop_local_and_key_includes_book_and_source_rules():
    async def run():
        return await content_cache.get_or_fetch(
            "same-key", lambda: asyncio.sleep(0, result="body")
        )

    assert asyncio.run(run()) == ("body", False)
    assert asyncio.run(run()) == ("body", False)
    key = content_cache.cache_key(
        "source", "chapter", book_url="first", source={"rule": "one"}
    )
    assert key != content_cache.cache_key(
        "source", "chapter", book_url="second", source={"rule": "one"}
    )
    assert key != content_cache.cache_key(
        "source", "chapter", book_url="first", source={"rule": "two"}
    )


def test_cancelled_sync_search_keeps_global_slot_until_thread_finishes(monkeypatch):
    import threading

    from app.core.config import settings
    from app.services.rule_work import to_thread

    monkeypatch.setattr(settings, "search_global_concurrency", 1)
    monkeypatch.setattr(settings, "search_concurrency", 1)
    entered, release = threading.Event(), threading.Event()

    async def run():
        pool = search.Scheduler()
        first_request, second_request = object(), object()

        async def first():
            def block():
                entered.set()
                assert release.wait(2)

            await to_thread(block)
            return {"items": []}

        pool.submit(first_request, first)
        while not entered.is_set():
            await asyncio.sleep(0.001)
        pool.cancel(first_request)
        second_started = asyncio.Event()

        async def second():
            second_started.set()
            return {"items": []}

        result = pool.submit(second_request, second)
        await asyncio.sleep(0.03)
        assert pool.active == 1 and not second_started.is_set()
        release.set()
        await asyncio.wait_for(result, 2)
        assert second_started.is_set()
        await background.shutdown()

    try:
        asyncio.run(run())
    finally:
        release.set()


def test_search_scheduler_rotates_requests_and_enforces_both_limits(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "search_global_concurrency", 2)
    monkeypatch.setattr(settings, "search_concurrency", 1)

    async def run():
        pool = search.Scheduler()
        active, per_request, order = 0, {}, []
        release = asyncio.Event()

        def factory(name, index):
            async def source():
                nonlocal active
                active += 1
                per_request[name] = per_request.get(name, 0) + 1
                assert active <= 2 and per_request[name] <= 1
                order.append((name, index))
                if index == 0:
                    await release.wait()
                await asyncio.sleep(0.001)
                active -= 1
                per_request[name] -= 1
                return {"items": []}

            return source

        futures = []
        for name in ("a", "b", "c"):
            for index in range(5):
                futures.append(pool.submit(name, factory(name, index)))
        await asyncio.sleep(0.01)
        assert order == [("a", 0), ("b", 0)]
        release.set()
        await asyncio.gather(*futures)
        assert order.index(("c", 0)) < order.index(("a", 4))
        await background.shutdown()

    asyncio.run(run())


def test_search_cancel_before_task_starts_releases_capacity(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "search_global_concurrency", 1)

    async def run():
        pool = search.Scheduler()

        async def source():
            return {"items": []}

        request = object()
        cancelled = pool.submit(request, source)
        pool.cancel(request)
        next_result = pool.submit(object(), source)
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert await asyncio.wait_for(next_result, 2) == {"items": []}
        await background.shutdown()
        assert pool.active == 0 and not pool.running

    asyncio.run(run())


def test_search_shutdown_cancels_queued_sources_without_starting_them(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "search_global_concurrency", 1)

    async def run():
        pool = search.Scheduler()
        started = asyncio.Event()

        async def blocked():
            started.set()
            await asyncio.Event().wait()

        async def never_start():
            pytest.fail("Shutdown must not start a queued source")

        running = pool.submit(object(), blocked)
        queued = pool.submit(object(), never_start)
        await started.wait()
        await background.shutdown()
        assert running.cancelled() and queued.cancelled()
        assert pool.active == 0 and not pool.queues

    asyncio.run(run())


def test_shutdown_stops_new_work_and_drains_threads_before_resources_close():
    import threading

    from app.services.rule_work import to_thread

    entered, release = threading.Event(), threading.Event()

    async def run():
        async def work():
            def block():
                entered.set()
                assert release.wait(2)

            await to_thread(block)

        task = background.spawn(work(), background=True)
        while not entered.is_set():
            await asyncio.sleep(0.001)
        shutdown = asyncio.create_task(background.shutdown())
        await asyncio.sleep(0.02)
        assert not shutdown.done()
        with pytest.raises(RuntimeError, match="停止"):
            background.spawn(asyncio.sleep(0))
        release.set()
        await asyncio.wait_for(shutdown, 2)
        assert task.cancelled()
        assert not background._tasks.get(asyncio.get_running_loop())

    try:
        asyncio.run(run())
    finally:
        release.set()


def test_download_without_toc_does_not_hold_database_transaction_during_network(
    books_app, monkeypatch
):
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession

    app, original_factory, engine, seed = books_app
    sessions = []

    class Tracked(AsyncSession):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.owner = asyncio.current_task()
            sessions.append(self)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=Tracked)
    monkeypatch.setattr(core_db.db, "session_factory", factory)
    books = []

    async def info(source, book):
        assert not any(s.in_transaction() for s in sessions)
        return book

    async def toc(source, book, url):
        assert not any(s.in_transaction() for s in sessions)
        return [
            {"index": i, "url": f"https://source.test/{i}", "title": "old"}
            for i in range(3)
        ]

    async def content(source, book, chapter, next_url, **kwargs):
        assert not any(
            s.in_transaction() for s in sessions if s.owner is asyncio.current_task()
        )
        books.append(book)
        book["isolated"] = chapter["url"]
        await asyncio.sleep(0.01)
        assert book["isolated"] == chapter["url"]
        chapter["variableMap"] = chapter["url"]
        return "body"

    monkeypatch.setattr(
        registry,
        "get_engine",
        lambda *args: SimpleNamespace(book_info=info, get_toc=toc, get_content=content),
    )
    app = FastAPI()
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def run():
        await seed()
        async with original_factory() as db:
            await db.execute(delete(BookChapter))
            await db.commit()
        plugin._DL_JOBS.clear()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            result = await client.post(
                "/api/books/library/download",
                json={
                    "sourceUrl": "https://source.test",
                    "bookUrl": "https://source.test/book",
                },
            )
            assert result.status_code == 200
            await asyncio.gather(*list(background._tasks[asyncio.get_running_loop()]))
        job = next(iter(plugin._DL_JOBS.values()))
        assert job["done"] == 3 and not job["error"], json.dumps(
            job, ensure_ascii=False
        )
        assert len({id(book) for book in books}) == 3
        await background.shutdown()
        await engine.dispose()

    asyncio.run(run())
    plugin._DL_JOBS.clear()


def test_latest_shelf_job_survives_global_history_pruning(books_app):
    from app.services.toc_queue import _prune_history, latest_job_map

    _, factory, engine, seed = books_app

    async def run():
        await seed()
        async with factory() as session:
            old = TocJob(source_url="s", book_url="old", status="error", error="retry")
            session.add(old)
            await session.flush()
            original_id = old.id
            for i in range(810):
                session.add(TocJob(source_url="s", book_url="new", status="done"))
            await session.commit()
            await _prune_history(session)
            jobs = await latest_job_map(session, {("s", "old")})
            assert jobs[("s", "old")].id == original_id
            assert jobs[("s", "old")].error == "retry"
        await engine.dispose()

    asyncio.run(run())


def test_stream_api_flushes_fast_source_and_disconnect_cancels_queued_work(
    books_app, monkeypatch
):
    app, factory, engine, seed = books_app

    async def run():
        await seed()
        async with factory() as session:
            row = await session.scalar(select(BookSourceRow))
            row.raw_json = json.dumps({"slow": True})
            session.add(
                BookSourceRow(
                    source_url="https://fast.test",
                    source_name="fast",
                    raw_json=json.dumps({"slow": False}),
                )
            )
            await session.commit()
        slow_cancelled = asyncio.Event()

        async def find(source, key, page):
            if source["slow"]:
                try:
                    await asyncio.Event().wait()
                finally:
                    slow_cancelled.set()
            return [{"name": "fast"}]

        monkeypatch.setattr(
            registry, "get_engine", lambda *args: SimpleNamespace(search_book=find)
        )
        streaming_app = FastAPI()
        streaming_app.include_router(plugin.create_router(None), prefix="/api/books")
        incoming, outgoing = asyncio.Queue(), asyncio.Queue()
        await incoming.put(
            {"type": "http.request", "body": b'{"key":"test"}', "more_body": False}
        )

        async def send(message):
            await outgoing.put(message)

        scope = {
            "type": "http",
            "http_version": "1.1",
            "asgi": {"version": "3.0", "spec_version": "2.0"},
            "method": "POST",
            "scheme": "http",
            "path": "/api/books/search/stream",
            "raw_path": b"/api/books/search/stream",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "server": ("test", 80),
            "client": ("test", 1234),
        }
        task = asyncio.create_task(streaming_app(scope, incoming.get, send))
        messages = []
        while True:
            message = await asyncio.wait_for(outgoing.get(), 2)
            messages.append(message)
            if b"event: source" in message.get("body", b""):
                assert b'"fast"' in message["body"]
                break
        headers = dict(messages[0]["headers"])
        assert headers[b"x-accel-buffering"] == b"no"
        assert not slow_cancelled.is_set()
        await incoming.put({"type": "http.disconnect"})
        await asyncio.wait_for(task, 2)
        await asyncio.wait_for(slow_cancelled.wait(), 2)
        await background.shutdown()
        assert search.scheduler().active == 0
        await engine.dispose()

    asyncio.run(run())


def test_stream_done_matches_original_search_with_source_errors(books_app, monkeypatch):
    _, factory, engine, seed = books_app

    async def find(source, key, page):
        return [
            {"name": "book"},
            {"_error": True, "originName": "source", "message": "controlled"},
        ]

    monkeypatch.setattr(
        registry, "get_engine", lambda *args: SimpleNamespace(search_book=find)
    )
    app = FastAPI()
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def run():
        await seed()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            original = (
                await client.post("/api/books/search", json={"key": "key"})
            ).json()
            response = await client.post(
                "/api/books/search/stream", json={"key": "key"}
            )
        data = response.text.split("event: done\ndata: ")[1].split("\n\n")[0]
        assert json.loads(data) == original
        assert original["items"] == [{"name": "book"}]
        assert original["errors"][0]["message"] == "controlled"
        await background.shutdown()
        await engine.dispose()

    asyncio.run(run())
