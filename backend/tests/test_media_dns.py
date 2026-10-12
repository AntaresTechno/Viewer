"""Synthetic DNS compatibility never grants access to private or rebinding targets."""

import asyncio

import httpx
import pytest

from app.plugins.media import proxy


@pytest.fixture(autouse=True)
def clear_dns_cache():
    proxy._dns_cache.clear()
    proxy._dns_pending.clear()
    yield
    proxy._dns_cache.clear()
    proxy._dns_pending.clear()


def test_fake_ip_connects_to_public_address_and_preserves_tls_identity(monkeypatch):
    requests = []
    original = httpx.AsyncClient

    def handler(req):
        requests.append(req)
        if req.url.path == "/first":
            return httpx.Response(302, headers={"location": "/second"})
        return httpx.Response(
            200,
            headers={"content-type": "image/jpeg"},
            stream=httpx.ByteStream(b"\xff\xd8\xffimage"),
        )

    monkeypatch.setattr(proxy, "_resolve", lambda _host: ["198.18.0.19"])

    async def dns(_host):
        return ["93.184.216.34"]

    monkeypatch.setattr(proxy, "_public_dns", dns)
    monkeypatch.setattr(
        proxy.httpx,
        "AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(handler)),
    )

    async def scenario():
        response, client = await proxy.open_upstream(
            url="https://images.example:8443/first",
            headers={"Referer": "https://reader.example/"},
            range_header="bytes=0-255",
        )
        assert response.status_code == 200
        assert b"".join([part async for part in response.aiter_raw()]).startswith(
            b"\xff\xd8\xff"
        )
        await response.aclose()
        await client.aclose()

    asyncio.run(scenario())
    assert [r.url.host for r in requests] == ["93.184.216.34", "93.184.216.34"]
    assert [r.url.path for r in requests] == ["/first", "/second"]
    assert all(r.headers["host"] == "images.example:8443" for r in requests)
    assert all(r.extensions["sni_hostname"] == "images.example" for r in requests)
    assert all(r.headers["range"] == "bytes=0-255" for r in requests)


@pytest.mark.parametrize(
    "url,addresses",
    [
        ("http://198.18.0.19/x", ["198.18.0.19"]),
        ("http://[::ffff:198.18.0.19]/x", ["198.18.0.19"]),
        ("http://private.example/x", ["10.0.0.1"]),
        ("http://private.example/x", ["198.18.0.19", "10.0.0.1"]),
        ("http://private.example/x", ["93.184.216.34", "198.18.0.19"]),
        ("http://localhost/x", ["198.18.0.19"]),
        ("https://user:secret@images.example/x", ["198.18.0.19"]),
    ],
)
def test_ordinary_private_and_literal_fake_addresses_do_not_use_doh(
    monkeypatch, url, addresses
):
    monkeypatch.setattr(proxy, "_resolve", lambda _host: addresses)

    async def dns(_host):
        raise AssertionError("DNS fallback must not run")

    monkeypatch.setattr(proxy, "_public_dns", dns)

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy._connection_ip(url)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.0.0.1"],
        ["198.18.0.19"],
        ["169.254.169.254"],
        ["93.184.216.34", "::1"],
    ],
)
def test_public_dns_answers_are_rechecked_before_connecting(monkeypatch, addresses):
    monkeypatch.setattr(proxy, "_resolve", lambda _host: ["198.18.0.19"])

    async def dns(_host):
        return addresses

    monkeypatch.setattr(proxy, "_public_dns", dns)

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy._connection_ip("https://images.example/a.jpg")

    asyncio.run(scenario())


def test_fake_ip_redirect_to_private_address_stays_blocked(monkeypatch):
    original = httpx.AsyncClient
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})

    monkeypatch.setattr(proxy, "_resolve", lambda _host: ["198.18.0.19"])

    async def dns(_host):
        return ["93.184.216.34"]

    monkeypatch.setattr(proxy, "_public_dns", dns)
    monkeypatch.setattr(
        proxy.httpx,
        "AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(handler)),
    )

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy.open_upstream(
                url="https://images.example/a.jpg", headers={}, range_header=None
            )

    asyncio.run(scenario())
    assert len(requests) == 1


def test_dns_cache_shares_queries_and_expiry_is_respected(monkeypatch):
    original = httpx.AsyncClient
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(
            200,
            json={
                "Status": 0,
                "Answer": [{"type": 1, "data": "93.184.216.34", "TTL": 60}],
            },
        )

    monkeypatch.setattr(
        proxy.httpx,
        "AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(handler)),
    )

    async def scenario():
        results = await asyncio.gather(
            *[proxy._public_dns("images.example") for _ in range(20)]
        )
        assert all(r == ["93.184.216.34"] for r in results)
        await proxy._public_dns("images.example")
        assert len(requests) == 1
        proxy._dns_cache["images.example"] = (0, ["93.184.216.34"])
        await proxy._public_dns("images.example")
        assert len(requests) == 2

    asyncio.run(scenario())
    assert requests[0].url.host == "1.1.1.1"
    assert requests[0].url.params["name"] == "images.example"
    assert "referer" not in requests[0].headers


def test_dns_fails_closed_and_resolver_redirects_are_not_followed(monkeypatch):
    original = httpx.AsyncClient
    requests = []

    def handler(req):
        requests.append(req)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/resolve"})

    monkeypatch.setattr(
        proxy.httpx,
        "AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(handler)),
    )

    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy._query_public_dns("images.example")

    asyncio.run(scenario())
    assert len(requests) == 2
    assert all(r.url.host in ("1.1.1.1", "8.8.8.8") for r in requests)


@pytest.mark.parametrize(
    "url", ["http://[invalid]/x", "https://public.example:invalid/x"]
)
def test_malformed_urls_remain_actionable_policy_errors(url):
    async def scenario():
        with pytest.raises(proxy.UnsafeMediaTarget):
            await proxy._connection_ip(url)

    asyncio.run(scenario())
