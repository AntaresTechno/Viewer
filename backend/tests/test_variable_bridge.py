# -*- coding: utf-8 -*-
"""T1 契约测试：变量链统一、每次求值的动态绑定、JS 对象桥。

参考契约（reader-dev-legacy / legado-with-MD3-main 的 AnalyzeRule.kt）：

- ``put``：chapter → book → ruleData → source；``get``：bookName/title
  特判后同链取非空值。
- ``evalJS`` 每次按当次内容构造 bindings：result/src/baseUrl/book/chapter/
  title/nextChapterUrl/rssArticle/fromBookInfo。
- ``java.getStringList`` 返回 JS 数组、``cookie.cookieToMap`` 返回 Map、
  ``java.getElement(s)`` 返回带 select/attr/text 的元素对象。
"""
import json

import pytest

from app.legado_rule.analyze_rule import AnalyzeRule

SRC = {"bookSourceUrl": "https://vb.example", "bookSourceName": "VB", "jsLib": ""}


def _ar(content="x", **kw):
    ar = AnalyzeRule(source=SRC, base_url=kw.pop("base_url", "https://vb.example/"), **kw)
    ar.set_content(content)
    return ar


# ---------------------------------------------------------------- 变量链统一
def test_java_put_and_rule_get_are_unified():
    ar = _ar()
    ar.eval_js("java.put('k','v')")
    assert ar.get_string("@get:{k}") == "v"
    ar.put("k2", "v2")
    assert ar.eval_js("java.get('k2')") == "v2"


def test_book_variable_persists_across_instances():
    book = {"name": "A", "bookUrl": "https://vb.example/a"}
    ar1 = _ar(book=book)
    ar1.eval_js("book.putVariable('token','T1')")
    assert json.loads(book["variableMap"])["token"] == "T1"
    ar2 = _ar(book=book)
    assert ar2.get("token") == "T1"
    assert ar2.eval_js("java.get('token')") == "T1"
    assert ar2.get_string("@get:{token}") == "T1"


def test_rule_put_writes_book_variable_map():
    book = {"name": "A", "bookUrl": "https://vb.example/a"}
    ar = _ar(book=book)
    # 参考契约：@put 的值同样作为规则求值（putRule → getString(value)）；
    # putPattern 为 [^}]+?，值内不能含 `}`，字面量用 @js: 前缀。
    ar.get_string("@put:{\"rk\":\"@js:'rv'\"}placeholder")
    assert json.loads(book["variableMap"])["rk"] == "rv"


def test_put_value_with_braces_is_skipped_like_legado():
    # MD3 putPattern 为 @put:(\{[^}]+?\})：值内出现 `}` 会截断 JSON，
    # 整条 put 被静默丢弃。保持一致（不引入超集行为）。
    book = {"name": "A", "bookUrl": "u1"}
    ar = _ar(book=book)
    ar.get_string("@put:{\"rk\":\"{{'rv'}}\"}placeholder")
    assert "variableMap" not in book


def test_book_variables_are_isolated_per_book():
    b1, b2 = {"name": "A", "bookUrl": "u1"}, {"name": "B", "bookUrl": "u2"}
    a1 = _ar(book=b1, base_url="")
    a1.put("k", "one")
    a2 = _ar(book=b2, base_url="")
    a2.put("k", "two")
    assert a1.get("k") == "one"
    assert a2.get("k") == "two"


def test_chapter_variables_isolated_per_chapter():
    ch1, ch2 = {"title": "c1", "url": "u1"}, {"title": "c2", "url": "u2"}
    ar = _ar(book={"name": "A"}, base_url="")
    ar.set_chapter(ch1)
    ar.put("tk", "t1")
    ar.set_chapter(ch2)
    ar.put("tk", "t2")
    assert json.loads(ch1["variableMap"])["tk"] == "t1"
    assert json.loads(ch2["variableMap"])["tk"] == "t2"


def test_variables_fall_to_source_store_only_without_entities():
    from app.legado_rule import source_state

    ar = _ar()
    try:
        ar.put("sv", "s1")
        assert ar.get("sv") == "s1"
        assert source_state.get_source_data(SRC["bookSourceUrl"], "sv") == "s1"
    finally:
        source_state.put_source_data(SRC["bookSourceUrl"], "sv", "")


def test_list_parse_variables_stay_in_memory():
    from app.legado_rule import source_state

    ar = AnalyzeRule(rule_data={}, source=SRC, base_url="")
    ar.set_content("x")
    ar.put("lk", "lv")
    try:
        assert source_state.get_source_data(SRC["bookSourceUrl"], "lk") == ""
        assert ar.get("lk") == "lv"
    finally:
        source_state.put_source_data(SRC["bookSourceUrl"], "lk", "")


def test_source_json_field_fallback_still_works():
    src = dict(SRC, myField="fv")
    ar = AnalyzeRule(source=src, base_url="")
    ar.set_content("x")
    assert ar.get("myField") == "fv"


# ------------------------------------------------------------ 每次求值的绑定
def test_bindings_refresh_per_eval():
    ar = _ar("first", base_url="https://vb.example/a")
    ar.eval_js("1")  # 创建求值器
    ar.set_content("second", base_url="https://vb.example/b")
    assert ar.eval_js("String(src)") == "second"
    assert ar.eval_js("String(baseUrl)") == "https://vb.example/b"


def test_chapter_binding_has_variable_methods():
    ch = {"title": "c1", "url": "u1", "index": 3}
    ar = _ar(book={"name": "A"}, base_url="")
    ar.set_chapter(ch)
    assert ar.eval_js("chapter.getTitle()") == "c1"
    assert ar.eval_js("chapter.getUrl()") == "u1"
    assert ar.eval_js("chapter.getIndex()") == 3
    ar.eval_js("chapter.putVariable('ck','cv')")
    assert json.loads(ch["variableMap"])["ck"] == "cv"
    assert ar.eval_js("chapter.getVariable('ck')") == "cv"
    assert ar.eval_js("String(title)") == "c1"


def test_from_book_info_binding():
    ar = _ar(from_book_info=True)
    assert ar.eval_js("String(fromBookInfo)") == "true"
    assert _ar().eval_js("String(fromBookInfo)") == "false"


def test_rss_article_binding_available():
    art = {"title": "t"}
    ar = _ar(rss_article=art)
    assert ar.eval_js("String(rssArticle.title)") == "t"


def test_next_chapter_url_binding():
    ar = _ar()
    ar.next_chapter_url = "https://vb.example/next"
    assert ar.eval_js("String(nextChapterUrl)") == "https://vb.example/next"


# ------------------------------------------------------------------ 对象桥
def test_get_string_list_returns_js_array():
    ar = _ar('<a href="/1">a</a><a href="/2">b</a>')
    out = ar.eval_js("java.getStringList('@css:a@href')")
    assert isinstance(out, list) and out == ["/1", "/2"]
    assert ar.eval_js("java.getStringList('@css:a@href').length") == 2


def test_cookie_to_map_is_map_like():
    ar = _ar()
    assert ar.eval_js("cookie.cookieToMap('a=1;b=2').get('a')") == "1"
    assert ar.eval_js("cookie.cookieToMap('a=1;b=2')['b']") == "2"
    assert ar.eval_js("cookie.cookieToMap('a=1;b=2').containsKey('a')") is True


def test_get_elements_supports_element_calls():
    ar = _ar('<div class="i"><em>x</em><a href="/1">a</a></div>')
    assert ar.eval_js("java.getElements('@css:div')[0].select('em').text()") == "x"
    assert ar.eval_js("java.getElements('@css:div')[0].attr('class')") == "i"
    # Jsoup Element.text() 合并后代文本（x + a），与参考引擎一致。
    assert ar.eval_js("java.getElements('@css:div').first().text()") == "xa"
    assert ar.eval_js("java.getElements('@css:div').size()") == 1
    assert ar.eval_js("java.getElement('@css:a').attr('href')") == "/1"


def test_element_html_and_own_text():
    ar = _ar('<div>pre<span>in</span></div>')
    assert ar.eval_js("java.getElement('@css:div').html()") == "<span>in</span>"
    assert ar.eval_js("java.getElement('@css:div').ownText()") == "pre"
    assert ar.eval_js("java.getElement('@css:span').text()") == "in"


def test_str_bytes_returns_js_array():
    ar = _ar()
    assert ar.eval_js("java.strBytes('AB').length") == 2
    assert ar.eval_js("java.strBytes('AB')[0]") == 65


# ------------------------------------------------------------------ 缓存语义
def test_cache_namespace_is_global_not_rule_vars():
    from app.legado_rule import source_state

    ar = _ar()
    try:
        ar.eval_js("java.cachePut('gk','gv')")
        assert ar.eval_js("java.cacheGet('gk')") == "gv"
        assert ar.get("gk") == ""
    finally:
        source_state.cache_delete("gk")
