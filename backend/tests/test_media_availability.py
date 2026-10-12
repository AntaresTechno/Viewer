"""Existing BookSource compatibility and resource lifecycle regressions."""

import asyncio
import json
import types

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_media_library_api import _make_app

from app import models
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyzer_json import read_path
from app.legado_rule.js_bridge import JsEvaluator
from app.legado_rule.web_book import format_content_keep_img
from app.plugins.media.adapters import book as adapter_module
from app.plugins.media.adapters.base import ResolvedMedia


def test_json_lists_and_dictionary_src_keep_their_shape():
    data = {"topics": [{"id": 1}, {"id": 2}], "nested": {"a": [3, 4]}}
    assert read_path(data, "$.topics") == data["topics"]
    assert read_path(data, "$.topics.*.id") == [1, 2]
    assert read_path(data, "$.nested.*.*") == [3, 4]
    ar = AnalyzeRule(source={})
    ar.set_content({"id": 42})
    assert ar.get_string("@js:JSON.stringify(src)") == '{"id":42}'


def test_repeated_js_lexical_bindings_and_window_globals():
    ev = JsEvaluator({})
    for number in range(3):
        assert ev.eval(f"let obj = {{id:{number}}}; const x = obj.id; x") == number
    assert ev.eval("window === globalThis && self === window") is True
    assert ev.eval("var shared = 12; shared") == 12
    assert ev.eval("shared + 1") == 13


def test_rhino_eval_skips_regex_parentheses_and_preserves_division():
    ev = JsEvaluator({"result": "eval(function(){return 7;}())"})
    assert ev.eval(r"eval(result.match(/eval(.*?)\}\(\)\)/)[0])") == 7
    assert ev.eval("eval('(8 / 2)')") == 4


def test_android_base64_and_authenticated_java_cipher():
    ev = JsEvaluator({})
    assert (
        ev.eval("Packages.android.util.Base64.encodeToString([-1, 0, 127], 2)")
        == "/wB/"
    )
    encrypted = ev.eval("""
        var keyBytes = Array(32).fill(7), ivBytes = Array(12).fill(3);
        var cipher = javax.crypto.Cipher.getInstance('ChaCha20-Poly1305');
        var keySpec = new javax.crypto.spec.SecretKeySpec(keyBytes, 'ChaCha20');
        var ivSpec = new javax.crypto.spec.IvParameterSpec(ivBytes);
        cipher.init(1, keySpec, ivSpec);
        var sealed = cipher.doFinal(new java.lang.String('中文音频').getBytes('UTF-8'));
        JSON.stringify(sealed)
    """)
    assert len(json.loads(encrypted)) > 16
    assert (
        ev.eval(
            "cipher.init(2, keySpec, ivSpec); String(new java.lang.String(cipher.doFinal(sealed), 'UTF-8'))"
        )
        == "中文音频"
    )
    with pytest.raises(Exception):
        ev.eval("sealed[0] ^= 1; cipher.doFinal(sealed)")


def test_jsoup_collections_support_lazy_image_attribute_mutation():
    ar = AnalyzeRule(source={})
    ar.set_content(
        '<div class="pages"><img data-original="https://cdn.test/1.jpg"><img data-original="https://cdn.test/2.jpg"></div>'
    )
    result = ar.get_string(
        "@js:const imgs=java.getElements('.pages img'); imgs.forEach(e=>e.attr('src',e.attr('data-original'))); imgs"
    )
    from app.legado_rule.analyzer_css import parse_doc

    assert parse_doc(result).xpath("//img/@src") == [
        "https://cdn.test/1.jpg",
        "https://cdn.test/2.jpg",
    ]


@pytest.mark.asyncio
async def test_nested_image_options_survive_content_formatting(monkeypatch):
    options = ',{"headers":{"Referer":"https://comic.test/topic?a=1&section=2"}}'
    raw = '<img src="https://cdn.test/1.jpg' + options + '" alt="page">'
    formatted = format_content_keep_img(raw, "https://comic.test/chapter")

    async def content(*args, **kwargs):
        return formatted

    monkeypatch.setattr(adapter_module, "get_content", content)
    result = await adapter_module.BookMediaAdapter({"mediaKind": "comic"}).resolve_unit(
        {"item_url": "https://comic.test/book"},
        {"locator": "https://comic.test/chapter"},
    )
    assert result.images[0]["url"] == "https://cdn.test/1.jpg"
    assert (
        result.images[0]["headers"]["Referer"]
        == "https://comic.test/topic?a=1&section=2"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "raw",
    [
        'https://cdn.test/play.m3u8,{"headers":{"Referer":"https://comic.test/"}}',
        '<video><source src="https://cdn.test/play.m3u8"></video>',
    ],
)
async def test_legacy_stream_addresses_reach_native_player(monkeypatch, raw):
    async def content(*args, **kwargs):
        assert kwargs["raw_content"] is True
        assert args[2]["variableMap"] == '{"episode":"7"}'
        return raw

    monkeypatch.setattr(adapter_module, "get_content", content)
    resolved = await adapter_module.BookMediaAdapter(
        {"mediaKind": "video"}
    ).resolve_unit(
        {"item_url": "https://video.test/book"},
        {
            "locator": "https://video.test/chapter",
            "rule_data": {"variableMap": '{"episode":"7"}'},
        },
    )
    assert resolved.streams[0]["url"] == "https://cdn.test/play.m3u8"
    assert resolved.streams[0]["mime"] == "application/vnd.apple.mpegurl"


@pytest.mark.asyncio
async def test_book_and_chapter_context_survive_a_new_db_session(monkeypatch):
    from app.plugins.media import service

    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, factory, _, _ = _make_app(monkeypatch, user)
    calls = []

    async def info(source, book):
        return {"tocUrl": "https://comic.test/api/toc", "variableMap": '{"bookId":"a"}'}

    async def toc(source, book, url):
        calls.append(url)
        assert book["variableMap"] == '{"bookId":"a"}'
        return [
            {"index": 0, "title": "卷一", "isVolume": True},
            {
                "index": 1,
                "title": "第1章",
                "url": "/read/1",
                "baseUrl": "https://comic.test",
                "variableMap": '{"token":"b"}',
            },
        ]

    async def resolve(self, item, unit):
        assert item["tocUrl"] == "https://comic.test/api/toc"
        assert item["variableMap"] == '{"bookId":"a"}'
        assert unit["rule_data"]["variableMap"] == '{"token":"b"}'
        assert unit["locator"] == "https://comic.test/read/1"
        return ResolvedMedia(kind="comic", images=[{"url": "https://cdn.test/1.jpg"}])

    monkeypatch.setattr(adapter_module, "book_info", info)
    monkeypatch.setattr(adapter_module, "get_toc", toc)
    monkeypatch.setattr(adapter_module.BookMediaAdapter, "resolve_unit", resolve)
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    async with factory() as db:
        source = models.MediaSourceRow(
            source_key="context",
            source_format="book",
            media_kind="comic",
            raw_json=json.dumps(
                {
                    "bookSourceUrl": "https://comic.test",
                    "ruleBookInfo": {"name": "h1@text"},
                }
            ),
        )
        db.add(source)
        await db.flush()
        row = models.MediaLibraryItem(
            user_id=1,
            source_id=source.id,
            item_key="context-book",
            item_url="https://comic.test/book",
            media_kind="comic",
        )
        db.add(row)
        await db.commit()
        row_id = row.id
        units = await service.load_library_units(db, 1, row_id)
        assert [u.unit_key for u in units] == ["1"]
    async with factory() as db:
        result, _, _ = await service.resolve_unit(db, 1, row_id, "1")
        assert result.images
        assert len(calls) == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_old_media_rows_gain_context_columns_idempotently():
    from test_db_migration_variables import OLD_CHAPTER_SQL, OLD_SHELF_SQL, STUB_TABLES

    from app.core.db import _migrate_sqlite

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for ddl in (OLD_SHELF_SQL, OLD_CHAPTER_SQL, *STUB_TABLES):
            await conn.execute(text(ddl))
        for table in ("media_library_items", "media_units"):
            await conn.execute(text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
            await conn.execute(text(f"INSERT INTO {table}(id) VALUES (1)"))
        await _migrate_sqlite(conn)
        await _migrate_sqlite(conn)
        for table in ("media_library_items", "media_units"):
            assert (
                await conn.execute(text(f"SELECT rule_data_json FROM {table}"))
            ).scalar() == "{}"
    await engine.dispose()


@pytest.mark.asyncio
async def test_chapter_cache_singleflight_refresh_expiry_and_failure(monkeypatch):
    from app.plugins.media import resolve_cache as cache

    monkeypatch.setattr(cache, "_cache", {})
    monkeypatch.setattr(cache, "_pending", {})
    clock = [10]
    monkeypatch.setattr(cache.time, "monotonic", lambda: clock[0])
    calls = []

    async def load():
        calls.append(1)
        await asyncio.sleep(0)
        return ResolvedMedia(kind="comic", images=[{"url": str(len(calls))}])

    results = await asyncio.gather(
        *(cache.resolve_cached(("book",), load) for _ in range(20))
    )
    assert len(calls) == 1 and all(r is results[0] for r in results)
    await cache.resolve_cached(("book",), load, refresh=True)
    assert len(calls) == 2
    clock[0] += cache.TTL_SECONDS + 1
    await cache.resolve_cached(("book",), load)
    assert len(calls) == 3

    async def failure():
        raise RuntimeError("fetch failed")

    with pytest.raises(RuntimeError):
        await cache.resolve_cached(("retry",), failure)
    assert (await cache.resolve_cached(("retry",), load)).images


@pytest.mark.asyncio
async def test_hls_proxy_signs_children_and_preserves_owner_and_headers(monkeypatch):
    from app.plugins.media import proxy, service, tickets

    user = types.SimpleNamespace(id=1, username="u1", is_superuser=False)
    engine, factory, app, _ = _make_app(monkeypatch, user)
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    async with factory() as db:
        source = models.MediaSourceRow(
            source_key="hls", source_format="rss", media_kind="video", raw_json="{}"
        )
        db.add(source)
        await db.flush()
        row = models.MediaLibraryItem(
            user_id=1,
            source_id=source.id,
            item_key="hls",
            item_url="https://public.test/show",
        )
        db.add(row)
        await db.commit()
        root = tickets.make_ticket(
            user_id=1, library_item_id=row.id, unit_key="1", resource_index=0
        )
        wrong_owner = tickets.make_ticket(
            user_id=2, library_item_id=row.id, unit_key="1", resource_index=0
        )

    async def resolve(*args, **kwargs):
        return (
            ResolvedMedia(
                kind="video",
                streams=[
                    {
                        "url": "https://cdn.test/root.m3u8",
                        "headers": {"Referer": "https://public.test/"},
                    }
                ],
            ),
            None,
            None,
        )

    requested = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"video segment"

    async def upstream(**kwargs):
        requested.append(kwargs)
        assert kwargs["headers"]["Referer"] == "https://public.test/"
        if kwargs["url"].startswith("http://127.0.0.1"):
            raise proxy.UnsafeMediaTarget("private")
        if kwargs["url"].endswith(".m3u8"):
            response = httpx.Response(
                200,
                content=b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\nseg.ts\nhttp://127.0.0.1/private\n',
                headers={"Content-Type": "application/vnd.apple.mpegurl"},
                extensions={"media_upstream_url": "https://edge.test/folder/list.m3u8"},
            )
        else:
            response = httpx.Response(
                206, stream=Body(), headers={"Content-Type": "video/mp2t"}
            )
        return response, httpx.AsyncClient()

    monkeypatch.setattr(service, "resolve_unit", resolve)
    monkeypatch.setattr(proxy, "open_upstream", upstream)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.get("/api/media/resource/" + wrong_owner)
        ).status_code == 403
        manifest = await client.get(
            "/api/media/resource/" + root, headers={"Range": "bytes=0-15"}
        )
        assert manifest.status_code == 200
        assert requested[-1]["range_header"] is None
        lines = manifest.text.splitlines()
        key_ticket = lines[1].split('URI="')[1].split('"')[0]
        segment, private = lines[2:4]
        assert (
            tickets.verify_ticket(key_ticket.rsplit("/", 1)[1])["ru"]
            == "https://edge.test/folder/key.bin"
        )
        assert (
            tickets.verify_ticket(segment.rsplit("/", 1)[1])["ru"]
            == "https://edge.test/folder/seg.ts"
        )
        child = await client.get(segment, headers={"Range": "bytes=0-15"})
        assert child.status_code == 206 and child.content == b"video segment"
        assert requested[-1]["range_header"] == "bytes=0-15"
        assert (await client.get(private)).status_code == 400
        altered = segment[:-1] + ("A" if segment[-1] != "A" else "B")
        assert (await client.get(altered)).status_code == 401
        async with factory() as db:
            await db.delete(await db.get(models.MediaLibraryItem, row.id))
            await db.commit()
        assert (await client.get(segment)).status_code == 403
    await engine.dispose()
