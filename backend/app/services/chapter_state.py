"""Chapter state transactions never outlive their owning task."""

from __future__ import annotations

from copy import deepcopy

from sqlalchemy import select

from ..core.db import get_session_factory
from ..models import BookChapter


async def load(source_url: str, book_url: str, url: str, **defaults) -> dict:
    chapter = {"url": url, "bookUrl": book_url, **defaults}
    if not (book_url and url):
        return chapter
    async with get_session_factory()() as session:
        row = await session.scalar(
            select(BookChapter)
            .where(
                BookChapter.source_url == source_url,
                BookChapter.book_url == book_url,
                BookChapter.url == url,
            )
            .limit(1)
        )
        if row is not None:
            chapter.update(
                title=row.title,
                index=row.idx,
                isVolume=row.is_volume,
                isPay=row.is_pay,
                updateTime=row.update_time,
            )
            if row.variable_map:
                chapter["variableMap"] = row.variable_map
    return chapter


async def persist(source_url: str, book_url: str, url: str, chapter: dict) -> None:
    if not (book_url and url):
        return
    async with get_session_factory()() as session:
        row = await session.scalar(
            select(BookChapter)
            .where(
                BookChapter.source_url == source_url,
                BookChapter.book_url == book_url,
                BookChapter.url == url,
            )
            .limit(1)
        )
        if row is not None:
            if "variableMap" in chapter:
                row.variable_map = str(chapter["variableMap"] or "")
            if str(chapter.get("title") or "").strip():
                row.title = str(chapter["title"]).strip()
            await session.commit()


async def fetch(
    engine,
    source: dict,
    book: dict,
    chapter: dict,
    next_url: str | None,
    *,
    base_url: str | None = None,
) -> str:
    state = deepcopy(chapter)
    text = await engine.get_content(
        deepcopy(source), deepcopy(book), state, next_url, base_url=base_url
    )
    await persist(
        str(source.get("bookSourceUrl") or book.get("origin") or ""),
        str(book.get("bookUrl") or state.get("bookUrl") or ""),
        str(state.get("url") or ""),
        state,
    )
    return text
