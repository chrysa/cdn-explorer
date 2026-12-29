"""Tests for the /api/explore and /api/download endpoints."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from api.schemas import FileNode
from tests.fakes import FakeNet, http_response


@pytest.mark.asyncio
async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["demo_mode"] is False


@pytest.mark.asyncio
async def test_explore_returns_tree(client: AsyncClient) -> None:
    mock_nodes = [
        FileNode(name="td-01.pdf", url="https://cdn.example.com/td-01.pdf", is_dir=False),
        FileNode(name="td-02.pdf", url="https://cdn.example.com/td-02.pdf", is_dir=False),
    ]

    with patch("api.routers.explore.crawl", new_callable=AsyncMock) as mock_crawl:
        mock_crawl.return_value = (mock_nodes, False, [])

        response = await client.post("/api/explore", json={"url": "https://cdn.example.com/docs/"})

    assert response.status_code == 200
    data = response.json()
    assert data["total_nodes"] == 2
    assert len(data["tree"]) == 2
    assert data["truncated"] is False
    assert data["log"] == []


@pytest.mark.asyncio
async def test_explore_invalid_url(client: AsyncClient) -> None:
    response = await client.post("/api/explore", json={"url": "ftp://cdn.example.com/"})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_explore_missing_url(client: AsyncClient) -> None:
    response = await client.post("/api/explore", json={})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_explore_truncated(client: AsyncClient) -> None:
    mock_nodes = [FileNode(name="f.pdf", url="https://cdn.example.com/f.pdf", is_dir=False)]
    with patch("api.routers.explore.crawl", new_callable=AsyncMock) as mock_crawl:
        mock_crawl.return_value = (mock_nodes, True, [])
        response = await client.post("/api/explore", json={"url": "https://cdn.example.com/"})
    assert response.status_code == 200
    assert response.json()["truncated"] is True


@pytest.mark.asyncio
async def test_explore_nested_tree(client: AsyncClient) -> None:
    child = FileNode(name="sub.pdf", url="https://cdn.example.com/sub/sub.pdf", is_dir=False)
    mock_nodes = [FileNode(name="sub", url="https://cdn.example.com/sub/", is_dir=True, children=[child])]
    with patch("api.routers.explore.crawl", new_callable=AsyncMock) as mock_crawl:
        mock_crawl.return_value = (mock_nodes, False, [])
        response = await client.post("/api/explore", json={"url": "https://cdn.example.com/"})
    assert response.status_code == 200
    assert response.json()["total_nodes"] == 2


# ── Download endpoint ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_download_invalid_scheme(client: AsyncClient) -> None:
    response = await client.get("/api/download", params={"url": "ftp://cdn.example.com/file.pdf"})
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_download_blocks_private_target(client: AsyncClient) -> None:
    def _resolve_loopback(*_args: object, **_kwargs: object) -> list[object]:
        return [(2, 1, 6, "", ("127.0.0.1", 0))]

    with patch("api.ssrf.socket.getaddrinfo", _resolve_loopback):
        response = await client.get("/api/download", params={"url": "http://internal.example.com/secret"})

    assert response.status_code == 400


@pytest.mark.asyncio
async def test_download_success(client: AsyncClient, fake_net: FakeNet) -> None:
    fake_net.reply("93.184.216.34", http_response(body=b"pdf-content", headers={"Content-Type": "application/pdf"}))

    response = await client.get("/api/download", params={"url": "https://cdn.example.com/file.pdf"})

    assert response.status_code == 200
    assert response.content == b"pdf-content"
    assert response.headers["content-type"] == "application/pdf"
    assert fake_net.all_closed()


@pytest.mark.asyncio
async def test_download_upstream_error(client: AsyncClient, fake_net: FakeNet) -> None:
    # No reply is scripted for the address, so the connection fails.
    response = await client.get("/api/download", params={"url": "https://cdn.example.com/file.pdf"})

    assert response.status_code == 502


@pytest.mark.asyncio
async def test_download_upstream_status_error(client: AsyncClient, fake_net: FakeNet) -> None:
    fake_net.reply("93.184.216.34", http_response(404))

    response = await client.get("/api/download", params={"url": "https://cdn.example.com/file.pdf"})

    assert response.status_code == 502
    assert fake_net.all_closed()


@pytest.mark.asyncio
async def test_download_file_too_large(client: AsyncClient, fake_net: FakeNet) -> None:
    fake_net.reply("93.184.216.34", http_response(headers={"Content-Length": str(100 * 1024 * 1024)}))

    response = await client.get("/api/download", params={"url": "https://cdn.example.com/huge.iso"})

    assert response.status_code == 413
    assert fake_net.all_closed()
