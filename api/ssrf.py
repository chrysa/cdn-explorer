"""Outgoing HTTP guard: every request, redirects included, goes only to public addresses.

All outgoing calls use the client built by :func:`public_client`. Its transport
checks the URL of every hop, and its network backend resolves the host once,
checks every returned address, then connects to one of those same addresses.
The ``Host`` header, TLS SNI and certificate verification keep using the
original hostname.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable

import httpcore
import httpx

from api.constants import DEFAULT_TIMEOUT_SECONDS, MAX_REDIRECTS, USER_AGENT

_DEFAULT_PORTS = {"http": 80, "https": 443}
_CREDENTIAL_HEADERS = ("authorization", "proxy-authorization", "cookie")


class SSRFError(ValueError):
    """Raised when a URL is not an allowed public http/https target."""


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and (
        ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None or ip.is_site_local
    ):
        return False
    # ``is_global`` excludes private, loopback, link-local, shared (CGNAT) and
    # unspecified ranges; multicast and reserved ranges need their own check.
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def check_url(url: httpx.URL) -> None:
    """Raise :class:`SSRFError` unless *url* is a plain http/https URL without credentials."""
    if url.scheme not in _DEFAULT_PORTS:
        raise SSRFError("Only http/https URLs are supported")
    if not url.host:
        raise SSRFError("URL has no host")
    if url.userinfo:
        raise SSRFError("URLs with credentials are not supported")


def resolve_public_addresses(host: str, port: int) -> list[str]:
    """Resolve *host* and return its addresses; raise :class:`SSRFError` unless all are public."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as exc:
        raise SSRFError(f"Cannot resolve host: {host}") from exc

    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise SSRFError(f"Cannot resolve host: {host}")
    for address in addresses:
        if not _is_public_ip(ipaddress.ip_address(address)):
            raise SSRFError(f"URL resolves to a non-public address: {address}")
    return addresses


class _PublicOnlyBackend(httpcore.AsyncNetworkBackend):
    """Network backend that connects only to the addresses it has just checked."""

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = await asyncio.wait_for(asyncio.to_thread(resolve_public_addresses, host, port), timeout)
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout(f"Timed out resolving {host}") from exc

        # Share the time budget so that several addresses do not multiply it.
        attempt_timeout = None if timeout is None else timeout / len(addresses)
        error: Exception = httpcore.ConnectError(f"Cannot connect to {host}")
        for address in addresses:
            try:
                return await self._inner.connect_tcp(
                    address,
                    port,
                    timeout=attempt_timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        raise error

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class _PinnedTransport(httpx.AsyncHTTPTransport):
    """Standard httpx transport whose connection pool uses :class:`_PublicOnlyBackend`."""

    def __init__(self) -> None:
        super().__init__(trust_env=False)
        # httpx has no public option for the network backend. Refuse to start
        # if its internals change, rather than run without the address check.
        if not isinstance(getattr(self, "_pool", None), httpcore.AsyncConnectionPool):
            raise RuntimeError("Unsupported httpx version: connection pool not found")
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False),
            network_backend=_PublicOnlyBackend(),
        )


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port or _DEFAULT_PORTS.get(url.scheme)


def _next_request(request: httpx.Request, location: str) -> httpx.Request:
    """Build the request for the next hop, without credentials when the origin changes."""
    try:
        url = request.url.join(location)
    except httpx.InvalidURL as exc:
        raise SSRFError("Invalid redirect URL") from exc

    headers = request.headers.copy()
    headers.pop("host", None)
    if _origin(url) != _origin(request.url):
        for name in _CREDENTIAL_HEADERS:
            headers.pop(name, None)
    return httpx.Request(request.method, url, headers=headers, extensions=request.extensions)


class PublicOnlyTransport(httpx.AsyncBaseTransport):
    """Transport that follows a bounded number of redirects and checks each hop."""

    def __init__(self) -> None:
        self._inner = _PinnedTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        for hop in range(MAX_REDIRECTS + 1):
            check_url(request.url)
            response = await self._inner.handle_async_request(request)
            if request.method not in ("GET", "HEAD") or not response.has_redirect_location:
                if hop:
                    # The client would store these cookies under the first URL's host.
                    response.headers.pop("set-cookie", None)
                return response
            await response.aclose()
            request = _next_request(request, response.headers["location"])
        raise httpx.TooManyRedirects(f"More than {MAX_REDIRECTS} redirects", request=request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def public_client() -> httpx.AsyncClient:
    """Return the only HTTP client the application uses for outgoing requests.

    Redirects are followed by :class:`PublicOnlyTransport`, not by httpx, and
    proxy settings from the environment are ignored.
    """
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        timeout=DEFAULT_TIMEOUT_SECONDS,
        follow_redirects=False,
        trust_env=False,
        transport=PublicOnlyTransport(),
    )
