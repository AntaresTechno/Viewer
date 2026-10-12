"""BookSource-dialect media adapter — Legado 音频书源 & 图片/漫画书源.

Reuses the existing web-book pipeline (search / explore / book_info / get_toc)
and maps the book-shaped result onto the unified media DTOs.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ....legado_rule.exceptions import FetchError, RuleError
from ....legado_rule.web_book import (
    book_info,
    explore_book,
    explore_kinds,
    get_content,
    get_toc,
    search_book,
)
from .. import schemas
from .base import MediaCatalogPage, MediaSourceAdapter, ResolvedMedia


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        import json

        try:
            obj = json.loads(value)
            return obj if isinstance(obj, dict) else {}
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _item_to_book(item: dict) -> dict:
    """Map media DTO fields to the Book fields used by Legado rules."""
    book = dict(item)
    for field, aliases in (
        ("bookUrl", ("item_url", "itemUrl", "item_key", "itemKey")),
        ("name", ("title",)),
        ("author", ("creator",)),
        ("coverUrl", ("cover_url",)),
        ("lastChapter", ("latest_unit", "latestUnit")),
        ("tocUrl", ("toc_url",)),
    ):
        if not book.get(field):
            book[field] = next((item[key] for key in aliases if item.get(key)), "")
    return book


def _book_to_item(
    source: dict, book: dict, source_id: int = 0
) -> schemas.MediaCatalogItem:
    book = _item_to_book(book)
    return schemas.MediaCatalogItem(
        item_key=str(
            book.get("item_key") or book.get("itemKey") or book.get("bookUrl") or ""
        ),
        item_url=str(book.get("bookUrl") or ""),
        title=str(book.get("name") or ""),
        creator=str(book.get("author") or ""),
        cover_url=str(book.get("coverUrl") or ""),
        intro=str(book.get("intro") or ""),
        latest_unit=str(book.get("lastChapter") or ""),
        total_units=0,
        tags=[t for t in str(book.get("kind") or "").replace(" ", ",").split(",") if t],
        source_id=source_id,
        source_name=str(source.get("bookSourceName") or source.get("sourceName") or ""),
        media_kind=schemas.valid_kind(str(source.get("mediaKind") or "")) or "video",
    )


class BookMediaAdapter(MediaSourceAdapter):
    kind = "book"

    def list_sorts(self) -> list[schemas.MediaSort]:
        try:
            kinds = explore_kinds(self.source)
        except Exception:  # noqa: BLE001
            kinds = []
        sorts = []
        for kd in kinds:
            if kd.get("type") != "url":
                continue  # 文本控件等无法作为普通分类
            sorts.append(
                schemas.MediaSort(str(kd.get("title") or ""), str(kd.get("url") or ""))
            )
        if not sorts:
            sorts.append(
                schemas.MediaSort("默认", str(self.source.get("bookSourceUrl") or ""))
            )
        return sorts

    def get_detail(self, item: dict) -> schemas.MediaCatalogItem:
        return _book_to_item(self.source, item, int(item.get("source_id") or 0))

    async def list_items(self, sort: dict, page: int) -> MediaCatalogPage:
        url = str(sort.get("url") or "")
        if not url:
            return MediaCatalogPage([], None, "该分类没有可用的地址")
        try:
            books = await explore_book(self.source, url, page)
        except Exception as exc:  # noqa: BLE001
            return MediaCatalogPage([], None, str(exc))
        rows = [_book_to_item(self.source, b) for b in books]
        return MediaCatalogPage(rows, None)

    async def search_items(self, keyword: str, page: int) -> MediaCatalogPage:
        try:
            books = await search_book(self.source, keyword, page)
        except Exception as exc:  # noqa: BLE001
            return MediaCatalogPage([], None, str(exc))
        return MediaCatalogPage([_book_to_item(self.source, b) for b in books], None)

    async def fetch_detail(self, item: dict) -> schemas.MediaCatalogItem:
        """现场请求书源详情页，刷新元数据。"""
        book = _item_to_book(item)
        try:
            info = await book_info(self.source, book)
        except Exception:  # noqa: BLE001
            info = book
        return _book_to_item(
            self.source, {**book, **info}, int(item.get("source_id") or 0)
        )

    async def get_units(
        self, item: dict, refresh: bool = True
    ) -> list[schemas.MediaUnitDto]:
        from ....legado_rule.analyze_url import get_absolute_url

        book = _item_to_book(item)
        if self.source.get("ruleBookInfo"):
            # Detail rules can produce an API toc URL, cache entries and book
            # variables needed by subsequent rules. Don't drop this context.
            try:
                info = await book_info(self.source, book)
                book.update(info)
            except Exception as exc:
                # Catalog metadata is sufficient for sources whose details
                # rules still target HTML while the endpoint now returns JSON.
                # Try the configured toc before treating metadata as fatal.
                logging.getLogger("viewer.media").warning(
                    "media detail rules failed: %s", exc
                )
        book["_mediaDetailReady"] = True
        toc_url = str(book.get("tocUrl") or book.get("bookUrl") or "")
        chapters = await get_toc(self.source, book, toc_url)
        item.update(book)
        units = [
            schemas.MediaUnitDto(
                unit_key=str(ch.get("index") or i),
                index=int(ch.get("index") or i),
                title=str(ch.get("title") or ""),
                locator=get_absolute_url(
                    str(ch.get("baseUrl") or toc_url), str(ch.get("url") or "")
                ),
                locked=bool(ch.get("isVip") or ch.get("isPay")),
                rule_data={
                    key: ch[key]
                    for key in (
                        "baseUrl",
                        "variableMap",
                        "isVip",
                        "isPay",
                        "updateTime",
                    )
                    if key in ch
                },
            )
            for i, ch in enumerate(chapters)
            if not ch.get("isVolume")
        ]
        return units

    async def resolve_unit(self, item: dict, unit: dict) -> ResolvedMedia:
        item = _item_to_book(item)
        chapter = {
            **(unit.get("rule_data") or {}),
            "url": str(unit.get("locator") or unit.get("url") or ""),
            "title": str(unit.get("title") or ""),
            "index": int(unit.get("index") or unit.get("unit_key") or 0),
            "isVolume": False,
        }
        item["durChapterIndex"] = chapter["index"]
        kind = schemas.valid_kind(str(self.source.get("mediaKind") or "")) or "video"
        content_rules = _as_dict(
            (self.source.get("mediaRules") or {}).get("content")
            if isinstance(self.source.get("mediaRules"), dict)
            else None
        )
        if kind == "comic":
            return await self._resolve_comic(item, chapter, content_rules)
        from ....legado_rule.analyzer_css import AnalyzeByJSoup
        from .rss import _parse_headers

        try:
            raw = await get_content(self.source, item, chapter, raw_content=True)
            urls = [
                el.get("src")
                for tag in ("audio", "video", "source")
                for el in AnalyzeByJSoup(raw).get_elements("tag." + tag)
                if el.get("src")
            ]
            if not urls:
                urls = [
                    line.strip()
                    for line in raw.splitlines()
                    if line.strip().startswith(("http://", "https://"))
                ]
            resources = [
                self._resource(
                    url, item, chapter, _parse_headers(content_rules.get("headers"))
                )
                for url in urls
            ]
        except (FetchError, RuleError) as exc:
            return ResolvedMedia(kind=kind, warning=str(exc))
        streams = [
            {
                **resource,
                "quality": "auto",
                "mime": (
                    "application/vnd.apple.mpegurl"
                    if ".m3u8" in resource["url"].split("?")[0].lower()
                    else "audio/mpeg"
                    if kind == "audio"
                    else "video/mp4"
                ),
            }
            for resource in resources
        ]
        from ....legado_rule.source_bridge import dict_get_variable

        return ResolvedMedia(
            kind=kind,
            streams=streams,
            lyrics=dict_get_variable(chapter, "lyric") or "",
            warning="" if streams else "正文规则未返回可播放地址",
        )

    def _resource(self, url: str, book: dict, chapter: dict, headers: dict) -> dict:
        from ....legado_rule.analyze_url import AnalyzeUrl
        from ..proxy import sanitize_headers

        spec = AnalyzeUrl(
            url,
            base_url=chapter["url"],
            source=self.source,
            rule_data=book,
            chapter=chapter,
        ).spec()
        # URL options can contain a per-image Referer, including a JSON string
        # of headers. Source headers supply the UA; explicit media headers win.
        return {
            "url": spec.url,
            "headers": sanitize_headers({**spec.headers, **headers}),
        }

    async def _resolve_comic(
        self, item: dict, chapter: dict, content_rules: dict
    ) -> ResolvedMedia:
        from .rss import _parse_headers

        # 尝试按 mediaRules.content.imageList/imageUrl 解析图片列表
        if content_rules.get("imageList") and content_rules.get("imageUrl"):
            from ....legado_rule.analyze_rule import AnalyzeRule
            from ....legado_rule.analyze_url import AnalyzeUrl
            from ....legado_rule.rss_source import runtime_source
            from ....legado_rule.web_book import fetch_str

            url = str(chapter.get("url") or "")
            request = await asyncio.to_thread(
                AnalyzeUrl,
                url,
                base_url=str(self.source.get("bookSourceUrl") or ""),
                source=runtime_source(self.source),
                rule_data=item,
                chapter=chapter,
            )
            resp = await fetch_str(request)
            if not (resp.error or not resp.ok):

                def parse_images():
                    ar = AnalyzeRule(
                        book=item,
                        chapter=chapter,
                        source=runtime_source(self.source),
                        base_url=resp.url,
                    )
                    ar.set_content(resp.body, base_url=resp.url)
                    images = []
                    for el in ar.get_elements(content_rules["imageList"]):
                        ar.set_content(el)
                        src = ar.get_string(content_rules["imageUrl"], is_url=True)
                        if src:
                            images.append(
                                self._resource(
                                    src,
                                    _item_to_book(item),
                                    chapter,
                                    _parse_headers(content_rules.get("headers")),
                                )
                            )
                    return images

                images = await asyncio.to_thread(parse_images)
                if images:
                    return ResolvedMedia(
                        kind="comic",
                        images=images,
                        reading_direction=content_rules.get("readingDirection")
                        or "ltr",
                    )
        # Legacy comic BookSources return image tags through ruleContent.content.
        try:
            raw = await get_content(self.source, _item_to_book(item), chapter)
        except (FetchError, RuleError) as exc:  # noqa: BLE001
            return ResolvedMedia(kind="comic", warning=str(exc))
        from ....legado_rule.analyze_url import get_absolute_url
        from ....legado_rule.analyzer_css import AnalyzeByJSoup

        images = []
        for image in AnalyzeByJSoup(raw).get_elements("tag.img"):
            url = image.get("src") or image.get("data-src") or ""
            if url:
                images.append(
                    self._resource(
                        get_absolute_url(chapter["url"], url),
                        _item_to_book(item),
                        chapter,
                        _parse_headers(content_rules.get("headers")),
                    )
                )
        return ResolvedMedia(
            kind="comic",
            images=images,
            reading_direction=content_rules.get("readingDirection") or "ltr",
            warning="" if images else "未解析到可读图片",
        )
