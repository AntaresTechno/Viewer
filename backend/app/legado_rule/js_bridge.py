"""QuickJS integration for legado rules.

QuickJS is the single JavaScript runtime. The ``java`` object exposes Legado
tools; java_runtime registers supported Java classes through an explicit
Python/JS calling convention. No JVM, Python reflection or class auto-loading
is exposed to source scripts. Third-party facades use registered JS adapters.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import json
import math
import re
import threading
import time
import urllib.parse
import zlib
from pathlib import Path
from typing import Any, Callable

from .exceptions import FetchError, JsUnavailableError, RuleError
from .rhino_dialect import (
    LEAK_HELPER_JS,
    normalize_eval_leak,
    normalize_js_lib,
)

# Rhino(Java) 兼容预置脚本（JavaImporter / Packages / okhttp3 / hutool / …）。
# 在创建每个 QuickJS 上下文时、求值书源 jsLib 之前注入，解决
# `JavaImporter is not defined`。
_HERE = Path(__file__).resolve().parent
_RHINO_COMPAT = (_HERE / "rhino_compat.js").read_text(encoding="utf-8")
_JSOUP_OBJECTS = (_HERE / "jsoup_objects.js").read_text(encoding="utf-8")

# legado 响应/MAP 对象外形（StrResponse / java.util.Map）。Python 桥只能跨边界
# 传标量，这里在 JS 侧把 JSON 串还原成带 `.body()` / `.raw().request().url()` /
# `.get(k)` 的对象，书源才不用改。须在 rhino_compat 之后、jsLib 之前注入。
_LEGADO_OBJECTS = (_HERE / "legado_objects.js").read_text(encoding="utf-8")
_JAVA_RUNTIME = (_HERE / "java_runtime.js").read_text(encoding="utf-8")

# java.base64DecodeToByteArray 的 JS 侧实现（覆盖 Python 桥）。
# 番茄书源的 device_register 用 `okhttpPost(url, java.base64DecodeToByteArray(b64), h)`
# 把 base64 的 gzip 字节还原成请求体再 POST 给签名回收站。Python 桥直接
# `return list(bytes)`——quickjs 桥**不能把 Python list 转成 JS 数组**
# （InternalError: Can not convert Python result to JS），于是这个吐数组的调用
# 一求值必炸，device_register 的 catch 再包一层就成了 "network error"。这里在
# JS 侧用纯 JS 解码 base64，返回 JS number 数组；httpRequest 桥拿到该数组后
# 再还原成字节。
_B64_BYTES_JS = r"""
var __vB64Tab = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
var __vB64Map = {};
(function () { for (var i = 0; i < 64; i++) __vB64Map[__vB64Tab.charAt(i)] = i; })();
function __vB64ToBytes(b64) {
    var s = String(b64 == null ? "" : b64).replace(/=+$/, "");
    var out = [], buffer = 0, bits = 0, i, v;
    for (i = 0; i < s.length; i++) {
        v = __vB64Map[s.charAt(i)];
        if (v === undefined) continue;
        buffer = (buffer << 6) | v;
        bits += 6;
        if (bits >= 8) { bits -= 8; out.push((buffer >> bits) & 0xFF); }
    }
    return out;
}
if (typeof java !== "undefined" && java) java.base64DecodeToByteArray = __vB64ToBytes;
"""

_engine_name: str | None = None
_shared_js_lib_cache: dict[str, str] = {}
_shared_js_lib_lock = threading.Lock()


def _default_ajax_timeout() -> float:
    """JS 层 java.ajax/connect 的默认请求超时（秒），缺省 45s。

    legado 的 java.ajax 不带超时（阻塞直到响应），而 book 源预热/签名端点
    远慢于常规抓取；独立超时比通用 ``request_timeout`` 更宽，避免番茄等
    书源在发现页预热时误报 ``The read operation timed out``。
    """
    try:
        from ..core.config import settings

        val = getattr(settings, "js_ajax_timeout", 45.0)
        return float(val) if val else 45.0
    except Exception:  # noqa: BLE001
        return 45.0


def _quickjs_available() -> bool:
    """Whether the sole supported JavaScript runtime is importable."""
    try:
        importlib.import_module("quickjs")  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def detect_engine() -> str | None:
    """Return ``quickjs`` when installed, otherwise ``None``."""
    global _engine_name
    if _engine_name != "quickjs":
        _engine_name = "quickjs" if _quickjs_available() else None
    return _engine_name


def list_engines() -> dict:
    """Return the installation state of the sole QuickJS runtime."""
    try:
        current = detect_engine()
    except Exception:  # noqa: BLE001
        current = None
    return {
        "requested": "quickjs",
        "current": current,
        "items": [
            {
                "key": "quickjs",
                "title": "QuickJS",
                "installed": _quickjs_available(),
                "current": current == "quickjs",
            }
        ],
    }


def _quickjs_callback(fn: Callable[..., Any]) -> Callable[..., str]:
    """Receive JSON prepared by JS, never serialize live JS objects in Python.

    Calling QuickJS Object.json() inside a host callback can evaluate toJSON
    methods which enter another host callback and abort the native runtime.
    """

    def callback(payload: str) -> str:
        try:
            args = json.loads(payload)
            if not isinstance(args, list):
                raise ValueError("Host arguments must be an array")
            return json.dumps({"value": _to_jsonable(fn(*args))}, ensure_ascii=True)
        except Exception as exc:  # Host failures must be thrown on the JS side.
            return json.dumps(
                {"error": str(exc), "name": type(exc).__name__}, ensure_ascii=True
            )

    return callback


def _fetch_shared_js_lib(url: str) -> str:
    """Download and cache one remote library from a Legado jsLib JSON map."""
    with _shared_js_lib_lock:
        cached = _shared_js_lib_cache.get(url)
        if cached is not None:
            return cached

        from .net import fetch_sync

        response = fetch_sync(url)
        body = response.body or ""
        if response.error or not response.ok or not body.strip():
            detail = response.error or f"HTTP {response.status}"
            raise FetchError(f"下载 jsLib 失败（{url}）：{detail}", response.status)
        _shared_js_lib_cache[url] = body
        return body


def source_js_lib(source: Any) -> str:
    """The book-source ``jsLib`` (legado SharedJsScope) bound into rule JS.

    Legado accepts either inline JavaScript or a JSON name-to-URL map.  Map
    values are downloaded once and evaluated in declaration order in the same
    shared scope, so functions defined there are callable from any rule JS.

    The text is passed through :func:`rhino_dialect.normalize_js_lib` first:
    Rhino gives ``const``/``let`` script scope, so names declared inside a
    ``with (...) { ... }`` block stay visible afterwards; ES engines give them
    block scope and the names disappear. See that module for details.
    """
    if isinstance(source, dict):
        lib = source.get("jsLib")
        if isinstance(lib, str) and lib.strip():
            raw = lib.strip()
            try:
                remote_map = json.loads(raw)
            except (TypeError, ValueError):
                remote_map = None
            if isinstance(remote_map, dict):
                scripts = [
                    _fetch_shared_js_lib(str(value))
                    for value in remote_map.values()
                    if str(value).startswith(("http://", "https://"))
                ]
                raw = "\n;\n".join(scripts)
            try:
                return normalize_js_lib(raw)
            except Exception:  # noqa: BLE001 - 方言改写失败就用原文，不让书源整体失效
                return raw
    return ""


class JavaBridge:
    """Bound as ``java`` inside rule scripts."""

    def __init__(
        self, owner: Any = None, base_url: str = "", source: dict | None = None
    ):
        self._owner = owner  # AnalyzeRule / AnalyzeUrl for delegation
        self.base_url = base_url
        self._explicit_source = source if isinstance(source, dict) else None
        self._cache: dict[str, str] = {}
        self._file_handles: dict[str, Path] = {}

    # ---------------------------------------------------------- rule access
    def getString(self, rule: str, m_content=None, isUrl: bool = False) -> str:
        if self._owner is None or not hasattr(self._owner, "get_string"):
            raise RuleErrorNotAvailable("java.getString 需要 AnalyzeRule 上下文")
        return self._owner.get_string(rule, m_content=m_content, is_url=bool(isUrl))

    def getStringList(self, rule: str, m_content=None, isUrl: bool = False) -> str:
        """``java.getStringList`` 返回 JS Array。

        QuickJS 不能把 Python list 跨边界传给 JS（"Can not convert Python
        result to JS"），因此返回 JSON 字符串，由 ``legado_objects.js`` 还原
        成真正的 JS 数组（``.length``、下标访问可用）。
        """
        if self._owner is None or not hasattr(self._owner, "get_string_list"):
            raise RuleErrorNotAvailable("java.getStringList 需要 AnalyzeRule 上下文")
        return json.dumps(
            self._owner.get_string_list(rule, m_content=m_content, is_url=bool(isUrl))
            or [],
            ensure_ascii=False,
        )

    def getElements(self, rule: str) -> list:
        if self._owner is None or not hasattr(self._owner, "get_elements"):
            raise RuleErrorNotAvailable("java.getElements 需要 AnalyzeRule 上下文")
        # QuickJS callbacks cannot return Python lists/dicts.  The JS-side
        # legado object prelude restores this JSON payload to an array.
        return json.dumps(
            [_to_jsonable(e) for e in self._owner.get_elements(rule)],
            ensure_ascii=False,
        )

    def getElement(self, rule: str):
        if self._owner is None or not hasattr(self._owner, "get_element"):
            raise RuleErrorNotAvailable("java.getElement 需要 AnalyzeRule 上下文")
        el = self._owner.get_element(rule)
        return json.dumps(_to_jsonable(el), ensure_ascii=False)

    def setContent(self, content: Any, base_url: Any = None) -> str:  # noqa: N802
        """Mirror Legado's mutable rule content for JS-built result fragments."""
        if self._owner is not None and hasattr(self._owner, "set_content"):
            url = str(base_url) if base_url not in (None, "") else None
            self._owner.set_content(content, url)
        return str(content or "")

    def jsoupDom(self, operation: str, args: list) -> Any:
        from .jsoup_dom import JsoupDom

        if not hasattr(self, "_jsoup_dom"):
            self._jsoup_dom = JsoupDom()
        return self._jsoup_dom.invoke(operation, args)

    def jsoup(self, markup: Any, operation: Any, argument: Any = "") -> Any:
        """Small ``org.jsoup.Jsoup`` bridge used by Rhino-style source JS.

        QuickJS cannot receive lxml elements from Python directly.  The Rhino
        compatibility layer therefore represents an Element by its outer HTML
        and calls this method for the handful of Jsoup APIs commonly used by
        sources: ``select``, ``text``, ``attr`` and ``hasClass``.
        """
        from .analyzer_css import _css_select, _outer_html, _text, parse_doc

        try:
            element = parse_doc(str(markup or ""))
            op = str(operation or "")
            if op == "select":
                selector = str(argument or "")
                # Jsoup accepts an unquoted attribute value containing ``:``
                # (for example ``meta[property=og:novel:book_name]``), while
                # cssselect requires it to be quoted.
                selector = re.sub(
                    r"(\[[^=\]]+=)([^\]'\"]+)(\])",
                    lambda match: (
                        match.group(1)
                        + '"'
                        + match.group(2).strip()
                        + '"'
                        + match.group(3)
                    ),
                    selector,
                )
                selected = _css_select(element, selector)
                return json.dumps(
                    [_outer_html(item) for item in selected],
                    ensure_ascii=False,
                )
            # ``parse_doc('<a href=...>')`` creates an html/body document.
            # A Jsoup Element reconstructed from its outer HTML must point at
            # that sole child, rather than the synthetic html root.
            candidates = (
                element.xpath("./head/* | ./body/*")
                if getattr(element, "tag", None) == "html"
                else []
            )
            if len(candidates) == 1:
                element = candidates[0]
            if op == "text":
                return _text(element)
            if op == "ownText":
                # Jsoup ownText：仅元素自身的直接文本（不含子元素文本）。
                # xpath("./text()") 返回 smart string，须用 str() 取值
                # （其 .text 属性恒为 None）。
                parts = [str(node).strip() for node in element.xpath("./text()")]
                return " ".join(p for p in parts if p)
            if op == "html":
                # Jsoup html()：元素的内部 HTML（不含外层标签）
                children = (
                    element.xpath("./head/* | ./body/*")
                    if getattr(element, "tag", None) == "html"
                    else list(element)
                )
                inner = "".join(_outer_html(child) for child in children)
                return inner
            if op == "children":
                children = (
                    element.xpath("./head/* | ./body/*")
                    if getattr(element, "tag", None) == "html"
                    else list(element)
                )
                return json.dumps(
                    [_outer_html(child) for child in children],
                    ensure_ascii=False,
                )
            if op == "attr":
                return element.get(str(argument or ""), "")
            if op == "attrSet":
                name, value = json.loads(str(argument))
                element.set(str(name), str(value))
                return _outer_html(element)
            if op == "hasClass":
                return str(argument or "") in element.get("class", "").split()
        except Exception:  # noqa: BLE001 - Jsoup returns an empty result on bad HTML/CSS
            pass
        return "[]" if str(operation or "") == "select" else ""

    # -------------------------------------------------------------- network
    def _owner_source(self) -> dict | None:
        if isinstance(self._explicit_source, dict):
            return self._explicit_source
        src = getattr(self._owner, "source", None)
        return src if isinstance(src, dict) else None

    def _fetch_analyze_url(
        self,
        url_str: str,
        call_timeout=None,
        headers=None,
        skip_rate_limit: bool = False,
        expand_url: bool = True,
    ) -> Any:
        """java.ajax/connect honor legado's `url,{option-json}` syntax by
        routing through AnalyzeUrl (charset / headers / method / body).

        AnalyzeUrl 对 ``@js:`` / ``{{}}`` URL 规则的求值走独立的 eval_js
        （一次性上下文），因此看不到书源 jsLib 里的函数。番茄书源把
        ``xGod()`` 定义在 jsLib 里、再让二级 URL 规则调用它，缺了 jsLib
        就会 ``ReferenceError: 'xGod' is not defined``。URL 以 ``@js:``
        开头时先把规则在当前上下文里展开成最终 URL。
        """
        from .analyze_url import AnalyzeUrl
        from .net import fetch_sync_ex

        aurl = AnalyzeUrl(
            self._expand_js_url(url_str) if expand_url else url_str,
            base_url=self.base_url or url_str.split(",")[0],
            source=self._owner_source(),
            header_map_f=headers,
        )
        spec = aurl.spec()
        timeout = (
            float(call_timeout) / 1000 if call_timeout else _default_ajax_timeout()
        )
        if spec.web_view and not spec.type:
            from .browser_host import browser_host
            from .net import StrResponse, _rate_limiter

            host = browser_host()
            if not host.enabled():
                return StrResponse(
                    spec.url, "", status=0, error="该 URL 需要启用 WebView 插件"
                )
            if not skip_rate_limit:
                _rate_limiter.acquire_blocking(spec.source_key, spec.concurrent_rate)
            return host.render_request(spec, timeout)
        return fetch_sync_ex(
            spec.url,
            method=spec.method,
            headers=spec.headers,
            body=spec.body,
            charset=spec.charset,
            timeout=timeout,
            retries=spec.retry,
            cookie_jar=spec.cookie_jar,
            proxy=spec.proxy,
            rate_key=spec.source_key or None,
            rate="" if skip_rate_limit else spec.concurrent_rate,
            resp_type=spec.type,
        )

    def _expand_js_url(self, url_str: str) -> str:
        """把 ``@js:…`` URL 规则在**当前 JS 上下文**里求值成最终 URL。

        当前上下文带有书源 jsLib（xGod / device_register 等），而
        AnalyzeUrl 的一次性 eval_js 没有。仅对纯 ``@js:`` 规则生效，
        其余（含 ``{{}}``、``,{options}``）原样返回交给 AnalyzeUrl。
        """
        text = str(url_str or "")
        stripped = text.lstrip()
        if not stripped.startswith("@js:"):
            return text
        # 尾部可能有 ",{option-json}" —— 先剥下来，求值后再拼回
        from .analyze_url import PARAM_PATTERN

        m = PARAM_PATTERN.search(text)
        option = text[m.start() :] if m else ""
        rule = (text[: m.start()] if m else text).strip()
        if not rule.startswith("@js:"):
            return text
        try:
            code = normalize_eval_leak(rule[4:])
            out = self._owner_eval(code)
        except Exception:  # noqa: BLE001
            return text
        if out is None:
            return text
        return f"{out}{option}"

    def _owner_eval(self, code: str) -> Any:
        """在宿主上下文里求值；宿主不存在时自建一个带 jsLib 的上下文。

        ``@js:`` URL 规则常调用 jsLib 里的函数（番茄书源的 ``xGod()``），
        一次性 eval_js 上下文没有 jsLib，会 ``ReferenceError``。这里退而
        求其次：，用当前书源再建一个 JsEvaluator（自带 jsLib）来求值，
        并在实例内缓存，避免同一条规则反复重建上下文。
        """
        ev = getattr(self._owner, "_js_evaluator", None)
        if ev is not None:
            try:
                return ev.eval(code)
            except Exception:  # noqa: BLE001
                return None
        cached = getattr(self, "_url_evaluator", None)
        if cached is None:
            try:
                from .source_bridge import bridges_for

                src = self._owner_source() or {}
                cached = JsEvaluator(
                    {
                        "__bridge__": JavaBridge(
                            owner=None, base_url=self.base_url, source=src
                        ),
                        "source": src,
                        "cookie": {},
                        "cache": {},
                        "book": None,
                        "result": None,
                        "baseUrl": self.base_url,
                        "__ns__": bridges_for(src),
                    }
                )
            except Exception:  # noqa: BLE001
                return None
            self._url_evaluator = cached  # type: ignore[attr-defined]
        try:
            return cached.eval(code)
        except Exception:  # noqa: BLE001
            return None

    def ajax(self, url, call_timeout=None) -> str:
        url_str = url[0] if isinstance(url, list) else str(url)
        try:
            resp = self._fetch_analyze_url(url_str, call_timeout)
        except Exception:  # noqa: BLE001
            return self._ajax_failed(url_str, None)
        # net 层失败时不抛异常，而是回一个带 error 的 StrResponse、body 里
        # 塞中文错误描述。legado 的 ajax 失败返回 null（JsExtensions 用
        # runCatching 吞异常），书源普遍以 ``!res`` / ``res == null`` 判断
        # 是否拿到数据；把错误文本当正文返回会让 ``JSON.parse(res)`` 抛
        # SyntaxError，掩盖真实原因。
        if getattr(resp, "error", None) or (getattr(resp, "status", 200) == 0):
            return self._ajax_failed(url_str, resp)
        return resp.body

    def _ajax_failed(self, url_str: str, resp: Any) -> str:
        """legado 语义：ajax 失败返回空串（JS 侧读作 falsy）。"""
        detail = getattr(resp, "error", None) or (
            resp.body if resp is not None else None
        )
        if detail:
            self.log(f"[ajax] {url_str[:120]} failed: {detail}")
        return ""

    def ajaxAll(self, urls, skipRateLimit: bool = False) -> str:
        """legado returns ``Array<StrResponse>``; JS wraps them into objects.

        Python bridges cannot hand a ``list`` across to quickjs
        ("Can not convert Python result to JS"), so this returns a JSON string
        that ``legado_objects.js`` turns into objects exposing ``.body()``.

        URLs are normalized to strings: sources pass ``@js:`` rule strings
        (and sometimes arrays) here, and legado's ``ajaxAll`` takes
        ``Array<String>``.
        """
        return self._ajax_many(urls, skip_rate_limit=bool(skipRateLimit))

    def ajaxTestAll(self, urls, timeout: int, skipRateLimit: bool = False) -> str:
        return self._ajax_many(
            urls, call_timeout=timeout, skip_rate_limit=bool(skipRateLimit)
        )

    def _ajax_many(self, urls, *, call_timeout=None, skip_rate_limit=False) -> str:
        from concurrent.futures import ThreadPoolExecutor

        from ..core.config import settings

        # Expand scripts in the owning QuickJS thread before dispatch. QuickJS
        # contexts must never be entered from concurrent request workers.
        expanded = [
            self._expand_js_url(u[0] if isinstance(u, (list, tuple)) and u else str(u))
            for u in (urls if isinstance(urls, (list, tuple)) else [urls])
        ]

        def one(u_str):
            try:
                resp = self._fetch_analyze_url(
                    u_str,
                    call_timeout,
                    skip_rate_limit=skip_rate_limit,
                    expand_url=False,
                )
                return {
                    "url": resp.url,
                    "body": resp.body,
                    "code": resp.status,
                    "headers": resp.headers,
                    "error": resp.error,
                }
            except Exception:  # noqa: BLE001
                return {"url": u_str, "body": "", "code": -1}

        if not expanded:
            return "[]"
        with ThreadPoolExecutor(
            max_workers=min(len(expanded), max(1, settings.parser_concurrency))
        ) as pool:
            out = list(pool.map(one, expanded))
        return json.dumps(out, ensure_ascii=False)

    def post(self, url: str, body: str, headers=None, timeout=None) -> str:
        """Jsoup POST response, including redirect headers, for the JS wrapper."""
        from .net import post_sync

        src = self._owner_source()
        try:
            resp = post_sync(
                url,
                body=body,
                headers=headers if isinstance(headers, dict) else None,
                timeout=float(timeout) / 1000 if timeout else None,
                cookie_jar=src.get("enabledCookieJar") is not False
                if isinstance(src, dict)
                else False,
            )
            return json.dumps(
                {
                    "url": resp.url,
                    "body": resp.body,
                    "code": resp.status,
                    "headers": resp.headers,
                    "message": resp.error or "",
                    "method": "POST",
                },
                ensure_ascii=False,
            )
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {
                    "url": str(url),
                    "body": "",
                    "code": -1,
                    "headers": {},
                    "message": str(exc),
                    "method": "POST",
                },
                ensure_ascii=False,
            )

    def connect(self, urlStr: str, header=None, callTimeout=None) -> str:
        """legado returns a ``StrResponse``; JSON string for the JS wrapper.

        Sources use ``java.connect(url).raw().request().url()`` to read the
        final URL after redirects, so the resolved ``url`` is included.
        """
        try:
            if isinstance(header, str):
                try:
                    header = json.loads(header)
                except ValueError:
                    header = None
            resp = self._fetch_analyze_url(
                urlStr,
                callTimeout,
                headers=header if isinstance(header, dict) else None,
            )
            return json.dumps(
                {"url": resp.url, "body": resp.body, "code": resp.status},
                ensure_ascii=False,
            )
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {"url": urlStr, "body": "", "code": -1, "error": str(exc)},
                ensure_ascii=False,
            )

    def head(self, url: str, headers=None, timeout=None) -> str:
        """Legado ``java.head`` returning a JS-wrapped ``StrResponse``."""
        from .net import fetch_sync_ex

        src = self._owner_source()
        try:
            response = fetch_sync_ex(
                str(url),
                method="HEAD",
                headers=headers if isinstance(headers, dict) else None,
                timeout=float(timeout) / 1000 if timeout else None,
                cookie_jar=src.get("enabledCookieJar") is not False
                if isinstance(src, dict)
                else False,
                # jsoup Connection 默认不跟随重定向
                follow_redirects=False,
            )
            return json.dumps(
                {
                    "url": response.url,
                    "body": response.body,
                    "code": response.status,
                    "headers": response.headers,
                    "message": response.error or "",
                    "method": "HEAD",
                },
                ensure_ascii=False,
            )
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {
                    "url": str(url),
                    "body": "",
                    "code": -1,
                    "headers": {},
                    "message": str(exc),
                    "method": "HEAD",
                },
                ensure_ascii=False,
            )

    def importScript(self, path: str) -> str:
        """Load a remote script with Legado's URL-keyed CacheManager semantics."""
        url = str(path or "").strip()
        if not url.startswith(("http://", "https://")):
            raise RuleErrorNotAvailable("java.importScript 仅支持 HTTP(S) 远程脚本")

        from . import source_state
        from .net import fetch_sync

        key = self.md5Encode16(url)
        cached = source_state.cache_get(key)
        if cached:
            return cached
        response = fetch_sync(url)
        body = response.body or ""
        if response.error or not response.ok or not body.strip():
            detail = response.error or f"HTTP {response.status}"
            raise RuleErrorNotAvailable(f"{url} 内容获取失败：{detail}")
        source_state.cache_put(key, body)
        return body

    # ---------------------------------------------------------------- cache
    def get(self, key, headers=None, timeout=None) -> str:
        """``java.get`` 两个重载：变量 get 与 HTTP get。

        legado 里 ``java`` 即 AnalyzeRule 本身：单参非 URL 的 ``get(key)``
        走 AnalyzeRule 变量链（chapter/book/ruleData/source，见
        :meth:`app.legado_rule.analyze_rule.AnalyzeRule.get`）；
        URL 形态仍走 HTTP（保留本项目对 ``java.get(url)`` 的 StrResponse
        扩展语义，由 legado_objects.js 包装）。
        """
        target = str(key)
        if not target.startswith(("http://", "https://")):
            owner_get = getattr(self._owner, "get", None)
            if owner_get is not None and callable(owner_get):
                return str(owner_get(target) or "")
            return self._cache.get(target, "")

        from .net import fetch_sync_ex

        src = self._owner_source()
        try:
            response = fetch_sync_ex(
                target,
                method="GET",
                headers=headers if isinstance(headers, dict) else None,
                timeout=float(timeout) / 1000 if timeout else None,
                cookie_jar=src.get("enabledCookieJar") is not False
                if isinstance(src, dict)
                else False,
                # legado java.get 走 jsoup Connection：默认不跟随重定向
                follow_redirects=False,
            )
            return json.dumps(
                {
                    "url": response.url,
                    "body": response.body,
                    "code": response.status,
                    "headers": response.headers,
                    "message": response.error or "",
                    "method": "GET",
                },
                ensure_ascii=False,
            )
        except Exception as exc:  # noqa: BLE001
            return json.dumps(
                {
                    "url": target,
                    "body": "",
                    "code": -1,
                    "headers": {},
                    "message": str(exc),
                    "method": "GET",
                },
                ensure_ascii=False,
            )

    def put(self, key, value) -> str:
        """``java.put``：委托宿主 AnalyzeRule 的变量链（参考里 java 即
        AnalyzeRule）；无宿主上下文时退回实例 KV（旧行为）。"""
        owner_put = getattr(self._owner, "put", None)
        if owner_put is not None and callable(owner_put):
            return str(owner_put(str(key), str(value)))
        self._cache[str(key)] = str(value)
        return str(value)

    def cacheGet(self, key) -> str:
        """legado 的 ``cache`` 是 CacheManager（全局 KV），不是规则变量。"""
        from . import source_state

        return source_state.cache_get(str(key))

    def cachePut(self, key, value) -> str:
        from . import source_state

        return source_state.cache_put(str(key), str(value))

    def delete(self, key) -> None:
        from . import source_state

        source_state.cache_delete(str(key))

    # --------------------------------------------------------------- crypto
    def md5Encode(self, s) -> str:
        return hashlib.md5(str(s).encode("utf-8")).hexdigest()

    def md5Encode16(self, s) -> str:
        return self.md5Encode(s)[8:-8]

    def base64Encode(self, s) -> str:
        return base64.b64encode(str(s).encode("utf-8")).decode()

    def _bytesBase64Encode(self, value) -> str:
        from .symmetric_crypto import coerce_bytes

        return base64.b64encode(coerce_bytes(value)).decode("ascii")

    def base64Decode(self, s) -> str:
        raw = str(s).strip()
        pad = raw + "=" * (-len(raw) % 4)
        try:
            return base64.b64decode(pad).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            try:
                return base64.urlsafe_b64decode(pad + "==").decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                return ""

    def base64DecodeToByteArray(self, s):
        raw = str(s).strip() + "=" * (-len(str(s).strip()) % 4)
        return list(base64.b64decode(raw))

    def chacha20Poly1305(self, mode, key, nonce, data) -> str:
        from Crypto.Cipher import ChaCha20_Poly1305

        from .symmetric_crypto import coerce_bytes

        cipher = ChaCha20_Poly1305.new(key=coerce_bytes(key), nonce=coerce_bytes(nonce))
        data = coerce_bytes(data)
        if int(mode) == 2:
            if len(data) < 16:
                raise ValueError("ChaCha20-Poly1305 密文缺少认证标签")
            output = cipher.decrypt_and_verify(data[:-16], data[-16:])
        elif int(mode) == 1:
            ciphertext, tag = cipher.encrypt_and_digest(data)
            output = ciphertext + tag
        else:
            raise ValueError("不支持的 Cipher 模式")
        return json.dumps([b - 256 if b > 127 else b for b in output])

    def aesBase64DecodeToString(
        self, data, key, transformation="AES/ECB/PKCS7Padding", iv=""
    ) -> str:
        """Legado/JCA-compatible AES Base64 decoder used by encrypted rules."""
        from .aes_compat import decrypt

        parts = str(transformation or "AES/ECB/PKCS7Padding").upper().split("/")
        if not parts or parts[0] != "AES":
            raise RuleErrorNotAvailable(f"不支持的对称解密算法：{transformation}")
        mode = parts[1] if len(parts) > 1 else "ECB"
        padding = parts[2] if len(parts) > 2 else "PKCS7PADDING"
        raw = str(data or "").strip()
        raw += "=" * (-len(raw) % 4)
        decrypted = decrypt(
            base64.b64decode(raw),
            str(key or "").encode("utf-8"),
            mode=mode,
            iv=str(iv or "").encode("utf-8"),
            unpad=padding in {"PKCS5PADDING", "PKCS7PADDING"},
        )
        return decrypted.decode("utf-8")

    def hexDecodeToString(self, h) -> str:
        try:
            return bytes.fromhex(str(h)).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""

    def hexDecodeToByteArray(self, value) -> str:
        return json.dumps(
            [byte if byte < 128 else byte - 256 for byte in bytes.fromhex(str(value))]
        )

    def hexEncodeToString(self, s) -> str:
        return str(s).encode("utf-8").hex()

    # ----------------------------------------------------- 对称加密（T5）
    # 契约：MD3 SymmetricCryptoAndroid/JsEncodeUtils。对象 API 由
    # legado_objects.js 门面包装：python 侧 createSymmetricCrypto 返回
    # handle 串，JS 侧闭包还原对象外形；字节数组以 JSON 数字数组跨桥。
    def createSymmetricCrypto(self, transformation, key=None, iv=None) -> str:
        from .symmetric_crypto import create_symmetric

        try:
            return create_symmetric(transformation, key, iv)
        except RuntimeError as exc:
            raise RuleErrorNotAvailable(str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise RuleError(f"createSymmetricCrypto 参数错误: {exc}") from exc

    def symSetIv(self, handle, iv) -> None:
        from . import symmetric_crypto

        symmetric_crypto.set_symmetric_iv(str(handle), iv)

    def symEncrypt(self, handle, data, charset=None) -> str:
        """返回 JSON 字节数组（JS 门面还原真数组）。"""
        from .symmetric_crypto import _data_bytes, get_symmetric

        try:
            crypto = get_symmetric(str(handle))
        except RuntimeError as exc:
            raise RuleErrorNotAvailable(str(exc)) from exc
        raw = _data_bytes(data, charset)
        return json.dumps(list(crypto.encrypt(raw)))

    def symEncryptBase64(self, handle, data, charset=None) -> str:
        from .symmetric_crypto import _data_bytes, get_symmetric

        return get_symmetric(str(handle)).encrypt_base64(_data_bytes(data, charset))

    def symEncryptHex(self, handle, data, charset=None) -> str:
        from .symmetric_crypto import _data_bytes, get_symmetric

        return get_symmetric(str(handle)).encrypt_hex(_data_bytes(data, charset))

    def symEncryptStr(self, handle, data, charset=None) -> str:
        """MD3 encryptStr：密文按 UTF-8 直转 String（失败替换）。"""
        from .symmetric_crypto import _data_bytes, get_symmetric

        return (
            get_symmetric(str(handle))
            .encrypt(_data_bytes(data, charset))
            .decode("utf-8", "replace")
        )

    def symDecrypt(self, handle, data) -> str:
        """data 可为字节数组/十六进制串/Base64 串 → JSON 字节数组。"""
        from .symmetric_crypto import get_symmetric

        crypto = get_symmetric(str(handle))
        raw = (
            crypto.decrypt_str_auto(str(data))
            if isinstance(data, str)
            else crypto.decrypt(data)
        )
        return json.dumps(list(raw))

    def symDecryptStr(self, handle, data) -> str:
        from .symmetric_crypto import get_symmetric

        crypto = get_symmetric(str(handle))
        return (
            crypto.decrypt_str(data)
            if isinstance(data, str)
            else crypto.decrypt(data).decode("utf-8", "replace")
        )

    def symDecryptHex(self, handle, data) -> str:
        from .symmetric_crypto import base64_to_bytes, get_symmetric

        crypto = get_symmetric(str(handle))
        raw = (
            crypto.decrypt(base64_to_bytes(str(data)))
            if isinstance(data, str)
            else crypto.decrypt(data)
        )
        return json.dumps(list(raw))

    def symDecryptBase64(self, handle, data) -> str:
        from .symmetric_crypto import base64_to_bytes, get_symmetric

        crypto = get_symmetric(str(handle))
        raw = (
            crypto.decrypt(base64_to_bytes(str(data)))
            if isinstance(data, str)
            else crypto.decrypt(data)
        )
        return json.dumps(list(raw))

    # ----------------------------------------------------- 摘要与 HMAC（T5）
    def digestHex(self, data, algorithm="MD5") -> str:
        from .symmetric_crypto import digest_hex

        return digest_hex(data, algorithm)

    def digestBase64Str(self, data, algorithm="MD5") -> str:
        from .symmetric_crypto import digest_base64

        return digest_base64(data, algorithm)

    def HMacHex(self, data, algorithm, key) -> str:
        from .symmetric_crypto import hmac_hex

        return hmac_hex(data, algorithm, key)

    def HMacBase64(self, data, algorithm, key) -> str:
        from .symmetric_crypto import hmac_base64

        return hmac_base64(data, algorithm, key)

    # --------------------------------------------- 对称加密直呼旧方法（T5）
    # MD3 JsEncodeUtils 的 aes*/des*/tripleDES* 直呼族，全部委托
    # createSymmetricCrypto（data 为 String 时走 hex/Base64 自动识别）。
    def _direct_sym(self, transformation, key, iv):

        return self.createSymmetricCrypto(transformation, key, iv)

    def aesDecodeToByteArray(self, data, key, transformation, iv) -> str:
        return self.symDecrypt(self._direct_sym(transformation, key, iv), data)

    def aesDecodeToString(self, data, key, transformation, iv) -> str:
        return self.symDecryptStr(self._direct_sym(transformation, key, iv), data)

    def aesDecodeArgsBase64Str(self, data, key, mode, padding, iv) -> str:
        return self.aesDecodeToString(data, key, f"AES/{mode}/{padding}", iv)

    def aesEncodeToByteArray(self, data, key, transformation, iv) -> str:
        return self.symEncrypt(self._direct_sym(transformation, key, iv), data)

    def aesEncodeToString(self, data, key, transformation, iv) -> str:
        return self.symEncryptStr(self._direct_sym(transformation, key, iv), data)

    def aesEncodeToBase64ByteArray(self, data, key, transformation, iv) -> str:
        return self.symEncrypt(self._direct_sym(transformation, key, iv), data)

    def aesEncodeToBase64String(
        self, data, key, transformation="AES/ECB/PKCS7Padding", iv=""
    ) -> str:
        if not isinstance(data, (bytes, bytearray, list, tuple)):
            data = _js_string(data)
        return self.symEncryptBase64(self._direct_sym(transformation, key, iv), data)

    def aesEncodeArgsBase64Str(self, data, key, mode, padding, iv) -> str:
        return self.aesEncodeToBase64String(data, key, f"AES/{mode}/{padding}", iv)

    def desDecodeToString(self, data, key, transformation, iv) -> str:
        return self.symDecryptStr(self._direct_sym(transformation, key, iv), data)

    def desBase64DecodeToString(self, data, key, transformation, iv) -> str:
        return self.symDecryptStr(self._direct_sym(transformation, key, iv), data)

    def desEncodeToString(self, data, key, transformation, iv) -> str:
        return self.symEncryptStr(self._direct_sym(transformation, key, iv), data)

    def desEncodeToBase64String(self, data, key, transformation, iv) -> str:
        return self.symEncryptBase64(self._direct_sym(transformation, key, iv), data)

    def tripleDESDecodeStr(self, data, key, mode, padding, iv) -> str:
        return self.symDecryptStr(
            self._direct_sym(f"DESede/{mode}/{padding}", key, iv), data
        )

    def tripleDESDecodeArgsBase64Str(self, data, key, mode, padding, iv) -> str:
        from .symmetric_crypto import base64_to_bytes

        return self.symDecryptStr(
            self.createSymmetricCrypto(
                f"DESede/{mode}/{padding}",
                base64_to_bytes(str(key)),
                str(iv).encode("utf-8"),
            ),
            data,
        )

    def tripleDESEncodeBase64Str(self, data, key, mode, padding, iv) -> str:
        return self.symEncryptBase64(
            self._direct_sym(f"DESede/{mode}/{padding}", key, iv), data
        )

    def tripleDESEncodeArgsBase64Str(self, data, key, mode, padding, iv) -> str:
        from .symmetric_crypto import base64_to_bytes

        return self.symEncryptBase64(
            self.createSymmetricCrypto(
                f"DESede/{mode}/{padding}",
                base64_to_bytes(str(key)),
                str(iv).encode("utf-8"),
            ),
            data,
        )

    # ----------------------------------------------------- 非对称与签名（T5）
    def createAsymmetricCrypto(self, transformation) -> str:
        from .symmetric_crypto import create_asymmetric

        try:
            return create_asymmetric(transformation)
        except RuntimeError as exc:
            raise RuleErrorNotAvailable(str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise RuleError(f"createAsymmetricCrypto 参数错误: {exc}") from exc

    def asymSetPrivateKey(self, handle, key) -> None:
        from .symmetric_crypto import asym_set_key

        asym_set_key(str(handle), key, private=True)

    def asymSetPublicKey(self, handle, key) -> None:
        from .symmetric_crypto import asym_set_key

        asym_set_key(str(handle), key, private=False)

    def asymEncrypt(self, handle, data, use_public=True) -> str:
        from .symmetric_crypto import asym_encrypt

        return json.dumps(list(asym_encrypt(str(handle), data, bool(use_public))))

    def asymEncryptBase64(self, handle, data, use_public=True) -> str:
        from .symmetric_crypto import asym_encrypt

        return base64.b64encode(
            asym_encrypt(str(handle), data, bool(use_public))
        ).decode("ascii")

    def asymEncryptHex(self, handle, data, use_public=True) -> str:
        from .symmetric_crypto import asym_encrypt

        return asym_encrypt(str(handle), data, bool(use_public)).hex()

    def asymDecrypt(self, handle, data, use_public=False) -> str:
        from .symmetric_crypto import asym_decrypt

        return json.dumps(list(asym_decrypt(str(handle), data, bool(use_public))))

    def asymDecryptStr(self, handle, data, use_public=False) -> str:
        from .symmetric_crypto import asym_decrypt

        return asym_decrypt(str(handle), data, bool(use_public)).decode(
            "utf-8", "replace"
        )

    def asymDecryptBase64(self, handle, data, use_public=False) -> str:
        from .symmetric_crypto import asym_decrypt, base64_to_bytes

        return json.dumps(
            list(
                asym_decrypt(str(handle), base64_to_bytes(str(data)), bool(use_public))
            )
        )

    def asymDecryptHex(self, handle, data, use_public=False) -> str:
        from .symmetric_crypto import asym_decrypt

        return json.dumps(
            list(asym_decrypt(str(handle), bytes.fromhex(str(data)), bool(use_public)))
        )

    def createSign(self, algorithm) -> str:
        from .symmetric_crypto import create_sign

        try:
            return create_sign(algorithm)
        except RuntimeError as exc:
            raise RuleErrorNotAvailable(str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise RuleError(f"createSign 参数错误: {exc}") from exc

    def signSetPrivateKey(self, handle, key) -> None:
        from .symmetric_crypto import sign_set_key

        sign_set_key(str(handle), key, private=True)

    def signSetPublicKey(self, handle, key) -> None:
        from .symmetric_crypto import sign_set_key

        sign_set_key(str(handle), key, private=False)

    def signSign(self, handle, data) -> str:
        from .symmetric_crypto import sign_data

        return json.dumps(list(sign_data(str(handle), data)))

    def signSignHex(self, handle, data) -> str:
        from .symmetric_crypto import sign_data

        return sign_data(str(handle), data).hex()

    def signSignBase64(self, handle, data) -> str:
        from .symmetric_crypto import sign_data

        return base64.b64encode(sign_data(str(handle), data)).decode("ascii")

    def signVerify(self, handle, data, signature) -> bool:
        from .symmetric_crypto import sign_verify

        return sign_verify(str(handle), data, signature)

    # ------------------------------------------------------- 字体反混淆（T5）
    def queryTTF(self, data, use_cache=True):
        """MD3 queryTTF(Any)：url/base64/字节数组 自动判断 + 缓存。

        返回 handle 串（legado_objects.js 门面还原查询对象）；解析失败
        返回 None（与参考一致）。
        """
        from .font_tools import resolve_ttf

        try:
            return resolve_ttf(self, data, bool(use_cache))
        except Exception:  # noqa: BLE001 - 参考实现吞异常返回 null
            return None

    def queryBase64TTF(self, data):
        """MD3 已过时别名：queryTTF(data)。"""
        return self.queryTTF(data)

    def ttfGetGlyfIdByUnicode(self, handle, unicode) -> int:
        from .font_tools import get_ttf

        ttf = get_ttf(str(handle))
        return ttf.get_glyf_id_by_unicode(int(unicode or 0)) if ttf else 0

    def ttfGetGlyfByUnicode(self, handle, unicode):
        from .font_tools import get_ttf

        ttf = get_ttf(str(handle))
        return ttf.get_glyf_by_unicode(int(unicode or 0)) if ttf else None

    def ttfGetUnicodeByGlyf(self, handle, glyph) -> int:
        from .font_tools import get_ttf

        ttf = get_ttf(str(handle))
        return ttf.get_unicode_by_glyf(str(glyph)) if ttf else 0

    def ttfIsBlankUnicode(self, handle, unicode) -> bool:
        from .font_tools import QueryTTF

        return QueryTTF.is_blank_unicode(int(unicode or 0))

    def ttfGetGlyfById(self, handle, glyph_id):
        from .font_tools import get_ttf

        ttf = get_ttf(str(handle))
        return ttf.get_glyf_by_id(int(glyph_id)) if ttf else None

    def ttfGetMap(self, handle, name) -> str:
        from .font_tools import get_ttf

        ttf = get_ttf(str(handle))
        mappings = {
            "unicodeToGlyphId": "unicode_to_glyph_id",
            "unicodeToGlyph": "unicode_to_glyph",
            "glyphToUnicode": "glyph_to_unicode",
        }
        return json.dumps(
            getattr(ttf, mappings[str(name)], {}) if ttf else {}, ensure_ascii=False
        )

    def replaceFont(self, text, error_handle, correct_handle, do_filter=False):
        from .font_tools import get_ttf, replace_font

        return replace_font(
            str(text or ""),
            get_ttf(str(error_handle)),
            get_ttf(str(correct_handle)),
            bool(do_filter),
        )

    # ------------------------------------------------------- 文件工具（T5）
    def cacheFile(self, url, save_time=0) -> str:
        from .file_tools import cache_file

        return cache_file(self, str(url or ""), save_time)

    def downloadFile(self, url_or_content, url=None) -> str:
        from .file_tools import download_file, download_file_hex

        if url is not None:
            # 旧版重载 downloadFile(content:hex, url)
            return download_file_hex(self, url_or_content, url)
        return download_file(self, str(url_or_content or ""))

    def getFileHandle(self, path) -> str:
        """getFile 返回 File 对象：handle 门面（legado_objects.js 还原）。"""
        from .file_tools import resolve_file_path

        resolved = resolve_file_path(str(path or ""))
        digest = hashlib.sha256(str(resolved).encode()).hexdigest()[:16]
        self._file_handles[digest] = resolved
        return digest

    def fileExists(self, handle) -> bool:
        path = self._file_handles.get(str(handle))
        return bool(path and path.exists())

    def filePath(self, handle) -> str:
        path = self._file_handles.get(str(handle))
        return str(path) if path else ""

    def fileLength(self, handle) -> int:
        path = self._file_handles.get(str(handle))
        return path.stat().st_size if path and path.is_file() else 0

    def fileReadAllBytes(self, handle) -> str:
        """返回 JSON 字节数组；不存在返回空数组。"""
        path = self._file_handles.get(str(handle))
        if not path or not path.is_file():
            return "[]"
        return json.dumps(list(path.read_bytes()))

    def fileReadTxt(self, handle) -> str:
        path = self._file_handles.get(str(handle))
        if not path or not path.is_file():
            return ""
        from .file_tools import _decode_text

        return _decode_text(path.read_bytes())

    def readFile(self, path) -> str:
        from .file_tools import read_bytes_resolved

        raw = read_bytes_resolved(str(path or ""))
        return json.dumps(list(raw)) if raw is not None else "[]"

    def readTxtFile(self, path, charset_name=None) -> str:
        from .file_tools import _decode_text, read_bytes_resolved

        raw = read_bytes_resolved(str(path or ""))
        if raw is None:
            return ""
        return _decode_text(raw, str(charset_name) if charset_name else None)

    def deleteFile(self, path) -> bool:
        from .file_tools import delete_path

        try:
            return delete_path(str(path or ""))
        except ValueError:
            return False

    def getTxtInFolder(self, path) -> str:
        from .file_tools import get_txt_in_folder

        try:
            return get_txt_in_folder(str(path or ""))
        except ValueError:
            return ""

    def unzipFile(self, path) -> str:
        from .file_tools import un_archive_file

        return un_archive_file(str(path or ""), "zip")

    def un7zFile(self, path) -> str:
        from .file_tools import un_archive_file

        return un_archive_file(str(path or ""), "7z")

    def unrarFile(self, path) -> str:
        from .file_tools import un_archive_file

        return un_archive_file(str(path or ""), "rar")

    def unArchiveFile(self, path) -> str:
        """按真实容器类型分派（MD3 ArchiveUtils.deCompress 自动识别）。"""
        from .file_tools import resolve_file_path

        try:
            source = resolve_file_path(str(path or ""))
        except ValueError:
            return ""
        magic = source.read_bytes()[:8] if source.is_file() else b""
        if magic[:4] == b"PK\x03\x04":
            return self.unzipFile(path)
        if magic[:6] == b"7z\xbc\xaf\x27\x1c":
            return self.un7zFile(path)
        if magic[:4] in (b"Rar!", b"Rar\x1a"):
            return self.unrarFile(path)
        return ""

    def getZipByteArrayContent(self, url, path) -> str:
        from .file_tools import archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "zip")
        return json.dumps(list(raw)) if raw is not None else "[]"

    def getZipStringContent(self, url, path, charset_name=None) -> str:
        from .file_tools import _decode_text, archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "zip")
        if raw is None:
            return ""
        return _decode_text(raw, str(charset_name) if charset_name else None)

    def getRarByteArrayContent(self, url, path) -> str:
        from .file_tools import archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "rar")
        return json.dumps(list(raw)) if raw is not None else "[]"

    def getRarStringContent(self, url, path, charset_name=None) -> str:
        from .file_tools import _decode_text, archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "rar")
        if raw is None:
            return ""
        return _decode_text(raw, str(charset_name) if charset_name else None)

    def get7zByteArrayContent(self, url, path) -> str:
        from .file_tools import archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "7z")
        return json.dumps(list(raw)) if raw is not None else "[]"

    def get7zStringContent(self, url, path, charset_name=None) -> str:
        from .file_tools import _decode_text, archive_entry_bytes

        raw = archive_entry_bytes(self, str(url or ""), str(path or ""), "7z")
        if raw is None:
            return ""
        return _decode_text(raw, str(charset_name) if charset_name else None)

    # ------------------------------------------------------- 通用工具（T5）
    def strToBytes(self, s, charset=None) -> str:
        """Java String.getBytes：JSON 有符号字节数组（strBytes 别名）。"""
        return self.strBytes(s, charset)

    def bytesToStr(self, b, charset=None) -> str:
        if isinstance(b, str):
            raw = bytes(
                int(x) & 0xFF
                for x in (json.loads(b) if b.strip().startswith("[") else [])
            )
        elif isinstance(b, (list, tuple)):
            raw = bytes(int(x) & 0xFF for x in b)
        elif isinstance(b, (bytes, bytearray)):
            raw = bytes(b)
        else:
            raw = b""
        try:
            return raw.decode(str(charset) if charset else "utf-8")
        except (LookupError, UnicodeError):
            return raw.decode("utf-8", "replace")

    def htmlFormat(self, s) -> str:
        """MD3：HtmlFormatter.formatKeepImg（与 Viewer 正文清洗同一实现）。"""
        from .web_book import format_content_keep_img

        return format_content_keep_img(str(s or ""), self.base_url)

    def toNumChapter(self, s):
        """MD3 toNumChapter：第(.+?)章 中中文数字→阿拉伯数字。"""
        from .utils_tools import string_to_int

        text = str(s or "")
        m = re.search(r"(第)(.+?)(章)", text)
        if m:
            return f"{m.group(1)}{string_to_int(m.group(2))}{m.group(3)}"
        return s

    def toURL(self, url, base_url=None) -> str:
        """MD3 JsURL：返回 JSON {host, origin, pathname, search, searchParams}。

        searchParams 以 JSON 对象跨桥（legado_objects.js 包 .get() 方法）。
        origin 采用标准 ``scheme://host[:port]``（参考实现模板疑为笔误）。
        """
        from .utils_tools import JsUrlData

        data = JsUrlData(str(url or ""), str(base_url) if base_url else None)
        return json.dumps(data.to_dict())

    def randomUUID(self) -> str:
        import uuid

        return str(uuid.uuid4())

    def t2s(self, text) -> str:
        from .chinese_tools import chinese_t2s

        return chinese_t2s(str(text or ""))

    def s2t(self, text) -> str:
        from .chinese_tools import chinese_s2t

        return chinese_s2t(str(text or ""))

    # ------------------------------------------------------------- encoding
    def encodeURI(self, s, encoding="UTF-8") -> str:
        """Legado's Java URLEncoder overloads (form data, not JS encodeURI)."""
        try:
            return urllib.parse.quote_plus(
                _js_string(s), safe="*-._", encoding=_js_string(encoding)
            ).replace("~", "%7E")
        except (LookupError, UnicodeError):
            return ""

    def decodeURI(self, s) -> str:
        return urllib.parse.unquote(str(s))

    def encodeURIComponent(self, s) -> str:
        return urllib.parse.quote(str(s), safe="~-_.!*'()")

    def decodeURIComponent(self, s) -> str:
        return urllib.parse.unquote(str(s))

    def urlEncode(self, s) -> str:
        return urllib.parse.quote_plus(str(s))

    # ------------------------------------------------------------ misc utils
    def log(self, *args) -> None:
        print("[source-js]", *args)

    def timeFormat(self, format_="yyyy-MM-dd HH:mm", tms=None) -> str:
        """兼容 legado 的两种重载。

        legado: ``timeFormat(time: Long)`` —— **毫秒**，固定 ``yyyy/MM/dd HH:mm``
        （AppConst.dateFormat）。本项目旧签名是 ``timeFormat(format, time)``
        且按秒解释。书源两种写法都在用，按首参类型嗅探，再把毫秒 → 秒
        （毫秒值直接喂 localtime 会抛 OSError: Invalid argument）。
        """
        if isinstance(format_, (int, float)) and not isinstance(format_, bool):
            t = float(format_) / 1000
            format_ = "yyyy/MM/dd HH:mm"
        else:
            t = time.time() if tms in (None, "") else _as_seconds(tms)
        return self._strftime(t, format_, utc=False)

    def timeFormatNS(self, tns=None, format_="yyyy-MM-dd HH:mm") -> str:
        t = time.time() if tns in (None, "") else _as_seconds(tns)
        return self._strftime(t, format_, utc=False)

    def timeFormatUTC(
        self, tms: Any = None, format_: str = "yyyy-MM-dd HH:mm", sh: Any = 0
    ) -> str:
        """legado ``timeFormatUTC(time: Long, format: String, sh: Int)``。

        ``sh`` 是 SimpleTimeZone 的原始偏移，单位毫秒。时间也以毫秒传入。
        """
        if isinstance(format_, (int, float)) and not isinstance(format_, bool):
            # 兼容 timeFormatUTC(format, tms) 这类反序写法
            format_, tms = tms, format_
        t = time.time() if tms in (None, "") else float(tms) / 1000
        t += float(sh or 0) / 1000
        return self._strftime(t, format_, utc=True)

    @staticmethod
    def _strftime(t: float, format_: Any, utc: bool) -> str:
        fmt = (
            str(format_ or "yyyy-MM-dd HH:mm")
            .replace("yyyy", "%Y")
            .replace("MM", "%m")
            .replace("dd", "%d")
            .replace("HH", "%H")
            .replace("mm", "%M")
            .replace("ss", "%S")
        )
        # Windows C time functions reject some pre-epoch timestamps. Date
        # arithmetic also avoids guessing milliseconds from magnitude.
        from datetime import datetime, timedelta, timezone

        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        year_shift = 0
        try:
            dt = epoch + timedelta(seconds=t)
        except OverflowError:
            # java.util.Date permits years beyond datetime's 1..9999 range.
            # Gregorian month/day/weekdays repeat every 400 years. Format a
            # representative cycle, then restore the actual era year.
            anchor = datetime(2000, 1, 1, tzinfo=timezone.utc)
            cycles, remainder = divmod(
                t - (anchor - epoch).total_seconds(), 146097 * 86400
            )
            dt = anchor + timedelta(seconds=remainder)
            year_shift = int(cycles) * 400
        if not utc:
            dt = dt.astimezone()
        year = dt.year + year_shift
        fmt = fmt.replace("%Y", f"{year if year > 0 else 1 - year:04d}")
        return dt.strftime(fmt)

    def androidId(self) -> str:
        return "viewer-web-android-id"

    def getAndroidId(self) -> str:
        return self.androidId()

    def getPackageName(self) -> str:
        return "io.viewer.web"

    def getSource(self):
        return _to_jsonable(self._owner_source())

    def getTag(self):
        from .source_bridge import SourceBridge

        source = self._owner_source()
        return SourceBridge(source).getTag() if source else None

    # --------------------------------------------------- host-UI / 能力桩
    # 以下方法在 legado 里是 Android 侧能力（Toast / 打开页面 / 刷新发现 /
    # 主题配置 / WebView）。服务端没有宿主 UI，按「不抛异常、尽量可观察」的
    # 原则桩掉：缺一个就足以让整条规则 TypeError 中断（番茄书源每条规则
    # 都调 java.toast / java.longToast）。
    def toast(self, *args) -> None:
        self.log("[toast]", *args)

    def longToast(self, *args) -> None:
        self.log("[longToast]", *args)

    def searchBook(self, key: Any = "", searchScope: Any = None) -> None:
        """legado: RssJsExtensions.searchBook —— 服务端无法直接跳搜索页。

        记录到日志即可；番茄书源在「点击书籍标签」时用它重新搜索。
        """
        self.log("[searchBook]", key, searchScope)

    def open(
        self, name: Any = "", url: Any = None, title: Any = None, origin: Any = None
    ) -> None:
        """legado: RssJsExtensions.open —— 打开宿主页面（这里是登录页）。"""
        self.log("[open]", name, url, title, origin)

    def _browser_result(self, html, url, js, **options) -> str:
        from .analyze_url import AnalyzeUrl
        from .browser_host import browser_host

        source = self._owner_source() or {}
        target = str(url or self.base_url or source.get("bookSourceUrl") or "")
        headers = AnalyzeUrl(target, source=source).spec().headers if target else {}
        response = browser_host().render_inline(
            target,
            html=str(html or ""),
            js=str(js or ""),
            headers=headers,
            cookie_jar=source.get("enabledCookieJar") is not False,
            source_key=str(source.get("bookSourceUrl") or target),
            timeout=_default_ajax_timeout() * 1000,
            **options,
        )
        if response.error:
            raise RuleError(response.error)
        return response.body

    def webView(
        self, html: Any = "", url: Any = "", js: Any = "", cacheFirst: bool = False
    ) -> str:
        return self._browser_result(html, url, js, cache_first=cacheFirst)

    def getVerificationCode(self, imageUrl: str) -> str:
        from .browser_host import browser_host

        return browser_host().request_verification_code(
            str(imageUrl or ""),
            source=self._owner_source() or {},
            base_url=self.base_url,
        )

    def startBrowser(self, url: str, title: str, html: str | None = None) -> None:
        from .browser_host import browser_host

        browser_host().request_verification(
            url,
            title,
            source=self._owner_source() or {},
            html=html,
            wait=False,
            refetch=True,
        )

    def startBrowserAwait(
        self,
        url: str,
        title: str,
        refetchAfterSuccess: bool = True,
        html: str | None = None,
    ) -> str:
        from .browser_host import browser_host

        response = browser_host().request_verification(
            url,
            title,
            source=self._owner_source() or {},
            html=html,
            wait=True,
            refetch=refetchAfterSuccess,
        )
        if response is None:
            raise RuleError("浏览器验证未返回结果")
        return json.dumps(
            {
                "url": response.url,
                "body": response.body,
                "code": response.status,
                "headers": response.headers,
            },
            ensure_ascii=True,
        )

    def webViewGetSource(
        self,
        html,
        url,
        js,
        sourceRegex: str,
        cacheFirst: bool = False,
        delayTime: int = 0,
    ) -> str:
        return self._browser_result(
            html,
            url,
            js,
            source_regex=str(sourceRegex or ""),
            cache_first=cacheFirst,
            delay_time=delayTime,
        )

    def webViewGetOverrideUrl(
        self,
        html,
        url,
        js,
        overrideUrlRegex: str,
        cacheFirst: bool = False,
        delayTime: int = 0,
    ) -> str:
        return self._browser_result(
            html,
            url,
            js,
            override_url_regex=str(overrideUrlRegex or ""),
            cache_first=cacheFirst,
            delay_time=delayTime,
        )

    def refreshExplore(self) -> None:
        """legado: BaseSource.refreshExplore / SourceLoginJsExtensions。"""
        self.log("[refreshExplore]")

    def reLoginView(self, deltaUp: bool = False) -> None:  # noqa: N803
        self.log("[reLoginView]", deltaUp)

    def upLoginData(self, data: Any = None) -> None:
        self.log("[upLoginData]", data)

    def upConfig(self, data: Any = None) -> None:
        self.log("[upConfig]", data)

    def getThemeMode(self) -> int:
        return 0

    def getThemeConfigMap(self) -> str:
        """亮/暗/墨水屏三套段评配色；无宿主配置时返回空对象（书源有默认值）。"""
        return "{}"

    def getReadBookConfigMap(self) -> str:
        return "{}"

    def removeCookie(self, url: str, key: str | None = None) -> None:
        """legado 把 removeCookie 放在 CookieStore；个别书源写在 java 上。"""
        try:
            from . import source_state

            source_state.remove_cookie(str(url))
        except Exception as exc:  # noqa: BLE001
            self.log("[removeCookie] failed:", exc)

    def getCookie(self, url: str, key: str | None = None) -> str:
        """``getCookie(tag)`` / ``getCookie(tag, key)``（legado 两个重载）。"""
        try:
            from . import source_state

            value = source_state.get_cookie(str(url))
            return (
                source_state.cookie_to_map(value).get(str(key), "")
                if key is not None
                else value
            )
        except Exception:  # noqa: BLE001
            return ""

    # --------------------------------------------------- Rhino/okhttp 桥
    # rhino_compat.js 里的 okhttp3 / hutool 类会经这些成员回 Python 真正执行。
    # 保留公开方法名（httpRequest/strBytes）；_http/_strBytes 留作兼容别名。
    def httpRequest(self, method="GET", url="", headers=None, body=None) -> str:
        """okhttp 兼容：真实 HTTP 请求，返回 JSON 字符串 {"code","body","error"}。

        body 可为 str、bytes 或 JS 字节数组（base64DecodeToByteArray 的结果）。
        """
        import json as _json

        from .net import decode_body, get_sync_client

        try:
            content: bytes | None = None
            if body is not None:
                if isinstance(body, (list, tuple)):
                    content = bytes(int(x) & 0xFF for x in body)
                elif isinstance(body, str):
                    content = body.encode("utf-8")
                elif isinstance(body, bytes):
                    content = body
                else:
                    content = str(body).encode("utf-8")
            hdrs = {str(k): str(v) for k, v in (headers or {}).items()}
            resp = get_sync_client().request(
                str(method or "GET").upper(),
                str(url or ""),
                headers=hdrs,
                content=content,
                timeout=30.0,
            )
            return _json.dumps(
                {"code": resp.status_code, "body": decode_body(resp.content)}
            )
        except Exception as exc:  # noqa: BLE001
            return _json.dumps({"code": 0, "error": str(exc), "body": ""})

    # 别名：个别书源/兼容层直接引用 java._http
    def _http(self, method="GET", url="", headers=None, body=None) -> str:
        return self.httpRequest(method, url, headers, body)

    def gzip(self, s) -> str:
        """Hutool ZipUtil.gzip（RFC 1952 gzip 格式，base64 传输）。

        旧实现误用 zlib 包装；新输出使用标准 gzip 魔数，ungzip 读路径
        兼容两类历史数据。
        """
        import gzip as _gzip

        return base64.b64encode(_gzip.compress(str(s).encode("utf-8"))).decode()

    def ungzip(self, s) -> str:
        import gzip as _gzip

        try:
            raw = base64.b64decode(str(s).encode())
        except Exception:  # noqa: BLE001
            return ""
        try:
            # 新数据：RFC 1952 gzip（魔数 1f 8b）
            return _gzip.decompress(raw).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        try:
            # 旧兼容层产生的 zlib 数据（魔数 78 xx）——仅必要读路径兼容
            return zlib.decompress(raw).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""

    def sha1Encode(self, s) -> str:
        return hashlib.sha1(str(s).encode("utf-8")).hexdigest()

    def sha256Encode(self, s) -> str:
        return hashlib.sha256(str(s).encode("utf-8")).hexdigest()

    def strBytes(self, s, charset=None) -> str:
        """Java ``String.getBytes`` 的字节数组（JSON 串跨桥，JS 侧还原数组）。

        Java byte 为有符号（-128..127），与 legado strToBytes 一致；
        书源常见的 ``b[i] & 0xff`` 还原无符号、``b[i] < 0`` 判断高位都成立。
        """
        try:
            data = str(s).encode(str(charset) if charset else "utf-8")
        except (LookupError, UnicodeError):
            data = str(s).encode("utf-8")
        return json.dumps([b - 256 if b > 127 else b for b in data])

    # 别名
    def _strBytes(self, s) -> list:
        return self.strBytes(s)


def _as_seconds(tms: Any) -> float:
    """把书源传来的时间戳归一化为秒。

    legado 的 ``Date(time)`` 收毫秒，本项目旧桥按秒解释，两边书源都有；
    毫秒值（>= 1e11，约 1973 年后）直接喂 localtime 会抛 OSError，
    所以统一按量级判断。
    """
    try:
        t = float(tms)
    except (TypeError, ValueError):
        return time.time()
    if abs(t) >= 1e11:  # 毫秒
        return t / 1000.0
    return t


def _to_jsonable(obj: Any) -> Any:
    """Convert arbitrary python objects into JSON-safe data for the JS layer."""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, bytes):
        return obj.decode("utf-8", "replace")
    # lxml 元素 → 外层 HTML（与旧 bs4 引擎的 str/repr 行为保持一致，
    # 否则 JS 规则拿到的是 "<Element div at 0x...>" 对象描述）。
    from .analyzer_css import HTML_ELEMENT, _outer_html

    if isinstance(obj, HTML_ELEMENT):
        return _outer_html(obj)
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    return repr(obj)[:2000]


_BRIDGE_METHODS = [
    name
    for name in dir(JavaBridge)
    if not name.startswith("_") and callable(getattr(JavaBridge, name))
]
# 说明：JsEvaluator 现按传入桥实例的 dir() 动态收集方法（见 _ns_methods），
# 以支持 SourceLoginBridge 等 JavaBridge 子类追加的登录扩展。


class RuleJSError(Exception):
    pass


class RuleErrorNotAvailable(Exception):
    pass


def _safe_json(v: Any) -> Any:
    try:
        json.dumps(v, ensure_ascii=False)
        return v
    except Exception:  # noqa: BLE001
        return _to_jsonable(v)


class ByteInput:
    """legado ImageUtils.decode 绑定的 ``result``（Java InputStream）。

    Python 字节不能直接跨 QuickJS 边界，经 :class:`ByteInput` 标记 +
    ``__vByteInput`` 门面还原出 ``readAllBytes()/bytes()/read()`` 外观。
    """

    def __init__(self, data: bytes):
        self.data = data


def decode_image_bytes(
    code: str,
    source: dict | None,
    book: dict | None,
    data: bytes,
    url: str = "",
) -> bytes:
    """coverDecodeJs / ruleContent.imageDecode 的原始字节阶段解码。

    MD3 ImageUtils.decode：绑定 book/result(InputStream)/src，JS 返回
    ByteArray（有符号字节）。返回无符号 Python bytes；失败抛 RuleJSError，
    由调用方决定回退原始字节。
    """
    from .source_bridge import bridges_for

    bindings = {
        "result": ByteInput(data),
        "src": url,
        "baseUrl": url,
        "book": book if isinstance(book, dict) else None,
        "source": source or None,
        "__bridge__": JavaBridge(owner=None, base_url=url, source=source),
        "__ns__": bridges_for(source) if source else {},
    }
    ev = eval_js(code, bindings)
    if isinstance(ev, (list, tuple)):
        out = bytearray()
        for b in ev:
            if isinstance(b, bool) or not isinstance(b, (int, float)):
                raise RuleJSError("图片解码 JS 返回了非字节数组")
            out.append(int(b) & 0xFF)
        return bytes(out)
    raise RuleJSError(f"图片解码 JS 返回类型不支持: {type(ev).__name__}")


def _binding_expression(value: Any) -> str:
    """Serialize a host binding while preserving HTML Element behaviour.

    Legado binds Jsoup ``Element`` instances directly, so source rules use
    ``result.select(...)``.  lxml elements cannot cross the QuickJS boundary;
    serialize their outer HTML and rebuild the JS-side Jsoup facade instead.
    """
    from .analyzer_css import HTML_ELEMENT, HtmlElements, _outer_html

    if isinstance(value, HTML_ELEMENT):
        markup = json.dumps(_outer_html(value), ensure_ascii=False)
        return f"globalThis.__vJsoupElement({markup})"
    if isinstance(value, HtmlElements) or (
        isinstance(value, (list, tuple))
        and value
        and all(isinstance(item, HTML_ELEMENT) for item in value)
    ):
        markup = json.dumps([_outer_html(item) for item in value], ensure_ascii=False)
        return f"globalThis.__vJsoupElements({markup})"
    if isinstance(value, ByteInput):
        signed = json.dumps([b - 256 if b > 127 else b for b in value.data])
        return f"globalThis.__vByteInput({signed})"
    return json.dumps(_safe_json(value), ensure_ascii=False)


def _js_string(value: Any) -> str:
    """Match JavaScript ``String(value)`` for primitive bridge arguments."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


class JsEvaluator:
    """Evaluates one JS snippet with legado-style bindings."""

    def __init__(self, bindings: dict[str, Any]):
        self.engine = detect_engine()
        self.bridge: JavaBridge = bindings.pop("__bridge__", None) or JavaBridge()
        self.js_lib = source_js_lib(bindings.get("source"))
        # __ns__: 命名空间桥 {name: object}。桥对象的公开方法挂到同名
        # JS 全局（source/cookie/cache），若 bindings 里另有同名 dict，
        # 其字段会合并进该对象（方法保留）—— 对齐 legado 把
        # BaseSource / CookieStore / CacheManager 实例绑进 Rhino 的语义。
        self.ns_bridges: dict[str, Any] = bindings.pop("__ns__", None) or {}
        # legado 把 book 绑成 Book 实体（可写属性 + putCustomVariable 等）。
        # 调用方若只把 book 当普通 dict 放进 bindings（历史写法），这里补上
        # BookBridge，避免书源的 book.xxx() 调用全部 TypeError。
        if "book" not in self.ns_bridges and isinstance(bindings.get("book"), dict):
            try:
                from .source_bridge import BookBridge

                self.ns_bridges["book"] = BookBridge(bindings["book"])
            except Exception:  # noqa: BLE001 - 建桥失败就退回原 dict
                pass
        # chapter / rssArticle 同理（BookChapter / RssArticle 实体桥）：
        # 目录/正文/RSS 解析按元素换实体，桥实例常驻 + retarget 才能让
        # 既有 JS 方法闭包始终命中当前实体。
        for _entity, _cls in (
            ("chapter", "ChapterBridge"),
            ("rssArticle", "ChapterBridge"),
        ):
            if _entity not in self.ns_bridges and isinstance(
                bindings.get(_entity), dict
            ):
                try:
                    import importlib

                    _sb = importlib.import_module(".source_bridge", __package__)
                    self.ns_bridges[_entity] = getattr(_sb, _cls)(bindings[_entity])
                except Exception:  # noqa: BLE001
                    pass
        if self.engine == "quickjs":
            self._ctx_quickjs(bindings)
        else:
            raise JsUnavailableError(
                "未找到 QuickJS：请执行 pip install quickjs "
                "以启用书源中的 @js/{{}} 规则"
            )

    # ------------------------------------------------- namespace bridges
    @staticmethod
    def _ns_methods(obj: Any) -> list[str]:
        # 收集公开方法，并额外保留单下划线内部方法：rhino_compat.js 里的类
        # 需要 java._http / java._strBytes 这些内部桥来真正发 HTTP、转字节。
        # 仅收集可调用成员，_cache/_owner 等数据属性会被 callable 过滤掉。
        return [
            name
            for name in dir(obj)
            if not name.startswith("__") and callable(getattr(obj, name, None))
        ]

    @staticmethod
    def _property_bindings(namespace: str, bridge: Any) -> list[str]:
        """Only bridge-declared bean properties cross the host boundary."""
        lines = []
        for prop, accessors in getattr(bridge, "_js_properties", {}).items():
            getter, setter = (
                (accessors, None) if isinstance(accessors, str) else accessors
            )
            if not prop.isidentifier() or not getter.isidentifier():
                continue
            descriptor = (
                f"enumerable:true,get:function(){{return {namespace}.{getter}();}}"
            )
            if setter and setter.isidentifier():
                descriptor += f",set:function(value){{{namespace}.{setter}(value);}}"
            lines.append(
                f"Object.defineProperty({namespace},{json.dumps(prop)},{{{descriptor}}});"
            )
        return lines

    # ------------------------------------------------------------- quickjs
    def _ctx_quickjs(self, bindings: dict[str, Any]) -> None:
        import quickjs

        ctx = quickjs.Context()
        ctx.set_memory_limit(128 * 1024 * 1024)
        ctx.set_max_stack_size(1024 * 1024)
        from .java_runtime import JavaRuntime

        self.java_runtime = JavaRuntime()
        ctx.add_callable("__py_java_dispatch", self.java_runtime.dispatch)
        # Embedded page scripts often use window as the global namespace.
        # This alias exposes JS globals only; DOM APIs still require @webjs.
        lines: list[str] = [
            "var java = {}; var window = globalThis; var self = globalThis;",
            "function __hostCall(fn,args){var payload=JSON.stringify(args,function(k,v){"
            "return typeof __javaToHost==='function'?__javaToHost(v):v;});var r=JSON.parse(fn(payload));"
            "if(r.error!==undefined){var e=new Error(r.error);e.name=r.name;throw e;}return r.value;}",
        ]
        for name in self._ns_methods(self.bridge):
            fn = getattr(self.bridge, name, None)
            if fn is None or not callable(fn):
                continue
            try:
                ctx.add_callable(f"__py_{name}", _quickjs_callback(fn))
            except Exception:  # noqa: BLE001
                continue
            lines.append(
                f"java.{name} = function() {{ return __hostCall(__py_{name}, "
                f"Array.prototype.slice.call(arguments)); }};"
            )
        lines.extend(self._property_bindings("java", self.bridge))
        self._ns_names: set[str] = {ns for ns in self.ns_bridges if ns.isidentifier()}
        for ns, obj in self.ns_bridges.items():
            if ns not in self._ns_names:
                continue
            lines.append(f"var {ns} = {{}};")
            for name in self._ns_methods(obj):
                fn = getattr(obj, name, None)
                if fn is None:
                    continue
                try:
                    ctx.add_callable(f"__py_ns_{ns}_{name}", _quickjs_callback(fn))
                except Exception:  # noqa: BLE001
                    continue
                lines.append(
                    f"{ns}.{name} = function() {{ return __hostCall(__py_ns_{ns}_{name},"
                    f"Array.prototype.slice.call(arguments)); }};"
                )
            lines.extend(self._property_bindings(ns, obj))
        if "cookie" not in self.ns_bridges:
            lines.append("var cookie = {}; cookie.getKey = function(){ return ''; };")
        if "cache" not in self.ns_bridges:
            lines.append("var cache = java;")
        # Rhino 兼容层（JavaImporter/Packages/okhttp3/hutool）：必须先于书源
        # jsLib 注入，否则番茄这类书源会报 `JavaImporter is not defined`。
        # legado_objects 紧随其后，把桥的 JSON 串还原成 StrResponse/Map 对象；
        # LEAK_HELPER_JS 供 normalize_eval_leak 改写后的 eval 调用使用。
        lines.append(_RHINO_COMPAT)
        lines.append(_JSOUP_OBJECTS)
        lines.append(_LEGADO_OBJECTS)
        lines.append(_JAVA_RUNTIME)
        lines.append(
            "__installJavaRuntime(" + json.dumps(self.java_runtime.manifest()) + ");"
        )
        lines.append(LEAK_HELPER_JS)
        lines.append(_B64_BYTES_JS)
        for k, v in bindings.items():
            if not k.isidentifier() or k.startswith("__"):
                continue
            if k in self.ns_bridges:
                if isinstance(v, dict):
                    fields = json.dumps(_safe_json(v), ensure_ascii=False)
                    # 合并字段进 ns 对象，保留已挂载的方法
                    lines.append(
                        f"(function(){{var d={fields};"
                        f"for(var p in d){{{k}[p]=d[p];}}}})();"
                    )
                continue
            lines.append(
                # 注入为可配置的全局对象属性而非 `var`：书源脚本顶层 `let url/result`
                # 才能覆盖而不报 `redeclaration`（番茄 getByTabIndex 即 `let url`）。
                f"globalThis.{k} = {_binding_expression(v)};"
            )
        try:
            ctx.eval("\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            raise JsUnavailableError(f"JS 绑定初始化失败: {exc}") from exc
        if self.js_lib:
            try:
                # Rhino installs the complete source/book/result scope before
                # evaluating jsLib. Library initialization is source code,
                # so its errors must not be reported as a missing JS runtime.
                ctx.eval(self.js_lib + "\n;")
            except Exception as exc:  # noqa: BLE001
                raise RuleJSError(f"jsLib 执行出错: {exc}") from exc
        self._quickjs_ctx = ctx

    # ----------------------------------------------------------------- eval
    def update_bindings(self, bindings: dict[str, Any]) -> None:
        """按参考 evalJS 语义刷新当次绑定（不重建运行时）。

        - 命名空间桥成员（book/chapter/rssArticle…）：对既有桥实例做
          ``retarget`` 后把新数据字段合并进 JS 对象——方法闭包绑定在桥
          实例上，实例常驻才能让换实体后的调用仍命中当前对象，也避免
          桥对象被普通 dict 覆盖。
        - 其余标量（result/src/baseUrl/title…）：globalThis 赋值，HTML
          元素经 ``__vJsoupElement`` 恢复 Jsoup 外观。
        """
        for k, v in bindings.items():
            if not k.isidentifier() or k.startswith("__"):
                continue
            bridge = self.ns_bridges.get(k)
            if bridge is not None:
                if not isinstance(v, dict):
                    continue
                retarget = getattr(bridge, "retarget", None)
                if callable(retarget):
                    retarget(v)
                try:
                    fields = json.dumps(_safe_json(v), ensure_ascii=False)
                    self._quickjs_ctx.eval(
                        f"(function(){{var d={fields};"
                        f"for(var p in d){{globalThis.{k}[p]=d[p];}}}})();"
                    )
                except Exception as exc:  # noqa: BLE001
                    raise JsUnavailableError(f"JS 绑定更新失败: {exc}") from exc
                continue
            self.set_binding(k, v)

    def set_binding(self, key: str, value: Any) -> None:
        """在现有 QuickJS 上下文中更新绑定变量。"""
        if not key.isidentifier():
            return
        try:
            self._quickjs_ctx.eval(f"globalThis.{key} = {_binding_expression(value)};")
        except Exception as exc:  # noqa: BLE001
            raise JsUnavailableError(f"JS 绑定更新失败: {exc}") from exc

    def eval(self, code: str) -> Any:
        # Rhino 的直接 eval 会把 `let`/`const` 泄漏到外层作用域，书源靠这个
        # 注入状态（番茄：loginUrl 里的 `let ck`，后续规则直接读 ck）。
        # ES6 不泄漏，这里在求值前把 eval(...) 改写成等价的 __rhinoEval(...)。
        code = normalize_eval_leak(code)
        try:
            # Give each rule its own lexical declarations while preserving var
            # and global assignments in the shared runtime. Repeated list-field
            # rules commonly declare the same let/const names.
            envelope = json.loads(
                self._quickjs_ctx.eval(
                    "__javaRuleResult(eval(" + json.dumps(code) + "))"
                )
            )
            result = envelope.get("value")
            if envelope["type"] in ("htmlElement", "htmlElements"):
                from .analyzer_css import HtmlElements

                dom = self.bridge._jsoup_dom
                result = (
                    dom.node(result)
                    if envelope["type"] == "htmlElement"
                    else HtmlElements(dom.node(token) for token in result)
                )
            elif envelope["type"] == "number":
                result = float(result)
            elif envelope["type"] == "bigint":
                result = int(result)
            elif envelope["type"] == "numberSpecial":
                result = float(result.lower())
        except JsUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RuleJSError(f"JS 执行出错: {exc}") from exc
        if (
            isinstance(result, float)
            and math.isfinite(result)
            and result == int(result)
            and abs(result) < 1e15
        ):
            return str(int(result))
        return result


def eval_js(code: str, bindings: dict[str, Any]) -> Any:
    """One-shot evaluation (fresh context per call)."""
    evaluator = JsEvaluator(bindings)
    return evaluator.eval(code)
