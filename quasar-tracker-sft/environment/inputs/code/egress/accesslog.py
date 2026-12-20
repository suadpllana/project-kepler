"""Access log: one line per request, written when the response is ready.

    <ts> <peer ip:port> "<method> <path?query> HTTP/x.y" <status> <bytes sent>
        <upstream bytes> <upstream ms> "<user agent>" <content-encoding|-> rid=<X-Request-Id|->

``ts`` is when the line is written (UTC, ms).  ``upstream ms`` is the time
spent on the upstream call alone.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class AccessLog:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(path, "a", buffering=1)
        self.lines = 0

    def write(self, request: web.Request, status: int, sent: int, upstream_bytes: int, upstream_ms: float, encoding: str) -> None:
        peer = request.transport.get_extra_info("peername") if request.transport else None
        client = f"{peer[0]}:{peer[1]}" if peer else "-"
        ua = request.headers.get("User-Agent", "-").replace('"', "'")
        rid = request.headers.get("X-Request-Id", "-")
        line = (
            f'{_ts()} {client} "{request.method} {request.path_qs} HTTP/{request.version.major}.{request.version.minor}" '
            f'{status} {sent} {upstream_bytes} {upstream_ms:.1f} "{ua}" {encoding or "-"} rid={rid}'
        )
        self._fh.write(line + "\n")
        self.lines += 1

    def close(self) -> None:
        self._fh.close()
