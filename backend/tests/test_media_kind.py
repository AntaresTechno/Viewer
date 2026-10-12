"""Media kind detection tests (plan §6.2/§15.1)."""

from __future__ import annotations

from app.plugins.media import schemas


def test_fqdj_style_rss_detects_video_with_warning():
    # fqdj0512.json 的形态：rss 方言、无 type、ruleContent 含 <video>
    source = {
        "sourceUrl": "番茄短剧",
        "sourceName": "番茄短剧",
        "articleStyle": 2,
        "sortUrl": "热剧::https://x/catalog",
        "ruleArticles": "$.data",
        "ruleContent": "<js>..</js>\n<!doctype html>...<video ...></video>...",
    }
    kind, warnings = schemas.detect_media_kind(source)
    assert kind == "video"
    assert any("type" in w and "识别为" in w and "视频" in w for w in warnings)


def test_article_style_2_does_not_imply_video():
    # articleStyle 只表示双列布局，不应误判为视频
    source = {
        "sourceUrl": "图文源",
        "articleStyle": 2,
        "ruleImage": "$.cover",
        "ruleContent": "<p>纯图文</p>",
    }
    kind, warnings = schemas.detect_media_kind(source)
    # ruleImage 是文章封面，不能据此识别为漫画。
    assert kind is None


def test_rss_type_explicit_numbers():
    assert schemas.detect_media_kind({"sourceUrl": "x", "type": 1})[0] == "comic"
    assert schemas.detect_media_kind({"sourceUrl": "x", "type": 2})[0] == "video"
    assert schemas.detect_media_kind({"sourceUrl": "x", "type": 3})[0] == "audio"
    assert schemas.detect_media_kind({"sourceUrl": "x", "type": "0"})[0] is None
    assert schemas.detect_media_kind({"sourceUrl": "x", "type": "2"})[0] == "video"


def test_book_source_type_mapping():
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": 1})[0]
        == "audio"
    )
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": 2})[0]
        == "comic"
    )
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": 3})[0]
        is None
    )
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": 4})[0]
        == "video"
    )
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": "0"})[0]
        is None
    )
    assert (
        schemas.detect_media_kind({"bookSourceUrl": "y", "bookSourceType": "2"})[0]
        == "comic"
    )


def test_static_media_type_wins_over_heuristic():
    source = {"sourceUrl": "x", "mediaType": "audio", "ruleContent": "<video>"}
    assert schemas.detect_media_kind(source)[0] == "audio"


def test_explicit_kind_from_admin_takes_top_priority():
    source = {"sourceUrl": "x", "type": 2}
    kind, _ = schemas.detect_media_kind(source, explicit="comic")
    assert kind == "comic"


def test_unknown_needs_kind_on_dead_source():
    # 完全无法判定的源 → None（needsKind=true）
    kind, _ = schemas.detect_media_kind({"sourceUrl": "x"})
    assert kind is None


def test_source_format_and_key():
    assert schemas.source_format({"bookSourceUrl": "a"}) == "book"
    assert schemas.source_format({"sourceUrl": "a"}) == "rss"
    assert schemas.source_key({"sourceUrl": "u", "bookSourceUrl": "b"}) == "b"


def test_text_and_download_types_override_media_looking_rules():
    for source_type in (0, "0", 3, "3"):
        source = {
            "bookSourceUrl": "x",
            "bookSourceType": source_type,
            "ruleContent": {
                "content": "<video src='x.mp3'>",
                "imageStyle": "FULL",
                "imageDecode": "js",
                "imageList": "img@src",
            },
        }
        assert schemas.detect_media_kind(source)[0] is None


def test_presentation_options_are_not_comic_content():
    for style in ("0", "FULL"):
        source = {
            "bookSourceUrl": "x",
            "ruleContent": {
                "content": ".article@html",
                "imageStyle": style,
                "imageDecode": "result",
            },
        }
        assert schemas.detect_media_kind(source)[0] is None


def test_missing_type_uses_content_rules_conservatively_and_handles_strings():
    for content in (
        None,
        {},
        ".article@html",
        {"content": "@js:result.replace(/.mp3/g, '')"},
        {"content": "<js>result.replace('<audio>', '')</js>"},
    ):
        assert (
            schemas.detect_media_kind({"bookSourceUrl": "x", "ruleContent": content})[0]
            is None
        )
    for rule, kind in (
        ("audio@src", "audio"),
        ("video@src", "video"),
        ("img@src", "comic"),
        ({"imageList": "img@src"}, "comic"),
    ):
        assert (
            schemas.detect_media_kind({"bookSourceUrl": "x", "ruleContent": rule})[0]
            == kind
        )


def test_explicit_media_type_can_override_declared_text_type():
    assert (
        schemas.detect_media_kind(
            {"bookSourceUrl": "x", "bookSourceType": 0, "mediaType": "video"}
        )[0]
        == "video"
    )


def test_rss_script_filter_strings_do_not_imply_media():
    source = {
        "sourceUrl": "x",
        "ruleContent": "<js>result.replace('<video>', '')</js>\n<p>文章</p>",
    }
    assert schemas.detect_media_kind(source)[0] is None
