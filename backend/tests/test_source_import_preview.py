"""Selective import snapshots, classification and per-destination permissions."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import models
from app.legado_rule.net import StrResponse

VALUES = [
    {
        "bookSourceName": "梧桐中文",
        "bookSourceUrl": "https://text.test",
        "bookSourceType": 0,
        "ruleContent": {"content": ".article@html", "imageStyle": "0"},
    },
    {
        "bookSourceName": "下载源",
        "bookSourceUrl": "https://download.test",
        "bookSourceType": 3,
    },
    {
        "bookSourceName": "漫画源",
        "bookSourceUrl": "https://comic.test",
        "bookSourceType": 2,
    },
    {
        "bookSourceName": "视频源",
        "bookSourceUrl": "https://video.test",
        "bookSourceType": 4,
    },
    {"sourceName": "文章订阅", "sourceUrl": "https://rss.test", "ruleImage": "$.cover"},
]
SOURCE_URL = "https://sources.test/all.json"


@pytest.fixture
def import_app(monkeypatch):
    from app.core import db, deps
    from app.legado_rule import net
    from app.plugins import registry
    from app.plugins.books import plugin as books
    from app.plugins.protocol_legado import plugin as protocol

    state = SimpleNamespace(permissions=["*"], fetched=[], values=VALUES)

    async def current_user():
        return SimpleNamespace(id=1, is_superuser=False), state.permissions

    def require_perm(key):
        async def checker(current=Depends(current_user)):
            if "*" not in state.permissions and key not in state.permissions:
                raise HTTPException(403, "缺少权限")
            return current

        return checker

    async def fake_fetch(url, **kwargs):
        state.fetched.append(url)
        return StrResponse(url, json.dumps(state.values), 200, {})

    monkeypatch.setattr(deps, "get_current_user", current_user)
    monkeypatch.setattr(deps, "require_perm", require_perm)
    monkeypatch.setattr(net, "fetch", fake_fetch)
    monkeypatch.setattr(registry, "engine_keys", lambda: ["legado"])
    state.app = FastAPI()
    state.app.include_router(books.create_router(None), prefix="/api/books")
    state.app.include_router(
        protocol.create_router(None), prefix="/api/protocol-legado"
    )
    state.db_dependency = db.get_db
    return state


async def scenario_with_db(state, scenario):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)

    async def session_dependency():
        async with factory() as session:
            yield session

    state.app.dependency_overrides[state.db_dependency] = session_dependency
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=state.app), base_url="http://test"
        ) as client:
            await scenario(client, factory)
    finally:
        await engine.dispose()


def test_preview_does_not_write_and_protocol_import_uses_only_selected_snapshot(
    import_app,
):
    async def scenario(client, factory):
        preview = await client.post(
            "/api/protocol-legado/preview/sources", json={"src": SOURCE_URL}
        )
        assert preview.status_code == 200, preview.text
        entries = preview.json()["items"]
        assert [item["kind"] for item in entries] == [
            "books",
            "books",
            "comic",
            "video",
            "subscriptions",
        ]
        async with factory() as session:
            for model in (
                models.BookSourceRow,
                models.RssSourceRow,
                models.MediaSourceRow,
            ):
                assert not (await session.execute(select(model))).scalars().all()
        # 远程列表变化后，确认仍然使用勾选时的快照，且不再次拉取。
        import_app.values = [{"bookSourceUrl": "https://changed.test"}]
        chosen = [entries[0]["source"], entries[3]["source"]]
        result = await client.post(
            "/api/protocol-legado/import/sources",
            json={"src": SOURCE_URL, "data": json.dumps(chosen)},
        )
        assert result.status_code == 201, result.text
        assert result.json()["added"] == 2
        assert import_app.fetched == [SOURCE_URL]
        async with factory() as session:
            assert [
                row.source_url
                for row in (
                    await session.execute(select(models.BookSourceRow))
                ).scalars()
            ] == [VALUES[0]["bookSourceUrl"]]
            assert [
                row.source_key
                for row in (
                    await session.execute(select(models.MediaSourceRow))
                ).scalars()
            ] == [VALUES[3]["bookSourceUrl"]]
            assert (
                not (await session.execute(select(models.RssSourceRow))).scalars().all()
            )

    asyncio.run(scenario_with_db(import_app, scenario))


def test_books_preview_disables_other_categories_and_import_skips_them(import_app):
    async def scenario(client, factory):
        preview = await client.post(
            "/api/books/sources/preview",
            json={"data": "\ufeff" + json.dumps({"items": VALUES})},
        )
        assert preview.status_code == 200, preview.text
        assert [item["selectable"] for item in preview.json()["items"]] == [
            True,
            True,
            False,
            False,
            False,
        ]
        # 即使绕过 UI 直接提交混合数组，媒体也不会进入普通书源表。
        result = await client.post(
            "/api/books/sources/import", json={"data": json.dumps(VALUES)}
        )
        assert result.status_code == 201, result.text
        assert result.json() == {"added": 2, "updated": 0, "skipped": 3}
        async with factory() as session:
            assert (
                len(
                    (await session.execute(select(models.BookSourceRow)))
                    .scalars()
                    .all()
                )
                == 2
            )

    asyncio.run(scenario_with_db(import_app, scenario))


def test_protocol_checks_permissions_for_selected_categories_only(import_app):
    import_app.permissions = ["books.sources.manage"]

    async def scenario(client, factory):
        preview = await client.post(
            "/api/protocol-legado/preview/sources", json={"src": SOURCE_URL}
        )
        assert preview.status_code == 200, preview.text
        entries = preview.json()["items"]
        assert [item["selectable"] for item in entries] == [
            True,
            True,
            False,
            False,
            False,
        ]
        denied = await client.post(
            "/api/protocol-legado/import/sources",
            json={"src": SOURCE_URL, "data": json.dumps([VALUES[0], VALUES[2]])},
        )
        assert denied.status_code == 403
        async with factory() as session:
            assert (
                not (await session.execute(select(models.BookSourceRow)))
                .scalars()
                .all()
            )
        allowed = await client.post(
            "/api/protocol-legado/import/sources",
            json={"src": SOURCE_URL, "data": json.dumps([VALUES[0]])},
        )
        assert allowed.status_code == 201, allowed.text
        assert allowed.json()["added"] == 1
        empty = await client.post(
            "/api/protocol-legado/import/sources",
            json={"src": SOURCE_URL, "data": "[]"},
        )
        assert empty.status_code == 400

    asyncio.run(scenario_with_db(import_app, scenario))


def test_preview_reports_malformed_sources_and_unknown_engines(import_app):
    async def scenario(client, factory):
        values = [
            None,
            {"bookSourceName": "无地址"},
            {"bookSourceUrl": "https://unknown.test", "bookSourceType": 99},
            {"bookSourceUrl": "https://engine.test", "viewEngine": "missing"},
        ]
        response = await client.post(
            "/api/books/sources/preview", json={"data": json.dumps(values)}
        )
        assert response.status_code == 200, response.text
        assert all(
            not item["selectable"] and item["reason"]
            for item in response.json()["items"]
        )
        assert response.json()["skipped"] == 4

    asyncio.run(scenario_with_db(import_app, scenario))
