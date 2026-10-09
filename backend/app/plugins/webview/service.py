"""Browser rendering and remotely interactive pages on one dedicated event loop.

The worker also accepts synchronous JS-bridge calls. On Windows its Proactor
loop supports Chromium subprocesses even when uvicorn uses a Selector loop.
No browser, thread or filesystem work happens at module import.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ...core.config import DATA_DIR, settings
from ...legado_rule import source_state
from ...legado_rule.net import StrResponse
from ...legado_rule.webview_contract import (
    INITIAL_WAIT_MS,
    MAX_EVALUATIONS,
    RETRY_WAIT_MS,
    evaluation_request,
    evaluation_result,
)


class WebViewError(RuntimeError):
    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def validate_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
        valid = parsed.scheme in ("http", "https") and parsed.hostname
        valid = valid and not parsed.username and not parsed.password
    except ValueError:
        valid = False
    if not valid:
        raise WebViewError("WebView 仅支持不含账号密码的 HTTP(S) 地址", 400)
    return url


@dataclass
class Session:
    owner: int
    source: str
    context: object
    page: object
    cookie_jar: bool = True
    touched: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class WebViewService:
    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir or DATA_DIR / "webview"
        self._start_lock = threading.Lock()
        self._loop = None
        self._thread = None
        self._playwright = None
        self._browser = None
        self._sessions: dict[str, Session] = {}
        self._profiles: dict[str, asyncio.Lock] = {}
        self._jobs: set[asyncio.Task] = set()

    def _start(self):
        with self._start_lock:
            if self._loop is not None:
                return self._loop
            ready = threading.Event()

            def worker():
                import sys

                loop = (asyncio.ProactorEventLoop() if sys.platform == "win32"
                        else asyncio.new_event_loop())
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._slots = asyncio.Semaphore(settings.webview_concurrency)
                self._browser_lock = asyncio.Lock()
                self._session_open_lock = asyncio.Lock()
                self._reaper = loop.create_task(self._reap())
                ready.set()
                loop.run_forever()
                loop.close()

            self._thread = threading.Thread(target=worker, name="viewer-webview", daemon=True)
            self._thread.start()
            if not ready.wait(5):
                raise WebViewError("WebView 工作线程启动超时")
            return self._loop

    def submit(self, coro):
        async def job():
            task = asyncio.current_task()
            self._jobs.add(task)
            try:
                return await coro
            finally:
                self._jobs.discard(task)

        try:
            loop = self._start()
            return asyncio.run_coroutine_threadsafe(job(), loop)
        except Exception:
            coro.close()
            raise

    async def call(self, coro):
        return await asyncio.wrap_future(self.submit(coro))

    def _profile_path(self, source: str) -> Path:
        return self.state_dir / (hashlib.sha256(source.encode()).hexdigest() + ".json")

    def _profile_lock(self, source: str) -> asyncio.Lock:
        return self._profiles.setdefault(source, asyncio.Lock())

    async def _ensure_browser(self):
        async with self._browser_lock:
            if self._browser and self._browser.is_connected():
                return self._browser
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise WebViewError("缺少 Playwright：请安装 backend/requirements-webview.txt") from exc
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            try:
                # Always headless: users interact with the rendered page in Viewer.
                from ...services.chromium_runtime import chromium_path
                executable = await asyncio.to_thread(chromium_path)
                self._browser = await self._playwright.chromium.launch(headless=True, executable_path=executable)
            except Exception as exc:
                raise WebViewError("Chromium 启动失败，请检查网络和浏览器缓存，或配置 "
                                   "VIEWER_BROWSER_EXECUTABLE_PATH；Linux 还需安装浏览器系统依赖") from exc
            return self._browser

    async def _context(self, source: str, url: str, headers: dict, cookie_jar: bool,
                       proxy: str | None = None):
        browser = await self._ensure_browser()
        opts = {"viewport": {"width": 1000, "height": 720}, "accept_downloads": False}
        if proxy:
            opts["proxy"] = {"server": proxy}
        ua = next((v for k, v in headers.items() if k.lower() == "user-agent"), None)
        if ua:
            opts["user_agent"] = ua
        opts["extra_http_headers"] = {
            k: v for k, v in headers.items()
            if k.lower() not in ("cookie", "user-agent", "host", "content-length")
        }
        path = self._profile_path(source)
        if cookie_jar and path.exists():
            try:
                opts["storage_state"] = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                pass
        context = await browser.new_context(**opts)
        try:
            context.set_default_timeout(settings.webview_timeout * 1000)
            # Block file:// and other local resource schemes on redirects/popups too.
            async def guard(route):
                if urlsplit(route.request.url).scheme in ("http", "https"):
                    await route.continue_()
                else:
                    await route.abort()

            await context.route("**/*", guard)
            if cookie_jar:
                for target in dict.fromkeys([source, url]):
                    if urlsplit(target).scheme not in ("http", "https"):
                        continue
                    cookie = source_state.cookie_to_map(source_state.get_cookie(target))
                    if cookie:
                        await context.add_cookies([
                            {"name": k, "value": v, "url": target.split("#")[0]}
                            for k, v in cookie.items()
                        ])
            explicit = next((v for k, v in headers.items() if k.lower() == "cookie"), "")
            if explicit:
                await context.add_cookies([
                    {"name": k, "value": v, "url": url}
                    for k, v in source_state.cookie_to_map(explicit).items()
                ])
            context._viewer_initial_cookies = await context.cookies()
            # Remote control follows OAuth/login popups, which share this context.
            context.on("page", lambda page: page.on("dialog", lambda dialog: dialog.dismiss()))
            return context
        except BaseException:
            await context.close()
            raise

    async def _save(self, source: str, context):
        state = await context.storage_state(indexed_db=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        path = self._profile_path(source)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        # Keep the existing HTTP and JS cookie jars usable after WebView login.
        grouped: dict[str, dict[str, str]] = {}
        previous: dict[str, set[str]] = {}
        for cookie in getattr(context, "_viewer_initial_cookies", []):
            domain = source_state.subdomain(cookie["domain"].lstrip("."))
            previous.setdefault(domain, set()).add(cookie["name"])
        for cookie in state["cookies"]:
            domain = source_state.subdomain(cookie["domain"].lstrip("."))
            if cookie.get("expires", -1) > 0 and cookie["expires"] <= time.time():
                continue
            grouped.setdefault(domain, {})[cookie["name"]] = cookie["value"]
        for domain in previous.keys() | grouped.keys():
            cookies = grouped.get(domain, {})
            existing = source_state.cookie_to_map(source_state.get_cookie(domain))
            for removed in previous.get(domain, set()) - cookies.keys():
                existing.pop(removed, None)
            source_state.set_cookie(domain, source_state.map_to_cookie({**existing, **cookies}))

    async def _navigate(self, page, spec):
        validate_url(spec.url)
        # Override only the initial main-document request; redirects keep browser semantics.
        if spec.method.upper() != "GET":
            async def initial(route):
                await route.continue_(method=spec.method.upper(), post_data=spec.body)

            await page.route(spec.url, initial, times=1)
        return await page.goto(spec.url, wait_until="domcontentloaded")

    async def _render(self, spec, timeout: float | None = None,
                      html: str | None = None) -> StrResponse:
        budget = timeout or settings.webview_timeout
        deadline = time.monotonic() + budget
        try:
            async with asyncio.timeout(budget):
                async with self._slots, self._profile_lock(spec.source_key or spec.url):
                    source = spec.source_key or spec.url
                    if any(s.source == source for s in self._sessions.values()):
                        raise WebViewError("该书源正在网页登录/验证，请完成并关闭 WebView 后重试", 409)
                    for attempt in range(max(0, min(spec.retry, 3)) + 1):
                        context = await self._context(source, spec.url, spec.headers,
                                                      spec.cookie_jar, spec.proxy)
                        try:
                            if spec.method.upper() == "HEAD":
                                response = await context.request.head(spec.url)
                                if spec.cookie_jar:
                                    await self._save(source, context)
                                return StrResponse(response.url, "", response.status, response.headers)
                            page = await context.new_page()
                            if html is not None:
                                async def supplied_document(route):
                                    await route.fulfill(status=200, content_type="text/html", body=html)
                                await page.route(spec.url, supplied_document)
                            response = await self._navigate(page, spec)
                            await page.wait_for_load_state("load")
                            await page.wait_for_timeout(INITIAL_WAIT_MS + max(0, spec.web_view_delay_time))
                            if spec.web_js:
                                client = await context.new_cdp_session(page)
                                try:
                                    for evaluation in range(MAX_EVALUATIONS):
                                        response_value = await client.send("Runtime.evaluate",
                                            evaluation_request(spec.web_js, (deadline - time.monotonic()) * 1000))
                                        value = evaluation_result(response_value)
                                        if value is not None:
                                            break
                                        if evaluation == MAX_EVALUATIONS - 1:
                                            raise WebViewError("WebView JS 执行超时，结果为 null", 504)
                                        await page.wait_for_timeout(RETRY_WAIT_MS)
                                    body = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                                finally:
                                    await client.detach()
                            else:
                                body = await page.evaluate("document.documentElement.outerHTML")
                            if spec.cookie_jar:
                                await self._save(source, context)
                            return StrResponse(page.url, body,
                                               response.status if response else 200,
                                               await response.all_headers() if response else {})
                        except Exception:
                            if attempt >= max(0, min(spec.retry, 3)):
                                raise
                        finally:
                            await context.close()
        except Exception as exc:
            message = str(exc) or "WebView 请求超时"
            return StrResponse(spec.url, "", status=0, error=message)

    async def render(self, spec, timeout: float | None = None):
        return await self.call(self._render(spec, timeout))

    def render_sync(self, spec, timeout: float | None = None, html: str | None = None):
        return self.submit(self._render(spec, timeout, html)).result()

    async def _open(self, owner: int, spec):
        async with (asyncio.timeout(settings.webview_timeout), self._session_open_lock,
                    self._profile_lock(spec.source_key)):
            if len(self._sessions) >= settings.webview_max_sessions:
                raise WebViewError("WebView 会话数量已达上限，请关闭不用的页面", 429)
            if any(s.source == spec.source_key for s in self._sessions.values()):
                raise WebViewError("该书源已有网页登录/验证会话，请先关闭", 409)
            context = await self._context(spec.source_key, spec.url, spec.headers, spec.cookie_jar)
            try:
                page = await context.new_page()
                await self._navigate(page, spec)
                sid = uuid.uuid4().hex
                self._sessions[sid] = Session(owner, spec.source_key, context, page, spec.cookie_jar)
                return {"id": sid, "url": page.url, "width": 1000, "height": 720}
            except BaseException:
                await context.close()
                raise

    def _session(self, sid: str, owner: int) -> Session:
        session = self._sessions.get(sid)
        if session is None or session.owner != owner:
            raise WebViewError("WebView 会话不存在或已过期", 404)
        session.touched = time.monotonic()
        return session

    async def _frame(self, sid: str, owner: int):
        session = self._session(sid, owner)
        async with session.lock:
            pages = [p for p in session.context.pages if not p.is_closed()]
            if not pages:
                raise WebViewError("网页已关闭", 410)
            session.page = pages[-1]
            data = await session.page.screenshot(type="jpeg", quality=75, timeout=5000)
            return {"image": "data:image/jpeg;base64," + base64.b64encode(data).decode(),
                    "url": session.page.url, "title": await session.page.title()}

    async def _input(self, sid: str, owner: int, event: dict):
        session = self._session(sid, owner)
        async with session.lock:
            page = session.page
            kind = event["type"]
            if kind in ("down", "up", "move"):
                await page.mouse.move(event["x"], event["y"])
                if kind == "down":
                    await page.mouse.down()
                elif kind == "up":
                    await page.mouse.up()
            elif kind == "text":
                await page.keyboard.insert_text(event["text"])
            elif kind == "key":
                await page.keyboard.press(event["key"])
            elif kind == "scroll":
                await page.mouse.wheel(event["dx"], event["dy"])
            elif kind == "reload":
                await page.reload(wait_until="domcontentloaded")
        return {"ok": True}

    async def _close(self, sid: str, owner: int, save: bool = True):
        session = self._session(sid, owner)
        async with self._profile_lock(session.source), session.lock:
            try:
                if save and session.cookie_jar:
                    await self._save(session.source, session.context)
            finally:
                self._sessions.pop(sid, None)
                await session.context.close()
        return {"ok": True}

    async def _reset(self, source: str):
        for sid, session in list(self._sessions.items()):
            if session.source == source:
                await self._close(sid, session.owner, save=False)
        async with self._profile_lock(source):
            self._profile_path(source).unlink(missing_ok=True)

    async def reset(self, source: str):
        # Do not start Chromium merely to remove an unused profile.
        if self._loop is None:
            self._profile_path(source).unlink(missing_ok=True)
        else:
            await self.call(self._reset(source))

    async def _reap(self):
        while True:
            await asyncio.sleep(30)
            for sid, session in list(self._sessions.items()):
                if time.monotonic() - session.touched > settings.webview_session_ttl:
                    try:
                        await self._close(sid, session.owner)
                    except Exception:
                        pass

    async def _shutdown(self):
        self._reaper.cancel()
        await asyncio.gather(self._reaper, return_exceptions=True)
        current = asyncio.current_task()
        pending = [task for task in self._jobs if task is not current]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for sid, session in list(self._sessions.items()):
            try:
                await self._close(sid, session.owner)
            except Exception:
                pass
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def shutdown(self):
        if self._loop is None:
            return
        await self.call(self._shutdown())
        self._loop.call_soon_threadsafe(self._loop.stop)
        await asyncio.to_thread(self._thread.join, 5)
        self._loop = self._thread = self._browser = self._playwright = None
        self._profiles.clear()


service = WebViewService()
