"""Gson-style option literals, parsed as data without an expression evaluator."""

import json
import re


class _Reader:
    # JsonReader.isLiteral delimiters. Smart quotes are ordinary literal text.
    DELIMITERS = set("/\\;#={}[]:, \t\f\r\n")

    def __init__(self, text):
        self.text = text
        self.pos = 0

    def peek(self):
        while self.pos < len(self.text):
            if self.text[self.pos] in " \t\f\r\n":
                self.pos += 1
            elif self.text.startswith("//", self.pos) or self.text[self.pos] == "#":
                end = self.text.find("\n", self.pos)
                self.pos = len(self.text) if end < 0 else end + 1
            elif self.text.startswith("/*", self.pos):
                end = self.text.find("*/", self.pos + 2)
                if end < 0:
                    raise ValueError("Unterminated option comment")
                self.pos = end + 2
            else:
                return self.text[self.pos]
        return ""

    def literal(self):
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] not in self.DELIMITERS:
            self.pos += 1
        if start == self.pos:
            raise ValueError("Expected option literal")
        return self.text[start : self.pos]

    def quoted(self):
        quote = self.text[self.pos]
        self.pos += 1
        out = []
        escapes = {
            "t": "\t",
            "b": "\b",
            "n": "\n",
            "r": "\r",
            "f": "\f",
            "\n": "\n",
            "\r": "\r",
            '"': '"',
            "'": "'",
            "/": "/",
            "\\": "\\",
        }
        while self.pos < len(self.text):
            char = self.text[self.pos]
            self.pos += 1
            if char == quote:
                return (
                    "".join(out)
                    .encode("utf-16-le", "surrogatepass")
                    .decode("utf-16-le", "surrogatepass")
                )
            if char == "\\":
                if self.pos >= len(self.text):
                    break
                char = self.text[self.pos]
                self.pos += 1
                if char == "u":
                    digits = self.text[self.pos : self.pos + 4]
                    if not re.fullmatch("[0-9a-fA-F]{4}", digits):
                        raise ValueError("Invalid option unicode escape")
                    out.append(chr(int(digits, 16)))
                    self.pos += 4
                elif char in escapes:
                    out.append(escapes[char])
                else:
                    raise ValueError("Invalid option escape")
            else:
                out.append(char)
        raise ValueError("Unterminated option string")

    def value(self, depth=0):
        if depth > 64:
            raise ValueError("Option object too deeply nested")
        char = self.peek()
        if char and char in "\"'":
            return self.quoted()
        if char == "{":
            self.pos += 1
            result = {}
            if self.peek() == "}":
                self.pos += 1
                return result
            while True:
                char = self.peek()
                key = self.quoted() if char and char in "\"'" else self.literal()
                separator = self.peek()
                if separator not in (":", "="):
                    raise ValueError("Expected option name separator")
                self.pos += 1
                if separator == "=" and self.text.startswith(">", self.pos):
                    self.pos += 1
                result[key] = self.value(depth + 1)
                separator = self.peek()
                self.pos += 1
                if separator == "}":
                    return result
                if separator not in (",", ";"):
                    raise ValueError("Unterminated option object")
        if char == "[":
            self.pos += 1
            result = []
            if self.peek() == "]":
                self.pos += 1
                return result
            while True:
                char = self.peek()
                if char in (",", ";", "]"):
                    result.append(None)
                else:
                    result.append(self.value(depth + 1))
                separator = self.peek()
                self.pos += 1
                if separator == "]":
                    return result
                if separator not in (",", ";"):
                    raise ValueError("Unterminated option array")
        token = self.literal()
        keywords = {"true": True, "false": False, "null": None}
        if token.lower() in keywords:
            return keywords[token.lower()]
        if re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", token):
            return json.loads(token)
        return token


def parse_options(text):
    if len(text) > 1024 * 1024:
        raise ValueError("Option object too large")
    reader = _Reader(text)
    value = reader.value()
    if reader.peek():
        raise ValueError("Trailing option data")
    if not isinstance(value, dict):
        raise ValueError("URL options must be an object")
    return value
