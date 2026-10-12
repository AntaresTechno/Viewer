"""Local book import through the same APIs used by the shelf and reader."""

import asyncio
import base64
import io
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import models
from app.services.local_book_import import LocalBookError, parse_local_book


def make_epub():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
        )
        archive.writestr(
            "OPS/book.opf",
            """<package xmlns="http://www.idpf.org/2007/opf">
          <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>EPUB测试</dc:title><dc:creator>作者</dc:creator></metadata>
          <manifest><item id="b" href="Text/b.xhtml" media-type="application/xhtml+xml"/><item id="a" href="Text/a.xhtml" media-type="application/xhtml+xml"/>
          <item id="cover" href="Images/cover.png" media-type="image/png" properties="cover-image"/></manifest>
          <spine><itemref idref="a"/><itemref idref="b"/></spine></package>""",
        )
        archive.writestr(
            "OPS/Text/a.xhtml",
            '<html><body><h1>第一章</h1><p>正文<strong>加粗</strong>继续。</p><script>alert(1)</script><img src="../Images/cover.png" onerror="alert(2)"></body></html>',
        )
        archive.writestr(
            "OPS/Text/b.xhtml",
            "<html><body><h1>第二章</h1><p>第二章内容</p></body></html>",
        )
        archive.writestr(
            "OPS/Images/cover.png",
            base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jD3sAAAAASUVORK5CYII="
            ),
        )
    return stream.getvalue()


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "gb18030"])
def test_txt_encoding_chapters_and_literal_html(encoding):
    text = "前言内容\n第一章 开始\n你好，世界。\n第二章 结束\n<script>alert(1)</script>"
    book = parse_local_book(text.encode(encoding), "小说.TXT")
    assert book.name == "小说"
    assert [chapter[0] for chapter in book.chapters] == [
        "前言",
        "第一章 开始",
        "第二章 结束",
    ]
    assert "你好，世界。" in book.chapters[1][1]
    assert "<script>" not in book.chapters[2][1]
    assert "&lt;script&gt;" in book.chapters[2][1]


def test_txt_without_headings_splits_large_paragraphs():
    book = parse_local_book(("正文" * 15000).encode(), "大文件.txt")
    assert len(book.chapters) >= 2
    assert (
        "".join(content.replace("\n", "") for _, content in book.chapters)
        == "正文" * 15000
    )


def test_epub_metadata_spine_order_inline_text_and_safe_images():
    book = parse_local_book(make_epub(), "test.epub")
    assert (book.name, book.author) == ("EPUB测试", "作者")
    assert [title for title, _ in book.chapters] == ["第一章", "第二章"]
    assert "正文加粗继续。" in book.chapters[0][1]
    assert "data:image/png;base64," in book.chapters[0][1]
    assert "onerror" not in book.chapters[0][1]
    assert "alert(" not in book.chapters[0][1]
    assert book.cover and book.cover[1] == "image/png"


@pytest.mark.parametrize(
    "data,filename",
    [
        (b"", "empty.txt"),
        (b"xxx", "broken.epub"),
        (b"xxx", "bad.pdf"),
        (b"\x00", "binary.txt"),
    ],
)
def test_bad_files_have_readable_errors(data, filename):
    with pytest.raises(LocalBookError):
        parse_local_book(data, filename)


def test_import_read_duplicate_progress_and_user_isolation(monkeypatch):
    from app.core import db, deps
    from app.legado_rule import net
    from app.plugins.books import plugin

    state = SimpleNamespace(user_id=7, permissions=["books.*"])

    async def current_user():
        return SimpleNamespace(id=state.user_id, is_superuser=False), state.permissions

    async def no_network(*args, **kwargs):
        raise AssertionError("Local books must never fetch an online source")

    monkeypatch.setattr(deps, "get_current_user", current_user)
    monkeypatch.setattr(db, "get_session_factory", lambda: state.factory)

    async def resolved_user(*args, **kwargs):
        return await current_user()

    monkeypatch.setattr(deps, "resolve_user", resolved_user)
    monkeypatch.setattr(net, "fetch", no_network)
    app = FastAPI()
    app.include_router(plugin.create_router(None), prefix="/api/books")

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        state.factory = factory
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)

        async def session_dependency():
            async with factory() as session:
                yield session

        app.dependency_overrides[db.get_db] = session_dependency
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                payload = "第一章 开始\n正文\n第二章 结束\n结尾".encode()
                imported = await client.post(
                    "/api/books/library/import",
                    files={"file": ("小说.txt", payload, "text/plain")},
                )
                assert imported.status_code == 201, imported.text
                book = imported.json()
                assert book["chapters"] == 2 and not book["existed"]
                params = {"source_url": book["sourceUrl"], "book_url": book["bookUrl"]}
                shelf = (await client.get("/api/books/shelf")).json()["items"]
                assert len(shelf) == 1 and shelf[0]["toc"]["chapters"] == 2
                chapters = (
                    await client.get("/api/books/chapters", params=params)
                ).json()["chapters"]
                assert [chapter["title"] for chapter in chapters] == [
                    "第一章 开始",
                    "第二章 结束",
                ]
                content_params = {**params, "url": chapters[0]["url"]}
                content = await client.get("/api/books/content", params=content_params)
                assert (
                    content.status_code == 200 and content.json()["content"] == "正文"
                )
                info = await client.get("/api/books/info", params=params)
                assert info.status_code == 200 and info.json()["name"] == "小说"
                await client.post(
                    "/api/books/progress",
                    json={"bookUrl": book["bookUrl"], "chapterIndex": 1, "offset": 123},
                )
                repeated = await client.post(
                    "/api/books/library/import", files={"file": ("小说.txt", payload)}
                )
                assert repeated.status_code == 201 and repeated.json()["existed"]
                assert (
                    await client.get(
                        "/api/books/progress", params={"book_url": book["bookUrl"]}
                    )
                ).json()["progress"]["offset"] == 123
                assert len((await client.get("/api/books/shelf")).json()["items"]) == 1
                epub = await client.post(
                    "/api/books/library/import",
                    files={"file": ("test.epub", make_epub())},
                )
                assert epub.status_code == 201, epub.text
                epub_info = (
                    await client.get("/api/books/refs/" + str(epub.json()["id"]))
                ).json()
                cover = await client.get(
                    "/api/books/cover",
                    params={"url": epub_info["coverUrl"], "token": "test"},
                )
                assert (
                    cover.status_code == 200
                    and cover.headers["content-type"] == "image/png"
                )
                state.user_id = 8
                assert (await client.get("/api/books/library")).json()[
                    "booksTotal"
                ] == 0
                assert (
                    await client.get("/api/books/refs/" + str(book["id"]))
                ).status_code == 404
                assert (
                    await client.get("/api/books/chapters", params=params)
                ).status_code == 404
                assert (
                    await client.get("/api/books/content", params=content_params)
                ).status_code == 404
                assert (
                    await client.delete("/api/books/library", params=params)
                ).status_code == 404
                assert (
                    await client.post(
                        "/api/books/shelf",
                        json={
                            "sourceUrl": book["sourceUrl"],
                            "bookUrl": book["bookUrl"],
                            "name": "别人的书",
                        },
                    )
                ).status_code == 404
                state.permissions = ["books.shelf.read"]
                assert (
                    await client.post(
                        "/api/books/library/import",
                        files={"file": ("小说.txt", payload)},
                    )
                ).status_code == 403
        finally:
            await engine.dispose()

    asyncio.run(scenario())
