"""MD3 AnalyzeRule/AnalyzeUrl/BackstageWebView browser contracts.

Fixtures use local HTML and HTTP only; no source-specific branches or login.
"""

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core.config import settings
from app.legado_rule import source_state, web_book
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyze_url import AnalyzeUrl
from app.legado_rule.net import StrResponse
from app.services import source_browser


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch, tmp_path):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")


@pytest.mark.parametrize(
    "method,payload,expected",
    [
        ("get_string", '"rendered"', '"rendered"'),
        ("get_string_list", '["a","b"]', ["a", "b"]),
        ("get_element", '{"name":"one"}', {"name": "one"}),
        ("get_elements", '[{"name":"one"}]', [{"name": "one"}]),
        ("get_element", '"not an object"', None),
        ("get_elements", '"not a list"', []),
    ],
)
def test_webjs_executes_and_restores_md3_result_shapes(
    monkeypatch, method, payload, expected
):
    calls = []

    def render(url, **kwargs):
        calls.append((url, kwargs))
        return StrResponse(url, payload)

    monkeypatch.setattr(source_browser, "render_webview", render)
    rule = AnalyzeRule(
        source={"bookSourceUrl": "https://fixture.test"},
        base_url="https://fixture.test/page",
    )
    markup = "<html><body><b>Original</b></body></html>"
    rule.set_content(markup)
    assert getattr(rule, method)("@webjs:document.title") == expected
    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "https://fixture.test/page"
    assert kwargs["html"] == markup
    assert kwargs["result"] == json.dumps(markup, ensure_ascii=False)
    assert kwargs["rule_bridge"] is rule.bridge


def test_webjs_receives_previous_stage_but_keeps_original_dom(monkeypatch):
    calls = []

    def render(url, **kwargs):
        calls.append(kwargs)
        return StrResponse(url, "changed")

    monkeypatch.setattr(source_browser, "render_webview", render)
    rule = AnalyzeRule(base_url="https://fixture.test/page").set_content(
        "<b>A</b><b>B</b>"
    )
    assert rule.get_string_list('b@text@webjs:JSON.parse(result).join("-")') == [
        "changed"
    ]
    assert json.loads(calls[0]["result"]) == ["A", "B"]
    assert calls[0]["html"] == "<b>A</b><b>B</b>"


def test_url_webview_delay_is_milliseconds():
    for value, expected in [(250, 250), (-50, 0), ("125", 125)]:
        request = AnalyzeUrl(
            "https://fixture.test,"
            + json.dumps({"webView": True, "webViewDelayTime": value})
        )
        assert request.spec().web_view_delay_time == expected


@pytest.mark.parametrize(
    "url_js,expected_js", [(None, "document.title"), ("'url option'", "'url option'")]
)
def test_content_browser_rules_and_url_precedence(monkeypatch, url_js, expected_js):
    calls = []

    def render(url, **kwargs):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        calls.append(kwargs)
        return StrResponse(url, "chapter body")

    monkeypatch.setattr(source_browser, "render_webview", render)
    options = {"webView": True, "webViewDelayTime": 150}
    if url_js:
        options["webJs"] = url_js
    source = {
        "bookSourceUrl": "https://fixture.test",
        "ruleContent": {
            "content": "@js:result",
            "webJs": "document.title",
            "sourceRegex": ".*\\.mp3",
        },
    }
    chapter = {"url": "https://fixture.test/chapter," + json.dumps(options)}
    assert asyncio.run(web_book.get_content(source, {}, chapter)) == "chapter body"
    assert calls[0]["js"] == expected_js
    assert calls[0]["source_regex"] == ".*\\.mp3"
    assert calls[0]["delay_time"] == 150


def test_content_webjs_does_not_force_http_source_into_browser(monkeypatch):
    async def fetch(url, **kwargs):
        return StrResponse(url, "plain body")

    monkeypatch.setattr(web_book, "fetch", fetch)

    def forbid(*args, **kwargs):
        pytest.fail(
            "MD3 only applies content webJs/sourceRegex when URL enables WebView"
        )

    monkeypatch.setattr(source_browser, "render_webview", forbid)
    source = {
        "ruleContent": {
            "content": "@js:result",
            "webJs": "document.title",
            "sourceRegex": ".*",
        }
    }
    assert (
        asyncio.run(
            web_book.get_content(source, {}, {"url": "https://fixture.test/chapter"})
        )
        == "plain body"
    )


def test_java_browser_overloads_preserve_source_headers(monkeypatch):
    calls = []

    def render(url, **kwargs):
        calls.append((url, kwargs))
        return StrResponse(url, "matched")

    monkeypatch.setattr(source_browser, "render_webview", render)
    source = {
        "bookSourceUrl": "https://fixture.test",
        "header": json.dumps({"X-Source": "source"}),
    }
    source_state.put_login_header(
        source["bookSourceUrl"], json.dumps({"X-Login": "login"})
    )
    rule = AnalyzeRule(source=source, base_url="https://fixture.test/page")
    assert rule.eval_js('java.webView(null, null, "document.title", true)') == "matched"
    assert (
        rule.eval_js('java.webViewGetSource(null, null, null, ".*mp3", true, 250)')
        == "matched"
    )
    assert (
        rule.eval_js(
            'java.webViewGetOverrideUrl(null, null, null, ".*next", false, 100)'
        )
        == "matched"
    )
    assert all(url == "https://fixture.test/page" for url, _ in calls)
    assert all(
        kwargs["headers"]["X-Source"] == "source"
        and kwargs["headers"]["X-Login"] == "login"
        for _, kwargs in calls
    )
    assert calls[1][1]["source_regex"] == ".*mp3" and calls[1][1]["delay_time"] == 250
    assert calls[2][1]["override_url_regex"] == ".*next"


@pytest.fixture
def browser_site():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = b"<html><head><title>Fixture</title></head><body><b>A</b><b>B</b></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


@pytest.fixture
def real_browser(monkeypatch):
    executable = os.environ.get("VIEWER_TEST_BROWSER_PATH")
    if not executable:
        pytest.skip("opt-in local Chromium")
    monkeypatch.setattr(settings, "browser_executable_path", executable)
    monkeypatch.setattr(settings, "browser_headless_cdp_url", "")
    monkeypatch.setattr(settings, "browser_render_timeout", 5)
    monkeypatch.setattr(settings, "browser_login_headless", False)


def test_real_webjs_dom_result_and_synchronous_source_java_bridge(
    real_browser, browser_site
):
    source = {"bookSourceUrl": browser_site, "bookSourceName": "Fixture"}
    rule = AnalyzeRule(source=source, base_url=browser_site).set_content(
        "<html><body><b>Local</b><b>DOM</b></body></html>"
    )
    code = (
        'source.put("seen", java.getString("b@text"));'
        'JSON.stringify({name:document.querySelector("b").textContent, '
        'previous:JSON.parse(result), saved:source.get("seen"), tag:source.tag})'
    )
    got = rule.get_element("@webjs:" + code)
    assert got == {
        "name": "Local",
        "previous": rule.content,
        "saved": "Local\nDOM",
        "tag": "Fixture",
    }
    assert source_state.get_source_data(browser_site, "seen") == "Local\nDOM"


def test_real_sniffer_full_match_async_resource_and_first_match(
    real_browser, browser_site
):
    html = '<html><body><script>setTimeout(()=>fetch("/noise-track.mp3.backup"),10)</script></body></html>'
    js = 'setTimeout(()=>{fetch("/track.mp3?token=1");fetch("/track.mp3?token=2")}, 50); "ignored"'
    result = source_browser.render_webview(
        browser_site,
        html=html,
        js=js,
        source_regex=browser_site + r"/track\.mp3\?token=\d",
        cookie_jar=False,
    )
    assert result.body == browser_site + "/track.mp3?token=1"
    assert result.url == browser_site


def test_real_sniffer_redirect_url_is_captured_before_navigation(
    real_browser, browser_site
):
    result = source_browser.render_webview(
        browser_site,
        html="<html><body></body></html>",
        js='location.href="/next?token=1"',
        override_url_regex=browser_site + r"/next\?token=1",
        cookie_jar=False,
    )
    assert result.body == browser_site + "/next?token=1"


def test_real_webview_retries_null_without_reloading(real_browser, browser_site):
    response = source_browser.render_webview(
        browser_site,
        html="<html><body><script>window.calls=0</script></body></html>",
        # Force the first evaluation to return null, independent of browser startup
        # time. Reloading the page would reset calls and never produce late:2.
        js='window.calls++; window.calls === 1 ? null : "late:"+window.calls',
        cookie_jar=False,
    )
    assert response.body == "late:2"


def test_real_sniffer_timeout_is_explicit(real_browser, browser_site, monkeypatch):
    monkeypatch.setattr(settings, "browser_render_timeout", 1.5)
    with pytest.raises(source_browser.BrowserError, match="超时"):
        source_browser.render_webview(
            browser_site, source_regex=r".*/never\.mp3", cookie_jar=False
        )


def test_real_cpu_bound_script_times_out_and_next_call_still_works(
    real_browser, browser_site, monkeypatch
):
    monkeypatch.setattr(settings, "browser_render_timeout", 1.5)
    with pytest.raises(source_browser.BrowserError, match="超时") as error:
        source_browser.render_webview(
            browser_site, js="while(true){}", cookie_jar=False
        )
    assert error.value.status == 504
    assert (
        source_browser.render_webview(
            browser_site, js="document.title", cookie_jar=False
        ).body
        == "Fixture"
    )


def test_invalid_sniffer_regex_fails_before_browser_launch():
    with pytest.raises(source_browser.BrowserError, match="正则无效"):
        source_browser.render_webview("https://fixture.test", source_regex="[")


def test_binary_url_option_precedes_webview_and_body_js(monkeypatch):
    async def fetch(url, **kwargs):
        assert kwargs["resp_type"] == "bin"
        return StrResponse(url, "ff00")

    monkeypatch.setattr(web_book, "fetch", fetch)

    def forbid(*args, **kwargs):
        pytest.fail("Binary URL requests must use HTTP bytes, not WebView")

    monkeypatch.setattr(source_browser, "render_webview", forbid)
    request = AnalyzeUrl(
        "https://fixture.test/data,"
        + json.dumps(
            {
                "webView": True,
                "type": "bin",
                "bodyJs": 'throw new Error("must not execute")',
            }
        )
    )
    assert asyncio.run(web_book.fetch_str(request)).body == "ff00"


def test_async_rss_url_list_and_content_webjs_use_rule_workers(monkeypatch):
    from app.legado_rule import rss_source
    from app.plugins.rss import parser
    from app.plugins.webview.service import service

    calls = []

    def render(url, **kwargs):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        calls.append(kwargs["js"])
        if kwargs["js"] == "articleList":
            return StrResponse(url, '[{"title":"Article","link":"/article"}]')
        return StrResponse(url, "<p>Body</p><script>unsafe()</script>")

    async def fetch(request):
        return StrResponse(request.url, "<html><body>Fixture</body></html>")

    monkeypatch.setattr(source_browser, "render_webview", render)
    # Plain java.webView now uses the plugin worker; @webjs keeps the MD3 bridge.
    monkeypatch.setattr(
        service,
        "render_sync",
        lambda spec, *args, **kwargs: render(spec.url, js=spec.web_js or ""),
    )
    monkeypatch.setattr(rss_source, "fetch_str", fetch)
    monkeypatch.setattr(parser, "fetch_str", fetch)
    source = {
        "sourceUrl": "https://fixture.test",
        "ruleArticles": "@webjs:articleList",
        "ruleTitle": "title",
        "ruleLink": "link",
        "ruleContent": "@webjs:articleBody",
    }

    async def run():
        rows, _ = await rss_source.fetch_articles(
            source,
            "Articles",
            '@js:java.webView(null,"https://fixture.test",null);"https://fixture.test/list"',
        )
        assert rows[0]["title"] == "Article"
        assert (
            await rss_source.fetch_content_raw(source, rows[0])
            == "<p>Body</p><script>unsafe()</script>"
        )
        assert await parser.fetch_article_content(source, rows[0]) == "<p>Body</p>"

    asyncio.run(run())
    assert calls == ["", "articleList", "articleBody", "articleBody"]


def test_async_media_structured_rules_use_browser_workers(monkeypatch):
    from app.legado_rule import web_book
    from app.plugins.media.adapters.book import BookMediaAdapter
    from app.plugins.media.adapters.rss import RssMediaAdapter

    def render(url, **kwargs):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        if kwargs["js"] == "imageRows":
            return StrResponse(url, '[{"url":"https://fixture.test/image.jpg"}]')
        return StrResponse(
            url, '[{"url":"https://fixture.test/stream.mp3","title":"Track"}]'
        )

    async def fetch(request):
        return StrResponse(request.url, "<html><body>Fixture</body></html>")

    monkeypatch.setattr(source_browser, "render_webview", render)
    monkeypatch.setattr(web_book, "fetch_str", fetch)
    rss = RssMediaAdapter({"sourceUrl": "https://fixture.test", "mediaKind": "audio"})

    async def run():
        async def fetch_body(url):
            return "<html><body>Fixture</body></html>"

        monkeypatch.setattr(rss, "_fetch", fetch_body)
        units = await rss._structured_units(
            {"list": "@webjs:streamRows", "url": "url", "title": "title"},
            {"item_url": "https://fixture.test/item"},
        )
        assert units[0].title == "Track"
        media = await rss._resolve_structured_content(
            {"streamList": "@webjs:streamRows", "streamUrl": "url"},
            {},
            {"url": "https://fixture.test/item"},
        )
        assert media.streams[0]["url"] == "https://fixture.test/stream.mp3"
        book = BookMediaAdapter(
            {"bookSourceUrl": "https://fixture.test", "mediaKind": "comic"}
        )
        images = await book._resolve_comic(
            {},
            {"url": "https://fixture.test/item"},
            {"imageList": "@webjs:imageRows", "imageUrl": "url"},
        )
        assert images.images[0]["url"] == "https://fixture.test/image.jpg"

    asyncio.run(run())
