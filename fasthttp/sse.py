from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class SSEEvent:
    event: str = "message"
    data: str = ""
    id: str | None = None
    retry: int | None = None
    _raw: list[str] = field(default_factory=list, repr=False)


_LINE_END = re.compile(r"\r\n|\r|\n")


class _PySSEParser:
    """Pure-Python fallback for the Rust ``SSEParser``."""

    def __init__(self) -> None:
        self._line = ""
        self._skip_lf = False
        self._event = "message"
        self._data: list[str] = []
        self._id: str | None = None

    def feed(self, chunk: str) -> list[tuple[str, str, str | None]]:
        if not chunk:
            return []
        if self._skip_lf:
            chunk = chunk.removeprefix("\n")
        self._skip_lf = chunk.endswith("\r")

        *lines, rest = _LINE_END.split(chunk)
        if not lines:
            self._line += rest
            return []
        lines[0] = self._line + lines[0]
        self._line = rest

        events = []
        for line in lines:
            if line == "":
                if self._data:
                    events.append((self._event, "\n".join(self._data), self._id))
                self._data = []
                self._event = "message"
                self._id = None
            elif line.startswith("data:"):
                self._data.append(line[5:].lstrip())
            elif line.startswith("event:"):
                self._event = line[6:].strip()
            elif line.startswith("id:"):
                value = line[3:].strip()
                if value and not value.startswith("\0"):
                    self._id = value
        return events


try:
    from fasthttp._core import SSEParser  # type: ignore
except ImportError:
    SSEParser = _PySSEParser  # type: ignore[assignment,misc]
