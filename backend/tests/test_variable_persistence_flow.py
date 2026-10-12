# -*- coding: utf-8 -*-
"""T1 集成测试：书籍/章节变量跨流程持久化（合成书源，真实引擎）。

参考契约：legado 详情/目录/正文三个阶段共享 Book/BookChapter 实体上的
变量存储（AnalyzeRule.put 链 chapter→book→ruleData→source）。这里验证：

1. 详情规则 ``@put`` 写入的书变量随 toc_queue 刷新持久化到
   ``shelf_items.variable_map``；
2. 目录规则按元素写章节变量并持久化到 ``book_chapters.variable_map``，
   updateTime 一并入库；
3. 正文规则能读到上面两处变量（插件按行装配后传入引擎）。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import models
from app.models import BookChapter, BookRef, BookSourceRow, ShelfItem
from app.services import toc_queue as tq

SOURCE = {
    "bookSourceUrl": "http://s.example",
    "bookSourceName": "变量测试源",
    "ruleBookInfo": {
        # @put 值作为规则求值（legado putRule → getString(value)）
        "name": '@put:{"bk_token":"@js:\'BT-1\'"}h1@text',
    },
    "ruleToc": {
        "chapterList": "li.ch",
        "chapterName": '@put:{"ch_token":"@js:\'CT-\' + (chapter.index + 1)"}a@text',
        "chapterUrl": "a@href",
        "updateTime": "span.t@text",
    },
    "ruleContent": {
        "content": "@get:{ch_token}|@get:{bk_token}",
    },
}

DETAIL_PAGE = """
<h1>测试书</h1>
<ul>
  <li class="ch"><a href="/c1">第一章</a><span class="t">2026-01-01</span></li>
  <li class="ch"><a href="/c2">第二章</a><span class="t">2026-01-02</span></li>
  <li class="ch"><a href="/c3">第三章</a><span class="t">2026-01-03</span></li>
</ul>
"""

CONTENT_PAGE = "<p>正文占位</p>"


class FakeHttp:
    """按 URL 返回合成页面的 fetch_str 替身。"""

    def __init__(self):
        self.pages = {
            # 详情与目录共用一个页面：tocUrl 规则为空时目录 URL 回落书 URL
            "http://s.example/b1": DETAIL_PAGE,
            "http://s.example/c1": CONTENT_PAGE,
            "http://s.example/c2": CONTENT_PAGE,
            "http://s.example/c3": CONTENT_PAGE,
        }
        self.calls: list[str] = []

    async def __call__(self, analyze_url):
        from app.legado_rule.net import StrResponse

        url = str(analyze_url.url or "")
        self.calls.append(url)
        body = self.pages.get(url)
        if body is None:
            return StrResponse(url=url, body="", error=f"no page for {url}")
        return StrResponse(url=url, body=body)


@pytest.fixture()
def db_env(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    from app.core import db as core_db

    monkeypatch.setattr(core_db.db, "engine", engine, raising=False)
    monkeypatch.setattr(core_db.db, "session_factory", factory, raising=False)

    async def make_tables():
        async with core_db.get_engine().begin() as conn:
            await conn.run_sync(models.Base.metadata.create_all)

    async def seed() -> int:
        async with factory() as s:
            s.add(
                BookSourceRow(
                    source_url="http://s.example",
                    source_name="变量测试源",
                    source_group="",
                    raw_json=json.dumps(SOURCE, ensure_ascii=False),
                    enabled=True,
                    engine="legado",
                )
            )
            shelf = ShelfItem(
                user_id=1,
                book_url="http://s.example/b1",
                name="旧名",
                author="作者",
                cover_url="",
                source_url="http://s.example",
            )
            s.add(shelf)
            s.add(
                BookRef(
                    source_url="http://s.example",
                    book_url="http://s.example/b1",
                    name="旧名",
                    author="作者",
                    cover_url="",
                )
            )
            await s.commit()
            return shelf.id

    try:
        yield {"factory": factory, "make_tables": make_tables, "seed": seed}
    finally:
        asyncio.run(engine.dispose())


def _real_engine():
    from app.plugins.registry import PluginContext, discover_plugins
    from app.plugins.registry import get_engine as reg_get_engine

    discover_plugins()
    return reg_get_engine("legado", PluginContext(settings=None))


def test_variable_persists_across_detail_toc_content(db_env, monkeypatch):
    eng = _real_engine()
    monkeypatch.setattr(tq, "get_engine", lambda key=None, ctx=None: eng)
    fake = FakeHttp()
    from app.legado_rule import web_book

    monkeypatch.setattr(web_book, "fetch_str", fake)
    factory = db_env["factory"]

    async def scenario():
        await db_env["make_tables"]()
        shelf_id = await db_env["seed"]()

        async with factory() as s:
            job = await tq.TocQueue.create_job(
                s, "http://s.example", "http://s.example/b1"
            )
            jid = job.id
        # 详情+目录刷新：引擎读 detail 页面跑 ruleBookInfo/ruleToc
        await tq.process_job(jid)
        async with factory() as s:
            shelf = await s.get(ShelfItem, shelf_id)
            rows = (
                (await s.execute(select(BookChapter).order_by(BookChapter.idx)))
                .scalars()
                .all()
            )
            shelf_variable_map = shelf.variable_map
            chapter_states = [
                (c.title, c.variable_map, c.update_time, c.url) for c in rows
            ]
            # 模拟插件层装配（_load_book_state/_load_chapter_state 的行→dict）
            book = {
                "bookUrl": "http://s.example/b1",
                "name": shelf.name,
                "origin": "http://s.example",
            }
            if shelf.variable_map:
                book["variableMap"] = shelf.variable_map
            first = rows[0]
            chapter = {
                "url": first.url,
                "title": first.title,
                "bookUrl": first.book_url,
                "index": first.idx,
            }
            if first.variable_map:
                chapter["variableMap"] = first.variable_map
        # 正文：读章节变量 + 书变量
        content = await eng.get_content(SOURCE, book, chapter)
        return shelf_variable_map, chapter_states, content

    shelf_variable_map, chapter_states, content = asyncio.run(scenario())

    # 1. 书变量随刷新持久化（详情 @put）
    assert json.loads(shelf_variable_map)["bk_token"] == "BT-1"
    # 2. 章节变量按元素写入并持久化；updateTime 一并入库
    titles = [t for t, _, _, _ in chapter_states]
    assert titles == ["第一章", "第二章", "第三章"]
    tokens = [json.loads(vm)["ch_token"] for _, vm, _, _ in chapter_states]
    assert tokens == ["CT-1", "CT-2", "CT-3"]
    assert [u for _, _, u, _ in chapter_states] == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
    ]
    # legado BookChapter.url 保留相对路径（取用时按 baseUrl 绝对化）
    assert [u for _, _, _, u in chapter_states] == ["/c1", "/c2", "/c3"]
    # 3. 正文规则跨流程读到章节变量与书变量
    assert "CT-1" in content and "BT-1" in content


def test_chapters_to_dicts_exposes_update_time_and_is_pay():
    class Row:
        url = "u"
        base_url = "b"
        title = "t"
        idx = 0
        is_volume = False
        is_vip = False
        is_pay = True
        update_time = "2026-01-01"

    out = tq.chapters_to_dicts([Row()])
    assert out == [
        {
            "url": "u",
            "baseUrl": "b",
            "title": "t",
            "index": 0,
            "isVolume": False,
            "isVip": False,
            "isPay": True,
            "updateTime": "2026-01-01",
        }
    ]
