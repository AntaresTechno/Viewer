# -*- coding: utf-8 -*-
"""T4 契约测试：目录/正文输出语义与图片解码。

参考契约：
- preUpdateJs：目录抓取前执行（MD3 WebBook.runPreUpdateJs），写入的
  源变量对本次目录请求生效；失败随目录抓取失败；
- formatJs：完整目录合并/去重/编号后改写标题（gInt=0、index 1 基）；
- subContent：文本书追加一次、音频书写入 lyric 章节变量、URL 型先取回；
- ruleContent.title：正文上下文解析标题并回写章节实体；
- coverDecodeJs/imageDecode：原始字节阶段 JS 解码，产物字节级格式识别，
  缓存键含来源与解码规则版本。
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.legado_rule import source_state, web_book
from app.legado_rule.js_bridge import decode_image_bytes
from app.legado_rule.web_book import get_content, get_toc
from app.services import image_cache


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D102 - 静默
        pass

    def _html(self, markup, status=200):
        data = markup.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/toc"):
            self._html(
                f"<div id='echo'>{self.path}</div>"
                "<ul id='list'>"
                "<li><a href='/c1'>第一章</a></li>"
                "<li><a href='/c2'>第二章</a></li>"
                "</ul>"
            )
        elif self.path.startswith("/c1"):
            self._html(
                "<div id='ctitle'>真标题一</div>"
                "<div id='main'>正文一</div>"
                "<div id='sub'>副文片段</div>"
            )
        elif self.path.startswith("/c2"):
            host = self.headers.get("Host")
            self._html(
                f"<div id='main'>正文二</div>"
                f"<a id='sub' href='http://{host}/subpage'>歌词文件</a>"
                f"<div id='sublyric'>LRC 歌词行</div>"
            )
        elif self.path.startswith("/subpage"):
            self._html("<div id='main'>URL副文</div>")
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


@pytest.fixture(scope="module")
def server_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.fixture(autouse=True)
def state_path(tmp_path, monkeypatch):
    monkeypatch.setattr(source_state, "_STATE_PATH", tmp_path / "state.json")


BASE_SRC = {
    "bookSourceUrl": "",
    "bookSourceName": "T4源",
    "enabledCookieJar": True,
    "ruleSearch": {},
    "ruleBookInfo": {},
    "ruleToc": {
        "chapterList": "#list li",
        "chapterName": "a@text",
        "chapterUrl": "a@href",
    },
    "ruleContent": {"content": "id.main@text"},
}


def _src(**extra):
    src = json.loads(json.dumps(BASE_SRC, ensure_ascii=False))
    src["bookSourceUrl"] = extra.pop("_url", "")
    src.update(extra)
    return src


# ---------------------------------------------------------------- preUpdateJs
def test_pre_update_js_variable_reaches_toc_request(server_url):
    src = _src(
        _url=server_url,
        ruleToc={
            "chapterList": "#list li",
            "chapterName": "a@text",
            "chapterUrl": "a@href",
            "preUpdateJs": "source.putVariable('TK123')",
        },
    )
    book = {"bookUrl": f"{server_url}/book"}
    chapters = get_toc_sync(
        src, book, f"{server_url}/toc?t={{{{source.getVariable()}}}}"
    )
    assert chapters, "目录为空"
    # preUpdateJs 写入的源变量被本次目录请求的 URL 模板消费
    # （章节 baseUrl 即带变量的目录请求最终 URL）
    assert "t=TK123" in str(chapters[0].get("baseUrl", ""))


def get_toc_sync(src, book, toc_url):
    import asyncio

    return asyncio.run(get_toc(src, book, toc_url))


def test_pre_update_js_failure_fails_toc(server_url):
    src = _src(
        _url=server_url,
        ruleToc={
            "chapterList": "#list li",
            "chapterName": "a@text",
            "chapterUrl": "a@href",
            "preUpdateJs": "throw new Error('boom')",
        },
    )
    import asyncio

    with pytest.raises(Exception, match="preUpdateJs"):
        asyncio.run(get_toc(src, {"bookUrl": f"{server_url}/b"}, f"{server_url}/toc"))


# ------------------------------------------------------------------ formatJs
def test_format_js_rewrites_titles_after_merge(server_url):
    src = _src(
        _url=server_url,
        ruleToc={
            "chapterList": "#list li",
            "chapterName": "a@text",
            "chapterUrl": "a@href",
            "formatJs": "index + ':' + title + ':' + gInt",
        },
    )
    chapters = get_toc_sync(src, {"bookUrl": f"{server_url}/b"}, f"{server_url}/toc")
    titles = [c["title"] for c in chapters]
    assert titles == ["1:第一章:0", "2:第二章:0"]


# ------------------------------------------------------------------ subContent
def test_sub_content_appends_once_for_text_book(server_url):
    src = _src(
        _url=server_url,
        ruleContent={"content": "id.main@text", "subContent": "id.sub@text"},
    )
    import asyncio

    text = asyncio.run(
        get_content(
            src,
            {"type": 8, "bookUrl": f"{server_url}/b"},
            {"url": f"{server_url}/c1", "title": "第一章"},
        )
    )
    # 正文一次 + 副文一次，中间以换行连接
    assert "正文一" in text and "副文片段" in text
    assert text.index("正文一") < text.index("副文片段")
    assert text.count("副文片段") == 1


def test_sub_content_url_rule_is_fetched(server_url):
    # MD3：rawSubContent 以 http 开头 → 直接按 URL 取回响应体（原文，
    # 不再跑解析规则）
    src = _src(
        _url=server_url,
        ruleContent={"content": "id.main@text", "subContent": "id.sub@href"},
    )
    import asyncio

    text = asyncio.run(
        get_content(
            src,
            {"type": 8, "bookUrl": f"{server_url}/b"},
            {"url": f"{server_url}/c2", "title": "第二章"},
        )
    )
    assert "URL副文" in text


def test_sub_content_lyric_into_chapter_variable(server_url):
    src = _src(
        _url=server_url,
        ruleContent={"content": "id.main@text", "subContent": "id.sublyric@text"},
    )
    import asyncio

    chapter = {"url": f"{server_url}/c2", "title": "第二章"}
    asyncio.run(get_content(src, {"type": 16, "bookUrl": f"{server_url}/b"}, chapter))
    vmap = json.loads(chapter.get("variableMap") or "{}")
    assert vmap.get("lyric") == "LRC 歌词行"


# ------------------------------------------------------------- ruleContent.title
def test_content_title_rule_rewrites_chapter(server_url):
    src = _src(
        _url=server_url,
        ruleContent={"content": "id.main@text", "title": "id.ctitle@text"},
    )
    import asyncio

    chapter = {"url": f"{server_url}/c1", "title": "旧标题"}
    asyncio.run(get_content(src, {"type": 8, "bookUrl": f"{server_url}/b"}, chapter))
    assert chapter["title"] == "真标题一"


def test_content_title_with_url_tail_keeps_prefix(server_url):
    # MD3 imgRegex：标题带 URL 尾巴 → group1 保留；group1 为空回退原标题
    from app.legado_rule.web_book import _strip_title_url_tail

    assert _strip_title_url_tail("第一章 http://x/y.jpg", "回退") == "第一章 "
    assert _strip_title_url_tail("http://x/y.jpg", "回退") == "回退"
    assert _strip_title_url_tail("普通标题", "回退") == "普通标题"


# ----------------------------------------------------------------- 图片解码
def test_decode_image_bytes_signed_array():
    payload = bytes([0x89, 0x50, 0xFF, 0x0A])
    # JS 拿到有符号字节并逐字节 XOR 0x5A 还原
    js = "result.readAllBytes().map(function(b){return b ^ 90;})"
    out = decode_image_bytes(js, None, None, bytes(b ^ 0x5A for b in payload))
    assert out == payload


def test_decode_image_bytes_rejects_string():
    with pytest.raises(Exception):
        decode_image_bytes("'not-bytes'", None, None, b"x")


def test_get_image_decode_and_cache_key_version(tmp_path, monkeypatch):
    payload = b"\x89PNG\r\n\x1a\n" + b"rest"
    encoded = bytes(b ^ 0x5A for b in payload)
    calls = {"n": 0}

    async def fake_fetcher(url, *, headers=None, timeout=None):
        calls["n"] += 1
        return encoded, "application/octet-stream"

    monkeypatch.setattr(image_cache, "CACHE_DIR", tmp_path / "img")
    js = "result.readAllBytes().map(function(b){return b ^ 90;})"

    import asyncio

    content, mtype = asyncio.run(
        image_cache.get_image(
            "https://img.example/a.bin",
            decode_js=js,
            source={"bookSourceUrl": "https://src.example"},
            _fetcher=fake_fetcher,
        )
    )
    assert content == payload  # 解码后的真实字节
    assert mtype == "image/png"  # 解码产物字节级识别
    assert calls["n"] == 1

    # 同键命中缓存：不回源
    content2, _ = asyncio.run(
        image_cache.get_image(
            "https://img.example/a.bin",
            decode_js=js,
            source={"bookSourceUrl": "https://src.example"},
            _fetcher=fake_fetcher,
        )
    )
    assert content2 == payload and calls["n"] == 1

    # 解码规则变化 → 新缓存键 → 回源重新解码
    js2 = "result.bytes().map(function(b){return b;})"
    content3, _ = asyncio.run(
        image_cache.get_image(
            "https://img.example/a.bin",
            decode_js=js2,
            source={"bookSourceUrl": "https://src.example"},
            _fetcher=fake_fetcher,
        )
    )
    assert content3 == encoded  # 规则改为恒等，拿到原始字节
    assert calls["n"] == 2


def test_get_image_decode_failure_falls_back(tmp_path, monkeypatch):
    payload = b"\xff\xd8" + b"jpeg-ish"
    calls = {"n": 0}

    async def fake_fetcher(url, *, headers=None, timeout=None):
        calls["n"] += 1
        return payload, "image/jpeg"

    monkeypatch.setattr(image_cache, "CACHE_DIR", tmp_path / "img")
    import asyncio

    content, mtype = asyncio.run(
        image_cache.get_image(
            "https://img.example/b.jpg",
            decode_js="throw new Error('x')",
            source={"bookSourceUrl": "https://src.example"},
            _fetcher=fake_fetcher,
        )
    )
    assert content == payload  # 解码失败回退原始字节
    assert mtype == "image/jpeg"


def test_download_urls_parsed_from_book_info(server_url):
    src = _src(
        _url=server_url,
        ruleBookInfo={"downloadUrls": "a@href"},
        bookSourceType=3,
        ruleToc={
            "chapterList": "#list li",
            "chapterName": "a@text",
            "chapterUrl": "a@href",
        },
    )
    body = (
        "<a href='http://f.example/book.epub'>epub</a>"
        "<a href='http://f.example/book.mobi'>mobi</a>"
        "<div id='name'>某文件书</div>"
    )
    info = web_book._apply_book_info_rules(
        src, {"bookUrl": f"{server_url}/b"}, body, f"{server_url}/toc"
    )
    assert info.get("downloadUrls") == [
        "http://f.example/book.epub",
        "http://f.example/book.mobi",
    ]
    # 未配置时不落字段
    info2 = web_book._apply_book_info_rules(
        _src(_url=server_url), {"bookUrl": f"{server_url}/b"}, body, f"{server_url}/toc"
    )
    assert "downloadUrls" not in info2
