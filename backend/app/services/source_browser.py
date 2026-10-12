"""Explicit human login in a dedicated Chromium desktop, plus WebView rendering.

The desktop has one active owner at a time. Each login uses a new incognito
context; sync/close/expiry closes it. Browser credentials never enter an API
response. Configure the noVNC endpoint behind its own authentication.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from ..core.config import settings
from ..legado_rule import source_state
from ..legado_rule.net import StrResponse
from ..legado_rule.webview_contract import evaluation_request, evaluation_result
from .chromium_runtime import chromium_path, normal_user_agent


class BrowserError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def http_url(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError()
    except ValueError as exc:
        raise BrowserError("浏览器地址必须是无账号信息的 HTTP(S) URL") from exc
    return urlunsplit(parsed._replace(fragment=""))


def login_url(source: dict, target: str = "") -> str:
    if target.strip():
        return http_url(target)
    login = str(source.get("loginUrl") or "").strip()
    return http_url(
        login
        if login.startswith(("http://", "https://"))
        else str(source.get("bookSourceUrl") or "")
    )


def seed_cookies(urls: list[str]) -> list[dict]:
    cookies = []
    seen = set()
    for url in urls:
        domain = source_state.subdomain(url)
        for name, value in source_state.cookie_to_map(
            source_state.get_cookie(url)
        ).items():
            if (domain, name) not in seen:
                seen.add((domain, name))
                cookies.append(
                    {"name": name, "value": value, "domain": domain, "path": "/"}
                )
    return cookies


def save_cookies(cookies: list[dict]) -> int:
    by_domain: dict[str, dict] = {}
    for cookie in cookies:
        if cookie.get("expires", -1) > 0 and cookie["expires"] <= time.time():
            continue
        domain = str(cookie.get("domain") or "").lstrip(".")
        if domain and cookie.get("name"):
            by_domain.setdefault(domain, {})[cookie["name"]] = cookie["value"]
    for domain, values in by_domain.items():
        source_state.replace_cookie(
            f"https://{domain}", source_state.map_to_cookie(values)
        )
    return len(by_domain)


@dataclass
class LoginSession:
    id: str
    owner: int
    source: dict
    target: str
    expires: float
    context: object
    page: object
    playwright: object
    timer: asyncio.Task | None = None
    user_agent: str = ""
    browser: object = None
    owns_browser: bool = False
    mode: str = "novnc"
    navigation_error: str = ""
    capture_client: object = None
    capture_page: object = None


class SourceBrowser:
    def __init__(self):
        self.session: LoginSession | None = None
        self.lock = asyncio.Lock()

    async def _close(self):
        from playwright.async_api import Error as PlaywrightError

        session, self.session = self.session, None
        if session:
            if session.timer and session.timer is not asyncio.current_task():
                session.timer.cancel()
            try:
                await session.context.close()
            except PlaywrightError:
                # Closing the Chromium window or restarting the sidecar may
                # have disposed the context already. Release ownership anyway.
                pass
            finally:
                if session.owns_browser and session.browser:
                    try:
                        await session.browser.close()
                    except PlaywrightError:
                        pass
                await session.playwright.stop()

    async def _expire(self, session_id: str, delay: float):
        await asyncio.sleep(delay)
        async with self.lock:
            if self.session and self.session.id == session_id:
                await self._close()

    async def start(self, owner: int, source: dict, target: str = "") -> dict:
        target = login_url(source, target)
        novnc_url = (
            http_url(settings.browser_novnc_url) if settings.browser_novnc_url else ""
        )
        async with self.lock:
            if self.session and self.session.expires <= time.time():
                await self._close()
            if self.session:
                # A user can resume their own session; nobody may interrupt
                # another user's login, including the same source.
                if (
                    self.session.owner == owner
                    and self.session.source == source
                    and self.session.target == target
                ):
                    return self._result(novnc_url)
                raise BrowserError(
                    "浏览器正在认证其他书源，请先完成或关闭当前会话", 409
                )
            from playwright.async_api import async_playwright

            playwright = await async_playwright().start()
            context = None
            browser = None
            owns_browser = not bool(settings.browser_cdp_url)
            navigation_error = ""
            try:
                if settings.browser_cdp_url:
                    browser = await playwright.chromium.connect_over_cdp(
                        settings.browser_cdp_url, timeout=15000
                    )
                else:
                    executable = await asyncio.to_thread(chromium_path)
                    browser = await playwright.chromium.launch(
                        headless=settings.browser_login_headless,
                        executable_path=executable,
                    )
                probe = await browser.new_context()
                try:
                    user_agent = normal_user_agent(
                        await (await probe.new_page()).evaluate("navigator.userAgent")
                    )
                finally:
                    await probe.close()
                context = await browser.new_context(
                    viewport={"width": 1100, "height": 720}, user_agent=user_agent
                )
                await context.add_cookies(seed_cookies([target]))
                page = await context.new_page()
                try:
                    await page.goto(
                        target, wait_until="domcontentloaded", timeout=15000
                    )
                except Exception as exc:
                    # The browser must remain usable on slow/challenge/error pages.
                    navigation_error = (
                        f"页面加载未完成，可在浏览器中继续操作：{type(exc).__name__}"
                    )
            except Exception as exc:
                if context:
                    await context.close()
                if owns_browser and browser:
                    await browser.close()
                await playwright.stop()
                raise BrowserError(
                    f"无法打开认证浏览器: {type(exc).__name__}: {exc}", 502
                ) from exc
            delay = max(1, settings.browser_session_minutes) * 60
            self.session = LoginSession(
                secrets.token_urlsafe(24),
                owner,
                source,
                target,
                time.time() + delay,
                context,
                page,
                playwright,
                user_agent=user_agent,
                browser=browser,
                owns_browser=owns_browser,
                mode="novnc"
                if novnc_url
                else (
                    "native"
                    if owns_browser and not settings.browser_login_headless
                    else "webview"
                ),
                navigation_error=navigation_error,
            )
            self.session.timer = asyncio.create_task(
                self._expire(self.session.id, delay)
            )
            return self._result(novnc_url)

    def _result(self, novnc_url: str) -> dict:
        session = self.session
        return {
            "id": session.id,
            "novncUrl": novnc_url,
            "targetUrl": session.target,
            "expiresAt": session.expires,
            "mode": session.mode,
            "warning": session.navigation_error,
            "width": 1100,
            "height": 720,
        }

    def _owned(self, owner: int, session_id: str) -> LoginSession:
        session = self.session
        if not session or session.id != session_id or session.expires <= time.time():
            raise BrowserError("认证会话不存在或已过期，请重新打开浏览器", 404)
        if session.owner != owner:
            raise BrowserError("无权操作此认证会话", 403)
        return session

    async def sync(self, owner: int, session_id: str) -> dict:
        from playwright.async_api import Error as PlaywrightError

        async with self.lock:
            session = self._owned(owner, session_id)
            try:
                cookies = await session.context.cookies()
                user_agent = session.user_agent or await session.page.evaluate(
                    "navigator.userAgent"
                )
            except PlaywrightError as exc:
                await self._close()
                raise BrowserError(
                    "认证浏览器已关闭或断开，请重新打开认证会话", 410
                ) from exc
            if not cookies:
                raise BrowserError("浏览器尚未收到 Cookie，请完成登录/认证后再同步")
            domains = save_cookies(cookies)
            # Keep the UA that generated challenge cookies when making HTTP
            # requests with them. Preserve the source's other login headers.
            key = str(session.source.get("bookSourceUrl") or "")
            headers = source_state.get_login_header_map(key) or {}
            headers = {
                k: v
                for k, v in headers.items()
                if k.lower() not in ("user-agent", "cookie")
            }
            source_state.put_login_header(
                key, json.dumps({**headers, "User-Agent": user_agent})
            )
            from ..legado_rule.web_book import invalidate_explore_kinds

            invalidate_explore_kinds(session.source)
            await self._close()
            return {"ok": True, "cookieDomains": domains}

    async def close(self, owner: int, session_id: str):
        async with self.lock:
            self._owned(owner, session_id)
            await self._close()

    def _page(self, session: LoginSession):
        pages = [page for page in session.context.pages if not page.is_closed()]
        if not pages:
            raise BrowserError("浏览器窗口已关闭，请重新打开认证会话", 410)
        session.page = pages[-1]  # Login popups become the interactive view.
        return session.page

    async def frame(self, owner: int, session_id: str) -> bytes:
        async with self.lock:
            session = self._owned(owner, session_id)
            try:
                page = self._page(session)
                async with asyncio.timeout(5):
                    if session.capture_page is not page:
                        if session.capture_client:
                            from playwright.async_api import Error as PlaywrightError

                            try:
                                await session.capture_client.detach()
                            except PlaywrightError:
                                pass  # The old popup may already be closed.
                        session.capture_client = None
                        session.capture_page = None
                        session.capture_client = await session.context.new_cdp_session(
                            page
                        )
                        session.capture_page = page
                    # Capture the existing surface without Playwright's screenshot
                    # preparation (caret hiding, font waits, and viewport handling).
                    result = await session.capture_client.send(
                        "Page.captureScreenshot",
                        {
                            "format": "jpeg",
                            "quality": 75,
                            "fromSurface": True,
                            "captureBeyondViewport": False,
                        },
                    )
                    return base64.b64decode(result["data"])
            except BrowserError:
                raise
            except Exception as exc:
                raise BrowserError("暂时无法读取浏览器画面，请重试", 502) from exc

    async def input(self, owner: int, session_id: str, action: dict) -> dict:
        async with self.lock:
            session = self._owned(owner, session_id)
            page = self._page(session)
            kind = action.get("type")
            try:
                if kind in ("click", "move", "down", "up"):
                    x, y = float(action.get("x", 0)), float(action.get("y", 0))
                    if not (0 <= x <= 1100 and 0 <= y <= 720):
                        raise BrowserError("鼠标位置超出浏览器画面")
                    await page.mouse.move(x, y)
                    if kind == "click":
                        await page.mouse.click(x, y)
                    elif kind == "down":
                        await page.mouse.down()
                    elif kind == "up":
                        await page.mouse.up()
                elif kind == "wheel":
                    await page.mouse.wheel(
                        max(-2000, min(2000, float(action.get("deltaX", 0)))),
                        max(-2000, min(2000, float(action.get("deltaY", 0)))),
                    )
                elif kind == "text":
                    text = str(action.get("text", ""))
                    if len(text) > 10000:
                        raise BrowserError("一次输入的文本过长")
                    await page.keyboard.insert_text(text)
                elif kind == "key":
                    key = str(action.get("key", ""))
                    allowed = {
                        "Enter",
                        "Tab",
                        "Backspace",
                        "Delete",
                        "Escape",
                        "ArrowLeft",
                        "ArrowRight",
                        "ArrowUp",
                        "ArrowDown",
                        "Home",
                        "End",
                        "PageUp",
                        "PageDown",
                        "Control+a",
                        "Meta+a",
                        "Shift+Tab",
                    }
                    if key not in allowed:
                        raise BrowserError("不支持的按键")
                    await page.keyboard.press(key)
                elif kind == "navigate":
                    await page.goto(
                        http_url(str(action.get("url", ""))),
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                elif kind == "reload":
                    await page.reload(wait_until="domcontentloaded", timeout=15000)
                elif kind == "back":
                    await page.go_back(wait_until="domcontentloaded", timeout=15000)
                else:
                    raise BrowserError("不支持的浏览器操作")
            except BrowserError:
                raise
            except Exception as exc:
                raise BrowserError(
                    f"浏览器操作未完成：{type(exc).__name__}", 502
                ) from exc
            return {"ok": True, "url": page.url}

    async def shutdown(self):
        async with self.lock:
            await self._close()


source_browser = SourceBrowser()


def _install_rule_bridge(page, bridge, result: str | None) -> None:
    """Synchronous, page-local Android JavascriptInterface replacement.

    Requests to an unguessable same-origin route are fulfilled in Playwright;
    there is no listening HTTP service or shared browser credential. Installing
    after page load keeps the bridge scoped to the explicit @webjs evaluation.
    """
    from ..legado_rule.js_bridge import _LEGADO_OBJECTS, JsEvaluator, _to_jsonable
    from ..legado_rule.source_bridge import bridges_for

    namespaces = {"java": bridge, **bridges_for(bridge._owner_source())}
    methods = {
        name: {
            method: getattr(obj, method)
            for method in dir(obj)
            if not method.startswith("_") and callable(getattr(obj, method, None))
        }
        for name, obj in namespaces.items()
    }
    memory = {"webview_result": result}
    methods["cache"].update(
        getFromMemory=lambda key: memory.get(key),
        putMemory=lambda key, value: memory.__setitem__(key, value),
    )
    parsed = urlsplit(page.url)
    endpoint = urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            "/__viewer_rule_" + secrets.token_urlsafe(24),
            "",
            "",
        )
    )

    def dispatch(route):
        try:
            call = json.loads(route.request.post_data or "{}")
            value = methods[call["namespace"]][call["method"]](*call.get("args", []))
            response = {"ok": True, "value": _to_jsonable(value)}
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(response, ensure_ascii=False),
        )

    page.route(endpoint, dispatch)
    schema = {name: list(members) for name, members in methods.items()}
    page.evaluate(
        """({endpoint, schema, result}) => {
        function call(namespace, method, args) {
            const request = new XMLHttpRequest();
            request.open('POST', endpoint, false);
            request.setRequestHeader('Content-Type', 'application/json');
            request.send(JSON.stringify({namespace, method, args}));
            const response = JSON.parse(request.responseText);
            if (!response.ok) throw new Error(response.error);
            return response.value;
        }
        for (const [namespace, methods] of Object.entries(schema)) {
            const object = {};
            for (const method of methods) object[method] = (...args) => call(namespace, method, args);
            window[namespace] = object;
        }
        window.result = result;
    }""",
        {"endpoint": endpoint, "schema": schema, "result": result},
    )
    for name, obj in namespaces.items():
        for code in JsEvaluator._property_bindings(name, obj):
            page.evaluate(code)
    page.evaluate(_LEGADO_OBJECTS)


def _evaluate_webview_script(page, code: str, deadline: float):
    """Chromium can terminate a synchronous loop; page.evaluate cannot.

    Android evaluateJavascript also does not await a returned Promise. Using
    Runtime.evaluate preserves that behavior and bounds CPU-bound scripts.
    """
    remaining = (deadline - time.monotonic()) * 1000
    if remaining <= 0:
        raise BrowserError("WebView JS 执行超时", 504)
    client = page.context.new_cdp_session(page)
    try:
        response = client.send("Runtime.evaluate", evaluation_request(code, remaining))
        return evaluation_result(response)
    except BrowserError:
        raise
    except Exception as exc:
        if "Execution was terminated" in str(exc):
            raise BrowserError("WebView JS 执行超时", 504) from exc
        raise
    finally:
        client.detach()


def render_webview(
    url: str,
    *,
    html: str = "",
    js: str = "",
    headers: dict | None = None,
    method: str = "GET",
    body: str | None = None,
    cookie_jar: bool = True,
    source_regex: str = "",
    override_url_regex: str = "",
    delay_time: int = 0,
    timeout: float | None = None,
    result: str | None = None,
    rule_bridge=None,
    cache_first: bool = False,
) -> StrResponse:
    """Synchronous entry for rule workers; never uses the human login context."""
    from playwright.sync_api import sync_playwright

    # MD3 also permits standalone HTML without a base URL. Its initial page is
    # served by a route; the synthetic origin is never requested from the net.
    url = http_url(url or ("https://legado.invalid/" if html else ""))
    parsed_url = urlsplit(url)
    navigation_url = urlunsplit(parsed_url._replace(path=parsed_url.path or "/"))
    try:
        resource_pattern = re.compile(source_regex) if source_regex.strip() else None
        navigation_pattern = (
            re.compile(override_url_regex) if override_url_regex.strip() else None
        )
    except re.error as exc:
        raise BrowserError(f"WebView URL 正则无效: {exc}") from exc
    sniffing = resource_pattern is not None or navigation_pattern is not None
    budget = (
        float(timeout) / 1000
        if timeout is not None
        else settings.browser_render_timeout
    )
    with sync_playwright() as playwright:
        browser = None
        context = None
        try:
            if settings.browser_headless_cdp_url:
                browser = playwright.chromium.connect_over_cdp(
                    settings.browser_headless_cdp_url, timeout=15000
                )
            else:
                browser = playwright.chromium.launch(
                    headless=True, executable_path=chromium_path()
                )
            request_headers = dict(headers or {})
            user_agent = next(
                (
                    str(v)
                    for k, v in request_headers.items()
                    if k.lower() == "user-agent"
                ),
                "",
            )
            if not user_agent:
                probe = browser.new_context()
                try:
                    user_agent = normal_user_agent(
                        probe.new_page().evaluate("navigator.userAgent")
                    )
                finally:
                    probe.close()
            request_headers = {
                k: v
                for k, v in request_headers.items()
                if k.lower() not in ("cookie", "user-agent")
            }
            context = browser.new_context(
                ignore_https_errors=True,
                user_agent=user_agent,
                extra_http_headers=request_headers,
            )
            if cookie_jar:
                context.add_cookies(seed_cookies([url]))
            explicit = next(
                (v for k, v in (headers or {}).items() if k.lower() == "cookie"), ""
            )
            if explicit:
                context.add_cookies(
                    [
                        {"name": k, "value": v, "url": url}
                        for k, v in source_state.cookie_to_map(explicit).items()
                    ]
                )
            page = context.new_page()
            page.set_default_timeout(budget * 1000)
            deadline = time.monotonic() + budget
            captured: list[str] = []
            initial = True

            def navigate(route):
                nonlocal initial
                request = route.request
                first = (
                    initial
                    and request.is_navigation_request()
                    and request.url == navigation_url
                )
                if first:
                    initial = False
                # Kotlin String.matches uses a full match, not regex search.
                override = (
                    not first
                    and request.is_navigation_request()
                    and navigation_pattern
                    and navigation_pattern.fullmatch(request.url)
                )
                resource = resource_pattern and resource_pattern.fullmatch(request.url)
                if override or resource:
                    if not captured:
                        captured.append(request.url)
                    route.abort()
                elif first and html:
                    route.fulfill(body=html, content_type="text/html")
                elif first and method.upper() != "GET":
                    route.continue_(method=method.upper(), post_data=body)
                else:
                    route.continue_()

            if sniffing or html or method.upper() != "GET":
                page.route("**/*", navigate)
            try:
                response = page.goto(
                    navigation_url,
                    wait_until="domcontentloaded" if sniffing else "load",
                )
            except Exception:
                if not captured:
                    raise
                response = None
            if rule_bridge is not None and not captured:
                _install_rule_bridge(page, rule_bridge, result)
            # BackstageWebView evaluates after 1000 + delayTime milliseconds;
            # null/undefined is retried without reloading the document.
            wait_until = time.monotonic() + 1 + max(0, float(delay_time)) / 1000
            while not captured and time.monotonic() < wait_until:
                if time.monotonic() >= deadline:
                    raise BrowserError("WebView 规则执行超时", 504)
                page.wait_for_timeout(
                    min(50, max(1, (deadline - time.monotonic()) * 1000))
                )
            value = None
            if sniffing:
                if js and not captured:
                    _evaluate_webview_script(page, js, deadline)
                while not captured:
                    if time.monotonic() >= deadline:
                        raise BrowserError("WebView 资源嗅探超时，未匹配到 URL", 504)
                    page.wait_for_timeout(50)
                value = captured[0]
            elif js:
                for attempt in range(32):
                    value = _evaluate_webview_script(page, js, deadline)
                    if value is not None:
                        break
                    if attempt == 31 or time.monotonic() + 1 >= deadline:
                        raise BrowserError("WebView JS 执行超时，结果为 null", 504)
                    page.wait_for_timeout(1000)
            else:
                value = page.evaluate("document.documentElement.outerHTML")
            if cookie_jar:
                save_cookies(context.cookies())
            text = (
                json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                if isinstance(value, (dict, list, bool))
                else ("" if value is None else str(value))
            )
            return StrResponse(
                url if sniffing else page.url,
                text,
                response.status if response else 200,
            )
        except BrowserError:
            raise
        except Exception as exc:
            raise BrowserError(
                f"WebView 渲染失败: {type(exc).__name__}: {exc}", 502
            ) from exc
        finally:
            if context:
                context.close()
            if browser and not settings.browser_headless_cdp_url:
                browser.close()
