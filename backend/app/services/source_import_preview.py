"""Describe source snapshots without writing them to any store."""

from __future__ import annotations

from ..plugins.media import schemas


def preview_sources(values: list) -> dict:
    items = []
    classified = dict.fromkeys(("books", "subscriptions", "comic", "audio", "video"), 0)
    warnings = []
    for index, source in enumerate(values):
        kind = "unknown"
        reason = ""
        source_warnings = []
        if not isinstance(source, dict):
            source = {}
            reason = "来源必须是 JSON 对象"
        elif not (schemas.is_book_source(source) or schemas.is_rss_source(source)):
            reason = "缺少 bookSourceUrl/sourceUrl"
        else:
            try:
                media_kind, source_warnings = schemas.detect_media_kind(source)
                kind = media_kind or (
                    "books" if schemas.is_book_source(source) else "subscriptions"
                )
            except ValueError as exc:
                reason = str(exc)
        name = str(
            source.get("bookSourceName") or source.get("sourceName") or "未命名来源"
        )
        if kind in classified:
            classified[kind] += 1
        if reason:
            warnings.append(f"{name}: {reason}")
        warnings.extend(source_warnings)
        items.append(
            {
                "index": index,
                "name": name,
                "url": schemas.source_key(source),
                "group": str(
                    source.get("bookSourceGroup") or source.get("sourceGroup") or ""
                ),
                "kind": kind,
                "selectable": not reason,
                "reason": reason,
                "warnings": source_warnings,
                "source": source,
            }
        )
    return {
        "items": items,
        "classified": classified,
        "skipped": sum(not item["selectable"] for item in items),
        "warnings": warnings[:20],
    }
