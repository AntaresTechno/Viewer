"""Disk-backed image cache (LRU, content-addressed by source URL).

Used by the cover proxy and chapter-content images so a flaky origin does not
break already-seen pictures, and repeated views do not re-download.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from weakref import WeakKeyDictionary

from ..core.config import DATA_DIR, settings
from .background import spawn
from .http_clients import AsyncClient
from .rule_work import to_thread

CACHE_DIR = DATA_DIR / "cache" / "img"

_EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
}


@dataclass
class _State:
    inflight: dict = field(default_factory=dict)
    client: AsyncClient | None = None
    eviction: asyncio.Task | None = None
    dirty: bool = False


_states: WeakKeyDictionary = WeakKeyDictionary()


def _state() -> _State:
    loop = asyncio.get_running_loop()
    if loop not in _states:
        _states[loop] = _State()
    return _states[loop]


async def close_clients() -> None:
    state = _states.pop(asyncio.get_running_loop(), None)
    if state and state.client:
        await state.client.aclose()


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
    for ext in (".jpg", ".png", ".webp", ".gif", ".avif", ".svg", ".bin"):
        p = CACHE_DIR / f"{key}{ext}"
        if p.exists():
            return p
    # not cached: pick extension from the URL when it has one
    tail = url.split("?", 1)[0].rsplit(".", 1)
    if len(tail) == 2 and tail[1].lower() in (
        "jpg",
        "jpeg",
        "png",
        "webp",
        "gif",
        "avif",
        "svg",
    ):
        ext = "jpg" if tail[1].lower() == "jpeg" else tail[1].lower()
    else:
        ext = "bin"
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
    state = _state()
    if state.client is None:
        state.client = AsyncClient(follow_redirects=True, verify=False, trust_env=False)
    resp = await state.client.get(
        url, headers=headers, timeout=timeout or settings.request_timeout
    )
    ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if resp.status_code != 200:
        raise ValueError(f"HTTP {resp.status_code}")
    if ctype and not (
        ctype.startswith("image/") or ctype == "application/octet-stream"
    ):
        raise ValueError(f"not an image: {ctype}")
    return resp.content, ctype


def _evict_locked() -> None:
    cap = max(10, settings.image_cache_mb) * 1024 * 1024
    try:
        files = []
        for path in CACHE_DIR.iterdir():
            if path.is_file() and not path.name.endswith(".part"):
                try:
                    info = path.stat()
                    files.append((info.st_mtime, info.st_size, path))
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        return
    total = sum(size for _, size, _ in files)
    for _, size, path in sorted(files):
        if total <= cap:
            break
        try:
            path.unlink()
            total -= size
        except OSError:
            pass


def _read(target: Path) -> tuple[bytes, str]:
    content = target.read_bytes()
    os.utime(target, None)
    return content, _media_type_of(target)


def _write(final: Path, content: bytes) -> None:
    final.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=".part", dir=final.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
        os.replace(temporary, final)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _schedule_eviction(state: _State) -> None:
    state.dirty = True
    if state.eviction is not None and not state.eviction.done():
        return

    async def run():
        while state.dirty:
            state.dirty = False
            await to_thread(_evict_locked)

    state.eviction = spawn(run(), background=True)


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
    src_key = (
        source_key
        if source_key is not None
        else str((source or {}).get("bookSourceUrl") or "")
    )
    dv = _decode_version(decode_js)
    target = await to_thread(path_for, url, src_key, dv)
    try:
        return await to_thread(_read, target)
    except FileNotFoundError:
        pass
    state = _state()
    key = _key_for(url, src_key, dv)
    task = state.inflight.get(key)
    if task is None:

        async def download():
            content, ctype = await fetcher(url, headers=headers, timeout=timeout)
            if decode_js:
                from ..legado_rule.js_bridge import decode_image_bytes

                try:
                    content = await to_thread(
                        decode_image_bytes, decode_js, source, book, content, url
                    )
                except Exception:  # noqa: BLE001 - preserve original image on decode failure
                    pass
                else:
                    ctype = sniff_media_type(content, ctype)
            ext = _EXT_BY_TYPE.get(ctype) or target.suffix or ".bin"
            final = CACHE_DIR / f"{key}{ext}"
            await to_thread(_write, final, content)
            _schedule_eviction(state)
            return content, ctype or _media_type_of(final)

        task = spawn(download())
        state.inflight[key] = task

        def finished(done):
            if state.inflight.get(key) is done:
                state.inflight.pop(key, None)

        task.add_done_callback(finished)
    return await asyncio.shield(task)
