"""HTTP layer for the rule engine (httpx based).

Uses process-wide keep-alive connection pools: one ``httpx.AsyncClient`` per
running event loop and one thread-safe sync ``httpx.Client`` shared by worker
threads. Reusing connections skips the TCP+TLS handshake on every chapter
page / java.ajax call, which dominates latency against slow book sites.
"""

from __future__ import annotations

import asyncio
import base64
import re
import threading
import time
from dataclasses import dataclass, field

import httpx

from ..core.config import settings
from ..services.http_clients import AsyncClient, SyncClient, cookie_scope
from ..services.rule_work import check

# <meta charset="utf8"> / content="text/html; charset=GBK" 一类的声明
# （兼容无连字符的 utf8 写法与引号/空白变体）。
_CHARSET_DECL_RE = re.compile(r'charset\s*=\s*["\']?\s*([a-zA-Z0-9_-]+)')

# legado AppPattern.dataUriRegex：data:image/...;base64,xxx 之类的内联数据
_DATA_URI_RE = re.compile(r"^data:[^,]*;base64,(.*)$", re.IGNORECASE)

_HTTP_LIMITS = httpx.Limits(
    max_connections=64,
    max_keepalive_connections=24,
    keepalive_expiry=120.0,
)

_async_clients: dict[int, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}
_sync_client: httpx.Client | None = None
_sync_lock = threading.Lock()
# 每代理一条连接池（httpx 不支持按请求换代理）
_async_proxy_clients: dict[
    tuple[asyncio.AbstractEventLoop, str], httpx.AsyncClient
] = {}
_sync_proxy_clients: dict[str, httpx.Client] = {}
_proxy_lock = threading.Lock()


class ConcurrentRateLimiter:
    """MD3 ``ConcurrentRateLimiter`` 的 Python 版（窗口算法一致）。

    - ``N/intervalMs``：interval 毫秒内最多 N 次，超限等待窗口重置；
    - 纯数字 ``N``：每 N 毫秒 1 次（参考实现把非斜杠形式归一为 1/N）；
    - ``0``/空/非法：不限。
    clock 可注入（测试用可控时钟）；async 与 sync 调用共享窗口状态。
    """

    def __init__(self, clock=None, sleep=None, async_sleep=None):
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._async_sleep = async_sleep
        self._records: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _fetch_start(self, key: str, rate: str) -> float:
        """按参考算法推进窗口；返回需等待的秒数（0 = 放行）。"""
        rate = str(rate or "").strip()
        if not rate or rate == "0":
            return 0.0
        with self._lock:
            now = self._clock()
            rec = self._records.get(key)
            if rec is None or rec.get("rate") != rate:
                idx = rate.find("/")
                try:
                    if idx > 0:
                        access_limit = int(rate[:idx])
                        interval = int(rate[idx + 1 :])
                        if access_limit <= 0 or interval <= 0:
                            raise ValueError(rate)
                    else:
                        access_limit, interval = 1, int(rate)
                        if interval <= 0:
                            raise ValueError(rate)
                except ValueError:
                    return 0.0
                self._records[key] = {
                    "rate": rate,
                    "time": now,
                    "limit": access_limit,
                    "interval": interval,
                    "freq": 1,
                }
                return 0.0
            next_time = rec["time"] + rec["interval"] / 1000.0
            if now >= next_time:
                rec["time"] = now
                rec["freq"] = 1
                return 0.0
            if rec["freq"] < rec["limit"]:
                rec["freq"] += 1
                return 0.0
            return next_time - now

    async def acquire(self, key: str, rate: str, sleeper=None) -> None:
        while True:
            check()
            wait = self._fetch_start(key, rate)
            if wait <= 0:
                return
            if sleeper is not None:
                await sleeper(wait)
            elif self._async_sleep is not None:
                await self._async_sleep(wait)
            else:
                await asyncio.sleep(wait)

    def acquire_blocking(self, key: str, rate: str, sleeper=None) -> None:
        while True:
            check()
            wait = self._fetch_start(key, rate)
            if wait <= 0:
                return
            (sleeper or self._sleep)(wait)


# 进程内单例；测试可注入时钟（monkeypatch ``_rate_limiter._clock``）
_rate_limiter = ConcurrentRateLimiter()


def _base_client_kwargs() -> dict:
    return {
        "follow_redirects": True,
        "verify": False,
        # Launcher 自身的代理只用于下载/更新组件，但后端子进程还会继承
        # 系统 HTTP(S)_PROXY。若该本地代理随后退出，httpx 默认的
        # trust_env=True 会让所有书源请求继续撞向失效端口。书源网络层
        # 与进程环境代理必须隔离，源自身的 proxy 选项另行处理。
        "trust_env": False,
        "limits": _HTTP_LIMITS,
        "headers": {"User-Agent": settings.default_user_agent},
    }


def _client_with_proxy(client_cls, proxy: str):
    """httpx 0.26+ 用 ``proxy=``、旧版用 ``proxies=``。"""
    try:
        return client_cls(**_base_client_kwargs(), proxy=proxy)
    except TypeError:
        return client_cls(**_base_client_kwargs(), proxies=proxy)


def _proxy_async_client(proxy: str) -> httpx.AsyncClient:
    key = (asyncio.get_running_loop(), proxy.strip())
    with _proxy_lock:
        client = _async_proxy_clients.get(key)
        if client is None:
            client = _client_with_proxy(AsyncClient, key[1])
            _async_proxy_clients[key] = client
        return client


def _proxy_sync_client(proxy: str) -> httpx.Client:
    key = proxy.strip()
    with _proxy_lock:
        client = _sync_proxy_clients.get(key)
        if client is None:
            client = _client_with_proxy(SyncClient, key)
            _sync_proxy_clients[key] = client
        return client


def get_async_client() -> httpx.AsyncClient:
    """Async client bound to the running loop (recreated if that loop died)."""
    loop = asyncio.get_running_loop()
    entry = _async_clients.get(id(loop))
    if entry is not None and not loop.is_closed():
        return entry[1]
    for key, (lp, client) in list(_async_clients.items()):
        try:
            if lp.is_closed():
                _async_clients.pop(key, None)
        except RuntimeError:
            _async_clients.pop(key, None)
    client = AsyncClient(**_base_client_kwargs())
    _async_clients[id(loop)] = (loop, client)
    return client


def get_sync_client() -> httpx.Client:
    """Shared sync client; httpx.Client.request is safe for concurrent threads."""
    global _sync_client
    if _sync_client is None:
        with _sync_lock:
            if _sync_client is None:
                _sync_client = SyncClient(**_base_client_kwargs())
    return _sync_client


@dataclass
class StrResponse:
    url: str
    body: str
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 400


def decode_body(content: bytes, charset: str | None = None) -> str:
    """Decode response bytes to text.

    优先级：书源显式 charset > 页面声明的 charset > 严格 utf-8 /
    gb18030 / big5 > 「主体 utf-8」容错解码 > gb18030 容错解码。

    关键原则：绝不允许「整页只有个别非法字节」就把全部内容按
    latin-1 重解 —— 那会把 99.9% 正确的中文变成 å±±æä¹¡ 式的
    全页乱码（真实案例：deqixs 页面模板混入一个非法字节，导致
    发现页所有书名作者全部乱码）。utf-8 替换符占比极小时，页面
    本质就是 utf-8，脏字节只该影响它自己那一个字符。
    """
    if not content:
        return ""
    if charset:
        try:
            return content.decode(charset, "replace")
        except LookupError:
            pass

    head = content[:2048].decode("ascii", "ignore").lower()
    declared = _CHARSET_DECL_RE.search(head)
    if declared:
        enc = declared.group(1)
        try:
            text = content.decode(enc, "replace")
        except LookupError:
            pass
        else:
            # 声明也可能撒谎（声明 gbk 实发 utf-8 等）：坏字符占比过高
            # 说明声明不可信，继续走自动探测。
            if text.count("\ufffd") <= len(content) / 50:
                return text

    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue

    # 全部严格失败：按「主体编码」容错解码。utf-8 替换符占比
    # ≤0.5% 即认定页面本质是 utf-8（脏字节只损失它自己）；否则
    # 视为 GBK 系页面做容错解码。
    u_text = content.decode("utf-8", "replace")
    if u_text.count("\ufffd") <= len(content) / 200:
        return u_text
    return content.decode("gb18030", "replace")


def _merge_headers(headers: dict[str, str] | None) -> dict[str, str]:
    base: dict[str, str] = {"User-Agent": settings.default_user_agent}
    if headers:
        for k, v in headers.items():
            # OkHttp stores trimmed values and treats names case-insensitively.
            # Preserve whitespace inside the value, including invalid CR/LF,
            # so the HTTP transport still rejects malformed header contents.
            for existing in list(base):
                if existing.lower() == k.lower():
                    del base[existing]
            base[k] = v.strip()
    return base


def _attach_cookie(url: str, headers: dict[str, str]) -> dict[str, str]:
    """CookieManager.loadRequest：请求未显式携带 Cookie 时附加域名 Cookie。

    与 legado setCookie 注释的优先级一致：urlOption/显式 Cookie > 存储 Cookie。
    """
    if any(k.lower() == "cookie" for k in headers):
        return headers
    from . import source_state

    cookie = source_state.get_cookie(url)
    if cookie:
        return {**headers, "Cookie": cookie}
    return headers


def _capture_cookies(resp: httpx.Response) -> None:
    """CookieManager.saveResponse：把响应（含重定向链）的 Set-Cookie 合并入存储。"""
    from . import source_state

    for r in [*resp.history, resp]:
        try:
            set_cookies = r.headers.get_list("set-cookie")
        except Exception:  # noqa: BLE001
            set_cookies = []
        if set_cookies:
            source_state.save_response_cookies(str(r.url), set_cookies)


async def fetch(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: str | None = None,
    charset: str | None = None,
    timeout: float | None = None,
    retries: int = 0,
    cookie_jar: bool = False,
    follow_redirects: bool = True,
    proxy: str | None = None,
    rate_key: str | None = None,
    rate: str = "",
    resp_type: str | None = None,
) -> StrResponse:
    last_error: Exception | None = None
    attempts = max(1, retries + 1)
    client = _proxy_async_client(proxy) if proxy else get_async_client()
    # data: URI 不发起请求，直接解码 base64 为字节（legado AnalyzeUrl
    # 的 dataUri 处理先于 HTTP）。
    data_uri = _DATA_URI_RE.match(url or "")
    for attempt in range(attempts):
        try:
            check()
            if rate_key:
                await _rate_limiter.acquire(rate_key, rate)
            if data_uri:
                return StrResponse(
                    url,
                    _hex_or_text(base64.b64decode(data_uri.group(1)), resp_type),
                    200,
                    {},
                )
            merged = _merge_headers(headers)
            if cookie_jar:
                merged = await asyncio.to_thread(_attach_cookie, url, merged)
            check()
            with cookie_scope(cookie_jar):
                resp = await client.request(
                    method.upper(),
                    url,
                    headers=merged,
                    content=_encode_body(body, method, charset),
                    timeout=timeout or settings.request_timeout,
                    follow_redirects=follow_redirects,
                )
            if cookie_jar:
                await asyncio.to_thread(_capture_cookies, resp)
            return StrResponse(
                str(resp.url),
                _hex_or_text(resp.content, resp_type, charset),
                resp.status_code,
                dict(resp.headers),
            )
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    return StrResponse(url, f"请求失败: {last_error}", status=0, error=str(last_error))


def _encode_body(body: str | None, method: str, charset: str | None) -> bytes | None:
    """POST body 按源 charset 编码（GBK 请求字节契约）；其余方法不带 body。"""
    if body is None or method.upper() not in ("POST", "PUT", "PATCH"):
        return None
    try:
        return body.encode(charset or "utf-8")
    except (LookupError, UnicodeError):
        return body.encode("utf-8")


def _hex_or_text(
    content: bytes, resp_type: str | None, charset: str | None = None
) -> str:
    """legado AnalyzeUrl.getStrResponseAwait：type 非空 → 字节以 hex 字符串
    交付（小写、无分隔符，Kotlin ByteArray.toHexString() 语义）；否则按
    charset 解码为文本。"""
    if resp_type:
        return content.hex()
    return decode_body(content, charset)


def fetch_sync(
    url: str, *, timeout: float | None = None, retries: int = 0
) -> StrResponse:
    """Synchronous GET used inside JS bridges."""
    return fetch_sync_ex(url, timeout=timeout, retries=retries)


def fetch_sync_ex(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: str | None = None,
    charset: str | None = None,
    timeout: float | None = None,
    retries: int = 0,
    cookie_jar: bool = False,
    follow_redirects: bool = True,
    proxy: str | None = None,
    rate_key: str | None = None,
    rate: str = "",
    resp_type: str | None = None,
) -> StrResponse:
    """Synchronous request honoring an AnalyzeUrl RequestSpec (method/headers/
    body/charset), mirroring legado's AnalyzeUrl.getStrResponse for java.ajax."""
    last_error: Exception | None = None
    attempts = max(1, retries + 1)
    client = _proxy_sync_client(proxy) if proxy else get_sync_client()
    data_uri = _DATA_URI_RE.match(url or "")
    for _ in range(attempts):
        try:
            check()
            if rate_key:
                _rate_limiter.acquire_blocking(rate_key, rate)
            if data_uri:
                return StrResponse(
                    url,
                    _hex_or_text(base64.b64decode(data_uri.group(1)), resp_type),
                    200,
                    {},
                )
            merged = _merge_headers(headers)
            if cookie_jar:
                merged = _attach_cookie(url, merged)
            check()
            with cookie_scope(cookie_jar):
                resp = client.request(
                    method.upper(),
                    url,
                    headers=merged,
                    content=_encode_body(body, method, charset),
                    timeout=timeout or settings.request_timeout,
                    follow_redirects=follow_redirects,
                )
            if cookie_jar:
                _capture_cookies(resp)
            return StrResponse(
                str(resp.url),
                _hex_or_text(resp.content, resp_type, charset),
                resp.status_code,
                dict(resp.headers),
            )
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    return StrResponse(url, f"请求失败: {last_error}", status=0, error=str(last_error))


def post_sync(
    url: str,
    *,
    body: str = "",
    headers=None,
    timeout: float | None = None,
    cookie_jar: bool = False,
    charset: str | None = None,
    follow_redirects: bool = False,
) -> StrResponse:
    """``java.post``：jsoup Connection 语义 —— 默认不跟随重定向。"""
    merged = _merge_headers(headers if isinstance(headers, dict) else None)
    merged.setdefault("Content-Type", "application/x-www-form-urlencoded")
    if cookie_jar:
        merged = _attach_cookie(url, merged)
    try:
        check()
        with cookie_scope(cookie_jar):
            resp = get_sync_client().post(
                url,
                headers=merged,
                content=_encode_body(body, "POST", charset),
                timeout=timeout or settings.request_timeout,
                follow_redirects=follow_redirects,
            )
        if cookie_jar:
            _capture_cookies(resp)
        return StrResponse(
            str(resp.url),
            decode_body(resp.content),
            resp.status_code,
            dict(resp.headers),
        )
    except Exception as exc:  # noqa: BLE001
        return StrResponse(url, f"请求失败: {exc}", status=0, error=str(exc))


def run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError("run_async called inside a running event loop")


async def close_clients() -> None:
    """Close clients on their owning loop before it is stopped."""
    global _sync_client
    loop = asyncio.get_running_loop()
    entry = _async_clients.pop(id(loop), None)
    if entry is not None:
        await entry[1].aclose()
    for key, client in list(_async_proxy_clients.items()):
        if key[0] is loop:
            _async_proxy_clients.pop(key, None)
            await client.aclose()
    clients = list(_sync_proxy_clients.values())
    _sync_proxy_clients.clear()
    if _sync_client is not None:
        clients.append(_sync_client)
        _sync_client = None
    for client in clients:
        await asyncio.to_thread(client.close)
