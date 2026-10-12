"""BookInfo must only derive fields from the source's declared rules."""

import pytest

from app.legado_rule.exceptions import RuleError
from app.legado_rule.web_book import _apply_book_info_rules

PAGE = '<html><head><meta property="og:description" content="Metadata must not override rules"></head><body><p>Declared introduction</p></body></html>'


@pytest.mark.parametrize(
    "source_url",
    ["https://books.example", "https://reading.snssdk.com", "https://fanqienovel.com"],
)
def test_missing_intro_rule_preserves_existing_value(source_url):
    source = {"bookSourceUrl": source_url, "ruleBookInfo": {}}
    result = _apply_book_info_rules(
        source, {"name": "Book", "intro": "Existing"}, PAGE, source_url
    )
    assert result["intro"] == "Existing"
    result = _apply_book_info_rules(source, {"name": "Book"}, PAGE, source_url)
    assert "intro" not in result


def test_intro_is_selected_by_rule():
    source = {
        "bookSourceUrl": "https://books.example",
        "ruleBookInfo": {"intro": "p@text"},
    }
    result = _apply_book_info_rules(
        source, {"name": "Book"}, PAGE, source["bookSourceUrl"]
    )
    assert result["intro"] == "Declared introduction"


@pytest.mark.parametrize(
    "marker,allowed,expected",
    [
        ("", True, "Existing"),
        ("false", True, "Declared introduction"),
        ("@js:throw new Error('not a rule');", True, "Declared introduction"),
        ("true", False, "Existing"),
    ],
)
def test_can_rename_is_a_marker_and_respects_caller(marker, allowed, expected):
    source = {
        "bookSourceUrl": "https://books.example",
        "ruleBookInfo": {"name": "p@text", "canReName": marker},
    }
    result = _apply_book_info_rules(
        source, {"name": "Existing"}, PAGE, source["bookSourceUrl"], can_re_name=allowed
    )
    assert result["name"] == expected


def test_empty_kind_preserves_existing_value_and_new_kind_is_bounded():
    source = {
        "bookSourceUrl": "https://books.example",
        "ruleBookInfo": {"kind": "p@text"},
    }
    assert (
        _apply_book_info_rules(
            source, {"kind": "Existing"}, "<html></html>", source["bookSourceUrl"]
        )["kind"]
        == "Existing"
    )
    result = _apply_book_info_rules(
        source, {}, "<p>A</p><p>B</p><p>" + "C" * 1000 + "</p>", source["bookSourceUrl"]
    )
    assert result["kind"].startswith("A,B,C")
    assert len(result["kind"]) == 1000


@pytest.mark.parametrize(
    "field", ["kind", "intro", "coverUrl", "wordCount", "lastChapter"]
)
def test_optional_field_failure_keeps_book_details(field):
    source = {
        "bookSourceUrl": "https://books.example",
        "ruleBookInfo": {"name": "p@text", field: "@js:throw new Error('optional');"},
    }
    result = _apply_book_info_rules(
        source, {field: "Existing"}, PAGE, source["bookSourceUrl"]
    )
    assert result[field] == "Existing"
    assert result["name"] == "Declared introduction"


def test_intro_formatting_and_limit_and_required_download_links():
    source = {
        "bookSourceUrl": "https://books.example",
        "ruleBookInfo": {"intro": "@js:'<p>One&nbsp;&nbsp;line</p><p>Two&zwj;</p>'"},
    }
    result = _apply_book_info_rules(source, {}, PAGE, source["bookSourceUrl"])
    assert result["intro"] == "　　One\u00a0\u00a0line\n　　Two"
    source["ruleBookInfo"]["intro"] = "p@text"
    assert (
        len(
            _apply_book_info_rules(
                source, {}, "<p>" + "a" * 5001 + "</p>", source["bookSourceUrl"]
            )["intro"]
        )
        == 5000
    )
    source["bookSourceType"] = 3
    with pytest.raises(RuleError, match="下载链接为空"):
        _apply_book_info_rules(source, {}, PAGE, source["bookSourceUrl"])
