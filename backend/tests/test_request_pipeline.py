# -*- coding: utf-8 -*-
"""T3 契约测试：请求管线（重定向 / Cookie / charset / type bytes / 限流）。

参考契约：
- java.get/post/head（jsoup Connection）：默认不跟随重定向，302 原样返回；
- java.ajax/connect（OkHttp AnalyzeUrl.getStrResponse）：跟随重定向，
  StrResponse.url 为最终 URL；
- Set-Cookie 沿重定向链捕获；Max-Age<=0 / 已过 Expires 为删除指令；
- POST body 按源 charset 编码（GBK 请求字节）；响应按声明 charset 解码；
- type 非空 → 字节以小写 hex 交付；data: URI 直接 base64 解码、不发起请求；
- ConcurrentRateLimiter："N/intervalMs" 窗口与纯 "N"（1 次/N 毫秒），
  时钟可注入。
"""

import asyncio
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.legado_rule import net, source_state
from app.legado_rule.analyze_url import AnalyzeUrl
from app.legado_rule.js_bridge import JavaBridge, JsEvaluator

BIN = b"\x89PNG\r\n\x1a\n\xff\x00"


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D102 - 静默
        pass

    def _json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/302"):
            self.send_response(302)
            self.send_header("Location", "/final")
            self.send_header("Set-Cookie", "sid=abc123; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path.startswith("/set-expired"):
            self.send_response(200)
            self.send_header(
                "Set-Cookie", "dead=1; Expires=Thu, 01 Jan 1970 00:00:00 GMT"
            )
            self.send_header("Set-Cookie", "alive=ok; Max-Age=3600")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        elif self.path.startswith("/getcookie"):
            self._json({"cookie": self.headers.get("Cookie", "")})
        elif self.path.startswith("/gbk"):
            data = "中文响应".encode("gbk")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=GBK")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/bin"):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(BIN)))
            self.end_headers()
            self.wfile.write(BIN)
        elif self.path.startswith("/final"):
            self.send_response(200)
            self.send_header("Content-Length", "10")
            self.end_headers()
            self.wfile.write(b"final-body")
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        if self.path.startswith("/302"):
            self.send_response(302)
            self.send_header("Location", "/final")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(
            {
                "b64": base64.b64encode(raw).decode("ascii"),
                "ctype": self.headers.get("Content-Type", ""),
            }
        )

    def do_HEAD(self):
        self.send_response(302)
        self.send_header("Location", "/final")
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(scope="module")
def server_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture(autouse=True)
def state_path(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(source_state, "_STATE_PATH", path)
    return path


SRC = {"bookSourceUrl": "", "enabledCookieJar": True}


def _bridge(server_url):
    src = dict(SRC, bookSourceUrl=server_url)
    return JavaBridge(owner=None, base_url=server_url, source=src)


# ---------------------------------------------------------------- 重定向语义
def test_sync_fetch_follows_redirect(server_url):
    resp = net.fetch_sync_ex(f"{server_url}/302")
    assert resp.status == 200
    assert resp.body == "final-body"
    assert resp.url.endswith("/final")


def test_java_get_no_follow_302(server_url):
    out = json.loads(_bridge(server_url).get(f"{server_url}/302"))
    assert out["code"] == 302, out
    location = {k.lower(): v for k, v in out["headers"].items()}["location"]
    assert location.endswith("/final")
    assert out["body"] == ""


def test_java_head_no_follow(server_url):
    out = json.loads(_bridge(server_url).head(f"{server_url}/302"))
    assert out["code"] == 302
    assert out["method"] == "HEAD"


def test_java_post_no_follow(server_url):
    out = json.loads(_bridge(server_url).post(f"{server_url}/302", "a=1"))
    assert out["code"] == 302
    assert out["body"] == ""
    assert out["method"] == "POST"
    assert {k.lower(): v for k, v in out["headers"].items()}["location"] == "/final"


@pytest.mark.parametrize("method,args", [("get", ""), ("head", ""), ("post", ',"a=1"')])
def test_js_response_headers_overload_preserves_redirect(
    method, args, server_url, state_path
):
    ev = JsEvaluator({"__bridge__": _bridge(server_url)})
    result = ev.eval(
        f"var res=java.{method}({json.dumps(server_url + '/302')}{args});"
        'JSON.stringify([res.code(),res.headers("LOCATION"),res.header("location"),'
        'String(res),res.raw().headers("Location"),res.raw().request().method(),'
        'res.headers("missing")])'
    )
    assert json.loads(result) == [
        302,
        ["/final"],
        "/final",
        "",
        ["/final"],
        method.upper(),
        [],
    ]


def test_js_post_response_body_and_string_conversion(server_url, state_path):
    ev = JsEvaluator({"__bridge__": _bridge(server_url)})
    result = ev.eval(
        f'var res=java.post({json.dumps(server_url + "/echo")},"a=1");'
        "JSON.stringify([res.code(),JSON.parse(res.body()).b64, String(res)===res.body()])"
    )
    assert json.loads(result) == [200, base64.b64encode(b"a=1").decode(), True]


def test_ajax_follows_redirect_final_url(server_url):
    out = json.loads(_bridge(server_url).connect(f"{server_url}/302"))
    assert out["code"] == 200
    assert out["body"] == "final-body"
    assert out["url"].endswith("/final")


# -------------------------------------------------------------------- Cookie
def test_redirect_set_cookie_captured(server_url, state_path):
    net.fetch_sync_ex(f"{server_url}/302", cookie_jar=True)
    cookie = source_state.get_cookie(server_url)
    assert "sid=abc123" in cookie
    # 后续请求自动携带
    out = json.loads(net.fetch_sync_ex(f"{server_url}/getcookie", cookie_jar=True).body)
    assert "sid=abc123" in out["cookie"]


def test_expired_set_cookie_deletes(server_url, state_path):
    source_state.set_cookie(server_url, "dead=old; alive=old")
    net.fetch_sync_ex(f"{server_url}/set-expired", cookie_jar=True)
    cookie = source_state.get_cookie(server_url)
    assert "dead=" not in cookie
    assert "alive=ok" in cookie


# ------------------------------------------------------------------- charset
def test_post_body_gbk_bytes(server_url):
    resp = net.fetch_sync_ex(
        f"{server_url}/echo",
        method="POST",
        body="中文",
        charset="gbk",
        headers={"Content-Type": "text/plain; charset=GBK"},
    )
    obj = json.loads(resp.body)
    assert base64.b64decode(obj["b64"]) == "中文".encode("gbk")


def test_response_gbk_decode(server_url):
    resp = net.fetch_sync_ex(f"{server_url}/gbk", charset="gbk")
    assert resp.body == "中文响应"


def test_form_charset_percent_encoding():
    from app.legado_rule.analyze_url import _encode_form

    assert _encode_form("kw=中文", "gbk") == "kw=%D6%D0%CE%C4"
    # 已编码 URL 不会被二次编码
    assert _encode_form("kw=%D6%D0", "gbk") == "kw=%D6%D0"
    assert _encode_form("a=1&b=2", None) == "a=1&b=2"


# ----------------------------------------------------------- type/data URI
def test_type_bytes_returns_hex(server_url):
    resp = net.fetch_sync_ex(f"{server_url}/bin", resp_type="bytes")
    assert resp.body == BIN.hex()


def test_analyze_url_type_option_hex(server_url):
    from app.legado_rule.source_bridge import SourceLoginBridge  # noqa: F401

    aurl = AnalyzeUrl(
        f'{server_url}/bin,{{"type":"bytes"}}',
        base_url=server_url,
        source={"bookSourceUrl": server_url},
    )
    spec = aurl.spec()
    assert spec.type == "bytes"
    out = net.fetch_sync_ex(spec.url, resp_type=spec.type)
    assert out.body == BIN.hex()


@pytest.mark.parametrize("mime", ["text/plain", "", "text/plain;charset=UTF-8"])
def test_data_uri_no_http(server_url, mime):
    resp = net.fetch_sync_ex(f"data:{mime};base64,SGVsbG8=")
    assert resp.body == "Hello"
    assert resp.status == 200
    resp_hex = net.fetch_sync_ex(f"data:{mime};base64,SGVsbG8=", resp_type="bytes")
    assert resp_hex.body == b"Hello".hex()


# --------------------------------------------------------------------- 限速
def test_concurrent_rate_window_algorithm():
    now = [1000.0]
    limiter = net.ConcurrentRateLimiter(clock=lambda: now[0])
    # 3/1000：窗口内前 3 次放行
    assert limiter._fetch_start("src", "3/1000") == 0.0
    assert limiter._fetch_start("src", "3/1000") == 0.0
    assert limiter._fetch_start("src", "3/1000") == 0.0
    wait = limiter._fetch_start("src", "3/1000")
    assert wait > 0 and abs(wait - 1.0) < 1e-6
    now[0] += wait
    assert limiter._fetch_start("src", "3/1000") == 0.0


def test_concurrent_rate_plain_n_is_one_per_interval():
    now = [0.0]
    limiter = net.ConcurrentRateLimiter(clock=lambda: now[0])
    assert limiter._fetch_start("src", "500") == 0.0
    wait = limiter._fetch_start("src", "500")
    assert abs(wait - 0.5) < 1e-6
    now[0] += 0.5
    assert limiter._fetch_start("src", "500") == 0.0


def test_concurrent_rate_zero_or_invalid_unlimited():
    limiter = net.ConcurrentRateLimiter()
    for rate in ("0", "", "abc", "x/y"):
        assert limiter._fetch_start("src", rate) == 0.0


def test_fetch_honors_rate_limit(server_url, monkeypatch):
    now = [100.0]
    waits = []

    def fake_sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    limiter = net.ConcurrentRateLimiter(clock=lambda: now[0], sleep=fake_sleep)
    monkeypatch.setattr(net, "_rate_limiter", limiter)
    src = {"bookSourceUrl": f"{server_url}", "concurrentRate": "1/50"}
    for _ in range(3):
        net.fetch_sync_ex(
            f"{server_url}/final",
            rate_key=src["bookSourceUrl"],
            rate=src["concurrentRate"],
        )
    # 第 2、3 次各等 50ms（1/50 = 每 50ms 一次）
    assert len(waits) == 2
    assert all(abs(w - 0.05) < 1e-6 for w in waits)


# -------------------------------------------------------------- 错误可定位
def test_network_failure_is_locatable():
    resp = net.fetch_sync_ex("http://127.0.0.1:1/nope", retries=0)
    assert resp.status == 0
    assert "请求失败" in resp.body or resp.error


def test_http_404_is_status_not_network_error(server_url):
    resp = net.fetch_sync_ex(f"{server_url}/missing")
    assert resp.status == 404
    assert resp.error is None


def test_async_fetch_rate_and_type(server_url, monkeypatch):
    now = [0.0]

    async def fake_sleep(seconds):
        now[0] += seconds

    limiter = net.ConcurrentRateLimiter(clock=lambda: now[0], async_sleep=fake_sleep)
    monkeypatch.setattr(net, "_rate_limiter", limiter)

    async def main():
        r1 = await net.fetch(
            f"{server_url}/bin", resp_type="bytes", rate_key="k", rate="2/50"
        )
        r2 = await net.fetch(
            f"{server_url}/bin", resp_type="bytes", rate_key="k", rate="2/50"
        )
        r3 = await net.fetch(
            f"{server_url}/bin", resp_type="bytes", rate_key="k", rate="2/50"
        )
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(main())
    assert r1.body == BIN.hex()
    assert r2.status == 200
    assert now[0] > 0  # 第三次触发了窗口等待
