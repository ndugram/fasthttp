"""SSE reconnects resume from the last event the client has seen."""

from collections.abc import AsyncIterator, Callable
from unittest.mock import AsyncMock, patch

import httpx

from fasthttp.app import FastHTTP
from fasthttp.sse import SSEEvent

_AsyncClient = httpx.AsyncClient


class _Stream(httpx.AsyncByteStream):
    def __init__(self, body: bytes, *, drop: bool = False) -> None:
        self._body = body
        self._drop = drop

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._body
        if self._drop:
            msg = "connection lost"
            raise httpx.ReadError(msg)


async def _run(
    replies: list[httpx.Response],
) -> tuple[list[str], list[str | None]]:
    """Serve `replies` one per connection; return event data and sent Last-Event-IDs."""
    sent_ids: list[str | None] = []
    queue = iter(replies)

    def reply(request: httpx.Request) -> httpx.Response:
        sent_ids.append(request.headers.get("last-event-id"))
        return next(queue)

    def client(**_: object) -> httpx.AsyncClient:
        return _AsyncClient(transport=httpx.MockTransport(reply))

    seen: list[str] = []

    async def handler(event: SSEEvent) -> None:
        seen.append(event.data)

    make_client: Callable[..., httpx.AsyncClient] = client
    route = {
        "url": "https://x.com/events",
        "handler": handler,
        "headers": {"X-Custom": "1"},
        "reconnect": True,
        "max_retries": 5,
    }
    with (
        patch("fasthttp.app.httpx.AsyncClient", side_effect=make_client),
        patch("fasthttp.app.asyncio.sleep", new=AsyncMock()),
    ):
        await FastHTTP()._run_sse(route)
    assert route["headers"] == {"X-Custom": "1"}
    return seen, sent_ids


async def test_resumes_after_dropped_connection() -> None:
    seen, sent_ids = await _run(
        [
            httpx.Response(
                200, stream=_Stream(b"id: 1\ndata: a\n\nid: 2\ndata: b\n\n", drop=True)
            ),
            # dropped again before any new event: the id must survive
            httpx.Response(200, stream=_Stream(b": ping\n\n", drop=True)),
            httpx.Response(200, stream=_Stream(b"id: 3\ndata: c\n\n")),
        ]
    )
    assert seen == ["a", "b", "c"]
    assert sent_ids == [None, "2", "2"]


async def test_reconnects_after_http_error() -> None:
    seen, sent_ids = await _run(
        [
            httpx.Response(200, stream=_Stream(b"id: 1\ndata: a\n\n", drop=True)),
            httpx.Response(503, stream=_Stream(b"restarting")),
            httpx.Response(200, stream=_Stream(b"id: 2\ndata: b\n\n")),
        ]
    )
    assert seen == ["a", "b"]
    assert sent_ids == [None, "1", "1"]
