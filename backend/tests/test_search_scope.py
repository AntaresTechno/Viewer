"""Search scope must not broaden an explicitly empty selection."""

import asyncio
import json
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base, BookSourceRow


def test_explicit_scope_and_limit_metadata(monkeypatch):
    from app.core import deps
    from app.core.db import get_db
    from app.plugins import registry
    from app.plugins.books import plugin

    async def user():
        return SimpleNamespace(id=1), ["books.search"]

    monkeypatch.setattr(deps, "get_current_user", user)
    monkeypatch.setattr(deps, "require_perm", lambda _: user)
    requested = []

    async def search(source, key, page):
        requested.append(source["bookSourceUrl"])
        return []

    monkeypatch.setattr(
        registry,
        "get_engine",
        lambda _name, _context: SimpleNamespace(search_book=search),
    )
    engine = create_async_engine("sqlite+aiosqlite://")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session():
        async with factory() as db:
            yield db

    app = FastAPI()
    app.dependency_overrides[get_db] = session
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def scenario():
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with factory() as db:
                for i in range(1, 63):
                    url = f"https://scope-{i}.test"
                    db.add(
                        BookSourceRow(
                            id=i,
                            source_url=url,
                            source_name=str(i),
                            raw_json=json.dumps({"bookSourceUrl": url}),
                            enabled=i != 62,
                        )
                    )
                await db.commit()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                for ids in ([], [999], [62]):
                    result = (
                        await client.post(
                            "/api/books/search",
                            json={"key": "scope", "source_ids": ids},
                        )
                    ).json()
                    assert result["sourceCount"] == result["totalSources"] == 0
                    assert requested == []
                result = (
                    await client.post(
                        "/api/books/search", json={"key": "scope", "source_ids": [61]}
                    )
                ).json()
                assert result["sourceCount"] == result["totalSources"] == 1
                assert requested == ["https://scope-61.test"]
                requested.clear()
                result = (
                    await client.post("/api/books/search", json={"key": "scope"})
                ).json()
                assert (
                    result["sourceCount"],
                    result["totalSources"],
                    result["sourceLimit"],
                ) == (60, 61, 60)
                assert len(requested) == len(set(requested)) == 60
                assert "https://scope-62.test" not in requested
        finally:
            await engine.dispose()

    asyncio.run(scenario())
