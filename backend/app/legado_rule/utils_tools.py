"""Source-independent StringUtils and JsURL value objects."""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import unquote_plus, urljoin, urlsplit

_NUMBERS = dict(
    zip(
        "〇零一二三四五六七八九壹贰叁肆伍陆柒捌玖两兩十拾百佰千仟万萬亿億",
        [
            0,
            0,
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            1,
            2,
            3,
            4,
            5,
            6,
            7,
            8,
            9,
            2,
            2,
            10,
            10,
            100,
            100,
            1000,
            1000,
            10000,
            10000,
            100000000,
            100000000,
        ],
        strict=True,
    )
)


def string_to_int(value: str | None) -> int:
    if value is None:
        return -1
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value)))
    if re.fullmatch(r"[+-]?\d+", text, flags=re.ASCII):
        number = int(text)
        return number if -(2**31) <= number < 2**31 else -1
    result = temporary = billion = 0
    try:
        for index, char in enumerate(text):
            number = _NUMBERS[char]
            if number == 100000000:
                result = (result + temporary) * number
                billion = billion * number + result
                result = temporary = 0
            elif number == 10000:
                result = (result + temporary) * number
                temporary = 0
            elif number >= 10:
                result += number * (temporary or 1)
                temporary = 0
            elif (
                index >= 2 and index == len(text) - 1 and _NUMBERS[text[index - 1]] > 10
            ):
                temporary = number * _NUMBERS[text[index - 1]] // 10
            else:
                temporary = temporary * 10 + number
    except KeyError:
        return -1
    return ((result + temporary + billion + 2**31) % 2**32) - 2**31


class JsUrlData:
    def __init__(self, url: str, base_url: str | None = None):
        self.url = urljoin(base_url, url) if base_url else url
        parsed = urlsplit(self.url)
        if not parsed.scheme or not parsed.hostname:
            raise ValueError("JsURL requires an absolute URL or a valid base URL")
        self.host = parsed.hostname
        host = f"[{self.host}]" if ":" in self.host else self.host
        self.origin = f"{parsed.scheme}://{host}" + (
            f":{parsed.port}" if parsed.port else ""
        )
        self.pathname = parsed.path
        self.search = "?" + parsed.query if "?" in self.url.split("#", 1)[0] else ""
        self.search_params = None
        if self.search:
            self.search_params = {}
            for item in parsed.query.split("&"):
                parts = item.split("=", 1)
                if len(parts) != 2:
                    raise ValueError("JsURL query parameter has no value")
                self.search_params[parts[0]] = unquote_plus(parts[1], encoding="utf-8")

    def to_dict(self) -> dict:
        return {
            "host": self.host,
            "origin": self.origin,
            "pathname": self.pathname,
            "search": self.search,
            "searchParams": self.search_params,
        }
