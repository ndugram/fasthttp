from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from collections.abc import Mapping

try:
    from fasthttp._core import collapse_headers as _rs_collapse_headers  # type: ignore

    _RUST = True
except ImportError:
    _RUST = False


def headers_to_dict(headers: Mapping[str, str]) -> dict[str, str]:
    """Same as ``dict(headers)``, but avoids the O(n^2) lookups of httpx.Headers."""
    if isinstance(headers, httpx.Headers):
        if _RUST:
            return _rs_collapse_headers(headers.raw)  # type: ignore[possibly-unbound]
        return dict(headers.items())
    return dict(headers)


__all__ = ("headers_to_dict",)
