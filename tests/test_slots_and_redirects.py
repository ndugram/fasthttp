"""Concurrency slots are returned exactly once; redirect limits are per request."""

from collections.abc import AsyncIterator, Callable
from unittest.mock import patch

import httpx
import pytest

from fasthttp.middleware import RetryMiddleware
from fasthttp.response import Response
from fasthttp.session import AsyncSession


class _Body(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"{}"


def _reply(status: int = 200, **headers: str) -> httpx.Response:
    return httpx.Response(status, headers=headers, stream=_Body())


def _session(
    reply: Callable[[httpx.Request], httpx.Response], **kwargs: object
) -> AsyncSession:
    session = AsyncSession(**kwargs)  # type: ignore[arg-type]
    session._client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    return session


def _free_slots(session: AsyncSession) -> int:
    return session._security._limits._semaphore._value  # type: ignore[union-attr]


def _timeout(request: httpx.Request) -> httpx.Response:
    msg = "slow"
    raise httpx.ReadTimeout(msg, request=request)


@pytest.fixture(autouse=True)
def _dns():
    def lookup(host: str) -> str:
        return "10.0.0.1" if host == "internal.com" else "93.184.216.34"

    with patch("socket.gethostbyname", side_effect=lookup):
        yield


@pytest.mark.parametrize(
    "reply",
    [
        lambda _: _reply(),
        lambda _: _reply(404),
        lambda _: _reply(302, location="https://internal.com/"),
        lambda _: _reply(302, location="https://a.com/loop"),
        lambda _: _reply(302),
        lambda _: _reply(200, refresh="1"),
        _timeout,
    ],
    ids=["ok", "404", "blocked-redirect", "loop", "no-location", "rejected", "timeout"],
)
async def test_slot_returned_once(
    reply: Callable[[httpx.Request], httpx.Response],
) -> None:
    session = _session(reply)
    for _ in range(3):
        await session.get("https://a.com/")
        assert _free_slots(session) == 100


async def test_slot_returned_once_with_retries() -> None:
    session = _session(
        lambda _: _reply(503), middleware=RetryMiddleware(max_retries=2, backoff_factor=0)
    )
    await session.get("https://a.com/")
    assert _free_slots(session) == 100


async def test_slot_is_free_while_handler_runs() -> None:
    session = _session(lambda _: _reply())
    seen: list[int] = []

    @session.on_response
    async def hook(_: Response) -> None:
        seen.append(_free_slots(session))

    await session.get("https://a.com/")
    assert seen == [100]


async def test_redirects_are_counted_per_request() -> None:
    session = _session(
        lambda r: _reply(302, location="https://b.com/")
        if r.url.host == "a.com"
        else _reply()
    )
    for _ in range(25):
        response = await session.get("https://a.com/")
        assert response is not None
        assert len(response.history) == 1


async def test_redirect_loop_still_stops() -> None:
    calls: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return _reply(302, location="https://a.com/loop")

    assert await _session(reply).get("https://a.com/") is None
    assert len(calls) == 11
