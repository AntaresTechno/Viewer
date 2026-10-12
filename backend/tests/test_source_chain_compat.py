"""Cross-source regressions for the JS boundary and the complete book pipeline."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app.legado_rule import source_state, web_book
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyze_url import AnalyzeUrl
from app.legado_rule.js_bridge import JavaBridge, JsEvaluator, RuleJSError
from app.legado_rule.net import StrResponse

pytest.importorskip("quickjs")


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch, tmp_path):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "guest.json")


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_base", [None, "https://override.test/dir/toc.html"])
async def test_relative_chapter_uses_its_toc_origin_and_preserves_options(
    monkeypatch, explicit_base
):
    requests = []

    async def fetch(request):
        spec = request.spec()
        requests.append(spec)
        return StrResponse(spec.url, "<p>chapter body</p>", 200, {})

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    chapter = {
        "url": "chapter.html," + json.dumps({"headers": {"X-Chapter": "token"}}),
        "baseUrl": "https://toc.test/books/1/toc.html",
        "title": "one",
        "index": 0,
    }
    source = {
        "bookSourceUrl": "https://unrelated.test",
        "ruleContent": {"content": "p@text"},
    }
    assert (
        await web_book.get_content(source, {}, chapter, base_url=explicit_base)
        == "chapter body"
    )
    expected = (
        "https://override.test/dir/chapter.html"
        if explicit_base
        else "https://toc.test/books/1/chapter.html"
    )
    assert requests[0].url == expected
    assert requests[0].headers["X-Chapter"] == "token"


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1, 2])
@pytest.mark.parametrize("parallel", [False, True])
async def test_toc_and_content_pagination_obey_configured_page_limit(
    monkeypatch, limit, parallel
):
    from types import SimpleNamespace

    monkeypatch.setattr(
        web_book,
        "_settings",
        lambda: SimpleNamespace(
            toc_page_limit=limit, content_page_limit=limit, parser_concurrency=2
        ),
    )
    requested = []

    async def fetch(request):
        url = request.url
        requested.append(url)
        page = int(url.rsplit("/", 1)[-1])
        next_pages = (
            range(1, 5)
            if parallel and page == 0
            else [page + 1]
            if not parallel
            else []
        )
        links = "".join(
            f'<a class="next" href="https://pages.test/{n}">next</a>'
            for n in next_pages
        )
        return StrResponse(
            url,
            f'<a class="chapter" href="https://pages.test/read/{page}">Chapter {page}</a><p>body {page}</p>'
            + links,
            200,
            {},
        )

    monkeypatch.setattr(web_book, "fetch_str", fetch)
    source = {
        "bookSourceUrl": "https://pages.test",
        "ruleToc": {
            "chapterList": ".chapter",
            "chapterName": "text",
            "chapterUrl": "href",
            "nextTocUrl": ".next@href",
        },
        "ruleContent": {"content": "p@text", "nextContentUrl": ".next@href"},
    }
    chapters = await web_book.get_toc(source, {}, "https://pages.test/0")
    assert len(chapters) == limit + 1
    assert len(requested) == limit + 1
    requested.clear()
    body = await web_book.get_content(source, {}, {"url": "https://pages.test/0"})
    assert len(requested) == limit + 1
    assert all(f"body {n}" in body for n in range(limit + 1))


def test_source_bean_properties_work_in_jslib_and_stay_source_local():
    for key, tag in [("https://alpha.test", "Alpha"), ("https://beta.test", "Beta")]:
        source = {
            "bookSourceUrl": key,
            "bookSourceName": tag,
            "jsLib": "var endpoint=source.key; function home(){return endpoint;}",
            "key": "unrelated-raw-field",
        }
        ar = AnalyzeRule(source=source)
        assert json.loads(
            ar.eval_js("JSON.stringify([source.key,source.getKey(),source.tag,home()])")
        ) == [key, key, tag, key]


@pytest.mark.parametrize(
    "markup,expected",
    [
        ('<a href="/a">A</a><a href="/b">B</a>', ["A:/a", "B:/b"]),
        ("<p>No matches</p>", []),
    ],
)
def test_css_collection_retains_jsoup_methods_even_when_empty(markup, expected):
    ar = AnalyzeRule()
    ar.set_content(markup)
    result = ar.get_elements(
        'a<js>result.toArray().map(function(el){return el.text()+":"+el.attr("href");})</js>'
    )
    assert result == expected
    ar.set_content('<a href="/new">New</a>')
    assert ar.get_elements(
        "a<js>result.toArray().map(function(el){return el.text();})</js>"
    ) == ["New"]


def test_jsoup_collection_iteration_and_chained_select_only_visit_elements():
    ar = AnalyzeRule()
    ar.set_content(
        '<div class="group"><p><a href="/1">one</a></p></div>'
        '<div class="group"><p><a href="/2">two</a></p></div>'
    )
    assert ar.eval_js(
        'var list=java.getElements("a"), links=[];'
        'for(var i in list) links.push(list[i].attr("href")); links'
    ) == ["/1", "/2"]
    assert ar.eval_js(
        'java.getElements(".group").select("p").select("a").eachText()'
    ) == ["one", "two"]
    assert ar.eval_js('java.getElements(".missing").select("a").size()') == 0


def test_json_arrays_keep_their_native_array_shape():
    ar = AnalyzeRule()
    ar.set_content({"items": [{"value": 1}, {"value": 2}]})
    assert ar.get_elements(
        "$.items[*]<js>Array.isArray(result)?result.map(function(x){return x.value;}):[]</js>"
    ) == [1, 2]


@pytest.mark.parametrize("library", ["", 'function helper(){return "ok";}'])
def test_url_js_updates_request_url_and_headers_with_or_without_jslib(library):
    code = "var h=java.headerMap;java.headerMap.put('X-Shared','new');h.put('X-Token',source.key);h.remove('X-Remove');java.url=java.url+'/done';java.url"
    source = {
        "bookSourceUrl": "https://one.test",
        "jsLib": library,
        "header": json.dumps({"X-Remove": "remove", "X-Keep": "keep"}),
    }
    request = AnalyzeUrl(
        "https://one.test/start," + json.dumps({"js": code}), source=source
    )
    assert request.spec().url == "https://one.test/start/done"
    assert request.spec().headers["X-Token"] == "https://one.test"
    assert request.spec().headers["X-Keep"] == "keep"
    assert "X-Remove" not in request.spec().headers
    assert request._eval("java.headerMap.get('X-Shared')") == "new"
    other = AnalyzeUrl(
        "https://two.test/start", source={"bookSourceUrl": "https://two.test"}
    )
    assert "X-Token" not in other.spec().headers


@pytest.mark.parametrize("library", ["", 'function helper(){return "ok";}'])
def test_failed_url_scripts_are_executed_once(library):
    book = {}
    code = "java.put('calls',String(Number(java.get('calls')||'0')+1));throw Error('single-run')"
    with pytest.raises(RuleJSError, match="single-run"):
        AnalyzeUrl(
            "https://test.invalid/," + json.dumps({"js": code}),
            source={"bookSourceUrl": "https://test.invalid", "jsLib": library},
            rule_data=book,
        )
    assert json.loads(book["variableMap"])["calls"] == "1"


@pytest.mark.parametrize("library", ["", 'function helper(){return "ok";}'])
def test_url_get_supports_both_variables_and_http_response_overloads(
    monkeypatch, library
):
    from app.legado_rule import net

    calls = []

    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        return StrResponse(url, "body", 302, {"location": "/final"})

    monkeypatch.setattr(net, "fetch_sync_ex", fetch)
    code = (
        "java.put('local','yes');var r=java.get(source.key+'/lookup',{'X-Token':'request'});"
        "if(java.get('local')!=='yes'||r.code()!==302)throw Error('bad overload');"
        "source.key+String(r.headers('Location'))"
    )
    request = AnalyzeUrl(
        "@js:" + code,
        source={"bookSourceUrl": "https://overloads.test", "jsLib": library},
        rule_data={},
    )
    assert request.url == "https://overloads.test/final"
    assert calls[0][0] == "https://overloads.test/lookup"
    assert calls[0][1]["headers"] == {"X-Token": "request"}
    assert calls[0][1]["follow_redirects"] is False


def test_legado_uri_encoder_supports_charset_and_form_reserved_characters():
    ev = JsEvaluator({})
    assert ev.eval("java.encodeURI('中 文&x=+~')") == "%E4%B8%AD+%E6%96%87%26x%3D%2B%7E"
    assert ev.eval("java.encodeURI('中文', 'GBK')") == "%D6%D0%CE%C4"
    assert ev.eval("java.encodeURI('中文','not-a-charset')") == ""
    assert JavaBridge().encodeURI(False) == "false"


def test_empty_search_does_not_require_a_json_detail_page():
    source = {
        "bookSourceUrl": "https://test.invalid",
        "ruleBookInfo": {"name": "$.name"},
    }
    assert (
        web_book._parse_book_list(
            source,
            {"bookList": "a<js>result.toArray()</js>", "name": "name"},
            "https://test.invalid/search",
            "<p>No matches</p>",
            is_search=True,
        )
        == []
    )


@pytest.fixture()
def chain_server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            requests.append(
                (path, self.headers.get("X-Source"), self.headers.get("X-Chapter"))
            )
            namespace, page = path.strip("/").split("/", 1)
            if page == "search":
                body = (
                    f'<li class="entry" data-url="/{namespace}/detail">Chain Book</li>'
                )
            elif page == "detail":
                body = f'<h1>Chain Book</h1><a class="toc" href="/{namespace}/toc">目录</a>'
            elif page == "toc":
                body = "".join(
                    f'<a class="chapter" href="/{namespace}/chapter/{i}" data-token="{namespace}-{i}">Chapter {i}</a>'
                    for i in (1, 2)
                )
            else:
                index = page.rsplit("/", 1)[1]
                if self.headers.get("X-Chapter") != f"{namespace}-{index}":
                    self.send_response(403)
                    self.end_headers()
                    return
                body = (
                    '<div id="body">'
                    + (f"{namespace} chapter {index} readable. " * 30)
                    + "</div>"
                )
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", requests
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


def test_search_detail_toc_two_chapters_preserve_context_without_source_switches(
    chain_server,
):
    base, requests = chain_server

    async def run():
        for namespace in ["alpha", "beta"]:
            header_js = (
                "java.headerMap.put('X-Chapter',java.get('chapter-secret'));java.url"
            )
            source = {
                "bookSourceUrl": f"{base}/{namespace}",
                "bookSourceName": namespace,
                "searchUrl": f"{base}/{namespace}/search,"
                + json.dumps(
                    {"js": "java.headerMap.put('X-Source',source.key);java.url"}
                ),
                "ruleSearch": {
                    "bookList": 'li.entry<js>result.toArray().map(function(el){return {name:el.text(),bookUrl:el.attr("data-url")};})</js>',
                    "name": "name",
                    "bookUrl": "bookUrl",
                },
                "ruleBookInfo": {"name": "h1@text", "tocUrl": "a.toc@href"},
                "ruleToc": {
                    "chapterList": "a.chapter",
                    "chapterName": "text",
                    "chapterUrl": '@js:chapter.putVariable("chapter-secret",result.attr("data-token"));result.attr("href")',
                },
                "ruleContent": {"content": "#body@text"},
            }
            books = await web_book.search_book(source, "Chain Book")
            assert len(books) == 1
            book = books[0]
            book.update(await web_book.book_info(source, book))
            chapters = await web_book.get_toc(source, book, book["tocUrl"])
            assert len(chapters) == 2
            bodies = []
            for chapter in chapters:
                chapter["url"] += "," + json.dumps({"js": header_js})
                bodies.append(await web_book.get_content(source, book, chapter))
            assert all(len(body) > 200 for body in bodies) and bodies[0] != bodies[1]
            assert all(namespace in body for body in bodies)

    asyncio.run(run())
    assert [(path, token) for path, _, token in requests if "/chapter/" in path] == [
        ("/alpha/chapter/1", "alpha-1"),
        ("/alpha/chapter/2", "alpha-2"),
        ("/beta/chapter/1", "beta-1"),
        ("/beta/chapter/2", "beta-2"),
    ]


def test_url_webview_and_body_js_execute_outside_the_event_loop(monkeypatch):
    from app.plugins.webview.service import service
    from app.services import source_browser

    calls = []

    def render(url, **kwargs):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        calls.append(url)
        return StrResponse(url, "rendered")

    monkeypatch.setattr(source_browser, "render_webview", render)
    monkeypatch.setattr(
        service, "render_sync", lambda spec, *args, **kwargs: render(spec.url)
    )

    async def fetch(request):
        return StrResponse(
            request.url, '<li class="entry"><b>Book</b><a href="/book">link</a></li>'
        )

    monkeypatch.setattr(
        web_book, "fetch", lambda *args, **kwargs: fetch(AnalyzeUrl(args[0]))
    )
    source = {
        "bookSourceUrl": "https://async.test",
        "searchUrl": '@js:java.webView(null,source.key,null);source.key+"/search"',
        "ruleSearch": {"bookList": "li.entry", "name": "b@text", "bookUrl": "a@href"},
    }
    assert len(asyncio.run(web_book.search_book(source, "Book"))) == 1
    request = AnalyzeUrl(
        "https://async.test/body,"
        + json.dumps({"bodyJs": "java.webView(null,java.url,null)"}),
        source=source,
    )
    assert asyncio.run(web_book.fetch_str(request)).body == "rendered"
    assert calls == ["https://async.test", "https://async.test/body"]


def test_real_headless_webview_can_run_in_async_search(monkeypatch, tmp_path):
    from playwright.async_api import BrowserType

    from app.core.config import settings
    from app.plugins.webview import service as service_module
    from app.plugins.webview.service import WebViewService
    from app.services import source_browser
    from app.services.chromium_runtime import snapshot_platform

    service = WebViewService(tmp_path / "webview")
    monkeypatch.setattr(service_module, "service", service)

    folder, _, binary = snapshot_platform()
    cache = Path(__file__).resolve().parents[1] / "data/chromium" / folder
    candidates = sorted(cache.glob(f"*/{binary}"), reverse=True)
    executable = (
        Path(settings.browser_executable_path)
        if settings.browser_executable_path
        else next(
            (
                path
                for path in candidates
                if (path.parents[len(Path(binary).parts) - 1] / ".complete").is_file()
            ),
            None,
        )
    )
    if executable is None or not executable.is_file():
        pytest.skip("Local Chromium is unavailable")
    monkeypatch.setattr(settings, "browser_executable_path", str(executable))
    monkeypatch.setattr(settings, "browser_headless_cdp_url", "")
    monkeypatch.setattr(settings, "browser_login_headless", False)
    launches = []
    real_launch = BrowserType.launch

    async def launch(self, *args, **kwargs):
        assert kwargs.get("headless") is True
        browser = await real_launch(self, *args, **kwargs)
        cdp = await browser.new_browser_cdp_session()
        try:
            launches.append(
                "HeadlessChrome/" in (await cdp.send("Browser.getVersion"))["userAgent"]
            )
        finally:
            await cdp.detach()
        return browser

    def forbid(*args, **kwargs):
        pytest.fail("Book rules must not use an interactive or existing browser")

    monkeypatch.setattr(BrowserType, "launch", launch)
    monkeypatch.setattr(BrowserType, "connect_over_cdp", forbid)
    monkeypatch.setattr(BrowserType, "launch_persistent_context", forbid)
    monkeypatch.setattr(source_browser.SourceBrowser, "start", forbid)
    source = {
        "bookSourceUrl": "http://127.0.0.1:9/headless-fixture",
        "ruleSearch": {"bookList": "li", "name": "b@text", "bookUrl": "a@href"},
    }
    html = '<html><body><h1></h1><script>document.querySelector("h1").textContent="Browser Book"</script></body></html>'
    source["searchUrl"] = (
        '@js:source.put("rendered",java.webView('
        + json.dumps(html)
        + ',source.key,"document.querySelector(\'h1\').textContent"));source.key+"/search"'
    )

    async def fetch(url, **kwargs):
        title = source_state.get_source_data(source["bookSourceUrl"], "rendered")
        return StrResponse(url, f'<li><b>{title}</b><a href="/book">link</a></li>')

    monkeypatch.setattr(web_book, "fetch", fetch)
    try:
        result = asyncio.run(web_book.search_book(source, "Browser Book"))
    finally:
        asyncio.run(service.shutdown())
    assert [book["name"] for book in result] == ["Browser Book"]
    assert launches == [True]
