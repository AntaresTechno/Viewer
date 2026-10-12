"""Jsoup 1.16.2 entity and MD3 inclusive index-range contracts."""

import json

import pytest

from app.legado_rule.analyzer_css import AnalyzeByJSoup
from app.legado_rule.js_bridge import eval_js


@pytest.mark.parametrize(
    "value,attribute,expected",
    [
        ("&amp;&lt;&quot;&apos;", False, "&<\"'"),
        ("&copy &NotEqualTilde;", False, "© ≂̸"),
        ("&copy &NotEqualTilde", False, "© &NotEqualTilde"),
        ("&amp=1 &amp-x &amp_x &sup2a", True, "&amp=1 &amp-x &amp_x &sup2a"),
        ("&amp=1 &amp-x &amp_x &sup2a", False, "&=1 &-x &_x ²a"),
        ("&amp;=1 &ampé &amp书", True, "&=1 &ampé &amp书"),
        ("&notit; &missing; &amp;amp;", False, "&notit; &missing; &amp;"),
        ("&#128; &#x1F600; &#xD800; &#1114112;", False, "€ 😀 � �"),
        ("&#0; &#13; &#xFDD0;", False, "\x00 \r \ufdd0"),
        ("&#x; &#; &#999999999999999999999;", True, "&#x; &#; �"),
    ],
)
def test_parser_unescape_entities(value, attribute, expected):
    script = (
        "var Parser=Java.type('org.jsoup.parser.Parser');"
        f"Parser.unescapeEntities({json.dumps(value)},{str(attribute).lower()})"
    )
    assert eval_js(script, {}) == expected


def test_parser_is_importable_and_rejects_null_input():
    assert (
        eval_js(
            "var i=new JavaImporter(Packages.org.jsoup.parser);"
            "i.Parser.unescapeEntities('&gt;',true)",
            {},
        )
        == ">"
    )
    assert (
        eval_js(
            "try{org.jsoup.parser.Parser.unescapeEntities(null,false)}"
            "catch(e){e.className}",
            {},
        )
        == "java.lang.NullPointerException"
    )


@pytest.mark.parametrize(
    "selector,expected",
    [
        ("li[1:]", ["1", "2", "3", "4"]),
        ("li[:2]", ["0", "1", "2"]),
        ("li[:]", ["0", "1", "2", "3", "4"]),
        ("li[-2:]", ["3", "4"]),
        ("li[3:1]", ["3", "2", "1"]),
        ("li[1::2]", ["1", "3"]),
        ("li[!1:]", ["0"]),
        ("li[4,1:]", ["4", "1", "2", "3"]),
    ],
)
def test_inclusive_ranges_allow_omitted_end(selector, expected):
    parser = AnalyzeByJSoup(
        "<ul>" + "".join(f"<li>{i}</li>" for i in range(5)) + "</ul>"
    )
    assert parser.get_string_list(selector + "@text") == expected
