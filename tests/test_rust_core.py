"""Tests for the hot paths backed by the Rust extension (and their fallbacks)."""

import asyncio
from unittest.mock import patch

import httpx
import pytest

from fasthttp.app import FastHTTP
from fasthttp.helpers.headers import headers_to_dict
from fasthttp.security.headers import HeaderProtection
from fasthttp.security.response import ResponseProtection
from fasthttp.security.ssrf import SSRFProtection
from fasthttp.sse import SSEEvent, SSEParser, _PySSEParser


class TestDetectXSS:
    @pytest.mark.parametrize(
        "text",
        [
            "<script>alert(1)</script>",
            '<SCRIPT src="x">',
            "a <iframe src=x> b",
            "<object><",
            "<embed\n>",
            "<applet x>",
            "go JavaScript:alert(1)",
            "VBScript:x",
            "data:text/html,hi",
            "<img src=x onerror=alert(1)>",
            "<img src=x ONERROR \t = 1>",
            "fooonclick=1",
            "onклик=1",
            "onclick\u00a0=1",
            "<\u017fcript>",
        ],
    )
    def test_detected(self, text: str) -> None:
        assert ResponseProtection().detect_xss(text)[0] is True

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "plain text",
            '{"a": "<b>bold</b>", "url": "https://x.com/?on=1"}',
            "> <script",
            "java script:",
            "data:text/plain",
            "n=1 & o n = 2",
            "x" * 1000 + "=" * 1000,
        ],
    )
    def test_clean(self, text: str) -> None:
        assert ResponseProtection().detect_xss(text) == (False, None)


class TestHeaders:
    def test_sanitize_keeps_order(self) -> None:
        headers = {f"X-{i}": str(i) for i in range(30)}
        assert list(HeaderProtection().sanitize_request_headers(headers)) == list(headers)

    def test_sanitize_strips_crlf_and_blocked(self) -> None:
        result = HeaderProtection().sanitize_request_headers(
            {"HOST": "x", " X-A ": " 1\r\nX-B: 2 ", "X-Empty": " "}
        )
        assert result == {"X-A": "1X-B: 2"}

    @pytest.mark.parametrize(
        "raw",
        [
            [],
            [(b"Content-Type", b"text/html"), (b"Set-Cookie", b"a=1"), (b"set-cookie", b"b=2")],
            [(b"X-Name", "Привет".encode())],
            [(b"X-Name", b"\xff\xe9")],
        ],
    )
    def test_headers_to_dict_matches_httpx(self, raw: list[tuple[bytes, bytes]]) -> None:
        headers = httpx.Headers(raw)
        assert headers_to_dict(headers) == dict(headers)

    def test_headers_to_dict_plain_dict(self) -> None:
        assert headers_to_dict({"A": "1"}) == {"A": "1"}


@pytest.mark.parametrize("parser_cls", [SSEParser, _PySSEParser])
class TestSSEParser:
    def test_event_split_across_chunks(self, parser_cls: type) -> None:
        parser = parser_cls()
        assert parser.feed("event: up") == []
        assert parser.feed("date\nid: 7\ndata: a\nda") == []
        assert parser.feed("ta: b\n\ndata: c\n\n") == [
            ("update", "a\nb", "7"),
            ("message", "c", None),
        ]

    def test_crlf_split_between_chunks(self, parser_cls: type) -> None:
        parser = parser_cls()
        assert parser.feed("data: a\r") == []
        assert parser.feed("\ndata: b\r\n\r") == [("message", "a\nb", None)]
        assert parser.feed("\ndata: c\n\n") == [("message", "c", None)]

    def test_comments_and_empty_events_ignored(self, parser_cls: type) -> None:
        assert parser_cls().feed(": ping\n\nevent: x\n\n") == []

    def test_unicode_line_separator_is_not_a_line_end(self, parser_cls: type) -> None:
        assert parser_cls().feed("data: a\u2028b\n\n") == [("message", "a\u2028b", None)]


async def test_stream_sse_dispatches_events() -> None:
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):  # noqa: ANN204
            # splits a multi-byte character between chunks
            body = "id: 1\ndata: привет\n\ndata: x\n\n".encode()
            yield body[:14]
            yield body[14:]

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Stream()))
    )
    events: list[SSEEvent] = []
    resume: dict[str, str] = {}

    async def handler(event: SSEEvent) -> None:
        events.append(event)

    with patch("fasthttp.app.httpx.AsyncClient", return_value=client):
        await FastHTTP()._stream_sse("https://x.com", handler, {}, resume)

    assert [(e.data, e.id) for e in events] == [("привет", "1"), ("x", None)]
    assert resume == {"Last-Event-ID": "1"}


class TestSSRFDnsCache:
    async def test_thread_used_only_for_real_lookup(self) -> None:
        ssrf = SSRFProtection()
        with (
            patch("socket.gethostbyname", return_value="93.184.216.34") as lookup,
            patch("asyncio.to_thread", wraps=asyncio.to_thread) as to_thread,
        ):
            assert await ssrf.check_url("https://example.com/a")
            assert await ssrf.check_url("https://example.com/b")
        assert lookup.call_count == 1
        assert to_thread.call_count == 1

    async def test_cached_private_ip_still_blocked(self) -> None:
        ssrf = SSRFProtection()
        with patch("socket.gethostbyname", return_value="10.0.0.5"):
            assert not await ssrf.check_url("https://evil.com/")
            assert not await ssrf.check_url("https://evil.com/")

    async def test_expired_entry_is_resolved_again(self) -> None:
        ssrf = SSRFProtection(dns_ttl=-1)
        with patch("socket.gethostbyname", return_value="93.184.216.34") as lookup:
            await ssrf.check_url("https://example.com/")
            await ssrf.check_url("https://example.com/")
        assert lookup.call_count == 2
