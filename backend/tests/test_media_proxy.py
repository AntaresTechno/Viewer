"""Short-lived ticket integrity + SSRF-safe proxy guards (plan §8.6/§9.5)."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.plugins.media import proxy, tickets


def test_ticket_roundtrip():
    t = tickets.make_ticket(
        user_id=7, library_item_id=3, unit_key="ep5", resource_index=1, ttl_seconds=60
    )
    payload = tickets.verify_ticket(t)
    assert payload is not None
    assert payload["u"] == 7
    assert payload["li"] == 3
    assert payload["uKey"] == "ep5"
    assert payload["i"] == 1


def test_ticket_tamper_rejected():
    t = tickets.make_ticket(
        user_id=7, library_item_id=3, unit_key="ep5", resource_index=0
    )
    body, sig = t.split(".")
    tampered = body + "x." + sig
    assert tickets.verify_ticket(tampered) is None
    # 篡改签名
    assert tickets.verify_ticket(body + "." + sig[::-1]) is None


def test_ticket_expired():
    t = tickets.make_ticket(
        user_id=7, library_item_id=3, unit_key="u", resource_index=0, ttl_seconds=1
    )
    # 人为让 exp 过去
    payload = tickets.verify_ticket(t)
    assert payload is not None
    # 狂快过期场景：直接构造一个过去的票据
    import base64
    import hashlib
    import hmac
    import json

    raw = json.dumps(
        {
            "v": 1,
            "u": 7,
            "li": 3,
            "uKey": "u",
            "i": 0,
            "exp": int(time.time()) - 10,
            "nonce": "abc",
        }
    )
    body = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    sig = hmac.new(
        __import__(
            "app.core.config", fromlist=["settings"]
        ).settings.secret_key.encode(),
        body.encode(),
        hashlib.sha256,
    ).hexdigest()
    assert tickets.verify_ticket(f"{body}.{sig}") is None


def _blocked(url: str) -> bool:
    return proxy._is_blocked_target(url) is not None


def test_proxy_blocks_private_and_metadata(monkeypatch):
    monkeypatch.setattr(proxy, "_resolve", lambda host: ["93.184.216.34"])
    assert _blocked("http://127.0.0.1:8080/video.mp4")
    assert _blocked("http://localhost/v")
    assert _blocked("http://169.254.169.254/latest/meta-data")
    assert _blocked("http://10.0.0.5/x")
    assert _blocked("http://192.168.1.5/x")
    assert _blocked("http://172.16.0.9/x")
    assert _blocked("file:///etc/passwd")
    assert _blocked("ftp://host/x")
    assert not _blocked("https://example.com/video.mp4")


def test_proxy_blocks_hostname_resolving_to_private(monkeypatch):
    monkeypatch.setattr(proxy, "_resolve", lambda host: ["93.184.216.34", "10.0.0.1"])
    assert _blocked("https://media.example.invalid/v.mp4")


def test_proxy_blocks_unresolved_hostname(monkeypatch):
    def fail(host):
        raise OSError("DNS failure")

    monkeypatch.setattr(proxy, "_resolve", fail)
    assert _blocked("https://media.example.invalid/v.mp4")
    monkeypatch.setattr(proxy, "_resolve", lambda host: [])
    assert _blocked("https://media.example.invalid/v.mp4")


def test_proxy_whitelist_does_not_allow_mapped_loopback_or_metadata(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "media_allow_private", ["0.0.0.0/0", "::/0"])
    assert not _blocked("http://10.0.0.1/media")
    assert _blocked("http://[::ffff:127.0.0.1]/media")
    assert _blocked("http://[::ffff:169.254.169.254]/latest")
    assert _blocked("http://100.100.100.200/latest")


def mock_upstream(monkeypatch, handler):
    """Real HTTPX redirect/stream behavior with deterministic DNS and transport."""
    original = httpx.AsyncClient
    clients, kwargs = [], []

    def client(**options):
        kwargs.append(options)
        obj = original(**options, transport=httpx.MockTransport(handler))
        clients.append(obj)
        return obj

    monkeypatch.setattr(proxy, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(proxy.httpx, "AsyncClient", client)
    return clients, kwargs


def test_proxy_streams_safe_relative_redirect_and_range(monkeypatch):
    requests, responses = [], []

    def handler(req):
        requests.append(req)
        res = (
            httpx.Response(
                302,
                headers={"location": "/final"},
                stream=httpx.ByteStream(b"redirect"),
            )
            if req.url.path == "/start"
            else httpx.Response(
                206,
                headers={"content-range": "bytes 0-4/5"},
                stream=httpx.ByteStream(b"media"),
            )
        )
        responses.append(res)
        return res

    clients, options = mock_upstream(monkeypatch, handler)

    async def scenario():
        resp, client = await proxy.open_upstream(
            url="https://public.example/start",
            headers={"Referer": "https://origin.example"},
            range_header="bytes=0-4",
        )
        assert resp.status_code == 206
        assert resp.headers["content-range"] == "bytes 0-4/5"
        assert responses[0].is_closed and clients[0].is_closed
        assert not resp.is_closed
        assert b"".join([chunk async for chunk in resp.aiter_raw()]) == b"media"
        await resp.aclose()
        await client.aclose()

    asyncio.run(scenario())
    assert [req.url.path for req in requests] == ["/start", "/final"]
    assert all(req.headers["range"] == "bytes=0-4" for req in requests)
    assert all(
        opt["verify"] is True and opt["follow_redirects"] is False for opt in options
    )
    assert all(c.is_closed for c in clients)


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1/private",
        "http://10.0.0.1/private",
        "http://169.254.169.254/latest",
        "file:///etc/passwd",
        "https://user:password@public.example/private",
    ],
)
def test_proxy_blocks_unsafe_redirect_before_sending(monkeypatch, target):
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(302, headers={"location": target})

    clients, _ = mock_upstream(monkeypatch, handler)

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy.open_upstream(
                url="https://public.example/start", headers={}, range_header=None
            )

    asyncio.run(scenario())
    assert len(requests) == 1
    assert all(c.is_closed for c in clients)


def test_proxy_checks_later_redirect_hops(monkeypatch):
    requests = []

    def handler(req):
        requests.append(req)
        target = (
            "https://other.example/second"
            if len(requests) == 1
            else "http://[::1]/private"
        )
        return httpx.Response(307, headers={"location": target})

    clients, _ = mock_upstream(monkeypatch, handler)

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy.open_upstream(
                url="https://public.example/start", headers={}, range_header=None
            )

    asyncio.run(scenario())
    assert len(requests) == 2
    assert all(c.is_closed for c in clients)


def test_proxy_limits_redirects(monkeypatch):
    clients, _ = mock_upstream(
        monkeypatch, lambda req: httpx.Response(302, headers={"location": "/loop"})
    )

    async def scenario():
        with pytest.raises(httpx.TooManyRedirects):
            await proxy.open_upstream(
                url="https://public.example/loop", headers={}, range_header=None
            )

    asyncio.run(scenario())
    assert len(clients) == proxy._MAX_REDIRECTS + 1
    assert all(c.is_closed for c in clients)


def test_proxy_tls_exception_is_scoped_to_exact_host(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "media_tls_insecure_hosts", ["public.example"])

    def handler(req):
        if req.url.host == "public.example":
            return httpx.Response(
                302, headers={"location": "https://sub.public.example/final"}
            )
        return httpx.Response(200, stream=httpx.ByteStream(b"media"))

    clients, options = mock_upstream(monkeypatch, handler)

    async def scenario():
        resp, client = await proxy.open_upstream(
            url="https://public.example/start", headers={}, range_header=None
        )
        await resp.aclose()
        await client.aclose()

    asyncio.run(scenario())
    assert [opt["verify"] for opt in options] == [False, True]
    assert all(c.is_closed for c in clients)


@pytest.mark.parametrize(
    "failure", [httpx.ConnectError("failed"), asyncio.CancelledError()]
)
def test_proxy_closes_client_on_error_or_cancellation(monkeypatch, failure):
    def handler(req):
        raise failure

    clients, _ = mock_upstream(monkeypatch, handler)

    async def scenario():
        with pytest.raises(type(failure)):
            await proxy.open_upstream(
                url="https://public.example/start", headers={}, range_header=None
            )

    asyncio.run(scenario())
    assert all(c.is_closed for c in clients)


def test_sanitize_headers_strips_sensitive():
    hdrs = {
        "Authorization": "Bearer x",
        "Cookie": "a=b",
        "Referer": "https://r/",
        "Host": "evil",
        "Range": "bytes=0-100",
    }
    cleaned = proxy.sanitize_headers(hdrs)
    assert "Cookie" not in cleaned
    assert "Authorization" not in cleaned
    assert "Host" not in cleaned
    assert "Referer" in cleaned


def test_legacy_state_bounded():
    from app.plugins.media.legacy_document import sanitize_legacy_state

    big = "x" * 100_000
    state = {f"k{i}": big for i in range(100)}
    out = sanitize_legacy_state(state)
    assert len(out) <= 64
    assert json_value(out) <= 16 * 1024


def json_value(state):
    import json

    return len(json.dumps(state, ensure_ascii=False))
