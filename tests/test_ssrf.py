"""Unit tests for the SSRF guard."""

from __future__ import annotations

import httpx
import pytest

from api.ssrf import SSRFError, check_url, resolve_public_addresses


def validate_public_url(url: str) -> None:
    """Apply the two checks a request goes through: URL shape, then addresses."""
    parsed = httpx.URL(url)
    check_url(parsed)
    resolve_public_addresses(parsed.host, parsed.port or 443)


def _resolve_to(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    def _fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[object]:
        family = 10 if ":" in ip else 2
        return [(family, 1, 6, "", (ip, 0))]

    monkeypatch.setattr("api.ssrf.socket.getaddrinfo", _fake_getaddrinfo)


def test_public_url_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    _resolve_to(monkeypatch, "93.184.216.34")
    validate_public_url("https://cdn.example.com/file.pdf")


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",  # loopback
        "10.0.0.5",  # RFC 1918 private
        "192.168.1.10",  # RFC 1918 private
        "169.254.169.254",  # link-local / cloud metadata
        "0.0.0.0",  # noqa: S104 - unspecified
        "100.64.0.1",  # shared address space (CGNAT)
        "224.0.0.1",  # multicast
        "240.0.0.1",  # reserved
        "::1",  # IPv6 loopback
        "::",  # IPv6 unspecified
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.5",  # IPv4-mapped private
        "2002:7f00:1::",  # 6to4
        "fc00::1",  # unique local
        "fe80::1",  # IPv6 link-local
        "fec0::1",  # site-local
        "ff0e::1",  # IPv6 multicast
    ],
)
def test_private_ip_is_blocked(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    _resolve_to(monkeypatch, ip)
    with pytest.raises(SSRFError):
        validate_public_url(f"http://internal.example.com/{ip}")


def test_non_http_scheme_is_blocked() -> None:
    with pytest.raises(SSRFError):
        validate_public_url("ftp://cdn.example.com/file.pdf")


def test_unresolvable_host_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as _socket

    def _boom(*_args: object, **_kwargs: object) -> list[object]:
        raise _socket.gaierror("nope")

    monkeypatch.setattr("api.ssrf.socket.getaddrinfo", _boom)
    with pytest.raises(SSRFError):
        validate_public_url("http://does-not-resolve.example.com/")


def test_mixed_public_and_private_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[object]:
        return [(2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr("api.ssrf.socket.getaddrinfo", _fake_getaddrinfo)
    with pytest.raises(SSRFError):
        validate_public_url("http://dns-rebind.example.com/")


def test_public_ipv6_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    _resolve_to(monkeypatch, "2606:2800:220:1:248:1893:25c8:1946")
    validate_public_url("https://cdn.example.com/file.pdf")


@pytest.mark.parametrize("url", ["http://user:secret@cdn.example.com/", "http:///file.pdf"])
def test_malformed_target_is_blocked(url: str) -> None:
    with pytest.raises(SSRFError):
        validate_public_url(url)
