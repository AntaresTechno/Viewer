"""Reader progress API and upgrades on isolated SQLite databases."""

import asyncio
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base


def test_legacy_progress_migration_preserves_offsets_and_is_idempotent():
    from app.core.db import _migrate_sqlite

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(text("DROP TABLE read_progress"))
            await conn.execute(
                text(
                    "CREATE TABLE read_progress (id INTEGER PRIMARY KEY, user_id INTEGER, book_url VARCHAR(1024), chapter_index INTEGER, chapter_title VARCHAR(256), offset INTEGER, updated_at DATETIME)"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO read_progress VALUES (1,1,'sample',4,'第四章',820,'2026-10-06')"
                )
            )
            await _migrate_sqlite(conn)
            await _migrate_sqlite(conn)
            row = (
                await conn.execute(
                    text(
                        "SELECT chapter_index, offset, read_mode, read_ratio FROM read_progress"
                    )
                )
            ).one()
            assert tuple(row) == (4, 820, "", None)
        await engine.dispose()

    asyncio.run(scenario())


def test_progress_stores_layout_ratio_and_preserves_user_isolation(monkeypatch):
    from app.core import deps
    from app.core.db import get_db
    from app.plugins.books import plugin

    current = {"id": 1}

    async def user():
        return SimpleNamespace(id=current["id"]), ["books.progress.write"]

    monkeypatch.setattr(deps, "get_current_user", user)
    monkeypatch.setattr(deps, "require_perm", lambda _permission: user)
    engine = create_async_engine("sqlite+aiosqlite://")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session():
        async with factory() as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_db] = session
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def scenario():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            payload = {
                "bookUrl": "sample",
                "chapterIndex": 4,
                "chapterTitle": "第四章",
                "offset": 7,
                "mode": "paged",
                "ratio": 0.52,
            }
            assert (
                await client.post("/api/books/progress", json=payload)
            ).status_code == 200
            result = (
                await client.get("/api/books/progress", params={"book_url": "sample"})
            ).json()["progress"]
            assert (
                result["chapterIndex"],
                result["offset"],
                result["mode"],
                result["ratio"],
            ) == (4, 7, "paged", 0.52)
            current["id"] = 2
            assert (
                await client.get("/api/books/progress", params={"book_url": "sample"})
            ).json()["progress"] is None
            current["id"] = 1
            for invalid in [{"ratio": 1.5}, {"ratio": -0.1}, {"mode": "unknown"}]:
                assert (
                    await client.post(
                        "/api/books/progress", json={**payload, **invalid}
                    )
                ).status_code == 422
            # Older clients keep their original offset contract and clear stale ratios.
            assert (
                await client.post(
                    "/api/books/progress",
                    json={"bookUrl": "sample", "chapterIndex": 3, "offset": 800},
                )
            ).status_code == 200
            old = (
                await client.get("/api/books/progress", params={"book_url": "sample"})
            ).json()["progress"]
            assert (old["offset"], old["mode"], old["ratio"]) == (800, "", None)
        await engine.dispose()

    asyncio.run(scenario())
