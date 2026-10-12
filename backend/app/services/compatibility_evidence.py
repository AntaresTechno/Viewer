"""Evidence categories are distinct from generic execution exceptions."""

from __future__ import annotations

import re


def category(
    message, *, confirmed_contract=False, legal_empty=False, invalid_payload=False
):
    if legal_empty:
        return "legal_empty"
    if confirmed_contract:
        return "engine_difference"
    if invalid_payload:
        return "upstream_data"
    text = (
        f"{type(message).__name__}: {message}"
        if isinstance(message, BaseException)
        else str(message)
    )
    if re.search(
        r"验证码|Cloudflare|Just a moment|需要.*登录|请.*登录|login required|人工验证",
        text,
        re.I,
    ):
        return "verification_limit"
    if re.search(r"HTTP \d{3}", text):
        return "http"
    if re.search(
        r"timeout|timed out|超时|ERR_|Connect|连接|SSL|TLS|certificate|getaddrinfo|resolve|Name or service",
        text,
        re.I,
    ):
        return "network"
    return "unconfirmed_difference"
