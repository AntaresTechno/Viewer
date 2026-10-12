"""Range-supporting, SSRF-guarded streaming proxy for media resources.

Proxies upstream video/audio/images for entries already authorized by a ticket.
- Only http/https; rejects file:, data:, ftp:, etc.
- Blocks loopback, link-local, cloud-metadata and non-public private addresses.
- Forwards a safe allow-list of upstream headers; never hop-by-hop/sensitive ones.
- It is a responsible memory-steam proxy for the plugin by hooking an
  ``httpx`` ASGI stream into a ``StreamingResponse`` (no full-buffer vids).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from urllib.parse import urljoin, urlparse

import httpx

log = logging.getLogger("viewer.media.proxy")

_ALLOWED_SCHEMES = ("http", "https")
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
_FAKE_IP_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_DNS_ENDPOINTS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")
_dns_cache: dict[str, tuple[float, list[str]]] = {}
_dns_pending: dict[tuple[int, str], asyncio.Task] = {}


class UnsafeMediaTarget(ValueError):
    """Initial or redirected upstream target failed the address policy."""


# 逐跳或用不到的上游请求头：不允许源配置覆盖
_BLOCKED_HEADERS = {
    "host",
    "connection",
    "content-length",
    "content-type",
    "accept-encoding",
    "transfer-encoding",
    "authorization",
    "cookie",
}

# 默认只透传这些上游响应头
_PASS_RESPONSE_HEADERS = {
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "etag",
    "last-modified",
    "cache-control",
    "expires",
    "content-encoding",
}


def _is_blocked_target(url: str) -> str | None:
    """Return reason string if the upstream URL is unsafe, else None (SSRF 防线)."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname
        _ = parsed.port  # reject malformed ports before opening a connection
    except ValueError:
        return "无效的媒体地址"
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return "仅允许 http/https 资源地址"
    if not host:
        return "缺少主机名"
    if parsed.username is not None or parsed.password is not None:
        return "不允许地址内携带凭据"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # 域名：阻止环回/元数据专用名
        low = host.lower()
        if low in ("localhost", "127.0.0.1", "::1") or low.endswith(".local"):
            return "不允许访问本地/回环地址"
        try:
            ips = [r for r in _resolve(host)]
        except OSError:
            return "无法解析媒体主机"
        if not ips:
            return "无法解析媒体主机"
        for addr in ips:
            reason = _check_ip(addr)
            if reason:
                return reason
        return None
    return _check_ip(ip)


def _resolve(host: str):
    return [item[4][0] for item in socket.getaddrinfo(host, None)]


def _check_ip(ip: str) -> str | None:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        return "不允许环回地址"
    if addr.is_link_local:
        return "不允许链路本地地址"
    if addr.is_multicast:
        return "不允许组播地址"
    if addr.is_private and not _is_explicitly_allowed_private(addr):
        return "不允许访问私网地址"
    # 云元数据地址²⁵⁴ 防护
    if addr.version == 4 and str(addr).startswith(
        ("169.254.169.254", "100.100.100.200")
    ):
        return "不允许访问云元数据地址"
    if addr.is_reserved or addr.is_unspecified:
        return "不允许访问保留/未指定地址"
    return None


def _is_explicitly_allowed_private(addr: ipaddress._BaseAddress) -> bool:
    """默认关闭私网；显式管理员配置白名单时才放行（见 core/config）。"""
    allowed = getattr(_conf(), "media_allow_private", [])
    for cidr in allowed:
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        if addr in net:
            return True
    return False


def _conf():
    try:
        from ...core.config import settings

        return settings
    except Exception:  # noqa: BLE001
        return type("_S", (), {"media_allow_private": []})


def sanitize_headers(headers: dict | None) -> dict:
    out: dict = {}
    for k, v in (headers or {}).items():
        lk = k.lower()
        if lk in _BLOCKED_HEADERS:
            continue
        out[k] = v
    return out


def pick_response_headers(headers: httpx.Headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in _PASS_RESPONSE_HEADERS:
        value = headers.get(name)
        if value:
            out[name] = value
    return out


def _verify_tls(url: str) -> bool:
    """Exceptions apply only to an explicitly configured, exact hostname."""
    host = (urlparse(url).hostname or "").lower()
    insecure = {str(h).strip().lower() for h in _conf().media_tls_insecure_hosts}
    return host not in insecure


def _is_fake_ip(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
        if addr.version == 6 and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        return addr.version == 4 and addr in _FAKE_IP_NETWORK
    except ValueError:
        return False


def _public_addresses(values: list[str]) -> list[str]:
    """DoH must never turn a private/synthetic address into an allowed target."""
    if not values:
        raise ValueError("DNS response has no addresses")
    try:
        addresses = [ipaddress.ip_address(value) for value in values]
    except ValueError:
        raise UnsafeMediaTarget("媒体域名的公共 DNS 返回了无效地址") from None
    for addr in addresses:
        if not addr.is_global or _check_ip(str(addr)):
            raise UnsafeMediaTarget("媒体域名的公共 DNS 解析结果不是公网地址")
    return list(dict.fromkeys(str(addr) for addr in addresses))


async def _query_public_dns(host: str) -> list[str]:
    # Used only when a hostname resolves entirely into a TUN proxy's FakeIP
    # range. Fixed HTTPS resolvers, verified certificates, no redirects/proxy
    # environment, and only the hostname (never the media path or headers).
    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, verify=True, timeout=8.0
    ) as client:
        for endpoint in _DNS_ENDPOINTS:
            try:
                for record_type in (1, 28):
                    response = await client.get(
                        endpoint,
                        params={"name": host, "type": record_type},
                        headers={"Accept": "application/dns-json"},
                    )
                    response.raise_for_status()
                    result = response.json()
                    if result.get("Status") != 0 or result.get("TC"):
                        raise ValueError("DNS lookup failed")
                    answers = [
                        a
                        for a in result.get("Answer", [])
                        if a.get("type") == record_type
                    ]
                    if not answers:
                        continue
                    ips = _public_addresses([a["data"] for a in answers])
                    ttl = max(0, min(300, min(int(a.get("TTL", 60)) for a in answers)))
                    if len(_dns_cache) >= 256:
                        _dns_cache.pop(next(iter(_dns_cache)))
                    _dns_cache[host] = (time.monotonic() + ttl, ips)
                    return ips
            except UnsafeMediaTarget:
                raise
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                continue
    raise UnsafeMediaTarget("无法取得媒体域名的真实公网地址，请检查 DNS 或代理连接")


async def _public_dns(host: str) -> list[str]:
    cached = _dns_cache.get(host)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    key = (id(asyncio.get_running_loop()), host)
    task = _dns_pending.get(key)
    if task is None:
        task = asyncio.create_task(_query_public_dns(host))
        _dns_pending[key] = task

        def finished(done):
            if _dns_pending.get(key) is done:
                _dns_pending.pop(key, None)
            if not done.cancelled():
                done.exception()  # also consume failure if all waiting requests left

        task.add_done_callback(finished)
    return await asyncio.shield(task)


async def _connection_ip(url: str) -> str | None:
    reason = await asyncio.to_thread(_is_blocked_target, url)
    if reason is None:
        return None
    # A literal 198.18.x.x URL remains blocked. Resolve only an otherwise valid
    # hostname, and only for an all-FakeIP response, never ordinary private DNS.
    if reason == "不允许访问私网地址":
        host = urlparse(url).hostname or ""
        try:
            ipaddress.ip_address(host)
        except ValueError:
            try:
                ips = await asyncio.to_thread(_resolve, host)
            except OSError:
                raise UnsafeMediaTarget("无法解析媒体主机") from None
            if ips and all(_is_fake_ip(ip) for ip in ips):
                return _public_addresses(await _public_dns(host))[0]
    raise UnsafeMediaTarget(reason)


async def open_upstream(
    *, url: str, headers: dict | None, range_header: str | None
) -> tuple[httpx.Response, httpx.AsyncClient]:
    """Open a streaming upstream response (caller must ``aclose`` both).

    Returns ``(resp, client)``; wrap ``resp.aiter_raw()`` in a
    ``StreamingResponse`` and finally ``await resp.aclose(); await client.aclose()``.
    """
    hdrs = sanitize_headers(headers or {}) or {}
    has_ua = any(k.lower() == "user-agent" for k in hdrs)
    if not has_ua:
        hdrs.setdefault("User-Agent", _conf().default_user_agent)
    if range_header:
        hdrs["Range"] = range_header
    for hop in range(_MAX_REDIRECTS + 1):
        # DNS lookup is blocking; keep it off the ASGI event loop. Every hop
        # is checked before sending, including relative Location redirects.
        pinned_ip = await _connection_ip(url)
        client = httpx.AsyncClient(
            follow_redirects=False,
            verify=_verify_tls(url),
            timeout=30.0,
            trust_env=False,
        )
        resp = None
        try:
            req = client.build_request("GET", url, headers=hdrs)
            if pinned_ip:
                # Connect to the checked public IP, retaining the original Host
                # header and TLS SNI/certificate identity. Do not resolve the
                # hostname again or permit a connection to the synthetic IP.
                req.extensions["sni_hostname"] = req.url.raw_host.decode("ascii")
                req.url = req.url.copy_with(host=pinned_ip)
            resp = await client.send(req, stream=True)
            if resp.status_code not in _REDIRECT_STATUSES:
                resp.extensions["media_upstream_url"] = url
                return resp, client
            location = resp.headers.get("location")
            if not location:
                raise httpx.RemoteProtocolError("媒体重定向缺少 Location", request=req)
            if hop == _MAX_REDIRECTS:
                raise httpx.TooManyRedirects("媒体重定向次数过多", request=req)
            url = urljoin(url, location)
        except BaseException:
            # Includes cancellation while opening a streaming request.
            try:
                if resp is not None:
                    await resp.aclose()
            finally:
                await client.aclose()
            raise
        # Redirect bodies must not be buffered or left holding a connection.
        try:
            await resp.aclose()
        finally:
            await client.aclose()
    raise AssertionError("unreachable")
