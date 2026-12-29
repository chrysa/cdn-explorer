"""Crawler and download proxy: every request, redirects included, goes only to public addresses."""

from __future__ import annotations

import ssl
from collections.abc import Awaitable, Callable

import httpx
import pytest

from api.constants import MAX_REDIRECTS
from api.crawler import crawl
from api.routers import explore
from api.ssrf import SSRFError, public_client
from tests.fakes import FakeNet, http_response, redirect

IP_A = "93.184.216.34"
IP_B = "151.101.1.69"
URL = "https://cdn.example.com/file.bin"

# Fetches a URL through one entry point; returns (succeeded, status or log text).
Fetch = Callable[[str], Awaitable[tuple[bool, str]]]


@pytest.fixture(params=["crawler", "download"])
def fetch(request: pytest.FixtureRequest, client: httpx.AsyncClient) -> Fetch:
    async def _crawl(url: str) -> tuple[bool, str]:
        nodes, _, log = await crawl(url)
        return bool(nodes), "\n".join(log)

    async def _download(url: str) -> tuple[bool, str]:
        response = await client.get("/api/download", params={"url": url})
        return response.status_code == 200, f"{response.status_code} {response.text}"

    return _crawl if request.param == "crawler" else _download


def _file(body: bytes = b"data") -> list[bytes]:
    return http_response(body=body, headers={"Content-Type": "application/octet-stream"})


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1/",
        "http://169.254.169.254/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://internal.example.com/",
        "ftp://other.example.com/",
        "https://user:secret@other.example.com/",
        "http://other.example.com:bad/",
    ],
)
async def test_redirect_to_refused_target(fetch: Fetch, fake_net: FakeNet, target: str) -> None:
    fake_net.resolve("internal.example.com", ["10.0.0.5"])
    fake_net.reply(IP_A, redirect(target))

    succeeded, _ = await fetch(URL)

    assert not succeeded
    assert fake_net.connections == [(IP_A, 443)]
    assert fake_net.all_closed()


async def test_redirect_to_public_host_is_followed(fetch: Fetch, fake_net: FakeNet) -> None:
    fake_net.resolve("other.example.com", [IP_B])
    fake_net.reply(IP_A, redirect("https://other.example.com/real.bin"))
    fake_net.reply(IP_B, _file())

    succeeded, detail = await fetch(URL)

    assert succeeded, detail
    assert fake_net.connections == [(IP_A, 443), (IP_B, 443)]
    assert b"GET /real.bin HTTP/1.1\r\n" in fake_net.streams[1].sent
    assert b"Host: other.example.com\r\n" in fake_net.streams[1].sent


async def test_connection_uses_the_checked_address(fetch: Fetch, fake_net: FakeNet) -> None:
    fake_net.resolve("cdn.example.com", [IP_A], ["127.0.0.1"])
    fake_net.reply(IP_A, _file())

    succeeded, detail = await fetch(URL)

    assert succeeded, detail
    assert fake_net.lookups == ["cdn.example.com"]
    assert fake_net.connections == [(IP_A, 443)]


async def test_hostname_is_kept_for_host_header_and_tls(fetch: Fetch, fake_net: FakeNet) -> None:
    fake_net.reply(IP_A, _file())

    await fetch(URL)

    stream = fake_net.streams[0]
    assert b"Host: cdn.example.com\r\n" in stream.sent
    assert stream.server_hostname == "cdn.example.com"
    assert stream.ssl_context is not None
    assert stream.ssl_context.check_hostname
    assert stream.ssl_context.verify_mode == ssl.CERT_REQUIRED


async def test_redirects_are_bounded(fetch: Fetch, fake_net: FakeNet) -> None:
    fake_net.reply(IP_A, *[redirect(URL)] * (MAX_REDIRECTS + 5))

    succeeded, detail = await fetch(URL)

    assert not succeeded
    assert "redirects" in detail
    assert len(fake_net.connections) == MAX_REDIRECTS + 1
    assert fake_net.all_closed()


@pytest.mark.parametrize("answer", [[IP_A, "127.0.0.1"], ["::ffff:127.0.0.1"], ["100.64.0.1"], [IP_A, "fe80::1"]])
async def test_any_non_public_answer_is_refused(fetch: Fetch, fake_net: FakeNet, answer: list[str]) -> None:
    fake_net.resolve("cdn.example.com", answer)

    succeeded, detail = await fetch(URL)

    assert not succeeded
    assert "non-public" in detail
    assert fake_net.connections == []


async def test_next_checked_address_is_tried(fetch: Fetch, fake_net: FakeNet) -> None:
    fake_net.resolve("cdn.example.com", [IP_B, IP_A])
    fake_net.reply(IP_A, _file())

    succeeded, detail = await fetch(URL)

    assert succeeded, detail
    assert fake_net.connections == [(IP_B, 443), (IP_A, 443)]


async def test_environment_proxy_is_ignored(fetch: Fetch, fake_net: FakeNet, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:3128")
    fake_net.reply(IP_A, _file())

    succeeded, detail = await fetch(URL)

    assert succeeded, detail
    assert fake_net.connections == [(IP_A, 443)]


@pytest.mark.parametrize(
    ("location", "kept"),
    [
        ("/moved.bin", True),
        ("https://cdn.example.com:443/moved.bin", True),
        ("https://other.example.com/moved.bin", False),
        ("https://cdn.example.com:8443/moved.bin", False),
        ("http://cdn.example.com/moved.bin", False),
    ],
)
async def test_credentials_follow_only_the_same_origin(fake_net: FakeNet, location: str, kept: bool) -> None:
    fake_net.reply(IP_A, redirect(location), _file())

    async with public_client() as http:
        await http.get(URL, headers={"Authorization": "Bearer t", "Cookie": "a=b"})

    first, second = (stream.sent.lower() for stream in fake_net.streams)
    assert b"authorization:" in first
    assert b"cookie:" in first
    assert (b"authorization:" in second) is kept
    assert (b"cookie:" in second) is kept


async def test_cookies_of_a_redirect_target_are_not_stored(fake_net: FakeNet) -> None:
    fake_net.resolve("other.example.com", [IP_B])
    fake_net.reply(IP_A, redirect("https://other.example.com/"))
    fake_net.reply(IP_B, http_response(headers={"Set-Cookie": "a=b"}))

    async with public_client() as http:
        await http.get(URL)
        assert not http.cookies


async def test_download_body_is_streamed(fake_net: FakeNet) -> None:
    chunk = b"x" * 8192
    head, _ = http_response(body=chunk * 3)
    fake_net.reply(IP_A, [head, chunk, chunk, chunk])

    response = await explore.download(URL)

    # The headers are available while the body is still waiting upstream.
    assert len(fake_net.streams[0].parts) == 3
    first = await anext(aiter(response.body_iterator))
    assert first == chunk
    assert fake_net.streams[0].parts


async def test_download_closes_upstream_when_client_leaves(fake_net: FakeNet) -> None:
    fake_net.reply(IP_A, _file())
    response = await explore.download(URL)

    async def _receive() -> dict[str, object]:
        return {"type": "http.disconnect"}

    async def _send(_message: object) -> None:
        raise OSError("client left")

    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    with pytest.raises(Exception):  # noqa: B017, PT011 - the exact type belongs to Starlette
        await response(scope, _receive, _send)

    assert fake_net.all_closed()


async def test_download_over_the_limit_is_aborted(
    client: httpx.AsyncClient, fake_net: FakeNet, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(explore, "MAX_DOWNLOAD_BYTES", 10)
    fake_net.reply(IP_A, [b"HTTP/1.1 200 OK\r\n\r\n", b"x" * 20])

    with pytest.raises(RuntimeError):
        await client.get("/api/download", params={"url": URL})

    assert fake_net.all_closed()


async def test_unresolvable_host_is_refused_before_connecting(
    fake_net: FakeNet, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_net.resolve("cdn.example.com", [])

    async with public_client() as http:
        with pytest.raises(SSRFError):
            await http.get(URL)

    assert fake_net.connections == []
