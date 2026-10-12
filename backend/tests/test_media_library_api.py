"""Media plugin API lifecycle on an isolated in-memory database.

Covers source import (fqdj → video), library add idempotency, multi-user
isolation, progress merge and delete-with-progress.
"""

from __future__ import annotations

import asyncio
import json
import types

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import models


def _make_app(monkeypatch, user):
    from app.core import db as core_db
    from app.core import deps as core_deps

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core_db.db, "engine", engine, raising=False)
    monkeypatch.setattr(core_db.db, "session_factory", factory, raising=False)

    holder = {"user": user}

    def perms():
        u = holder["user"]
        if u.is_superuser:
            return ["*"]
        return [
            "media.read",
            "media.library.write",
            "media.sources.read",
            "media.sources.manage",
        ]

    async def fake_current_user():
        return holder["user"], perms()

    def fake_require_perm(_permission: str):
        async def checker(current=core_deps.Depends(fake_current_user)):
            return current

        return checker

    monkeypatch.setattr(core_deps, "get_current_user", fake_current_user)
    monkeypatch.setattr(core_deps, "require_perm", fake_require_perm)

    from app.plugins.media import plugin

    app = FastAPI()
    app.include_router(plugin.create_router(None), prefix="/api/media")
    return engine, factory, app, holder


async def _run(client, method, path, **kw):
    return await client.request(method, path, **kw)


@pytest.mark.parametrize(
    "failure,status",
    [
        ("unsafe", 400),
        ("connect", 502),
        ("redirects", 502),
        ("timeout", 504),
    ],
)
def test_media_resource_reports_upstream_failures(monkeypatch, failure, status):
    from app.plugins.media import proxy, service, tickets

    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, factory, app, _holder = _make_app(monkeypatch, user)

    async def resolve(*args):
        return (
            types.SimpleNamespace(
                kind="video", streams=[{"url": "https://public.example/media"}]
            ),
            None,
            None,
        )

    async def open_upstream(**kwargs):
        if failure == "unsafe":
            raise proxy.UnsafeMediaTarget("不允许回环地址")
        if failure == "connect":
            raise httpx.ConnectError("certificate failed")
        if failure == "timeout":
            raise httpx.ReadTimeout("read timed out")
        raise httpx.TooManyRedirects("redirect loop")

    monkeypatch.setattr(service, "resolve_unit", resolve)
    monkeypatch.setattr(proxy, "open_upstream", open_upstream)

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        async with factory() as db:
            source = models.MediaSourceRow(
                source_key="source",
                source_format="rss",
                media_kind="video",
                raw_json="{}",
            )
            db.add(source)
            await db.flush()
            row = models.MediaLibraryItem(
                user_id=1,
                source_id=source.id,
                item_key="item",
                item_url="https://public.example/item",
            )
            db.add(row)
            await db.commit()
            ticket = tickets.make_ticket(
                user_id=1, library_item_id=row.id, unit_key="ep1", resource_index=0
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/api/media/resource/{ticket}")
            assert response.status_code == status
            assert "detail" in response.json()
        await engine.dispose()

    asyncio.run(scenario())


def test_baozi_comic_discover_collect_and_read(monkeypatch):
    from app.legado_rule import web_book
    from app.legado_rule.net import StrResponse
    from app.plugins.media import proxy, tickets

    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, _factory, app, holder = _make_app(monkeypatch, user)
    source = {
        "bookSourceUrl": "https://cn.bzmanga.com",
        "bookSourceName": "包子漫画",
        "bookSourceType": 2,
        "exploreUrl": "全部::https://cn.bzmanga.com/api/list",
        "ruleExplore": {
            "bookList": "$.items[*]",
            "name": "$.name",
            "author": "$.author",
            "bookUrl": "https://cn.bzmanga.com/comic/{{$.comic_id}}",
            "coverUrl": "https://static-tw.baozimh.com/cover/{{$.topic_img}}",
        },
        "ruleBookInfo": {
            "init": "<js>java.t2s(result)</js>",
            "name": "class.comics-detail__title@text",
            "author": "class.comics-detail__author@text",
            "coverUrl": "tag.amp-img.0@src",
            "intro": "class.comics-detail__desc overflow-hidden@text",
        },
        "ruleToc": {
            "chapterList": "<js>java.t2s(result)</js>\nclass.comics-chapters",
            "chapterName": "tag.span@text",
            "chapterUrl": "tag.a@href",
        },
        "ruleContent": {
            "content": "@js: Array.from(java.getElements('class.comic-contain@amp-img'))"
            ".map(x => '<img src=\"' + x.attr('data-src') + '\">').join('\\n');",
        },
    }
    detail_html = (
        '<h1 class="comics-detail__title">漫畫A</h1>'
        '<div class="comics-detail__author">作者A</div>'
        '<amp-img src="https://static-tw.baozimh.com/cover/a.jpg"></amp-img>'
        '<div class="comics-detail__desc overflow-hidden">簡介</div>'
        '<div class="comics-chapters"><a href="/user/page_direct?comic_id=a&amp;section_slot=0&amp;chapter_slot=0"><span>第1話</span></a></div>'
        '<div class="comics-chapters"><a href="/user/page_direct?comic_id=a&amp;section_slot=0&amp;chapter_slot=1"><span>第2話</span></a></div>'
    )
    requested = []

    async def fetch(analyze_url):
        url = analyze_url.url
        requested.append(url)
        if "/api/list" in url:
            body = json.dumps(
                {
                    "items": [
                        {
                            "comic_id": "a",
                            "name": "漫画A",
                            "author": "作者A",
                            "topic_img": "a.jpg",
                        }
                    ]
                }
            )
        elif "/user/page_direct" in url:
            assert "&section_slot=0&chapter_slot=0" in url
            body = '<div class="comic-contain"><amp-img data-src="https://s1.bzcdn.net/1.jpg"></amp-img><amp-img data-src="https://s1.bzcdn.net/2.jpg"></amp-img></div>'
        else:
            body = detail_html
        return StrResponse(url=url, status=200, body=body)

    monkeypatch.setattr(web_book, "fetch_str", fetch)

    async def open_upstream(*, url, **_kwargs):
        async def upstream(request):
            return httpx.Response(
                200,
                headers={"content-type": "image/jpeg"},
                stream=httpx.ByteStream(request.url.path.encode()),
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        return await client.send(client.build_request("GET", url), stream=True), client

    monkeypatch.setattr(proxy, "open_upstream", open_upstream)

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                imported = await client.post(
                    "/api/media/sources/import", json={"data": json.dumps(source)}
                )
                assert imported.status_code == 201, imported.text
                source_id = (await client.get("/api/media/sources")).json()["items"][0][
                    "id"
                ]
                catalog = await client.get(
                    "/api/media/catalog",
                    params={
                        "sourceId": source_id,
                        "sortUrl": source["bookSourceUrl"] + "/api/list",
                    },
                )
                item = catalog.json()["items"][0]
                detail = await client.get(
                    "/api/media/catalog/detail",
                    params={
                        "sourceId": source_id,
                        "itemKey": item["itemKey"],
                        "itemUrl": item["itemUrl"],
                    },
                )
                assert detail.json()["title"] == "漫画A"
                assert detail.json()["intro"] == "简介"
                added = await client.post(
                    "/api/media/library",
                    json={"sourceId": source_id, "item": {**item, **detail.json()}},
                )
                assert added.status_code == 201, added.text
                library_id = added.json()["id"]
                units = await client.get(f"/api/media/library/{library_id}/units")
                assert units.status_code == 200, units.text
                assert [u["title"] for u in units.json()["items"]] == ["第1话", "第2话"]
                request_count = len(requested)
                await client.get(f"/api/media/library/{library_id}/units")
                assert (
                    len(requested) == request_count
                )  # A second read uses the saved catalog.
                saved = (await client.get(f"/api/media/library/{library_id}")).json()
                assert saved["title"] == "漫画A"
                assert saved["totalUnits"] == 2
                resolved = await client.post(
                    f"/api/media/library/{library_id}/units/0/resolve"
                )
                assert resolved.status_code == 200, resolved.text
                images = resolved.json()["images"]
                assert len(images) == 2
                assert [
                    tickets.verify_ticket(img["url"].rsplit("/", 1)[-1])["i"]
                    for img in images
                ] == [0, 1]
                for index, image in enumerate(images, 1):
                    resource = await client.get(image["url"])
                    assert resource.status_code == 200, resource.text
                    assert resource.content == f"/{index}.jpg".encode()
                    assert resource.headers["content-type"] == "image/jpeg"
                holder["user"] = types.SimpleNamespace(
                    id=2, username="u2", is_superuser=False
                )
                denied = await client.get(f"/api/media/library/{library_id}/units")
                assert denied.status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_media_library_api_import_add_progress_delete(monkeypatch):
    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, factory, app, _holder = _make_app(monkeypatch, user)

    fqdj = {
        "sourceUrl": "番茄短剧",
        "sourceName": "番茄短剧",
        "articleStyle": 2,
        "ruleArticles": "$.data",
        "ruleContent": "<video>...",
    }

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            # 导入 fqdj → 自动识别为视频
            imp = await _run(
                client,
                "POST",
                "/api/media/sources/import",
                json={"data": json.dumps([fqdj], ensure_ascii=False)},
            )
            assert imp.status_code == 201, imp.text
            body = imp.json()
            assert body["added"] == 1
            assert body["needsKind"] is False

            sources = (await _run(client, "GET", "/api/media/sources")).json()["items"]
            assert len(sources) == 1
            src = sources[0]
            assert src["mediaKind"] == "video"
            assert src["sourceFormat"] == "rss"
            assert src["sourceName"] == "番茄短剧"

            disabled = await _run(
                client,
                "POST",
                "/api/media/sources/batch-enabled",
                json={"ids": [src["id"]], "enabled": False},
            )
            assert disabled.json() == {"updated": 1, "enabled": False}
            sources = (await _run(client, "GET", "/api/media/sources")).json()["items"]
            assert sources[0]["enabled"] is False
            await _run(
                client,
                "POST",
                "/api/media/sources/batch-enabled",
                json={"ids": [src["id"]], "enabled": True},
            )

            # 幂等加入
            add1 = await _run(
                client,
                "POST",
                "/api/media/library",
                json={
                    "sourceId": src["id"],
                    "item": {
                        "itemKey": "https://x/catalog?book_id=1",
                        "title": "短剧A",
                        "itemUrl": "https://x/catalog?book_id=1",
                        "coverUrl": "",
                        "mediaKind": "video",
                    },
                },
            )
            assert add1.status_code == 201
            lib_id = add1.json()["id"]
            assert add1.json()["existed"] is False
            add2 = await _run(
                client,
                "POST",
                "/api/media/library",
                json={
                    "sourceId": src["id"],
                    "item": {
                        "itemKey": "https://x/catalog?book_id=1",
                        "title": "短剧A",
                    },
                },
            )
            assert add2.json()["existed"] is True
            assert add2.json()["id"] == lib_id

            # 总览计数
            ov = (await _run(client, "GET", "/api/media/overview")).json()
            assert ov["counts"]["video"] == 1
            assert ov["counts"]["total"] == 1

            # rss 无 mediaRules → legacy resolve 返回 409
            resolve = await _run(
                client, "POST", f"/api/media/library/{lib_id}/units/ep1/resolve"
            )
            assert resolve.json()["mode"] == "legacy"

            # 进度
            put1 = await _run(
                client,
                "PUT",
                f"/api/media/library/{lib_id}/progress",
                json={
                    "unitKey": "ep1",
                    "unitIndex": 0,
                    "unitTitle": "第1集",
                    "positionMs": 60_000,
                    "durationMs": 100_000,
                    "completed": False,
                },
            )
            assert put1.status_code == 200
            got = await _run(client, "GET", f"/api/media/library/{lib_id}/progress")
            prog = got.json()["progress"]
            assert prog["positionMs"] == 60_000
            assert prog["unitKey"] == "ep1"

            # 95% → completed
            put2 = await _run(
                client,
                "PUT",
                f"/api/media/library/{lib_id}/progress",
                json={
                    "unitKey": "ep1",
                    "positionMs": 96_000,
                    "durationMs": 100_000,
                },
            )
            assert put2.json()["progress"]["completed"] is True

            # 删除条目回到空库
            cursor = await _run(client, "DELETE", f"/api/media/library/{lib_id}")
            assert cursor.status_code == 200
            lst = (await _run(client, "GET", "/api/media/library")).json()["items"]
            assert lst == []

        await engine.dispose()

    asyncio.run(scenario())


def test_media_multi_user_isolation(monkeypatch):
    user1 = types.SimpleNamespace(id=11, username="uA", is_superuser=False)
    user2 = types.SimpleNamespace(id=12, username="uB", is_superuser=False)
    engine, factory, app, holder = _make_app(monkeypatch, user1)

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            await _run(
                client,
                "POST",
                "/api/media/sources/import",
                json={
                    "data": json.dumps(
                        {"sourceUrl": "S", "ruleContent": "<video>"}, ensure_ascii=False
                    )
                },
            )
            src_id = (await _run(client, "GET", "/api/media/sources")).json()["items"][
                0
            ]["id"]

            add = await _run(
                client,
                "POST",
                "/api/media/library",
                json={
                    "sourceId": src_id,
                    "item": {"itemKey": "k1", "title": "H", "itemUrl": "u"},
                },
            )
            lib_id = add.json()["id"]

            # 另一个用户看不到/删不到 user1 的条目
            holder["user"] = user2
            got = await _run(client, "GET", f"/api/media/library/{lib_id}")
            assert got.status_code == 404
            deleted = await _run(client, "DELETE", f"/api/media/library/{lib_id}")
            assert deleted.status_code == 404
            ov = (await _run(client, "GET", "/api/media/overview")).json()
            assert ov["counts"]["total"] == 0
            assert (await _run(client, "GET", "/api/media/library")).json()[
                "items"
            ] == []
        await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize("detail_fails", [False, True])
def test_book_media_discover_detail_can_be_added_to_library(monkeypatch, detail_fails):
    from app.plugins.media.adapters import book as book_adapter

    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, factory, app, _holder = _make_app(monkeypatch, user)
    item_url = "https://comic.example.test/book/1"
    source = {
        "bookSourceUrl": "https://comic.example.test",
        "bookSourceName": "漫画源",
        "bookSourceType": 2,
        "exploreUrl": "热门::https://comic.example.test/hot",
    }
    detail_urls = []

    async def fake_explore(_source, _url, _page):
        return [{"bookUrl": item_url, "name": "漫画A", "author": "作者A"}]

    async def fake_info(_source, book):
        # The catalog detail API passes media fields, but Legado needs bookUrl.
        detail_urls.append(book.get("bookUrl"))
        if detail_fails:
            raise RuntimeError("upstream unavailable")
        return {**book, "name": "漫画A", "intro": "漫画简介"}

    monkeypatch.setattr(book_adapter, "explore_book", fake_explore)
    monkeypatch.setattr(book_adapter, "book_info", fake_info)

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                imported = await client.post(
                    "/api/media/sources/import",
                    json={
                        "data": json.dumps(source, ensure_ascii=False),
                    },
                )
                assert imported.status_code == 201, imported.text
                sources = (await client.get("/api/media/sources")).json()["items"]
                source_id = sources[0]["id"]
                catalog = await client.get(
                    "/api/media/catalog",
                    params={
                        "sourceId": source_id,
                        "sortUrl": "https://comic.example.test/hot",
                    },
                )
                assert catalog.status_code == 200, catalog.text
                original = catalog.json()["items"][0]
                detail = await client.get(
                    "/api/media/catalog/detail",
                    params={
                        "sourceId": source_id,
                        "itemKey": original["itemKey"],
                        "itemUrl": original["itemUrl"],
                    },
                )
                assert detail.status_code == 200, detail.text
                preview = {**original, **detail.json()}
                assert preview["itemKey"] == item_url
                assert preview["itemUrl"] == item_url
                assert preview["mediaKind"] == "comic"
                assert detail_urls == [item_url]
                assert preview["intro"] == ("" if detail_fails else "漫画简介")
                added = await client.post(
                    "/api/media/library",
                    json={
                        "sourceId": source_id,
                        "item": preview,
                        "mediaKind": "comic",
                    },
                )
                assert added.status_code == 201, added.text
                repeated = await client.post(
                    "/api/media/library",
                    json={
                        "sourceId": source_id,
                        "item": original,
                        "mediaKind": "comic",
                    },
                )
                assert repeated.json() == {"id": added.json()["id"], "existed": True}
                saved = await client.get(f"/api/media/library/{added.json()['id']}")
                assert saved.json()["itemUrl"] == item_url
        finally:
            await engine.dispose()

    asyncio.run(scenario())
