"""HTTP/1.1 message handling for the tracker client.

Requests are GETs without a body.  Responses are read in full: status line,
headers, then a body framed by Content-Length or chunked transfer coding.
Bodies are kept as received (possibly gzip-compressed); ``Response.content``
decodes them on demand so the response cache can store the wire form.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import zlib
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

MAX_LINE = 16 * 1024
MAX_HEADERS = 100
MAX_BODY = 64 * 1024 * 1024

REASONS = {
    200: "OK", 203: "Non-Authoritative Information", 304: "Not Modified", 400: "Bad Request",
    401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 410: "Gone", 429: "Too Many Requests",
    500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable", 504: "Gateway Timeout",
}


class ProtocolError(Exception):
    """The peer sent something that is not a well-formed HTTP/1.1 response."""


class Headers:
    """Ordered, case-insensitive header list that keeps repeated fields."""

    def __init__(self, items: Iterable[tuple[str, str]] | dict[str, str] | None = None) -> None:
        self._items: list[tuple[str, str]] = []
        if isinstance(items, dict):
            items = items.items()
        for k, v in items or ():
            self.add(k, v)

    def add(self, name: str, value: str) -> None:
        self._items.append((name, str(value)))

    def set(self, name: str, value: str) -> None:
        self.remove(name)
        self.add(name, value)

    def remove(self, name: str) -> None:
        low = name.lower()
        self._items = [(k, v) for k, v in self._items if k.lower() != low]

    def get(self, name: str, default: str | None = None) -> str | None:
        low = name.lower()
        values = [v for k, v in self._items if k.lower() == low]
        if not values:
            return default
        return ", ".join(values)

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [v for k, v in self._items if k.lower() == low]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and self.get(name) is not None

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def copy(self) -> "Headers":
        return Headers(list(self._items))

    def merged(self, extra: "Headers | dict[str, str] | None") -> "Headers":
        out = self.copy()
        if extra:
            for k, v in (extra if isinstance(extra, Headers) else Headers(extra)):
                out.set(k, v)
        return out

    def as_list(self) -> list[tuple[str, str]]:
        return list(self._items)

    def __repr__(self) -> str:
        return f"Headers({self._items!r})"


@dataclass
class Request:
    method: str
    target: str
    host: str
    headers: Headers = field(default_factory=Headers)

    def header(self, name: str, default: str = "") -> str:
        value = self.headers.get(name)
        return default if value is None else value

    def encode(self) -> bytes:
        lines = [f"{self.method} {self.target} HTTP/1.1", f"Host: {self.host}"]
        for k, v in self.headers:
            if k.lower() == "host":
                continue
            if "\r" in v or "\n" in v:
                raise ValueError(f"header {k!r} contains a line break")
            lines.append(f"{k}: {v}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


@dataclass
class Response:
    status: int
    reason: str
    headers: Headers
    body: bytes
    version: str = "HTTP/1.1"
    extensions: dict[str, Any] = field(default_factory=dict)

    @property
    def keep_alive(self) -> bool:
        conn = (self.headers.get("connection") or "").lower()
        if self.version == "HTTP/1.0":
            return "keep-alive" in conn
        return "close" not in conn

    @property
    def content(self) -> bytes:
        enc = (self.headers.get("content-encoding") or "identity").lower().strip()
        if enc in ("", "identity"):
            return self.body
        if enc == "gzip":
            try:
                return gzip.decompress(self.body)
            except (OSError, EOFError) as exc:
                raise ProtocolError(f"bad gzip body: {exc}") from exc
        if enc == "deflate":
            try:
                return zlib.decompress(self.body)
            except zlib.error as exc:
                raise ProtocolError(f"bad deflate body: {exc}") from exc
        raise ProtocolError(f"unsupported content-encoding {enc!r}")

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content)


async def _readline(reader: asyncio.StreamReader) -> bytes:
    try:
        line = await reader.readuntil(b"\r\n")
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            raise ConnectionResetError("connection closed by peer") from exc
        raise ProtocolError("connection closed mid-line") from exc
    except asyncio.LimitOverrunError as exc:
        raise ProtocolError("header line too long") from exc
    if len(line) > MAX_LINE:
        raise ProtocolError("header line too long")
    return line[:-2]


def parse_status_line(line: bytes) -> tuple[str, int, str]:
    try:
        text = line.decode("latin-1")
        version, rest = text.split(" ", 1)
        code, _, reason = rest.partition(" ")
        status = int(code)
    except ValueError as exc:
        raise ProtocolError(f"bad status line {line[:80]!r}") from exc
    if not version.startswith("HTTP/1."):
        raise ProtocolError(f"unsupported protocol {version!r}")
    if not 100 <= status <= 599:
        raise ProtocolError(f"bad status code {status}")
    return version, status, reason


async def read_headers(reader: asyncio.StreamReader) -> Headers:
    headers = Headers()
    while True:
        line = await _readline(reader)
        if not line:
            return headers
        if len(headers) >= MAX_HEADERS:
            raise ProtocolError("too many headers")
        name, sep, value = line.decode("latin-1").partition(":")
        if not sep or not name or name != name.strip():
            raise ProtocolError(f"bad header line {line[:80]!r}")
        headers.add(name, value.strip())


async def _read_exact(reader: asyncio.StreamReader, n: int) -> bytes:
    try:
        return await reader.readexactly(n)
    except asyncio.IncompleteReadError as exc:
        raise ProtocolError(f"body truncated: wanted {n} bytes, got {len(exc.partial)}") from exc


async def _read_chunked(reader: asyncio.StreamReader) -> bytes:
    parts: list[bytes] = []
    total = 0
    while True:
        size_line = await _readline(reader)
        try:
            size = int(size_line.split(b";", 1)[0].strip(), 16)
        except ValueError as exc:
            raise ProtocolError(f"bad chunk size {size_line[:40]!r}") from exc
        if size == 0:
            # trailers, if any, end with an empty line
            while await _readline(reader):
                pass
            return b"".join(parts)
        total += size
        if total > MAX_BODY:
            raise ProtocolError("body too large")
        parts.append(await _read_exact(reader, size))
        if await _readline(reader):
            raise ProtocolError("missing CRLF after chunk")


async def read_response(reader: asyncio.StreamReader, method: str = "GET") -> Response:
    """Read one complete response off the stream."""
    while True:
        version, status, reason = parse_status_line(await _readline(reader))
        headers = await read_headers(reader)
        if 100 <= status < 200:
            continue  # interim responses carry no body
        break
    if method == "HEAD" or status in (204, 304):
        body = b""
    elif "chunked" in (headers.get("transfer-encoding") or "").lower():
        body = await _read_chunked(reader)
    elif headers.get("content-length") is not None:
        try:
            length = int(headers.get("content-length") or "0")
        except ValueError as exc:
            raise ProtocolError("bad content-length") from exc
        if length < 0 or length > MAX_BODY:
            raise ProtocolError(f"bad content-length {length}")
        body = await _read_exact(reader, length)
    else:
        # no framing: the body runs to the end of the connection
        body = await reader.read(MAX_BODY)
        headers.set("Connection", "close")
    return Response(status=status, reason=reason or REASONS.get(status, ""), headers=headers, body=body, version=version)
