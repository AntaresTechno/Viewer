"""Jsoup selector predicates on an isolated tree, returning original nodes."""

import copy
import re
import secrets

from .analyzer_css import _compile_css, _own_text, _text


class JsoupSelector:
    def __init__(self):
        self.cache = {}
        self.visits = 0

    @staticmethod
    def closing(text, start, opening, closing):
        depth, quote, escaped = 1, None, False
        for i in range(start + 1, len(text)):
            char = text[i]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif quote:
                if char == quote:
                    quote = None
            elif char in "\"'" and opening == "[":
                quote = char
            elif char == opening:
                depth += 1
            elif char == closing:
                depth -= 1
                if depth == 0:
                    return i
        raise ValueError("Unclosed Jsoup selector")

    def select(self, scope, query, depth=0):
        if depth > 24:
            raise ValueError("Jsoup selector nesting exceeds host limit")
        key = (id(scope), query)
        if key in self.cache:
            return self.cache[key]
        originals = [n for n in scope.iter() if isinstance(n.tag, str)]
        self.visits += len(originals)
        if self.visits > 1000000:
            raise ValueError("Jsoup selector work exceeds host limit")
        cloned = copy.deepcopy(scope)
        copies = [n for n in cloned.iter() if isinstance(n.tag, str)]
        mapping = dict(zip(copies, originals))
        markers, out, i = [], [], 0
        prefix = "data-viewer-selector-" + secrets.token_hex(8) + "-"
        while i < len(query):
            if query[i] == "[":
                end = self.closing(query, i, "[", "]")
                expression = query[i + 1 : end].strip()
                match = re.fullmatch(
                    r"([\w:-]+)\s*(?:([!~^$*|]?=)\s*(.*))?", expression, re.S
                )
                if not match:
                    raise ValueError("Unsupported Jsoup attribute expression")
                name, op, value = match.groups()
                value = (value or "").strip()
                if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                    value = value[1:-1]
                pattern = re.compile(value) if op == "~=" else None

                def attribute(node, name=name, op=op, value=value, pattern=pattern):
                    present, actual = name in node.attrib, node.get(name, "")
                    if op is None:
                        return present
                    if op == "!=":
                        return actual != value or not present
                    if not present:
                        return False
                    return {
                        "=": lambda: actual == value,
                        "^=": lambda: actual.startswith(value),
                        "$=": lambda: actual.endswith(value),
                        "*=": lambda: value in actual,
                        "|=": lambda: actual == value or actual.startswith(value + "-"),
                        "~=": lambda: bool(pattern.search(actual)),
                    }[op]()

                markers.append(attribute)
                out.append("[" + prefix + str(len(markers)) + "]")
                i = end + 1
                continue
            match = re.match(
                r":(has|not|matchesOwn|matches|containsOwn|contains|eq|lt|gt)\(",
                query[i:],
            )
            if match:
                opening = i + len(match.group()) - 1
                end = self.closing(query, opening, "(", ")")
                arg, kind = query[opening + 1 : end], match[1]
                if kind in ("matches", "matchesOwn"):
                    pattern = re.compile(arg)
                    getter = _own_text if kind == "matchesOwn" else _text
                    predicate = lambda n, p=pattern, g=getter: bool(p.search(g(n)))
                elif kind in ("contains", "containsOwn"):
                    getter = _own_text if kind == "containsOwn" else _text
                    predicate = lambda n, a=arg.lower(), g=getter: a in g(n).lower()
                elif kind == "has":
                    predicate = lambda n, a=arg: any(
                        found is not n for found in self.select(n, a, depth + 1)
                    )
                elif kind == "not":
                    predicate = lambda n, a=arg: (
                        n not in self.select(n.getroottree().getroot(), a, depth + 1)
                    )
                else:
                    number = int(arg.strip())

                    def predicate(n, kind=kind, number=number):
                        parent = n.getparent()
                        index = (
                            0
                            if parent is None
                            else [
                                child for child in parent if isinstance(child.tag, str)
                            ].index(n)
                        )
                        return (
                            index == number
                            if kind == "eq"
                            else index < number
                            if kind == "lt"
                            else index > number
                        )

                markers.append(predicate)
                out.append("[" + prefix + str(len(markers)) + "]")
                i = end + 1
                continue
            out.append(query[i])
            i += 1
        css = "".join(out).strip()
        if css.startswith((">", "+", "~")):
            css = ":scope " + css
        for j, predicate in enumerate(markers, 1):
            marker = prefix + str(j)
            for original, node in zip(originals, copies):
                if predicate(original):
                    node.set(marker, "1")
        result = [mapping[n] for n in _compile_css(css)(cloned)]
        self.cache[key] = result
        return result
