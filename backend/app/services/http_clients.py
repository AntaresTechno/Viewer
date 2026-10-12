"""Reuse transports while keeping implicit cookies local to one request chain."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx


class _RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


def _jar(enabled: bool = False) -> httpx.Cookies:
    return httpx.Cookies(
        CookieJar(policy=DefaultCookiePolicy() if enabled else _RejectCookies())
    )


_cookies: ContextVar[httpx.Cookies | None] = ContextVar("request_cookies", default=None)


@contextmanager
def cookie_scope(enabled: bool):
    token = _cookies.set(_jar(enabled))
    try:
        yield
    finally:
        _cookies.reset(token)


class _Cookies:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cookies = _jar()

    @property
    def cookies(self) -> httpx.Cookies:
        current = _cookies.get()
        return current if current is not None else self._cookies

    @cookies.setter
    def cookies(self, value) -> None:
        self._cookies = _jar()


class SyncClient(_Cookies, httpx.Client):
    pass


class AsyncClient(_Cookies, httpx.AsyncClient):
    pass
