"""In-memory DNS and TCP used under the real httpx/httpcore stack."""

from __future__ import annotations

import ssl
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

import httpcore


def http_response(status: int = 200, body: bytes = b"", headers: dict[str, str] | None = None) -> list[bytes]:
    """Return raw HTTP/1.1 response parts: the head, then the body."""
    fields = {"Content-Length": str(len(body)), **(headers or {})}
    head = f"HTTP/1.1 {status} X\r\n" + "".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n"
    return [head.encode(), body] if body else [head.encode()]


def redirect(location: str, **headers: str) -> list[bytes]:
    return http_response(302, headers={"Location": location, **headers})


class FakeStream(httpcore.AsyncNetworkStream):
    """Connection that plays scripted parts and records what is sent."""

    def __init__(self, parts: list[bytes]) -> None:
        self.parts = list(parts)
        self.sent = b""
        self.server_hostname: str | None = None
        self.ssl_context: ssl.SSLContext | None = None
        self.closed = False

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self.parts.pop(0) if self.parts else b""

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.sent += buffer

    async def aclose(self) -> None:
        self.closed = True

    async def start_tls(
        self, ssl_context: ssl.SSLContext, server_hostname: str | None = None, timeout: float | None = None
    ) -> httpcore.AsyncNetworkStream:
        self.ssl_context = ssl_context
        self.server_hostname = server_hostname
        return self

    def get_extra_info(self, info: str) -> Any:
        # An idle connection counts as readable once the peer has closed it.
        return True if info == "is_readable" and not self.parts else None


class FakeNet(httpcore.AsyncNetworkBackend):
    """Scripted resolver and connector. Each connection consumes one reply."""

    def __init__(self, default_ip: str) -> None:
        self.default_ip = default_ip
        self.dns: dict[str, list[list[str]]] = {}
        self.lookups: list[str] = []
        self.connections: list[tuple[str, int]] = []
        self.streams: list[FakeStream] = []
        self._replies: defaultdict[str, list[list[bytes]]] = defaultdict(list)

    def resolve(self, host: str, *answers: list[str]) -> None:
        """Script successive DNS answers for *host*; the last one repeats."""
        self.dns[host] = list(answers)

    def reply(self, ip: str, *responses: list[bytes]) -> None:
        self._replies[ip].extend(responses)

    def all_closed(self) -> bool:
        return bool(self.streams) and all(stream.closed for stream in self.streams)

    def getaddrinfo(self, host: str, port: int, **_kwargs: object) -> list[object]:
        self.lookups.append(host)
        answers = self.dns.get(host, [[host if host[0].isdigit() or ":" in host else self.default_ip]])
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        return [(10 if ":" in ip else 2, 1, 6, "", (ip, port)) for ip in answer]

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.connections.append((host, port))
        if not self._replies[host]:
            raise httpcore.ConnectError(f"No reply scripted for {host}")
        stream = FakeStream(self._replies[host].pop(0))
        self.streams.append(stream)
        return stream
