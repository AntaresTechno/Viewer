"""Human input resumes the original JS; no real site/captcha is automated."""

import asyncio
import base64
import os
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException

from app.core import deps
from app.core.config import settings
from app.legado_rule import browser_host, source_state
from app.legado_rule.exceptions import RuleError
from app.legado_rule.js_bridge import JavaBridge, JsEvaluator, RuleJSError
from app.plugins import registry
from app.plugins.webview import service as service_module
from app.plugins.webview.service import Verification, WebViewError, WebViewService
from app.services.legado_browser_host import ViewerBrowserHost
from app.services.rule_interaction import (
    Interaction,
    InteractionMiddleware,
    interaction,
    with_human_timeout,
)


def test_verification_bridge_preserves_input_and_port_arguments(monkeypatch):
    calls = []

    class Host:
        def request_verification_code(self, url, **kwargs):
            calls.append((url, kwargs))
            return " 甲A42 "

    monkeypatch.setattr(browser_host, "_host", Host())
    source = {"bookSourceUrl": "https://book.test"}
    evaluator = JsEvaluator(
        {"__bridge__": JavaBridge(source=source, base_url="https://book.test/page")}
    )
    assert (
        evaluator.eval(
            "var answer=java.getVerificationCode('/captcha'); answer + ':continued'"
        )
        == " 甲A42 :continued"
    )
    assert calls == [
        ("/captcha", {"source": source, "base_url": "https://book.test/page"})
    ]


def test_background_and_unauthorized_rules_never_open_chromium(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No browser should open without an authorized foreground request")

    monkeypatch.setattr(service_module.service, "submit", forbidden)
    host = ViewerBrowserHost()
    for scope in (
        None,
        Interaction("client"),
        Interaction("client", owner=7, permitted=False),
    ):
        token = interaction.set(scope)
        try:
            with pytest.raises(RuleError, match="前端操作"):
                host.request_verification_code(
                    "https://book.test/captcha", source={}, base_url=""
                )
        finally:
            interaction.reset(token)


def test_verification_ownership_empty_input_duplicate_and_cancel(tmp_path):
    async def scenario():
        service = WebViewService(tmp_path)
        scope = Interaction("client-one", owner=7, permitted=True)
        result = asyncio.get_running_loop().create_future()
        import time

        service._verifications["one"] = Verification(
            scope, "one", "Book", time.time() + 60, result
        )
        for owner, client in ((8, "client-one"), (7, "client-two")):
            with pytest.raises(WebViewError) as error:
                await service._settle_verification("one", owner, client, "42")
            assert error.value.status == 404
        with pytest.raises(WebViewError, match="非空"):
            await service._settle_verification("one", 7, "client-one", " ")
        assert not result.done()
        await service._settle_verification("one", 7, "client-one", " 42 ")
        assert result.result() == " 42 "
        with pytest.raises(WebViewError, match="结束"):
            await service._settle_verification("one", 7, "client-one", "replacement")
        result = asyncio.get_running_loop().create_future()
        service._verifications["one"].result = result
        await service._settle_verification("one", 7, "client-one", cancel=True)
        with pytest.raises(WebViewError, match="取消"):
            result.result()

    asyncio.run(scenario())


def test_search_budget_pauses_only_during_human_wait_and_cancels_operation():
    async def scenario():
        scope = Interaction("client", owner=7, permitted=True)
        token = interaction.set(scope)
        seen = []

        async def operation():
            child = interaction.get()
            seen.append(child)
            child.waiting.set()
            await asyncio.sleep(0.12)
            child.waiting.clear()
            return "continued"

        try:
            assert await with_human_timeout(operation(), 0.04) == "continued"
            assert seen[0].operation_closed.is_set() and not scope.closed.is_set()
            with pytest.raises(TimeoutError):
                await with_human_timeout(asyncio.sleep(0.15), 0.03)
        finally:
            interaction.reset(token)

    asyncio.run(scenario())


def test_disconnect_closes_scope_even_when_endpoint_is_waiting():
    async def scenario():
        messages = asyncio.Queue()
        await messages.put(
            {"type": "http.request", "body": b"payload", "more_body": False}
        )
        body_read = asyncio.Event()

        async def endpoint(scope, receive, send):
            state = interaction.get()
            assert (await receive())["body"] == b"payload"
            body_read.set()
            for _ in range(100):
                if state.closed.is_set():
                    return
                await asyncio.sleep(0.001)
            pytest.fail("Disconnect did not release the waiting operation")

        middleware = InteractionMiddleware(endpoint)
        task = asyncio.create_task(
            middleware(
                {
                    "type": "http",
                    "headers": [(b"x-viewer-interaction", b"client-1234567890")],
                },
                messages.get,
                None,
            )
        )
        await body_read.wait()
        await messages.put({"type": "http.disconnect"})
        await task
        assert interaction.get() is None

    asyncio.run(scenario())


@pytest.fixture
def captcha_site():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, dict(self.headers)))
            if self.path.startswith("/captcha"):
                body = b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="80"><text x="15" y="45" font-size="32">A42</text></svg>'
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Set-Cookie", "captcha-session=fixture; Path=/")
            else:
                body = (self.path + "|" + self.headers.get("Cookie", "")).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", requests
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_real_chromium_input_resumes_js_with_cookies_and_cleans_up(
    monkeypatch, tmp_path, captcha_site
):
    from app.plugins.webview.plugin import create_router
    from app.services import rule_interaction

    site, requests = captcha_site
    service = WebViewService(tmp_path / "profiles")
    monkeypatch.setattr(service_module, "service", service)
    monkeypatch.setattr(
        settings, "browser_executable_path", os.environ["VIEWER_TEST_BROWSER_PATH"]
    )
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(registry, "plugin_enabled", lambda name: True)
    perms = ["webview.use", "legado.login"]

    async def resolved(db, token):
        return types.SimpleNamespace(
            id=8 if token == "other" else 7, is_superuser=False
        ), perms

    monkeypatch.setattr(deps, "resolve_user", resolved)

    async def database():
        yield None

    app = FastAPI()
    app.add_middleware(InteractionMiddleware)
    app.dependency_overrides[deps.get_db] = database
    app.include_router(create_router(None), prefix="/api/webview")
    source = {
        "bookSourceUrl": site,
        "bookSourceName": "Local CAPTCHA",
        "header": '{"X-Captcha":"source-header"}',
    }

    def run():
        evaluator = JsEvaluator(
            {"__bridge__": JavaBridge(source=source, base_url=site)}
        )
        return evaluator.eval(
            "var a=java.getVerificationCode('/captcha');java.ajax('/continue?code='+encodeURIComponent(a))"
        )

    @app.get("/api/run")
    async def run_route(current=Depends(deps.get_current_user)):
        try:
            return {"result": await asyncio.to_thread(run)}
        except (RuleError, RuleJSError) as exc:
            raise HTTPException(400, str(exc)) from exc

    async def scenario():
        headers = {
            "Authorization": "Bearer owner",
            "X-Viewer-Interaction": "one-tab-1234567890",
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:

            async def prompt():
                for _ in range(100):
                    pending = (await client.get("/api/webview/verifications")).json()[
                        "items"
                    ]
                    if pending:
                        sid = pending[0]["id"]

                        async def ready(session_id=sid):
                            page = service._sessions[session_id].page
                            for _ in range(100):
                                if await page.evaluate(
                                    "typeof viewerSubmitCode === 'function' && !document.querySelector('#loading')"
                                ):
                                    return
                                await asyncio.sleep(0.05)
                            pytest.fail("Captcha page did not initialize")

                        await service.call(ready())
                        return sid
                    await asyncio.sleep(0.1)
                pytest.fail("No Chromium prompt")

            try:
                task = asyncio.create_task(client.get("/api/run"))
                sid = await prompt()
                assert not task.done()
                wrong_user = {**headers, "Authorization": "Bearer other"}
                assert (
                    await client.get("/api/webview/verifications", headers=wrong_user)
                ).json() == {"items": []}
                wrong_tab = {**headers, "X-Viewer-Interaction": "another-tab-1234567"}
                assert (
                    await client.post(
                        f"/api/webview/verifications/{sid}",
                        headers=wrong_tab,
                        json={"code": "bad"},
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        f"/api/webview/verifications/{sid}", json={"code": " "}
                    )
                ).status_code == 400
                frame = (await client.get(f"/api/webview/sessions/{sid}/frame")).json()
                assert base64.b64decode(frame["image"].split(",")[1]).startswith(
                    b"\xff\xd8"
                )
                # Return the image element, not a 1000x720 browser page.
                import io

                from PIL import Image

                with Image.open(
                    io.BytesIO(base64.b64decode(frame["image"].split(",")[1]))
                ) as captcha_frame:
                    assert captcha_frame.width < 500 and captcha_frame.height < 300
                # Use the same remote keyboard API as the UI, then submit the Chromium form.
                assert (
                    await client.post(
                        f"/api/webview/sessions/{sid}/input",
                        json={"type": "text", "text": "A42"},
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/webview/sessions/{sid}/input",
                        json={"type": "key", "key": "Enter"},
                    )
                ).status_code == 200
                response = await asyncio.wait_for(task, 10)
                assert (
                    response.status_code == 200
                    and response.json()["result"]
                    == "/continue?code=A42|captcha-session=fixture"
                )
                assert not service._sessions and not service._verifications
                images = [(p, h) for p, h in requests if p.startswith("/captcha")]
                assert len(images) == 1 and images[0][1]["X-Captcha"] == "source-header"
                # Cancellation must resume with an error, without a default/fake value.
                task = asyncio.create_task(client.get("/api/run"))
                sid = await prompt()
                assert (
                    await client.post(
                        f"/api/webview/verifications/{sid}", json={"cancel": True}
                    )
                ).status_code == 200
                response = await asyncio.wait_for(task, 10)
                assert (
                    response.status_code == 400 and "取消" in response.json()["detail"]
                )
                assert not service._sessions and not service._verifications
                monkeypatch.setattr(rule_interaction, "VERIFICATION_WAIT_SECONDS", 0.25)
                response = await client.get("/api/run")
                assert (
                    response.status_code == 400 and "超时" in response.json()["detail"]
                )
                assert not service._sessions and not service._verifications
                perms.remove("legado.login")
                response = await client.get("/api/run")
                assert (
                    response.status_code == 400
                    and "前端操作" in response.json()["detail"]
                )
                assert (
                    await client.get("/api/webview/verifications")
                ).status_code == 403
                assert not service._sessions
            finally:
                await service.shutdown()

    asyncio.run(scenario())
