from __future__ import annotations

import pytest

from app.plugins.media.adapters import book as book_adapter


@pytest.mark.asyncio
async def test_custom_comic_rules_keep_distinct_book_and_chapter_variables(monkeypatch):
    import json

    from app.legado_rule import web_book
    from app.legado_rule.net import StrResponse

    async def fetch(request):
        assert request.spec().headers["X-Token"] == "chapter-token"
        return StrResponse(request.url, '<img src="/image.jpg">', 200, {})

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    source = {
        "bookSourceUrl": "https://comic.test",
        "mediaKind": "comic",
        "mediaRules": {
            "content": {
                "imageList": "img",
                "imageUrl": '@js:if(book.getVariable("token")!=="book-token" || chapter.getVariable("token")!=="chapter-token" || book.durChapterIndex!==7) throw Error("lost context"); result.attr("src")',
            }
        },
    }
    item = {
        "bookUrl": "https://comic.test/book",
        "variableMap": '{"token":"book-token"}',
    }
    unit = {
        "locator": "https://comic.test/chapter,"
        + json.dumps({"headers": {"X-Token": "{{chapter.getVariable('token')}}"}}),
        "index": 7,
        "rule_data": {"variableMap": '{"token":"chapter-token"}'},
    }
    result = await book_adapter.BookMediaAdapter(source).resolve_unit(item, unit)
    assert result.images[0]["url"] == "https://comic.test/image.jpg"


@pytest.mark.parametrize(
    "item",
    [
        {
            "item_key": "stable-key",
            "item_url": "https://comic.test/1",
            "title": "漫画A",
            "creator": "作者A",
            "cover_url": "https://comic.test/cover.jpg",
        },
        {
            "itemKey": "stable-key",
            "itemUrl": "https://comic.test/1",
            "title": "漫画A",
            "creator": "作者A",
            "coverUrl": "https://comic.test/cover.jpg",
        },
        {
            "bookUrl": "https://comic.test/1",
            "name": "漫画A",
            "author": "作者A",
            "coverUrl": "https://comic.test/cover.jpg",
        },
    ],
)
@pytest.mark.asyncio
async def test_book_detail_preserves_identity_and_metadata_on_fetch_failure(
    monkeypatch, item
):
    requested = []

    async def unavailable(_source, book):
        requested.append(dict(book))
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(book_adapter, "book_info", unavailable)
    adapter = book_adapter.BookMediaAdapter({"mediaKind": "comic"})
    result = (await adapter.fetch_detail(item)).to_dict()

    assert requested[0]["bookUrl"] == "https://comic.test/1"
    assert requested[0]["name"] == "漫画A"
    assert requested[0]["author"] == "作者A"
    expected_key = item.get("item_key") or item.get("itemKey") or item.get("bookUrl")
    assert result["itemKey"] == expected_key
    assert result["itemUrl"] == "https://comic.test/1"
    assert result["title"] == "漫画A"
    assert result["creator"] == "作者A"
    assert result["coverUrl"] == "https://comic.test/cover.jpg"
    assert adapter.get_detail(item).to_dict() == result


@pytest.mark.asyncio
async def test_book_detail_accepts_url_key_without_item_url(monkeypatch):
    async def info(_source, book):
        assert book["bookUrl"] == "https://comic.test/1"
        return {"name": "漫画A"}

    monkeypatch.setattr(book_adapter, "book_info", info)
    adapter = book_adapter.BookMediaAdapter({"mediaKind": "comic"})
    result = (
        await adapter.fetch_detail({"item_key": "https://comic.test/1"})
    ).to_dict()
    assert result["itemKey"] == result["itemUrl"] == "https://comic.test/1"
    assert result["title"] == "漫画A"
