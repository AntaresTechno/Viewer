"""Port of AnalyzeByJSonPath.kt using jsonpath-ng."""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from jsonpath_ng import parse as jp_parse
from jsonpath_ng.ext import parse as ext_parse
from jsonpath_ng.jsonpath import DatumInContext, Fields, Index, JSONPath

from .exceptions import RuleError
from .rule_analyzer import RuleAnalyzer

# 表达式解析缓存（进程内复用；ext/jp 双引擎均失败的表达式也缓存失败，
# 避免「一次失败永久降级」或重复解析开销）。
_PARSE_CACHE: dict[str, Any] = {}
_PARSE_LOCK = threading.Lock()

# Jayway length() 函数：jsonpath-ng 不支持，读取时手工展开。
_LENGTH_TAIL = re.compile(r"\.length\(\)\s*$")


def json_loads_lenient(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:
        # common legado sources ship slightly-broken JSON
        cleaned = text.strip().lstrip("\ufeff")
        try:
            return json.loads(cleaned)
        except Exception:
            raise RuleError("JSON 解析失败") from None


class _Ctx:
    def __init__(self, data: Any):
        self.data = data


class _JaywayWildcard(Fields):
    def find(self, datum):
        datum = DatumInContext.wrap(datum)
        if isinstance(datum.value, list):
            return [
                DatumInContext(value, path=Index(index), context=datum)
                for index, value in enumerate(datum.value)
            ]
        return super().find(datum)


def _jayway_wildcards(expr):
    # Jayway's .* expands both objects and arrays; jsonpath-ng Fields('*')
    # otherwise only expands objects.
    if isinstance(expr, Fields) and expr.fields == ("*",):
        return _JaywayWildcard("*")
    for attr in ("left", "right", "child"):
        child = getattr(expr, attr, None)
        if isinstance(child, JSONPath):
            setattr(expr, attr, _jayway_wildcards(child))
    return expr


def compile_path(rule: str):
    cached = _PARSE_CACHE.get(rule)
    if cached is not None:
        return cached[0]
    expr = None
    try:
        expr = ext_parse(rule)
    except Exception:  # noqa: BLE001
        # ext 引擎不支持的方言回退基础引擎；不再做全局降级——
        # 一个不支持的指令不得影响后续原本可用的表达式。
        try:
            expr = jp_parse(rule)
        except Exception:  # noqa: BLE001
            expr = None
    with _PARSE_LOCK:
        if expr is not None:
            expr = _jayway_wildcards(expr)
        _PARSE_CACHE[rule] = (expr,)
    return expr


def read_path(data: Any, rule: str) -> Any:
    """Jayway-ish read: missing path yields None instead of raising."""
    length_tail = _LENGTH_TAIL.search(rule)
    if length_tail:
        return _read_length(data, rule[: length_tail.start()])
    expr = compile_path(rule)
    if expr is None:
        raise RuleError(f"JSONPath 无法解析: {rule}")
    matches = [m.value for m in expr.find(data)]
    if not matches:
        return None
    return matches if len(matches) > 1 else matches[0]


def _read_length(data: Any, base_rule: str):
    """Jayway ``$.x.length()``：对解析结果取数组/对象/字符串长度。"""
    if base_rule.endswith("$"):
        targets = [data] if data is not None else []
    else:
        targets = _resolve_all(data, base_rule)
    lengths = []
    for target in targets:
        if isinstance(target, (list, dict, str)):
            lengths.append(len(target))
    if not lengths:
        return None
    return lengths if len(lengths) > 1 else lengths[0]


def _resolve_all(data: Any, rule: str) -> list[Any]:
    expr = compile_path(rule)
    if expr is None:
        raise RuleError(f"JSONPath 无法解析: {rule}")
    return [m.value for m in expr.find(data)]


class AnalyzeByJSonPath:
    def __init__(self, json_data: Any):
        self.ctx = _Ctx(json_data)

    # -------------------------------------------------------------- strings
    def get_string(self, rule: str) -> str | None:
        if not rule:
            return None
        ra = RuleAnalyzer(rule, code=True)
        rules = ra.split_rule("&&", "||")

        if len(rules) == 1:
            ra.reset_pos()
            result = ra.inner_rule_braced("{$.", lambda inner: self.get_string(inner))
            if result == "":
                ob = read_path(self.ctx.data, rule)
                if ob is None:
                    return None
                if isinstance(ob, list):
                    return "\n".join(_scalar_str(o) for o in ob)
                return _scalar_str(ob) if not isinstance(ob, str) else ob
            return result

        parts: list[str] = []
        for rl in rules:
            temp = self.get_string(rl)
            if temp:
                parts.append(temp)
                if ra.elements_type == "||":
                    break
        return "\n".join(parts) if parts else None

    def get_string_list(self, rule: str) -> list[str]:
        result: list[str] = []
        if not rule:
            return result
        ra = RuleAnalyzer(rule, code=True)
        rules = ra.split_rule("&&", "||", "%%")

        if len(rules) == 1:
            ra.reset_pos()
            st = ra.inner_rule_braced("{$.", lambda inner: self.get_string(inner))
            if st == "":
                obj = read_path(self.ctx.data, rule)
                if obj is None:
                    return result
                if isinstance(obj, list):
                    result.extend(_scalar_str(o) for o in obj)
                else:
                    result.append(_scalar_str(obj))
            elif st != "":
                result.append(st)
            return result

        results: list[list[str]] = []
        for rl in rules:
            temp = self.get_string_list(rl)
            if temp:
                results.append(temp)
                if ra.elements_type == "||":
                    break
        if results:
            if ra.elements_type == "%%":
                for i in range(len(results[0])):
                    for group in results:
                        if i < len(group):
                            result.append(group[i])
            else:
                for group in results:
                    result.extend(group)
        return result

    # -------------------------------------------------------------- objects
    def get_object(self, rule: str) -> Any:
        return read_path(self.ctx.data, rule)

    def get_list(self, rule: str) -> list[Any]:
        result: list[Any] = []
        if not rule:
            return result
        ra = RuleAnalyzer(rule, code=True)
        rules = ra.split_rule("&&", "||", "%%")
        if len(rules) == 1:
            try:
                got = read_path(self.ctx.data, rule)
            except Exception:  # noqa: BLE001
                return result
            if isinstance(got, list):
                return got
            if got is not None:
                result.append(got)
            return result

        results: list[list[Any]] = []
        for rl in rules:
            temp = self.get_list(rl)
            if temp:
                results.append(temp)
                if ra.elements_type == "||":
                    break
        if results:
            if ra.elements_type == "%%":
                for i in range(len(results[0])):
                    for group in results:
                        if i < len(group):
                            result.append(group[i])
            else:
                for group in results:
                    result.extend(group)
        return result


def _scalar_str(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, float) and obj == int(obj) and abs(obj) < 1e15:
        return str(int(obj))
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (dict, list)):
        return json.dumps(obj, ensure_ascii=False)
    return str(obj)
