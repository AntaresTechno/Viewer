"""General MD3 value-object and host-boundary contracts."""

import json

import pytest

from app.legado_rule import net, source_state
from app.legado_rule.analyze_rule import AnalyzeRule
from app.legado_rule.js_bridge import JavaBridge, eval_js


def test_host_error_can_be_caught_without_poisoning_runtime():
    class Bridge(JavaBridge):
        def failure(self):
            raise ValueError("invalid input")

    value = eval_js(
        "var message;try{java.failure()}catch(e){message=e.message};message+'|'+java.md5Encode('abc')",
        {"__bridge__": Bridge()},
    )
    assert value == "invalid input|900150983cd24fb0d6963f7d28e17f72"


def test_list_and_url_object_methods_preserve_values():
    rule = AnalyzeRule()
    rule.set_content('<ul><li data-p="2"></li><li data-p="3"></li></ul>')
    result = rule.eval_js(
        "var values=java.getStringList('li@data-p');var url=java.toURL('../chapter?id=first&id=last&title=%E4%B9%A6+%E5%90%8D','https://reader.example.org/books/1');({count:values.size(),first:values.get(0),array:Array.from(values),host:url.host,origin:url.origin,path:url.pathname,id:url.searchParams.get('id'),title:url.searchParams.get('title')})"
    )
    assert result == {
        "count": 2,
        "first": "2",
        "array": ["2", "3"],
        "host": "reader.example.org",
        "origin": "https://reader.example.org",
        "path": "/chapter",
        "id": "last",
        "title": "书 名",
    }


@pytest.mark.parametrize(
    "text,expected",
    [
        ("第一百二十三章", "第123章"),
        ("第１２章", "第12章"),
        ("第一千二章", "第1200章"),
        ("序章", "序章"),
    ],
)
def test_chapter_number_conversion(text, expected):
    assert eval_js(f"java.toNumChapter({json.dumps(text)})", {}) == expected


def test_public_suffix_tenants_have_separate_cookie_buckets(monkeypatch, tmp_path):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "cookies.json")
    source_state.set_cookie("https://reader-one.github.io", "sid=one")
    assert source_state.get_cookie("https://reader-two.github.io") == ""
    assert source_state.subdomain("https://www.book.example.com.cn") == "example.com.cn"
    assert source_state.subdomain("https://a.b.example.co.uk") == "example.co.uk"
    assert source_state.subdomain("https://x.example.com.au") == "example.com.au"


def test_rule_network_ignores_process_proxy_environment(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    assert net._base_client_kwargs()["trust_env"] is False


def test_request_headers_trim_edges_and_override_names_case_insensitively():
    import httpx

    headers = net._merge_headers(
        {
            "authorization": "Bearer ",
            "user-agent": " agent\t ",
            "X-Value": "  words  inside  ",
        }
    )
    request = httpx.Request("GET", "https://fixture.example", headers=headers)
    assert request.headers["authorization"] == "Bearer"
    assert request.headers.get_list("user-agent") == ["agent"]
    assert request.headers["X-Value"] == "words  inside"


def test_request_headers_do_not_strip_embedded_newlines():
    assert (
        net._merge_headers({"X-Bad": "first\r\nInjected: true"})["X-Bad"]
        == "first\r\nInjected: true"
    )


def test_java_map_handles_reserved_string_keys_and_sleep_rejects_invalid_delay():
    result = eval_js(
        "var map=new Packages.java.util.HashMap();map.put('__proto__','value');map.put('constructor',2);var copy=new Packages.java.util.HashMap(map);var rejected=false;try{Packages.java.lang.Thread.sleep(-1)}catch(e){rejected=true};({value:copy.get('__proto__'),count:copy.size(),keys:Array.from(copy.keySet()),missing:copy.get('missing'),rejected:rejected})",
        {},
    )
    assert result == {
        "value": "value",
        "count": 2,
        "keys": ["__proto__", "constructor"],
        "missing": None,
        "rejected": True,
    }


def test_remote_library_failure_is_a_fetch_failure(monkeypatch):
    from app.legado_rule.exceptions import FetchError
    from app.legado_rule.js_bridge import source_js_lib

    monkeypatch.setattr(
        net,
        "fetch_sync",
        lambda _url: net.StrResponse("https://lib.example/script.js", "", 403, {}),
    )
    with pytest.raises(FetchError) as failure:
        source_js_lib({"jsLib": '{"library":"https://lib.example/script.js"}'})
    assert failure.value.status == 403
