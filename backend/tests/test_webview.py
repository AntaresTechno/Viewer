"""WebView routing, permissions and optional real Chromium integration.

Set VIEWER_TEST_WEBVIEW=1 after installing Chromium to run the local-page test.
It does not contact third-party websites or solve real captchas.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import types
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.legado_rule import source_state, web_book
from app.legado_rule.analyze_url import AnalyzeUrl, RequestSpec
from app.legado_rule.js_bridge import JavaBridge
from app.legado_rule.net import StrResponse
from app.plugins import registry
from app.plugins.webview import service as service_module
from app.plugins.webview.service import (
    Session,
    WebViewError,
    WebViewService,
    validate_url,
)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "source_state.json")
    registry.set_disabled_plugins(set())
    yield
    registry.set_disabled_plugins(set())


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/secret",
        "javascript:alert(1)",
        "data:text/html,x",
        "https://user:pass@example.com",
        "http://[",
        "",
    ],
)
def test_invalid_urls(url):
    with pytest.raises(WebViewError):
        validate_url(url)


def test_plugin_discovery_and_profile_containment(tmp_path):
    info = registry.discover_plugins(force=True)["webview"]
    assert info.kind == "plugin" and info.ui is not None
    service = WebViewService(tmp_path)
    assert service._profile_path("../../secret").parent == tmp_path
    assert service._loop is None


def test_async_and_sync_rule_dispatch(monkeypatch):
    calls = []

    class Fake:
        async def render(self, spec):
            calls.append(spec)
            return StrResponse(spec.url, "rendered")

        def render_sync(self, spec, timeout=None, html=None):
            calls.append(spec)
            return StrResponse(spec.url, html or "rendered")

    monkeypatch.setattr(service_module, "service", Fake())
    source = {"bookSourceUrl": "https://example.com"}
    rule = 'https://example.com/chapter,{"webView":true,"webJs":"document.title"}'

    async def scenario():
        response = await web_book.fetch_str(AnalyzeUrl(rule, source=source))
        assert response.body == "rendered" and response.error is None

    asyncio.run(scenario())
    bridge = JavaBridge(owner=None, base_url=source["bookSourceUrl"], source=source)
    assert bridge.ajax(rule) == "rendered"
    assert (
        bridge.webView("<h1>provided</h1>", source["bookSourceUrl"], "document.title")
        == "<h1>provided</h1>"
    )
    assert len(calls) == 3 and all(s.web_view for s in calls)
    assert calls[0].web_js == "document.title"


def test_disabled_webview_does_not_fetch_http(monkeypatch):
    registry.set_disabled_plugins({"webview"})

    async def forbidden(*args, **kwargs):
        pytest.fail("a webView request must not fall back to raw HTTP")

    monkeypatch.setattr(web_book, "fetch", forbidden)
    rule = 'https://example.com,{"webView":true}'
    response = asyncio.run(web_book.fetch_str(AnalyzeUrl(rule)))
    assert response.status == 0 and "WebView" in response.error
    assert JavaBridge(owner=None).ajax(rule) == ""


def test_session_ownership(tmp_path):
    service = WebViewService(tmp_path)
    service._sessions["private"] = Session(7, "source", None, None)
    assert service._session("private", 7).owner == 7
    for sid, owner in [("private", 8), ("missing", 7)]:
        with pytest.raises(WebViewError) as error:
            service._session(sid, owner)
        assert error.value.status == 404


def test_disabling_plugin_closes_browser(monkeypatch):
    from fastapi import FastAPI

    from app.core.deps import get_current_user
    from app.plugins.plugins_admin.plugin import create_router

    stopped = []

    async def toggle(name, enabled):
        assert name == "webview" and not enabled

    async def shutdown():
        stopped.append(True)

    async def admin():
        return types.SimpleNamespace(id=7, is_superuser=True), []

    monkeypatch.setattr(registry, "toggle_plugin", toggle)
    monkeypatch.setattr(service_module.service, "shutdown", shutdown)
    app = FastAPI()
    app.include_router(create_router(None), prefix="/api/plugins")
    app.dependency_overrides[get_current_user] = admin

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/plugins/webview/toggle", json={"enabled": False}
            )
            assert response.status_code == 200

    asyncio.run(scenario())
    assert stopped == [True] and not registry.plugin_enabled("webview")


@pytest.fixture
def api_env(monkeypatch):
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    from app.core import db as core_db
    from app.core import deps
    from app.models import Base, BookSourceRow
    from app.plugins.webview.plugin import create_router

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    permissions = ["webview.use", "legado.login"]

    async def get_db():
        async with factory() as db:
            yield db

    async def user():
        return types.SimpleNamespace(id=7, is_superuser=False), permissions

    calls = []

    async def fake_open(owner, spec):
        calls.append((owner, spec))
        return {"id": "test-session", "width": 1000, "height": 720, "url": spec.url}

    monkeypatch.setattr(service_module.service, "_open", fake_open)

    async def fake_call(coro):
        return await coro

    monkeypatch.setattr(service_module.service, "call", fake_call)
    app = FastAPI()
    app.include_router(create_router(None), prefix="/api/webview")
    app.dependency_overrides[core_db.get_db] = get_db
    app.dependency_overrides[deps.get_current_user] = user

    async def seed():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as db:
            db.add(
                BookSourceRow(
                    source_url="https://example.com",
                    source_name="test",
                    enabled=True,
                    raw_json=json.dumps(
                        {
                            "bookSourceUrl": "https://example.com",
                            "loginUrl": "https://example.com/login",
                        }
                    ),
                )
            )
            await db.commit()

    asyncio.run(seed())
    yield app, permissions, calls
    asyncio.run(engine.dispose())


def test_api_permissions_inputs_and_disabled_state(api_env):
    app, permissions, calls = api_env

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            body = {"source_url": "https://example.com"}
            response = await client.post("/api/webview/sessions", json=body)
            assert response.status_code == 200
            assert calls[0][1].url == "https://example.com/login"
            assert calls[0][0] == 7
            permissions.remove("webview.use")
            assert (
                await client.post("/api/webview/sessions", json=body)
            ).status_code == 403
            permissions.append("webview.use")
            permissions.remove("legado.login")
            assert (
                await client.post("/api/webview/sessions", json=body)
            ).status_code == 403
            permissions.append("legado.login")
            assert (
                await client.post(
                    "/api/webview/sessions", json={**body, "url": "file:///secret"}
                )
            ).status_code == 400
            assert (
                await client.post(
                    "/api/webview/sessions", json={"source_url": "missing"}
                )
            ).status_code == 404
            for payload in [
                {"type": "key"},
                {"type": "key", "key": "F12"},
                {"type": "down", "x": 1001},
            ]:
                assert (
                    await client.post(
                        "/api/webview/sessions/private/input", json=payload
                    )
                ).status_code == 422
            registry.set_disabled_plugins({"webview"})
            assert (
                await client.post("/api/webview/sessions", json=body)
            ).status_code == 503

    asyncio.run(scenario())


@pytest.mark.skipif(
    os.getenv("VIEWER_TEST_WEBVIEW") != "1", reason="opt-in real Chromium test"
)
def test_real_browser_login_render_post_and_cookie_isolation(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            body = (
                "<title>Local login</title><input id='token' style='position:absolute;left:10px;top:10px;width:200px'>"
                "<button style='position:absolute;left:10px;top:60px' onclick=\"document.cookie='session='+document.querySelector('#token').value;localStorage.setItem('login','saved')\">Login</button>"
                "<div id='dynamic'></div><script>setTimeout(()=>document.querySelector('#dynamic').textContent='rendered',50)</script>"
            )
            self.wfile.write(body.encode())

        def do_POST(self):
            content = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<body>" + content + b"</body>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    service = WebViewService(tmp_path / "browser")
    spec = RequestSpec(url, source_key=url, cookie_jar=True, web_view=True)

    async def scenario():
        response = await service.render(spec)
        assert response.error is None, response.error
        assert "rendered" in response.body
        opened = await service.call(service._open(7, spec))
        sid = opened["id"]
        frame = await service.call(service._frame(sid, 7))
        assert frame["image"].startswith("data:image/jpeg;base64,")
        with pytest.raises(WebViewError):
            await service.call(service._frame(sid, 8))
        assert (await service.render(spec)).error  # no racing a login session
        for event in [
            {"type": "down", "x": 50, "y": 20},
            {"type": "up", "x": 50, "y": 20},
            {"type": "text", "text": "local-test"},
            {"type": "down", "x": 30, "y": 70},
            {"type": "up", "x": 30, "y": 70},
        ]:
            await service.call(service._input(sid, 7, event))
        await service.call(service._close(sid, 7))
        assert "session=local-test" in source_state.get_cookie(url)
        js = "document.cookie + '|' + localStorage.getItem('login')"
        response = await service.render(replace(spec, web_js=js))
        assert response.body == "session=local-test|saved", response.error
        response = await service.render(
            replace(spec, web_js="Promise.resolve('awaited')")
        )
        assert (
            response.body == "{}"
        )  # Android evaluateJavascript does not await Promises.
        response = await service.render(
            replace(
                spec,
                web_js="window.attempts=(window.attempts||0)+1;window.attempts===1?null:window.attempts",
            )
        )
        assert response.body == "2", (
            response.error
        )  # retry without document reload/HTML fallback
        response = await service.render(
            replace(spec, cookie_jar=False, web_js="document.cookie")
        )
        assert response.body == ""
        response = await service.render(
            replace(
                spec,
                method="POST",
                body="posted=yes",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        )
        assert "posted=yes" in response.body and response.status == 200, response.error
        await service.reset(url)
        assert not service._profile_path(url).exists()

    try:
        asyncio.run(scenario())
        # Same worker accepts calls outside an asyncio event loop as used by java.ajax.
        assert (
            service.render_sync(replace(spec, web_js="document.title")).body
            == "Local login"
        )
    finally:
        asyncio.run(service.shutdown())
        server.shutdown()
        server.server_close()
        server_thread.join(5)
    assert service._loop is None
