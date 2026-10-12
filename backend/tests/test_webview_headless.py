"""WebView rule execution must never launch the human login browser."""

import os
import time
import types

import pytest

from app.core.config import settings
from app.legado_rule import source_state
from app.services import source_browser as browser_module


def test_webview_headless_does_not_follow_interactive_login_setting(monkeypatch):
    import playwright.sync_api

    contexts, launches = [], []

    class Page:
        url = "https://books.test/"

        def evaluate(self, js, argument=None):
            return "Chrome/Test" if js == "navigator.userAgent" else "rendered"

        def wait_for_timeout(self, milliseconds):
            time.sleep(milliseconds / 1000)

        def set_default_timeout(self, timeout):
            pass

        def goto(self, url, **kwargs):
            return types.SimpleNamespace(status=200)

    class Context:
        closed = False

        def new_page(self):
            return Page()

        def close(self):
            self.closed = True

    class Browser:
        closed = False

        def new_context(self, **kwargs):
            context = Context()
            contexts.append(context)
            return context

        def close(self):
            self.closed = True

    browser = Browser()

    class Chromium:
        def launch(self, **kwargs):
            launches.append(kwargs)
            return browser

        def connect_over_cdp(self, *args, **kwargs):
            pytest.fail("Must not connect to the human login browser")

    class Driver:
        def __enter__(self):
            return types.SimpleNamespace(chromium=Chromium())

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", Driver)
    monkeypatch.setattr(browser_module, "chromium_path", lambda: "fixture-chromium")
    monkeypatch.setattr(
        browser_module,
        "_evaluate_webview_script",
        lambda page, code, deadline: "rendered",
    )
    monkeypatch.setattr(settings, "browser_headless_cdp_url", "")
    monkeypatch.setattr(settings, "browser_cdp_url", "http://human-login.test")
    monkeypatch.setattr(settings, "browser_login_headless", False)
    response = browser_module.render_webview(
        "https://books.test/", js="document.title", cookie_jar=False
    )
    assert response.body == "rendered"
    assert launches == [{"headless": True, "executable_path": "fixture-chromium"}]
    assert browser.closed and all(context.closed for context in contexts)


@pytest.mark.skipif(
    not os.environ.get("VIEWER_TEST_BROWSER_PATH"), reason="opt-in real Chromium"
)
def test_rule_webview_launches_actual_headless_chromium(monkeypatch, tmp_path):
    from playwright.sync_api import BrowserType

    monkeypatch.setattr(
        settings, "browser_executable_path", os.environ["VIEWER_TEST_BROWSER_PATH"]
    )
    monkeypatch.setattr(settings, "browser_headless_cdp_url", "")
    monkeypatch.setattr(settings, "browser_login_headless", False)
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    launches = []
    real_launch = BrowserType.launch

    def launch(self, *args, **kwargs):
        assert kwargs.get("headless") is True
        browser = real_launch(self, *args, **kwargs)
        cdp = browser.new_browser_cdp_session()
        try:
            # Browser-level UA is unaffected by the rule context's normal UA.
            version = cdp.send("Browser.getVersion")
            launches.append("HeadlessChrome/" in version["userAgent"])
        finally:
            cdp.detach()
        return browser

    def forbid_login(*args, **kwargs):
        pytest.fail("WebView must not call the human login path")

    monkeypatch.setattr(BrowserType, "launch", launch)
    monkeypatch.setattr(browser_module.SourceBrowser, "start", forbid_login)
    response = browser_module.render_webview(
        "http://127.0.0.1:9/local-fixture",
        html='<html><body><script>document.body.textContent="headless-ok"</script></body></html>',
        js="document.body.textContent",
        cookie_jar=False,
    )
    assert response.status == 200 and response.body == "headless-ok"
    assert launches == [True]
