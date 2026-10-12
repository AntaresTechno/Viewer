"""Port of AnalyzeRule.kt — the main rule evaluation pipeline."""

from __future__ import annotations

import html
import json
import re
import threading
from typing import Any

from .analyze_url import get_absolute_url
from .analyzer_css import AnalyzeByJSoup, HtmlElements
from .analyzer_json import AnalyzeByJSonPath, json_loads_lenient
from .analyzer_regex import get_element as regex_get_element
from .analyzer_regex import get_elements as regex_get_elements
from .analyzer_xpath import AnalyzeByXPath
from .exceptions import RuleError
from .js_bridge import JavaBridge, JsEvaluator, _to_jsonable, detect_engine

JS_PATTERN = re.compile(r"<js>([\w\W]*?)</js>|@js:([\w\W]*)", re.IGNORECASE)
WEBJS_PATTERN = re.compile(r"@webjs:([\w\W]{5,})", re.IGNORECASE)
PUT_PATTERN = re.compile(r"@put:(\{[^}]+?\})", re.IGNORECASE)
EVAL_PATTERN = re.compile(r"@get:\{([^}]+?)\}|\{\{([\w\W]*?)\}\}", re.IGNORECASE)
REGEX_TOKEN = re.compile(r"\$\d{1,2}")

MODE_XPATH = "xpath"
MODE_JSON = "json"
MODE_DEFAULT = "default"
MODE_JS = "js"
MODE_REGEX = "regex"
MODE_WEBJS = "webjs"

_GET_TYPE = -2
_JS_TYPE = -1
_DEFAULT_TYPE = 0


def _looks_like_json(text: str) -> bool:
    t = text.strip()
    if not t or t[0] not in "{[":
        return False
    try:
        json.loads(t)
        return True
    except Exception:
        return False


class SourceRule:
    """One pipeline stage produced by split_source_rule."""

    __slots__ = (
        "mode",
        "raw",
        "rule",
        "replace_regex",
        "replacement",
        "replace_first",
        "put_map",
        "rule_param",
        "rule_type",
    )

    def __init__(
        self,
        rule_str: str,
        mode: str = MODE_DEFAULT,
        parent_is_json: bool = False,
        put_map: dict[str, str] | None = None,
    ):
        self.mode = mode
        self.raw = rule_str
        self.replace_regex = ""
        self.replacement = ""
        self.replace_first = False
        self.put_map: dict[str, str] = dict(put_map) if put_map else {}
        self.rule_param: list[str] = []
        self.rule_type: list[int] = []

        rule = rule_str
        if mode in (MODE_JS, MODE_REGEX):
            self.rule = rule
            return
        if rule[:5].lower() == "@css:":
            self.mode = MODE_DEFAULT
        elif rule.startswith("@@"):
            self.mode = MODE_DEFAULT
            rule = rule[2:]
        elif rule[:7].lower() == "@xpath:":
            self.mode = MODE_XPATH
            rule = rule[7:]
        elif rule[:6].lower() == "@json:":
            self.mode = MODE_JSON
            rule = rule[6:]
        elif parent_is_json or rule.startswith("$.") or rule.startswith("$["):
            self.mode = MODE_JSON
        elif rule.startswith("/"):
            self.mode = MODE_XPATH

        # @put:{...}
        for m in PUT_PATTERN.finditer(rule):
            rule = rule.replace(m.group(0), "")
            try:
                obj = json.loads(m.group(1))
                if isinstance(obj, dict):
                    self.put_map.update({str(k): str(v) for k, v in obj.items()})
            except Exception:  # noqa: BLE001
                continue

        # @get / {{ }} / $N segmentation
        start = 0
        matches = list(EVAL_PATTERN.finditer(rule))
        if matches:
            first = matches[0]
            head_text = rule[: first.start()]
            if self.mode not in (MODE_JS, MODE_REGEX) and (
                first.start() == 0 or "##" not in head_text
            ):
                self.mode = MODE_REGEX
        for m in matches:
            if m.start() > start:
                self._split_regex(rule[start : m.start()])
            token = m.group(0)
            if token.lower().startswith("@get:"):
                inner = token[len("@get:{") : -1]
                self.rule_type.append(_GET_TYPE)
                self.rule_param.append(inner)
            elif token.startswith("{{") and token.endswith("}}"):
                self.rule_type.append(_JS_TYPE)
                self.rule_param.append(token[2:-2])
            else:  # unreachable per EVAL_PATTERN, kept for fidelity
                self._split_regex(token)
            start = m.end()
        if len(rule) > start:
            self._split_regex(rule[start:])
        self.rule = rule

    def _split_regex(self, rule_str: str) -> None:
        parts = rule_str.split("##")
        if REGEX_TOKEN.search(parts[0]):
            if self.mode not in (MODE_JS, MODE_REGEX):
                self.mode = MODE_REGEX
        start = 0
        for m in REGEX_TOKEN.finditer(parts[0]):
            if m.start() > start:
                self.rule_type.append(_DEFAULT_TYPE)
                self.rule_param.append(rule_str[start : m.start()])
            self.rule_type.append(int(m.group(0)[1:]))
            self.rule_param.append(m.group(0))
            start = m.end()
        if len(rule_str) > start:
            self.rule_type.append(_DEFAULT_TYPE)
            self.rule_param.append(rule_str[start:])

    def param_size(self) -> int:
        return len(self.rule_param)

    def is_rule(self, s: str) -> bool:
        return (
            s.startswith("@")
            or s.startswith("$.")
            or s.startswith("$[")
            or s.startswith("//")
        )


class AnalyzeRule:
    def __init__(
        self,
        rule_data: dict | None = None,
        source: dict | None = None,
        base_url: str | None = None,
        book: dict | None = None,
        fetcher=None,
        chapter: dict | None = None,
        rss_article: dict | None = None,
        from_book_info: bool = False,
    ):
        # legado 语义：ruleData/book/chapter 是「变量存储实体」，None 表示
        # 未提供（put/get 链跳过）；空 dict 是合法实体，不等于未提供。
        self.rule_data = rule_data if isinstance(rule_data, dict) else None
        self.source = source or {}
        self.book = book if isinstance(book, dict) else None
        self.chapter = chapter if isinstance(chapter, dict) else None
        self.rss_article = (
            rss_article
            if isinstance(rss_article, dict)
            else (rule_data if isinstance(rule_data, dict) else None)
        )
        self.from_book_info = bool(from_book_info)
        self.base_url = base_url or ""
        self.fetcher = fetcher  # optional async callable(spec)->StrResponse
        self.content: Any = ""
        self.is_json = False
        self.is_regex = False
        self.variable_map: dict[str, str] = {}
        self.next_chapter_url: str | None = None
        self.chapter_title: str | None = None
        self._string_cache: dict[tuple[str, bool, bool], list[SourceRule]] = {}
        self._cache_lock = threading.Lock()
        self.bridge = JavaBridge(owner=self, base_url=self.base_url)
        # JS 求值器按实例复用：构造一次 QuickJS 运行时（含桥接注册
        # 与书源 jsLib 执行），后续每次 @js: 只更新当次绑定再求值。
        # 旧实现每次 eval 都重建运行时，一页列表几十次求值时开销占绝对
        # 大头。但绑定中的 src/baseUrl/book/chapter/title 等按参考
        # evalJS 语义是「每次求值的当次值」，须逐次刷新（见 eval_js）。
        self._js_evaluator: JsEvaluator | None = None

    # --------------------------------------------------------------- set up
    def set_content(self, content: Any, base_url: str | None = None) -> "AnalyzeRule":
        if content is None:
            raise RuleError("内容不可空")
        self.content = content
        self.is_json = (
            isinstance(content, (dict, list)) and not isinstance(content, HtmlElements)
        ) or (isinstance(content, str) and _looks_like_json(content))
        if base_url:
            self.base_url = base_url
        return self

    def set_chapter(self, chapter: dict | None) -> "AnalyzeRule":
        """绑定当前正在解析的章节（对齐 legado AnalyzeRule.setChapter）。"""
        self.chapter = chapter if isinstance(chapter, dict) else None
        if chapter:
            self.chapter_title = chapter.get("title") or self.chapter_title
        return self

    def put_variable(self, key: str, value: str) -> None:
        self.put(str(key), "" if value is None else str(value))

    def get_variable(self, key: str) -> str:
        return self.get(key)

    def put(self, key: str, value: str) -> str:
        """legado AnalyzeRule.put：chapter → book → ruleData → source。

        变量写入第一个非空存储实体并随实体持久化；都没有时退回实例内存
        （旧行为），保证无实体上下文（如列表解析）仍可读。
        """
        key = str(key)
        value = "" if value is None else str(value)
        from .source_bridge import dict_put_variable, source_key

        if self.chapter is not None:
            dict_put_variable(self.chapter, key, value)
        elif self.book is not None:
            dict_put_variable(self.book, key, value)
        elif self.rule_data is not None:
            dict_put_variable(self.rule_data, key, value)
        elif self.source:
            try:
                from . import source_state

                source_state.put_source_data(source_key(self.source), key, value)
            except Exception:  # noqa: BLE001 - 源状态不可用时退回实例内存
                self.variable_map[key] = value
        else:
            self.variable_map[key] = value
        return value

    def get(self, key: str) -> str:
        """legado AnalyzeRule.get：bookName/title 特判后按链取非空值。

        参考语义：book/chapter 未绑定时特判键落入变量链（when 不 return
        会继续走），而非直接返回空。
        """
        key = str(key)
        if key == "bookName" and self.book is not None:
            return str(self.book.get("name", "") or "")
        if key == "title" and self.chapter is not None:
            if self.chapter.get("title"):
                return str(self.chapter["title"])
            if self.chapter_title:
                return self.chapter_title
        from .source_bridge import dict_get_variable, source_key

        if self.chapter is not None:
            got = dict_get_variable(self.chapter, key)
            if got:
                return got
        if self.book is not None:
            got = dict_get_variable(self.book, key)
            if got:
                return got
        if self.rule_data is not None:
            got = dict_get_variable(self.rule_data, key)
            if got:
                return got
        if self.source:
            try:
                from . import source_state

                got = source_state.get_source_data(source_key(self.source), key)
                if got:
                    return got
            except Exception:  # noqa: BLE001
                pass
        got = self.variable_map.get(key, "")
        if got:
            return got
        # 兼容兜底：旧实现会读 source JSON 字段（非 legado 语义），保留
        # 在链尾，避免依赖该行为的既有书源回退。
        return str(self.source.get(key, "") or "")

    # ------------------------------------------------------------ splitting
    def _split_source_rule(
        self, rule_str: str | None, all_in_one: bool = False
    ) -> list[SourceRule]:
        if not rule_str:
            return []
        rule_list: list[SourceRule] = []
        mode = MODE_DEFAULT
        start = 0
        if all_in_one and rule_str.startswith(":"):
            mode = MODE_REGEX
            self.is_regex = True
            start = 1
        elif self.is_regex:
            mode = MODE_REGEX

        segments: list[tuple[str, str]] = []  # (text, mode)
        pos = start
        for m in WEBJS_PATTERN.finditer(rule_str):
            if m.start() < pos:
                continue
            if m.start() > pos:
                segments.append((rule_str[pos : m.start()].strip(), mode))
            segments.append((m.group(1), MODE_WEBJS))
            pos = m.end()
        if len(rule_str) > pos:
            segments.append((rule_str[pos:].strip(), mode))

        # now carve out <js>/@js: inside each plain segment.
        # legado splitPutRule（MD3 AnalyzeRule.kt:634）先于 js 分段从整段
        # 规则里分离 @put —— 否则值里含 @js: 的 @put 会被 js 分段拆散、
        # JSON 解析失败而整条丢弃。
        final: list[tuple[str, str, dict[str, str]]] = []
        for text, seg_mode in segments:
            if seg_mode != MODE_DEFAULT:
                final.append((text, seg_mode, {}))
                continue
            seg_put: dict[str, str] = {}
            for m in PUT_PATTERN.finditer(text):
                text = text.replace(m.group(0), "")
                try:
                    obj = json.loads(m.group(1))
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(obj, dict):
                    seg_put.update({str(k): str(v) for k, v in obj.items()})
            p = 0
            pieces: list[tuple[str, str]] = []
            for jm in JS_PATTERN.finditer(text):
                if jm.start() > p:
                    t = text[p : jm.start()].strip()
                    if t:
                        pieces.append((t, mode))
                code = jm.group(2) or jm.group(1)
                pieces.append((code, MODE_JS))
                p = jm.end()
            if len(text) > p:
                t = text[p:].strip()
                if t:
                    pieces.append((t, mode))
            if seg_put and not pieces:
                # 仅 @put 的段：保留一条空规则承载 put_map
                pieces.append(("", mode))
            for i, (t, piece_mode) in enumerate(pieces):
                # put_map 挂到该段产生的首条规则，与 legado 单段单次
                # splitPutRule 的执行次数一致（put 值可能带副作用）。
                final.append((t, piece_mode, seg_put if i == 0 else {}))
        for text, seg_mode, seg_put in final:
            rule_list.append(
                SourceRule(
                    text, seg_mode, parent_is_json=self.is_json, put_map=seg_put or None
                )
            )
        return rule_list

    def _split_cached(self, rule_str: str) -> list[SourceRule]:
        with self._cache_lock:
            cache_key = (rule_str, self.is_json, self.is_regex)
            cached = self._string_cache.get(cache_key)
            if cached is None:
                cached = self._split_source_rule(rule_str)
                self._string_cache[cache_key] = cached
            return cached

    # ---------------------------------------------------------- makeUpRule
    def _make_up_rule(self, sr: SourceRule, result: Any) -> None:
        if sr.rule_param:
            info_val: list[str] = []
            for idx in range(len(sr.rule_param) - 1, -1, -1):
                reg_type = sr.rule_type[idx]
                param = sr.rule_param[idx]
                if reg_type > _DEFAULT_TYPE:
                    if isinstance(result, list) and len(result) > reg_type:
                        item = result[reg_type]
                        if item is not None:
                            info_val.insert(0, str(item))
                    else:
                        info_val.insert(0, param)
                elif reg_type == _JS_TYPE:
                    if sr.is_rule(param.strip()):
                        info_val.insert(0, self.get_string(param))
                    else:
                        ev = self.eval_js(param, result)
                        if ev is None:
                            continue
                        if isinstance(ev, float) and ev == int(ev) and abs(ev) < 1e15:
                            info_val.insert(0, "%.0f" % ev)
                        else:
                            info_val.insert(
                                0, ev if isinstance(ev, str) else _to_str(ev)
                            )
                elif reg_type == _GET_TYPE:
                    info_val.insert(0, self.get(param))
                else:
                    info_val.insert(0, param)
            sr.rule = "".join(info_val)

        parts = sr.rule.split("##")
        sr.rule = parts[0].strip()
        if len(parts) > 1:
            sr.replace_regex = parts[1]
        if len(parts) > 2:
            sr.replacement = parts[2]
        if len(parts) > 3:
            sr.replace_first = True

    def _apply_replace_regex(self, sr: SourceRule, value: str) -> str:
        if not sr.replace_regex:
            return value
        try:
            rx = re.compile(sr.replace_regex)
        except re.error:
            if sr.replace_first:
                return sr.replacement
            return value.replace(sr.replace_regex, sr.replacement)

        def expand(match: re.Match) -> str:
            # Java Matcher.appendReplacement 组引用语义（Kotlin replace 的
            # 替换串同为该语义）：$n/$nn 贪婪合法组号、${name} 命名组、
            # $0 整匹配、未参与匹配的合法组 → 空串、非法组号 → 报错。
            template = sr.replacement
            out: list[str] = []
            i, n = 0, len(template)
            while i < n:
                c = template[i]
                if c == "\\" and i + 1 < n and template[i + 1] in ("$", "\\"):
                    out.append(template[i + 1])
                    i += 2
                    continue
                if c != "$" or i + 1 >= n:
                    out.append(c)
                    i += 1
                    continue
                nxt = template[i + 1]
                if nxt.isdigit():
                    num = ""
                    j = i + 1
                    while j < n and template[j].isdigit():
                        candidate = num + template[j]
                        if int(candidate) <= rx.groups:
                            num = candidate
                            j += 1
                        else:
                            break
                    if not num:
                        # Java：首个数字非法组号 → IndexOutOfBounds
                        raise RuleError(f"替换串组号越界: $<{template[i + 1]}>")
                    g = match.group(int(num))
                    out.append(g if g is not None else "")
                    i = j
                    continue
                if nxt == "{":
                    end = template.find("}", i + 2)
                    name = template[i + 2 : end] if end != -1 else ""
                    if name:
                        try:
                            g = match.group(name)
                        except (IndexError, re.error) as exc:
                            raise RuleError(f"替换串命名组不存在: ${{{name}}}") from exc
                        out.append(g if g is not None else "")
                        i = end + 1
                        continue
                out.append(c)
                i += 1
            return "".join(out)

        if sr.replace_first:
            # MD3's ### suffix extracts the first match, then replaces within
            # that substring. It is not a replace-first over the full input.
            match = rx.search(value)
            if match is None:
                return ""
            try:
                return rx.sub(expand, match.group(0), count=1)
            except RuleError:
                return sr.replacement
        return rx.sub(expand, value)

    # ------------------------------------------------------------- dispatch
    def _analyzer_for(self, result: Any, mode: str):
        if mode == MODE_JSON:
            data = result
            if isinstance(data, str):
                data = json_loads_lenient(data)
            return AnalyzeByJSonPath(data)
        return AnalyzeByJSoup(result)

    def _eval_bindings(self, result: Any) -> dict[str, Any]:
        # 对齐 legado AnalyzeRule.evalJS 的绑定集合：java/cookie/cache/source/
        # book/result/baseUrl/chapter/title/src/nextChapterUrl（MD3 再加
        # rssArticle/fromBookInfo）。这些值是「每次求值的当次值」，由
        # eval_js 在每次求值前刷新，而不是只在求值器创建时固定。
        from .source_bridge import bridges_for

        chapter = self.chapter
        if chapter is None and self.chapter_title:
            chapter = {"title": self.chapter_title}
        return {
            "__bridge__": self.bridge,
            "cookie": {},
            "cache": {},
            "source": self.source or None,
            # legado 把 book 绑成 Book 实体（带 putCustomVariable / 可写属性）。
            # 传 dict 而非 None，BookBridge 才能挂上并提供这些方法；
            # 写 book.intro / book.durChapterIndex 也要回写到 self.book。
            "book": self.book if isinstance(self.book, dict) else None,
            "result": result,
            "baseUrl": self.base_url,
            "chapter": chapter,
            "title": self.chapter_title,
            "src": self.content
            if isinstance(self.content, (str, dict, list))
            else None,
            "nextChapterUrl": self.next_chapter_url,
            "rssArticle": self.rss_article,
            "fromBookInfo": self.from_book_info,
            "__ns__": bridges_for(self.source, self.book, chapter, self.rss_article)
            if self.source
            else {},
        }

    # eval_js 每次都要刷新的当次绑定（对齐参考 evalJS bindings 集合）
    _DYNAMIC_BINDINGS = (
        "result",
        "src",
        "baseUrl",
        "book",
        "chapter",
        "title",
        "nextChapterUrl",
        "rssArticle",
        "fromBookInfo",
    )

    def eval_js(self, js_code: str, result: Any = None) -> Any:
        if detect_engine() is None:
            raise RuleError(
                "未安装 quickjs，无法执行书源中的 JS 规则（pip install quickjs）"
            )
        ev = self._get_js_evaluator()
        # legado 会在执行 JS 前把规则串里的 {{...}} / @get:{...} 模板整体替换
        # （位置不限，@js: 块内也一样）。番茄 bookName 规则就这么写：
        #   gender = String({{$.gender}});
        # 不替换会变成 `String({{$.gender}})` → SyntaxError: invalid property name，
        # 该字段全落空，详情/发现页书名全空、整本书被跳过。
        js_code = self._resolve_js_templates(js_code, result)
        # 参考行为：每次 evalJS 都按当次内容构造 bindings。列表换元素、
        # 详情 init 换内容或换 URL 后，JS 里的 src/baseUrl/title/chapter
        # 都必须是当次值；source/book 等命名空间桥由 update_bindings 做
        # 字段合并，不会被普通 dict 覆盖掉方法。
        ev.update_bindings(
            {
                k: v
                for k, v in self._eval_bindings(result).items()
                if k in self._DYNAMIC_BINDINGS
            }
        )
        return ev.eval(js_code)

    def _get_js_evaluator(self) -> JsEvaluator:
        if self._js_evaluator is None:
            self._js_evaluator = JsEvaluator(self._eval_bindings(None))
        return self._js_evaluator

    def _resolve_js_templates(self, code: str, result: Any) -> str:
        """把嵌入 JS 代码里的 ``{{规则}}`` / ``@get:{key}`` 模板替换成实际值。

        语义对齐 ``_make_up_rule`` 里 _JS_TYPE / _GET_TYPE 的分支：``{{…}}``，
        内容是规则（``$.``/``@``/``//`` 开头）就按子规则 get_string 求值，
        否则当成 JS 表达式求值；``@get:{key}`` 取缓存变量。
        """

        def _repl(m: re.Match) -> str:
            get_key = m.group(1)
            if get_key is not None:
                return str(self.get(get_key) or "")
            param = (m.group(2) or "").strip()
            if self._is_nested_rule(param):
                return str(self.get_string(param, is_url=False, unescape=False))
            ev = self._get_js_evaluator().eval(param)
            if ev is None:
                return ""
            if isinstance(ev, float) and ev == int(ev) and abs(ev) < 1e15:
                return "%.0f" % ev
            return ev if isinstance(ev, str) else _to_str(ev)

        return EVAL_PATTERN.sub(_repl, code)

    @staticmethod
    def _is_nested_rule(s: str) -> bool:
        return s.startswith(("@", "$.", "$[", "//"))

    # -------------------------------------------------------------- results
    def get_string(
        self,
        rule_str: str | None,
        m_content: Any = None,
        is_url: bool = False,
        unescape: bool = True,
    ) -> str:
        if not rule_str:
            return ""
        return self._get_string_impl(
            self._split_cached(rule_str), m_content, is_url, unescape=unescape
        )

    def get_string_from_list(
        self,
        rules: list[SourceRule],
        m_content: Any = None,
        is_url: bool = False,
        unescape: bool = True,
    ) -> str:
        return self._get_string_impl(rules, m_content, is_url, unescape)

    def _get_string_impl(
        self,
        rule_list: list[SourceRule],
        m_content: Any = None,
        is_url: bool = False,
        unescape: bool = True,
    ) -> str:
        result: Any = None
        content = m_content if m_content is not None else self.content
        if content is not None and rule_list:
            result = content
            for sr in rule_list:
                self._run_put_map(sr)
                self._make_up_rule(sr, result)
                if result is None:
                    continue
                rule = sr.rule
                if rule.strip() or not sr.replace_regex:
                    result = self._dispatch(
                        sr, rule, result, is_url=is_url, want="string"
                    )
                if result is not None and sr.replace_regex:
                    items = result if isinstance(result, list) else [result]
                    items = [
                        self._apply_replace_regex(
                            sr, i if isinstance(i, str) else _to_str(i)
                        )
                        for i in items
                    ]
                    result = items if isinstance(result, list) else items[0]
        if result is None:
            result = ""
        result_str = result if isinstance(result, str) else _to_str(result)
        if unescape and "&" in result_str:
            result_str = html.unescape(result_str)
        if is_url:
            if not result_str.strip():
                return self.base_url
            return get_absolute_url(self.base_url, result_str.strip())
        return result_str

    def get_string_list(
        self, rule_str: str | None, m_content: Any = None, is_url: bool = False
    ) -> list[str] | None:
        if not rule_str:
            return None
        return self._get_string_list_impl(
            self._split_cached(rule_str), m_content, is_url
        )

    def _get_string_list_impl(
        self, rule_list: list[SourceRule], m_content: Any = None, is_url: bool = False
    ) -> list[str] | None:
        result: Any = None
        content = m_content if m_content is not None else self.content
        if content is not None and rule_list:
            result = content
            for sr in rule_list:
                self._run_put_map(sr)
                self._make_up_rule(sr, result)
                if result is None:
                    continue
                rule = sr.rule
                if rule and sr.mode == MODE_JS and isinstance(result, list):
                    # 列表阶段遇到 <js>/@js: 时，按元素逐个求值（compat 修复）：
                    # legado 的 stringList 里「&& 字段链 + 尾部 js」很常见，作者预期
                    # result 绑定到每个字段字符串而非整个数组。否则 result.replace 等
                    # 会在 JS 数组上抛 "not a function"。
                    mapped: list[Any] = []
                    for it in result:
                        ev = self.eval_js(
                            rule, it if isinstance(it, str) else _to_str(it)
                        )
                        if isinstance(ev, list):
                            mapped.extend(ev)
                        elif ev is not None:
                            mapped.append(ev)
                    result = mapped
                elif rule:
                    result = self._dispatch(
                        sr, rule, result, is_url=is_url, want="list"
                    )
                if sr.replace_regex and isinstance(result, list):
                    result = [
                        self._apply_replace_regex(
                            sr, i if isinstance(i, str) else _to_str(i)
                        )
                        for i in result
                    ]
                elif sr.replace_regex and isinstance(result, str):
                    result = self._apply_replace_regex(sr, result)
        if result is None:
            return None
        if isinstance(result, str):
            result = result.split("\n")
        if is_url and isinstance(result, list):
            urls: list[str] = []
            for u in result:
                absu = get_absolute_url(self.base_url, _to_str(u))
                if absu and absu not in urls:
                    urls.append(absu)
            return urls
        return (
            [_to_str(x) for x in result]
            if isinstance(result, list)
            else [_to_str(result)]
        )

    def get_element(self, rule_str: str) -> Any:
        if not rule_str:
            return None
        result: Any = self.content
        rule_list = self._split_source_rule(rule_str, all_in_one=True)
        for sr in rule_list:
            self._run_put_map(sr)
            self._make_up_rule(sr, result)
            if result is None:
                continue
            rule = sr.rule
            if sr.mode == MODE_REGEX:
                regs = [r for r in rule.split("&&") if r.strip()]
                got = regex_get_element(_to_str(result), regs)
                result = got
                continue
            if rule:
                result = self._dispatch(sr, rule, result, want="element_single")
            if sr.replace_regex:
                result = self._apply_replace_regex(sr, _to_str(result))
        return result

    def get_elements(self, rule_str: str) -> list[Any]:
        result: Any = self.content
        rule_list = self._split_source_rule(rule_str, all_in_one=True)
        for sr in rule_list:
            self._run_put_map(sr)
            if result is None:
                continue
            rule = sr.rule
            if sr.mode == MODE_REGEX:
                regs = [r for r in rule.split("&&") if r.strip()]
                result = regex_get_elements(_to_str(result), regs)
                continue
            # NOTE: legado's getElements does NOT run makeUpRule (bug-compatible)
            if rule:
                result = self._dispatch(sr, rule, result, want="elements")
        if isinstance(result, list):
            return result
        if result is None:
            return []
        return [result]

    def _dispatch(
        self,
        sr: SourceRule,
        rule: str,
        result: Any,
        is_url: bool = False,
        want: str = "string",
    ) -> Any:
        if sr.mode == MODE_JS:
            ev = self.eval_js(rule, result)
            return ev
        if sr.mode == MODE_WEBJS:
            return self._webjs_result(rule, result, want)
        if sr.mode == MODE_REGEX:
            # legado: template segments fall through to `else -> rule`
            if want == "string":
                return rule
            return [rule]
        if sr.mode == MODE_JSON:
            analyzer = self._analyzer_for(result, MODE_JSON)
            if want == "list":
                return analyzer.get_string_list(rule)
            if want == "elements":
                return analyzer.get_list(rule)
            if want == "element_single":
                return analyzer.get_object(rule)
            return analyzer.get_string(rule)
        if sr.mode == MODE_XPATH:
            analyzer = AnalyzeByXPath(
                result if isinstance(result, str) else _to_str(result)
            )
            if want == "list":
                return analyzer.get_string_list(rule)
            if want in ("elements", "element_single"):
                return analyzer.get_elements(rule)
            return analyzer.get_string(rule)
        # Default — jsoup
        analyzer = AnalyzeByJSoup(result)
        if want == "list":
            # URL 列表同样返回全部命中（legado getStringList(isUrl) 逐项
            # 绝对化；绝对化在 _get_string_list_impl 统一做）。
            return analyzer.get_string_list(rule)
        if want == "elements":
            return HtmlElements(analyzer.get_elements(rule))
        if want == "element_single":
            els = HtmlElements(analyzer.get_elements(rule))
            return els
        if is_url:
            return analyzer.get_string0(rule)
        return analyzer.get_string(rule)

    def _webjs_result(self, code: str, result: Any, want: str) -> Any:
        """MD3 getWebJsResult: original DOM, JSON-string previous result.

        The four result APIs have different JSON restoration contracts. A
        string is returned verbatim; element APIs require maps/map arrays.
        """
        from .analyze_url import AnalyzeUrl
        from .browser_host import browser_host

        url = self.base_url or str(self.source.get("bookSourceUrl") or "")
        headers = AnalyzeUrl(url, source=self.source).spec().headers if url else {}
        response = browser_host().render_inline(
            url,
            html=_to_str(self.content),
            js=code,
            headers=headers,
            cookie_jar=self.source.get("enabledCookieJar") is not False,
            result=json.dumps(_to_jsonable(result), ensure_ascii=False),
            rule_bridge=self.bridge,
            timeout=10000,
            cache_first=True,
        )
        if response.error:
            raise RuleError(response.error)
        raw = response.body
        if want == "string":
            return raw
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
        if want == "list":
            return parsed if isinstance(parsed, list) else raw
        if want == "element_single":
            return parsed if isinstance(parsed, dict) else None
        return (
            parsed
            if isinstance(parsed, list)
            and all(isinstance(item, dict) for item in parsed)
            else []
        )

    def _run_put_map(self, sr: SourceRule) -> None:
        for k, v in sr.put_map.items():
            self.put(k, self.get_string(v))


def _to_str(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, float) and obj == int(obj) and abs(obj) < 1e15:
        return str(int(obj))
    if isinstance(obj, bytes):
        return obj.decode("utf-8", "replace")
    # lxml 元素：与旧 bs4 行为一致，str(元素) 应得到其外层 HTML，
    # 而不是 "<Element div at 0x...>" 这样的对象描述。
    from .analyzer_css import HTML_ELEMENT, _outer_html

    if isinstance(obj, HTML_ELEMENT):
        return _outer_html(obj)
    if isinstance(obj, HtmlElements):
        return "\n".join(_outer_html(item) for item in obj)
    if isinstance(obj, (dict, list)):
        try:
            return json.dumps(_to_jsonable(obj), ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return str(obj)
    return str(obj)
