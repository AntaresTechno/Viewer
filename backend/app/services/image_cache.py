"""Disk-backed image cache (LRU, content-addressed by source URL).

Used by the cover proxy and chapter-content images so a flaky origin does not
break already-seen pictures, and repeated views do not re-download.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from ..core.config import DATA_DIR, settings

CACHE_DIR = DATA_DIR / "cache" / "img"

_EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
}

# single-flight per cache key so parallel requests share one download
_inflight: dict[str, asyncio.Future[Path]] = {}


def _retrieve_future(_f: asyncio.Future[Path]) -> None:
    """Read (and so "retrieve") a single-flight future's outcome.

    A request whose download failed sets an exception on the shared single-flight
    future. If no concurrent request ever awaits that future, asyncio logs
    "Future exception was never retrieved" when it is GC'd. Reading the exception
    here marks it retrieved (silencing that warning) without consuming it for any
    concurrent awaiter, which still receives the exception normally.
    """
    if _f.done() and not _f.cancelled():
        try:
            _f.exception()
        except Exception:  # noqa: BLE001 - swallow only the retrieved outcome
            pass


def _key_for(url: str, source_key: str = "", decode_version: str = "") -> str:
    """缓存键包含 URL、来源与解码规则版本（legado 加密封面/章节图的
    decodeJs 变化必须刷新缓存，不得串用旧结果）。"""
    raw = f"{url}|{source_key}|{decode_version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _decode_version(decode_js: str | None) -> str:
    if not decode_js:
        return ""
    return hashlib.md5(decode_js.encode("utf-8")).hexdigest()[:12]


def path_for(url: str, source_key: str = "", decode_version: str = "") -> Path:
    """Cache file path for an URL regardless of whether it is cached yet."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = _key_for(url, source_key, decode_version)
    for ext in (".jpg", ".png", ".webp", ".gif", ".avif", ".svg"):
        p = CACHE_DIR / f"{key}{ext}"
        if p.exists():
            return p
    # not cached: pick extension from the URL when it has one
    tail = url.split("?", 1)[0].rsplit(".", 1)
    if len(tail) == 2 and tail[1].lower() in ("jpg", "jpeg", "png", "webp", "gif", "avif", "svg"):
        ext = "jpg" if tail[1].lower() == "jpeg" else tail[1].lower()
    else:
        ext = ".bin"
    return CACHE_DIR / f"{key}.{ext}"


def sniff_media_type(content: bytes, fallback: str = "") -> str:
    """字节级格式识别（解码后的真实 bytes 先于 Content-Type 判断）。"""
    if content[:2] == b"\xff\xd8":
        return "image/jpeg"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if content[:4] in (b"GIF8",):
        return "image/gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content[:4] == b"<svg" or content[:5] == b"<?xml":
        return "image/svg+xml"
    return fallback


def _media_type_of(p: Path) -> str:
    suffix = p.suffix.lower().lstrip(".")
    return {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "webp": "image/webp",
        "gif": "image/gif",
        "avif": "image/avif",
        "svg": "image/svg+xml",
    }.get(suffix, "application/octet-stream")


async def _fetch_remote(
    url: str, *, headers: dict[str, str] | None, timeout: float | None
) -> tuple[bytes, str]:
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=timeout or settings.request_timeout,
        verify=False,
    ) as client:
        resp = await client.get(url, headers=headers)
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if resp.status_code != 200:
            raise ValueError(f"HTTP {resp.status_code}")
        if ctype and not (
            ctype.startswith("image/") or ctype == "application/octet-stream"
        ):
            raise ValueError(f"not an image: {ctype}")
        return resp.content, ctype


def _evict_locked() -> None:
    """Keep total cache size under the cap, oldest mtime first."""
    cap = max(10, settings.image_cache_mb) * 1024 * 1024
    try:
        files = [p for p in CACHE_DIR.iterdir() if p.is_file()]
    except FileNotFoundError:
        return
    total = sum(p.stat().st_size for p in files)
    if total <= cap:
        return
    for p in sorted(files, key=lambda x: x.stat().st_mtime):
        if total <= cap:
            break
        total -= p.stat().st_size
        try:
            p.unlink()
        except OSError:
            pass


async def get_image(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    decode_js: str | None = None,
    source: dict | None = None,
    book: dict | None = None,
    source_key: str | None = None,
    _fetcher: Callable[..., Awaitable[tuple[bytes, str]]] | None = None,
) -> tuple[bytes, str]:
    """Return (bytes, media_type) for an image URL, disk-cache first.

    ``decode_js``（coverDecodeJs / ruleContent.imageDecode）在原始 bytes
    阶段执行（MD3 ImageUtils.decode），解码产物先做字节级格式识别再入
    缓存；缓存键含来源与解码规则版本，规则变更自动刷新。解码失败回退
    原始字节（legado 侧解码异常同样不影响原图交付）。

    Raises on network/validation failure; caller decides on fallback.
    """
    fetcher = _fetcher or _fetch_remote
    src_key = source_key if source_key is not None else (
        str((source or {}).get("bookSourceUrl") or ""))
    dv = _decode_version(decode_js)
    target = path_for(url, src_key, dv)
    if target.exists():
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, os.utime, str(target), None)  # LRU touch
        content = target.read_bytes()
        return content, _media_type_of(target)

    key = _key_for(url, src_key, dv)
    fut: asyncio.Future[Path] | None = _inflight.get(key)
    if fut is not None:
        target = await fut
        return target.read_bytes(), _media_type_of(target)

    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _inflight[key] = fut
    try:
        content, ctype = await fetcher(url, headers=headers, timeout=timeout)
        if decode_js:
            from ..legado_rule.js_bridge import decode_image_bytes

            try:
                content = await asyncio.to_thread(
                    decode_image_bytes, decode_js, source, book, content, url
                )
            except Exception:  # noqa: BLE001 - 解码失败交付原始字节
                pass
            else:
                ctype = sniff_media_type(content, ctype)
        ext = _EXT_BY_TYPE.get(ctype) or target.suffix or ".bin"
        final = CACHE_DIR / f"{key}{ext}"
        tmp = final.with_suffix(final.suffix + ".part")
        tmp.write_bytes(content)
        os.replace(tmp, final)
        _evict_locked()
        if not fut.done():
            fut.set_result(final)
        return content, (ctype or _media_type_of(final))
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
            # silence "Future exception was never retrieved" when no concurrent
            # request ever awaits this single-flight future
            fut.add_done_callback(_retrieve_future)
        raise
    finally:
        # waiters keep their reference to fut; new requests start a fresh fetch
        _inflight.pop(key, None)
