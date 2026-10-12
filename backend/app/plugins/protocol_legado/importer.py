"""Classify mixed Legado source payloads and import each destination atomically."""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession

from ...services.book_source_import import import_book_sources
from ...services.rss_source_import import import_rss_sources
from ...services.source_import_preview import preview_sources
from ..media.source_service import import_sources as import_media_sources


class AutoSourceImportError(ValueError):
    pass


def parse_source_payload(text: str) -> list:
    if not text or not text.strip():
        raise AutoSourceImportError("内容为空")
    try:
        value = json.loads(text.lstrip("\ufeff"))
    except Exception as exc:  # noqa: BLE001
        raise AutoSourceImportError(f"JSON 解析失败: {exc}") from exc
    if isinstance(value, dict):
        value = value.get("items", value.get("data", value))
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        raise AutoSourceImportError("需要 Legado 来源对象或数组")
    return value


def classify_sources(items: list) -> dict:
    buckets: dict[str, list[dict]] = {
        "books": [],
        "subscriptions": [],
        "media": [],
    }
    preview = preview_sources(items)
    for entry in preview["items"]:
        if not entry["selectable"]:
            continue
        bucket = (
            entry["kind"] if entry["kind"] in ("books", "subscriptions") else "media"
        )
        buckets[bucket].append(entry["source"])

    return {
        "buckets": buckets,
        "classified": preview["classified"],
        "skipped": preview["skipped"],
        "warnings": preview["warnings"],
    }


async def import_classified_sources(
    db: AsyncSession,
    items: list,
    *,
    known_engines: set[str],
) -> dict:
    plan = classify_sources(items)
    buckets = plan["buckets"]
    empty = {"added": 0, "updated": 0, "skipped": 0}

    books = dict(empty)
    subscriptions = dict(empty)
    media: dict = {
        **empty,
        "warnings": [],
        "needsKind": False,
        "undecided": [],
    }
    try:
        if buckets["books"]:
            books = await import_book_sources(
                db,
                buckets["books"],
                default_engine="legado",
                known_engines=known_engines,
                commit=False,
            )
        if buckets["subscriptions"]:
            subscriptions = await import_rss_sources(
                db,
                buckets["subscriptions"],
                commit=False,
            )
        if buckets["media"]:
            media = await import_media_sources(db, buckets["media"])
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    results = {
        "books": books,
        "subscriptions": subscriptions,
        "media": media,
    }
    return {
        "added": sum(value["added"] for value in results.values()),
        "updated": sum(value["updated"] for value in results.values()),
        "skipped": plan["skipped"]
        + sum(value["skipped"] for value in results.values()),
        "classified": plan["classified"],
        "categories": results,
        "warnings": (plan["warnings"] + media.get("warnings", []))[:20],
    }
