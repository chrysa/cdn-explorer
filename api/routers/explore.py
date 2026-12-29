"""Explore router — CDN crawling and file download proxy."""

from __future__ import annotations

import logging
import urllib.parse
from collections.abc import AsyncGenerator, Generator
from typing import Annotated

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from api.config import settings
from api.constants import MAX_DOWNLOAD_BYTES
from api.crawler import crawl
from api.schemas import ExploreRequest, ExploreResponse, FileNode
from api.ssrf import SSRFError, public_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["explore"])


@router.post(
    "/explore",
    response_model=ExploreResponse,
    summary="Crawl a CDN URL and return its file tree",
)
async def explore(body: ExploreRequest) -> ExploreResponse:
    nodes, truncated, log = await crawl(body.url)
    return ExploreResponse(
        root_url=body.url,
        total_nodes=sum(1 for _ in _flatten(nodes)),
        tree=nodes,
        truncated=truncated,
        log=log,
    )


@router.get(
    "/download",
    response_model=None,
    summary="Proxy-download a public file from a CDN URL",
)
async def download(
    url: Annotated[str, Query(description="Public file URL to download")],
) -> StreamingResponse:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(status_code=400, detail="Only http/https URLs are supported")

    # Demo mode — serve a small inline payload without contacting any real CDN,
    # so fixture file links remain downloadable while exploring.
    if settings.demo_mode:
        filename = url.rstrip("/").split("/")[-1] or "download"
        body = f"Demo file: {filename}\nThis is fixture content served in demo mode.\n".encode()

        async def _demo_stream() -> AsyncGenerator[bytes]:
            yield body

        return StreamingResponse(
            _demo_stream(),
            media_type="text/plain",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    client = public_client()
    try:
        response = await _open_upstream(client, url)
    except BaseException:
        await client.aclose()
        raise

    filename = url.rstrip("/").split("/")[-1] or "download"
    content_type = response.headers.get("content-type", "application/octet-stream")

    async def _stream() -> AsyncGenerator[bytes]:
        total = 0
        async for chunk in response.aiter_bytes(chunk_size=8192):
            total += len(chunk)
            if total > MAX_DOWNLOAD_BYTES:
                # The 200 response has already begun, so no 413 can be sent
                # now. Raise instead of returning silently so the client
                # sees an aborted transfer rather than a truncated file that
                # looks complete.
                logger.warning("Download exceeded %d bytes, aborting stream: %s", MAX_DOWNLOAD_BYTES, url)
                raise RuntimeError("File exceeds maximum allowed size (50 MB)")
            yield chunk

    return _UpstreamStreamingResponse(
        _stream(),
        upstream=response,
        client=client,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class _UpstreamStreamingResponse(StreamingResponse):
    """Streaming response that always closes the upstream, even if the body is never read."""

    def __init__(
        self,
        content: AsyncGenerator[bytes],
        *,
        upstream: httpx.Response,
        client: httpx.AsyncClient,
        media_type: str,
        headers: dict[str, str],
    ) -> None:
        super().__init__(content, media_type=media_type, headers=headers)
        self._upstream = upstream
        self._client = client

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await self._upstream.aclose()
            finally:
                await self._client.aclose()


async def _open_upstream(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """Open *url* for streaming; the body is not read yet. Closes the response on error."""
    try:
        response = await client.send(client.build_request("GET", url), stream=True)
    except (SSRFError, httpx.InvalidURL) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}") from exc

    try:
        response.raise_for_status()
        content_length = response.headers.get("content-length")
        if content_length and int(content_length) > MAX_DOWNLOAD_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds maximum allowed size (50 MB)")
    except httpx.HTTPError as exc:
        await response.aclose()
        raise HTTPException(status_code=502, detail=f"Upstream error: {exc}") from exc
    except BaseException:
        await response.aclose()
        raise
    return response


def _flatten(nodes: list[FileNode]) -> Generator[FileNode]:
    for node in nodes:
        yield node
        if node.children:
            yield from _flatten(node.children)
