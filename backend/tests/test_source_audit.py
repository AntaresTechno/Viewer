"""The audit's direct mode must override environmental and source proxies."""

import asyncio

import httpx
import pytest

from scripts.audit_sources import direct_browser_options, failure, install_direct_http


def test_direct_http_overrides_environment_and_explicit_proxy(monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    # Record the original methods so the process-local policy is rolled back.
    monkeypatch.setattr(httpx.Client, "__init__", httpx.Client.__init__)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", httpx.AsyncClient.__init__)
    evidence = install_direct_http()
    with httpx.Client(proxy="http://127.0.0.1:2", trust_env=True) as client:
        assert client._trust_env is False
        assert type(client._transport._pool).__name__ == "ConnectionPool"
        assert not client._mounts

    async def check_async():
        async with httpx.AsyncClient(proxy="http://127.0.0.1:3") as client:
            assert client._trust_env is False
            assert type(client._transport._pool).__name__ == "AsyncConnectionPool"
            assert not client._mounts

    asyncio.run(check_async())
    assert evidence["httpClientProxyOptionsSuppressed"] == 2
    assert set(evidence["environmentProxyVariablesRemoved"]) == {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
    }
    with pytest.raises(RuntimeError, match="custom HTTP"):
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200)))


def test_direct_browser_preserves_other_options_and_overrides_all_proxy_modes():
    evidence = {"browserProxyOptionsSuppressed": 0}
    options = {
        "headless": True,
        "proxy": {"server": "http://127.0.0.1:1"},
        "args": [
            "--disable-gpu",
            "--proxy-server=localhost:2",
            "--proxy-pac-url=http://localhost/a",
        ],
    }
    result = direct_browser_options(options, evidence)
    assert result == {"headless": True, "args": ["--disable-gpu", "--no-proxy-server"]}
    assert "proxy" in options
    assert evidence["browserProxyOptionsSuppressed"] == 1


def test_empty_exception_message_retains_location():
    try:
        raise AssertionError()
    except AssertionError as exc:
        result = failure(exc)
    assert result["error"] == ""
    assert result["exception"] == "AssertionError"
    assert (
        result["trace"][-1]["function"]
        == "test_empty_exception_message_retains_location"
    )
