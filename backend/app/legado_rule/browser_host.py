"""Explicit browser port; rule semantics do not depend on application plugins."""

from typing import Protocol

from .analyze_url import RequestSpec
from .exceptions import RuleError
from .net import StrResponse


class BrowserHost(Protocol):
    def enabled(self) -> bool: ...
    def render_request(
        self,
        spec: RequestSpec,
        timeout: float | None = None,
        *,
        html: str | None = None,
        content_web_js: str = "",
        source_regex: str = "",
    ) -> StrResponse: ...
    def render_inline(self, url: str, **options) -> StrResponse: ...
    def request_verification_code(
        self, image_url: str, *, source: dict, base_url: str
    ) -> str: ...
    def request_verification(
        self,
        url: str,
        title: str,
        *,
        source: dict,
        html: str | None,
        wait: bool,
        refetch: bool,
    ) -> StrResponse | None: ...


_host: BrowserHost | None = None


def configure_browser_host(host: BrowserHost) -> None:
    global _host
    _host = host


def browser_host() -> BrowserHost:
    if _host is None:
        raise RuleError("Legado 浏览器宿主未配置")
    return _host
