"""Port of AnalyzeUrl.kt — URL template expansion and request options."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .exceptions import RuleError
from .js_bridge import eval_js
from .rule_analyzer import RuleAnalyzer

JS_PATTERN = re.compile(r"<js>([\w\W]*?)</js>|@js:([\w\W]*)", re.IGNORECASE)
PARAM_PATTERN = re.compile(r"\s*,\s*(?=\{)")
PAGE_PATTERN = re.compile(r"<(.*?)>")

SAFE_QUERY_CHARS = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~!$%&()*+,/:;=?@[\\]^`{|}"
)


@dataclass
class RequestSpec:
    """Everything needed to execute one HTTP request."""

    url: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: str | None = None
    charset: str | None = None
    type: str | None = None
    retry: int = 0
    body_js: str | None = None
    web_view: bool = False
    web_js: str | None = None
    web_view_delay_time: int = 0
    proxy: str | None = None
    # 登录/Cookie 支撑：发起方书源主键 + 是否启用 cookieJar
    # （legado JSON 语义：enabledCookieJar 缺省即 true）
    source_key: str = ""
    cookie_jar: bool = False
    # 单源限速（legado ConcurrentRateLimiter："N/intervalMs" 或纯 "N"）
    concurrent_rate: str = ""


def _ns_bridges(source: dict | None) -> dict:
    """legado evalJS 公共命名空间桥（source/cookie/cache），惰性导入避免环。"""
    if not isinstance(source, dict) or not source:
        return {}
    from .source_bridge import bridges_for

    return bridges_for(source)


def _login_header_map(source: dict | None) -> dict[str, str] | None:
    if not isinstance(source, dict) or not source:
        return None
    from . import source_state

    return source_state.get_login_header_map(str(source.get("bookSourceUrl") or ""))


def get_absolute_url(base_url: str | None, relative: str) -> str:
    rel = (relative or "").strip()
    # HttpUrl drops embedded ASCII CR/LF/tab in addresses. Rule URLs can carry
    # request options; preserve that suffix verbatim, including body whitespace.
    option = PARAM_PATTERN.search(rel)
    suffix = rel[option.start() :] if option else ""
    rel = (rel[: option.start()] if option else rel).translate(
        {10: None, 13: None, 9: None}
    )
    if not base_url:
        return rel + suffix
    base = PARAM_PATTERN.split(base_url, maxsplit=1)[0].translate(
        {10: None, 13: None, 9: None}
    )
    if rel.startswith(("http://", "https://", "data:", "ws://", "wss://")):
        return rel + suffix
    if rel.lower().startswith("javascript"):
        return ""
    from urllib.parse import urljoin

    try:
        return urljoin(base, rel) + suffix
    except Exception:  # noqa: BLE001
        return rel + suffix


def get_base_url(url: str) -> str | None:
    lower = url.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        idx = url.find("/", 9)
        return url if idx == -1 else url[:idx]
    return None


def _encode_query(query: str) -> str:
    out: list[str] = []
    for ch in query:
        if ord(ch) < 128 and ch in SAFE_QUERY_CHARS:
            out.append(ch)
        else:
            for b in ch.encode("utf-8"):
                out.append(f"%{b:02X}")
    return "".join(out)


def _encode_form(params: str, charset: str | None) -> str:
    """Encode key=value pairs; keep parts that already look encoded."""
    from urllib.parse import quote_plus

    enc = (charset or "utf-8").lower()

    def enc_char(ch: str) -> str:
        o = ord(ch)
        if o < 128:
            return ch if ch in SAFE_QUERY_CHARS else f"%{o:02X}"
        try:
            return "".join(f"%{b:02X}" for b in ch.encode(charset or "utf-8"))
        except LookupError:
            return "".join(f"%{b:02X}" for b in ch.encode("utf-8"))

    def encode_component(s: str) -> str:
        # keep components that are clearly already percent-encoded
        if re.search(r"%[0-9A-Fa-f]{2}", s):
            return s
        if enc.startswith("gb"):
            return "".join(enc_char(c) for c in s)
        return quote_plus(s, safe="")

    pairs: list[str] = []
    for part in params.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            pairs.append(f"{encode_component(k)}={encode_component(v)}")
        else:
            pairs.append(encode_component(part))
    return "&".join(pairs)


class AnalyzeUrl:
    """Parses a legado URL rule into an executable request."""

    def __init__(
        self,
        m_url: str,
        *,
        key: str | None = None,
        page: int | None = None,
        speak_text: str | None = None,
        speak_speed: int | None = None,
        base_url: str = "",
        source: dict | None = None,
        rule_data: dict | None = None,
        header_map_f: dict[str, str] | None = None,
        info_map: dict[str, str] | None = None,
        chapter: dict | None = None,
    ):
        self.m_url = m_url
        self.key = key
        self.page = page
        self.speak_text = speak_text
        self.speak_speed = speak_speed
        self.base_url = base_url or ""
        self.source = source or {}
        self.rule_data = rule_data
        self.chapter = chapter
        self.info_map = info_map

        # strip option JSON from baseUrl
        bm = PARAM_PATTERN.search(self.base_url)
        if bm:
            self.base_url = self.base_url[: bm.start()]

        self.header_map: dict[str, str] = {}
        headers = header_map_f if header_map_f is not None else self._source_headers()
        if headers:
            self.header_map.update(headers)
            if "proxy" in self.header_map:
                self.proxy: str | None = self.header_map.pop("proxy")
            else:
                self.proxy = None
        else:
            self.proxy = None

        self.rule_url = m_url
        self.url = ""
        self.url_no_query = ""
        self.type: str | None = None
        self.body: str | None = None
        self.encoded_form: str | None = None
        self.encoded_query: str | None = None
        self.charset: str | None = None
        self.method = "GET"
        self.retry = 0
        self.use_web_view = False
        self.web_js: str | None = None
        self.web_view_delay_time = 0
        self.body_js: str | None = None

        self._init_url()

    # ------------------------------------------------------------- pipeline
    def put(self, key: str, value: str) -> str:
        """legado AnalyzeUrl.put：chapter → ruleData（变量写入实体并持久化）。"""
        key = str(key)
        value = "" if value is None else str(value)
        from .source_bridge import dict_put_variable

        if isinstance(self.chapter, dict):
            dict_put_variable(self.chapter, key, value)
        elif isinstance(self.rule_data, dict):
            dict_put_variable(self.rule_data, key, value)
        return value

    def get(self, key: str) -> str:
        """legado AnalyzeUrl.get：bookName/title 特判后 chapter → ruleData。"""
        key = str(key)
        if key == "bookName" and isinstance(self.rule_data, dict):
            return str(self.rule_data.get("name", "") or "")
        if key == "title" and isinstance(self.chapter, dict):
            return str(self.chapter.get("title", "") or "")
        from .source_bridge import dict_get_variable

        if isinstance(self.chapter, dict):
            got = dict_get_variable(self.chapter, key)
            if got:
                return got
        if isinstance(self.rule_data, dict):
            got = dict_get_variable(self.rule_data, key)
            if got:
                return got
        return ""

    def _init_url(self) -> None:
        self.rule_url = self.m_url
        self._analyze_js()
        self._replace_key_page_js()
        self._analyze_url()

    def _analyze_js(self) -> None:
        start = 0
        result = self.rule_url
        for m in JS_PATTERN.finditer(self.rule_url):
            if m.start() > start:
                before = self.rule_url[start : m.start()].strip()
                if before:
                    result = before.replace("@result", str(result))
            js_code = m.group(2) or m.group(1)
            ev = self._eval(js_code, result)
            result = "" if ev is None else str(ev)
            start = m.end()
        if len(self.rule_url) > start:
            tail = self.rule_url[start:].strip()
            if tail:
                result = tail.replace("@result", str(result))
        self.rule_url = result

    def _replace_key_page_js(self) -> None:
        if "{{" in self.rule_url and "}}" in self.rule_url:
            ra = RuleAnalyzer(self.rule_url)

            def _fmt(code: str) -> str:
                ev = self._eval(code)
                if ev is None:
                    return ""
                if isinstance(ev, float) and ev == int(ev) and abs(ev) < 1e15:
                    return str(int(ev))
                return str(ev)

            replaced = ra.inner_rule("{{", "}}", _fmt)
            if replaced:
                self.rule_url = replaced

        if self.page is not None:
            for m in list(PAGE_PATTERN.finditer(self.rule_url)):
                pages = [p.strip() for p in m.group(1).split(",")]
                page_idx = min(max(self.page - 1, 0), len(pages) - 1)
                self.rule_url = self.rule_url.replace(m.group(0), pages[page_idx])

    def _analyze_url(self) -> None:
        m = PARAM_PATTERN.search(self.rule_url)
        url_no_option = self.rule_url[: m.start()] if m else self.rule_url
        self.url = get_absolute_url(self.base_url, url_no_option.strip())
        bu = get_base_url(self.url)
        if bu:
            self.base_url = bu

        if m:
            option_str = self.rule_url[m.end() :]
            option = self._parse_option(option_str)
            if option:
                method = (option.get("method") or "").strip().upper()
                if method in ("POST", "HEAD"):
                    self.method = method
                else:
                    self.method = "GET"

                def _flatten(value: Any) -> str:
                    if isinstance(value, dict):
                        return json.dumps(value, ensure_ascii=False)
                    return str(value)

                hdrs = option.get("headers")
                if isinstance(hdrs, str):
                    try:
                        hdrs = json.loads(hdrs)
                    except Exception:  # noqa: BLE001
                        hdrs = None
                if isinstance(hdrs, dict):
                    for hk, hv in hdrs.items():
                        self.header_map[str(hk)] = _flatten(hv)
                if option.get("body") is not None:
                    self.body = _flatten(option["body"])
                self.type = str(option["type"]) if option.get("type") else None
                self.charset = str(option["charset"]) if option.get("charset") else None
                try:
                    self.retry = int(option.get("retry") or 0)
                except (TypeError, ValueError):
                    self.retry = 0
                wv = option.get("webView")
                self.use_web_view = (
                    wv is not None and wv is not False and wv not in ("", "false")
                )
                if option.get("webJs"):
                    self.web_js = str(option["webJs"])
                self.web_view_delay_time = max(
                    0, int(option.get("webViewDelayTime") or 0)
                )
                if option.get("bodyJs"):
                    self.body_js = str(option["bodyJs"])
                js_opt = option.get("js")
                if js_opt:
                    ev = self._eval(str(js_opt), self.url)
                    if ev is not None and str(ev):
                        self.url = str(ev)

        self.url_no_query = self.url
        if self.method == "GET":
            pos = self.url.find("?")
            if pos != -1:
                self.encoded_query = _encode_query(self.url[pos + 1 :])
                self.url_no_query = self.url[:pos]
        elif self.method == "POST":
            if (
                self.body
                and not _looks_structured(self.body)
                and "Content-Type" not in {k.title(): k for k in self.header_map}
                and not any(k.lower() == "content-type" for k in self.header_map)
            ):
                self.encoded_form = _encode_form(self.body, self.charset)

    # -------------------------------------------------------------- helpers
    def _parse_option(self, text: str) -> dict | None:
        from .lenient_options import parse_options

        try:
            return parse_options(text)
        except (ValueError, SyntaxError, TypeError, RecursionError):
            raise RuleError(f"URL 参数解析失败: {text[:80]}…") from None

    def _source_headers(self) -> dict[str, str] | None:
        """解析书源请求头并合并登录头（BaseSource.getHeaderMap 语义）。

        顺序对齐 legado：header 规则（JSON 或 @js 动态）→ 缺省 UA →
        登录头覆盖合并。
        """
        raw = self.source.get("header") if isinstance(self.source, dict) else None
        out: dict[str, str] = {}
        if raw:
            rule_text = str(raw)
            # ligand 书源 header 常写成 @js: / <js> 动态生成（如按浏览器拼 UA）。
            # 旧实现只认纯 JSON，遇到 @js: 直接丢弃，导致请求用默认 UA 被站点拒/限。
            low = rule_text.strip().lower()
            if low.startswith("@js:") or low.startswith("<js>"):
                try:
                    m = JS_PATTERN.search(rule_text)
                    if not m:
                        return self._finish_headers(out)
                    code = m.group(2) or m.group(1)
                    val = eval_js(
                        code,
                        {
                            "source": self.source or None,
                            "baseUrl": self.base_url,
                            "result": None,
                            "page": self.page,
                            "key": self.key,
                            "__ns__": _ns_bridges(self.source),
                        },
                    )
                    if isinstance(val, str):
                        val = json.loads(val)
                    if isinstance(val, dict):
                        for k, v in val.items():
                            out[str(k)] = str(v)
                except Exception:  # noqa: BLE001 - 头失败不应让请求整体崩掉
                    return self._finish_headers(out)
            else:
                try:
                    obj = (
                        json.loads(rule_text)
                        if isinstance(rule_text, str)
                        else rule_text
                    )
                    if isinstance(obj, dict):
                        for k, v in obj.items():
                            out[str(k)] = str(v)
                except Exception:  # noqa: BLE001
                    return self._finish_headers(out)
        return self._finish_headers(out)

    def _finish_headers(self, out: dict[str, str]) -> dict[str, str]:
        """补默认 UA 并合并登录头（getHeaderMap 的 UA/登录头两步）。"""
        if not any(k.lower() == "user-agent" for k in out):
            from ..core.config import settings as _settings

            out.setdefault("User-Agent", _settings.default_user_agent)
        login_header = _login_header_map(self.source)
        if login_header:
            for k, v in login_header.items():
                out[str(k)] = str(v)
        return out or None

    def _eval(self, code: str, result: Any = None) -> Any:
        bindings: dict[str, Any] = {
            "baseUrl": self.base_url,
            "page": self.page,
            "key": self.key,
            "speakText": self.speak_text,
            "speakSpeed": self.speak_speed,
            "book": self.rule_data,
            "chapter": self.chapter,
            "source": self.source or None,
            "result": result,
            "infoMap": self.info_map,
            "__bridge__": _UrlBridge(self),
            "__ns__": _ns_bridges(self.source),
        }
        # Use the same URL bridge with or without jsLib. Do not replay failed
        # scripts: they may already have sent a request or changed source state.
        ev = getattr(self, "_js_url_evaluator", None)
        if ev is None:
            from .js_bridge import JsEvaluator

            ev = JsEvaluator(bindings)
            self._js_url_evaluator = ev
        else:
            ev.update_bindings(
                {
                    k: v
                    for k, v in bindings.items()
                    if k not in ("__bridge__", "__ns__", "source")
                }
            )
        return ev.eval(code)

    # --------------------------------------------------------------- output
    def spec(self) -> RequestSpec:
        headers = dict(self.header_map)
        body: str | None = None
        if self.method == "POST":
            content_type = next(
                (v for k, v in self.header_map.items() if k.lower() == "content-type"),
                None,
            )
            if self.encoded_form is not None or not (self.body or "").strip():
                body = self.encoded_form or ""
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
            elif content_type:
                body = self.body
            else:
                body = self.body
                headers.setdefault("Content-Type", "application/json; charset=UTF-8")
        src = self.source if isinstance(self.source, dict) else {}
        return RequestSpec(
            url=self.url_no_query if self.method in ("POST", "HEAD") else self.url,
            method=self.method,
            headers=headers,
            body=body,
            charset=self.charset,
            type=self.type,
            retry=self.retry,
            body_js=self.body_js,
            web_view=self.use_web_view,
            web_js=self.web_js,
            web_view_delay_time=self.web_view_delay_time,
            proxy=self.proxy,
            source_key=str(src.get("bookSourceUrl") or ""),
            cookie_jar=src.get("enabledCookieJar") is not False if src else False,
            concurrent_rate=str(src.get("concurrentRate") or ""),
        )

    def eval_body_js(self, result: str) -> Any:
        """bodyJs：以 AnalyzeUrl 完整上下文求值。

        legado bodyJs 在 AnalyzeUrl 的 evalJS 里执行，绑定 result/baseUrl/
        source/book/key，且 ``java`` 桥可调用（java.md5Encode 等）并带
        jsLib。复用 _eval 的求值器机制及 URL 请求桥。
        """
        if not self.body_js:
            return None
        return self._eval(self.body_js, result=result)


def _looks_structured(text: str) -> bool:
    t = text.strip()
    return (
        (t.startswith("{") and t.endswith("}"))
        or (t.startswith("[") and t.endswith("]"))
        or (t.startswith("<") and t.rstrip().endswith(">"))
    )


class _UrlBridge:
    """Bridge exposing AnalyzeUrl-specific java.* methods."""

    _js_properties = {"url": ("getUrl", "setUrl"), "headerMap": "getHeaderMap"}

    def __init__(self, owner: AnalyzeUrl):
        from .js_bridge import JavaBridge

        self._base = JavaBridge(
            owner=owner, base_url=owner.base_url, source=owner.source
        )
        self._owner = owner

    def __getattr__(self, name):  # delegate everything to base bridge
        return getattr(self._base, name)

    def __dir__(self):
        """Expose delegated JavaBridge methods to the JS callable registry."""
        return sorted(set(super().__dir__()) | set(dir(self._base)))

    def put(self, key: str, value: str) -> str:
        return self._owner.put(key, value)

    def get(self, key: str, headers=None, timeout=None) -> str:
        return self._base.get(key, headers, timeout)

    def getUrl(self) -> str:
        return self._owner.url

    def setUrl(self, value: str) -> None:
        self._owner.url = str(value)

    def getHeaderMap(self) -> str:
        return json.dumps(self._owner.header_map, ensure_ascii=False)

    def putHeader(self, key: str, value: str) -> str | None:
        previous = self._owner.header_map.get(str(key))
        self._owner.header_map[str(key)] = str(value)
        return previous

    def removeHeader(self, key: str) -> str | None:
        return self._owner.header_map.pop(str(key), None)
