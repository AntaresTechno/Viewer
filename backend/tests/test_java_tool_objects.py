"""Exercise the public JS API, including object and byte-array round trips."""

import base64
import json
import struct
import threading

import pytest

from app.legado_rule import file_tools, source_state
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.analyze_url import AnalyzeUrl
from app.legado_rule.js_bridge import RuleJSError
from app.legado_rule.net import StrResponse


@pytest.fixture(autouse=True)
def isolated_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(file_tools, "FILES_ROOT", tmp_path / "files")
    file_tools.FILES_ROOT.mkdir()


def test_byte_array_helpers_are_arrays_and_preserve_charset():
    rule = AnalyzeRule()
    result = rule.eval_js(
        'var b=java.strToBytes("中文", "GBK");'
        '({array:Array.isArray(b), text:java.bytesToStr(b,"GBK"), '
        'hex:java.hexDecodeToByteArray("00ff7f80"), str:java.strBytes("A","UTF-8")})'
    )
    assert result == {
        "array": True,
        "text": "中文",
        "hex": [0, -1, 127, -128],
        "str": [65],
    }


@pytest.mark.parametrize(
    "text,charset", [("中文音频", "UTF-8"), ("中文", "GBK"), ("", "UTF-8")]
)
def test_java_string_bytes_round_trip_without_double_json_decode(text, charset):
    rule = AnalyzeRule()
    result = rule.eval_js(
        f"var text={json.dumps(text)}, charset={json.dumps(charset)};"
        "var bytes=new java.lang.String(text).getBytes(charset);"
        "({array:Array.isArray(bytes), bytes:bytes, "
        "text:String(new java.lang.String(bytes,charset))})"
    )
    assert result == {
        "array": True,
        "bytes": [b - 256 if b > 127 else b for b in text.encode(charset)],
        "text": text,
    }


def test_file_object_methods_and_read_file_bytes():
    (file_tools.FILES_ROOT / "hello.txt").write_bytes(b"hello\xff")
    rule = AnalyzeRule()
    got = rule.eval_js(
        'var f=java.getFile("hello.txt");'
        '({exists:f.exists(), length:f.length(), bytes:java.readFile("hello.txt"), '
        'path:f.getAbsolutePath(), missing:java.getFile("missing.txt").exists()})'
    )
    assert got["exists"] is True and got["length"] == 6 and got["missing"] is False
    assert got["bytes"] == [104, 101, 108, 108, 111, 255]
    assert got["path"] == str(file_tools.FILES_ROOT / "hello.txt")


def test_file_object_keeps_path_boundary():
    with pytest.raises(RuleJSError):
        AnalyzeRule().eval_js('java.getFile("../outside.txt")')
    with pytest.raises(ValueError, match="越界"):
        file_tools.resolve_file_path("../files-sibling/outside.txt")


def minimal_font(code):
    """Two glyphs, a format-6 cmap and one point, no system font dependency."""
    head = bytes(50) + struct.pack(">h", 1)
    maxp = struct.pack(">IH", 0x10000, 2)
    glyph = struct.pack(">hhhhhHHB", 1, 0, 0, 0, 0, 0, 0, 0x31)
    loca = struct.pack(">III", 0, 0, len(glyph))
    cmap = struct.pack(">HHHHI", 0, 1, 3, 1, 12) + struct.pack(
        ">HHHHHH", 6, 12, 0, code, 1, 1
    )
    tables = {"head": head, "maxp": maxp, "loca": loca, "glyf": glyph, "cmap": cmap}
    offset = 12 + 16 * len(tables)
    directory, data = b"", b""
    for tag, content in tables.items():
        directory += tag.encode() + struct.pack(">III", 0, offset, len(content))
        data += content
        offset += len(content)
    return struct.pack(">IHHHH", 0x10000, len(tables), 0, 0, 0) + directory + data


def test_query_ttf_is_object_and_replace_font_accepts_objects():
    old = base64.b64encode(minimal_font(ord("A"))).decode()
    new = base64.b64encode(minimal_font(ord("B"))).decode()
    rule = AnalyzeRule()
    got = rule.eval_js(
        f"var old=java.queryTTF({json.dumps(old)});var good=java.queryBase64TTF({json.dumps(new)});"
        "({id:old.getGlyfIdByUnicode(65), glyph:old.getGlyfByUnicode(65), "
        "byId:old.getGlyfById(1), back:good.getUnicodeByGlyf(old.getGlyfByUnicode(65)), "
        "mapped:old.unicodeToGlyphId.get(65), blank:old.isBlankUnicode(32), "
        'text:java.replaceFont("A ",old,good), invalid:java.queryTTF("bad font")})'
    )
    assert got == {
        "id": 1,
        "glyph": "0,0",
        "byId": "0,0",
        "back": 66,
        "mapped": 1,
        "blank": True,
        "text": "B ",
        "invalid": None,
    }


def test_rule_getters_accept_explicit_content_and_absolute_url_flag():
    rule = AnalyzeRule(
        source={"bookSourceUrl": "https://fixture.test", "bookSourceName": "Fixture"},
        base_url="https://fixture.test/page",
    ).set_content("<b>original</b>")
    got = rule.eval_js(
        '({text:java.getString("b@text","<b>other</b>"), '
        'urls:java.getStringList("a@href",\'<a href="/next">Next</a>\',true), tag:java.getTag()})'
    )
    assert got == {
        "text": "other",
        "urls": ["https://fixture.test/next"],
        "tag": "Fixture",
    }
    assert rule.content == "<b>original</b>"


@pytest.mark.parametrize(
    "call,timeout",
    [
        ('java.ajax("https://fixture.test", 250)', 0.25),
        (
            'java.connect("https://fixture.test", "{\\"X-Custom\\":\\"yes\\"}", 500).body()',
            0.5,
        ),
        ('java.get("https://fixture.test", {"X-Custom":"yes"}, 750).body()', 0.75),
        ('java.head("https://fixture.test", {"X-Custom":"yes"}, 1000).body()', 1.0),
        (
            'java.post("https://fixture.test", "body", {"X-Custom":"yes"}, 1250).body()',
            1.25,
        ),
    ],
)
def test_request_overloads_use_millisecond_timeouts(monkeypatch, call, timeout):
    from app.legado_rule import net

    calls = []

    def fetch(url, **kwargs):
        calls.append(kwargs)
        return StrResponse(url, "ok")

    monkeypatch.setattr(net, "fetch_sync_ex", fetch)
    monkeypatch.setattr(net, "post_sync", fetch)
    rule = AnalyzeRule()
    assert rule.eval_js(call) == "ok"
    assert calls[0]["timeout"] == timeout
    if "ajax(" not in call:
        assert calls[0]["headers"]["X-Custom"] == "yes"


def test_url_bridge_get_keeps_variable_and_timeout_overloads(monkeypatch):
    from app.legado_rule import net

    seen = []

    def fetch(url, **kwargs):
        seen.append(kwargs["timeout"])
        return StrResponse(url, "body")

    monkeypatch.setattr(net, "fetch_sync_ex", fetch)
    request = AnalyzeUrl(
        "https://fixture.test,"
        + json.dumps(
            {
                "js": 'java.put("var","value");java.get("https://fixture.test",{},100);java.url'
            }
        ),
        rule_data={},
    )
    assert request.get("var") == "value"
    assert seen == [0.1]


@pytest.mark.parametrize("method", ["ajaxAll", "ajaxTestAll"])
def test_batch_requests_are_concurrent_ordered_and_skip_rate_limit(monkeypatch, method):
    from app.core.config import settings
    from app.legado_rule import net

    barrier = threading.Barrier(2)
    calls = []

    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        barrier.wait(timeout=3)
        return StrResponse(url, url.rsplit("/", 1)[-1])

    monkeypatch.setattr(settings, "parser_concurrency", 2)
    monkeypatch.setattr(net, "fetch_sync_ex", fetch)
    rule = AnalyzeRule(
        source={
            "bookSourceUrl": "https://fixture.test",
            "concurrentRate": "1/10000",
            "jsLib": "function makeUrl(n){return 'https://fixture.test/'+n}",
        }
    )
    args = ",250,true" if method == "ajaxTestAll" else ",true"
    got = rule.eval_js(
        "java."
        + method
        + '(["@js:makeUrl(1)","@js:makeUrl(2)"]'
        + args
        + ").map(r=>r.body())"
    )
    assert got == ["1", "2"]
    assert len(calls) == 2 and all(options["rate"] == "" for _, options in calls)
    if method == "ajaxTestAll":
        assert all(options["timeout"] == 0.25 for _, options in calls)
