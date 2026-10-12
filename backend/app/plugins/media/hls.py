"""Rewrite HLS playlists so child playlists, keys and segments use media tickets."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

_URI = re.compile(r'\bURI="([^"]*)"')
MAX_PLAYLIST_BYTES = 2 * 1024 * 1024


def is_playlist(url: str, content_type: str) -> bool:
    return (
        urlsplit(url).path.lower().endswith(".m3u8")
        or "mpegurl" in content_type.lower()
    )


def rewrite_playlist(text: str, base_url: str, ticket_url) -> str:
    if not text.lstrip("\ufeff").startswith("#EXTM3U"):
        raise ValueError("上游未返回有效的 HLS 播放列表")
    lines = []
    for line in text.lstrip("\ufeff").splitlines():
        if line.startswith("#"):
            line = _URI.sub(
                lambda m: 'URI="' + ticket_url(urljoin(base_url, m[1])) + '"', line
            )
        elif line.strip():
            line = ticket_url(urljoin(base_url, line.strip()))
        lines.append(line)
    return "\n".join(lines) + "\n"


async def read_playlist(response) -> str:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > MAX_PLAYLIST_BYTES:
            raise ValueError("HLS 播放列表超过大小限制")
    return body.decode("utf-8-sig")
