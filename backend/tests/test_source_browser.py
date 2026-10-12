"""Browser ownership/cleanup plus opt-in real Chromium login and WebView tests."""

import asyncio
import base64
import io
import json
import os
import socket
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import models
from app.core import db as core_db
from app.core import deps
from app.core.config import settings
from app.legado_rule import source_state, web_book
from app.services.source_browser import (
    BrowserError,
    LoginSession,
    SourceBrowser,
    login_url,
    render_webview,
)


def test_login_target_fallback_and_validation():
    assert (
        login_url({"bookSourceUrl": "https://books.test#variant"})
        == "https://books.test"
    )
    assert login_url(
        {"loginUrl": "https://books.test/login", "bookSourceUrl": "https://books.test"}
    ).endswith("/login")
    assert (
        login_url({"loginUrl": "@js:login()", "bookSourceUrl": "https://books.test"})
        == "https://books.test"
    )
    for target in ("file:///secret", "https://user:password@books.test"):
        with pytest.raises(BrowserError):
            login_url({}, target)


def test_frame_uses_surface_capture_and_reuses_cdp_until_popup_changes():
    calls, clients = [], []

    class Page:
        closed = False

        def is_closed(self):
            return self.closed

        async def screenshot(self, **kwargs):
            raise AssertionError("Frames must not run screenshot preparation")

    class Client:
        detached = False

        async def send(self, method, params):
            calls.append((method, params))
            return {"data": base64.b64encode(b"jpeg").decode()}

        async def detach(self):
            self.detached = True

    class Context:
        pages = [Page()]

        async def new_cdp_session(self, page):
            client = Client()
            clients.append(client)
            return client

    async def scenario():
        manager, context = SourceBrowser(), Context()
        manager.session = LoginSession(
            "capture",
            1,
            {},
            "https://books.test",
            time.time() + 60,
            context,
            context.pages[0],
            None,
        )
        with pytest.raises(BrowserError, match="无权"):
            await manager.frame(2, "capture")
        assert not clients
        assert await manager.frame(1, "capture") == b"jpeg"
        assert await manager.frame(1, "capture") == b"jpeg"
        assert len(clients) == 1
        context.pages.append(Page())
        assert await manager.frame(1, "capture") == b"jpeg"
        assert len(clients) == 2 and clients[0].detached
        context.pages[-1].closed = True
        assert await manager.frame(1, "capture") == b"jpeg"
        assert len(clients) == 3 and clients[1].detached
        assert all(
            method == "Page.captureScreenshot"
            and params["fromSurface"]
            and not params["captureBeyondViewport"]
            and "clip" not in params
            for method, params in calls
        )

    asyncio.run(scenario())


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_real_capture_keeps_caret_focus_scroll_and_viewport(monkeypatch, login_site):
    from PIL import Image

    monkeypatch.setattr(settings, "browser_cdp_url", "")
    monkeypatch.setattr(settings, "browser_novnc_url", "")
    monkeypatch.setattr(
        settings, "browser_executable_path", os.environ["VIEWER_TEST_BROWSER_PATH"]
    )
    monkeypatch.setattr(settings, "browser_login_headless", True)

    async def scenario():
        manager = SourceBrowser()
        try:
            result = await manager.start(1, {"bookSourceUrl": login_site})
            page = manager.session.page
            await page.set_content(
                '<input id="typing" value="keep typing" style="position:fixed;top:8px;caret-color:red"><div style="height:3000px"></div>'
            )
            await page.evaluate("""() => {
              const input = document.querySelector('input');
              input.focus(); input.setSelectionRange(2, 5); window.scrollTo(0, 200);
              window.caretMutations = 0;
              new MutationObserver(records => window.caretMutations += records.length)
                .observe(input, { attributes: true });
            }""")
            state = """() => ({active: document.activeElement.id, scroll: scrollY,
              width: innerWidth, height: innerHeight,
              start: document.querySelector('input').selectionStart,
              end: document.querySelector('input').selectionEnd})"""
            before = await page.evaluate(state)
            for _ in range(4):
                frame = await manager.frame(1, result["id"])
                assert Image.open(io.BytesIO(frame)).size == (1100, 720)
            assert await page.evaluate(state) == before
            assert await page.evaluate("window.caretMutations") == 0
            popup = await manager.session.context.new_page()
            await popup.set_content("<h1>Login popup</h1>")
            assert (await manager.frame(1, result["id"])).startswith(b"\xff\xd8")
            assert manager.session.capture_page is popup
            await popup.close()
            assert (await manager.frame(1, result["id"])).startswith(b"\xff\xd8")
            assert manager.session.capture_page is page
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


def test_cookie_sync_ownership_and_cleanup(monkeypatch, tmp_path):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    source = {"bookSourceUrl": "https://books.test", "exploreUrl": "分类::/list"}
    source_state.put_login_header(
        source["bookSourceUrl"], json.dumps({"Cookie": "sid=old", "X-Login": "keep"})
    )
    web_book.explore_kinds(source)

    class Context:
        closed = False

        async def cookies(self):
            return [
                {"domain": ".books.test", "name": "sid", "value": "new", "expires": -1}
            ]

        async def close(self):
            self.closed = True

    class Page:
        async def evaluate(self, expression):
            return "Chromium-Test-UA"

    class Playwright:
        stopped = False

        async def stop(self):
            self.stopped = True

    async def scenario():
        manager = SourceBrowser()
        context, driver = Context(), Playwright()
        manager.session = LoginSession(
            "session",
            1,
            source,
            "https://books.test",
            time.time() + 60,
            context,
            Page(),
            driver,
        )
        with pytest.raises(BrowserError, match="无权"):
            await manager.sync(2, "session")
        assert manager.session and not context.closed
        assert await manager.sync(1, "session") == {"ok": True, "cookieDomains": 1}
        assert manager.session is None and context.closed and driver.stopped
        assert source_state.get_cookie("https://books.test") == "sid=new"
        assert source_state.get_login_header_map(source["bookSourceUrl"]) == {
            "X-Login": "keep",
            "User-Agent": "Chromium-Test-UA",
        }
        assert web_book._kinds_cache_key(source) not in web_book._KINDS_CACHE
        with pytest.raises(BrowserError, match="不存在或已过期"):
            await manager.sync(1, "session")

    asyncio.run(scenario())


def test_browser_api_requires_both_permissions_and_reports_missing_service(monkeypatch):
    monkeypatch.setattr(settings, "browser_cdp_url", "")
    monkeypatch.setattr(settings, "browser_novnc_url", "")
    from app.services.source_browser import source_browser

    async def unavailable(*args, **kwargs):
        raise BrowserError("测试浏览器不可用", 503)

    monkeypatch.setattr(source_browser, "start", unavailable)
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(core_db.db, "engine", engine)
    monkeypatch.setattr(core_db.db, "session_factory", factory)
    permissions = ["legado.login"]

    async def current():
        return types.SimpleNamespace(id=1, is_superuser=False), permissions

    monkeypatch.setattr(deps, "get_current_user", current)
    from app.plugins.engine_legado.plugin import create_router

    app = FastAPI()
    app.include_router(create_router(None), prefix="/api/legado")

    async def scenario():
        async with engine.begin() as connection:
            await connection.run_sync(models.Base.metadata.create_all)
        async with factory() as session:
            session.add(
                models.BookSourceRow(
                    source_url="https://books.test",
                    raw_json='{"bookSourceUrl":"https://books.test"}',
                )
            )
            await session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            path, body = (
                "/api/legado/login/browser/start",
                {"source_url": "https://books.test"},
            )
            assert (await client.post(path, json=body)).status_code == 403
            permissions.append("books.sources.manage")
            result = await client.post(path, json=body)
            assert result.status_code == 503
            assert "测试浏览器不可用" in result.json()["detail"]
            assert (
                await client.post(path, json={"source_url": "unknown"})
            ).status_code == 404
            permissions.remove("legado.login")
            assert (
                await client.post(
                    "/api/legado/login/browser/sync", json={"session_id": "guess"}
                )
            ).status_code == 403
        await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_native_browser_view_mouse_keyboard_and_sync(monkeypatch, tmp_path, login_site):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(settings, "browser_cdp_url", "")
    monkeypatch.setattr(settings, "browser_novnc_url", "")
    monkeypatch.setattr(
        settings, "browser_executable_path", os.environ["VIEWER_TEST_BROWSER_PATH"]
    )
    monkeypatch.setattr(settings, "browser_login_headless", True)

    async def scenario():
        manager = SourceBrowser()
        try:
            session = await manager.start(1, {"bookSourceUrl": login_site})
            assert session["novncUrl"] == "" and session["mode"] == "webview"
            ua = await manager.session.page.evaluate("navigator.userAgent")
            assert "Chrome/" in ua and "HeadlessChrome" not in ua
            assert (
                await manager.session.page.evaluate("fetch('/ua').then(r => r.text())")
                == ua
            )
            assert (await manager.frame(1, session["id"])).startswith(b"\xff\xd8")
            with pytest.raises(BrowserError, match="无权"):
                await manager.frame(2, session["id"])
            with pytest.raises(BrowserError, match="无权"):
                await manager.input(
                    2, session["id"], {"type": "click", "x": 20, "y": 20}
                )
            with pytest.raises(BrowserError, match="不支持"):
                await manager.input(1, session["id"], {"type": "key", "key": "made-up"})
            await manager.input(1, session["id"], {"type": "down", "x": 20, "y": 20})
            await manager.input(1, session["id"], {"type": "up", "x": 20, "y": 20})
            assert (
                await manager.session.page.get_attribute("body", "data-logged-in")
                == "yes"
            )
            await manager.input(
                1, session["id"], {"type": "navigate", "url": login_site}
            )
            assert (await manager.sync(1, session["id"]))["cookieDomains"] == 1
            assert source_state.get_cookie(login_site) == "sid=authenticated"
            assert source_state.get_login_header_map(login_site)["User-Agent"] == ua
            assert manager.session is None
        finally:
            await manager.shutdown()

    asyncio.run(scenario())


@pytest.fixture
def login_site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            if self.path == "/ua":
                self.wfile.write(self.headers.get("User-Agent", "").encode())
                return
            self.wfile.write(
                b"<button id=\"login\" onclick=\"document.cookie='sid=authenticated; path=/'; document.body.dataset.loggedIn='yes'\">Login</button>"
            )

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<body>" + body + b"</body>")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_real_chromium_login_isolation_and_sync(monkeypatch, tmp_path, login_site):
    from playwright.async_api import async_playwright

    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.setattr(settings, "browser_cdp_url", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(settings, "browser_novnc_url", "http://127.0.0.1:6080/vnc.html")
    source = {"bookSourceUrl": login_site, "exploreUrl": "分类::/list"}

    async def scenario():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True,
                executable_path=os.environ["VIEWER_TEST_BROWSER_PATH"],
                args=[f"--remote-debugging-port={port}"],
            )
            manager = SourceBrowser()
            try:
                session = await manager.start(1, source)
                assert session["novncUrl"].endswith("vnc.html")
                assert (await manager.start(1, source))["id"] == session["id"]
                with pytest.raises(BrowserError, match="正在认证"):
                    await manager.start(2, source)
                page = manager.session.page
                await page.locator("#login").click()
                assert await page.get_attribute("body", "data-logged-in") == "yes"
                with pytest.raises(BrowserError, match="无权"):
                    await manager.close(2, session["id"])
                assert (await manager.sync(1, session["id"]))["ok"]
                assert source_state.get_cookie(login_site) == "sid=authenticated"
                assert manager.session is None
                second = await manager.start(2, {"bookSourceUrl": login_site + "other"})
                # Incognito contexts keep localStorage isolated.
                assert await manager.session.page.evaluate("localStorage.length") == 0
                await manager.close(2, second["id"])
            finally:
                await manager.shutdown()
                await browser.close()

    asyncio.run(scenario())


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_real_headless_webview_dom_cookies_and_post(monkeypatch, tmp_path, login_site):
    monkeypatch.setattr(
        settings, "browser_executable_path", os.environ["VIEWER_TEST_BROWSER_PATH"]
    )
    monkeypatch.setattr(settings, "browser_headless_cdp_url", "")
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    result = render_webview(
        login_site,
        html='<script>document.cookie="view=ready; path=/";document.title="Rendered";</script>',
        js="document.title",
    )
    assert result.body == "Rendered"
    assert source_state.get_cookie(login_site) == "view=ready"
    assert (
        render_webview(
            login_site, method="POST", body="posted=1", js="document.body.textContent"
        ).body
        == "posted=1"
    )
    ua = render_webview(login_site + "ua", js="navigator.userAgent").body
    assert "Chrome/" in ua and "HeadlessChrome" not in ua
    assert render_webview(login_site + "ua", js="document.body.textContent").body == ua
    assert (
        render_webview(
            login_site + "ua",
            headers={"User-Agent": "Source-Custom-UA"},
            js="navigator.userAgent",
        ).body
        == "Source-Custom-UA"
    )
