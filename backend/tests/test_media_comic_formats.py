"""Comic compatibility checks independent of any imported site's domain."""

from __future__ import annotations

import json

import pytest

from app.legado_rule import web_book
from app.legado_rule.net import StrResponse
from app.plugins.media.adapters.book import BookMediaAdapter
from app.plugins.media.adapters.rss import RssMediaAdapter


@pytest.mark.parametrize("source_url", ["https://alpha.test", "https://beta.test"])
@pytest.mark.parametrize(
    "content_rule,body",
    [
        (
            "div.pages@html",
            '<div class="pages"><img src="/1.jpg"><img data-src="/2.jpg"></div>',
        ),
        (
            "@js:java.getString('div.pages@html')",
            '<div class="pages"><img src="/1.jpg"><img src="/2.jpg"></div>',
        ),
        (
            "$.pages[*]@js:result.split('\\n').map(u=>'<img src=\"'+u+'\">').join('\\n')",
            json.dumps({"pages": ["/1.jpg", "/2.jpg"]}),
        ),
    ],
)
@pytest.mark.asyncio
async def test_book_comic_html_js_json_outputs_are_source_independent(
    monkeypatch, source_url, content_rule, body
):
    source = {
        "bookSourceUrl": source_url,
        "mediaKind": "comic",
        "ruleContent": {"content": content_rule},
    }

    async def fetch(analyze_url):
        return StrResponse(url=analyze_url.url, body=body)

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    adapter = BookMediaAdapter(source)
    result = await adapter.resolve_unit(
        {"item_url": source_url + "/comic", "title": "Comic"},
        {"locator": source_url + "/chapter", "index": 0},
    )
    assert result.warning == ""
    assert [image["url"] for image in result.images] == [
        source_url + "/1.jpg",
        source_url + "/2.jpg",
    ]


@pytest.mark.asyncio
async def test_book_comic_structured_rules_use_redirected_page_url(monkeypatch):
    source = {
        "bookSourceUrl": "https://alpha.test",
        "mediaKind": "comic",
        "mediaRules": {
            "content": {
                "imageList": "div.pages@img",
                "imageUrl": "src",
                "headers": {"Referer": "https://alpha.test/"},
            }
        },
    }

    async def fetch(_analyze_url):
        return StrResponse(
            url="https://cdn.test/chapter/index.html",
            body='<div class="pages"><img src="1.jpg"><img src="2.jpg"></div>',
        )

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    result = await BookMediaAdapter(source).resolve_unit(
        {"item_url": "https://alpha.test/comic"},
        {"locator": "https://alpha.test/chapter"},
    )
    assert [image["url"] for image in result.images] == [
        "https://cdn.test/chapter/1.jpg",
        "https://cdn.test/chapter/2.jpg",
    ]
    assert all(
        image["headers"]["Referer"] == "https://alpha.test/" for image in result.images
    )
    assert all(image["headers"].get("User-Agent") for image in result.images)


@pytest.mark.asyncio
async def test_rss_comic_structured_rules_remain_independent(monkeypatch):
    source = {
        "sourceUrl": "https://feed.test",
        "mediaKind": "comic",
        "mediaRules": {"content": {"imageList": "div.pages@img", "imageUrl": "src"}},
    }

    async def fetch(_url):
        return '<div class="pages"><img src="/1.jpg"><img src="/2.jpg"></div>'

    adapter = RssMediaAdapter(source)
    monkeypatch.setattr(adapter, "_fetch", fetch)
    result = await adapter.resolve_unit(
        {"item_url": "https://feed.test/comic"}, {"url": "https://feed.test/chapter"}
    )
    assert result.kind == "comic"
    assert [image["url"] for image in result.images] == [
        "https://feed.test/1.jpg",
        "https://feed.test/2.jpg",
    ]
