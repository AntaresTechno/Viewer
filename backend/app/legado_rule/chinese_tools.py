"""Chinese text conversion for Legado's java.t2s / java.s2t helpers."""

from __future__ import annotations

from functools import lru_cache

from opencc import OpenCC


@lru_cache(maxsize=2)
def _converter(mode: str) -> OpenCC:
    return OpenCC(mode)


def chinese_t2s(text: str) -> str:
    return _converter("t2s").convert(text) if text else ""


def chinese_s2t(text: str) -> str:
    return _converter("s2t").convert(text) if text else ""
