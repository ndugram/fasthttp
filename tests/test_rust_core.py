"""Tests for the hot paths backed by the Rust extension (and their fallbacks)."""

import httpx
import pytest

from fasthttp.helpers.headers import headers_to_dict
from fasthttp.security.headers import HeaderProtection
from fasthttp.security.response import ResponseProtection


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
