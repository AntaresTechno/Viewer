# -*- coding: utf-8 -*-
"""T2 契约测试：规则语义与解析方言。

参考契约：
- 替换串组引用：Java Matcher.appendReplacement / Kotlin Regex.replace
  （$n 贪婪合法组号、$0、未参与组 → 空、非法组号报错；### 提取
  首个匹配并替换，无匹配返回空串）。
- XPath 标量：string()/count()/布尔比较式返回标量而非节点列表。
- JSONPath：Jayway length() 函数；一个不支持的指令不得永久污染引擎。
- Jsoup 方言：:lt/:gt/:eq（元素兄弟序号）、:matches/:matchesOwn、
  :contains/:containsOwn（大小写不敏感）。
- wordCount：StringUtils.wordCountFormat。
"""
import pytest

from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.web_book import _is_true, _word_count_format

SRC = {"bookSourceUrl": "https://x.example", "jsLib": ""}


def _ar(content="x"):
    ar = AnalyzeRule(source=SRC, base_url="")
    ar.set_content(content)
    return ar


# ------------------------------------------------------------------ $n 替换
def test_replace_regex_java_group_order():
    # 核查报告原始失败案例：空头规则 + $2-$1
    assert _ar("abc123").get_string("##([a-z]+)([0-9]+)##$2-$1") == "123-abc"


def test_replace_regex_global_and_literal_tail():
    assert _ar("abc123xyz").get_string(
        "##([a-z]+)(\\d+)##$2$1") == "123abcxyz"


def test_replace_regex_greedy_group_number():
    # $10 → 组 10（存在时两位贪婪），而非 $1 + 字面 "0"（那会得到 "a0"）
    assert _ar("a123456789").get_string(
        "##(a)(1)(2)(3)(4)(5)(6)(7)(8)(9)##$10") == "9"


def test_replace_regex_unparticipated_group_is_empty():
    assert _ar("ab").get_string(
        "##(a)(x)?b##[$2]") == "[]"


def test_replace_regex_illegal_group_reference_raises():
    with pytest.raises(Exception):
        _ar("abc").get_string("##a##$9")


def test_replace_regex_named_group():
    # 全局替换：未匹配尾部（123）保留
    assert _ar("abc123").get_string(
        "##(?P<letters>[a-z]+)##${letters}!") == "abc!123"


def test_replace_first_no_match_returns_empty():
    assert _ar("abc123").get_string("##(x)+##$1##1") == ""


def test_replace_first_returns_only_replaced_match():
    assert _ar("aa").get_string("##a##b##1") == "b"


def test_replace_first_extracts_chapter_id_before_js_url_expansion():
    ar = AnalyzeRule(book={"bookUrl": "https://example.com/book/index.html"})
    ar.set_content('<a onclick="wbo(6583372);">第一章</a>')
    assert ar.get_string(
        'a@onclick##(\\d+)##$1###\n@js:book.bookUrl.replace("index",result)'
    ) == "https://example.com/book/6583372.html"


def test_replace_first_invalid_pattern_returns_replacement():
    assert _ar("abc").get_string("##[##fallback###") == "fallback"


def test_replace_first_invalid_group_returns_replacement():
    assert _ar("abc").get_string("##a##$9###") == "$9"


# --------------------------------------------------------------- XPath 标量
def test_xpath_string_scalar():
    ar = _ar("<div><p>A</p><p>B</p><p>C</p></div>")
    assert ar.get_string("@XPath:string(//p)") == "A"


def test_xpath_count_scalar():
    ar = _ar("<div><p>A</p><p>B</p><p>C</p></div>")
    assert ar.get_string("@XPath:count(//p)") == "3"


def test_xpath_boolean_scalar():
    ar = _ar("<div><p>A</p></div>")
    assert ar.get_string("@XPath://p[1]='A'") == "true"
    assert ar.get_string("@XPath://p[1]='B'") == "false"


def test_xpath_normalize_space_scalar():
    ar = _ar("<div><p>A </p><p> B</p></div>")
    assert ar.get_string("@XPath:normalize-space(string(//div))") == "A B"


def test_xpath_multi_node_string_joins_newline():
    # Reader AnalyzeByXPath.getString：TextUtils.join("\n", nodes)
    ar = _ar("<div><p>A</p><p>B</p><p>C</p></div>")
    assert ar.get_string("@XPath://p") == "A\nB\nC"


# ---------------------------------------------------------------- JSONPath
def test_jsonpath_length_function():
    import json

    ar = _ar(json.dumps({"data": {"list": [1, 2, 3]}}))
    assert ar.get_string("$.data.list.length()") == "3"
    assert ar.get_string_list("$.data.list.length()") == ["3"]


def test_jsonpath_length_on_object_and_string():
    import json

    ar = _ar(json.dumps({"o": {"a": 1, "b": 2}, "s": "abcd"}))
    assert ar.get_string("$.o.length()") == "2"
    assert ar.get_string("$.s.length()") == "4"


def test_jsonpath_failed_dialect_does_not_poison_engine():
    import json

    ar = _ar(json.dumps({"data": {"list": [1, 2, 3],
                                  "items": [{"v": 1}, {"v": 2}]}}))
    with pytest.raises(Exception):
        ar.get_string("$.data.list[0:1].bogusFn()")
    # 先前失败的指令不得让后续可用的过滤表达式失效
    assert ar.get_string("$.data.items[?(@.v > 1)].v") == "2"


def test_jsonpath_filter_expressions():
    import json

    ar = _ar(json.dumps({"items": [{"v": 1}, {"v": 2}, {"v": 3}]}))
    assert ar.get_string("$.items[?(@.v > 2)].v") == "3"
    assert ar.get_string_list("$.items[?(@.v >= 2)].v") == ["2", "3"]


# --------------------------------------------------------------- Jsoup 方言
CONTENT = "<ul><li>one</li><li>two</li><li>three</li></ul>"


def test_css_lt_gt_pseudo():
    ar = _ar(CONTENT)
    assert ar.get_string("@css:li:lt(2)@text") == "one\ntwo"
    assert ar.get_string("@css:li:gt(0)@text") == "two\nthree"


def test_css_matches_pseudo():
    ar = _ar(CONTENT)
    # jsoup :matches 全文正则全匹配
    assert ar.get_string("@css:li:matches(two)@text") == "two"
    assert ar.get_string("@css:li:matches(o)@text") == ""


def test_css_contains_pseudo_case_insensitive():
    ar = _ar("<ul><li>One</li><li>two</li></ul>")
    assert ar.get_string("@css:li:containsOwn(one)@text") == "One"
    assert ar.get_string("@css:li:contains(NE)@text") == "One"


def test_css_chained_dialect():
    ar = _ar('<div class="row"><span>1</span><span>2</span><em>x</em></div>'
             '<div class="row"><span>3</span></div>')
    # 链式：先类选择器命中多个 div，再取每个内部的 span:gt(0)
    assert ar.get_string("@css:div:gt(0)@text") == "3"
    assert ar.get_string("@css:span:lt(1)@text") == "1\n3"


def test_css_eq_regression():
    ar = _ar(CONTENT)
    assert ar.get_string("@css:li:eq(1)@text") == "two"


# ----------------------------------------------------------- isTrue / 字数
def test_is_true_reference_semantics():
    # MD3 StringExtensions.isTrue：精确 false/no/not/0/0.0（trim 后）
    assert _is_true("false") is False
    assert _is_true(" false ") is False
    assert _is_true("NO") is False
    assert _is_true("not") is False
    assert _is_true("0") is False
    assert _is_true("0.0") is False
    assert _is_true("") is False          # nullIsTrue=False
    assert _is_true("null") is False
    assert _is_true("no way") is True     # 非精确匹配一律真
    assert _is_true("00") is True
    assert _is_true("false", null_is_true=True) is False
    assert _is_true("", null_is_true=True) is True
    assert _is_true("null", null_is_true=True) is True
    assert _is_true("1") is True


def test_word_count_format():
    assert _word_count_format("9999") == "9999字"
    assert _word_count_format("10000") == "10000字"   # Java: words > 10000 才转
    assert _word_count_format("15000") == "1.5万字"
    assert _word_count_format("12345") == "1.2万字"
    assert _word_count_format("10001") == "1万字"
    assert _word_count_format("0") == ""
    assert _word_count_format("-5") == ""
    assert _word_count_format("123万字") == "123万字"   # 非数字原样
    assert _word_count_format("") == ""
