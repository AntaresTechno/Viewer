"""Regression tests: source jsLib injection + search detail-page fallback.

Mirrors legado's SharedJsScope (BaseSource.getShareScope used by
AnalyzeRule.evalJS / AnalyzeUrl.evalJS) and BookList.analyzeBookList's
bookUrlPattern redirect handling.
"""

from __future__ import annotations

import json

import pytest

from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyze_url import AnalyzeUrl
from app.legado_rule.web_book import _parse_book_list

pytest.importorskip("quickjs", reason="需要 QuickJS")


SOURCE_WITH_JSLIB = {
    "bookSourceUrl": "https://www.example.com/",
    "jsLib": (
        "function cover(href) {"
        "  var m = String(href).match(/\\/(\\d+)\\/?$/);"
        "  if (!m) return '';"
        "  return 'https://img.example.com/' + m[1] + '.jpg';"
        "}"
        "function shout(s) { return String(s).toUpperCase(); }"
    ),
}

LIST_HTML = """
<html><body>
<div class="bookbox">
  <h4 class="bookname"><a href="/books/100/">没钱修什么仙？</a></h4>
</div>
<div class="bookbox">
  <h4 class="bookname"><a href="/books/200/">凡人修仙传</a></h4>
</div>
</body></html>
"""

INFO_HTML = """
<html><head>
<title>没钱修什么仙？</title></head>
<body>
<h1>没钱修什么仙？</h1>
<span class="author">熊狼狗</span>
<p class="bookintro">一个没钱的修仙者。</p>
</body></html>
"""

RULES = {
    "bookList": "class.bookbox",
    "name": "class.bookname@a@text",
    "coverUrl": "class.bookname@a@href@js:cover(result)",
}


def test_jslib_callable_from_rule_js():
    ar = AnalyzeRule(
        source=dict(SOURCE_WITH_JSLIB), base_url="https://www.example.com/"
    )
    ar.set_content("<p>x</p>")
    assert ar.get_string("@js:shout('abc')") == "ABC"


def test_remote_jslib_map_downloads_and_injects_in_order(monkeypatch):
    from app.legado_rule import js_bridge

    urls = ["https://lib.test/source.js", "https://lib.test/common.js"]
    scripts = {
        urls[0]: "var sourceValue = 'source'; function sourceFn(){return 'S';}",
        urls[1]: "function combined(){return sourceFn() + sourceValue + 'C';}",
    }
    fetched = []

    def fake_fetch(url: str) -> str:
        fetched.append(url)
        return scripts[url]

    monkeypatch.setattr(js_bridge, "_fetch_shared_js_lib", fake_fetch)
    source = {
        "bookSourceUrl": "https://www.example.com/",
        "jsLib": json.dumps(dict(zip(("source", "common"), urls))),
    }
    ar = AnalyzeRule(source=source)

    assert ar.get_string("@js:combined()") == "SsourceC"
    assert fetched == urls


def test_head_response_exposes_case_insensitive_header(monkeypatch):
    from app.legado_rule import js_bridge

    monkeypatch.setattr(
        js_bridge.JavaBridge,
        "head",
        lambda self, url, headers=None: json.dumps(
            {
                "url": url,
                "body": "",
                "code": 200,
                "headers": {"ETag": '"v1"'},
                "method": "HEAD",
            }
        ),
    )
    ev = js_bridge.JsEvaluator({"__bridge__": js_bridge.JavaBridge()})

    assert ev.eval("java.head('https://lib.test/a.js', {}).header('etag')") == '"v1"'


def test_get_response_exposes_body_method(monkeypatch):
    from app.legado_rule import js_bridge

    monkeypatch.setattr(
        js_bridge.JavaBridge,
        "get",
        lambda self, url, headers=None: json.dumps(
            {
                "url": url,
                "body": "activation-json",
                "code": 200,
            }
        ),
    )
    ev = js_bridge.JsEvaluator({"__bridge__": js_bridge.JavaBridge()})

    assert (
        ev.eval("java.get('https://lib.test/status', {}).body()") == "activation-json"
    )


def test_aes_base64_decode_and_symmetric_crypto_object():
    """Encrypted sources can use both Legado AES helper API shapes."""
    from app.legado_rule import js_bridge

    # AES-128 ECB, PKCS#7: OpenSSL-compatible ciphertext for ``hello legado``.
    encrypted = "6u5dxaAprJCdqNIKCMublg=="
    ev = js_bridge.JsEvaluator({"__bridge__": js_bridge.JavaBridge()})

    direct = ev.eval(
        "java.aesBase64DecodeToString("
        f"'{encrypted}', '####xiao-han&&&&', 'AES/ECB/PKCS7Padding', '')"
    )
    wrapped = ev.eval(
        "java.createSymmetricCrypto("
        "'AES/ECB/PKCS7Padding', '####xiao-han&&&&', '').decryptStr("
        f"'{encrypted}')"
    )
    assert direct == "hello legado"
    assert wrapped == direct
    assert (
        ev.eval(
            "java.aesEncodeToBase64String("
            "'hello legado', '####xiao-han&&&&', 'AES/ECB/PKCS7Padding', '')"
        )
        == encrypted
    )
    assert (
        ev.eval(
            "java.aesBase64DecodeToString("
            "java.aesEncodeToBase64String(false, '####xiao-han&&&&'), "
            "'####xiao-han&&&&')"
        )
        == "false"
    )


def test_no_jslib_leaves_others_unaffected():
    src = {"bookSourceUrl": "https://www.example.com/"}
    ar = AnalyzeRule(source=src, base_url="https://www.example.com/")
    ar.set_content(LIST_HTML)
    ar.set_content(ar.get_elements("class.bookbox")[0])
    assert ar.get_string("class.bookname@a@text") == "没钱修什么仙？"


def test_analyze_url_uses_jslib():
    aurl = AnalyzeUrl(
        "https://www.example.com/s/{{shout(key)}}",
        key="ab",
        source=dict(SOURCE_WITH_JSLIB),
    )
    assert aurl.url.endswith("/s/AB")


def test_analyze_url_jslib_without_trailing_semicolon_before_bindings():
    """RSS media sources often define only ``let host = \"...\"`` in jsLib.

    The namespace binding IIFE injected after jsLib must be a separate
    statement; otherwise JavaScript parses it as a call on the string value
    and raises ``TypeError: not a function`` while opening the discover page.
    """
    src = {
        "bookSourceUrl": "short-drama",
        "sourceUrl": "short-drama",
        "jsLib": 'let host = "https://media.example.com"',
    }
    aurl = AnalyzeUrl(
        '{{host}}/list?session={{java.timeFormatUTC(Date.now(), "yyyyMMddHHmm", 8)}}',
        source=src,
    )
    assert aurl.url.startswith("https://media.example.com/list?session=")
    assert aurl.url.removeprefix("https://media.example.com/list?session=").isdigit()


def test_analyze_url_java_utilities_work_without_jslib():
    """AnalyzeUrl's delegated bridge must expose all JavaBridge callables."""
    aurl = AnalyzeUrl(
        'https://www.example.com/list?date={{java.timeFormatUTC(1700000000000, "yyyyMMdd", 8)}}',
        source={"bookSourceUrl": "https://www.example.com"},
    )
    assert aurl.url == "https://www.example.com/list?date=20231114"


def test_search_list_items_use_jslib_fields():
    books = _parse_book_list(
        SOURCE_WITH_JSLIB,
        RULES,
        "https://www.example.com/search",
        LIST_HTML,
        is_search=True,
    )
    assert [b["name"] for b in books] == ["没钱修什么仙？", "凡人修仙传"]
    assert books[0]["coverUrl"] == "https://img.example.com/100.jpg"
    assert books[1]["coverUrl"] == "https://img.example.com/200.jpg"


def test_book_list_reuses_one_analyzer_for_all_items(monkeypatch):
    """BookList 与 Legado 一致复用解析器，避免每本书重载整份 jsLib。"""
    from app.legado_rule import web_book

    created = 0
    original = web_book.AnalyzeRule

    class CountingAnalyzeRule(original):
        def __init__(self, *args, **kwargs):
            nonlocal created
            created += 1
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(web_book, "AnalyzeRule", CountingAnalyzeRule)
    books = web_book._parse_book_list(
        SOURCE_WITH_JSLIB,
        RULES,
        "https://www.example.com/search",
        LIST_HTML,
        is_search=True,
    )
    assert len(books) == 2
    assert created == 1


def test_search_redirect_to_info_page_via_book_url_pattern():
    src = dict(SOURCE_WITH_JSLIB)
    src["ruleBookInfo"] = {
        "name": "tag.h1@text",
        "author": "class.author@text##作者[：:]",
        "intro": "class.bookintro@text",
    }
    # 精确搜索唯一命中：站点重定向到详情页，列表规则必然匹配 0 个元素
    books = _parse_book_list(
        src, RULES, "https://www.example.com/books/100/", INFO_HTML, is_search=True
    )
    assert len(books) == 1
    assert books[0]["name"] == "没钱修什么仙？"
    assert books[0]["author"] == "熊狼狗"
    assert books[0]["bookUrl"] == "https://www.example.com/books/100/"


def test_explore_does_not_apply_book_url_pattern():
    # bookUrlPattern 检查仅搜索有效；但配置了 pattern 后空列表也不再走详情兜底
    src = dict(SOURCE_WITH_JSLIB)
    src["ruleBookInfo"] = {"name": "tag.h1@text"}
    src["bookUrlPattern"] = r"https?://www\.example\.com/(books|index)/\d+.*"
    books = _parse_book_list(
        src, RULES, "https://www.example.com/books/100/", INFO_HTML, is_search=False
    )
    assert books == []


def test_empty_list_falls_back_to_info_when_no_pattern():
    src = {"bookSourceUrl": "https://www.example.com/"}
    src["ruleBookInfo"] = {"name": "tag.h1@text", "author": "class.author@text"}
    books = _parse_book_list(
        src, RULES, "https://www.example.com/books/100/", INFO_HTML, is_search=True
    )
    assert len(books) == 1
    assert books[0]["name"] == "没钱修什么仙？"
